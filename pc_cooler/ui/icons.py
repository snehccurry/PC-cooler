"""PC Cooler's own stroke icon set, rendered crisply at any device pixel ratio.

Every glyph is a 24×24 SVG drawn with ``stroke-width 1.8``, round caps/joins, ``fill none`` and
``currentColor`` (substituted at render time). :class:`SvgIconEngine` renders at ``size × dpr`` so
icons stay sharp at 125–175 % scaling. Icon modes: Disabled → ``text_subtle``; Active/Selected →
``accent``; Normal → the requested colour (default ``text_muted``).
"""

from __future__ import annotations

import math
from collections import OrderedDict

from PySide6.QtCore import QByteArray, QRect, QRectF, QSize, Qt, qVersion
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QIconEngine, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from pc_cooler.ui import theme

__all__ = ["ICON_NAMES", "SvgIconEngine", "names", "has", "svg", "icon", "pixmap", "clear_cache"]


def _gear_path(teeth: int = 8, r_out: float = 9.6, r_in: float = 7.4) -> str:
    """Closed path for a cog wheel centred on (12, 12)."""
    step = 2 * math.pi / teeth
    half_top = step * 0.16
    half_base = step * 0.27
    pts: list[str] = []
    for i in range(teeth):
        c = -math.pi / 2 + i * step
        seq = (
            (r_in, c - half_base),
            (r_out, c - half_top),
            (r_out, c + half_top),
            (r_in, c + half_base),
        )
        for j, (r, a) in enumerate(seq):
            x, y = 12 + r * math.cos(a), 12 + r * math.sin(a)
            if i == 0 and j == 0:
                pts.append(f"M{x:.2f} {y:.2f}")
            elif j == 0:
                pts.append(f"A{r_in} {r_in} 0 0 1 {x:.2f} {y:.2f}")
            else:
                pts.append(f"L{x:.2f} {y:.2f}")
    a0 = -math.pi / 2 - half_base
    pts.append(f"A{r_in} {r_in} 0 0 1 {12 + r_in * math.cos(a0):.2f} {12 + r_in * math.sin(a0):.2f}Z")
    return "".join(pts)


def _dot(cx: float, cy: float, r: float = 1.25) -> str:
    return f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="currentColor" stroke="none"/>'


_EYE = "M2.8 12c2.1-4 5.4-6.5 9.2-6.5s7.1 2.5 9.2 6.5c-2.1 4-5.4 6.5-9.2 6.5S4.9 16 2.8 12z"
_BELL = '<path d="M6 16.5V11a6 6 0 0 1 12 0v5.5l1.4 1.8H4.6z"/><path d="M10 20.8a2.1 2.1 0 0 0 4 0"/>'
_SPEAKER = '<path d="M4 9.4h3.2L11.5 5.8v12.4L7.2 14.6H4z"/>'
_SNOWFLAKE = (
    '<path d="M12 2.8v18.4"/><path d="M4.03 7.4l15.94 9.2"/><path d="M4.03 16.6l15.94-9.2"/>'
    '<path d="M9.6 4.4L12 6.6l2.4-2.2"/><path d="M9.6 19.6L12 17.4l2.4 2.2"/>'
    '<path d="M4.4 10.6l3.1-1 -.7-3.2"/><path d="M19.6 13.4l-3.1 1 .7 3.2"/>'
    '<path d="M4.4 13.4l3.1 1-.7 3.2"/><path d="M19.6 10.6l-3.1-1 .7-3.2"/>'
)

