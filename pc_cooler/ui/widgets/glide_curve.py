"""The Glide diagram: how CPU load (x) maps to the CPU limit (y) for a Glide mode.

Below ``low_load`` the limit stays at the mode's coolest value, above ``high_load`` at its
fastest, and in between it rises linearly. A soft band around the line marks the dead band in
which small load changes are ignored (hysteresis). Optionally a dot marks the current smoothed
load and limit.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPainterPath, QPaintEvent, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from pc_cooler.core.modes import Mode
from pc_cooler.ui import fonts, theme
from pc_cooler.ui.mode_style import mode_color

__all__ = ["GlideCurve"]

_L, _R, _T, _B = 44.0, 14.0, 14.0, 30.0


class GlideCurve(QWidget):
    """See module docstring."""

    def __init__(self, parent: QWidget | None = None, *, height: int = 200) -> None:
        super().__init__(parent)
        self._mode: Mode | None = None
        self._marker: tuple[float, float] | None = None
        self._deadband = 0.08
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(height)
        self.setAccessibleName("How Glide sets the CPU limit")
        theme.current().changed.connect(self.update)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(420, self.height())

    def set_mode(self, mode: Mode | None) -> None:
        """Show *mode*'s curve (only Glide modes draw a curve)."""
        self._mode = mode
        if mode is not None and mode.behavior == "glide":
            lo, hi = mode.limit_range()
            a, b = mode.tune("low_load", 12.0), mode.tune("high_load", 65.0)
            self.setAccessibleDescription(
                f"CPU limit {lo}% below {a:.0f}% load, rising to {hi}% at {b:.0f}% load and above."
            )
        self.update()

    def set_marker(self, load: float | None, limit: float | None) -> None:
        """Mark the current (smoothed) load and applied limit; None hides it."""
        self._marker = None if load is None or limit is None else (float(load), float(limit))
        self.update()

    def limit_for(self, load: float) -> float:
        """The curve's CPU limit at *load* % (without hysteresis)."""
        m = self._mode
        if m is None:
            return 100.0
        lo, hi = m.limit_range()
        a, b = m.tune("low_load", 12.0), m.tune("high_load", 65.0)
        if b <= a:
            b = a + 1.0
        t = max(0.0, min(1.0, (load - a) / (b - a)))
        return lo + (hi - lo) * t

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        pal = theme.palette()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(_L, _T, self.width() - _L - _R, self.height() - _T - _B)
        y_lo = 0.0

        def pt(load: float, limit: float) -> QPointF:
            return QPointF(rect.left() + rect.width() * load / 100.0, rect.bottom() - rect.height() * (limit - y_lo) / (100.0 - y_lo))

        tick = fonts.font(11, 400, tabular=True)
        p.setFont(tick)
        fm = QFontMetricsF(tick)
        for v in (0, 25, 50, 75, 100):
            y = pt(0, v).y()
            p.setPen(QPen(QColor(pal.border), 1.0, Qt.PenStyle.SolidLine if v == 0 else Qt.PenStyle.DashLine))
            p.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            p.setPen(QColor(pal.text_subtle))
            p.drawText(QRectF(0, y - 8, _L - 8, 16), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), f"{v}%")
            x = pt(v, 0).x()
            label = f"{v}%"
            p.drawText(QPointF(x - fm.horizontalAdvance(label) / 2, rect.bottom() + 16), label)
        p.setPen(QColor(pal.text_muted))
        p.setFont(fonts.font(11, 600))
        axis = "CPU LOAD →"
        p.drawText(QPointF(rect.right() - QFontMetricsF(fonts.font(11, 600)).horizontalAdvance(axis), self.height() - 2), axis)

        m = self._mode
        if m is None or m.behavior != "glide":
            p.end()
            return
        color = mode_color(m, pal)
        lo, hi = m.limit_range()
        a, b = m.tune("low_load", 12.0), m.tune("high_load", 65.0)
        span = hi - lo
        band = self._deadband * span
        # dead band
        upper = QPainterPath()
        lower: list[QPointF] = []
        for i in range(101):
            load = float(i)
            lim = self.limit_for(load)
            hp = pt(load, min(100.0, lim + band / 2))
            lower.append(pt(load, max(y_lo, lim - band / 2)))
            if i == 0:
                upper.moveTo(hp)
            else:
                upper.lineTo(hp)
        for q in reversed(lower):
            upper.lineTo(q)
        upper.closeSubpath()
        soft = QColor(color)
        soft.setAlphaF(0.24)
        p.fillPath(upper, soft)
        # curve
        path = QPainterPath()
        path.moveTo(pt(0, lo))
        path.lineTo(pt(a, lo))
        path.lineTo(pt(b, hi))
        path.lineTo(pt(100, hi))
        p.setPen(QPen(color, 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        # labels at the knees
        p.setFont(fonts.font(11, 600))
        p.setPen(QColor(pal.text_muted))
        # Right of each knee and under the line: the curve only rises to the right, so it's clear there.
        p.drawText(pt(a, lo) + QPointF(8, 18), f"cool {lo}%")
        p.drawText(pt(b, hi) + QPointF(8, 18), f"full {hi}%")
        if self._marker is not None:
            load, limit = self._marker
            c = pt(max(0.0, min(100.0, load)), max(y_lo, min(100.0, limit)))
            p.setPen(QPen(QColor(pal.surface), 2.5))
            p.setBrush(color)
            p.drawEllipse(c, 6.0, 6.0)
        p.end()
