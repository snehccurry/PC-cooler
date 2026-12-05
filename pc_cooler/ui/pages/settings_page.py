"""Settings: control, hotkeys, the mode-switch toast, sensors, the power plan, startup,
appearance, data and about."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from PySide6.QtCore import QSize
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from pc_cooler import APP_NAME, __version__, paths
from pc_cooler.core import hotkeys as hk
from pc_cooler.ui import desktop
from pc_cooler.ui.pages._kit import HotkeyField
from pc_cooler.ui.widgets import (
    Button,
    ConfirmSheet,
    InlineBanner,
    Label,
    PageHeader,
    PageScroll,
    SegmentedControl,
    Select,
    SettingsGroup,
    SettingsRow,
    Stepper,
    Toggle,
)

if TYPE_CHECKING:
    from pc_cooler.context import AppContext

__all__ = ["SettingsPage", "SWITCHING_TEXT"]

log = logging.getLogger(__name__)

#: Human names of the processor settings PC Cooler writes (see platform.powercfg.SETTINGS).
SETTING_LABELS = {
    "max_cpu": "maximum processor state",
    "min_cpu": "minimum processor state",
    "boost": "turbo boost mode",
    "cooling": "cooling policy",
    "epp": "energy preference",
}

SWITCHING_TEXT = {
    "instant": "Applies a new mode's limits at once.",
    "smooth": "Ramps the CPU limit up quickly (about 25% a second) and down gently (about 6% a second).",
    "gentle": "Ramps slowly in both directions. The quietest option, with no sudden fan changes.",
}
HISTORY_OPTIONS = [(30, "30 days"), (90, "90 days"), (180, "180 days"), (365, "1 year")]
REPO_URL = "https://github.com/snehccurry/PC-cooler"


class SettingsPage(QWidget):
    """See module docstring."""

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        s = ctx.settings
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = PageScroll(860)
        outer.addWidget(self.scroll)
        self.scroll.add(PageHeader("Settings", [], subtitle="Saved automatically."))
        self.groups: dict[str, SettingsGroup] = {}

        # ---------------------------------------------------------------- control
        g = self._group("control", "Control", "How PC Cooler moves between limits.")
        self.switching = SegmentedControl([("instant", "Instant"), ("smooth", "Smooth"), ("gentle", "Gentle")], s.get("switching"))
        self.switching.valueChanged.connect(lambda v: (s.update(switching=v), self._sync_switching()))
        self.switching_row = g.add("Switching speed", SWITCHING_TEXT[s.get("switching")], self.switching)
        self.thermal = Toggle(s.get("thermal_guard"), accessible_name="Thermal guard")
        self.thermal.clicked.connect(lambda: s.update(thermal_guard=self.thermal.isChecked()))
        g.add("Thermal guard",
              "When a real temperature reading goes over the limit, lower the CPU limit a little at a time until it "
              "recovers. Needs a temperature sensor.", self.thermal)
        self.thermal_limit = Stepper(70, 100, 1, s.get("thermal_limit_c"), "°C")
        self.thermal_limit.valueChanged.connect(lambda v: s.update(thermal_limit_c=int(v)))
        g.add("Thermal limit", "Temperature that counts as too hot (smoothed over a few seconds).", self.thermal_limit)
        self.brightness = Toggle(s.get("brightness_control"), accessible_name="Brightness control")
        self.brightness.clicked.connect(lambda: s.update(brightness_control=self.brightness.isChecked()))
        g.add("Brightness control",
              "Let modes that have a brightness set change the built-in screen's brightness (off by default). "
              "The previous brightness comes back when you leave the mode.", self.brightness)

        # ---------------------------------------------------------------- hotkeys
        g = self._group("hotkeys", "Hotkeys", "Work anywhere in Windows, even while a game is running. "
                        "Click a field and press a new combination; Backspace clears it.")
        self.hotkeys_banner = InlineBanner("warning", "Global hotkeys aren't available on this system.")
        self.hotkeys_banner.setVisible(not ctx.hotkeys.available)
        g.add_widget(self.hotkeys_banner)
        self.hotkeys_on = Toggle(s.get("hotkeys_enabled"), accessible_name="Global hotkeys")
        self.hotkeys_on.clicked.connect(lambda: s.update(hotkeys_enabled=self.hotkeys_on.isChecked()))
        g.add("Global hotkeys", None, self.hotkeys_on)
        self.hotkey_host = QWidget()
        self.hotkey_rows_layout = QVBoxLayout(self.hotkey_host)
        self.hotkey_rows_layout.setContentsMargins(0, 0, 0, 0)
        self.hotkey_rows_layout.setSpacing(0)
        g.add_widget(self.hotkey_host)
        self.hotkey_fields: dict[str, HotkeyField] = {}
        self._hotkey_rows: list[SettingsRow] = []
        reset = Button("Restore default hotkeys", "ghost", size="sm")
        reset.clicked.connect(self._reset_hotkeys)
        g.add("Defaults", "Ctrl+Alt+Shift+C cycles modes; Ctrl+Alt+Shift+1…5 pick Arctic, Focus, Glide, Turbo, Auto.", reset)

        # ---------------------------------------------------------------- toast
        g = self._group("toast", "Mode-switch toast", "A small card on screen that names the new mode.")
        self.toast_on = Toggle(s.get("toast_enabled"), accessible_name="Show the mode-switch toast")
        self.toast_on.clicked.connect(lambda: s.update(toast_enabled=self.toast_on.isChecked()))
        g.add("Show when the mode changes", "By hotkey, from the tray, or because of an app rule.", self.toast_on)
        self.toast_pos = SegmentedControl([("bottom", "Bottom"), ("top", "Top")], s.get("toast_position"), size="sm")
        self.toast_pos.valueChanged.connect(lambda v: s.update(toast_position=v))
        preview = Button("Preview", "secondary", size="sm")
        preview.clicked.connect(self.preview_toast)
        row = g.add("Position", "Centred on the screen that has the mouse pointer.", self.toast_pos)
        row.add_control(preview)

        # ---------------------------------------------------------------- sensors
        g = self._group("sensors", "Sensors", None)
        self.temp_status = Label("", "body")
        self.temp_status.setWordWrap(True)
        self.temp_row = g.add("Temperature", "", None)
        self.temp_row.set_control(self.temp_status)
        self.temp_status.setMaximumWidth(330)
        g.add("Where readings come from",
              "In order: LibreHardwareMonitor, OpenHardwareMonitor or HWiNFO (free; while one of them runs "
              "PC Cooler reads the real CPU package sensor), then the firmware thermal zone Windows exposes. "
              "A thermal zone follows the CPU on many laptops but is not the package sensor, so it is labelled "
              "“Thermal zone”. The value shown is the median of the last few seconds. PC Cooler never "
              "makes numbers up and hides a zone that is stuck on one value.", None)

        # ---------------------------------------------------------------- power plan
        g = self._group("plan", "Power plan",
                        "PC Cooler uses its own plan, a copy of Balanced named “PC Cooler”, and only changes the "
                        "processor settings of that plan. Your plans are never edited.")
        self.plan_status = Label("", "body", tone="muted")
        self.plan_status.setWordWrap(True)
        self.plan_status.setMaximumWidth(360)
        self.plan_row = g.add("Status", None, self.plan_status)
        self.restore_exit = Toggle(s.get("restore_on_exit"), accessible_name="Restore my plan when quitting")
        self.restore_exit.clicked.connect(lambda: s.update(restore_on_exit=self.restore_exit.isChecked()))
        g.add("Give my plan back when PC Cooler quits", "Recommended. Pausing control always gives it back.", self.restore_exit)
        self.pause_button = Button("Pause control", "secondary", size="sm")
        self.pause_button.clicked.connect(ctx.engine.toggle_pause)
        g.add("Use my own plan for now", "Pauses PC Cooler until you resume it (tray, hotkey or Dashboard).", self.pause_button)
        self.remove_button = Button("Remove PC Cooler plan", "danger", size="sm")
        self.remove_button.clicked.connect(self._confirm_remove)
        g.add("Remove the PC Cooler plan",
              "Switches back to your original plan and deletes PC Cooler's plan from Windows. It's created again "
              "the next time control is turned on. Same as running pc-cooler --restore.", self.remove_button)

        # ---------------------------------------------------------------- startup
        g = self._group("startup", "Startup and window", None)
        self.login = Toggle(ctx.autostart.enabled(), accessible_name="Launch at login")
        self.login.clicked.connect(self._toggle_login)
        g.add("Launch at login", "Start PC Cooler minimized when you sign in to Windows.", self.login)
        self.minimized = Toggle(s.get("start_minimized"), accessible_name="Start minimized")
        self.minimized.clicked.connect(lambda: s.update(start_minimized=self.minimized.isChecked()))
        g.add("Start minimized to the tray", None, self.minimized)
        self.close_tray = Toggle(s.get("close_to_tray"), accessible_name="Close to tray")
        self.close_tray.clicked.connect(lambda: s.update(close_to_tray=self.close_tray.isChecked()))
        g.add("Closing the window keeps PC Cooler running",
              "It stays in the tray and keeps your mode. Quit from the tray menu or with Ctrl+Q.", self.close_tray)

        # ---------------------------------------------------------------- appearance
        g = self._group("appearance", "Appearance", None)
        self.theme = SegmentedControl([("system", "System"), ("dark", "Dark"), ("light", "Light")], s.get("theme"))
        self.theme.set_key_commit_delay(250)
        self.theme.valueChanged.connect(lambda v: s.update(theme=v))
        g.add("Theme", None, self.theme)
        self.motion = Toggle(s.get("reduce_motion"), accessible_name="Reduce motion")
        self.motion.clicked.connect(lambda: s.update(reduce_motion=self.motion.isChecked()))
        g.add("Reduce motion", "Fewer animations in the window.", self.motion)

        # ---------------------------------------------------------------- data
        g = self._group("data", "Data and privacy",
                        "Everything stays on this PC in a small SQLite database. No telemetry, no accounts, no network.")
        self.history = Select(HISTORY_OPTIONS, s.get("history_days"), min_width=140)
        if s.get("history_days") not in dict(HISTORY_OPTIONS):
            self.history.set_options(HISTORY_OPTIONS + [(s.get("history_days"), f"{s.get('history_days')} days")],
                                     s.get("history_days"))
        self.history.valueChanged.connect(lambda v: s.update(history_days=int(v)))
        g.add("Keep history for", "Older minutes are deleted automatically.", self.history)
        folders = QWidget()
        fl = QHBoxLayout(folders)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(8)
        b1 = Button("Data folder", "secondary", icon="folder", size="sm")
        b1.clicked.connect(lambda: desktop.open_path(paths.data_dir()))
        b2 = Button("Logs folder", "secondary", icon="note", size="sm")
        b2.clicked.connect(lambda: desktop.open_path(paths.log_dir()))
        fl.addWidget(b1)
        fl.addWidget(b2)
        g.add("Open folder", str(ctx.data_dir), folders)
        clear = Button("Clear history", "danger", size="sm")
        clear.clicked.connect(self._confirm_clear)
        g.add("Clear history", "Deletes all recorded minutes and mode switches. Settings and modes stay.", clear)

        # ---------------------------------------------------------------- about
        g = self._group("about", "About", None)
        g.add(f"{APP_NAME} {__version__}", "Keeps your laptop cool and quiet by tuning Windows' own processor "
              "power settings. MIT licence.", None)
        link = Button("Project page", "ghost", icon="arrow_right", size="sm")
        link.clicked.connect(self._open_repo)
        g.add("Source code and issues", REPO_URL, link)

        # ---------------------------------------------------------------- wiring
        s.changed.connect(self._on_setting)
        ctx.hotkeys.status_changed.connect(self._sync_hotkey_status)
        ctx.engine.modes_changed.connect(self._build_hotkey_rows)
        ctx.engine.paused_changed.connect(lambda *_a: self._sync_plan())
        if ctx.power is not None:
            ctx.power.status_changed.connect(lambda *_a: self._sync_plan())
        self._build_hotkey_rows()
        self._sync_plan()
        self._sync_temp()

    # ------------------------------------------------------------------ helpers
    def _group(self, key: str, title: str, description: str | None) -> SettingsGroup:
        group = SettingsGroup(title, description)
        self.groups[key] = group
        self.scroll.add(group)
        return group

    def on_shown(self) -> None:
        """Window callback."""
        self._sync_plan()
        self._sync_temp()
        self.login.setChecked(self.ctx.autostart.enabled())

    def scroll_to(self, key: str) -> None:
        """Scroll group *key* into view (e.g. "hotkeys")."""
        group = self.groups.get(key)
        if group is not None:
            self.scroll.ensureWidgetVisible(group, 0, 24)
            self.scroll.verticalScrollBar().setValue(group.y() - 8)

    def _sync_switching(self) -> None:
        self.switching_row.set_description(SWITCHING_TEXT[self.ctx.settings.get("switching")])

    def _on_setting(self, key: str) -> None:
        s = self.ctx.settings
        simple = {
            "thermal_guard": self.thermal, "brightness_control": self.brightness, "hotkeys_enabled": self.hotkeys_on,
            "toast_enabled": self.toast_on, "restore_on_exit": self.restore_exit, "start_minimized": self.minimized,
            "close_to_tray": self.close_tray, "reduce_motion": self.motion,
        }
        if key in simple:
            simple[key].setChecked(bool(s.get(key)))
        elif key == "switching":
            self.switching.set_value(s.get("switching"))
            self._sync_switching()
        elif key == "theme":
            self.theme.set_value(s.get("theme"))
        elif key == "toast_position":
            self.toast_pos.set_value(s.get("toast_position"))
        elif key == "thermal_limit_c":
            self.thermal_limit.set_value(s.get("thermal_limit_c"))
        elif key == "hotkeys":
            for action, field in self.hotkey_fields.items():
                if not field.is_recording():
                    field.set_text(s.get("hotkeys").get(action, ""))
        if key in ("hotkeys_enabled",):
            self.hotkey_host.setEnabled(bool(s.get("hotkeys_enabled")))
        if key in ("control_enabled",):
            self._sync_plan()

    # ------------------------------------------------------------------ hotkeys
    def hotkey_actions(self) -> list[str]:
        """Actions shown, in order: cycle, each mode, pause."""
        return [hk.CYCLE_ACTION] + [hk.mode_action(m.key) for m in self.ctx.engine.modes()] + [hk.PAUSE_ACTION]

    def _build_hotkey_rows(self) -> None:
        for row in self._hotkey_rows:
            row.setParent(None)  # type: ignore[call-overload]
            row.deleteLater()
        self._hotkey_rows = []
        self.hotkey_fields = {}
        names = self.ctx.engine.mode_names()
        bindings = self.ctx.settings.get("hotkeys")
        for action in self.hotkey_actions():
            field = HotkeyField(bindings.get(action, ""))
            field.changed.connect(lambda text, a=action: self.set_hotkey(a, text))
            desc = None
            if action == hk.CYCLE_ACTION:
                desc = "Steps through " + ", ".join(names.get(k, k) for k in self.ctx.engine.cycle_keys()) + "."
            elif action == hk.PAUSE_ACTION:
                desc = "Gives your own power plan back until you press it again."
            row = SettingsRow(hk.action_label(action, names), desc, field)
            self.hotkey_rows_layout.addWidget(row)
            self._hotkey_rows.append(row)
            self.hotkey_fields[action] = field
        self.hotkey_host.setEnabled(bool(self.ctx.settings.get("hotkeys_enabled")))
        self._sync_hotkey_status()

    def set_hotkey(self, action: str, text: str) -> None:
        """Bind *action* to *text* ("" clears)."""
        field = self.hotkey_fields.get(action)
        if text:
            try:
                text = hk.parse(text).text
            except hk.HotkeyError as exc:
                if field is not None:
                    field.set_error(str(exc))
                return
        bindings = dict(self.ctx.settings.get("hotkeys"))
        bindings[action] = text
        try:
            self.ctx.settings.update(hotkeys=bindings)
        except ValueError as exc:
            if field is not None:
                field.set_error(str(exc))

    def _reset_hotkeys(self) -> None:
        bindings = dict(self.ctx.settings.get("hotkeys"))
        bindings.update(hk.DEFAULT_HOTKEYS)
        self.ctx.settings.update(hotkeys=bindings)

    def _sync_hotkey_status(self) -> None:
        status = self.ctx.hotkeys.status
        conflicts = hk.find_conflicts(self.ctx.settings.get("hotkeys"))
        for action, field in self.hotkey_fields.items():
            error = status.get(action)
            if error is None:
                text = field.text()
                if text and text in conflicts and len(conflicts[text]) > 1:
                    error = "Also used by another action"
            field.set_error(error)

    # ------------------------------------------------------------------ toast
    def preview_toast(self) -> None:
        """Show the mode-switch toast for the current mode."""
        toast = self.ctx.toast
        if toast is None:
            return
        from pc_cooler.ui.overlays.mode_toast import toast_detail

        engine = self.ctx.engine
        mode = engine.current
        toast.position = self.ctx.settings.get("toast_position")
        keys = engine.cycle_keys()
        index = (keys.index(mode.key), len(keys)) if mode.key in keys else None
        toast.show_mode(mode, mode.name, toast_detail(mode, None, "app"), index)

    # ------------------------------------------------------------------ sensors / plan
    def _sync_temp(self) -> None:
        state, text = self.ctx.probe.temperature_status()
        if state == "ok":
            self.temp_status.setText(f"Reading from: {text}.")
            zone = "Thermal zone" in text
            self.temp_row.set_description(
                "Shown on the Dashboard and used by the thermal guard. For the CPU package sensor, run "
                "LibreHardwareMonitor or HWiNFO." if zone else "Shown on the Dashboard and used by the thermal guard.")
        elif state == "searching":
            self.temp_status.setText("Looking for a sensor…")
            self.temp_row.set_description("")
        else:
            self.temp_status.setText(f"Unavailable. {text}")
            self.temp_row.set_description(
                "Temperature charts and the thermal guard are off. Running LibreHardwareMonitor or HWiNFO "
                "usually makes the CPU package sensor available.")

    def plan_text(self) -> str:
        """The plan status line."""
        ctx = self.ctx
        s = ctx.settings
        original = s.get("original_plan_name") or "your original plan"
        if ctx.engine.paused:
            return f"Paused. Windows is using {original}."
        status = ctx.power.status if ctx.power is not None else "off"
        if status == "active":
            text = f"The PC Cooler plan is active. When you pause or quit, {original} comes back."
        elif status == "starting":
            text = "Setting up the PC Cooler plan…"
        elif status == "error":
            text = f"Couldn't change the power plan: {ctx.power.last_error if ctx.power else ''}"
        elif status == "external":
            text = "Another plan was picked in Windows, so PC Cooler stepped aside."
        else:
            text = "Not active."
        missing = self.unsupported_settings()
        if status == "active" and missing:
            text += f" This PC doesn't expose: {', '.join(missing)}, so those are left alone."
        if ctx.demo:
            text += " (Preview mode: nothing is changed in Windows.)"
        return text

    def unsupported_settings(self) -> list[str]:
        """Processor settings this PC doesn't have (known once the plan is set up)."""
        power = self.ctx.power
        if power is None or not power.manager.supported:
            return []
        return [SETTING_LABELS.get(name, name) for name, ok in power.manager.supported.items() if not ok]

    def _sync_plan(self) -> None:
        self.plan_status.setText(self.plan_text())
        self.pause_button.setText("Resume control" if self.ctx.engine.paused else "Pause control")

    def _confirm_remove(self) -> None:
        sheet = ConfirmSheet(
            "Remove the PC Cooler plan?",
            "PC Cooler will pause, switch Windows back to your original plan and delete its own plan. "
            "Your other plans aren't touched.",
            "Remove plan", danger=True,
        )
        sheet.accepted.connect(self.remove_plan)
        if self.ctx.window is not None:
            self.ctx.window.show_sheet(sheet)

    def remove_plan(self) -> None:
        """Pause and delete the PC Cooler plan."""
        ctx = self.ctx
        ctx.engine.pause()
        if ctx.power is not None:
            ctx.power.remove()
        if ctx.window is not None:
            ctx.window.show_toast("Removed the PC Cooler plan", "success")

    def _confirm_clear(self) -> None:
        sheet = ConfirmSheet("Clear all history?", "Deletes every recorded minute and mode switch. This can't be undone.",
                             "Clear history", danger=True)
        sheet.accepted.connect(self.clear_history)
        if self.ctx.window is not None:
            self.ctx.window.show_sheet(sheet)

    def clear_history(self) -> None:
        """Delete all history."""
        self.ctx.recorder.flush()
        self.ctx.repo.clear()
        if self.ctx.window is not None:
            self.ctx.window.show_toast("History cleared", "success")

    def _toggle_login(self) -> None:
        on = self.login.isChecked()
        error = self.ctx.autostart.set_enabled(on)
        if error:
            self.login.setChecked(not on)
            if self.ctx.window is not None:
                self.ctx.window.show_toast(f"Couldn't change launch at login: {error}", "error")
            return
        self.ctx.settings.update(launch_at_login=on)

    def _open_repo(self) -> None:
        desktop.open_url(REPO_URL)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(900, 800)
