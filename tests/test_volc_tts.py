from __future__ import annotations

import base64
import json
import os
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import requests

import volc_tts as vt


AUDIO = bytes(range(256)) * 8 + b"\x00\xffaudio-tail"


def jsonl(*events: dict) -> bytes:
    return b"".join(
        (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8") for event in events
    )


def success_stream(*, text: str = "你好，豆包。", with_alignment: bool = True) -> bytes:
    audio_b64 = base64.b64encode(AUDIO).decode("ascii")
    events = [
        {"event": "ready", "session_id": "sess-001"},
        {"event": "audio", "audio": audio_b64},
        {"event": "audio", "audio": ""},
        {
            "event": "alignment",
            "text": text,
            "words": [
                {"word": "你好", "startTime": 0.12, "endTime": 0.5, "phonemes": []},
                {"word": "豆包", "startTime": 0.5, "endTime": 1.2345, "phonemes": []},
            ],
        },
        {"event": "final", "is_final": True, "reason": "TTS_STREAM_FINAL_REASON_CLOSED"},
    ]
    return jsonl(*events) if with_alignment else jsonl(events[0], events[1], events[3], events[4])


class FakeResponse:
    def __init__(
        self,
        chunks: list[bytes] | None = None,
        *,
        status_code: int = 200,
        content: bytes = b"",
        fail_read: bool = False,
        block_after_first: bool = False,
        events: tuple[threading.Event, threading.Event] | None = None,
    ) -> None:
        self.chunks = list(chunks or [])
        self.status_code = status_code
        self.content = content
        self.closed = False
        self.closed_event = threading.Event()
        self.fail_read = fail_read
        self.block_after_first = block_after_first
        self.events = events

    def iter_content(self, chunk_size: int = 1):
        assert chunk_size > 0
        for index, chunk in enumerate(self.chunks):
            if self.block_after_first and index == 1:
                if self.events is not None:
                    self.events[0].set()
                self.closed_event.wait(timeout=5)
                raise requests.exceptions.ChunkedEncodingError("connection closed by cancel")
            yield chunk
        if self.fail_read:
            raise requests.exceptions.ChunkedEncodingError("stream interrupted")

    def close(self) -> None:
        self.closed = True
        self.closed_event.set()


class ConfigTests(unittest.TestCase):
    def test_default_payload_is_minimal_and_documented(self) -> None:
        config = vt.TTSConfig(text="你好")
        payload = config.to_payload()
        self.assertEqual(payload["text"], "你好")
        self.assertEqual(payload["model_id"], "doubao-seed-tts-3.0")
        self.assertEqual(payload["language_code"], "zh")
        self.assertEqual(
            payload["output_format"],
            {"format": "mp3", "sample_rate": 24000, "bit_rate": 64000},
        )
        self.assertNotIn("voice_settings", payload)
        self.assertFalse(payload["enable_subtitle"])
        for omitted in (
            "text_normalization",
            "enable_markdown_filter",
            "enable_inline_tag",
            "max_length_to_filter_parenthesis",
            "silence_duration",
            "session_id",
        ):
            self.assertNotIn(omitted, payload)

    def test_non_default_options_are_serialized(self) -> None:
        config = vt.TTSConfig(
            text="Hello",
            voice_id="v1",
            language_code="en",
            output_format="mp3",
            sample_rate=48000,
            bit_rate=160000,
            speed=1.25,
            volume=0.8,
            pitch=2,
            instructions=("温柔一点", "慢一点"),
            similarity_boost=True,
            fidelity_boost=False,
            dialect_boost=True,
            enable_subtitle=True,
            text_normalization=False,
            enable_markdown_filter=True,
            enable_inline_tag=False,
            max_length_to_filter_parenthesis=8,
            silence_duration=500,
            session_id="session-1",
        )
        payload = config.to_payload()
        self.assertEqual(payload["language_code"], "en")
        self.assertEqual(payload["output_format"]["bit_rate"], 160000)
        self.assertEqual(
            payload["voice_settings"],
            {
                "speed": 1.25,
                "volume": 0.8,
                "pitch": 2,
                "instructions": ["温柔一点", "慢一点"],
                "similarity_boost": True,
                "fidelity_boost": False,
                "dialect_boost": True,
            },
        )
        self.assertTrue(payload["enable_subtitle"])
        self.assertFalse(payload["text_normalization"])
        self.assertTrue(payload["enable_markdown_filter"])
        self.assertFalse(payload["enable_inline_tag"])
        self.assertEqual(payload["max_length_to_filter_parenthesis"], 8)
        self.assertEqual(payload["silence_duration"], 500)
        self.assertEqual(payload["session_id"], "session-1")

    def test_pcm_omits_bit_rate_and_ssml_is_mutually_exclusive(self) -> None:
        pcm = vt.TTSConfig(
            text="测试", output_format="pcm", sample_rate=16000, bit_rate=None
        ).to_payload()
        self.assertEqual(pcm["output_format"], {"format": "pcm", "sample_rate": 16000})
        ssml = vt.TTSConfig(
            ssml="<speak><voice name='x'>你好</voice></speak>"
        ).to_payload()
        self.assertIn("ssml", ssml)
        self.assertNotIn("text", ssml)
        with self.assertRaises(vt.TTSValidationError):
            vt.TTSConfig(text="你好", ssml="<speak>你好</speak>").validate()

    def test_invalid_configurations_are_rejected_before_network(self) -> None:
        cases = [
            vt.TTSConfig(),
            vt.TTSConfig(text="   "),
            vt.TTSConfig(text="字" * (vt.MAX_TEXT_LENGTH + 1)),
            vt.TTSConfig(text="ok", voice_id=" "),
            vt.TTSConfig(text="ok", model_id=""),
            vt.TTSConfig(text="ok", language_code=" "),
            vt.TTSConfig(text="ok", output_format="wav"),
            vt.TTSConfig(text="ok", sample_rate=12345),
            vt.TTSConfig(text="ok", output_format="ogg_opus", sample_rate=24000, bit_rate=64000),
            vt.TTSConfig(text="ok", output_format="pcm", bit_rate=64000),
            vt.TTSConfig(text="ok", output_format="mp3", sample_rate=8000, bit_rate=160000),
            vt.TTSConfig(text="ok", bit_rate=128000),
            vt.TTSConfig(text="ok", speed=0.4),
            vt.TTSConfig(text="ok", speed=float("nan")),
            vt.TTSConfig(text="ok", volume=2.1),
            vt.TTSConfig(text="ok", pitch=13),
            vt.TTSConfig(text="ok", pitch=True),  # type: ignore[arg-type]
            vt.TTSConfig(text="ok", instructions="不是列表"),  # type: ignore[arg-type]
            vt.TTSConfig(text="ok", instructions=[""]),
            vt.TTSConfig(text="ok", max_length_to_filter_parenthesis=101),
            vt.TTSConfig(text="ok", silence_duration=-1),
            vt.TTSConfig(text="ok", silence_duration=30001),
            vt.TTSConfig(text="ok", session_id="  "),
        ]
        for config in cases:
            with self.subTest(config=config):
                with self.assertRaises(vt.TTSValidationError):
                    config.validate()

    def test_valid_ogg_and_mp3_limits(self) -> None:
        vt.TTSConfig(
            text="ok", output_format="ogg_opus", sample_rate=48000, bit_rate=160000
        ).validate()
        vt.TTSConfig(
            text="ok", output_format="mp3", sample_rate=8000, bit_rate=64000
        ).validate()


class ParserTests(unittest.TestCase):
    def test_line_reassembly_across_arbitrary_byte_splits(self) -> None:
        stream = success_stream()
        for step in (1, 2, 3, 7, 13, 64, len(stream)):
            chunks = [stream[i : i + step] for i in range(0, len(stream), step)]
            with self.subTest(step=step):
                events = list(vt.iter_jsonl_events(chunks))
                self.assertEqual([e["event"] for e in events], ["ready", "audio", "audio", "alignment", "final"])
                self.assertEqual(events[3]["text"], "你好，豆包。")

    def test_sse_data_prefix_done_and_blank_lines(self) -> None:
        chunks = [
            b"\n",
            b'data: {"event":"audio",',
            b' "audio":"QQ=="}\r\n',
            b"\n",
            b"data: [DONE]\n",
            b"data:[DONE]\n",
        ]
        events = list(vt.iter_jsonl_events(chunks))
        self.assertEqual(events, [{"event": "audio", "audio": "QQ=="}])

    def test_trailing_line_without_newline_is_parsed(self) -> None:
        self.assertEqual(
            list(vt.iter_jsonl_events([b'{"event":"final","is_final":true}'])),
            [{"event": "final", "is_final": True}],
        )

    def test_invalid_json_or_top_level_type_raises_protocol_error(self) -> None:
        with self.assertRaises(vt.TTSProtocolError):
            list(vt.iter_jsonl_events([b"not-json\n"]))
        with self.assertRaises(vt.TTSProtocolError):
            list(vt.iter_jsonl_events([b"[1, 2, 3]\n"]))
        with self.assertRaises(vt.TTSProtocolError):
            list(vt.iter_jsonl_events([b"\xff\xfe\n"]))


class ClientTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "audio.mp3"
        self.client = vt.TTSClient("unit-test-secret")

    def test_successful_stream_writes_exact_audio_then_cleans_temp(self) -> None:
        raw = success_stream()
        chunks = [raw[i : i + 5] for i in range(0, len(raw), 5)]
        response = FakeResponse(chunks)
        seen: list[dict] = []
        with patch("volc_tts.requests.post", return_value=response) as post:
            result = self.client.synthesize(
                vt.TTSConfig(
                    text="你好，豆包。",
                    voice_id="voice/with space",
                    enable_subtitle=True,
                    speed=1.1,
                ),
                self.out,
                on_event=seen.append,
            )
        self.assertEqual(self.out.read_bytes(), AUDIO)
        self.assertTrue(response.closed)
        self.assertEqual(list(Path(self.tmp.name).glob("*.part")), [])
        self.assertEqual(result.audio_bytes, len(AUDIO))
        self.assertEqual(result.audio_events, 2)
        self.assertEqual(result.total_events, 5)
        self.assertEqual(result.session_id, "sess-001")
        self.assertEqual(result.final_reason, vt.FINAL_REASON)
        self.assertEqual(len(result.alignments), 1)
        self.assertEqual(result.alignments[0]["text"], "你好，豆包。")
        self.assertIsNotNone(result.first_audio_seconds)
        self.assertEqual([event["event"] for event in seen], ["ready", "audio", "audio", "alignment", "final"])
        call = post.call_args
        self.assertEqual(
            call.args[0],
            "https://voice.cn-beijing.volces.com/api/v3/text-to-speech/voice%2Fwith%20space/streaming",
        )
        headers = call.kwargs["headers"]
        self.assertEqual(headers["X-Api-Key"], "unit-test-secret")
        self.assertEqual(headers["Content-Type"], "application/json")
        vt.uuid.UUID(headers["X-Request-Id"])
        self.assertTrue(call.kwargs["stream"])
        self.assertEqual(call.kwargs["timeout"], (10.0, 90.0))
        self.assertEqual(call.kwargs["json"]["voice_settings"], {"speed": 1.1})
        self.assertTrue(call.kwargs["json"]["enable_subtitle"])
        self.assertNotIn("unit-test-secret", repr(self.client))

    def test_multiple_audio_events_are_concatenated_in_order(self) -> None:
        first, second = b"first-bytes", b"\x00second-bytes\xff"
        stream = jsonl(
            {"event": "audio", "audio": base64.b64encode(first).decode()},
            {"event": "audio", "audio": base64.b64encode(second).decode()},
            {"event": "final", "is_final": True, "reason": vt.FINAL_REASON},
        )
        with patch("volc_tts.requests.post", return_value=FakeResponse([stream])):
            result = self.client.synthesize(vt.TTSConfig(text="两段音频"), self.out)
        self.assertEqual(self.out.read_bytes(), first + second)
        self.assertEqual(result.audio_events, 2)

    def test_incomplete_stream_is_not_saved_and_old_target_is_preserved(self) -> None:
        self.out.write_bytes(b"previous user audio")
        stream = jsonl(
            {"event": "audio", "audio": base64.b64encode(AUDIO).decode()},
        )
        response = FakeResponse([stream])
        with patch("volc_tts.requests.post", return_value=response):
            with self.assertRaises(vt.TTSProtocolError) as ctx:
                self.client.synthesize(vt.TTSConfig(text="未结束"), self.out)
        self.assertIn("final", str(ctx.exception))
        self.assertEqual(self.out.read_bytes(), b"previous user audio")
        self.assertEqual(list(Path(self.tmp.name).glob("*.part")), [])
        self.assertTrue(response.closed)

    def test_final_without_audio_is_a_protocol_error(self) -> None:
        stream = jsonl(
            {"event": "audio", "audio": ""},
            {"event": "final", "is_final": True},
        )
        with patch("volc_tts.requests.post", return_value=FakeResponse([stream])):
            with self.assertRaises(vt.TTSProtocolError) as ctx:
                self.client.synthesize(vt.TTSConfig(text="空音频"), self.out)
        self.assertIn("没有返回任何音频", str(ctx.exception))
        self.assertFalse(self.out.exists())

    def test_non_final_final_event_does_not_finish(self) -> None:
        stream = jsonl(
            {"event": "audio", "audio": base64.b64encode(AUDIO).decode()},
            {"event": "final", "is_final": False},
        )
        with patch("volc_tts.requests.post", return_value=FakeResponse([stream])):
            with self.assertRaises(vt.TTSProtocolError):
                self.client.synthesize(vt.TTSConfig(text="非最终帧"), self.out)
        self.assertFalse(self.out.exists())

    def test_bad_base64_does_not_save_file(self) -> None:
        stream = jsonl(
            {"event": "audio", "audio": "!!!not base64!!!"},
            {"event": "final", "is_final": True},
        )
        with patch("volc_tts.requests.post", return_value=FakeResponse([stream])):
            with self.assertRaises(vt.TTSProtocolError) as ctx:
                self.client.synthesize(vt.TTSConfig(text="坏音频"), self.out)
        self.assertIn("base64", str(ctx.exception))
        self.assertFalse(self.out.exists())

    def test_missing_event_field_or_nonlist_words_is_protocol_error(self) -> None:
        cases = [
            jsonl({"audio": "QQ=="}),
            jsonl({"event": "alignment", "words": "oops"}),
            jsonl({"event": "audio"}),
        ]
        for stream in cases:
            with self.subTest(stream=stream):
                with patch("volc_tts.requests.post", return_value=FakeResponse([stream])):
                    with self.assertRaises(vt.TTSProtocolError):
                        self.client.synthesize(vt.TTSConfig(text="坏事件"), self.out)
                self.assertFalse(self.out.exists())

    def test_http_403_explains_missing_seedtts3_grant(self) -> None:
        body = json.dumps(
            {
                "event": "error",
                "error": {
                    "type": "authorization_error",
                    "code": "forbidden",
                    "message": "[resource_id=volc.seedtts3.default] requested resource not granted",
                    "param": "",
                    "request_id": "req-403",
                },
            }
        ).encode()
        response = FakeResponse(status_code=403, content=body)
        with patch("volc_tts.requests.post", return_value=response):
            with self.assertRaises(vt.TTSAPIError) as ctx:
                self.client.synthesize(vt.TTSConfig(text="拒绝访问"), self.out)
        exc = ctx.exception
        self.assertEqual(exc.status_code, 403)
        self.assertEqual(exc.code, "forbidden")
        self.assertEqual(exc.request_id, "req-403")
        self.assertIn("HTTP 403", str(exc))
        self.assertIn("volc.seedtts3.default", str(exc))
        self.assertIn("开通", exc.hint)
        self.assertIn("API Key", exc.hint)
        self.assertNotIn("unit-test-secret", str(exc))
        self.assertTrue(response.closed)
        self.assertFalse(self.out.exists())

    def test_stream_error_event_has_stream_specific_metadata(self) -> None:
        event = {
            "event": "error",
            "error": {
                "type": "rate_limit_error",
                "code": "rate_limit_exceeded",
                "message": "Too many requests",
                "param": "voice_id",
                "request_id": "request-stream-error",
            },
        }
        stream = b'{"event":"audio","audio":"QQ=="}\n' + jsonl(event)
        with patch("volc_tts.requests.post", return_value=FakeResponse([stream])):
            with self.assertRaises(vt.TTSAPIError) as ctx:
                self.client.synthesize(vt.TTSConfig(text="流内错误"), self.out)
        exc = ctx.exception
        self.assertIsNone(exc.status_code)
        self.assertEqual(exc.code, "rate_limit_exceeded")
        self.assertEqual(exc.param, "voice_id")
        self.assertEqual(exc.request_id, "request-stream-error")
        self.assertIn("流式响应错误", str(exc))
        self.assertIn("并发", exc.hint)
        self.assertFalse(self.out.exists())

    def test_http_500_plain_text(self) -> None:
        response = FakeResponse(status_code=500, content=b"Internal Server Error")
        with patch("volc_tts.requests.post", return_value=response):
            with self.assertRaises(vt.TTSAPIError) as ctx:
                self.client.synthesize(vt.TTSConfig(text="服务端错误"), self.out)
        self.assertEqual(ctx.exception.status_code, 500)
        self.assertIn("Internal Server Error", str(ctx.exception))
        self.assertIn("稍后重试", ctx.exception.hint)

    def test_connection_error_is_wrapped_as_network_error(self) -> None:
        with patch(
            "volc_tts.requests.post",
            side_effect=requests.exceptions.ConnectTimeout("timed out"),
        ):
            with self.assertRaises(vt.TTSNetworkError) as ctx:
                self.client.synthesize(vt.TTSConfig(text="连接超时"), self.out)
        self.assertIn("ConnectTimeout", str(ctx.exception))
        self.assertFalse(self.out.exists())

    def test_midstream_disconnect_is_network_error_and_cleans_up(self) -> None:
        first_line = b'{"event":"audio","audio":"QQ=="}\n'
        response = FakeResponse([first_line], fail_read=True)
        with patch("volc_tts.requests.post", return_value=response):
            with self.assertRaises(vt.TTSNetworkError) as ctx:
                self.client.synthesize(vt.TTSConfig(text="断流"), self.out)
        self.assertIn("网络中断", str(ctx.exception))
        self.assertFalse(self.out.exists())
        self.assertEqual(list(Path(self.tmp.name).glob("*.part")), [])

    def test_invalid_config_never_calls_post(self) -> None:
        with patch("volc_tts.requests.post") as post:
            with self.assertRaises(vt.TTSValidationError):
                self.client.synthesize(vt.TTSConfig(text=""), self.out)
        post.assert_not_called()

    def test_empty_api_key_is_rejected_without_leaking_other_state(self) -> None:
        with self.assertRaises(vt.TTSValidationError):
            vt.TTSClient("   ")
        with self.assertRaises(vt.TTSValidationError):
            vt.TTSClient("key", read_timeout=0)

    def test_cancel_from_another_thread_cleans_partial_output(self) -> None:
        first = b'{"event":"audio","audio":"' + base64.b64encode(b"partial-audio") + b'"}\n'
        second = b'{"event":"final","is_final":true}\n'
        first_seen = threading.Event()
        response = FakeResponse(
            [first, second],
            block_after_first=True,
            events=(first_seen, first_seen),
        )
        errors: list[BaseException] = []

        def run() -> None:
            try:
                self.client.synthesize(
                    vt.TTSConfig(text="取消测试"),
                    self.out,
                    on_event=lambda event: first_seen.set(),
                )
            except BaseException as exc:  # noqa: BLE001 - test captures worker result
                errors.append(exc)

        with patch("volc_tts.requests.post", return_value=response):
            worker = threading.Thread(target=run)
            worker.start()
            self.assertTrue(first_seen.wait(timeout=5), "worker never reached audio handling")
            self.client.cancel()
            worker.join(timeout=5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], vt.TTSCancelled)
        self.assertTrue(response.closed)
        self.assertFalse(self.out.exists())
        self.assertEqual(list(Path(self.tmp.name).glob("*.part")), [])


