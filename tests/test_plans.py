"""Plans: export, share codes, validation of bad input, and the import preview / merge."""

from __future__ import annotations

import base64
import json
import zlib
from typing import Any

import pytest

from pc_cooler.core import plans
from pc_cooler.core.modes import all_modes, builtin, mode_from_dict, mode_range, with_range
from pc_cooler.core.plans import PlanError, full_plan, mode_plan, parse_plan, plan_changes, to_code, to_json

LIBRARY = {
    "key": "custom-library", "name": "Library", "tagline": "Silent", "behavior": "glide",
    "low": {"max_cpu": 40, "min_cpu": 5, "boost": "off", "cooling": "passive", "epp": 90},
    "high": {"max_cpu": 75, "min_cpu": 5, "boost": "efficient", "cooling": "passive", "epp": 60},
    "icon": "leaf", "color": "#F472B6", "battery_max": 60, "in_cycle": False,
    "tuning": {"low_load": 15.0, "high_load": 70.0, "game_floor": 0.5},
}


def _settings(**over: Any) -> dict[str, Any]:
    base = {"custom_modes": [], "mode_ranges": {}, "cycle": ["arctic", "focus", "glide", "turbo", "auto"], "rules": [],
            "auto_game": False, "game_mode": "turbo", "game_list": [], "game_excludes": [], "game_fullscreen": True}
    base.update(over)
    return base


def _current(settings: dict[str, Any]) -> dict[str, Any]:
    return {m.key: m for m in all_modes(settings["custom_modes"], settings["mode_ranges"])}


# ============================================================================ round trip


def test_mode_round_trip_through_code_and_file() -> None:
    mode = mode_from_dict(LIBRARY)
    doc = mode_plan(mode, app_version="2.1.0")
    code = to_code(doc)
    assert code.startswith("PCC1:") and "=" not in code and len(code) < 600
    for text in (code, to_json(doc), to_json(doc).encode("utf-8")):
        plan = parse_plan(text)
        assert plan.kind == "mode" and plan.name == "Library"
        assert plan.modes[0] == mode


def test_share_code_survives_chat_formatting() -> None:
    code = to_code(mode_plan(builtin("glide")))
    messy = "Here's my plan:\n  " + "\n".join(code[i:i + 40] for i in range(0, len(code), 40)) + "  ."
    assert parse_plan(messy).modes[0].name == "Glide"


def test_full_plan_round_trip() -> None:
    settings = _settings(custom_modes=[LIBRARY], mode_ranges={"glide": [40, 90]}, auto_game=True,
                         game_list=["dolphin.exe"], rules=[{"exe": "obs64.exe", "mode": "custom-library",
                                                           "trigger": "running", "enabled": True}])
    modes = all_modes(settings["custom_modes"], settings["mode_ranges"])
    base = {m.key: m for m in all_modes(settings["custom_modes"])}
    doc = full_plan(modes, base, settings, app_version="2.1.0")
    assert [m["key"] for m in doc["modes"]] == ["glide", "custom-library"]  # unchanged built-ins are left out
    plan = parse_plan(to_code(doc))
    assert plan.kind == "all"
    assert plan.based_on == {"glide": "glide"}
    assert mode_range(plan.modes[0]) == (40, 90)
    assert plan.automatic == {"auto_game": True, "game_mode": "turbo", "game_list": ["dolphin.exe"],
                              "game_excludes": [], "game_fullscreen": True}
    assert plan.rules == ({"exe": "obs64.exe", "mode": "custom-library", "trigger": "running", "enabled": True},)


# ============================================================================ bad input


def _code(doc: Any) -> str:
    raw = json.dumps(doc).encode()
    return "PCC1:" + base64.urlsafe_b64encode(zlib.compress(raw)).decode().rstrip("=")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "Paste a share code"),
        ("hello there", "isn't a share code"),
        ("PCC1:", "incomplete"),
        ("PCC1:abc$def", "incomplete"),
        ("PCC1:AAAA", "damaged"),
        ("PCC2:xyz", r"newer PC Cooler \(format 2\)"),
        ('{"format": "something-else"}', "isn't a PC Cooler plan"),
        ('{"format": "pccooler-plan", "version": 9, "modes": []}', "newer PC Cooler"),
        ('{"format": "pccooler-plan", "version": "1", "modes": []}', "no valid version"),
        ('{"format": "pccooler-plan", "version": 1}', "no modes"),
        ('{"format": "pccooler-plan", "version": 1, "modes": []}', "empty"),
        ('{"format": "pccooler-plan", "version": 1, "modes": [3]}', "not readable"),
        ('{"format": "pccooler-plan", "version": 1, "modes": [{"behavior": "warp"}]}', "unknown behavior"),
        ('[1, 2]', "isn't a PC Cooler plan"),
    ],
)
def test_bad_input_gives_friendly_errors(text: str, message: str) -> None:
    with pytest.raises(PlanError, match=message):
        parse_plan(text)


