"""Per-app rules: "while game.exe runs, use Turbo".

Pure Python. :class:`pc_cooler.services.rules.RulesService` feeds :func:`match` with the names of
running processes and the foreground process; the first enabled matching rule wins (list order is
the user's priority order). A full-screen-game rule can be added implicitly by the
``fullscreen_turbo`` setting.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

__all__ = ["TRIGGERS", "Rule", "RuleMatch", "normalize_exe", "rules_from_settings", "match", "validate_exe"]

#: "running": while the process exists; "foreground": while its window is in front.
TRIGGERS: tuple[str, ...] = ("running", "foreground")

_EXE_RE = re.compile(r"^[^\\/:*?\"<>|]{1,120}$")


def normalize_exe(name: str) -> str:
    """Lower-case file name with ``.exe`` (``"C:\\Games\\Game"`` → ``"game.exe"``)."""
    base = (name or "").strip().strip('"').replace("/", "\\").rsplit("\\", 1)[-1].strip().lower()
    if base and "." not in base:
        base += ".exe"
    return base


def validate_exe(name: str) -> str | None:
    """None when *name* is a usable program name, else a user-facing error."""
    exe = normalize_exe(name)
    if not exe:
        return "Enter a program name, e.g. game.exe"
    if not _EXE_RE.match(exe):
        return "That doesn't look like a program name"
    return None


@dataclass(frozen=True)
class Rule:
    """One rule. ``exe`` is normalized (``game.exe``)."""

    exe: str
    mode: str
    trigger: str = "running"
    enabled: bool = True

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly dict."""
        return {"exe": self.exe, "mode": self.mode, "trigger": self.trigger, "enabled": self.enabled}


@dataclass(frozen=True)
class RuleMatch:
    """Which rule matched, for the UI ("Turbo · game.exe is running")."""

    mode: str
    exe: str
    trigger: str
    #: Friendly name for detected games ("ELDEN RING").
    title: str = ""

    @property
    def reason(self) -> str:
        """Short explanation."""
        if self.trigger == "fullscreen":
            return "full-screen app"
        if self.trigger == "game":
            return f"{self.title or self.exe} is running"
        verb = "is in front" if self.trigger == "foreground" else "is running"
        return f"{self.exe} {verb}"


def rules_from_settings(raw: Iterable[Any]) -> list[Rule]:
    """Valid rules from the settings list (invalid entries skipped)."""
    out: list[Rule] = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        exe = normalize_exe(str(item.get("exe", "")))
        mode = str(item.get("mode", "")).strip()
        trigger = str(item.get("trigger", "running"))
        if validate_exe(exe) or not mode or trigger not in TRIGGERS:
            continue
        out.append(Rule(exe=exe, mode=mode, trigger=trigger, enabled=bool(item.get("enabled", True))))
    return out


def match(
    rules: Iterable[Rule],
    running: Iterable[str],
    foreground: str | None,
    *,
    fullscreen: bool = False,
    fullscreen_mode: str | None = None,
    known_modes: Iterable[str] | None = None,
) -> RuleMatch | None:
    """The first enabled rule that applies, else the full-screen rule, else None.

    *running* and *foreground* are process names (any case). Rules that point at a mode which no
    longer exists (*known_modes*) are ignored.
    """
    names = {normalize_exe(n) for n in running if n}
    front = normalize_exe(foreground) if foreground else None
    known = set(known_modes) if known_modes is not None else None
    for rule in rules:
        if not rule.enabled or (known is not None and rule.mode not in known):
            continue
        if rule.trigger == "foreground":
            if front == rule.exe:
                return RuleMatch(rule.mode, rule.exe, "foreground")
        elif rule.exe in names:
            return RuleMatch(rule.mode, rule.exe, "running")
    if fullscreen and fullscreen_mode and (known is None or fullscreen_mode in known):
        return RuleMatch(fullscreen_mode, front or "", "fullscreen")
    return None
