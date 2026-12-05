"""Registers the global hotkeys from settings and turns presses into engine actions.

``status[action]`` is None when the hotkey is registered, else a short reason ("In use by another
app", "Unknown key …", "Also used by …") that Settings → Hotkeys shows next to the field.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Signal

from pc_cooler.core import hotkeys as hk
from pc_cooler.data.settings import SettingsStore
from pc_cooler.platform.hotkeys import HotkeyBackend

__all__ = ["HotkeyService"]

log = logging.getLogger(__name__)

_FIRST_ID = 0xB000


class HotkeyService(QObject):
    """Keeps the registered hotkeys in sync with settings."""

    triggered = Signal(str)  # action id
    status_changed = Signal()

    def __init__(self, settings: SettingsStore, backend: HotkeyBackend | None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.backend = backend
        self.status: dict[str, str | None] = {}
        self._ids: dict[int, str] = {}
        if backend is not None:
            backend.set_callback(self._on_pressed)
        settings.changed.connect(self._on_setting)

    @property
    def available(self) -> bool:
        """False when this platform has no global hotkeys."""
        return self.backend is not None

    def _on_setting(self, key: str) -> None:
        if key in ("hotkeys", "hotkeys_enabled", "custom_modes"):
            self.sync()

    def _on_pressed(self, hotkey_id: int) -> None:
        action = self._ids.get(hotkey_id)
        if action is not None:
            log.info("Hotkey: %s", action)
            self.triggered.emit(action)

    def sync(self, valid_modes: set[str] | None = None) -> None:
        """(Re-)register every hotkey from settings."""
        self.status = {}
        if self.backend is None:
            return
        for hotkey_id in list(self._ids):
            self.backend.unregister(hotkey_id)
        self._ids.clear()
        if not self.settings.get("hotkeys_enabled"):
            self.status_changed.emit()
            return
        bindings: dict[str, str] = self.settings.get("hotkeys")
        conflicts = hk.find_conflicts(bindings)
        next_id = _FIRST_ID
        for action, text in bindings.items():
            if not text:
                self.status[action] = None
                continue
            mode_key = hk.action_mode(action)
            if valid_modes is not None and mode_key is not None and mode_key not in valid_modes:
                continue
            try:
                parsed = hk.parse(text)
            except hk.HotkeyError as exc:
                self.status[action] = str(exc)
                continue
            if parsed.text in conflicts and conflicts[parsed.text][0] != action:
                self.status[action] = "Also used by another action"
                continue
            error = self.backend.register(next_id, parsed)
            self.status[action] = error
            if error is None:
                self._ids[next_id] = action
            next_id += 1
        self.status_changed.emit()

    def shutdown(self) -> None:
        """Unregister everything."""
        if self.backend is not None:
            self.backend.unregister_all()
        self._ids.clear()
