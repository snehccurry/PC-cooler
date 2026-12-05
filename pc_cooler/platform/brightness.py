"""Optional screen brightness for the built-in laptop display (WMI ``WmiMonitorBrightness``).

Only used when a mode sets a brightness *and* the user turned on *Settings → Modes → Control
screen brightness*. External monitors are not touched. The brightness before PC Cooler's first
change is remembered and restored when a mode without a brightness is chosen and on quit.
"""

from __future__ import annotations

import logging
import sys
from typing import Protocol

from pc_cooler.log import warn_once

__all__ = ["BrightnessBackend", "WmiBrightness", "FakeBrightness"]

log = logging.getLogger(__name__)
_warned: set[str] = set()


class BrightnessBackend(Protocol):
    """Reads and sets the internal display's brightness (0–100)."""

    def get(self) -> int | None:
        """Current brightness, or None when not supported."""
        ...

    def set(self, value: int) -> bool:
        """Set brightness; True on success."""
        ...


class WmiBrightness:
    """Laptop panel brightness through WMI (pywin32). Desktops usually don't support it."""

    def _svc(self):  # noqa: ANN202
        import pythoncom  # type: ignore[import-not-found]
        import win32com.client  # type: ignore[import-not-found]

        pythoncom.CoInitialize()
        return win32com.client.GetObject(r"winmgmts:\\.\root\WMI")

    def get(self) -> int | None:
        if sys.platform != "win32":
            return None
        try:
            for row in self._svc().ExecQuery("SELECT CurrentBrightness FROM WmiMonitorBrightness"):
                return int(row.CurrentBrightness)
        except Exception:  # noqa: BLE001
            warn_once(log, _warned, "get", "Screen brightness is not available")
        return None

    def set(self, value: int) -> bool:
        if sys.platform != "win32":
            return False
        try:
            for method in self._svc().ExecQuery("SELECT * FROM WmiMonitorBrightnessMethods"):
                method.WmiSetBrightness(1, max(0, min(100, int(value))))
                return True
        except Exception:  # noqa: BLE001
            warn_once(log, _warned, "set", "Could not set the screen brightness")
        return False


class FakeBrightness:
    """In-memory brightness for tests and demo mode."""

    def __init__(self, value: int | None = 70) -> None:
        self.value = value
        self.history: list[int] = []

    def get(self) -> int | None:
        return self.value

    def set(self, value: int) -> bool:
        if self.value is None:
            return False
        self.value = int(value)
        self.history.append(int(value))
        return True
