"""The governor: decides, once per tick, which processor settings PC Cooler should apply.

Pure logic, no Qt and no Windows calls. :class:`pc_cooler.services.engine.ModeEngine` feeds it
:class:`Signals` every second and sends the resulting profile to the power plan.

Two layers make every change soft:

1. **Level controllers** (adaptive modes only) turn the signals into a target *level* between 0
   (the mode's ``low`` profile) and 1 (its ``high`` profile):

   * :class:`GlideController` smooths the CPU load with a fast-attack / slow-release average,
     maps it onto the level between ``low_load`` and ``high_load``, and only moves the target when
     it changes by more than a dead band (hysteresis). Reversing direction is only allowed after a
     dwell time, so a bursty load can't make it flap.
   * :class:`AutoController` sets the level to 1 while you're active (recent input, a full-screen
     app or a busy CPU) and back to 0 after ``hold_s`` seconds of inactivity.
   * Both apply an optional **thermal guard**: when a real temperature reading is above the limit
     the level is eased down until it recovers. Without a reading it does nothing.

2. **The ramp** (:class:`ProfileRamp`) moves the *applied* numbers (CPU limit, minimum state,
   energy preference) towards the target at a limited rate: quickly upwards (performance arrives
   fast) and slowly downwards (cooling eases in). Discrete settings (turbo boost, cooling
   policy) switch immediately when they add performance and only once the limit has settled
   when they take it away. This is also what makes switching *between modes* soft.

Finally :class:`Governor` throttles writes: a new profile is only emitted when it differs from the
last applied one by a meaningful step, at most every ``min_interval`` seconds (except when a
ramp reaches its target, which is always applied exactly).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pc_cooler.core.modes import BOOST_LEVELS, COOLING_POLICIES, CpuProfile, Mode

__all__ = [
    "SWITCHING",
    "RampRates",
    "Signals",
    "LevelController",
    "FixedController",
    "GlideController",
    "AutoController",
    "ThermalGuard",
    "ProfileRamp",
    "Decision",
    "Governor",
    "controller_for",
]

#: Soft-switching presets: (up %/s, down %/s, min seconds between writes, min step %).
SWITCHING: dict[str, tuple[float, float, float, int]] = {
    "instant": (1000.0, 1000.0, 0.0, 1),
    "smooth": (25.0, 6.0, 2.0, 3),
    "gentle": (12.0, 3.0, 3.0, 3),
}


@dataclass(frozen=True)
class RampRates:
    """How fast the applied CPU limit may move (percentage points per second)."""

    up: float = 25.0
    down: float = 6.0
    min_interval: float = 2.0
    min_step: int = 3

    @classmethod
    def preset(cls, name: str) -> RampRates:
        """One of :data:`SWITCHING` ("instant", "smooth", "gentle"); unknown → smooth."""
        up, down, interval, step = SWITCHING.get(name, SWITCHING["smooth"])
        return cls(up, down, interval, step)


@dataclass(frozen=True)
class Signals:
    """What the governor knows about the PC at one instant."""

    t: float
    load: float = 0.0
    idle_s: float | None = None
    fullscreen: bool = False
    on_ac: bool = True
    temp_c: float | None = None


# =========================================================================== thermal guard


@dataclass
class ThermalGuard:
    """Caps the level while a *real* temperature reading is above ``limit_c``.

    Above the limit the cap falls by ``rate`` per second; once the reading is back below
    ``limit_c - recover_margin`` it rises again at the same rate. Unknown temperatures leave the
    cap alone (we never guess).
    """

    enabled: bool = True
    limit_c: float = 90.0
    recover_margin: float = 5.0
    rate: float = 0.05
    cap: float = 1.0

    def update(self, temp_c: float | None, dt: float) -> float:
        """Advance by *dt* seconds and return the current cap (0..1)."""
        if not self.enabled:
            self.cap = 1.0
            return self.cap
        if temp_c is None:
            return self.cap
        if temp_c >= self.limit_c:
            self.cap = max(0.0, self.cap - self.rate * dt)
        elif temp_c <= self.limit_c - self.recover_margin:
            self.cap = min(1.0, self.cap + self.rate * dt)
        return self.cap

    @property
    def active(self) -> bool:
        """True while the guard is holding the level down."""
        return self.enabled and self.cap < 0.999


# =========================================================================== level controllers


class LevelController:
    """Base class: turns :class:`Signals` into a target level (0..1) and a short explanation."""

    def __init__(self) -> None:
        self.target: float = 1.0
        self.reason: str = ""

    def update(self, s: Signals, dt: float) -> float:  # pragma: no cover - interface
        """Advance by *dt* seconds; return the new target level."""
        raise NotImplementedError

    def reset(self, level: float | None = None) -> None:
        """Forget history (called when the mode changes)."""
        if level is not None:
            self.target = level


class FixedController(LevelController):
    """Fixed modes: always level 1 (their ``low`` and ``high`` are equal anyway)."""

    def update(self, s: Signals, dt: float) -> float:
        self.target = 1.0
        self.reason = "Fixed settings"
        return self.target


class GlideController(LevelController):
    """Load-following level with asymmetric smoothing, a dead band and a reversal dwell."""

    def __init__(
        self,
        low_load: float = 12.0,
        high_load: float = 65.0,
        game_floor: float = 0.7,
        attack: float = 0.6,
        release: float = 0.12,
        deadband: float = 0.08,
        dwell_s: float = 6.0,
        quantum: float = 0.05,
    ) -> None:
        super().__init__()
        if high_load <= low_load:
            high_load = low_load + 1.0
        self.low_load = float(low_load)
        self.high_load = float(high_load)
        self.game_floor = max(0.0, min(1.0, float(game_floor)))
        self.attack = attack
        self.release = release
        self.deadband = deadband
        self.dwell_s = dwell_s
        self.quantum = quantum
        self.smoothed: float | None = None
        self.target = 0.0
        self._last_change_t: float | None = None
        self._last_direction = 0

    def reset(self, level: float | None = None) -> None:
        self.smoothed = None
        self._last_change_t = None
        self._last_direction = 0
        if level is not None:
            self.target = level

    def _smooth(self, load: float, dt: float) -> float:
        if self.smoothed is None:
            self.smoothed = load
            return load
        # Per-second coefficients scaled to dt: 1 - (1 - a)^dt.
        a = self.attack if load > self.smoothed else self.release
        k = 1.0 - (1.0 - a) ** max(0.0, dt)
        self.smoothed += (load - self.smoothed) * k
        return self.smoothed

    def desired(self, smoothed: float, fullscreen: bool) -> float:
        """Level for a smoothed load (before hysteresis)."""
        level = (smoothed - self.low_load) / (self.high_load - self.low_load)
        level = max(0.0, min(1.0, level))
        if fullscreen:
            level = max(level, self.game_floor)
        q = self.quantum
        return round(level / q) * q if q > 0 else level

    def update(self, s: Signals, dt: float) -> float:
        smoothed = self._smooth(max(0.0, min(100.0, s.load)), dt)
        want = self.desired(smoothed, s.fullscreen)
        delta = want - self.target
        direction = (delta > 0) - (delta < 0)
        reached_end = want in (0.0, 1.0) and abs(delta) > 1e-9
        if abs(delta) >= self.deadband or (reached_end and abs(delta) >= self.quantum - 1e-9):
            reversing = self._last_direction and direction != self._last_direction
            too_soon = self._last_change_t is not None and s.t - self._last_change_t < self.dwell_s
            if not (reversing and too_soon):
                self.target = want
                self._last_change_t = s.t
                self._last_direction = direction
        load_txt = f"Load {smoothed:.0f}%"
        if s.fullscreen and want <= self.game_floor + 1e-9 and self.target >= self.game_floor - 1e-9:
            self.reason = f"{load_txt} · full-screen app"
        else:
            self.reason = load_txt
        return self.target


class AutoController(LevelController):
    """Activity-following level: 1 while you're active, 0 after ``hold_s`` seconds of inactivity."""

    def __init__(self, active_window_s: float = 3.0, hold_s: float = 6.0, busy_load: float = 60.0) -> None:
        super().__init__()
        self.active_window_s = float(active_window_s)
        self.hold_s = float(hold_s)
        self.busy_load = float(busy_load)
        self.target = 0.0
        self._last_active_t: float | None = None
        self.smoothed: float | None = None

    def reset(self, level: float | None = None) -> None:
        self._last_active_t = None
        self.smoothed = None
        if level is not None:
            self.target = level

    def update(self, s: Signals, dt: float) -> float:
        if self.smoothed is None:
            self.smoothed = s.load
        else:
            k = 1.0 - (1.0 - 0.3) ** max(0.0, dt)
            self.smoothed += (s.load - self.smoothed) * k
        typing = s.idle_s is not None and s.idle_s < self.active_window_s
        busy = self.smoothed >= self.busy_load
        if typing or s.fullscreen or busy:
            self._last_active_t = s.t
            self.target = 1.0
            if s.fullscreen:
                self.reason = "Full-screen app"
            elif typing:
                self.reason = "You're active"
            else:
                self.reason = f"Busy CPU ({self.smoothed:.0f}%)"
            return self.target
        quiet_for = None if self._last_active_t is None else s.t - self._last_active_t
        if quiet_for is None or quiet_for >= self.hold_s:
            self.target = 0.0
            if s.idle_s is not None:
                self.reason = f"Idle {_fmt_idle(s.idle_s)} · cooling"
            else:
                self.reason = "Idle · cooling"
        else:
            self.reason = "Just active · holding"
        return self.target


