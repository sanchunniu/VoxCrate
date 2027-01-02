"""Application shell: a quiet green sidebar, a focused workspace, no crowding."""

from __future__ import annotations

from PyQt6.QtCore import QEasingCurve, QSize, Qt, QTimer, QVariantAnimation
from PyQt6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PyQt6.QtGui import QRegion
from PyQt6.QtWidgets import (
    QButtonGroup, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QMainWindow, QPushButton,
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
# The complete "VOXCRATE · VOICE STUDIO" wordmark is 122 px wide with the
# shipped YaHei UI font.  Keep enough room for it beside the 52 px brand mark
# and the 14 px rail margins instead of clipping its last letter at 150% DPI.
COMPACT_SIDEBAR = 224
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
        # Navigation stays expanded on launch unless the user explicitly left
        # it collapsed.  Window width must never silently override that choice.
        self._sidebar_collapsed = self._user_collapsed
        self._sidebar_progress = 1.0 if self._sidebar_collapsed else 0.0
        self.resize(target_w, target_h)
        self._build_ui()
        self._sidebar_animation = QVariantAnimation(self)
        self._sidebar_animation.valueChanged.connect(
            lambda value: self._set_sidebar_progress(float(value))
        )
        self._sidebar_animation.finished.connect(self._on_sidebar_animation_finished)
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

    @staticmethod
    def _expanded_sidebar_metrics(wide: bool, short: bool, very_short: bool):
        """Return width, margins, spacing, brand gap and nav height."""
        if very_short:
            return (WIDE_SIDEBAR if wide else COMPACT_SIDEBAR), (12, 12, 12, 12), 2, 10, 46
        if not wide or short:
            horizontal = 16 if wide else 14
            return (
                WIDE_SIDEBAR if wide else COMPACT_SIDEBAR,
                (horizontal, 16, horizontal, 14),
                7,
                20 if wide else 14,
                48,
            )
        return WIDE_SIDEBAR, (18, 24, 18, 20), 7, 24, 48

    def _set_sidebar_progress(self, progress: float, final: bool = False) -> None:
        """Paint an intermediate expanded/collapsed state (1 = collapsed)."""
        p = max(0.0, min(1.0, float(progress)))
        self._sidebar_progress = p
        expanded_width, margins, spacing, gap, nav_height = self._expanded_sidebar_metrics(
            self._wide_sidebar, self._short_layout, self._very_short_layout
        )
        width = round(COLLAPSED_SIDEBAR + (expanded_width - COLLAPSED_SIDEBAR) * (1.0 - p))
        self.sidebar.setFixedWidth(width)
        if final:
            self.sidebar.clearMask()
        else:
            # QGraphicsOpacityEffect paints labels into a temporary surface;
            # during the slide it may extend wider than the animated frame.
            # Masking the sidebar keeps all text inside the moving rail.
            self.sidebar.setMask(QRegion(0, 0, width, max(1, self.sidebar.height())))
        collapsed_margins = (11, 18, 11, 14)
        self.sidebar_layout.setContentsMargins(*[
            round(c + (e - c) * (1.0 - p)) for c, e in zip(collapsed_margins, margins)
        ])
        self.sidebar_layout.setSpacing(round(5 + (spacing - 5) * (1.0 - p)))
        self._brand_gap.setFixedHeight(round(12 + (gap - 12) * (1.0 - p)))
        self.sidebar_toggle.set_collapse_progress(p)
        item_height = round(44 + (nav_height - 44) * (1.0 - p))
        for item in self.nav_buttons.values():
            item.set_collapse_progress(p)
            item.setMinimumHeight(item_height)
        hiding = final and p >= 0.5
        labels_fit = final or width >= expanded_width - 24
        for widget, effect in self._sidebar_fade_widgets:
            allowed = True
            if widget is self.sidebar_quote and (self._short_layout or self._very_short_layout):
                allowed = False
            if widget is self.sidebar_local and self._very_short_layout:
                allowed = False
            widget.setVisible(allowed and not hiding and labels_fit)
            effect.setOpacity(max(0.0, 1.0 - p))

    def _stop_sidebar_animation(self) -> None:
        if hasattr(self, "_sidebar_animation") and self._sidebar_animation.state() != QVariantAnimation.State.Stopped:
            self._sidebar_animation.stop()

    def _animate_sidebar_to(self, target: float) -> None:
        start = self._sidebar_progress
        self._stop_sidebar_animation()
        if abs(target - start) < 0.001:
            self._set_sidebar_progress(target, final=True)
            return
        self._sidebar_animation.setStartValue(float(start))
        self._sidebar_animation.setEndValue(float(target))
        self._sidebar_animation.setDuration(max(90, round(220 * abs(target - start))))
        self._sidebar_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._sidebar_animation.start()

    def _on_sidebar_animation_finished(self) -> None:
        self._set_sidebar_progress(1.0 if self._sidebar_collapsed else 0.0, final=True)

    def _apply_responsive_metrics(self, width: int, height: int, animate: bool = False) -> None:
        wide = width >= WIDE_BREAKPOINT
        short = height < 660
        very_short = height < 560
        collapsed = self._sidebar_collapsed
        key = (wide, short, very_short, collapsed)
        if key == self._metrics_key:
            return
        self._metrics_key = key
        self._wide_sidebar = wide
        self._short_layout = short
        self._very_short_layout = very_short
        target = 1.0 if collapsed else 0.0
        if animate and self.isVisible() and hasattr(self, "_sidebar_animation"):
            self._animate_sidebar_to(target)
        else:
            self._stop_sidebar_animation()
            self._set_sidebar_progress(target, final=True)

    def _toggle_sidebar(self) -> None:
        self._sidebar_collapsed = not self._sidebar_collapsed
        self._user_collapsed = self._sidebar_collapsed
        self.service.settings.sidebar_collapsed = self._sidebar_collapsed
        try:
            self.service.save_settings()
        except OSError:
            pass
        self._apply_responsive_metrics(self.width(), self.height(), animate=True)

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
        self._sidebar_fade_widgets: list[tuple[QLabel, QGraphicsOpacityEffect]] = []
        for widget in (
            self.brand_name,
            self.brand_tag,
            *self._section_labels,
            self.sidebar_quote,
            self.sidebar_local,
        ):
            effect = QGraphicsOpacityEffect(widget)
            effect.setOpacity(1.0)
            widget.setGraphicsEffect(effect)
            self._sidebar_fade_widgets.append((widget, effect))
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
        self._apply_audio_volume()
        for key in ("studio", "batch", "dialogue", "history"):
            self.pages[key].player.volume_changed.connect(self._on_player_volume)

    def _apply_preview_dirs(self) -> None:
        preview_dir = self.service.settings.preview_dir
        for page in self.pages.values():
            player = getattr(page, "player", None)
            if player is not None:
                player.set_preview_dir(preview_dir)

    def _on_preferences_changed(self) -> None:
        self._apply_preview_dirs()
        self._apply_audio_volume()

    def _apply_audio_volume(self) -> None:
        value = float(self.service.settings.volume)
        for key in ("studio", "batch", "dialogue", "history"):
            self.pages[key].player.set_volume(value)
        if hasattr(self.settings, "volume_slider"):
            self.settings.volume_slider.blockSignals(True)
            self.settings.volume_slider.setValue(round(value * 100))
            self.settings.volume_slider.blockSignals(False)
            self.settings.volume_value.setText(f"{round(value * 100)}%")

    def _on_player_volume(self, value: float) -> None:
        self.service.settings.volume = max(0.0, min(1.0, float(value)))
        self._apply_audio_volume()
        try:
            self.service.save_settings()
        except OSError:
            pass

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
        self._stop_sidebar_animation()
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
