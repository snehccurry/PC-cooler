"""The local history database (SQLite, ``pc_cooler.db``).

Tables (schema version 1, ``PRAGMA user_version``):

``minutes``
    One row per minute *and mode*: how many seconds were sampled, how many of them were "cool"
    (CPU held below full speed), and averages of the applied CPU limit, load, effective clock and
    temperature (NULL when no reading). ``ts`` is the epoch of the minute's start, ``local`` its
    local time ``YYYY-MM-DDTHH:MM`` (used for grouping by hour/day).
``switches``
    Every mode change: when, from, to and why (``hotkey``, ``tray``, ``app``, ``rule``, …).
``mode_labels``
    The last known name and colour of every mode key seen, so history stays readable after a
    custom mode is renamed or deleted.

A damaged database file is set aside (``pc_cooler.corrupt-<time>.db``) and a fresh one started;
the history is a convenience, never a reason not to start. Old rows are pruned after
``history_days``.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from pc_cooler.core.analytics import MinuteRow, SwitchRow

__all__ = ["SCHEMA_VERSION", "Repository", "open_connection"]

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS minutes (
    ts            INTEGER NOT NULL,
    local         TEXT    NOT NULL,
    mode          TEXT    NOT NULL,
    seconds       REAL    NOT NULL,
    cool_seconds  REAL    NOT NULL DEFAULT 0,
    cap_avg       REAL,
    load_avg      REAL,
    load_max      REAL,
    freq_avg      REAL,
    temp_avg      REAL,
    temp_max      REAL,
    on_ac         INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (ts, mode)
);
CREATE INDEX IF NOT EXISTS minutes_local ON minutes(local);
CREATE TABLE IF NOT EXISTS switches (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        INTEGER NOT NULL,
    local     TEXT    NOT NULL,
    from_mode TEXT,
    to_mode   TEXT    NOT NULL,
    reason    TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS switches_ts ON switches(ts);
CREATE TABLE IF NOT EXISTS mode_labels (
    mode  TEXT PRIMARY KEY,
    name  TEXT NOT NULL,
    color TEXT NOT NULL
);
"""


def open_connection(path: Path | str) -> sqlite3.Connection:
    """Open (creating if needed) and migrate the database at *path*."""
    conn = sqlite3.connect(str(path), timeout=5.0)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise sqlite3.DatabaseError(f"Database schema {version} is newer than this PC Cooler ({SCHEMA_VERSION})")
        conn.executescript(_SCHEMA)
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        conn.commit()
    except sqlite3.Error:
        conn.close()  # a leaked handle would keep the file locked on Windows
        raise
    return conn


def _minute_row(r: sqlite3.Row) -> MinuteRow:
    return MinuteRow(
        ts=int(r["ts"]),
        local=str(r["local"]),
        mode=str(r["mode"]),
        seconds=float(r["seconds"]),
        cool_seconds=float(r["cool_seconds"]),
        cap_avg=r["cap_avg"],
        load_avg=r["load_avg"],
        load_max=r["load_max"],
        freq_avg=r["freq_avg"],
        temp_avg=r["temp_avg"],
        temp_max=r["temp_max"],
        on_ac=bool(r["on_ac"]),
    )