def test_truncated_code_is_reported() -> None:
    code = to_code(mode_plan(builtin("turbo")))
    with pytest.raises(PlanError):
        parse_plan(code[:-12])


def test_binary_file_and_too_many_modes() -> None:
    with pytest.raises(PlanError, match="isn't text"):
        parse_plan(b"\xff\xfe\x00\x81")
    doc = {"format": "pccooler-plan", "version": 1, "modes": [LIBRARY] * (plans.MAX_MODES + 1)}
    with pytest.raises(PlanError, match="at most"):
        parse_plan(json.dumps(doc))


def test_values_are_clamped_and_junk_dropped() -> None:
    wild = dict(LIBRARY, key="../../evil", name="  A very very long name that keeps going  ", color="red",
                icon="skull", battery_max=1000, brightness=900, evil="x",
                low={"max_cpu": 1, "min_cpu": -50, "boost": "off", "cooling": "passive", "epp": 500, "x": 1},
                high={"max_cpu": 400, "min_cpu": 5, "boost": "on", "cooling": "active", "epp": -3},
                tuning={"low_load": -10, "hold_s": 1e9, "unknown": 5, "game_floor": "x"})
    plan = parse_plan(_code({"format": "pccooler-plan", "version": 1, "modes": [wild]}))
    m = plan.modes[0]
    assert m.key.startswith("custom-") and len(m.name) <= 24
    assert m.color.startswith("#") and m.icon == "snowflake"
    assert m.battery_max == 100 and m.brightness == 100
    assert mode_range(m) == (20, 100)  # adaptive minimum lifted to the floor, max capped at 100
    assert m.low.epp == 100 and m.high.epp == 0
    assert m.tuning == {"low_load": 0.0, "hold_s": 3600.0}


def test_builtin_key_without_based_on_becomes_custom() -> None:
    fake = dict(builtin("turbo").to_dict(), name="Turbo")
    plan = parse_plan(json.dumps({"format": "pccooler-plan", "version": 1, "modes": [fake]}))
    assert plan.modes[0].key != "turbo" and plan.based_on == {}


# ============================================================================ preview + apply


def test_import_as_new_renames_and_adds_to_cycle() -> None:
    settings = _settings(custom_modes=[LIBRARY])
    shared = dict(LIBRARY, in_cycle=True)
    plan = parse_plan(to_code({"format": "pccooler-plan", "version": 1, "modes": [shared]}))
    result = plan_changes(plan, "new", settings, _current(settings))
    assert [c.kind for c in result.changes] == ["add"]
    assert result.changes[0].text.startswith("New mode: Library 2 (") and "renamed from Library" in result.changes[0].text
    new_key = result.added_keys[0]
    assert new_key != "custom-library"
    assert [d["name"] for d in result.updates["custom_modes"]] == ["Library", "Library 2"]
    assert result.updates["cycle"][-1] == new_key


def test_overwrite_replaces_a_custom_mode_and_sets_builtin_ranges() -> None:
    settings = _settings(custom_modes=[LIBRARY])
    changed = dict(LIBRARY, high=dict(LIBRARY["high"], max_cpu=90))
    glide = with_range(builtin("glide"), 30, 80)
    doc = {"format": "pccooler-plan", "version": 1, "kind": "all",
           "modes": [dict(glide.to_dict(), based_on="glide"), changed],
           "automatic": {"auto_game": True, "game_mode": "custom-library", "game_list": ["Emu"]},
           "rules": [{"exe": "obs64.exe", "mode": "glide", "trigger": "running", "enabled": True}]}
    plan = parse_plan(to_json(doc))
    result = plan_changes(plan, "overwrite", settings, _current(settings))
    texts = [c.text for c in result.changes]
    assert texts[0] == "Glide: CPU range 50–100% → 30–80%"
    assert texts[1].startswith("Replace Library with Library")
    assert "Automatic game mode: turned on, games use Library, 1 game listed" in texts
    assert "App rules: replace yours with 1 rule" in texts
    u = result.updates
    assert u["mode_ranges"] == {"glide": [30, 80]}
    assert u["custom_modes"][0]["high"]["max_cpu"] == 90
    assert u["auto_game"] is True and u["game_mode"] == "custom-library" and u["game_list"] == ["emu.exe"]
    assert u["rules"][0]["mode"] == "glide"


