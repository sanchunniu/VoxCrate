"""Baidu AI Cloud TTS: synchronous, long-text async tasks and WebSocket streaming."""

from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests

from ..audio import atomic_target, audio_duration, wav_info
from ..base import TTSProvider
from ..models import (AudioArtifact, CancelledError, CredentialField, ModelSpec,
                      OptionSpec, ProviderError, SynthesisRequest, VoiceSpec)


_VOICE_GROUPS: dict[str, list[tuple[str, str, str]]] = {
    "基础音库": [("0", "度小美", "女"), ("1", "度小宇", "男"), ("3", "度逍遥（基础）", "男"), ("4", "度丫丫", "女")],
    "精品音库": [("5003", "度逍遥（精品）", "男"), ("5118", "度小鹿", "女"), ("106", "度博文", "男"),
             ("110", "度小童", "男"), ("111", "度小萌", "女"), ("103", "度米朵", "女"), ("5", "度小娇", "女")],
    "臻品音库": [("4003", "度逍遥（臻品）", "男"), ("4106", "度博文", "男"), ("4115", "度小贤", "男"),
             ("4119", "度小鹿", "女"), ("4105", "度灵儿", "女"), ("4117", "度小乔", "女"),
             ("4100", "度小雯", "女"), ("4103", "度米朵", "女"), ("4144", "度姗姗", "女"),
             ("4278", "度小贝", "女"), ("4143", "度清风", "男"), ("4140", "度小新", "男"),
             ("4129", "度小彦", "男"), ("4149", "度星河", "男"), ("4254", "度小清", "女"),
             ("4206", "度博文（资讯）", "男"), ("4226", "南方", "男")],
    "大模型 / 特色发音人": [("4189", "度涵竹", "女"), ("4194", "度嫣然", "女"), ("4193", "度泽言", "男"),
                      ("4195", "度怀安", "男"), ("4196", "度清影", "女"), ("4197", "度沁遥", "女"),
                      ("20100", "度小粤（粤语）", "女"), ("20101", "度晓芸", "女"), ("4257", "四川小哥", "男"),
                      ("4132", "度阿闽", "男"), ("4139", "度小蓉", "女"), ("5977", "台媒女声", "女"),
                      ("4007", "度小台", "女"), ("4150", "度湘玉（湖南话）", "女"), ("4134", "度阿锦", "男"),
                      ("4172", "度筱林", "女"), ("6543", "度雨萌", "女"), ("6644", "度书宁", "女"),
                      ("4148", "度小夏", "女")],
}

_SHORT_OPTIONS = (
    OptionSpec("format", "输出格式", "select", "wav",
               (("wav", "WAV · 可分段合并"), ("mp3", "MP3"), ("pcm", "PCM · 原始音频"))),
    OptionSpec("sample_rate", "采样率", "select", 16000,
               ((16000, "16 kHz"), (24000, "24 kHz"), (8000, "8 kHz · 仅 PCM")),
               help="MP3 / WAV 仅支持 16 kHz 或 24 kHz；8 kHz 仅用于 PCM。"),
    OptionSpec("lang", "语言", "select", "zh", (("zh", "中文 / 中英混合"), ("en", "英语（部分音色）"))),
    OptionSpec("speed", "语速", "float", 1.0, minimum=0.5, maximum=2.0, step=0.05),
    OptionSpec("pitch", "音调", "float", 0.0, minimum=-12.0, maximum=12.0, step=0.5,
               help="单位为半音；0 为原调。"),
    OptionSpec("volume", "音量", "float", 1.0, minimum=0.5, maximum=2.0, step=0.05),
    OptionSpec("emotion", "情感风格（可选）", "text", "",
               help="仅部分大模型音色支持；留空为默认风格，取值以百度音色列表为准。"),
)

