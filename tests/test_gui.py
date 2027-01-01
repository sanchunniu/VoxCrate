from __future__ import annotations

import unittest

import voices
import volc_tts as vt

try:
    import tkinter as tk
except ModuleNotFoundError:
    tk = None

if tk is not None:
    import tts_gui

    @unittest.skipIf(tts_gui is None, "tkinter is not available")
    class GuiTests(unittest.TestCase):
        def setUp(self) -> None:
            try:
                self.root = tk.Tk()
            except tk.TclError as exc:
                self.skipTest(f"Tk display unavailable: {exc}")
            self.root.withdraw()
            self.app = tts_gui.TTSApp(self.root)
            self.root.update_idletasks()

        def tearDown(self) -> None:
            try:
                self.root.destroy()
            except tk.TclError:
                pass

        def test_initial_state_and_voice_catalogue(self) -> None:
            self.assertEqual(len(voices.VOICES), 67)
            self.assertEqual(len(self.app.voice_combo.cget("values")), 67)
            selected = self.app._selected_voice()
            self.assertIsNotNone(selected)
            self.assertEqual(selected.voice_id, tts_gui.DEFAULT_VOICE)
            editor_text = self.app.text_widget.get("1.0", "end-1c")
            self.assertEqual(len(editor_text), 40)
            self.assertEqual(self.app.count_var.get(), "40 / 10000")
            self.assertEqual(self.app.format_var.get(), "mp3")
            self.assertEqual(str(self.app.br_combo.cget("state")), "readonly")
            payload = self.app._config_from_form()
            self.assertNotIn("voice_settings", payload.to_payload())

        def test_language_filter_and_voice_round_trip(self) -> None:
            self.app.voice_filter_var.set("英语（美式口音）")
            self.app._on_filter_changed()
            filtered = self.app._filtered_voices
            self.assertEqual(len(filtered), 27)
            self.assertTrue(all("英语" in voice.language for voice in filtered))
            self.app.voice_var.set(tts_gui._voice_label(filtered[0]))
            self.app._on_voice_selected()
            self.assertEqual(self.app._selected_voice(), filtered[0])
            self.assertEqual(
                self.app.voice_detail_var.get(),
                f"voice_id：{filtered[0].voice_id}\n标注语种：{filtered[0].language}",
            )
            self.app.voice_filter_var.set(tts_gui.ALL_LANGUAGES)
            self.app._on_filter_changed()
            self.assertEqual(len(self.app.voice_combo.cget("values")), 67)

        def test_format_controls_follow_documented_limits(self) -> None:
            app = self.app
            app.format_var.set("ogg_opus")
            app._on_format_changed()
            self.assertEqual(app.sample_rate_var.get(), "48000")
            self.assertEqual(str(app.sr_combo.cget("state")), "disabled")
            self.assertEqual(str(app.br_combo.cget("state")), "readonly")
            self.assertEqual(app._config_from_form().bit_rate, 64000)
            self.assertEqual(
                app._config_from_form().to_payload()["output_format"],
                {"format": "ogg_opus", "sample_rate": 48000, "bit_rate": 64000},
            )

            app.format_var.set("pcm")
            app._on_format_changed()
            self.assertEqual(app.sample_rate_var.get(), "48000")
            self.assertEqual(str(app.sr_combo.cget("state")), "readonly")
            self.assertEqual(str(app.br_combo.cget("state")), "disabled")
            self.assertEqual(
                app._config_from_form().to_payload()["output_format"],
                {"format": "pcm", "sample_rate": 48000},
            )

            app.format_var.set("mp3")
            app._on_format_changed()
            app.sample_rate_var.set("8000")
            app._on_format_changed()
            self.assertEqual(tuple(app.br_combo.cget("values")), ("64000",))
            app.sample_rate_var.set("48000")
            app._on_format_changed()
            self.assertEqual(tuple(app.br_combo.cget("values")), ("64000", "160000"))

        def test_editor_count_and_validation_before_network(self) -> None:
            app = self.app
            app.text_widget.delete("1.0", "end")
            app.text_widget.insert("1.0", "你好，豆包。")
            app._update_char_count()
            self.assertEqual(app.count_var.get(), "6 / 10000")
            config = app._config_from_form()
            self.assertEqual(config.text, "你好，豆包。")
            config.validate()
            app.text_widget.delete("1.0", "end")
            app._update_char_count()
            with self.assertRaises(vt.TTSValidationError):
                app._config_from_form().validate()
            self.assertFalse(app._running)

        def test_auth_errors_are_actionable(self) -> None:
            hint = vt._hint_for_error(403, "forbidden", "requested resource not granted")
            self.assertIn("开通", hint)
            self.assertIn("volc.seedtts3.default", hint)


if __name__ == "__main__":
    unittest.main()
