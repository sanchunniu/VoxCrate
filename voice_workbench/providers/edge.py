"""Microsoft Edge online TTS voices through the community edge-tts library."""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
from pathlib import Path
from typing import Any

from ..audio import atomic_target, audio_duration
from ..base import TTSProvider
from ..models import (AudioArtifact, CancelledError, ModelSpec, OptionSpec,
                      ProviderError, SynthesisRequest, VoiceSpec)


_DEFAULT_VOICES: list[tuple[str, str, str, str]] = [
    ("zh-CN-XiaoxiaoNeural", "晓晓", "zh-CN", "女"),
    ("zh-CN-XiaoyiNeural", "晓伊", "zh-CN", "女"),
    ("zh-CN-YunxiNeural", "云希", "zh-CN", "男"),
    ("zh-CN-YunjianNeural", "云健", "zh-CN", "男"),
    ("zh-CN-YunyangNeural", "云扬", "zh-CN", "男"),
    ("zh-CN-liaoning-XiaobeiNeural", "晓北 · 东北口音", "zh-CN", "女"),
    ("zh-CN-shaanxi-XiaoniNeural", "晓妮 · 陕西口音", "zh-CN", "女"),
    ("zh-HK-HiuMaanNeural", "曉曼", "zh-HK", "女"),
    ("zh-HK-WanLungNeural", "雲龍", "zh-HK", "男"),
    ("zh-TW-HsiaoChenNeural", "曉臻", "zh-TW", "女"),
    ("zh-TW-YunJheNeural", "雲哲", "zh-TW", "男"),
    ("en-US-AriaNeural", "Aria", "en-US", "女"),
    ("en-US-GuyNeural", "Guy", "en-US", "男"),
    ("en-GB-SoniaNeural", "Sonia", "en-GB", "女"),
    ("ja-JP-NanamiNeural", "Nanami", "ja-JP", "女"),
    ("ko-KR-SunHiNeural", "SunHi", "ko-KR", "女"),
    ("fr-FR-DeniseNeural", "Denise", "fr-FR", "女"),
    ("de-DE-KatjaNeural", "Katja", "de-DE", "女"),
    ("es-ES-ElviraNeural", "Elvira", "es-ES", "女"),
    ("ru-RU-SvetlanaNeural", "Svetlana", "ru-RU", "女"),
    ("ar-SA-ZariyahNeural", "Zariyah", "ar-SA", "女"),
    ("vi-VN-HoaiMyNeural", "HoaiMy", "vi-VN", "女"),
    ("id-ID-GadisNeural", "Gadis", "id-ID", "女"),
    ("pt-BR-FranciscaNeural", "Francisca", "pt-BR", "女"),
]

# Friendly Chinese display names are kept even after an online refresh.  The
# service returns English FriendlyName values for every locale; swapping back
# to these labels makes the Chinese voices easy to recognise.
_FRIENDLY_BY_ID = {voice_id: name for voice_id, name, _locale, _gender in _DEFAULT_VOICES}
# These voices appear in the live Edge catalogue but are not in the compact
# offline defaults above.  Keep their Chinese names just like the other zh
# voices so a refresh never turns the first rows into English-only labels.
_FRIENDLY_BY_ID.update({
    "zh-CN-YunxiaNeural": "云夏",
    "zh-HK-HiuGaaiNeural": "曉佳",
    "zh-TW-HsiaoYuNeural": "曉雨",
})


def _friendly_name(voice_id: str, raw: str) -> str:
    """Return a short, recognizable label for both cached and live voices."""
    known = _FRIENDLY_BY_ID.get(voice_id)
    if known:
        return known
    text = " ".join(str(raw or voice_id).split())
    # Live FriendlyName values look like
    # "Microsoft Natasha Online (Natural) - English (Australia)".
    match = re.match(
        r"^Microsoft\s+(.+?)\s+Online(?:\s*\([^)]*\))?(?:\s+-\s+.*)?$",
        text,
        flags=re.IGNORECASE,
    )
    if match:
        return match.group(1).strip()
    text = re.sub(r"^Microsoft\s+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+Online(?:\s*\([^)]*\))?", "", text, flags=re.IGNORECASE)
    return text.strip() or voice_id


def _voice_sort_key(voice: VoiceSpec) -> tuple:
    """Chinese first, then English (including all regional accents), then the rest."""
    locale = (voice.language or voice.id.split("-")[0] or "").lower().replace("_", "-")
    if locale.startswith("zh"):
        rank = 0
        if locale.startswith("zh-cn") and "xiaobei" not in voice.id.lower() and "xiaoni" not in voice.id.lower():
            sub = 0
        else:
            sub = 1
    elif locale.startswith("en"):
        rank, sub = 1, 0
    else:
        rank, sub = 2, 0
    return (rank, sub, locale, voice.name.lower(), voice.id.lower())


def _sort_voices(voices) -> tuple[VoiceSpec, ...]:
    return tuple(sorted(voices, key=_voice_sort_key))