#: name → inner SVG markup on the 24×24 grid.
_ICONS: dict[str, str] = {
    "target": '<circle cx="12" cy="12" r="8.6"/><circle cx="12" cy="12" r="4.6"/>' + _dot(12, 12, 1.3),
    "check": '<path d="M5.2 12.6l4.4 4.4 9.2-9.6"/>',
    "check_circle": '<circle cx="12" cy="12" r="8.8"/><path d="M8.3 12.3l2.6 2.6 5-5.2"/>',
    "circle": '<circle cx="12" cy="12" r="8.8"/>',
    "copy": '<rect x="8.4" y="8.4" width="11.2" height="11.2" rx="2"/><path d="M15.6 5.6V5.4a1.8 1.8 0 0 0-1.8-1.8H6.2a1.8 1.8 0 0 0-1.8 1.8v7.6a1.8 1.8 0 0 0 1.8 1.8h.4"/>',
    "repeat": (
        '<path d="M16.8 3.6l3 3-3 3"/><path d="M4.2 11.4v-.9a3.9 3.9 0 0 1 3.9-3.9h11.5"/>'
        '<path d="M7.2 20.4l-3-3 3-3"/><path d="M19.8 12.6v.9a3.9 3.9 0 0 1-3.9 3.9H4.4"/>'
    ),
    "chart": '<path d="M4 20h16"/><path d="M7 16.5v-4"/><path d="M12 16.5V7"/><path d="M17 16.5v-7"/>',
    "settings": f'<path d="{_gear_path()}"/><circle cx="12" cy="12" r="2.9"/>',
    "play": '<path d="M8 5.6v12.8a.8.8 0 0 0 1.2.7l10-6.4a.8.8 0 0 0 0-1.4l-10-6.4A.8.8 0 0 0 8 5.6z"/>',
    "pause": '<rect x="6.4" y="5.2" width="3.6" height="13.6" rx="1.1"/><rect x="14" y="5.2" width="3.6" height="13.6" rx="1.1"/>',
    "stop": '<rect x="6" y="6" width="12" height="12" rx="2.2"/>',
    "plus": '<path d="M12 5v14"/><path d="M5 12h14"/>',
    "minus": '<path d="M5 12h14"/>',
    "x": '<path d="M6.5 6.5l11 11"/><path d="M17.5 6.5l-11 11"/>',
    "more": _dot(5.5, 12, 1.5) + _dot(12, 12, 1.5) + _dot(18.5, 12, 1.5),
    "trash": (
        '<path d="M4.5 7h15"/><path d="M9.5 7V5.2c0-.7.5-1.2 1.2-1.2h2.6c.7 0 1.2.5 1.2 1.2V7"/>'
        '<path d="M6.5 7l.8 11.3a2 2 0 0 0 2 1.9h5.4a2 2 0 0 0 2-1.9L17.5 7"/><path d="M10.2 11v5"/><path d="M13.8 11v5"/>'
    ),
    "edit": (
        '<path d="M4.6 19.4l.9-3.9L15.8 5.2a1.9 1.9 0 0 1 2.7 0l.3.3a1.9 1.9 0 0 1 0 2.7L8.5 18.5z"/>'
        '<path d="M14 7l3 3"/>'
    ),
    "clock": '<circle cx="12" cy="12" r="8.8"/><path d="M12 7.2V12l3.1 1.9"/>',
    "flame": (
        '<path d="M12 21c-3.4 0-6-2.4-6-5.7 0-2.6 1.6-4.3 3-5.8.3 1.5 1 2.6 2.1 3.1-.3-3.2 1.1-6.3 3.7-8.6'
        ' .4 2.9 1.7 4.5 2.6 6 .6 1 .9 2.2.9 3.6C18.3 17.8 15.6 21 12 21z"/>'
    ),
    "bell": _BELL,
    "bell_off": (
        '<path d="M8.6 5.9A6 6 0 0 1 18 11v3.6"/><path d="M6 11v5.5l-1.4 1.8h11.9"/>'
        '<path d="M10 20.8a2.1 2.1 0 0 0 4 0"/><path d="M4 4l16 16"/>'
    ),
    "eye": f'<path d="{_EYE}"/><circle cx="12" cy="12" r="2.8"/>',
    "eye_off": (
        '<path d="M9.9 5.8A9.6 9.6 0 0 1 12 5.5c3.8 0 7.1 2.5 9.2 6.5a14 14 0 0 1-2.3 3.2"/>'
        '<path d="M15.6 17.5a8.6 8.6 0 0 1-3.6 1c-3.8 0-7.1-2.5-9.2-6.5a13.7 13.7 0 0 1 3.4-4.3"/>'
        '<path d="M10 10a2.8 2.8 0 0 0 4 4"/><path d="M4 4l16 16"/>'
    ),
    "expand": (
        '<path d="M14.5 4.5h5v5"/><path d="M19.5 4.5l-5.8 5.8"/>'
        '<path d="M9.5 19.5h-5v-5"/><path d="M4.5 19.5l5.8-5.8"/>'
    ),
    "sun": (
        '<circle cx="12" cy="12" r="3.9"/><path d="M12 2.8v1.9"/><path d="M12 19.3v1.9"/>'
        '<path d="M2.8 12h1.9"/><path d="M19.3 12h1.9"/><path d="M5.5 5.5l1.3 1.3"/>'
        '<path d="M17.2 17.2l1.3 1.3"/><path d="M5.5 18.5l1.3-1.3"/><path d="M17.2 6.8l1.3-1.3"/>'
    ),
    "moon": '<path d="M19.6 14.6A7.9 7.9 0 1 1 9.4 4.4a6.3 6.3 0 0 0 10.2 10.2z"/>',
    "monitor": '<rect x="3" y="4.5" width="18" height="12" rx="2.2"/><path d="M9 20h6"/><path d="M12 16.5V20"/>',
    "coffee": (
        '<path d="M4.6 9.4h11.2v4.4a5 5 0 0 1-5 5h-1.2a5 5 0 0 1-5-5z"/>'
        '<path d="M15.8 11h1.4a2.5 2.5 0 0 1 0 5h-1.6"/><path d="M8.2 3.6v2.6"/><path d="M11.8 3.6v2.6"/>'
    ),
    "calendar": (
        '<rect x="3.6" y="5" width="16.8" height="15.4" rx="2.4"/><path d="M3.6 9.8h16.8"/>'
        '<path d="M8.2 3v3.6"/><path d="M15.8 3v3.6"/>'
    ),
    "download": '<path d="M12 4v11"/><path d="M7.4 10.6L12 15.2l4.6-4.6"/><path d="M5 19.6h14"/>',
    "upload": '<path d="M12 15.2V4.2"/><path d="M7.4 8.6L12 4l4.6 4.6"/><path d="M5 19.6h14"/>',
    "folder": '<path d="M3.6 7.4a2 2 0 0 1 2-2h3.9l2 2.4h6.9a2 2 0 0 1 2 2v7.8a2 2 0 0 1-2 2H5.6a2 2 0 0 1-2-2z"/>',
    "chevron_left": '<path d="M14.6 6l-6 6 6 6"/>',
    "chevron_right": '<path d="M9.4 6l6 6-6 6"/>',
    "chevron_down": '<path d="M6 9.4l6 6 6-6"/>',
    "chevron_up": '<path d="M6 14.6l6-6 6 6"/>',
    "keyboard": (
        '<rect x="2.6" y="5.8" width="18.8" height="12.4" rx="2.4"/>'
        '<path d="M6.6 9.9h.01"/><path d="M10.2 9.9h.01"/><path d="M13.8 9.9h.01"/><path d="M17.4 9.9h.01"/>'
        '<path d="M8.2 14.2h7.6"/>'
    ),
    "note": (
        '<path d="M14.6 19.8H6a1.6 1.6 0 0 1-1.6-1.6V5.8A1.6 1.6 0 0 1 6 4.2h12a1.6 1.6 0 0 1 1.6 1.6v9z"/>'
        '<path d="M14.6 19.8v-3.6a1.2 1.2 0 0 1 1.2-1.2h3.8"/><path d="M8.2 9h7.6"/><path d="M8.2 12.4h4.4"/>'
    ),
    "skip": '<path d="M6.2 6.4v11.2a.7.7 0 0 0 1.1.6l7.8-5.6a.7.7 0 0 0 0-1.2L7.3 5.8a.7.7 0 0 0-1.1.6z"/><path d="M18.2 5.8v12.4"/>',
    "archive": (
        '<rect x="3.4" y="4.4" width="17.2" height="4.6" rx="1.3"/>'
        '<path d="M5.2 9v8.6a2 2 0 0 0 2 2h9.6a2 2 0 0 0 2-2V9"/><path d="M10 13h4"/>'
    ),
    "grip": "".join(_dot(x, y, 1.3) for y in (6, 12, 18) for x in (9, 15)),
    "info": '<circle cx="12" cy="12" r="8.8"/><path d="M12 11v5.2"/>' + _dot(12, 7.9, 1.15),
    "alert": (
        '<path d="M10.3 4.6L3.1 17.4A2 2 0 0 0 4.8 20.4h14.4a2 2 0 0 0 1.7-3L13.7 4.6a2 2 0 0 0-3.4 0z"/>'
        '<path d="M12 9.6v4.2"/>' + _dot(12, 17, 1.15)
    ),
    "logo": _SNOWFLAKE,
    "snowflake": _SNOWFLAKE,
    "bolt": '<path d="M13.2 2.8L5.6 13.2h5.6l-1 8 7.8-10.6h-5.6z"/>',
    "glide": (
        '<path d="M2.8 15.6c2.4 0 3.2-7.2 6.1-7.2s3.4 7.2 6.2 7.2 3.4-4.2 6.1-4.2"/>'
        '<path d="M2.8 19.6h18.4" stroke-opacity="0.45"/>'
    ),
    "auto": (
        '<path d="M4.6 12a7.4 7.4 0 0 1 12.7-5.2"/><path d="M17.6 3.4v3.6H14"/>'
        '<path d="M19.4 12a7.4 7.4 0 0 1-12.7 5.2"/><path d="M6.4 20.6V17H10"/>'
    ),
    "focus": (
        '<path d="M4 8.2V5.6A1.6 1.6 0 0 1 5.6 4h2.6"/><path d="M15.8 4h2.6A1.6 1.6 0 0 1 20 5.6v2.6"/>'
        '<path d="M20 15.8v2.6a1.6 1.6 0 0 1-1.6 1.6h-2.6"/><path d="M8.2 20H5.6A1.6 1.6 0 0 1 4 18.4v-2.6"/>'
        '<circle cx="12" cy="12" r="3.2"/>'
    ),
    "thermometer": (
        '<path d="M14 14.2V5.4a2 2 0 0 0-4 0v8.8a4 4 0 1 0 4 0z"/>'
        + '<circle cx="12" cy="17.4" r="1.6" fill="currentColor" stroke="none"/>'
    ),
    "cpu": (
        '<rect x="6" y="6" width="12" height="12" rx="2"/><rect x="9.4" y="9.4" width="5.2" height="5.2" rx="0.8"/>'
        '<path d="M9.5 3v3M14.5 3v3M9.5 18v3M14.5 18v3M3 9.5h3M3 14.5h3M18 9.5h3M18 14.5h3"/>'
    ),
    "gauge": (
        '<path d="M4.2 17.4a8.6 8.6 0 1 1 15.6 0"/><path d="M12 13.4l4.2-4.4"/>'
        + '<circle cx="12" cy="13.8" r="1.5" fill="currentColor" stroke="none"/>'
    ),
    "fan": (
        '<circle cx="12" cy="12" r="1.6"/>'
        '<path d="M12 10.4c-.6-3.4.4-6.4 2.8-6.6 2.6-.2 3.2 3.6-1.2 6.8"/>'
        '<path d="M13.4 12.8c2.8 2 4.4 4.6 3.2 6.6-1.3 2.2-4.8.6-4.9-4.8"/>'
        '<path d="M10.6 12.8c-3.2 1.2-6.4.6-7-1.8-.6-2.5 3.2-3.6 6.6.2"/>'
    ),
    "battery": '<rect x="2.8" y="7.4" width="16" height="9.2" rx="2"/><path d="M21.2 10.6v2.8"/><path d="M6.2 10.4v3.2"/>',
    "plug": (
        '<path d="M9 3.4v4.4M15 3.4v4.4"/><path d="M6.6 7.8h10.8v3.4a5.4 5.4 0 0 1-10.8 0z"/>'
        '<path d="M12 16.6v4"/>'
    ),
    "app": '<rect x="3.4" y="4.6" width="17.2" height="14.8" rx="2.2"/><path d="M3.4 8.8h17.2"/>' + _dot(6.4, 6.7, 0.9) + _dot(9, 6.7, 0.9),
    "rules": (
        '<path d="M4 6.4h9"/><path d="M4 12h6"/><path d="M4 17.6h9"/>'
        '<circle cx="16.8" cy="6.4" r="2.2"/><circle cx="13.8" cy="12" r="2.2"/><circle cx="16.8" cy="17.6" r="2.2"/>'
    ),
    "shield": '<path d="M12 3.2l7.2 2.8v5.4c0 4.4-3 7.8-7.2 9.4-4.2-1.6-7.2-5-7.2-9.4V6z"/><path d="M8.8 12.2l2.2 2.2 4.2-4.4"/>',
    "leaf": '<path d="M5 19c0-8.4 5.4-13.8 15-14-.2 9.6-5.6 15-14 15"/><path d="M5 19l7.6-7.6"/>',
    "rocket": (
        '<path d="M12.6 15.6l-4.2-4.2c1.8-4.8 5.4-7.8 11.4-8.2-.4 6-3.4 9.6-8.2 11.4z"/>'
        '<path d="M8.4 11.4H5l2.4-3.2h4"/><path d="M12.6 15.6V19l3.2-2.4v-4"/><path d="M6.6 17.4l-2 2"/>'
    ),
    "wave": '<path d="M3 9c3-2.4 6-2.4 9 0s6 2.4 9 0"/><path d="M3 15c3-2.4 6-2.4 9 0s6 2.4 9 0"/>',
    "arrow_right": '<path d="M4.8 12h14.4"/><path d="M13.4 6.2l5.8 5.8-5.8 5.8"/>',
    "sunrise": (
        '<path d="M3 18.6h18"/><path d="M7 18.6a5 5 0 0 1 10 0"/><path d="M12 3.4v6"/>'
        '<path d="M9.4 6L12 3.4 14.6 6"/><path d="M4.6 12.6l1.5 1.2"/><path d="M19.4 12.6l-1.5 1.2"/>'
    ),
    "sunset": (
        '<path d="M3 18.6h18"/><path d="M7 18.6a5 5 0 0 1 10 0"/><path d="M12 3.4v6"/>'
        '<path d="M9.4 6.8L12 9.4l2.6-2.6"/><path d="M4.6 12.6l1.5 1.2"/><path d="M19.4 12.6l-1.5 1.2"/>'
    ),
    "moon_star": (
        '<path d="M18.4 14.9A7.2 7.2 0 1 1 9.1 5.6a5.7 5.7 0 0 0 9.3 9.3z"/>'
        '<path d="M17.6 3.4v3.4"/><path d="M15.9 5.1h3.4"/>'
    ),
    "inbox": (
        '<path d="M3.6 13.4l2.5-7a1.6 1.6 0 0 1 1.5-1.1h8.8a1.6 1.6 0 0 1 1.5 1.1l2.5 7v4.9a1.6 1.6 0 0 1-1.6 1.6H5.2'
        'a1.6 1.6 0 0 1-1.6-1.6z"/><path d="M3.6 13.4h4.6l1.4 2.4h4.8l1.4-2.4h4.6"/>'
    ),
    "undo": '<path d="M8.8 14.2L4.4 9.8l4.4-4.4"/><path d="M4.6 9.8h10a5 5 0 0 1 0 10h-2.8"/>',
    "volume": _SPEAKER + '<path d="M15.4 9.2a4 4 0 0 1 0 5.6"/><path d="M18.2 6.6a7.6 7.6 0 0 1 0 10.8"/>',
    "volume_off": _SPEAKER + '<path d="M15.6 9.6l4.8 4.8"/><path d="M20.4 9.6l-4.8 4.8"/>',
    "power": '<path d="M12 3.6v7.6"/><path d="M7.1 6.6a7.6 7.6 0 1 0 9.8 0"/>',
    "list": (
        '<path d="M9 6.6h11"/><path d="M9 12h11"/><path d="M9 17.4h11"/>'
        + _dot(4.6, 6.6, 1.2)
        + _dot(4.6, 12, 1.2)
        + _dot(4.6, 17.4, 1.2)
    ),
    "flag": '<path d="M5.4 20.6V4.4"/><path d="M5.4 4.8h11.8l-2.2 4 2.2 4H5.4"/>',
    "search": '<circle cx="10.8" cy="10.8" r="6.2"/><path d="M15.4 15.4l4.2 4.2"/>',
    "dot": _dot(12, 12, 3),
    "gamepad": (
        '<path d="M7.4 7.6h9.2a4.4 4.4 0 0 1 4.3 3.5l.9 4.6a2.3 2.3 0 0 1-4 2l-2.1-2.4H8.3l-2.1 2.4a2.3 2.3 0 0 1-4-2l.9-4.6'
        'a4.4 4.4 0 0 1 4.3-3.5z"/><path d="M7.8 10.2v3.4"/><path d="M6.1 11.9h3.4"/>'
    ) + _dot(15.4, 11, 1.05) + _dot(17.4, 13, 1.05),
    "share": (
        '<path d="M12 14.8V3.8"/><path d="M8 7.6l4-3.8 4 3.8"/>'
        '<path d="M8.4 10.4H7a2 2 0 0 0-2 2v6.2a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-6.2a2 2 0 0 0-2-2h-1.4"/>'
    ),
    "clipboard": (
        '<rect x="5.6" y="4.8" width="12.8" height="15.6" rx="2"/><path d="M9.2 4.8a2.8 2.8 0 0 1 5.6 0"/>'
        '<path d="M9 11h6"/><path d="M9 14.6h4"/>'
    ),
}

