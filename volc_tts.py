#!/usr/bin/env python3
"""火山引擎豆包语音合成 3.0：HTTP 单向流式接口测试工具。

直接运行本文件即可使用命令行：
    python volc_tts.py "你好，欢迎使用豆包语音合成。"

也可以导入 TTSClient / TTSConfig 在自己的 Python 程序里调用。
"""

from __future__ import annotations

import argparse
import base64
import binascii
import getpass
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Sequence
from urllib.parse import quote

import requests

from voices import VOICE_BY_ID


APP_NAME = "volc-tts-test-tool"
APP_VERSION = "1.0.0"
BASE_URL = "https://voice.cn-beijing.volces.com"
MODEL_ID = "doubao-seed-tts-3.0"
DEFAULT_VOICE = "multi_female_tuanzi_v3_uranus_bigtts"
DEFAULT_LANGUAGE = "zh"
MAX_TEXT_LENGTH = 10000
FINAL_REASON = "TTS_STREAM_FINAL_REASON_CLOSED"
ENV_API_KEY = "VOLC_TTS_API_KEY"

FORMATS = ("mp3", "pcm", "ogg_opus")
SAMPLE_RATES = (8000, 16000, 22050, 24000, 32000, 44100, 48000)
BIT_RATES = (64000, 160000)
EXTENSIONS = {"mp3": ".mp3", "pcm": ".pcm", "ogg_opus": ".ogg"}


# ---------------------------------------------------------------------------
# 异常
# ---------------------------------------------------------------------------


class TTSError(Exception):
    """所有语音合成错误的基类。"""

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint


class TTSValidationError(TTSError):
    """本地参数校验失败，尚未发出网络请求。"""


class TTSCancelled(TTSError):
    """用户取消了正在进行的合成。"""


class TTSNetworkError(TTSError):
    """连接、超时或读取响应时发生网络错误。"""


class TTSProtocolError(TTSError):
    """服务端响应不符合约定的 JSONL / 音频协议。"""


class TTSAPIError(TTSError):
    """服务端返回了 HTTP 错误或流内 error 事件。"""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        error_type: str | None = None,
        code: str | None = None,
        param: str | None = None,
        request_id: str | None = None,
        hint: str = "",
    ) -> None:
        super().__init__(message, hint)
        self.status_code = status_code
        self.error_type = error_type
        self.code = code
        self.param = param
        self.request_id = request_id


def format_tts_error(exc: TTSError) -> str:
    """将异常整理成适合终端 / 对话框展示的文本（不会包含 API Key）。"""
    lines = [f"合成失败：{exc}"]
    if exc.hint:
        lines.extend(["", f"处理建议：{exc.hint}"])
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 请求配置与序列化
# ---------------------------------------------------------------------------


