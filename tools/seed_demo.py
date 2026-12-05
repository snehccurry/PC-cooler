"""Seed realistic demo history into a PC Cooler database.

Used for README screenshots, manual QA and UI tests::

    python tools/seed_demo.py --data-dir C:\\Temp\\pcc-demo [--days 35] [--now 2026-11-18T16:40] [--seed 7]
    set PCCOOLER_DATA_DIR=C:\\Temp\\pcc-demo && python -m pc_cooler --demo

or from Python::

    from tools.seed_demo import seed_demo
    seed_demo(repo, clock.now(), days=35)

The data is **simulated** (deterministic for a given seed and *now*): a laptop that is used on
weekdays for work (mostly Focus and Glide), sometimes for reading in Arctic, and in the evenings
for games (Turbo, partly switched on by an app rule), with lunch breaks, days off and a few
battery sessions. Temperatures follow the load and the mode's CPU limit in a plausible way. It is
only for showing the UI; it is never presented as a measurement of a real machine. Timestamps
treat local times as UTC, like :class:`pc_cooler.core.clock.FakeClock` without a time zone.
"""

from __future__ import annotations

import argparse
import math
import random
import sys
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pc_cooler.core.analytics import MinuteRow  # noqa: E402
from pc_cooler.core.modes import BUILTIN_MODES  # noqa: E402
from pc_cooler.data.repository import Repository  # noqa: E402

__all__ = ["seed_demo", "main"]

BASE_MHZ = 2400.0
_FMT = "%Y-%m-%dT%H:%M"


def _ts(dt: datetime) -> int:
    return int(dt.replace(tzinfo=timezone.utc).timestamp())


# (mode, minutes, typical load, load spread, on_ac, reason)
Block = tuple[str, int, float, float, bool, str]


def _day_plan(day: datetime, rng: random.Random) -> list[tuple[datetime, Block]]:
    """A day's sessions as (start, block)."""
    weekday = day.weekday() < 5
    plan: list[tuple[datetime, Block]] = []
    if weekday and rng.random() < 0.92:
        start = day.replace(hour=8, minute=rng.choice((40, 50, 55, 58)))
        plan.append((start, ("focus", rng.randint(110, 150), 18, 10, True, "app")))
        t = start + timedelta(minutes=plan[-1][1][1])
        plan.append((t, ("glide", rng.randint(60, 100), 30, 25, True, "hotkey")))
        t += timedelta(minutes=plan[-1][1][1] + rng.randint(35, 60))  # lunch: laptop asleep
        afternoon = "glide" if rng.random() < 0.65 else "auto"
        plan.append((t, (afternoon, rng.randint(150, 220), 26, 22, rng.random() > 0.2, "hotkey")))
        t += timedelta(minutes=plan[-1][1][1])
        if rng.random() < 0.55:
            plan.append((t, ("arctic", rng.randint(25, 60), 7, 4, rng.random() > 0.5, "hotkey")))
    elif rng.random() < 0.7:
        start = day.replace(hour=rng.choice((10, 11, 12)), minute=rng.randint(0, 50))
        plan.append((start, ("arctic", rng.randint(60, 150), 6, 4, rng.random() > 0.4, "app")))
    # evening
    if rng.random() < (0.55 if weekday else 0.8):
        start = day.replace(hour=rng.choice((19, 20, 21)), minute=rng.randint(0, 45))
        reason = "rule: steam.exe is running" if rng.random() < 0.6 else "hotkey"
        plan.append((start, ("turbo", rng.randint(50, 150), 68, 14, True, reason)))
        end = start + timedelta(minutes=plan[-1][1][1])
        if rng.random() < 0.6:
            plan.append((end, ("arctic", rng.randint(20, 50), 5, 3, True, "rule-ended" if reason.startswith("rule") else "hotkey")))
    return plan


