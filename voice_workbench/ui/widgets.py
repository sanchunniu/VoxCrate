"""Reusable, dependency-light widgets."""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QDesktopServices, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
from PyQt6.QtWidgets import (
    QAbstractScrollArea, QBoxLayout, QComboBox, QFileDialog, QFrame, QHBoxLayout, QMenu,
    QLabel, QMessageBox, QPushButton, QSizePolicy, QSlider, QVBoxLayout,
    QWidget,
)

from ..audio import atomic_copy, playable_wav, transcode
from ..models import AudioArtifact, ProviderError
from .controls import TouchScrollArea, TransportButton, get_touch_controller

TOUCH_TARGET = 44


def open_folder(path: Path, parent: QWidget | None = None) -> bool:
    """Open a real folder with the desktop shell; never launch a console child."""
    target = Path(path).expanduser()
    if not target.exists():
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            if parent is not None:
                show_error(parent, "无法打开文件夹", "无法创建或访问这个文件夹。", f"{target}\n{exc}")
            return False
    try:
        if os.name == "nt":
            target = target.resolve()
            folder = target.parent if target.is_file() else target
            # ShellExecute through os.startfile is the native way to bring an
            # Explorer window to the foreground.  Some frozen environments
            # reject it, so fall back to Qt's ShellExecute wrapper and finally
            # to a fully detached explorer.exe (redirecting invalid inherited
            # GUI handles, which was the cause of the 0xc0000142 dialog).
            try:
                os.startfile(str(folder))  # type: ignore[attr-defined]
                return True
            except OSError:
                pass
            if QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
                return True
            command = ["explorer.exe", str(folder)]
            if target.is_file():
                command = ["explorer.exe", f"/select,{target}"]
            subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
            )
            return True
        if QDesktopServices.openUrl(QUrl.fromLocalFile(str(target))):
            return True
    except (OSError, subprocess.SubprocessError) as exc:
        if parent is not None:
            show_error(parent, "无法打开文件夹", "系统没能打开这个文件夹。", f"{target}\n{exc}")
        return False
    if parent is not None:
        show_error(parent, "无法打开文件夹", "请手动打开下面的文件夹。", str(target))
    return False


def label(text: str, name: str = "", parent: QWidget | None = None, *, wrap: bool = False) -> QLabel:
    widget = QLabel(text, parent)
    if name:
        widget.setObjectName(name)
    widget.setWordWrap(wrap)
    return widget


def button(text: str, name: str = "SecondaryButton", parent: QWidget | None = None,
           *, tip: str = "") -> QPushButton:
    widget = QPushButton(text, parent)
    widget.setObjectName(name)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    widget.setMinimumHeight(TOUCH_TARGET)
    if tip:
        widget.setToolTip(tip)
    return widget


def enable_touch_scroll(area: QAbstractScrollArea) -> None:
    """Register a scroll area with the workbench touch-scroll controller."""
    if isinstance(area, TouchScrollArea):
        return
    get_touch_controller().register(area)


