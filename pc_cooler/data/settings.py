"""User settings: a frozen dataclass with validators, persisted as JSON (atomic, debounced).

``SettingsStore.update(**changes)`` validates every value, emits ``changed(key)`` for each key
that actually changed and schedules a save 300 ms later (``flush()`` saves now). Invalid values
in the file are replaced by their defaults (and logged), never fatal. Custom modes, app rules,
hotkeys and the power-plan bookkeeping live here too, so one file holds everything a user would
want to back up.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal

from pc_cooler.core.hotkeys import DEFAULT_HOTKEYS
from pc_cooler.core.modes import DEFAULT_CYCLE

__all__ = [
    "SCHEMA_VERSION",
    "THEMES",
    "SWITCHING_SPEEDS",
    "TOAST_POSITIONS",
    "Settings",
    "SettingsStore",
    "validate",
]

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1
SAVE_DEBOUNCE_MS = 300

THEMES = ("system", "dark", "light")
SWITCHING_SPEEDS = ("instant", "smooth", "gentle")
TOAST_POSITIONS = ("bottom", "top")


@dataclass(frozen=True)
class Settings:
    """All persisted settings with their defaults."""

    # appearance
    theme: str = "dark"
    accent: str = "ice"
    reduce_motion: bool = False
    # control
    active_mode: str = "glide"
    control_enabled: bool = True
    switching: str = "smooth"
    thermal_guard: bool = True
    thermal_limit_c: int = 90
    brightness_control: bool = False
    # modes
    custom_modes: list[dict[str, Any]] = field(default_factory=list)
    #: Per-mode CPU range chosen with the slider: ``{"glide": [40, 90]}`` (see core.modes).
    mode_ranges: dict[str, list[int]] = field(default_factory=dict)
    cycle: list[str] = field(default_factory=lambda: list(DEFAULT_CYCLE))
    # hotkeys & toast
    hotkeys_enabled: bool = True
    hotkeys: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_HOTKEYS))
    toast_enabled: bool = True
    toast_position: str = "bottom"
    # rules
    rules: list[dict[str, Any]] = field(default_factory=list)
    fullscreen_turbo: bool = False
    fullscreen_mode: str = "turbo"
    # automatic game mode
    auto_game: bool = False
    game_mode: str = "turbo"
    game_list: list[str] = field(default_factory=list)
    game_excludes: list[str] = field(default_factory=list)
    game_fullscreen: bool = True
    # power plan bookkeeping
    plan_guid: str = ""
    original_plan_guid: str = ""
    original_plan_name: str = ""
    restore_on_exit: bool = True
    # system
    close_to_tray: bool = True
    start_minimized: bool = False
    launch_at_login: bool = False
    history_days: int = 90
    welcome_dismissed: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Plain dict (containers copied)."""
        return {f.name: _copy(getattr(self, f.name)) for f in fields(self)}


