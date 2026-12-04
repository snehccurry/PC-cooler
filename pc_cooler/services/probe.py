"""Everything the engine reads about the PC each tick, behind one interface.

:class:`SystemProbe` reads the real machine (read-only): CPU load, effective clock, input idle
time, the foreground app and whether it's full screen, the power source and the temperature
monitor. :class:`ScriptedProbe` produces values from a function of time; tests, the screenshot
tool and ``--demo`` use it.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from pc_cooler.platform import sensors, system
from pc_cooler.platform.sensors import TempReading

__all__ = ["Sample", "Probe", "SystemProbe", "ScriptedProbe", "demo_script"]


@dataclass(frozen=True)
class Sample:
    """One reading of the PC."""

    t: float
    load: float
    freq_mhz: float | None = None
    idle_s: float | None = None
    foreground: str | None = None
    fullscreen: bool = False
    on_ac: bool = True
    temp: TempReading | None = None
    foreground_path: str | None = None
    foreground_pid: int | None = None
    exclusive: bool = False

    @property
    def temp_c(self) -> float | None:
        """Temperature in °C, or None."""
        return None if self.temp is None else self.temp.celsius


class Probe(Protocol):
    """Source of :class:`Sample` s."""

    base_mhz: float | None

    def sample(self, t: float) -> Sample:
        """Read everything now (*t* is the engine's clock time)."""
        ...

    def temperature_status(self) -> tuple[str, str]:
        """``(state, text)``: ``"ok"`` + source, ``"searching"`` or ``"unavailable"`` + why."""
        ...

    def running_processes(self) -> set[str]:
        """Lower-case names of running processes."""
        ...

    def is_running(self, exe: str, pid: int | None = None) -> bool:
        """True while program *exe* (process *pid*, when known) still runs."""
        ...

    def close(self) -> None:
        """Release resources."""
        ...


class SystemProbe:
    """The real PC (Windows; degrades gracefully elsewhere)."""

    def __init__(self, temperature: sensors.TemperatureMonitor | None = None) -> None:
        sensors.prime_cpu_load()
        self._freq = sensors.CpuFrequency()
        self.base_mhz = self._freq.base_mhz
        self.temperature = temperature or sensors.TemperatureMonitor()
        self._ac = True
        self._ac_checked: float | None = None

    def sample(self, t: float) -> Sample:
        self.temperature.poll()
        if self._ac_checked is None or t - self._ac_checked >= 10.0 or t < self._ac_checked:
            self._ac = system.on_ac_power()
            self._ac_checked = t
        fg = system.foreground()
        return Sample(
            t=t,
            load=sensors.cpu_load(),
            freq_mhz=self._freq.read(),
            idle_s=system.idle_seconds(),
            foreground=fg.exe,
            fullscreen=fg.fullscreen,
            on_ac=self._ac,
            temp=self.temperature.latest(),
            foreground_path=fg.path,
            foreground_pid=fg.pid,
            exclusive=fg.exclusive,
        )

    def temperature_status(self) -> tuple[str, str]:
        return self.temperature.status()

    def running_processes(self) -> set[str]:
        return sensors.running_process_names()

    def is_running(self, exe: str, pid: int | None = None) -> bool:
        return system.process_alive(pid, exe)

    def close(self) -> None:
        self._freq.close()
        self.temperature.close()


@dataclass
class ScriptedProbe:
    """Values from a script ``t → dict`` (keys of :class:`Sample` plus ``temp_c``).

    Missing keys use the attributes below, which tests can also set directly.
    """

    script: Callable[[float], dict] | None = None
    load: float = 10.0
    freq_mhz: float | None = 2400.0
    idle_s: float | None = 60.0
    foreground: str | None = None
    fullscreen: bool = False
    on_ac: bool = True
    temp_c: float | None = None
    temp_source: str = "sim"
    base_mhz: float | None = 2400.0
    processes: set[str] = field(default_factory=set)
    temp_state: tuple[str, str] | None = None
    foreground_path: str | None = None
    exclusive: bool = False

    def sample(self, t: float) -> Sample:
        values = self.script(t) if self.script is not None else {}
        temp_c = values.get("temp_c", self.temp_c)
        return Sample(
            t=t,
            load=float(values.get("load", self.load)),
            freq_mhz=values.get("freq_mhz", self.freq_mhz),
            idle_s=values.get("idle_s", self.idle_s),
            foreground=values.get("foreground", self.foreground),
            fullscreen=bool(values.get("fullscreen", self.fullscreen)),
            on_ac=bool(values.get("on_ac", self.on_ac)),
            temp=None if temp_c is None else TempReading(float(temp_c), self.temp_source, t),
            foreground_path=values.get("foreground_path", self.foreground_path),
            exclusive=bool(values.get("exclusive", self.exclusive)),
        )

    def temperature_status(self) -> tuple[str, str]:
        if self.temp_state is not None:
            return self.temp_state
        if self.temp_c is None and self.script is None:
            return "unavailable", "No temperature sensor (simulated readings)."
        return "ok", sensors.SOURCE_LABELS.get(self.temp_source, self.temp_source)

    def running_processes(self) -> set[str]:
        return set(self.processes)

    def is_running(self, exe: str, pid: int | None = None) -> bool:
        name = exe.lower()
        return name in {p.lower() for p in self.processes} or (self.foreground or "").lower() == name

    def close(self) -> None:
        pass


def demo_script(t: float) -> dict:
    """A plausible-looking workload for ``--demo`` and screenshots (labelled "Simulated" in the UI)."""
    burst = max(0.0, math.sin(t / 47.0)) ** 3
    wobble = 0.5 + 0.5 * math.sin(t / 7.3) * math.sin(t / 3.1)
    load = 8 + 55 * burst + 10 * wobble
    return {
        "load": load,
        "freq_mhz": 1400 + 32 * load,
        "idle_s": 1.0 if burst > 0.2 else 40.0,
        "temp_c": 48 + 0.38 * load,
    }
