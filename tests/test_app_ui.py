"""App wiring and UI smoke tests (offscreen, fake backends)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pc_cooler import app as appmod
from pc_cooler import paths
from pc_cooler.ui.pages import PAGE_KEYS

# ============================================================================ app wiring


def test_parse_args_and_instance_commands() -> None:
    assert appmod.instance_command(appmod.parse_args([])) == "show"
    assert appmod.instance_command(appmod.parse_args(["--mode", "turbo"])) == "mode:turbo"
    assert appmod.instance_command(appmod.parse_args(["--cycle"])) == "cycle"
    assert appmod.instance_command(appmod.parse_args(["--pause"])) == "pause"
    assert appmod.instance_command(appmod.parse_args(["--resume"])) == "resume"
    assert appmod.instance_command(appmod.parse_args(["--restore"])) == "restore"


def test_create_context_uses_fakes(ctx: Any) -> None:
    from pc_cooler.platform.hotkeys import FakeHotkeyBackend
    from pc_cooler.platform.powercfg import FakePowerBackend

    assert ctx.demo
    assert isinstance(ctx.flags["power_backend"], FakePowerBackend)
    assert isinstance(ctx.hotkeys.backend, FakeHotkeyBackend)


def test_start_services_and_shutdown_restore_the_plan(ctx: Any) -> None:
    backend = ctx.flags["power_backend"]
    original = backend.active
    appmod.start_services(ctx, start_mode="arctic")
    ctx.engine._timer.stop()  # noqa: SLF001
    ctx.engine.tick()
    assert ctx.engine.user_mode == "arctic"
    assert backend.active != original
    assert ctx.settings.get("plan_guid") == backend.active
    appmod.shutdown(ctx)
    assert backend.active == original
    appmod.shutdown(ctx)  # idempotent


def test_shutdown_without_restore(ctx: Any) -> None:
    backend = ctx.flags["power_backend"]
    ctx.settings.update(restore_on_exit=False)
    appmod.start_services(ctx)
    ctx.engine.tick()
    ours = backend.active
    appmod.shutdown(ctx)
    assert backend.active == ours


def test_handle_command_and_hotkeys(ctx: Any) -> None:
    appmod.start_services(ctx)
    ctx.engine._timer.stop()  # noqa: SLF001
    appmod.handle_command(ctx, "mode:turbo")
    assert ctx.engine.effective_key == "turbo"
    appmod.handle_command(ctx, "mode:warp")  # unknown: ignored
    assert ctx.engine.effective_key == "turbo"
    appmod.handle_command(ctx, "cycle")
    assert ctx.engine.effective_key == "auto"
    appmod.handle_command(ctx, "pause")
    assert ctx.engine.paused
    appmod.handle_command(ctx, "resume")
    assert not ctx.engine.paused
    appmod.handle_hotkey(ctx, "mode:arctic")
    assert ctx.engine.effective_key == "arctic"
    appmod.handle_hotkey(ctx, "pause")
    assert ctx.engine.paused
    appmod.handle_hotkey(ctx, "pause")
    assert not ctx.engine.paused


def test_hotkey_press_switches_and_shows_the_toast(ctx: Any) -> None:
    appmod.start_services(ctx)
    ctx.engine._timer.stop()  # noqa: SLF001
    ctx.engine.set_mode("focus")
    assert ctx.hotkeys.backend.press("Ctrl+Alt+Shift+C")
    assert ctx.engine.effective_key == "glide"
    assert ctx.toast is not None and ctx.toast.title() == "Glide"
    assert "adapts" in ctx.toast.detail()
    assert ctx.hotkeys.backend.press("Ctrl+Alt+Shift+4")
    assert ctx.toast.title() == "Turbo"


def test_toast_can_be_turned_off(ctx: Any) -> None:
    appmod.start_services(ctx)
    ctx.settings.update(toast_enabled=False)
    ctx.hotkeys.backend.press("Ctrl+Alt+Shift+1")
    assert ctx.engine.effective_key == "arctic"
    assert not ctx.toast.isVisible()


def test_restore_command_removes_the_plan(ctx: Any) -> None:
    backend = ctx.flags["power_backend"]
    original = backend.active
    appmod.start_services(ctx)
    ctx.engine.tick()
    guid = ctx.settings.get("plan_guid")
    appmod.handle_command(ctx, "restore")
    assert guid not in backend.schemes and backend.active == original


def test_prune_history(ctx: Any) -> None:
    from pc_cooler.core.analytics import MinuteRow

    now = int(ctx.clock.time())
    ctx.repo.add_minutes([MinuteRow(ts=now - 400 * 86400, local="2025-10-14T10:00", mode="glide", seconds=60),
                          MinuteRow(ts=now - 60, local="2026-11-18T09:59", mode="glide", seconds=60)])
    assert appmod.prune_history(ctx) == 1


def test_selftest_lists_every_module() -> None:
    from pc_cooler import selftest

    root = Path(appmod.__file__).resolve().parent
    found = set()
    for path in root.rglob("*.py"):
        rel = path.relative_to(root.parent).with_suffix("")
        parts = list(rel.parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        if parts[-1] == "__main__":
            continue
        found.add(".".join(parts))
    assert found - set(selftest.MODULES) == set()
    assert set(selftest.MODULES) - found == set()


def test_assets_exist() -> None:
    from pc_cooler import selftest

    for rel in selftest.ASSETS:
        assert paths.asset(rel).is_file(), rel


# ============================================================================ UI


def test_every_page_builds(window: Any, qapp: Any) -> None:
    for key in PAGE_KEYS:
        window.show_page(key)
        qapp.processEvents()
        assert window.current_page() == key
    window.resize(1000, 700)
    for key in PAGE_KEYS:
        window.show_page(key)
        qapp.processEvents()


def test_theme_switch_rebuilds_cleanly(window: Any, ctx: Any, qapp: Any) -> None:
    for theme in ("light", "dark"):
        ctx.settings.update(theme=theme)
        for key in PAGE_KEYS:
            window.show_page(key)
            qapp.processEvents()


def test_dashboard_reflects_the_engine(window: Any, ctx: Any, qapp: Any) -> None:
    page = window.page("dashboard")
    ctx.engine.set_mode("turbo", "app")
    for _ in range(3):
        ctx.engine.tick()
    page.refresh()
    ctx.engine.pause()
    page.refresh()
    ctx.engine.resume()
    page.refresh_today()


def test_mode_editor_creates_a_custom_mode(window: Any, ctx: Any, qapp: Any) -> None:
    from pc_cooler.ui.pages.mode_editor import ModeEditorSheet

    sheet = ModeEditorSheet(ctx, None)
    window.show_sheet(sheet)
    qapp.processEvents()
    assert sheet.name.text()  # new modes start with a suggested name
    sheet.name.set_text("  ")
    sheet.save()
    assert ctx.settings.get("custom_modes") == []
    sheet.name.set_text("Glide")  # clashes with a built-in name
    sheet.save()
    assert ctx.settings.get("custom_modes") == []
    sheet.name.set_text("Library")
    sheet.high.set_value(70)
    saved: list[str] = []
    sheet.saved.connect(saved.append)
    sheet.save()
    assert saved == ["custom-library"]
    (data,) = ctx.settings.get("custom_modes")
    assert data["name"] == "Library" and data["high"]["max_cpu"] == 70
    assert "custom-library" in ctx.settings.get("cycle")
    assert ctx.engine.mode("custom-library") is not None
    assert "custom-library" in [m.key for m in ctx.engine.modes()]


def test_custom_mode_edit_and_delete_with_undo(window: Any, ctx: Any, qapp: Any) -> None:
    from pc_cooler.core.modes import builtin
    from pc_cooler.ui.pages.mode_editor import delete_custom_mode, duplicate_of, save_custom_mode

    copy = duplicate_of(builtin("glide"), {m.key for m in ctx.engine.modes()})
    assert copy.key.startswith("custom-") and not copy.builtin
    save_custom_mode(ctx, copy, in_cycle=True)
    bindings = dict(ctx.settings.get("hotkeys"))
    bindings[f"mode:{copy.key}"] = "Ctrl+Alt+Shift+9"
    ctx.settings.update(hotkeys=bindings)
    ctx.engine.set_mode(copy.key)
    removed = delete_custom_mode(ctx, copy.key)
    assert removed is not None
    assert ctx.engine.user_mode == "glide"
    assert f"mode:{copy.key}" not in ctx.settings.get("hotkeys")
    assert copy.key not in ctx.settings.get("cycle")
    page = window.page("modes")
    window.show_page("modes")
    page.rebuild()
    page.select("turbo")
    assert page.selected() == "turbo"


def test_rules_page_adds_rules(window: Any, ctx: Any, qapp: Any) -> None:
    window.show_page("rules")
    page = window.page("rules")
    page.exe_field.set_text("")
    page.add_rule()
    assert page.exe_field.has_error()
    page.exe_field.set_text(r"C:\Games\Doom")
    page.add_rule()
    assert ctx.settings.get("rules")[0]["exe"] == "doom.exe"
    page.exe_field.set_text("doom.exe")
    page.add_rule()
    assert len(ctx.settings.get("rules")) == 1 and page.exe_field.has_error()
    qapp.processEvents()
    assert page.rule_count() == 1


def test_insights_ranges_and_exports(window: Any, ctx: Any, qapp: Any, opened: list[str]) -> None:
    from tools.seed_demo import seed_demo

    seed_demo(ctx.repo, ctx.clock.now(), days=8)
    window.show_page("insights")
    page = window.page("insights")
    for key in ("24h", "7d", "30d"):
        page.set_range(key)
        qapp.processEvents()
    written = [page.export(kind) for kind in ("minutes_csv", "switches_csv", "json")]
    assert all(written)
    for path in written:
        assert Path(path).parent == paths.exports_dir() and Path(path).stat().st_size > 100
    doc = json.loads(Path(written[2]).read_text(encoding="utf-8"))
    assert doc["range"] == "30d" and doc["minutes"]
    assert opened == []  # nothing opened unless the user clicks "Show"


def test_settings_page_hotkeys(window: Any, ctx: Any, qapp: Any) -> None:
    window.show_page("settings")
    page = window.page("settings")
    assert "cycle" in page.hotkey_actions() and "mode:glide" in page.hotkey_actions()
    page.set_hotkey("mode:turbo", "ctrl+alt+t")
    assert ctx.settings.get("hotkeys")["mode:turbo"] == "Ctrl+Alt+T"
    assert ctx.hotkeys.backend.press("Ctrl+Alt+T")
    assert ctx.engine.effective_key == "turbo"
    page.set_hotkey("mode:turbo", "T")  # invalid: rejected, old binding kept
    assert ctx.settings.get("hotkeys")["mode:turbo"] == "Ctrl+Alt+T"
    page.set_hotkey("mode:turbo", "")
    assert ctx.settings.get("hotkeys")["mode:turbo"] == ""
    page.preview_toast()
    assert ctx.toast.title()


def test_settings_page_plan_and_history(window: Any, ctx: Any, qapp: Any, opened: list[str]) -> None:
    window.show_page("settings")
    page = window.page("settings")
    assert "PC Cooler" in page.plan_text()
    page.clear_history()
    assert ctx.repo.counts() == (0, 0)
    backend = ctx.flags["power_backend"]
    page.remove_plan()
    assert ctx.engine.paused and not ctx.settings.get("plan_guid")
    assert all(name != "PC Cooler" for name in backend.schemes.values())
    for key in ("control", "hotkeys", "data", "about"):
        page.scroll_to(key)


def test_tray_menu(window: Any, ctx: Any, qapp: Any) -> None:
    from pc_cooler.ui.tray import Tray

    tray = Tray(ctx)
    ctx.tray = tray
    tray.refresh()
    assert "Glide" in tray.action("status").text()
    ctx.engine.pause()
    tray.refresh()
    assert "Paused" in tray.action("status").text()
    tray.hide()


@pytest.mark.parametrize("reason", ["hotkey", "rule", "cli"])
def test_announce(ctx: Any, reason: str) -> None:
    from pc_cooler.core.rules import RuleMatch

    appmod.start_services(ctx)
    if reason == "rule":
        ctx.engine.set_override(RuleMatch("turbo", "game.exe", "running"))
        assert ctx.toast.title() == "Turbo · game.exe"
        assert ctx.toast.detail().startswith("App rule")
    else:
        appmod.announce(ctx, "arctic", reason)
        assert ctx.toast.title() == "Arctic"
    appmod.announce(ctx, None, reason)
    assert ctx.toast.title() == "Paused"


def test_settings_page_lists_unsupported_settings(ctx: Any, qapp: Any) -> None:
    ctx.flags["power_backend"].unsupported = {"cooling", "epp"}
    win = appmod.create_main_window(ctx)
    appmod.start_services(ctx)
    ctx.engine._timer.stop()  # noqa: SLF001
    page = win.page("settings")
    assert page.unsupported_settings() == ["cooling policy", "energy preference"]
    assert "doesn't expose: cooling policy, energy preference" in page.plan_text()
    assert not any("SYSCOOLPOL" in c for c in ctx.flags["power_backend"].commands)
    win.hide()
