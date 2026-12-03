"""Settings, the history repository, exports and the demo seeder."""

from __future__ import annotations

import csv
import io
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from pc_cooler.core.analytics import MinuteRow, SwitchRow
from pc_cooler.core.hotkeys import DEFAULT_HOTKEYS
from pc_cooler.data import export
from pc_cooler.data.repository import Repository
from pc_cooler.data.settings import Settings, SettingsStore

# ============================================================================ settings


def test_settings_defaults(settings_store: SettingsStore) -> None:
    s = settings_store.settings
    assert s.active_mode == "glide" and s.switching == "smooth" and s.restore_on_exit
    assert s.hotkeys == DEFAULT_HOTKEYS
    assert not s.launch_at_login and not s.brightness_control


def test_settings_update_validates_and_persists(settings_store: SettingsStore, data_dir: Path) -> None:
    changed: list[str] = []
    settings_store.changed.connect(changed.append)
    assert settings_store.update(switching="gentle", thermal_limit_c=85) == ["switching", "thermal_limit_c"]
    assert settings_store.update(switching="gentle") == []
    assert changed == ["switching", "thermal_limit_c"]
    with pytest.raises(ValueError):
        settings_store.update(switching="warp")
    with pytest.raises(ValueError):
        settings_store.update(thermal_limit_c=200)
    with pytest.raises(ValueError):
        settings_store.update(nonsense=True)
    settings_store.flush()
    saved = json.loads((data_dir / "settings.json").read_text(encoding="utf-8"))
    assert saved["switching"] == "gentle" and saved["thermal_limit_c"] == 85
    again = SettingsStore(data_dir / "settings.json")
    assert again.get("switching") == "gentle"


def test_settings_load_ignores_bad_values_and_merges_new_hotkeys(qapp: Any, data_dir: Path) -> None:
    path = data_dir / "settings.json"
    path.write_text(json.dumps({
        "theme": "neon",
        "history_days": 30,
        "hotkeys": {"cycle": "Ctrl+Alt+K", "mode:arctic": ""},
    }), encoding="utf-8")
    store = SettingsStore(path)
    assert store.get("theme") == Settings().theme
    assert store.get("history_days") == 30
    hk = store.get("hotkeys")
    assert hk["cycle"] == "Ctrl+Alt+K" and hk["mode:arctic"] == "" and hk["mode:turbo"] == "Ctrl+Alt+Shift+4"


def test_settings_survive_a_corrupt_file(qapp: Any, data_dir: Path) -> None:
    path = data_dir / "settings.json"
    path.write_text("{not json", encoding="utf-8")
    assert SettingsStore(path).get("active_mode") == "glide"


def test_get_returns_copies(settings_store: SettingsStore) -> None:
    hk = settings_store.get("hotkeys")
    hk["cycle"] = "Ctrl+Alt+Z"
    assert settings_store.get("hotkeys")["cycle"] == "Ctrl+Alt+Shift+C"


def test_reset(settings_store: SettingsStore) -> None:
    settings_store.update(theme="light")
    settings_store.reset("theme")
    assert settings_store.get("theme") == Settings().theme


# ============================================================================ repository


def _row(minute: int, mode: str = "glide", seconds: float = 30, cap: float = 60, temp: float | None = 50) -> MinuteRow:
    dt = datetime(2026, 11, 18, 9, minute, tzinfo=timezone.utc)
    return MinuteRow(ts=int(dt.timestamp()), local=dt.strftime("%Y-%m-%dT%H:%M"), mode=mode, seconds=seconds,
                     cool_seconds=seconds, cap_avg=cap, load_avg=10, load_max=20, freq_avg=2000, temp_avg=temp,
                     temp_max=temp, on_ac=True)


def test_repository_merges_partial_minutes(repo: Repository) -> None:
    repo.add_minutes([_row(0, cap=60, temp=50)])
    repo.add_minutes([_row(0, cap=80, temp=None)])
    (row,) = repo.minutes(0)
    assert row.seconds == 60 and row.cap_avg == pytest.approx(70)
    assert row.temp_avg == 50  # a missing reading does not drag the average
    assert repo.counts() == (1, 0)


