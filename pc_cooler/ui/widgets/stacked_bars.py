"""Stacked bar chart: time spent in each mode per hour or per day.

Each bar is a bucket; its segments are the modes in a fixed order (largest overall first, so the
colours line up from bar to bar). Hovering a bar shows a callout with the breakdown.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from pc_cooler.core.analytics import fmt_minutes, nice_ticks
from pc_cooler.ui import fonts, theme
from pc_cooler.ui.widgets._common import fill_rounded
from pc_cooler.ui.widgets.charts import fmt_axis, paint_callout

__all__ = ["StackKey", "StackedBars"]

_LEFT = 40.0
_RIGHT = 8.0
_TOP = 10.0
_BOTTOM = 24.0


@dataclass(frozen=True)
class StackKey:
    """A segment kind: key, label and colour."""

    key: str
    label: str
    color: QColor | str


class StackedBars(QWidget):
    """See module docstring."""

    def __init__(self, parent: QWidget | None = None, *, height: int = 220) -> None:
        super().__init__(parent)
        self._labels: list[str] = []
        self._keys: list[StackKey] = []
        self._values: list[dict[str, float]] = []
        self._titles: list[str] = []
        self._hover: int | None = None
        self._label_every = 1
        self._empty_text = "No history yet."
        self._fmt: Callable[[float], str] = fmt_minutes
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(height)
        theme.current().changed.connect(self.update)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(600, self.height())

    def set_data(
        self,
        labels: Sequence[str],
        keys: Sequence[StackKey],
        values: Sequence[dict[str, float]],
        *,
        titles: Sequence[str] | None = None,
        label_every: int = 1,
    ) -> None:
        """Replace the bars. *titles* are the callout titles (default: the labels)."""
        self._labels = list(labels)
        self._keys = list(keys)
        self._values = [dict(v) for v in values]
        self._titles = list(titles) if titles is not None else list(labels)
        self._label_every = max(1, int(label_every))
        self._hover = None
        self.setAccessibleDescription(self.summary())
        self.update()

    def set_empty_text(self, text: str) -> None:
        """Text shown without data."""
        self._empty_text = text
        self.update()

    def total(self, index: int) -> float:
        """Seconds in bar *index*."""
        return sum(self._values[index].values())

    def summary(self) -> str:
        """Plain-text summary (totals per key)."""
        totals = {k.key: 0.0 for k in self._keys}
        for v in self._values:
            for key, secs in v.items():
                totals[key] = totals.get(key, 0.0) + secs
        parts = [f"{k.label} {self._fmt(totals.get(k.key, 0.0))}" for k in self._keys if totals.get(k.key, 0.0) > 0]
        return "; ".join(parts) if parts else self._empty_text

    def plot_rect(self) -> QRectF:
        """Area inside the axes."""
        return QRectF(_LEFT, _TOP, max(10.0, self.width() - _LEFT - _RIGHT), max(10.0, self.height() - _TOP - _BOTTOM))

    def bar_rect(self, index: int) -> QRectF:
        """Full-height slot of bar *index*."""
        rect = self.plot_rect()
        n = max(1, len(self._values))
        slot = rect.width() / n
        width = max(2.0, min(28.0, slot * 0.62))
        return QRectF(rect.left() + slot * index + (slot - width) / 2.0, rect.top(), width, rect.height())

    def index_at(self, x: float) -> int | None:
        """Bar under widget x."""
        rect = self.plot_rect()
        if not self._values or x < rect.left() or x > rect.right():
            return None
        n = len(self._values)
        return max(0, min(n - 1, int((x - rect.left()) / (rect.width() / n))))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        idx = self.index_at(event.position().x())
        if idx != self._hover:
            self._hover = idx
            self.update()

    def leaveEvent(self, event: object) -> None:  # noqa: N802
        if self._hover is not None:
            self._hover = None
            self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        pal = theme.palette()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = self.plot_rect()
        peak = max((self.total(i) for i in range(len(self._values))), default=0.0)
        ticks = nice_ticks(peak, 4) if peak > 0 else [0, 900, 1800, 2700]
        top = float(ticks[-1]) or 1.0
        tick_font = fonts.font(11, 400, tabular=True)
        p.setFont(tick_font)
        fm = QFontMetricsF(tick_font)
        for i, t in enumerate(ticks):
            y = rect.bottom() - rect.height() * (t / top)
            p.setPen(QPen(QColor(pal.border), 1.0, Qt.PenStyle.SolidLine if i == 0 else Qt.PenStyle.DashLine))
            p.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            p.setPen(QColor(pal.text_subtle))
            p.drawText(QRectF(0, y - 8, _LEFT - 8, 16), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), fmt_axis(t))

        if peak <= 0:
            p.setPen(QColor(pal.text_subtle))
            p.setFont(fonts.font(13))
            p.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), self._empty_text)

        last_right = -1e9
        for i, values in enumerate(self._values):
            slot = self.bar_rect(i)
            hovered = i == self._hover
            if hovered:
                fill_rounded(p, slot.adjusted(-4, -2, 4, 0), 6, pal.hover)
            y = rect.bottom()
            segments = [(k, values.get(k.key, 0.0)) for k in self._keys if values.get(k.key, 0.0) > 0]
            for n, (k, secs) in enumerate(segments):
                h = rect.height() * secs / top
                seg = QRectF(slot.left(), y - h, slot.width(), h)
                color = QColor(k.color)
                if self._hover is not None and not hovered:
                    color.setAlphaF(0.55)
                if n == len(segments) - 1:
                    fill_rounded(p, seg, min(4.0, slot.width() / 2, h / 2), color)
                    if h > 3:
                        p.fillRect(QRectF(seg.left(), seg.bottom() - min(h / 2, 4), seg.width(), min(h / 2, 4)), color)
                else:
                    p.fillRect(seg, color)
                y -= h
            if i % self._label_every == 0 and i < len(self._labels):
                text = self._labels[i]
                w = fm.horizontalAdvance(text)
                cx = slot.center().x()
                left = max(0.0, min(self.width() - w, cx - w / 2))
                if left > last_right + 6:
                    p.setFont(tick_font)
                    p.setPen(QColor(pal.text_subtle))
                    p.drawText(QPointF(left, self.height() - 6), text)
                    last_right = left + w

        if self._hover is not None and self.total(self._hover) > 0:
            i = self._hover
            parts = [f"{k.label} {self._fmt(self._values[i].get(k.key, 0.0))}" for k in self._keys if self._values[i].get(k.key, 0.0) >= 30]
            anchor = QPointF(self.bar_rect(i).center().x(), rect.bottom() - rect.height() * self.total(i) / top)
            paint_callout(p, anchor, self._titles[i] if i < len(self._titles) else "", " · ".join(parts), QRectF(self.rect()))
        p.end()
