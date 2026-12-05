"""powercfg parsing, the recording fake backend, PlanManager and PowerService.

Nothing here touches the real power settings: the real backend is only exercised with an
injected runner that records argument lists, and the conftest guard fails any test that would
run a mutating ``powercfg`` command.
"""

from __future__ import annotations

import subprocess
from typing import Any

import pytest

from pc_cooler.core.modes import CpuProfile, builtin
from pc_cooler.platform import powercfg
from pc_cooler.platform.powercfg import (
    BALANCED_GUID,
    SUB_PROCESSOR,
    FakePowerBackend,
    PowercfgBackend,
    PowerError,
    is_mutating,
    parse_active,
    parse_list,
    parse_query,
    profile_values,
)
from pc_cooler.services.power import PLAN_NAME, PlanManager, PlanState, PowerService

HIGH = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
OURS = "11111111-2222-3333-4444-555555555555"

LIST_OUTPUT = """
Existing Power Schemes (* Active)
-----------------------------------
Power Scheme GUID: 381b4222-f694-41f0-9685-ff5bb260df2e  (Balanced)
Power Scheme GUID: 8C5E7FDA-E8BF-4A96-9A85-A6E23A8C635C  (High performance) *
Power Scheme GUID: a1841308-3541-4fab-bc81-f71556f20b4a  (Energiesparmodus (DE))
"""

QUERY_OUTPUT = """
Power Scheme GUID: 381b4222-f694-41f0-9685-ff5bb260df2e  (Balanced)
  Subgroup GUID: 54533251-82be-4824-96c1-47b60b740d00  (Processor power management)
    Power Setting GUID: bc5038f7-23e0-4960-96da-33abaf5935ec  (Maximum processor state)
      Minimum Possible Setting: 0x00000000
      Maximum Possible Setting: 0x00000064
      Possible Settings increment: 0x00000001
      Possible Settings units: %
    Current AC Power Setting Index: 0x00000064
    Current DC Power Setting Index: 0x00000050
"""


# ============================================================================ parsing


def test_parse_list_any_language_and_active_marker() -> None:
    schemes = parse_list(LIST_OUTPUT)
    assert [s.name for s in schemes] == ["Balanced", "High performance", "Energiesparmodus (DE)"]
    assert schemes[1].guid == HIGH and schemes[1].active
    assert not schemes[0].active


def test_parse_active_and_query() -> None:
    assert parse_active("Power Scheme GUID: 381B4222-F694-41F0-9685-FF5BB260DF2E  (Balanced)") == BALANCED_GUID
    assert parse_active("nothing here") is None
    assert parse_query(QUERY_OUTPUT) == (100, 80)
    assert parse_query("Invalid parameters") is None


def test_profile_values_map_to_powercfg_indexes() -> None:
    arctic = profile_values(builtin("arctic").high)
    assert arctic == {"max_cpu": 55, "min_cpu": 5, "boost": 0, "cooling": 0, "epp": 85}
    turbo = profile_values(builtin("turbo").high)
    assert turbo["boost"] == 2 and turbo["cooling"] == 1
    assert profile_values(CpuProfile(boost="efficient"))["boost"] == 3


@pytest.mark.parametrize(
    ("args", "mutating"),
    [
        (["/list"], False),
        (["/L"], False),
        (["/getactivescheme"], False),
        (["/qh", BALANCED_GUID], False),
        (["/Q"], False),
        (["/S", BALANCED_GUID], True),
        (["/setactive", BALANCED_GUID], True),
        (["/DuplicateScheme", BALANCED_GUID], True),
        (["/setacvalueindex", "x"], True),
        (["-setdcvalueindex", "x"], True),
        (["/delete", "x"], True),
        (["/changename", "x"], True),
        ([], False),
    ],
)
def test_is_mutating(args: list[str], mutating: bool) -> None:
    assert is_mutating(args) is mutating


# ============================================================================ real backend (injected runner)


