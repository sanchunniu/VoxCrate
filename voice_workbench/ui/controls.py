"""Custom, touch-friendly widgets used throughout the workbench.

The stock Qt widgets have very small check marks, arrows and transport glyphs on
Windows.  More importantly, Qt treats a finger drag that starts on a button or a
combo box as a click, so the page underneath never starts scrolling.  The
controls below solve both problems without relying on platform emoji fonts.
"""

from __future__ import annotations

import math
import time
import weakref

from PyQt6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, QSize, Qt, QTimer
from PyQt6.QtGui import QColor, QFontMetrics, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import (
    QAbstractButton, QAbstractItemView, QAbstractScrollArea, QAbstractSlider,
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFrame, QLineEdit,
    QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QScrollArea,
    QSpinBox, QStyle, QStyledItemDelegate, QTextEdit, QVBoxLayout, QWidget,
)


def _mix(a: str, b: str, t: float) -> QColor:
    left, right = QColor(a), QColor(b)
    return QColor(
        round(left.red() + (right.red() - left.red()) * t),
        round(left.green() + (right.green() - left.green()) * t),
        round(left.blue() + (right.blue() - left.blue()) * t),
    )


class _TouchScrollController(QObject):
    """One application-wide mouse/touch gesture recognizer for scroll areas."""

    MOVE_THRESHOLD = 8.0
    # A deliberate fast flick should cover a long page, as on a phone.  The
    # previous values coasted only ~150px and felt "sticky" on touch screens.
    # Low friction + a higher velocity ceiling gives roughly 500px of natural
    # coasting while a slow drag still stops immediately.
    FRICTION = 0.0048
    MAX_INERTIA = 2.4
    INERTIA_WINDOW = 0.09
    SPRING = 0.0009
    SPRING_DAMPING = 0.038
    # Coalesce pointer-move bursts into display frames.  A high-polling-rate
    # touchscreen or mouse otherwise forces Qt to relayout and repaint the
    # whole scroll area hundreds of times per second, which looks like lag.
    FRAME_INTERVAL = 0.011
    # Text boxes have a short scroll range.  A light, quick damping there keeps
    # the view glued to the finger instead of shooting from top to bottom.
    EDITOR_MAX_INERTIA = 0.65
    EDITOR_FRICTION = 0.011
    WHEEL_TAU = 52.0
    WHEEL_FAST_TAU = 20.0
    WHEEL_PIXELS_PER_NOTCH = 64.0

    def __init__(self, app: QApplication) -> None:
        super().__init__(app)
        self._areas: weakref.WeakSet[QAbstractScrollArea] = weakref.WeakSet()
        self._press_target: QWidget | None = None
        self._owner: QAbstractScrollArea | None = None
        self._bounce = False
        self._pressing = False
        self._dragging = False
        self._animating = False
        self._start = QPointF()
        self._last = QPointF()
        self._raw_x = 0.0
        self._raw_y = 0.0
        self._start_raw_x = 0.0
        self._start_raw_y = 0.0
        self._vel_x = 0.0
        self._vel_y = 0.0
        self._samples: list[tuple[float, float, float]] = []
        self._origin: QPoint | None = None
        self._rest_x = 0.0
        self._rest_y = 0.0
        self._last_tick = 0.0
        self._last_paint = 0.0
        self._cursor_overridden = False
        self._cancelling = False
        self._wheel_active = False
        self._wheel_target_x = 0.0
        self._wheel_target_y = 0.0
        self._wheel_tau = self.WHEEL_TAU
        self._friction = self.FRICTION
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        app.installEventFilter(self)

    def register(self, area: QAbstractScrollArea) -> None:
        self._areas.add(area)
        for bar in (area.verticalScrollBar(), area.horizontalScrollBar()):
            bar.sliderPressed.connect(lambda owner=weakref.ref(area): self.abort(owner()))

    def _lookup(self, widget: QWidget | None) -> QAbstractScrollArea | None:
        current = widget
        while current is not None:
            if isinstance(current, QAbstractSlider):
                return None
            if isinstance(current, QAbstractScrollArea):
                if isinstance(current, QPlainTextEdit | QTextEdit):
                    if self._has_range(current):
                        return current
                elif current in self._areas:
                    if self._has_range(current):
                        return current
                    return None
            current = current.parentWidget()
        return None

    @staticmethod
    def _has_range(area: QAbstractScrollArea) -> bool:
        return (
            area.verticalScrollBar().maximum() > area.verticalScrollBar().minimum()
            or area.horizontalScrollBar().maximum() > area.horizontalScrollBar().minimum()
        )

    @staticmethod
    def _range(area: QAbstractScrollArea) -> tuple[QAbstractSlider, QAbstractSlider]:
        return area.verticalScrollBar(), area.horizontalScrollBar()

    def _cancel_animation(self) -> None:
        self._finish_animation()

    def _clear_press(self) -> None:
        self._press_target = None
        self._pressing = False
        self._dragging = False
        self._samples.clear()
        self._restore_cursor()

    def abort(self, area: QAbstractScrollArea | None = None) -> None:
        if area is not None and self._owner is not area:
            return
        self._timer.stop()
        owner = self._owner
        if owner is not None:
            vbar, hbar = self._range(owner)
            self._raw_y = float(min(vbar.maximum(), max(vbar.minimum(), self._raw_y)))
            self._raw_x = float(min(hbar.maximum(), max(hbar.minimum(), self._raw_x)))
            # _finish_animation also restores the rubber-band content offset.
            self._finish_animation()
        self._wheel_active = False
        self._animating = False
        self._clear_press()
        self._owner = None
        self._origin = None

    def _set_cursor(self) -> None:
        if not self._cursor_overridden:
            QApplication.setOverrideCursor(Qt.CursorShape.ClosedHandCursor)
            self._cursor_overridden = True

    def _restore_cursor(self) -> None:
        if self._cursor_overridden:
            QApplication.restoreOverrideCursor()
            self._cursor_overridden = False

    def _place(self, area: QAbstractScrollArea | None) -> None:
        if area is None:
            return
        vbar, hbar = self._range(area)
        vmin, vmax = vbar.minimum(), vbar.maximum()
        hmin, hmax = hbar.minimum(), hbar.maximum()
        val_y = min(vmax, max(vmin, self._raw_y)) if vmax > vmin else float(vmin)
        val_x = min(hmax, max(hmin, self._raw_x)) if hmax > hmin else float(hmin)
        if vmax > vmin:
            vbar.setValue(round(val_y))
        if hmax > hmin:
            hbar.setValue(round(val_x))
        if self._bounce and isinstance(area, QScrollArea) and area.widget() is not None:
            vp = area.viewport()
            extra_y = 0.0
            extra_x = 0.0
            if self._raw_y < vmin:
                extra_y = self._rubber(vmin - self._raw_y, vp.height())
            elif self._raw_y > vmax:
                extra_y = -self._rubber(self._raw_y - vmax, vp.height())
            if self._raw_x < hmin:
                extra_x = self._rubber(hmin - self._raw_x, vp.width())
            elif self._raw_x > hmax:
                extra_x = -self._rubber(self._raw_x - hmax, vp.width())
            if self._origin is None:
                content = area.widget()
                self._origin = content.pos() + QPoint(hbar.value(), vbar.value())
            content = area.widget()
            if content is not None:
                content.move(
                    self._origin.x() - hbar.value() + round(extra_x),
                    self._origin.y() - vbar.value() + round(extra_y),
                )

    @staticmethod
    def _rubber(distance: float, extent: int) -> float:
        limit = max(120.0, min(250.0, extent * 0.30))
        return limit * distance / (distance + limit)

    def _cancel_underlying_press(self) -> None:
        """Cancel a pressed button without synthesizing a fake mouse release.

        A fake release is visible to text editors: their cursor jumps to the
        fake position and a whole paragraph gets selected.  Clear the pressed
        state or swallow the real release instead, so taps stay taps and
        dragging becomes scrolling.
        """
        target = self._press_target
        self._press_target = None
        if target is None:
            return
        current: QWidget | None = target
        while current is not None:
            cancel = getattr(current, "_cancel_touch_press", None)
            if callable(cancel):
                try:
                    cancel()
                except RuntimeError:
                    pass
                return
            if isinstance(current, QAbstractButton):
                try:
                    current.setDown(False)
                    current.update()
                except RuntimeError:
                    pass
                return
            if current is self._owner or current is self._owner.viewport():
                return
            current = current.parentWidget()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        etype = event.type()
        if etype == QEvent.Type.MouseButtonPress:
            if event.button() != Qt.MouseButton.LeftButton or self._pressing or self._dragging:
                return False
            owner = self._lookup(watched if isinstance(watched, QWidget) else None)
            if owner is None or not self._has_range(owner):
                return False
            if self._timer.isActive():
                self._cancel_animation()
            if self._press_target is not None:
                self._clear_press()
            global_pos = event.globalPosition()
            self._press_target = watched if isinstance(watched, QWidget) else None
            self._owner = owner
            self._bounce = isinstance(owner, QScrollArea)
            self._pressing = True
            self._dragging = False
            self._start = global_pos
            self._last = global_pos
            vbar, hbar = self._range(owner)
            self._raw_y = float(vbar.value())
            self._raw_x = float(hbar.value())
            self._start_raw_y = self._raw_y
            self._start_raw_x = self._raw_x
            self._vel_y = self._vel_x = 0.0
            if self._bounce:
                self._origin = owner.widget().pos() + QPoint(round(self._raw_x), round(self._raw_y))
            now = time.perf_counter()
            self._samples = [(now, self._raw_x, self._raw_y)]
            return False
        if etype == QEvent.Type.MouseMove and self._pressing:
            if event.buttons() == Qt.MouseButton.NoButton:
                # A release was lost to a native popup.  Do not stay stuck.
                self.abort(self._owner)
                return False
            global_pos = event.globalPosition()
            if not self._dragging:
                dx = global_pos.x() - self._start.x()
                dy = global_pos.y() - self._start.y()
                if math.hypot(dx, dy) < self.MOVE_THRESHOLD:
                    return True
                self._dragging = True
                self._cancel_underlying_press()
                self._set_cursor()
                self._last = global_pos
                # Apply the distance accumulated while we were still deciding
                # whether this was a tap.  It was swallowed above; dropping it
                # makes the first movement stick and then jump.
                if self._owner is not None:
                    self._raw_y = self._start_raw_y - dy
                    self._raw_x = self._start_raw_x - dx
                    vbar, hbar = self._range(self._owner)
                    if not self._bounce:
                        self._raw_y = min(float(vbar.maximum()), max(float(vbar.minimum()), self._raw_y))
                        self._raw_x = min(float(hbar.maximum()), max(float(hbar.minimum()), self._raw_x))
                    self._last_paint = 0.0
                now = time.perf_counter()
                self._samples.append((now, self._raw_x, self._raw_y))
            dx = global_pos.x() - self._last.x()
            dy = global_pos.y() - self._last.y()
            owner = self._owner
            if owner is None:
                return False
            vbar, hbar = self._range(owner)
            if vbar.maximum() > vbar.minimum():
                self._raw_y -= dy
            if hbar.maximum() > hbar.minimum():
                self._raw_x -= dx
            self._last = global_pos
            now = time.perf_counter()
            if not self._bounce:
                # Do not accumulate invisible distance beyond an end stop.
                # Keeping raw inside the range makes reversing the finger
                # respond immediately and avoids a last-moment "teleport".
                self._raw_y = min(float(vbar.maximum()), max(float(vbar.minimum()), self._raw_y))
                self._raw_x = min(float(hbar.maximum()), max(float(hbar.minimum()), self._raw_x))
            self._samples.append((now, self._raw_x, self._raw_y))
            self._samples = [s for s in self._samples if now - s[0] <= 0.12]
            # Follow the pointer at display rate, not at the device's report
            # rate.  The timer paints the newest raw position on the next
            # frame; release always paints the final position synchronously.
            if now - self._last_paint >= self.FRAME_INTERVAL:
                self._place(owner)
                self._last_paint = now
            if not self._timer.isActive():
                self._last_tick = now
                self._timer.start()
            return True
        if etype == QEvent.Type.MouseButtonRelease:
            if event.button() != Qt.MouseButton.LeftButton:
                return False
            if self._dragging:
                owner = self._owner
                self._dragging = False
                self._press_target = None
                self._pressing = False
                if owner is not None:
                    self._place(owner)
                self._start_inertia(owner)
                return True
            if self._pressing:
                self._clear_press()
                self._owner = None
            return False
        if etype == QEvent.Type.Wheel:
            return self._handle_wheel(watched, event)
        if etype in (QEvent.Type.WindowDeactivate, QEvent.Type.ApplicationDeactivate):
            if self._pressing or self._dragging:
                self.abort(self._owner)
        return False

    def _handle_wheel(self, watched: QObject, event) -> bool:
        """Smoothly animate wheel/trackpad input instead of jumping by lines."""
        if self._pressing or self._dragging:
            return False
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            return False
        owner = self._lookup(watched if isinstance(watched, QWidget) else None)
        if owner is None or not self._has_range(owner):
            return False
        angle = event.angleDelta()
        pixels = event.pixelDelta()
        vbar, hbar = self._range(owner)
        dy = 0.0
        dx = 0.0
        if not pixels.isNull():
            dy = -float(pixels.y())
            dx = -float(pixels.x())
            tau = self.WHEEL_FAST_TAU
        else:
            dy = -angle.y() / 120.0 * self.WHEEL_PIXELS_PER_NOTCH
            dx = -angle.x() / 120.0 * self.WHEEL_PIXELS_PER_NOTCH
            tau = self.WHEEL_TAU
        if not dx and not dy:
            return False
        continuing = self._wheel_active and self._owner is owner
        if not continuing:
            # A new flick of the wheel supersedes leftover momentum.
            self.abort(None)
            self._owner = owner
            self._bounce = False
            self._animating = False
            self._wheel_active = True
            self._raw_y = float(vbar.value())
            self._raw_x = float(hbar.value())
            self._wheel_target_y = self._raw_y
            self._wheel_target_x = self._raw_x
        self._wheel_tau = tau
        if vbar.maximum() > vbar.minimum() and dy:
            self._wheel_target_y = min(
                float(vbar.maximum()),
                max(float(vbar.minimum()), self._wheel_target_y + dy),
            )
        if hbar.maximum() > hbar.minimum() and dx:
            self._wheel_target_x = min(
                float(hbar.maximum()),
                max(float(hbar.minimum()), self._wheel_target_x + dx),
            )
        self._last_tick = time.perf_counter()
        if not self._timer.isActive():
            self._timer.start()
        return True

    def _start_inertia(self, owner: QAbstractScrollArea | None) -> None:
        if owner is None or len(self._samples) < 2:
            self._clear_press()
            self._owner = None
            return
        now, last_x, last_y = self._samples[-1]
        first = next((s for s in self._samples if now - s[0] <= self.INERTIA_WINDOW), self._samples[0])
        dt = max(0.012, now - first[0])
        age = time.perf_counter() - now
        if age > 0.075:
            # The finger rested before lifting: this is not a flick.
            self._vel_x = self._vel_y = 0.0
        else:
            editor = isinstance(owner, (QPlainTextEdit, QTextEdit))
            limit = self.EDITOR_MAX_INERTIA if editor else self.MAX_INERTIA
            self._friction = self.EDITOR_FRICTION if editor else self.FRICTION
            self._vel_x = max(-limit, min(limit, (last_x - first[1]) / dt))
            self._vel_y = max(-limit, min(limit, (last_y - first[2]) / dt))
        vbar, hbar = self._range(owner)
        if vbar.maximum() <= vbar.minimum():
            self._raw_y = float(vbar.value())
            self._vel_y = 0.0
        if hbar.maximum() <= hbar.minimum():
            self._raw_x = float(hbar.value())
            self._vel_x = 0.0
        self._owner = owner
        if abs(self._vel_x) < 0.02 and abs(self._vel_y) < 0.02:
            self._place(owner)
            self._finish_animation()
            return
        self._animating = True
        self._last_tick = time.perf_counter()
        self._timer.start()

    def _tick(self) -> None:
        owner = self._owner
        if owner is None:
            self._timer.stop()
            return
        now = time.perf_counter()
        dt = min(32.0, max(1.0, (now - self._last_tick) * 1000.0))
        self._last_tick = now
        if self._pressing:
            # Newest drag position is rendered once for this display frame.
            self._place(owner)
            return
        try:
            vbar, hbar = self._range(owner)
        except RuntimeError:
            self._discard_animation()
            return
        vmin, vmax = vbar.minimum(), vbar.maximum()
        hmin, hmax = hbar.minimum(), hbar.maximum()
        if self._wheel_active:
            alpha = 1.0 - math.exp(-dt / self._wheel_tau)
            if vmax > vmin:
                self._raw_y += (self._wheel_target_y - self._raw_y) * alpha
            if hmax > hmin:
                self._raw_x += (self._wheel_target_x - self._raw_x) * alpha
            done = (
                (vmax <= vmin or abs(self._wheel_target_y - self._raw_y) < 0.35)
                and (hmax <= hmin or abs(self._wheel_target_x - self._raw_x) < 0.35)
            )
            if done:
                self._raw_y = self._wheel_target_y
                self._raw_x = self._wheel_target_x
                self._place(owner)
                self._finish_wheel()
            else:
                self._place(owner)
            return
        vertical = vmax > vmin
        horizontal = hmax > hmin
        if vertical:
            self._raw_y, self._vel_y = self._advance_axis(self._raw_y, self._vel_y, vmin, vmax, dt)
        if horizontal:
            self._raw_x, self._vel_x = self._advance_axis(self._raw_x, self._vel_x, hmin, hmax, dt)
        self._place(owner)
        settled = True
        for raw, vel, lo, hi, active in (
            (self._raw_y, self._vel_y, vmin, vmax, vertical),
            (self._raw_x, self._vel_x, hmin, hmax, horizontal),
        ):
            if not active:
                continue
            outside = raw < lo or raw > hi
            if self._bounce:
                if outside:
                    excess = lo - raw if raw < lo else raw - hi
                    if excess >= 0.3 or abs(vel) >= 0.025:
                        settled = False
                elif abs(vel) >= 0.025:
                    settled = False
            elif abs(vel) >= 0.025:
                settled = False
        if settled:
            self._finish_animation()

    def _advance_axis(self, raw: float, velocity: float, lo: int, hi: int, dt: float) -> tuple[float, float]:
        raw += velocity * dt
        if raw < lo:
            if not self._bounce:
                return float(lo), 0.0
            velocity += (-self.SPRING * (raw - lo) - self.SPRING_DAMPING * velocity) * dt
        elif raw > hi:
            if not self._bounce:
                return float(hi), 0.0
            velocity += (-self.SPRING * (raw - hi) - self.SPRING_DAMPING * velocity) * dt
        else:
            velocity *= math.exp(-self._friction * dt)
        return raw, velocity

    def _finish_wheel(self) -> None:
        owner = self._owner
        if owner is not None:
            try:
                owner.verticalScrollBar()
            except RuntimeError:
                self._discard_animation()
                return
        self._timer.stop()
        if owner is not None:
            vbar, hbar = self._range(owner)
            self._raw_y = float(min(vbar.maximum(), max(vbar.minimum(), self._raw_y)))
            self._raw_x = float(min(hbar.maximum(), max(hbar.minimum(), self._raw_x)))
            self._bounce = False
            self._place(owner)
        self._wheel_active = False
        self._animating = False
        self._timer.stop()
        self._clear_press()
        self._owner = None
        self._origin = None

    def _finish_animation(self) -> None:
        owner = self._owner
        if owner is not None:
            try:
                owner.verticalScrollBar()
            except RuntimeError:
                self._discard_animation()
                return
        self._timer.stop()
        self._wheel_active = False
        if owner is not None:
            vbar, hbar = self._range(owner)
            self._raw_y = float(min(vbar.maximum(), max(vbar.minimum(), self._raw_y)))
            self._raw_x = float(min(hbar.maximum(), max(hbar.minimum(), self._raw_x)))
            self._place(owner)
            if self._bounce and owner.widget() is not None:
                owner.widget().move(
                    self._origin.x() - hbar.value() if self._origin else owner.widget().x(),
                    self._origin.y() - vbar.value() if self._origin else owner.widget().y(),
                )
        self._animating = False
        self._clear_press()
        self._owner = None
        self._origin = None

    def _discard_animation(self) -> None:
        """Forget a popup/scroll area that Qt destroyed while momentum ran."""
        self._timer.stop()
        self._wheel_active = False
        self._animating = False
        self._clear_press()
        self._owner = None
        self._origin = None