def _cap_for(mode: str, load: float, on_ac: bool, level_state: list[float]) -> tuple[float, bool]:
    """(CPU limit, cooling?) for a minute in *mode* at *load*; Glide/Auto keep a smoothed level."""
    m = next(x for x in BUILTIN_MODES if x.key == mode)
    if m.behavior == "fixed":
        cap = float(m.high.max_cpu)
        cooling = m.high.is_cooling
    else:
        if m.behavior == "glide":
            want = max(0.0, min(1.0, (load - 12.0) / (65.0 - 12.0)))
        else:
            want = 1.0 if load > 15 else 0.0
        lvl = level_state[0]
        lvl += (want - lvl) * (0.6 if want > lvl else 0.15)
        level_state[0] = lvl
        prof = m.profile_at(lvl, True)
        cap = float(prof.max_cpu)
        cooling = prof.is_cooling
    if not on_ac:
        cap = min(cap, float(m.battery_max))
        cooling = cooling or cap < 100
    return cap, cooling


def _temp_for(load: float, cap: float, boost_off: bool, prev: float, rng: random.Random) -> float:
    effective = load * (0.55 + 0.45 * cap / 100.0) * (0.85 if boost_off else 1.0)
    target = 42.0 + 0.48 * effective + (6.0 if cap >= 100 and not boost_off else 0.0)
    return prev + (target - prev) * 0.35 + rng.uniform(-0.6, 0.6)


def seed_demo(repo: Repository, now: datetime, *, days: int = 35, seed: int = 7) -> tuple[int, int]:
    """Write *days* days of history ending at *now*; returns (minute rows, switches)."""
    rng = random.Random(seed)
    rows: list[MinuteRow] = []
    switches: list[tuple[int, str, str | None, str, str]] = []
    first = datetime(now.year, now.month, now.day) - timedelta(days=days - 1)
    prev_mode: str | None = None
    temp = 45.0
    level = [0.0]
    for d in range(days):
        day = first + timedelta(days=d)
        for start, (mode, minutes, load0, spread, on_ac, reason) in _day_plan(day, rng):
            if start >= now:
                break
            if mode != prev_mode:
                switches.append((_ts(start), start.strftime("%Y-%m-%dT%H:%M:%S"), prev_mode, mode, reason))
            prev_mode = mode
            m = next(x for x in BUILTIN_MODES if x.key == mode)
            for i in range(minutes):
                t = start + timedelta(minutes=i)
                if t >= now - timedelta(minutes=1):
                    break
                wave = math.sin(i / 9.0 + d) * 0.5 + 0.5
                burst = spread * (1.6 if rng.random() < 0.08 else 1.0)
                load = max(1.0, min(98.0, load0 + (wave - 0.5) * burst + rng.uniform(-spread / 3, spread / 3)))
                cap, cooling = _cap_for(mode, load, on_ac, level)
                boost_off = (m.high.boost == "off") or (m.is_adaptive and cap < 75)
                temp = _temp_for(load, cap, boost_off, temp, rng)
                freq = BASE_MHZ * (0.45 + 0.012 * load) * (cap / 100.0 + 0.25) * (0.8 if boost_off else 1.25)
                rows.append(MinuteRow(
                    ts=_ts(t), local=t.strftime(_FMT), mode=mode, seconds=60.0,
                    cool_seconds=60.0 if cooling else 0.0, cap_avg=round(cap, 1), load_avg=round(load, 1),
                    load_max=round(min(100.0, load + rng.uniform(3, 18)), 1), freq_avg=round(freq, 0),
                    temp_avg=round(temp, 1), temp_max=round(temp + rng.uniform(0.5, 4.0), 1), on_ac=on_ac,
                ))
            # asleep after the block: cool down
            temp = max(40.0, temp - 12.0)
    repo.remember_labels((m.key, m.name, m.color) for m in BUILTIN_MODES)
    repo.add_minutes(rows)
    for ts, local, a, b, reason in switches:
        repo.add_switch(ts, local, a, b, reason)
    return len(rows), len(switches)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed simulated PC Cooler history (demo only).")
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--days", type=int, default=35)
    parser.add_argument("--now", default=None, help="ISO time the history ends at (default: now)")
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args(argv)
    now = datetime.fromisoformat(args.now) if args.now else datetime.now().replace(second=0, microsecond=0)
    args.data_dir.mkdir(parents=True, exist_ok=True)
    repo = Repository(args.data_dir / "pc_cooler.db")
    try:
        n, s = seed_demo(repo, now, days=args.days, seed=args.seed)
    finally:
        repo.close()
    print(f"seeded {n} minutes and {s} mode switches into {args.data_dir / 'pc_cooler.db'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