def _fmt_idle(seconds: float) -> str:
    secs = int(max(0.0, seconds))
    if secs < 60:
        return f"{secs}s"
    if secs < 3600:
        return f"{secs // 60}m"
    return f"{secs // 3600}h"


def controller_for(mode: Mode) -> LevelController:
    """A fresh level controller for *mode*'s behavior and tuning."""
    if mode.behavior == "glide":
        return GlideController(
            low_load=mode.tune("low_load", 12.0),
            high_load=mode.tune("high_load", 65.0),
            game_floor=mode.tune("game_floor", 0.7),
        )
    if mode.behavior == "auto":
        return AutoController(
            active_window_s=mode.tune("active_window_s", 3.0),
            hold_s=mode.tune("hold_s", 6.0),
            busy_load=mode.tune("busy_load", 60.0),
        )
    return FixedController()


# =========================================================================== ramp


@dataclass
class ProfileRamp:
    """The applied profile, moving towards a target at limited rates."""

    rates: RampRates = field(default_factory=RampRates)
    max_cpu: float | None = None
    min_cpu: float | None = None
    epp: float | None = None
    boost: str | None = None
    cooling: str | None = None

    @property
    def initialized(self) -> bool:
        """False until the first target is set."""
        return self.max_cpu is not None

    def snap(self, target: CpuProfile) -> None:
        """Jump straight to *target* (first apply, or switching set to instant)."""
        self.max_cpu = float(target.max_cpu)
        self.min_cpu = float(target.min_cpu)
        self.epp = float(target.epp)
        self.boost = target.boost
        self.cooling = target.cooling

    @staticmethod
    def _approach(current: float, target: float, up: float, down: float, dt: float) -> float:
        if target > current:
            return min(target, current + up * dt)
        return max(target, current - down * dt)

    def step(self, target: CpuProfile, dt: float) -> CpuProfile:
        """Advance by *dt* seconds towards *target*; return the (rounded) current profile."""
        if not self.initialized:
            self.snap(target)
            return self.current()
        r = self.rates
        assert self.max_cpu is not None and self.min_cpu is not None and self.epp is not None
        self.max_cpu = self._approach(self.max_cpu, target.max_cpu, r.up, r.down, dt)
        self.min_cpu = self._approach(self.min_cpu, target.min_cpu, r.up, r.down, dt)
        # EPP: lower = faster, so "up" (more performance) is a decrease.
        self.epp = self._approach(self.epp, target.epp, r.down * 2, r.up * 2, dt)
        settled = abs(self.max_cpu - target.max_cpu) <= 3.0
        if target.boost != self.boost:
            more = BOOST_LEVELS.index(target.boost) > BOOST_LEVELS.index(self.boost or "off")
            if more or settled:
                self.boost = target.boost
        if target.cooling != self.cooling:
            more = COOLING_POLICIES.index(target.cooling) > COOLING_POLICIES.index(self.cooling or "passive")
            if more or settled:
                self.cooling = target.cooling
        return self.current()

    def current(self) -> CpuProfile:
        """The current (rounded) profile."""
        assert self.max_cpu is not None and self.min_cpu is not None and self.epp is not None
        return CpuProfile(
            max_cpu=round(self.max_cpu),
            min_cpu=round(min(self.min_cpu, self.max_cpu)),
            boost=self.boost or "on",
            cooling=self.cooling or "active",
            epp=round(self.epp),
        )

    def at_target(self, target: CpuProfile) -> bool:
        """True once every value has reached *target*."""
        return self.initialized and self.current() == target


