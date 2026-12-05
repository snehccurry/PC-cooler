"""Arc gauge for live values (CPU load, CPU limit, clock, temperature).

A 240° arc with a track, a value arc (optionally a second, thinner *target* marker), a large
tabular value with its unit in the middle and a caption underneath. ``set_unavailable(text)``
shows a dashed track and "—" instead of a number, so a missing sensor is obvious and never
looks like a zero.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, QSize, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from pc_cooler.ui import animations, fonts, theme

__all__ = ["Gauge", "SWEEP_DEG"]

SWEEP_DEG = 240.0
_START_DEG = 90.0 + SWEEP_DEG / 2.0  # Qt angles: 0 = 3 o'clock, counter-clockwise


class Gauge(QWidget):
    """See module docstring. Values are clamped to ``[minimum, maximum]`` for drawing only."""

    def __init__(
        self,
        title: str,
        unit: str = "%",
        minimum: float = 0.0,
        maximum: float = 100.0,
        parent: QWidget | None = None,
        *,
        diameter: int = 132,
        decimals: int = 0,
    ) -> None:
        super().__init__(parent)
        self._title = title
        self._unit = unit
        self._min = float(minimum)
        self._max = float(maximum)
        self._d = int(diameter)
        self._decimals = decimals
        self._value: float | None = None
        self._shown = 0.0
        self._target: float | None = None
        self._caption = ""
        self._color: QColor | None = None
        self._unavailable: str | None = None
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(450)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(self._d + 22)
        self.setMinimumWidth(self._d + 16)
        self.setAccessibleName(title)
        theme.current().changed.connect(self.update)

    # ------------------------------------------------------------------ API
    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self._d + 40, self._d + 44)

    def set_range(self, minimum: float, maximum: float) -> None:
        """Change the scale."""
        self._min, self._max = float(minimum), float(max(maximum, minimum + 1e-6))
        self.update()

    def set_color(self, color: QColor | str | None) -> None:
        """Arc colour (None = accent)."""
        self._color = QColor(color) if color is not None else None
        self.update()

    def set_caption(self, text: str) -> None:
        """Line under the gauge."""
        if text != self._caption:
            self._caption = text
            self._sync_accessible()
            self.update()

    def set_target(self, value: float | None) -> None:
        """Optional target marker (e.g. where the CPU limit is ramping to)."""
        self._target = value
        self.update()

    def set_value(self, value: float | None, animate: bool = True) -> None:
        """Show *value* (None = no reading yet: "—")."""
        self._unavailable = None
        self._value = value
        if value is None:
            self._anim.stop()
            self._shown = self._min
        elif animate and animations.motion_enabled() and self.isVisible():
            self._anim.stop()
            self._anim.setStartValue(float(self._shown))
            self._anim.setEndValue(float(value))
            self._anim.start()
        else:
            self._anim.stop()
            self._shown = float(value)
        self._sync_accessible()
        self.update()

    def set_unavailable(self, caption: str) -> None:
        """No sensor: dashed track, "—" and *caption*."""
        self._unavailable = caption
        self._value = None
        self._target = None
        self._anim.stop()
        self._shown = self._min
        self._caption = caption
        self._sync_accessible()
        self.update()

    def value(self) -> float | None:
        """The current value (None when unavailable)."""
        return self._value

    def is_unavailable(self) -> bool:
        """True after :meth:`set_unavailable`."""
        return self._unavailable is not None

    def value_text(self) -> str:
        """The centre text ("72", "3.4", "—")."""
        if self._value is None:
            return "—"
        return f"{self._value:.{self._decimals}f}"

    # ------------------------------------------------------------------ internals
    def _sync_accessible(self) -> None:
        if self._value is None:
            text = f"{self._title}: not available" if self._unavailable else f"{self._title}: no reading yet"
        else:
            text = f"{self._title}: {self.value_text()} {self._unit}".strip()
        if self._caption:
            text += f" · {self._caption}"
        self.setAccessibleDescription(text)

    def _on_anim(self, v: object) -> None:
        self._shown = float(v)  # type: ignore[arg-type]
        self.update()

    def _fraction(self, v: float) -> float:
        return max(0.0, min(1.0, (v - self._min) / (self._max - self._min)))

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        pal = theme.palette()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        d = float(self._d)
        thick = max(8.0, d * 0.075)
        x = (self.width() - d) / 2.0
        arc = QRectF(x + thick / 2, thick / 2 + 2, d - thick, d - thick)
        color = self._color or QColor(pal.accent)

        track_pen = QPen(QColor(pal.track), thick, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        if self._unavailable is not None:
            track_pen.setStyle(Qt.PenStyle.DotLine)
            track_pen.setCapStyle(Qt.PenCapStyle.FlatCap)
            track_pen.setWidthF(thick * 0.5)
        p.setPen(track_pen)
        p.drawArc(arc, int(_START_DEG * 16), int(-SWEEP_DEG * 16))

        if self._value is not None:
            frac = self._fraction(self._shown)
            if frac > 0.002:
                p.setPen(QPen(color, thick, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawArc(arc, int(_START_DEG * 16), int(-SWEEP_DEG * frac * 16))
            if self._target is not None and abs(self._target - self._shown) > (self._max - self._min) * 0.01:
                tf = self._fraction(self._target)
                ang = math.radians(_START_DEG - SWEEP_DEG * tf)
                cx, cy = arc.center().x(), arc.center().y()
                r_out = arc.width() / 2 + thick * 0.85
                r_in = arc.width() / 2 - thick * 0.85
                p.setPen(QPen(QColor(pal.text_muted), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(
                    QPointF(cx + r_in * math.cos(ang), cy - r_in * math.sin(ang)),
                    QPointF(cx + r_out * math.cos(ang), cy - r_out * math.sin(ang)),
                )

        # centre value + unit
        value_font = fonts.font(max(18, int(d * 0.24)), 600, tabular=True)
        unit_font = fonts.font(max(11, int(d * 0.1)), 500)
        text = self.value_text()
        fm_v = QFontMetricsF(value_font)
        fm_u = QFontMetricsF(unit_font)
        unit = self._unit if self._value is not None else ""
        wv = fm_v.horizontalAdvance(text)
        wu = fm_u.horizontalAdvance(unit) + (3 if unit else 0)
        cx = arc.center().x()
        baseline = arc.center().y() + fm_v.capHeight() / 2.0
        left = cx - (wv + wu) / 2.0
        p.setFont(value_font)
        p.setPen(QColor(pal.text if self._value is not None else pal.text_subtle))
        p.drawText(QPointF(left, baseline), text)
        if unit:
            p.setFont(unit_font)
            p.setPen(QColor(pal.text_muted))
            p.drawText(QPointF(left + wv + 3, baseline), unit)

        # title inside the arc's open bottom, caption under the gauge
        title_font = fonts.font(11, 600)
        p.setFont(title_font)
        p.setPen(QColor(pal.text_muted))
        fm_t = QFontMetricsF(title_font)
        title = self._title.upper()
        # Below the arc's (round-capped) ends, so long titles never touch it at small sizes.
        end_drop = (arc.width() / 2.0) * math.sin(math.radians(SWEEP_DEG / 2.0 - 90.0)) + thick / 2.0
        ty = arc.center().y() + max(d * 0.36, end_drop + fm_t.capHeight() + 5.0)
        p.drawText(QPointF(cx - fm_t.horizontalAdvance(title) / 2.0, ty), title)

        if self._caption:
            cap_font = fonts.font(12, 400)
            p.setFont(cap_font)
            fm_c = QFontMetricsF(cap_font)
            cap = fm_c.elidedText(self._caption, Qt.TextElideMode.ElideRight, self.width() - 8)
            p.setPen(QColor(pal.text_subtle if self._unavailable else pal.text_muted))
            p.drawText(QPointF(cx - fm_c.horizontalAdvance(cap) / 2.0, ty + 20), cap)
        p.end()
