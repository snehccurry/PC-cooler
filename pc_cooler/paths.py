"""Filesystem locations and environment switches.

Every directory helper creates its directory lazily on call (never at import).

Environment switches:
    PCCOOLER_DATA_DIR            override the data directory (tests, portable installs)
    PCCOOLER_NO_SINGLE_INSTANCE  "1" disables the single-instance lock/IPC
    PCCOOLER_FAKE_POWER          "1" uses the recording fake power backend (never runs powercfg)
    PCCOOLER_FORCE_TRAY          "0"/"1" overrides QSystemTrayIcon.isSystemTrayAvailable()
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

__all__ = [
    "ENV_DATA_DIR",
    "ENV_NO_SINGLE_INSTANCE",
    "ENV_FAKE_POWER",
    "ENV_FORCE_TRAY",
    "env_flag",
    "no_single_instance",
    "fake_power",
    "force_tray",
    "repo_root",
    "data_dir",
    "db_path",
    "settings_path",
    "log_dir",
    "exports_dir",
    "asset",
]

log = logging.getLogger(__name__)

ENV_DATA_DIR = "PCCOOLER_DATA_DIR"
ENV_NO_SINGLE_INSTANCE = "PCCOOLER_NO_SINGLE_INSTANCE"
ENV_FAKE_POWER = "PCCOOLER_FAKE_POWER"
ENV_FORCE_TRAY = "PCCOOLER_FORCE_TRAY"

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def env_flag(name: str, default: bool = False) -> bool:
    """True when environment variable *name* is set to a truthy value ("1", "true", ...)."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE or value == "":
        return False
    return default


def no_single_instance() -> bool:
    """True when PCCOOLER_NO_SINGLE_INSTANCE disables the single-instance guard."""
    return env_flag(ENV_NO_SINGLE_INSTANCE)


def fake_power() -> bool:
    """True when PCCOOLER_FAKE_POWER asks for the recording fake power backend (demo, tests)."""
    return env_flag(ENV_FAKE_POWER)


def force_tray() -> bool | None:
    """PCCOOLER_FORCE_TRAY override: True/False when set to 1/0, else None (ask Qt)."""
    raw = os.environ.get(ENV_FORCE_TRAY)
    if raw is None:
        return None
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    return None


def repo_root() -> Path:
    """Directory containing the ``pc_cooler`` package (source checkout root)."""
    return Path(__file__).resolve().parent.parent


def _ensure(path: Path) -> Path:
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        log.exception("Could not create directory %s", path)
    return path


def _default_data_dir() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Local"
        return root / "PC Cooler"
    xdg = os.environ.get("XDG_DATA_HOME")
    root = Path(xdg) if xdg and os.path.isabs(xdg) else Path.home() / ".local" / "share"
    return root / "pc-cooler"


def data_dir() -> Path:
    """Per-user data directory (PCCOOLER_DATA_DIR first), created if missing."""
    override = os.environ.get(ENV_DATA_DIR)
    path = Path(override).expanduser() if override else _default_data_dir()
    return _ensure(path)


def db_path() -> Path:
    """Path of the SQLite database with the history (samples, mode switches)."""
    return data_dir() / "pc_cooler.db"


def settings_path() -> Path:
    """Path of settings.json (preferences, custom modes, hotkeys, app rules)."""
    return data_dir() / "settings.json"


def log_dir() -> Path:
    """Directory for pc_cooler.log (rotating) and crash.log, created if missing."""
    return _ensure(data_dir() / "logs")


def exports_dir() -> Path:
    """Default folder offered for CSV/JSON exports (created if missing)."""
    return _ensure(data_dir() / "exports")


def asset(rel: str | os.PathLike[str]) -> Path:
    """Absolute path of a bundled asset (PyInstaller ``sys._MEIPASS`` aware)."""
    base = Path(getattr(sys, "_MEIPASS", repo_root()))
    return base / "pc_cooler" / "assets" / Path(rel)
