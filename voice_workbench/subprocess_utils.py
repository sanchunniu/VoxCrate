"""Launch helper processes without flashing a console window on Windows."""

from __future__ import annotations

import os
import subprocess


def hidden_process_flags() -> int:
    if os.name != "nt":
        return 0
    return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))


def run_hidden(*args, **kwargs):
    """Run subprocess.run with CREATE_NO_WINDOW added on Windows."""
    flags = int(kwargs.get("creationflags", 0)) | hidden_process_flags()
    if flags:
        kwargs["creationflags"] = flags
    return subprocess.run(*args, **kwargs)
