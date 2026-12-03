"""System-wide hotkeys: Win32 ``RegisterHotKey`` + a Qt native event filter.

:class:`HotkeyBackend` is the interface; :class:`WindowsHotkeyBackend` is the real one and
:class:`FakeHotkeyBackend` records registrations and lets tests "press" combinations.

Hotkeys are registered on the GUI thread with no window (``hWnd = NULL``), so Windows posts
``WM_HOTKEY`` to the thread's message queue, where the filter picks it up. Everything is
unregistered in :meth:`WindowsHotkeyBackend.unregister_all` (called on quit) — Windows also drops
them when the process exits.
"""

from __future__ import annotations

import ctypes
import logging
import sys
from collections.abc import Callable
from typing import Any, Protocol

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication

from pc_cooler.core.hotkeys import MOD_NOREPEAT, Hotkey

__all__ = ["HotkeyBackend", "WindowsHotkeyBackend", "FakeHotkeyBackend", "WM_HOTKEY", "ERROR_HOTKEY_ALREADY_REGISTERED"]

log = logging.getLogger(__name__)

WM_HOTKEY = 0x0312
ERROR_HOTKEY_ALREADY_REGISTERED = 1409


class HotkeyBackend(Protocol):
    """Registers global hotkeys and calls back with the hotkey id when one is pressed."""

    def register(self, hotkey_id: int, hotkey: Hotkey) -> str | None:
        """Register; returns None on success or a short user-facing error ("In use by another app")."""
        ...

    def unregister(self, hotkey_id: int) -> None:
        """Unregister one id (ignores unknown ids)."""
        ...

    def unregister_all(self) -> None:
        """Unregister everything this backend registered."""
        ...

    def set_callback(self, callback: Callable[[int], None]) -> None:
        """Set the function called with the id of a pressed hotkey."""
        ...


class _Filter(QAbstractNativeEventFilter):
    def __init__(self, on_hotkey: Callable[[int], None]) -> None:
        super().__init__()
        self._on_hotkey = on_hotkey

    def nativeEventFilter(self, event_type: Any, message: Any) -> tuple[bool, int]:  # noqa: N802
        try:
            kind = bytes(event_type) if not isinstance(event_type, (bytes, str)) else event_type
            if kind in (b"windows_generic_MSG", "windows_generic_MSG"):
                from ctypes import wintypes

                msg = wintypes.MSG.from_address(int(message))
                if msg.message == WM_HOTKEY:
                    self._on_hotkey(int(msg.wParam))
                    return True, 0
        except Exception:  # noqa: BLE001 - a native filter must never raise
            log.debug("Hotkey filter error", exc_info=True)
        return False, 0


class WindowsHotkeyBackend:
    """The real backend (Windows only; needs a running QCoreApplication)."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("Global hotkeys are only available on Windows")
        self._callback: Callable[[int], None] | None = None
        self._ids: set[int] = set()
        self._filter = _Filter(self._dispatch)
        app = QCoreApplication.instance()
        if app is None:
            raise RuntimeError("QCoreApplication must exist before hotkeys are registered")
        app.installNativeEventFilter(self._filter)

    def _dispatch(self, hotkey_id: int) -> None:
        if hotkey_id in self._ids and self._callback is not None:
            self._callback(hotkey_id)

    def set_callback(self, callback: Callable[[int], None]) -> None:
        self._callback = callback

    def register(self, hotkey_id: int, hotkey: Hotkey) -> str | None:
        user32 = ctypes.windll.user32
        user32.RegisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
        self.unregister(hotkey_id)
        ok = user32.RegisterHotKey(None, hotkey_id, hotkey.modifiers | MOD_NOREPEAT, hotkey.vk)
        if ok:
            self._ids.add(hotkey_id)
            return None
        err = ctypes.GetLastError()
        if err == ERROR_HOTKEY_ALREADY_REGISTERED:
            return "In use by another app"
        log.warning("RegisterHotKey(%s) failed: error %s", hotkey.text, err)
        return f"Couldn't register (error {err})"

    def unregister(self, hotkey_id: int) -> None:
        if hotkey_id in self._ids:
            ctypes.windll.user32.UnregisterHotKey(None, hotkey_id)
            self._ids.discard(hotkey_id)

    def unregister_all(self) -> None:
        for hotkey_id in list(self._ids):
            self.unregister(hotkey_id)
        app = QCoreApplication.instance()
        if app is not None:
            app.removeNativeEventFilter(self._filter)


class FakeHotkeyBackend:
    """Records registrations; :meth:`press` simulates a hotkey. ``taken`` combos fail as "in use"."""

    def __init__(self, taken: set[str] | None = None) -> None:
        self.registered: dict[int, Hotkey] = {}
        self.taken = set(taken or ())
        self._callback: Callable[[int], None] | None = None
        self.unregistered_all = False

    def set_callback(self, callback: Callable[[int], None]) -> None:
        self._callback = callback

    def register(self, hotkey_id: int, hotkey: Hotkey) -> str | None:
        if hotkey.text in self.taken:
            return "In use by another app"
        self.registered[hotkey_id] = hotkey
        return None

    def unregister(self, hotkey_id: int) -> None:
        self.registered.pop(hotkey_id, None)

    def unregister_all(self) -> None:
        self.registered.clear()
        self.unregistered_all = True

    def press(self, text: str) -> bool:
        """Simulate pressing *text*; True when a registered hotkey matched."""
        for hotkey_id, hk in self.registered.items():
            if hk.text == text:
                if self._callback is not None:
                    self._callback(hotkey_id)
                return True
        return False
