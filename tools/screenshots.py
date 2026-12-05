"""Render deterministic screenshots of PC Cooler, offscreen.

Seeds simulated history (``tools/seed_demo.py``) into a temporary data directory, pins a
FakeClock, builds the real app (``create_context`` → ``create_main_window`` → ``start_services``)
on the **fake** power backend and a scripted probe, on Qt's offscreen platform, then saves PNGs
with ``QWidget.grab()``. The real screen is never captured and nothing in Windows is changed::

    python tools/screenshots.py                    # the README set → docs/screenshots/ (2×)
    python tools/screenshots.py --out build/shots --scale 1
    python tools/screenshots.py --only hero-dark.png,toast-dark.png
    python tools/screenshots.py --list

The window is 1280×800 logical pixels; floating things (the mode toast, the tray menu) are
composited on a neutral desktop-like backdrop. Output is deterministic: fixed clock, seed and
workload script, reduce-motion on, background timers stopped.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import sys
import tempfile
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = REPO_ROOT / "docs" / "screenshots"
DEFAULT_SCALE = 2.0

#: The moment the screenshots show: a Wednesday afternoon.
NOW = datetime(2026, 11, 18, 16, 40)
#: Live simulation before NOW (fills the "Last 10 minutes" chart).
LIVE_SECONDS = 660
SEED = 7
DAYS = 35
WINDOW_SIZE = (1280, 800)
SCREEN_SIZE = (1920, 1200)

#: file name → (theme, renderer method name).
SHOTS: dict[str, tuple[str, str]] = {
    "hero-dark.png": ("dark", "shot_hero"),
    "dashboard-dark.png": ("dark", "shot_dashboard"),
    "dashboard-light.png": ("light", "shot_dashboard"),
    "modes-dark.png": ("dark", "shot_modes"),
    "glide-detail-dark.png": ("dark", "shot_glide_detail"),
    "mode-editor-dark.png": ("dark", "shot_editor"),
    "hotkeys-dark.png": ("dark", "shot_hotkeys"),
    "toast-dark.png": ("dark", "shot_toasts"),
    "insights-dark.png": ("dark", "shot_insights"),
    "insights-light.png": ("light", "shot_insights"),
    "rules-dark.png": ("dark", "shot_rules"),
    "tray-menu-dark.png": ("dark", "shot_tray"),
    "mode-range-dark.png": ("dark", "shot_mode_range"),
    "mode-range-light.png": ("light", "shot_mode_range"),
    "automatic-dark.png": ("dark", "shot_automatic"),
    "automatic-light.png": ("light", "shot_automatic"),
    "dashboard-game-dark.png": ("dark", "shot_dashboard_game"),
    "share-dark.png": ("dark", "shot_share"),
    "share-light.png": ("light", "shot_share"),
    "import-dark.png": ("dark", "shot_import"),
    "import-light.png": ("light", "shot_import"),
}

GAME_EXE = "eldenring.exe"
GAME_PATH = r"D:\SteamLibrary\steamapps\common\ELDEN RING\Game\eldenring.exe"


# =========================================================================== environment


def _prepare_environment(scale: float, root: Path) -> None:
    """Headless Qt with a large virtual screen and fake backends. Must run before PySide6 is imported."""
    if "PySide6.QtWidgets" in sys.modules:
        raise SystemExit("tools/screenshots.py must configure Qt before PySide6 is imported")
    config = root / "screens.json"
    width, height = (round(v * scale) for v in SCREEN_SIZE)
    screen = {"name": "Desktop", "x": 0, "y": 0, "width": width, "height": height, "logicalDpi": 96, "dpr": 1}
    config.write_text(json.dumps({"screens": [screen]}), encoding="utf-8")
    # A relative path: Qt splits the platform spec at ":", so "C:\..." would break it on Windows.
    # main() changes into *root* while the QApplication is created.
    os.environ["QT_QPA_PLATFORM"] = f"offscreen:configfile={config.name}"
    os.environ["QT_SCALE_FACTOR"] = f"{scale:g}"
    for key in ("QT_SCREEN_SCALE_FACTORS", "QT_ENABLE_HIGHDPI_SCALING", "QT_AUTO_SCREEN_SCALE_FACTOR"):
        os.environ.pop(key, None)
    os.environ["PCCOOLER_FAKE_POWER"] = "1"
    os.environ["PCCOOLER_NO_SINGLE_INSTANCE"] = "1"
    os.environ["PCCOOLER_DATA_DIR"] = str(root / "default-data")
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))


_PLATFORM_NOISE = ("This plugin does not support", "QPlatformNativeInterface::systemTrayWindowChanged")


def _install_message_filter() -> None:
    from PySide6.QtCore import qInstallMessageHandler

    def handler(_kind: Any, _context: Any, message: str) -> None:
        if not any(noise in message for noise in _PLATFORM_NOISE):
            print(message, file=sys.stderr)

    qInstallMessageHandler(handler)


def _load_seed_demo() -> Any:
    import importlib.util

    spec = importlib.util.spec_from_file_location("pc_cooler_seed_demo", REPO_ROOT / "tools" / "seed_demo.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def live_script(start: float) -> Callable[[float], dict]:
    """The last 11 minutes: light work, a compile burst, then calm again (deterministic)."""

    def script(t: float) -> dict:
        x = t - start
        base = 9 + 4 * math.sin(x / 13.0) + 3 * math.sin(x / 4.1)
        if 150 <= x < 330:
            base = 72 + 12 * math.sin(x / 7.0) + 6 * math.sin(x / 2.3)
        elif 330 <= x < 360:
            base = 40 - (x - 330)
        elif 470 <= x < 520:
            base = 34 + 6 * math.sin(x / 3.0)
        load = max(2.0, min(97.0, base))
        return {"load": load, "freq_mhz": 1100 + 36 * load, "idle_s": 0.5, "temp_c": None}

    return script


# =========================================================================== the shooter


class Shooter:
    """Builds one app context per theme and writes the PNGs."""

    def __init__(self, app: Any, out: Path, scale: float, only: set[str] | None, root: Path, template: Path) -> None:
        self.app = app
        self.out = out
        self.scale = scale
        self.only = only
        self.root = root
        self.template = template
        self.theme = "dark"
        self.ctx: Any = None
        self.clock: Any = None
        self.written: list[Path] = []

    # ------------------------------------------------------------------ plumbing
    def pump(self, rounds: int = 6) -> None:
        for _ in range(rounds):
            self.app.processEvents()

    @property
    def window(self) -> Any:
        return self.ctx.window

    def save(self, pixmap: Any, name: str) -> None:
        path = self.out / name
        if not pixmap.save(str(path)):
            raise RuntimeError(f"could not write {path}")
        self.written.append(path)

    def clean_window(self) -> None:
        toasts = getattr(self.window, "toasts", None)
        if toasts is not None and hasattr(toasts, "is_showing") and toasts.is_showing():
            toasts.dismiss()
        self.pump()

    def show_page(self, key: str) -> Any:
        self.window.show_page(key)
        page = self.window.page(key)
        page.scroll.verticalScrollBar().setValue(0)
        self.pump(8)
        return page

    def grab_window(self) -> Any:
        self.clean_window()
        self.pump()
        return self.window.grab()

    def grab_full(self, widget: Any) -> Any:
        """A whole scroll column, painted on the page background."""
        from PySide6.QtGui import QColor, QPixmap

        self.pump()
        dpr = self.scale
        pm = QPixmap(round(widget.width() * dpr), round(widget.height() * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(QColor(self.ctx.theme.palette.bg))
        widget.render(pm)
        return pm

    def backdrop(self, width: int, height: int) -> Any:
        from PySide6.QtCore import QPointF, Qt
        from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPixmap, QRadialGradient

        dpr = self.scale
        pm = QPixmap(round(width * dpr), round(height * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        g = QLinearGradient(0, 0, width, height)
        if self.theme == "dark":
            g.setColorAt(0.0, QColor("#1D3247"))
            g.setColorAt(1.0, QColor("#0B1118"))
            glow = QColor(92, 200, 255, 40)
        else:
            g.setColorAt(0.0, QColor("#E6EEF5"))
            g.setColorAt(1.0, QColor("#C6D3DF"))
            glow = QColor(10, 109, 173, 26)
        p.fillRect(0, 0, width, height, g)
        r = QRadialGradient(QPointF(width * 0.75, height * 0.2), max(width, height) * 0.6)
        r.setColorAt(0.0, glow)
        r.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(0, 0, width, height, r)
        p.end()
        return pm

    def _logical(self, pm: Any) -> tuple[int, int]:
        return round(pm.width() / pm.devicePixelRatio()), round(pm.height() / pm.devicePixelRatio())

    def compose_rows(self, rows: Sequence[Sequence[Any]], *, pad: int = 28, gap: int = 4) -> Any:
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QPainter

        row_widths = [sum(self._logical(g)[0] for g in row) + gap * (len(row) - 1) for row in rows]
        row_heights = [max(self._logical(g)[1] for g in row) for row in rows]
        width = max(row_widths) + 2 * pad
        height = sum(row_heights) + gap * (len(rows) - 1) + 2 * pad
        canvas = self.backdrop(width, height)
        p = QPainter(canvas)
        y = pad
        for row, row_w, row_h in zip(rows, row_widths, row_heights, strict=True):
            x = (width - row_w) // 2
            for g in row:
                w, h = self._logical(g)
                p.drawPixmap(QRect(x, y + (row_h - h) // 2, w, h), g)
                x += w + gap
            y += row_h + gap
        p.end()
        return canvas

    # ------------------------------------------------------------------ app
    def boot(self) -> None:
        from pc_cooler import app as appmod
        from pc_cooler.core.clock import FakeClock
        from pc_cooler.data.settings import SettingsStore
        from pc_cooler.ui import desktop

        data = self.root / f"data-{self.theme}"
        shutil.rmtree(data, ignore_errors=True)
        shutil.copytree(self.template, data)
        store = SettingsStore(data / "settings.json")
        store.update(
            theme=self.theme, reduce_motion=True, welcome_dismissed=True, active_mode="focus",
            fullscreen_turbo=True,
            rules=[
                {"exe": "steam.exe", "mode": "turbo", "trigger": "running", "enabled": True},
                {"exe": "obs64.exe", "mode": "turbo", "trigger": "running", "enabled": True},
                {"exe": "kindle.exe", "mode": "arctic", "trigger": "foreground", "enabled": True},
                {"exe": "blender.exe", "mode": "glide", "trigger": "foreground", "enabled": False},
            ],
            custom_modes=[{
                "key": "custom-library", "name": "Library", "tagline": "Silent for lectures and libraries",
                "behavior": "glide",
                "low": {"max_cpu": 40, "min_cpu": 5, "boost": "off", "cooling": "passive", "epp": 90},
                "high": {"max_cpu": 75, "min_cpu": 5, "boost": "efficient", "cooling": "passive", "epp": 60},
                "icon": "leaf", "color": "#F472B6", "battery_max": 60, "in_cycle": False,
                "tuning": {"low_load": 15.0, "high_load": 70.0, "game_floor": 0.5},
            }],
        )
        store.flush()
        store.deleteLater()
        desktop.set_opener(lambda _p: True)  # never open Explorer or a browser
        start = NOW - timedelta(seconds=LIVE_SECONDS)
        self.clock = FakeClock(start)
        ctx = appmod.create_context(self.app, data, self.clock, demo=True, fake=True, tray_available=True,
                                    synchronous_power=True)
        self.ctx = ctx
        probe = ctx.probe
        probe.script = live_script(self.clock.time())
        probe.temp_c = None
        probe.base_mhz = 2400.0
        probe.temp_source = "acpi"
        probe.processes = {"explorer.exe", "code.exe"}  # no rule matches until shot_rules
        appmod.create_main_window(ctx)
        from pc_cooler.ui.tray import Tray

        ctx.tray = Tray(ctx)
        appmod.start_services(ctx)
        # Deterministic: no wall-clock timers.
        ctx.engine._timer.stop()  # noqa: SLF001
        ctx.rules.stop()
        ctx.demo = False  # the demo banner is for interactive --demo runs; these shots say so in the README
        self.window.resize(*WINDOW_SIZE)
        self.window.move(120, 80)
        self.window.show_main(activate=True)
        self.pump()
        self.simulate()

    def simulate(self) -> None:
        """Run the engine on the FakeClock: Focus, then Glide by hotkey at -7:00."""
        ctx = self.ctx
        script = ctx.probe.script
        start = self.clock.time()

        def with_temp(t: float) -> dict:
            values = script(t)
            x = t - start
            load = values["load"]
            # A plausible thermal response with lag (simulated, like the rest of the demo).
            prev = getattr(with_temp, "temp", 52.0)
            cap = ctx.engine.applied.max_cpu if ctx.engine.applied is not None else 85
            target = 44.0 + 0.42 * load * (0.5 + 0.5 * cap / 100.0)
            temp = prev + (target - prev) * 0.06 + 0.25 * math.sin(x / 5.0)
            with_temp.temp = temp  # type: ignore[attr-defined]
            values["temp_c"] = round(temp, 1)
            return values

        ctx.probe.script = with_temp
        for i in range(LIVE_SECONDS):
            if i == LIVE_SECONDS - 420:
                ctx.engine.set_mode("glide", "hotkey")
            self.clock.advance(1.0)
            ctx.engine.tick()
            if i % 30 == 0:
                self.app.processEvents()
        if ctx.toast is not None:
            ctx.toast.hide()
        self.pump()

    def tick(self, seconds: int) -> None:
        for _ in range(seconds):
            self.clock.advance(1.0)
            self.ctx.engine.tick()
        self.pump()

    def dispose(self) -> None:
        from PySide6.QtCore import QCoreApplication, QEvent

        from pc_cooler import app as appmod

        ctx = self.ctx
        if ctx is None:
            return
        appmod.shutdown(ctx)
        if ctx.window is not None:
            ctx.window.hide()
            ctx.window.deleteLater()
        if ctx.toast is not None:
            ctx.toast.deleteLater()
        if ctx.tray is not None:
            ctx.tray.menu.deleteLater()
        self.ctx = None
        self.pump()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    # ------------------------------------------------------------------ shots
    def shot_dashboard(self) -> Any:
        page = self.show_page("dashboard")
        page.refresh()
        page.refresh_today()
        return self.grab_window()

    def shot_hero(self) -> Any:
        """The dashboard window with the mode toast floating below it."""
        from PySide6.QtCore import QRect, QRectF
        from PySide6.QtGui import QPainter, QPainterPath

        from pc_cooler.ui.overlays.mode_toast import toast_detail
        from pc_cooler.ui.widgets.popup import paint_shadow

        window_shot = self.shot_dashboard()
        engine = self.ctx.engine
        glide = engine.mode("glide")
        toast = self.ctx.toast
        toast.configure(glide, "Glide", toast_detail(glide, None, "hotkey"), (2, 5))
        toast.show()
        self.pump()
        tgrab = toast.grab()
        toast.hide()
        width, height = 1400, 940
        canvas = self.backdrop(width, height)
        p = QPainter(canvas)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        ww, wh = WINDOW_SIZE
        frame = QRect((width - ww) // 2, 40, ww, wh)
        margin = 36
        paint_shadow(p, QRectF(frame.adjusted(-margin, -margin, margin, margin)), 12, margin, blur=36, offset_y=14,
                     alpha=0.55 if self.theme == "dark" else 0.22)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(frame), 10, 10)
        p.save()
        p.setClipPath(clip)
        p.drawPixmap(frame.topLeft(), window_shot)
        p.restore()
        tw, th = self._logical(tgrab)
        # Where Windows shows it: bottom centre of the screen, above everything.
        p.drawPixmap(QRect((width - tw) // 2, height - th - 6, tw, th), tgrab)
        p.end()
        return canvas

    def shot_modes(self) -> Any:
        page = self.show_page("modes")
        page.select(self.ctx.engine.effective_key)
        self.pump()
        return self.grab_window()

    def shot_glide_detail(self) -> Any:
        page = self.show_page("modes")
        page.select("glide")
        self.pump()
        bar = page.scroll.verticalScrollBar()
        bar.setValue(page.detail.y() - 24)
        self.pump()
        return self.grab_window()

    def shot_editor(self) -> Any:
        from pc_cooler.ui.pages.mode_editor import ModeEditorSheet

        self.show_page("modes")
        mode = self.ctx.engine.mode("custom-library")
        self.window.page("modes").select("custom-library")
        sheet = ModeEditorSheet(self.ctx, mode, is_new=False)
        self.window.show_sheet(sheet)
        self.pump(12)
        shot = self.grab_window()
        self.window.sheets.close_sheet()
        self.pump(8)
        return shot

    def shot_hotkeys(self) -> Any:
        page = self.show_page("settings")
        self.pump()
        group = page.groups["hotkeys"]
        page.scroll.verticalScrollBar().setValue(group.y() + 14)
        self.pump()
        return self.grab_window()

    def shot_rules(self) -> Any:
        engine = self.ctx.engine
        from pc_cooler.core.rules import RuleMatch

        page = self.show_page("rules")
        engine.set_override(RuleMatch("turbo", "steam.exe", "running"))
        self.tick(6)
        page.on_shown()
        self.pump()
        shot = self.grab_window()
        engine.set_override(None)
        self.tick(30)
        if self.ctx.toast is not None:
            self.ctx.toast.hide()
        return shot

    def shot_toasts(self) -> Any:
        from pc_cooler.ui.overlays.mode_toast import ModeToast, toast_detail

        engine = self.ctx.engine
        grabs = []
        specs = [
            ("arctic", "Arctic", "hotkey", (0, 5)),
            ("glide", "Glide", "hotkey", (2, 5)),
            ("turbo", "Turbo · steam.exe", "rule", (3, 5)),
            (None, "Paused", "hotkey", None),
        ]
        for key, title, reason, index in specs:
            t = ModeToast()
            mode = engine.mode(key) if key else None
            detail = toast_detail(mode, None, reason) if mode else "Your own power plan is active"
            t.configure(mode, title, detail, index)
            t.show()
            self.pump()
            grabs.append(t.grab())
            t.hide()
            t.deleteLater()
        return self.compose_rows([[grabs[0], grabs[1]], [grabs[2], grabs[3]]], pad=24, gap=0)

    def shot_insights(self) -> Any:
        page = self.show_page("insights")
        page.set_range("7d")
        self.pump(10)
        inner = page.scroll.widget()
        return self.grab_full(inner)

    def shot_tray(self) -> Any:
        from PySide6.QtCore import QPoint

        menu = self.ctx.tray.menu
        self.ctx.tray.refresh()
        menu.popup(QPoint(1500, 600))
        self.pump(10)
        grab = menu.grab()
        menu.hide()
        self.pump()
        return self.compose_rows([[grab]], pad=30)

    def shot_mode_range(self) -> Any:
        """Turbo with an adjusted CPU range: the slider, its bubbles and "Reset to default"."""
        engine = self.ctx.engine
        engine.set_range("turbo", 35, 90)
        page = self.show_page("modes")
        page.select("turbo")
        self.pump()
        page.scroll.verticalScrollBar().setValue(page.detail.y() - 24)
        self.pump(8)
        shot = self.grab_window()
        engine.reset_range("turbo")
        self.pump()
        return shot

    def start_game(self) -> None:
        """A Steam game in front, full screen, confirmed by the detector."""
        ctx = self.ctx
        probe = ctx.probe
        ctx.settings.update(auto_game=True, game_mode="turbo", game_list=["dolphin.exe", "yuzu.exe"],
                            game_excludes=["vlc.exe"])
        probe.foreground, probe.foreground_path, probe.fullscreen = GAME_EXE, GAME_PATH, True
        probe.processes = {"explorer.exe", "steam.exe", GAME_EXE}
        ctx.settings.update(rules=[r for r in ctx.settings.get("rules") if r["exe"] != "steam.exe"])
        for _ in range(3):
            self.tick(2)
            ctx.rules.check()
        self.tick(12)
        if ctx.toast is not None:
            ctx.toast.hide()

    def stop_game(self) -> None:
        ctx = self.ctx
        probe = ctx.probe
        probe.foreground, probe.foreground_path, probe.fullscreen = "explorer.exe", None, False
        probe.processes = {"explorer.exe", "code.exe"}
        ctx.rules.detector.reset()
        ctx.settings.update(auto_game=False)
        self.tick(2)  # a fresh sample without the full-screen game first
        ctx.rules.check()
        ctx.engine.set_override(None)
        self.tick(30)
        if ctx.toast is not None:
            ctx.toast.hide()

    def shot_automatic(self) -> Any:
        self.start_game()
        page = self.show_page("rules")
        page.on_shown()
        self.pump()
        try:
            return self.grab_window()
        finally:
            self.stop_game()

    def shot_dashboard_game(self) -> Any:
        self.start_game()
        try:
            return self.shot_dashboard()
        finally:
            self.stop_game()

    def shot_share(self) -> Any:
        from pc_cooler.ui.pages.plan_sheets import SharePlanSheet

        engine = self.ctx.engine
        engine.set_range("glide", 40, 90)
        page = self.show_page("modes")
        page.select("custom-library")
        sheet = SharePlanSheet(self.ctx, engine.mode("custom-library"))
        self.window.show_sheet(sheet)
        self.pump(12)
        shot = self.grab_window()
        self.window.sheets.close_sheet()
        engine.reset_range("glide")
        self.pump(8)
        return shot

    def shot_import(self) -> Any:
        from pc_cooler.core import plans
        from pc_cooler.core.modes import builtin, mode_from_dict, with_range
        from pc_cooler.ui.pages.plan_sheets import ImportPlanSheet

        streamer = mode_from_dict({
            "key": "custom-streaming", "name": "Streaming", "tagline": "Steady clocks for OBS + a game",
            "behavior": "fixed", "icon": "bolt", "color": "#F59E0B",
            "low": {"max_cpu": 85, "min_cpu": 30, "boost": "efficient", "cooling": "active", "epp": 30},
            "high": {"max_cpu": 85, "min_cpu": 30, "boost": "efficient", "cooling": "active", "epp": 30},
        })
        doc = {"format": plans.FORMAT, "version": plans.VERSION, "kind": "all", "name": "Sam's streaming setup",
               "modes": [dict(with_range(builtin("glide"), 30, 80).to_dict(), based_on="glide"), streamer.to_dict()],
               "automatic": {"auto_game": True, "game_mode": "custom-streaming", "game_list": ["dolphin.exe"]},
               "rules": [{"exe": "obs64.exe", "mode": "custom-streaming", "trigger": "running", "enabled": True}]}
        self.show_page("modes")
        sheet = ImportPlanSheet(self.ctx, plans.to_code(doc))
        self.window.show_sheet(sheet)
        self.pump(12)
        shot = self.grab_window()
        self.window.sheets.close_sheet()
        self.pump(8)
        return shot

    # ------------------------------------------------------------------ driver
    def run_theme(self, theme: str, names: Sequence[str]) -> None:
        self.theme = theme
        self.boot()
        try:
            for name in names:
                method = getattr(self, SHOTS[name][1])
                self.save(method(), name)
        finally:
            self.dispose()


# =========================================================================== CLI


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="screenshots.py", description="Render PC Cooler screenshots offscreen.")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--scale", type=float, default=DEFAULT_SCALE)
    parser.add_argument("--only", default=None, help="comma-separated file names (see --list)")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--keep-temp", action="store_true")
    args = parser.parse_args(list(argv))
    if args.only:
        names = {n.strip() for n in args.only.split(",") if n.strip()}
        unknown = sorted(names - set(SHOTS))
        if unknown:
            parser.error(f"unknown shot(s): {', '.join(unknown)} (see --list)")
        args.only = names
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.list:
        print("\n".join(SHOTS))
        return 0
    root = Path(tempfile.gettempdir()) / "pc-cooler-screenshots"
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    try:
        _prepare_environment(args.scale, root)
        from PySide6.QtWidgets import QApplication

        from pc_cooler.data.repository import Repository
        from pc_cooler.ui import fonts
        from pc_cooler.ui.widgets.inputs import install_wheel_guard

        _install_message_filter()
        cwd = os.getcwd()
        os.chdir(root)
        try:
            app = QApplication.instance() or QApplication([sys.argv[0]])
        finally:
            os.chdir(cwd)
        app.setStyle("Fusion")
        app.setCursorFlashTime(0)
        app.setQuitOnLastWindowClosed(False)
        fonts.apply_app_font(app)
        install_wheel_guard(app)

        template = root / "template"
        template.mkdir()
        repo = Repository(template / "pc_cooler.db")
        try:
            _load_seed_demo().seed_demo(repo, NOW - timedelta(seconds=LIVE_SECONDS + 60), days=DAYS, seed=SEED)
        finally:
            repo.close()

        out = args.out.expanduser().resolve()
        out.mkdir(parents=True, exist_ok=True)
        shooter = Shooter(app, out, args.scale, args.only, root, template)
        wanted = [n for n in SHOTS if args.only is None or n in args.only]
        for theme in ("dark", "light"):
            names = [n for n in wanted if SHOTS[n][0] == theme]
            if names:
                shooter.run_theme(theme, names)
        for path in shooter.written:
            print(path)
        print(f"{len(shooter.written)} screenshots in {out}")
        return 0
    finally:
        if args.keep_temp:
            print(f"temp data kept in {root}", file=sys.stderr)
        else:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
