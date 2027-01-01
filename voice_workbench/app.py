"""Application entry point for 声笺 · 语音合成工作台."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


_VENDOR = Path(__file__).resolve().parent.parent / "vendor"
if _VENDOR.is_dir() and str(_VENDOR) not in sys.path:
    # Allows the portable, no-admin setup to run without modifying system Python.
    sys.path.insert(0, str(_VENDOR))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="声笺 · 语音合成工作台")
    parser.add_argument("--version", action="store_true", help="显示版本并退出")
    args = parser.parse_args(argv)
    from . import __version__

    if args.version:
        print(f"声笺语音合成工作台 {__version__}")
        return 0
    try:
        from PyQt6.QtCore import Qt
        from PyQt6.QtWidgets import QApplication, QMessageBox
    except ImportError:
        print("缺少 PyQt6。请先执行：python -m pip install -r requirements.txt", file=sys.stderr)
        return 2
    from .service import WorkbenchService
    from .ui.main_window import MainWindow
    from .ui.theme import apply_theme

    app = QApplication(sys.argv[:1])
    app.setApplicationName("声笺")
    app.setApplicationDisplayName("声笺 · 语音合成工作台")
    app.setOrganizationName("ClassroomVoiceStudio")
    apply_theme(app)
    try:
        service = WorkbenchService()
        window = MainWindow(service)
    except Exception as exc:
        QMessageBox.critical(None, "声笺启动失败", f"初始化工作台时出错：{type(exc).__name__}: {exc}")
        return 1
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