_controller: _TouchScrollController | None = None


def get_touch_controller() -> _TouchScrollController:
    global _controller
    if _controller is None:
        app = QApplication.instance()
        if not isinstance(app, QApplication):
            raise RuntimeError("A QApplication is required before creating controls")
        _controller = _TouchScrollController(app)
    return _controller


class TouchScrollArea(QScrollArea):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.viewport().setAutoFillBackground(False)
        get_touch_controller().register(self)

    def resizeEvent(self, event) -> None:
        get_touch_controller().abort(self)
        super().resizeEvent(event)

    def hideEvent(self, event) -> None:
        get_touch_controller().abort(self)
        super().hideEvent(event)


class TouchCheckBox(QCheckBox):
    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(46)
        self.setSizePolicy(self.sizePolicy().horizontalPolicy(), self.sizePolicy().verticalPolicy())

    def sizeHint(self) -> QSize:
        fm = QFontMetrics(self.font())
        return QSize(44 + fm.horizontalAdvance(self.text()) + 10, 46)

    def minimumSizeHint(self) -> QSize:
        return QSize(min(160, 40 + QFontMetrics(self.font()).horizontalAdvance(self.text())), 46)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        enabled = self.isEnabled()
        h = self.height()
        box = QRectF(3.5, (h - 24) / 2, 24, 24)
        checked = self.checkState() == Qt.CheckState.Checked
        partial = self.checkState() == Qt.CheckState.PartiallyChecked
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#246E64" if checked or partial else "#FFFDF9") if enabled else QColor("#E3E4DD"))
        painter.drawRoundedRect(box, 6.5, 6.5)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        border = QColor("#246E64" if checked or partial else "#9EA9A2")
        if not enabled:
            border = QColor("#C6CEC7")
        painter.setPen(QPen(border, 1.5))
        painter.drawRoundedRect(box, 6.5, 6.5)
        if checked:
            pen = QPen(QColor("#FFFDF7"), 2.8)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.drawPolyline(
                QPolygonF([
                    QPointF(box.left() + 5.7, box.top() + 12.4),
                    QPointF(box.left() + 10.4, box.top() + 17.0),
                    QPointF(box.right() - 5.0, box.top() + 7.0),
                ])
            )
        elif partial:
            pen = QPen(QColor("#FFFDF7"), 2.8)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawLine(QPointF(box.left() + 6, box.center().y()), QPointF(box.right() - 6, box.center().y()))
        text = self.text()
        if text:
            painter.setFont(self.font())
            painter.setPen(QColor("#263F3A" if enabled else "#98A29C"))
            fm = QFontMetrics(self.font())
            text_rect = QRectF(39, 0, max(0, self.width() - 43), h)
            elided = fm.elidedText(text, Qt.TextElideMode.ElideRight, int(text_rect.width()))
            painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), elided)
        painter.end()


