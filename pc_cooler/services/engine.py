"""The mode engine: the heart of PC Cooler at run time.

Once per second it reads a :class:`~pc_cooler.services.probe.Sample`, lets the
:class:`~pc_cooler.core.governor.Governor` decide what the processor settings should be, sends
writes to the :class:`~pc_cooler.services.power.PowerService` and feeds the telemetry recorder.

Which mode is in charge:

* the **user mode** — what you picked (window, tray, hotkey; persisted as ``active_mode``);
* an **override** from an app rule (or the full-screen rule) while it matches. Picking a mode
  yourself while a rule is active wins: that rule match is suppressed until it stops matching.

While control is **paused** the user's original power plan is active and nothing is written;
telemetry keeps running (recorded under the pseudo-mode ``"off"``).
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, QTimer, Signal

from pc_cooler.core.clock import Clock
from pc_cooler.core.governor import Decision, Governor, RampRates, Signals, ThermalGuard
from pc_cooler.core.modes import BUILTIN_KEYS, CpuProfile, Mode, all_modes, apply_ranges, clamp_range, mode_range
from pc_cooler.core.rules import RuleMatch
from pc_cooler.data.repository import Repository
from pc_cooler.data.settings import SettingsStore
from pc_cooler.services.power import PowerService
from pc_cooler.services.probe import Probe, Sample
from pc_cooler.services.telemetry import Recorder

__all__ = ["OFF_MODE", "EngineState", "ModeEngine", "FALLBACK_MODE"]

log = logging.getLogger(__name__)

#: Pseudo mode recorded while control is paused.
OFF_MODE = "off"
FALLBACK_MODE = "glide"
EXTERNAL_CHECK_S = 30.0


@dataclass(frozen=True)
class EngineState:
    """Everything the UI shows about the engine right now."""

    mode: Mode
    user_mode: str
    override: RuleMatch | None
    paused: bool
    level: float
    applied: CpuProfile | None
    target: CpuProfile | None
    reason: str
    thermal_limited: bool
    sample: Sample | None
    power_status: str


@dataclass
class _Brightness:
    original: int | None = None
    changed: bool = False
    history: list[int] = field(default_factory=list)


class ModeEngine(QObject):
    """Owns the active mode and drives the governor (see module docstring)."""

    mode_changed = Signal(str, str)  # effective mode key, reason
    ticked = Signal(object)  # EngineState
    paused_changed = Signal(bool)
    modes_changed = Signal()

    def __init__(
        self,
        settings: SettingsStore,
        power: PowerService | None,
        probe: Probe,
        recorder: Recorder,
        clock: Clock,
        repo: Repository | None = None,
        *,
        brightness: object | None = None,
        interval_ms: int = 1000,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.settings = settings
        self.power = power
        self.probe = probe
        self.recorder = recorder
        self.clock = clock
        self.repo = repo
        self.brightness = brightness
        self._bright = _Brightness()
        self._modes: dict[str, Mode] = {}
        self._rebuild_modes()
        key = settings.get("active_mode")
        self.user_mode = key if key in self._modes else FALLBACK_MODE
        self.override: RuleMatch | None = None
        self._suppressed: RuleMatch | None = None
        self.paused = not settings.get("control_enabled")
        self.governor = Governor(
            self._modes[self.user_mode],
            RampRates.preset(settings.get("switching")),
            ThermalGuard(enabled=settings.get("thermal_guard"), limit_c=float(settings.get("thermal_limit_c"))),
        )
        self.last_sample: Sample | None = None
        self.last_decision: Decision | None = None
        self.applied: CpuProfile | None = None
        self._last_tick_t: float | None = None
        self._last_external_check: float | None = None
        self._started = False
        self._timer = QTimer(self)
        self._timer.setInterval(int(interval_ms))
        self._timer.timeout.connect(self.tick)
        settings.changed.connect(self._on_setting)
        if power is not None:
            power.status_changed.connect(self._on_power_status)
            power.applied.connect(self._on_applied)

    # ------------------------------------------------------------------ modes
    def _rebuild_modes(self) -> None:
        self._base_modes = {m.key: m for m in all_modes(self.settings.get("custom_modes"))}
        self._modes = {m.key: m for m in apply_ranges(list(self._base_modes.values()), self.settings.get("mode_ranges"))}
        if self.repo is not None:
            try:
                self.repo.remember_labels((m.key, m.name, m.color) for m in self._modes.values())
            except sqlite3.Error:
                log.exception("Could not store mode labels")

    def modes(self) -> list[Mode]:
        """All modes (built-in first, then custom)."""
        return list(self._modes.values())

    def mode(self, key: str) -> Mode | None:
        """The mode *key*, or None."""
        return self._modes.get(key)

    def base_mode(self, key: str) -> Mode | None:
        """Mode *key* as defined, without the user's CPU range (what "Reset" goes back to)."""
        return self._base_modes.get(key)

    def has_custom_range(self, key: str) -> bool:
        """True when the user changed mode *key*'s CPU range."""
        base, mode = self._base_modes.get(key), self._modes.get(key)
        return base is not None and mode is not None and mode_range(base) != mode_range(mode)

    def set_range(self, key: str, lo: int, hi: int) -> bool:
        """Store a CPU range for mode *key* (clamped); the governor ramps to it softly."""
        mode = self._base_modes.get(key)
        if mode is None:
            return False
        lo, hi = clamp_range(mode.behavior, lo, hi)
        ranges = dict(self.settings.get("mode_ranges"))
        if (lo, hi) == mode_range(mode):
            ranges.pop(key, None)
        else:
            ranges[key] = [lo, hi]
        self.settings.update(mode_ranges=ranges)
        return True

    def reset_range(self, key: str) -> None:
        """Forget the user's CPU range for mode *key*."""
        ranges = dict(self.settings.get("mode_ranges"))
        if ranges.pop(key, None) is not None:
            self.settings.update(mode_ranges=ranges)

    def mode_names(self) -> dict[str, str]:
        """key → name for every mode (plus ``"off"`` → ``"Paused"``)."""
        names = {k: m.name for k, m in self._modes.items()}
        names[OFF_MODE] = "Paused"
        return names

    @property
    def effective_key(self) -> str:
        """The mode in charge right now (override or user mode)."""
        if self.override is not None and self.override.mode in self._modes:
            return self.override.mode
        return self.user_mode

    @property
    def current(self) -> Mode:
        """The mode in charge right now."""
        return self._modes.get(self.effective_key) or self._modes[FALLBACK_MODE]

    def cycle_keys(self) -> list[str]:
        """Modes the cycle hotkey steps through, in order (unknown keys dropped)."""
        keys = [k for k in self.settings.get("cycle") if k in self._modes]
        return keys or [m.key for m in self.modes() if m.in_cycle]

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        """Take control (unless paused) and start ticking."""
        self._started = True
        self._record_switch(None, self.effective_key, "startup")
        if not self.paused and self.power is not None:
            self.power.start()
        self._apply_brightness()
        self.tick()
        self._timer.start()

    def stop(self) -> None:
        """Stop ticking and save the current minute."""
        self._timer.stop()
        self.recorder.flush()
        self._restore_brightness()
        self._started = False

    @property
    def running(self) -> bool:
        """True while the tick timer runs."""
        return self._timer.isActive()

    # ------------------------------------------------------------------ actions
    def set_mode(self, key: str, reason: str = "app") -> bool:
        """Make *key* the user mode (manual choice). Returns False for unknown modes."""
        if key not in self._modes:
            log.warning("Unknown mode %r", key)
            return False
        previous = self.effective_key
        if self.override is not None:
            self._suppressed = self.override
            self.override = None
        self.user_mode = key
        self.settings.update(active_mode=key)
        if self.paused and reason in ("hotkey", "tray", "app", "cli"):
            self.resume(announce=False)
        self._effective_changed(previous, reason, force_announce=True)
        return True

    def cycle(self, reason: str = "hotkey") -> str:
        """Switch to the next mode of the cycle; returns its key."""
        keys = self.cycle_keys()
        current = self.effective_key
        nxt = keys[(keys.index(current) + 1) % len(keys)] if current in keys else keys[0]
        self.set_mode(nxt, reason)
        return nxt

    def set_override(self, match: RuleMatch | None) -> None:
        """Apply (or clear with None) an app-rule override."""
        if match is None:
            self._suppressed = None
        elif self._suppressed is not None and match == self._suppressed:
            return
        elif match.mode not in self._modes:
            return
        if match == self.override:
            return
        previous = self.effective_key
        self.override = match
        self._effective_changed(previous, "rule" if match is not None else "rule-ended")

    def pause(self) -> None:
        """Stop controlling the CPU and give the original power plan back."""
        if self.paused:
            return
        self.paused = True
        self.settings.update(control_enabled=False)
        if self.power is not None:
            self.power.restore()
        self._restore_brightness()
        self._record_switch(self.effective_key, OFF_MODE, "paused")
        self.paused_changed.emit(True)

    def resume(self, announce: bool = True) -> None:
        """Take control again."""
        if not self.paused:
            return
        self.paused = False
        self.settings.update(control_enabled=True)
        self.governor.force_rewrite()
        if self.power is not None:
            self.power.start()
        self._apply_brightness()
        self._record_switch(OFF_MODE, self.effective_key, "resumed")
        self.paused_changed.emit(False)
        if announce:
            self.mode_changed.emit(self.effective_key, "resumed")

    def toggle_pause(self) -> None:
        """Pause or resume."""
        if self.paused:
            self.resume()
        else:
            self.pause()

    # ------------------------------------------------------------------ internals
    def _effective_changed(self, previous: str, reason: str, force_announce: bool = False) -> None:
        now_key = self.effective_key
        if now_key != previous:
            self.governor.set_mode(self.current)
            self._record_switch(previous, now_key, self._reason_text(reason))
            self._apply_brightness()
        if now_key != previous or force_announce:
            self.mode_changed.emit(now_key, reason)

    def _reason_text(self, reason: str) -> str:
        if reason == "rule" and self.override is not None:
            return f"rule: {self.override.reason}"
        return reason

    def _record_switch(self, from_key: str | None, to_key: str, reason: str) -> None:
        if self.repo is None:
            return
        now = self.clock.now()
        try:
            self.repo.add_switch(int(self.clock.time()), now.strftime("%Y-%m-%dT%H:%M:%S"), from_key, to_key, reason)
        except sqlite3.Error:
            log.exception("Could not record a mode switch")

    def _apply_brightness(self) -> None:
        backend = self.brightness
        if backend is None or self.paused or not self.settings.get("brightness_control"):
            self._restore_brightness()
            return
        wanted = self.current.brightness
        if wanted is None:
            self._restore_brightness()
            return
        if not self._bright.changed:
            self._bright.original = backend.get()  # type: ignore[attr-defined]
        if backend.set(wanted):  # type: ignore[attr-defined]
            self._bright.changed = True

    def _restore_brightness(self) -> None:
        backend = self.brightness
        if backend is None or not self._bright.changed:
            return
        if self._bright.original is not None:
            backend.set(self._bright.original)  # type: ignore[attr-defined]
        self._bright = _Brightness()

    def _on_setting(self, key: str) -> None:
        if key in ("custom_modes", "mode_ranges"):
            self._rebuild_modes()
            if self.user_mode not in self._modes:
                previous = self.user_mode
                self.user_mode = FALLBACK_MODE
                self.settings.update(active_mode=FALLBACK_MODE)
                self.governor.set_mode(self.current)
                self._record_switch(previous, self.user_mode, "mode deleted")
                self.mode_changed.emit(self.user_mode, "mode deleted")
            else:
                # The current custom mode may have been edited.
                self.governor.set_mode(self.current)
                if self.effective_key not in BUILTIN_KEYS:
                    self._apply_brightness()
            self.modes_changed.emit()
        elif key == "switching":
            self.governor.set_rates(RampRates.preset(self.settings.get("switching")))
        elif key in ("thermal_guard", "thermal_limit_c"):
            self.governor.thermal.enabled = self.settings.get("thermal_guard")
            self.governor.thermal.limit_c = float(self.settings.get("thermal_limit_c"))
        elif key == "cycle":
            self.modes_changed.emit()
        elif key == "brightness_control":
            self._apply_brightness()

    def _on_power_status(self, status: str) -> None:
        if status == "active":
            self.governor.force_rewrite()
        elif status == "external" and not self.paused:
            # The user picked another plan in Windows: step aside instead of fighting it.
            log.info("Another power plan was activated outside PC Cooler; pausing control")
            self.paused = True
            self.settings.update(control_enabled=False)
            self._record_switch(self.effective_key, OFF_MODE, "plan changed in Windows")
            self.paused_changed.emit(True)

    def _on_applied(self, ac: CpuProfile, _dc: CpuProfile) -> None:
        self.applied = ac

    def state(self) -> EngineState:
        """Snapshot for the UI."""
        d = self.last_decision
        return EngineState(
            mode=self.current,
            user_mode=self.user_mode,
            override=self.override,
            paused=self.paused,
            level=self.governor.level,
            applied=None if self.paused or d is None else d.current,
            target=None if self.paused or d is None else d.target,
            reason="Paused · your own power plan is active" if self.paused else (d.reason if d else ""),
            thermal_limited=bool(d and d.thermal_limited),
            sample=self.last_sample,
            power_status=self.power.status if self.power is not None else "off",
        )

    def tick(self) -> EngineState:
        """Read the PC, run the governor, apply, record. Called every second by the timer."""
        t = self.clock.time()
        dt = 1.0 if self._last_tick_t is None else t - self._last_tick_t
        self._last_tick_t = t
        sample = self.probe.sample(t)
        self.last_sample = sample
        decision = self.governor.tick(
            Signals(
                t=t,
                load=sample.load,
                idle_s=sample.idle_s,
                fullscreen=sample.fullscreen,
                on_ac=sample.on_ac,
                temp_c=sample.temp_c,
            )
        )
        self.last_decision = decision
        if not self.paused and self.power is not None and decision.wrote:
            assert decision.apply_ac is not None and decision.apply_dc is not None
            self.power.apply(decision.apply_ac, decision.apply_dc)
        if (
            self.power is not None
            and not self.paused
            and (self._last_external_check is None or t - self._last_external_check >= EXTERNAL_CHECK_S)
        ):
            self._last_external_check = t
            self.power.check_external()
        self.recorder.add(
            dt=dt,
            mode=OFF_MODE if self.paused else self.effective_key,
            applied=None if self.paused else decision.current,
            target=None if self.paused else decision.target,
            load=sample.load,
            freq_mhz=sample.freq_mhz,
            temp_c=sample.temp_c,
            on_ac=sample.on_ac,
            level=decision.level,
        )
        state = self.state()
        self.ticked.emit(state)
        return state
