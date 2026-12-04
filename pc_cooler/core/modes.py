"""Modes: what PC Cooler does to the processor, as plain data.

A :class:`Mode` is two :class:`CpuProfile` endpoints, ``low`` (coolest) and ``high`` (fastest),
plus a *behavior* that decides where between them the PC should sit at any moment:

* ``fixed``  — always the ``high`` profile (for fixed modes ``low`` equals ``high``).
* ``glide``  — follows the CPU load smoothly: light work sits near ``low``, heavy work ramps up
  towards ``high`` in small steps (see :mod:`pc_cooler.core.governor`).
* ``auto``   — the original PC Cooler engine, improved: ``high`` while you're using the
  computer (mouse, keyboard, a full-screen app, a busy CPU) and ``low`` a few seconds after you
  stop, ramped instead of switched.

Every value maps onto a Windows processor power setting (``SUB_PROCESSOR``):

=============  ==================  ======================================================
Field          powercfg alias      Meaning
=============  ==================  ======================================================
``max_cpu``    PROCTHROTTLEMAX     Maximum processor state, % (the "CPU limit")
``min_cpu``    PROCTHROTTLEMIN     Minimum processor state, %
``boost``      PERFBOOSTMODE       Turbo boost: off / efficient / on / aggressive
``cooling``    SYSCOOLPOL          Cooling policy: passive (slow the CPU before the fans)
                                   or active (fans first)
``epp``        PERFEPP             Energy-performance preference, 0 = speed … 100 = efficiency
=============  ==================  ======================================================

This module is pure Python (no Qt, no Windows calls) so it is fully unit-testable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Any

__all__ = [
    "BEHAVIORS",
    "BOOST_LEVELS",
    "BOOST_LABELS",
    "COOLING_POLICIES",
    "COOLING_LABELS",
    "MODE_COLORS",
    "MODE_ICONS",
    "CpuProfile",
    "Mode",
    "BUILTIN_MODES",
    "BUILTIN_KEYS",
    "DEFAULT_CYCLE",
    "builtin",
    "all_modes",
    "mode_from_dict",
    "new_custom_key",
    "validate_mode_dict",
    "ModeError",
    "RANGE_FLOOR",
    "range_bounds",
    "mode_range",
    "clamp_range",
    "with_range",
    "apply_ranges",
    "ranges_from_settings",
]

BEHAVIORS: tuple[str, ...] = ("fixed", "glide", "auto")
#: Ordered from least to most performance (the order matters for soft switching).
BOOST_LEVELS: tuple[str, ...] = ("off", "efficient", "on", "aggressive")
BOOST_LABELS: dict[str, str] = {
    "off": "Off",
    "efficient": "Efficient",
    "on": "On",
    "aggressive": "Aggressive",
}
#: Ordered from quietest to most performance.
COOLING_POLICIES: tuple[str, ...] = ("passive", "active")
COOLING_LABELS: dict[str, str] = {"passive": "Passive (quiet)", "active": "Active (fans first)"}

#: Accent colours offered for modes (dark-theme variants; the UI derives light variants).
MODE_COLORS: tuple[str, ...] = (
    "#6FD3FF",  # ice
    "#3DD6B0",  # mint
    "#A78BFA",  # violet
    "#FF8A4C",  # ember
    "#9FB3C8",  # steel
    "#F472B6",  # pink
    "#FACC15",  # sun
    "#60A5FA",  # sky
)
#: Icons offered for custom modes (names from :mod:`pc_cooler.ui.icons`).
MODE_ICONS: tuple[str, ...] = (
    "snowflake",
    "focus",
    "glide",
    "bolt",
    "auto",
    "leaf",
    "rocket",
    "moon",
    "fan",
    "wave",
    "battery",
    "cpu",
)

_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


class ModeError(ValueError):
    """A mode definition is invalid (message is user-facing)."""


def _clamp_int(value: Any, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(round(float(value)))))


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


@dataclass(frozen=True)
class CpuProfile:
    """One set of processor power settings (values for a single power source)."""

    max_cpu: int = 100
    min_cpu: int = 5
    boost: str = "on"
    cooling: str = "active"
    epp: int = 50

    def __post_init__(self) -> None:
        object.__setattr__(self, "max_cpu", _clamp_int(self.max_cpu, 5, 100))
        object.__setattr__(self, "min_cpu", _clamp_int(self.min_cpu, 0, 100))
        if self.min_cpu > self.max_cpu:
            object.__setattr__(self, "min_cpu", self.max_cpu)
        if self.boost not in BOOST_LEVELS:
            raise ModeError(f"Unknown boost setting {self.boost!r}")
        if self.cooling not in COOLING_POLICIES:
            raise ModeError(f"Unknown cooling policy {self.cooling!r}")
        object.__setattr__(self, "epp", _clamp_int(self.epp, 0, 100))

    @property
    def boost_rank(self) -> int:
        """0 (off) … 3 (aggressive)."""
        return BOOST_LEVELS.index(self.boost)

    @property
    def cooling_rank(self) -> int:
        """0 (passive) … 1 (active)."""
        return COOLING_POLICIES.index(self.cooling)

    @property
    def is_cooling(self) -> bool:
        """True when this profile holds the CPU back: a limit below 100 % or turbo boost off.

        This is what "cool minutes" count: time PC Cooler kept the processor below its full
        speed. It says nothing about the actual temperature.
        """
        return self.max_cpu < 100 or self.boost == "off"

    def capped(self, max_cpu: int) -> CpuProfile:
        """This profile with the limit lowered to at most *max_cpu* (used for battery power)."""
        if self.max_cpu <= max_cpu:
            return self
        return replace(self, max_cpu=max_cpu, min_cpu=min(self.min_cpu, max_cpu))

    def to_dict(self) -> dict[str, Any]:
        """Plain dict (JSON-friendly)."""
        return {
            "max_cpu": self.max_cpu,
            "min_cpu": self.min_cpu,
            "boost": self.boost,
            "cooling": self.cooling,
            "epp": self.epp,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None, default: CpuProfile | None = None) -> CpuProfile:
        """Build from a dict, filling missing keys from *default* (raises :class:`ModeError`)."""
        base = default or cls()
        data = data or {}
        try:
            return cls(
                max_cpu=data.get("max_cpu", base.max_cpu),
                min_cpu=data.get("min_cpu", base.min_cpu),
                boost=str(data.get("boost", base.boost)),
                cooling=str(data.get("cooling", base.cooling)),
                epp=data.get("epp", base.epp),
            )
        except (TypeError, ValueError) as exc:
            if isinstance(exc, ModeError):
                raise
            raise ModeError(f"Invalid processor settings: {exc}") from exc


def blend(low: CpuProfile, high: CpuProfile, level: float) -> CpuProfile:
    """The profile at *level* (0 = ``low`` … 1 = ``high``).

    Numbers are interpolated; boost and cooling switch to ``high``'s values from level 0.5.
    """
    t = max(0.0, min(1.0, float(level)))
    upper = t >= 0.5
    return CpuProfile(
        max_cpu=round(_lerp(low.max_cpu, high.max_cpu, t)),
        min_cpu=round(_lerp(low.min_cpu, high.min_cpu, t)),
        boost=high.boost if upper else low.boost,
        cooling=high.cooling if upper else low.cooling,
        epp=round(_lerp(low.epp, high.epp, t)),
    )


@dataclass(frozen=True)
class Mode:
    """A named mode. ``low``/``high`` are the plugged-in (AC) profiles; on battery the limit is
    additionally capped at ``battery_max``."""

    key: str
    name: str
    tagline: str
    behavior: str
    low: CpuProfile
    high: CpuProfile
    icon: str = "snowflake"
    color: str = "#6FD3FF"
    battery_max: int = 100
    description: str = ""
    use_for: str = ""
    in_cycle: bool = True
    builtin: bool = False
    #: Optional screen brightness (0–100) to set while this mode is active; None = don't touch.
    brightness: int | None = None
    #: Glide/Auto tuning (ignored by fixed modes).
    tuning: dict[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not _KEY_RE.match(self.key or ""):
            raise ModeError(f"Invalid mode key {self.key!r}")
        name = (self.name or "").strip()
        if not name:
            raise ModeError("A mode needs a name")
        if len(name) > 24:
            raise ModeError("Mode names can be at most 24 characters")
        object.__setattr__(self, "name", name)
        if self.behavior not in BEHAVIORS:
            raise ModeError(f"Unknown behavior {self.behavior!r}")
        if not _HEX_RE.match(self.color or ""):
            raise ModeError(f"Invalid colour {self.color!r}")
        object.__setattr__(self, "battery_max", _clamp_int(self.battery_max, 5, 100))
        if self.brightness is not None:
            object.__setattr__(self, "brightness", _clamp_int(self.brightness, 0, 100))
        if self.behavior == "fixed" and self.low != self.high:
            object.__setattr__(self, "low", self.high)
        if self.low.max_cpu > self.high.max_cpu:
            raise ModeError("The coolest limit must not be above the fastest limit")

    # ------------------------------------------------------------------ queries
    @property
    def is_adaptive(self) -> bool:
        """True for Glide and Auto behaviors (the level moves on its own)."""
        return self.behavior != "fixed"

    def profile_at(self, level: float, on_ac: bool = True) -> CpuProfile:
        """The profile for *level* (fixed modes ignore it) on AC or battery power."""
        profile = self.high if self.behavior == "fixed" else blend(self.low, self.high, level)
        return profile if on_ac else profile.capped(self.battery_max)

    def limit_range(self) -> tuple[int, int]:
        """(coolest, fastest) CPU limit on AC power."""
        return self.low.max_cpu, self.high.max_cpu

    def summary(self) -> str:
        """One line for lists, e.g. ``"CPU 50–100% · boost when busy"``."""
        lo, hi = self.limit_range()
        if self.behavior == "fixed":
            boost = "boost off" if self.high.boost == "off" else f"boost {self.high.boost}"
            return f"CPU limit {hi}% · {boost}"
        if self.behavior == "glide":
            return f"CPU {lo}–{hi}% · follows the load"
        return f"CPU {lo}–{hi}% · follows you"

    def tune(self, name: str, default: float) -> float:
        """A Glide/Auto tuning value (see :mod:`pc_cooler.core.governor`)."""
        try:
            return float(self.tuning.get(name, default))
        except (TypeError, ValueError):
            return default

    # ------------------------------------------------------------------ (de)serialization
    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly dict (what settings.json stores for custom modes)."""
        return {
            "key": self.key,
            "name": self.name,
            "tagline": self.tagline,
            "behavior": self.behavior,
            "low": self.low.to_dict(),
            "high": self.high.to_dict(),
            "icon": self.icon,
            "color": self.color,
            "battery_max": self.battery_max,
            "description": self.description,
            "use_for": self.use_for,
            "in_cycle": self.in_cycle,
            "brightness": self.brightness,
            "tuning": dict(self.tuning),
        }

    def with_changes(self, **changes: Any) -> Mode:
        """A copy with *changes* applied (validated)."""
        return replace(self, **changes)


