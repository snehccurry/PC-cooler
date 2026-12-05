"""Share and import plans (see :mod:`pc_cooler.core.plans`).

* :class:`SharePlanSheet` — one mode or everything, as a share code (copy) or a ``.pccplan`` file.
* :class:`ImportPlanSheet` — paste a code or open a file, see exactly what will change, then add
  the modes as new ones or overwrite the matching ones.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QGuiApplication, QPainter, QPaintEvent, QTextOption
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from pc_cooler import __version__, paths
from pc_cooler.core import plans
from pc_cooler.core.modes import Mode, mode_range
from pc_cooler.data.export import write_export
from pc_cooler.ui import desktop, dialogs, fonts, icons, theme
from pc_cooler.ui.widgets import Button, Card, Label, SegmentedControl, SheetContent, TextArea

if TYPE_CHECKING:
    from pc_cooler.context import AppContext

__all__ = ["SharePlanSheet", "ImportPlanSheet", "current_plan_settings"]

log = logging.getLogger(__name__)

_SETTING_KEYS = ("custom_modes", "mode_ranges", "cycle", "rules", "auto_game", "game_mode", "game_list",
                 "game_excludes", "game_fullscreen")
CHANGE_ICONS = {"add": "plus", "replace": "edit", "range": "gauge", "settings": "settings", "skip": "check"}


def current_plan_settings(ctx: AppContext) -> dict[str, Any]:
    """The settings a plan can read or change."""
    return {k: ctx.settings.get(k) for k in _SETTING_KEYS}


#: QSS border + padding of a text area, top and bottom (theme.build_stylesheet: 1 px + 6 px).
_CHROME = 14


def _file_name(name: str) -> str:
    safe = "".join(c if c.isalnum() or c in " -_" else "-" for c in name).strip() or "plan"
    return f"{safe}{plans.FILE_SUFFIX}"


class _CodeBox(TextArea):
    def __init__(self, placeholder: str = "", lines: int = 4, read_only: bool = False) -> None:
        super().__init__(placeholder, lines)
        self.setFont(fonts.font(12.5, 500, tabular=True))
        self.setReadOnly(read_only)
        self.setLineWrapMode(TextArea.LineWrapMode.WidgetWidth)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAnywhere)
        self._lines = lines
        self._apply_height()

    def _apply_height(self) -> None:
        """Exactly ``lines`` whole lines. The wrapped next line would show through the bottom document
        margin, so only the top margin is counted; the QSS padding still gives the text room below."""
        fm = QFontMetrics(self.font())
        margin = int(self.document().documentMargin())
        self.setFixedHeight(int(fm.lineSpacing() * self._lines + margin + _CHROME))


# =========================================================================== share


class SharePlanSheet(SheetContent):
    """See module docstring."""

    sheet_width = 600

    def __init__(self, ctx: AppContext, mode: Mode | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.mode = mode
        self.set_title("Share a plan",
                       "Send the code in a message, or the file. Whoever imports it sees what changes before anything does.")
        options = []
        if mode is not None:
            options.append(("mode", f"Just {mode.name}"))
        options.append(("all", "All my modes + automatic"))
        self.scope = SegmentedControl(options, options[0][0], equal_width=True)
        self.scope.valueChanged.connect(lambda *_: self.refresh())
        self.body.addWidget(self.scope)
        self.summary = Label("", "body", tone="muted")
        self.summary.setWordWrap(True)
        self.body.addWidget(self.summary)
        head = QHBoxLayout()
        head.addWidget(Label("Share code", "label"))
        head.addStretch(1)
        self.length = Label("", "caption", tone="muted")
        head.addWidget(self.length)
        self.body.addLayout(head)
        self.code_box = _CodeBox(lines=4, read_only=True)
        self.code_box.setAccessibleName("Share code")
        self.body.addWidget(self.code_box)
        note = Label("Plans hold processor settings and program names only. Nothing about you or your PC is in them.",
                     "caption", tone="muted")
        note.setWordWrap(True)
        self.body.addWidget(note)

        self.save_button = Button("Save file…", "secondary", icon="download")
        self.save_button.clicked.connect(self.save_file)
        self.add_footer_button(self.save_button)
        self.copy_button = Button("Copy code", "primary", icon="copy")
        self.copy_button.clicked.connect(self.copy_code)
        self.add_footer_button(self.copy_button, primary=True)
        self.refresh()

    # ------------------------------------------------------------------ API
    def document(self) -> dict[str, Any]:
        """The plan for the current choice."""
        engine = self.ctx.engine
        if self.scope.value() == "mode" and self.mode is not None:
            return plans.mode_plan(engine.mode(self.mode.key) or self.mode, __version__)
        base = {m.key: m for m in (engine.base_mode(k) for k in (x.key for x in engine.modes())) if m is not None}
        settings = current_plan_settings(self.ctx)
        return plans.full_plan(engine.modes(), base, settings, "My PC Cooler setup", __version__)

    def code(self) -> str:
        """The share code shown."""
        return self.code_box.text()

    def refresh(self) -> None:
        """Rebuild the code and the summary."""
        doc = self.document()
        code = plans.to_code(doc)
        self.code_box.set_text(code)
        self.length.setText(f"{len(code)} characters")
        modes = [m["name"] for m in doc["modes"]]
        if doc["kind"] == "mode":
            m = self.ctx.engine.mode(self.mode.key) if self.mode is not None else None
            lo, hi = mode_range(m) if m is not None else (0, 0)
            self.summary.setText(f"{modes[0]}: {m.behavior.capitalize() if m else ''} mode, CPU range {lo}–{hi}%, "
                                 "with its boost, cooling and energy settings.")
        else:
            auto = doc.get("automatic", {})
            parts = [f"{len(modes)} mode{'s' if len(modes) != 1 else ''}" + (f" ({', '.join(modes[:4])})" if modes else "")]
            parts.append("automatic game mode " + ("on" if auto.get("auto_game") else "off")
                         + f", {len(auto.get('game_list', []))} games listed")
            parts.append(f"{len(doc.get('rules', []))} app rules")
            self.summary.setText("Includes " + "; ".join(parts) + ". Built-in modes are only included when you "
                                 "changed their CPU range.")

    def copy_code(self) -> None:
        """Put the code on the clipboard."""
        QGuiApplication.clipboard().setText(self.code())
        self.copy_button.setText("Copied")
        if self.ctx.window is not None:
            self.ctx.window.show_toast("Share code copied. Paste it in a message.", "success")

    def save_file(self, path: str | None = None) -> str | None:
        """Write a ``.pccplan`` file (asks where unless *path* is given)."""
        doc = self.document()
        if path is None:
            default = str(paths.exports_dir() / _file_name(doc["name"] if doc["kind"] == "mode" else "PC Cooler plan"))
            path = dialogs.get_save_path(self.window(), "Save plan", default, "PC Cooler plan (*.pccplan)")
            if not path:
                return None
        target = Path(path)
        if target.suffix.lower() != plans.FILE_SUFFIX:
            target = target.with_suffix(plans.FILE_SUFFIX)
        try:
            write_export(target, plans.to_json(doc))
        except OSError as exc:
            log.exception("Could not save the plan")
            if self.ctx.window is not None:
                self.ctx.window.show_toast(f"Couldn't save the plan: {exc}", "error")
            return None
        log.info("Saved plan %s", target)
        if self.ctx.window is not None:
            self.ctx.window.show_toast(f"Saved {target.name}", "success", "Show", lambda: desktop.open_path(target.parent))
        return str(target)


# =========================================================================== import


class _ChangeRow(QWidget):
    def __init__(self, change: plans.Change, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._kind = change.kind
        lay = QHBoxLayout(self)
        lay.setContentsMargins(30, 2, 0, 2)
        label = Label(change.text, "body")
        label.setWordWrap(True)
        lay.addWidget(label, 1)
        self.setMinimumHeight(26)
        self.label = label

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        pal = theme.palette()
        color = {"add": pal.success, "replace": pal.warning, "range": pal.accent, "settings": pal.accent}.get(
            self._kind, pal.text_muted)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        soft = QColor(color)
        soft.setAlphaF(0.16)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(soft)
        y = (self.height() - 22) / 2
        p.drawRoundedRect(0, int(y), 22, 22, 6, 6)
        pm = icons.pixmap(CHANGE_ICONS.get(self._kind, "dot"), 14, QColor(color), self.devicePixelRatioF())
        p.drawPixmap(4, int(y) + 4, pm)
        p.end()


class ImportPlanSheet(SheetContent):
    """See module docstring."""

    sheet_width = 620
    imported = Signal(list)  # keys of the modes added

    def __init__(self, ctx: AppContext, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.plan: plans.Plan | None = None
        self.result: plans.ImportResult | None = None
        self.set_title("Import a plan", "Paste a share code or open a .pccplan file. Nothing changes until you press Import.")
        self.code_box = _CodeBox("Paste a share code here (it starts with PCC1:)", lines=3)
        self.code_box.textChanged.connect(self._parse)
        self.body.addWidget(self.code_box)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.paste_button = Button("Paste", "secondary", icon="clipboard", size="sm")
        self.paste_button.clicked.connect(self.paste)
        self.open_button = Button("Open file…", "secondary", icon="folder", size="sm")
        self.open_button.clicked.connect(lambda: self.open_file())
        row.addWidget(self.paste_button)
        row.addWidget(self.open_button)
        row.addStretch(1)
        self.body.addLayout(row)
        self.error = Label("", "caption", tone="danger")
        self.error.setWordWrap(True)
        self.error.setVisible(False)
        self.body.addWidget(self.error)

        self.preview = Card("", padding=(16, 12, 16, 12), background="surface_alt", radius=10)
        self.preview.body.setSpacing(6)
        self.preview_title = Label("", "label")
        self.preview.body.addWidget(self.preview_title)
        self.how = SegmentedControl([("new", "Add as new modes"), ("overwrite", "Overwrite matching modes")], "new",
                                    equal_width=True, size="sm")
        self.how.valueChanged.connect(lambda *_: self._refresh_preview())
        self.preview.body.addWidget(self.how)
        self.how_help = Label("", "caption", tone="muted")
        self.how_help.setWordWrap(True)
        self.preview.body.addWidget(self.how_help)
        self.changes_host = QWidget()
        self.changes = QVBoxLayout(self.changes_host)
        self.changes.setContentsMargins(0, 4, 0, 0)
        self.changes.setSpacing(4)
        self.preview.body.addWidget(self.changes_host)
        self.preview.setVisible(False)
        self.body.addWidget(self.preview)

        cancel = Button("Cancel", "secondary")
        cancel.clicked.connect(self.close_sheet)
        self.add_footer_button(cancel)
        self.import_button = Button("Import", "primary", icon="check")
        self.import_button.setEnabled(False)
        self.import_button.clicked.connect(self.apply)
        self.add_footer_button(self.import_button, primary=True)
        if text:
            self.code_box.set_text(text)

    def initial_focus_widget(self) -> QWidget | None:
        return self.code_box

    # ------------------------------------------------------------------ input
    def paste(self) -> None:
        """Paste the clipboard into the box."""
        self.code_box.set_text(QGuiApplication.clipboard().text())

    def open_file(self, path: str | None = None) -> None:
        """Read a ``.pccplan`` file into the box."""
        if path is None:
            path = dialogs.get_open_path(self.window(), "Open plan", "PC Cooler plan (*.pccplan *.json);;All files (*)",
                                         str(paths.exports_dir()))
            if not path:
                return
        try:
            data = Path(path).read_bytes()[: plans.MAX_TEXT + 1]
        except OSError as exc:
            self._show_error(f"Couldn't open the file: {exc.strerror or exc}")
            return
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            self._show_error("This file isn't a PC Cooler plan (it isn't text).")
            return
        self.code_box.set_text(text)

    def _show_error(self, text: str) -> None:
        self.error.setText(text)
        self.error.setVisible(True)
        self.preview.setVisible(False)
        self.import_button.setEnabled(False)
        self.plan = None

    def _parse(self) -> None:
        text = self.code_box.text()
        if not text.strip():
            self.error.setVisible(False)
            self.preview.setVisible(False)
            self.import_button.setEnabled(False)
            self.plan = None
            return
        try:
            self.plan = plans.parse_plan(text)
        except plans.PlanError as exc:
            self._show_error(str(exc))
            return
        self.error.setVisible(False)
        self._refresh_preview()

    # ------------------------------------------------------------------ preview
    def _refresh_preview(self) -> None:
        plan = self.plan
        if plan is None:
            return
        engine = self.ctx.engine
        current = {m.key: m for m in engine.modes()}
        how = self.how.value()
        self.result = plans.plan_changes(plan, how, current_plan_settings(self.ctx), current)
        n = len(plan.modes)
        what = f"{n} mode{'s' if n != 1 else ''}" if n else "settings"
        self.preview_title.setText(f"“{plan.name}”: {what}" + (" + automatic game mode" if plan.automatic else ""))
        self.how_help.setText(
            "Every mode in the plan is added next to yours; nothing of yours is replaced."
            if how == "new" else
            "Modes with the same name tag are replaced, built-in modes get the plan's CPU range, and the automatic "
            "game settings and app rules are replaced too.")
        while self.changes.count():
            item = self.changes.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)  # type: ignore[call-overload]
                w.deleteLater()
        for change in self.result.changes:
            self.changes.addWidget(_ChangeRow(change))
        self.preview.setVisible(True)
        self.import_button.setEnabled(bool(self.result.updates))
        self.import_button.setText("Import" if self.result.updates else "Nothing to import")

    def change_texts(self) -> list[str]:
        """The preview lines (tests, screenshots)."""
        return [c.text for c in self.result.changes] if self.result is not None else []

    def apply(self) -> bool:
        """Write the changes; closes the sheet."""
        if self.plan is None or self.result is None or not self.result.updates:
            return False
        self.ctx.settings.update(**self.result.updates)
        added = list(self.result.added_keys)
        log.info("Imported plan %r (%s): %d change(s)", self.plan.name, self.how.value(), len(self.result.changes))
        if self.ctx.rules is not None:
            self.ctx.rules.check()
        if self.ctx.window is not None:
            self.ctx.window.show_toast(f"Imported “{self.plan.name}”", "success")
        self.imported.emit(added)
        self.close_sheet()
        return True
