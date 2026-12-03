"""The PC Cooler power plan: create it, tune it, and give the user's own plan back.

:class:`PlanManager` is plain synchronous logic on top of a
:class:`~pc_cooler.platform.powercfg.PowerBackend`:

* :meth:`~PlanManager.setup` remembers the active plan (the user's *original* plan, persisted in
  settings so it survives a crash), finds or creates our plan — a copy of Balanced named
  "PC Cooler" — checks which processor settings this PC supports, and activates our plan.
* :meth:`~PlanManager.apply` writes only the values that changed (AC and battery) and re-activates
  the plan so Windows picks them up.
* :meth:`~PlanManager.restore` re-activates the original plan; :meth:`~PlanManager.remove` also
  deletes ours (Settings → Power plan → *Remove PC Cooler plan*, and ``--restore``).

:class:`PowerService` runs those calls on one worker thread (powercfg takes 20–80 ms per call)
and reports back through Qt signals. Apply requests are coalesced: only the newest is written.
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from PySide6.QtCore import QObject, Signal

from pc_cooler.core.modes import CpuProfile
from pc_cooler.platform.powercfg import BALANCED_GUID, SETTINGS, PowerBackend, PowerError, profile_values

__all__ = ["PLAN_NAME", "PLAN_DESCRIPTION", "PlanState", "PlanManager", "PowerService"]

log = logging.getLogger(__name__)

PLAN_NAME = "PC Cooler"
PLAN_DESCRIPTION = "Managed by PC Cooler. Your original plan is restored when PC Cooler quits."


@dataclass
class PlanState:
    """What PC Cooler remembers about plans (persisted in settings.json)."""

    guid: str = ""
    original_guid: str = ""
    original_name: str = ""


@dataclass
class PlanManager:
    """Synchronous plan management (see module docstring)."""

    backend: PowerBackend
    state: PlanState = field(default_factory=PlanState)
    supported: dict[str, bool] = field(default_factory=dict)
    last_applied: dict[tuple[str, bool], int] = field(default_factory=dict)
    new_guid: Callable[[], str] = field(default=lambda: str(uuid.uuid4()))
    is_set_up: bool = False

    # ------------------------------------------------------------------ setup
    def setup(self) -> PlanState:
        """Find or create our plan, remember the original, detect support, activate ours."""
        schemes = {s.guid: s.name for s in self.backend.list_schemes()}
        active = self.backend.active_scheme()
        ours = self.state.guid.lower() if self.state.guid and self.state.guid.lower() in schemes else ""
        if not ours:
            leftover = [g for g, n in schemes.items() if n == PLAN_NAME]
            if leftover:
                ours = leftover[0]
                log.info("Adopting existing %s plan %s", PLAN_NAME, ours)
        if not ours:
            source = BALANCED_GUID if BALANCED_GUID in schemes else (active or next(iter(schemes), ""))
            if not source:
                raise PowerError("Windows reported no power plans")
            ours = self.new_guid()
            self.backend.duplicate_scheme(source, ours)
            self.backend.rename_scheme(ours, PLAN_NAME, PLAN_DESCRIPTION)
            schemes[ours] = PLAN_NAME
            log.info("Created the %s plan %s from %s", PLAN_NAME, ours, schemes.get(source, source))
        self.state.guid = ours
        if active and active != ours:
            self.state.original_guid = active
            self.state.original_name = schemes.get(active, "")
        elif self.state.original_guid not in schemes or self.state.original_guid == ours:
            fallback = BALANCED_GUID if BALANCED_GUID in schemes else next((g for g in schemes if g != ours), "")
            self.state.original_guid = fallback
            self.state.original_name = schemes.get(fallback, "")
        self.supported = {name: self.backend.query_value(ours, name) is not None for name in SETTINGS}
        missing = [SETTINGS[n][0] for n, ok in self.supported.items() if not ok]
        if missing:
            log.info("Processor settings not available on this PC: %s", ", ".join(missing))
        self.last_applied.clear()
        self.backend.set_active(ours)
        self.is_set_up = True
        return self.state

    # ------------------------------------------------------------------ apply
    def apply(self, ac: CpuProfile, dc: CpuProfile) -> bool:
        """Write the values that changed and re-activate our plan. True when anything was written."""
        if not self.is_set_up:
            raise PowerError("The PC Cooler plan is not set up")
        wrote = False
        for on_ac, profile in ((True, ac), (False, dc)):
            for name, value in profile_values(profile).items():
                if not self.supported.get(name, False):
                    continue
                if self.last_applied.get((name, on_ac)) == value:
                    continue
                try:
                    self.backend.set_value(self.state.guid, name, value, ac=on_ac)
                except PowerError:
                    log.warning("Could not set %s; treating it as unsupported", SETTINGS[name][0], exc_info=True)
                    self.supported[name] = False
                    continue
                self.last_applied[(name, on_ac)] = value
                wrote = True
        if wrote:
            self.backend.set_active(self.state.guid)
        return wrote

    # ------------------------------------------------------------------ restore / remove
    def restore(self) -> bool:
        """Re-activate the original plan (when it still exists and ours is active). True if switched."""
        if not self.state.original_guid:
            return False
        schemes = {s.guid for s in self.backend.list_schemes()}
        if self.state.original_guid not in schemes:
            log.warning("The original plan %s no longer exists", self.state.original_guid)
            target = BALANCED_GUID if BALANCED_GUID in schemes else ""
            if not target:
                return False
        else:
            target = self.state.original_guid
        active = self.backend.active_scheme()
        if active == target:
            self.is_set_up = False
            return False
        if active and self.state.guid and active != self.state.guid:
            # The user picked another plan themselves: leave it alone.
            self.is_set_up = False
            return False
        self.backend.set_active(target)
        self.is_set_up = False
        self.last_applied.clear()
        return True

    def remove(self) -> None:
        """Restore the original plan and delete ours."""
        guid = self.state.guid
        schemes = {s.guid for s in self.backend.list_schemes()}
        if guid and guid in schemes:
            if self.backend.active_scheme() == guid:
                target = self.state.original_guid if self.state.original_guid in schemes else BALANCED_GUID
                if target not in schemes or target == guid:
                    target = next((g for g in schemes if g != guid), "")
                if target:
                    self.backend.set_active(target)
            self.backend.delete_scheme(guid)
            log.info("Deleted the %s plan %s", PLAN_NAME, guid)
        self.state.guid = ""
        self.is_set_up = False
        self.last_applied.clear()

    def external_change(self) -> str | None:
        """The GUID of the active plan when it is not ours (the user switched plans), else None."""
        if not self.is_set_up:
            return None
        active = self.backend.active_scheme()
        return active if active and active != self.state.guid else None

    def scheme_name(self, guid: str) -> str:
        """Display name of plan *guid* (empty when unknown)."""
        for s in self.backend.list_schemes():
            if s.guid == guid:
                return s.name
        return ""


class PowerService(QObject):
    """Runs :class:`PlanManager` calls off the UI thread and reports through signals.

    ``status`` is one of ``"off"``, ``"starting"``, ``"active"``, ``"paused"``, ``"external"``
    (the user switched plans in Windows) or ``"error"``.
    """

    status_changed = Signal(str)
    error = Signal(str)
    applied = Signal(object, object)  # (ac CpuProfile, dc CpuProfile)
    state_saved = Signal(object)  # PlanState
    _done = Signal(object)  # internal: (op, result | Exception)

    def __init__(self, manager: PlanManager, *, synchronous: bool = False, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.manager = manager
        self._sync = synchronous
        self._executor: ThreadPoolExecutor | None = None
        self._lock = threading.Lock()
        self._pending_apply: tuple[CpuProfile, CpuProfile] | None = None
        self._apply_future: Future[Any] | None = None
        self.status = "off"
        self.last_error: str = ""
        self._done.connect(self._on_done)

    # ------------------------------------------------------------------ plumbing
    def _submit(self, op: str, fn: Callable[[], Any]) -> None:
        def run() -> None:
            try:
                result: Any = fn()
            except Exception as exc:  # noqa: BLE001 - reported through the error signal
                log.exception("Power operation %s failed", op)
                result = exc
            self._done.emit((op, result))

        if self._sync:
            run()
            return
        if self._executor is None:
            self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pc-cooler-power")
        future = self._executor.submit(run)
        if op == "apply":
            self._apply_future = future

    def _set_status(self, status: str) -> None:
        if status != self.status:
            self.status = status
            self.status_changed.emit(status)

    def _on_done(self, payload: tuple[str, Any]) -> None:
        op, result = payload
        if isinstance(result, Exception):
            self.last_error = str(result) or result.__class__.__name__
            if op in ("setup", "apply"):
                self._set_status("error")
            self.error.emit(self.last_error)
            return
        if op == "setup":
            self.state_saved.emit(self.manager.state)
            self._set_status("active")
        elif op == "apply" and result is not None:
            self.applied.emit(*result)
        elif op in ("restore", "remove"):
            self.state_saved.emit(self.manager.state)
            self._set_status("paused" if op == "restore" else "off")
        elif op == "check" and result:
            self._set_status("external")

    # ------------------------------------------------------------------ API
    def start(self) -> None:
        """Set up and activate the PC Cooler plan."""
        self._set_status("starting")
        self._submit("setup", self.manager.setup)

    def apply(self, ac: CpuProfile, dc: CpuProfile) -> None:
        """Queue a write (coalesced: if one is pending, only the newest values are written)."""
        if self.status not in ("active", "starting"):
            return
        with self._lock:
            already_queued = self._pending_apply is not None
            self._pending_apply = (ac, dc)
        if already_queued and not self._sync:
            return

        def run() -> tuple[CpuProfile, CpuProfile] | None:
            with self._lock:
                job = self._pending_apply
                self._pending_apply = None
            if job is None or not self.manager.is_set_up:
                return None
            self.manager.apply(*job)
            return job

        self._submit("apply", run)

    def restore(self) -> None:
        """Give the original plan back (pause)."""
        with self._lock:
            self._pending_apply = None
        self._submit("restore", self.manager.restore)

    def remove(self) -> None:
        """Restore the original plan and delete ours."""
        with self._lock:
            self._pending_apply = None
        self._submit("remove", self.manager.remove)

    def check_external(self) -> None:
        """Detect the user switching plans in Windows (status becomes ``"external"``)."""
        if self.status != "active":
            return
        self._submit("check", self.manager.external_change)

    def shutdown(self, restore: bool = True, timeout: float = 5.0) -> None:
        """Finish queued work, optionally restore the original plan, stop the worker (blocking)."""
        with self._lock:
            self._pending_apply = None
        if self._executor is not None:
            self._executor.shutdown(wait=True)
            self._executor = None
        if restore and self.manager.is_set_up:
            try:
                self.manager.restore()
            except Exception:  # noqa: BLE001 - quitting must not fail
                log.exception("Could not restore the original power plan")
        self.status = "off"