class OutputTests(unittest.TestCase):
    def test_srt_timestamp_formats(self) -> None:
        self.assertEqual(vt.format_srt_timestamp(0), "00:00:00,000")
        self.assertEqual(vt.format_srt_timestamp(1.2345), "00:00:01,234")
        self.assertEqual(vt.format_srt_timestamp(61.5), "00:01:01,500")
        self.assertEqual(vt.format_srt_timestamp(3661.001), "01:01:01,001")
        self.assertEqual(vt.format_srt_timestamp(-5), "00:00:00,000")

    def test_build_srt_from_segments_with_fallback_text_and_empty_input(self) -> None:
        segments = [
            {
                "text": "你好世界",
                "words": [
                    {"word": "你好", "startTime": 0.12, "endTime": 0.5},
                    {"word": "世界", "startTime": 0.5, "endTime": 1.25},
                ],
            },
            {
                "words": [
                    {"word": "Hi", "startTime": "not-a-number", "endTime": 2},
                    {"word": "there", "startTime": 2.0, "endTime": 2.75},
                ]
            },
            {"text": "没有时间戳", "words": [{"word": "x", "startTime": 1, "endTime": 2}]},
            {"text": "无词", "words": []},
        ]
        srt = vt.build_srt(segments)
        self.assertEqual(
            srt,
            "1\n00:00:00,120 --> 00:00:01,250\n你好世界\n\n"
            "2\n00:00:02,000 --> 00:00:02,750\nthere\n\n"
            "3\n00:00:01,000 --> 00:00:02,000\n没有时间戳\n\n",
        )
        self.assertEqual(vt.build_srt([]), "")

    def test_write_subtitles_creates_json_and_srt_only_when_present(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "answer.mp3"
            segments = [
                {
                    "text": "你好",
                    "words": [{"word": "你好", "startTime": 0.0, "endTime": 0.6, "phonemes": []}],
                }
            ]
            result = vt.SynthesisResult(
                output_path=str(out),
                voice_id="v1",
                model_id=vt.MODEL_ID,
                language_code="zh",
                audio_format="mp3",
                sample_rate=24000,
                bit_rate=64000,
                audio_bytes=10,
                audio_events=1,
                total_events=3,
                elapsed_seconds=1.0,
                first_audio_seconds=0.2,
                request_id="req",
                session_id=None,
                final_reason=vt.FINAL_REASON,
                alignments=segments,
                event_counts={"audio": 1},
            )
            written = vt.write_subtitles(result)
            self.assertEqual([p.name for p in written], ["answer_subtitles.json", "answer_subtitles.srt"])
            document = json.loads(written[0].read_text(encoding="utf-8"))
            self.assertEqual(document["segments"], segments)
            self.assertEqual(document["voice_id"], "v1")
            self.assertEqual(
                written[1].read_text(encoding="utf-8-sig"),
                "1\n00:00:00,000 --> 00:00:00,600\n你好\n\n",
            )
            self.assertEqual(list(Path(tmp).glob("*.tmp")), [])

            # 空字幕列表不创建文件，也不会删除此前已生成的字幕。
            result.alignments = []
            self.assertEqual(vt.write_subtitles(result), [])
            self.assertTrue(written[0].is_file())
            self.assertTrue(written[1].is_file())

    def test_default_output_name_is_unique_safe_and_timestamped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            first = vt.make_output_path(
                tmp,
                "multi_female_tuanzi_v3_uranus_bigtts",
                "mp3",
                now=datetime(2027, 1, 2, 3, 4, 5),
            )
            second = vt.make_output_path(
                tmp,
                "multi_female_tuanzi_v3_uranus_bigtts",
                "mp3",
                now=datetime(2027, 1, 2, 3, 4, 5),
            )
            self.assertNotEqual(first, second)
            self.assertRegex(
                first.name,
                r"^tts_20270102_030405_multi_female_tuanzi_v3_uranu_[0-9a-f]{6}\.mp3$",
            )
            self.assertFalse(first.exists())
            self.assertTrue(first.parent.is_dir())
            with self.assertRaises(vt.TTSValidationError):
                vt.make_output_path(tmp, "v1", "wav")


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "nested" / "cli-output.mp3"
        self.env = {
            vt.ENV_API_KEY: "cli-unit-test-key",
            "VOLC_TTS_OUTPUT_DIR": str(Path(self.tmp.name) / "default-outputs"),
        }

    def test_missing_key_returns_validation_exit_code(self) -> None:
        stderr = StringIO()
        with patch.dict(os.environ, self.env, clear=True):
            os.environ.pop(vt.ENV_API_KEY)
            with patch("volc_tts.sys.stdin") as fake_stdin, redirect_stderr(stderr), redirect_stdout(StringIO()):
                fake_stdin.isatty.return_value = False
                code = vt.main(["你好"])
        self.assertEqual(code, 2)
        self.assertIn("缺少 API Key", stderr.getvalue())
        self.assertNotIn("sk-", stderr.getvalue())

    def test_missing_input_is_argparse_error(self) -> None:
        with redirect_stderr(StringIO()) as stderr:
            with self.assertRaises(SystemExit) as ctx:
                vt.main([])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("请提供待合成文本", stderr.getvalue())

    def test_text_and_file_are_mutually_exclusive(self) -> None:
        with redirect_stderr(StringIO()):
            with self.assertRaises(SystemExit):
                vt.main(["你好", "--ssml", "<speak>你好</speak>"])

    def test_existing_output_requires_overwrite(self) -> None:
        self.out.parent.mkdir(parents=True)
        self.out.write_bytes(b"keep-me")
        stderr = StringIO()
        with patch.dict(os.environ, self.env, clear=True):
            with patch("volc_tts.requests.post") as post, redirect_stderr(stderr), redirect_stdout(StringIO()):
                code = vt.main(["你好", "-o", str(self.out)])
        self.assertEqual(code, 2)
        self.assertIn("已存在", stderr.getvalue())
        self.assertEqual(self.out.read_bytes(), b"keep-me")
        post.assert_not_called()

    def test_successful_cli_run_with_subtitles_and_play(self) -> None:
        stdout = StringIO()
        response = FakeResponse([success_stream(text="你好，豆包。")])
        with patch.dict(os.environ, self.env, clear=True):
            with (
                patch("volc_tts.requests.post", return_value=response) as post,
                patch("volc_tts.play_audio", return_value=None) as player,
                redirect_stdout(stdout),
                redirect_stderr(StringIO()),
            ):
                code = vt.main(
                    [
                        "你好，豆包。",
                        "--voice",
                        "voice-1",
                        "--language",
                        "en",
                        "--output",
                        str(self.out),
                        "--speed",
                        "1.25",
                        "--volume",
                        "0.9",
                        "--pitch",
                        "-2",
                        "--instruction",
                        "温柔一点",
                        "--instruction",
                        "慢一点",
                        "--subtitle",
                        "--silence-duration",
                        "250",
                        "--markdown",
                        "--no-text-normalization",
                        "--no-inline-tag",
                        "--similarity-boost",
                        "--fast-first-packet",
                        "--dialect-boost",
                        "--max-parenthesis",
                        "12",
                        "--session-id",
                        "ctx-1",
                        "--play",
                    ]
                )
        self.assertEqual(code, 0, stdout.getvalue())
        self.assertEqual(self.out.read_bytes(), AUDIO)
        self.assertTrue(Path(self.tmp.name, "nested", "cli-output_subtitles.json").is_file())
        self.assertTrue(Path(self.tmp.name, "nested", "cli-output_subtitles.srt").is_file())
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["voice_settings"]["speed"], 1.25)
        self.assertEqual(payload["voice_settings"]["volume"], 0.9)
        self.assertEqual(payload["voice_settings"]["pitch"], -2)
        self.assertEqual(payload["voice_settings"]["instructions"], ["温柔一点", "慢一点"])
        self.assertFalse(payload["voice_settings"]["fidelity_boost"])
        self.assertTrue(payload["voice_settings"]["similarity_boost"])
        self.assertTrue(payload["voice_settings"]["dialect_boost"])
        self.assertEqual(payload["language_code"], "en")
        self.assertEqual(payload["max_length_to_filter_parenthesis"], 12)
        self.assertEqual(payload["silence_duration"], 250)
        self.assertEqual(payload["session_id"], "ctx-1")
        self.assertTrue(payload["enable_subtitle"])
        self.assertTrue(payload["enable_markdown_filter"])
        self.assertFalse(payload["text_normalization"])
        self.assertFalse(payload["enable_inline_tag"])
        self.assertEqual(post.call_args.kwargs["timeout"], (10.0, 90.0))
        player.assert_called_once_with(str(self.out), "mp3", 24000)
        self.assertIn("合成成功", stdout.getvalue())
        self.assertIn("字幕文件", stdout.getvalue())
        self.assertNotIn("cli-unit-test-key", stdout.getvalue())

    def test_text_file_bom_and_utf8_are_read(self) -> None:
        source = Path(self.tmp.name) / "script.txt"
        source.write_text("从文件读取的文本。\n第二行。", encoding="utf-8-sig")
        response = FakeResponse([success_stream(with_alignment=False)])
        with patch.dict(os.environ, self.env, clear=True):
            with patch("volc_tts.requests.post", return_value=response) as post, redirect_stdout(StringIO()):
                code = vt.main(["-f", str(source), "-o", str(self.out)])
        self.assertEqual(code, 0)
        self.assertEqual(post.call_args.kwargs["json"]["text"], "从文件读取的文本。\n第二行。")

    def test_ssml_argument_is_sent_in_ssml_field(self) -> None:
        response = FakeResponse([success_stream(with_alignment=False)])
        with patch.dict(os.environ, self.env, clear=True):
            with patch("volc_tts.requests.post", return_value=response) as post, redirect_stdout(StringIO()):
                code = vt.main(["--ssml", "<speak>你好</speak>", "-o", str(self.out)])
        self.assertEqual(code, 0)
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["ssml"], "<speak>你好</speak>")
        self.assertNotIn("text", payload)

    def test_pcm_default_parameters_in_cli_payload(self) -> None:
        response = FakeResponse([success_stream(with_alignment=False)])
        out = Path(self.tmp.name) / "raw.pcm"
        with patch.dict(os.environ, self.env, clear=True):
            with patch("volc_tts.requests.post", return_value=response) as post, redirect_stdout(StringIO()):
                code = vt.main(["pcm", "--format", "pcm", "-o", str(out)])
        self.assertEqual(code, 0)
        self.assertEqual(
            post.call_args.kwargs["json"]["output_format"],
            {"format": "pcm", "sample_rate": 24000},
        )

    def test_ogg_opus_default_sample_rate_is_48000(self) -> None:
        response = FakeResponse([success_stream(with_alignment=False)])
        out = Path(self.tmp.name) / "audio.ogg"
        with patch.dict(os.environ, self.env, clear=True):
            with patch("volc_tts.requests.post", return_value=response) as post, redirect_stdout(StringIO()):
                code = vt.main(["测试", "--format", "ogg_opus", "-o", str(out)])
        self.assertEqual(code, 0)
        self.assertEqual(
            post.call_args.kwargs["json"]["output_format"],
            {"format": "ogg_opus", "sample_rate": 48000, "bit_rate": 64000},
        )

    def test_api_error_returns_one_and_formats_hint_on_stderr(self) -> None:
        body = json.dumps(
            {
                "event": "error",
                "error": {
                    "type": "authorization_error",
                    "code": "forbidden",
                    "message": "[resource_id=volc.seedtts3.default] requested resource not granted",
                    "request_id": "cli-403",
                },
            }
        ).encode()
        stderr = StringIO()
        with patch.dict(os.environ, self.env, clear=True):
            with (
                patch("volc_tts.requests.post", return_value=FakeResponse(status_code=403, content=body)),
                redirect_stderr(stderr),
                redirect_stdout(StringIO()),
            ):
                code = vt.main(["你好"])
        self.assertEqual(code, 1)
        self.assertIn("HTTP 403", stderr.getvalue())
        self.assertIn("开通", stderr.getvalue())
        self.assertIn("处理建议", stderr.getvalue())
        self.assertNotIn("cli-unit-test-key", stderr.getvalue())
        self.assertFalse(self.out.exists())

    def test_auto_output_path_and_no_play_when_off(self) -> None:
        stdout = StringIO()
        with patch.dict(os.environ, self.env, clear=True):
            with (
                patch("volc_tts.requests.post", return_value=FakeResponse([success_stream()])) as post,
                patch("volc_tts.play_audio") as player,
                redirect_stdout(stdout),
                redirect_stderr(StringIO()),
            ):
                code = vt.main(["自动输出"])
        self.assertEqual(code, 0)
        default_dir = Path(self.env["VOLC_TTS_OUTPUT_DIR"])
        files = list(default_dir.glob("tts_*.mp3"))
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].read_bytes(), AUDIO)
        self.assertIn(str(files[0]), stdout.getvalue())
        self.assertEqual(post.call_args.kwargs["headers"]["X-Api-Key"], "cli-unit-test-key")
        player.assert_not_called()


if __name__ == "__main__":
    unittest.main()
