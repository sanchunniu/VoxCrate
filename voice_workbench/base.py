"""Provider contract plus shared segmentation, progress and merge logic."""

from __future__ import annotations

import threading
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Callable

from .audio import audio_duration, merge_wavs
from .models import (AudioArtifact, CancelledError, CredentialField, ModelSpec,
                     OptionSpec, ProviderError, SynthesisRequest, VoiceSpec)
from .textutil import normalize_text, split_text

ProgressFn = Callable[[int, str], None]


class TTSProvider(ABC):
    id: str = ""
    name: str = ""
    description: str = ""
    docs_url: str = ""
    needs_key: bool = True
    credential_fields: tuple[CredentialField, ...] = ()
    option_specs: tuple[OptionSpec, ...] = ()

    @abstractmethod
    def models(self) -> tuple[ModelSpec, ...]:
        ...

    @abstractmethod
    def voices(self) -> tuple[VoiceSpec, ...]:
        ...

    @abstractmethod
    def _synthesize_once(self, request: SynthesisRequest, output_path: Path,
                         credentials: dict[str, str], progress: ProgressFn,
                         cancel: threading.Event) -> AudioArtifact:
        ...

    def refresh_voices(self) -> tuple[VoiceSpec, ...]:
        return self.voices()

    def get_voice(self, voice_id: str) -> VoiceSpec:
        for voice in self.voices():
            if voice.id == voice_id:
                return voice
        raise ProviderError("当前音色不在可用列表中。", "请在右上角重新选择音色。")

    def get_model(self, model_id: str = "") -> ModelSpec:
        models = self.models()
        if not models:
            raise ProviderError("该引擎暂时没有可用模型。")
        if not model_id:
            return models[0]
        for model in models:
            if model.id == model_id:
                return model
        raise ProviderError("当前模型不在可用列表中。", "请在“声音与模型”中选择其他模型。")

    def _specs_for(self, model: ModelSpec | None = None) -> tuple[OptionSpec, ...]:
        """A model may expose a different option set from its provider (Baidu does)."""
        return (model.option_specs if model is not None and model.option_specs else self.option_specs)

    def _defaults(self, model: ModelSpec | None = None) -> dict[str, Any]:
        return {spec.key: spec.default for spec in self._specs_for(model)}

    def options_for(self, model_id: str = "") -> dict[str, Any]:
        return self._defaults(self.get_model(model_id))

    def validate_request(self, request: SynthesisRequest) -> ModelSpec:
        if not normalize_text(request.text):
            raise ProviderError("请先输入需要朗读的文本。")
        self.get_voice(request.voice_id)
        model = self.get_model(request.model_id)
        audio_format = str(request.options.get("format", model.default_format)).lower()
        if audio_format not in model.formats:
            raise ProviderError(f"当前模型不支持 {audio_format.upper()} 输出。",
                                "可用格式：" + "、".join(x.upper() for x in model.formats))
        return model

    @staticmethod
    def _check_cancel(cancel: threading.Event) -> None:
        if cancel.is_set():
            raise CancelledError()

    def _require(self, creds: dict[str, str], key: str, label: str) -> str:
        value = str(creds.get(key, "")).strip()
        if not value:
            raise ProviderError(f"还没有配置 {label}。", "请到“设置”填写凭据，或设置对应的环境变量。")
        return value

    def synthesize(self, request: SynthesisRequest, output_path: Path,
                   credentials: dict[str, str] | None = None,
                   progress: ProgressFn | None = None,
                   cancel: threading.Event | None = None) -> AudioArtifact:
        creds = credentials or {}
        cancel = cancel or threading.Event()
        report = progress or (lambda percent, message: None)
        start = time.perf_counter()
        text = normalize_text(request.text)
        if not text:
            raise ProviderError("请先输入需要朗读的文本。")
        self.get_voice(request.voice_id)
        model = self.validate_request(request)
        output_path = Path(output_path).resolve()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        self._check_cancel(cancel)
        segments = split_text(text, model.max_chars, model.max_bytes, model.encoding)
        if not segments:
            raise ProviderError("请先输入需要朗读的文本。")
        report(1, f"正在准备 {len(segments)} 段文本…")

        if len(segments) > 1:
            fmt = str(request.options.get("format", model.default_format)).lower()
            if fmt not in ("wav", "pcm", "mp3"):
                raise ProviderError(
                    f"长文本自动分段暂不支持直接合并 {fmt.upper()}。",
                    "请改用 WAV 输出，或缩短文本后重试。",
                )
            return self._synthesize_segments(request, segments, model, output_path,
                                              creds, report, cancel, start)

        artifact = self._synthesize_once(
            SynthesisRequest(request.provider_id, text, request.voice_id, model.id, dict(request.options)),
            output_path, creds, lambda p, m: report(max(1, min(99, int(p))), m), cancel,
        )
        artifact.text = text
        artifact.metadata = {**artifact.metadata, "options": dict(request.options)}
        report(100, "合成完成")
        return artifact

    def _synthesize_segments(self, request: SynthesisRequest, segments: list[str], model: ModelSpec,
                             output_path: Path, creds: dict[str, str], report: ProgressFn,
                             cancel: threading.Event, start: float) -> AudioArtifact:
        import shutil
        import tempfile

        from .audio import merge_audio

        fmt = str(request.options.get("format", model.default_format)).lower()
        temp_dir = Path(tempfile.mkdtemp(prefix="voice_workbench_"))
        pieces: list[Path] = []
        total = len(segments)
        try:
            for index, segment in enumerate(segments):
                self._check_cancel(cancel)
                part = temp_dir / f"part_{index:04d}.{fmt}"
                base_percent = index * 100 / total
                sub_progress = lambda p, m, i=index, b=base_percent: report(
                    int(min(99, b + max(0, min(100, p)) / total)),
                    f"第 {i + 1}/{total} 段 · {m}",
                )
                sub = SynthesisRequest(request.provider_id, segment, request.voice_id, model.id,
                                       dict(request.options))
                artifact = self._synthesize_once(sub, part, creds, sub_progress, cancel)
                if artifact.path.resolve() != part.resolve():
                    shutil.copyfile(artifact.path, part)
                    artifact.path.unlink(missing_ok=True)
                    artifact.path = part
                pieces.append(part)
            self._check_cancel(cancel)
            report(99, "正在合并音频分段…")
            merge_audio(pieces, output_path, fmt)
            rate = int(request.options.get("sample_rate", model.default_sample_rate) or 16000)
            duration = audio_duration(output_path)
            report(100, "合成完成")
            return AudioArtifact(
                path=output_path, provider_id=self.id, voice_id=request.voice_id,
                model_id=model.id, audio_format=fmt, sample_rate=rate, channels=1,
                duration_seconds=duration, text=normalize_text(request.text),
                segment_count=total, metadata={"options": dict(request.options)},
            )
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)


def extension_for(fmt: str) -> str:
    return {"ogg_opus": ".ogg"}.get(fmt.lower(), "." + fmt.lower())