class _TouchSpinMixin:
    """Draw 44 px minus/plus targets at both ends of a spin box."""

    _BUTTON_WIDTH = 44
    _pressed_zone = 0

    def _init_touch_spin(self) -> None:
        self.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.setMinimumHeight(46)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        edit = self.lineEdit()
        if edit is not None:
            edit.installEventFilter(self)

    def _zone_at(self, x: float) -> int:
        if x <= self._BUTTON_WIDTH:
            return -1
        if x >= self.width() - self._BUTTON_WIDTH:
            return 1
        return 0

    def _step(self, zone: int) -> None:
        if zone < 0:
            self.stepDown()
        elif zone > 0:
            self.stepUp()

    def _cancel_touch_press(self) -> None:
        # A drag that started on the painted minus/plus zone is a page scroll,
        # not a value change.
        if self._pressed_zone:
            self._pressed_zone = 0
            self.update()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        edit = self.lineEdit()
        if watched is edit and event.type() in (
            QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease, QEvent.Type.MouseButtonDblClick,
        ):
            global_pos = watched.mapToGlobal(event.position().toPoint())
            zone = self._zone_at(self.mapFromGlobal(global_pos).x())
            if zone:
                if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                    self._pressed_zone = zone
                    self.update()
                    return True
                if event.type() == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                    pressed = self._pressed_zone
                    self._pressed_zone = 0
                    if pressed and pressed == zone:
                        self._step(zone)
                    self.update()
                    return True
                if event.type() == QEvent.Type.MouseButtonDblClick:
                    return True
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event) -> None:
        zone = self._zone_at(event.position().x())
        if zone and event.button() == Qt.MouseButton.LeftButton:
            self._pressed_zone = zone
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        zone = self._zone_at(event.position().x())
        if self._pressed_zone:
            pressed = self._pressed_zone
            self._pressed_zone = 0
            if event.button() == Qt.MouseButton.LeftButton and pressed == zone:
                self._step(zone)
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        enabled = self.isEnabled()
        w, h = self.width(), self.height()
        line_color = QColor("#E4D8C8" if enabled else "#ECE7DF")
        painter.setPen(QPen(line_color, 1))
        painter.drawLine(44, 7, 44, h - 7)
        painter.drawLine(w - 44, 7, w - 44, h - 7)
        for zone, cx in ((-1, 22), (1, w - 22)):
            cy = h / 2
            circle = QRectF(cx - 13, cy - 13, 26, 26)
            if self._pressed_zone == zone and enabled:
                fill = QColor("#DDEAE4")
            else:
                fill = QColor("#F4ECDF" if enabled else "#F1EEE8")
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill)
            painter.drawEllipse(circle)
            color = QColor("#1C665D" if enabled else "#A8B2AC")
            pen = QPen(color, 2.2)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawLine(QPointF(cx - 5.5, cy), QPointF(cx + 5.5, cy))
            if zone > 0:
                painter.drawLine(QPointF(cx, cy - 5.5), QPointF(cx, cy + 5.5))
        painter.end()


