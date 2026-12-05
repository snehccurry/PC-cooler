"""Application bootstrap.

``main()`` is a thin wrapper around testable steps::

    ctx = create_context(app, data_dir, clock, fake=...)   # settings, repo, power, probe, engine, …
    window = create_main_window(ctx)                       # sets ctx.window
    start_services(ctx)                                    # toast, hotkeys, rules, engine.start()
    …
    shutdown(ctx)                                          # stop, give the original plan back

Which backends are used is decided only here: the real ``powercfg``/sensor/hotkey/registry
backends on Windows, the recording fakes for ``--demo``, tests and ``PCCOOLER_FAKE_POWER=1``.

Command line (see ``--help``)::

    pc-cooler                    start (or show the running window)
    pc-cooler --minimized        start in the tray
    pc-cooler --mode turbo       switch the running app to Turbo (or start in Turbo)
    pc-cooler --cycle | --pause | --resume
    pc-cooler --headless         no window or tray: just the engine (Ctrl+C restores your plan)
    pc-cooler --restore          give the original plan back and delete the PC Cooler plan
    pc-cooler --demo             simulated readings, nothing changed in Windows
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QCoreApplication, QTimer

from pc_cooler import APP_ID, APP_NAME, __version__, paths
from pc_cooler.context import AppContext
from pc_cooler.core.clock import Clock, SystemClock
from pc_cooler.platform import IS_WINDOWS

if TYPE_CHECKING:
    from pc_cooler.ui.main_window import MainWindow

__all__ = [
    "main",
    "parse_args",
    "create_context",
    "create_main_window",
    "start_services",
    "shutdown",
    "handle_command",
    "announce",
    "resolve_tray_available",
]

log = logging.getLogger(__name__)

PRUNE_EVERY_MS = 6 * 3600 * 1000
#: Reasons that show the on-screen toast (the user isn't looking at the window).
TOAST_REASONS = ("hotkey", "tray", "rule", "rule-ended", "cli", "resumed")


# =========================================================================== args


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    """Parse the flags (unknown args, e.g. Qt's ``-platform``, are ignored)."""
    p = argparse.ArgumentParser(prog="pc-cooler", description=f"{APP_NAME}: keeps your laptop cool and quiet.")
    p.add_argument("--minimized", action="store_true", help="start in the tray")
    p.add_argument("--autostart", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--mode", metavar="KEY", help="switch to a mode (arctic, focus, glide, turbo, auto or a custom key)")
    p.add_argument("--cycle", action="store_true", help="switch the running app to the next mode")
    p.add_argument("--pause", action="store_true", help="pause control (your own power plan comes back)")
    p.add_argument("--resume", action="store_true", help="resume control")
    p.add_argument("--headless", action="store_true", help="run without a window or tray icon")
    p.add_argument("--restore", action="store_true",
                   help="give your original power plan back and delete the PC Cooler plan, then exit")
    p.add_argument("--preview", "--demo", dest="demo", action="store_true",
                   help="preview mode: simulated readings; nothing is changed in Windows")
    p.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    p.add_argument("--self-test", nargs="?", const="", default=None, metavar="REPORT", help=argparse.SUPPRESS)
    args, _unknown = p.parse_known_args(list(argv))
    return args


def instance_command(args: argparse.Namespace) -> str:
    """The command a second launch sends to the running instance."""
    if args.restore:
        return "restore"
    if args.mode:
        return f"mode:{args.mode.strip().lower()}"
    if args.cycle:
        return "cycle"
    if args.pause:
        return "pause"
    if args.resume:
        return "resume"
    return "show"


def resolve_tray_available(override: bool | None = None) -> bool:
    """*override*, else PCCOOLER_FORCE_TRAY, else ``QSystemTrayIcon.isSystemTrayAvailable()``."""
    if override is not None:
        return bool(override)
    forced = paths.force_tray()
    if forced is not None:
        return forced
    try:
        from PySide6.QtWidgets import QSystemTrayIcon

        return bool(QSystemTrayIcon.isSystemTrayAvailable())
    except RuntimeError:
        return False


def _set_app_user_model_id() -> None:
    if not IS_WINDOWS:
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        log.debug("Could not set the AppUserModelID", exc_info=True)


# =========================================================================== context


def create_context(
    app: Any,
    data_dir: str | os.PathLike[str] | Path,
    clock: Clock | None = None,
    *,
    fake: bool | None = None,
    demo: bool = False,
    tray_available: bool | None = None,
    hotkeys: bool = True,
    synchronous_power: bool = False,
) -> AppContext:
    """Build the :class:`AppContext`.

    *fake* (default: ``--demo`` or PCCOOLER_FAKE_POWER, or not Windows) selects the recording
    fake power backend, a scripted probe, in-memory autostart and fake brightness/hotkeys.
    """
    from pc_cooler.data.repository import Repository
    from pc_cooler.data.settings import SettingsStore
    from pc_cooler.platform import autostart as autostart_mod
    from pc_cooler.platform import brightness as brightness_mod
    from pc_cooler.platform import hotkeys as hotkeys_mod
    from pc_cooler.platform.powercfg import FakePowerBackend, PowercfgBackend
    from pc_cooler.services.engine import ModeEngine
    from pc_cooler.services.hotkeys import HotkeyService
    from pc_cooler.services.power import PlanManager, PlanState, PowerService
    from pc_cooler.services.probe import ScriptedProbe, SystemProbe, demo_script
    from pc_cooler.services.rules import RulesService
    from pc_cooler.services.telemetry import Recorder

    clock = clock or SystemClock()
    data = Path(data_dir)
    data.mkdir(parents=True, exist_ok=True)
    if fake is None:
        fake = demo or paths.fake_power() or not IS_WINDOWS
    settings = SettingsStore(data / "settings.json")
    repo = Repository(data / "pc_cooler.db")

    theme = None
    if app is not None and hasattr(app, "setStyleSheet"):
        from pc_cooler.ui.theme import ThemeManager

        theme = ThemeManager(settings.get("theme"), settings.get("accent"), settings.get("reduce_motion"))
        theme.apply(app)

        def on_theme_setting(key: str) -> None:
            if key == "theme":
                theme.set_theme(settings.get("theme"))
            elif key == "accent":
                theme.set_accent(settings.get("accent"))
            elif key == "reduce_motion":
                theme.set_reduce_motion(settings.get("reduce_motion"))

        settings.changed.connect(on_theme_setting)

    backend = FakePowerBackend() if fake else PowercfgBackend()
    state = PlanState(settings.get("plan_guid"), settings.get("original_plan_guid"), settings.get("original_plan_name"))
    power = PowerService(PlanManager(backend, state), synchronous=synchronous_power)

    def save_state(st: PlanState) -> None:
        settings.update(plan_guid=st.guid, original_plan_guid=st.original_guid, original_plan_name=st.original_name)

    power.state_saved.connect(save_state)

    if fake:
        probe: Any = ScriptedProbe(script=demo_script if demo else None, temp_c=None if not demo else 55.0,
                                   processes={"explorer.exe", "code.exe", "steam.exe"} if demo else set())
        bright: Any = brightness_mod.FakeBrightness()
        run_key: Any = autostart_mod.MemoryRunKey()
    else:
        probe = SystemProbe()
        bright = brightness_mod.WmiBrightness()
        run_key = autostart_mod.WindowsRunKey()

    recorder = Recorder(repo, clock)
    engine = ModeEngine(settings, power, probe, recorder, clock, repo, brightness=bright)

    hotkey_backend: Any = None
    if hotkeys:
        if fake and (not demo or paths.fake_power()):
            hotkey_backend = hotkeys_mod.FakeHotkeyBackend()
        elif IS_WINDOWS:
            try:
                hotkey_backend = hotkeys_mod.WindowsHotkeyBackend()
            except RuntimeError:
                log.warning("Global hotkeys are unavailable", exc_info=True)
    hotkey_service = HotkeyService(settings, hotkey_backend)
    rules = RulesService(settings, engine, probe)

    ctx = AppContext(
        app=app,
        clock=clock,
        settings=settings,
        repo=repo,
        theme=theme,
        power=power,
        probe=probe,
        recorder=recorder,
        engine=engine,
        hotkeys=hotkey_service,
        rules=rules,
        autostart=autostart_mod.Autostart(run_key),
        data_dir=data,
        demo=bool(fake),
        tray_available=resolve_tray_available(tray_available) if app is not None and hasattr(app, "setStyleSheet") else False,
    )
    ctx.flags["power_backend"] = backend
    ctx.flags["brightness"] = bright
    if repo.recovered_from is not None:
        ctx.flags["recovered_from"] = str(repo.recovered_from)
    return ctx


def create_main_window(ctx: AppContext) -> MainWindow:
    """Create the main window (not shown) and set ``ctx.window``."""
    from pc_cooler.ui.main_window import MainWindow

    window = MainWindow(ctx)
    ctx.window = window
    window.on_quit = lambda: _quit(ctx)
    return window


def _quit(ctx: AppContext) -> None:
    shutdown(ctx)
    app = QCoreApplication.instance()
    if app is not None:
        app.quit()


# =========================================================================== services


def announce(ctx: AppContext, key: str | None, reason: str) -> None:
    """Show the on-screen mode toast for a switch to *key* (None = paused)."""
    toast = ctx.toast
    if toast is None or not ctx.settings.get("toast_enabled"):
        return
    from pc_cooler.ui.overlays.mode_toast import toast_detail

    toast.position = ctx.settings.get("toast_position")
    engine = ctx.engine
    if key is None:
        toast.show_mode(None, "Paused", "Your own power plan is active", None)
        return
    mode = engine.mode(key)
    if mode is None:
        return
    keys = engine.cycle_keys()
    index = (keys.index(key), len(keys)) if key in keys else None
    title = mode.name
    if reason == "rule" and engine.override is not None:
        title = f"{mode.name} · {engine.override.exe}"
    toast.show_mode(mode, title, toast_detail(mode, None, reason), index)


def handle_hotkey(ctx: AppContext, action: str) -> None:
    """A global hotkey was pressed."""
    from pc_cooler.core import hotkeys as hk

    engine = ctx.engine
    if action == hk.CYCLE_ACTION:
        engine.cycle("hotkey")
    elif action == hk.PAUSE_ACTION:
        engine.toggle_pause()
        announce(ctx, None if engine.paused else engine.effective_key, "hotkey")
    else:
        key = hk.action_mode(action)
        if key is not None:
            engine.set_mode(key, "hotkey")


def handle_command(ctx: AppContext, command: str) -> None:
    """A command from a second launch (``pc-cooler --mode turbo`` …)."""
    engine = ctx.engine
    if command == "show":
        if ctx.window is not None:
            ctx.window.show_main(activate=True)
    elif command.startswith("mode:"):
        key = command[5:]
        if not engine.set_mode(key, "cli"):
            log.warning("Unknown mode from the command line: %s", key)
    elif command == "cycle":
        engine.cycle("cli")
    elif command == "pause":
        engine.pause()
        announce(ctx, None, "cli")
    elif command == "resume":
        engine.resume()
    elif command == "restore":
        engine.pause()
        if ctx.power is not None:
            ctx.power.remove()
        _quit(ctx)
    else:
        log.warning("Unknown command %r", command)


def prune_history(ctx: AppContext) -> int:
    """Delete minutes older than ``history_days``."""
    days = int(ctx.settings.get("history_days"))
    cutoff = int(ctx.clock.time()) - days * 86400
    try:
        return ctx.repo.prune(cutoff)
    except Exception:  # noqa: BLE001 - housekeeping must never crash the app
        log.exception("Pruning history failed")
        return 0


def start_services(ctx: AppContext, *, start_mode: str | None = None) -> None:
    """Toast, hotkeys, rules, pruning; then the engine takes control."""
    if ctx.app is not None and hasattr(ctx.app, "setStyleSheet") and ctx.toast is None:
        from pc_cooler.ui.overlays.mode_toast import ModeToast

        ctx.toast = ModeToast()
    engine = ctx.engine
    engine.mode_changed.connect(lambda key, reason: announce(ctx, key, reason) if reason in TOAST_REASONS else None)
    ctx.hotkeys.triggered.connect(lambda action: handle_hotkey(ctx, action))
    ctx.hotkeys.sync()
    prune_history(ctx)
    timer = QTimer(engine)
    timer.setInterval(PRUNE_EVERY_MS)
    timer.timeout.connect(lambda: prune_history(ctx))
    timer.start()
    ctx.flags["prune_timer"] = timer
    if start_mode:
        if engine.mode(start_mode) is not None:
            engine.user_mode = start_mode
            ctx.settings.update(active_mode=start_mode)
            engine.governor.set_mode(engine.current)
        else:
            log.warning("Unknown mode %r; starting in %s", start_mode, engine.user_mode)
    engine.start()
    ctx.rules.start()


def shutdown(ctx: AppContext) -> None:
    """Stop everything and give the original plan back (when *restore_on_exit*). Idempotent."""
    if ctx.flags.get("shut_down"):
        return
    ctx.flags["shut_down"] = True
    try:
        ctx.rules.stop()
        ctx.engine.stop()
        ctx.hotkeys.shutdown()
        if ctx.toast is not None:
            ctx.toast.hide()
        if ctx.tray is not None:
            ctx.tray.hide()
        restore = bool(ctx.settings.get("restore_on_exit")) and not ctx.engine.paused
        if ctx.power is not None:
            ctx.power.shutdown(restore=restore)
        ctx.probe.close()
    finally:
        ctx.settings.flush()
        ctx.repo.close()
    log.info("%s shut down cleanly", APP_NAME)


# =========================================================================== modes of running


def _restore_now(fake: bool) -> int:
    """``--restore`` without a running instance: synchronous restore + delete."""
    from pc_cooler.data.settings import SettingsStore
    from pc_cooler.platform.powercfg import FakePowerBackend, PowercfgBackend, PowerError
    from pc_cooler.services.power import PlanManager, PlanState

    settings = SettingsStore(paths.settings_path())
    backend = FakePowerBackend() if fake else PowercfgBackend()
    state = PlanState(settings.get("plan_guid"), settings.get("original_plan_guid"), settings.get("original_plan_name"))
    manager = PlanManager(backend, state)
    if not state.guid:
        # Find a leftover plan by name.
        from pc_cooler.services.power import PLAN_NAME

        try:
            state.guid = next((s.guid for s in backend.list_schemes() if s.name == PLAN_NAME), "")
        except PowerError as exc:
            print(f"Could not list power plans: {exc}", file=sys.stderr)
            return 1
    if not state.guid:
        print("There is no PC Cooler power plan. Nothing to do.")
        return 0
    try:
        manager.remove()
    except PowerError as exc:
        print(f"Could not remove the PC Cooler plan: {exc}", file=sys.stderr)
        return 1
    settings.update(plan_guid="", control_enabled=False)
    settings.flush()
    print("Your original power plan is active again and the PC Cooler plan was deleted.")
    return 0


def _run_headless(args: argparse.Namespace, guard: Any) -> int:
    app = QCoreApplication.instance() or QCoreApplication(sys.argv[:1])
    guard.listen()
    ctx = create_context(app, paths.data_dir(), SystemClock(), demo=args.demo)
    guard.command_received.connect(lambda cmd: handle_command(ctx, cmd))
    start_services(ctx, start_mode=args.mode)
    print(f"{APP_NAME} {__version__} running headless in {ctx.engine.current.name} mode. Press Ctrl+C to stop.")

    def stop(*_a: object) -> None:
        app.quit()

    signal.signal(signal.SIGINT, stop)
    # Let Python handle Ctrl+C while the Qt loop runs.
    tick = QTimer()
    tick.setInterval(250)
    tick.timeout.connect(lambda: None)
    tick.start()

    def log_state() -> None:
        st = ctx.engine.state()
        cap = st.applied.max_cpu if st.applied is not None else None
        log.info("%s · limit %s%% · %s", st.mode.name, cap, st.reason)

    ctx.engine.mode_changed.connect(lambda key, reason: print(f"→ {ctx.engine.mode_names().get(key, key)} ({reason})"))
    status = QTimer()
    status.setInterval(60_000)
    status.timeout.connect(log_state)
    status.start()
    code = app.exec()
    shutdown(ctx)
    guard.release()
    return int(code)


def _show_startup_error(argv: list[str], title: str, message: str) -> None:
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(argv)
    from pc_cooler.ui import dialogs, fonts
    from pc_cooler.ui.theme import ThemeManager

    fonts.apply_app_font(app)
    ThemeManager().apply(app)
    dialogs.show_error(None, title, message)


def _app_icon() -> Any:
    from PySide6.QtGui import QIcon

    icon = QIcon()
    for name in ("icon.ico", "icon.png"):
        path = paths.asset(name)
        if path.is_file():
            icon.addFile(str(path))
    if not icon.isNull() and icon.availableSizes():
        return icon
    from pc_cooler.ui.tray import tray_icon_for

    return tray_icon_for(None)


def _make_error_reporter(holder: list[AppContext]) -> Any:
    def report(message: str) -> None:
        ctx = holder[0] if holder else None
        window = ctx.window if ctx is not None else None
        if window is not None and window.isVisible():
            window.show_toast("Something went wrong. The details were saved to the log.", "error")
        log.error("Unhandled error: %s", message)

    return report


def main(argv: Sequence[str] | None = None) -> int:
    """Run PC Cooler; returns the process exit code."""
    argv_list = list(sys.argv if argv is None else argv) or ["pc-cooler"]
    args = parse_args(argv_list[1:])
    if args.self_test is not None:
        from pc_cooler import selftest

        return selftest.run(args.self_test or None, argv_list)
    if args.demo:
        os.environ.setdefault(paths.ENV_DATA_DIR, str(paths.data_dir() / "demo"))
    fake = bool(args.demo or paths.fake_power() or not IS_WINDOWS)

    from pc_cooler.log import install_excepthook, setup_logging
    from pc_cooler.services.single_instance import InstanceStatus, SingleInstance

    guard = SingleInstance()
    status = guard.acquire(instance_command(args))
    if status is not InstanceStatus.PRIMARY:
        if status is InstanceStatus.FAILED:
            print(guard.error or f"{APP_NAME} is already running.", file=sys.stderr)
        return guard.exit_code(status)

    setup_logging()
    log.info("Starting %s %s%s", APP_NAME, __version__, " (demo)" if args.demo else "")

    if args.restore:
        guard.release()
        return _restore_now(fake)
    if args.headless:
        return _run_headless(args, guard)

    _set_app_user_model_id()
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(argv_list)
    guard.listen()
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setOrganizationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setStyle("Fusion")
    app.setQuitOnLastWindowClosed(False)

    from pc_cooler.ui import fonts
    from pc_cooler.ui.widgets.inputs import install_wheel_guard

    fonts.apply_app_font(app)
    install_wheel_guard(app)
    app.setWindowIcon(_app_icon())

    holder: list[AppContext] = []
    install_excepthook(_make_error_reporter(holder))
    started = time.monotonic()
    try:
        ctx = create_context(app, paths.data_dir(), SystemClock(), demo=args.demo, fake=fake)
    except Exception as exc:  # noqa: BLE001 - show something instead of dying silently
        log.exception("Startup failed")
        _show_startup_error(argv_list, f"{APP_NAME} couldn't start", str(exc))
        guard.release()
        return 1
    holder.append(ctx)
    window = create_main_window(ctx)
    if ctx.tray_available:
        try:
            from pc_cooler.ui.tray import Tray

            ctx.tray = Tray(ctx)
            ctx.tray.show()
        except Exception:  # noqa: BLE001 - the app works without a tray
            log.exception("Could not create the tray icon")
            ctx.tray = None
            ctx.tray_available = False
    start_services(ctx, start_mode=args.mode)
    guard.show_requested.connect(lambda: window.show_main(activate=True))
    guard.command_received.connect(lambda cmd: handle_command(ctx, cmd))
    app.aboutToQuit.connect(lambda: shutdown(ctx))
    app.commitDataRequest.connect(lambda _m: ctx.settings.flush())

    start_hidden = bool(args.minimized or args.autostart or ctx.settings.get("start_minimized"))
    if not start_hidden or not ctx.tray_available:
        window.show_main(activate=True)
    if ctx.flags.get("recovered_from"):
        window.show_toast("The history database was damaged, so PC Cooler started a new one. "
                          "The old file was kept next to it.", "warning", duration_ms=10_000)
    log.info("Ready in %.0f ms", (time.monotonic() - started) * 1000)
    code = app.exec()
    shutdown(ctx)
    guard.release()
    return int(code)