def test_repository_ranges_switches_labels_prune(repo: Repository) -> None:
    repo.add_minutes([_row(m, "arctic" if m < 3 else "turbo") for m in range(6)])
    repo.add_switch(_row(3).ts, "2026-11-18T09:03:00", "arctic", "turbo", "hotkey")
    repo.add_switch(_row(5).ts, "2026-11-18T09:05:00", "turbo", "glide", "rule: game.exe is running")
    repo.remember_labels([("arctic", "Arctic", "#6FD3FF")])
    assert [r.mode for r in repo.minutes_local("2026-11-18T09:02", "2026-11-18T09:04")] == ["arctic", "turbo"]
    assert [s.to_mode for s in repo.switches("2026-11-18T00:00")] == ["glide", "turbo"]  # newest first
    assert len(repo.switches("2026-11-18T00:00", limit=1)) == 1
    assert repo.labels() == {"arctic": ("Arctic", "#6FD3FF")}
    assert repo.first_local() == "2026-11-18T09:00"
    assert repo.prune(_row(2).ts) == 2
    assert repo.counts() == (4, 2)
    repo.clear()
    assert repo.counts() == (0, 0) and repo.labels()


def test_repository_quarantines_a_damaged_database(data_dir: Path) -> None:
    db = data_dir / "pc_cooler.db"
    db.write_bytes(b"this is not a database" * 100)
    repo = Repository(db)
    try:
        assert repo.recovered_from is not None and repo.recovered_from.exists()
        repo.add_minutes([_row(0)])
        assert repo.counts() == (1, 0)
    finally:
        repo.close()


def test_repository_closed_is_harmless(repo: Repository) -> None:
    repo.close()
    repo.add_minutes([_row(0)])
    assert repo.minutes(0) == [] and repo.counts() == (0, 0)
    repo.close()


def test_repository_uses_wal(repo: Repository) -> None:
    mode = repo.conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert str(mode).lower() == "wal"
    assert isinstance(repo.conn, sqlite3.Connection)


# ============================================================================ export


def test_minutes_csv() -> None:
    text = export.minutes_csv([_row(0, temp=None)], {"glide": "Glide"})
    rows = list(csv.reader(io.StringIO(text)))
    assert tuple(rows[0]) == export.MINUTE_COLUMNS
    assert rows[1][:4] == ["2026-11-18T09:00", "glide", "Glide", "30"]
    assert rows[1][9] == ""  # no temperature -> empty, never a made-up number
    assert rows[1][-1] == "ac"


def test_switches_csv_oldest_first() -> None:
    sw = [SwitchRow(20, "b", "arctic", "turbo", "hotkey"), SwitchRow(10, "a", None, "arctic", "startup")]
    rows = list(csv.reader(io.StringIO(export.switches_csv(sw, {"turbo": "Turbo"}))))
    assert rows[1] == ["a", "", "arctic", "arctic", "startup"]
    assert rows[2][3] == "Turbo"


def test_json_export_and_write(tmp_path: Path) -> None:
    doc = json.loads(export.to_json([_row(0)], [SwitchRow(1, "x", None, "glide", "startup")], {"glide": "Glide"},
                                    extra={"range": "24h"}))
    assert doc["app"] == "PC Cooler" and doc["range"] == "24h"
    assert doc["minutes"][0]["cpu_limit_avg_pct"] == 60
    assert doc["switches"][0]["to_mode"] == "glide"
    path = tmp_path / "x.csv"
    export.write_export(path, "a,b\n")
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    jpath = tmp_path / "x.json"
    export.write_export(jpath, "{}")
    assert jpath.read_bytes() == b"{}"


# ============================================================================ demo seeder


def test_seed_demo_is_deterministic_and_plausible(tmp_path: Path) -> None:
    from tools.seed_demo import seed_demo

    now = datetime(2026, 11, 18, 16, 40)
    a = Repository(tmp_path / "a.db")
    b = Repository(tmp_path / "b.db")
    try:
        n1, s1 = seed_demo(a, now, days=10, seed=3)
        n2, s2 = seed_demo(b, now, days=10, seed=3)
        assert (n1, s1) == (n2, s2) and n1 > 500 and s1 > 10
        rows = a.minutes(0)
        assert {r.mode for r in rows} <= {"arctic", "focus", "glide", "turbo", "auto"}
        assert all(r.local < "2026-11-18T16:40" for r in rows)
        assert all(30 <= (r.temp_avg or 0) <= 100 for r in rows)
        assert all(5 <= (r.cap_avg or 0) <= 100 for r in rows)
        switches = a.switches("2000-01-01T00:00")
        assert all(sw.from_mode != sw.to_mode for sw in switches)
    finally:
        a.close()
        b.close()