def mode_from_dict(data: dict[str, Any], *, builtin_flag: bool = False) -> Mode:
    """Build a :class:`Mode` from :meth:`Mode.to_dict` output (raises :class:`ModeError`)."""
    if not isinstance(data, dict):
        raise ModeError("A mode must be an object")
    behavior = str(data.get("behavior", "fixed"))
    high = CpuProfile.from_dict(data.get("high"))
    low = CpuProfile.from_dict(data.get("low"), default=high) if behavior != "fixed" else high
    brightness = data.get("brightness")
    tuning_raw = data.get("tuning") or {}
    tuning = {str(k): float(v) for k, v in tuning_raw.items() if isinstance(v, (int, float))}
    try:
        return Mode(
            key=str(data.get("key", "")),
            name=str(data.get("name", "")),
            tagline=str(data.get("tagline", "") or "")[:60],
            behavior=behavior,
            low=low,
            high=high,
            icon=str(data.get("icon") or "snowflake"),
            color=str(data.get("color") or MODE_COLORS[0]),
            battery_max=data.get("battery_max", 100),
            description=str(data.get("description", "") or "")[:400],
            use_for=str(data.get("use_for", "") or "")[:120],
            in_cycle=bool(data.get("in_cycle", True)),
            builtin=builtin_flag,
            brightness=None if brightness is None else int(brightness),
            tuning=tuning,
        )
    except (TypeError, ValueError) as exc:
        if isinstance(exc, ModeError):
            raise
        raise ModeError(str(exc)) from exc


