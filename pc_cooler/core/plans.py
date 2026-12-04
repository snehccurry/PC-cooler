"""Plans: share modes (and the automatic game settings) as a file or a short text code.

A **plan** is a small JSON document::

    {"format": "pccooler-plan", "version": 1, "kind": "mode" | "all", "name": "Library",
     "modes": [<mode>, ...],            # complete mode definitions, CPU range already applied
     "automatic": {...},                # "all" only: automatic game mode settings
     "rules": [...]}                    # "all" only: app rules

Each mode is :meth:`Mode.to_dict` output plus ``"based_on"`` for a built-in mode (whose key it
keeps). Two ways to move one around:

* a ``.pccplan`` file (the JSON above, indented), and
* a **share code**: ``PCC1:`` followed by the compact JSON, zlib-compressed and base64url
  encoded without padding. Paste it anywhere (chat, forum); whitespace and line breaks added on
  the way are ignored.

:func:`parse_plan` accepts either, validates everything (unknown format or a newer version,
broken codes, out-of-range numbers are clamped, unknown fields dropped) and raises
:class:`PlanError` with a friendly message. :func:`plan_changes` computes, without touching
anything, what importing would change (the preview) and the settings to write, for the two
ways to import: **as new modes** or **overwriting** the modes with the same key.

Pure Python: no Qt, no files.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import zlib
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from pc_cooler.core.games import clean_exe_list
from pc_cooler.core.modes import (
    BEHAVIORS,
    BUILTIN_KEYS,
    MODE_COLORS,
    MODE_ICONS,
    Mode,
    ModeError,
    builtin,
    clamp_range,
    mode_from_dict,
    mode_range,
    new_custom_key,
    with_range,
)
from pc_cooler.core.rules import rules_from_settings

__all__ = [
    "FORMAT",
    "VERSION",
    "CODE_PREFIX",
    "FILE_SUFFIX",
    "PlanError",
    "Plan",
    "Change",
    "ImportResult",
    "mode_plan",
    "full_plan",
    "to_json",
    "to_code",
    "parse_plan",
    "plan_changes",
]

FORMAT = "pccooler-plan"
VERSION = 1
CODE_PREFIX = "PCC1:"
FILE_SUFFIX = ".pccplan"
MAX_TEXT = 256 * 1024
MAX_MODES = 40

#: Tuning values a plan may carry, with their allowed ranges.
_TUNING_LIMITS: dict[str, tuple[float, float]] = {
    "low_load": (0.0, 95.0),
    "high_load": (5.0, 100.0),
    "game_floor": (0.0, 1.0),
    "active_window_s": (0.5, 600.0),
    "hold_s": (0.0, 3600.0),
    "busy_load": (5.0, 100.0),
}
_AUTOMATIC_KEYS = ("auto_game", "game_mode", "game_list", "game_excludes", "game_fullscreen")
_CODE_RE = re.compile(r"PCC(\d+):", re.IGNORECASE)


class PlanError(ValueError):
    """The text is not a usable plan (message is user-facing)."""


@dataclass(frozen=True)
class Plan:
    """A parsed, validated plan."""

    name: str
    kind: str
    modes: tuple[Mode, ...]
    based_on: dict[str, str] = field(default_factory=dict)
    automatic: dict[str, Any] | None = None
    rules: tuple[dict[str, Any], ...] | None = None


@dataclass(frozen=True)
class Change:
    """One line of the import preview."""

    kind: str  # "add", "replace", "range", "settings", "skip"
    text: str


@dataclass(frozen=True)
class ImportResult:
    """What importing a plan would do: the preview lines and the settings to write."""

    changes: tuple[Change, ...]
    updates: dict[str, Any]
    added_keys: tuple[str, ...]


# =========================================================================== export


def _mode_entry(mode: Mode) -> dict[str, Any]:
    data = mode.to_dict()
    if mode.builtin:
        data["based_on"] = mode.key
    return data


def _doc(kind: str, name: str, modes: Iterable[Mode], extra: dict[str, Any] | None = None, app_version: str = "") -> dict[str, Any]:
    doc: dict[str, Any] = {"format": FORMAT, "version": VERSION, "kind": kind, "name": name[:60]}
    if app_version:
        doc["app"] = f"PC Cooler {app_version}"
    doc["modes"] = [_mode_entry(m) for m in modes]
    if extra:
        doc.update(extra)
    return doc


def mode_plan(mode: Mode, app_version: str = "") -> dict[str, Any]:
    """A plan with one mode (as it is now, CPU range included)."""
    return _doc("mode", mode.name, [mode], app_version=app_version)


def full_plan(modes: Iterable[Mode], base: dict[str, Mode], settings: dict[str, Any], name: str = "My PC Cooler setup",
              app_version: str = "") -> dict[str, Any]:
    """Every custom mode, every built-in mode whose CPU range was changed, the automatic game
    settings and the app rules. *base* maps keys to the modes without the user's ranges."""
    chosen = []
    for m in modes:
        if not m.builtin:
            chosen.append(m)
        elif m.key in base and mode_range(base[m.key]) != mode_range(m):
            chosen.append(m)
    automatic = {k: settings.get(k) for k in _AUTOMATIC_KEYS if k in settings}
    rules = [dict(r) for r in settings.get("rules", [])]
    return _doc("all", name, chosen, {"automatic": automatic, "rules": rules}, app_version)