@dataclass
class TTSConfig:
    """一次合成请求的全部可选项，默认值与官方文档一致。"""

    text: str | None = None
    ssml: str | None = None
    voice_id: str = DEFAULT_VOICE
    model_id: str = MODEL_ID
    language_code: str = DEFAULT_LANGUAGE
    output_format: str = "mp3"
    sample_rate: int = 24000
    bit_rate: int | None = 64000
    speed: float = 1.0
    volume: float = 1.0
    pitch: int = 0
    instructions: Sequence[str] = field(default_factory=tuple)
    similarity_boost: bool = False
    fidelity_boost: bool = True
    dialect_boost: bool = False
    enable_subtitle: bool = False
    text_normalization: bool = True
    enable_markdown_filter: bool = False
    enable_inline_tag: bool = True
    max_length_to_filter_parenthesis: int = 0
    silence_duration: int = 0
    session_id: str | None = None

    def validate(self) -> None:
        """在本地检查参数，尽早给出比 HTTP 400 更清晰的提示。"""
        if self.text is not None and self.ssml is not None:
            raise TTSValidationError("text 与 ssml 互斥，不能同时提交。")
        has_text = isinstance(self.text, str) and bool(self.text.strip())
        has_ssml = isinstance(self.ssml, str) and bool(self.ssml.strip())
        if has_text == has_ssml:
            raise TTSValidationError("必须且只能提供 text 或 ssml 其中一种合成内容。")
        if has_text and len(self.text or "") > MAX_TEXT_LENGTH:
            raise TTSValidationError(
                f"文本长度为 {len(self.text or '')} 字符，超过接口上限 {MAX_TEXT_LENGTH} 字符。"
            )
        if not isinstance(self.voice_id, str) or not self.voice_id.strip():
            raise TTSValidationError("voice_id 不能为空。")
        if not isinstance(self.model_id, str) or not self.model_id.strip():
            raise TTSValidationError("model_id 不能为空。")
        if not isinstance(self.language_code, str) or not self.language_code.strip():
            raise TTSValidationError("language_code 不能为空；可使用 auto 或具体语种代码。")

        if self.output_format not in FORMATS:
            raise TTSValidationError(
                f"不支持的输出格式 {self.output_format!r}，可选：{', '.join(FORMATS)}。"
            )
        if isinstance(self.sample_rate, bool) or self.sample_rate not in SAMPLE_RATES:
            raise TTSValidationError(
                f"不支持的采样率 {self.sample_rate!r}，可选：{', '.join(map(str, SAMPLE_RATES))} Hz。"
            )
        if self.output_format == "ogg_opus" and self.sample_rate != 48000:
            raise TTSValidationError("ogg_opus 的采样率固定为 48000 Hz。")
        if self.output_format == "pcm":
            if self.bit_rate is not None:
                raise TTSValidationError("pcm 格式不支持 bit_rate，请将其设为 None（留空）。")
        else:
            if self.bit_rate not in BIT_RATES:
                raise TTSValidationError("mp3 / ogg_opus 的码率只能是 64000 或 160000 bps。")
            if (
                self.output_format == "mp3"
                and self.sample_rate == 8000
                and self.bit_rate != 64000
            ):
                raise TTSValidationError("mp3 采样率为 8000 Hz 时，码率只能是 64000 bps。")

        if not _is_finite_number(self.speed) or not 0.5 <= float(self.speed) <= 2.0:
            raise TTSValidationError("speed（语速）取值范围是 0.5–2.0。")
        if not _is_finite_number(self.volume) or not 0.5 <= float(self.volume) <= 2.0:
            raise TTSValidationError("volume（音量）取值范围是 0.5–2.0。")
        if isinstance(self.pitch, bool) or not isinstance(self.pitch, int) or not -12 <= self.pitch <= 12:
            raise TTSValidationError("pitch（音高）必须是 -12–12 之间的整数。")
        if isinstance(self.instructions, str) or not isinstance(self.instructions, (list, tuple)):
            raise TTSValidationError("instructions 必须是字符串列表。")
        for instruction in self.instructions:
            if not isinstance(instruction, str) or not instruction.strip():
                raise TTSValidationError("instructions 中的每一项都必须是非空字符串。")
        if (
            isinstance(self.max_length_to_filter_parenthesis, bool)
            or not isinstance(self.max_length_to_filter_parenthesis, int)
            or not 0 <= self.max_length_to_filter_parenthesis <= 100
        ):
            raise TTSValidationError("max_length_to_filter_parenthesis 应为 0–100 的整数。")
        if (
            isinstance(self.silence_duration, bool)
            or not isinstance(self.silence_duration, int)
            or not 0 <= self.silence_duration <= 30000
        ):
            raise TTSValidationError("silence_duration 应为 0–30000 毫秒的整数。")
        if self.session_id is not None and (
            not isinstance(self.session_id, str) or not self.session_id.strip()
        ):
            raise TTSValidationError("session_id 若提供则必须是非空字符串。")

    def to_payload(self) -> dict[str, Any]:
        """转换为请求 JSON。只发送非默认的可选项，保持请求精简。"""
        self.validate()
        payload: dict[str, Any] = {}
        if self.text is not None:
            payload["text"] = self.text
        else:
            payload["ssml"] = self.ssml
        payload["model_id"] = self.model_id
        payload["language_code"] = self.language_code

        output_format: dict[str, Any] = {
            "format": self.output_format,
            "sample_rate": self.sample_rate,
        }
        if self.output_format != "pcm":
            output_format["bit_rate"] = self.bit_rate
        payload["output_format"] = output_format

        voice_settings: dict[str, Any] = {}
        if float(self.speed) != 1.0:
            voice_settings["speed"] = float(self.speed)
        if float(self.volume) != 1.0:
            voice_settings["volume"] = float(self.volume)
        if self.pitch != 0:
            voice_settings["pitch"] = self.pitch
        if self.instructions:
            voice_settings["instructions"] = list(self.instructions)
        if self.similarity_boost:
            voice_settings["similarity_boost"] = True
        if not self.fidelity_boost:
            voice_settings["fidelity_boost"] = False
        if self.dialect_boost:
            voice_settings["dialect_boost"] = True
        if voice_settings:
            payload["voice_settings"] = voice_settings

        payload["enable_subtitle"] = bool(self.enable_subtitle)
        if not self.text_normalization:
            payload["text_normalization"] = False
        if self.enable_markdown_filter:
            payload["enable_markdown_filter"] = True
        if not self.enable_inline_tag:
            payload["enable_inline_tag"] = False
        if self.max_length_to_filter_parenthesis:
            payload["max_length_to_filter_parenthesis"] = self.max_length_to_filter_parenthesis
        if self.silence_duration:
            payload["silence_duration"] = self.silence_duration
        if self.session_id:
            payload["session_id"] = self.session_id
        return payload


def _is_finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


# ---------------------------------------------------------------------------
# JSONL 解析
# ---------------------------------------------------------------------------


def _decode_jsonl_line(line: bytes) -> dict[str, Any] | None:
    raw = line.strip()
    if not raw:
        return None
    # 官方协议是裸 JSONL；这里也兼容 SSE 风格的 "data: {...}" 以及 [DONE]。
    if raw.startswith(b"data:"):
        raw = raw[5:].strip()
        if not raw:
            return None
    if raw in (b"[DONE]", b"[done]"):
        return None
    try:
        event = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        preview = raw[:160].decode("utf-8", "replace")
        raise TTSProtocolError(f"无法解析 JSONL 事件：{exc}；内容片段：{preview!r}") from exc
    if not isinstance(event, dict):
        raise TTSProtocolError("JSONL 事件的顶层必须是 JSON 对象。")
    return event


