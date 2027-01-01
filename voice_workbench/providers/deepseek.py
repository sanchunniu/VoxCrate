"""DeepSeek official full-text TTS: POST /v1/tools/tts (streamed binary response)."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import requests

from ..audio import atomic_target, audio_duration, pcm_to_wav, wav_info
from ..base import TTSProvider
from ..models import (AudioArtifact, CancelledError, CredentialField, ModelSpec,
                      OptionSpec, ProviderError, SynthesisRequest, VoiceSpec)


class DeepSeekProvider(TTSProvider):
    id = "deepseek"
    name = "DeepSeek 语音"
    description = "DeepSeek 官方语音合成接口，自动识别中、英、日、粤等十种语言。"
    docs_url = "https://api-docs.deepseek.com/zh-cn/guides/tts/"
    endpoint_path = "/v1/tools/tts"
    default_base_url = "https://api.deepseek.com"
    credential_fields = (
        CredentialField("api_key", "API Key", True, "DeepSeek 开放平台的 API Key",
                        "DEEPSEEK_API_KEY", "只保存在系统凭据库中。"),
    )
    option_specs = (
        OptionSpec("format", "输出格式", "select", "wav",
                   (("wav", "WAV · 推荐，可直接播放"), ("pcm", "PCM · 24 kHz / 16 bit"))),
        OptionSpec("filter_markdown", "朗读前过滤 Markdown", "check", True,
                   help="开启后，标题符号、列表符号等 Markdown 标记不会被读出。"),
    )

    def models(self) -> tuple[ModelSpec, ...]:
        # The public API has no model id field; this is a local capability label.
        return (ModelSpec("deepseek-tts", "DeepSeek 语音合成",
                          "官方 /v1/tools/tts · 自动检测语种，单次最多 10,000 计费字符",
                          max_chars=8000, max_bytes=18000, encoding="utf-8",
                          default_format="wav", formats=("wav", "pcm"),
                          sample_rates=(24000,), default_sample_rate=24000),)

    def voices(self) -> tuple[VoiceSpec, ...]:
        return (
            VoiceSpec("stella", "Stella · 海星", "auto", "女", "女声，自然清晰，默认音色", ("通用", "语言自动识别"), source="DeepSeek 官方文档"),
            VoiceSpec("tide", "Tide · 暗潮", "auto", "男", "男声，沉稳有力", ("通用", "语言自动识别"), source="DeepSeek 官方文档"),
        )

    def _synthesize_once(self, request: SynthesisRequest, output_path: Path,
                         credentials: dict[str, str], progress, cancel: threading.Event) -> AudioArtifact:
        api_key = self._require(credentials, "api_key", "DeepSeek API Key")
        options: dict[str, Any] = {**self._defaults(), **request.options}
        fmt = str(options["format"]).lower()
        payload = {
            "text": request.text,
            "voice_id": request.voice_id,
            "format": fmt,
            "filter_markdown": bool(options["filter_markdown"]),
        }
        base = str(credentials.get("base_url") or self.default_base_url).rstrip("/")
        url = base + self.endpoint_path
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json",
                   "Accept": "audio/wav, audio/pcm;q=0.9, */*;q=0.1"}
        progress(5, "正在连接 DeepSeek 语音服务…")
        try:
            response = requests.post(url, headers=headers, json=payload, stream=True,
                                     timeout=(10, 120))
        except requests.RequestException as exc:
            raise ProviderError("无法连接 DeepSeek 语音服务。", "请检查网络连接与 API 地址后重试。",
                                retryable=True) from exc
        try:
            if response.status_code != 200:
                raw = response.content[:4096]
                detail = ""
                code = ""
                try:
                    data = json.loads(raw.decode("utf-8", "replace"))
                    err = data.get("error", data) if isinstance(data, dict) else {}
                    if isinstance(err, dict):
                        detail = str(err.get("message") or data.get("message") or "")
                        code = str(err.get("code") or data.get("code") or "")
                except (ValueError, AttributeError):
                    detail = raw.decode("utf-8", "replace")[:200]
                hint = ""
                if response.status_code == 401:
                    hint = "请到设置核对 DeepSeek API Key。"
                elif response.status_code == 402:
                    hint = "账户余额不足，请到 DeepSeek 开放平台充值。"
                elif response.status_code == 429:
                    hint = "请求过于频繁或触发限流，请稍后重试。"
                raise ProviderError(
                    f"DeepSeek 接口返回错误（HTTP {response.status_code}）" + (f"：{detail}" if detail else ""),
                    hint, status=response.status_code, code=code,
                    retryable=response.status_code in (429, 500, 502, 503, 504),
                )
            content_type = response.headers.get("Content-Type", "").lower()
            if "json" in content_type or "text" in content_type:
                preview = b""
                for chunk in response.iter_content(1024):
                    preview += chunk
                    if len(preview) > 2048:
                        break
                raise ProviderError("DeepSeek 返回了文本而不是音频。",
                                    preview.decode("utf-8", "replace")[:300])
            with atomic_target(output_path) as temp:
                with temp.open("wb") as out:
                    for chunk in response.iter_content(16384):
                        if cancel.is_set():
                            raise CancelledError()
                        if not chunk:
                            continue
                        out.write(chunk)
                        progress(60, "正在接收音频流…")
            if fmt == "pcm":
                rate, channels, duration = 24000, 1, output_path.stat().st_size / 48000
            else:
                try:
                    rate, channels, duration = wav_info(output_path)
                except ProviderError:
                    rate, channels, duration = 24000, 1, 0.0
        except requests.RequestException as exc:
            raise ProviderError("接收 DeepSeek 音频时连接中断。", "请检查网络后重试。", retryable=True) from exc
        finally:
            response.close()
        self._check_cancel(cancel)
        progress(96, "音频已接收")
        return AudioArtifact(output_path, self.id, request.voice_id, request.model_id,
                             fmt, rate, channels, duration, request.text,
                             metadata={"endpoint": url, "source_format": fmt})