def to_json(doc: dict[str, Any]) -> str:
    """The plan as an indented ``.pccplan`` file."""
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


def to_code(doc: dict[str, Any]) -> str:
    """The plan as a share code: ``PCC1:`` + base64url(zlib(compact JSON)), no padding."""
    slim = {k: v for k, v in doc.items() if k != "app"}
    raw = json.dumps(slim, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    packed = base64.urlsafe_b64encode(zlib.compress(raw, 9)).decode("ascii").rstrip("=")
    return CODE_PREFIX + packed


# =========================================================================== import


def _decode_code(text: str) -> Any:
    m = _CODE_RE.search(text)
    assert m is not None
    version = int(m.group(1))
    if version > VERSION:
        raise PlanError(f"This code was made by a newer PC Cooler (format {version}). Update PC Cooler to import it.")
    body = re.sub(r"\s+", "", text[m.end():])
    body = body.rstrip(".,;)]}'\"")
    if not body or not re.fullmatch(r"[A-Za-z0-9_\-]+=*", body):
        raise PlanError("This code is incomplete or has extra characters in it. Copy the whole code again.")
    try:
        packed = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
        inflater = zlib.decompressobj()
        raw = inflater.decompress(packed, MAX_TEXT)
        if inflater.unconsumed_tail:
            raise PlanError("This code is too large to be a PC Cooler plan.")
        if not inflater.eof:
            raise PlanError("This code is cut off. Copy the whole code again.")
    except (binascii.Error, zlib.error, ValueError) as exc:
        if isinstance(exc, PlanError):
            raise
        raise PlanError("This code is damaged (a character may be missing). Copy the whole code again.") from exc
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise PlanError("This code is damaged. Copy the whole code again.") from exc


def _clean_mode(data: Any, index: int) -> tuple[Mode, str | None]:
    if not isinstance(data, dict):
        raise PlanError(f"Mode {index + 1} in this plan is not readable.")
    behavior = str(data.get("behavior", "fixed"))
    if behavior not in BEHAVIORS:
        raise PlanError(f"Mode {index + 1} has an unknown behavior ({behavior!r}).")
    name = str(data.get("name") or "").strip()[:24] or f"Shared mode {index + 1}"
    based_on = data.get("based_on")
    based_on = based_on if isinstance(based_on, str) and based_on in BUILTIN_KEYS else None
    tuning_raw = data.get("tuning") if isinstance(data.get("tuning"), dict) else {}
    tuning: dict[str, float] = {}
    for k, (lo, hi) in _TUNING_LIMITS.items():
        v = tuning_raw.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            tuning[k] = max(lo, min(hi, float(v)))
    key = str(data.get("key") or "")
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,39}", key) or (key in BUILTIN_KEYS and based_on != key):
        key = new_custom_key(name, set())
    color = str(data.get("color") or "")
    clean: dict[str, Any] = {
        "key": key,
        "name": name,
        "tagline": str(data.get("tagline") or "")[:60],
        "behavior": behavior,
        "low": data.get("low") if isinstance(data.get("low"), dict) else None,
        "high": data.get("high") if isinstance(data.get("high"), dict) else None,
        "icon": data.get("icon") if data.get("icon") in MODE_ICONS else "snowflake",
        "color": color if re.fullmatch(r"#[0-9A-Fa-f]{6}", color) else MODE_COLORS[0],
        "battery_max": data.get("battery_max", 100),
        "description": str(data.get("description") or "")[:400],
        "use_for": str(data.get("use_for") or "")[:120],
        "in_cycle": bool(data.get("in_cycle", True)),
        "brightness": data.get("brightness") if isinstance(data.get("brightness"), (int, float)) else None,
        "tuning": tuning,
    }
    for side in ("low", "high"):
        prof = clean[side]
        if prof is not None:
            clean[side] = {k: prof[k] for k in ("max_cpu", "min_cpu", "boost", "cooling", "epp")
                           if k in prof and (isinstance(prof[k], (int, float, str)) and not isinstance(prof[k], bool))}
    for num in ("battery_max",):
        if not isinstance(clean[num], (int, float)) or isinstance(clean[num], bool):
            clean[num] = 100
    try:
        mode = mode_from_dict(clean)
    except (ModeError, TypeError, ValueError) as exc:
        raise PlanError(f"{name}: {exc}") from exc
    # Keep the limits sane after clamping: the CPU range rules apply here too.
    lo, hi = mode_range(mode)
    c_lo, c_hi = clamp_range(mode.behavior, lo, hi)
    if (c_lo, c_hi) != (lo, hi):
        mode = with_range(mode, c_lo, c_hi)
    return mode, based_on


