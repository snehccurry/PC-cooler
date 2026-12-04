"""Modes: every mode as a card, the selected mode explained, and custom modes (new/edit/delete)."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from PySide6.QtCore import QRectF, QSize
from PySide6.QtGui import QPainter, QPaintEvent
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from pc_cooler.core.hotkeys import mode_action
from pc_cooler.core.modes import BOOST_LABELS, COOLING_LABELS, Mode, mode_from_dict
from pc_cooler.services.engine import EngineState
from pc_cooler.ui import theme
from pc_cooler.ui.mode_style import paint_mode_tile
from pc_cooler.ui.pages._kit import ModeCard
from pc_cooler.ui.pages.mode_editor import ModeEditorSheet, delete_custom_mode, duplicate_of, save_custom_mode
from pc_cooler.ui.pages.plan_sheets import ImportPlanSheet, SharePlanSheet
from pc_cooler.ui.pages.range_editor import CpuRangeEditor
from pc_cooler.ui.widgets import Button, Card, Kbd, Label, PageHeader, PageScroll
from pc_cooler.ui.widgets.glide_curve import GlideCurve

if TYPE_CHECKING:
    from pc_cooler.context import AppContext

__all__ = ["ModesPage", "ModeDetail", "ModeTile"]

log = logging.getLogger(__name__)

COLUMNS = 3


class ModeTile(QWidget):
    """Just the mode's coloured tile."""

    def __init__(self, size: int = 48, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._mode: Mode | None = None
        self.setFixedSize(size, size)
        theme.current().changed.connect(self.update)

    def set_mode(self, mode: Mode | None) -> None:
        """Show *mode* (None = paused/grey)."""
        self._mode = mode
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        paint_mode_tile(p, QRectF(self.rect()), self._mode, self.devicePixelRatioF(), strong=True,
                        radius=self.width() * 0.26)
        p.end()


class _Fact(QWidget):
    """"CPU limit" over "50–100%"."""

    def __init__(self, label: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.label = Label(label.upper(), "micro", tone="muted")
        self.value = Label("", "label")
        self.value.setWordWrap(True)
        lay.addWidget(self.label)
        lay.addWidget(self.value)

    def set(self, text: str) -> None:
        self.value.setText(text)


def _range(lo: object, hi: object, unit: str = "") -> str:
    return f"{lo}{unit}" if lo == hi else f"{lo}{unit} → {hi}{unit}"


class ModeDetail(Card):
    """The selected mode: what it does, its Windows settings, its hotkey and actions."""

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(padding=(24, 22, 24, 22), parent=parent)
        self.ctx = ctx
        self.mode: Mode | None = None
        head = QHBoxLayout()
        head.setSpacing(14)
        self.tile = ModeTile(52)
        head.addWidget(self.tile)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.name = Label("", "h2")
        self.tagline = Label("", "body", tone="muted")
        titles.addWidget(self.name)
        titles.addWidget(self.tagline)
        head.addLayout(titles, 1)
        self.use_button = Button("Use this mode", "primary", icon="check")
        self.use_button.clicked.connect(self._use)
        self.edit_button = Button("Edit", "secondary", icon="edit")
        self.edit_button.clicked.connect(self._edit)
        self.dup_button = Button("Duplicate", "secondary", icon="copy")
        self.dup_button.clicked.connect(self._duplicate)
        self.delete_button = Button("Delete", "ghost", icon="trash")
        self.delete_button.clicked.connect(self._delete)
        self.share_button = Button("Share", "ghost", icon="share")
        self.share_button.setToolTip("Share this mode as a code or a .pccplan file")
        self.share_button.clicked.connect(self._share)
        for b in (self.share_button, self.delete_button, self.dup_button, self.edit_button, self.use_button):
            head.addWidget(b)
        self.body.addLayout(head)
        self.body.addSpacing(6)

        self.description = Label("", "body")
        self.description.setWordWrap(True)
        self.body.addWidget(self.description)
        self.range_editor = CpuRangeEditor(ctx)
        self.body.addWidget(self.range_editor)
        self.body.addSpacing(4)

        cols = QHBoxLayout()
        cols.setSpacing(28)
        facts = QGridLayout()
        facts.setContentsMargins(0, 0, 0, 0)
        facts.setHorizontalSpacing(24)
        facts.setVerticalSpacing(14)
        self.f_limit = _Fact("CPU limit")
        self.f_min = _Fact("Minimum CPU state")
        self.f_boost = _Fact("Turbo boost")
        self.f_cooling = _Fact("Cooling policy")
        self.f_epp = _Fact("Energy preference (0–100)")
        self.f_battery = _Fact("On battery")
        self.f_for = _Fact("Best for")
        self.f_hotkey = _Fact("Hotkey")
        self.kbd = Kbd("")
        self.f_hotkey.layout().addWidget(self.kbd)
        for i, f in enumerate((self.f_limit, self.f_min, self.f_boost, self.f_cooling, self.f_epp, self.f_battery)):
            facts.addWidget(f, i // 2, i % 2)
        facts.addWidget(self.f_for, 3, 0, 1, 2)
        facts.addWidget(self.f_hotkey, 4, 0, 1, 2)
        left = QWidget()
        left.setLayout(facts)
        left.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        cols.addWidget(left, 5)

        right = QVBoxLayout()
        right.setSpacing(6)
        self.side_title = Label("", "label")
        right.addWidget(self.side_title)
        self.curve = GlideCurve(height=210)
        right.addWidget(self.curve)
        self.side_text = Label("", "caption", tone="muted")
        self.side_text.setWordWrap(True)
        right.addWidget(self.side_text)
        right.addStretch(1)
        cols.addLayout(right, 6)
        self.body.addLayout(cols)

    # ------------------------------------------------------------------ API
    def set_mode(self, mode: Mode) -> None:
        """Show *mode*."""
        self.mode = mode
        self.tile.set_mode(mode)
        self.name.setText(mode.name + ("" if mode.builtin else "  ·  custom"))
        self.tagline.setText(mode.tagline or mode.summary())
        self.description.setText(mode.description or self._generated_description(mode))
        self.description.setVisible(True)
        self.range_editor.set_mode(mode)
        lo, hi = mode.limit_range()
        self.f_limit.set(_range(lo, hi, "%"))
        self.f_min.set(f"{mode.high.min_cpu}%")
        self.f_boost.set(_range(BOOST_LABELS[mode.low.boost], BOOST_LABELS[mode.high.boost]))
        self.f_cooling.set(_range(COOLING_LABELS[mode.low.cooling].split(" (")[0], COOLING_LABELS[mode.high.cooling].split(" (")[0]))
        self.f_epp.set(_range(mode.low.epp, mode.high.epp))
        self.f_epp.setToolTip("Energy-performance preference: 0 favours speed, 100 favours efficiency.")
        self.f_battery.set("no extra cap" if mode.battery_max >= 100 else f"CPU limit at most {mode.battery_max}%")
        self.f_for.set(mode.use_for or "—")
        self.f_for.setVisible(bool(mode.use_for))
        settings = self.ctx.settings
        hotkey = settings.get("hotkeys").get(mode_action(mode.key), "") if settings.get("hotkeys_enabled") else ""
        self.kbd.set_keys(hotkey)
        self.kbd.setVisible(bool(hotkey))
        self.f_hotkey.value.setText("" if hotkey else "None. Set one in Settings → Hotkeys.")
        self.f_hotkey.value.setVisible(not hotkey)

        self.curve.setVisible(mode.behavior == "glide")
        if mode.behavior == "glide":
            self.curve.set_mode(mode)
            self.side_title.setText("How Glide sets the limit")
            a, b = mode.tune("low_load", 12.0), mode.tune("high_load", 65.0)
            self.side_text.setText(
                f"Below {a:.0f}% load the CPU stays at {lo}%; above {b:.0f}% it gets the full {hi}%. In between "
                "it slides along the line. Rises fast (≈1 s), eases down slowly (≈10 s), ignores small wobbles "
                "inside the band and never reverses direction within 6 s. Full-screen games keep it at least "
                f"{mode.tune('game_floor', 0.7) * 100:.0f}% of the way up."
            )
        elif mode.behavior == "auto":
            self.side_title.setText("How Auto decides")
            idle = mode.tune("active_window_s", 3.0)
            hold = mode.tune("hold_s", 6.0)
            busy = mode.tune("busy_load", 60.0)
            self.side_text.setText(
                f"Fast ({hi}%) while you've used the mouse or keyboard in the last {idle:.0f} s, a full-screen "
                f"app is in front, or the CPU is over {busy:.0f}% busy. Once none of that is true for {hold:.0f} s "
                f"it ramps down to {lo}% and turns boost {BOOST_LABELS[mode.low.boost].lower()}."
            )
        else:
            self.side_title.setText("What changes in Windows")
            self.side_text.setText(
                f"PC Cooler's own power plan gets a maximum processor state of {hi}%, turbo boost "
                f"{BOOST_LABELS[mode.high.boost].lower()}, the {COOLING_LABELS[mode.high.cooling].lower()} cooling "
                f"policy and an energy preference of {mode.high.epp}. Switching to it from another mode ramps "
                "the limit gradually."
            )
        self.side_text.setVisible(True)
        self.edit_button.setVisible(not mode.builtin)
        self.delete_button.setVisible(not mode.builtin)
        self.refresh_state()

    @staticmethod
    def _generated_description(mode: Mode) -> str:
        return f"A custom mode. {mode.summary()}."

    def refresh_state(self, state: EngineState | None = None) -> None:
        """Use button state and the live dot on the Glide curve."""
        mode = self.mode
        if mode is None:
            return
        engine = self.ctx.engine
        state = state or engine.state()
        in_use = not state.paused and state.mode.key == mode.key
        self.use_button.setEnabled(not in_use)
        self.use_button.setText("In use" if in_use else "Use this mode")
        if mode.behavior == "glide" and in_use and state.applied is not None:
            smoothed = getattr(engine.governor.controller, "smoothed", None)
            load = smoothed if smoothed is not None else (state.sample.load if state.sample else None)
            self.curve.set_marker(load, state.applied.max_cpu)
        else:
            self.curve.set_marker(None, None)

    # ------------------------------------------------------------------ actions
    def _use(self) -> None:
        if self.mode is not None:
            self.ctx.engine.set_mode(self.mode.key, "app")

    def _window(self) -> object:
        return self.ctx.window

    def _edit(self) -> None:
        if self.mode is None or self.mode.builtin or self.ctx.window is None:
            return
        self.ctx.window.show_sheet(ModeEditorSheet(self.ctx, self.mode, is_new=False))

    def _duplicate(self) -> None:
        if self.mode is None or self.ctx.window is None:
            return
        copy = duplicate_of(self.mode, {m.key for m in self.ctx.engine.modes()})
        self.ctx.window.show_sheet(ModeEditorSheet(self.ctx, copy, is_new=True))

    def _share(self) -> None:
        if self.mode is None or self.ctx.window is None:
            return
        self.ctx.window.show_sheet(SharePlanSheet(self.ctx, self.mode))

    def _delete(self) -> None:
        mode = self.mode
        if mode is None or mode.builtin:
            return
        was_in_cycle = mode.key in self.ctx.settings.get("cycle")
        hotkey = self.ctx.settings.get("hotkeys").get(mode_action(mode.key), "")
        data = delete_custom_mode(self.ctx, mode.key)
        if data is None or self.ctx.window is None:
            return

        def undo() -> None:
            restored = mode_from_dict(data)
            save_custom_mode(self.ctx, restored, in_cycle=was_in_cycle)
            if hotkey:
                hk = dict(self.ctx.settings.get("hotkeys"))
                hk[mode_action(restored.key)] = hotkey
                self.ctx.settings.update(hotkeys=hk)

        self.ctx.window.show_toast(f"Deleted {mode.name}", "info", "Undo", undo, 6000)


class ModesPage(QWidget):
    """See module docstring."""

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = PageScroll(1120)
        outer.addWidget(self.scroll)
        self.new_button = Button("New mode", "primary", icon="plus")
        self.new_button.clicked.connect(self.new_mode)
        self.import_button = Button("Import", "secondary", icon="download")
        self.import_button.setToolTip("Import a plan someone shared: a share code or a .pccplan file")
        self.import_button.clicked.connect(lambda: self.import_plan())
        self.share_all_button = Button("Share", "secondary", icon="share")
        self.share_all_button.setToolTip("Share all your modes and automatic settings")
        self.share_all_button.clicked.connect(lambda: self.share_plan(None))
        self.header = PageHeader(
            "Modes", [self.import_button, self.share_all_button, self.new_button],
            subtitle="Pick how PC Cooler trades speed for heat. Switching between modes is always gradual.",
        )
        self.scroll.add(self.header)
        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(14)
        self.grid.setVerticalSpacing(14)
        self.scroll.add(self.grid_host)
        self.detail = ModeDetail(ctx)
        self.scroll.add(self.detail)
        self.cards: dict[str, ModeCard] = {}
        self._selected: str | None = None

        engine = ctx.engine
        engine.modes_changed.connect(self.rebuild)
        engine.mode_changed.connect(lambda *_a: self._refresh_active())
        engine.paused_changed.connect(lambda *_a: self._refresh_active())
        engine.ticked.connect(self._on_tick)
        ctx.settings.changed.connect(self._on_setting)
        self.rebuild()

    # ------------------------------------------------------------------ API
    def on_shown(self) -> None:
        """Window callback."""
        self._refresh_active()

    def select(self, key: str) -> None:
        """Show mode *key* in the detail panel."""
        mode = self.ctx.engine.mode(key)
        if mode is None:
            return
        self._selected = key
        for k, card in self.cards.items():
            card.setChecked(k == key)
            card.update()
        self.detail.set_mode(mode)

    def selected(self) -> str | None:
        """Key of the selected mode."""
        return self._selected

    def new_mode(self) -> None:
        """Open the editor for a new mode."""
        if self.ctx.window is not None:
            sheet = ModeEditorSheet(self.ctx, None, is_new=True)
            sheet.saved.connect(self._after_save)
            self.ctx.window.show_sheet(sheet)

    def share_plan(self, key: str | None) -> SharePlanSheet | None:
        """Open the share sheet for mode *key* (or everything)."""
        if self.ctx.window is None:
            return None
        mode = self.ctx.engine.mode(key) if key else None
        sheet = SharePlanSheet(self.ctx, mode)
        self.ctx.window.show_sheet(sheet)
        return sheet

    def import_plan(self, text: str = "") -> ImportPlanSheet | None:
        """Open the import sheet (optionally pre-filled with *text*)."""
        if self.ctx.window is None:
            return None
        sheet = ImportPlanSheet(self.ctx, text)
        sheet.imported.connect(self._after_import)
        self.ctx.window.show_sheet(sheet)
        return sheet

    def _after_import(self, added: list) -> None:
        self.rebuild()
        if added:
            self.select(added[0])

    def _after_save(self, key: str) -> None:
        self.rebuild()
        self.select(key)

    # ------------------------------------------------------------------ internals
    def rebuild(self) -> None:
        """Recreate the cards (modes added, edited or removed)."""
        for card in self.cards.values():
            card.setParent(None)  # type: ignore[call-overload]
            card.deleteLater()
        self.cards = {}
        modes = self.ctx.engine.modes()
        for i, mode in enumerate(modes):
            card = ModeCard(mode, self.grid_host)
            card.clicked.connect(lambda _c=False, k=mode.key: self.select(k))
            self.grid.addWidget(card, i // COLUMNS, i % COLUMNS)
            self.cards[mode.key] = card
        for c in range(COLUMNS):
            self.grid.setColumnStretch(c, 1)
        self._sync_hotkeys()
        self._refresh_active()
        key = self._selected if self._selected in self.cards else self.ctx.engine.current.key
        self.select(key)

    def _sync_hotkeys(self) -> None:
        s = self.ctx.settings
        hotkeys = s.get("hotkeys") if s.get("hotkeys_enabled") else {}
        for k, card in self.cards.items():
            card.hotkey = hotkeys.get(mode_action(k), "")
            card.update()

    def _on_setting(self, key: str) -> None:
        if key in ("hotkeys", "hotkeys_enabled"):
            self._sync_hotkeys()
            if self._selected:
                self.select(self._selected)

    def _refresh_active(self) -> None:
        state = self.ctx.engine.state()
        for k, card in self.cards.items():
            card.active = not state.paused and k == state.mode.key
            card.update()
        self.detail.refresh_state(state)

    def _on_tick(self, state: EngineState) -> None:
        if self.isVisible():
            self.detail.refresh_state(state)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(1000, 800)
