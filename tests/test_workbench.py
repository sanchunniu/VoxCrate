"""Offline checks for VoxCrate's core and its Qt integration.

No provider credentials are required and no network requests are sent.
"""

from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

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
        request = SynthesisRequest("fake", "你好，朗读仓。", "fake-voice", "fake-wav", {})
        artifact = self.service.synthesize(request)
        self.assertTrue(artifact.path.exists())
        self.assertGreater(artifact.size_bytes, 0)
        self.assertAlmostEqual(artifact.duration_seconds, 0.08, places=2)
        self.assertEqual(len(self.service.history.list()), 1)
        self.assertEqual(self.service.history.list()[0].text, "你好，朗读仓。")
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

    def test_preview_worker_uses_configured_folder_without_history(self) -> None:
        from voice_workbench.ui.workers import SynthesisWorker
        preview_dir = self.root / "custom_preview"
        self.service.settings.preview_dir = str(preview_dir)
        request = SynthesisRequest("fake", "试听测试", "fake-voice", "fake-wav", {})
        worker = SynthesisWorker(self.service, request, preview=True)
        results = []
        worker.succeeded.connect(results.append)
        worker.run()
        self.assertEqual(len(results), 1)
        artifact = results[0]
        self.assertEqual(artifact.path.parent.resolve(), preview_dir.resolve())
        self.assertTrue(artifact.path.name.startswith("试听_"))
        self.assertTrue(artifact.path.is_file())
        self.assertEqual(self.service.history.list(), [])

    def test_hidden_subprocess_helper_sets_windows_flag(self) -> None:
        from voice_workbench.subprocess_utils import run_hidden
        with patch("voice_workbench.subprocess_utils.subprocess.run") as run:
            run.return_value = "ok"
            result = run_hidden(["ffmpeg", "-version"], capture_output=True)
        self.assertEqual(result, "ok")
        kwargs = run.call_args.kwargs
        if os.name == "nt":
            self.assertTrue(kwargs["creationflags"] & 0x08000000)
        else:
            self.assertNotIn("creationflags", kwargs)

    @unittest.skipUnless(os.name == "nt", "Windows SAPI integration")
    def test_windows_sapi_com_generates_real_audio_for_installed_voice(self) -> None:
        import shutil
        if not shutil.which("powershell.exe"):
            self.skipTest("Windows PowerShell is not available")
        from voice_workbench.models import SynthesisRequest
        from voice_workbench.providers.system import SystemProvider

        provider = SystemProvider()
        voices = provider.voices()
        chinese = next((voice for voice in voices if voice.language.lower().startswith("zh")), None)
        if chinese is None:
            self.skipTest("No installed Chinese SAPI voice to exercise")
        request = SynthesisRequest(
            "system", "同学们好，欢迎来到朗读仓。", chinese.id, "windows-sapi",
            {"rate": 0, "volume": 100},
        )
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "sapi.wav"
            artifact = provider._synthesize_once(
                request, output, {}, lambda _value, _message: None, threading.Event(),
            )
            self.assertEqual(Path(artifact.path), output)
            self.assertGreater(output.stat().st_size, 1000)
            self.assertGreater(artifact.duration_seconds, 0.2)
            with wave.open(str(output), "rb") as stream:
                self.assertEqual(stream.getnchannels(), 1)
                self.assertGreater(stream.getnframes(), 1000)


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
                               preview_dir=str(self.root / "preview"),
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

    def test_window_icon_adapts_and_keeps_player_info_visible(self) -> None:
        from PyQt6.QtTest import QTest
        from voice_workbench.ui.main_window import (
            COLLAPSED_SIDEBAR, COMPACT_SIDEBAR, WIDE_SIDEBAR,
        )
        from voice_workbench.ui.controls import TouchScrollArea
        self.assertFalse(self.window.windowIcon().isNull())
        self.assertFalse(self.window.brand_icon.pixmap().isNull())
        self.window.resize(1500, 950)
        self.app.processEvents()
        self.assertEqual(self.window.sidebar.width(), WIDE_SIDEBAR)
        self.assertFalse(self.window._sidebar_collapsed)
        self.window._toggle_sidebar()
        self.assertTrue(self.window._sidebar_collapsed)
        animation = self.window._sidebar_animation
        self.assertEqual(animation.state(), animation.State.Running)
        self.assertGreater(animation.duration(), 0)
        for _ in range(80):
            if animation.state() != animation.State.Running:
                break
            QTest.qWait(20)
        self.app.processEvents()
        self.assertEqual(self.window.sidebar.width(), COLLAPSED_SIDEBAR)
        self.assertFalse(self.window.brand_name.isVisible())
        self.window._toggle_sidebar()
        for _ in range(80):
            if animation.state() != animation.State.Running:
                break
            QTest.qWait(20)
        self.app.processEvents()
        self.assertFalse(self.window._sidebar_collapsed)
        self.assertEqual(self.window.sidebar.width(), WIDE_SIDEBAR)
        self.assertTrue(self.window.brand_name.isVisible())
        # At a narrow window the navigation must stay expanded by default and
        # following window resizes must not silently override the user choice.
        self.window.resize(900, 500)
        QTest.qWait(80)
        self.app.processEvents()
        self.assertFalse(self.window._sidebar_collapsed)
        self.assertEqual(self.window.sidebar.width(), COMPACT_SIDEBAR)
        self.assertTrue(self.window.brand_name.isVisible())
        player = self.window.studio.player
        for widget in (
            player.play_button, player.save_button, player.open_button,
        ):
            self.assertGreaterEqual(widget.height(), 44)
        self.assertTrue(player.title_label.isVisible())
        self.assertGreater(player.title_label.width(), 0)
        self.assertGreater(player.subtitle_label.width(), 0)
        # On a 1366x768 laptop at 150% scaling the app gets about
        # 1264x656 logical pixels. With the compact rail, the home page
        # should fit completely, not hide its last row behind a scrollbar.
        self.window.resize(1264, 656)
        self.window.navigate("studio")
        QTest.qWait(150)
        self.app.processEvents()
        self.assertFalse(self.window._sidebar_collapsed)
        self.assertEqual(self.window.sidebar.width(), COMPACT_SIDEBAR)
        scroll = self.window.studio.findChild(TouchScrollArea)
        self.assertEqual(scroll.verticalScrollBar().maximum(), 0)

    def test_library_reflows_cards_after_hidden_resize(self) -> None:
        from voice_workbench.ui.pages.library import LibraryPage
        page = LibraryPage(self.service)
        page.hide()
        page.resize(1040, 700)
        page._update_columns(force=True)
        self.assertEqual(page._columns, 3)
        page.resize(760, 700)
        page._update_columns(force=True)
        self.assertEqual(page._columns, 2)
        page.show()
        self.app.processEvents()
        self.app.processEvents()
        self.assertEqual(page._columns, 2)
        # The grid must use the new two-column layout, not just remember
        # the new count while leaving cards in old rows/columns.
        for index, card in enumerate(page._cards[:3]):
            row, column, _row_span, _column_span = page.grid.getItemPosition(
                page.grid.indexOf(card)
            )
            self.assertEqual((row, column), (index // 2, index % 2))
        page.close()
        page.deleteLater()
        self.app.processEvents()

    def test_brand_and_custom_touch_controls(self) -> None:
        from voice_workbench import APP_AUTHOR, APP_NAME, BILIBILI_URL, PROJECT_URL, __version__
        from voice_workbench.ui.controls import (
            NavButton, SidebarToggleButton, TouchCheckBox, TouchComboBox,
            TouchDoubleSpinBox, TouchScrollArea, TransportButton,
        )
        self.assertTrue(APP_NAME.startswith("朗读仓 VoxCrate"))
        self.assertIn("VoxCrate", self.window.windowTitle())
        self.assertNotIn("声笺", self.window.windowTitle())
        self.assertEqual(__version__, "1.0.0")
        self.assertEqual(APP_AUTHOR, "三春牛-创客")
        self.assertEqual(BILIBILI_URL, "https://space.bilibili.com/650793568")
        self.assertEqual(PROJECT_URL, "https://github.com/sanchunniu/VoxCrate")
        self.assertTrue(all(isinstance(button, NavButton) for button in self.window.nav_buttons.values()))
        self.assertIsInstance(self.window.sidebar_toggle, SidebarToggleButton)
        self.assertIsInstance(self.window.studio.findChild(TouchScrollArea), TouchScrollArea)
        self.assertIsInstance(self.window.studio.provider_combo, TouchComboBox)
        studio = self.window.studio
        studio.provider_combo.setCurrentIndex(studio.provider_combo.findData("volc"))
        self.app.processEvents()
        speed = self.window.studio._option_widgets["speed"][1]
        self.assertIsInstance(speed, TouchDoubleSpinBox)
        self.assertGreaterEqual(self.window.studio.provider_combo.height(), 44)
        self.assertIsInstance(self.window.settings.auto_play, TouchCheckBox)
        self.assertGreaterEqual(self.window.settings.auto_play.sizeHint().height(), 44)
        self.assertIsInstance(self.window.studio.player.play_button, TransportButton)
        self.assertIsInstance(self.window.history.player.play_button, TransportButton)
        # The controls paint themselves; none should be blank at their real size.
        for widget in (self.window.nav_buttons["studio"], self.window.studio.provider_combo,
                       self.window.settings.auto_play, speed, self.window.studio.player.play_button):
            pixmap = widget.grab()
            self.assertFalse(pixmap.isNull())
            self.assertGreater(pixmap.width(), 16)
            self.assertGreater(pixmap.height(), 16)

    def test_touch_drag_uses_page_scroll_instead_of_pressing_combo(self) -> None:
        from PyQt6.QtCore import QEvent, QPointF, Qt
        from PyQt6.QtGui import QMouseEvent
        from PyQt6.QtWidgets import QApplication
        from voice_workbench.ui.controls import TouchScrollArea
        self.window.resize(900, 600)
        self.app.processEvents()
        self.app.processEvents()
        studio = self.window.studio
        area = studio.findChild(TouchScrollArea)
        bar = area.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        bar.setValue(0)
        combo = studio.provider_combo
        provider_before = combo.currentData()
        local = QPointF(combo.width() / 2, combo.height() / 2)
        global_pos = QPointF(combo.mapToGlobal(combo.rect().center()))
        def send(event_type, point, glob, button, buttons):
            QApplication.sendEvent(combo, QMouseEvent(
                event_type, point, glob, button, buttons, Qt.KeyboardModifier.NoModifier,
            ))
        send(QEvent.Type.MouseButtonPress, local, global_pos, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton)
        current = local
        for _ in range(7):
            time.sleep(0.012)
            current = QPointF(current.x(), current.y() - 18)
            global_pos = QPointF(global_pos.x(), global_pos.y() - 18)
            send(QEvent.Type.MouseMove, current, global_pos, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton)
            self.app.processEvents()
        dragged_to = bar.value()
        self.assertGreater(dragged_to, 0)
        send(QEvent.Type.MouseButtonRelease, current, global_pos, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)
        self.app.processEvents()
        self.assertEqual(combo.currentData(), provider_before)
        self.assertIsNone(self.app.activePopupWidget())
        # Momentum carries the short drag further down the page.
        time.sleep(0.35)
        self.app.processEvents()
        self.assertGreater(bar.value(), dragged_to)

    def test_wheel_and_editor_pointer_scroll_are_controlled(self) -> None:
        from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
        from PyQt6.QtGui import QMouseEvent, QWheelEvent
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QApplication
        from voice_workbench.ui.controls import TouchScrollArea

        self.window.resize(900, 500)
        self.window.navigate("studio")
        QTest.qWait(100)
        self.app.processEvents()
        studio = self.window.studio
        area = studio.findChild(TouchScrollArea)
        bar = area.verticalScrollBar()
        bar.setValue(0)
        viewport = area.viewport()
        local = QPointF(viewport.rect().center())
        wheel = QWheelEvent(
            local,
            QPointF(viewport.mapToGlobal(local.toPoint())),
            QPoint(0, 0),
            QPoint(0, -120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        QApplication.sendEvent(viewport, wheel)
        self.app.processEvents()
        # One notch eases into place instead of jumping 64 pixels immediately.
        self.assertGreaterEqual(bar.value(), 0)
        self.assertLess(bar.value(), 64)
        # On a busy desktop the animation timer can be scheduled a little
        # later than wall-clock time; wait for its first nonzero frame rather
        # than requiring it to run within one fixed sleep.
        deadline = time.monotonic() + 0.6
        while bar.value() == 0 and time.monotonic() < deadline:
            QTest.qWait(10)
            self.app.processEvents()
        self.assertGreater(bar.value(), 0)
        self.assertLess(bar.value(), 64)
        QTest.qWait(400)
        self.app.processEvents()
        self.assertEqual(bar.value(), 64)

        editor = studio.editor
        editor.setPlainText("\n".join(
            f"第{index}行：这是检查输入框手指跟手程度与滚动惯性的课堂朗读文本。"
            for index in range(1, 81)
        ))
        QTest.qWait(80)
        inner = editor.verticalScrollBar()
        inner.setValue(0)
        self.assertGreater(inner.maximum(), 50)
        editor.setFocus(Qt.FocusReason.MouseFocusReason)
        viewport = editor.viewport()
        point = QPointF(viewport.rect().center())
        global_point = QPointF(viewport.mapToGlobal(point.toPoint()))

        def send_mouse(event_type, local_point, global_point_, button, buttons):
            QApplication.sendEvent(viewport, QMouseEvent(
                event_type, local_point, global_point_, button, buttons,
                Qt.KeyboardModifier.NoModifier,
            ))

        send_mouse(QEvent.Type.MouseButtonPress, point, global_point,
                   Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton)
        for _ in range(6):
            time.sleep(0.012)
            point = QPointF(point.x(), point.y() - 5)
            global_point = QPointF(global_point.x(), global_point.y() - 5)
            send_mouse(QEvent.Type.MouseMove, point, global_point,
                       Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton)
            self.app.processEvents()
        dragged = inner.value()
        self.assertGreater(dragged, 0)
        self.assertFalse(editor.textCursor().hasSelection())
        # Lift right after one more small movement.  On a busy CI machine a
        # final processEvents() can take longer than the finger-rest cutoff,
        # which would make this deterministic inertia check flaky.
        point = QPointF(point.x(), point.y() - 2)
        global_point = QPointF(global_point.x(), global_point.y() - 2)
        send_mouse(QEvent.Type.MouseMove, point, global_point,
                   Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton)
        send_mouse(QEvent.Type.MouseButtonRelease, point, global_point,
                   Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)
        released = inner.value()
        QTest.qWait(320)
        self.app.processEvents()
        # A short drag must remain under control after lift-off, with a
        # comfortable but bounded inertia (never shoot to the end).
        self.assertGreater(inner.value(), released)
        self.assertLessEqual(inner.value(), dragged + 90)
        self.assertLessEqual(inner.value(), inner.maximum())

    def test_popup_surface_alignment_and_touch_scroll(self) -> None:
        from PyQt6.QtCore import QPoint, Qt
        from PyQt6.QtTest import QTest
        self.window.resize(900, 650)
        self.window.navigate("studio")
        self.app.processEvents()
        provider = self.window.studio.provider_combo
        provider.setCurrentIndex(provider.findData("volc"))
        self.app.processEvents()
        combo = self.window.studio.voice_combo
        combo.showPopup()
        self.app.processEvents()
        popup = combo._popup
        self.assertIsNotNone(popup)
        self.assertTrue(popup.isVisible())
        # The popup paints an opaque surface even on systems with compositing.
        image = popup.grab().toImage()
        centre = image.pixelColor(image.width() // 2, image.height() // 2)
        surface = image.pixelColor(image.width() // 2, image.height() - 3)
        self.assertEqual(centre.alpha(), 255)
        self.assertEqual(surface.alpha(), 255)
        self.assertEqual((surface.red(), surface.green(), surface.blue()), (255, 253, 248))
        # Every choice is comfortably tall, and the menu is anchored to the
        # field edge rather than to the currently selected row.
        rows = combo.popup_list()
        self.assertTrue(all(rows.sizeHintForRow(i) == 46 for i in range(rows.count())))
        combo_top = combo.mapToGlobal(QPoint(0, 0)).y()
        combo_bottom = combo_top + combo.height()
        geometry = popup.geometry()
        self.assertTrue(
            abs(geometry.top() - combo_bottom) <= 1
            or abs(geometry.top() - (combo_top - geometry.height())) <= 1
        )
        # A finger starting on an option scrolls the list instead of picking it.
        before = combo.currentIndex()
        viewport = rows.viewport()
        bar = rows.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        start = QPoint(40, min(80, viewport.height() - 20))
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
        for step in range(1, 5):
            time.sleep(0.014)
            QTest.mouseMove(viewport, start - QPoint(0, step * 20))
            self.app.processEvents()
        dragged = bar.value()
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton,
                           pos=start - QPoint(0, 80))
        self.app.processEvents()
        self.assertGreater(dragged, 0)
        self.assertLess(dragged, bar.maximum())  # A short drag must not teleport.
        self.assertTrue(popup.isVisible())
        self.assertEqual(combo.currentIndex(), before)
        QTest.qWait(350)
        self.app.processEvents()
        self.assertGreater(bar.value(), dragged)  # Gentle controlled momentum.
        # A quick finger flick should be allowed to travel across a long
        # popup list, while the drag itself still tracks the pointer exactly.
        self.assertLessEqual(bar.value() - dragged, 540)
        # A normal single click remains a choice.
        target = rows.visualItemRect(rows.item(1)).center()
        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=target)
        self.app.processEvents()
        self.assertEqual(combo.currentIndex(), 1)
        self.assertIsNone(combo._popup)

    def test_directory_preferences_and_about_information(self) -> None:
        from PyQt6.QtWidgets import QAbstractButton, QLabel
        page = self.window.settings
        self.window.navigate("settings")
        self.app.processEvents()
        self.assertEqual(page.output_edit.text(), str(self.root / "audio"))
        self.assertEqual(page.preview_edit.text(), str(self.root / "preview"))
        new_output = self.root / "exported"
        new_preview = self.root / "audition"
        page.output_edit.setText(str(new_output))
        page.preview_edit.setText(str(new_preview))
        page._save_preferences()
        self.assertEqual(self.service.settings.output_dir, str(new_output))
        self.assertEqual(self.service.settings.preview_dir, str(new_preview))
        self.assertTrue(new_output.is_dir())
        self.assertTrue(new_preview.is_dir())
        about_text = "\n".join(
            [item.text() for item in page.findChildren(QLabel)]
            + [item.text() for item in page.findChildren(QAbstractButton)]
        )
        for expected in ("三春牛-创客", "1.0.0", "2027-01-01", "B站主页", "GitHub"):
            self.assertIn(expected, about_text)

    def test_history_reentry_refresh_click_and_open_location(self) -> None:
        from voice_workbench.ui.pages.history import HistoryRow
        from voice_workbench.ui.controls import TransportButton
        self.window.navigate("settings")
        request = SynthesisRequest("fake", "重进历史也应刷新", "fake-voice", "fake-wav", {})
        artifact = self.service.synthesize(request)
        self.window.navigate("history")
        self.app.processEvents()
        history = self.window.history
        self.assertEqual(len(history._rows), 1)
        row = history._rows[0]
        self.assertIsInstance(row, HistoryRow)
        self.assertIsInstance(row.play_button, TransportButton)
        with patch.object(history.player, "load_artifact") as load:
            row.play_button.click()
        load.assert_called_once()
        loaded_artifact = load.call_args.args[0]
        self.assertEqual(Path(loaded_artifact.path), Path(artifact.path))
        self.assertEqual(load.call_args.kwargs, {"autoplay": True, "title": "重进历史也应刷新"})
        # "Open location" must use the desktop shell so Explorer comes to the
        # foreground instead of an error dialog from a mismatched console child.
        player = history.player
        player.artifact = artifact
        if os.name == "nt":
            with patch("voice_workbench.ui.widgets.os.startfile", create=True) as launcher:
                player.open_location()
            launcher.assert_called_once()
            self.assertEqual(
                Path(launcher.call_args.args[0]).resolve(),
                Path(artifact.path).resolve().parent,
            )
        else:
            with patch("voice_workbench.ui.widgets.QDesktopServices.openUrl") as open_url:
                player.open_location()
            open_url.assert_called_once()

    def test_legacy_output_folder_migrates_and_preview_is_added(self) -> None:
        legacy = {
            "output_dir": str(self.root / "output" / "workbench"),
            "auto_play": False,
        }
        settings = AppSettings.from_dict(legacy)
        self.assertNotEqual(Path(settings.output_dir), Path(legacy["output_dir"]))
        self.assertTrue(settings.preview_dir)
        self.assertFalse(settings.auto_play)
        custom = str(self.root / "my_voices")
        self.assertEqual(AppSettings.from_dict({"output_dir": custom}).output_dir, custom)

    def test_player_volume_popup_and_loop_modes(self) -> None:
        player = self.window.studio.player
        player.volume_button.set_volume(0.42)
        player.set_volume(0.42)
        self.assertAlmostEqual(player.audio_output.volume(), 0.42, places=2)
        player._toggle_volume_popup()
        self.app.processEvents()
        self.assertTrue(player._volume_popup.isVisible())
        player._ensure_loop_menu()
        for mode in ("off", "one", "all"):
            player.set_loop_mode(mode)
            self.assertEqual(player._loop_mode, mode)
            self.assertTrue(player._loop_actions[mode].isChecked())
        player.set_loop_mode("invalid")
        self.assertEqual(player._loop_mode, "off")
        player._volume_popup.hide()

    def test_automatic_volc_options_are_resolved_to_legal_values(self) -> None:
        studio = self.window.studio
        mp3 = studio._resolve_options("volc", {"format": "mp3", "bit_rate": "", "sample_rate": 24000})
        self.assertEqual(mp3["bit_rate"], 64000)
        ogg = studio._resolve_options("volc", {"format": "ogg_opus", "bit_rate": "", "sample_rate": 16000})
        self.assertEqual((ogg["sample_rate"], ogg["bit_rate"]), (48000, 160000))
        pcm = studio._resolve_options("volc", {"format": "pcm", "bit_rate": 160000, "sample_rate": 24000})
        self.assertEqual(pcm["bit_rate"], "")

    def test_single_instance_mutex_rejects_second_owner(self) -> None:
        from voice_workbench.single_instance import SingleInstance
        first = SingleInstance("VoxCrate.UnitTest")
        second = SingleInstance("VoxCrate.UnitTest")
        try:
            self.assertTrue(first.acquire())
            self.assertFalse(second.acquire())
        finally:
            first.release()
            second.release()


if __name__ == "__main__":
    unittest.main()
