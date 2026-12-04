"""The per-mode "CPU range" block on the Modes page: a two-handle slider with live values and a
reset link. Saving goes through :meth:`ModeEngine.set_range`, so the governor ramps to the new
range softly when the mode is in use."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from pc_cooler.core.modes import Mode, mode_range, range_bounds
from pc_cooler.ui import theme
from pc_cooler.ui.mode_style import mode_color
from pc_cooler.ui.widgets import Card, Label, LinkButton, RangeSlider

if TYPE_CHECKING:
    from pc_cooler.context import AppContext

__all__ = ["CpuRangeEditor", "RANGE_HELP"]

RANGE_HELP = {
    "fixed": "Windows keeps the processor between this minimum and maximum state. A lower maximum runs "
             "cooler and quieter; a higher minimum keeps the CPU from slowing down.",
    "glide": "Glide moves the CPU limit between the minimum (light load) and the maximum (heavy load).",
    "auto": "Auto uses the maximum while you're using the PC and eases down to the minimum a few seconds "
            "after you stop.",
}


class CpuRangeEditor(Card):
    """Minimum/maximum CPU for one mode (see module docstring)."""

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(padding=(18, 14, 18, 14), parent=parent, background="surface_alt", radius=10)
        self.ctx = ctx
        self.mode: Mode | None = None
        self.body.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(8)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.heading = Label("CPU range", "label")
        self.help = Label("", "caption", tone="muted")
        self.help.setWordWrap(True)
        titles.addWidget(self.heading)
        titles.addWidget(self.help)
        head.addLayout(titles, 1)
        self.default_note = Label("", "caption", tone="muted")
        self.reset = LinkButton("Reset to default", tone="accent", icon="undo")
        self.reset.clicked.connect(self.reset_range)
        head.addWidget(self.default_note)
        head.addWidget(self.reset)
        self.body.addLayout(head)

        self.slider = RangeSlider(0, 100, 5, 100, step=1, page_step=10)
        self.slider.setAccessibleName("CPU range")
        self.slider.valuesChanged.connect(self._show_values)
        self.slider.valuesCommitted.connect(self._commit)
        self.body.addWidget(self.slider)
        theme.current().changed.connect(self._restyle)

    # ------------------------------------------------------------------ API
    def set_mode(self, mode: Mode) -> None:
        """Show *mode*'s range (no signals)."""
        self.mode = mode
        lo_min, hi_min, _top = range_bounds(mode.behavior)
        self.slider.set_limits(lo_min, hi_min)
        lo, hi = mode_range(mode)
        self.slider.set_values(lo, hi)
        self.help.setText(RANGE_HELP.get(mode.behavior, RANGE_HELP["fixed"]))
        fixed = mode.behavior == "fixed"
        self.slider.set_labels(*(("Min", "Max") if fixed else ("Coolest", "Fastest")))
        self.slider.setAccessibleName(f"CPU range for {mode.name}")
        self._restyle()

    def values(self) -> tuple[int, int]:
        """The slider's ``(minimum, maximum)``."""
        return self.slider.values()

    def reset_range(self) -> None:
        """Back to the mode's own range."""
        if self.mode is None:
            return
        self.ctx.engine.reset_range(self.mode.key)
        base = self.ctx.engine.base_mode(self.mode.key)
        if base is not None:
            self.set_mode(self.ctx.engine.mode(self.mode.key) or base)

    # ------------------------------------------------------------------ internals
    def _restyle(self) -> None:
        if self.mode is None:
            return
        color = mode_color(self.mode, theme.palette())
        self.slider.set_color(color)
        self._show_values(*self.slider.values())

    def _show_values(self, lo: int, hi: int) -> None:
        if self.mode is None:
            return
        base = self.ctx.engine.base_mode(self.mode.key)
        default = mode_range(base) if base is not None else (lo, hi)
        changed = (lo, hi) != default
        self.reset.setVisible(changed)
        self.default_note.setVisible(changed)
        self.default_note.setText(f"Default {default[0]}–{default[1]}%")

    def _commit(self, lo: int, hi: int) -> None:
        if self.mode is None:
            return
        self.ctx.engine.set_range(self.mode.key, lo, hi)
