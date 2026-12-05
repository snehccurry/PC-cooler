"""How modes look: theme-aware mode colours and the rounded icon tile used everywhere.

Mode colours are stored as their dark-theme variant (``Mode.color``); the light theme uses a
deeper shade of the same hue so text and strokes keep their contrast on white.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QPainter

from pc_cooler.core.modes import Mode
from pc_cooler.ui import icons, theme
from pc_cooler.ui.widgets._common import fill_rounded

__all__ = ["adapt_color", "OFF_COLOR", "mode_color", "key_color", "paint_mode_tile", "boost_text", "cooling_text"]

#: Colour of the "Paused" pseudo mode in charts.
OFF_COLOR = "#6B7684"


def _adapt(hex_color: str, palette: theme.Palette | None = None) -> QColor:
    pal = palette or theme.palette()
    c = QColor(hex_color)
    if pal.is_dark:
        return c
    h, s, lightness, a = c.getHslF()
    return QColor.fromHslF(max(0.0, h), min(1.0, s * 0.72 + 0.04), max(0.0, min(1.0, lightness * 0.64)), a)


def adapt_color(hex_color: str | QColor, palette: theme.Palette | None = None) -> QColor:
    """A mode-palette colour adjusted for the current (or given) theme."""
    return _adapt(QColor(hex_color).name(), palette)


def mode_color(mode: Mode | None, palette: theme.Palette | None = None) -> QColor:
    """The mode's colour for the current (or given) theme."""
    if mode is None:
        return _adapt(OFF_COLOR, palette)
    return _adapt(mode.color, palette)


def key_color(key: str, colors: dict[str, str], palette: theme.Palette | None = None) -> QColor:
    """Colour for a mode *key* from a key → hex map (history of deleted modes included)."""
    return _adapt(colors.get(key, OFF_COLOR), palette)


def paint_mode_tile(painter: QPainter, rect: QRectF, mode: Mode | None, dpr: float, *, radius: float | None = None,
                    strong: bool = False) -> None:
    """A rounded square in the mode's colour (soft, or solid with *strong*) with its icon."""
    pal = theme.palette()
    color = mode_color(mode, pal)
    r = radius if radius is not None else rect.width() * 0.28
    if strong:
        fill_rounded(painter, rect, r, color)
        glyph_color = QColor(pal.accent_text) if pal.is_dark else QColor("#FFFFFF")
    else:
        soft = QColor(color)
        soft.setAlphaF(0.18 if pal.is_dark else 0.13)
        fill_rounded(painter, rect, r, soft)
        glyph_color = color
    size = int(round(rect.width() * 0.56))
    pm = icons.pixmap(mode.icon if mode is not None else "pause", size, glyph_color, dpr)
    x = rect.x() + (rect.width() - size) / 2.0
    y = rect.y() + (rect.height() - size) / 2.0
    painter.drawPixmap(int(round(x)), int(round(y)), pm)


def boost_text(boost: str) -> str:
    """"Boost off", "Efficient boost", "Boost on", "Aggressive boost"."""
    return {
        "off": "Boost off",
        "efficient": "Efficient boost",
        "on": "Boost on",
        "aggressive": "Aggressive boost",
    }.get(boost, boost)


def cooling_text(cooling: str) -> str:
    """"Quiet cooling" (passive) or "Fans first" (active)."""
    return "Quiet cooling" if cooling == "passive" else "Fans first"
