"""Per-mode CPU range: core rules, settings, engine wiring and the two-handle slider."""

from __future__ import annotations

from typing import Any

import pytest

from pc_cooler.core.modes import (
    RANGE_FLOOR,
    ModeError,
    all_modes,
    apply_ranges,
    builtin,
    clamp_range,
    mode_range,
    range_bounds,
    ranges_from_settings,
    with_range,
)
from pc_cooler.data.settings import validate

# ============================================================================ core


def test_range_meaning_per_behavior() -> None:
    arctic, glide = builtin("arctic"), builtin("glide")
    assert mode_range(arctic) == (arctic.high.min_cpu, arctic.high.max_cpu) == (5, 55)
    assert mode_range(glide) == (glide.low.max_cpu, glide.high.max_cpu) == (50, 100)
    assert range_bounds("fixed") == (0, RANGE_FLOOR, 100)
    assert range_bounds("glide") == (RANGE_FLOOR, RANGE_FLOOR, 100)


def test_clamp_range_keeps_min_below_max_and_inside_bounds() -> None:
    assert clamp_range("fixed", 30, 80) == (30, 80)
    assert clamp_range("fixed", 90, 40) == (40, 40)  # min never exceeds max
    assert clamp_range("fixed", -5, 300) == (0, 100)
    assert clamp_range("fixed", 0, 3) == (0, RANGE_FLOOR)  # max can't go below the floor
    assert clamp_range("glide", 5, 60) == (RANGE_FLOOR, 60)  # adaptive minimum is a limit too
    assert clamp_range("auto", 70.4, 99.6) == (70, 100)
    with pytest.raises(ModeError):
        clamp_range("fixed", "a", 3)


def test_with_range_on_a_fixed_mode_sets_min_and_max_state() -> None:
    m = with_range(builtin("focus"), 30, 70)
    assert (m.high.min_cpu, m.high.max_cpu) == (30, 70)
    assert m.low == m.high
    assert m.high.boost == builtin("focus").high.boost  # nothing else changes
    assert m.builtin and m.key == "focus"


def test_with_range_on_an_adaptive_mode_moves_both_limits() -> None:
    m = with_range(builtin("glide"), 35, 85)
    assert (m.low.max_cpu, m.high.max_cpu) == (35, 85)
    assert m.low.min_cpu <= 35 and m.high.min_cpu <= 35
    assert m.profile_at(0.0).max_cpu == 35 and m.profile_at(1.0).max_cpu == 85
    assert m.low.boost == "off" and m.high.boost == "on"


def test_ranges_from_settings_skips_garbage() -> None:
    raw = {"glide": [40, 90], "focus": [10, 60.4], "bad": [1], "worse": "x", "bool": [True, 50], 3: [1, 2]}
    assert ranges_from_settings(raw) == {"glide": (40, 90), "focus": (10, 60)}
    assert ranges_from_settings(None) == {}


def test_apply_ranges_and_all_modes() -> None:
    modes = apply_ranges(all_modes(), {"turbo": [10, 80], "nope": [1, 50]})
    turbo = next(m for m in modes if m.key == "turbo")
    assert mode_range(turbo) == (10, 80)
    assert mode_range(next(m for m in all_modes(None, {"arctic": [0, 40]}) if m.key == "arctic")) == (0, 40)


def test_settings_validator() -> None:
    assert validate("mode_ranges", {"glide": [40, 90]})
    assert validate("mode_ranges", {})
    assert not validate("mode_ranges", {"glide": [90, 40]})
    assert not validate("mode_ranges", {"glide": [40, 101]})
    assert not validate("mode_ranges", {"glide": [40.0, 90]})
    assert not validate("mode_ranges", [["glide", 40, 90]])


# ============================================================================ engine


def test_engine_applies_saves_and_resets_a_range(ctx: Any) -> None:
    engine = ctx.engine
    engine.set_mode("focus", "app")
    for _ in range(3):
        engine.tick()
    assert engine.set_range("focus", 25, 60)
    assert ctx.settings.get("mode_ranges") == {"focus": [25, 60]}
    assert mode_range(engine.mode("focus")) == (25, 60)
    assert mode_range(engine.base_mode("focus")) == (5, 85)
    assert engine.has_custom_range("focus")
    for _ in range(30):
        ctx.clock.advance(1.0)
        engine.tick()
    assert engine.last_decision.current.max_cpu == 60  # the governor ramped to the new maximum
    assert engine.last_decision.current.min_cpu == 25
    engine.reset_range("focus")
    assert ctx.settings.get("mode_ranges") == {}
    assert not engine.has_custom_range("focus")
    assert not engine.set_range("warp", 1, 2)


def test_setting_the_default_range_removes_the_override(ctx: Any) -> None:
    ctx.engine.set_range("glide", 40, 90)
    ctx.engine.set_range("glide", 50, 100)
    assert ctx.settings.get("mode_ranges") == {}


