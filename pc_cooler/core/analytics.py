"""Pure aggregation for the Dashboard and Insights pages.

Inputs are :class:`MinuteRow` (one row per minute and mode, written by the telemetry recorder)
and :class:`SwitchRow` (every mode change). Times are bucketed by their *local* timestamp string
(``"YYYY-MM-DDTHH:MM"``), so the results don't depend on the machine's time zone handling.

Honesty rules, enforced here so every page follows them:

* **Cool time** is time PC Cooler held the processor below full speed (a CPU limit under 100 %
  or turbo boost off). It is not a temperature claim.
* Temperatures are only averaged over minutes that *have* a reading. Without readings every
  temperature result is None and the UI says so. Nothing is estimated or interpolated.
* Comparisons between modes are plain averages of what was measured while each mode was active;
  the UI explains that they also reflect what you were doing at the time.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

__all__ = [
    "RANGES",
    "MinuteRow",
    "SwitchRow",
    "Summary",
    "ModeTemp",
    "Stacked",
    "SeriesPoint",
    "range_start",
    "time_by_mode",
    "summarize",
    "stacked_by_bucket",
    "series",
    "temps_by_mode",
    "coolest_vs_hottest",
    "fmt_minutes",
    "nice_ticks",
    "matrix_has_early_hours",
    "heatmap_levels",
]

#: Insights ranges: key → (label, length).
RANGES: dict[str, tuple[str, timedelta]] = {
    "24h": ("24 hours", timedelta(hours=24)),
    "7d": ("7 days", timedelta(days=7)),
    "30d": ("30 days", timedelta(days=30)),
}

_LOCAL_FMT = "%Y-%m-%dT%H:%M"


@dataclass(frozen=True)
class MinuteRow:
    """One minute (or part of one) spent in one mode."""

    ts: int
    local: str
    mode: str
    seconds: float
    cool_seconds: float = 0.0
    cap_avg: float | None = None
    load_avg: float | None = None
    load_max: float | None = None
    freq_avg: float | None = None
    temp_avg: float | None = None
    temp_max: float | None = None
    on_ac: bool = True

    @property
    def when(self) -> datetime:
        """The local minute as a naive datetime."""
        return datetime.strptime(self.local[:16], _LOCAL_FMT)


@dataclass(frozen=True)
class SwitchRow:
    """A mode change."""

    ts: int
    local: str
    from_mode: str | None
    to_mode: str
    reason: str

    @property
    def when(self) -> datetime:
        """The local time as a naive datetime."""
        return datetime.strptime(self.local[:16], _LOCAL_FMT)


@dataclass(frozen=True)
class Summary:
    """Headline numbers for a range."""

    tracked_s: float
    cool_s: float
    avg_cap: float | None
    avg_load: float | None
    avg_temp: float | None
    max_temp: float | None
    switches: int
    top_mode: str | None
    temp_minutes: int

    @property
    def cool_share(self) -> float | None:
        """Cool time / tracked time (None without data)."""
        return self.cool_s / self.tracked_s if self.tracked_s > 0 else None


@dataclass(frozen=True)
class ModeTemp:
    """Temperature statistics for one mode (only minutes with a reading count)."""

    mode: str
    avg: float
    peak: float
    minutes: int
    avg_load: float | None


@dataclass
class Stacked:
    """Per-bucket seconds per mode (for the stacked time-in-mode chart)."""

    labels: list[str]
    starts: list[datetime]
    modes: list[str]
    values: list[dict[str, float]] = field(default_factory=list)

    def total(self, index: int) -> float:
        """All seconds in bucket *index*."""
        return sum(self.values[index].values())


@dataclass(frozen=True)
class SeriesPoint:
    """Averages over one time bucket (None where nothing was recorded)."""

    start: datetime
    cap: float | None
    load: float | None
    temp: float | None
    freq: float | None


def range_start(now: datetime, key: str) -> datetime:
    """Start of range *key* ending at *now*: rolling 24 h; 7d/30d start at a midnight."""
    _label, length = RANGES.get(key, RANGES["24h"])
    if key == "24h":
        return now.replace(second=0, microsecond=0) - length + timedelta(minutes=1)
    days = length.days
    return datetime(now.year, now.month, now.day) - timedelta(days=days - 1)


def _weighted(rows: Iterable[MinuteRow], attr: str) -> float | None:
    total = 0.0
    weight = 0.0
    for r in rows:
        v = getattr(r, attr)
        if v is None or r.seconds <= 0:
            continue
        total += float(v) * r.seconds
        weight += r.seconds
    return total / weight if weight > 0 else None


def time_by_mode(rows: Iterable[MinuteRow]) -> dict[str, float]:
    """mode → seconds, largest first."""
    out: dict[str, float] = {}
    for r in rows:
        out[r.mode] = out.get(r.mode, 0.0) + max(0.0, r.seconds)
    return dict(sorted(out.items(), key=lambda kv: (-kv[1], kv[0])))


def summarize(rows: Sequence[MinuteRow], switches: Sequence[SwitchRow] = ()) -> Summary:
    """Headline numbers over *rows* (and the number of *switches*)."""
    tracked = sum(max(0.0, r.seconds) for r in rows)
    cool = sum(max(0.0, min(r.cool_seconds, r.seconds)) for r in rows)
    temps = [r for r in rows if r.temp_avg is not None]
    peaks = [r.temp_max for r in rows if r.temp_max is not None]
    by_mode = time_by_mode(rows)
    return Summary(
        tracked_s=tracked,
        cool_s=cool,
        avg_cap=_weighted(rows, "cap_avg"),
        avg_load=_weighted(rows, "load_avg"),
        avg_temp=_weighted(temps, "temp_avg"),
        max_temp=max(peaks) if peaks else None,
        switches=len(switches),
        top_mode=next(iter(by_mode), None),
        temp_minutes=len({r.local[:16] for r in temps}),
    )


def _bucket_plan(start: datetime, end: datetime, hourly: bool) -> tuple[list[datetime], list[str]]:
    starts: list[datetime] = []
    labels: list[str] = []
    if hourly:
        t = start.replace(minute=0, second=0, microsecond=0)
        while t <= end:
            starts.append(t)
            labels.append(t.strftime("%H:00"))
            t += timedelta(hours=1)
    else:
        t = datetime(start.year, start.month, start.day)
        while t <= end:
            starts.append(t)
            labels.append(f"{t.day} {t.strftime('%b')}")
            t += timedelta(days=1)
    return starts, labels


def stacked_by_bucket(rows: Iterable[MinuteRow], start: datetime, end: datetime, hourly: bool) -> Stacked:
    """Seconds per mode for each hour (*hourly*) or day between *start* and *end* (inclusive)."""
    starts, labels = _bucket_plan(start, end, hourly)
    index = {s: i for i, s in enumerate(starts)}
    values: list[dict[str, float]] = [{} for _ in starts]
    totals: dict[str, float] = {}
    for r in rows:
        w = r.when
        key = w.replace(minute=0) if hourly else datetime(w.year, w.month, w.day)
        i = index.get(key)
        if i is None:
            continue
        values[i][r.mode] = values[i].get(r.mode, 0.0) + r.seconds
        totals[r.mode] = totals.get(r.mode, 0.0) + r.seconds
    modes = [m for m, _ in sorted(totals.items(), key=lambda kv: (-kv[1], kv[0]))]
    return Stacked(labels=labels, starts=starts, modes=modes, values=values)


def series(rows: Iterable[MinuteRow], start: datetime, end: datetime, bucket: timedelta) -> list[SeriesPoint]:
    """Averaged CPU limit, load, temperature and frequency per *bucket* from *start* to *end*."""
    step = bucket.total_seconds()
    if step <= 0:
        raise ValueError("bucket must be positive")
    n = int((end - start).total_seconds() // step) + 1
    groups: list[list[MinuteRow]] = [[] for _ in range(max(0, n))]
    for r in rows:
        offset = (r.when - start).total_seconds()
        if offset < 0:
            continue
        i = int(offset // step)
        if 0 <= i < n:
            groups[i].append(r)
    out: list[SeriesPoint] = []
    for i, g in enumerate(groups):
        out.append(
            SeriesPoint(
                start=start + timedelta(seconds=i * step),
                cap=_weighted(g, "cap_avg"),
                load=_weighted(g, "load_avg"),
                temp=_weighted([r for r in g if r.temp_avg is not None], "temp_avg"),
                freq=_weighted(g, "freq_avg"),
            )
        )
    return out


def temps_by_mode(rows: Iterable[MinuteRow], min_minutes: int = 5) -> list[ModeTemp]:
    """Average and peak temperature per mode, for modes with at least *min_minutes* of readings.

    Sorted coolest first.
    """
    groups: dict[str, list[MinuteRow]] = {}
    for r in rows:
        if r.temp_avg is None or r.seconds <= 0:
            continue
        groups.setdefault(r.mode, []).append(r)
    out: list[ModeTemp] = []
    for mode, g in groups.items():
        minutes = len({r.local[:16] for r in g})
        if minutes < min_minutes:
            continue
        avg = _weighted(g, "temp_avg")
        if avg is None:
            continue
        peak = max((r.temp_max if r.temp_max is not None else r.temp_avg) for r in g)
        out.append(ModeTemp(mode=mode, avg=avg, peak=float(peak), minutes=minutes, avg_load=_weighted(g, "load_avg")))
    out.sort(key=lambda m: (m.avg, m.mode))
    return out


def coolest_vs_hottest(temps: Sequence[ModeTemp]) -> tuple[ModeTemp, ModeTemp, float] | None:
    """(coolest, hottest, difference °C) when at least two modes have readings."""
    if len(temps) < 2:
        return None
    coolest, hottest = temps[0], temps[-1]
    return coolest, hottest, hottest.avg - coolest.avg


def fmt_minutes(seconds: float) -> str:
    """``"0m"``, ``"42m"``, ``"3h 05m"``, ``"27h"`` (from 24 h, whole hours)."""
    minutes = int(round(max(0.0, seconds) / 60.0))
    if minutes < 60:
        return f"{minutes}m"
    hours, rest = divmod(minutes, 60)
    if hours >= 24:
        return f"{hours}h"
    return f"{hours}h {rest:02d}m"


# --------------------------------------------------------------------------- chart helpers
# (used by the shared chart widgets in pc_cooler.ui.widgets.charts)

_TICK_STEPS_MIN: tuple[int, ...] = (15, 30, 60, 120, 180, 240, 360, 480, 720)


def nice_ticks(max_seconds: float, count: int = 4) -> list[int]:
    """*count* evenly spaced "nice" tick values in seconds starting at 0, top ≥ *max_seconds*."""
    count = max(2, int(count))
    top = max(0.0, float(max_seconds))
    for step_min in _TICK_STEPS_MIN:
        if step_min * 60 * (count - 1) >= top:
            return [i * step_min * 60 for i in range(count)]
    step = _TICK_STEPS_MIN[-1] * 60
    while step * (count - 1) < top:
        step *= 2
    return [i * step for i in range(count)]


def matrix_has_early_hours(matrix: Sequence[Sequence[float]], min_seconds: float = 60.0) -> bool:
    """True when at least a minute falls in 00:00–05:59 (heatmaps then show all 24 hours)."""
    return sum(row[h] for row in matrix for h in range(min(6, len(row)))) >= min_seconds


def heatmap_levels(matrix: Sequence[Sequence[float]]) -> list[list[int]]:
    """Quantize to levels 0..4: 0 = nothing, 1..4 = quarters of the busiest cell (ceil)."""
    peak = max((v for row in matrix for v in row), default=0.0)
    out: list[list[int]] = []
    for row in matrix:
        levels = []
        for v in row:
            if v <= 0 or peak <= 0:
                levels.append(0)
            else:
                levels.append(max(1, min(4, int(-(-4 * v // peak)))))
        out.append(levels)
    return out
