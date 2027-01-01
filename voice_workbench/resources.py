"""Locate application resources in both source checkouts and frozen builds."""

from __future__ import annotations

import sys
from pathlib import Path


def resource_path(name: str) -> Path:
    """Return a bundled resource, falling back to the source tree at runtime."""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        bundle_dir = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
        candidates.append(bundle_dir / name)
        candidates.append(Path(sys.executable).resolve().parent / name)
    candidates.append(Path(__file__).resolve().parent.parent / name)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[-1]


def app_icon():
    """Return the shared application/window/dialog icon."""
    from PyQt6.QtGui import QIcon

    return QIcon(str(resource_path("VoxCrate.ico")))
