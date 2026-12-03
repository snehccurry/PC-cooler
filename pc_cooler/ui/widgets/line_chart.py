"""Time-series line chart: CPU load vs. CPU limit, temperature, clock.

Several :class:`Series` share one x axis (seconds or any float) and a y range (fixed, e.g.
0–100 %, or automatic). ``None`` values leave gaps, so missing readings are never drawn as zero.
A series can be filled (soft area under the line) or stepped (for the CPU limit, which changes in
steps). Hovering paints a vertical guide and a callout with every series' value. Optional
*bands* shade x ranges (e.g. which mode was active) along the bottom.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QLinearGradient, QMouseEvent, QPainter, QPainterPath, QPaintEvent, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from pc_cooler.ui import fonts, theme
from pc_cooler.ui.widgets.charts import paint_callout

__all__ = ["Series", "Band", "LineChart"]

_LEFT = 40.0
_RIGHT = 12.0
_TOP = 12.0
_BOTTOM = 26.0
_BAND_H = 6.0


@dataclass
class Series:
    """One line. ``values`` align with the chart's ``xs``."""

    name: str
    values: Sequence[float | None]
    color: QColor | str
    fill: bool = False
    step: bool = False
    width: float = 2.0
    dashed: bool = False
    fmt: Callable[[float], str] = field(default=lambda v: f"{v:.0f}")


@dataclass(frozen=True)
class Band:
    """A coloured stretch along the bottom from ``x0`` to ``x1``."""

    x0: float
    x1: float
    color: QColor | str
    label: str = ""