#: Every available icon name (sorted).
ICON_NAMES: tuple[str, ...] = tuple(sorted(_ICONS))

_TEMPLATE = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24" fill="none" '
    'stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
)

# Rendering: one parsed SVG per icon, one antialiased alpha mask per (icon, device size), tinted
# per colour. Both caches of rendered images are bounded LRUs — hover fades ask for a new
# interpolated colour every frame, so a plain dict would grow for as long as the app runs.
_MASK_LIMIT = 256
_PIXMAP_LIMIT = 512
_pixmap_cache: OrderedDict[tuple[str, str, int, int, float], QPixmap] = OrderedDict()
_mask_cache: OrderedDict[tuple[str, int, int], QImage] = OrderedDict()
_renderer_cache: dict[str, QSvgRenderer] = {}


def names() -> list[str]:
    """All icon names."""
    return list(ICON_NAMES)


def has(name: str) -> bool:
    """True if ``name`` is a known icon."""
    return name in _ICONS


def clear_cache() -> None:
    """Drop all rendered pixmaps (called on theme change)."""
    _pixmap_cache.clear()
    _mask_cache.clear()
    _renderer_cache.clear()


def _color_str(c: QColor | str | None) -> QColor:
    if c is None:
        return QColor(theme.current().palette.text_muted)
    q = QColor(c)
    if not q.isValid():
        return QColor(theme.current().palette.text_muted)
    return q