class ResponsiveColumns(QWidget):
    """Two side-by-side cards that stack when the page gets narrow.

    The parent does not have to rebuild any widgets: only the direction and
    stretch factors of this small layout change when the available width drops
    below ``compact_below`` logical pixels.
    """

    def __init__(self, left: QWidget, right: QWidget, *, stretches: tuple[int, int] = (5, 3),
                 compact_below: int = 880, spacing: int = 18, compact_spacing: int = 14,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._left = left
        self._right = right
        self._stretches = stretches
        self.compact_below = compact_below
        self._spacing = spacing
        self._compact_spacing = compact_spacing
        self.is_compact: bool | None = None
        self._layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.addWidget(left)
        self._layout.addWidget(right)
        # Start in compact mode so a scroll area can shrink to a narrow viewport
        # on the very first layout pass.  At desktop widths resizeEvent promotes
        # the cards back to two columns as soon as the real width is known.
        self._apply(True)

    def _apply(self, compact: bool) -> None:
        if compact == self.is_compact:
            return
        self.is_compact = compact
        if compact:
            self._layout.setDirection(QBoxLayout.Direction.TopToBottom)
            self._layout.setSpacing(self._compact_spacing)
            self._layout.setStretch(0, 0)
            self._layout.setStretch(1, 0)
        else:
            self._layout.setDirection(QBoxLayout.Direction.LeftToRight)
            self._layout.setSpacing(self._spacing)
            self._layout.setStretch(0, self._stretches[0])
            self._layout.setStretch(1, self._stretches[1])

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply(min(event.size().width(), self._viewport_width()) < self.compact_below)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self.refresh_layout)

    def _viewport_width(self) -> int:
        parent = self.parentWidget()
        while parent is not None:
            if isinstance(parent, QAbstractScrollArea):
                return parent.viewport().width()
            parent = parent.parentWidget()
        return self.width()

    def refresh_layout(self) -> None:
        width = min(self.width(), self._viewport_width())
        self._apply(width < self.compact_below)


class Card(QFrame):
    def __init__(self, parent: QWidget | None = None, *, margins: tuple[int, int, int, int] = (22, 20, 22, 20),
                 spacing: int = 12) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(*margins)
        self.layout_.setSpacing(spacing)


class PageHeader(QWidget):
    def __init__(self, title: str, subtitle: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)
        layout.addWidget(label(title, "PageTitle"))
        self.subtitle = label(subtitle, "PageSubtitle", wrap=True)
        layout.addWidget(self.subtitle)


