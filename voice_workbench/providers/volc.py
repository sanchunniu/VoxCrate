"""Volcengine Doubao Seed TTS 3.0 — reuses the verified HTTP streaming client."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import voices as legacy_voices
import volc_tts

from ..audio import audio_duration
from ..base import TTSProvider
from ..models import (AudioArtifact, CancelledError, CredentialField, ModelSpec,
                      OptionSpec, ProviderError, SynthesisRequest, VoiceSpec)


class VolcProvider(TTSProvider):
    id = "volc"
    name = "火山引擎 · 豆包语音"
    description = "Seed TTS 3.0 HTTP 流式合成，支持丰富音色、风格指令与字幕对齐。"
    docs_url = "https://docs.volcengine.com/docs/doubao-voice/seed-tts-3-0-http-streaming?lang=zh"
    credential_fields = (
        CredentialField("api_key", "API Key", True, "火山引擎语音控制台的 API Key",
                        "VOLC_TTS_API_KEY", "仅保存在系统凭据库；不会写入项目或日志。"),
    )
    option_specs = (
        OptionSpec("format", "输出格式", "select", "mp3",
                   (("mp3", "MP3 · 通用"), ("pcm", "PCM · 原始音频"), ("ogg_opus", "OGG Opus · 高压缩")),
                   help="PCM 为原始数据；OGG Opus 仅支持 48 kHz。"),
        OptionSpec("sample_rate", "采样率", "select", 24000,
                   ((8000, "8 kHz"), (16000, "16 kHz"), (22050, "22.05 kHz"), (24000, "24 kHz"),
                    (32000, "32 kHz"), (44100, "44.1 kHz"), (48000, "48 kHz"))),
        OptionSpec("bit_rate", "码率", "select", "",
                   (("", "自动（按格式智能选择）"), (64000, "64 kbps"), (160000, "160 kbps")),
                   help="自动会根据输出格式选择合法码率：MP3 使用 64 kbps，OGG Opus 使用 160 kbps，PCM 不使用码率。"),
        OptionSpec("language_code", "语种 / 方言", "select", "zh",
                   (("zh", "中文（普通话）"), ("en", "英语"), ("ja", "日语"), ("yue", "粤语"),
                    ("ko", "韩语"), ("zh-CN-x-sichuan", "四川话"), ("auto", "自动识别"))),
        OptionSpec("speed", "语速", "float", 1.0, minimum=0.5, maximum=2.0, step=0.05),
        OptionSpec("volume", "音量", "float", 1.0, minimum=0.5, maximum=2.0, step=0.05),
        OptionSpec("pitch", "音高", "int", 0, minimum=-12, maximum=12),
        OptionSpec("instructions", "风格指令", "text", "",
                   help="可选，每行一条，例如：用温和、耐心的课堂语气朗读。"),
        OptionSpec("enable_markdown_filter", "朗读前过滤 Markdown", "check", False),
        OptionSpec("enable_inline_tag", "启用行内标记", "check", True),
        OptionSpec("text_normalization", "文本规范化", "check", True),
        OptionSpec("enable_subtitle", "生成时间戳信息", "check", False),
        OptionSpec("similarity_boost", "相似度增强", "check", False),
        OptionSpec("fidelity_boost", "保真度增强", "check", True),
        OptionSpec("dialect_boost", "方言增强", "check", False),
    )

    def models(self) -> tuple[ModelSpec, ...]:
        return (ModelSpec("doubao-seed-tts-3.0", "Seed TTS 3.0",
                          "豆包语音大模型 3.0 · 支持风格指令与逐词时间戳",
                          max_chars=10000, default_format="mp3",
                          formats=("mp3", "pcm", "ogg_opus"),
                          sample_rates=(8000, 16000, 22050, 24000, 32000, 44100, 48000),
                          default_sample_rate=24000),)

    def voices(self) -> tuple[VoiceSpec, ...]:
        result = []
        for voice in legacy_voices.VOICES:
            gender = ""
            if "_female_" in voice.voice_id:
                gender = "女"
            elif "_male_" in voice.voice_id:
                gender = "男"
            language = voice.language
            code = "zh-CN"
            if "英语" in language:
                code = "en"
            elif "日语" in language:
                code = "ja"
            elif "粤语" in language:
                code = "yue"
            elif "四川" in language:
                code = "zh-CN"
            result.append(VoiceSpec(voice.voice_id, voice.name, code, gender, language,
                                    tags=(language,), source="项目内置的 Seed TTS 3.0 音色表"))
        return tuple(result)

    def _synthesize_once(self, request: SynthesisRequest, output_path: Path,
                         credentials: dict[str, str], progress, cancel: threading.Event) -> AudioArtifact:
        import io
        import tempfile

        api_key = self._require(credentials, "api_key", "火山引擎 API Key")
        options: dict[str, Any] = {**self._defaults(), **request.options}
        fmt = str(options["format"]).lower()
        sample_rate = int(options["sample_rate"])
        bit_rate_raw = options.get("bit_rate")
        bit_rate = int(bit_rate_raw) if bit_rate_raw not in ("", None) else None
        instructions = tuple(line.strip() for line in str(options.get("instructions") or "").splitlines() if line.strip())
        try:
            cfg = volc_tts.TTSConfig(
                text=request.text, voice_id=request.voice_id, model_id=request.model_id,
                language_code=str(options["language_code"]), output_format=fmt,
                sample_rate=sample_rate, bit_rate=bit_rate,
                speed=float(options["speed"]), volume=float(options["volume"]), pitch=int(options["pitch"]),
                instructions=instructions,
                similarity_boost=bool(options["similarity_boost"]), fidelity_boost=bool(options["fidelity_boost"]),
                dialect_boost=bool(options["dialect_boost"]), enable_subtitle=bool(options["enable_subtitle"]),
                text_normalization=bool(options["text_normalization"]),
                enable_markdown_filter=bool(options["enable_markdown_filter"]),
                enable_inline_tag=bool(options["enable_inline_tag"]),
            )
            cfg.validate()
        except volc_tts.TTSError as exc:
            raise ProviderError(str(exc), getattr(exc, "hint", "")) from exc
        client = volc_tts.TTSClient(api_key=api_key)
        stop_watcher = threading.Event()

        def watch_cancel() -> None:
            while not stop_watcher.wait(0.08):
                if cancel.is_set():
                    client.cancel()
                    return

        watcher = threading.Thread(target=watch_cancel, daemon=True)
        watcher.start()
        seen = 0

        def on_event(event: dict[str, Any]) -> None:
            nonlocal seen
            seen += 1
            if cancel.is_set():
                client.cancel()
            kind = str(event.get("type", "event"))
            progress(min(90, 8 + seen * 2), f"收到 {kind} 事件…")

        try:
            progress(5, "正在连接火山引擎流式接口…")
            result = client.synthesize(cfg, output_path, on_event=on_event)
        except volc_tts.TTSCancelled as exc:
            raise CancelledError() from exc
        except volc_tts.TTSAPIError as exc:
            raise ProviderError(f"火山引擎接口错误：{exc}", getattr(exc, "hint", ""),
                                status=getattr(exc, "status_code", None),
                                code=str(getattr(exc, "code", "") or ""),
                                retryable=getattr(exc, "status_code", None) in (429, 500, 502, 503, 504)) from exc
        except volc_tts.TTSError as exc:
            raise ProviderError(f"火山引擎合成失败：{exc}", getattr(exc, "hint", "")) from exc
        finally:
            stop_watcher.set()
            watcher.join(timeout=0.5)
        self._check_cancel(cancel)
        actual = Path(result.output_path)
        if actual.resolve() != output_path.resolve():
            import os
            os.replace(actual, output_path)
        duration = audio_duration(output_path)
        if fmt == "pcm":
            duration = result.audio_bytes / (2 * max(1, result.sample_rate))
        elif fmt == "mp3" and duration <= 0 and result.bit_rate:
            duration = result.audio_bytes * 8 / max(1, result.bit_rate)
        progress(96, "音频流接收完成")
        return AudioArtifact(
            output_path, self.id, result.voice_id, result.model_id,
            result.audio_format, result.sample_rate, 1, duration, request.text,
            segment_count=1,
            metadata={"request_id": result.request_id, "session_id": result.session_id,
                      "first_audio_seconds": result.first_audio_seconds,
                      "event_counts": result.event_counts, "alignments": result.alignments},
        )
