"""The mode-switch toast: a small on-screen card that names the new mode.

Shown at the bottom (or top) centre of the screen with the mouse cursor whenever the mode changes
by hotkey, tray, app rule or the window. It never takes keyboard focus, lets clicks pass through,
stays above full-screen windows and fades out after 1.8 s (hotkey presses in quick succession
just update it).
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFontMetricsF, QGuiApplication, QPainter, QPaintEvent
from PySide6.QtWidgets import QWidget

from pc_cooler.core.modes import CpuProfile, Mode
from pc_cooler.ui import animations, fonts, theme
from pc_cooler.ui.mode_style import boost_text, mode_color, paint_mode_tile
from pc_cooler.ui.widgets._common import fill_rounded
from pc_cooler.ui.widgets.popup import paint_shadow

__all__ = ["ModeToast", "toast_detail", "VISIBLE_MS"]

VISIBLE_MS = 1800
_W, _H = 340, 84
_MARGIN = 18  # shadow room
_RADIUS = 16.0


def toast_detail(mode: Mode, profile: CpuProfile | None, reason: str) -> str:
    """The second line: what the mode does (and that an app rule chose it, when one did)."""
    lo, hi = mode.limit_range()
    if reason.startswith("rule"):
        limit = f"CPU limit {hi}%" if mode.behavior == "fixed" else f"CPU {lo}–{hi}%"
        return f"App rule · {limit}"
    if mode.behavior == "fixed":
        return f"CPU limit {hi}% · {boost_text(mode.high.boost)}"
    return f"CPU {lo}–{hi}% · adapts to {'load' if mode.behavior == 'glide' else 'you'}"


class ModeToast(QWidget):
    """See module docstring."""

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFixedSize(_W + 2 * _MARGIN, _H + 2 * _MARGIN)
        self.setAccessibleName("Mode changed")
        self._mode: Mode | None = None
        self._title = ""
        self._detail = ""
        self._index: tuple[int, int] | None = None
        self.position = "bottom"
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fade_out)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(_W + 2 * _MARGIN, _H + 2 * _MARGIN)

    # ------------------------------------------------------------------ API
    def configure(self, mode: Mode | None, title: str, detail: str, index: tuple[int, int] | None = None) -> None:
        """Set the content without showing (used by screenshots and tests)."""
        self._mode = mode
        self._title = title
        self._detail = detail
        self._index = index
        self.setAccessibleDescription(f"{title}. {detail}")
        self.update()

    def show_mode(self, mode: Mode | None, title: str, detail: str, index: tuple[int, int] | None = None) -> None:
        """Show (or update) the toast and restart its timer."""
        self.configure(mode, title, detail, index)
        self.move(self.target_position())
        animations.stop_animations(self)
        self.setWindowOpacity(1.0)
        if not self.isVisible():
            self.show()
        self.raise_()
        self._timer.start(VISIBLE_MS)

    def title(self) -> str:
        """Current title."""
        return self._title

    def detail(self) -> str:
        """Current detail line."""
        return self._detail

    def target_position(self) -> QPoint:
        """Bottom/top centre of the screen under the cursor."""
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry() if screen is not None else QRect(0, 0, 1280, 800)
        x = area.center().x() - self.width() // 2
        y = area.top() + 48 - _MARGIN if self.position == "top" else area.bottom() - self.height() - 64 + _MARGIN
        return QPoint(x, y)

    def _fade_out(self) -> None:
        animations.animate(self, b"windowOpacity", 0.0, 220, start=1.0, on_finished=self.hide)

    # ------------------------------------------------------------------ painting
    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        pal = theme.palette()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        card = QRectF(_MARGIN, _MARGIN, _W, _H)
        paint_shadow(p, card.adjusted(-_MARGIN, -_MARGIN, _MARGIN, _MARGIN), _RADIUS, _MARGIN, blur=18.0, offset_y=6.0,
                     alpha=0.55 if pal.is_dark else 0.18)
        fill_rounded(p, card, _RADIUS, pal.panel, pal.panel_border)
        color = mode_color(self._mode, pal)
        # accent edge
        edge = QColor(color)
        p.save()
        p.setClipRect(QRectF(card.left(), card.top(), 4, card.height()))
        fill_rounded(p, card, _RADIUS, edge)
        p.restore()
        tile = QRectF(card.left() + 18, card.top() + (_H - 48) / 2, 48, 48)
        paint_mode_tile(p, tile, self._mode, self.devicePixelRatioF(), strong=True, radius=12)
        tx = tile.right() + 14
        avail = card.right() - tx - 16
        f1 = fonts.font(17, 600)
        f2 = fonts.font(12, 400)
        p.setFont(f1)
        p.setPen(QColor(pal.text))
        fm1 = QFontMetricsF(f1)
        p.drawText(QRectF(tx, card.top() + 16, avail, 24), int(Qt.AlignmentFlag.AlignVCenter),
                   fm1.elidedText(self._title, Qt.TextElideMode.ElideRight, avail))
        p.setFont(f2)
        p.setPen(QColor(pal.text_muted))
        fm2 = QFontMetricsF(f2)
        p.drawText(QRectF(tx, card.top() + 42, avail, 20), int(Qt.AlignmentFlag.AlignVCenter),
                   fm2.elidedText(self._detail, Qt.TextElideMode.ElideRight, avail))
        if self._index is not None:
            i, n = self._index
            dot, gap = 6.0, 5.0
            width = n * dot + (n - 1) * gap
            x0 = card.right() - 16 - width
            y0 = card.top() + 14
            for k in range(n):
                c = QColor(color) if k == i else QColor(pal.track)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(c)
                p.drawEllipse(QRectF(x0 + k * (dot + gap), y0, dot, dot))
        p.end()
