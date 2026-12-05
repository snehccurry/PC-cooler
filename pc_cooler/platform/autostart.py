r"""Launch at login: a ``PC Cooler`` value under ``HKCU\Software\Microsoft\Windows\CurrentVersion\Run``.

Only changed when the user flips *Settings → System → Launch at login*. :class:`RunKeyStore` is
the interface; :class:`WindowsRunKey` is the real one, :class:`MemoryRunKey` the test double.
"""

from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path
from typing import Protocol

__all__ = ["VALUE_NAME", "RunKeyStore", "WindowsRunKey", "MemoryRunKey", "launch_command", "Autostart"]

log = logging.getLogger(__name__)

VALUE_NAME = "PC Cooler"
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


class RunKeyStore(Protocol):
    """Reads and writes the Run value."""

    def get(self) -> str | None:
        """Current command, or None."""
        ...

    def set(self, command: str) -> None:
        """Write the command."""
        ...

    def delete(self) -> None:
        """Remove the value (no error when missing)."""
        ...


class WindowsRunKey:
    r"""The real ``HKCU\...\Run`` value."""

    def get(self) -> str | None:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
                value, _kind = winreg.QueryValueEx(key, VALUE_NAME)
                return str(value)
        except OSError:
            return None

    def set(self, command: str) -> None:
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, command)

    def delete(self) -> None:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, VALUE_NAME)
        except OSError:
            pass


class MemoryRunKey:
    """In-memory store for tests and demo mode."""

    def __init__(self, value: str | None = None) -> None:
        self.value = value

    def get(self) -> str | None:
        return self.value

    def set(self, command: str) -> None:
        self.value = command

    def delete(self) -> None:
        self.value = None


def launch_command() -> str:
    """The command line that starts this PC Cooler minimized to the tray."""
    if getattr(sys, "frozen", False):
        return subprocess.list2cmdline([str(Path(sys.executable).resolve()), "--minimized"])
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    runner = pythonw if pythonw.is_file() else exe
    return subprocess.list2cmdline([str(runner), "-m", "pc_cooler", "--minimized"])


class Autostart:
    """Launch-at-login on top of a :class:`RunKeyStore`."""

    def __init__(self, store: RunKeyStore) -> None:
        self.store = store

    def enabled(self) -> bool:
        """True when the Run value exists."""
        return self.store.get() is not None

    def is_current(self) -> bool:
        """True when the Run value starts *this* installation."""
        return self.store.get() == launch_command()

    def set_enabled(self, enabled: bool) -> str | None:
        """Turn launch-at-login on or off; returns an error message or None."""
        try:
            if enabled:
                self.store.set(launch_command())
            else:
                self.store.delete()
        except OSError as exc:
            log.exception("Could not change launch at login")
            return str(exc)
        return None
