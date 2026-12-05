"""``pc-cooler --self-test``: a headless check that an installation or a frozen build is complete.

CI runs it on the PyInstaller build; it works on any install::

    "PC Cooler.exe" --self-test                   # exit code 0 = everything works, 1 = it doesn't
    python -m pc_cooler --self-test report.txt    # ... and write the report to report.txt as well

It imports every module of the package (a frozen build holds only what its import analysis
found), checks the bundled assets, that Qt can draw the icons, then builds the whole app on the
**fake** power backend (``PCCOOLER_FAKE_POWER=1``, so Windows power settings are never touched),
visits every page, switches modes by a simulated hotkey, opens the mode editor, ticks the engine
and shuts down cleanly. Any import error, missing asset, unhandled exception, ERROR log record or
Qt critical message fails it.

Qt runs on the offscreen platform unless ``QT_QPA_PLATFORM`` is set; the single-instance guard is
off and the data directory is a temporary folder (removed afterwards).
"""

from __future__ import annotations

import importlib
import logging
import os
import platform
import shutil
import sys
import tempfile
import traceback
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import TracebackType
from typing import Any

from pc_cooler import APP_NAME, __version__, paths

__all__ = ["MODULES", "ASSETS", "run"]

log = logging.getLogger(__name__)

#: Every module of the package except ``pc_cooler.__main__`` (a test keeps this list complete).
MODULES: tuple[str, ...] = (
    "pc_cooler",
    "pc_cooler.app",
    "pc_cooler.context",
    "pc_cooler.core",
    "pc_cooler.core.analytics",
    "pc_cooler.core.clock",
    "pc_cooler.core.games",
    "pc_cooler.core.governor",
    "pc_cooler.core.hotkeys",
    "pc_cooler.core.modes",
    "pc_cooler.core.plans",
    "pc_cooler.core.rules",
    "pc_cooler.core.timefmt",
    "pc_cooler.data",
    "pc_cooler.data.export",
    "pc_cooler.data.repository",
    "pc_cooler.data.settings",
    "pc_cooler.log",
    "pc_cooler.paths",
    "pc_cooler.platform",
    "pc_cooler.platform.autostart",
    "pc_cooler.platform.brightness",
    "pc_cooler.platform.hotkeys",
    "pc_cooler.platform.powercfg",
    "pc_cooler.platform.sensors",
    "pc_cooler.platform.system",
    "pc_cooler.selftest",
    "pc_cooler.services",
    "pc_cooler.services.engine",
    "pc_cooler.services.hotkeys",
    "pc_cooler.services.power",
    "pc_cooler.services.probe",
    "pc_cooler.services.rules",
    "pc_cooler.services.single_instance",
    "pc_cooler.services.telemetry",
    "pc_cooler.ui",
    "pc_cooler.ui.animations",
    "pc_cooler.ui.desktop",
    "pc_cooler.ui.dialogs",
    "pc_cooler.ui.fonts",
    "pc_cooler.ui.icons",
    "pc_cooler.ui.main_window",
    "pc_cooler.ui.mode_style",
    "pc_cooler.ui.overlays",
    "pc_cooler.ui.overlays.mode_toast",
    "pc_cooler.ui.pages",
    "pc_cooler.ui.pages._kit",
    "pc_cooler.ui.pages.dashboard_page",
    "pc_cooler.ui.pages.insights_page",
    "pc_cooler.ui.pages.mode_editor",
    "pc_cooler.ui.pages.modes_page",
    "pc_cooler.ui.pages.plan_sheets",
    "pc_cooler.ui.pages.range_editor",
    "pc_cooler.ui.pages.rules_page",
    "pc_cooler.ui.pages.settings_page",
    "pc_cooler.ui.sidebar",
    "pc_cooler.ui.theme",
    "pc_cooler.ui.tray",
    "pc_cooler.ui.widgets",
    "pc_cooler.ui.widgets._common",
    "pc_cooler.ui.widgets.banner",
    "pc_cooler.ui.widgets.buttons",
    "pc_cooler.ui.widgets.card",
    "pc_cooler.ui.widgets.charts",
    "pc_cooler.ui.widgets.checkbox",
    "pc_cooler.ui.widgets.chips",
    "pc_cooler.ui.widgets.empty_state",
    "pc_cooler.ui.widgets.gauge",
    "pc_cooler.ui.widgets.glide_curve",
    "pc_cooler.ui.widgets.inputs",
    "pc_cooler.ui.widgets.labels",
    "pc_cooler.ui.widgets.line_chart",
    "pc_cooler.ui.widgets.list_row",
    "pc_cooler.ui.widgets.menu",
    "pc_cooler.ui.widgets.page",
    "pc_cooler.ui.widgets.pill_list",
    "pc_cooler.ui.widgets.popover",
    "pc_cooler.ui.widgets.popup",
    "pc_cooler.ui.widgets.progress_ring",
    "pc_cooler.ui.widgets.range_slider",
    "pc_cooler.ui.widgets.select",
    "pc_cooler.ui.widgets.settings_row",
    "pc_cooler.ui.widgets.sheet",
    "pc_cooler.ui.widgets.stacked_bars",
    "pc_cooler.ui.widgets.stat_card",
    "pc_cooler.ui.widgets.toast",
    "pc_cooler.ui.widgets.toggle",
)

