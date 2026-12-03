"""Engine, telemetry recorder, hotkey service, rules service and small platform helpers."""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from pc_cooler.core.clock import FakeClock
from pc_cooler.core.modes import builtin
from pc_cooler.core.rules import RuleMatch
from pc_cooler.platform import autostart
from pc_cooler.platform.brightness import FakeBrightness
from pc_cooler.platform.hotkeys import FakeHotkeyBackend
from pc_cooler.platform.powercfg import FakePowerBackend
from pc_cooler.platform.sensors import TemperatureMonitor
from pc_cooler.services.engine import OFF_MODE, ModeEngine
from pc_cooler.services.hotkeys import HotkeyService
from pc_cooler.services.power import PlanManager, PlanState, PowerService
from pc_cooler.services.probe import ScriptedProbe
from pc_cooler.services.rules import RulesService
from pc_cooler.services.telemetry import Recorder

HIGH = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"


class Rig:
    """An engine on fake parts, driven tick by tick with a fake clock."""

    def __init__(self, settings: Any, repo: Any, clock: FakeClock, **probe_kw: Any) -> None:
        self.backend = FakePowerBackend(active=HIGH)
        self.power = PowerService(PlanManager(self.backend, PlanState()), synchronous=True)
        self.probe = ScriptedProbe(**probe_kw)
        self.clock = clock
        self.recorder = Recorder(repo, clock)
        self.brightness = FakeBrightness(70)
        self.engine = ModeEngine(settings, self.power, self.probe, self.recorder, clock, repo,
                                 brightness=self.brightness)
        self.events: list[tuple[str, str]] = []
        self.engine.mode_changed.connect(lambda k, r: self.events.append((k, r)))

    def start(self) -> None:
        self.engine.start()
        self.engine._timer.stop()  # noqa: SLF001 - tests tick by hand

    def run(self, seconds: int) -> Any:
        state = None
        for _ in range(seconds):
            self.clock.advance(1)
            state = self.engine.tick()
        return state


@pytest.fixture
def rig(settings_store: Any, repo: Any, fake_clock: FakeClock) -> Any:
    r = Rig(settings_store, repo, fake_clock)
    yield r
    r.engine.stop()
    r.power.shutdown()


# ============================================================================ engine


def test_engine_sets_up_the_plan_and_applies_the_mode(rig: Rig) -> None:
    rig.start()
    state = rig.run(3)
    assert rig.power.status == "active"
    assert state.mode.key == "glide" and not state.paused
    assert any("setacvalueindex" in c for c in rig.backend.commands)
    assert rig.backend.active != HIGH


def test_engine_soft_switch_between_modes(rig: Rig, settings_store: Any) -> None:
    rig.engine.set_mode("turbo", "app")
    rig.start()
    rig.run(3)
    assert rig.engine.state().applied.max_cpu == 100
    rig.engine.set_mode("arctic", "hotkey")
    assert settings_store.get("active_mode") == "arctic"
    limits = [rig.run(1).applied.max_cpu for _ in range(12)]
    assert limits[0] > 55 and limits[-1] == 55
    assert limits == sorted(limits, reverse=True)
    assert ("arctic", "hotkey") in rig.events


def test_engine_cycle_follows_the_cycle_list(rig: Rig, settings_store: Any) -> None:
    settings_store.update(cycle=["arctic", "turbo"])
    rig.engine.set_mode("glide")
    assert rig.engine.cycle() == "arctic"  # current mode not in the cycle: start at the top
    assert rig.engine.cycle() == "turbo"
    assert rig.engine.cycle() == "arctic"


def test_engine_unknown_mode(rig: Rig) -> None:
    assert not rig.engine.set_mode("warp")


def test_engine_pause_restores_the_original_plan(rig: Rig, repo: Any) -> None:
    rig.start()
    rig.run(2)
    rig.engine.pause()
    assert rig.backend.active == HIGH and rig.power.status == "paused"
    state = rig.run(2)
    assert state.paused and state.applied is None and "Paused" in state.reason
    writes = len(rig.backend.commands)
    rig.run(5)
    assert len(rig.backend.commands) == writes  # nothing written while paused
    rig.engine.resume()
    rig.run(2)
    assert rig.backend.active != HIGH
    reasons = [s.reason for s in repo.switches("2000-01-01T00:00")]
    assert "paused" in reasons and "resumed" in reasons
    rig.recorder.flush()
    assert OFF_MODE in {r.mode for r in repo.minutes(0)}


def test_engine_hotkey_resumes_a_paused_engine(rig: Rig) -> None:
    rig.start()
    rig.engine.pause()
    rig.engine.set_mode("focus", "hotkey")
    assert not rig.engine.paused