def test_import_as_new_merges_lists_and_remaps_rules() -> None:
    settings = _settings(game_list=["mine.exe"], auto_game=False)
    doc = {"format": "pccooler-plan", "version": 1, "kind": "all", "modes": [LIBRARY],
           "automatic": {"auto_game": True, "game_list": ["theirs.exe"]},
           "rules": [{"exe": "vlc.exe", "mode": "custom-library", "trigger": "foreground", "enabled": True}]}
    result = plan_changes(parse_plan(json.dumps(doc)), "new", settings, _current(settings))
    u = result.updates
    assert u["game_list"] == ["mine.exe", "theirs.exe"]
    assert "Automatic game mode: add 1 game (theirs.exe)" in [c.text for c in result.changes]
    assert "auto_game" not in u  # your own switches stay as they are
    assert any(c.kind == "skip" and "switches stay" in c.text for c in result.changes)
    assert u["rules"][0]["mode"] == result.added_keys[0]


def test_importing_what_you_already_have_changes_nothing() -> None:
    settings = _settings(mode_ranges={"turbo": [10, 80]})
    current = _current(settings)
    plan = parse_plan(to_code(mode_plan(current["turbo"])))
    result = plan_changes(plan, "overwrite", settings, current)
    assert result.updates == {}
    assert "no change" in result.changes[0].text


# ============================================================================ sheets


def test_share_sheet_copies_a_code_and_saves_a_file(window: Any, qapp: Any, tmp_path: Any) -> None:
    from PySide6.QtGui import QGuiApplication

    ctx = window.ctx
    ctx.engine.set_range("glide", 40, 90)
    page = window.page("modes")
    window.show_page("modes")
    sheet = page.share_plan("glide")
    assert sheet is not None and sheet.scope.value() == "mode"
    assert "CPU range 40–90%" in sheet.summary.text()
    code = sheet.code()
    assert code.startswith("PCC1:") and f"{len(code)} characters" == sheet.length.text()
    sheet.copy_button.click()
    assert QGuiApplication.clipboard().text() == code
    assert mode_range(parse_plan(code).modes[0]) == (40, 90)
    path = sheet.save_file(str(tmp_path / "glide plan.txt"))
    assert path is not None and path.endswith(".pccplan")
    assert parse_plan(open(path, "rb").read()).name == "Glide"
    sheet.scope.set_value("all")
    sheet.refresh()
    everything = parse_plan(sheet.code())
    assert everything.kind == "all" and [m.key for m in everything.modes] == ["glide"]
    sheet.close_sheet()


def test_import_sheet_previews_then_applies(window: Any, qapp: Any, tmp_path: Any) -> None:
    ctx = window.ctx
    page = window.page("modes")
    window.show_page("modes")
    sheet = page.import_plan()
    assert sheet is not None and not sheet.import_button.isEnabled()
    sheet.code_box.set_text("PCC1:not-a-real-code")
    assert sheet.error.isVisibleTo(sheet) and not sheet.import_button.isEnabled()
    code = to_code(mode_plan(mode_from_dict(LIBRARY)))
    file = tmp_path / "library.pccplan"
    file.write_text(to_json(mode_plan(mode_from_dict(LIBRARY))), encoding="utf-8")
    sheet.open_file(str(file))
    assert not sheet.error.isVisibleTo(sheet) and sheet.import_button.isEnabled()
    assert sheet.change_texts() and sheet.change_texts()[0].startswith("New mode: Library")
    sheet.code_box.set_text(code)
    sheet.how.set_value("overwrite")
    sheet._refresh_preview()  # noqa: SLF001
    assert sheet.apply()
    assert [m["name"] for m in ctx.settings.get("custom_modes")] == ["Library"]
    assert ctx.engine.mode("custom-library") is not None
    assert page.selected() == "custom-library"
    # the same code again, as new: it is renamed rather than replacing yours
    again = page.import_plan(code)
    assert again is not None and "Library 2" in again.change_texts()[0]
    again.apply()
    assert [m["name"] for m in ctx.settings.get("custom_modes")] == ["Library", "Library 2"]


def test_import_sheet_rejects_unreadable_files(window: Any, tmp_path: Any) -> None:
    sheet = window.page("modes").import_plan()
    assert sheet is not None
    sheet.open_file(str(tmp_path / "missing.pccplan"))
    assert "Couldn't open" in sheet.error.text()
    bad = tmp_path / "bad.pccplan"
    bad.write_bytes(b"\xff\xfe\x00\x81")
    sheet.open_file(str(bad))
    assert "isn't text" in sheet.error.text() and not sheet.import_button.isEnabled()
