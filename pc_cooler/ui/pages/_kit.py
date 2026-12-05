"""Building blocks shared by the pages: mode buttons and cards, the legend, the hotkey field."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QEnterEvent, QFocusEvent, QFontMetricsF, QKeyEvent, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QAbstractButton, QHBoxLayout, QSizePolicy, QWidget

from pc_cooler.core import hotkeys as hk
from pc_cooler.core.modes import Mode
from pc_cooler.ui import fonts, theme
from pc_cooler.ui.mode_style import boost_text, mode_color, paint_mode_tile
from pc_cooler.ui.widgets._common import HoverFader, KeyboardFocusMixin, fill_rounded

__all__ = ["ModeButton", "ModeChooser", "ModeCard", "Legend", "HotkeyField", "pretty_keys"]


def pretty_keys(text: str) -> str:
    """``"Ctrl+Alt+Shift+1"`` → ``"Ctrl Alt Shift 1"`` for compact display (empty → "")."""
    return text.replace("+", " ") if text else ""


# =========================================================================== mode button / chooser


class ModeButton(KeyboardFocusMixin, QAbstractButton):
    """A mode as a compact selectable button: tile, name and an optional hotkey hint."""

    def __init__(self, mode: Mode, hotkey: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.mode = mode
        self._hotkey = hotkey
        self._hover = HoverFader(self, 120)
        self._ring_radius = 12.0
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(64)
        self.setAccessibleName(mode.name)
        self.setToolTip(f"{mode.name} · {mode.tagline}" + (f" · {hotkey}" if hotkey else ""))

    def set_hotkey(self, text: str) -> None:
        """Update the hotkey hint."""
        self._hotkey = text
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(150, 64)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(96, 64)

    def nextCheckState(self) -> None:  # noqa: N802
        pass  # the owner decides

    def enterEvent(self, event: QEnterEvent) -> None:  # noqa: N802
        self._hover.set_target(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event: object) -> None:  # noqa: N802
        self._hover.set_target(0.0)
        super().leaveEvent(event)  # type: ignore[arg-type]

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        pal = theme.palette()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        color = mode_color(self.mode, pal)
        checked = self.isChecked()
        if checked:
            soft = QColor(color)
            soft.setAlphaF(0.14 if pal.is_dark else 0.10)
            fill_rounded(p, rect, 12, soft, color, 1.5)
        else:
            bg = theme.mix(pal.surface_alt, pal.hover, self._hover.value)
            fill_rounded(p, rect, 12, bg, pal.border)
        tile = QRectF(12, (self.height() - 36) / 2, 36, 36)
        paint_mode_tile(p, tile, self.mode, self.devicePixelRatioF(), strong=checked, radius=10)
        tx = tile.right() + 10
        avail = self.width() - tx - 10
        f1 = fonts.font(14, 600)
        p.setFont(f1)
        p.setPen(QColor(pal.text))
        fm = QFontMetricsF(f1)
        has_hint = bool(self._hotkey) and avail > 60
        name_y = 12 if has_hint else (self.height() - 20) / 2
        p.drawText(QRectF(tx, name_y, avail, 20), int(Qt.AlignmentFlag.AlignVCenter),
                   fm.elidedText(self.mode.name, Qt.TextElideMode.ElideRight, avail))
        if has_hint:
            f2 = fonts.font(11, 500)
            p.setFont(f2)
            p.setPen(QColor(pal.text_subtle))
            fm2 = QFontMetricsF(f2)
            p.drawText(QRectF(tx, 33, avail, 18), int(Qt.AlignmentFlag.AlignVCenter),
                       fm2.elidedText(pretty_keys(self._hotkey), Qt.TextElideMode.ElideRight, avail))
        p.end()


class ModeChooser(QWidget):
    """A row of :class:`ModeButton` s; emits ``chosen(key)`` on user clicks."""

    chosen = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._lay = QHBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(10)
        self.buttons: dict[str, ModeButton] = {}
        self._current: str | None = None

    def set_modes(self, modes: Sequence[Mode], hotkeys: dict[str, str] | None = None, limit: int = 6) -> None:
        """Rebuild the buttons (at most *limit*)."""
        for b in self.buttons.values():
            b.setParent(None)  # type: ignore[call-overload]
            b.deleteLater()
        self.buttons = {}
        for mode in list(modes)[:limit]:
            btn = ModeButton(mode, (hotkeys or {}).get(mode.key, ""), self)
            btn.clicked.connect(lambda _c=False, k=mode.key: self.chosen.emit(k))
            self._lay.addWidget(btn, 1)
            self.buttons[mode.key] = btn
        self.set_current(self._current)

    def set_current(self, key: str | None) -> None:
        """Check the button of *key* (None = none, e.g. paused)."""
        self._current = key
        for k, b in self.buttons.items():
            b.setChecked(k == key)
            b.update()


# =========================================================================== mode card


class ModeCard(KeyboardFocusMixin, QAbstractButton):
    """A mode in the Modes grid: tile, name, tagline, CPU-limit range bar, badges."""

    def __init__(self, mode: Mode, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.mode = mode
        self.active = False
        self.hotkey = ""
        self._hover = HoverFader(self, 120)
        self._ring_radius = 14.0
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(150)
        self.setAccessibleName(mode.name)
        self.setAccessibleDescription(f"{mode.tagline}. {mode.summary()}")

    def nextCheckState(self) -> None:  # noqa: N802
        pass

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(240, 150)

    def enterEvent(self, event: QEnterEvent) -> None:  # noqa: N802
        self._hover.set_target(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event: object) -> None:  # noqa: N802
        self._hover.set_target(0.0)
        super().leaveEvent(event)  # type: ignore[arg-type]

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        pal = theme.palette()
        m = self.mode
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        color = mode_color(m, pal)
        selected = self.isChecked()
        bg = theme.mix(pal.surface, pal.hover, self._hover.value * 0.6)
        fill_rounded(p, rect, 14, bg, color if selected else pal.border, 1.5 if selected else 1.0)
        pad = 16.0
        tile = QRectF(pad, pad, 40, 40)
        paint_mode_tile(p, tile, m, self.devicePixelRatioF(), strong=self.active, radius=11)
        # badges top-right
        badge = "Active" if self.active else ("Custom" if not m.builtin else "")
        if badge:
            f = fonts.font(11, 600)
            fm = QFontMetricsF(f)
            w = fm.horizontalAdvance(badge) + 16
            br = QRectF(self.width() - pad - w, pad + 2, w, 22)
            soft = QColor(color if self.active else QColor(pal.text_muted))
            soft.setAlphaF(0.16)
            fill_rounded(p, br, 11, soft)
            p.setFont(f)
            p.setPen(color if self.active else QColor(pal.text_muted))
            p.drawText(br, int(Qt.AlignmentFlag.AlignCenter), badge)
        tx = pad
        avail = self.width() - 2 * pad
        f1 = fonts.font(16, 600)
        p.setFont(f1)
        p.setPen(QColor(pal.text))
        p.drawText(QRectF(tile.right() + 12, pad, avail - 52 - (80 if badge else 0), 22), int(Qt.AlignmentFlag.AlignVCenter),
                   QFontMetricsF(f1).elidedText(m.name, Qt.TextElideMode.ElideRight, avail - 52 - (80 if badge else 0)))
        f2 = fonts.font(12, 400)
        p.setFont(f2)
        p.setPen(QColor(pal.text_muted))
        p.drawText(QRectF(tile.right() + 12, pad + 21, avail - 52, 18), int(Qt.AlignmentFlag.AlignVCenter),
                   QFontMetricsF(f2).elidedText(m.tagline, Qt.TextElideMode.ElideRight, avail - 52))
        # limit range bar
        lo, hi = m.limit_range()
        bar = QRectF(tx, 80, avail, 8)
        fill_rounded(p, bar, 4, pal.track)
        x0 = bar.left() + bar.width() * lo / 100.0
        x1 = bar.left() + bar.width() * hi / 100.0
        if m.behavior == "fixed":
            seg = QRectF(bar.left(), bar.top(), max(8.0, x1 - bar.left()), bar.height())
            fill_rounded(p, seg, 4, color)
        else:
            solid = QColor(color)
            fill_rounded(p, QRectF(bar.left(), bar.top(), max(8.0, x0 - bar.left()), bar.height()), 4, solid)
            soft = QColor(color)
            soft.setAlphaF(0.45)
            fill_rounded(p, QRectF(x0 - 4, bar.top(), max(8.0, x1 - x0 + 4), bar.height()), 4, soft)
        f3 = fonts.font(12, 500, tabular=True)
        p.setFont(f3)
        p.setPen(QColor(pal.text_muted))
        left_text = f"CPU limit {hi}%" if m.behavior == "fixed" else f"CPU limit {lo}–{hi}%"
        p.drawText(QRectF(tx, 96, avail, 18), int(Qt.AlignmentFlag.AlignVCenter), left_text)
        detail = boost_text(m.high.boost) if m.behavior == "fixed" else ("Follows the load" if m.behavior == "glide" else "Follows you")
        fm3 = QFontMetricsF(f3)
        p.drawText(QRectF(tx, 96, avail, 18), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight),
                   fm3.elidedText(detail, Qt.TextElideMode.ElideRight, avail / 2))
        if self.hotkey:
            f4 = fonts.font(11, 500)
            p.setFont(f4)
            p.setPen(QColor(pal.text_subtle))
            p.drawText(QRectF(tx, 120, avail, 18), int(Qt.AlignmentFlag.AlignVCenter), pretty_keys(self.hotkey))
        elif m.use_for:
            f4 = fonts.font(11, 500)
            p.setFont(f4)
            p.setPen(QColor(pal.text_subtle))
            p.drawText(QRectF(tx, 120, avail, 18), int(Qt.AlignmentFlag.AlignVCenter),
                       QFontMetricsF(f4).elidedText(m.use_for, Qt.TextElideMode.ElideRight, avail))
        p.end()


# =========================================================================== legend


class Legend(QWidget):
    """A row of coloured dots/lines with labels."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._items: list[tuple[str, QColor, str]] = []
        self.setFixedHeight(20)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        theme.current().changed.connect(self.update)

    def set_items(self, items: Sequence[tuple[str, QColor | str, str]]) -> None:
        """(label, colour, style) with style "dot", "line" or "dash"."""
        self._items = [(label, QColor(color), style) for label, color, style in items]
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        fm = QFontMetricsF(fonts.font(12))
        w = sum(fm.horizontalAdvance(label) + 34 for label, _c, _s in self._items)
        return QSize(int(w), 20)

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        pal = theme.palette()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        f = fonts.font(12)
        p.setFont(f)
        fm = QFontMetricsF(f)
        x = 0.0
        for label, color, style in self._items:
            cy = self.height() / 2
            if style == "dot":
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(color)
                p.drawEllipse(QRectF(x, cy - 4, 8, 8))
                x += 14
            else:
                pen = QPen(color, 2.5, Qt.PenStyle.DashLine if style == "dash" else Qt.PenStyle.SolidLine)
                p.setPen(pen)
                p.drawLine(x, cy, x + 14, cy)
                x += 20
            p.setPen(QColor(pal.text_muted))
            p.drawText(QRectF(x, 0, fm.horizontalAdvance(label) + 2, self.height()), int(Qt.AlignmentFlag.AlignVCenter), label)
            x += fm.horizontalAdvance(label) + 16
        p.end()