def iter_jsonl_events(chunks: Iterable[bytes]) -> Iterator[dict[str, Any]]:
    """把任意切分的 HTTP 字节块还原成完整事件，自动处理半行与多行。

    以字节为单位寻找换行，避免多字节 UTF-8 字符被块边界截断的问题。
    """
    buffer = bytearray()
    for chunk in chunks:
        if not chunk:
            continue
        if isinstance(chunk, str):
            chunk = chunk.encode("utf-8")
        buffer.extend(chunk)
        while True:
            newline = buffer.find(b"\n")
            if newline < 0:
                break
            line = bytes(buffer[:newline])
            del buffer[: newline + 1]
            event = _decode_jsonl_line(line)
            if event is not None:
                yield event
    if buffer.strip():
        event = _decode_jsonl_line(bytes(buffer))
        if event is not None:
            yield event


# ---------------------------------------------------------------------------
# 错误映射
# ---------------------------------------------------------------------------


def _hint_for_error(status_code: int | None, code: str | None, message: str) -> str:
    lowered = (message or "").lower()
    if code == "forbidden" and (
        "volc.seedtts3" in lowered or "requested resource not granted" in lowered
    ):
        return (
            "API Key 已通过身份认证，但当前项目尚未开通或未被授权使用“语音合成大模型 3.0”"
            "（资源 ID：volc.seedtts3.default）。请打开豆包语音控制台，确认右上角项目与 API Key "
            "所属项目一致，再到「开通管理」中开通“语音合成大模型 3.0”，然后重试。"
        )
    if status_code == 401 or code in {
        "invalid_api_key",
        "missing_api_key",
        "unauthorized",
        "invalid_authorization_header",
    }:
        return (
            "API Key 缺失、无效或已停用。请到豆包语音控制台「API Key 管理」确认或重新生成密钥；"
            "这里需要豆包语音 API Key，不是方舟（ark- 开头）的 Key，也不需要填写 AppID。"
        )
    if status_code == 402 or code == "insufficient_credits":
        return "账户可用额度或资源包不足。请检查资源包余额、免费额度有效期或后付费开通状态。"
    if status_code == 403:
        return (
            "当前账号或项目无权使用该模型 / 音色。请检查 API Key 所属项目、服务开通状态，"
            "以及该音色是否属于本账号（复刻音色需要先完成注册并审核通过）。"
        )
    if status_code == 404 or code in {"voice_not_found", "model_not_found"}:
        return (
            "未找到对应的音色或模型。请从官方 Seed-TTS 3.0 音色列表选择 voice_id；"
            "复刻音色请确认音色 ID 与就绪状态。本接口不支持 1.0 / 2.0 预置音色。"
        )
    if status_code == 429 or code in {"rate_limit_exceeded", "concurrent_limit_exceeded"}:
        return "请求频率或并发数超过限制。请稍后重试，或到控制台检查 QPS / 并发额度。"
    if status_code is not None and 500 <= status_code < 600:
        return "服务端暂时异常。请稍后重试；若持续出现，请携带 request_id 联系火山引擎支持。"
    if status_code == 400 or (code and "invalid" in code):
        return (
            "请求参数不符合接口要求。请按报错中的字段（param）检查；使用 --verbose 查看请求过程，"
            "并核对音色、语种与音频格式的组合，例如 ogg_opus 必须是 48000 Hz。"
        )
    return "请根据 code、message 和 request_id 排查；也可用 --verbose 重新运行以查看事件流。"


def _make_api_error(
    status_code: int | None,
    *,
    error_type: str | None = None,
    code: str | None = None,
    detail: str = "",
    param: str | None = None,
    request_id: str | None = None,
) -> TTSAPIError:
    tags = " / ".join(part for part in (error_type, code) if part)
    label = f"HTTP {status_code}" if status_code is not None else "流式响应错误"
    prefix = f"{label} · {tags}" if tags else label
    detail = " ".join(str(detail or "").split())[:700]
    message = f"{prefix}：{detail}" if detail else prefix
    if request_id:
        message += f"（request_id={request_id}）"
    return TTSAPIError(
        message,
        status_code=status_code,
        error_type=error_type,
        code=code,
        param=param,
        request_id=request_id,
        hint=_hint_for_error(status_code, code, detail),
    )


def _error_from_payload(
    event: dict[str, Any], *, status_code: int | None, fallback_request_id: str | None = None
) -> TTSAPIError:
    error = event.get("error")
    if not isinstance(error, dict):
        error = {}
    return _make_api_error(
        status_code,
        error_type=error.get("type") or error.get("type_name"),
        code=error.get("code"),
        detail=str(error.get("message") or event.get("message") or "服务端返回 error 事件。"),
        param=error.get("param") if isinstance(error.get("param"), str) else None,
        request_id=str(error.get("request_id") or fallback_request_id)
        if (error.get("request_id") or fallback_request_id)
        else None,
    )


