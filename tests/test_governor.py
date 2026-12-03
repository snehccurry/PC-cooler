"""The governor: soft ramps, hysteresis, no flapping, thermal guard, write throttling."""

from __future__ import annotations

import pytest

from pc_cooler.core.governor import (
    SWITCHING,
    AutoController,
    FixedController,
    GlideController,
    Governor,
    ProfileRamp,
    RampRates,
    Signals,
    ThermalGuard,
    controller_for,
)
from pc_cooler.core.modes import CpuProfile, builtin


def run(gov: Governor, seconds: int, start: float = 0.0, **sig: object) -> list:
    out = []
    for i in range(seconds):
        out.append(gov.tick(Signals(t=start + i, **sig)))  # type: ignore[arg-type]
    return out


# ----------------------------------------------------------------------------- presets


def test_switching_presets() -> None:
    assert set(SWITCHING) == {"instant", "smooth", "gentle"}
    smooth = RampRates.preset("smooth")
    assert (smooth.up, smooth.down) == (25.0, 6.0)
    assert RampRates.preset("unknown") == smooth
    assert RampRates.preset("gentle").down < smooth.down


# ----------------------------------------------------------------------------- thermal guard


def test_thermal_guard_eases_and_recovers() -> None:
    g = ThermalGuard(limit_c=90, rate=0.1)
    assert g.update(None, 1) == 1.0 and not g.active
    for _ in range(5):
        g.update(95, 1)
    assert g.cap == pytest.approx(0.5) and g.active
    g.update(88, 5)  # inside the recovery margin: hold
    assert g.cap == pytest.approx(0.5)
    g.update(None, 5)  # unknown temperature: never guess
    assert g.cap == pytest.approx(0.5)
    g.update(80, 10)
    assert g.cap == 1.0 and not g.active


def test_thermal_guard_disabled() -> None:
    g = ThermalGuard(enabled=False, cap=0.2)
    assert g.update(120, 1) == 1.0


# ----------------------------------------------------------------------------- controllers


def test_fixed_controller_is_always_full() -> None:
    c = FixedController()
    assert c.update(Signals(t=0, load=0), 1) == 1.0


def test_glide_maps_load_to_level() -> None:
    c = GlideController(low_load=10, high_load=60, quantum=0.05)
    assert c.desired(5, False) == 0.0
    assert c.desired(35, False) == pytest.approx(0.5)
    assert c.desired(90, False) == 1.0
    assert c.desired(5, True) == pytest.approx(0.7)  # full-screen floor


def test_glide_rises_fast_and_falls_slowly() -> None:
    c = GlideController()
    c.update(Signals(t=0, load=5), 1)
    rise = [c.update(Signals(t=t, load=90), 1) for t in range(1, 5)]
    assert rise[-1] == 1.0, rise  # reached the top within a few seconds
    fall = [c.update(Signals(t=t, load=5), 1) for t in range(5, 15)]
    # Falling is gradual: still above the bottom after several seconds of idle.
    assert fall[2] > 0.5
    late = [c.update(Signals(t=t, load=5), 1) for t in range(15, 60)]
    assert late[-1] == 0.0


def test_glide_dead_band_ignores_small_wiggles() -> None:
    c = GlideController(deadband=0.08)
    c.update(Signals(t=0, load=40), 1)
    targets = {c.update(Signals(t=t, load=40 + (2 if t % 2 else -2)), 1) for t in range(1, 30)}
    assert len(targets) == 1


