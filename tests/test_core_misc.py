"""Hotkey parsing, app rules and analytics (pure logic)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from pc_cooler.core import analytics, hotkeys, rules
from pc_cooler.core.analytics import MinuteRow, SwitchRow

# ============================================================================ hotkeys


@pytest.mark.parametrize(
    ("text", "canonical"),
    [
        ("Ctrl+Alt+Shift+C", "Ctrl+Alt+Shift+C"),
        ("shift + alt + ctrl + c", "Ctrl+Alt+Shift+C"),
        ("Win+F5", "Win+F5"),
        ("Control+Num7", "Ctrl+Num7"),
        ("F13", "F13"),
        ("Alt+pagedown", "Alt+PageDown"),
    ],
)
def test_parse_canonicalizes(text: str, canonical: str) -> None:
    assert hotkeys.parse(text).text == canonical


def test_parse_flags_and_vk() -> None:
    hk = hotkeys.parse("Ctrl+Alt+Shift+1")
    assert hk.modifiers == hotkeys.MOD_CONTROL | hotkeys.MOD_ALT | hotkeys.MOD_SHIFT
    assert hk.vk == ord("1")


@pytest.mark.parametrize(
    "text",
    ["", "Ctrl+", "Ctrl+Alt", "Shift+C", "C", "Ctrl+Ctrl+C", "Ctrl+A+B", "Ctrl+Banana"],
)
def test_parse_rejects(text: str) -> None:
    with pytest.raises(hotkeys.HotkeyError):
        hotkeys.parse(text)


def test_defaults_and_conflicts() -> None:
    d = hotkeys.DEFAULT_HOTKEYS
    assert d["cycle"] == "Ctrl+Alt+Shift+C"
    assert [d[f"mode:{k}"] for k in ("arctic", "focus", "glide", "turbo", "auto")] == [
        f"Ctrl+Alt+Shift+{n}" for n in range(1, 6)
    ]
    assert hotkeys.find_conflicts(d) == {}
    clash = {**d, "mode:turbo": "shift+ctrl+alt+c"}
    assert hotkeys.find_conflicts(clash) == {"Ctrl+Alt+Shift+C": ["cycle", "mode:turbo"]}


def test_action_helpers() -> None:
    assert hotkeys.mode_action("glide") == "mode:glide"
    assert hotkeys.action_mode("mode:glide") == "glide"
    assert hotkeys.action_mode("cycle") is None
    assert hotkeys.action_label("cycle") == "Cycle modes"
    assert hotkeys.action_label("mode:turbo", {"turbo": "Turbo"}) == "Switch to Turbo"
    assert hotkeys.action_label("mode:custom-late-night") == "Switch to Late Night"


# ============================================================================ rules


def test_normalize_and_validate_exe() -> None:
    assert rules.normalize_exe(r'"C:\Games\Doom.EXE"') == "doom.exe"
    assert rules.normalize_exe("steam") == "steam.exe"
    assert rules.validate_exe("") is not None
    assert rules.validate_exe("game.exe") is None
    assert rules.validate_exe("bad|name") is not None


def test_rules_from_settings_skips_invalid() -> None:
    raw = [
        {"exe": "Game", "mode": "turbo"},
        {"exe": "", "mode": "turbo"},
        {"exe": "x.exe", "mode": "turbo", "trigger": "sometimes"},
        "junk",
        {"exe": "word.exe", "mode": "focus", "trigger": "foreground", "enabled": False},
    ]
    parsed = rules.rules_from_settings(raw)
    assert [r.exe for r in parsed] == ["game.exe", "word.exe"]
    assert parsed[1].to_dict() == {"exe": "word.exe", "mode": "focus", "trigger": "foreground", "enabled": False}


def test_match_order_and_triggers() -> None:
    rs = [
        rules.Rule("word.exe", "focus", "foreground"),
        rules.Rule("game.exe", "turbo"),
        rules.Rule("off.exe", "arctic", enabled=False),
        rules.Rule("ghost.exe", "custom-gone"),
    ]
    known = ["arctic", "focus", "turbo"]
    assert rules.match(rs, ["GAME.EXE"], None, known_modes=known) == rules.RuleMatch("turbo", "game.exe", "running")
    m = rules.match(rs, ["game.exe"], "Word.exe", known_modes=known)
    assert m == rules.RuleMatch("focus", "word.exe", "foreground")
    assert m.reason == "word.exe is in front"
    assert rules.match(rs, ["off.exe", "ghost.exe"], None, known_modes=known) is None
    fs = rules.match(rs, [], "player.exe", fullscreen=True, fullscreen_mode="turbo", known_modes=known)
    assert fs is not None and fs.trigger == "fullscreen" and fs.reason == "full-screen app"
    assert rules.match(rs, [], None, fullscreen=True, fullscreen_mode=None) is None


# ============================================================================ analytics


def _row(local: str, mode: str, *, seconds: float = 60, cool: float = 0, cap: float = 100, load: float = 20,
         temp: float | None = None, tmax: float | None = None) -> MinuteRow:
    dt = datetime.strptime(local, "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc)
    return MinuteRow(ts=int(dt.timestamp()), local=local, mode=mode, seconds=seconds, cool_seconds=cool,
                     cap_avg=cap, load_avg=load, temp_avg=temp, temp_max=tmax)


ROWS = [
    _row("2026-11-18T09:00", "arctic", cool=60, cap=55, load=5, temp=50, tmax=52),
    _row("2026-11-18T09:01", "arctic", cool=60, cap=55, load=7, temp=52, tmax=53),
    _row("2026-11-18T09:02", "turbo", cap=100, load=80, temp=80, tmax=88),
    _row("2026-11-18T10:00", "glide", seconds=30, cool=30, cap=70, load=30),
]


def test_summarize() -> None:
    switches = [SwitchRow(0, "2026-11-18T09:02:00", "arctic", "turbo", "hotkey")]
    s = analytics.summarize(ROWS, switches)
    assert s.tracked_s == 210 and s.cool_s == 150
    assert s.cool_share == pytest.approx(150 / 210)
    assert s.top_mode == "arctic"
    assert s.max_temp == 88
    assert s.avg_temp == pytest.approx((50 + 52 + 80) / 3)
    assert s.temp_minutes == 3
    assert s.switches == 1
    empty = analytics.summarize([])
    assert empty.cool_share is None and empty.avg_temp is None and empty.top_mode is None


def test_time_by_mode_and_stacked() -> None:
    assert list(analytics.time_by_mode(ROWS).items()) == [("arctic", 120), ("turbo", 60), ("glide", 30)]
    start = datetime(2026, 11, 18, 9, 0)
    st = analytics.stacked_by_bucket(ROWS, start, datetime(2026, 11, 18, 10, 30), hourly=True)
    assert st.labels == ["09:00", "10:00"]
    assert st.values[0] == {"arctic": 120, "turbo": 60}
    assert st.total(1) == 30
    days = analytics.stacked_by_bucket(ROWS, datetime(2026, 11, 17), datetime(2026, 11, 18, 23), hourly=False)
    assert days.labels == ["17 Nov", "18 Nov"] and days.total(0) == 0


def test_series_buckets() -> None:
    start = datetime(2026, 11, 18, 9, 0)
    pts = analytics.series(ROWS, start, datetime(2026, 11, 18, 10, 0), timedelta(minutes=30))
    assert len(pts) == 3
    assert pts[0].cap == pytest.approx((55 + 55 + 100) / 3)
    assert pts[1].cap is None  # a gap stays a gap
    assert pts[2].temp is None
    with pytest.raises(ValueError):
        analytics.series(ROWS, start, start, timedelta(0))


def test_temps_by_mode_needs_enough_readings() -> None:
    assert analytics.temps_by_mode(ROWS, min_minutes=5) == []
    temps = analytics.temps_by_mode(ROWS, min_minutes=1)
    assert [t.mode for t in temps] == ["arctic", "turbo"]
    coolest, hottest, diff = analytics.coolest_vs_hottest(temps)  # type: ignore[misc]
    assert coolest.mode == "arctic" and hottest.peak == 88 and diff == pytest.approx(29)
    assert analytics.coolest_vs_hottest(temps[:1]) is None


def test_range_start_and_formatting() -> None:
    now = datetime(2026, 11, 18, 16, 40, 12)
    assert analytics.range_start(now, "24h") == datetime(2026, 11, 17, 16, 41)
    assert analytics.range_start(now, "7d") == datetime(2026, 11, 12)
    assert analytics.range_start(now, "30d") == datetime(2026, 10, 20)
    assert analytics.fmt_minutes(0) == "0m"
    assert analytics.fmt_minutes(42 * 60) == "42m"
    assert analytics.fmt_minutes(185 * 60) == "3h 05m"
    assert analytics.fmt_minutes(27 * 3600) == "27h"
    assert analytics.nice_ticks(40 * 60) == [0, 900, 1800, 2700]
    assert analytics.nice_ticks(50 * 60) == [0, 1800, 3600, 5400]