_LONG_OPTIONS = (
    OptionSpec("format", "输出格式", "select", "mp3",
               (("mp3", "MP3"), ("wav", "WAV"), ("pcm", "PCM · 原始音频"))),
    OptionSpec("sample_rate", "采样率", "select", 16000,
               ((16000, "16 kHz"), (48000, "48 kHz · MP3 / WAV"), (8000, "8 kHz · 仅 PCM")),
               help="MP3 支持 16/48 kHz，WAV 为 16 kHz，PCM 支持 8/16 kHz；不匹配时会自动规范。"),
    OptionSpec("speed", "语速", "int", 5, minimum=0, maximum=15, step=1),
    OptionSpec("pitch", "音调", "int", 5, minimum=0, maximum=15, step=1),
    OptionSpec("volume", "音量", "int", 5, minimum=0, maximum=15, step=1,
               help="基础音库 0–9，精品及其他音库 0–15；5 为默认。"),
)

_STREAM_OPTIONS = (
    OptionSpec("format", "输出格式", "select", "mp3", (("mp3", "MP3"), ("pcm", "PCM · 原始音频"))),
    OptionSpec("sample_rate", "采样率", "select", 16000,
               ((16000, "16 kHz"), (24000, "24 kHz"), (8000, "8 kHz · 仅 PCM"))),
    OptionSpec("speed", "语速", "int", 5, minimum=0, maximum=15, step=1),
    OptionSpec("pitch", "音调", "int", 5, minimum=0, maximum=15, step=1),
    OptionSpec("volume", "音量", "int", 5, minimum=0, maximum=15, step=1,
               help="基础音库 0–9，其他音库 0–15。"),
)


def _http_detail(response: requests.Response) -> tuple[str, str]:
    raw = response.content[:8192]
    detail = raw.decode("utf-8", "replace")[:300]
    code = ""
    try:
        data = json.loads(detail)
        if isinstance(data, dict):
            detail = str(data.get("error_msg") or data.get("message") or data.get("error_description") or detail)
            code = str(data.get("error_code") or data.get("code") or data.get("error") or "")
    except (ValueError, AttributeError):
        pass
    return detail, code


def _hint_for(code: str, status: int | None = None) -> str:
    if code in ("100020", "110", "111") or status in (400, 401):
        return "请到设置核对百度智能云 API Key、Secret Key 以及语音合成服务的开通状态。"
    if code in ("17", "18", "19", "276001") or status == 429:
        return "可能是并发或额度限制，请稍后重试并在控制台检查配额。"
    if status == 403:
        return "请在百度智能云控制台确认该语音接口已开通并有调用额度。"
    return ""


