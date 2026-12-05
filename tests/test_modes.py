"""Modes: built-ins, profiles, blending, (de)serialization and custom keys."""

from __future__ import annotations

import pytest

from pc_cooler.core.modes import (
    BUILTIN_KEYS,
    BUILTIN_MODES,
    DEFAULT_CYCLE,
    CpuProfile,
    Mode,
    ModeError,
    all_modes,
    blend,
    builtin,
    mode_from_dict,
    new_custom_key,
    validate_mode_dict,
)


def test_builtin_modes_are_the_documented_five() -> None:
    assert [m.name for m in BUILTIN_MODES] == ["Arctic", "Focus", "Glide", "Turbo", "Auto"]
    assert DEFAULT_CYCLE == ("arctic", "focus", "glide", "turbo", "auto")
    assert all(m.builtin for m in BUILTIN_MODES)
    assert {m.behavior for m in BUILTIN_MODES} == {"fixed", "glide", "auto"}


def test_builtin_modes_are_ordered_cool_to_fast() -> None:
    arctic, focus, turbo = builtin("arctic"), builtin("focus"), builtin("turbo")
    assert arctic.high.max_cpu < focus.high.max_cpu < turbo.high.max_cpu == 100
    assert arctic.high.boost == "off" and turbo.high.boost == "aggressive"
    assert arctic.high.is_cooling and not turbo.high.is_cooling
    glide = builtin("glide")
    assert glide.limit_range() == (50, 100)
    with pytest.raises(KeyError):
        builtin("nope")


def test_profile_clamps_and_validates() -> None:
    p = CpuProfile(max_cpu=150, min_cpu=-3, epp=400)
    assert (p.max_cpu, p.min_cpu, p.epp) == (100, 0, 100)
    assert CpuProfile(max_cpu=40, min_cpu=80).min_cpu == 40
    assert CpuProfile(max_cpu=1).max_cpu == 5
    with pytest.raises(ModeError):
        CpuProfile(boost="ludicrous")
    with pytest.raises(ModeError):
        CpuProfile(cooling="liquid")


def test_capped_for_battery() -> None:
    p = CpuProfile(max_cpu=100, min_cpu=60)
    capped = p.capped(45)
    assert capped.max_cpu == 45 and capped.min_cpu == 45
    assert p.capped(100) is p


def test_blend_interpolates_and_switches_discrete_settings_at_half() -> None:
    low = CpuProfile(max_cpu=50, min_cpu=5, boost="off", cooling="passive", epp=80)
    high = CpuProfile(max_cpu=100, min_cpu=5, boost="on", cooling="active", epp=20)
    assert blend(low, high, 0) == low
    assert blend(low, high, 1) == high
    mid = blend(low, high, 0.4)
    assert mid.max_cpu == 70 and mid.boost == "off" and mid.cooling == "passive" and mid.epp == 56
    assert blend(low, high, 0.5).boost == "on"
    assert blend(low, high, 7) == high


def test_profile_at_respects_battery_cap() -> None:
    glide = builtin("glide")
    assert glide.profile_at(1.0, on_ac=True).max_cpu == 100
    assert glide.profile_at(1.0, on_ac=False).max_cpu == glide.battery_max
    arctic = builtin("arctic")
    assert arctic.profile_at(0.0) == arctic.profile_at(1.0) == arctic.high


def test_mode_validation() -> None:
    p = CpuProfile()
    with pytest.raises(ModeError):
        Mode(key="Bad Key", name="x", tagline="", behavior="fixed", low=p, high=p)
    with pytest.raises(ModeError):
        Mode(key="ok", name="   ", tagline="", behavior="fixed", low=p, high=p)
    with pytest.raises(ModeError):
        Mode(key="ok", name="x" * 25, tagline="", behavior="fixed", low=p, high=p)
    with pytest.raises(ModeError):
        Mode(key="ok", name="x", tagline="", behavior="warp", low=p, high=p)
    with pytest.raises(ModeError):
        Mode(key="ok", name="x", tagline="", behavior="fixed", low=p, high=p, color="blue")
    with pytest.raises(ModeError):
        Mode(key="ok", name="x", tagline="", behavior="glide", low=CpuProfile(max_cpu=90), high=CpuProfile(max_cpu=60))
    fixed = Mode(key="ok", name="x", tagline="", behavior="fixed", low=CpuProfile(max_cpu=10), high=CpuProfile(max_cpu=60))
    assert fixed.low == fixed.high


def test_round_trip_through_dict() -> None:
    for mode in BUILTIN_MODES:
        again = mode_from_dict(mode.to_dict(), builtin_flag=True)
        assert again == mode


def test_validate_mode_dict_messages() -> None:
    assert validate_mode_dict(builtin("glide").to_dict()) is None
    assert "name" in (validate_mode_dict({"key": "custom-x", "name": ""}) or "")
    assert validate_mode_dict({"key": "custom-x", "name": "X", "high": {"boost": "nope"}})


def test_all_modes_skips_invalid_and_duplicate_customs() -> None:
    good = builtin("focus").with_changes(key="custom-library", name="Library", builtin=False).to_dict()
    clash = builtin("turbo").to_dict()  # same key as a built-in
    modes = all_modes([good, {"key": "custom-bad"}, clash, good])
    keys = [m.key for m in modes]
    assert keys == [*[m.key for m in BUILTIN_MODES], "custom-library"]


def test_new_custom_key_is_unique() -> None:
    assert new_custom_key("Late night!", set()) == "custom-late-night"
    assert new_custom_key("Late night", {"custom-late-night"}) == "custom-late-night-2"
    assert new_custom_key("???", set()) == "custom-mode"
    assert all(new_custom_key(k, set()) not in BUILTIN_KEYS for k in BUILTIN_KEYS)


def test_summaries() -> None:
    assert builtin("arctic").summary() == "CPU limit 55% · boost off"
    assert builtin("glide").summary() == "CPU 50–100% · follows the load"
    assert builtin("auto").summary() == "CPU 50–100% · follows you"
    assert builtin("glide").tune("low_load", 0) == 12.0
    assert builtin("arctic").tune("missing", 3.5) == 3.5
