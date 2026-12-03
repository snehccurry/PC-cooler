"""Watches running apps and the foreground window and applies per-app rules to the engine.

Checks every 3 seconds. The process list is only scanned when a "while running" rule exists;
the foreground app and full-screen state come from the engine's latest sample, so nothing is read
twice.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, QTimer

from pc_cooler.core import rules as rules_core
from pc_cooler.data.settings import SettingsStore
from pc_cooler.services.engine import ModeEngine
from pc_cooler.services.probe import Probe

__all__ = ["RulesService"]

log = logging.getLogger(__name__)


class RulesService(QObject):
    """Applies :mod:`pc_cooler.core.rules` to the :class:`ModeEngine`."""

    def __init__(
        self,
        settings: SettingsStore,
        engine: ModeEngine,
        probe: Probe,
        *,
        interval_ms: int = 3000,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.settings = settings
        self.engine = engine
        self.probe = probe
        self._timer = QTimer(self)
        self._timer.setInterval(int(interval_ms))
        self._timer.timeout.connect(self.check)
        self.last_match: rules_core.RuleMatch | None = None

    def start(self) -> None:
        """Start checking."""
        self._timer.start()
        self.check()

    def stop(self) -> None:
        """Stop checking."""
        self._timer.stop()

    def check(self) -> rules_core.RuleMatch | None:
        """Evaluate the rules now and update the engine's override."""
        rules = rules_core.rules_from_settings(self.settings.get("rules"))
        fullscreen_mode = self.settings.get("fullscreen_mode") if self.settings.get("fullscreen_turbo") else None
        if not rules and fullscreen_mode is None:
            match = None
        else:
            sample = self.engine.last_sample
            needs_procs = any(r.enabled and r.trigger == "running" for r in rules)
            running = self.probe.running_processes() if needs_procs else set()
            match = rules_core.match(
                rules,
                running,
                sample.foreground if sample else None,
                fullscreen=bool(sample and sample.fullscreen),
                fullscreen_mode=fullscreen_mode,
                known_modes=[m.key for m in self.engine.modes()],
            )
        if match != self.last_match:
            log.info("App rule: %s", match.reason if match else "none")
        self.last_match = match
        self.engine.set_override(match)
        return match
