"""Windows power plans through ``powercfg.exe``, behind a small interface.

:class:`PowerBackend` is what the rest of the app talks to. Two implementations:

* :class:`PowercfgBackend` runs ``powercfg`` (no console window, 15 s timeout). It is the only
  code in PC Cooler that changes system power settings.
* :class:`FakePowerBackend` keeps plans in memory and records every command it would have run.
  Tests, the screenshot tool, ``--demo`` and ``PCCOOLER_FAKE_POWER=1`` use it, so development
  never touches the real system.

Output parsing is locale-independent: ``powercfg`` translates its labels, so we look for GUIDs,
names in parentheses and ``0x`` values, never for English words.
"""

from __future__ import annotations

import logging
import re
import subprocess
import sys
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from pc_cooler.core.modes import CpuProfile

__all__ = [
    "BALANCED_GUID",
    "SUB_PROCESSOR",
    "SETTINGS",
    "BOOST_VALUES",
    "COOLING_VALUES",
    "PowerError",
    "Scheme",
    "PowerBackend",
    "PowercfgBackend",
    "FakePowerBackend",
    "parse_list",
    "parse_active",
    "parse_query",
    "profile_values",
    "is_mutating",
]

log = logging.getLogger(__name__)

BALANCED_GUID = "381b4222-f694-41f0-9685-ff5bb260df2e"
SUB_PROCESSOR = "54533251-82be-4824-96c1-47b60b740d00"

#: Our setting names → (powercfg alias, GUID). GUIDs are used on the command line because the
#: aliases of hidden settings are not accepted everywhere.
SETTINGS: dict[str, tuple[str, str]] = {
    "max_cpu": ("PROCTHROTTLEMAX", "bc5038f7-23e0-4960-96da-33abaf5935ec"),
    "min_cpu": ("PROCTHROTTLEMIN", "893dee8e-2bef-41e0-89c6-b55d0929964c"),
    "boost": ("PERFBOOSTMODE", "be337238-0d82-4146-a960-4f3749d470c7"),
    "cooling": ("SYSCOOLPOL", "94d3a615-a899-4ac5-ae2b-e4d8f634367f"),
    "epp": ("PERFEPP", "36687f9e-e3a5-4dbf-b1dc-15eb381c6863"),
}
#: PERFBOOSTMODE values: 0 disabled, 1 enabled, 2 aggressive, 3 efficient enabled.
BOOST_VALUES: dict[str, int] = {"off": 0, "efficient": 3, "on": 1, "aggressive": 2}
#: SYSCOOLPOL values: 0 passive, 1 active.
COOLING_VALUES: dict[str, int] = {"passive": 0, "active": 1}

_GUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_SCHEME_LINE = re.compile(rf"({_GUID})\s+\((.*)\)\s*(\*)?\s*$")
_HEX = re.compile(r":\s*0x([0-9a-fA-F]+)\s*$")
_MUTATING = frozenset(
    {
        "/s",
        "/setactive",
        "-setactive",
        "/duplicatescheme",
        "-duplicatescheme",
        "/setacvalueindex",
        "-setacvalueindex",
        "/setdcvalueindex",
        "-setdcvalueindex",
        "/d",
        "/delete",
        "-delete",
        "/changename",
        "-changename",
        "/import",
        "/restoredefaultschemes",
        "-restoredefaultschemes",
        "/x",
        "/change",
        "/h",
        "/hibernate",
    }
)


class PowerError(RuntimeError):
    """A powercfg command failed (message is safe to show)."""


@dataclass(frozen=True)
class Scheme:
    """A power plan."""

    guid: str
    name: str
    active: bool = False


def is_mutating(args: Sequence[str]) -> bool:
    """True when a powercfg argument list would change system settings."""
    return bool(args) and str(args[0]).lower() in _MUTATING


def parse_list(output: str) -> list[Scheme]:
    """Plans from ``powercfg /L`` (any display language)."""
    schemes: list[Scheme] = []
    for line in output.splitlines():
        m = _SCHEME_LINE.search(line.strip())
        if m:
            schemes.append(Scheme(m.group(1).lower(), m.group(2).strip(), bool(m.group(3))))
    return schemes