def test_editing_a_custom_mode_absorbs_its_range(ctx: Any) -> None:
    from pc_cooler.ui.pages.mode_editor import duplicate_of, save_custom_mode

    copy = duplicate_of(builtin("glide"), set())
    save_custom_mode(ctx, copy, in_cycle=False)
    ctx.engine.set_range(copy.key, 30, 70)
    edited = ctx.engine.mode(copy.key)
    assert mode_range(edited) == (30, 70)
    save_custom_mode(ctx, edited, in_cycle=False, replace_key=copy.key)
    assert copy.key not in ctx.settings.get("mode_ranges")
    assert mode_range(ctx.engine.mode(copy.key)) == (30, 70)


# ============================================================================ widget


def test_range_slider_clamps_and_signals(qtbot: Any) -> None:
    from PySide6.QtCore import QPoint, Qt

    from pc_cooler.ui.widgets import RangeSlider

    s = RangeSlider(0, 100, 10, 80)
    qtbot.addWidget(s)
    s.resize(420, s.height())
    s.show()
    qtbot.waitExposed(s)
    s.set_limits(0, 20)
    changed: list[tuple[int, int]] = []
    committed: list[tuple[int, int]] = []
    s.valuesChanged.connect(lambda a, b: changed.append((a, b)))
    s.valuesCommitted.connect(lambda a, b: committed.append((a, b)))
    s.set_values(90, 40)
    assert s.values() == (40, 40) and not changed  # programmatic: clamped, silent
    s.set_values(10, 80)
    # drag the maximum handle to the far left: it stops at the floor and carries the minimum along
    hi = s.handle_center("hi").toPoint()
    qtbot.mousePress(s, Qt.MouseButton.LeftButton, pos=hi)
    qtbot.mouseMove(s, QPoint(2, hi.y()))
    qtbot.mouseRelease(s, Qt.MouseButton.LeftButton, pos=QPoint(2, hi.y()))
    assert s.values() == (10, 20)
    assert committed == [(10, 20)]
    # keyboard: focus starts on the minimum handle, Tab moves to the maximum
    s.activateWindow()
    s.setFocus(Qt.FocusReason.TabFocusReason)
    qtbot.waitUntil(s.hasFocus, timeout=2000)
    s.set_active_handle("lo")
    qtbot.keyClick(s, Qt.Key.Key_Right)
    assert s.values() == (11, 20)
    assert s.focusNextPrevChild(True)
    assert s.active_handle() == "hi"
    qtbot.keyClick(s, Qt.Key.Key_PageUp)
    assert s.values() == (11, 30)
    qtbot.keyClick(s, Qt.Key.Key_End)
    assert s.values() == (11, 100)
    qtbot.waitUntil(lambda: committed[-1] == (11, 100), timeout=2000)
    assert "Minimum 11%" in s.accessibleDescription()


def test_range_slider_drag_both_keeps_the_width(qtbot: Any) -> None:
    from PySide6.QtCore import QPoint, QPointF, Qt

    from pc_cooler.ui.widgets import RangeSlider

    s = RangeSlider(0, 100, 30, 60)
    qtbot.addWidget(s)
    s.resize(420, s.height())
    mid = ((s.handle_center("lo") + s.handle_center("hi")) / 2).toPoint()
    qtbot.mousePress(s, Qt.MouseButton.LeftButton, pos=mid)
    target = QPointF(s.x_for(90), mid.y()).toPoint()
    qtbot.mouseMove(s, target)
    qtbot.mouseRelease(s, Qt.MouseButton.LeftButton, pos=target)
    lo, hi = s.values()
    assert hi - lo == 30 and hi == 100
    # click on the track left of both handles moves the minimum there
    qtbot.mouseClick(s, Qt.MouseButton.LeftButton, pos=QPoint(int(s.x_for(10)), mid.y()))
    assert s.values()[0] == 10


def test_modes_page_range_editor_saves_and_resets(window: Any, qtbot: Any) -> None:
    ctx = window.ctx
    page = window.page("modes")
    window.show_page("modes")
    page.select("turbo")
    editor = page.detail.range_editor
    assert editor.values() == (10, 100)
    assert not editor.reset.isVisible()
    editor.slider.set_values(10, 75, emit=True)
    editor.slider.valuesCommitted.emit(10, 75)
    assert ctx.settings.get("mode_ranges") == {"turbo": [10, 75]}
    assert page.detail.f_limit.value.text() == "75%"
    assert editor.reset.isVisibleTo(editor)
    assert editor.default_note.text() == "Default 10–100%"
    editor.reset_range()
    assert ctx.settings.get("mode_ranges") == {}
    assert editor.values() == (10, 100)
    page.select("glide")
    assert editor.slider._labels == ("Coolest", "Fastest")  # noqa: SLF001
    assert editor.slider.limits() == (RANGE_FLOOR, RANGE_FLOOR)