class TouchSpinBox(_TouchSpinMixin, QSpinBox):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._init_touch_spin()


class TouchDoubleSpinBox(_TouchSpinMixin, QDoubleSpinBox):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._init_touch_spin()


class _ComboItemDelegate(QStyledItemDelegate):
    """Paint one clean 46 px row, independent of the global QSS padding."""

    ROW_HEIGHT = 46

    def sizeHint(self, option, index) -> QSize:
        hint = super().sizeHint(option, index)
        return QSize(hint.width(), self.ROW_HEIGHT)

    def paint(self, painter: QPainter, option, index) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(option.rect).adjusted(2, 2, -2, -2)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        if selected or hovered:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#DDEDE7" if selected else QColor("#F2EDE2")))
            painter.drawRoundedRect(rect, 8, 8)
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        font = option.font
        font.setPixelSize(15)
        font.setBold(selected)
        painter.setFont(font)
        painter.setPen(QColor("#174F47" if selected else "#263B35"))
        fm = QFontMetrics(font)
        elided = fm.elidedText(text, Qt.TextElideMode.ElideRight, max(0, int(rect.width()) - 24))
        painter.drawText(
            rect.adjusted(12, 0, -12, 0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            elided,
        )
        painter.restore()


class _ComboPopupList(QListWidget):
    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.window().close()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            item = self.currentItem()
            if item is not None:
                self.itemActivated.emit(item)
            event.accept()
            return
        super().keyPressEvent(event)


class _ComboPopup(QFrame):
    """A compact, top-aligned popup owned by one TouchComboBox."""

    def __init__(self, combo: "TouchComboBox") -> None:
        super().__init__(
            combo,
            Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint,
        )
        self.combo = combo
        self.setObjectName("ComboPopup")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(5, 5, 5, 5)
        layout.setSpacing(0)
        self.list = _ComboPopupList(self)
        self.list.setObjectName("ComboPopupList")
        self.list.setFrameShape(QFrame.Shape.NoFrame)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.list.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.list.setMouseTracking(True)
        self.list.viewport().setMouseTracking(True)
        self.list.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.list.setStyleSheet(
            "QListWidget { background: transparent; border: 0; outline: 0; padding: 0; }"
            "QListWidget::item { background: transparent; border: 0; "
            "min-height: 46px; max-height: 46px; height: 46px; padding: 0; margin: 0; }"
        )
        delegate = _ComboItemDelegate(self.list)
        self.list.setItemDelegate(delegate)
        layout.addWidget(self.list)
        self.list.itemClicked.connect(self._activate)
        self.list.itemActivated.connect(self._activate)
        # Register the popup list with the same drag/inertia recognizer as
        # pages, so long voice lists can also be swiped with a finger.
        get_touch_controller().register(self.list)

    def paintEvent(self, event) -> None:
        # A translucent Qt.Popup must paint its own rounded surface; letting
        # the default frame paint yields a transparent menu on Windows.
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(QColor("#D6CCB9"), 1.0))
        painter.setBrush(QColor("#FFFDF8"))
        painter.drawRoundedRect(rect, 12, 12)
        painter.end()

    def _activate(self, item: QListWidgetItem) -> None:
        try:
            index = self.list.row(item)
        except RuntimeError:
            return
        self.combo._commit_popup(index)


