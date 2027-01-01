"""Multi-role script synthesis: each turn uses its role's provider and voice."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .audio import audio_duration, merge_wavs, write_wav_bytes
from .base import ProgressFn
from .models import AudioArtifact, CancelledError, HistoryEntry, ProviderError, SynthesisRequest
from .service import WorkbenchService
from .subprocess_utils import run_hidden
from .textutil import parse_role_script


@dataclass
class DialogueRole:
    name: str
    provider_id: str
    voice_id: str
    model_id: str = ""
    options: dict[str, Any] = field(default_factory=dict)


def _ffmpeg_installed() -> bool:
    return shutil.which("ffmpeg") is not None


def _normalize_to_wav(source: Path, target: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise ProviderError("多角色合并需要 FFmpeg。", "请安装 FFmpeg 并重新启动工作台，或使用单角色批量导出。")
    proc = run_hidden(
        [ffmpeg, "-y", "-v", "error", "-i", str(source), "-ar", "24000", "-ac", "1",
         "-c:a", "pcm_s16le", str(target)], capture_output=True, text=True, timeout=180, check=False,
    )
    if proc.returncode != 0 or not target.exists() or target.stat().st_size <= 44:
        raise ProviderError("把角色音频统一为 WAV 时失败。", proc.stderr[-300:] or "请检查 FFmpeg 是否完整。")


def synthesize_dialogue(service: WorkbenchService, roles: list[DialogueRole], script: str,
                        output_path: Path, progress: ProgressFn | None = None,
                        cancel: threading.Event | None = None, pause_ms: int = 220,
                        display_script: str | None = None) -> AudioArtifact:
    cancel = cancel or threading.Event()
    report = progress or (lambda p, m: None)
    if len(roles) < 1:
        raise ProviderError("请至少配置一个角色。")
    role_map = {role.name.strip(): role for role in roles if role.name.strip()}
    turns = parse_role_script(script, tuple(role_map))
    if not _ffmpeg_installed():
        raise ProviderError(
            "角色对话、跨音色拼接需要 FFmpeg。",
            "请先安装 FFmpeg 并确保 ffmpeg 在 PATH 中，再重新启动工作台。",
        )
    output_path = Path(output_path).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temp_dir = Path(tempfile.mkdtemp(prefix="voice_workbench_dialogue_"))
    normalized: list[Path] = []
    last_artifact: AudioArtifact | None = None
    try:
        total = len(turns)
        for index, (role_name, text) in enumerate(turns):
            if cancel.is_set():
                raise CancelledError()
            role = role_map[role_name]
            provider = service.registry.get(role.provider_id)
            model = provider.get_model(role.model_id)
            options = {**role.options}
            options.setdefault("format", model.default_format)
            raw_ext = ".ogg" if str(options["format"]).lower() == "ogg_opus" else "." + str(options["format"]).lower()
            raw_path = temp_dir / f"raw_{index:04d}{raw_ext}"
            request = SynthesisRequest(role.provider_id, text, role.voice_id, model.id, options)
            base_percent = 4 + index * 88 / total
            sub_report = lambda p, m, b=base_percent: report(
                int(min(94, b + max(0, min(100, p)) * 0.88 / total)),
                f"{role_name} · {m}",
            )
            report(int(base_percent), f"正在合成第 {index + 1}/{total} 句 · {role_name}")
            artifact = provider.synthesize(request, raw_path, service.credentials(role.provider_id),
                                            sub_report, cancel)
            last_artifact = artifact
            normalized_path = temp_dir / f"line_{index:04d}.wav"
            _normalize_to_wav(artifact.path, normalized_path)
            normalized.append(normalized_path)
        if cancel.is_set():
            raise CancelledError()
        report(95, "正在合并角色台词…")
        params = None
        frames: list[bytes] = []
        import wave
        pause_frames = b""
        for index, wav_path in enumerate(normalized):
            with wave.open(str(wav_path), "rb") as source:
                current = source.getparams()
                if params is None:
                    params = current
                    pause_frames = b"\x00" * int(24000 * params.sampwidth * params.nchannels * pause_ms / 1000)
                frames.append(source.readframes(current.nframes))
                if index < len(normalized) - 1:
                    frames.append(pause_frames)
        assert params is not None
        write_wav_bytes(output_path, b"".join(frames), params)
        duration = audio_duration(output_path)
        first_role = roles[0]
        provider_name = service.registry.get(first_role.provider_id).name
        if last_artifact is None:
            raise ProviderError("对话脚本为空。")
        artifact = AudioArtifact(
            path=output_path, provider_id="dialogue", voice_id="多角色", model_id="script",
            audio_format="wav", sample_rate=24000, channels=1, duration_seconds=duration,
            text=display_script if display_script is not None else script, segment_count=len(turns),
            metadata={"roles": [{"name": r.name, "provider": r.provider_id, "voice": r.voice_id} for r in roles],
                      "turns": total, "options": {}},
        )
        if service.settings.save_history:
            entry = HistoryEntry.from_artifact(artifact, "多角色对话", " / ".join(r.name for r in roles),
                                               display_script if display_script is not None else script)
            try:
                service.history.add(entry)
            except OSError:
                pass
        report(100, "多角色音频已生成")
        return artifact
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


class DialogueWorker:
    """Marker class replaced by the Qt adapter in the UI layer."""
