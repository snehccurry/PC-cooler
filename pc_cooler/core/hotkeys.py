"""Global hotkey definitions: actions, defaults and the ``"Ctrl+Alt+Shift+1"`` text format.

Pure Python. The Windows registration lives in :mod:`pc_cooler.platform.hotkeys`; this module
only knows how to parse, validate and format combinations, and maps them to Win32 modifier flags
and virtual-key codes.

The defaults use **Ctrl+Alt+Shift**. Plain Ctrl+Alt+<key> is avoided on purpose: on many
keyboard layouts Ctrl+Alt is the same as AltGr, which types characters such as ``@``, ``{`` or
``€``, and a global hotkey would swallow them.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "MOD_ALT",
    "MOD_CONTROL",
    "MOD_SHIFT",
    "MOD_WIN",
    "MOD_NOREPEAT",
    "CYCLE_ACTION",
    "NEXT_ACTION",
    "PAUSE_ACTION",
    "DEFAULT_HOTKEYS",
    "Hotkey",
    "HotkeyError",
    "parse",
    "format_hotkey",
    "mode_action",
    "action_mode",
    "action_label",
    "find_conflicts",
]

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

#: Action ids. Mode hotkeys are ``"mode:<key>"``.
CYCLE_ACTION = "cycle"
NEXT_ACTION = CYCLE_ACTION
PAUSE_ACTION = "pause"

DEFAULT_HOTKEYS: dict[str, str] = {
    CYCLE_ACTION: "Ctrl+Alt+Shift+C",
    "mode:arctic": "Ctrl+Alt+Shift+1",
    "mode:focus": "Ctrl+Alt+Shift+2",
    "mode:glide": "Ctrl+Alt+Shift+3",
    "mode:turbo": "Ctrl+Alt+Shift+4",
    "mode:auto": "Ctrl+Alt+Shift+5",
    PAUSE_ACTION: "",
}

_MODIFIERS: dict[str, int] = {
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "alt": MOD_ALT,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
    "meta": MOD_WIN,
    "super": MOD_WIN,
}
_MOD_ORDER: tuple[tuple[int, str], ...] = ((MOD_CONTROL, "Ctrl"), (MOD_ALT, "Alt"), (MOD_SHIFT, "Shift"), (MOD_WIN, "Win"))

_NAMED_KEYS: dict[str, tuple[int, str]] = {
    "space": (0x20, "Space"),
    "pageup": (0x21, "PageUp"),
    "pagedown": (0x22, "PageDown"),
    "end": (0x23, "End"),
    "home": (0x24, "Home"),
    "left": (0x25, "Left"),
    "up": (0x26, "Up"),
    "right": (0x27, "Right"),
    "down": (0x28, "Down"),
    "insert": (0x2D, "Insert"),
    "ins": (0x2D, "Insert"),
    "delete": (0x2E, "Delete"),
    "del": (0x2E, "Delete"),
    "pause": (0x13, "Pause"),
    "scrolllock": (0x91, "ScrollLock"),
    "num0": (0x60, "Num0"),
    "num1": (0x61, "Num1"),
    "num2": (0x62, "Num2"),
    "num3": (0x63, "Num3"),
    "num4": (0x64, "Num4"),
    "num5": (0x65, "Num5"),
    "num6": (0x66, "Num6"),
    "num7": (0x67, "Num7"),
    "num8": (0x68, "Num8"),
    "num9": (0x69, "Num9"),
}


class HotkeyError(ValueError):
    """The text is not a usable hotkey (message is user-facing)."""


@dataclass(frozen=True)
class Hotkey:
    """A parsed combination: Win32 modifier flags + virtual-key code + canonical text."""

    modifiers: int
    vk: int
    text: str


def _key(token: str) -> tuple[int, str]:
    t = token.strip()
    low = t.lower()
    if len(t) == 1 and ("a" <= low <= "z" or "0" <= low <= "9"):
        return ord(t.upper()), t.upper()
    if low.startswith("f") and low[1:].isdigit():
        n = int(low[1:])
        if 1 <= n <= 24:
            return 0x6F + n, f"F{n}"
    if low in _NAMED_KEYS:
        return _NAMED_KEYS[low]
    raise HotkeyError(f"Unknown key “{t}”")


def parse(text: str) -> Hotkey:
    """Parse ``"Ctrl+Alt+Shift+1"`` (case and order of modifiers don't matter).

    A hotkey needs at least one of Ctrl, Alt or Win plus exactly one non-modifier key, except
    F13–F24 which may be used alone. Raises :class:`HotkeyError`.
    """
    raw = (text or "").strip()
    if not raw:
        raise HotkeyError("No keys")
    parts = [p for p in raw.replace(" ", "").split("+")]
    if any(p == "" for p in parts):
        raise HotkeyError("Incomplete combination")
    mods = 0
    key: tuple[int, str] | None = None
    for part in parts:
        flag = _MODIFIERS.get(part.lower())
        if flag is not None:
            if mods & flag:
                raise HotkeyError(f"{part} appears twice")
            mods |= flag
            continue
        if key is not None:
            raise HotkeyError("Use only one key besides Ctrl, Alt, Shift and Win")
        key = _key(part)
    if key is None:
        raise HotkeyError("Add a key, e.g. Ctrl+Alt+Shift+1")
    vk, name = key
    high_f = 0x7C <= vk <= 0x87  # F13–F24
    if not (mods & (MOD_CONTROL | MOD_ALT | MOD_WIN)) and not high_f:
        raise HotkeyError("Include Ctrl, Alt or Win so normal typing isn't blocked")
    return Hotkey(mods, vk, format_hotkey(mods, name))


def format_hotkey(modifiers: int, key_name: str) -> str:
    """Canonical text: modifiers in the order Ctrl, Alt, Shift, Win, then the key."""
    names = [label for flag, label in _MOD_ORDER if modifiers & flag]
    return "+".join([*names, key_name])


def mode_action(mode_key: str) -> str:
    """The action id that switches to *mode_key*."""
    return f"mode:{mode_key}"


def action_mode(action: str) -> str | None:
    """The mode key of a ``"mode:<key>"`` action, else None."""
    return action[5:] if action.startswith("mode:") else None


def action_label(action: str, mode_names: dict[str, str] | None = None) -> str:
    """Human label for an action ("Cycle modes", "Switch to Turbo", …)."""
    if action == CYCLE_ACTION:
        return "Cycle modes"
    if action == PAUSE_ACTION:
        return "Pause / resume control"
    key = action_mode(action)
    if key is not None:
        name = (mode_names or {}).get(key, key.replace("custom-", "").replace("-", " ").title())
        return f"Switch to {name}"
    return action


def find_conflicts(bindings: dict[str, str]) -> dict[str, list[str]]:
    """Canonical hotkey text → actions, for every combination bound to more than one action.

    Empty and unparsable bindings are ignored.
    """
    seen: dict[str, list[str]] = {}
    for action, text in bindings.items():
        if not text:
            continue
        try:
            hk = parse(text)
        except HotkeyError:
            continue
        seen.setdefault(hk.text, []).append(action)
    return {text: actions for text, actions in seen.items() if len(actions) > 1}