def parse_active(output: str) -> str | None:
    """The GUID from ``powercfg /getactivescheme``."""
    m = re.search(_GUID, output)
    return m.group(0).lower() if m else None


def parse_query(output: str) -> tuple[int, int] | None:
    """(AC, DC) current values from ``powercfg /Q <scheme> <sub> <setting>``.

    The last two ``0x…`` values of a single-setting query are the AC and DC indexes.
    """
    values = [int(m.group(1), 16) for line in output.splitlines() if (m := _HEX.search(line))]
    if len(values) < 2:
        return None
    return values[-2], values[-1]


def profile_values(profile: CpuProfile) -> dict[str, int]:
    """Setting name → powercfg value index for *profile*."""
    return {
        "max_cpu": profile.max_cpu,
        "min_cpu": profile.min_cpu,
        "boost": BOOST_VALUES[profile.boost],
        "cooling": COOLING_VALUES[profile.cooling],
        "epp": profile.epp,
    }


class PowerBackend(Protocol):
    """What PC Cooler needs from the OS power management."""

    def list_schemes(self) -> list[Scheme]:
        """All plans."""
        ...

    def active_scheme(self) -> str | None:
        """GUID of the active plan."""
        ...

    def duplicate_scheme(self, source: str, new_guid: str) -> None:
        """Copy *source* to a new plan *new_guid*."""
        ...

    def rename_scheme(self, guid: str, name: str, description: str) -> None:
        """Rename a plan."""
        ...

    def set_active(self, guid: str) -> None:
        """Activate a plan (also re-applies its values)."""
        ...

    def delete_scheme(self, guid: str) -> None:
        """Delete a plan (never the active one)."""
        ...

    def set_value(self, guid: str, setting: str, value: int, *, ac: bool) -> None:
        """Set one ``SUB_PROCESSOR`` setting (a key of :data:`SETTINGS`) for AC or DC."""
        ...

    def query_value(self, guid: str, setting: str) -> tuple[int, int] | None:
        """(AC, DC) value of a setting, or None when this PC doesn't have it."""
        ...


# =========================================================================== real backend

Runner = Callable[[list[str]], "subprocess.CompletedProcess[str]"]


def _default_runner(args: list[str]) -> subprocess.CompletedProcess[str]:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    return subprocess.run(  # noqa: S603 - fixed executable, arguments built by this module
        ["powercfg", *args],
        capture_output=True,
        text=True,
        timeout=15,
        creationflags=flags,
        check=False,
        errors="replace",
    )


class PowercfgBackend:
    """Runs ``powercfg.exe``. Only constructed by the app on Windows (never in tests)."""

    def __init__(self, runner: Runner | None = None) -> None:
        self._run = runner or _default_runner
        self.commands: list[list[str]] = []

    def _call(self, *args: str) -> str:
        argv = [str(a) for a in args]
        if is_mutating(argv):
            self.commands.append(argv)
            log.info("powercfg %s", " ".join(argv))
        try:
            proc = self._run(argv)
        except (OSError, subprocess.SubprocessError) as exc:
            raise PowerError(f"Could not run powercfg: {exc}") from exc
        if proc.returncode != 0:
            detail = (proc.stdout or proc.stderr or "").strip().splitlines()
            raise PowerError(detail[0] if detail else f"powercfg {argv[0]} failed ({proc.returncode})")
        return proc.stdout or ""

    def list_schemes(self) -> list[Scheme]:
        return parse_list(self._call("/list"))

    def active_scheme(self) -> str | None:
        return parse_active(self._call("/getactivescheme"))

    def duplicate_scheme(self, source: str, new_guid: str) -> None:
        self._call("/duplicatescheme", source, new_guid)

    def rename_scheme(self, guid: str, name: str, description: str) -> None:
        self._call("/changename", guid, name, description)

    def set_active(self, guid: str) -> None:
        self._call("/setactive", guid)

    def delete_scheme(self, guid: str) -> None:
        self._call("/delete", guid)

    def set_value(self, guid: str, setting: str, value: int, *, ac: bool) -> None:
        _alias, setting_guid = SETTINGS[setting]
        self._call("/setacvalueindex" if ac else "/setdcvalueindex", guid, SUB_PROCESSOR, setting_guid, str(int(value)))

    def query_value(self, guid: str, setting: str) -> tuple[int, int] | None:
        _alias, setting_guid = SETTINGS[setting]
        try:
            # /qh also lists hidden settings (boost mode, cooling policy, EPP).
            return parse_query(self._call("/qh", guid, SUB_PROCESSOR, setting_guid))
        except PowerError:
            return None