#: Bundled files the app needs at run time (relative to ``pc_cooler/assets``).
ASSETS: tuple[str, ...] = ("icon.png", "icon.ico", "fonts/OFL.txt")


class _Report:
    """Collects check results; failures decide the exit code."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.failures = 0
        self.checks = 0

    def info(self, text: str) -> None:
        self.lines.append(f"      {text}")

    def ok(self, text: str) -> None:
        self.checks += 1
        self.lines.append(f"ok    {text}")

    def fail(self, text: str) -> None:
        self.checks += 1
        self.failures += 1
        self.lines.append(f"FAIL  {text}")

    def check(self, condition: object, text: str, detail: str = "") -> bool:
        if condition:
            self.ok(text)
            return True
        self.fail(f"{text}{f' - {detail}' if detail else ''}")
        return False

    def step(self, text: str, fn: Callable[[], object], *, quiet: bool = False) -> Any:
        """Run *fn*; an exception fails *text* (traceback included)."""
        try:
            result = fn()
        except Exception as exc:  # noqa: BLE001 - the self-test reports every failure
            self.fail(f"{text} - {type(exc).__name__}: {exc}")
            self.lines.extend(f"        {line}" for line in traceback.format_exc().rstrip().splitlines())
            return None
        if not quiet:
            self.ok(text)
        return result

    def text(self) -> str:
        verdict = "OK" if not self.failures else f"FAILED ({self.failures} of {self.checks} checks)"
        return "\n".join([*self.lines, f"{APP_NAME} {__version__} self-test: {verdict}"]) + "\n"


class _Capture(logging.Handler):
    """Records WARNING+ log records; ERROR+ ones fail the self-test."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


@contextmanager
def _isolated(data: Path) -> Iterator[None]:
    """Temporary environment: offscreen Qt (unless set), fake power, no single instance, temp data."""
    wanted = {
        paths.ENV_DATA_DIR: str(data),
        paths.ENV_FAKE_POWER: "1",
        paths.ENV_NO_SINGLE_INSTANCE: "1",
    }
    if not os.environ.get("QT_QPA_PLATFORM"):
        wanted["QT_QPA_PLATFORM"] = "offscreen"
    saved = {key: os.environ.get(key) for key in wanted}
    os.environ.update(wanted)
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _check_imports(report: _Report) -> None:
    missing = []
    for name in MODULES:
        try:
            importlib.import_module(name)
        except Exception as exc:  # noqa: BLE001 - report every module that fails
            missing.append(f"{name} ({type(exc).__name__}: {exc})")
    report.check(not missing, f"import {len(MODULES)} modules", "; ".join(missing))


