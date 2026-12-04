"""Dashboard: the mode in charge, live gauges, the last 10 minutes and today at a glance."""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime
from typing import TYPE_CHECKING

from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPainterPath, QPaintEvent
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from pc_cooler.core import analytics as an
from pc_cooler.core.hotkeys import mode_action
from pc_cooler.core.modes import Mode
from pc_cooler.services.engine import OFF_MODE, EngineState
from pc_cooler.ui import fonts, theme
from pc_cooler.ui.mode_style import OFF_COLOR, boost_text, cooling_text, key_color, mode_color, paint_mode_tile
from pc_cooler.ui.pages._kit import Legend, ModeChooser
from pc_cooler.ui.widgets import Button, Card, InlineBanner, Label, LinkButton, PageHeader, PageScroll, Toggle
from pc_cooler.ui.widgets._common import fill_rounded
from pc_cooler.ui.widgets.gauge import Gauge
from pc_cooler.ui.widgets.line_chart import Band, LineChart, Series
from pc_cooler.ui.widgets.stat_card import StatCard

if TYPE_CHECKING:
    from pc_cooler.context import AppContext

__all__ = ["DashboardPage", "ModeHero", "ModeShareBar"]

log = logging.getLogger(__name__)

LIVE_WINDOW_S = 600
TODAY_REFRESH_MS = 30_000