# =========================================================================== hotkey field


class HotkeyField(KeyboardFocusMixin, QWidget):
    """Click, then press a combination. Esc cancels, Backspace/Delete clears.

    Emits ``changed(str)`` with the canonical text ("" = no hotkey). ``set_error`` shows a red
    border and the message as tooltip (e.g. "In use by another app").
    """

    changed = Signal(str)

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._text = text
        self._recording = False
        self._error: str | None = None
        self._hover = HoverFader(self, 120)
        self._ring_radius = 8.0
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFixedSize(196, 34)
        self.setAccessibleName("Hotkey")
        self._sync()

    def text(self) -> str:
        """Canonical hotkey text ("" = none)."""
        return self._text

    def set_text(self, text: str) -> None:
        """Set without emitting."""
        self._text = text
        self._recording = False
        self._sync()

    def set_error(self, error: str | None) -> None:
        """Show / clear an error state."""
        self._error = error
        self._sync()

    def is_recording(self) -> bool:
        """True while waiting for a key press."""
        return self._recording

    def _sync(self) -> None:
        tip = self._error or ("Click and press a key combination · Backspace clears" if not self._recording else "Press keys… Esc cancels")
        self.setToolTip(tip)
        self.setAccessibleDescription(f"{self._text or 'Not set'}. {tip}")
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        self._recording = True
        self._sync()
        event.accept()

    def focusOutEvent(self, event: QFocusEvent) -> None:  # noqa: N802
        self._recording = False
        self._sync()
        super().focusOutEvent(event)

    def enterEvent(self, event: QEnterEvent) -> None:  # noqa: N802
        self._hover.set_target(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event: object) -> None:  # noqa: N802
        self._hover.set_target(0.0)
        super().leaveEvent(event)  # type: ignore[arg-type]

    @staticmethod
    def text_for_event(event: QKeyEvent) -> str | None:
        """Canonical text for a key event, or None for a lone modifier / unsupported key."""
        key = event.key()
        mods = event.modifiers()
        if key in (Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_Shift, Qt.Key.Key_Meta, Qt.Key.Key_AltGr):
            return None
        name: str | None = None
        if Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
            name = chr(key)
        elif Qt.Key.Key_0 <= key <= Qt.Key.Key_9:
            name = chr(key)
        elif Qt.Key.Key_F1 <= key <= Qt.Key.Key_F24:
            name = f"F{key - Qt.Key.Key_F1 + 1}"
        else:
            named = {
                Qt.Key.Key_Space: "Space",
                Qt.Key.Key_PageUp: "PageUp",
                Qt.Key.Key_PageDown: "PageDown",
                Qt.Key.Key_Home: "Home",
                Qt.Key.Key_End: "End",
                Qt.Key.Key_Insert: "Insert",
                Qt.Key.Key_Delete: "Delete",
                Qt.Key.Key_Left: "Left",
                Qt.Key.Key_Right: "Right",
                Qt.Key.Key_Up: "Up",
                Qt.Key.Key_Down: "Down",
                Qt.Key.Key_Pause: "Pause",
            }
            name = named.get(Qt.Key(key))
        if name is None:
            return None
        flags = 0
        if mods & Qt.KeyboardModifier.ControlModifier:
            flags |= hk.MOD_CONTROL
        if mods & Qt.KeyboardModifier.AltModifier:
            flags |= hk.MOD_ALT
        if mods & Qt.KeyboardModifier.ShiftModifier:
            flags |= hk.MOD_SHIFT
        if mods & Qt.KeyboardModifier.MetaModifier:
            flags |= hk.MOD_WIN
        return hk.format_hotkey(flags, name)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        key = event.key()
        if not self._recording:
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
                self._recording = True
                self._sync()
                event.accept()
                return
            if key in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete) and self._text:
                self._text = ""
                self._sync()
                self.changed.emit("")
                event.accept()
                return
            super().keyPressEvent(event)
            return
        event.accept()
        if key == Qt.Key.Key_Escape and not event.modifiers():
            self._recording = False
            self._sync()
            return
        if key in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete) and not event.modifiers():
            self._recording = False
            self._text = ""
            self._sync()
            self.changed.emit("")
            return
        text = self.text_for_event(event)
        if text is None:
            return
        try:
            parsed = hk.parse(text)
        except hk.HotkeyError as exc:
            self._error = str(exc)
            self._sync()
            return
        self._recording = False
        self._error = None
        self._text = parsed.text
        self._sync()
        self.changed.emit(parsed.text)

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        pal = theme.palette()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        border = pal.danger if self._error else (pal.accent if self._recording else theme.mix(pal.border_strong, pal.text_subtle, self._hover.value))
        fill_rounded(p, rect, 8, pal.input, border, 2.0 if (self._recording or self._error) else 1.0)
        if self._recording:
            text, color, f = "Press keys…", QColor(pal.accent), fonts.font(13, 500)
        elif self._text:
            text, color, f = pretty_keys(self._text), QColor(pal.text), fonts.font(13, 600)
        else:
            text, color, f = "Not set", QColor(pal.text_subtle), fonts.font(13, 400)
        p.setFont(f)
        p.setPen(color)
        fm = QFontMetricsF(f)
        p.drawText(rect.adjusted(12, 0, -12, 0), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                   fm.elidedText(text, Qt.TextElideMode.ElideRight, rect.width() - 24))
        p.end()