def validate_mode_dict(data: dict[str, Any]) -> str | None:
    """None when *data* is a valid custom mode, else a user-facing error message."""
    try:
        mode_from_dict(data)
    except ModeError as exc:
        return str(exc)
    return None


def new_custom_key(name: str, existing: set[str] | frozenset[str]) -> str:
    """A unique ``custom-<slug>`` key for a new mode called *name*."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:24] or "mode"
    key = f"custom-{slug}"
    n = 2
    while key in existing or key in BUILTIN_KEYS:
        key = f"custom-{slug}-{n}"
        n += 1
    return key


# =========================================================================== the built-in modes

_ARCTIC_PROFILE = CpuProfile(max_cpu=55, min_cpu=5, boost="off", cooling="passive", epp=85)
_FOCUS_PROFILE = CpuProfile(max_cpu=85, min_cpu=5, boost="efficient", cooling="passive", epp=55)
_TURBO_PROFILE = CpuProfile(max_cpu=100, min_cpu=10, boost="aggressive", cooling="active", epp=0)

BUILTIN_MODES: tuple[Mode, ...] = (
    Mode(
        key="arctic",
        name="Arctic",
        tagline="Max cooling, near-silent",
        behavior="fixed",
        low=_ARCTIC_PROFILE,
        high=_ARCTIC_PROFILE,
        icon="snowflake",
        color="#6FD3FF",
        battery_max=45,
        description=(
            "Turns turbo boost off, caps the processor well below full speed (55% unless you change "
            "its range) and asks Windows to slow the CPU before spinning the fans up. The coolest, "
            "quietest setting."
        ),
        use_for="Reading, browsing, video, downloads, battery life",
        builtin=True,
    ),
    Mode(
        key="focus",
        name="Focus",
        tagline="Work: balanced and quiet",
        behavior="fixed",
        low=_FOCUS_PROFILE,
        high=_FOCUS_PROFILE,
        icon="focus",
        color="#3DD6B0",
        battery_max=70,
        description=(
            "Enough headroom for office apps, coding and calls, with efficient boost and a "
            "passive cooling policy so the fans stay calm."
        ),
        use_for="Office apps, coding, meetings, studying",
        builtin=True,
    ),
    Mode(
        key="glide",
        name="Glide",
        tagline="Fast when you need it, cool when you don't",
        behavior="glide",
        low=CpuProfile(max_cpu=50, min_cpu=5, boost="off", cooling="passive", epp=80),
        high=CpuProfile(max_cpu=100, min_cpu=5, boost="on", cooling="active", epp=25),
        icon="glide",
        color="#A78BFA",
        battery_max=85,
        description=(
            "Performance and cooling at the same time. Glide watches the CPU load and moves "
            "the limit between its coolest and fastest setting in small steps: it rises quickly "
            "when work arrives and eases down slowly when it's done, so it never flaps."
        ),
        use_for="Mixed use: everyday work with bursts of heavy tasks",
        builtin=True,
        tuning={"low_load": 12.0, "high_load": 65.0, "game_floor": 0.7},
    ),
    Mode(
        key="turbo",
        name="Turbo",
        tagline="Gaming: full performance",
        behavior="fixed",
        low=_TURBO_PROFILE,
        high=_TURBO_PROFILE,
        icon="bolt",
        color="#FF8A4C",
        battery_max=100,
        description=(
            "Full speed: by default the whole processor range, with aggressive turbo boost and an active cooling "
            "policy (fans first). Louder and warmer, as fast as your PC gets."
        ),
        use_for="Games, rendering, compiling, exports",
        builtin=True,
    ),
    Mode(
        key="auto",
        name="Auto",
        tagline="Cools the moment you step away",
        behavior="auto",
        low=CpuProfile(max_cpu=50, min_cpu=5, boost="off", cooling="passive", epp=85),
        high=CpuProfile(max_cpu=100, min_cpu=5, boost="on", cooling="active", epp=35),
        icon="auto",
        color="#9FB3C8",
        battery_max=90,
        description=(
            "The original PC Cooler engine, improved. Full speed while you use the mouse or "
            "keyboard, run a full-screen app or the CPU is busy; a few seconds after you stop, "
            "it eases back down to cool."
        ),
        use_for="Hands-off cooling that follows what you're doing",
        builtin=True,
        tuning={"active_window_s": 3.0, "hold_s": 6.0, "busy_load": 60.0},
    ),
)

BUILTIN_KEYS: frozenset[str] = frozenset(m.key for m in BUILTIN_MODES)
#: The hotkey cycle order (coolest to fastest, then Auto).
DEFAULT_CYCLE: tuple[str, ...] = ("arctic", "focus", "glide", "turbo", "auto")


def builtin(key: str) -> Mode:
    """The built-in mode *key* (KeyError if unknown)."""
    for mode in BUILTIN_MODES:
        if mode.key == key:
            return mode
    raise KeyError(key)


# =========================================================================== per-mode CPU range
#
# Every mode has a *CPU range* the user can change with one two-handle slider:
#
# * fixed modes: ``(minimum processor state, maximum processor state)`` — Windows keeps the CPU
#   between the two (PROCTHROTTLEMIN / PROCTHROTTLEMAX);
# * Glide and Auto: ``(coolest limit, fastest limit)`` — the CPU limit moves between the two.
#
# The user's choice is stored per mode key in ``settings.mode_ranges`` (``{"glide": [40, 90]}``)
# and applied on top of the mode's own definition; removing the entry resets the mode.

#: Lowest value the maximum may take: below this a PC becomes unusably slow.
RANGE_FLOOR = 20


def range_bounds(behavior: str) -> tuple[int, int, int]:
    """``(lowest minimum, lowest maximum, highest maximum)`` for a mode *behavior*."""
    if behavior == "fixed":
        return 0, RANGE_FLOOR, 100
    return RANGE_FLOOR, RANGE_FLOOR, 100


def mode_range(mode: Mode) -> tuple[int, int]:
    """The mode's current CPU range (see the comment above)."""
    if mode.behavior == "fixed":
        return mode.high.min_cpu, mode.high.max_cpu
    return mode.low.max_cpu, mode.high.max_cpu