class ModeHero(QWidget):
    """Big tile, mode name, tagline and the governor's explanation; CPU limit on the right."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._mode: Mode | None = None
        self._paused = False
        self._reason = ""
        self._cap: int | None = None
        self._target: int | None = None
        self._chips: list[str] = []
        self.setFixedHeight(96)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        theme.current().changed.connect(self.update)

    def set_state(self, mode: Mode, paused: bool, reason: str, cap: int | None, target: int | None, chips: list[str]) -> None:
        """Update everything at once (repaints only on change)."""
        key = (mode, paused, reason, cap, target, tuple(chips))
        if key == getattr(self, "_key", None):
            return
        self._key = key
        self._mode, self._paused, self._reason = mode, paused, reason
        self._cap, self._target, self._chips = cap, target, chips
        title = "Paused" if paused else mode.name
        self.setAccessibleName(title)
        self.setAccessibleDescription(f"{title}. {reason}. " + (f"CPU limit {cap}%." if cap is not None else ""))
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        pal = theme.palette()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        mode = None if self._paused else self._mode
        tile = QRectF(0, 8, 72, 72)
        paint_mode_tile(p, tile, mode, self.devicePixelRatioF(), strong=True, radius=18)
        right_w = 220.0
        tx = tile.right() + 18
        avail = self.width() - tx - right_w - 12
        f_title = fonts.font(26, 600)
        p.setFont(f_title)
        p.setPen(QColor(pal.text))
        title = "Paused" if self._paused or self._mode is None else self._mode.name
        p.drawText(QRectF(tx, 6, avail, 34), int(Qt.AlignmentFlag.AlignVCenter), title)
        f_tag = fonts.font(14, 500)
        p.setFont(f_tag)
        p.setPen(QColor(pal.text_muted))
        tagline = "Your own power plan is active" if self._paused or self._mode is None else self._mode.tagline
        p.drawText(QRectF(tx, 40, avail, 20), int(Qt.AlignmentFlag.AlignVCenter),
                   QFontMetricsF(f_tag).elidedText(tagline, Qt.TextElideMode.ElideRight, avail))
        # chips
        f_chip = fonts.font(12, 500)
        p.setFont(f_chip)
        fm = QFontMetricsF(f_chip)
        x = tx
        for chip in [self._reason, *self._chips]:
            if not chip:
                continue
            w = fm.horizontalAdvance(chip) + 18
            if x + w > tx + avail:
                break
            fill_rounded(p, QRectF(x, 66, w, 24), 12, pal.surface_alt, pal.border)
            p.setPen(QColor(pal.text_muted))
            p.drawText(QRectF(x, 66, w, 24), int(Qt.AlignmentFlag.AlignCenter), chip)
            x += w + 6
        # CPU limit on the right
        rx = self.width() - right_w
        f_micro = fonts.font(11, 600)
        p.setFont(f_micro)
        p.setPen(QColor(pal.text_muted))
        p.drawText(QRectF(rx, 8, right_w, 16), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), "CPU LIMIT")
        f_big = fonts.font(40, 600, tabular=True)
        p.setFont(f_big)
        color = mode_color(mode, pal) if mode is not None else QColor(pal.text_subtle)
        p.setPen(color)
        big = f"{self._cap}%" if self._cap is not None and not self._paused else "—"
        p.drawText(QRectF(rx, 22, right_w, 50), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), big)
        if self._target is not None and self._cap is not None and self._target != self._cap and not self._paused:
            arrow = "▲" if self._target > self._cap else "▼"
            note = f"{arrow} ramping to {self._target}%"
        elif self._paused:
            note = "Windows decides"
        else:
            note = "steady"
        p.setFont(fonts.font(12, 500, tabular=True))
        p.setPen(QColor(pal.text_muted))
        p.drawText(QRectF(rx, 72, right_w, 18), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), note)
        p.end()


class IconLabel(QWidget):
    """A small themed icon."""

    def __init__(self, name: str, size: int = 18, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._name = name
        self.setFixedSize(size, size)
        theme.current().changed.connect(self.update)

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        from pc_cooler.ui import icons

        pm = icons.pixmap(self._name, self.width(), QColor(theme.palette().text_muted), self.devicePixelRatioF())
        p = QPainter(self)
        p.drawPixmap(0, 0, pm)
        p.end()


class ModeShareBar(QWidget):
    """A single horizontal bar split by time per mode, with a legend under it."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._parts: list[tuple[str, float, QColor]] = []
        self.setFixedHeight(58)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        theme.current().changed.connect(self.update)

    def set_parts(self, parts: list[tuple[str, float, QColor]]) -> None:
        """(label, seconds, colour), largest first."""
        self._parts = [x for x in parts if x[1] > 0]
        total = sum(x[1] for x in self._parts)
        self.setAccessibleDescription(
            "; ".join(f"{label} {an.fmt_minutes(s)}" for label, s, _c in self._parts) if total else "No time recorded yet today."
        )
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        pal = theme.palette()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        bar = QRectF(0, 4, self.width(), 12)
        fill_rounded(p, bar, 6, pal.track)
        total = sum(s for _l, s, _c in self._parts)
        if total > 0:
            p.save()
            clip = QPainterPath()
            clip.addRoundedRect(bar, 6, 6)
            p.setClipPath(clip)
            x = bar.left()
            for _label, secs, color in self._parts:
                w = bar.width() * secs / total
                p.fillRect(QRectF(x, bar.top(), w + 0.5, bar.height()), color)
                x += w
            p.restore()
        f = fonts.font(12, 500)
        p.setFont(f)
        fm = QFontMetricsF(f)
        x = 0.0
        y = 30.0
        if not self._parts:
            p.setPen(QColor(pal.text_subtle))
            p.drawText(QRectF(0, y, self.width(), 20), int(Qt.AlignmentFlag.AlignVCenter), "Nothing recorded yet today.")
        for label, secs, color in self._parts:
            text = f"{label} {an.fmt_minutes(secs)}"
            w = fm.horizontalAdvance(text) + 14
            if x + w > self.width():
                break
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawEllipse(QRectF(x, y + 6, 8, 8))
            p.setPen(QColor(pal.text_muted))
            p.drawText(QRectF(x + 12, y, w, 20), int(Qt.AlignmentFlag.AlignVCenter), text)
            x += w + 14
        p.end()


