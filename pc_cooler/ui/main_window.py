"""MainWindow: sidebar + page stack, in-window sheets and toasts, shortcuts, close-to-tray.

Pages are built on first use (the Dashboard at startup). Closing the window hides it to the tray
when a tray is available and *Close to tray* is on; *Quit* (tray, Ctrl+Q) shuts PC Cooler down,
which restores your original power plan.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QCloseEvent, QKeySequence, QResizeEvent, QShortcut
from PySide6.QtWidgets import QApplication, QHBoxLayout, QMainWindow, QStackedWidget, QWidget

from pc_cooler import APP_NAME
from pc_cooler.ui.pages import PAGE_KEYS
from pc_cooler.ui.sidebar import COLLAPSE_BELOW, Sidebar
from pc_cooler.ui.widgets.sheet import SheetContent, SheetHost
from pc_cooler.ui.widgets.toast import ToastHost

if TYPE_CHECKING:
    from pc_cooler.context import AppContext

__all__ = ["MainWindow", "DEFAULT_SIZE", "MINIMUM_SIZE"]

log = logging.getLogger(__name__)

DEFAULT_SIZE = QSize(1180, 780)
MINIMUM_SIZE = QSize(900, 620)


def _build(ctx: AppContext, key: str) -> QWidget:
    # Literal imports so PyInstaller's analysis sees every page.
    if key == "dashboard":
        from pc_cooler.ui.pages.dashboard_page import DashboardPage

        return DashboardPage(ctx)
    if key == "modes":
        from pc_cooler.ui.pages.modes_page import ModesPage

        return ModesPage(ctx)
    if key == "rules":
        from pc_cooler.ui.pages.rules_page import RulesPage

        return RulesPage(ctx)
    if key == "insights":
        from pc_cooler.ui.pages.insights_page import InsightsPage

        return InsightsPage(ctx)
    from pc_cooler.ui.pages.settings_page import SettingsPage

    return SettingsPage(ctx)


class MainWindow(QMainWindow):
    """The PC Cooler window."""

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._quitting = False
        self.on_quit: Callable[[], None] | None = None
        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(MINIMUM_SIZE)
        self.resize(DEFAULT_SIZE)
        central = QWidget(self)
        lay = QHBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.sidebar = Sidebar(ctx, central)
        self.sidebar.navigate.connect(self.show_page)
        lay.addWidget(self.sidebar)
        self.stack = QStackedWidget(central)
        lay.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        self._pages: dict[str, QWidget] = {}
        self.sheets = SheetHost(central)
        self.toasts = ToastHost(self, self.stack)
        self._install_shortcuts()
        self.show_page("dashboard")

    # ------------------------------------------------------------------ pages
    def page(self, key: str) -> QWidget:
        """The page *key* (built on first use)."""
        if key not in PAGE_KEYS:
            raise KeyError(key)
        page = self._pages.get(key)
        if page is None:
            page = _build(self.ctx, key)
            self._pages[key] = page
            self.stack.addWidget(page)
        return page

    def is_built(self, key: str) -> bool:
        """True once page *key* exists."""
        return key in self._pages

    def show_page(self, key: str) -> None:
        """Switch to page *key*."""
        page = self.page(key)
        self.stack.setCurrentWidget(page)
        self.sidebar.set_current(key)
        on_shown = getattr(page, "on_shown", None)
        if callable(on_shown):
            on_shown()

    def current_page(self) -> str:
        """Key of the visible page."""
        current = self.stack.currentWidget()
        return next((k for k, w in self._pages.items() if w is current), "dashboard")

    # ------------------------------------------------------------------ sheets & toasts
    def show_sheet(self, content: SheetContent) -> None:
        """Present an in-window sheet."""
        self.sheets.show_sheet(content)

    def has_sheet(self) -> bool:
        """True while a sheet is open."""
        return self.sheets.has_sheet()

    def show_toast(self, text: str, kind: str = "info", action_text: str | None = None,
                   on_action: Callable[[], object] | None = None, duration_ms: int = 4000) -> int:
        """An in-window toast."""
        return self.toasts.show(text, kind, action_text, on_action, duration_ms)

    # ------------------------------------------------------------------ visibility
    def show_main(self, page: str | None = None, *, activate: bool = True) -> None:
        """Show (restore) the window, optionally on *page*."""
        if page is not None:
            self.show_page(page)
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        if activate:
            self.raise_()
            self.activateWindow()

    def hide_main(self) -> None:
        """Hide to the tray."""
        self.hide()

    def quit_app(self) -> None:
        """Quit PC Cooler (restores the original plan through the app's shutdown)."""
        self._quitting = True
        if self.on_quit is not None:
            self.on_quit()
        else:
            QApplication.quit()

    @property
    def quitting(self) -> bool:
        """True once quitting started."""
        return self._quitting

    # ------------------------------------------------------------------ shortcuts
    def _install_shortcuts(self) -> None:
        def add(seq: str | QKeySequence.StandardKey, slot: Callable[[], object]) -> None:
            sc = QShortcut(QKeySequence(seq), self)
            sc.setContext(Qt.ShortcutContext.WindowShortcut)
            sc.activated.connect(slot)

        for i, key in enumerate(PAGE_KEYS[:4], start=1):
            add(f"Ctrl+{i}", lambda k=key: self.show_page(k))
        add("Ctrl+,", lambda: self.show_page("settings"))
        add("Ctrl+5", lambda: self.show_page("settings"))
        add("Ctrl+Q", self.quit_app)

    # ------------------------------------------------------------------ events
    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.sidebar.set_collapsed(self.width() < COLLAPSE_BELOW, animate=self.isVisible())
        self.sheets.setGeometry(self.centralWidget().rect())

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self._quitting:
            event.accept()
            return
        if self.ctx.tray_available and self.ctx.settings.get("close_to_tray"):
            event.ignore()
            self.hide()
            return
        event.ignore()
        self.quit_app()
