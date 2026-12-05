"""Automatic game detection: classifier, titles, debounce and the rules-service wiring."""

from __future__ import annotations

from typing import Any

import pytest

from pc_cooler.core.games import GameConfig, GameDetector, Window, classify, clean_exe_list, game_title

STEAM = r"C:\Program Files (x86)\Steam\steamapps\common\ELDEN RING\Game\eldenring.exe"


@pytest.mark.parametrize(
    ("window", "is_game", "reason"),
    [
        (Window("eldenring.exe", STEAM), True, "known game"),
        (Window("hades2.exe", r"D:\SteamLibrary\steamapps\common\Hades II\Hades2.exe"), True, "Steam library"),
        (Window("Game.exe", r"C:\Program Files\Epic Games\Hogwarts\Game.exe"), True, "Epic Games library"),
        (Window("witness.exe", r"C:\GOG Games\The Witness\witness.exe"), True, "GOG library"),
        (Window("Forza.exe", r"C:\XboxGames\Forza Horizon 5\Content\Forza.exe"), True, "Xbox library"),
        (Window("valorant-win64-shipping.exe", r"C:\Riot Games\VALORANT\live\x.exe"), True, "known game"),
        (Window("ac.exe", r"C:\Program Files\EA Games\Apex\ac.exe"), True, "EA library"),
        (Window("game.exe", r"C:\Program Files\WindowsApps\Pkg_1.0\game.exe", fullscreen=True), True,
         "Microsoft Store app, full screen"),
        (Window("calc.exe", r"C:\Program Files\WindowsApps\Calc\calc.exe"), False, "not a game"),
        (Window("indie.exe", r"D:\Games\indie.exe", fullscreen=True, exclusive=True), True, "exclusive full-screen"),
        (Window("indie.exe", r"D:\Games\indie.exe", fullscreen=True), True, "full-screen app"),
        (Window("indie.exe", r"D:\Games\indie.exe"), False, "not a game"),
        (Window("chrome.exe", r"C:\Chrome\chrome.exe", fullscreen=True), False, "not a game"),
        (Window("vlc.exe", None, fullscreen=True, exclusive=True), False, "not a game"),
        (Window("steam.exe", r"C:\Program Files (x86)\Steam\steam.exe", fullscreen=True), False, "not a game"),
        (Window("UnityCrashHandler64.exe", r"D:\SteamLibrary\steamapps\common\X\UnityCrashHandler64.exe"), False,
         "game helper program"),
        (Window("Launcher.exe", r"C:\Program Files\Epic Games\X\Launcher.exe"), False, "game helper program"),
        (Window(None), False, "no window"),
    ],
)
def test_classify(window: Window, is_game: bool, reason: str) -> None:
    verdict = classify(window)
    assert (verdict.is_game, verdict.reason) == (is_game, reason)


def test_user_lists_win() -> None:
    cfg = GameConfig.from_lists(["Emulator", "Dolphin.exe"], ["eldenring.exe"], fullscreen_games=False)
    assert classify(Window("emulator.exe", r"C:\Tools\emulator.exe"), cfg).reason == "on your games list"
    assert classify(Window("dolphin.exe"), cfg).is_game
    assert classify(Window("eldenring.exe", STEAM), cfg).reason == "on your exclude list"
    assert not classify(Window("indie.exe", fullscreen=True), cfg).is_game  # full-screen heuristic off
    assert classify(Window("indie.exe", fullscreen=True, exclusive=True), cfg).is_game


def test_clean_list_and_titles() -> None:
    assert clean_exe_list(["Game", " game.exe ", "", r"C:\x\Other.EXE"]) == ["game.exe", "other.exe"]
    assert game_title("eldenring.exe", STEAM) == "ELDEN RING"
    assert game_title("Forza.exe", r"C:\XboxGames\Forza Horizon 5\Content\Forza.exe") == "Forza Horizon 5"
    assert game_title("indie.exe", r"D:\Games\indie.exe") == "indie"


def test_detector_debounces_and_holds_while_the_game_runs() -> None:
    d = GameDetector(confirm_s=2.0, release_s=6.0)
    game = Window("eldenring.exe", STEAM, fullscreen=True, pid=42)
    browser = Window("chrome.exe")
    running = {"eldenring.exe"}

    def alive(m: Any) -> bool:
        return m.exe in running

    def step(t: float, w: Window) -> Any:
        return d.update(t, w, classify(w), alive)

    assert step(0, game) is None  # first sighting: wait
    match = step(3, game)
    assert match is not None and match.title == "ELDEN RING" and match.pid == 42
    assert step(6, browser) is match  # alt-tab: the game still runs
    running.clear()
    assert step(9, browser) is match  # gone, but only for 0 s
    assert step(12, browser) is match
    assert step(15, browser) is None  # gone for 6 s: back to your mode


