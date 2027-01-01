"""Offline checks for 声笺's core and its Qt integration.

No provider credentials are required and no network requests are sent.
"""

from __future__ import annotations

import os
import tempfile
import threading
import unittest
import wave
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from voice_workbench.audio import audio_duration
from voice_workbench.base import TTSProvider
from voice_workbench.models import (
    AudioArtifact, ModelSpec, ProviderError, SynthesisRequest, VoiceSpec,
)
from voice_workbench.providers.baidu import BaiduProvider
from voice_workbench.registry import ProviderRegistry
from voice_workbench.service import WorkbenchService
from voice_workbench.storage.history import HistoryStore
from voice_workbench.storage.secrets import SecretStore
from voice_workbench.storage.settings import AppSettings, SettingsStore
from voice_workbench.textutil import split_text


class FakeProvider(TTSProvider):
    id = "fake"
    name = "离线模拟引擎"
    description = "仅用于离线测试。"
    needs_key = False

    def models(self) -> tuple[ModelSpec, ...]:
        return (ModelSpec("fake-wav", "模拟 WAV", max_chars=8, default_format="wav",
                          formats=("wav",), sample_rates=(16000,), default_sample_rate=16000),)

    def voices(self) -> tuple[VoiceSpec, ...]:
        return (VoiceSpec("fake-voice", "模拟音色", "zh-CN", "女"),)

    def _synthesize_once(self, request, output_path, credentials, progress, cancel) -> AudioArtifact:
        if cancel.is_set():
            from voice_workbench.models import CancelledError
            raise CancelledError()
        progress(40, "模拟合成中")
        rate, seconds = 16000, 0.08
        with wave.open(str(output_path), "wb") as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(rate)
            stream.writeframes(b"\x00\x00" * int(rate * seconds))
        return AudioArtifact(Path(output_path), self.id, request.voice_id, request.model_id,
                             "wav", rate, 1, seconds, request.text)


class CatalogueTests(unittest.TestCase):
    def test_six_providers_have_models_and_voices(self) -> None:
        registry = ProviderRegistry()
        self.assertEqual([p.id for p in registry.all()],
                         ["volc", "deepseek", "baidu", "xfyun", "edge", "system"])
        for provider in registry.all():
            self.assertTrue(provider.models(), provider.id)
            self.assertTrue(provider.voices(), provider.id)
        self.assertEqual(len(registry.get("volc").voices()), 67)
        self.assertEqual(len(registry.get("baidu").models()), 3)
        self.assertEqual(len(registry.get("baidu").voices()), 47)
        self.assertIn("xiaoyan", [v.id for v in registry.get("xfyun").voices()])

    def test_baidu_models_defaults_are_valid_and_limits_enforced(self) -> None:
        provider = BaiduProvider()
        voice = provider.voices()[0].id
        for model in provider.models():
            request = SynthesisRequest("baidu", "你好，欢迎使用语音合成。", voice,
                                       model.id, provider.options_for(model.id))
            self.assertEqual(provider.validate_request(request).id, model.id)
        with self.assertRaises(ProviderError):
            provider.validate_request(SynthesisRequest(
                "baidu", "你好", voice, "baidu-stream", {"format": "wav"}))
        with self.assertRaises(ProviderError):
            provider.validate_request(SynthesisRequest(
                "baidu", "你好", voice, "baidu-sync", {"format": "wav", "sample_rate": 8000}))
        with self.assertRaises(ProviderError):
            provider.validate_request(SynthesisRequest(
                "baidu", "你好", voice, "baidu-long", {"format": "pcm", "sample_rate": 24000}))
        self.assertEqual(provider._long_format("mp3", 16000), "mp3-16k")
        self.assertEqual(provider._long_format("pcm", 8000), "pcm-8k")

    def test_split_respects_character_and_gbk_byte_limits(self) -> None:
        text = "汉" * 120
        parts = split_text(text, BaiduProvider().models()[0].max_chars,
                           BaiduProvider().models()[0].max_bytes, "gbk")
        self.assertGreater(len(parts), 1)
        self.assertEqual("".join(parts), text)
        self.assertTrue(all(len(part) <= 55 and len(part.encode("gbk")) <= 110 for part in parts))


class ServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.registry = ProviderRegistry()
        self.registry._providers["fake"] = FakeProvider()
        settings = SettingsStore(self.root / "settings.json").load()
        settings.output_dir = str(self.root / "audio")
        self.service = WorkbenchService(
            registry=self.registry, secrets=SecretStore(),
            settings=SettingsStore(self.root / "settings.json"),
            history=HistoryStore(self.root / "history.json"),
        )
        self.service.settings = settings

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_short_synthesis_saves_history_and_artifact(self) -> None:
        request = SynthesisRequest("fake", "你好，声笺。", "fake-voice", "fake-wav", {})
        artifact = self.service.synthesize(request)
        self.assertTrue(artifact.path.exists())
        self.assertGreater(artifact.size_bytes, 0)
        self.assertAlmostEqual(artifact.duration_seconds, 0.08, places=2)
        self.assertEqual(len(self.service.history.list()), 1)
        self.assertEqual(self.service.history.list()[0].text, "你好，声笺。")
        saved = self.root / "另存为.wav"
        from voice_workbench.audio import atomic_copy
        atomic_copy(artifact.path, saved)
        self.assertEqual(saved.read_bytes(), artifact.path.read_bytes())

    def test_long_text_is_split_and_merged(self) -> None:
        request = SynthesisRequest("fake", "abcdefghijkl", "fake-voice", "fake-wav", {})
        artifact = self.service.synthesize(request)
        self.assertEqual(artifact.segment_count, 2)
        self.assertAlmostEqual(audio_duration(artifact.path), 0.16, places=2)
        self.assertTrue(artifact.path.exists())
        self.assertEqual(list(artifact.path.parent.glob("*.part")), [])

    def test_cancelled_before_start_never_calls_provider(self) -> None:
        from voice_workbench.models import CancelledError
        request = SynthesisRequest("fake", "你好", "fake-voice", "fake-wav", {})
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(CancelledError):
            self.service.registry.get("fake").synthesize(
                request, self.root / "cancel.wav", {}, cancel=cancel)
        self.assertFalse((self.root / "cancel.wav").exists())

    def test_option_preferences_are_per_model(self) -> None:
        settings = AppSettings()
        settings.remember_options("baidu", "baidu-sync", {"format": "mp3"})
        settings.remember_options("baidu", "baidu-stream", {"format": "pcm"})
        self.assertEqual(settings.options_for("baidu", "baidu-sync")["format"], "mp3")
        self.assertEqual(settings.options_for("baidu", "baidu-stream")["format"], "pcm")
        store = SettingsStore(self.root / "roundtrip.json")
        store.save(settings)
        loaded = store.load()
        self.assertEqual(loaded.options_for("baidu", "baidu-stream")["format"], "pcm")

    def test_history_entry_supports_size_and_favorite(self) -> None:
        request = SynthesisRequest("fake", "收藏测试", "fake-voice", "fake-wav", {})
        self.service.synthesize(request)
        entry = self.service.history.list()[0]
        self.assertGreater(entry.size_bytes, 0)
        self.assertTrue(self.service.history.set_favorite(entry.id, True))
        self.assertTrue(self.service.history.list()[0].favorite)
        self.assertFalse(self.service.history.set_favorite("missing", True))
        self.service.history.clear(keep_favorites=True)
        self.assertEqual(len(self.service.history.list()), 1)

    def test_batch_worker_creates_one_audio_per_line(self) -> None:
        from voice_workbench.ui.workers import BatchWorker
        lines = ["第一课", "第二课", "第三课"]
        requests = [SynthesisRequest("fake", line, "fake-voice", "fake-wav", {})
                    for line in lines]
        folder = self.root / "batch"
        worker = BatchWorker(self.service, requests, folder)
        results = []
        worker.done.connect(results.append)
        worker.run()
        self.assertEqual(len(results), 1)
        self.assertEqual(len(results[0]["artifacts"]), 3)
        self.assertEqual(results[0]["failures"], [])
        self.assertEqual(len(list(folder.glob("*.wav"))), 3)

    def test_dialogue_worker_merges_turns_into_one_wav(self) -> None:
        import shutil
        if not shutil.which("ffmpeg"):
            self.skipTest("FFmpeg is not installed")
        from voice_workbench.dialogue import DialogueRole
        from voice_workbench.ui.workers import DialogueWorker
        from voice_workbench.audio import audio_duration
        roles = [
            DialogueRole("老师", "fake", "fake-voice", "fake-wav", {"format": "wav"}),
            DialogueRole("学生", "fake", "fake-voice", "fake-wav", {"format": "wav"}),
        ]
        script = "老师：同学们好。\n学生：老师好！\n老师：请打开课本。"
        worker = DialogueWorker(self.service, roles, script, self.root / "dialogue.wav")
        results = []
        failures = []
        worker.succeeded.connect(results.append)
        worker.failed.connect(lambda message, hint: failures.append((message, hint)))
        worker.run()
        self.assertEqual(failures, [])
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0].path.exists())
        # 3 turns x 0.08s + 2 pauses x 0.22s = 0.68s.
        self.assertAlmostEqual(audio_duration(results[0].path), 0.68, places=2)
        self.assertEqual(len(self.service.history.list()), 1)