# =========================================================================== governor


@dataclass(frozen=True)
class Decision:
    """The outcome of one :meth:`Governor.tick`."""

    #: The profile to write now, or None when nothing needs writing this tick.
    apply_ac: CpuProfile | None
    apply_dc: CpuProfile | None
    #: Where the ramp currently is (AC values; what the UI shows as "CPU limit").
    current: CpuProfile
    #: Where it is heading.
    target: CpuProfile
    level: float
    reason: str
    thermal_limited: bool = False

    @property
    def wrote(self) -> bool:
        """True when this tick produced a write."""
        return self.apply_ac is not None


class Governor:
    """Combines the active mode's controller, the thermal guard, the ramp and write throttling."""

    def __init__(self, mode: Mode, rates: RampRates | None = None, thermal: ThermalGuard | None = None) -> None:
        self.mode = mode
        self.controller: LevelController = controller_for(mode)
        self.thermal = thermal or ThermalGuard()
        self.ramp = ProfileRamp(rates or RampRates())
        self.ramp_dc = ProfileRamp(rates or RampRates())
        self._last_t: float | None = None
        self._last_written: tuple[CpuProfile, CpuProfile] | None = None
        self._last_write_t: float | None = None
        self.level: float = 1.0 if mode.behavior == "fixed" else 0.0

    # ------------------------------------------------------------------ configuration
    @property
    def rates(self) -> RampRates:
        """Current ramp rates."""
        return self.ramp.rates

    def set_rates(self, rates: RampRates) -> None:
        """Change the soft-switching speed (takes effect on the next tick)."""
        self.ramp.rates = rates
        self.ramp_dc.rates = rates

    def set_mode(self, mode: Mode) -> None:
        """Switch modes. The applied values keep ramping from where they are (soft switch)."""
        if mode == self.mode:
            return
        previous_level = self.level
        self.mode = mode
        self.controller = controller_for(mode)
        # Adaptive → adaptive keeps its level so the switch continues smoothly.
        self.controller.reset(previous_level if mode.is_adaptive else 1.0)
        self._last_write_t = None  # allow the first step of the new mode right away

    def force_rewrite(self) -> None:
        """Make the next tick write the current profile again (e.g. after the plan was recreated)."""
        self._last_written = None
        self._last_write_t = None

    # ------------------------------------------------------------------ tick
    def tick(self, s: Signals) -> Decision:
        """Advance to ``s.t`` and decide what to apply."""
        dt = 1.0 if self._last_t is None else max(0.0, min(10.0, s.t - self._last_t))
        self._last_t = s.t
        level = self.controller.update(s, dt)
        reason = self.controller.reason
        thermal_limited = False
        if self.mode.is_adaptive:
            cap = self.thermal.update(s.temp_c, dt)
            if cap < level:
                level = cap
                thermal_limited = True
                reason = f"Hot ({s.temp_c:.0f}°C) · easing off" if s.temp_c is not None else "Easing off"
        else:
            self.thermal.update(s.temp_c, dt)
        self.level = level

        target_ac = self.mode.profile_at(level, on_ac=True)
        target_dc = self.mode.profile_at(level, on_ac=False)
        current_ac = self.ramp.step(target_ac, dt)
        current_dc = self.ramp_dc.step(target_dc, dt)

        write = self._should_write(current_ac, current_dc, target_ac, target_dc, s.t)
        if write:
            self._last_written = (current_ac, current_dc)
            self._last_write_t = s.t
        return Decision(
            apply_ac=current_ac if write else None,
            apply_dc=current_dc if write else None,
            current=current_dc if not s.on_ac else current_ac,
            target=target_dc if not s.on_ac else target_ac,
            level=level,
            reason=reason,
            thermal_limited=thermal_limited,
        )

    def _should_write(
        self,
        ac: CpuProfile,
        dc: CpuProfile,
        target_ac: CpuProfile,
        target_dc: CpuProfile,
        t: float,
    ) -> bool:
        last = self._last_written
        if last is None:
            return True
        if (ac, dc) == last:
            return False
        last_ac, last_dc = last
        # Discrete changes (boost, cooling) always go out immediately.
        if (ac.boost, ac.cooling, dc.boost, dc.cooling) != (last_ac.boost, last_ac.cooling, last_dc.boost, last_dc.cooling):
            return True
        # Reaching the target is always written exactly.
        if ac == target_ac and dc == target_dc:
            return True
        r = self.ramp.rates
        if self._last_write_t is not None and t - self._last_write_t < r.min_interval:
            return False
        big = max(
            abs(ac.max_cpu - last_ac.max_cpu),
            abs(dc.max_cpu - last_dc.max_cpu),
            abs(ac.min_cpu - last_ac.min_cpu),
        )
        return big >= r.min_step or abs(ac.epp - last_ac.epp) >= 10