def test_engine_steps_aside_when_the_user_switches_plans(rig: Rig) -> None:
    rig.start()
    rig.run(2)
    rig.backend.active = "a1841308-3541-4fab-bc81-f71556f20b4a"
    rig.run(31)  # the external check runs every 30 s
    assert rig.engine.paused
    assert rig.backend.active == "a1841308-3541-4fab-bc81-f71556f20b4a"


def test_rule_override_and_manual_choice(rig: Rig) -> None:
    rig.start()
    match = RuleMatch("turbo", "game.exe", "running")
    rig.engine.set_override(match)
    assert rig.engine.effective_key == "turbo" and rig.events[-1] == ("turbo", "rule")
    rig.engine.set_mode("arctic", "hotkey")  # the user overrides the rule ...
    assert rig.engine.effective_key == "arctic"
    rig.engine.set_override(match)  # ... and it stays overridden while the game runs
    assert rig.engine.effective_key == "arctic"
    rig.engine.set_override(None)
    rig.engine.set_override(match)  # a new session of the game applies the rule again
    assert rig.engine.effective_key == "turbo"
    rig.engine.set_override(None)
    assert rig.engine.effective_key == "arctic" and rig.events[-1] == ("arctic", "rule-ended")


def test_deleting_the_active_custom_mode_falls_back(rig: Rig, settings_store: Any) -> None:
    custom = builtin("focus").with_changes(key="custom-quiet", name="Quiet", builtin=False).to_dict()
    settings_store.update(custom_modes=[custom])
    assert rig.engine.set_mode("custom-quiet")
    settings_store.update(custom_modes=[])
    assert rig.engine.user_mode == "glide"
    assert rig.events[-1] == ("glide", "mode deleted")


def test_brightness_only_when_enabled_and_restored(rig: Rig, settings_store: Any) -> None:
    custom = builtin("arctic").with_changes(key="custom-dim", name="Dim", builtin=False, brightness=30).to_dict()
    settings_store.update(custom_modes=[custom])
    rig.engine.set_mode("custom-dim")
    assert rig.brightness.get() == 70  # brightness control is off by default
    settings_store.update(brightness_control=True)
    assert rig.brightness.get() == 30
    rig.engine.set_mode("glide")
    assert rig.brightness.get() == 70


def test_engine_settings_follow_live_changes(rig: Rig, settings_store: Any) -> None:
    settings_store.update(switching="gentle", thermal_guard=False, thermal_limit_c=80)
    assert rig.engine.governor.rates.down == 3.0
    assert not rig.engine.governor.thermal.enabled and rig.engine.governor.thermal.limit_c == 80


def test_engine_records_history(rig: Rig, repo: Any) -> None:
    rig.probe.temp_c = 61.0
    rig.start()
    rig.run(65)
    rows = repo.minutes(0)
    assert rows and rows[0].mode == "glide" and rows[0].temp_avg == pytest.approx(61.0)
    assert rows[0].cool_seconds > 0  # Glide at low load holds the CPU below 100 %


# ============================================================================ recorder


def test_recorder_minutes_and_live_buffer(repo: Any) -> None:
    clock = FakeClock(datetime(2026, 11, 18, 10, 0, 30))
    rec = Recorder(repo, clock, live_seconds=20)
    focus = builtin("focus").high
    for _ in range(40):
        clock.advance(1)
        rec.add(dt=1, mode="focus", applied=focus, target=focus, load=20, freq_mhz=2000, temp_c=None, on_ac=True)
    rows = repo.minutes(0)
    assert len(rows) == 1 and rows[0].local == "2026-11-18T10:00" and rows[0].seconds == 29
    assert rows[0].temp_avg is None  # no reading -> nothing invented
    assert rows[0].cool_seconds == 29
    assert len(rec.live) == 20
    assert len(rec.live_points(5)) == 6
    rec.add(dt=3600, mode="focus", applied=focus, target=focus, load=20, freq_mhz=None, temp_c=None, on_ac=True)
    assert sum(r.seconds for r in rec.pending_rows()) == 11 + 5  # sleep gaps are capped at 5 s


# ============================================================================ hotkeys


def test_hotkey_service_registers_defaults_and_triggers(settings_store: Any) -> None:
    backend = FakeHotkeyBackend()
    svc = HotkeyService(settings_store, backend)
    fired: list[str] = []
    svc.triggered.connect(fired.append)
    svc.sync()
    assert {hk.text for hk in backend.registered.values()} == {
        "Ctrl+Alt+Shift+C", *(f"Ctrl+Alt+Shift+{n}" for n in range(1, 6))
    }
    assert svc.status["pause"] is None
    assert backend.press("Ctrl+Alt+Shift+4")
    assert fired == ["mode:turbo"]
    svc.shutdown()
    assert backend.registered == {} and backend.unregistered_all


