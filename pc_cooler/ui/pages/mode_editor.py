"""The mode editor sheet: create a custom mode or edit one.

Built-in modes are never edited in place; *Duplicate* opens this sheet on a copy. Saving writes the
mode into ``settings.custom_modes`` (and its membership of the hotkey cycle into
``settings.cycle``); the engine picks the change up immediately, so editing the mode that is
running re-targets the governor, which ramps to the new limits softly.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent, QMouseEvent, QPainter, QPaintEvent
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from pc_cooler.core.modes import (
    BOOST_LABELS,
    BOOST_LEVELS,
    COOLING_LABELS,
    COOLING_POLICIES,
    MODE_COLORS,
    MODE_ICONS,
    CpuProfile,
    Mode,
    ModeError,
    mode_from_dict,
    new_custom_key,
)
from pc_cooler.ui import fonts, icons, theme
from pc_cooler.ui.mode_style import adapt_color
from pc_cooler.ui.widgets import Button, Label, SegmentedControl, Select, SheetContent, Slider, TextField, Toggle
from pc_cooler.ui.widgets._common import KeyboardFocusMixin, fill_rounded
from pc_cooler.ui.widgets.glide_curve import GlideCurve

if TYPE_CHECKING:
    from pc_cooler.context import AppContext

__all__ = ["ModeEditorSheet", "SwatchPicker", "save_custom_mode", "delete_custom_mode", "duplicate_of"]

log = logging.getLogger(__name__)

BEHAVIOR_OPTIONS = [("fixed", "Fixed"), ("glide", "Glide"), ("auto", "Auto")]
BEHAVIOR_HELP = {
    "fixed": "Always the same limit and boost.",
    "glide": "Moves between the coolest and fastest limit as the CPU load changes, in small soft steps.",
    "auto": "Fastest while you're using the PC (or a full-screen app runs), coolest a few seconds after you stop.",
}


# =========================================================================== persistence helpers


def save_custom_mode(ctx: AppContext, mode: Mode, *, in_cycle: bool, replace_key: str | None = None) -> None:
    """Insert or replace *mode* in the custom modes and sync its place in the hotkey cycle."""
    custom = [dict(d) for d in ctx.settings.get("custom_modes")]
    data = mode.to_dict()
    target = replace_key or mode.key
    for i, d in enumerate(custom):
        if d.get("key") == target:
            custom[i] = data
            break
    else:
        custom.append(data)
    cycle = [k for k in ctx.settings.get("cycle") if k != target]
    if in_cycle:
        old = list(ctx.settings.get("cycle"))
        if target in old:
            cycle.insert(old.index(target), mode.key)
        else:
            cycle.append(mode.key)
    # The editor shows (and saves) the mode with its CPU range applied, so the saved values become
    # the mode's own and the slider's override is no longer needed.
    ranges = dict(ctx.settings.get("mode_ranges"))
    ranges.pop(target, None)
    ranges.pop(mode.key, None)
    ctx.settings.update(custom_modes=custom, cycle=cycle, mode_ranges=ranges)


def delete_custom_mode(ctx: AppContext, key: str) -> dict[str, Any] | None:
    """Remove custom mode *key* (returns its data for Undo)."""
    custom = list(ctx.settings.get("custom_modes"))
    removed = next((d for d in custom if d.get("key") == key), None)
    if removed is None:
        return None
    custom = [d for d in custom if d.get("key") != key]
    cycle = [k for k in ctx.settings.get("cycle") if k != key]
    hotkeys = dict(ctx.settings.get("hotkeys"))
    hotkeys.pop(f"mode:{key}", None)
    ctx.settings.update(custom_modes=custom, cycle=cycle, hotkeys=hotkeys)
    return removed


def duplicate_of(mode: Mode, existing: set[str]) -> Mode:
    """A custom copy of *mode* ("Glide copy") with a fresh key."""
    name = f"{mode.name} copy"[:24]
    return mode.with_changes(key=new_custom_key(name, existing), name=name, builtin=False)


# =========================================================================== swatch picker


class SwatchPicker(KeyboardFocusMixin, QWidget):
    """A row of round colour swatches or icon tiles; ``changed(value)`` on user picks."""

    changed = Signal(str)

    def __init__(self, values: Sequence[str], kind: str = "color", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._values = list(values)
        self._kind = kind
        self._value = self._values[0]
        self._color = QColor("#6FD3FF")
        self._size = 30 if kind == "color" else 34
        self._gap = 8
        self._ring_radius = 8.0
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(self._size + 4)
        self.setAccessibleName("Colour" if kind == "color" else "Icon")
        theme.current().changed.connect(self.update)

    def sizeHint(self) -> QSize:  # noqa: N802
        n = len(self._values)
        return QSize(n * self._size + (n - 1) * self._gap + 4, self._size + 4)

    def value(self) -> str:
        """The selected value."""
        return self._value

    def set_value(self, value: str) -> None:
        """Select *value* (no signal)."""
        if value in self._values:
            self._value = value
            self.setAccessibleDescription(value)
            self.update()

    def set_color(self, color: QColor | str) -> None:
        """Tint for icon tiles."""
        self._color = QColor(color)
        self.update()

    def _rect(self, i: int) -> QRectF:
        return QRectF(2 + i * (self._size + self._gap), 2, self._size, self._size)

    def _pick(self, value: str) -> None:
        if value != self._value:
            self.set_value(value)
            self.changed.emit(value)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        for i, v in enumerate(self._values):
            if self._rect(i).contains(event.position()):
                self._pick(v)
                return
        super().mousePressEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        i = self._values.index(self._value)
        if event.key() in (Qt.Key.Key_Right, Qt.Key.Key_Down):
            self._pick(self._values[(i + 1) % len(self._values)])
        elif event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Up):
            self._pick(self._values[(i - 1) % len(self._values)])
        else:
            super().keyPressEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        pal = theme.palette()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        for i, v in enumerate(self._values):
            r = self._rect(i)
            selected = v == self._value
            if self._kind == "color":
                c = adapt_color(v, pal)
                if selected:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor(pal.text))
                    p.drawEllipse(r)
                    p.setBrush(QColor(pal.surface))
                    p.drawEllipse(r.adjusted(2, 2, -2, -2))
                    p.setBrush(c)
                    p.drawEllipse(r.adjusted(4.5, 4.5, -4.5, -4.5))
                else:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(c)
                    p.drawEllipse(r.adjusted(3, 3, -3, -3))
            else:
                tint = adapt_color(self._color, pal)
                if selected:
                    soft = QColor(tint)
                    soft.setAlphaF(0.2)
                    fill_rounded(p, r, 9, soft, tint, 1.5)
                else:
                    fill_rounded(p, r, 9, pal.surface_alt, pal.border)
                glyph = 18
                pm = icons.pixmap(v, glyph, tint if selected else QColor(pal.text_muted), self.devicePixelRatioF())
                p.drawPixmap(int(r.center().x() - glyph / 2), int(r.center().y() - glyph / 2), pm)
        p.end()


# =========================================================================== the sheet


class _SliderRow(QWidget):
    """Label on the left, value on the right, slider underneath."""

    def __init__(self, title: str, lo: int, hi: int, value: int, fmt: Callable[[int], str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._fmt = fmt
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.title = Label(title, "label")
        self.value_label = Label("", "label", tone="muted")
        self.value_label.setFont(fonts.font(13, 600, tabular=True))
        top.addWidget(self.title)
        top.addStretch(1)
        top.addWidget(self.value_label)
        lay.addLayout(top)
        self.slider = Slider(lo, hi, value)
        self.slider.valueChanged.connect(self._sync)
        lay.addWidget(self.slider)
        self._sync(value)

    def _sync(self, v: int) -> None:
        self.value_label.setText(self._fmt(v))
        self.slider.setAccessibleName(f"{self.title.text()}: {self._fmt(v)}")

    def value(self) -> int:
        """Slider value."""
        return int(self.slider.value())

    def set_value(self, v: int) -> None:
        """Set the slider."""
        self.slider.setValue(int(v))


def _field(title: str, control: QWidget, caption: str | None = None) -> QWidget:
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(6)
    lay.addWidget(Label(title, "label"))
    lay.addWidget(control)
    if caption:
        c = Label(caption, "caption", tone="muted")
        c.setWordWrap(True)
        lay.addWidget(c)
    return w


def _epp_text(v: int) -> str:
    if v <= 20:
        return f"{v} · speed"
    if v >= 70:
        return f"{v} · efficiency"
    return f"{v} · balanced"


class ModeEditorSheet(SheetContent):
    """Create (``mode=None`` or a duplicate) or edit a custom mode."""

    sheet_width = 600
    saved = Signal(str)  # key

    def __init__(self, ctx: AppContext, mode: Mode | None = None, *, is_new: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._is_new = is_new or mode is None
        self._orig_key = None if self._is_new else mode.key  # type: ignore[union-attr]
        if mode is None:
            base = ctx.engine.mode("focus") or ctx.engine.current
            existing = {m.key for m in ctx.engine.modes()}
            mode = base.with_changes(
                key=new_custom_key("My mode", existing), name="My mode", tagline="", builtin=False,
                description="", use_for="", color=MODE_COLORS[5], icon="leaf",
            )
        self._base = mode
        self.set_title("New mode" if self._is_new else f"Edit {mode.name}",
                       "Custom modes are saved on this PC and work with hotkeys, the tray and app rules.")

        # name + tagline
        self.name = TextField("Name")
        self.name.set_max_length(24)
        self.name.set_text(mode.name)
        self.tagline = TextField("Short description (optional)")
        self.tagline.set_max_length(60)
        self.tagline.set_text(mode.tagline)
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(_field("Name", self.name), 2)
        row.addWidget(_field("Tagline", self.tagline), 3)
        self.body.addLayout(row)

        # look
        self.color = SwatchPicker(MODE_COLORS, "color")
        self.color.set_value(mode.color if mode.color in MODE_COLORS else MODE_COLORS[0])
        self.icon = SwatchPicker(MODE_ICONS, "icon")
        self.icon.set_value(mode.icon if mode.icon in MODE_ICONS else MODE_ICONS[0])
        self.icon.set_color(self.color.value())
        self.color.changed.connect(self.icon.set_color)
        self.color.changed.connect(lambda *_: self._preview())
        self.body.addWidget(_field("Colour", self.color))
        self.body.addWidget(_field("Icon", self.icon))

        # behavior
        self.behavior = SegmentedControl(BEHAVIOR_OPTIONS, mode.behavior, equal_width=True)
        self.behavior_help = Label(BEHAVIOR_HELP[mode.behavior], "caption", tone="muted")
        self.behavior_help.setWordWrap(True)
        bw = QWidget()
        bl = QVBoxLayout(bw)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(6)
        bl.addWidget(Label("Behavior", "label"))
        bl.addWidget(self.behavior)
        bl.addWidget(self.behavior_help)
        self.body.addWidget(bw)

        # limits
        grid = QGridLayout()
        grid.setHorizontalSpacing(20)
        grid.setVerticalSpacing(14)
        pct = lambda v: f"{v}%"  # noqa: E731
        self.high = _SliderRow("Fastest CPU limit", 20, 100, mode.high.max_cpu, pct)
        self.low = _SliderRow("Coolest CPU limit", 20, 100, mode.low.max_cpu, pct)
        self.min_cpu = _SliderRow("Minimum CPU state", 0, 50, mode.high.min_cpu, pct)
        self.battery = _SliderRow("Limit on battery", 20, 100, mode.battery_max, lambda v: "no extra cap" if v >= 100 else f"at most {v}%")
        self.epp = _SliderRow("Energy preference", 0, 100, mode.high.epp, _epp_text)
        self.high.slider.valueChanged.connect(self._on_high)
        self.low.slider.valueChanged.connect(self._on_low)
        grid.addWidget(self.high, 0, 0)
        grid.addWidget(self.low, 0, 1)
        grid.addWidget(self.min_cpu, 1, 0)
        grid.addWidget(self.battery, 1, 1)
        grid.addWidget(self.epp, 2, 0)
        self.body.addLayout(grid)

        sel = QHBoxLayout()
        sel.setSpacing(12)
        self.boost = Select([(b, BOOST_LABELS[b]) for b in BOOST_LEVELS], mode.high.boost, min_width=160)
        self.cooling = Select([(c, COOLING_LABELS[c]) for c in COOLING_POLICIES], mode.high.cooling, min_width=160)
        self.boost_field = _field("Turbo boost", self.boost)
        self.cooling_field = _field("Cooling policy", self.cooling)
        sel.addWidget(self.boost_field, 1)
        sel.addWidget(self.cooling_field, 1)
        self.body.addLayout(sel)
        self.adaptive_note = Label(
            "Boost, cooling policy and energy preference apply at the fast end; the cool end keeps the "
            "settings of the mode this one is based on.", "caption", tone="muted")
        self.adaptive_note.setWordWrap(True)
        self.body.addWidget(self.adaptive_note)

        self.curve = GlideCurve(height=150)
        self.body.addWidget(self.curve)

        # extras
        self.in_cycle = Toggle(checked=self._orig_key in ctx.settings.get("cycle") if self._orig_key else True)
        self.in_cycle.setAccessibleName("Include in the cycle hotkey")
        cyc = QHBoxLayout()
        cyc.addWidget(Label("Include in the “next mode” hotkey cycle", "body"))
        cyc.addStretch(1)
        cyc.addWidget(self.in_cycle)
        self.body.addLayout(cyc)
        self.bright_toggle = Toggle(checked=mode.brightness is not None)
        self.bright_toggle.setAccessibleName("Set screen brightness")
        self.brightness = _SliderRow("Screen brightness", 0, 100, mode.brightness if mode.brightness is not None else 60, pct)
        br = QHBoxLayout()
        br_label = QVBoxLayout()
        br_label.setSpacing(2)
        br_label.addWidget(Label("Set screen brightness", "body"))
        cap = Label("Only applied when brightness control is turned on in Settings.", "caption", tone="muted")
        br_label.addWidget(cap)
        br.addLayout(br_label)
        br.addStretch(1)
        br.addWidget(self.bright_toggle)
        self.body.addLayout(br)
        self.body.addWidget(self.brightness)
        self.bright_toggle.toggled.connect(lambda on: self.brightness.setVisible(on))
        self.brightness.setVisible(mode.brightness is not None)

        self.error = Label("", "caption", tone="danger")
        self.error.setWordWrap(True)
        self.error.setVisible(False)
        self.body.addWidget(self.error)

        cancel = Button("Cancel", "secondary")
        cancel.clicked.connect(self.close_sheet)
        self.add_footer_button(cancel)
        self.save_button = Button("Create mode" if self._is_new else "Save", "primary")
        self.save_button.clicked.connect(self.save)
        self.add_footer_button(self.save_button, primary=True)

        self.behavior.valueChanged.connect(lambda *_: self._sync_behavior())
        for w in (self.high, self.low, self.min_cpu, self.epp):
            w.slider.valueChanged.connect(lambda *_: self._preview())
        self.name.textChanged.connect(lambda *_: self.error.setVisible(False))
        self._sync_behavior()

    # ------------------------------------------------------------------ behaviour
    def initial_focus_widget(self) -> QWidget | None:
        return self.name.line_edit()

    def _on_high(self, v: int) -> None:
        if self.low.value() > v:
            self.low.set_value(v)

    def _on_low(self, v: int) -> None:
        if self.high.value() < v:
            self.high.set_value(v)

    def _sync_behavior(self) -> None:
        b = self.behavior.value()
        adaptive = b != "fixed"
        self.behavior_help.setText(BEHAVIOR_HELP[b])
        self.low.setVisible(adaptive)
        self.high.title.setText("Fastest CPU limit" if adaptive else "CPU limit")
        self.adaptive_note.setVisible(adaptive)
        self._preview()

    def _preview(self) -> None:
        mode = self._build(silent=True)
        self.curve.setVisible(mode is not None and mode.behavior == "glide")
        if mode is not None:
            self.curve.set_mode(mode)

    def _build(self, silent: bool = False) -> Mode | None:
        b = self.behavior.value()
        base = self._base
        high = CpuProfile(
            max_cpu=self.high.value(), min_cpu=self.min_cpu.value(),
            boost=self.boost.value(), cooling=self.cooling.value(), epp=self.epp.value(),
        )
        if b == "fixed":
            low = high
        else:
            src = base.low if base.behavior != "fixed" else CpuProfile(boost="off", cooling="passive", epp=85)
            low = CpuProfile(max_cpu=min(self.low.value(), high.max_cpu), min_cpu=high.min_cpu,
                             boost=src.boost, cooling=src.cooling, epp=src.epp)
        name = self.name.text().strip()
        existing = {m.key for m in self.ctx.engine.modes()}
        key = new_custom_key(name or "mode", existing) if self._is_new else (self._orig_key or base.key)
        tuning = dict(base.tuning) if base.behavior == b else {}
        data = {
            "key": key, "name": name, "tagline": self.tagline.text().strip(), "behavior": b,
            "low": low.to_dict(), "high": high.to_dict(), "icon": self.icon.value(), "color": self.color.value(),
            "battery_max": self.battery.value(), "description": base.description if not base.builtin else "",
            "use_for": base.use_for if not base.builtin else "", "in_cycle": self.in_cycle.isChecked(),
            "brightness": self.brightness.value() if self.bright_toggle.isChecked() else None, "tuning": tuning,
        }
        try:
            return mode_from_dict(data)
        except ModeError as exc:
            if not silent:
                self._show_error(str(exc))
            return None

    def _show_error(self, text: str) -> None:
        self.error.setText(text)
        self.error.setVisible(True)
        if "name" in text.lower():
            self.name.set_error(text)

    def save(self) -> None:
        """Validate and store; closes the sheet on success."""
        name = self.name.text().strip()
        if not name:
            self._show_error("A mode needs a name")
            return
        clash = next((m for m in self.ctx.engine.modes()
                      if m.name.lower() == name.lower() and m.key != self._orig_key), None)
        if clash is not None:
            self._show_error(f"There is already a mode called {clash.name}")
            return
        mode = self._build()
        if mode is None:
            return
        save_custom_mode(self.ctx, mode, in_cycle=self.in_cycle.isChecked(), replace_key=self._orig_key)
        log.info("%s custom mode %s", "Created" if self._is_new else "Updated", mode.key)
        self.saved.emit(mode.key)
        self.close_sheet()

    def mode_preview(self) -> Mode | None:
        """The mode as currently entered (tests, screenshots)."""
        return self._build(silent=True)