def _copy(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _copy(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_copy(v) for v in value]
    return value


# --------------------------------------------------------------------------- validators


def _bool(v: Any) -> bool:
    return type(v) is bool


def _choice(options: tuple[str, ...]) -> Callable[[Any], bool]:
    return lambda v: isinstance(v, str) and v in options


def _int_range(lo: int, hi: int) -> Callable[[Any], bool]:
    return lambda v: type(v) is int and lo <= v <= hi


def _str(max_len: int = 200) -> Callable[[Any], bool]:
    return lambda v: isinstance(v, str) and len(v) <= max_len


def _list_of_dicts(v: Any) -> bool:
    return isinstance(v, list) and len(v) <= 200 and all(isinstance(x, dict) for x in v)


def _list_of_str(v: Any) -> bool:
    return isinstance(v, list) and len(v) <= 100 and all(isinstance(x, str) and x for x in v)


def _range_map(v: Any) -> bool:
    return isinstance(v, dict) and len(v) <= 200 and all(
        isinstance(k, str) and 0 < len(k) <= 40 and isinstance(x, list) and len(x) == 2
        and all(type(n) is int and 0 <= n <= 100 for n in x) and x[0] <= x[1]
        for k, x in v.items()
    )


def _hotkey_map(v: Any) -> bool:
    return isinstance(v, dict) and all(isinstance(k, str) and isinstance(x, str) and len(x) <= 60 for k, x in v.items())


VALIDATORS: dict[str, Callable[[Any], bool]] = {
    "theme": _choice(THEMES),
    "accent": _choice(("ice", "indigo", "teal", "rose", "amber", "violet")),
    "reduce_motion": _bool,
    "active_mode": _str(40),
    "control_enabled": _bool,
    "switching": _choice(SWITCHING_SPEEDS),
    "thermal_guard": _bool,
    "thermal_limit_c": _int_range(60, 105),
    "brightness_control": _bool,
    "custom_modes": _list_of_dicts,
    "mode_ranges": _range_map,
    "cycle": _list_of_str,
    "hotkeys_enabled": _bool,
    "hotkeys": _hotkey_map,
    "toast_enabled": _bool,
    "toast_position": _choice(TOAST_POSITIONS),
    "rules": _list_of_dicts,
    "fullscreen_turbo": _bool,
    "fullscreen_mode": _str(40),
    "auto_game": _bool,
    "game_mode": _str(40),
    "game_list": lambda v: isinstance(v, list) and len(v) <= 300 and all(isinstance(x, str) and 0 < len(x) <= 120 for x in v),
    "game_excludes": lambda v: isinstance(v, list) and len(v) <= 300 and all(isinstance(x, str) and 0 < len(x) <= 120 for x in v),
    "game_fullscreen": _bool,
    "plan_guid": _str(40),
    "original_plan_guid": _str(40),
    "original_plan_name": _str(200),
    "restore_on_exit": _bool,
    "close_to_tray": _bool,
    "start_minimized": _bool,
    "launch_at_login": _bool,
    "history_days": _int_range(7, 365),
    "welcome_dismissed": _bool,
}


def validate(key: str, value: Any) -> bool:
    """True when *value* is acceptable for setting *key*."""
    check = VALIDATORS.get(key)
    return check is not None and check(value)


class SettingsStore(QObject):
    """Loads, validates, updates and saves settings.json."""

    changed = Signal(str)

    def __init__(self, path: str | os.PathLike[str] | None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.path = Path(path) if path is not None else None
        self._settings = self._load()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(SAVE_DEBOUNCE_MS)
        self._timer.timeout.connect(self.flush)
        self._dirty = False

    # ------------------------------------------------------------------ load / save
    def _load(self) -> Settings:
        defaults = Settings()
        if self.path is None or not self.path.exists():
            return defaults
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            log.exception("settings.json is unreadable; using defaults")
            return defaults
        if not isinstance(raw, dict):
            return defaults
        values: dict[str, Any] = {}
        for f in fields(Settings):
            if f.name not in raw:
                continue
            value = raw[f.name]
            if validate(f.name, value):
                values[f.name] = value
            else:
                log.warning("Ignoring invalid setting %s=%r", f.name, value)
        if "hotkeys" in values:
            # New actions get their defaults; user choices (including "" = off) are kept.
            values["hotkeys"] = {**DEFAULT_HOTKEYS, **values["hotkeys"]}
        return replace(defaults, **values)

    def flush(self) -> None:
        """Write settings.json now (atomic replace)."""
        self._timer.stop()
        if self.path is None:
            self._dirty = False
            return
        data = {"schema": SCHEMA_VERSION, **self._settings.to_dict()}
        tmp = self.path.with_suffix(".json.tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)
            self._dirty = False
        except OSError:
            log.exception("Could not save settings")

    # ------------------------------------------------------------------ access
    @property
    def settings(self) -> Settings:
        """The current (immutable) settings."""
        return self._settings

    def get(self, key: str) -> Any:
        """One value (containers are copies)."""
        return _copy(getattr(self._settings, key))

    def update(self, **changes: Any) -> list[str]:
        """Validate and apply *changes*; emits ``changed`` per changed key. Returns changed keys.

        Raises ValueError for unknown keys or invalid values (nothing is applied then).
        """
        for key, value in changes.items():
            if key not in VALIDATORS:
                raise ValueError(f"Unknown setting {key!r}")
            if not validate(key, value):
                raise ValueError(f"Invalid value for {key}: {value!r}")
        changed = [k for k, v in changes.items() if getattr(self._settings, k) != v]
        if not changed:
            return []
        self._settings = replace(self._settings, **{k: _copy(changes[k]) for k in changed})
        self._dirty = True
        self._timer.start()
        for key in changed:
            self.changed.emit(key)
        return changed

    def reset(self, *keys: str) -> None:
        """Restore *keys* to their defaults."""
        defaults = Settings()
        self.update(**{k: getattr(defaults, k) for k in keys})

    @property
    def dirty(self) -> bool:
        """True while a save is pending."""
        return self._dirty