class EdgeProvider(TTSProvider):
    id = "edge"
    name = "Microsoft Edge TTS"
    description = "免费在线神经语音，由 edge-tts 提供；支持全球多语种官方音色并可在联网时刷新。"
    docs_url = "https://github.com/rany2/edge-tts"
    needs_key = False
    option_specs = (
        OptionSpec("rate", "语速调整", "int", 0, minimum=-50, maximum=100, suffix="%",
                   help="相对默认语速的百分比，例如 +20% 更快、-10% 更慢。"),
        OptionSpec("pitch", "音高调整", "int", 0, minimum=-50, maximum=50, suffix="Hz",
                   help="相对默认音高的偏移，例如 -10 Hz 更低沉。"),
        OptionSpec("volume", "音量调整", "int", 0, minimum=-50, maximum=100, suffix="%"),
    )
    _cache: tuple[VoiceSpec, ...] | None = None

    def __init__(self, cache_path: Path | None = None) -> None:
        self.cache_path = cache_path
        self._loaded = False

    def models(self) -> tuple[ModelSpec, ...]:
        return (ModelSpec("edge-neural", "Edge 神经语音",
                          "在线神经 TTS · 输出 MP3，部分大文本由服务端处理", max_chars=10000,
                          default_format="mp3", formats=("mp3",)),)

    @staticmethod
    def _from_defaults(items: list[tuple[str, str, str, str]]) -> tuple[VoiceSpec, ...]:
        return tuple(VoiceSpec(voice_id, name, locale, gender, f"Edge 在线神经语音 · {locale}",
                               ("在线", "免费"), source="edge-tts 音色目录")
                     for voice_id, name, locale, gender in items)

    def _load_cache(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        default = self._from_defaults(_DEFAULT_VOICES)
        if not self.cache_path:
            self._cache = default
            return
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            voices = []
            for item in data.get("voices", []):
                voice_id = str(item.get("id", ""))
                if not voice_id:
                    continue
                voices.append(VoiceSpec(str(voice_id), _friendly_name(voice_id, str(item.get("name") or voice_id)),
                                        str(item.get("language") or ""), str(item.get("gender") or ""),
                                        str(item.get("description") or ""),
                                        ("在线", "免费"), source="edge-tts 官方语音目录"))
            if voices:
                self._cache = _sort_voices(voices)
            else:
                self._cache = default
        except (OSError, ValueError, TypeError):
            self._cache = default

    def voices(self) -> tuple[VoiceSpec, ...]:
        self._load_cache()
        assert self._cache is not None
        return self._cache

    def refresh_voices(self) -> tuple[VoiceSpec, ...]:
        try:
            import edge_tts
        except ImportError as exc:
            raise ProviderError("缺少 edge-tts 依赖。", "请执行 pip install -r requirements.txt。") from exc
        try:
            raw = asyncio.run(edge_tts.list_voices())
        except Exception as exc:
            raise ProviderError("刷新 EdgeTTS 在线音色列表失败。", f"请检查网络后重试 · {type(exc).__name__}") from exc
        gender_map = {"Female": "女", "Male": "男"}
        voices: list[VoiceSpec] = []
        for item in raw:
            voice_id = str(item.get("ShortName", ""))
            if not voice_id or not voice_id.endswith("Neural"):
                continue
            name = _friendly_name(voice_id, str(item.get("FriendlyName") or voice_id))
            locale = str(item.get("Locale") or "")
            voices.append(VoiceSpec(voice_id, name or voice_id, locale,
                                    gender_map.get(str(item.get("Gender", "")), ""),
                                    f"Edge 官方在线神经语音 · {locale}",
                                    ("在线", "免费"), source="edge-tts 官方语音目录"))
        if not voices:
            raise ProviderError("EdgeTTS 返回了空的音色列表。", "请稍后重试。")
        self._cache = _sort_voices(voices)
        if self.cache_path:
            try:
                self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                temp = self.cache_path.with_suffix(".tmp")
                payload = {"voices": [{"id": v.id, "name": v.name, "language": v.language,
                                       "gender": v.gender, "description": v.description} for v in voices]}
                temp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
                os.replace(temp, self.cache_path)
            except OSError:
                pass
        return self._cache

    def _synthesize_once(self, request: SynthesisRequest, output_path: Path,
                         credentials: dict[str, str], progress, cancel: threading.Event) -> AudioArtifact:
        try:
            import edge_tts
        except ImportError as exc:
            raise ProviderError("缺少 edge-tts 依赖。", "请执行 pip install -r requirements.txt。") from exc
        options: dict[str, Any] = {**self._defaults(), **request.options}
        rate = f"{int(options['rate']):+d}%"
        pitch = f"{int(options['pitch']):+d}Hz"
        volume = f"{int(options['volume']):+d}%"

        async def run() -> None:
            communicate = edge_tts.Communicate(request.text, request.voice_id, rate=rate, pitch=pitch, volume=volume)
            progress(8, "正在连接 EdgeTTS 在线语音…")
            with atomic_target(output_path) as temp:
                with temp.open("wb") as out:
                    async for chunk in communicate.stream():
                        if cancel.is_set():
                            raise CancelledError()
                        if chunk.get("type") == "audio" and chunk.get("data"):
                            out.write(chunk["data"])
                            progress(65, "正在接收 EdgeTTS 音频流…")
            if cancel.is_set():
                raise CancelledError()
            progress(96, "EdgeTTS 音频流接收完成")

        try:
            asyncio.run(run())
        except CancelledError:
            raise
        except Exception as exc:
            if cancel.is_set():
                raise CancelledError() from exc
            message = str(exc)
            hint = "请检查网络连接；EdgeTTS 是微软在线服务的非官方客户端，偶尔会调整访问限制。"
            if "403" in message or "Forbidden" in message:
                hint = "EdgeTTS 拒绝了请求，请稍后重试，或切换到其他语音引擎。"
            elif "No audio" in message or "NoAudio" in type(exc).__name__:
                hint = "服务没有返回语音，请检查文本与音色后重试。"
            raise ProviderError(f"EdgeTTS 合成失败：{message[:240]}", hint, retryable=True) from exc
        duration = audio_duration(output_path)
        return AudioArtifact(output_path, self.id, request.voice_id, request.model_id,
                             "mp3", 24000, 1, duration, request.text, metadata={"library": "edge-tts"})
