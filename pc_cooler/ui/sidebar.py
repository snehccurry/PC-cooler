"""Sidebar: wordmark, page navigation and a live footer with the current mode.

216 px wide; below a 1000 px window width the main window collapses it to a 64 px icon rail.
The footer shows the mode in charge with its tile and the applied CPU limit ("Glide · CPU 72%"),
or "Paused" while control is off. Clicking it opens the Dashboard.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QEasingCurve, QRectF, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QEnterEvent, QFontMetrics, QKeyEvent, QPainter, QPaintEvent
from PySide6.QtWidgets import QAbstractButton, QSizePolicy, QVBoxLayout, QWidget

from pc_cooler.ui import animations, fonts, icons, theme
from pc_cooler.ui.mode_style import paint_mode_tile
from pc_cooler.ui.pages import PAGES
from pc_cooler.ui.widgets._common import HoverFader, KeyboardFocusMixin, fill_rounded

if TYPE_CHECKING:
    from pc_cooler.context import AppContext
    from pc_cooler.services.engine import EngineState

__all__ = ["Sidebar", "NavItem", "SidebarStatus", "EXPANDED_WIDTH", "COLLAPSED_WIDTH", "COLLAPSE_BELOW"]

EXPANDED_WIDTH = 216
COLLAPSED_WIDTH = 64
COLLAPSE_BELOW = 1000
SIDE_PAD = 12
ITEM_HEIGHT = 36
ICON_SIZE = 18
ICON_GAP = 12
WORDMARK_HEIGHT = 56
LOGO_SIZE = 24
STATUS_HEIGHT = 52
_RADIUS = 8.0
_LABEL_MIN_WIDTH = 120


class _Wordmark(QWidget):
    """Snowflake logo + "PC Cooler"; logo only when collapsed."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(WORDMARK_HEIGHT)
        self.setAccessibleName("PC Cooler")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(LOGO_SIZE, WORDMARK_HEIGHT)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(EXPANDED_WIDTH - 2 * SIDE_PAD, WORDMARK_HEIGHT)

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        pal = theme.palette()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        compact = self.width() < _LABEL_MIN_WIDTH
        nav_center = ICON_GAP + ICON_SIZE / 2.0
        x = (self.width() - LOGO_SIZE) / 2.0 if compact else nav_center - LOGO_SIZE / 2.0
        y = (self.height() - LOGO_SIZE) / 2.0
        pm = icons.pixmap("logo", LOGO_SIZE, pal.accent, self.devicePixelRatioF())
        p.drawPixmap(int(round(x)), int(round(y)), pm)
        if not compact:
            p.setFont(fonts.font(15, 600))
            p.setPen(QColor(pal.text))
            tx = x + LOGO_SIZE + 10
            p.drawText(QRectF(tx, 0, self.width() - tx, self.height()), int(Qt.AlignmentFlag.AlignVCenter), "PC Cooler")
        p.end()