def _clean_automatic(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    out: dict[str, Any] = {}
    for key in ("auto_game", "game_fullscreen"):
        if isinstance(raw.get(key), bool):
            out[key] = raw[key]
    mode = raw.get("game_mode")
    if isinstance(mode, str) and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,39}", mode):
        out["game_mode"] = mode
    for key in ("game_list", "game_excludes"):
        if isinstance(raw.get(key), list):
            out[key] = [x for x in clean_exe_list(str(v) for v in raw[key] if isinstance(v, str)) if len(x) <= 120][:300]
    return out or None


def parse_plan(text: str | bytes) -> Plan:
    """A share code or ``.pccplan`` file → :class:`Plan` (raises :class:`PlanError`)."""
    if isinstance(text, bytes):
        try:
            text = text.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise PlanError("This file isn't a PC Cooler plan (it isn't text).") from exc
    text = (text or "").strip()
    if not text:
        raise PlanError("Paste a share code (it starts with PCC1:) or open a .pccplan file.")
    if len(text) > MAX_TEXT:
        raise PlanError("That's too much text to be a PC Cooler plan.")
    if _CODE_RE.search(text) and not text.startswith("{"):
        doc = _decode_code(text)
    else:
        try:
            doc = json.loads(text)
        except ValueError as exc:
            raise PlanError("That isn't a share code or a plan file. Share codes start with PCC1:.") from exc
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise PlanError("That isn't a PC Cooler plan.")
    version = doc.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise PlanError("This plan has no valid version number.")
    if version > VERSION:
        raise PlanError(f"This plan was made by a newer PC Cooler (format {version}). Update PC Cooler to import it.")
    raw_modes = doc.get("modes")
    if not isinstance(raw_modes, list):
        raise PlanError("This plan has no modes in it.")
    if len(raw_modes) > MAX_MODES:
        raise PlanError(f"This plan has {len(raw_modes)} modes; at most {MAX_MODES} can be imported at once.")
    modes: list[Mode] = []
    based: dict[str, str] = {}
    for i, raw in enumerate(raw_modes):
        mode, based_on = _clean_mode(raw, i)
        if any(m.key == mode.key for m in modes):
            mode = mode.with_changes(key=new_custom_key(mode.name, {m.key for m in modes}))
        if based_on is not None:
            based[mode.key] = based_on
        modes.append(mode)
    kind = "all" if doc.get("kind") == "all" else "mode"
    automatic = _clean_automatic(doc.get("automatic")) if kind == "all" else None
    rules = None
    if kind == "all" and isinstance(doc.get("rules"), list):
        rules = tuple(r.to_dict() for r in rules_from_settings(doc["rules"][:200]))
    if not modes and automatic is None and not rules:
        raise PlanError("This plan is empty.")
    name = str(doc.get("name") or (modes[0].name if modes else "Shared plan")).strip()[:60]
    return Plan(name=name, kind=kind, modes=tuple(modes), based_on=based, automatic=automatic, rules=rules)