def test_glide_does_not_flap_on_bursty_load() -> None:
    c = GlideController(dwell_s=6.0)
    c.update(Signals(t=0, load=10), 1)
    levels = [c.update(Signals(t=t, load=90 if (t // 2) % 2 else 10), 1) for t in range(1, 60)]
    direction_changes = 0
    last_dir = 0
    for a, b in zip(levels, levels[1:]):
        d = (b > a) - (b < a)
        if d and last_dir and d != last_dir:
            direction_changes += 1
        if d:
            last_dir = d
    # Without the dwell this would reverse every two seconds (~28 times).
    assert direction_changes <= 60 / 6


def test_auto_follows_activity_with_hold() -> None:
    c = AutoController(active_window_s=3, hold_s=6, busy_load=60)
    assert c.update(Signals(t=0, load=5, idle_s=0.5), 1) == 1.0
    assert c.reason == "You're active"
    assert c.update(Signals(t=3, load=5, idle_s=3.5), 1) == 1.0  # holding
    assert "holding" in c.reason
    assert c.update(Signals(t=7, load=5, idle_s=7.5), 1) == 0.0
    assert "cooling" in c.reason
    assert c.update(Signals(t=8, load=5, idle_s=99, fullscreen=True), 1) == 1.0
    assert c.reason == "Full-screen app"


def test_auto_busy_cpu_keeps_full_speed() -> None:
    c = AutoController()
    for t in range(10):
        level = c.update(Signals(t=t, load=95, idle_s=600), 1)
    assert level == 1.0 and "Busy CPU" in c.reason


def test_controller_for_uses_mode_tuning() -> None:
    glide = controller_for(builtin("glide"))
    assert isinstance(glide, GlideController) and glide.high_load == 65.0
    assert isinstance(controller_for(builtin("auto")), AutoController)
    assert isinstance(controller_for(builtin("turbo")), FixedController)
    custom = builtin("glide").with_changes(key="custom-x", tuning={"low_load": 30, "high_load": 20})
    c = controller_for(custom)
    assert isinstance(c, GlideController) and c.high_load > c.low_load


# ----------------------------------------------------------------------------- ramp


def test_ramp_moves_up_fast_and_down_slowly() -> None:
    ramp = ProfileRamp(RampRates(up=25, down=6))
    low = CpuProfile(max_cpu=50, boost="off", cooling="passive", epp=80)
    high = CpuProfile(max_cpu=100, boost="on", cooling="active", epp=25)
    ramp.snap(low)
    assert ramp.step(high, 1).max_cpu == 75
    assert ramp.step(high, 1).max_cpu == 100
    assert ramp.at_target(high)
    after = ramp.step(low, 1)
    assert after.max_cpu == 94


def test_ramp_boost_on_immediately_off_only_when_settled() -> None:
    ramp = ProfileRamp(RampRates(up=25, down=6))
    cool = CpuProfile(max_cpu=50, boost="off", cooling="passive")
    fast = CpuProfile(max_cpu=100, boost="aggressive", cooling="active")
    ramp.snap(cool)
    first = ramp.step(fast, 1)
    assert first.boost == "aggressive" and first.cooling == "active"  # performance arrives at once
    ramp.snap(fast)
    steps = [ramp.step(cool, 1) for _ in range(9)]
    assert all(s.boost == "aggressive" for s in steps[:7])  # still ramping down: keep boost
    final = [ramp.step(cool, 1) for _ in range(3)][-1]
    assert final == cool


def test_ramp_snaps_on_first_step() -> None:
    ramp = ProfileRamp()
    assert not ramp.initialized
    target = CpuProfile(max_cpu=70)
    assert ramp.step(target, 1) == target


# ----------------------------------------------------------------------------- governor


def test_first_tick_writes_and_steady_state_is_quiet() -> None:
    gov = Governor(builtin("focus"), RampRates.preset("smooth"), ThermalGuard())
    decisions = run(gov, 10, load=20)
    assert decisions[0].wrote
    assert not any(d.wrote for d in decisions[1:])
    assert decisions[-1].current.max_cpu == 85


def test_mode_switch_ramps_softly() -> None:
    gov = Governor(builtin("turbo"), RampRates.preset("smooth"), ThermalGuard())
    run(gov, 3, load=20)
    gov.set_mode(builtin("arctic"))
    decisions = run(gov, 20, start=3, load=20)
    limits = [d.current.max_cpu for d in decisions]
    assert limits[0] > 55 and limits == sorted(limits, reverse=True)
    assert limits[-1] == 55
    writes = [d for d in decisions if d.wrote]
    # Throttled: far fewer writes than ticks, but the final value is always written exactly.
    assert 2 <= len(writes) <= 8
    assert writes[-1].apply_ac is not None and writes[-1].apply_ac.max_cpu == 55


def test_instant_switching() -> None:
    gov = Governor(builtin("turbo"), RampRates.preset("instant"), ThermalGuard())
    run(gov, 2)
    gov.set_mode(builtin("arctic"))
    d = gov.tick(Signals(t=2))
    assert d.wrote and d.current.max_cpu == 55


def test_glide_governor_follows_load() -> None:
    gov = Governor(builtin("glide"), RampRates.preset("smooth"), ThermalGuard())
    idle = run(gov, 30, load=3)
    assert idle[-1].current.max_cpu == 50
    busy = run(gov, 10, start=30, load=95)
    assert busy[-1].current.max_cpu == 100
    assert busy[-1].reason.startswith("Load")


def test_battery_profile_is_capped() -> None:
    gov = Governor(builtin("turbo"), RampRates.preset("instant"), ThermalGuard())
    d = gov.tick(Signals(t=0, on_ac=False))
    assert d.apply_dc is not None and d.apply_dc.max_cpu == builtin("turbo").battery_max
    focus = Governor(builtin("focus"), RampRates.preset("instant"), ThermalGuard())
    d2 = focus.tick(Signals(t=0, on_ac=False))
    assert d2.apply_dc is not None and d2.apply_dc.max_cpu == 70
    assert d2.current.max_cpu == 70  # on battery the UI shows the battery value


def test_thermal_guard_limits_adaptive_modes_only() -> None:
    hot = {"load": 95, "temp_c": 97.0}
    glide = Governor(builtin("glide"), RampRates.preset("instant"), ThermalGuard(rate=0.1))
    decisions = run(glide, 12, **hot)
    assert decisions[-1].thermal_limited
    assert decisions[-1].current.max_cpu < 100
    assert "Hot" in decisions[-1].reason
    turbo = Governor(builtin("turbo"), RampRates.preset("instant"), ThermalGuard(rate=0.1))
    assert run(turbo, 12, **hot)[-1].current.max_cpu == 100


def test_force_rewrite() -> None:
    gov = Governor(builtin("focus"), RampRates.preset("smooth"), ThermalGuard())
    run(gov, 3)
    assert not gov.tick(Signals(t=3)).wrote
    gov.force_rewrite()
    assert gov.tick(Signals(t=4)).wrote