class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PyQt6.QtWidgets import QApplication
        from voice_workbench.ui.theme import apply_theme
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self) -> None:
        from voice_workbench.ui.main_window import MainWindow
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        registry = ProviderRegistry()
        registry._providers["fake"] = FakeProvider()
        settings = AppSettings(provider_id="fake", output_dir=str(self.root / "audio"),
                               auto_play=False, last_text="")
        self.service = WorkbenchService(
            registry=registry, secrets=SecretStore(),
            settings=SettingsStore(self.root / "settings.json"),
            history=HistoryStore(self.root / "history.json"),
        )
        self.service.settings = settings
        self.window = MainWindow(self.service)
        self.window.show()
        self.app.processEvents()

    def tearDown(self) -> None:
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.temp.cleanup()

    def test_all_six_pages_can_be_navigated(self) -> None:
        self.assertEqual(self.window.stack.count(), 6)
        for key, page in self.window.pages.items():
            self.window.navigate(key)
            self.assertIs(self.window.stack.currentWidget(), page)
            self.assertTrue(self.window.nav_buttons[key].isChecked())
        self.assertEqual(self.window.studio.provider_combo.currentData(), "fake")

    def test_studio_provider_model_voice_cycle(self) -> None:
        studio = self.window.studio
        baidu_index = studio.provider_combo.findData("baidu")
        self.assertGreater(baidu_index, 0)
        studio.provider_combo.setCurrentIndex(baidu_index)
        self.app.processEvents()
        self.assertEqual(studio.model_combo.count(), 3)
        self.assertEqual([studio.model_combo.itemData(i) for i in range(3)],
                         ["baidu-sync", "baidu-long", "baidu-stream"])
        self.assertEqual(studio.voice_combo.count(), 47)
        long_index = studio.model_combo.findData("baidu-long")
        studio.model_combo.setCurrentIndex(long_index)
        self.app.processEvents()
        self.assertEqual(studio.model_combo.currentData(), "baidu-long")
        self.assertGreater(studio.advanced_layout.count(), 0)

    def test_studio_counter_and_generate_button(self) -> None:
        studio = self.window.studio
        sample = "同学们好，欢迎来到今天的课堂。"
        studio.editor.setPlainText(sample)
        self.app.processEvents()
        self.assertIn(str(len(sample)), studio.char_label.text())
        self.assertTrue(studio.generate_button.isEnabled())
        studio.editor.setPlainText("")
        self.app.processEvents()
        self.assertFalse(studio.generate_button.isEnabled())

    def test_batch_lines_ignore_blank_and_duplicate_entries(self) -> None:
        page = self.window.batch
        page.editor.setPlainText("第一句\n\n 第一句 \n第二句")
        self.assertEqual(page._lines(), ["第一句", "第一句", "第二句"])
        page._deduplicate()
        self.assertEqual(page._lines(), ["第一句", "第二句"])
        self.assertEqual(page.count_label.text(), "2 条")

    def test_history_refreshes_after_synthesis(self) -> None:
        request = SynthesisRequest("fake", "历史记录测试", "fake-voice", "fake-wav", {})
        artifact = self.service.synthesize(request)
        self.window._on_history_changed()
        self.app.processEvents()
        self.assertEqual(len(self.window.history._all_entries), 1)
        self.assertEqual(self.window.history._all_entries[0].id, self.service.history.list()[0].id)
        self.assertEqual(artifact.provider_id, "fake")


if __name__ == "__main__":
    unittest.main()