def test_detector_ignores_a_one_check_blip_and_switches_games() -> None:
    d = GameDetector()
    fs = Window("indie.exe", fullscreen=True)
    assert d.update(0, fs, classify(fs)) is None
    desk = Window("explorer.exe")
    assert d.update(3, desk, classify(desk)) is None  # never confirmed
    assert d.update(6, fs, classify(fs)) is None
    assert d.update(9, fs, classify(fs)) is not None
    other = Window("eldenring.exe", STEAM)
    d.update(12, other, classify(other))
    assert d.update(15, other, classify(other)).exe == "eldenring.exe"  # type: ignore[union-attr]
    d.reset()
    assert d.active is None


def test_rules_service_switches_to_the_game_mode_and_back(ctx: Any) -> None:
    from pc_cooler import app as appmod

    appmod.start_services(ctx)
    ctx.engine._timer.stop()  # noqa: SLF001
    ctx.rules.stop()
    probe = ctx.probe
    ctx.settings.update(auto_game=True, game_mode="turbo", active_mode="focus")
    ctx.engine.set_mode("focus", "app")

    def at(seconds: float, fg: str | None, path: str | None = None, fullscreen: bool = False) -> Any:
        probe.foreground, probe.foreground_path, probe.fullscreen = fg, path, fullscreen
        probe.processes = {fg} if fg else set()
        ctx.clock.advance(seconds)
        ctx.engine.tick()
        return ctx.rules.check()

    assert at(1, "eldenring.exe", STEAM, True) is None
    match = at(3, "eldenring.exe", STEAM, True)
    assert match is not None and match.trigger == "game" and match.mode == "turbo"
    assert ctx.engine.effective_key == "turbo"
    assert ctx.rules.game is not None and ctx.rules.game.title == "ELDEN RING"
    assert "ELDEN RING is running" in match.reason
    # an app rule beats the detected game
    ctx.settings.update(rules=[{"exe": "eldenring.exe", "mode": "glide", "trigger": "running", "enabled": True}])
    assert ctx.rules.check().mode == "glide"  # type: ignore[union-attr]
    ctx.settings.update(rules=[])
    for _ in range(4):
        at(3, "explorer.exe")
    assert ctx.rules.game is None
    assert ctx.engine.effective_key == "focus"
    ctx.settings.update(auto_game=False)
    assert ctx.rules.check() is None


def test_rules_page_automatic_section(window: Any, qtbot: Any) -> None:
    ctx = window.ctx
    page = window.page("rules")
    window.show_page("rules")
    page.auto_toggle.click()
    assert ctx.settings.get("auto_game")
    page.games_field.set_text("Dolphin")
    page.add_exe("game_list", page.games_field)
    assert ctx.settings.get("game_list") == ["dolphin.exe"]
    assert page.games_list.items() == ["dolphin.exe"]
    page.excl_field.set_text("dolphin.exe")
    page.add_exe("game_excludes", page.excl_field)
    assert ctx.settings.get("game_excludes") == ["dolphin.exe"]
    assert ctx.settings.get("game_list") == []  # moved, not in both lists
    page.excl_list.pill("dolphin.exe").click()  # type: ignore[union-attr]
    assert ctx.settings.get("game_excludes") == []
    page.excl_field.set_text("bad/name?")
    page.add_exe("game_excludes", page.excl_field)
    assert ctx.settings.get("game_excludes") == []
    # the program in front can be added with one click
    ctx.probe.foreground = "emu.exe"
    ctx.clock.advance(1)
    ctx.engine.tick()
    ctx.rules.check()
    page._update_now()  # noqa: SLF001
    assert "emu.exe" in page.now_label.text()
    assert page.add_front_game.isVisibleTo(page)
    page.add_front_game.click()
    assert ctx.settings.get("game_list") == ["emu.exe"]


def test_dashboard_and_tray_show_automatic_mode(window: Any) -> None:
    ctx = window.ctx
    dash = window.page("dashboard")
    window.show_page("dashboard")
    dash.refresh()
    assert "Off" in dash.auto_text.text()
    dash.auto_toggle.click()
    assert ctx.settings.get("auto_game")
    assert "games switch to Turbo" in dash.auto_text.text()
    from pc_cooler.ui.tray import Tray

    tray = Tray(ctx)
    assert tray.action("auto_game").isChecked()
    tray.action("auto_game").trigger()
    assert not ctx.settings.get("auto_game")
    tray.menu.deleteLater()