def clamp_range(behavior: str, lo: Any, hi: Any) -> tuple[int, int]:
    """*lo*/*hi* forced into the allowed bounds, with ``lo <= hi`` (raises ModeError for non-numbers)."""
    try:
        lo_i, hi_i = int(round(float(lo))), int(round(float(hi)))
    except (TypeError, ValueError) as exc:
        raise ModeError("A CPU range needs two numbers") from exc
    lo_min, hi_min, top = range_bounds(behavior)
    hi_i = max(hi_min, min(top, hi_i))
    lo_i = max(lo_min, min(hi_i, lo_i))
    return lo_i, hi_i


def with_range(mode: Mode, lo: Any, hi: Any) -> Mode:
    """*mode* with its CPU range set to *lo*–*hi* (clamped; everything else unchanged)."""
    lo_i, hi_i = clamp_range(mode.behavior, lo, hi)
    if mode.behavior == "fixed":
        high = replace(mode.high, max_cpu=hi_i, min_cpu=lo_i)
        return replace(mode, low=high, high=high)
    high = replace(mode.high, max_cpu=hi_i, min_cpu=min(mode.high.min_cpu, lo_i))
    low = replace(mode.low, max_cpu=lo_i, min_cpu=min(mode.low.min_cpu, lo_i))
    return replace(mode, low=low, high=high)


