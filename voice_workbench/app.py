"""Application entry point for 朗读仓 VoxCrate."""

from __future__ import annotations

import argparse
import ctypes
import os
import sys
from pathlib import Path


_VENDOR = Path(__file__).resolve().parent.parent / "vendor"
if _VENDOR.is_dir() and str(_VENDOR) not in sys.path:
    # Allows the portable, no-admin setup to run without modifying system Python.
    sys.path.insert(0, str(_VENDOR))


def main(argv: list[str] | None = None) -> int:
    from . import APP_NAME, __version__

    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--version", action="store_true", help="显示版本并退出")
    args = parser.parse_args(argv)
    if args.version:
        print(f"{APP_NAME} {__version__}")
        return 0
    # Acquire the single-instance guard before Qt is imported or any splash
    # window can appear.  A second launch simply returns and exits silently.
    from .single_instance import SingleInstance

    guard = SingleInstance()
    if not guard.acquire():
        return 0
    try:
        return _run_gui()
    finally:
        guard.release()


def _run_gui() -> int:
    from . import APP_NAME

    if os.name == "nt":
        # This must happen before Qt (or any visible window) initialises.  With
        # a stable AppUserModelID Windows groups the process under VoxCrate and
        # asks it for its icon, instead of inheriting the generic Python icon.
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "VoxCrate.VoiceWorkbench.1"
            )
        except (AttributeError, OSError):
            pass
    try:
        from PyQt6.QtCore import Qt
        from PyQt6.QtGui import QGuiApplication
        from PyQt6.QtWidgets import QApplication, QMessageBox
    except ImportError:
        print("缺少 PyQt6。请先执行：python -m pip install -r requirements.txt", file=sys.stderr)
        return 2
    from .ui.theme import apply_theme
    from .resources import app_icon, resource_path

    # Qt 6 is already DPI-aware. PassThrough keeps fractional Windows scaling
    # (125%, 150%) crisp instead of rounding it to 100% or 200%.
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv[:1])
    app.setApplicationName("朗读仓 VoxCrate")
    app.setApplicationDisplayName(APP_NAME)
    app.setOrganizationName("ClassroomVoiceStudio")
    app.setDesktopFileName("VoxCrate")
    app.setWindowIcon(app_icon())
    apply_theme(app)
    loading = None
    window = None
    try:
        # First paint is a small branded loading window.  The heavier catalog
        # and page construction below can take several seconds on a laptop,
        # so the user sees immediate feedback instead of a blank desktop.
        from .ui.loading import LoadingWindow

        loading = LoadingWindow()
        loading.show()
        app.processEvents()
        loading.set_progress(18, "正在加载语音引擎与音色目录…")
        app.processEvents()
        from .service import WorkbenchService

        service = WorkbenchService()
        loading.set_progress(54, "正在准备朗读界面与播放器…")
        app.processEvents()
        from .ui.main_window import MainWindow

        window = MainWindow(service)
        loading.set_progress(94, "即将准备就绪…")
        app.processEvents()
    except Exception as exc:
        if loading is not None:
            loading.close()
        QMessageBox.critical(None, "朗读仓启动失败", f"初始化工作台时出错：{type(exc).__name__}: {exc}")
        return 1
    assert window is not None
    window.show()
    native_icon_handles: list[int] = []
    if os.name == "nt":
        # Qt's QIcon reaches the title bar, but Windows 11 may still draw the
        # generic toolkit icon on the taskbar for a custom AppUserModelID.
        # Give the native window the same .ico HICONs explicitly as well.
        try:
            from ctypes import wintypes

            icon_file = str(resource_path("VoxCrate.ico"))
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.LoadImageW.argtypes = [
                wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                ctypes.c_int, ctypes.c_int, wintypes.UINT,
            ]
            user32.LoadImageW.restype = wintypes.HANDLE
            user32.SendMessageW.argtypes = [
                wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
            ]
            user32.SendMessageW.restype = ctypes.c_ssize_t
            hwnd = wintypes.HWND(int(window.winId()))
            for slot, size in ((1, 32), (0, 16)):  # ICON_BIG, ICON_SMALL
                handle = user32.LoadImageW(
                    None, icon_file, 1, size, size, 0x0010  # IMAGE_ICON, LR_LOADFROMFILE
                )
                if handle:
                    user32.SendMessageW(hwnd, 0x0080, slot, handle)  # WM_SETICON
                    native_icon_handles.append(int(handle))
            window._native_taskbar_icons = native_icon_handles
        except (AttributeError, OSError, ctypes.ArgumentError):
            pass
    if loading is not None:
        loading.set_progress(100, "准备就绪")
        app.processEvents()
        loading.close()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