class Recorder:
    def __init__(self, outputs: dict[str, str] | None = None, fail: set[str] | None = None) -> None:
        self.calls: list[list[str]] = []
        self.outputs = outputs or {}
        self.fail = fail or set()

    def __call__(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        if args[0] in self.fail:
            return subprocess.CompletedProcess(args, 1, "Unable to perform operation.", "")
        return subprocess.CompletedProcess(args, 0, self.outputs.get(args[0], ""), "")


def test_powercfg_backend_builds_commands_without_running_powercfg() -> None:
    runner = Recorder({"/list": LIST_OUTPUT, "/getactivescheme": f"GUID: {HIGH}", "/qh": QUERY_OUTPUT})
    backend = PowercfgBackend(runner)
    assert len(backend.list_schemes()) == 3
    assert backend.active_scheme() == HIGH
    assert backend.query_value(BALANCED_GUID, "max_cpu") == (100, 80)
    backend.set_value(OURS, "boost", 0, ac=False)
    backend.set_active(OURS)
    assert runner.calls[-2] == ["/setdcvalueindex", OURS, SUB_PROCESSOR, powercfg.SETTINGS["boost"][1], "0"]
    assert backend.commands == [runner.calls[-2], runner.calls[-1]]
    assert runner.calls[2][0] == "/qh"  # hidden settings need /qh


def test_powercfg_backend_errors() -> None:
    backend = PowercfgBackend(Recorder(fail={"/setactive", "/qh"}))
    with pytest.raises(PowerError, match="Unable to perform"):
        backend.set_active(OURS)
    assert backend.query_value(OURS, "epp") is None

    def broken(_args: list[str]) -> Any:
        raise OSError("powercfg not found")

    with pytest.raises(PowerError, match="Could not run powercfg"):
        PowercfgBackend(broken).list_schemes()


# ============================================================================ fake backend


def test_fake_backend_records_commands() -> None:
    fake = FakePowerBackend()
    fake.duplicate_scheme(BALANCED_GUID, OURS)
    fake.set_value(OURS, "max_cpu", 70, ac=True)
    fake.set_active(OURS)
    assert fake.mutations() == [
        f"powercfg /duplicatescheme {BALANCED_GUID} {OURS}",
        f"powercfg /setacvalueindex {OURS} SUB_PROCESSOR PROCTHROTTLEMAX 70",
        f"powercfg /setactive {OURS}",
    ]
    assert fake.query_value(OURS, "max_cpu") == (70, 100)
    with pytest.raises(PowerError):
        fake.delete_scheme(OURS)  # active
    with pytest.raises(PowerError):
        fake.set_active("nope")


# ============================================================================ PlanManager


def make_manager(**fake_kw: Any) -> tuple[PlanManager, FakePowerBackend]:
    fake = FakePowerBackend(active=HIGH, **fake_kw)
    return PlanManager(fake, PlanState(), new_guid=lambda: OURS), fake


def test_setup_duplicates_balanced_and_remembers_the_original() -> None:
    mgr, fake = make_manager()
    state = mgr.setup()
    assert state.guid == OURS and state.original_guid == HIGH and state.original_name == "High performance"
    assert fake.schemes[OURS] == PLAN_NAME
    assert fake.active == OURS
    assert fake.commands[0] == f"powercfg /duplicatescheme {BALANCED_GUID} {OURS}"
    assert all(mgr.supported.values())


def test_setup_adopts_a_leftover_plan_and_never_duplicates_twice() -> None:
    mgr, fake = make_manager()
    mgr.setup()
    mgr.restore()
    again = PlanManager(fake, PlanState(), new_guid=lambda: "should-not-be-used")
    again.setup()
    assert again.state.guid == OURS
    assert sum("duplicatescheme" in c for c in fake.commands) == 1
    assert again.state.original_guid == HIGH


def test_apply_writes_only_changes_and_reactivates() -> None:
    mgr, fake = make_manager()
    mgr.setup()
    fake.commands.clear()
    focus = builtin("focus").high
    assert mgr.apply(focus, focus.capped(70))
    assert sum("setacvalueindex" in c for c in fake.commands) == 5
    assert sum("setdcvalueindex" in c for c in fake.commands) == 5
    assert fake.commands[-1] == f"powercfg /setactive {OURS}"
    fake.commands.clear()
    assert not mgr.apply(focus, focus.capped(70))
    assert fake.commands == []
    lower = CpuProfile(max_cpu=60, min_cpu=5, boost="efficient", cooling="passive", epp=55)
    assert mgr.apply(lower, focus.capped(70))
    assert [c for c in fake.commands if "value" in c] == [
        f"powercfg /setacvalueindex {OURS} SUB_PROCESSOR PROCTHROTTLEMAX 60"
    ]


def test_unsupported_settings_are_skipped() -> None:
    mgr, fake = make_manager(unsupported={"cooling", "epp"})
    mgr.setup()
    assert mgr.supported["cooling"] is False and mgr.supported["max_cpu"] is True
    mgr.apply(CpuProfile(), CpuProfile())
    assert not any("SYSCOOLPOL" in c or "PERFEPP" in c for c in fake.commands)


def test_apply_requires_setup() -> None:
    mgr, _ = make_manager()
    with pytest.raises(PowerError):
        mgr.apply(CpuProfile(), CpuProfile())


def test_restore_returns_to_the_original_plan() -> None:
    mgr, fake = make_manager()
    mgr.setup()
    assert mgr.restore()
    assert fake.active == HIGH
    assert not mgr.is_set_up


def test_restore_leaves_a_plan_the_user_picked_alone() -> None:
    mgr, fake = make_manager()
    mgr.setup()
    fake.active = "a1841308-3541-4fab-bc81-f71556f20b4a"  # user chose Power saver in Windows
    assert mgr.external_change() == fake.active
    assert not mgr.restore()
    assert fake.active == "a1841308-3541-4fab-bc81-f71556f20b4a"


def test_restore_falls_back_to_balanced_when_the_original_is_gone() -> None:
    mgr, fake = make_manager()
    mgr.setup()
    del fake.schemes[HIGH]
    assert mgr.restore()
    assert fake.active == BALANCED_GUID


def test_remove_restores_and_deletes_our_plan() -> None:
    mgr, fake = make_manager()
    mgr.setup()
    mgr.remove()
    assert OURS not in fake.schemes
    assert fake.active == HIGH
    assert mgr.state.guid == ""


def test_setup_when_our_plan_was_already_active() -> None:
    """After a crash Windows may still have our plan active: the original is kept from settings."""
    fake = FakePowerBackend(active=HIGH)
    first = PlanManager(fake, PlanState(), new_guid=lambda: OURS)
    first.setup()
    saved = PlanState(first.state.guid, first.state.original_guid, first.state.original_name)
    again = PlanManager(fake, saved)
    again.setup()
    assert again.state.original_guid == HIGH
    again.restore()
    assert fake.active == HIGH


# ============================================================================ PowerService


def test_power_service_statuses(qapp: Any) -> None:
    mgr, fake = make_manager()
    svc = PowerService(mgr, synchronous=True)
    statuses: list[str] = []
    saved: list[PlanState] = []
    applied: list[Any] = []
    svc.status_changed.connect(statuses.append)
    svc.state_saved.connect(saved.append)
    svc.applied.connect(lambda ac, dc: applied.append(ac))
    svc.apply(CpuProfile(), CpuProfile())  # not started: ignored
    assert applied == []
    svc.start()
    assert statuses == ["starting", "active"] and saved[-1].guid == OURS
    svc.apply(builtin("arctic").high, builtin("arctic").high)
    assert applied == [builtin("arctic").high]
    fake.active = HIGH
    svc.check_external()
    assert svc.status == "external"
    svc.restore()
    assert svc.status == "paused"
    svc.shutdown()
    assert svc.status == "off"


def test_power_service_reports_errors(qapp: Any) -> None:
    mgr, _ = make_manager(fail_on={"duplicate_scheme"})
    svc = PowerService(mgr, synchronous=True)
    errors: list[str] = []
    svc.error.connect(errors.append)
    svc.start()
    assert svc.status == "error"
    assert errors and "simulated" in errors[0]


def test_power_service_threaded_shutdown_restores(qapp: Any) -> None:
    mgr, fake = make_manager()
    svc = PowerService(mgr)  # real worker thread
    svc.start()
    svc.shutdown(restore=True)
    assert fake.active == HIGH
