"""Insights: live gauges, time in each mode, CPU limit / load / temperature history, temperatures
per mode, the mode-switch log, and CSV/JSON export. Everything is computed from the local
database; nothing leaves the PC.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from PySide6.QtCore import QSize, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QVBoxLayout, QWidget

from pc_cooler import paths
from pc_cooler.core import analytics as an
from pc_cooler.data import export
from pc_cooler.services.engine import OFF_MODE, EngineState
from pc_cooler.ui import desktop, theme
from pc_cooler.ui.mode_style import OFF_COLOR, adapt_color, key_color, mode_color
from pc_cooler.ui.pages._kit import Legend
from pc_cooler.ui.widgets import (
    Button,
    Card,
    Label,
    ListRow,
    Menu,
    PageHeader,
    PageScroll,
    SegmentedControl,
)
from pc_cooler.ui.widgets.charts import HBarItem, HBarList
from pc_cooler.ui.widgets.gauge import Gauge
from pc_cooler.ui.widgets.line_chart import LineChart, Series
from pc_cooler.ui.widgets.stacked_bars import StackedBars, StackKey
from pc_cooler.ui.widgets.stat_card import StatCard

if TYPE_CHECKING:
    from pc_cooler.context import AppContext

__all__ = ["InsightsPage", "RANGE_OPTIONS", "BUCKETS"]

log = logging.getLogger(__name__)

RANGE_OPTIONS = [(k, label) for k, (label, _d) in an.RANGES.items()]
#: History chart resolution per range.
BUCKETS: dict[str, timedelta] = {"24h": timedelta(minutes=15), "7d": timedelta(hours=2), "30d": timedelta(hours=8)}
SWITCH_LIMIT = 40
_FMT = "%Y-%m-%dT%H:%M"


class InsightsPage(QWidget):
    """See module docstring."""

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.range_key = "24h"
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = PageScroll(1120)
        outer.addWidget(self.scroll)

        self.range = SegmentedControl(RANGE_OPTIONS, self.range_key)
        self.range.valueChanged.connect(self.set_range)
        self.export_button = Button("Export", "secondary", icon="download")
        self.export_button.clicked.connect(self._export_menu)
        self.header = PageHeader("Insights", [self.range, self.export_button],
                                 subtitle="How PC Cooler has been running your PC. Stored only on this PC.")
        self.scroll.add(self.header)

        # right now
        self.live_card = Card("Right now", padding=(16, 16, 16, 8))
        row = QHBoxLayout()
        row.setSpacing(6)
        self.g_load = Gauge("CPU load", "%", diameter=104)
        self.g_limit = Gauge("CPU limit", "%", diameter=104)
        self.g_clock = Gauge("Clock", "GHz", 0.0, 5.0, diameter=104, decimals=1)
        self.g_temp = Gauge("Temperature", "°C", 30.0, 100.0, diameter=104)
        for g in (self.g_load, self.g_limit, self.g_clock, self.g_temp):
            row.addWidget(g, 1)
        self.live_card.body.addLayout(row)
        self.scroll.add(self.live_card)

        # stats
        stats = QGridLayout()
        stats.setContentsMargins(0, 0, 0, 0)
        stats.setHorizontalSpacing(16)
        self.s_cool = StatCard("COOL TIME")
        self.s_cap = StatCard("AVERAGE CPU LIMIT")
        self.s_temp = StatCard("AVERAGE TEMPERATURE")
        self.s_switches = StatCard("MODE SWITCHES")
        for i, s in enumerate((self.s_cool, self.s_cap, self.s_temp, self.s_switches)):
            stats.addWidget(s, 0, i)
        wrap = QWidget()
        wrap.setLayout(stats)
        self.scroll.add(wrap)

        # time in mode
        self.mode_card = Card("Time in each mode", "Hover a bar for the exact split.")
        self.mode_legend = Legend()
        self.mode_card.set_action(self.mode_legend)
        self.bars = StackedBars(height=210)
        self.bars.set_empty_text("Nothing recorded in this range yet.")
        self.mode_card.body.addWidget(self.bars)
        self.scroll.add(self.mode_card)

        # history
        self.hist_card = Card("CPU limit, load and temperature", "Averages per time slot.")
        self.hist_legend = Legend()
        self.hist_card.set_action(self.hist_legend)
        self.history = LineChart(height=220)
        self.history.set_empty_text("Nothing recorded in this range yet.")
        self.hist_card.body.addWidget(self.history)
        self.scroll.add(self.hist_card)

        # temps by mode + switches side by side
        pair = QHBoxLayout()
        pair.setContentsMargins(0, 0, 0, 0)
        pair.setSpacing(16)
        self.temp_card = Card("Temperature by mode", "Average of the readings while each mode was in charge.")
        self.temps = HBarList()
        self.temp_card.body.addWidget(self.temps)
        self.temp_note = Label("", "caption", tone="muted")
        self.temp_note.setWordWrap(True)
        self.temp_card.body.addWidget(self.temp_note)
        self.temp_card.body.addStretch(1)
        pair.addWidget(self.temp_card, 1)
        self.switch_card = Card("Mode switches", "Newest first.")
        self.switch_host = QWidget()
        self.switch_list = QVBoxLayout(self.switch_host)
        self.switch_list.setContentsMargins(0, 0, 0, 0)
        self.switch_list.setSpacing(0)
        self.switch_card.body.addWidget(self.switch_host)
        self.switch_empty = Label("No mode switches in this range.", "caption", tone="muted")
        self.switch_card.body.addWidget(self.switch_empty)
        self.switch_card.body.addStretch(1)
        pair.addWidget(self.switch_card, 1)
        pw = QWidget()
        pw.setLayout(pair)
        self.scroll.add(pw)

        # privacy / files
        files = Card(padding=(20, 14, 20, 14))
        frow = QHBoxLayout()
        frow.setSpacing(10)
        note = Label("History is kept for the number of days set in Settings and never leaves this PC. "
                     "No telemetry, no accounts.", "caption", tone="muted")
        note.setWordWrap(True)
        frow.addWidget(note, 1)
        self.open_data = Button("Open data folder", "ghost", icon="folder", size="sm")
        self.open_data.clicked.connect(lambda: desktop.open_path(paths.data_dir()))
        self.open_logs = Button("Open logs folder", "ghost", icon="note", size="sm")
        self.open_logs.clicked.connect(lambda: desktop.open_path(paths.log_dir()))
        frow.addWidget(self.open_data)
        frow.addWidget(self.open_logs)
        files.body.addLayout(frow)
        self.scroll.add(files)

        self._switch_rows: list[ListRow] = []
        self._timer = QTimer(self)
        self._timer.setInterval(60_000)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        ctx.engine.ticked.connect(self._on_tick)
        theme.current().changed.connect(self.refresh)
        self.refresh()
        self._on_tick(ctx.engine.state(), force=True)

    # ------------------------------------------------------------------ API
    def on_shown(self) -> None:
        """Window callback."""
        self.refresh()

    def set_range(self, key: str) -> None:
        """Switch to range *key* (24h/7d/30d)."""
        if key not in an.RANGES:
            return
        self.range_key = key
        self.range.set_value(key)
        self.refresh()

    # ------------------------------------------------------------------ live
    def _on_tick(self, state: EngineState, force: bool = False) -> None:
        if not force and not self.isVisible():
            return
        sample = state.sample
        pal = theme.palette()
        if sample is not None:
            self.g_load.set_value(sample.load)
            if sample.freq_mhz is not None:
                base = self.ctx.probe.base_mhz or 2500
                self.g_clock.set_range(0.0, round(max(5.0, base / 1000.0 * 2.2)))
                self.g_clock.set_value(sample.freq_mhz / 1000.0)
            else:
                self.g_clock.set_unavailable("Not available")
            if sample.temp is not None:
                self.g_temp.set_value(sample.temp.celsius)
                self.g_temp.set_caption(sample.temp.label.split(" (")[0])
                self.g_temp.set_color(QColor(pal.warning) if sample.temp.celsius >= 85 else QColor(pal.accent))
            else:
                self.g_temp.set_unavailable("No sensor")
        if state.paused or state.applied is None:
            self.g_limit.set_unavailable("Paused")
        else:
            self.g_limit.set_color(mode_color(state.mode, pal))
            self.g_limit.set_value(state.applied.max_cpu)
            self.g_limit.set_caption(state.mode.name)

    # ------------------------------------------------------------------ history
    def _rows(self, start: datetime) -> tuple[list[an.MinuteRow], list[an.SwitchRow]]:
        ctx = self.ctx
        try:
            rows = ctx.repo.minutes_local(start.strftime(_FMT)) + ctx.recorder.pending_rows()
            switches = ctx.repo.switches(start.strftime(_FMT))
        except sqlite3.Error:
            log.warning("Could not read history", exc_info=True)
            return [], []
        return rows, switches

    def _colors(self) -> dict[str, str]:
        colors = {k: c for k, (_n, c) in self.ctx.repo.labels().items()}
        colors.update({m.key: m.color for m in self.ctx.engine.modes()})
        colors[OFF_MODE] = OFF_COLOR
        return colors

    def _names(self) -> dict[str, str]:
        names = {k: n for k, (n, _c) in self.ctx.repo.labels().items()}
        names.update(self.ctx.engine.mode_names())
        return names

    def refresh(self) -> None:
        """Recompute everything for the selected range."""
        now = self.ctx.clock.now()
        start = an.range_start(now, self.range_key)
        rows, switches = self._rows(start)
        real_switches = [s for s in switches if s.reason != "startup"]
        names = self._names()
        colors = self._colors()
        pal = theme.palette()
        summary = an.summarize(rows, real_switches)

        # stats
        self.s_cool.set_value(an.fmt_minutes(summary.cool_s))
        share = summary.cool_share
        self.s_cool.set_delta(None, f"{share * 100:.0f}% of {an.fmt_minutes(summary.tracked_s)} tracked" if share is not None
                              else "nothing tracked yet")
        self.s_cap.set_value(f"{summary.avg_cap:.0f}%" if summary.avg_cap is not None else "—")
        self.s_cap.set_delta(None, f"average load {summary.avg_load:.0f}%" if summary.avg_load is not None else "")
        if summary.avg_temp is not None:
            self.s_temp.set_value(f"{summary.avg_temp:.0f}°C")
            self.s_temp.set_delta(None, f"peak {summary.max_temp:.0f}°C" if summary.max_temp is not None else "")
        else:
            self.s_temp.set_value("—")
            self.s_temp.set_delta(None, "no temperature sensor")
        self.s_switches.set_value(str(summary.switches))
        top = names.get(summary.top_mode or "", summary.top_mode or "")
        self.s_switches.set_delta(None, f"most time in {top}" if top else "")

        # stacked bars
        hourly = self.range_key == "24h"
        stacked = an.stacked_by_bucket(rows, start, now, hourly)
        keys = [StackKey(m, names.get(m, m), key_color(m, colors, pal)) for m in stacked.modes]
        titles = [s.strftime("%H:00–%H:59") if hourly else s.strftime("%a %d %b") for s in stacked.starts]
        every = 3 if hourly else (1 if self.range_key == "7d" else 5)
        self.bars.set_data(stacked.labels, keys, stacked.values, titles=titles, label_every=every)
        self.mode_legend.set_items([(k.label, k.color, "dot") for k in keys[:6]])

        # history lines
        points = an.series(rows, start, now, BUCKETS[self.range_key])
        xs = [(p.start - start).total_seconds() for p in points]
        accent = QColor(pal.accent)
        cap_color = adapt_color("#A78BFA", pal)
        temp_color = QColor(pal.warning)
        series = [
            Series("Load", [p.load for p in points], accent, fill=True, width=1.6, fmt=lambda v: f"{v:.0f}%"),
            Series("CPU limit", [p.cap for p in points], cap_color, step=True, width=2.2, fmt=lambda v: f"{v:.0f}%"),
        ]
        legend = [("CPU load %", accent, "dot"), ("CPU limit %", cap_color, "line")]
        if any(p.temp is not None for p in points):
            series.append(Series("Temp", [p.temp for p in points], temp_color, width=1.8, dashed=True, fmt=lambda v: f"{v:.0f}°C"))
            legend.append(("Temperature °C", temp_color, "dash"))
        has_any = any(p.load is not None or p.cap is not None for p in points)
        total = (now - start).total_seconds()

        def x_fmt(v: float) -> str:
            t = start + timedelta(seconds=v)
            return t.strftime("%H:%M") if hourly else t.strftime("%d %b %H:%M")

        if hourly:
            first = start.replace(minute=0) + timedelta(hours=1)
            ticks = [(first + timedelta(hours=h) - start).total_seconds() for h in range(0, 24, 4)]
            tick_fmt = x_fmt
        else:
            days = 7 if self.range_key == "7d" else 30
            step = 1 if days == 7 else 5
            ticks = [float(d * 86400) for d in range(0, days, step)]

            def tick_fmt(v: float) -> str:
                return (start + timedelta(seconds=v)).strftime("%a %d" if days == 7 else "%d %b")
        self.history.set_data(xs if has_any else [], series if has_any else [], y_range=(0.0, 100.0),
                              x_fmt=tick_fmt, x_ticks=[t for t in ticks if t <= total])
        self.hist_legend.set_items(legend if has_any else [])

        # temperatures by mode
        temps = an.temps_by_mode(rows)
        items = []
        for t in temps:
            load = f", load {t.avg_load:.0f}%" if t.avg_load is not None else ""
            items.append(HBarItem(names.get(t.mode, t.mode), t.avg, f"{t.avg:.0f}°C avg · {t.peak:.0f}°C peak",
                                  key_color(t.mode, colors, pal),
                                  f"{an.fmt_minutes(t.minutes * 60)} of readings{load}"))
        self.temps.set_items(items)
        self.temps.setVisible(bool(items))
        if not items and summary.temp_minutes == 0:
            self.temp_note.setText(
                "No temperature readings in this range. PC Cooler only shows temperatures it actually "
                "measured; see Settings → Sensors for what was found on this PC."
            )
        elif not items:
            self.temp_note.setText("Needs at least 5 minutes of readings per mode.")
        else:
            cmp = an.coolest_vs_hottest(temps)
            lead = ""
            if cmp is not None:
                cool, hot, diff = cmp
                lead = (f"{names.get(cool.mode, cool.mode)} ran {diff:.0f}°C cooler on average than "
                        f"{names.get(hot.mode, hot.mode)}. ")
            self.temp_note.setText(
                lead + "These are plain averages of real readings: each mode ran different workloads "
                "(average load is shown when you hover a row), so treat them as a guide, not a lab test."
            )

        # switches
        self._fill_switches(real_switches[:SWITCH_LIMIT], names, colors)

    def _fill_switches(self, switches: list[an.SwitchRow], names: dict[str, str], colors: dict[str, str]) -> None:
        for r in self._switch_rows:
            r.setParent(None)  # type: ignore[call-overload]
            r.deleteLater()
        self._switch_rows = []
        today = self.ctx.clock.now().strftime("%Y-%m-%d")
        for i, s in enumerate(switches[:8]):
            row = ListRow(48, separator=i < min(len(switches), 8) - 1, clickable=False, padding=(0, 6))
            when = s.local[11:16] if s.local.startswith(today) else f"{s.local[8:10]}/{s.local[5:7]} {s.local[11:16]}"
            t = Label(when, "label", tone="muted")
            t.setFixedWidth(84)
            row.add_leading(t)
            src = names.get(s.from_mode or "", s.from_mode or "start")
            row.set_title(f"{src} → {names.get(s.to_mode, s.to_mode)}", "label")
            row.set_subtitle(_reason_text(s.reason))
            self.switch_list.addWidget(row)
            self._switch_rows.append(row)
        more = len(switches) - 8
        self.switch_empty.setText("No mode switches in this range." if not switches else
                                  (f"+ {more} earlier (included in exports)" if more > 0 else ""))
        self.switch_empty.setVisible(not switches or more > 0)
        self.switch_host.setVisible(bool(switches))

    # ------------------------------------------------------------------ export
    def _export_menu(self) -> None:
        menu = Menu(self)
        menu.add_action("History as CSV (per minute)", lambda: self.export("minutes_csv"), icon="download")
        menu.add_action("Mode switches as CSV", lambda: self.export("switches_csv"), icon="download")
        menu.add_action("Everything as JSON", lambda: self.export("json"), icon="download")
        menu.add_separator()
        menu.add_action("Open exports folder", lambda: desktop.open_path(paths.exports_dir()), icon="folder")
        menu.popup_below(self.export_button, "right")

    def export(self, kind: str) -> str | None:
        """Write the selected range to the exports folder; returns the path (None on error)."""
        now = self.ctx.clock.now()
        start = an.range_start(now, self.range_key)
        rows, switches = self._rows(start)
        names = self._names()
        stamp = now.strftime("%Y%m%d-%H%M")
        if kind == "minutes_csv":
            text, name = export.minutes_csv(rows, names), f"pc-cooler-history-{self.range_key}-{stamp}.csv"
        elif kind == "switches_csv":
            text, name = export.switches_csv(switches, names), f"pc-cooler-switches-{self.range_key}-{stamp}.csv"
        else:
            extra = {"range": self.range_key, "exported_at": now.isoformat(timespec="seconds")}
            text, name = export.to_json(rows, switches, names, extra), f"pc-cooler-{self.range_key}-{stamp}.json"
        path = paths.exports_dir() / name
        try:
            export.write_export(path, text)
        except OSError as exc:
            log.exception("Export failed")
            if self.ctx.window is not None:
                self.ctx.window.show_toast(f"Couldn't save the export: {exc}", "error")
            return None
        log.info("Exported %s", path)
        if self.ctx.window is not None:
            self.ctx.window.show_toast(f"Saved {name}", "success", "Show",
                                       lambda: desktop.open_path(path.parent))
        return str(path)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(1000, 800)


def _reason_text(reason: str) -> str:
    """Human wording for a stored switch reason."""
    table = {
        "app": "You, in the app",
        "tray": "You, from the tray",
        "hotkey": "You, with a hotkey",
        "cli": "Command line",
        "startup": "PC Cooler started",
        "paused": "Control paused",
        "resumed": "Control resumed",
        "mode deleted": "The mode was deleted",
        "plan changed in Windows": "Another power plan was picked in Windows",
        "rule-ended": "The app closed, rule ended",
    }
    if reason.startswith("rule: "):
        return "App rule: " + reason[6:]
    return table.get(reason, reason.capitalize())