class NavItem(KeyboardFocusMixin, QAbstractButton):
    """One navigation entry (36 px, radius 8; active = accent_soft + accent icon)."""

    def __init__(self, key: str, label: str, icon_name: str, shortcut: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.key = key
        self._label = label
        self._icon = icon_name
        self._hover = HoverFader(self, 120)
        self._ring_radius = _RADIUS
        self.on_arrow: Callable[[NavItem, int], None] | None = None
        self.setCheckable(True)
        self.setFixedHeight(ITEM_HEIGHT)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setText(label)
        self.setAccessibleName(label)
        self.setToolTip(f"{label} · {shortcut}")

    def label(self) -> str:
        """Visible label."""
        return self._label

    def set_active(self, active: bool) -> None:
        """Mark as the current page."""
        self.setChecked(bool(active))
        self.update()

    def nextCheckState(self) -> None:  # noqa: N802
        pass

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(EXPANDED_WIDTH - 2 * SIDE_PAD, ITEM_HEIGHT)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(ITEM_HEIGHT, ITEM_HEIGHT)

    def enterEvent(self, event: QEnterEvent) -> None:  # noqa: N802
        self._hover.set_target(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event: Any) -> None:  # noqa: N802
        self._hover.set_target(0.0)
        super().leaveEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        key = event.key()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.modifiers():
            self.click()
            event.accept()
            return
        if key in (Qt.Key.Key_Up, Qt.Key.Key_Down) and self.on_arrow is not None:
            self.on_arrow(self, 1 if key == Qt.Key.Key_Down else -1)
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        pal = theme.palette()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        t = self._hover.value
        rect = QRectF(self.rect())
        active = self.isChecked()
        if active:
            fill_rounded(p, rect, _RADIUS, pal.accent_soft)
        elif self.isDown():
            fill_rounded(p, rect, _RADIUS, pal.hover)
        elif t > 0:
            fill_rounded(p, rect, _RADIUS, theme.with_alpha(pal.hover, t))
        compact = self.width() < _LABEL_MIN_WIDTH
        x = (self.width() - ICON_SIZE) / 2.0 if compact else float(ICON_GAP)
        y = (self.height() - ICON_SIZE) / 2.0
        icon_color = QColor(pal.accent) if active else theme.mix(pal.text_muted, pal.text, t)
        p.drawPixmap(int(round(x)), int(round(y)), icons.pixmap(self._icon, ICON_SIZE, icon_color, self.devicePixelRatioF()))
        if not compact:
            tx = x + ICON_SIZE + ICON_GAP
            avail = int(self.width() - tx - ICON_GAP)
            f = fonts.font(13, 600 if active else 500)
            p.setFont(f)
            p.setPen(QColor(pal.text) if active else theme.mix(pal.text_muted, pal.text, t))
            text = QFontMetrics(f).elidedText(self._label, Qt.TextElideMode.ElideRight, max(0, avail))
            p.drawText(QRectF(tx, 0, avail, self.height()), int(Qt.AlignmentFlag.AlignVCenter), text)
        p.end()


class SidebarStatus(KeyboardFocusMixin, QAbstractButton):
    """Footer: the mode in charge and the applied CPU limit; click → Dashboard."""

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ctx = ctx
        self._hover = HoverFader(self, 120)
        self._ring_radius = _RADIUS
        self._primary = ""
        self._secondary = ""
        self._key: tuple[Any, ...] | None = None
        self.setFixedHeight(STATUS_HEIGHT)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        ctx.engine.ticked.connect(self.refresh)
        ctx.engine.mode_changed.connect(lambda *_a: self.refresh(ctx.engine.state()))
        ctx.engine.paused_changed.connect(lambda *_a: self.refresh(ctx.engine.state()))
        theme.current().changed.connect(self.update)
        self.refresh(ctx.engine.state())

    def refresh(self, state: EngineState) -> None:
        """Update from an engine snapshot (repaints only on visible change)."""
        if state.paused:
            primary, secondary = "Paused", "Your own plan is active"
        else:
            primary = state.mode.name
            cap = state.applied.max_cpu if state.applied is not None else None
            secondary = f"CPU limit {cap}%" if cap is not None else state.mode.tagline
            if state.override is not None:
                trigger = getattr(state.override, "trigger", "")
                what = {"game": "Game", "fullscreen": "Full screen"}.get(trigger, "Rule")
                secondary = f"{what} · limit {cap}%" if cap is not None else what
        key = (primary, secondary, state.mode.key, state.paused)
        if key == self._key:
            return
        self._key = key
        self._primary, self._secondary = primary, secondary
        self._paused = state.paused
        self._mode = state.mode
        self.setToolTip(f"{primary} · {secondary}")
        self.setAccessibleName(f"{primary}, {secondary}")
        self.update()

    def status_text(self) -> str:
        """"Glide · CPU limit 72%"."""
        return f"{self._primary} · {self._secondary}"

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(EXPANDED_WIDTH - 2 * SIDE_PAD, STATUS_HEIGHT)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(ITEM_HEIGHT, STATUS_HEIGHT)

    def enterEvent(self, event: QEnterEvent) -> None:  # noqa: N802
        self._hover.set_target(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event: Any) -> None:  # noqa: N802
        self._hover.set_target(0.0)
        super().leaveEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        pal = theme.palette()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        t = self._hover.value
        if t > 0:
            fill_rounded(p, QRectF(self.rect()), _RADIUS, theme.with_alpha(pal.hover, t))
        compact = self.width() < _LABEL_MIN_WIDTH
        tile = 28.0
        x = (self.width() - tile) / 2.0 if compact else 8.0
        y = (self.height() - tile) / 2.0
        paint_mode_tile(p, QRectF(x, y, tile, tile), None if self._paused else self._mode, self.devicePixelRatioF())
        if not compact:
            tx = x + tile + 10
            avail = int(self.width() - tx - 8)
            f1 = fonts.font(13, 600)
            f2 = fonts.font(12, 400, tabular=True)
            p.setFont(f1)
            p.setPen(QColor(pal.text))
            p.drawText(QRectF(tx, y - 3, avail, 18), int(Qt.AlignmentFlag.AlignVCenter),
                       QFontMetrics(f1).elidedText(self._primary, Qt.TextElideMode.ElideRight, avail))
            p.setFont(f2)
            p.setPen(QColor(pal.text_muted))
            p.drawText(QRectF(tx, y + 14, avail, 18), int(Qt.AlignmentFlag.AlignVCenter),
                       QFontMetrics(f2).elidedText(self._secondary, Qt.TextElideMode.ElideRight, avail))
        p.end()


class Sidebar(QWidget):
    """Wordmark, nav items (Ctrl+1…), status footer. Emits ``navigate(key)``."""

    navigate = Signal(str)

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ctx = ctx
        self._collapsed = False
        self.setFixedWidth(EXPANDED_WIDTH)
        self.setAccessibleName("Navigation")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(SIDE_PAD, 4, SIDE_PAD, SIDE_PAD)
        lay.setSpacing(2)
        lay.addWidget(_Wordmark(self))
        lay.addSpacing(8)
        self.items: dict[str, NavItem] = {}
        for key, label, icon, shortcut in PAGES:
            item = NavItem(key, label, icon, shortcut, self)
            item.clicked.connect(lambda _c=False, k=key: self._on_item(k))
            item.on_arrow = self._move_focus
            lay.addWidget(item)
            self.items[key] = item
        lay.addStretch(1)
        self.status = SidebarStatus(ctx, self)
        self.status.clicked.connect(lambda: self.navigate.emit("dashboard"))
        lay.addWidget(self.status)
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(180)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(lambda v: self.setFixedWidth(int(v)))
        theme.current().changed.connect(self.update)

    def _on_item(self, key: str) -> None:
        self.set_current(key)
        self.navigate.emit(key)

    def _move_focus(self, item: NavItem, step: int) -> None:
        keys = list(self.items)
        i = (keys.index(item.key) + step) % len(keys)
        self.items[keys[i]].setFocus(Qt.FocusReason.TabFocusReason)

    def set_current(self, key: str) -> None:
        """Highlight *key*."""
        for k, item in self.items.items():
            item.set_active(k == key)

    def current(self) -> str:
        """The highlighted page key."""
        return next((k for k, i in self.items.items() if i.isChecked()), "dashboard")

    def set_collapsed(self, collapsed: bool, animate: bool = True) -> None:
        """Collapse to (or expand from) the icon rail."""
        if collapsed == self._collapsed:
            return
        self._collapsed = collapsed
        target = COLLAPSED_WIDTH if collapsed else EXPANDED_WIDTH
        if animate and animations.motion_enabled() and self.isVisible():
            self._anim.stop()
            self._anim.setStartValue(self.width())
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            self.setFixedWidth(target)

    def is_collapsed(self) -> bool:
        """True when showing the icon rail."""
        return self._collapsed

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        pal = theme.palette()
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(pal.sidebar))
        p.fillRect(QRectF(self.width() - 1, 0, 1, self.height()), QColor(pal.border))
        p.end()
