"""iFlytek Open Platform online TTS (WebSocket, HMAC-SHA256 signed URL)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import threading
import time
from email.utils import formatdate
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

from ..audio import atomic_target, pcm_to_wav
from ..base import TTSProvider
from ..models import (AudioArtifact, CancelledError, CredentialField, ModelSpec,
                      OptionSpec, ProviderError, SynthesisRequest, VoiceSpec)


_VOICE_DATA: list[tuple[str, str, str, str, bool]] = [
    ("x4_xiaoyan", "小燕", "女", "通用 · 亲和自然", True),
    ("x4_yezi", "小露", "女", "通用 · 清亮", True),
    ("aisjiuxu", "许久", "男", "通用 · 沉稳", True),
    ("aisjinger", "小婧", "女", "通用 · 温和", True),
    ("aisbabyxu", "许小宝", "男", "童声 · 活泼", True),
    ("xiaoyan", "小燕（经典）", "女", "经典在线音色", False),
    ("xiaoyu", "小宇", "男", "经典在线音色", False),
    ("xiaofeng", "小枫", "男", "经典在线音色", False),
    ("xiaoqi", "小琪", "女", "经典在线音色", False),
    ("catherine", "凯瑟琳", "女", "英语 · 经典在线音色", False),
    ("mary", "玛丽", "女", "英语 · 经典在线音色", False),
    ("x4_yeting", "聆听", "女", "有声朗读", False),
    ("x4_pengfei", "鹏飞", "男", "新闻播音", False),
    ("x4_qianxue", "千雪", "女", "温柔叙述", False),
    ("x4_lingbosong", "凌波颂", "男", "大气播报", False),
    ("x4_xiuying", "秀英", "女", "亲和女声", False),
    ("x4_mingge", "明哥", "男", "活力男声", False),
    ("x4_doudou", "豆豆", "男", "儿童故事", False),
    ("x4_xiaoguo", "小果", "女", "童声 / 活泼", False),
    ("x4_xiaozhong", "小钟", "男", "沉稳播报", False),
    ("x4_chaoge", "超哥", "男", "幽默男声", False),
    ("x4_feidie", "飞蝶", "女", "空灵女声", False),
    ("x4_wangqianqian", "王倩倩", "女", "自然对话", False),
]


class XfyunProvider(TTSProvider):
    id = "xfyun"
    name = "讯飞开放平台 · 在线语音合成"
    description = "经典在线 TTS WebSocket 接口，支持普通话、英语与部分特色音色，可填写控制台 vcn。"
    docs_url = "https://www.xfyun.cn/doc/tts/online_tts/API.html"
    host = "tts-api.xfyun.cn"
    path = "/v2/tts"
    credential_fields = (
        CredentialField("app_id", "APPID", False, "讯飞开放平台应用的 APPID", "XFYUN_APP_ID",
                        "可在讯飞开放平台控制台的应用信息中查看。"),
        CredentialField("api_key", "APIKey", True, "应用的 APIKey", "XFYUN_API_KEY"),
        CredentialField("api_secret", "APISecret", True, "应用的 APISecret", "XFYUN_API_SECRET"),
    )
    option_specs = (
        OptionSpec("format", "输出格式", "select", "wav",
                   (("wav", "WAV · 无损，可分段合并"), ("mp3", "MP3 · 高压缩"))),
        OptionSpec("sample_rate", "采样率", "select", 16000,
                   ((16000, "16 kHz"), (8000, "8 kHz")),
                   help="仅 WAV 输出使用；MP3 按讯飞接口默认参数返回。"),
        OptionSpec("vcn_custom", "自定义发音人 vcn", "text", "",
                   help="可选。填写控制台已开通的 vcn 后将覆盖上方选择的音色。"),
        OptionSpec("speed", "语速", "int", 50, minimum=0, maximum=100,
                   help="范围 0–100，默认 50。"),
        OptionSpec("pitch", "音高", "int", 50, minimum=0, maximum=100,
                   help="范围 0–100，默认 50。"),
        OptionSpec("volume", "音量", "int", 50, minimum=0, maximum=100,
                   help="范围 0–100，默认 50。"),
        OptionSpec("tte", "文本编码", "select", "UTF8", (("UTF8", "UTF8"), ("GB2312", "GB2312"))),
        OptionSpec("bin_custom", "附加参数 business", "text", "",
                   help="可选。JSON 对象，将合并到 business 请求字段，适合官方新增的 tte / reg / rdn 等参数。"),
    )

    def models(self) -> tuple[ModelSpec, ...]:
        return (ModelSpec("xfyun-online-tts", "在线语音合成（WebSocket）",
                          "经典在线 TTS · 单次文本须小于 8000 字节",
                          max_chars=2500, max_bytes=7500, encoding="utf-8",
                          default_format="wav", formats=("wav", "mp3"),
                          sample_rates=(8000, 16000), default_sample_rate=16000),)

    def voices(self) -> tuple[VoiceSpec, ...]:
        return tuple(
            VoiceSpec(vcn, name, "zh-CN", gender, description, (("常用 / 示例",) if available else ("需在控制台开通",)),
                      needs_entitlement=True,
                      source="讯飞在线 TTS 文档示例 / 常用音色参考 · 以控制台为准")
            for vcn, name, gender, description, available in _VOICE_DATA
        )

    def signature_url(self, api_key: str, api_secret: str) -> str:
        date = formatdate(timeval=None, localtime=False, usegmt=True)
        origin = f"host: {self.host}\ndate: {date}\nGET {self.path} HTTP/1.1"
        signature = base64.b64encode(
            hmac.new(api_secret.encode("utf-8"), origin.encode("utf-8"), hashlib.sha256).digest()
        ).decode("ascii")
        auth_origin = (
            f'api_key="{api_key}", algorithm="hmac-sha256", '
            f'headers="host date request-line", signature="{signature}"'
        )
        authorization = base64.b64encode(auth_origin.encode("utf-8")).decode("ascii")
        return (f"wss://{self.host}{self.path}?authorization={quote_plus(authorization)}"
                f"&date={quote_plus(date)}&host={quote_plus(self.host)}")

    def _synthesize_once(self, request: SynthesisRequest, output_path: Path,
                         credentials: dict[str, str], progress, cancel: threading.Event) -> AudioArtifact:
        try:
            import websocket
        except ImportError as exc:
            raise ProviderError("缺少 websocket-client 依赖。", "请执行 pip install -r requirements.txt。") from exc
        app_id = self._require(credentials, "app_id", "讯飞 APPID")
        api_key = self._require(credentials, "api_key", "讯飞 APIKey")
        api_secret = self._require(credentials, "api_secret", "讯飞 APISecret")
        options: dict[str, Any] = {**self._defaults(), **request.options}
        fmt = str(options["format"]).lower()
        rate = int(options["sample_rate"])
        vcn = str(options.get("vcn_custom") or request.voice_id).strip()
        tte = str(options.get("tte") or "UTF8")
        business: dict[str, Any] = {
            "aue": "lame" if fmt == "mp3" else "raw",
            "vcn": vcn, "tte": tte,
            "speed": int(options["speed"]), "pitch": int(options["pitch"]), "volume": int(options["volume"]),
        }
        if fmt == "mp3":
            business["sfl"] = 1
        else:
            business["auf"] = f"audio/L16;rate={rate}"
        extra_raw = str(options.get("bin_custom") or "").strip()
        if extra_raw:
            try:
                extra = json.loads(extra_raw)
                if not isinstance(extra, dict):
                    raise ValueError("not an object")
                business.update(extra)
            except ValueError as exc:
                raise ProviderError("附加参数 business 不是有效的 JSON 对象。", str(exc)) from exc
        try:
            text_b64 = base64.b64encode(request.text.encode("utf-8")).decode("ascii")
        except UnicodeEncodeError as exc:
            raise ProviderError("文本无法编码为 UTF-8。", str(exc)) from exc
        if len(text_b64) >= 20000:
            raise ProviderError("讯飞单次请求的 Base64 文本过长。", "请减少文本后重试。")
        payload = {
            "common": {"app_id": app_id},
            "business": business,
            "data": {"status": 2, "text": text_b64, "encoding": ""},
        }
        url = self.signature_url(api_key, api_secret)
        progress(6, "正在连接讯飞在线语音合成…")
        ws = None
        try:
            ws = websocket.create_connection(url, timeout=10, enable_multithread=True)
            ws.settimeout(1.0)
            ws.send(json.dumps(payload, ensure_ascii=False))
            audio = bytearray()
            status = 0
            sid = ""
            last_data = time.monotonic()
            deadline = last_data + 180
            while status != 2:
                if cancel.is_set():
                    raise CancelledError()
                try:
                    raw_message = ws.recv()
                except websocket.WebSocketTimeoutException:
                    if time.monotonic() - last_data > 35:
                        raise ProviderError("讯飞服务长时间未返回数据。", "请检查网络后重试。", retryable=True)
                    if time.monotonic() > deadline:
                        raise ProviderError("讯飞合成等待超时。", "请稍后重试。", retryable=True)
                    continue
                if not raw_message:
                    continue
                last_data = time.monotonic()
                if isinstance(raw_message, bytes):
                    raw_message = raw_message.decode("utf-8", "replace")
                try:
                    message = json.loads(raw_message)
                except ValueError as exc:
                    raise ProviderError("讯飞返回了无法解析的消息。", str(exc)[:160]) from exc
                code = message.get("code", -1)
                if code != 0:
                    self._raise_api_error(code, str(message.get("message") or ""), message.get("sid", ""))
                sid = message.get("sid", sid)
                data = message.get("data")
                if data is None:
                    if status == 2:
                        break
                    raise ProviderError("讯飞响应缺少 data 字段。", f"sid: {sid}")
                if data.get("audio"):
                    try:
                        audio.extend(base64.b64decode(data["audio"], validate=True))
                    except (ValueError, TypeError) as exc:
                        raise ProviderError("讯飞返回的音频不是有效的 Base64。") from exc
                status = int(data.get("status", 0) or 0)
                progress(min(90, 15 + len(audio) // 12000), "正在接收讯飞音频流…")
            if not audio:
                raise ProviderError("讯飞没有返回音频内容。", "请检查控制台该音色的授权与额度。")
            if cancel.is_set():
                raise CancelledError()
            if fmt == "mp3":
                with atomic_target(output_path) as temp:
                    temp.write_bytes(bytes(audio))
                duration = 0.0
                channel_count = 1
            else:
                pcm_to_wav(bytes(audio), rate, 1, output_path)
                duration = len(audio) / (rate * 2)
                channel_count = 1
        except (ProviderError, CancelledError):
            raise
        except (websocket.WebSocketException, OSError) as exc:
            if cancel.is_set():
                raise CancelledError() from exc
            raise ProviderError("讯飞 WebSocket 连接失败或中断。", "请检查网络、系统时间与 IP 白名单设置后重试。",
                                retryable=True) from exc
        finally:
            if ws is not None:
                try:
                    ws.close()
                except Exception:
                    pass
        progress(96, "讯飞音频流接收完成")
        return AudioArtifact(output_path, self.id, request.voice_id, request.model_id,
                             "wav" if fmt == "wav" else "mp3", rate, channel_count,
                             duration, request.text, metadata={"sid": sid, "vcn": vcn})

    @staticmethod
    def _raise_api_error(code: Any, message: str, sid: str) -> None:
        text = f"讯飞接口错误 {code}：{message or '未知错误'}"
        hints = {
            11200: "当前应用未开通语音合成，或没有该发音人的权限。",
            11201: "该服务或发音人的当日额度已用完。",
            11202: "请求过于频繁，触发了 QPS 限制。",
            11203: "并发连接过多，请等待其他任务结束。",
            10163: "请求参数有误，请检查格式、采样率与自定义 vcn。",
            10109: "文本长度超出单次限制，请缩短后重试。",
            10160: "请求数据格式错误。", 10161: "Base64 文本未通过检查。",
        }
        try:
            numeric = int(code)
        except (TypeError, ValueError):
            numeric = -1
        raise ProviderError(text, hints.get(numeric, f"sid: {sid}") if sid else hints.get(numeric, ""),
                            code=str(code), retryable=numeric in (10114, 11202, 11203))