class DashboardPage(QWidget):
    """See module docstring."""

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = PageScroll(1120)
        outer.addWidget(self.scroll)
        col = self.scroll

        self.pause_button = Button("Pause control", "secondary", icon="pause")
        self.pause_button.clicked.connect(ctx.engine.toggle_pause)
        self.header = PageHeader("Dashboard", [self.pause_button], subtitle="")
        col.add(self.header)

        self.banner = InlineBanner("info", "")
        self.banner.setVisible(False)
        col.add(self.banner)

        # hero + chooser
        hero_card = Card(padding=(24, 20, 24, 20))
        self.hero = ModeHero()
        hero_card.body.addWidget(self.hero)
        self.chooser = ModeChooser()
        self.chooser.chosen.connect(lambda k: ctx.engine.set_mode(k, "app"))
        hero_card.body.addSpacing(4)
        hero_card.body.addWidget(self.chooser)
        auto = QHBoxLayout()
        auto.setSpacing(10)
        self.auto_toggle = Toggle(ctx.settings.get("auto_game"), accessible_name="Automatic game mode")
        self.auto_toggle.clicked.connect(lambda: ctx.settings.update(auto_game=self.auto_toggle.isChecked()))
        self.auto_icon = IconLabel("gamepad", 18)
        self.auto_title = Label("Automatic game mode", "label")
        self.auto_text = Label("", "caption", tone="muted")
        self.auto_more = LinkButton("Games and rules", tone="accent")
        self.auto_more.clicked.connect(lambda: ctx.window.show_page("rules") if ctx.window is not None else None)
        auto.addWidget(self.auto_toggle)
        auto.addWidget(self.auto_icon)
        auto.addWidget(self.auto_title)
        auto.addWidget(self.auto_text, 1)
        auto.addWidget(self.auto_more)
        hero_card.body.addLayout(auto)
        col.add(hero_card)

        # gauges
        gauges_card = Card(padding=(16, 18, 16, 10))
        grid = QHBoxLayout()
        grid.setSpacing(8)
        self.g_load = Gauge("CPU load", "%")
        self.g_limit = Gauge("CPU limit", "%")
        self.g_clock = Gauge("Clock", "GHz", 0.0, 5.0, decimals=1)
        self.g_temp = Gauge("Temperature", "°C", 30.0, 100.0)
        for g in (self.g_load, self.g_limit, self.g_clock, self.g_temp):
            grid.addWidget(g, 1)
        gauges_card.body.addLayout(grid)
        col.add(gauges_card)

        # live chart
        self.live_card = Card("Last 10 minutes", "CPU load, the CPU limit PC Cooler applied, and the temperature when there's a sensor.")
        self.legend = Legend()
        self.live_card.set_action(self.legend)
        self.chart = LineChart(height=220)
        self.chart.set_empty_text("Collecting the first readings…")
        self.live_card.body.addWidget(self.chart)
        col.add(self.live_card)

        # today
        today = QGridLayout()
        today.setContentsMargins(0, 0, 0, 0)
        today.setHorizontalSpacing(16)
        today.setVerticalSpacing(16)
        self.s_cool = StatCard("COOL TIME TODAY")
        self.s_switches = StatCard("MODE SWITCHES TODAY")
        self.s_temp = StatCard("AVG TEMPERATURE TODAY")
        today.addWidget(self.s_cool, 0, 0)
        today.addWidget(self.s_switches, 0, 1)
        today.addWidget(self.s_temp, 0, 2)
        share_card = Card("Time in each mode today", padding=(20, 16, 20, 14))
        self.share = ModeShareBar()
        share_card.body.addWidget(self.share)
        today.addWidget(share_card, 1, 0, 1, 3)
        wrap = QWidget()
        wrap.setLayout(today)
        col.add(wrap)

        self._today_timer = QTimer(self)
        self._today_timer.setInterval(TODAY_REFRESH_MS)
        self._today_timer.timeout.connect(self.refresh_today)
        self._today_timer.start()

        engine = ctx.engine
        engine.ticked.connect(self._on_tick)
        engine.mode_changed.connect(lambda *_a: self.refresh())
        engine.paused_changed.connect(lambda *_a: self.refresh())
        engine.modes_changed.connect(self._rebuild_chooser)
        ctx.settings.changed.connect(self._on_setting)
        if ctx.power is not None:
            ctx.power.status_changed.connect(lambda *_a: self._update_banner())
            ctx.power.error.connect(lambda *_a: self._update_banner())
        theme.current().changed.connect(self.refresh)
        self._rebuild_chooser()
        self.refresh()
        self.refresh_today()

    # ------------------------------------------------------------------ updates
    def on_shown(self) -> None:
        """Called by the window when the page becomes visible."""
        self.refresh()
        self.refresh_today()

    def _on_setting(self, key: str) -> None:
        if key in ("hotkeys", "hotkeys_enabled", "cycle"):
            self._rebuild_chooser()
        if key in ("welcome_dismissed", "control_enabled"):
            self._update_banner()
        if key in ("auto_game", "game_mode"):
            self._update_auto(self.ctx.engine.state())

    def _rebuild_chooser(self) -> None:
        engine = self.ctx.engine
        hotkeys = self.ctx.settings.get("hotkeys") if self.ctx.settings.get("hotkeys_enabled") else {}
        keys = engine.cycle_keys()
        modes = [m for k in keys if (m := engine.mode(k)) is not None]
        self.chooser.set_modes(modes, {m.key: hotkeys.get(mode_action(m.key), "") for m in modes})
        self.chooser.set_current(None if engine.paused else engine.effective_key)

    def _on_tick(self, state: EngineState) -> None:
        if not self.isVisible():
            return
        self._apply_state(state)
        self._update_chart()

    def refresh(self) -> None:
        """Re-read everything from the engine."""
        self._apply_state(self.ctx.engine.state())
        self._update_chart()
        self._update_banner()

    def _apply_state(self, state: EngineState) -> None:
        mode = state.mode
        cap = state.applied.max_cpu if state.applied is not None else None
        target = state.target.max_cpu if state.target is not None else None
        chips: list[str] = []
        if state.applied is not None and not state.paused:
            chips.append(boost_text(state.applied.boost))
            chips.append(cooling_text(state.applied.cooling))
        sample = state.sample
        if sample is not None:
            chips.append("Plugged in" if sample.on_ac else "On battery")
        if state.override is not None and not state.paused:
            if state.override.trigger == "game":
                chips.insert(0, f"Game: {state.override.title or state.override.exe}")
            else:
                chips.insert(0, f"App rule: {state.override.reason}")
        self._update_auto(state)
        self.hero.set_state(mode, state.paused, "" if state.paused else state.reason, cap, target, chips)
        self.header.set_subtitle(self._subtitle(state))
        self.pause_button.setText("Resume control" if state.paused else "Pause control")
        self.pause_button.set_icon_name("play" if state.paused else "pause")
        self.chooser.set_current(None if state.paused else mode.key)

        pal = theme.palette()
        color = mode_color(None if state.paused else mode, pal)
        if sample is not None:
            self.g_load.set_value(sample.load)
            self.g_load.set_caption("all cores")
            if sample.freq_mhz is not None:
                top = max(5.0, (self.ctx.probe.base_mhz or 2500) / 1000.0 * 2.2)
                self.g_clock.set_range(0.0, round(top))
                self.g_clock.set_value(sample.freq_mhz / 1000.0)
                base = self.ctx.probe.base_mhz
                self.g_clock.set_caption(f"base {base / 1000:.1f} GHz" if base else "effective")
            else:
                self.g_clock.set_unavailable("Not available")
            if sample.temp is not None:
                self.g_temp.set_value(sample.temp.celsius)
                self.g_temp.set_caption(sample.temp.caption)
                self.g_temp.setToolTip(f"Source: {sample.temp.label}. The median of the last few seconds.")
                self.g_temp.set_color(QColor(pal.warning) if sample.temp.celsius >= 85 else QColor(pal.accent))
            else:
                status, _text = self.ctx.probe.temperature_status()
                self.g_temp.set_unavailable("Searching…" if status == "searching" else "Unavailable · see Settings")
                self.g_temp.setToolTip(_text)
        self.g_limit.set_color(color)
        if state.paused or cap is None:
            self.g_limit.set_unavailable("Windows decides")
        else:
            self.g_limit.set_value(cap)
            self.g_limit.set_target(target)
            self.g_limit.set_caption("thermal guard" if state.thermal_limited else (f"→ {target}%" if target != cap else "applied"))

    def _update_auto(self, state: EngineState) -> None:
        ctx = self.ctx
        on = bool(ctx.settings.get("auto_game"))
        if self.auto_toggle.isChecked() != on:
            self.auto_toggle.setChecked(on)
        game_mode = ctx.engine.mode(ctx.settings.get("game_mode"))
        gname = game_mode.name if game_mode else "Turbo"
        own = ctx.engine.mode(state.user_mode)
        game = ctx.rules.game if ctx.rules is not None else None
        if not on:
            text = f"Off · turn on to use {gname} while a game runs"
        elif game is not None and state.override is not None and state.override.trigger == "game":
            text = f"{game.title} detected · {gname} until it closes, then back to {own.name if own else 'your mode'}"
        elif game is not None:
            text = f"{game.title} detected · you picked a mode yourself, so it stays"
        else:
            text = f"On · games switch to {gname}, then back to {own.name if own else 'your mode'}"
        self.auto_text.setText(text)

    def _subtitle(self, state: EngineState) -> str:
        if state.paused:
            return "Control is paused. Windows is using your own power plan."
        status = state.power_status
        if status == "starting":
            return "Setting up the PC Cooler power plan…"
        if status == "error":
            return "The power plan couldn't be changed. See the banner below."
        return f"{state.mode.name} is in charge · {state.mode.summary()}"

    def _update_chart(self) -> None:
        pal = theme.palette()
        points = self.ctx.recorder.live_points(LIVE_WINDOW_S)
        if not points:
            self.chart.set_data([], [])
            self.legend.set_items([])
            return
        t_end = points[-1].t
        xs = [p.t - t_end for p in points]
        engine = self.ctx.engine
        accent = QColor(pal.accent)
        limit_color = mode_color(engine.current, pal)
        temp_color = QColor(pal.warning)
        series = [
            Series("Load", [p.load for p in points], accent, fill=True, width=1.6, fmt=lambda v: f"{v:.0f}%"),
            Series("Limit", [None if p.mode == OFF_MODE else p.cap for p in points], limit_color, step=True, width=2.4,
                   fmt=lambda v: f"{v:.0f}%"),
        ]
        legend = [("CPU load %", accent, "dot"), ("CPU limit %", limit_color, "line")]
        if any(p.temp_c is not None for p in points):
            series.append(Series("Temp", [p.temp_c for p in points], temp_color, width=1.6, dashed=True, fmt=lambda v: f"{v:.0f}°C"))
            legend.append(("Temperature °C", temp_color, "dash"))
        colors = {m.key: m.color for m in engine.modes()}
        bands: list[Band] = []
        start = xs[0]
        for i in range(1, len(points) + 1):
            if i == len(points) or points[i].mode != points[i - 1].mode:
                key = points[i - 1].mode
                c = key_color(key, colors, pal) if key != OFF_MODE else QColor(OFF_COLOR)
                c.setAlphaF(0.8)
                bands.append(Band(start, xs[i - 1] if i < len(points) else xs[-1], c, key))
                if i < len(points):
                    start = xs[i]

        def x_fmt(v: float) -> str:
            secs = int(round(-v))
            return "now" if secs <= 0 else f"-{secs // 60}:{secs % 60:02d}"

        self.chart.set_data(xs, series, bands=bands, y_range=(0.0, 100.0), x_fmt=x_fmt,
                            x_ticks=[-600, -480, -360, -240, -120, 0])
        self.legend.set_items(legend)

    def refresh_today(self) -> None:
        """Recompute today's cards from the history (+ the current minute)."""
        ctx = self.ctx
        now = ctx.clock.now()
        start = datetime(now.year, now.month, now.day).strftime("%Y-%m-%dT%H:%M")
        try:
            rows = ctx.repo.minutes_local(start) + ctx.recorder.pending_rows()
            switches = [s for s in ctx.repo.switches(start) if s.reason not in ("startup",)]
        except sqlite3.Error:
            log.debug("Could not read today's history", exc_info=True)
            rows, switches = [], []
        summary = an.summarize(rows, switches)
        self.s_cool.set_value(an.fmt_minutes(summary.cool_s))
        share = summary.cool_share
        self.s_cool.set_hint(f"{share * 100:.0f}% of tracked time" if share is not None else "")
        self.s_cool.set_delta(None, "time the CPU was held below full speed")
        self.s_switches.set_value(str(summary.switches))
        last = switches[0] if switches else None
        names = ctx.engine.mode_names()
        self.s_switches.set_delta(None, f"last: {names.get(last.to_mode, last.to_mode)} at {last.local[11:16]}" if last else "none yet")
        if summary.avg_temp is not None:
            self.s_temp.set_value(f"{summary.avg_temp:.0f}°C")
            self.s_temp.set_delta(None, f"peak {summary.max_temp:.0f}°C" if summary.max_temp is not None else "")
        else:
            self.s_temp.set_value("—")
            self.s_temp.set_delta(None, "no temperature sensor available")
        pal = theme.palette()
        colors = {k: c for k, (_n, c) in ctx.repo.labels().items()}
        colors.update({m.key: m.color for m in ctx.engine.modes()})
        parts = []
        for key, secs in an.time_by_mode(rows).items():
            label = names.get(key, key)
            color = key_color(key, colors, pal) if key != OFF_MODE else QColor(OFF_COLOR)
            parts.append((label, secs, color))
        self.share.set_parts(parts)

    def _update_banner(self) -> None:
        ctx = self.ctx
        b = self.banner
        status = ctx.power.status if ctx.power is not None else "off"
        if status == "error":
            b.set_tone("danger")
            b.set_text(f"PC Cooler couldn't change the power plan: {ctx.power.last_error if ctx.power else ''}")
            b.set_actions([("Try again", self._retry), ("Pause control", ctx.engine.pause)])
            b.set_dismissible(False)
            b.setVisible(True)
            return
        if ctx.engine.paused and status in ("external",):
            b.set_tone("warning")
            b.set_text("Another power plan was selected in Windows, so PC Cooler stepped aside.")
            b.set_actions([("Take back control", ctx.engine.resume)])
            b.set_dismissible(False)
            b.setVisible(True)
            return
        if ctx.demo:
            b.set_tone("accent")
            b.set_text("Preview mode: readings are simulated and no power settings are changed.")
            b.set_actions([])
            b.set_dismissible(False)
            b.setVisible(True)
            return
        if not ctx.settings.get("welcome_dismissed"):
            b.set_tone("info")
            b.set_text(
                "PC Cooler created its own power plan (a copy of Balanced) and tunes it for the mode you pick. "
                "Your original plan comes back when you pause or quit."
            )
            b.set_actions([("Got it", lambda: ctx.settings.update(welcome_dismissed=True))])
            b.set_dismissible(False)
            b.setVisible(True)
            return
        b.setVisible(False)

    def _retry(self) -> None:
        if self.ctx.power is not None:
            self.ctx.power.start()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(1000, 800)
