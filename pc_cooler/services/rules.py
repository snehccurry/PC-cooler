"""Watches running apps and the foreground window and applies per-app rules to the engine.

Also runs automatic game detection (:mod:`pc_cooler.core.games`). Checks every 3 seconds. The process list is only scanned when a "while running" rule exists;
the foreground app and full-screen state come from the engine's latest sample, so nothing is read
twice.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, QTimer

from pc_cooler.core import games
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
        self.detector = games.GameDetector()
        self.last_verdict: games.Verdict | None = None
        settings.changed.connect(self._on_setting)

    def _on_setting(self, key: str) -> None:
        if key in ("auto_game", "game_mode", "game_list", "game_excludes", "game_fullscreen") and self._timer.isActive():
            self.check()

    def start(self) -> None:
        """Start checking."""
        self._timer.start()
        self.check()

    def stop(self) -> None:
        """Stop checking."""
        self._timer.stop()

    @property
    def game(self) -> games.GameMatch | None:
        """The detected game while automatic game mode is on, else None."""
        return self.detector.active

    def _detect_game(self) -> games.GameMatch | None:
        settings = self.settings
        if not settings.get("auto_game"):
            if self.detector.active is not None:
                log.info("Automatic game mode off")
            self.detector.reset()
            self.last_verdict = None
            return None
        sample = self.engine.last_sample
        window = games.Window(
            sample.foreground if sample else None,
            sample.foreground_path if sample else None,
            bool(sample and sample.fullscreen),
            bool(sample and sample.exclusive),
            sample.foreground_pid if sample else None,
        )
        config = games.GameConfig.from_lists(settings.get("game_list"), settings.get("game_excludes"),
                                            settings.get("game_fullscreen"))
        verdict = games.classify(window, config)
        self.last_verdict = verdict
        before = self.detector.active
        active = self.detector.update(self.engine.clock.time(), window, verdict,
                                      lambda m: self.probe.is_running(m.exe, m.pid))
        if active != before:
            log.info("Game detection: %s", f"{active.title} ({active.reason})" if active else "no game")
        return active

    def check(self) -> rules_core.RuleMatch | None:
        """Evaluate the rules and game detection now and update the engine's override.

        Priority: your app rules, then a detected game (automatic game mode), then the
        full-screen rule.
        """
        rules = rules_core.rules_from_settings(self.settings.get("rules"))
        fullscreen_mode = self.settings.get("fullscreen_mode") if self.settings.get("fullscreen_turbo") else None
        known = [m.key for m in self.engine.modes()]
        sample = self.engine.last_sample
        match = None
        if rules:
            needs_procs = any(r.enabled and r.trigger == "running" for r in rules)
            running = self.probe.running_processes() if needs_procs else set()
            match = rules_core.match(rules, running, sample.foreground if sample else None, known_modes=known)
        game = self._detect_game()
        if match is None and game is not None:
            mode = self.settings.get("game_mode")
            if mode in known:
                match = rules_core.RuleMatch(mode, game.exe, "game", game.title)
        if match is None and fullscreen_mode is not None:
            match = rules_core.match([], set(), sample.foreground if sample else None,
                                     fullscreen=bool(sample and sample.fullscreen), fullscreen_mode=fullscreen_mode,
                                     known_modes=known)
        if match != self.last_match:
            log.info("App rule: %s", match.reason if match else "none")
        self.last_match = match
        self.engine.set_override(match)
        return match
