"""RangeSlider: one track, two handles (minimum and maximum), live value bubbles.

* The minimum can never pass the maximum (they may meet). Each handle has its own floor
  (:meth:`RangeSlider.set_limits`), e.g. "the maximum can't go below 20 %".
* Mouse: drag a handle, click the track to move the nearest handle there, or drag the coloured
  part between the handles to move both. When the handles touch, the drag direction decides which
  one moves.
* Keyboard: Tab moves from the minimum to the maximum handle (and on out of the widget);
  arrows step by ``step``, Page Up/Down by ``page_step``, Home/End jump to the limits.
* ``valuesChanged(lo, hi)`` fires live while dragging; ``valuesCommitted(lo, hi)`` once when the
  user lets go (or shortly after the last key press), which is when callers should save.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFocusEvent,
    QFontMetricsF,
    QKeyEvent,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QWheelEvent,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from pc_cooler.ui import fonts, theme
from pc_cooler.ui.widgets._common import HoverFader, KeyboardFocusMixin, fill_rounded

__all__ = ["RangeSlider"]

_HEIGHT = 70
_TRACK_Y = 40.0
_TRACK_H = 6.0
_HANDLE = 20.0
_PAD = 26.0
_HIT = 15.0
_BUBBLE_H = 22.0
_COMMIT_MS = 450


class RangeSlider(KeyboardFocusMixin, QWidget):
    """See module docstring."""

    valuesChanged = Signal(int, int)
    valuesCommitted = Signal(int, int)

    def __init__(
        self,
        minimum: int = 0,
        maximum: int = 100,
        lower: int = 0,
        upper: int = 100,
        parent: QWidget | None = None,
        *,
        step: int = 1,
        page_step: int = 10,
        suffix: str = "%",
        ticks: tuple[int, ...] = (0, 25, 50, 75, 100),
    ) -> None:
        super().__init__(parent)
        self._min = int(minimum)
        self._max = max(int(maximum), self._min + 1)
        self._lower_min = self._min
        self._upper_min = self._min
        self._step = max(1, int(step))
        self._page = max(self._step, int(page_step))
        self._suffix = suffix
        self._ticks = tuple(t for t in ticks if self._min <= t <= self._max)
        self._lo = self._min
        self._hi = self._max
        self._color: QColor | None = None
        self._labels = ("", "")
        self._active = "lo"
        self._drag: str | None = None  # "lo", "hi", "both", "pick" (handles touching)
        self._drag_origin = (0.0, 0, 0)
        self._press_values = (0, 0)
        self._hover_handle: str | None = None
        self._hover = HoverFader(self, 120)
        self._press = HoverFader(self, 120)
        self._commit_timer = QTimer(self)
        self._commit_timer.setSingleShot(True)
        self._commit_timer.setInterval(_COMMIT_MS)
        self._commit_timer.timeout.connect(self._commit)
        self._ring_radius = _HANDLE / 2.0 + 2
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(_HEIGHT)
        self.setMinimumWidth(220)
        theme.current().changed.connect(self.update)
        self.set_values(lower, upper)

    # ------------------------------------------------------------------ API
    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(360, _HEIGHT)

    def values(self) -> tuple[int, int]:
        """``(minimum, maximum)``."""
        return self._lo, self._hi

    def lower(self) -> int:
        """The minimum handle's value."""
        return self._lo

    def upper(self) -> int:
        """The maximum handle's value."""
        return self._hi

    def set_limits(self, lower_min: int | None = None, upper_min: int | None = None) -> None:
        """Floors for the two handles (the maximum handle can't go below *upper_min*)."""
        self._lower_min = max(self._min, int(lower_min if lower_min is not None else self._min))
        self._upper_min = max(self._lower_min, int(upper_min if upper_min is not None else self._min))
        self.set_values(self._lo, self._hi)

    def limits(self) -> tuple[int, int]:
        """``(lower_min, upper_min)``."""
        return self._lower_min, self._upper_min

    def set_values(self, lower: int, upper: int, *, emit: bool = False) -> None:
        """Move both handles (clamped). No signals unless *emit*."""
        lo, hi = self._clamp(int(lower), int(upper))
        if (lo, hi) == (self._lo, self._hi):
            return
        self._lo, self._hi = lo, hi
        self._sync_accessibility()
        self.update()
        self.update_focus_ring()
        if emit:
            self.valuesChanged.emit(lo, hi)

    def set_color(self, color: QColor | str | None) -> None:
        """Colour of the selected range and handle rings (None = the theme accent)."""
        self._color = QColor(color) if color is not None else None
        self.update()

    def set_labels(self, lower: str, upper: str) -> None:
        """Words shown before the values in the bubbles, e.g. ``("Min", "Max")``."""
        self._labels = (lower, upper)
        self.update()

    def active_handle(self) -> str:
        """``"lo"`` or ``"hi"``: the handle the keyboard moves."""
        return self._active

    def set_active_handle(self, which: str) -> None:
        """Pick the handle the keyboard moves."""
        if which in ("lo", "hi") and which != self._active:
            self._active = which
            self.update()
            self.update_focus_ring()

    # ------------------------------------------------------------------ geometry
    def _span(self) -> tuple[float, float]:
        return _PAD, max(_PAD + 1.0, self.width() - _PAD)

    def x_for(self, value: float) -> float:
        """Widget x of *value*."""
        x0, x1 = self._span()
        return x0 + (x1 - x0) * (float(value) - self._min) / (self._max - self._min)

    def value_at(self, x: float) -> int:
        """Value under widget x (snapped to the step)."""
        x0, x1 = self._span()
        t = max(0.0, min(1.0, (x - x0) / (x1 - x0)))
        raw = self._min + t * (self._max - self._min)
        return int(round(raw / self._step) * self._step)

    def handle_center(self, which: str) -> QPointF:
        """Centre of the ``"lo"`` or ``"hi"`` handle."""
        return QPointF(self.x_for(self._lo if which == "lo" else self._hi), _TRACK_Y)

    def focus_ring_rect(self) -> QRect | None:
        c = self.handle_center(self._active)
        r = _HANDLE / 2.0
        return QRectF(c.x() - r, c.y() - r, _HANDLE, _HANDLE).toAlignedRect()

    def _clamp(self, lo: int, hi: int) -> tuple[int, int]:
        hi = max(self._upper_min, min(self._max, hi))
        lo = max(self._lower_min, min(hi, lo))
        return lo, hi

    # ------------------------------------------------------------------ changes
    def _move(self, which: str, value: int) -> None:
        if which == "lo":
            lo, hi = self._clamp(value, self._hi)
        else:
            hi = max(self._upper_min, min(self._max, value))
            lo = self._lo
            if hi < lo:  # pushing the maximum below the minimum carries the minimum along
                lo = max(self._lower_min, hi)
            lo, hi = self._clamp(lo, hi)
        self.set_values(lo, hi, emit=True)

    def _commit(self) -> None:
        self._commit_timer.stop()
        self.valuesCommitted.emit(self._lo, self._hi)

    def _sync_accessibility(self) -> None:
        self.setAccessibleDescription(f"Minimum {self._lo}{self._suffix}, maximum {self._hi}{self._suffix}")

    # ------------------------------------------------------------------ mouse
    def _handle_under(self, pos: QPointF) -> list[str]:
        hits = []
        for which in ("lo", "hi"):
            c = self.handle_center(which)
            if abs(pos.x() - c.x()) <= _HIT and abs(pos.y() - c.y()) <= _HIT + 6:
                hits.append(which)
        return hits

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton or not self.isEnabled():
            super().mousePressEvent(event)
            return
        pos = event.position()
        self._press_values = (self._lo, self._hi)
        self._drag_origin = (pos.x(), self._lo, self._hi)
        hits = self._handle_under(pos)
        if len(hits) == 2:
            self._drag = "pick" if self._lo == self._hi else min(hits, key=lambda w: abs(self.handle_center(w).x() - pos.x()))
        elif hits:
            self._drag = hits[0]
        elif self.x_for(self._lo) < pos.x() < self.x_for(self._hi) and abs(pos.y() - _TRACK_Y) <= 12:
            self._drag = "both"
        else:
            v = self.value_at(pos.x())
            which = "lo" if abs(v - self._lo) < abs(v - self._hi) or (v < self._lo) else "hi"
            if self._lo == self._hi:
                which = "lo" if v < self._lo else "hi"
            self._drag = which
            self._move(which, v)
        if self._drag in ("lo", "hi"):
            self._active = self._drag
        self._press.set_target(1.0)
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        self.update()
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position()
        if self._drag is None:
            hits = self._handle_under(pos)
            hover = hits[0] if hits else None
            if hover != self._hover_handle:
                self._hover_handle = hover
                self._hover.set_target(1.0 if hover else 0.0)
                self.update()
            return
        v = self.value_at(pos.x())
        if self._drag == "pick":
            if pos.x() == self._drag_origin[0]:
                return
            self._drag = "hi" if pos.x() > self._drag_origin[0] else "lo"
            if self._lo == self._max:
                self._drag = "lo"
            elif self._hi == self._upper_min:
                self._drag = "hi"
            self._active = self._drag
        if self._drag == "both":
            x0, lo0, hi0 = self._drag_origin
            delta = self.value_at(pos.x()) - self.value_at(x0)
            width = hi0 - lo0
            lo = max(self._lower_min, min(self._max - width, lo0 + delta))
            hi = lo + width
            if hi < self._upper_min:
                hi = self._upper_min
                lo = hi - width
            self.set_values(lo, hi, emit=True)
        else:
            self._move(self._drag, v)
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag is None:
            super().mouseReleaseEvent(event)
            return
        self._drag = None
        self._press.set_target(0.0)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        if (self._lo, self._hi) != self._press_values:
            self._commit()
        self.update()
        event.accept()

    def leaveEvent(self, event: object) -> None:  # noqa: N802
        self._hover_handle = None
        self._hover.set_target(0.0)
        super().leaveEvent(event)  # type: ignore[arg-type]

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        if not self.hasFocus():
            event.ignore()  # let the page scroll
            return
        steps = 1 if event.angleDelta().y() > 0 else -1 if event.angleDelta().y() < 0 else 0
        if steps:
            self._key_move(steps * self._step)
        event.accept()

    # ------------------------------------------------------------------ keyboard
    def focusInEvent(self, event: QFocusEvent) -> None:  # noqa: N802
        if event.reason() == Qt.FocusReason.TabFocusReason:
            self._active = "lo"
        elif event.reason() == Qt.FocusReason.BacktabFocusReason:
            self._active = "hi"
        super().focusInEvent(event)

    def focusOutEvent(self, event: QFocusEvent) -> None:  # noqa: N802
        if self._commit_timer.isActive():
            self._commit()
        super().focusOutEvent(event)

    def focusNextPrevChild(self, next: bool) -> bool:  # noqa: N802, A002
        if self.hasFocus():
            if next and self._active == "lo":
                self.set_active_handle("hi")
                return True
            if not next and self._active == "hi":
                self.set_active_handle("lo")
                return True
        return super().focusNextPrevChild(next)

    def _key_move(self, delta: int) -> None:
        current = self._lo if self._active == "lo" else self._hi
        self._move(self._active, current + delta)
        self._commit_timer.start()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        key = event.key()
        if key in (Qt.Key.Key_Right, Qt.Key.Key_Up):
            self._key_move(self._step)
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Down):
            self._key_move(-self._step)
        elif key == Qt.Key.Key_PageUp:
            self._key_move(self._page)
        elif key == Qt.Key.Key_PageDown:
            self._key_move(-self._page)
        elif key == Qt.Key.Key_Home:
            self._key_move(-(self._max - self._min))
        elif key == Qt.Key.Key_End:
            self._key_move(self._max - self._min)
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    # ------------------------------------------------------------------ paint
    def _accent(self, pal: theme.Palette) -> QColor:
        return QColor(self._color) if self._color is not None else QColor(pal.accent)

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        pal = theme.palette()
        enabled = self.isEnabled()
        accent = self._accent(pal) if enabled else theme.mix(pal.track, pal.text_subtle, 0.5)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        x0, x1 = self._span()
        xl, xh = self.x_for(self._lo), self.x_for(self._hi)

        # ticks + labels under the track
        f_tick = fonts.font(11, 500, tabular=True)
        p.setFont(f_tick)
        fm = QFontMetricsF(f_tick)
        for t in self._ticks:
            x = self.x_for(t)
            inside = self._lo <= t <= self._hi
            p.setPen(QPen(theme.with_alpha(accent if inside else QColor(pal.text_subtle), 0.55), 1.0))
            p.drawLine(QPointF(x, _TRACK_Y + 9), QPointF(x, _TRACK_Y + 13))
            text = f"{t}{self._suffix}" if t in (self._min, self._max) else str(t)
            w = fm.horizontalAdvance(text)
            tx = max(0.0, min(self.width() - w, x - w / 2.0))
            p.setPen(QColor(pal.text_subtle))
            p.drawText(QRectF(tx, _TRACK_Y + 14, w + 1, 16), int(Qt.AlignmentFlag.AlignCenter), text)

        # track and selected range
        track = QRectF(x0 - _TRACK_H / 2, _TRACK_Y - _TRACK_H / 2, (x1 - x0) + _TRACK_H, _TRACK_H)
        fill_rounded(p, track, _TRACK_H / 2, pal.track)
        sel = QRectF(xl - _TRACK_H / 2, _TRACK_Y - _TRACK_H / 2, (xh - xl) + _TRACK_H, _TRACK_H)
        soft = theme.mix(accent, QColor(pal.surface), 0.25)
        p.setPen(Qt.PenStyle.NoPen)
        grad = QLinearGradient(sel.topLeft(), sel.topRight())
        grad.setColorAt(0.0, soft)
        grad.setColorAt(1.0, accent)
        p.setBrush(grad)
        p.drawRoundedRect(sel, _TRACK_H / 2, _TRACK_H / 2)

        # bubbles (merged when they would overlap)
        f_val = fonts.font(12, 600, tabular=True)
        p.setFont(f_val)
        fmv = QFontMetricsF(f_val)
        lo_v, hi_v = f"{self._lo}{self._suffix}", f"{self._hi}{self._suffix}"
        lo_t = f"{self._labels[0]} {lo_v}".strip()
        hi_t = f"{self._labels[1]} {hi_v}".strip()
        w_lo, w_hi = fmv.horizontalAdvance(lo_t) + 16, fmv.horizontalAdvance(hi_t) + 16
        if xh - xl < (w_lo + w_hi) / 2 + 6:
            text = lo_v if self._lo == self._hi else f"{self._lo}–{self._hi}{self._suffix}"
            self._bubble(p, pal, (xl + xh) / 2, text, fmv, accent, strong=self._is_hot("lo") or self._is_hot("hi"))
        else:
            self._bubble(p, pal, xl, lo_t, fmv, accent, strong=self._is_hot("lo"))
            self._bubble(p, pal, xh, hi_t, fmv, accent, strong=self._is_hot("hi"))

        # handles (the active one on top)
        order = ("hi", "lo") if self._active == "lo" else ("lo", "hi")
        for which in order:
            self._paint_handle(p, pal, which, accent, enabled)
        p.end()

    def _is_hot(self, which: str) -> bool:
        return (self._drag in (which, "both", "pick") or self._hover_handle == which
                or (self.hasFocus() and self._kbd_focus and self._active == which))

    def _bubble(self, p: QPainter, pal: theme.Palette, cx: float, text: str, fm: QFontMetricsF, accent: QColor,
                *, strong: bool) -> None:
        w = fm.horizontalAdvance(text) + 16
        x = max(0.0, min(self.width() - w, cx - w / 2.0))
        r = QRectF(x, 2, w, _BUBBLE_H)
        if strong:
            fill_rounded(p, r, _BUBBLE_H / 2, accent)
            p.setPen(QColor("#0B1118") if theme.palette().is_dark else QColor("#FFFFFF"))
        else:
            fill_rounded(p, r, _BUBBLE_H / 2, pal.surface_alt, pal.border)
            p.setPen(QColor(pal.text))
        p.drawText(r, int(Qt.AlignmentFlag.AlignCenter), text)
        # pointer
        tip_x = max(r.left() + 8, min(r.right() - 8, cx))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(accent if strong else QColor(pal.border))
        p.drawEllipse(QPointF(tip_x, r.bottom() + 4), 1.6, 1.6)

    def _paint_handle(self, p: QPainter, pal: theme.Palette, which: str, accent: QColor, enabled: bool) -> None:
        c = self.handle_center(which)
        hot = self._is_hot(which)
        hover = self._hover.value if self._hover_handle == which else 0.0
        press = self._press.value if self._drag in (which, "both", "pick") else 0.0
        r = _HANDLE / 2.0 + 1.0 * hover
        if press > 0 or hot:
            halo = theme.with_alpha(accent, 0.18 + 0.1 * press)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(halo)
            p.drawEllipse(c, r + 6 * max(press, 0.6 if hot else 0.0), r + 6 * max(press, 0.6 if hot else 0.0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 70 if pal.is_dark else 38))
        p.drawEllipse(c + QPointF(0, 1.2), r, r)
        knob = QColor("#FFFFFF") if enabled else QColor(pal.surface_alt)
        p.setBrush(knob)
        p.setPen(QPen(accent, 2.5))
        p.drawEllipse(c, r - 1.25, r - 1.25)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(accent)
        p.drawEllipse(c, 3.2, 3.2)
