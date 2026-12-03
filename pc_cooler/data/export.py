"""CSV and JSON export of the history (Insights → Export).

Columns are documented in the README. Empty cells mean "not measured" (for example temperature
on a PC without a sensor).
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pc_cooler import __version__
from pc_cooler.core.analytics import MinuteRow, SwitchRow

__all__ = ["MINUTE_COLUMNS", "SWITCH_COLUMNS", "minutes_csv", "switches_csv", "to_json", "write_export"]

MINUTE_COLUMNS: tuple[str, ...] = (
    "local_time",
    "mode",
    "mode_name",
    "seconds",
    "cool_seconds",
    "cpu_limit_avg_pct",
    "cpu_load_avg_pct",
    "cpu_load_max_pct",
    "cpu_freq_avg_mhz",
    "temp_avg_c",
    "temp_max_c",
    "power",
)
SWITCH_COLUMNS: tuple[str, ...] = ("local_time", "from_mode", "to_mode", "to_name", "reason")


def _num(value: float | None, digits: int = 1) -> str:
    return "" if value is None else f"{value:.{digits}f}"


def minutes_csv(rows: Sequence[MinuteRow], names: dict[str, str] | None = None) -> str:
    """The minute history as CSV text."""
    names = names or {}
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(MINUTE_COLUMNS)
    for r in rows:
        w.writerow(
            [
                r.local,
                r.mode,
                names.get(r.mode, r.mode),
                _num(r.seconds, 0),
                _num(r.cool_seconds, 0),
                _num(r.cap_avg),
                _num(r.load_avg),
                _num(r.load_max),
                _num(r.freq_avg, 0),
                _num(r.temp_avg),
                _num(r.temp_max),
                "ac" if r.on_ac else "battery",
            ]
        )
    return buf.getvalue()


def switches_csv(rows: Sequence[SwitchRow], names: dict[str, str] | None = None) -> str:
    """The mode-switch history as CSV text (oldest first)."""
    names = names or {}
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(SWITCH_COLUMNS)
    for r in sorted(rows, key=lambda s: s.ts):
        w.writerow([r.local, r.from_mode or "", r.to_mode, names.get(r.to_mode, r.to_mode), r.reason])
    return buf.getvalue()


def to_json(
    minutes: Sequence[MinuteRow],
    switches: Sequence[SwitchRow],
    names: dict[str, str] | None = None,
    extra: dict[str, Any] | None = None,
) -> str:
    """Everything as one JSON document."""
    doc: dict[str, Any] = {
        "app": "PC Cooler",
        "version": __version__,
        "modes": names or {},
        "minutes": [
            {
                "local_time": r.local,
                "mode": r.mode,
                "seconds": r.seconds,
                "cool_seconds": r.cool_seconds,
                "cpu_limit_avg_pct": r.cap_avg,
                "cpu_load_avg_pct": r.load_avg,
                "cpu_load_max_pct": r.load_max,
                "cpu_freq_avg_mhz": r.freq_avg,
                "temp_avg_c": r.temp_avg,
                "temp_max_c": r.temp_max,
                "power": "ac" if r.on_ac else "battery",
            }
            for r in minutes
        ],
        "switches": [
            {"local_time": s.local, "from_mode": s.from_mode, "to_mode": s.to_mode, "reason": s.reason}
            for s in sorted(switches, key=lambda s: s.ts)
        ],
    }
    if extra:
        doc.update(extra)
    return json.dumps(doc, indent=2, ensure_ascii=False)


def write_export(path: Path, text: str) -> None:
    """Write *text* to *path* (UTF-8; CSV gets a BOM so Excel detects the encoding)."""
    encoding = "utf-8-sig" if path.suffix.lower() == ".csv" else "utf-8"
    path.write_text(text, encoding=encoding, newline="")