class LineChart(QWidget):
    """See module docstring."""

    def __init__(self, parent: QWidget | None = None, *, height: int = 220) -> None:
        super().__init__(parent)
        self._xs: list[float] = []
        self._series: list[Series] = []
        self._bands: list[Band] = []
        self._y_range: tuple[float, float] | None = (0.0, 100.0)
        self._y_fmt: Callable[[float], str] = lambda v: f"{v:.0f}"
        self._x_fmt: Callable[[float], str] = lambda v: f"{v:.0f}"
        self._x_ticks: list[float] | None = None
        self._hover: int | None = None
        self._empty_text = "No data yet."
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(height)
        theme.current().changed.connect(self.update)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(600, self.height())

    # ------------------------------------------------------------------ API
    def set_data(
        self,
        xs: Sequence[float],
        series: Sequence[Series],
        *,
        bands: Sequence[Band] = (),
        y_range: tuple[float, float] | None = (0.0, 100.0),
        y_fmt: Callable[[float], str] | None = None,
        x_fmt: Callable[[float], str] | None = None,
        x_ticks: Sequence[float] | None = None,
    ) -> None:
        """Replace everything. ``y_range=None`` fits the data (with some headroom)."""
        self._xs = [float(x) for x in xs]
        self._series = list(series)
        self._bands = list(bands)
        self._y_range = y_range
        if y_fmt is not None:
            self._y_fmt = y_fmt
        if x_fmt is not None:
            self._x_fmt = x_fmt
        self._x_ticks = list(x_ticks) if x_ticks is not None else None
        self._hover = None
        self.setAccessibleDescription(self.summary())
        self.update()

    def set_empty_text(self, text: str) -> None:
        """Text shown without data."""
        self._empty_text = text
        self.update()

    def series(self) -> list[Series]:
        """Current series."""
        return list(self._series)

    def has_data(self) -> bool:
        """True when any series has a value."""
        return any(v is not None for s in self._series for v in s.values)

    def summary(self) -> str:
        """Plain-text summary for screen readers (latest value per series)."""
        parts = []
        for s in self._series:
            last = next((v for v in reversed(list(s.values)) if v is not None), None)
            if last is not None:
                parts.append(f"{s.name} {s.fmt(last)}")
        return "; ".join(parts) if parts else self._empty_text

    # ------------------------------------------------------------------ geometry
    def plot_rect(self) -> QRectF:
        """Area inside the axes."""
        bottom = _BOTTOM + (_BAND_H + 4 if self._bands else 0)
        return QRectF(_LEFT, _TOP, max(10.0, self.width() - _LEFT - _RIGHT), max(10.0, self.height() - _TOP - bottom))

    def _y_bounds(self) -> tuple[float, float]:
        if self._y_range is not None:
            return self._y_range
        vals = [v for s in self._series for v in s.values if v is not None]
        if not vals:
            return 0.0, 1.0
        lo, hi = min(vals), max(vals)
        pad = max(1.0, (hi - lo) * 0.15)
        return max(0.0, lo - pad), hi + pad

    def _x_bounds(self) -> tuple[float, float]:
        if not self._xs:
            return 0.0, 1.0
        lo, hi = self._xs[0], self._xs[-1]
        return (lo, hi if hi > lo else lo + 1.0)

    def _map(self, x: float, y: float, rect: QRectF, xb: tuple[float, float], yb: tuple[float, float]) -> QPointF:
        fx = (x - xb[0]) / (xb[1] - xb[0])
        fy = (y - yb[0]) / (yb[1] - yb[0]) if yb[1] > yb[0] else 0.0
        return QPointF(rect.left() + fx * rect.width(), rect.bottom() - max(0.0, min(1.0, fy)) * rect.height())

    def index_at(self, x_px: float) -> int | None:
        """Nearest data index for a widget x coordinate."""
        if not self._xs:
            return None
        rect = self.plot_rect()
        xb = self._x_bounds()
        fx = (x_px - rect.left()) / rect.width()
        target = xb[0] + fx * (xb[1] - xb[0])
        best = min(range(len(self._xs)), key=lambda i: abs(self._xs[i] - target))
        return best

    # ------------------------------------------------------------------ events
    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        rect = self.plot_rect()
        pos = event.position()
        idx = self.index_at(pos.x()) if rect.adjusted(-4, -4, 4, 4).contains(pos) else None
        if idx != self._hover:
            self._hover = idx
            self.update()

    def leaveEvent(self, event: object) -> None:  # noqa: N802
        if self._hover is not None:
            self._hover = None
            self.update()

    # ------------------------------------------------------------------ painting
    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        pal = theme.palette()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = self.plot_rect()
        yb = self._y_bounds()
        xb = self._x_bounds()
        tick_font = fonts.font(11, 400, tabular=True)
        fm = QFontMetricsF(tick_font)
        p.setFont(tick_font)

        # grid + y labels
        for i in range(5):
            v = yb[0] + (yb[1] - yb[0]) * i / 4.0
            y = rect.bottom() - rect.height() * i / 4.0
            p.setPen(QPen(QColor(pal.border), 1.0, Qt.PenStyle.SolidLine if i == 0 else Qt.PenStyle.DashLine))
            p.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            label = self._y_fmt(v)
            p.setPen(QColor(pal.text_subtle))
            p.drawText(QRectF(0, y - 8, _LEFT - 8, 16), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), label)

        # x labels
        if self._xs:
            ticks = self._x_ticks if self._x_ticks is not None else [xb[0] + (xb[1] - xb[0]) * i / 4.0 for i in range(5)]
            p.setPen(QColor(pal.text_subtle))
            last_right = -1e9
            for t in ticks:
                if t < xb[0] - 1e-9 or t > xb[1] + 1e-9:
                    continue
                pt = self._map(t, yb[0], rect, xb, yb)
                text = self._x_fmt(t)
                w = fm.horizontalAdvance(text)
                left = max(0.0, min(self.width() - w, pt.x() - w / 2))
                if left < last_right + 8:
                    continue
                last_right = left + w
                p.drawText(QPointF(left, self.height() - 6), text)

        if not self.has_data():
            p.setPen(QColor(pal.text_subtle))
            p.setFont(fonts.font(13))
            p.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), self._empty_text)
            p.end()
            return

        # bands
        if self._bands:
            by = rect.bottom() + 6
            for b in self._bands:
                x0 = self._map(max(b.x0, xb[0]), yb[0], rect, xb, yb).x()
                x1 = self._map(min(b.x1, xb[1]), yb[0], rect, xb, yb).x()
                if x1 - x0 < 0.5:
                    continue
                p.fillRect(QRectF(x0, by, x1 - x0, _BAND_H), QColor(b.color))

        p.save()
        p.setClipRect(rect.adjusted(-2, -4, 2, 2))
        for s in self._series:
            self._paint_series(p, s, rect, xb, yb)
        p.restore()

        if self._hover is not None:
            self._paint_hover(p, rect, xb, yb)
        p.end()

    def _segments(self, s: Series) -> list[list[tuple[float, float]]]:
        segs: list[list[tuple[float, float]]] = []
        cur: list[tuple[float, float]] = []
        for x, v in zip(self._xs, s.values):
            if v is None:
                if cur:
                    segs.append(cur)
                    cur = []
                continue
            cur.append((x, float(v)))
        if cur:
            segs.append(cur)
        return segs

    def _paint_series(self, p: QPainter, s: Series, rect: QRectF, xb: tuple[float, float], yb: tuple[float, float]) -> None:
        color = QColor(s.color)
        for seg in self._segments(s):
            path = QPainterPath()
            pts = [self._map(x, y, rect, xb, yb) for x, y in seg]
            path.moveTo(pts[0])
            for i in range(1, len(pts)):
                if s.step:
                    path.lineTo(QPointF(pts[i].x(), pts[i - 1].y()))
                path.lineTo(pts[i])
            if len(pts) == 1:
                path.lineTo(pts[0] + QPointF(1.0, 0.0))
            if s.fill:
                area = QPainterPath(path)
                area.lineTo(QPointF(pts[-1].x(), rect.bottom()))
                area.lineTo(QPointF(pts[0].x(), rect.bottom()))
                area.closeSubpath()
                grad = QLinearGradient(0, rect.top(), 0, rect.bottom())
                top = QColor(color)
                top.setAlphaF(0.28)
                bottom = QColor(color)
                bottom.setAlphaF(0.02)
                grad.setColorAt(0.0, top)
                grad.setColorAt(1.0, bottom)
                p.fillPath(area, grad)
            pen = QPen(color, s.width, Qt.PenStyle.DashLine if s.dashed else Qt.PenStyle.SolidLine,
                       Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)

    def _paint_hover(self, p: QPainter, rect: QRectF, xb: tuple[float, float], yb: tuple[float, float]) -> None:
        pal = theme.palette()
        i = self._hover
        assert i is not None
        x = self._xs[i]
        top = self._map(x, yb[1], rect, xb, yb)
        p.setPen(QPen(QColor(pal.border_strong), 1.0))
        p.drawLine(QPointF(top.x(), rect.top()), QPointF(top.x(), rect.bottom()))
        parts = []
        for s in self._series:
            v = s.values[i] if i < len(s.values) else None
            if v is None:
                continue
            pt = self._map(x, float(v), rect, xb, yb)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(s.color))
            p.drawEllipse(pt, 3.5, 3.5)
            parts.append(f"{s.name} {s.fmt(float(v))}")
        paint_callout(p, QPointF(top.x(), rect.top() + 4), self._x_fmt(x), " · ".join(parts), QRectF(self.rect()), below=True)