class Divider(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Divider")
        self.setFixedHeight(1)


class Badge(QLabel):
    def __init__(self, text: str, tone: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("Badge")
        if tone:
            self.setProperty("tone", tone)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)


class Notice(QFrame):
    action_clicked = pyqtSignal()

    def __init__(self, text: str = "", tone: str = "warn", action_text: str = "",
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Notice")
        self._tone = tone
        self.setProperty("tone", tone)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(13, 8, 10, 8)
        layout.setSpacing(8)
        self.text_label = label(text, "NoticeText", wrap=True)
        layout.addWidget(self.text_label, 1)
        self.action = button(action_text, "GhostButton", tip="")
        self.action.clicked.connect(self.action_clicked.emit)
        self.action.setVisible(bool(action_text))
        layout.addWidget(self.action)

    def set_message(self, text: str, tone: str = "warn") -> None:
        self.text_label.setText(text)
        if tone != self._tone:
            self._tone = tone
            self.setProperty("tone", tone)
            self.style().unpolish(self)
            self.style().polish(self)


def format_clock(seconds: float) -> str:
    seconds = max(0, int(seconds or 0))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def format_bytes(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / 1024 / 1024:.1f} MB"


def fill_provider_combo(combo: QComboBox, providers: list, selected: str = "") -> None:
    combo.blockSignals(True)
    combo.clear()
    selected_index = 0
    for index, provider in enumerate(providers):
        combo.addItem(provider.name, provider.id)
        if provider.id == selected:
            selected_index = index
    if combo.count():
        combo.setCurrentIndex(selected_index)
    combo.blockSignals(False)


def fill_model_combo(combo: QComboBox, provider, selected: str = "") -> None:
    combo.blockSignals(True)
    combo.clear()
    models = provider.models()
    selected_index = 0
    for index, model in enumerate(models):
        combo.addItem(model.name, model.id)
        if model.id == selected:
            selected_index = index
    if combo.count():
        combo.setCurrentIndex(selected_index)
    combo.blockSignals(False)


def fill_voice_combo(combo: QComboBox, provider, selected: str = "") -> None:
    combo.blockSignals(True)
    combo.clear()
    selected_index = -1
    for voice in provider.voices():
        extra = voice.gender or voice.language
        text = f"{voice.name} · {extra}" if extra else voice.name
        combo.addItem(text, voice.id)
        combo.setItemData(combo.count() - 1, f"{voice.name}\n{voice.id}\n{voice.description}", Qt.ItemDataRole.ToolTipRole)
        if voice.id == selected:
            selected_index = combo.count() - 1
    if selected_index < 0 and combo.count():
        selected_index = 0
    if combo.count():
        combo.setCurrentIndex(selected_index)
    else:
        combo.addItem("没有检测到可用音色", None)
    combo.blockSignals(False)


def show_error(parent: QWidget, title: str, message: str, hint: str = "") -> None:
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setWindowTitle(title)
    box.setText(message)
    if hint:
        box.setInformativeText(hint)
    box.setStandardButtons(QMessageBox.StandardButton.Ok)
    ok = box.button(QMessageBox.StandardButton.Ok)
    ok.setText("知道了")
    ok.setMinimumHeight(TOUCH_TARGET)
    box.exec()


def confirm(parent: QWidget, title: str, message: str, accept_text: str = "确定") -> bool:
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(title)
    box.setText(message)
    confirm_button = box.addButton(accept_text, QMessageBox.ButtonRole.AcceptRole)
    cancel_button = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
    confirm_button.setMinimumHeight(TOUCH_TARGET)
    cancel_button.setMinimumHeight(TOUCH_TARGET)
    box.exec()
    return box.clickedButton() is confirm_button


class _PlayerIconButton(QPushButton):
    """Small vector-painted controls for volume and looping."""

    def __init__(self, kind: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.kind = kind
        self._active = False
        self._volume = 0.85
        self.setFixedSize(44, 44)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("PlayerIconButton")

    def set_active(self, active: bool) -> None:
        self._active = bool(active)
        self.update()

    def set_volume(self, volume: float) -> None:
        self._volume = max(0.0, min(1.0, float(volume)))
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        fg = QColor("#F4D5A6" if self._active else "#D9E6E0")
        if not self.isEnabled():
            fg = QColor("#6B8981")
        pen = QPen(fg, 1.9)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        if self.kind == "volume":
            painter.drawPolyline(QPolygonF([
                QPointF(cx - 9, cy - 3), QPointF(cx - 5, cy - 3),
                QPointF(cx - 1, cy - 7), QPointF(cx - 1, cy + 7),
                QPointF(cx - 5, cy + 3), QPointF(cx - 9, cy + 3),
            ]))
            if self._volume > 0.02:
                painter.drawArc(QRectF(cx - 1, cy - 5, 9, 10), -52 * 16, 104 * 16)
            if self._volume > 0.55:
                painter.drawArc(QRectF(cx - 2, cy - 8, 14, 16), -50 * 16, 100 * 16)
            if self._volume <= 0.02:
                painter.drawLine(QPoint(int(cx + 1), int(cy - 2)), QPoint(int(cx + 7), int(cy + 4)))
                painter.drawLine(QPoint(int(cx + 7), int(cy - 2)), QPoint(int(cx + 1), int(cy + 4)))
        elif self.kind == "loop":
            painter.drawArc(QRectF(cx - 9, cy - 7, 18, 14), 205 * 16, 120 * 16)
            painter.drawArc(QRectF(cx - 9, cy - 7, 18, 14), 25 * 16, 120 * 16)
            painter.drawLine(QPoint(int(cx + 6), int(cy - 6)), QPoint(int(cx + 9), int(cy - 2)))
            painter.drawLine(QPoint(int(cx + 9), int(cy - 2)), QPoint(int(cx + 4), int(cy - 2)))
            painter.drawLine(QPoint(int(cx - 6), int(cy + 6)), QPoint(int(cx - 9), int(cy + 2)))
            painter.drawLine(QPoint(int(cx - 9), int(cy + 2)), QPoint(int(cx - 4), int(cy + 2)))
            painter.drawPolyline(QPolygonF([
                QPointF(cx + 13, cy - 2), QPointF(cx + 17, cy + 2), QPointF(cx + 13, cy + 6),
            ]))
        painter.end()


class _VolumePopup(QFrame):
    """Compact opaque volume surface, painted explicitly for Windows high DPI."""

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#426C64"), 1.0))
        painter.setBrush(QColor("#173F38"))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 14, 14)
        painter.end()


class PlayerBar(QFrame):
    """One reusable player for generated audio, with save-as and open-folder."""

    saved_as = pyqtSignal(str)
    volume_changed = pyqtSignal(float)
    artifact_changed = pyqtSignal(object)

    def __init__(self, parent: QWidget | None = None, *, volume: float = 0.85) -> None:
        super().__init__(parent)
        self.setObjectName("PlayerBar")
        self.setMinimumHeight(100)
        self.setMaximumHeight(110)
        self.artifact: AudioArtifact | None = None
        self._source_path: Path | None = None
        self._display_title = ""
        self._slider_down = False
        self._duration_ms = 0
        self._has_loaded = False
        self._temp_paths: list[Path] = []
        self._preview_dir: Path | None = None
        self._volume = max(0.0, min(1.0, float(volume)))
        self._loop_mode = "off"
        self._playlist: list[AudioArtifact] = []
        self._volume_popup: QFrame | None = None
        self._loop_menu: QMenu | None = None
        self._loop_actions = {}

        self.audio_output = QAudioOutput(self)
        self.audio_output.setVolume(self._volume)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio_output)
        self.player.positionChanged.connect(self._position_changed)
        self.player.durationChanged.connect(self._duration_changed)
        self.player.playbackStateChanged.connect(self._state_changed)
        self.player.mediaStatusChanged.connect(self._media_status_changed)
        self.player.errorOccurred.connect(self._error)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 13, 12, 13)
        layout.setSpacing(8)
        self.play_button = TransportButton()
        self.play_button.setObjectName("PlayButton")
        self.play_button.setFixedSize(58, 58)
        self.play_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_button.setToolTip("播放 / 暂停")
        self.play_button.clicked.connect(self.toggle)
        layout.addWidget(self.play_button)

        info_panel = QWidget()
        info_panel.setObjectName("PlayerInfo")
        info_panel.setMinimumWidth(170)
        info_panel.setMaximumWidth(260)
        info_panel.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        info = QVBoxLayout(info_panel)
        info.setContentsMargins(0, 0, 0, 0)
        info.setSpacing(2)
        self.title_label = label("准备聆听", "PlayerTitle")
        self.subtitle_label = label("生成的音频会出现在这里", "PlayerSub")
        self.title_label.setMinimumWidth(0)
        self.subtitle_label.setMinimumWidth(0)
        info.addWidget(self.title_label)
        info.addWidget(self.subtitle_label)
        layout.addWidget(info_panel)

        timeline = QVBoxLayout()
        timeline.setSpacing(1)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setObjectName("PlayerSlider")
        self.slider.setRange(0, 1000)
        self.slider.setMinimumWidth(72)
        self.slider.setEnabled(False)
        self.slider.sliderPressed.connect(self._slider_pressed)
        self.slider.sliderReleased.connect(self._slider_released)
        self.slider.sliderMoved.connect(self._slider_moved)
        timeline.addWidget(self.slider)
        self.time_label = label("00:00 / 00:00", "PlayerTime")
        self.time_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        timeline.addWidget(self.time_label)
        layout.addLayout(timeline, 1)

        self.volume_button = _PlayerIconButton("volume")
        self.volume_button.setAccessibleName("音量")
        self.volume_button.setToolTip("音量")
        self.volume_button.set_volume(self._volume)
        self.volume_button.clicked.connect(self._toggle_volume_popup)
        layout.addWidget(self.volume_button)

        self.loop_button = _PlayerIconButton("loop")
        self.loop_button.setAccessibleName("循环播放")
        self.loop_button.setToolTip("循环播放")
        self.loop_button.clicked.connect(self._show_loop_menu)
        layout.addWidget(self.loop_button)

        self.save_button = button("另存为", "PlayerAction", tip="把当前音频另存到你选择的位置")
        self.save_button.clicked.connect(self.save_as)
        self.open_button = button("打开位置", "PlayerAction", tip="在文件管理器中显示音频文件")
        self.open_button.clicked.connect(self.open_location)
        layout.addWidget(self.save_button)
        layout.addWidget(self.open_button)
        self._set_enabled(False)

    def set_volume(self, volume: float) -> None:
        self._volume = max(0.0, min(1.0, float(volume)))
        self.audio_output.setVolume(self._volume)
        self.volume_button.set_volume(self._volume)
        if self._volume_popup is not None:
            self._volume_slider.blockSignals(True)
            self._volume_slider.setValue(round(self._volume * 100))
            self._volume_slider.blockSignals(False)
            self._volume_value.setText(f"{round(self._volume * 100)}%")

    def _toggle_volume_popup(self) -> None:
        if self._volume_popup is None:
            popup = _VolumePopup(self, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
            popup.setObjectName("VolumePopup")
            popup.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            box = QHBoxLayout(popup)
            box.setContentsMargins(14, 12, 14, 12)
            box.setSpacing(10)
            box.addWidget(label("音量", "VolumeLabel"))
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setObjectName("VolumeSlider")
            slider.setRange(0, 100)
            slider.setFixedWidth(150)
            slider.setMinimumHeight(36)
            slider.setValue(round(self._volume * 100))
            box.addWidget(slider)
            value = label(f"{round(self._volume * 100)}%", "VolumeValue")
            value.setFixedWidth(40)
            box.addWidget(value)
            slider.valueChanged.connect(self._on_volume_slider)
            self._volume_popup = popup
            self._volume_slider = slider
            self._volume_value = value
        if self._volume_popup.isVisible():
            self._volume_popup.hide()
            return
        self._volume_popup.adjustSize()
        pos = self.volume_button.mapToGlobal(QPoint(0, 0))
        x = max(8, min(pos.x() - self._volume_popup.width() // 2 + 22,
                       self.screen().availableGeometry().right() - self._volume_popup.width() - 8))
        y = max(8, pos.y() - self._volume_popup.height() - 8)
        self._volume_popup.move(x, y)
        self._volume_popup.show()

    def _on_volume_slider(self, value: int) -> None:
        self.set_volume(value / 100.0)
        self.volume_changed.emit(self._volume)

    def _make_loop_icon(self, mode: str) -> QIcon:
        pix = QPixmap(24, 24)
        pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor("#1B4E46"), 2.0)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        if mode == "off":
            painter.drawLine(5, 7, 19, 19)
            painter.drawLine(19, 7, 5, 19)
        elif mode == "one":
            painter.drawArc(QRectF(4, 5, 16, 14), 205 * 16, 130 * 16)
            painter.drawArc(QRectF(4, 5, 16, 14), 25 * 16, 130 * 16)
            painter.drawText(QRectF(4, 5, 16, 14), Qt.AlignmentFlag.AlignCenter, "1")
        else:
            painter.drawArc(QRectF(3, 6, 18, 12), 205 * 16, 130 * 16)
            painter.drawArc(QRectF(3, 6, 18, 12), 25 * 16, 130 * 16)
        painter.end()
        return QIcon(pix)

    def _ensure_loop_menu(self) -> None:
        if self._loop_menu is not None:
            return
        menu = QMenu(self)
        menu.setObjectName("LoopMenu")
        for mode, text in (("off", "不循环"), ("one", "单曲循环"), ("all", "列表循环")):
            action = menu.addAction(self._make_loop_icon(mode), text)
            action.setCheckable(True)
            action.setChecked(mode == self._loop_mode)
            action.triggered.connect(lambda checked=False, m=mode: self.set_loop_mode(m))
            self._loop_actions[mode] = action
        self._loop_menu = menu

    def _show_loop_menu(self) -> None:
        self._ensure_loop_menu()
        for mode, action in self._loop_actions.items():
            action.setChecked(mode == self._loop_mode)
        self._loop_menu.exec(self.loop_button.mapToGlobal(QPoint(0, self.loop_button.height() + 4)))

    def set_loop_mode(self, mode: str) -> None:
        self._loop_mode = mode if mode in ("off", "one", "all") else "off"
        for candidate, action in self._loop_actions.items():
            action.setChecked(candidate == self._loop_mode)
        self.loop_button.set_active(self._loop_mode != "off")
        labels = {"off": "不循环", "one": "单曲循环", "all": "列表循环"}
        self.loop_button.setToolTip(f"循环播放：{labels[self._loop_mode]}（点击更改）")
        self.loop_button.setAccessibleName(f"循环播放，当前{labels[self._loop_mode]}")

    def set_playlist(self, artifacts: list[AudioArtifact]) -> None:
        self._playlist = [a for a in artifacts if Path(a.path).exists()]

    def _media_status_changed(self, status) -> None:
        if status != QMediaPlayer.MediaStatus.EndOfMedia or self._loop_mode == "off":
            return
        if self._loop_mode == "all" and len(self._playlist) > 1:
            current = Path(self._original_audio_path() or "")
            index = next((i for i, item in enumerate(self._playlist) if Path(item.path) == current), -1)
            nxt = self._playlist[(index + 1) % len(self._playlist)]
            self.load_artifact(nxt, autoplay=True)
            return
        self.player.setPosition(0)
        self.player.play()

    def set_preview_dir(self, path: Path) -> None:
        self._preview_dir = Path(path)

    def _set_enabled(self, enabled: bool) -> None:
        self.play_button.setEnabled(enabled)
        self.save_button.setEnabled(enabled)
        self.open_button.setEnabled(enabled)
        self.slider.setEnabled(enabled)

    def load_artifact(self, artifact: AudioArtifact, autoplay: bool = True, title: str = "") -> None:
        self.artifact = artifact
        self.artifact_changed.emit(artifact)
        self._display_title = title or artifact.text.strip().replace("\n", " ")
        path = Path(artifact.path)
        if not path.exists():
            self._show_missing()
            return
        source = path
        fmt = artifact.audio_format.lower()
        try:
            if fmt == "pcm" or path.suffix.lower() == ".pcm":
                source = playable_wav(path, artifact.sample_rate or 24000, artifact.channels or 1)
            elif path.suffix.lower() in (".ogg", ".opus"):
                source = self._transcoded_preview(path)
        except Exception as exc:
            self._show_load_error(str(exc))
            return
        subtitle = f"{artifact.source or '合成音频'}  ·  {fmt.upper()}  ·  {format_clock(artifact.duration_seconds)}"
        self._load(source, self._display_title, subtitle, autoplay, artifact.duration_seconds)

    def load_file(self, path: Path, title: str, subtitle: str = "", autoplay: bool = False) -> None:
        path = Path(path)
        self.artifact = None
        self._display_title = title
        if not path.exists():
            self._show_missing()
            return
        source = path
        if path.suffix.lower() in (".ogg", ".opus"):
            try:
                source = self._transcoded_preview(path)
            except Exception as exc:
                self._show_load_error(str(exc))
                return
        self._load(source, title, subtitle or path.name, autoplay, 0.0)

    def _transcoded_preview(self, path: Path) -> Path:
        directory = self._preview_dir or Path(tempfile.gettempdir()) / "VoxCrate"
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"预听_{path.stem}_{int(path.stat().st_mtime)}.wav"
        if not target.exists() or target.stat().st_size <= 44:
            ok = transcode(path, target, ["-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le"])
            if not ok:
                return path
            self._temp_paths.append(target)
        return target

    def _load(self, source: Path, title: str, subtitle: str, autoplay: bool, duration_seconds: float) -> None:
        self.player.stop()
        self._source_path = source
        self._has_loaded = True
        display_title = title.strip().replace("\n", " ") if title else "合成音频"
        if len(display_title) > 26:
            display_title = display_title[:26] + "…"
        self.title_label.setText(display_title or "合成音频")
        self.subtitle_label.setText(subtitle)
        self._duration_ms = max(0, int(duration_seconds * 1000))
        self.slider.setRange(0, max(1000, self._duration_ms))
        self.slider.setValue(0)
        self.time_label.setText(f"00:00 / {format_clock(duration_seconds)}")
        self.player.setSource(QUrl.fromLocalFile(str(source)))
        self._set_enabled(True)
        if autoplay:
            self.player.play()

    def _show_missing(self) -> None:
        self._has_loaded = False
        self._set_enabled(False)
        self.title_label.setText("音频文件不存在")
        self.subtitle_label.setText("它可能已被移动或删除")
        self.time_label.setText("00:00 / 00:00")

    def _show_load_error(self, detail: str) -> None:
        self._has_loaded = False
        self._set_enabled(False)
        self.title_label.setText("无法播放当前音频")
        self.subtitle_label.setText(detail[:70])

    def toggle(self) -> None:
        if not self._has_loaded:
            return
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def stop(self) -> None:
        self.player.stop()
        self.slider.setValue(0)

    def _position_changed(self, position: int) -> None:
        if not self._slider_down:
            self.slider.setValue(position)
        self._update_time()

    def _duration_changed(self, duration: int) -> None:
        if duration > 0:
            self._duration_ms = duration
            if not self._slider_down:
                self.slider.setRange(0, max(1000, duration))
        self._update_time()

    def _state_changed(self, state) -> None:
        self.play_button.setPlaying(state == QMediaPlayer.PlaybackState.PlayingState)

    def _error(self, error, message: str = "") -> None:
        if not self._has_loaded or error == QMediaPlayer.Error.NoError:
            return
        self.subtitle_label.setText(f"播放失败 · {message[:50] or '系统缺少对应解码组件'}")

    def _update_time(self) -> None:
        current = self.slider.value() if self._slider_down else self.player.position()
        total = self._duration_ms or max(1, self.slider.maximum())
        self.time_label.setText(f"{format_clock(current / 1000)} / {format_clock(total / 1000)}")

    def _slider_pressed(self) -> None:
        self._slider_down = True

    def _slider_moved(self, value: int) -> None:
        self._update_time()

    def _slider_released(self) -> None:
        self._slider_down = False
        if self._has_loaded:
            self.player.setPosition(self.slider.value())

    def _original_audio_path(self) -> Path | None:
        if self.artifact is not None:
            return Path(self.artifact.path)
        return self._source_path

    def save_as(self) -> None:
        original = self._original_audio_path()
        if original is None or not original.exists():
            show_error(self, "无法另存为", "当前音频文件不存在。")
            return
        suggested = original
        path, _ = QFileDialog.getSaveFileName(
            self, "另存为音频", str(suggested),
            f"{original.suffix.upper().lstrip('.') or '音频'} 文件 (*{original.suffix});;所有文件 (*.*)",
        )
        if not path:
            return
        destination = Path(path)
        if destination.suffix == "":
            destination = destination.with_suffix(original.suffix)
        try:
            if destination.resolve() == original.resolve():
                QMessageBox.information(self, "已保存", "音频已经保存在这个位置。")
                return
            atomic_copy(original, destination)
        except (OSError, ProviderError) as exc:
            show_error(self, "另存为失败", f"没能写入所选位置：{exc}")
            return
        self.saved_as.emit(str(destination))
        QMessageBox.information(self, "已另存为", f"音频已保存到：\n{destination}")

    def open_location(self) -> None:
        original = self._original_audio_path()
        if original is None or not original.exists():
            show_error(self, "文件不存在", "找不到当前音频，无法打开所在位置。")
            return
        original = original.resolve()
        open_folder(original, self)

    def shutdown(self) -> None:
        self.player.stop()
        self.player.setSource(QUrl())
        for path in self._temp_paths:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
