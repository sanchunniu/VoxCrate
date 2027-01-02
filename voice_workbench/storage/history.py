from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from ..models import HistoryEntry
from .paths import data_dir


class HistoryStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (data_dir() / "history.json")
        self._lock = threading.Lock()
        self._entries: list[HistoryEntry] | None = None

    def _read(self) -> list[HistoryEntry]:
        # Always reconcile with disk.  A previous (or concurrently launched)
        # window may have written new entries while this window was open.
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            entries = [HistoryEntry.from_dict(item) for item in raw if isinstance(item, dict)]
        except (OSError, ValueError, TypeError):
            entries = list(self._entries or [])
        self._entries = entries
        return list(entries)

    def _write(self, entries: list[HistoryEntry]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps([item.to_dict() for item in entries], ensure_ascii=False, indent=2),
                        encoding="utf-8")
        os.replace(temp, self.path)
        self._entries = list(entries)

    def list(self, limit: int | None = None) -> list[HistoryEntry]:
        with self._lock:
            entries = self._read()
            return entries[:limit] if limit is not None else entries

    def add(self, entry: HistoryEntry, limit: int = 400) -> None:
        with self._lock:
            entries = self._read()
            entries.insert(0, entry)
            entries = entries[:limit]
            # Keep the in-memory list authoritative for this session even when
            # the disk is temporarily read-only or another process holds it.
            # Otherwise a successful synthesis would be reported but vanish
            # from “我的音频” until the next restart.
            self._entries = list(entries)
            self._write(entries)

    def delete(self, entry_id: str) -> None:
        with self._lock:
            entries = [item for item in self._read() if item.id != entry_id]
            self._write(entries)

    def set_favorite(self, entry_id: str, favorite: bool) -> bool:
        with self._lock:
            entries = self._read()
            for entry in entries:
                if entry.id == entry_id:
                    entry.favorite = favorite
                    self._write(entries)
                    return True
            return False

    def toggle_favorite(self, entry_id: str) -> bool:
        with self._lock:
            entries = self._read()
            for entry in entries:
                if entry.id == entry_id:
                    entry.favorite = not entry.favorite
                    self._write(entries)
                    return True
            return False

    def clear(self, keep_favorites: bool = True) -> None:
        with self._lock:
            entries = [item for item in self._read() if keep_favorites and item.favorite]
            self._write(entries)
