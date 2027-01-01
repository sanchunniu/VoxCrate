"""Application shell: a quiet green sidebar, a focused workspace, no crowding."""

from __future__ import annotations

from PyQt6.QtCore import QSize, Qt, QTimer
from PyQt6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QLabel, QMainWindow, QPushButton,
    QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)

from .. import APP_NAME
from ..resources import app_icon
from ..service import WorkbenchService
from .controls import NavButton, SidebarToggleButton
from .pages.batch import BatchPage
from .pages.dialogue import DialoguePage
from .pages.history import HistoryPage
from .pages.library import LibraryPage
from .pages.settings import SettingsPage
from .pages.studio import StudioPage


NAV_ITEMS = (
    ("studio", "创作", "合成工作台", "studio"),
    ("batch", "创作", "批量合成", "batch"),
    ("dialogue", "创作", "多角色对话", "dialogue"),
    ("library", "资源", "声音库", "library"),
    ("history", "资源", "我的音频", "history"),
    ("settings", "系统", "设置与帮助", "settings"),
)

MIN_WIDTH = 900
MIN_HEIGHT = 480
WIDE_SIDEBAR = 232
COMPACT_SIDEBAR = 204
COLLAPSED_SIDEBAR = 74
WIDE_BREAKPOINT = 1360