def _check_assets(report: _Report) -> None:
    for rel in ASSETS:
        path = paths.asset(rel)
        report.check(path.is_file(), f"asset {rel}", f"not found at {path}")


def _check_qt(report: _Report, app: Any) -> None:
    from PySide6 import __version__ as pyside_version
    from PySide6.QtCore import QSize, qVersion
    from PySide6.QtGui import QImageReader

    from pc_cooler import app as appmod
    from pc_cooler.ui import icons

    report.info(f"Qt {qVersion()} (PySide6 {pyside_version}) on the {app.platformName()!r} platform")
    formats = {bytes(f).decode().lower() for f in QImageReader.supportedImageFormats()}
    report.check({"png", "ico"} <= formats, "Qt image formats png + ico", f"have {sorted(formats)}")
    icon = appmod._app_icon()  # noqa: SLF001 - the exact icon main() installs
    sizes = sorted({s.width() for s in icon.availableSizes()})
    report.check(sizes and sizes[0] <= 16 and sizes[-1] >= 256, "app icon 16-256 px", f"sizes {sizes}")
    image = icons.pixmap("snowflake", 24, "#ffffff", 1.0).toImage()
    drawn = any(image.pixelColor(x, y).alpha() > 0 for x in range(image.width()) for y in range(image.height()))
    report.check(drawn and image.size() == QSize(24, 24), "SVG icons render")


def _settle(app: Any, rounds: int = 3) -> None:
    for _ in range(rounds):
        app.processEvents()


def _run_app(report: _Report, app: Any, data: Path) -> None:
    from PySide6.QtCore import QCoreApplication, QEvent

    from pc_cooler import app as appmod
    from pc_cooler.core.clock import SystemClock
    from pc_cooler.ui.pages import PAGE_KEYS
    from pc_cooler.ui.pages.mode_editor import ModeEditorSheet
    from pc_cooler.ui.tray import Tray

    ctx = report.step("create the app context (fake power backend)",
                      lambda: appmod.create_context(app, data, SystemClock(), tray_available=True, synchronous_power=True))
    if ctx is None:
        return
    window = None
    try:
        report.check(ctx.demo, "fake backends in use", "real backends were selected")
        ctx.settings.update(reduce_motion=True)
        window = report.step("build the main window", lambda: appmod.create_main_window(ctx))
        if window is None:
            return
        ctx.tray = report.step("tray icon and menu", lambda: Tray(ctx))
        report.step("start services", lambda: appmod.start_services(ctx))
        window.show_main(activate=True)
        _settle(app)
        for _ in range(5):
            ctx.engine.tick()
        report.check(ctx.power is not None and ctx.power.status == "active", "PC Cooler plan set up (fake)",
                     f"status {ctx.power.status if ctx.power else None}")
        for key in PAGE_KEYS:
            report.step(f"show the {key} page", lambda k=key: window.show_page(k))
            _settle(app)
            report.check(window.current_page() == key, f"{key} page ({type(window.page(key)).__name__})")
        backend = ctx.hotkeys.backend
        if backend is not None and hasattr(backend, "press"):
            before = ctx.engine.effective_key
            backend.press("Ctrl+Alt+Shift+C")
            _settle(app)
            report.check(ctx.engine.effective_key != before, "cycle hotkey switches the mode")
            report.check(ctx.toast is not None and bool(ctx.toast.title()), "mode-switch toast")
        report.step("mode editor sheet", lambda: window.show_sheet(ModeEditorSheet(ctx, None)))
        _settle(app)
        window.sheets.close_sheet()
        _settle(app)
        commands = getattr(ctx.flags.get("power_backend"), "commands", [])
        report.check(any("setacvalueindex" in c for c in commands), "processor settings written (fake)")
    finally:
        report.step("shut down (original plan restored)", lambda: appmod.shutdown(ctx))
        if window is not None:
            window.hide()
            window.deleteLater()
        _settle(app)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _emit(text: str, report_path: str | os.PathLike[str] | None) -> None:
    stream = sys.stdout
    if stream is not None:
        try:
            try:
                stream.write(text)
            except UnicodeEncodeError:
                encoding = getattr(stream, "encoding", None) or "ascii"
                stream.write(text.encode(encoding, "replace").decode(encoding))
            stream.flush()
        except (OSError, ValueError):
            pass
    if report_path:
        try:
            Path(report_path).write_text(text, encoding="utf-8")
        except OSError as exc:
            if sys.stderr is not None:
                print(f"Could not write {report_path}: {exc}", file=sys.stderr)


