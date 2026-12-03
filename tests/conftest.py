"""Shared pytest fixtures for PC Cooler.

The environment is forced headless and harmless at import time (before any Qt import):

* ``QT_QPA_PLATFORM=offscreen`` - no windows on the real screen;
* ``PCCOOLER_FAKE_POWER=1`` - the recording fake power backend, a scripted probe, fake
  brightness, an in-memory autostart key and fake global hotkeys (nothing is registered with
  Windows);
* ``PCCOOLER_NO_SINGLE_INSTANCE=1``.

On top of that :func:`_no_real_powercfg` makes any attempt to run ``powercfg`` with an argument
that changes the system fail the test, and every test gets its own ``PCCOOLER_DATA_DIR``.
"""

from __future__ import annotations

import gc
import os
import subprocess
import sys

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["PCCOOLER_FAKE_POWER"] = "1"
os.environ["PCCOOLER_NO_SINGLE_INSTANCE"] = "1"

from collections.abc import Iterator  # noqa: E402
from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any  # noqa: E402

import pytest  # noqa: E402

from pc_cooler.core.clock import FakeClock  # noqa: E402

#: Wednesday 2026-11-18 10:00 (naive = UTC for the fake clock) - the canonical "now" for tests.
FAKE_NOW = datetime(2026, 11, 18, 10, 0, 0)


def pytest_collection_finish(session: pytest.Session) -> None:
    """Freeze everything alive after collection so per-test ``gc.collect()`` stays cheap."""
    gc.collect()
    gc.freeze()


@pytest.fixture(autouse=True)
def _no_real_powercfg(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Fail loudly if anything tries to change the real power settings (or the registry run key)."""
    from pc_cooler.platform import powercfg

    calls: list[list[str]] = []
    real_run = subprocess.run

    def guarded_run(args: Any, *a: Any, **kw: Any) -> Any:
        argv = [str(x) for x in args] if isinstance(args, (list, tuple)) else str(args).split()
        if argv and Path(argv[0]).name.lower().startswith("powercfg"):
            calls.append(argv)
            if powercfg.is_mutating(argv[1:]):
                pytest.fail(f"test tried to run a mutating powercfg command: {argv}")
        return real_run(args, *a, **kw)

    monkeypatch.setattr(subprocess, "run", guarded_run)

    def refuse(*_a: Any, **_kw: Any) -> None:
        pytest.fail("test constructed the real powercfg runner")

    monkeypatch.setattr(powercfg, "_default_runner", refuse)
    return calls


@pytest.fixture(autouse=True)
def _qt_hygiene() -> Iterator[None]:
    """Leave no Qt state behind: hide popups, delete leftover top-level windows, collect garbage
    at a safe point and run the deferred deletes (same approach as Madhura's suite)."""
    yield
    if "PySide6.QtWidgets" not in sys.modules:
        return
    from PySide6.QtCore import QCoreApplication, QEvent, Qt
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        return
    popup = sys.modules.get("pc_cooler.ui.widgets.popup")
    if popup is not None and hasattr(popup, "PopupStack"):
        popup.PopupStack.reset()
    for w in QApplication.topLevelWidgets():
        if w.windowType() == Qt.WindowType.Popup:
            if w.isVisible():
                w.hide()
        elif w.parent() is None:
            w.hide()
            w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    gc.collect()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    gc.freeze()
    theme = sys.modules.get("pc_cooler.ui.theme")
    if theme is not None and hasattr(theme, "set_current"):
        theme.set_current(None)
    if app.styleSheet():
        app.setStyleSheet("")


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point PCCOOLER_DATA_DIR at a fresh temp directory for every test."""
    data = tmp_path / "pc-cooler-data"
    data.mkdir()
    monkeypatch.setenv("PCCOOLER_DATA_DIR", str(data))
    return data


@pytest.fixture(autouse=True)
def _no_desktop_open() -> Iterator[list[str]]:
    """Never open Explorer or a browser from a test; record what would have been opened."""
    from pc_cooler.ui import desktop

    opened: list[str] = []

    def record(target: Path | str) -> bool:
        opened.append(str(target))
        return True

    desktop.set_opener(record)
    yield opened
    desktop.set_opener(None)


@pytest.fixture
def data_dir(_isolated_data_dir: Path) -> Path:
    """The per-test data directory (same as PCCOOLER_DATA_DIR)."""
    return _isolated_data_dir


@pytest.fixture
def opened(_no_desktop_open: list[str]) -> list[str]:
    """Paths/URLs the UI asked the desktop to open."""
    return _no_desktop_open


@pytest.fixture
def fake_clock() -> FakeClock:
    """FakeClock at 2026-11-18 10:00 (naive, no DST)."""
    return FakeClock(FAKE_NOW)


@pytest.fixture
def repo(data_dir: Path) -> Iterator[Any]:
    """Repository on a temp database file."""
    from pc_cooler.data.repository import Repository

    repository = Repository(data_dir / "pc_cooler.db")
    yield repository
    repository.close()


@pytest.fixture
def settings_store(qapp: Any, data_dir: Path) -> Iterator[Any]:
    """SettingsStore on a temp settings.json (flushed at teardown)."""
    from pc_cooler.data.settings import SettingsStore

    store = SettingsStore(data_dir / "settings.json")
    yield store
    store.flush()


@pytest.fixture
def ctx(qapp: Any, data_dir: Path, fake_clock: FakeClock) -> Iterator[Any]:
    """A full AppContext on fake backends (no window), shut down at teardown."""
    from pc_cooler import app as appmod

    context = appmod.create_context(qapp, data_dir, fake_clock, fake=True, tray_available=False,
                                    synchronous_power=True)
    context.settings.update(reduce_motion=True)
    yield context
    appmod.shutdown(context)


@pytest.fixture
def window(ctx: Any) -> Iterator[Any]:
    """The main window on top of :func:`ctx`, with services started (timers stopped)."""
    from pc_cooler import app as appmod

    win = appmod.create_main_window(ctx)
    appmod.start_services(ctx)
    ctx.engine._timer.stop()  # noqa: SLF001 - tests drive ticks themselves
    ctx.rules.stop()
    for _ in range(3):
        ctx.engine.tick()
    win.show_main(activate=False)
    yield win
    win.hide()
