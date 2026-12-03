"""Telemetry recorder: per-minute history for Insights and a live buffer for the Dashboard.

Each tick adds one sample (load, frequency, temperature, the applied CPU limit and the mode). The
recorder sums them per local minute and mode and writes finished minutes to the
:class:`~pc_cooler.data.repository.Repository`. The last ``live_seconds`` of raw samples are kept
in memory for the Dashboard's live chart. Nothing leaves the computer.
"""

from __future__ import annotations

import logging
import sqlite3
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime

from pc_cooler.core.analytics import MinuteRow
from pc_cooler.core.clock import Clock
from pc_cooler.core.modes import CpuProfile
from pc_cooler.data.repository import Repository

__all__ = ["LivePoint", "Recorder"]

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class LivePoint:
    """One raw sample for the live chart."""

    t: float
    load: float
    cap: int
    target_cap: int
    freq_mhz: float | None
    temp_c: float | None
    mode: str
    level: float


@dataclass
class _Acc:
    ts: int
    local: str
    mode: str
    seconds: float = 0.0
    cool: float = 0.0
    cap: float = 0.0
    load: float = 0.0
    load_max: float = 0.0
    freq: float = 0.0
    freq_w: float = 0.0
    temp: float = 0.0
    temp_w: float = 0.0
    temp_max: float | None = None
    on_ac: bool = True

    def row(self) -> MinuteRow:
        s = self.seconds
        return MinuteRow(
            ts=self.ts,
            local=self.local,
            mode=self.mode,
            seconds=round(s, 2),
            cool_seconds=round(self.cool, 2),
            cap_avg=self.cap / s if s > 0 else None,
            load_avg=self.load / s if s > 0 else None,
            load_max=self.load_max if s > 0 else None,
            freq_avg=self.freq / self.freq_w if self.freq_w > 0 else None,
            temp_avg=self.temp / self.temp_w if self.temp_w > 0 else None,
            temp_max=self.temp_max,
            on_ac=self.on_ac,
        )


@dataclass
class Recorder:
    """Accumulates samples into minute rows and keeps a live buffer."""

    repo: Repository | None
    clock: Clock
    live_seconds: int = 600
    live: deque[LivePoint] = field(init=False)
    _accs: dict[str, _Acc] = field(default_factory=dict, init=False)
    _minute: str | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        self.live = deque(maxlen=max(10, int(self.live_seconds)))

    @staticmethod
    def _minute_key(now: datetime) -> str:
        return now.strftime("%Y-%m-%dT%H:%M")

    def add(
        self,
        *,
        dt: float,
        mode: str,
        applied: CpuProfile | None,
        target: CpuProfile | None,
        load: float,
        freq_mhz: float | None,
        temp_c: float | None,
        on_ac: bool,
        level: float = 1.0,
    ) -> None:
        """Add one sample covering *dt* seconds (capped at 5 s so a sleep gap isn't counted)."""
        dt = max(0.0, min(5.0, float(dt)))
        now = self.clock.now()
        t = self.clock.time()
        key = self._minute_key(now)
        if self._minute is not None and key != self._minute:
            self.flush()
        self._minute = key
        cap = applied.max_cpu if applied is not None else 100
        self.live.append(
            LivePoint(
                t=t,
                load=float(load),
                cap=int(cap),
                target_cap=int(target.max_cpu if target is not None else cap),
                freq_mhz=freq_mhz,
                temp_c=temp_c,
                mode=mode,
                level=level,
            )
        )
        if dt <= 0:
            return
        acc = self._accs.get(mode)
        if acc is None:
            minute_start = int(t - now.second - now.microsecond / 1e6)
            acc = _Acc(ts=minute_start, local=key, mode=mode)
            self._accs[mode] = acc
        acc.seconds += dt
        if applied is not None and applied.is_cooling:
            acc.cool += dt
        acc.cap += cap * dt
        acc.load += load * dt
        acc.load_max = max(acc.load_max, load)
        if freq_mhz is not None:
            acc.freq += freq_mhz * dt
            acc.freq_w += dt
        if temp_c is not None:
            acc.temp += temp_c * dt
            acc.temp_w += dt
            acc.temp_max = temp_c if acc.temp_max is None else max(acc.temp_max, temp_c)
        acc.on_ac = on_ac

    def pending_rows(self) -> list[MinuteRow]:
        """The current (unfinished) minute's rows."""
        return [a.row() for a in self._accs.values() if a.seconds > 0]

    def flush(self) -> None:
        """Write the current minute to the database and start a new one."""
        rows = self.pending_rows()
        self._accs.clear()
        if not rows or self.repo is None:
            return
        try:
            self.repo.add_minutes(rows)
        except sqlite3.Error:
            log.exception("Could not save history")

    def live_points(self, seconds: float | None = None) -> list[LivePoint]:
        """The live buffer (optionally only the last *seconds*)."""
        points = list(self.live)
        if seconds is None or not points:
            return points
        cutoff = points[-1].t - seconds
        return [p for p in points if p.t >= cutoff]