class TouchComboBox(QComboBox):
    """A large combo whose menu is compact, fixed-height and top-aligned."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(46)
        self._press_active = False
        self._press_pos = QPointF()
        self._popup: _ComboPopup | None = None
        self.model().rowsInserted.connect(self._close_stale_popup)
        self.model().rowsRemoved.connect(self._close_stale_popup)
        self.model().modelReset.connect(self._close_stale_popup)

    def _close_stale_popup(self, *args) -> None:
        if self._popup is not None:
            self.hidePopup()

    def _cancel_touch_press(self) -> None:
        self._press_active = False
        self.update()

    def popup_list(self) -> QListWidget | None:
        """The visible menu list while open (handy for accessibility/tests)."""
        return self._popup.list if self._popup is not None else None

    def showPopup(self) -> None:
        if not self.isEnabled() or self.count() == 0:
            return
        # A menu can have been closed by Qt (outside click, Alt+Tab) while our
        # reference remains.  Start from a clean slate every time.
        self.hidePopup()
        popup = _ComboPopup(self)
        list_widget = popup.list
        row_height = _ComboItemDelegate.ROW_HEIGHT
        for index in range(self.count()):
            item = QListWidgetItem(self.itemText(index))
            item.setSizeHint(QSize(1, row_height))
            if not self.itemIcon(index).isNull():
                item.setIcon(self.itemIcon(index))
            list_widget.addItem(item)

        screen = self.screen() or QApplication.primaryScreen()
        available = screen.availableGeometry() if screen is not None else self.rect()
        width = min(max(self.width(), 240), max(240, available.width() - 8))
        anchor = self.mapToGlobal(QPoint(0, self.height()))
        top = self.mapToGlobal(QPoint(0, 0))
        natural = min(self.count(), 8) * row_height + 10
        below = available.bottom() - anchor.y() - 4
        above = top.y() - available.top() - 4

        # Prefer the area immediately below the field, even when that means
        # showing a few fewer rows.  Its top edge is always exactly the
        # field's bottom edge, never shifted to the current row as the Windows
        # native popup does.  Only a field very close to the bottom edge opens
        # upwards, and then its bottom edge is exactly the field's top edge.
        minimum_below = min(natural, 4 * row_height + 10)
        opens_above = below < minimum_below and above > below
        if opens_above:
            height = max(row_height + 10, min(natural, above))
        elif below >= minimum_below:
            height = min(natural, below)
        else:
            height = max(row_height + 10, min(natural, below))
        height = max(row_height + 10, min(height, natural))
        x = max(available.left() + 4, min(anchor.x(), available.right() - width - 3))
        # Round the popup to a whole number of rows; extra space below a short
        # menu is better than half of a cut-off row.
        list_height = min(self.count(), 8, max(1, (height - 10) // row_height)) * row_height
        popup_height = list_height + 10
        popup.setFixedSize(width, popup_height)
        y = top.y() - popup_height if opens_above else anchor.y()
        y = max(available.top() + 4, min(y, available.bottom() - popup_height - 4))
        popup.move(x, y)
        self._popup = popup

        current = self.currentIndex()
        if 0 <= current < self.count():
            list_widget.setCurrentRow(current)
        popup.show()
        popup.raise_()
        list_widget.setFocus(Qt.FocusReason.PopupFocusReason)
        if 0 <= current < self.count():
            list_widget.scrollToItem(
                list_widget.item(current),
                QAbstractItemView.ScrollHint.EnsureVisible,
            )

    def _commit_popup(self, index: int) -> None:
        self.hidePopup()
        if 0 <= index < self.count():
            self.setCurrentIndex(index)
            self.activated.emit(index)

    def hidePopup(self) -> None:
        popup = self._popup
        self._popup = None
        if popup is not None:
            try:
                popup.close()
                popup.deleteLater()
            except RuntimeError:
                pass

    def wheelEvent(self, event) -> None:
        # Scrolling a page with a wheel must never silently change a voice.
        event.ignore()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_active = True
            self._press_pos = event.position()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._press_active:
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._press_active and event.button() == Qt.MouseButton.LeftButton:
            self._press_active = False
            if self.rect().contains(event.position().toPoint()):
                self.showPopup()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        enabled = self.isEnabled()
        fill = QColor("#FFFDF9" if enabled else "#F2EFE8")
        border = QColor("#B68A5B" if self.hasFocus() and enabled else "#D8C8B6")
        if not enabled:
            border = QColor("#E3DED5")
        painter.setBrush(fill)
        painter.setPen(QPen(border, 1.0))
        painter.drawRoundedRect(rect, 10, 10)
        text_rect = QRectF(15, 0, max(0, self.width() - 54), self.height())
        painter.setFont(self.font())
        painter.setPen(QColor("#223D38" if enabled else "#9AA29E"))
        fm = QFontMetrics(self.font())
        elided = fm.elidedText(self.currentText(), Qt.TextElideMode.ElideRight, int(text_rect.width()))
        painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), elided)
        cx, cy = self.width() - 25, self.height() / 2
        pen = QPen(QColor("#9A6B3D" if enabled else "#B9B8B4"), 2.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawPolyline(QPolygonF([
            QPointF(cx - 5.5, cy - 2.8), QPointF(cx, cy + 2.8), QPointF(cx + 5.5, cy - 2.8),
        ]))
        painter.end()


class TransportButton(QPushButton):
    """A clearly visible play triangle or pause bars, painted in vector form."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__("", parent)
        self.setProperty("playing", False)
        self.setAccessibleName("播放")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def setPlaying(self, playing: bool) -> None:
        if bool(self.property("playing")) != bool(playing):
            self.setProperty("playing", bool(playing))
            self.setAccessibleName("暂停" if playing else "播放")
            self.setToolTip("暂停" if playing else "播放")
            self.update()

    def isPlaying(self) -> bool:
        return bool(self.property("playing"))

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        name = self.objectName()
        if not self.isEnabled():
            color = QColor("#7E9991" if name == "PlayButton" else "#AAB8B2")
        elif name == "PlayButton":
            color = QColor("#F4D5A6")
        else:
            color = QColor("#1B4E46")
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        w, h = self.width(), self.height()
        cx, cy = w / 2, h / 2
        if self.isPlaying():
            bar_w, bar_h, gap = max(4.0, w * 0.085), h * 0.37, max(4.0, w * 0.085)
            left = cx - gap / 2 - bar_w
            right = cx + gap / 2
            for x in (left, right):
                painter.drawRoundedRect(QRectF(x, cy - bar_h / 2, bar_w, bar_h), bar_w / 2.4, bar_w / 2.4)
        else:
            size = min(w, h) * 0.34
            triangle = QPolygonF([
                QPointF(cx - size * 0.50, cy - size * 0.86),
                QPointF(cx + size * 0.80, cy),
                QPointF(cx - size * 0.50, cy + size * 0.86),
            ])
            painter.drawPolygon(triangle)
        painter.end()


