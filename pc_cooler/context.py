"""AppContext: the shared services every page and controller can reach.

Built by :func:`pc_cooler.app.create_context`, which decides whether the real Windows backends
or the fakes are used (tests, ``--demo``, ``PCCOOLER_FAKE_POWER=1``). UI code never constructs a
backend itself.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pc_cooler.core.clock import Clock

if TYPE_CHECKING:
    from pc_cooler.data.repository import Repository
    from pc_cooler.data.settings import SettingsStore
    from pc_cooler.platform.autostart import Autostart
    from pc_cooler.services.engine import ModeEngine
    from pc_cooler.services.hotkeys import HotkeyService
    from pc_cooler.services.power import PowerService
    from pc_cooler.services.probe import Probe
    from pc_cooler.services.rules import RulesService
    from pc_cooler.services.telemetry import Recorder
    from pc_cooler.ui.theme import ThemeManager

__all__ = ["AppContext"]


@dataclass
class AppContext:
    """Shared services (one per running app)."""

    app: Any
    clock: Clock
    settings: SettingsStore
    repo: Repository
    theme: ThemeManager | None
    power: PowerService | None
    probe: Probe
    recorder: Recorder
    engine: ModeEngine
    hotkeys: HotkeyService
    rules: RulesService
    autostart: Autostart
    data_dir: Path
    #: True when running on fake backends (demo / tests / PCCOOLER_FAKE_POWER).
    demo: bool = False
    tray_available: bool = True
    window: Any = None
    tray: Any = None
    toast: Any = None
    flags: dict[str, Any] = field(default_factory=dict)
