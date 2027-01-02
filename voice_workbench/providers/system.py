"""Windows offline speech using the built-in System.Speech (SAPI) synthesizer."""

from __future__ import annotations

import json
import locale
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

if os.name == "nt":
    import winreg

from ..audio import atomic_copy, wav_info
from ..base import TTSProvider
from ..models import (AudioArtifact, CancelledError, ModelSpec, OptionSpec,
                      ProviderError, SynthesisRequest, VoiceSpec)
from ..resources import resource_path
from ..subprocess_utils import hidden_process_flags, run_hidden


class SystemProvider(TTSProvider):
    id = "system"
    name = "本机系统 TTS · Windows SAPI"
    description = "无需联网与密钥，使用 Windows 已安装的语音引擎，适合离线应急与隐私文本。"
    docs_url = "https://learn.microsoft.com/dotnet/api/system.speech.synthesis.speechsynthesizer"
    needs_key = False
    option_specs = (
        OptionSpec("rate", "语速", "int", 0, minimum=-10, maximum=10,
                   help="SAPI 相对语速，范围 -10（最慢）到 10（最快），0 为系统默认。"),
        OptionSpec("volume", "音量", "int", 100, minimum=0, maximum=100,
                   help="范围 0–100，默认 100。"),
    )
    _voice_cache: tuple[float, tuple[VoiceSpec, ...]] | None = None

    def models(self) -> tuple[ModelSpec, ...]:
        return (ModelSpec("windows-sapi", "Windows SAPI",
                          "离线本机合成 · 可直接保存为 WAV", max_chars=10000,
                          default_format="wav", formats=("wav",)),)

    def voices(self) -> tuple[VoiceSpec, ...]:
        if os.name != "nt" or not shutil.which("powershell.exe"):
            return ()
        now = time.monotonic()
        if self._voice_cache and now - self._voice_cache[0] < 60:
            return self._voice_cache[1]
        try:
            # Reading the installed desktop voice tokens is instantaneous.  The
            # old PowerShell/System.Speech enumeration could block the main
            # window for up to a minute while PowerShell and COM warmed up.
            root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                  r"SOFTWARE\Microsoft\Speech\Voices\Tokens")
            voices = []
            index = 0
            while True:
                try:
                    token = winreg.EnumKey(root, index)
                except OSError:
                    break
                index += 1
                try:
                    attributes = winreg.OpenKey(root, token + r"\Attributes")
                except OSError:
                    continue
                values: dict[str, str] = {}
                value_index = 0
                while True:
                    try:
                        key, value, _ = winreg.EnumValue(attributes, value_index)
                    except OSError:
                        break
                    value_index += 1
                    values[key] = str(value)
                name = values.get("Name", "").strip()
                if not name:
                    continue
                raw_language = values.get("Language", "")
                culture = raw_language
                try:
                    lcid = int(raw_language, 16)
                    culture = locale.windows_locale.get(lcid, raw_language).replace("_", "-")
                except (TypeError, ValueError):
                    pass
                gender_map = {"Female": "女", "Male": "男"}
                voices.append(VoiceSpec(
                    name, name, culture, gender_map.get(values.get("Gender", ""), ""),
                    f"本机已安装的系统语音 · {values.get('Age', '')}",
                    ("离线", "本机"), source="Windows 已安装语音",
                ))
            if voices:
                self._voice_cache = (time.monotonic(), tuple(voices))
                return self._voice_cache[1]
        except OSError:
            pass
        return ()

    def refresh_voices(self) -> tuple[VoiceSpec, ...]:
        self._voice_cache = None
        return self.voices()

    def _synthesize_once(self, request: SynthesisRequest, output_path: Path,
                         credentials: dict[str, str], progress, cancel: threading.Event) -> AudioArtifact:
        if os.name != "nt" or not shutil.which("powershell.exe"):
            raise ProviderError("系统 TTS 目前仅支持 Windows。", "请改用 EdgeTTS 或云端语音。")
        options: dict[str, Any] = {**self._defaults(), **request.options}
        # Inside a PyInstaller bundle this script lives under _internal; the
        # source tree places it under the project root.  The resource helper
        # handles both layouts (and keeps non-frozen/portable builds working).
        script = resource_path("voice_workbench/resources/sapi_tts.ps1")
        if not script.exists():
            raise ProviderError("缺少 Windows 系统 TTS 脚本。", str(script))
        with tempfile.TemporaryDirectory(prefix="voice_workbench_sapi_") as tmp:
            text_file = Path(tmp) / "input.txt"
            wav_file = Path(tmp) / "speech.wav"
            text_file.write_text(request.text, encoding="utf-8")
            args = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                    "-File", str(script), "-TextFile", str(text_file), "-Output", str(wav_file),
                    "-Rate", str(int(options["rate"])), "-Volume", str(int(options["volume"]))]
            if request.voice_id and request.voice_id != "auto":
                args += ["-Voice", request.voice_id]
            progress(10, "正在调用本机离线语音引擎…")
            creation = hidden_process_flags()
            try:
                proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=creation)
            except OSError as exc:
                raise ProviderError("无法启动 Windows 系统语音引擎。", str(exc)) from exc
            deadline = time.monotonic() + 90
            while proc.poll() is None:
                if cancel.is_set():
                    proc.terminate()
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                    raise CancelledError()
                if time.monotonic() > deadline:
                    proc.kill()
                    raise ProviderError("系统语音合成超时。", "请缩短文本或改用其他语音引擎。")
                time.sleep(0.08)
            stdout, stderr = proc.communicate()
            if proc.returncode != 0 or not wav_file.exists():
                # Windows PowerShell writes diagnostics in the system ANSI code page.
                detail = stderr.decode(locale.getpreferredencoding(False), "replace").strip()[:500]
                hint = "请检查声音设置里是否安装了该音色，或在声音库刷新后重选。"
                raise ProviderError("Windows 系统语音引擎执行失败。" + (f"\n{detail}" if detail else ""), hint)
            rate, channels, duration = wav_info(wav_file)
            if duration <= 0:
                raise ProviderError(
                    "Windows 系统语音没有生成有效音频。",
                    "所选音色可能不支持当前文本的语言，请换用中文音色或中文文本。",
                )
            atomic_copy(wav_file, output_path)
        progress(96, "系统 WAV 已生成")
        return AudioArtifact(output_path, self.id, request.voice_id, request.model_id,
                             "wav", rate, channels, duration, request.text, metadata={"engine": "SAPI"})