def run(report_path: str | os.PathLike[str] | None = None, argv: Sequence[str] | None = None) -> int:
    """Run the self-test; returns the process exit code (0 = OK, 1 = failed)."""
    report = _Report()
    frozen = bool(getattr(sys, "frozen", False))
    report.info(f"{APP_NAME} {__version__} | Python {platform.python_version()} | {sys.platform}"
                f" | {'frozen' if frozen else 'from source'}")
    data = Path(tempfile.mkdtemp(prefix="pc-cooler-self-test-"))
    capture = _Capture()
    root = logging.getLogger()
    old_level = root.level
    root.addHandler(capture)
    root.setLevel(logging.INFO)
    hook_errors: list[str] = []
    old_hook = sys.excepthook

    def hook(kind: type[BaseException], exc: BaseException, tb: TracebackType | None) -> None:
        hook_errors.append("".join(traceback.format_exception(kind, exc, tb)).rstrip())

    sys.excepthook = hook
    qt_critical: list[str] = []
    message_handler: list[Any] = []
    try:
        with _isolated(data):
            from PySide6.QtCore import QtMsgType, qInstallMessageHandler
            from PySide6.QtWidgets import QApplication

            def on_qt_message(kind: QtMsgType, _context: Any, message: str) -> None:
                if kind in (QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
                    qt_critical.append(message)

            message_handler.append(qInstallMessageHandler(on_qt_message))
            _check_imports(report)
            _check_assets(report)
            app = QApplication.instance()
            if app is None:
                app = QApplication(list(argv) if argv else ["pc-cooler"])
                app.setApplicationName(APP_NAME)
                app.setStyle("Fusion")
                app.setQuitOnLastWindowClosed(False)
            from pc_cooler import app as appmod
            from pc_cooler.ui import fonts

            app.setWindowIcon(appmod._app_icon())  # noqa: SLF001
            fonts.apply_app_font(app)
            report.step("Qt, icons and image formats", lambda: _check_qt(report, app), quiet=True)
            _run_app(report, app, data)
    except Exception as exc:  # noqa: BLE001 - whatever happens, report it
        report.fail(f"self-test aborted - {type(exc).__name__}: {exc}")
        report.lines.extend(f"        {line}" for line in traceback.format_exc().rstrip().splitlines())
    finally:
        sys.excepthook = old_hook
        root.removeHandler(capture)
        root.setLevel(old_level)
        if message_handler:
            from PySide6.QtCore import qInstallMessageHandler

            qInstallMessageHandler(message_handler[0])
        shutil.rmtree(data, ignore_errors=True)

    errors = [r for r in capture.records if r.levelno >= logging.ERROR]
    for record in capture.records:
        if record.levelno < logging.ERROR:
            report.info(f"warning from {record.name}: {record.getMessage()}")
    report.check(not errors, "no errors logged", f"{len(errors)} error(s)")
    for record in errors:
        report.lines.append(f"        {record.name}: {record.getMessage()}")
        if record.exc_info:
            text = "".join(traceback.format_exception(*record.exc_info)).rstrip()
            report.lines.extend(f"          {line}" for line in text.splitlines())
    report.check(not hook_errors, "no unhandled exceptions", f"{len(hook_errors)} exception(s)")
    for text in hook_errors:
        report.lines.extend(f"        {line}" for line in text.splitlines())
    report.check(not qt_critical, "no Qt critical messages", "; ".join(qt_critical))
    _emit(report.text(), report_path)
    return 1 if report.failures else 0