class MainWindow(QMainWindow):
    def __init__(self, service: WorkbenchService) -> None:
        super().__init__()
        self.service = service
        self.pages: dict[str, QWidget] = {}
        self.nav_buttons: dict[str, QPushButton] = {}
        self._closing = False
        self._metrics_key: tuple[bool, bool, bool, bool] | None = None
        self._screen_hooked = False
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(app_icon())
        self.setMinimumSize(MIN_WIDTH, MIN_HEIGHT)
        settings = service.settings
        target_w = max(MIN_WIDTH, int(getattr(settings, "window_width", 1360)))
        target_h = max(MIN_HEIGHT, int(getattr(settings, "window_height", 860)))
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            # Leave room for the native frame and taskbar. The precise clamp
            # happens once the real frame geometry is known in showEvent.
            target_w = min(target_w, max(MIN_WIDTH, available.width() - 16))
            target_h = min(target_h, max(MIN_HEIGHT, available.height() - 64))
        self._user_collapsed = bool(getattr(settings, "sidebar_collapsed", False))
        self._sidebar_collapsed = self._user_collapsed or target_w < WIDE_BREAKPOINT
        self._last_narrow: bool | None = None
        self.resize(target_w, target_h)
        self._build_ui()
        self._wire_signals()
        self._install_shortcuts()
        self.navigate("studio")
        self._apply_responsive_metrics(self.width(), self.height())

    def showEvent(self, event) -> None:  # noqa: N802 — Qt override name
        super().showEvent(event)
        handle = self.windowHandle()
        if handle is not None and not self._screen_hooked:
            handle.screenChanged.connect(lambda _screen: QTimer.singleShot(0, self._fit_to_screen))
            self._screen_hooked = True
        QTimer.singleShot(0, self._fit_to_screen)

    def resizeEvent(self, event) -> None:  # noqa: N802 — Qt override name
        super().resizeEvent(event)
        if hasattr(self, "sidebar"):
            self._apply_responsive_metrics(event.size().width(), event.size().height())

    def _fit_to_screen(self) -> None:
        """Keep the whole window (including the native title bar) on screen."""
        if self._closing or self.isMaximized() or self.isFullScreen():
            return
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        frame = self.frameGeometry()
        extra_w = max(0, frame.width() - self.width())
        extra_h = max(0, frame.height() - self.height())
        width = min(self.width(), max(self.minimumWidth(), available.width() - extra_w))
        height = min(self.height(), max(self.minimumHeight(), available.height() - extra_h))
        if width != self.width() or height != self.height():
            self.resize(width, height)
            frame = self.frameGeometry()
            extra_w = max(0, frame.width() - self.width())
            extra_h = max(0, frame.height() - self.height())
        outer_w = self.width() + extra_w
        outer_h = self.height() + extra_h
        x, y = frame.x(), frame.y()
        if x + outer_w > available.right() + 1:
            x = available.right() + 1 - outer_w
        if y + outer_h > available.bottom() + 1:
            y = available.bottom() + 1 - outer_h
        x = max(available.left(), x)
        y = max(available.top(), y)
        if x != frame.x() or y != frame.y():
            self.move(x, y)

    def _apply_responsive_metrics(self, width: int, height: int) -> None:
        wide = width >= WIDE_BREAKPOINT
        narrow = not wide
        if self._last_narrow is None:
            self._last_narrow = narrow
            if narrow:
                self._sidebar_collapsed = True
        elif self._last_narrow != narrow:
            self._last_narrow = narrow
            self._sidebar_collapsed = True if narrow else self._user_collapsed
        short = height < 660
        very_short = height < 560
        collapsed = self._sidebar_collapsed
        key = (wide, short, very_short, collapsed)
        if key == self._metrics_key:
            return
        self._metrics_key = key
        self._wide_sidebar = wide
        if collapsed:
            self.sidebar.setFixedWidth(COLLAPSED_SIDEBAR)
            self.sidebar_layout.setContentsMargins(11, 18, 11, 14)
            self.sidebar_layout.setSpacing(5)
            self._brand_gap.setFixedHeight(12)
        elif very_short:
            self.sidebar.setFixedWidth(WIDE_SIDEBAR if wide else COMPACT_SIDEBAR)
            self.sidebar_layout.setContentsMargins(12, 12, 12, 12)
            self.sidebar_layout.setSpacing(2)
            self._brand_gap.setFixedHeight(10)
        elif not wide or short:
            self.sidebar.setFixedWidth(WIDE_SIDEBAR if wide else COMPACT_SIDEBAR)
            horizontal = 18 if wide else 14
            self.sidebar_layout.setContentsMargins(16 if wide else horizontal, 16, 16 if wide else horizontal, 14)
            self.sidebar_layout.setSpacing(7)
            self._brand_gap.setFixedHeight(14 if not wide else 20)
        else:
            self.sidebar.setFixedWidth(WIDE_SIDEBAR)
            self.sidebar_layout.setContentsMargins(18, 24, 18, 20)
            self.sidebar_layout.setSpacing(7)
            self._brand_gap.setFixedHeight(24)
        nav_height = 44 if collapsed else (46 if very_short else 48)
        for item in self.nav_buttons.values():
            item.set_collapsed(collapsed)
            item.setMinimumHeight(nav_height)
        for section in self._section_labels:
            section.setVisible(not collapsed)
        self.brand_name.setVisible(not collapsed)
        self.brand_tag.setVisible(not collapsed)
        self.sidebar_toggle.set_collapsed(collapsed)
        self.sidebar_quote.setVisible(not collapsed and not (short or very_short))
        self.sidebar_local.setVisible(not collapsed and not very_short)

    def _toggle_sidebar(self) -> None:
        self._sidebar_collapsed = not self._sidebar_collapsed
        self._user_collapsed = self._sidebar_collapsed
        self.service.settings.sidebar_collapsed = self._sidebar_collapsed
        self._last_narrow = self.width() < WIDE_BREAKPOINT
        try:
            self.service.save_settings()
        except OSError:
            pass
        self._apply_responsive_metrics(self.width(), self.height())

    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("Root")
        self.setCentralWidget(central)
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.sidebar = QFrame()
        self.sidebar.setObjectName("Sidebar")
        self.sidebar.setFixedWidth(WIDE_SIDEBAR)
        side = QVBoxLayout(self.sidebar)
        self.sidebar_layout = side
        side.setContentsMargins(18, 24, 18, 20)
        side.setSpacing(7)

        brand = QHBoxLayout()
        brand.setSpacing(10)
        mark = QLabel()
        mark.setObjectName("BrandIcon")
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setFixedSize(52, 52)
        mark.setPixmap(app_icon().pixmap(QSize(52, 52)))
        mark.setAccessibleName("朗读仓应用图标")
        self.brand_icon = mark
        brand.addWidget(mark)
        brand_text = QVBoxLayout()
        brand_text.setSpacing(0)
        name = QLabel("朗读仓")
        name.setObjectName("BrandName")
        self.brand_name = name
        brand_text.addWidget(name)
        tag = QLabel("VOXCRATE · VOICE STUDIO")
        tag.setObjectName("BrandTag")
        self.brand_tag = tag
        brand_text.addWidget(tag)
        brand.addLayout(brand_text)
        side.addLayout(brand)
        self._brand_gap = QWidget()
        self._brand_gap.setFixedHeight(24)
        side.addWidget(self._brand_gap)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        self._section_labels: list[QLabel] = []
        last_section = ""
        for key, section, text, icon_kind in NAV_ITEMS:
            if section != last_section:
                if last_section:
                    side.addSpacing(11)
                section_label = QLabel(section)
                section_label.setObjectName("NavSection")
                side.addWidget(section_label)
                self._section_labels.append(section_label)
                last_section = section
            item = NavButton(text, icon_kind)
            item.setCheckable(True)
            item.setMinimumHeight(48)
            item.clicked.connect(lambda checked=False, k=key: self.navigate(k))
            self._nav_group.addButton(item)
            self.nav_buttons[key] = item
            side.addWidget(item)

        side.addStretch(1)
        self.sidebar_toggle = SidebarToggleButton()
        self.sidebar_toggle.clicked.connect(self._toggle_sidebar)
        side.addWidget(self.sidebar_toggle)
        side.addSpacing(6)
        self.sidebar_quote = QLabel("让每一段文字，\n都被好好听见。")
        self.sidebar_quote.setObjectName("SidebarFoot")
        self.sidebar_quote.setWordWrap(True)
        side.addWidget(self.sidebar_quote)
        side.addSpacing(4)
        self.sidebar_local = QLabel("本地保存 · 凭据隔离")
        self.sidebar_local.setObjectName("SidebarFoot")
        side.addWidget(self.sidebar_local)
        layout.addWidget(self.sidebar)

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
        self.settings.preferences_changed.connect(self._on_preferences_changed)
        self.library.use_voice.connect(self._use_library_voice)
        self.library.voices_refreshed.connect(lambda _provider: self.studio.refresh_voices())
        self._apply_preview_dirs()

    def _apply_preview_dirs(self) -> None:
        preview_dir = self.service.settings.preview_dir
        for page in self.pages.values():
            player = getattr(page, "player", None)
            if player is not None:
                player.set_preview_dir(preview_dir)

    def _on_preferences_changed(self) -> None:
        self._apply_preview_dirs()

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
