from __future__ import annotations

import os
import sys
from pathlib import Path


def app_root_dir() -> Path:
    """Portable application folder (the EXE folder in a frozen build)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def data_dir() -> Path:
    override = os.environ.get("VOICE_WORKBENCH_DATA_DIR")
    if override:
        path = Path(override).expanduser()
    elif os.name == "nt":
        base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
        path = base / "ClassroomVoiceStudio"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
        path = base / "classroom-voice-studio"
    path.mkdir(parents=True, exist_ok=True)
    return path


def default_output_dir() -> Path:
    return app_root_dir() / "output"


def default_preview_dir() -> Path:
    return app_root_dir() / "preview"
