"""Small read-only Windows probes: input idle time, foreground app, full-screen state, power source.

Everything is guarded: on other platforms, or when a call fails, the functions return ``None`` /
``False`` instead of raising (failures are logged once, see :func:`pc_cooler.log.warn_once`).
"""

from __future__ import annotations

import ctypes
import logging
import sys
from dataclasses import dataclass

from pc_cooler.log import warn_once

__all__ = [
    "IS_WINDOWS",
    "idle_seconds",
    "Foreground",
    "foreground",
    "notification_state_busy",
    "on_ac_power",
    "battery_percent",
]

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"
_warned: set[str] = set()

#: SHQueryUserNotificationState results that mean "a full-screen app / game / presentation".
_QUNS_BUSY = 2
_QUNS_RUNNING_D3D_FULL_SCREEN = 3
_QUNS_PRESENTATION_MODE = 4
_SHELL_CLASSES = frozenset({"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"})


if IS_WINDOWS:  # pragma: no branch - platform specific
    from ctypes import wintypes

    class _LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", wintypes.RECT),
            ("rcWork", wintypes.RECT),
            ("dwFlags", wintypes.DWORD),
        ]


def idle_seconds() -> float | None:
    """Seconds since the last keyboard or mouse input (any app), or None when unknown."""
    if not IS_WINDOWS:
        return None
    try:
        info = _LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(info)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return None
        tick = ctypes.windll.kernel32.GetTickCount()
        return max(0.0, ((tick - info.dwTime) & 0xFFFFFFFF) / 1000.0)
    except (OSError, AttributeError):
        warn_once(log, _warned, "idle", "Could not read the input idle time")
        return None


@dataclass(frozen=True)
class Foreground:
    """The window in front: its process name and whether it covers its whole monitor."""

    exe: str | None
    fullscreen: bool


def _window_class(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    ctypes.windll.user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _process_name(pid: int) -> str | None:
    try:
        import psutil

        return psutil.Process(pid).name()
    except Exception:  # noqa: BLE001 - process may have exited / be protected
        return None


def foreground() -> Foreground:
    """The foreground window's process and full-screen state (``Foreground(None, False)`` if unknown)."""
    if not IS_WINDOWS:
        return Foreground(None, False)
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return Foreground(None, False)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        exe = _process_name(pid.value) if pid.value else None
        if _window_class(hwnd) in _SHELL_CLASSES:
            return Foreground(exe, False)
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return Foreground(exe, False)
        monitor = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(info)
        if not monitor or not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return Foreground(exe, False)
        m = info.rcMonitor
        covers = rect.left <= m.left and rect.top <= m.top and rect.right >= m.right and rect.bottom >= m.bottom
        return Foreground(exe, bool(covers) or notification_state_busy())
    except (OSError, AttributeError):
        warn_once(log, _warned, "foreground", "Could not read the foreground window")
        return Foreground(None, False)


def notification_state_busy() -> bool:
    """True while Windows reports a full-screen app, a D3D game or presentation mode."""
    if not IS_WINDOWS:
        return False
    try:
        state = ctypes.c_int(0)
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) != 0:
            return False
        return state.value in (_QUNS_BUSY, _QUNS_RUNNING_D3D_FULL_SCREEN, _QUNS_PRESENTATION_MODE)
    except (OSError, AttributeError):
        warn_once(log, _warned, "quns", "Could not read the notification state")
        return False


def on_ac_power() -> bool:
    """True on mains power (and on desktops without a battery)."""
    try:
        import psutil

        battery = psutil.sensors_battery()
    except Exception:  # noqa: BLE001 - psutil may not support batteries here
        warn_once(log, _warned, "battery", "Could not read the power source")
        return True
    if battery is None or battery.power_plugged is None:
        return True
    return bool(battery.power_plugged)


def battery_percent() -> float | None:
    """Battery charge in percent, or None without a battery."""
    try:
        import psutil

        battery = psutil.sensors_battery()
    except Exception:  # noqa: BLE001
        return None
    return None if battery is None else float(battery.percent)
