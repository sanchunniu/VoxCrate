"""Small cross-platform guard so a second VoxCrate instance exits quietly."""

from __future__ import annotations

import os
import tempfile


class SingleInstance:
    """Hold an OS-level named mutex for the lifetime of the application."""

    def __init__(self, name: str = "VoxCrate.VoiceWorkbench") -> None:
        self.name = name
        self._handle = None
        self._lock_file = None
        self.last_error = 0

    def acquire(self) -> bool:
        if self._handle is not None or self._lock_file is not None:
            return True
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
            kernel32.CreateMutexW.restype = wintypes.HANDLE
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            # "Local\\" is scoped to the signed-in desktop session, which is
            # exactly what a desktop workbench wants.
            ctypes.set_last_error(0)
            handle = kernel32.CreateMutexW(None, False, f"Local\\{self.name}")
            self.last_error = ctypes.get_last_error()
            if not handle:
                return False
            if self.last_error == 183:  # ERROR_ALREADY_EXISTS
                kernel32.CloseHandle(handle)
                return False
            self._handle = handle
            self._kernel32 = kernel32
            return True
        try:
            import fcntl

            path = os.path.join(tempfile.gettempdir(), f"{self.name}.lock")
            lock_file = open(path, "a+", encoding="utf-8")
            try:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                lock_file.close()
                return False
            self._lock_file = lock_file
            return True
        except (ImportError, OSError):
            # Never deny startup just because an advisory lock is unavailable.
            return True

    def release(self) -> None:
        if self._handle is not None:
            try:
                self._kernel32.CloseHandle(self._handle)
            except Exception:
                pass
            self._handle = None
        if self._lock_file is not None:
            try:
                self._lock_file.close()
            except OSError:
                pass
            self._lock_file = None
