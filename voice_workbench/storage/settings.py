from __future__ import annotations

import json
import os
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .paths import data_dir, default_output_dir, default_preview_dir


@dataclass
class AppSettings:
    provider_id: str = "volc"
    voices: dict[str, str] = field(default_factory=dict)
    models: dict[str, str] = field(default_factory=dict)
    options: dict[str, dict[str, Any]] = field(default_factory=dict)
    output_dir: str = field(default_factory=lambda: str(default_output_dir()))
    preview_dir: str = field(default_factory=lambda: str(default_preview_dir()))
    auto_play: bool = True
    save_history: bool = True
    volume: float = 0.85
    last_text: str = ""
    window_width: int = 1360
    window_height: int = 860
    sidebar_collapsed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def option_key(provider_id: str, model_id: str) -> str:
        return f"{provider_id}::{model_id}"

    def options_for(self, provider_id: str, model_id: str) -> dict[str, Any]:
        """Preferences are remembered per model; legacy provider buckets are read once."""
        exact = self.options.get(self.option_key(provider_id, model_id))
        if isinstance(exact, dict):
            return dict(exact)
        legacy = self.options.get(provider_id)
        return dict(legacy) if isinstance(legacy, dict) else {}

    def remember_options(self, provider_id: str, model_id: str, values: dict[str, Any]) -> None:
        self.options[self.option_key(provider_id, model_id)] = dict(values)
        self.options.pop(provider_id, None)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "AppSettings":
        known = set(cls.__dataclass_fields__)
        data = {k: v for k, v in raw.items() if k in known}
        # Type hardening for hand-edited JSON.
        for key in ("provider_id", "output_dir", "preview_dir", "last_text"):
            if key in data and not isinstance(data[key], str):
                data.pop(key)
        for key in ("auto_play", "save_history", "sidebar_collapsed"):
            if key in data and not isinstance(data[key], bool):
                data.pop(key)
        if "volume" in data:
            try:
                data["volume"] = max(0.0, min(1.0, float(data["volume"])))
            except (TypeError, ValueError):
                data.pop("volume")
        for key in ("voices", "models"):
            if key in data and not isinstance(data[key], dict):
                data.pop(key)
        if "options" in data and not isinstance(data["options"], dict):
            data.pop("options")
        for key in ("output_dir", "preview_dir"):
            if key in data and not data[key].strip():
                data.pop(key)
        # 1.1 never had a preview_dir. Its default output folder ended in
        # output/workbench; move only that untouched default to the new
        # portable output/ directory, leaving any custom folder alone.
        if "preview_dir" not in raw and "output_dir" in data:
            old_default = Path(data["output_dir"]).expanduser()
            if old_default.parts[-2:] == ("output", "workbench"):
                data["output_dir"] = str(default_output_dir())
        return cls(**data)


class SettingsStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (data_dir() / "settings.json")
        self._lock = threading.Lock()

    def load(self) -> AppSettings:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return AppSettings.from_dict(raw)
        except (OSError, ValueError, TypeError):
            pass
        return AppSettings()

    def save(self, settings: AppSettings) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(settings.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temp, self.path)
