"""App rules: automatic game mode, "while game.exe runs, use Turbo", and the full-screen-app rule."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QSize, QStringListModel, Qt
from PySide6.QtWidgets import QCompleter, QHBoxLayout, QVBoxLayout, QWidget

from pc_cooler.core.games import clean_exe_list
from pc_cooler.core.rules import TRIGGERS, normalize_exe, rules_from_settings, validate_exe
from pc_cooler.ui.pages.modes_page import ModeTile
from pc_cooler.ui.widgets import (
    Button,
    Card,
    EmptyState,
    IconButton,
    InlineBanner,
    Label,
    ListRow,
    PageHeader,
    PageScroll,
    PillList,
    Select,
    SettingsGroup,
    TextField,
    Toggle,
)

if TYPE_CHECKING:
    from pc_cooler.context import AppContext

__all__ = ["RulesPage", "TRIGGER_LABELS"]

log = logging.getLogger(__name__)

TRIGGER_LABELS = {"running": "while it runs", "foreground": "while it's in front"}


class RulesPage(QWidget):
    """See module docstring."""

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = PageScroll(1040)
        outer.addWidget(self.scroll)
        self.header = PageHeader(
            "App rules", [],
            subtitle="Switch modes automatically: for games, or while a program runs. When it closes, your own mode comes back.",
        )
        self.scroll.add(self.header)

        self.status = InlineBanner("accent", "", icon="rules")
        self.status.setVisible(False)
        self.scroll.add(self.status)

        # automatic game mode
        s = ctx.settings
        auto = SettingsGroup("Automatic game mode",
                             "Watches the window in front every 3 seconds. Nothing leaves your PC.")
        self.auto_toggle = Toggle(s.get("auto_game"), accessible_name="Automatic game mode")
        self.auto_toggle.clicked.connect(lambda: s.update(auto_game=self.auto_toggle.isChecked()))
        auto.add("Switch modes for games automatically",
                 "Games in your Steam, Epic, GOG, Xbox, Riot, Battle.net, EA, Ubisoft or Amazon library, exclusive full-screen "
                 "games and the games you list below. Back to your own mode a few seconds after the game closes.",
                 self.auto_toggle)
        self.game_mode = Select(self._mode_options(), s.get("game_mode"), min_width=180)
        self.game_mode.valueChanged.connect(lambda v: s.update(game_mode=v))
        auto.add("Mode for games", None, self.game_mode)
        self.game_fs = Toggle(s.get("game_fullscreen"), accessible_name="Treat other full-screen apps as games")
        self.game_fs.clicked.connect(lambda: s.update(game_fullscreen=self.game_fs.isChecked()))
        auto.add("Treat other full-screen apps as games",
                 "Browsers, video players and launchers never count. Add anything else to the exclude list.", self.game_fs)
        self.now_label = Label("", "body", tone="muted")
        self.now_label.setWordWrap(True)
        self.now_label.setMinimumWidth(420)
        self.now_label.setMaximumWidth(640)
        self.now_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.now_row = auto.add("In front now", None, self.now_label)
        self.add_front_game = Button("It's a game", "secondary", size="sm", icon="gamepad")
        self.add_front_game.clicked.connect(lambda: self._add_front("game_list"))
        self.add_front_excl = Button("Not a game", "secondary", size="sm")
        self.add_front_excl.clicked.connect(lambda: self._add_front("game_excludes"))
        self.now_row.add_control(self.add_front_game)
        self.now_row.add_control(self.add_front_excl)
        self.scroll.add(auto)

        lists = Card("Your games and exclusions", "Program names, e.g. emulator.exe. Your lists win over the automatic detection.")
        cols = QHBoxLayout()
        cols.setSpacing(24)
        self.games_list, self.games_field = self._list_editor(cols, "game_list", "Always a game", "Add a game, e.g. dolphin.exe",
                                                              "No games added. Store games are found on their own.")
        self.excl_list, self.excl_field = self._list_editor(cols, "game_excludes", "Never a game",
                                                            "Add a program, e.g. photoshop.exe", "Nothing excluded.")
        lists.body.addLayout(cols)
        self.scroll.add(lists)
        self._sync_lists()

        # full-screen
        group = SettingsGroup("Full-screen apps", "The simpler rule: any full-screen window, games and video alike.")
        self.fs_toggle = Toggle(ctx.settings.get("fullscreen_turbo"), accessible_name="Use a mode for full-screen apps")
        self.fs_toggle.clicked.connect(lambda: ctx.settings.update(fullscreen_turbo=self.fs_toggle.isChecked()))
        group.add("Switch mode while a full-screen app is in front",
                  "Your rules and automatic game mode take priority.", self.fs_toggle)
        self.fs_mode = Select(self._mode_options(), ctx.settings.get("fullscreen_mode"), min_width=180)
        self.fs_mode.valueChanged.connect(lambda v: ctx.settings.update(fullscreen_mode=v))
        group.add("Mode for full-screen apps", None, self.fs_mode)
        self.scroll.add(group)

        # rules
        self.card = Card("Rules", "The first matching rule wins. Picking a mode yourself overrides a rule until that app closes.")
        add = QHBoxLayout()
        add.setSpacing(10)
        self.exe_field = TextField("Program, e.g. game.exe", icon="app")
        self.exe_field.returnPressed.connect(self.add_rule)
        self._completer_model = QStringListModel(self)
        completer = QCompleter(self._completer_model, self)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self.exe_field.set_completer(completer)
        self.new_mode = Select(self._mode_options(), "turbo", min_width=150)
        self.new_trigger = Select([(t, TRIGGER_LABELS[t]) for t in TRIGGERS], "running", min_width=170)
        self.add_button = Button("Add rule", "primary", icon="plus")
        self.add_button.clicked.connect(self.add_rule)
        add.addWidget(self.exe_field, 1)
        add.addWidget(Label("→", "body", tone="muted"))
        add.addWidget(self.new_mode)
        add.addWidget(self.new_trigger)
        add.addWidget(self.add_button)
        self.card.body.addLayout(add)
        self.card.body.addSpacing(6)
        self.list_host = QWidget()
        self.list = QVBoxLayout(self.list_host)
        self.list.setContentsMargins(0, 0, 0, 0)
        self.list.setSpacing(0)
        self.card.body.addWidget(self.list_host)
        self.empty = EmptyState(
            "rules", "No rules yet",
            "Add a program above, for example your game, video editor or compiler, and pick the mode it should use.",
        )
        self.card.body.addWidget(self.empty)
        self.scroll.add(self.card)
        self.rows: list[ListRow] = []

        ctx.settings.changed.connect(self._on_setting)
        ctx.engine.modes_changed.connect(self._modes_changed)
        ctx.engine.mode_changed.connect(lambda *_a: self._update_status())
        ctx.engine.ticked.connect(self._on_tick)
        self._tick_n = 0
        self.rebuild()
        self._update_status()

    # ------------------------------------------------------------------ API
    def on_shown(self) -> None:
        """Refresh the program suggestions from what's running now."""
        self._update_now()
        try:
            names = sorted(self.ctx.probe.running_processes())
        except Exception:  # noqa: BLE001 - suggestions are optional
            names = []
        self._completer_model.setStringList(names)
        self._update_status()

    def add_rule(self) -> None:
        """Add the rule from the input row."""
        text = self.exe_field.text()
        error = validate_exe(text)
        if error:
            self.exe_field.set_error(error)
            return
        exe = normalize_exe(text)
        rules = [dict(r) for r in self.ctx.settings.get("rules")]
        if any(normalize_exe(str(r.get("exe", ""))) == exe and r.get("trigger") == self.new_trigger.value() for r in rules):
            self.exe_field.set_error(f"There's already a rule for {exe}")
            return
        rules.append({"exe": exe, "mode": self.new_mode.value(), "trigger": self.new_trigger.value(), "enabled": True})
        self.ctx.settings.update(rules=rules)
        self.exe_field.clear()
        if self.ctx.rules is not None:
            self.ctx.rules.check()

    def _list_editor(self, cols: QHBoxLayout, key: str, title: str, placeholder: str,
                     empty: str) -> tuple[PillList, TextField]:
        col = QVBoxLayout()
        col.setSpacing(8)
        col.addWidget(Label(title, "label"))
        row = QHBoxLayout()
        row.setSpacing(8)
        field = TextField(placeholder, icon="app")
        add = Button("Add", "secondary", icon="plus")
        row.addWidget(field, 1)
        row.addWidget(add)
        col.addLayout(row)
        pills = PillList(empty)
        pills.removed.connect(lambda item, k=key: self._remove_exe(k, item))
        col.addWidget(pills)
        col.addStretch(1)
        field.returnPressed.connect(lambda k=key, f=field: self.add_exe(k, f))
        add.clicked.connect(lambda _c=False, k=key, f=field: self.add_exe(k, f))
        cols.addLayout(col, 1)
        return pills, field

    def add_exe(self, key: str, field: TextField) -> None:
        """Add the program in *field* to the games (``game_list``) or exclude list."""
        error = validate_exe(field.text())
        if error:
            field.set_error(error)
            return
        self._add_to(key, normalize_exe(field.text()))
        field.clear()

    def _add_to(self, key: str, exe: str) -> None:
        other = "game_excludes" if key == "game_list" else "game_list"
        items = clean_exe_list([*self.ctx.settings.get(key), exe])
        others = [x for x in clean_exe_list(self.ctx.settings.get(other)) if x != exe]
        self.ctx.settings.update(**{key: items, other: others})

    def _remove_exe(self, key: str, exe: str) -> None:
        self.ctx.settings.update(**{key: [x for x in clean_exe_list(self.ctx.settings.get(key)) if x != exe]})

    def _add_front(self, key: str) -> None:
        sample = self.ctx.engine.last_sample
        if sample is not None and sample.foreground:
            self._add_to(key, normalize_exe(sample.foreground))

    def _sync_lists(self) -> None:
        self.games_list.set_items(clean_exe_list(self.ctx.settings.get("game_list")))
        self.excl_list.set_items(clean_exe_list(self.ctx.settings.get("game_excludes")))

    def _on_tick(self, *_a: object) -> None:
        self._tick_n += 1
        if self.isVisible() and self._tick_n % 3 == 0:
            self._update_now()

    def _update_now(self) -> None:
        on = self.ctx.settings.get("auto_game")
        sample = self.ctx.engine.last_sample
        exe = normalize_exe(sample.foreground) if sample is not None and sample.foreground else ""
        rules = self.ctx.rules
        game = rules.game if rules is not None else None
        verdict = rules.last_verdict if rules is not None else None
        if not on:
            text = "Automatic game mode is off."
        elif game is not None:
            text = f"Game detected: {game.title} ({game.reason})."
        elif exe and verdict is not None:
            text = f"{exe}: {verdict.reason}."
        else:
            text = "Watching for games."
        self.now_label.setText(text)
        self.now_row.setVisible(on)
        listed = {*clean_exe_list(self.ctx.settings.get("game_list")), *clean_exe_list(self.ctx.settings.get("game_excludes"))}
        mine = exe in ("pccooler.exe", "python.exe", "pythonw.exe")
        can_add = bool(exe) and exe not in listed and not mine
        self.add_front_game.setVisible(can_add and not (verdict is not None and verdict.is_game))
        self.add_front_excl.setVisible(can_add and verdict is not None and verdict.is_game)

    def rule_count(self) -> int:
        """Number of rules shown."""
        return len(self.rows)

    # ------------------------------------------------------------------ internals
    def _mode_options(self) -> list[tuple[str, str]]:
        return [(m.key, m.name) for m in self.ctx.engine.modes()]

    def _modes_changed(self) -> None:
        opts = self._mode_options()
        self.fs_mode.set_options(opts, self.ctx.settings.get("fullscreen_mode"))
        self.game_mode.set_options(opts, self.ctx.settings.get("game_mode"))
        self.new_mode.set_options(opts, self.new_mode.value() if self.new_mode.value() in dict(opts) else "turbo")
        self.rebuild()

    def _on_setting(self, key: str) -> None:
        if key == "rules":
            self.rebuild()
        elif key == "fullscreen_turbo":
            self.fs_toggle.setChecked(self.ctx.settings.get("fullscreen_turbo"))
        elif key == "fullscreen_mode":
            self.fs_mode.set_value(self.ctx.settings.get("fullscreen_mode"))
        elif key == "auto_game":
            self.auto_toggle.setChecked(self.ctx.settings.get("auto_game"))
        elif key == "game_mode":
            self.game_mode.set_value(self.ctx.settings.get("game_mode"))
        elif key == "game_fullscreen":
            self.game_fs.setChecked(self.ctx.settings.get("game_fullscreen"))
        elif key in ("game_list", "game_excludes"):
            self._sync_lists()
        if key in ("rules", "fullscreen_turbo", "fullscreen_mode", "auto_game", "game_mode", "game_list", "game_excludes"):
            self._update_status()
            self._update_now()

    def _update(self, index: int, **changes: Any) -> None:
        rules = [dict(r) for r in self.ctx.settings.get("rules")]
        if 0 <= index < len(rules):
            rules[index].update(changes)
            self.ctx.settings.update(rules=rules)
            if self.ctx.rules is not None:
                self.ctx.rules.check()

    def _remove(self, index: int) -> None:
        rules = [dict(r) for r in self.ctx.settings.get("rules")]
        if not 0 <= index < len(rules):
            return
        removed = rules.pop(index)
        self.ctx.settings.update(rules=rules)
        if self.ctx.rules is not None:
            self.ctx.rules.check()
        if self.ctx.window is not None:
            def undo() -> None:
                current = [dict(r) for r in self.ctx.settings.get("rules")]
                current.insert(min(index, len(current)), removed)
                self.ctx.settings.update(rules=current)

            self.ctx.window.show_toast(f"Removed the rule for {removed.get('exe')}", "info", "Undo", undo, 6000)

    def _move(self, index: int, delta: int) -> None:
        rules = [dict(r) for r in self.ctx.settings.get("rules")]
        j = index + delta
        if 0 <= index < len(rules) and 0 <= j < len(rules):
            rules[index], rules[j] = rules[j], rules[index]
            self.ctx.settings.update(rules=rules)

    def rebuild(self) -> None:
        """Recreate the rule rows from settings."""
        for row in self.rows:
            row.setParent(None)  # type: ignore[call-overload]
            row.deleteLater()
        self.rows = []
        raw = list(self.ctx.settings.get("rules"))
        valid = {(r.exe, r.trigger) for r in rules_from_settings(raw)}
        engine = self.ctx.engine
        for i, item in enumerate(raw):
            exe = normalize_exe(str(item.get("exe", "")))
            trigger = str(item.get("trigger", "running"))
            mode_key = str(item.get("mode", ""))
            mode = engine.mode(mode_key)
            row = ListRow(56, separator=i < len(raw) - 1, clickable=False, padding=(4, 8))
            tile = ModeTile(32)
            tile.set_mode(mode)
            row.add_leading(tile)
            row.set_title(exe or "(invalid)", "label")
            if mode is None:
                row.set_subtitle("This mode no longer exists. Pick another one.")
            elif (exe, trigger) not in valid:
                row.set_subtitle("This rule is invalid and is ignored.")
            else:
                row.set_subtitle(f"{mode.name} {TRIGGER_LABELS.get(trigger, trigger)}")
            mode_sel = Select(self._mode_options(), mode_key if mode else None, min_width=140)
            mode_sel.valueChanged.connect(lambda v, k=i: self._update(k, mode=v))
            trig_sel = Select([(t, TRIGGER_LABELS[t]) for t in TRIGGERS], trigger, min_width=170)
            trig_sel.valueChanged.connect(lambda v, k=i: self._update(k, trigger=v))
            toggle = Toggle(bool(item.get("enabled", True)), accessible_name=f"Rule for {exe} enabled")
            toggle.clicked.connect(lambda _c=False, k=i, t=toggle: self._update(k, enabled=t.isChecked()))
            up = IconButton("chevron_up", "Higher priority", 28)
            up.setEnabled(i > 0)
            up.clicked.connect(lambda _c=False, k=i: self._move(k, -1))
            down = IconButton("chevron_down", "Lower priority", 28)
            down.setEnabled(i < len(raw) - 1)
            down.clicked.connect(lambda _c=False, k=i: self._move(k, 1))
            delete = IconButton("trash", f"Remove the rule for {exe}", 28)
            delete.clicked.connect(lambda _c=False, k=i: self._remove(k))
            for w in (mode_sel, trig_sel, toggle, up, down, delete):
                row.add_trailing(w)
            self.list.addWidget(row)
            self.rows.append(row)
        self.empty.setVisible(not raw)
        self.list_host.setVisible(bool(raw))

    def _update_status(self) -> None:
        engine = self.ctx.engine
        match = engine.override
        if match is not None and not engine.paused:
            mode = engine.mode(match.mode)
            name = mode.name if mode else match.mode
            if match.trigger == "game":
                self.status.set_icon("gamepad")
                self.status.set_text(f"Game detected: {match.title or match.exe}. {name} is in charge until it closes.")
            else:
                self.status.set_icon("rules")
                self.status.set_text(f"A rule is active now: {name}, because {match.reason}.")
            self.status.setVisible(True)
        else:
            self.status.setVisible(False)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(1000, 800)