def ranges_from_settings(raw: Any) -> dict[str, tuple[int, int]]:
    """Valid ``{key: (lo, hi)}`` entries from ``settings.mode_ranges`` (others skipped)."""
    out: dict[str, tuple[int, int]] = {}
    if not isinstance(raw, dict):
        return out
    for key, value in raw.items():
        if not isinstance(key, str) or not isinstance(value, (list, tuple)) or len(value) != 2:
            continue
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value):
            continue
        out[key] = (int(round(value[0])), int(round(value[1])))
    return out


def apply_ranges(modes: list[Mode], ranges: Any) -> list[Mode]:
    """*modes* with the user's CPU ranges (``settings.mode_ranges``) applied."""
    wanted = ranges_from_settings(ranges)
    if not wanted:
        return list(modes)
    return [with_range(m, *wanted[m.key]) if m.key in wanted else m for m in modes]


def all_modes(custom: list[dict[str, Any]] | None = None, ranges: Any = None) -> list[Mode]:
    """Built-in modes, then the valid custom modes from settings (invalid ones skipped), with the
    user's CPU ranges (*ranges*, ``settings.mode_ranges``) applied."""
    return apply_ranges(_all_base_modes(custom), ranges)


def _all_base_modes(custom: list[dict[str, Any]] | None = None) -> list[Mode]:
    out = list(BUILTIN_MODES)
    seen = set(BUILTIN_KEYS)
    for data in custom or []:
        try:
            mode = mode_from_dict(data)
        except ModeError:
            continue
        if mode.key in seen:
            continue
        seen.add(mode.key)
        out.append(mode)
    return out