# =========================================================================== preview + apply


def _unique_name(name: str, taken: set[str]) -> str:
    if name.lower() not in taken:
        return name
    n = 2
    while True:
        suffix = f" {n}"
        candidate = name[: 24 - len(suffix)] + suffix
        if candidate.lower() not in taken:
            return candidate
        n += 1


def _describe(mode: Mode) -> str:
    lo, hi = mode_range(mode)
    return f"{mode.behavior.capitalize()}, CPU {lo}–{hi}%"


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


def plan_changes(plan: Plan, how: str, settings: dict[str, Any], current: dict[str, Mode]) -> ImportResult:
    """Preview and settings updates for importing *plan* (*how*: ``"new"`` or ``"overwrite"``).

    *settings* holds at least ``custom_modes``, ``mode_ranges``, ``cycle``, ``rules`` and the
    automatic game keys; *current* maps every existing mode key to its mode (ranges applied).
    """
    if how not in ("new", "overwrite"):
        raise ValueError(how)
    custom = [dict(d) for d in settings.get("custom_modes", [])]
    ranges = {k: list(v) for k, v in dict(settings.get("mode_ranges", {})).items()}
    cycle = list(settings.get("cycle", []))
    taken_keys = set(current) | {str(d.get("key")) for d in custom}
    taken_names = {m.name.lower() for m in current.values()}
    changes: list[Change] = []
    added: list[str] = []
    key_map: dict[str, str] = {}

    for mode in plan.modes:
        base_key = plan.based_on.get(mode.key)
        if how == "overwrite" and base_key is not None and base_key in current:
            # Built-in modes can't be replaced; their CPU range can.
            before = mode_range(current[base_key])
            lo, hi = clamp_range(builtin(base_key).behavior, *mode_range(mode))
            if mode.behavior == builtin(base_key).behavior:
                default = mode_range(builtin(base_key))
                if (lo, hi) == default:
                    ranges.pop(base_key, None)
                else:
                    ranges[base_key] = [lo, hi]
                key_map[mode.key] = base_key
                text = (f"{current[base_key].name}: CPU range {before[0]}–{before[1]}% → {lo}–{hi}%"
                        if before != (lo, hi) else f"{current[base_key].name}: CPU range {lo}–{hi}% (no change)")
                changes.append(Change("range", text))
                continue
        existing = next((d for d in custom if d.get("key") == mode.key), None)
        if how == "overwrite" and existing is not None:
            old_name = str(existing.get("name", mode.key))
            name_taken = {n for n in taken_names if n != old_name.lower()}
            new_mode = mode.with_changes(builtin=False, name=_unique_name(mode.name, name_taken))
            custom = [new_mode.to_dict() if d.get("key") == mode.key else d for d in custom]
            ranges.pop(mode.key, None)
            taken_names.discard(old_name.lower())
            taken_names.add(new_mode.name.lower())
            key_map[mode.key] = mode.key
            changes.append(Change("replace", f"Replace {old_name} with {new_mode.name} ({_describe(new_mode)})"))
            continue
        # add as a new custom mode
        name = _unique_name(mode.name, taken_names)
        key = new_custom_key(name, taken_keys)
        new_mode = mode.with_changes(key=key, name=name, builtin=False)
        custom.append(new_mode.to_dict())
        taken_keys.add(key)
        taken_names.add(name.lower())
        key_map[mode.key] = key
        added.append(key)
        if new_mode.in_cycle and key not in cycle:
            cycle.append(key)
        renamed = "" if name == mode.name else f", renamed from {mode.name}"
        changes.append(Change("add", f"New mode: {name} ({_describe(new_mode)}){renamed}"))

    updates: dict[str, Any] = {"custom_modes": custom, "mode_ranges": ranges, "cycle": cycle}
    known = set(current) | {str(d.get("key")) for d in custom}

    if plan.automatic:
        auto = dict(plan.automatic)
        if "game_mode" in auto:
            target = key_map.get(auto["game_mode"], auto["game_mode"])
            if target in known:
                auto["game_mode"] = target
            else:
                auto.pop("game_mode")
        if how == "new":
            # Merge: keep your switches, add their game lists.
            for k in ("game_list", "game_excludes"):
                if k in auto:
                    auto[k] = clean_exe_list([*settings.get(k, []), *auto[k]])
            kept = [k for k in auto if k not in ("game_list", "game_excludes") and settings.get(k) != auto[k]]
            auto = {k: v for k, v in auto.items() if k in ("game_list", "game_excludes")}
            if kept:
                changes.append(Change("skip", "Automatic game mode: your own switches stay as they are "
                                              "(choose Overwrite to take the plan's)"))
        for k, v in auto.items():
            if settings.get(k) != v:
                updates[k] = v
        if updates.keys() & set(_AUTOMATIC_KEYS):
            parts = []
            if "auto_game" in updates:
                parts.append("turned " + ("on" if updates["auto_game"] else "off"))
            if "game_mode" in updates:
                names = {**{k: m.name for k, m in current.items()}, **{str(d.get("key")): str(d.get("name")) for d in custom}}
                parts.append(f"games use {names.get(updates['game_mode'], updates['game_mode'])}")
            for k, noun in (("game_list", "game"), ("game_excludes", "excluded program")):
                if k not in updates:
                    continue
                if how == "new":
                    new_items = [x for x in updates[k] if x not in settings.get(k, [])]
                    parts.append(f"add {_count(len(new_items), noun)} ({', '.join(new_items[:3])}"
                                 f"{'…' if len(new_items) > 3 else ''})")
                else:
                    parts.append(f"{_count(len(updates[k]), noun)} listed")
            changes.append(Change("settings", "Automatic game mode: " + ", ".join(p for p in parts if p)))

    if plan.rules is not None:
        rules = []
        for r in plan.rules:
            r = dict(r)
            r["mode"] = key_map.get(r["mode"], r["mode"])
            if r["mode"] in known:
                rules.append(r)
        if how == "new":
            mine = [dict(r) for r in settings.get("rules", [])]
            have = {(str(r.get("exe")), str(r.get("trigger"))) for r in mine}
            extra = [r for r in rules if (r["exe"], r["trigger"]) not in have]
            dupes = [r["exe"] for r in rules if (r["exe"], r["trigger"]) in have]
            if dupes:
                changes.append(Change("skip", f"App rules: you already have a rule for {', '.join(dupes[:3])}"
                                              f"{'…' if len(dupes) > 3 else ''}; yours is kept"))
            if extra:
                updates["rules"] = mine + extra
                changes.append(Change("settings", f"App rules: add {len(extra)} ({', '.join(r['exe'] for r in extra[:3])}"
                                                  f"{'…' if len(extra) > 3 else ''})"))
        elif rules != list(settings.get("rules", [])):
            updates["rules"] = rules
            changes.append(Change("settings", f"App rules: replace yours with {len(rules)} rule{'s' if len(rules) != 1 else ''}"))

    # Drop updates that don't change anything.
    for k in ("custom_modes", "mode_ranges", "cycle"):
        if updates[k] == settings.get(k, [] if k != "mode_ranges" else {}):
            updates.pop(k)
    if not updates and not any("no change" in c.text for c in changes):
        changes.append(Change("skip", "Nothing to change: you already have all of this."))
    return ImportResult(tuple(changes), updates, tuple(added))