def svg(name: str, color: QColor | str = "currentColor") -> str:
    """Return the SVG source for ``name`` with ``currentColor`` replaced by ``color``."""
    body = _ICONS[name]  # KeyError for unknown names (by design)
    doc = _TEMPLATE.format(body=body)
    if color != "currentColor":
        doc = doc.replace("currentColor", QColor(color).name(QColor.NameFormat.HexRgb))
    return doc


def _renderer(name: str) -> QSvgRenderer:
    r = _renderer_cache.get(name)
    if r is None:
        r = QSvgRenderer(QByteArray(svg(name, "#000000").encode("utf-8")))
        _renderer_cache[name] = r
    return r


def _mask(name: str, pw: int, ph: int) -> QImage:
    """The glyph's coverage (alpha) at *pw*×*ph* device pixels, centred in a square."""
    key = (name, pw, ph)
    img = _mask_cache.get(key)
    if img is not None:
        _mask_cache.move_to_end(key)
        return img
    img = QImage(pw, ph, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    painter = QPainter(img)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    side = min(pw, ph)
    _renderer(name).render(painter, QRectF((pw - side) / 2.0, (ph - side) / 2.0, side, side))
    painter.end()
    _mask_cache[key] = img
    if len(_mask_cache) > _MASK_LIMIT:
        _mask_cache.popitem(last=False)
    return img


def _logical_scaled() -> bool:
    """True when QIcon hands QIconEngine.scaledPixmap a logical size (Qt 6.8+)."""
    try:
        major, minor = (int(x) for x in qVersion().split(".")[:2])
    except ValueError:
        return True
    return (major, minor) >= (6, 8)


def _default_dpr() -> float:
    app = QGuiApplication.instance()
    if app is None:
        return 1.0
    return float(app.devicePixelRatio())  # type: ignore[attr-defined]


def pixmap(
    name: str,
    size: int | QSize = 18,
    color: QColor | str | None = None,
    dpr: float | None = None,
) -> QPixmap:
    """Render icon ``name`` at logical ``size`` (px) and device pixel ratio ``dpr``.

    The returned pixmap has ``devicePixelRatio == dpr`` so it can be drawn at logical size.
    Raises ``KeyError`` for unknown names.
    """
    if name not in _ICONS:
        raise KeyError(name)
    if isinstance(size, QSize):
        w, h = size.width(), size.height()
    else:
        w = h = int(size)
    ratio = float(dpr) if dpr else _default_dpr()
    c = _color_str(color)
    key = (name, c.name(QColor.NameFormat.HexArgb), w, h, round(ratio, 3))
    cached = _pixmap_cache.get(key)
    if cached is not None:
        _pixmap_cache.move_to_end(key)
        return cached
    pw, ph = max(1, int(round(w * ratio))), max(1, int(round(h * ratio)))
    img = QImage(_mask(name, pw, ph))  # copy-on-write: the cached mask stays untouched
    painter = QPainter(img)
    # Tint: keep the mask's coverage, take the colour (its alpha multiplies the coverage). Every
    # glyph is single-colour (currentColor), so this equals rendering the SVG in that colour.
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(img.rect(), c)
    painter.end()
    pm = QPixmap.fromImage(img)
    pm.setDevicePixelRatio(ratio)
    _pixmap_cache[key] = pm
    if len(_pixmap_cache) > _PIXMAP_LIMIT:
        _pixmap_cache.popitem(last=False)
    return pm


class SvgIconEngine(QIconEngine):
    """QIconEngine that renders a PC Cooler glyph at the exact device-pixel size requested."""

    def __init__(self, name: str, color: QColor | str | None = None, size: int | None = None) -> None:
        super().__init__()
        if name not in _ICONS:
            raise KeyError(name)
        self._name = name
        self._color = QColor(color) if color is not None else None
        self._size = size

    def _color_for(self, mode: QIcon.Mode, state: QIcon.State) -> QColor:
        pal = theme.current().palette
        if mode == QIcon.Mode.Disabled:
            return QColor(pal.text_subtle)
        if mode in (QIcon.Mode.Active, QIcon.Mode.Selected):
            return QColor(pal.accent)
        return QColor(self._color) if self._color is not None else QColor(pal.text_muted)

    def paint(self, painter: QPainter, rect: QRect, mode: QIcon.Mode, state: QIcon.State) -> None:
        device = painter.device()
        ratio = device.devicePixelRatioF() if device is not None else _default_dpr()
        side = min(rect.width(), rect.height())
        pm = pixmap(self._name, side, self._color_for(mode, state), ratio)
        x = rect.x() + (rect.width() - side) // 2
        y = rect.y() + (rect.height() - side) // 2
        painter.drawPixmap(QRect(x, y, side, side), pm)

    def pixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State) -> QPixmap:
        pm = pixmap(self._name, size, self._color_for(mode, state), 1.0)
        return QPixmap(pm)

    def scaledPixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State, scale: float) -> QPixmap:
        # Qt >= 6.8 passes the logical size (older versions passed size * scale).
        phys = QSize(round(size.width() * scale), round(size.height() * scale)) if _logical_scaled() else size
        pm = QPixmap(pixmap(self._name, phys, self._color_for(mode, state), 1.0))
        pm.setDevicePixelRatio(scale)
        return pm

    def actualSize(self, size: QSize, mode: QIcon.Mode, state: QIcon.State) -> QSize:
        side = min(size.width(), size.height())
        return QSize(side, side)

    def availableSizes(self, mode: QIcon.Mode = QIcon.Mode.Normal, state: QIcon.State = QIcon.State.Off) -> list[QSize]:
        s = self._size or 24
        return [QSize(s, s)]

    def clone(self) -> QIconEngine:
        return SvgIconEngine(self._name, self._color, self._size)

    def key(self) -> str:
        return "PcCoolerSvgIconEngine"

    def iconName(self) -> str:
        return self._name

    def isNull(self) -> bool:
        return False


def icon(name: str, color: QColor | str | None = None, size: int | None = None) -> QIcon:
    """Return a QIcon for ``name`` (``KeyError`` if unknown). ``color`` defaults to ``text_muted``
    resolved at paint time, so default-coloured icons follow theme changes automatically."""
    return QIcon(SvgIconEngine(name, color, size))