def _j(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class BaiduProvider(TTSProvider):
    id = "baidu"
    name = "百度智能云 · 语音合成"
    description = "百度语音三种在线合成方式：同步适合短句，长文本异步适合课文与讲稿，流式适合边生成边接收的段落。"
    docs_url = "https://cloud.baidu.com/doc/SPEECH/s/ulbxh8rbu"
    endpoint = "https://aip.baidubce.com/rest/2.0/speech/publiccloudspeech/v1/tts"
    long_create_endpoint = "https://aip.baidubce.com/rpc/2.0/tts/v1/create"
    long_query_endpoint = "https://aip.baidubce.com/rpc/2.0/tts/v1/query"
    token_endpoint = "https://aip.baidubce.com/oauth/2.0/token"
    stream_endpoint = "wss://aip.baidubce.com/ws/2.0/speech/publiccloudspeech/v1/tts"
    credential_fields = (
        CredentialField("api_key", "API Key", True, "百度智能云语音应用的 API Key",
                        "BAIDU_TTS_API_KEY", "同步与流式接口使用 API Key；长文本还需要 Secret Key。"),
        CredentialField("secret_key", "Secret Key", True, "长文本任务换取 access_token（可选）",
                        "BAIDU_TTS_SECRET_KEY", "仅“长文本异步”模式需要，用于换取临时 access_token。", True),
    )
    option_specs = _SHORT_OPTIONS

    def __init__(self) -> None:
        self._token_lock = threading.Lock()
        self._tokens: dict[str, tuple[str, float]] = {}

    def models(self) -> tuple[ModelSpec, ...]:
        return (
            ModelSpec("baidu-sync", "同步语音合成",
                      "短文本同步接口 · 单次建议 ≤ 110 GBK 字节（约 50 个汉字）",
                      max_chars=55, max_bytes=110, encoding="gbk",
                      default_format="wav", formats=("wav", "mp3", "pcm"),
                      sample_rates=(8000, 16000, 24000), default_sample_rate=16000,
                      option_specs=_SHORT_OPTIONS),
            ModelSpec("baidu-long", "长文本在线合成",
                      "异步任务 · 一次最多 10 万字符，多段之间自动插入约 1 秒间隔",
                      max_chars=100000, encoding="utf-8",
                      default_format="mp3", formats=("mp3", "wav", "pcm"),
                      sample_rates=(8000, 16000, 48000), default_sample_rate=16000,
                      option_specs=_LONG_OPTIONS),
            ModelSpec("baidu-stream", "流式文本在线合成",
                      "WebSocket 流式接收 · 建议单段 ≤ 1000 字 / 2000 GBK 字节，较长文本自动分段",
                      max_chars=1000, max_bytes=2000, encoding="gbk",
                      default_format="mp3", formats=("mp3", "pcm"),
                      sample_rates=(8000, 16000, 24000), default_sample_rate=16000,
                      option_specs=_STREAM_OPTIONS),
        )

    def voices(self) -> tuple[VoiceSpec, ...]:
        items = []
        for group, voices in _VOICE_GROUPS.items():
            for voice_id, name, gender in voices:
                items.append(VoiceSpec(
                    voice_id, name, "zh-CN", gender,
                    f"{group} · 音色参考编号 {voice_id}；实际可用音色与授权以百度智能云控制台为准。",
                    (group,), source="百度官方音色列表（实际授权以控制台为准）",
                ))
        return tuple(items)

    def validate_request(self, request: SynthesisRequest) -> ModelSpec:
        model = super().validate_request(request)
        opts = {**self._defaults(model), **request.options}
        fmt = str(opts.get("format") or model.default_format).lower()
        rate = int(opts.get("sample_rate") or model.default_sample_rate or 16000)
        if model.id == "baidu-sync":
            if fmt in ("wav", "mp3") and rate == 8000:
                raise ProviderError("百度同步接口的 MP3 / WAV 不支持 8 kHz。",
                                    "请改为 16 kHz / 24 kHz，或选择 PCM。")
        elif model.id == "baidu-stream" and fmt not in ("mp3", "pcm"):
            raise ProviderError("百度流式接口仅开放 MP3 与 PCM 输出。")
        elif model.id == "baidu-long":
            self._long_format(fmt, rate)
            if int(opts.get("speed", 5)) not in range(16) or int(opts.get("pitch", 5)) not in range(16):
                raise ProviderError("长文本语速和音调须为 0–15 的整数。")
            if int(opts.get("volume", 5)) not in range(16):
                raise ProviderError("长文本音量须为 0–15 的整数。")
        return model

    @staticmethod
    def _long_format(fmt: str, rate: int) -> str:
        if fmt == "mp3" and rate in (16000, 48000):
            return f"mp3-{rate // 1000}k"
        if fmt == "wav" and rate in (16000, 48000):
            return "wav"
        if fmt == "pcm" and rate in (8000, 16000):
            return f"pcm-{rate // 1000}k"
        if fmt == "mp3":
            raise ProviderError("百度长文本 MP3 仅支持 16 kHz 或 48 kHz 采样率。", "请在合成细节中调整采样率。")
        if fmt == "pcm":
            raise ProviderError("百度长文本 PCM 仅支持 8 kHz 或 16 kHz 采样率。", "请在合成细节中调整采样率。")
        raise ProviderError(f"百度长文本不支持 {fmt.upper()} 输出。", "请选择 MP3、WAV 或 PCM。")

    def _synthesize_once(self, request: SynthesisRequest, output_path: Path,
                         credentials: dict[str, str], progress, cancel: threading.Event) -> AudioArtifact:
        self._check_cancel(cancel)
        if request.model_id == "baidu-long":
            return self._synthesize_long(request, output_path, credentials, progress, cancel)
        if request.model_id == "baidu-stream":
            return self._synthesize_stream(request, output_path, credentials, progress, cancel)
        return self._synthesize_sync(request, output_path, credentials, progress, cancel)

    def _synthesize_sync(self, request: SynthesisRequest, output_path: Path,
                         credentials: dict[str, str], progress, cancel: threading.Event) -> AudioArtifact:
        api_key = self._require(credentials, "api_key", "百度智能云 API Key")
        options: dict[str, Any] = {**self._defaults(self.get_model(request.model_id)), **request.options}
        fmt = str(options["format"]).lower()
        rate = int(options["sample_rate"])
        payload: dict[str, Any] = {
            "text": request.text, "voice": str(request.voice_id), "lang": str(options["lang"]),
            "format": fmt, "sample_rate": rate, "speed": float(options["speed"]),
            "pitch": float(options["pitch"]), "volume": float(options["volume"]),
        }
        emotion = str(options.get("emotion") or "").strip()
        if emotion:
            payload["emotion"] = emotion
        params = {"sn": uuid.uuid4().hex}
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        progress(6, "正在连接百度同步语音合成…")
        try:
            with requests.post(self.endpoint, params=params, headers=headers, json=payload,
                               stream=True, timeout=(10, 90)) as response:
                content_type = response.headers.get("Content-Type", "").lower()
                if response.status_code != 200 or "json" in content_type:
                    detail, code = _http_detail(response)
                    raise ProviderError(
                        f"百度同步语音接口错误（HTTP {response.status_code}）" + (f"：{detail}" if detail else ""),
                        _hint_for(code, response.status_code), code=code, status=response.status_code,
                        retryable=response.status_code in (429, 500, 502, 503, 504),
                    )
                with atomic_target(output_path) as temp:
                    with temp.open("wb") as out:
                        for chunk in response.iter_content(16384):
                            if cancel.is_set():
                                raise CancelledError()
                            if chunk:
                                out.write(chunk)
                            progress(65, "正在接收百度同步语音音频…")
            if fmt == "pcm":
                channels, duration = 1, output_path.stat().st_size / (rate * 2)
            elif fmt == "wav":
                rate, channels, duration = wav_info(output_path)
            else:
                channels, duration = 1, audio_duration(output_path)
        except requests.RequestException as exc:
            raise ProviderError("连接百度同步语音服务失败。", "请检查网络连接后重试。", retryable=True) from exc
        self._check_cancel(cancel)
        progress(96, "百度同步语音音频已接收")
        return AudioArtifact(output_path, self.id, request.voice_id, request.model_id,
                             fmt, rate, channels, duration, request.text,
                             metadata={"mode": "sync", "sn": params["sn"], "source_format": fmt})

    def _access_token(self, credentials: dict[str, str], cancel: threading.Event) -> str:
        api_key = self._require(credentials, "api_key", "百度智能云 API Key")
        secret_key = self._require(credentials, "secret_key", "百度智能云 Secret Key（长文本必填）")
        cache_key = hashlib.sha256(f"{api_key}\0{secret_key}".encode("utf-8")).hexdigest()
        with self._token_lock:
            cached = self._tokens.get(cache_key)
            if cached and cached[1] > time.time():
                return cached[0]
        self._check_cancel(cancel)
        try:
            with requests.post(self.token_endpoint, params={
                "grant_type": "client_credentials", "client_id": api_key, "client_secret": secret_key,
            }, timeout=(10, 30)) as response:
                if response.status_code != 200:
                    detail, _ = _http_detail(response)
                    raise ProviderError(f"百度长文本鉴权失败（HTTP {response.status_code}）。",
                                        "请核对 API Key 与 Secret Key。" + (f" {detail}" if detail else ""))
                try:
                    data = response.json()
                except ValueError as exc:
                    raise ProviderError("百度长文本鉴权返回了无法识别的内容。") from exc
        except requests.RequestException as exc:
            # Never surface exc text: it could contain the client_secret URL parameter.
            raise ProviderError("无法连接百度鉴权服务。", "请检查网络连接后重试。", retryable=True) from exc
        token = str(data.get("access_token") or "")
        if not token:
            detail = str(data.get("error_description") or data.get("error_msg") or "未返回 access_token")
            raise ProviderError("百度长文本鉴权失败。", detail[:260])
        try:
            expires = max(60.0, float(data.get("expires_in") or 3600))
        except (TypeError, ValueError):
            expires = 3600.0
        with self._token_lock:
            self._tokens[cache_key] = (token, time.time() + expires - 60)
        return token

    def _long_error(self, data: dict[str, Any], context: str) -> None:
        detail = str(data.get("error_msg") or data.get("message") or "")
        code = str(data.get("error_code") or data.get("code") or "")
        if detail or code:
            raise ProviderError(f"百度长文本{context}失败" + (f"（{code}）" if code else "") + (f"：{detail}" if detail else ""),
                                _hint_for(code), code=code)

    def _post_long_json(self, url: str, token: str, payload: dict[str, Any], context: str,
                        cancel: threading.Event, timeout: int = 60) -> dict[str, Any]:
        self._check_cancel(cancel)
        try:
            with requests.post(url, params={"access_token": token}, json=payload,
                               timeout=(10, timeout)) as response:
                if response.status_code != 200:
                    detail, code = _http_detail(response)
                    raise ProviderError(f"百度长文本{context}失败（HTTP {response.status_code}）" + (f"：{detail}" if detail else ""),
                                        _hint_for(code, response.status_code), code=code, status=response.status_code)
                try:
                    data = response.json()
                except ValueError as exc:
                    raise ProviderError(f"百度长文本{context}返回了无法识别的内容。") from exc
        except requests.RequestException as exc:
            raise ProviderError(f"连接百度长文本服务失败（{context}）。", "请检查网络连接后重试。", retryable=True) from exc
        if not isinstance(data, dict):
            raise ProviderError(f"百度长文本{context}返回了无法识别的内容。")
        self._long_error(data, context)
        return data

    def _synthesize_long(self, request: SynthesisRequest, output_path: Path,
                         credentials: dict[str, str], progress, cancel: threading.Event) -> AudioArtifact:
        options: dict[str, Any] = {**self._defaults(self.get_model(request.model_id)), **request.options}
        fmt = str(options["format"]).lower()
        rate = int(options.get("sample_rate") or 16000)
        vendor_format = self._long_format(fmt, rate)
        if fmt == "wav":
            rate = 16000
        progress(4, "正在获取百度长文本授权…")
        token = self._access_token(credentials, cancel)
        self._check_cancel(cancel)
        paragraphs = [p.strip() for p in request.text.replace("\r\n", "\n").split("\n\n") if p.strip()]
        voice: Any = int(request.voice_id) if str(request.voice_id).isdigit() else str(request.voice_id)
        payload = {
            "text": paragraphs or [request.text], "lang": "zh", "speed": int(options.get("speed", 5)),
            "pitch": int(options.get("pitch", 5)), "volume": int(options.get("volume", 5)),
            "voice": voice, "format": vendor_format,
        }
        progress(10, "正在创建百度长文本合成任务…")
        created = self._post_long_json(self.long_create_endpoint, token, payload, "创建任务", cancel)
        task_id = str(created.get("task_id") or "")
        if not task_id:
            raise ProviderError("百度长文本创建任务成功，但没有返回 task_id。", "请稍后重试或核对控制台服务状态。")
        progress(16, "任务已创建，正在排队合成…")
        deadline = time.monotonic() + 1800
        delay = 0.5
        speech_url = ""
        task: dict[str, Any] = {}
        while True:
            if cancel.wait(delay):
                raise CancelledError()
            if time.monotonic() > deadline:
                raise ProviderError("百度长文本合成等待超时（30 分钟）。", "任务可能仍在服务端处理，请缩短文本或稍后重试。")
            self._check_cancel(cancel)
            data = self._post_long_json(self.long_query_endpoint, token, {"task_ids": [task_id]}, "查询任务", cancel)
            tasks = data.get("tasks_info") or []
            task = next((item for item in tasks if str(item.get("task_id")) == task_id), {})
            status = str(task.get("task_status") or "").lower()
            if status in ("success", "succeed", "succeeded", "finished"):
                result = task.get("task_result") or {}
                speech_url = str(result.get("speech_url") or "")
                if not speech_url:
                    raise ProviderError("百度长文本任务已完成，但没有返回音频下载地址。",
                                        str(result.get("err_msg") or result.get("error_msg") or ""))
                break
            if status in ("failure", "failed", "fail", "error"):
                result = task.get("task_result") or {}
                detail = str(result.get("err_msg") or result.get("error_msg") or task.get("error_msg") or "服务端未返回原因")
                raise ProviderError(f"百度长文本合成失败：{detail}", _hint_for(str(task.get("error_code") or "")))
            progress(min(84, 18 + int((time.monotonic() - (deadline - 1800)) / 5)), "长文本合成中，请稍候…")
            delay = min(3.0, delay + 0.25)
        self._check_cancel(cancel)
        progress(86, "任务完成，正在下载音频…")
        try:
            with requests.get(speech_url, stream=True, timeout=(10, 120)) as response:
                if response.status_code != 200:
                    raise ProviderError(f"下载百度长文本音频失败（HTTP {response.status_code}）。", "下载链接仅在任务完成后 72 小时内有效，请重试合成。")
                with atomic_target(output_path) as temp:
                    with temp.open("wb") as out:
                        received = 0
                        for chunk in response.iter_content(16384):
                            if cancel.is_set():
                                raise CancelledError()
                            if chunk:
                                out.write(chunk)
                                received += len(chunk)
                            progress(min(96, 86 + received // 32768), "正在下载百度长文本音频…")
        except requests.RequestException as exc:
            raise ProviderError("下载百度长文本音频时连接中断。", "请检查网络后重试。", retryable=True) from exc
        if fmt == "pcm":
            channels, duration = 1, output_path.stat().st_size / (rate * 2)
        elif fmt == "wav":
            rate, channels, duration = wav_info(output_path)
        else:
            channels, duration = 1, audio_duration(output_path)
        progress(96, "百度长文本音频已下载")
        return AudioArtifact(output_path, self.id, request.voice_id, request.model_id,
                             fmt, rate, channels, duration, request.text,
                             metadata={"mode": "long", "task_id": task_id, "vendor_format": vendor_format,
                                       "source_format": fmt, "task_status": task.get("task_status")})

    def _synthesize_stream(self, request: SynthesisRequest, output_path: Path,
                           credentials: dict[str, str], progress, cancel: threading.Event) -> AudioArtifact:
        import websocket

        api_key = self._require(credentials, "api_key", "百度智能云 API Key")
        options: dict[str, Any] = {**self._defaults(self.get_model(request.model_id)), **request.options}
        fmt = str(options["format"]).lower()
        rate = int(options.get("sample_rate") or 16000)
        if fmt not in ("mp3", "pcm"):
            raise ProviderError("百度流式接口仅开放 MP3 与 PCM 输出。")
        if fmt == "pcm" and rate == 24000:
            # aue=4 covers 16k/24k; the documented audio_ctrl downsampling supports 16k.
            rate = 16000
        aue = 3 if fmt == "mp3" else (5 if rate == 8000 else 4)
        url = f"{self.stream_endpoint}?per={quote(str(request.voice_id))}"
        headers = [f"Authorization: Bearer {api_key}"]
        progress(4, "正在连接百度流式语音合成…")
        ws = None
        received = 0

        def recv_loop(deadline: float) -> Any:
            while True:
                self._check_cancel(cancel)
                if time.monotonic() > deadline:
                    raise ProviderError("百度流式合成等待响应超时。", "请检查网络后重试。", retryable=True)
                try:
                    return ws.recv()
                except websocket.WebSocketTimeoutException:
                    continue

        def expect_json(message: Any, context: str, allow_empty: bool = False) -> dict[str, Any]:
            if isinstance(message, bytes):
                raise ProviderError(f"百度流式{context}返回了意外的二进制帧。")
            if not message:
                if allow_empty:
                    return {}
                raise ProviderError(f"百度流式{context}期间连接已关闭。", "请稍后重试。", retryable=True)
            try:
                data = json.loads(message)
            except (ValueError, TypeError) as exc:
                raise ProviderError(f"百度流式{context}返回了无法识别的内容。") from exc
            if not isinstance(data, dict):
                raise ProviderError(f"百度流式{context}返回了无法识别的内容。")
            code = data.get("code", 0)
            if code not in (0, "0", None):
                raise ProviderError(f"百度流式合成失败（{code}）：{data.get('message') or '服务端未返回原因'}",
                                    _hint_for(str(code)), code=str(code))
            return data

        try:
            try:
                ws = websocket.create_connection(url, header=headers, timeout=10, enable_multithread=False)
            except websocket.WebSocketBadStatusException as exc:
                status = getattr(exc, "status_code", None)
                body = getattr(exc, "resp_body", b"")
                detail = body.decode("utf-8", "replace")[:200] if isinstance(body, bytes) else str(body)[:200]
                raise ProviderError(f"百度流式合成连接失败（HTTP {status or '握手'}）" + (f"：{detail}" if detail else ""),
                                    _hint_for("", status), status=status,
                                    retryable=status in (429, 500, 502, 503, 504)) from exc
            except (websocket.WebSocketException, OSError) as exc:
                raise ProviderError("无法连接百度流式语音合成。", "请检查网络、API Key 及流式合成服务开通状态。", retryable=True) from exc
            ws.settimeout(1.0)
            progress(9, "正在初始化百度流式合成会话…")
            start_payload = {
                "type": "system.start",
                "payload": {"spd": int(options.get("speed", 5)), "pit": int(options.get("pitch", 5)),
                            "vol": int(options.get("volume", 5)),
                            "audio_ctrl": _j({"sampling_rate": rate}), "aue": aue},
            }
            try:
                ws.send(_j(start_payload))
                expect_json(recv_loop(time.monotonic() + 20), "初始化")
                self._check_cancel(cancel)
                progress(16, "正在发送文本，接收百度流式音频…")
                ws.send(_j({"type": "text", "payload": {"text": request.text}}))
                with atomic_target(output_path) as temp:
                    with temp.open("wb") as out:
                        while True:
                            message = recv_loop(time.monotonic() + 120)
                            if isinstance(message, bytes):
                                if message:
                                    out.write(message)
                                    received += len(message)
                                    progress(min(92, 22 + received // 4096), "正在接收百度流式音频…")
                                continue
                            data = expect_json(message, "接收音频")
                            if data.get("type") == "system.error":
                                raise ProviderError(f"百度流式合成失败：{data.get('message') or data.get('code')}")
                            break
                if received <= 0:
                    raise ProviderError("百度流式合成没有返回音频数据。", "请核对音色、参数与接口开通状态后重试。")
                try:
                    ws.send(_j({"type": "system.finish"}))
                    expect_json(recv_loop(time.monotonic() + 10), "结束合成", allow_empty=True)
                except websocket.WebSocketConnectionClosedException:
                    pass
                except ProviderError:
                    # Audio is already complete; a late finish acknowledgement must not discard it.
                    pass
            except websocket.WebSocketException as exc:
                if received <= 0:
                    raise ProviderError("百度流式合成过程中连接中断。", "请检查网络后重试。", retryable=True) from exc
        finally:
            if ws is not None:
                try:
                    ws.close()
                except Exception:
                    pass
        self._check_cancel(cancel)
        if fmt == "pcm":
            channels, duration = 1, output_path.stat().st_size / (rate * 2)
        else:
            channels, duration = 1, audio_duration(output_path)
        progress(96, "百度流式音频已接收")
        return AudioArtifact(output_path, self.id, request.voice_id, request.model_id,
                             fmt, rate, channels, duration, request.text,
                             metadata={"mode": "stream", "source_format": fmt, "aue": aue,
                                       "vendor_rate": rate, "received_bytes": received})