def _error_from_http(status_code: int, body: str | bytes | None) -> TTSAPIError:
    if isinstance(body, bytes):
        text = body.decode("utf-8", "replace")
    else:
        text = body or ""
    try:
        parsed = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        parsed = None
    if isinstance(parsed, dict):
        return _error_from_payload(parsed, status_code=status_code)
    detail = " ".join(text.split())[:700] or f"HTTP {status_code}"
    return _make_api_error(status_code, detail=detail)


# ---------------------------------------------------------------------------
# 客户端、结果与文件输出
# ---------------------------------------------------------------------------


@dataclass
class SynthesisResult:
    output_path: str
    voice_id: str
    model_id: str
    language_code: str
    audio_format: str
    sample_rate: int
    bit_rate: int | None
    audio_bytes: int
    audio_events: int
    total_events: int
    elapsed_seconds: float
    first_audio_seconds: float | None
    request_id: str
    session_id: str | None
    final_reason: str | None
    alignments: list[dict[str, Any]]
    event_counts: dict[str, int]


class TTSClient:
    """最小可用的 Seed-TTS 3.0 HTTP 单向流式客户端。

    一个实例同一时间只处理一个请求；在 GUI 中可于另一线程调用 cancel() 立即停止。
    API Key 只保存在实例内存中，不会写入日志或输出文件。
    """

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = BASE_URL,
        connect_timeout: float = 10.0,
        read_timeout: float = 90.0,
    ) -> None:
        api_key = (api_key or "").strip()
        if not api_key:
            raise TTSValidationError(
                f"缺少 API Key。请设置环境变量 {ENV_API_KEY} 后重试。"
            )
        if not _is_finite_number(connect_timeout) or connect_timeout <= 0:
            raise TTSValidationError("connect_timeout 必须是正数。")
        if not _is_finite_number(read_timeout) or read_timeout <= 0:
            raise TTSValidationError("read_timeout 必须是正数。")
        self.__api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._connect_timeout = float(connect_timeout)
        self._read_timeout = float(read_timeout)
        self._cancel_event = threading.Event()
        self._response_lock = threading.Lock()
        self._active_response: Any = None

    def __repr__(self) -> str:
        # 刻意不展示密钥。
        return f"TTSClient(base_url={self._base_url!r})"

    def endpoint(self, voice_id: str) -> str:
        return (
            f"{self._base_url}/api/v3/text-to-speech/"
            f"{quote(voice_id, safe='')}/streaming"
        )

    def cancel(self) -> None:
        """请求取消当前合成；可在其他线程调用。"""
        self._cancel_event.set()
        with self._response_lock:
            response = self._active_response
        if response is not None:
            try:
                response.close()
            except Exception:
                # 取消路径尽力关闭连接即可，真正的错误由合成线程统一处理。
                pass

    def synthesize(
        self,
        config: TTSConfig,
        output_path: str | os.PathLike[str],
        *,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> SynthesisResult:
        """发起一次流式合成，边接收边写入文件，完成后原子替换到 output_path。

        失败或取消时不留下目标音频和 .part 临时文件。字幕可通过 write_subtitles()
        把 result.alignments 另存为 JSON 与 SRT。
        """
        config.validate()
        target = Path(output_path).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(f".{target.name}.{uuid.uuid4().hex}.part")
        request_id = str(uuid.uuid4())
        payload = config.to_payload()
        headers = {
            "X-Api-Key": self.__api_key,
            "Content-Type": "application/json",
            "Accept": "text/plain",
            "X-Request-Id": request_id,
            "User-Agent": f"{APP_NAME}/{APP_VERSION}",
        }

        self._cancel_event.clear()
        response: Any = None
        started = time.perf_counter()
        first_audio_seconds: float | None = None
        counts: dict[str, int] = {}
        alignments: list[dict[str, Any]] = []
        ready_session: str | None = None
        final_reason: str | None = None
        saw_final = False
        audio_bytes = 0

        try:
            try:
                response = requests.post(
                    self.endpoint(config.voice_id),
                    headers=headers,
                    json=payload,
                    stream=True,
                    timeout=(self._connect_timeout, self._read_timeout),
                )
            except requests.RequestException as exc:
                if self._cancel_event.is_set():
                    raise TTSCancelled("已取消本次合成。") from None
                raise TTSNetworkError(
                    f"无法连接语音合成服务或等待响应超时：{type(exc).__name__}: {exc}"
                ) from exc

            with self._response_lock:
                self._active_response = response

            if self._cancel_event.is_set():
                raise TTSCancelled("已取消本次合成。")

            if response.status_code != 200:
                raise _error_from_http(response.status_code, response.content)

            try:
                with open(part, "wb") as handle:
                    for event in iter_jsonl_events(response.iter_content(chunk_size=4096)):
                        kind = event.get("event")
                        if not isinstance(kind, str) or not kind:
                            raise TTSProtocolError("JSONL 事件缺少顶层 event 字段。")
                        counts[kind] = counts.get(kind, 0) + 1
                        if on_event is not None:
                            on_event(event)

                        if kind == "error":
                            raise _error_from_payload(
                                event, status_code=None, fallback_request_id=request_id
                            )
                        if kind == "ready":
                            if isinstance(event.get("session_id"), str):
                                ready_session = event["session_id"]
                        elif kind == "audio":
                            encoded = event.get("audio")
                            if not isinstance(encoded, str):
                                raise TTSProtocolError("audio 事件缺少字符串类型的 audio 字段。")
                            try:
                                piece = base64.b64decode(encoded, validate=True)
                            except (binascii.Error, ValueError) as exc:
                                raise TTSProtocolError(
                                    f"audio 事件的 base64 数据无效：{exc}"
                                ) from exc
                            if piece:
                                if first_audio_seconds is None:
                                    first_audio_seconds = time.perf_counter() - started
                                handle.write(piece)
                                audio_bytes += len(piece)
                        elif kind == "alignment":
                            words = event.get("words")
                            if not isinstance(words, list):
                                raise TTSProtocolError("alignment 事件的 words 必须是数组。")
                            alignments.append(event)
                        elif kind == "final":
                            if event.get("is_final") is True:
                                saw_final = True
                                final_reason = (
                                    event.get("reason")
                                    if isinstance(event.get("reason"), str)
                                    else None
                                )
                        # 未知事件类型被保留在 counts 中并忽略，便于服务端向前兼容。

                        if saw_final:
                            break
            except (requests.RequestException, OSError) as exc:
                if self._cancel_event.is_set():
                    raise TTSCancelled("已取消本次合成。") from None
                raise TTSNetworkError(
                    f"读取流式响应时网络中断：{type(exc).__name__}: {exc}"
                ) from exc

            if self._cancel_event.is_set():
                raise TTSCancelled("已取消本次合成。")
            if not saw_final:
                raise TTSProtocolError(
                    "响应流在收到 is_final=true 的 final 事件前结束，音频不完整，未保存。"
                )
            if audio_bytes <= 0:
                raise TTSProtocolError("服务端结束了合成，但没有返回任何音频字节。")

            os.replace(part, target)
        finally:
            with self._response_lock:
                self._active_response = None
            if response is not None:
                try:
                    response.close()
                except Exception:
                    pass
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass

        elapsed = time.perf_counter() - started
        return SynthesisResult(
            output_path=str(target),
            voice_id=config.voice_id,
            model_id=config.model_id,
            language_code=config.language_code,
            audio_format=config.output_format,
            sample_rate=config.sample_rate,
            bit_rate=config.bit_rate,
            audio_bytes=audio_bytes,
            audio_events=counts.get("audio", 0),
            total_events=sum(counts.values()),
            elapsed_seconds=elapsed,
            first_audio_seconds=first_audio_seconds,
            request_id=request_id,
            session_id=ready_session,
            final_reason=final_reason,
            alignments=alignments,
            event_counts=counts,
        )


def make_output_path(
    directory: str | os.PathLike[str],
    voice_id: str,
    audio_format: str,
    *,
    now: datetime | None = None,
) -> Path:
    """生成不会覆盖旧文件的输出路径，如 output/tts_20270101_102500_tuanzi_a1b2c3.mp3。"""
    if audio_format not in EXTENSIONS:
        raise TTSValidationError(f"不支持的输出格式：{audio_format!r}")
    folder = Path(directory).expanduser()
    safe_voice = re.sub(r"[^A-Za-z0-9_-]+", "_", voice_id or "").strip("_")[:28] or "voice"
    stamp = (now or datetime.now()).strftime("%Y%m%d_%H%M%S")
    for _ in range(20):
        candidate = folder / (
            f"tts_{stamp}_{safe_voice}_{uuid.uuid4().hex[:6]}{EXTENSIONS[audio_format]}"
        )
        if not candidate.exists():
            return candidate
    raise TTSValidationError("无法生成唯一的输出文件名，请稍后重试。")


def _atomic_write_text(path: Path, text: str, encoding: str) -> None:
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with open(tmp, "w", encoding=encoding, newline="") as handle:
            handle.write(text)
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def format_srt_timestamp(seconds: float) -> str:
    """把秒转换为 SRT 的 HH:MM:SS,mmm 格式。"""
    total_ms = max(0, int(round(float(seconds) * 1000)))
    hours, remainder = divmod(total_ms, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def build_srt(alignments: Iterable[dict[str, Any]]) -> str:
    """每个 alignment 片段生成一条字幕；时间取该片段首词开始、末词结束。"""
    cues: list[str] = []
    for segment in alignments:
        if not isinstance(segment, dict):
            continue
        words = segment.get("words")
        if not isinstance(words, list) or not words:
            continue
        timed = [
            word
            for word in words
            if isinstance(word, dict)
            and _is_finite_number(word.get("startTime"))
            and _is_finite_number(word.get("endTime"))
        ]
        if not timed:
            continue
        start = max(0.0, float(timed[0]["startTime"]))
        end = max(start, float(timed[-1]["endTime"]))
        text = segment.get("text")
        if not isinstance(text, str) or not text.strip():
            text = "".join(
                str(word.get("word", "")) for word in timed if isinstance(word, dict)
            )
        text = text.strip()
        if not text:
            continue
        cues.append(
            f"{len(cues) + 1}\n"
            f"{format_srt_timestamp(start)} --> {format_srt_timestamp(end)}\n"
            f"{text}\n"
        )
    return "\n".join(cues) + ("\n" if cues else "")


def write_subtitles(
    result: SynthesisResult, output_path: str | os.PathLike[str] | None = None
) -> list[Path]:
    """把字幕事件写为 {stem}_subtitles.json 和 {stem}_subtitles.srt。

    没有 alignment 事件时不创建文件，返回空列表。JSON 保留服务端原始字段，
    SRT 每个 alignment 片段生成一条字幕（时间为片段首词起点到末词终点）。
    """
    if not result.alignments:
        return []
    audio_path = Path(output_path or result.output_path)
    json_path = audio_path.with_name(f"{audio_path.stem}_subtitles.json")
    srt_path = audio_path.with_name(f"{audio_path.stem}_subtitles.srt")
    document = {
        "format": "volcengine-seed-tts3-alignment-v1",
        "voice_id": result.voice_id,
        "model_id": result.model_id,
        "language_code": result.language_code,
        "segments": result.alignments,
    }
    _atomic_write_text(
        json_path,
        json.dumps(document, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    written = [json_path]
    srt_text = build_srt(result.alignments)
    if srt_text:
        _atomic_write_text(srt_path, srt_text, encoding="utf-8-sig")
        written.append(srt_path)
    return written


def play_audio(
    audio_path: str | os.PathLike[str], audio_format: str, sample_rate: int
) -> subprocess.Popen[bytes] | None:
    """优先用 ffplay 播放（PCM 会按 16-bit 单声道解码），否则交给系统默认程序。"""
    path = Path(audio_path)
    if not path.is_file():
        raise TTSError(f"找不到要播放的音频文件：{path}")
    ffplay = shutil.which("ffplay")
    if ffplay:
        command = [
            ffplay,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nodisp",
            "-autoexit",
        ]
        if audio_format == "pcm":
            # 官方文档未注明 PCM 位深与声道数，本工具按 TTS 常见的 s16le / 单声道播放。
            command += ["-f", "s16le", "-ar", str(int(sample_rate)), "-ac", "1"]
        command.append(str(path))
        return subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    if os.name == "nt":
        os.startfile(str(path))  # type: ignore[attr-defined]
        return None
    opener = "open" if sys.platform == "darwin" else "xdg-open"
    return subprocess.Popen(
        [opener, str(path)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


# ---------------------------------------------------------------------------
# 命令行
# ---------------------------------------------------------------------------


def get_api_key() -> str:
    """读取环境变量；缺失时在交互终端用隐藏输入提示。"""
    key = os.environ.get(ENV_API_KEY, "").strip()
    if key:
        return key
    if sys.stdin.isatty():
        try:
            key = getpass.getpass(
                f"请输入豆包语音 API Key（输入不回显，也可先设置 {ENV_API_KEY}）："
            ).strip()
        except (EOFError, KeyboardInterrupt):
            key = ""
    if not key:
        raise TTSValidationError(
            f"缺少 API Key。请先设置环境变量 {ENV_API_KEY}，再重新运行。"
        )
    return key


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="volc_tts.py",
        description="火山引擎豆包语音合成 3.0 · HTTP 单向流式接口测试工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python volc_tts.py \"你好，欢迎使用豆包语音合成。\"\n"
            "  python volc_tts.py -f script.txt --subtitle --play\n"
            "  python volc_tts.py -f script.txt -o out.mp3 --voice multi_male_taocheng_v3_uranus_bigtts\n"
            "  python volc_tts.py --ssml-file speech.ssml --format ogg_opus\n\n"
            f"API Key 从环境变量 {ENV_API_KEY} 读取，不会写入输出文件。\n"
            "图形界面：python tts_gui.py"
        ),
    )
    parser.add_argument(
        "-V", "--version", action="version", version=f"%(prog)s {APP_VERSION}"
    )
    parser.add_argument("text", nargs="*", help="待合成文本（多个词会以空格连接）")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("-f", "--text-file", type=Path, help="从 UTF-8 文本文件读取正文")
    source.add_argument("--ssml", help="直接提交完整 SSML 文本（与 --text 互斥）")
    source.add_argument("--ssml-file", type=Path, help="从 UTF-8 文件读取完整 SSML")
    parser.add_argument(
        "-o", "--output", type=Path, help="输出音频路径；省略则自动保存到 output/"
    )
    parser.add_argument("--overwrite", action="store_true", help="允许覆盖已存在的输出文件")
    parser.add_argument(
        "--voice",
        default=os.environ.get("VOLC_TTS_VOICE_ID", DEFAULT_VOICE),
        help="音色 ID（Seed-TTS 3.0 音色，不是音色名称）",
    )
    parser.add_argument(
        "--model",
        default=os.environ.get("VOLC_TTS_MODEL_ID", MODEL_ID),
        help=f"模型 ID，默认 {MODEL_ID}",
    )
    parser.add_argument(
        "--language",
        default=os.environ.get("VOLC_TTS_LANGUAGE", DEFAULT_LANGUAGE),
        help="语种 / 方言代码：zh、en、yue、zh-CN-x-sichuan、auto 等",
    )
    parser.add_argument(
        "--format",
        choices=FORMATS,
        default=os.environ.get("VOLC_TTS_FORMAT", "mp3"),
        help="音频格式，默认 mp3",
    )
    parser.add_argument(
        "--sample-rate", type=int, default=None, help="采样率 Hz；ogg_opus 固定 48000，其余默认 24000"
    )
    parser.add_argument(
        "--bit-rate", type=int, default=None, help="码率 64000 或 160000；pcm 留空"
    )
    parser.add_argument("--speed", type=float, default=1.0, help="语速 0.5–2.0，默认 1.0")
    parser.add_argument("--volume", type=float, default=1.0, help="音量 0.5–2.0，默认 1.0")
    parser.add_argument("--pitch", type=int, default=0, help="音高 -12–12，默认 0")
    parser.add_argument(
        "--instruction",
        action="append",
        default=[],
        metavar="TEXT",
        help="表达指令，可重复传入，如 --instruction \"温柔自然\"",
    )
    parser.add_argument("--subtitle", action="store_true", help="请求字词级字幕并保存 JSON + SRT")
    parser.add_argument(
        "--no-text-normalization", action="store_true", help="关闭数字、日期等文本归一化"
    )
    parser.add_argument("--markdown", action="store_true", help="开启 Markdown / LaTeX 解析")
    parser.add_argument(
        "--no-inline-tag", action="store_true", help="关闭 [laughs] 等语音标签解析"
    )
    parser.add_argument(
        "--similarity-boost", action="store_true", help="开启相似度增强（仅复刻音色）"
    )
    parser.add_argument(
        "--fast-first-packet",
        action="store_true",
        help="将 fidelity_boost 设为 false，优先缩短首包等待",
    )
    parser.add_argument(
        "--dialect-boost", action="store_true", help="依据第一条指令增强方言表现"
    )
    parser.add_argument(
        "--silence-duration", type=int, default=0, help="整段末尾追加静音，0–30000 毫秒"
    )
    parser.add_argument("--session-id", default=None, help="多轮串行合成的上下文标识")
    parser.add_argument(
        "--max-parenthesis",
        type=int,
        default=0,
        help="过滤不超过该长度的括号内文字，0–100，0 表示不过滤",
    )
    parser.add_argument(
        "--timeout", type=float, default=90.0, help="读取响应超时秒数，默认 90"
    )
    parser.add_argument("--play", action="store_true", help="合成后尝试立即播放")
    parser.add_argument("--verbose", action="store_true", help="逐条打印服务器返回的事件")
    return parser


def _read_utf8_file(path: Path, label: str) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except FileNotFoundError as exc:
        raise TTSValidationError(f"{label}不存在：{path}") from exc
    except UnicodeDecodeError as exc:
        raise TTSValidationError(f"{label}不是有效的 UTF-8 文本：{path}（{exc}）") from exc
    except OSError as exc:
        raise TTSValidationError(f"无法读取{label}：{path}（{exc}）") from exc


def _print_verbose_event(event: dict[str, Any]) -> None:
    kind = event.get("event")
    if kind == "audio":
        encoded = event.get("audio", "")
        approx = len(encoded) * 3 // 4 if isinstance(encoded, str) else 0
        print(f"  [audio] 收到音频片段，约 {approx} 字节（base64）", flush=True)
    elif kind == "alignment":
        words = event.get("words")
        count = len(words) if isinstance(words, list) else 0
        preview = str(event.get("text", "")).replace("\n", " ")[:36]
        print(f"  [alignment] {count} 个字词 · {preview}", flush=True)
    elif kind == "ready":
        print(f"  [ready] 会话就绪 · session_id={event.get('session_id', '')}", flush=True)
    elif kind == "final":
        print(
            f"  [final] is_final={event.get('is_final')} · reason={event.get('reason', '')}",
            flush=True,
        )
    elif kind == "error":
        error = event.get("error") if isinstance(event.get("error"), dict) else {}
        print(
            f"  [error] {error.get('type', '')} / {error.get('code', '')}："
            f"{error.get('message', '')}",
            flush=True,
        )
    else:
        print(f"  [{kind}] 收到事件", flush=True)


def _human_size(byte_count: int) -> str:
    size = float(byte_count)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{int(size)} {unit}" if unit == "B" else f"{size:.2f} {unit}"
        size /= 1024
    return f"{byte_count} B"


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.text and args.text_file:
        parser.error("位置参数 text 不能与 --text-file 同时使用。")
    if args.text and args.ssml:
        parser.error("位置参数 text 不能与 --ssml 同时使用。")
    if args.text and args.ssml_file:
        parser.error("位置参数 text 不能与 --ssml-file 同时使用。")

    text: str | None = None
    ssml: str | None = None
    if args.ssml is not None:
        ssml = args.ssml
    elif args.ssml_file is not None:
        ssml = _read_utf8_file(args.ssml_file, "SSML 文件")
    elif args.text_file is not None:
        text = _read_utf8_file(args.text_file, "文本文件")
    elif args.text:
        text = " ".join(args.text)
    else:
        parser.error("请提供待合成文本、--text-file、--ssml 或 --ssml-file；使用 -h 查看帮助。")

    audio_format = args.format
    sample_rate = (
        args.sample_rate
        if args.sample_rate is not None
        else (48000 if audio_format == "ogg_opus" else 24000)
    )
    bit_rate: int | None
    if audio_format == "pcm":
        bit_rate = None
    else:
        bit_rate = args.bit_rate if args.bit_rate is not None else 64000

    config = TTSConfig(
        text=text,
        ssml=ssml,
        voice_id=args.voice,
        model_id=args.model,
        language_code=args.language,
        output_format=audio_format,
        sample_rate=sample_rate,
        bit_rate=bit_rate,
        speed=args.speed,
        volume=args.volume,
        pitch=args.pitch,
        instructions=tuple(args.instruction),
        similarity_boost=args.similarity_boost,
        fidelity_boost=not args.fast_first_packet,
        dialect_boost=args.dialect_boost,
        enable_subtitle=args.subtitle,
        text_normalization=not args.no_text_normalization,
        enable_markdown_filter=args.markdown,
        enable_inline_tag=not args.no_inline_tag,
        max_length_to_filter_parenthesis=args.max_parenthesis,
        silence_duration=args.silence_duration,
        session_id=args.session_id,
    )

    client: TTSClient | None = None
    try:
        config.validate()
        api_key = get_api_key()
        output: Path
        if args.output is not None:
            output = args.output.expanduser()
            if output.exists() and not args.overwrite:
                raise TTSValidationError(
                    f"输出文件已存在：{output}。请换一个路径，或加 --overwrite。"
                )
            expected_ext = EXTENSIONS[audio_format]
            if output.suffix.lower() != expected_ext:
                print(
                    f"提示：输出后缀 {output.suffix or '(无)'} 与 {audio_format} 格式的建议后缀 "
                    f"{expected_ext} 不同，仍按 {audio_format} 写入。",
                    file=sys.stderr,
                )
        else:
            output_dir = Path(
                os.environ.get("VOLC_TTS_OUTPUT_DIR", "output")
            ).expanduser()
            output = make_output_path(output_dir, config.voice_id, audio_format)

        client = TTSClient(api_key, read_timeout=args.timeout)
        if not args.verbose:
            print(
                f"正在请求 Seed-TTS 3.0（HTTP 流式）… 音色 {config.voice_id}",
                flush=True,
            )
        result = client.synthesize(
            config,
            output,
            on_event=_print_verbose_event if args.verbose else None,
        )
    except TTSError as exc:
        print(format_tts_error(exc), file=sys.stderr)
        return 2 if isinstance(exc, TTSValidationError) else 1
    except KeyboardInterrupt:
        print("\n已取消本次合成。", file=sys.stderr)
        return 130
    except OSError as exc:
        print(f"文件操作失败：{exc}", file=sys.stderr)
        return 2

    subtitle_files: list[Path] = []
    subtitle_warning: str | None = None
    if result.alignments:
        try:
            subtitle_files = write_subtitles(result)
        except OSError as exc:
            subtitle_warning = f"音频已保存，但字幕文件写入失败：{exc}"

    first_audio = (
        f"{result.first_audio_seconds:.2f} s" if result.first_audio_seconds is not None else "—"
    )
    print("合成成功")
    print(f"音频文件：{result.output_path}")
    format_line = f"{result.audio_format} / {result.sample_rate} Hz"
    if result.bit_rate is not None:
        format_line += f" / {result.bit_rate} bps"
    print(f"输出格式：{format_line}")
    print(
        f"流式统计：{result.audio_events} 个音频事件，共 {_human_size(result.audio_bytes)}；"
        f"总耗时 {result.elapsed_seconds:.2f} s，首包音频 {first_audio}"
    )
    print(f"request_id：{result.request_id}")
    if result.session_id:
        print(f"session_id：{result.session_id}")
    if subtitle_files:
        print("字幕文件：" + "、".join(str(path) for path in subtitle_files))
    elif config.enable_subtitle:
        print("字幕：服务端未返回 alignment 事件（当前语种 / 设置可能不支持字幕时间戳）。")
    if result.final_reason and result.final_reason != FINAL_REASON:
        print(f"提示：final.reason 为 {result.final_reason}，与常见的 {FINAL_REASON} 不同。")
    if subtitle_warning:
        print(f"警告：{subtitle_warning}", file=sys.stderr)

    if args.play:
        try:
            play_audio(result.output_path, result.audio_format, result.sample_rate)
            print("已开始播放；若没有声音，请检查系统音频输出。")
        except (TTSError, OSError) as exc:
            print(f"无法自动播放：{exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