def test_hotkey_service_conflicts_taken_and_invalid(settings_store: Any) -> None:
    backend = FakeHotkeyBackend(taken={"Ctrl+Alt+Shift+1"})
    svc = HotkeyService(settings_store, backend)
    bindings = settings_store.get("hotkeys")
    bindings.update({"mode:turbo": "Ctrl+Alt+Shift+C", "mode:auto": "Shift+Q"})
    settings_store.update(hotkeys=bindings)  # sync runs on the settings change
    assert svc.status["cycle"] is None
    assert svc.status["mode:turbo"] == "Also used by another action"
    assert svc.status["mode:arctic"] == "In use by another app"
    assert "Ctrl, Alt or Win" in (svc.status["mode:auto"] or "")
    settings_store.update(hotkeys_enabled=False)
    assert backend.registered == {}


def test_hotkey_service_without_backend(settings_store: Any) -> None:
    svc = HotkeyService(settings_store, None)
    svc.sync()
    assert not svc.available and svc.status == {}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows message loop")
def test_native_filter_dispatches_wm_hotkey_without_registering(qapp: Any) -> None:
    """Post a WM_HOTKEY to our own thread: no RegisterHotKey call, nothing system-wide."""
    import ctypes

    from pc_cooler.platform.hotkeys import WM_HOTKEY, WindowsHotkeyBackend

    backend = WindowsHotkeyBackend()
    got: list[int] = []
    backend.set_callback(got.append)
    backend._ids.add(0xB123)  # noqa: SLF001 - pretend it was registered
    try:
        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        user32.PostThreadMessageW.argtypes = [ctypes.c_uint32, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        assert user32.PostThreadMessageW(kernel32.GetCurrentThreadId(), WM_HOTKEY, 0xB999, 0)  # unknown id
        assert user32.PostThreadMessageW(kernel32.GetCurrentThreadId(), WM_HOTKEY, 0xB123, 0)
        for _ in range(20):
            qapp.processEvents()
            if got:
                break
        assert got == [0xB123]
    finally:
        backend._ids.clear()  # noqa: SLF001 - nothing to unregister for real
        backend.unregister_all()


# ============================================================================ rules service


def test_rules_service_applies_and_clears_overrides(rig: Rig, settings_store: Any) -> None:
    settings_store.update(rules=[{"exe": "game.exe", "mode": "turbo"}, {"exe": "x.exe", "mode": "custom-gone"}])
    rules = RulesService(settings_store, rig.engine, rig.probe)
    rig.start()
    rig.run(1)
    assert rules.check() is None
    rig.probe.processes = {"Game.exe", "x.exe"}
    m = rules.check()
    assert m is not None and m.mode == "turbo" and rig.engine.effective_key == "turbo"
    rig.probe.processes = set()
    assert rules.check() is None and rig.engine.effective_key == "glide"


def test_rules_service_fullscreen(rig: Rig, settings_store: Any) -> None:
    settings_store.update(fullscreen_turbo=True, fullscreen_mode="turbo")
    rules = RulesService(settings_store, rig.engine, rig.probe)
    rig.probe.fullscreen = True
    rig.probe.foreground = "player.exe"
    rig.start()
    rig.run(1)
    m = rules.check()
    assert m is not None and m.trigger == "fullscreen"


# ============================================================================ platform helpers


def test_autostart_on_memory_store() -> None:
    store = autostart.MemoryRunKey()
    a = autostart.Autostart(store)
    assert not a.enabled()
    assert a.set_enabled(True) is None
    assert a.enabled() and a.is_current()
    assert "--minimized" in (store.get() or "")
    a.set_enabled(False)
    assert not a.enabled()


def test_temperature_monitor_never_invents_values() -> None:
    now = [0.0]

    def broken() -> float | None:
        raise OSError("no WMI")

    mon = TemperatureMonitor([("lhm", broken), ("acpi", lambda: 2000.0)], synchronous=True, clock=lambda: now[0])
    mon.poll()
    assert mon.latest() is None  # 2000 °C is implausible -> ignored
    assert mon.status()[0] == "unavailable"
    mon2 = TemperatureMonitor([("lhm", broken), ("acpi", lambda: 57.0)], synchronous=True, clock=lambda: now[0])
    mon2.poll()
    reading = mon2.latest()
    assert reading is not None and reading.celsius == 57.0 and reading.source == "acpi"
    now[0] = 120.0
    assert mon2.latest() is None  # stale readings expire
    assert TemperatureMonitor([], synchronous=True).status()[0] == "unavailable"


def test_scripted_probe_and_paths(data_dir: Path) -> None:
    from pc_cooler import paths

    p = ScriptedProbe(script=lambda t: {"load": 42.0, "temp_c": 55.0})
    s = p.sample(1.0)
    assert s.load == 42.0 and s.temp_c == 55.0
    assert ScriptedProbe().temperature_status()[0] == "unavailable"
    assert paths.data_dir() == data_dir
    assert paths.db_path().parent == data_dir
    assert paths.fake_power()