def _draw_nav_icon(painter: QPainter, kind: str, x: float, y: float, color: QColor) -> None:
    pen = QPen(color, 2.2)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    if kind == "studio":
        painter.drawRoundedRect(QRectF(x + 7, y + 1.5, 10, 15.5), 5, 5)
        painter.drawArc(QRectF(x + 3.5, y + 8, 17, 14), 200 * 16, 140 * 16)
        painter.drawLine(QPointF(x + 12, y + 22), QPointF(x + 12, y + 25))
        painter.drawLine(QPointF(x + 7.5, y + 25), QPointF(x + 16.5, y + 25))
    elif kind == "batch":
        painter.drawRoundedRect(QRectF(x + 4, y + 4, 13, 13), 2.5, 2.5)
        painter.drawRoundedRect(QRectF(x + 8, y + 8, 12, 12), 2.5, 2.5)
        painter.drawLine(QPointF(x + 11.5, y + 13.5), QPointF(x + 16.5, y + 13.5))
        painter.drawLine(QPointF(x + 11.5, y + 17), QPointF(x + 15, y + 17))
    elif kind == "dialogue":
        painter.drawRoundedRect(QRectF(x + 2.5, y + 4, 14.5, 11.5), 4, 4)
        painter.drawLine(QPointF(x + 7, y + 15.5), QPointF(x + 5.5, y + 19.5))
        painter.drawLine(QPointF(x + 5.5, y + 19.5), QPointF(x + 11, y + 15.5))
        painter.drawRoundedRect(QRectF(x + 10, y + 9, 11.5, 9.5), 3.5, 3.5)
    elif kind == "library":
        for i, height in enumerate((8, 15, 21, 13, 7)):
            bx = x + 2.6 + i * 4.3
            painter.drawLine(QPointF(bx, y + 12.5 - height / 2), QPointF(bx, y + 12.5 + height / 2))
    elif kind == "history":
        painter.drawEllipse(QRectF(x + 2.5, y + 2.5, 19, 19))
        painter.drawPolyline(QPolygonF([
            QPointF(x + 12, y + 6.5), QPointF(x + 12, y + 12.5), QPointF(x + 16.5, y + 15),
        ]))
    elif kind == "settings":
        for yy, knob_x in ((6.5, 9), (12.5, 15.5), (18.5, 8)):
            painter.drawLine(QPointF(x + 3, y + yy), QPointF(x + 21, y + yy))
            painter.setBrush(color)
            painter.drawEllipse(QRectF(x + knob_x - 2.4, y + yy - 2.4, 4.8, 4.8))
            painter.setBrush(Qt.BrushStyle.NoBrush)


