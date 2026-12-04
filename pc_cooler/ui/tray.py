"""System tray icon and menu.

The icon is a snowflake on a rounded tile in the colour of the mode in charge (grey while
paused), so a glance at the taskbar tells you the mode. The tooltip names the mode and the
applied CPU limit. The menu lists every mode (checked = active, with its hotkey), *Pause control*
and *Quit* (which restores your original power plan).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QSystemTrayIcon

from pc_cooler.core.hotkeys import CYCLE_ACTION, PAUSE_ACTION, mode_action
from pc_cooler.core.modes import Mode
from pc_cooler.ui import icons
from pc_cooler.ui.mode_style import OFF_COLOR
from pc_cooler.ui.widgets.menu import Menu

if TYPE_CHECKING:
    from PySide6.QtGui import QAction

    from pc_cooler.context import AppContext

__all__ = ["Tray", "render_tray_pixmap", "tray_icon_for", "tray_tooltip", "ICON_SIZES"]

log = logging.getLogger(__name__)

ICON_SIZES: tuple[int, ...] = (16, 20, 24, 32, 48, 64)


def render_tray_pixmap(size: int, color: QColor | str) -> QPixmap:
    """The tray glyph at *size* px: a rounded tile in *color* with a white snowflake."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    r = size * 0.24
    p.drawRoundedRect(QRectF(0.5, 0.5, size - 1, size - 1), r, r)
    glyph = max(8, int(round(size * 0.78)))
    flake = icons.pixmap("snowflake", glyph, QColor("#FFFFFF"), 1.0)
    p.drawPixmap(int((size - glyph) / 2), int((size - glyph) / 2), flake)
    p.end()
    return pm


def tray_icon_for(mode: Mode | None) -> QIcon:
    """Multi-size icon for *mode* (None = paused, grey)."""
    color = mode.color if mode is not None else OFF_COLOR
    # The tile sits on the taskbar, so use a mid-tone of the mode colour that reads on both.
    c = QColor(color)
    h, s, lightness, a = c.getHslF()
    c = QColor.fromHslF(max(0.0, h), s, min(lightness, 0.55), a)
    icon = QIcon()
    for size in ICON_SIZES:
        icon.addPixmap(render_tray_pixmap(size, c))
    return icon


def tray_tooltip(mode: Mode, paused: bool, cap: int | None, rule: str | None = None) -> str:
    """"PC Cooler · Glide · CPU limit 72%"."""
    if paused:
        return "PC Cooler · Paused (your own power plan is active)"
    parts = ["PC Cooler", mode.name]
    if cap is not None:
        parts.append(f"CPU limit {cap}%")
    if rule:
        parts.append(rule)
    return " · ".join(parts)


class Tray(QObject):
    """Owns the QSystemTrayIcon (``.tray_icon``) and its menu (``.menu``)."""

    def __init__(self, ctx: AppContext, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._ctx = ctx
        self.tray_icon = QSystemTrayIcon(self)
        self.menu = Menu(None)
        self._actions: dict[str, QAction] = {}
        self._icon_key: Any = None
        self._tooltip = ""
        self._build_menu()
        self.tray_icon.setContextMenu(self.menu)
        self.tray_icon.activated.connect(self._on_activated)
        engine = ctx.engine
        engine.mode_changed.connect(lambda *_a: self.refresh())
        engine.paused_changed.connect(lambda *_a: self.refresh())
        engine.modes_changed.connect(self._build_menu)
        engine.ticked.connect(lambda *_a: self.refresh())
        ctx.settings.changed.connect(self._on_setting)
        self.refresh()

    def show(self) -> None:
        """Show the icon."""
        self.tray_icon.show()

    def hide(self) -> None:
        """Hide the icon (on quit)."""
        self.tray_icon.hide()

    def action(self, name: str) -> QAction:
        """Menu action: ``status``, ``show``, ``cycle``, ``pause``, ``auto_game``, ``quit`` or ``mode:<key>``."""
        return self._actions[name]

    def _on_setting(self, key: str) -> None:
        if key in ("hotkeys", "hotkeys_enabled"):
            self._build_menu()
        elif key == "auto_game":
            self.refresh()

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            window = self._ctx.window
            if window is not None:
                if window.isVisible() and window.isActiveWindow():
                    window.hide_main()
                else:
                    window.show_main()

    def _hotkey_text(self, action: str) -> str | None:
        if not self._ctx.settings.get("hotkeys_enabled"):
            return None
        text = self._ctx.settings.get("hotkeys").get(action, "")
        return text or None

    def _build_menu(self) -> None:
        m = self.menu
        m.clear()
        self._actions = {}
        a = self._actions
        a["status"] = m.add_action("", None, icon="snowflake", enabled=False)
        a["show"] = m.add_action("Open PC Cooler", self._show_main, icon="expand")
        m.add_separator()
        engine = self._ctx.engine
        for mode in engine.modes():
            act = m.add_action(
                mode.name,
                lambda k=mode.key: engine.set_mode(k, "tray"),
                shortcut_text=self._hotkey_text(mode_action(mode.key)),
                checkable=True,
            )
            act.setToolTip(mode.tagline)
            a[mode_action(mode.key)] = act
        m.add_separator()
        a["cycle"] = m.add_action("Next mode", lambda: engine.cycle("tray"), icon="repeat",
                                  shortcut_text=self._hotkey_text(CYCLE_ACTION))
        a["pause"] = m.add_action("Pause control", engine.toggle_pause, icon="pause",
                                  shortcut_text=self._hotkey_text(PAUSE_ACTION))
        settings = self._ctx.settings
        a["auto_game"] = m.add_action("Automatic game mode",
                                      lambda: settings.update(auto_game=not settings.get("auto_game")), checkable=True)
        m.add_separator()
        a["quit"] = m.add_action("Quit PC Cooler", self._quit, icon="power")
        self.refresh()

    def refresh(self) -> None:
        """Sync icon, tooltip and menu checks with the engine."""
        engine = self._ctx.engine
        state = engine.state()
        key = (None if state.paused else state.mode.key, state.mode.color)
        if key != self._icon_key:
            self._icon_key = key
            self.tray_icon.setIcon(tray_icon_for(None if state.paused else state.mode))
        cap = state.applied.max_cpu if state.applied is not None else None
        tip = tray_tooltip(state.mode, state.paused, cap, state.override.reason if state.override else None)
        if tip != self._tooltip:
            self._tooltip = tip
            self.tray_icon.setToolTip(tip)
        for mode in engine.modes():
            act = self._actions.get(mode_action(mode.key))
            if act is not None:
                act.setChecked(not state.paused and mode.key == state.mode.key)
        status = self._actions.get("status")
        if status is not None:
            if state.paused:
                status.setText("Paused · your own plan")
            else:
                status.setText(f"{state.mode.name} · CPU limit {cap}%" if cap is not None else state.mode.name)
        auto = self._actions.get("auto_game")
        if auto is not None:
            auto.setChecked(bool(self._ctx.settings.get("auto_game")))
        pause = self._actions.get("pause")
        if pause is not None:
            pause.setText("Resume control" if state.paused else "Pause control")
            pause.setIcon(icons.icon("play" if state.paused else "pause"))

    def _show_main(self) -> None:
        if self._ctx.window is not None:
            self._ctx.window.show_main()

    def _quit(self) -> None:
        if self._ctx.window is not None:
            self._ctx.window.quit_app()
        else:
            from PySide6.QtWidgets import QApplication

            QApplication.quit()