# =========================================================================== fake backend


@dataclass
class FakePowerBackend:
    """In-memory power plans that record every command (tests, screenshots, demo mode).

    ``unsupported`` lists settings this "PC" doesn't have; ``fail_on`` makes the named
    operations raise :class:`PowerError` (e.g. ``{"set_value"}``).
    """

    schemes: dict[str, str] = field(
        default_factory=lambda: {
            BALANCED_GUID: "Balanced",
            "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c": "High performance",
            "a1841308-3541-4fab-bc81-f71556f20b4a": "Power saver",
        }
    )
    active: str = BALANCED_GUID
    unsupported: set[str] = field(default_factory=set)
    fail_on: set[str] = field(default_factory=set)
    values: dict[tuple[str, str, bool], int] = field(default_factory=dict)
    commands: list[str] = field(default_factory=list)

    def _check(self, op: str) -> None:
        if op in self.fail_on:
            raise PowerError(f"{op} failed (simulated)")

    def _require(self, guid: str) -> None:
        if guid not in self.schemes:
            raise PowerError(f"Unknown plan {guid}")

    def list_schemes(self) -> list[Scheme]:
        self._check("list_schemes")
        return [Scheme(g, n, g == self.active) for g, n in self.schemes.items()]

    def active_scheme(self) -> str | None:
        self._check("active_scheme")
        return self.active

    def duplicate_scheme(self, source: str, new_guid: str) -> None:
        self._check("duplicate_scheme")
        self._require(source)
        self.commands.append(f"powercfg /duplicatescheme {source} {new_guid}")
        self.schemes[new_guid] = self.schemes[source]
        for (g, s, ac), v in list(self.values.items()):
            if g == source:
                self.values[(new_guid, s, ac)] = v

    def rename_scheme(self, guid: str, name: str, description: str) -> None:
        self._check("rename_scheme")
        self._require(guid)
        self.commands.append(f'powercfg /changename {guid} "{name}" "{description}"')
        self.schemes[guid] = name

    def set_active(self, guid: str) -> None:
        self._check("set_active")
        self._require(guid)
        self.commands.append(f"powercfg /setactive {guid}")
        self.active = guid

    def delete_scheme(self, guid: str) -> None:
        self._check("delete_scheme")
        self._require(guid)
        if guid == self.active:
            raise PowerError("Can't delete the active plan")
        self.commands.append(f"powercfg /delete {guid}")
        del self.schemes[guid]

    def set_value(self, guid: str, setting: str, value: int, *, ac: bool) -> None:
        self._check("set_value")
        self._require(guid)
        if setting in self.unsupported:
            raise PowerError(f"{SETTINGS[setting][0]} is not available (simulated)")
        verb = "/setacvalueindex" if ac else "/setdcvalueindex"
        self.commands.append(f"powercfg {verb} {guid} SUB_PROCESSOR {SETTINGS[setting][0]} {int(value)}")
        self.values[(guid, setting, ac)] = int(value)

    def query_value(self, guid: str, setting: str) -> tuple[int, int] | None:
        if setting in self.unsupported or guid not in self.schemes:
            return None
        defaults = {"max_cpu": 100, "min_cpu": 5, "boost": 2, "cooling": 1, "epp": 50}
        return (
            self.values.get((guid, setting, True), defaults[setting]),
            self.values.get((guid, setting, False), defaults[setting]),
        )

    # ------------------------------------------------------------------ test helpers
    def mutations(self) -> list[str]:
        """Every recorded command (all of them change something)."""
        return list(self.commands)

    def new_guid(self) -> str:
        """A fresh random GUID."""
        return str(uuid.uuid4())
