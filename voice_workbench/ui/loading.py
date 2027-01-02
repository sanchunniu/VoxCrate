"""Immediate first-paint loading window shown while the workbench initialises."""

from __future__ import annotations

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QProgressBar, QVBoxLayout, QWidget,
)

from .. import APP_AUTHOR, APP_DISPLAY_NAME, APP_NAME
from ..resources import app_icon


class LoadingWindow(QWidget):
    """A tiny branded splash with an honest progress message."""

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.SplashScreen
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.setObjectName("LoadingWindow")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.setFixedSize(500, 300)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)
        panel = QFrame()
        panel.setObjectName("LoadingPanel")
        panel.setStyleSheet(
            "QFrame#LoadingPanel { background: #153E39; border: 1px solid #285A52; border-radius: 24px; }"
            "QLabel#LoadingName { color: #FFFDF7; font-size: 30px; font-weight: 800; }"
            "QLabel#LoadingTag { color: #BCD1CA; font-size: 11px; font-weight: 700; letter-spacing: 1.4px; }"
            "QLabel#LoadingTitle { color: #FFFDF7; font-size: 18px; font-weight: 700; }"
            "QLabel#LoadingStatus { color: #B8CFC7; font-size: 12px; }"
            "QLabel#LoadingFoot { color: #8EADA5; font-size: 10px; }"
            "QProgressBar { background: #2A5750; border: none; border-radius: 3px; height: 6px; }"
            "QProgressBar::chunk { background: #E0A153; border-radius: 3px; }"
        )
        outer.addWidget(panel)
        box = QVBoxLayout(panel)
        box.setContentsMargins(32, 26, 32, 22)
        box.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(14)
        mark = QLabel()
        mark.setFixedSize(58, 58)
        mark.setPixmap(app_icon().pixmap(QSize(58, 58)))
        head.addWidget(mark)
        names = QVBoxLayout()
        names.setSpacing(0)
        name = QLabel(APP_DISPLAY_NAME)
        name.setObjectName("LoadingName")
        names.addWidget(name)
        tag = QLabel("VOXCRATE · VOICE STUDIO")
        tag.setObjectName("LoadingTag")
        names.addWidget(tag)
        head.addLayout(names)
        head.addStretch(1)
        box.addLayout(head)
        box.addSpacing(12)

        self.title_label = QLabel("正在打开朗读仓")
        self.title_label.setObjectName("LoadingTitle")
        box.addWidget(self.title_label)
        self.status_label = QLabel("正在准备语音工作台…")
        self.status_label.setObjectName("LoadingStatus")
        self.status_label.setWordWrap(True)
        self.status_label.setMinimumHeight(34)
        box.addWidget(self.status_label)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        box.addWidget(self.progress)
        box.addStretch(1)
        foot = QLabel(f"{APP_NAME}  ·  {APP_AUTHOR}")
        foot.setObjectName("LoadingFoot")
        box.addWidget(foot)
        self._center()

    def _center(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        self.move(
            available.center().x() - self.width() // 2,
            available.center().y() - self.height() // 2,
        )

    def set_progress(self, value: int, message: str) -> None:
        self.progress.setValue(max(0, min(100, int(value))))
        self.status_label.setText(message)
