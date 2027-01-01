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
    try:
        from PyQt6.QtCore import Qt
        from PyQt6.QtGui import QGuiApplication
        from PyQt6.QtWidgets import QApplication, QMessageBox
    except ImportError:
        print("缺少 PyQt6。请先执行：python -m pip install -r requirements.txt", file=sys.stderr)
        return 2
    from .service import WorkbenchService
    from .ui.main_window import MainWindow
    from .ui.theme import apply_theme
    from .resources import app_icon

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
    if os.name == "nt":
        # Give the frozen process its own taskbar identity so Windows uses the
        # VoxCrate icon instead of the generic python.exe group.
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "VoxCrate.VoiceWorkbench.1"
            )
        except (AttributeError, OSError):
            pass
    apply_theme(app)
    try:
        service = WorkbenchService()
        window = MainWindow(service)
    except Exception as exc:
        QMessageBox.critical(None, "朗读仓启动失败", f"初始化工作台时出错：{type(exc).__name__}: {exc}")
        return 1
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
