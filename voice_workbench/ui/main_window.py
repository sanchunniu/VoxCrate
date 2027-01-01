"""Application shell: a quiet green sidebar, a focused workspace, no crowding."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QLabel, QMainWindow, QPushButton,
    QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)

from ..service import WorkbenchService
from .pages.batch import BatchPage
from .pages.dialogue import DialoguePage
from .pages.history import HistoryPage
from .pages.library import LibraryPage
from .pages.settings import SettingsPage
from .pages.studio import StudioPage


NAV_ITEMS = (
    ("studio", "创作", "✎  合成工作台"),
    ("batch", "创作", "▤  批量合成"),
    ("dialogue", "创作", "◈  多角色对话"),
    ("library", "资源", "◎  声音库"),
    ("history", "资源", "◷  我的音频"),
    ("settings", "系统", "⚙  设置与帮助"),
)


class MainWindow(QMainWindow):
    def __init__(self, service: WorkbenchService) -> None:
        super().__init__()
        self.service = service
        self.pages: dict[str, QWidget] = {}
        self.nav_buttons: dict[str, QPushButton] = {}
        self._closing = False
        self.setWindowTitle("声笺 · 语音合成工作台")
        self.setMinimumSize(1160, 760)
        settings = service.settings
        self.resize(max(1160, int(getattr(settings, "window_width", 1360))),
                    max(760, int(getattr(settings, "window_height", 860))))
        self._build_ui()
        self._wire_signals()
        self._install_shortcuts()
        self.navigate("studio")

    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("Root")
        self.setCentralWidget(central)
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(222)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(18, 24, 18, 20)
        side.setSpacing(7)

        brand = QHBoxLayout()
        brand.setSpacing(10)
        mark = QLabel("声")
        mark.setObjectName("BrandMark")
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setFixedSize(42, 42)
        brand.addWidget(mark)
        brand_text = QVBoxLayout()
        brand_text.setSpacing(0)
        name = QLabel("声笺")
        name.setObjectName("BrandName")
        brand_text.addWidget(name)
        tag = QLabel("VOICE STUDIO")
        tag.setObjectName("BrandTag")
        brand_text.addWidget(tag)
        brand.addLayout(brand_text)
        side.addLayout(brand)
        side.addSpacing(24)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        last_section = ""
        for key, section, text in NAV_ITEMS:
            if section != last_section:
                if last_section:
                    side.addSpacing(11)
                section_label = QLabel(section)
                section_label.setObjectName("NavSection")
                side.addWidget(section_label)
                last_section = section
            item = QPushButton(text)
            item.setObjectName("NavButton")
            item.setCheckable(True)
            item.setCursor(Qt.CursorShape.PointingHandCursor)
            item.setMinimumHeight(42)
            item.clicked.connect(lambda checked=False, k=key: self.navigate(k))
            self._nav_group.addButton(item)
            self.nav_buttons[key] = item
            side.addWidget(item)

        side.addStretch(1)
        quote = QLabel("让每一段文字，\n都被好好听见。")
        quote.setObjectName("SidebarFoot")
        quote.setWordWrap(True)
        side.addWidget(quote)
        side.addSpacing(4)
        local = QLabel("本地保存 · 凭据隔离")
        local.setObjectName("SidebarFoot")
        side.addWidget(local)
        layout.addWidget(sidebar)

        self.stack = QStackedWidget()
        self.stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        layout.addWidget(self.stack, 1)
        self.studio = StudioPage(self.service)
        self.batch = BatchPage(self.service)
        self.dialogue = DialoguePage(self.service)
        self.library = LibraryPage(self.service)
        self.history = HistoryPage(self.service)
        self.settings = SettingsPage(self.service)
        for key, page in (
            ("studio", self.studio), ("batch", self.batch), ("dialogue", self.dialogue),
            ("library", self.library), ("history", self.history), ("settings", self.settings),
        ):
            self.pages[key] = page
            self.stack.addWidget(page)

    def _wire_signals(self) -> None:
        self.studio.navigate_requested.connect(self.navigate)
        self.studio.history_changed.connect(self._on_history_changed)
        self.batch.history_changed.connect(self._on_history_changed)
        self.dialogue.history_changed.connect(self._on_history_changed)
        self.history.navigate_requested.connect(self.navigate)
        self.settings.credentials_changed.connect(self.studio.refresh_credentials)
        self.library.use_voice.connect(self._use_library_voice)
        self.library.voices_refreshed.connect(lambda _provider: self.studio.refresh_voices())

    def _install_shortcuts(self) -> None:
        for index, key in enumerate(("studio", "batch", "dialogue", "library", "history", "settings"), 1):
            shortcut = QShortcut(QKeySequence(f"Ctrl+{index}"), self)
            shortcut.activated.connect(lambda k=key: self.navigate(k))

    def navigate(self, key: str) -> None:
        if key not in self.pages:
            return
        if key != "studio":
            self.studio.save_draft()
        self.stack.setCurrentWidget(self.pages[key])
        self.nav_buttons[key].setChecked(True)
        page = self.pages[key]
        on_shown = getattr(page, "on_shown", None)
        if callable(on_shown):
            on_shown()

    def _on_history_changed(self) -> None:
        try:
            self.history.refresh()
        except Exception:
            pass

    def _use_library_voice(self, provider_id: str, voice_id: str) -> None:
        self.navigate("studio")
        self.studio.set_provider(provider_id, voice_id)

    def closeEvent(self, event) -> None:  # noqa: N802 — Qt override name
        if self._closing:
            event.accept()
            return
        self._closing = True
        try:
            self.studio.save_draft()
            self.service.settings.window_width = self.width()
            self.service.settings.window_height = self.height()
            self.service.save_settings()
        except Exception:
            pass
        for page in self.pages.values():
            shutdown = getattr(page, "shutdown", None)
            if callable(shutdown):
                try:
                    shutdown()
                except Exception:
                    pass
        event.accept()