class NavButton(QPushButton):
    def __init__(self, text: str, icon_kind: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.icon_kind = icon_kind
        self.setObjectName("NavButton")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(48)
        self.setSizePolicy(self.sizePolicy().horizontalPolicy().Expanding, self.sizePolicy().verticalPolicy())
        self.setAccessibleName(text)
        self.setToolTip(text)
        self.setProperty("collapsed", False)
        self._collapse_progress = 0.0

    def set_collapsed(self, collapsed: bool) -> None:
        self.setProperty("collapsed", bool(collapsed))
        self._collapse_progress = 1.0 if collapsed else 0.0
        self.setToolTip(self.text())
        self.update()

    def set_collapse_progress(self, progress: float) -> None:
        self._collapse_progress = max(0.0, min(1.0, float(progress)))
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(160, 48)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        checked = self.isChecked()
        hovered = self.underMouse()
        if checked:
            painter.setBrush(QColor("#2A5B53"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(rect, 12, 12)
            accent = QColor("#E3A04A")
            painter.setBrush(accent)
            painter.drawRoundedRect(QRectF(0, rect.center().y() - 12, 3, 24), 1.5, 1.5)
            fg = QColor("#F5F3EA")
        elif hovered:
            painter.setBrush(QColor("#1D4A44"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(rect, 12, 12)
            fg = QColor("#F0F2E9")
        else:
            fg = QColor("#C9D8D2")
        icon_color = QColor("#F0D8B6") if checked else fg
        progress = self._collapse_progress
        icon_x = 17.0 * (1.0 - progress) + ((self.width() - 24) / 2.0) * progress
        _draw_nav_icon(painter, self.icon_kind, icon_x, (self.height() - 24) / 2, icon_color)
        if progress >= 0.999:
            painter.end()
            return
        painter.setOpacity(max(0.0, 1.0 - progress * 1.25))
        font = self.font()
        font.setPixelSize(15)
        font.setBold(checked)
        painter.setFont(font)
        painter.setPen(fg)
        text_left = icon_x + 35.0
        text_rect = QRectF(text_left, 0, max(0.0, self.width() - text_left - 7.0), self.height())
        fm = QFontMetrics(font)
        if text_rect.width() >= fm.horizontalAdvance(self.text()) + 2:
            painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), self.text())
        painter.end()

    def enterEvent(self, event) -> None:
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.update()
        super().leaveEvent(event)


class SidebarToggleButton(QPushButton):
    """A 44 px high touch target for collapsing or expanding the navigation."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SidebarToggle")
        self.setMinimumHeight(44)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setProperty("collapsed", False)
        self.setAccessibleName("收起导航")
        self.setToolTip("收起导航")
        self._collapse_progress = 0.0

    def set_collapsed(self, collapsed: bool) -> None:
        self.setProperty("collapsed", bool(collapsed))
        self._collapse_progress = 1.0 if collapsed else 0.0
        self.setAccessibleName("展开导航" if collapsed else "收起导航")
        self.setToolTip("展开导航" if collapsed else "收起导航")
        self.update()

    def set_collapse_progress(self, progress: float) -> None:
        progress = max(0.0, min(1.0, float(progress)))
        self._collapse_progress = progress
        self.setAccessibleName("展开导航" if progress >= 0.5 else "收起导航")
        self.setToolTip("展开导航" if progress >= 0.5 else "收起导航")
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(120, 44)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        progress = self._collapse_progress
        collapsed = progress >= 0.5
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if self.underMouse() or self.isDown():
            painter.setBrush(QColor("#214F48"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(rect, 10, 10)
        icon_x = 12.0 * (1.0 - progress) + ((self.width() - 24) / 2.0) * progress
        cy = self.height() / 2
        color = QColor("#D1E0DA")
        pen = QPen(color, 2.0)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        # Small sidebar glyph with a chevron showing the direction of travel.
        painter.drawRoundedRect(QRectF(icon_x + 1, cy - 8, 20, 16), 4, 4)
        painter.drawLine(QPointF(icon_x + 8, cy - 8), QPointF(icon_x + 8, cy + 8))
        if collapsed:
            painter.drawPolyline(QPolygonF([
                QPointF(icon_x + 12, cy - 3.5), QPointF(icon_x + 15.5, cy), QPointF(icon_x + 12, cy + 3.5),
            ]))
        else:
            painter.drawPolyline(QPolygonF([
                QPointF(icon_x + 15.5, cy - 3.5), QPointF(icon_x + 12, cy), QPointF(icon_x + 15.5, cy + 3.5),
            ]))
            painter.setOpacity(max(0.0, 1.0 - progress * 1.35))
            painter.setFont(self.font())
            painter.setPen(QColor("#C9D9D3"))
            text_left = icon_x + 34.0
            label = "收起导航"
            text_rect = QRectF(text_left, 0, max(0.0, self.width() - text_left - 7.0), self.height())
            if text_rect.width() >= painter.fontMetrics().horizontalAdvance(label) + 2:
                painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), label)
        painter.end()