class Repository:
    """Reads and writes the history. ``path=":memory:"`` for an in-memory database."""

    def __init__(self, path: Path | str) -> None:
        self.path = path
        self.recovered_from: Path | None = None
        try:
            self.conn = open_connection(path)
            if str(path) != ":memory:":
                ok = self.conn.execute("PRAGMA quick_check").fetchone()[0]
                if ok != "ok":
                    raise sqlite3.DatabaseError(f"quick_check: {ok}")
        except sqlite3.DatabaseError:
            if str(path) == ":memory:":
                raise
            stale = getattr(self, "conn", None)
            if stale is not None:
                stale.close()  # release the file so it can be moved aside
            log.exception("The history database is damaged; starting a fresh one")
            self.recovered_from = self._quarantine(Path(path))
            self.conn = open_connection(path)
        self.closed = False

    @staticmethod
    def _quarantine(path: Path) -> Path | None:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = path.with_name(f"pc_cooler.corrupt-{stamp}.db")
        try:
            path.replace(target)
            for suffix in ("-wal", "-shm"):
                side = Path(str(path) + suffix)
                if side.exists():
                    side.unlink()
            return target
        except OSError:
            log.exception("Could not move the damaged database aside")
            return None

    # ------------------------------------------------------------------ writes
    def add_minutes(self, rows: Iterable[MinuteRow]) -> None:
        """Insert or merge minute rows (merging adds seconds and re-weights the averages)."""
        rows = list(rows)
        if not rows or self.closed:
            return
        with self.conn:
            for r in rows:
                existing = self.conn.execute("SELECT * FROM minutes WHERE ts=? AND mode=?", (r.ts, r.mode)).fetchone()
                if existing is not None:
                    r = _merge(_minute_row(existing), r)
                self.conn.execute(
                    "INSERT OR REPLACE INTO minutes(ts, local, mode, seconds, cool_seconds, cap_avg, load_avg, "
                    "load_max, freq_avg, temp_avg, temp_max, on_ac) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        r.ts,
                        r.local,
                        r.mode,
                        r.seconds,
                        r.cool_seconds,
                        r.cap_avg,
                        r.load_avg,
                        r.load_max,
                        r.freq_avg,
                        r.temp_avg,
                        r.temp_max,
                        int(r.on_ac),
                    ),
                )

    def add_switch(self, ts: int, local: str, from_mode: str | None, to_mode: str, reason: str) -> None:
        """Record a mode change."""
        if self.closed:
            return
        with self.conn:
            self.conn.execute(
                "INSERT INTO switches(ts, local, from_mode, to_mode, reason) VALUES (?,?,?,?,?)",
                (int(ts), local, from_mode, to_mode, reason),
            )

    def remember_labels(self, labels: Iterable[tuple[str, str, str]]) -> None:
        """Store (mode, name, colour) so history stays readable."""
        if self.closed:
            return
        with self.conn:
            self.conn.executemany("INSERT OR REPLACE INTO mode_labels(mode, name, color) VALUES (?,?,?)", list(labels))

    def prune(self, before_ts: int) -> int:
        """Delete rows older than *before_ts*; returns the number of minute rows removed."""
        if self.closed:
            return 0
        with self.conn:
            n = self.conn.execute("DELETE FROM minutes WHERE ts < ?", (int(before_ts),)).rowcount
            self.conn.execute("DELETE FROM switches WHERE ts < ?", (int(before_ts),))
        return int(n)

    def clear(self) -> None:
        """Delete all history (keeps mode labels)."""
        with self.conn:
            self.conn.execute("DELETE FROM minutes")
            self.conn.execute("DELETE FROM switches")

    # ------------------------------------------------------------------ reads
    def minutes(self, start_ts: int, end_ts: int | None = None) -> list[MinuteRow]:
        """Minute rows with ``start_ts <= ts < end_ts`` in time order."""
        if self.closed:
            return []
        if end_ts is None:
            cur = self.conn.execute("SELECT * FROM minutes WHERE ts >= ? ORDER BY ts, mode", (int(start_ts),))
        else:
            cur = self.conn.execute(
                "SELECT * FROM minutes WHERE ts >= ? AND ts < ? ORDER BY ts, mode", (int(start_ts), int(end_ts))
            )
        return [_minute_row(r) for r in cur.fetchall()]

    def minutes_local(self, start_local: str, end_local: str | None = None) -> list[MinuteRow]:
        """Minute rows by local time string range (``start <= local < end``)."""
        if self.closed:
            return []
        if end_local is None:
            cur = self.conn.execute("SELECT * FROM minutes WHERE local >= ? ORDER BY local, mode", (start_local,))
        else:
            cur = self.conn.execute(
                "SELECT * FROM minutes WHERE local >= ? AND local < ? ORDER BY local, mode", (start_local, end_local)
            )
        return [_minute_row(r) for r in cur.fetchall()]

    def switches(self, start_local: str, end_local: str | None = None, limit: int | None = None) -> list[SwitchRow]:
        """Mode changes in a local time range, newest first."""
        if self.closed:
            return []
        sql = "SELECT * FROM switches WHERE local >= ?"
        args: list[Any] = [start_local]
        if end_local is not None:
            sql += " AND local < ?"
            args.append(end_local)
        sql += " ORDER BY ts DESC, id DESC"
        if limit is not None:
            sql += f" LIMIT {int(limit)}"
        return [
            SwitchRow(int(r["ts"]), str(r["local"]), r["from_mode"], str(r["to_mode"]), str(r["reason"]))
            for r in self.conn.execute(sql, args).fetchall()
        ]

    def labels(self) -> dict[str, tuple[str, str]]:
        """mode → (name, colour) for every mode seen."""
        if self.closed:
            return {}
        return {str(r["mode"]): (str(r["name"]), str(r["color"])) for r in self.conn.execute("SELECT * FROM mode_labels")}

    def counts(self) -> tuple[int, int]:
        """(minute rows, switches) — for Settings → Data."""
        if self.closed:
            return 0, 0
        m = self.conn.execute("SELECT COUNT(*) FROM minutes").fetchone()[0]
        s = self.conn.execute("SELECT COUNT(*) FROM switches").fetchone()[0]
        return int(m), int(s)

    def first_local(self) -> str | None:
        """Local time of the oldest minute row."""
        if self.closed:
            return None
        row = self.conn.execute("SELECT MIN(local) FROM minutes").fetchone()
        return row[0] if row and row[0] else None

    def close(self) -> None:
        """Checkpoint and close."""
        if self.closed:
            return
        try:
            self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass
        self.conn.close()
        self.closed = True


def _merge(a: MinuteRow, b: MinuteRow) -> MinuteRow:
    total = a.seconds + b.seconds

    def avg(x: float | None, wx: float, y: float | None, wy: float) -> float | None:
        if x is None:
            return y
        if y is None:
            return x
        return (x * wx + y * wy) / (wx + wy) if wx + wy > 0 else None

    def mx(x: float | None, y: float | None) -> float | None:
        vals: Sequence[float] = [v for v in (x, y) if v is not None]
        return max(vals) if vals else None

    return MinuteRow(
        ts=a.ts,
        local=a.local,
        mode=a.mode,
        seconds=total,
        cool_seconds=a.cool_seconds + b.cool_seconds,
        cap_avg=avg(a.cap_avg, a.seconds, b.cap_avg, b.seconds),
        load_avg=avg(a.load_avg, a.seconds, b.load_avg, b.seconds),
        load_max=mx(a.load_max, b.load_max),
        freq_avg=avg(a.freq_avg, a.seconds, b.freq_avg, b.seconds),
        temp_avg=avg(a.temp_avg, a.seconds, b.temp_avg, b.seconds),
        temp_max=mx(a.temp_max, b.temp_max),
        on_ac=b.on_ac,
    )
