"""Opening folders and files with the Windows shell.

Everything goes through :data:`opener` so tests (and screenshots) can replace it and nothing
ever pops up an Explorer window during a test run.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

__all__ = ["open_path", "open_url", "set_opener", "opener"]

log = logging.getLogger(__name__)


def _default_opener(target: Path | str) -> bool:
    url = QUrl(target) if isinstance(target, str) else QUrl.fromLocalFile(str(target))
    return bool(QDesktopServices.openUrl(url))


#: The function that actually opens a path (replaceable).
opener: Callable[[Path | str], bool] = _default_opener


def set_opener(fn: Callable[[Path | str], bool] | None) -> None:
    """Replace the opener (None restores the default)."""
    global opener
    opener = fn or _default_opener


def open_path(path: Path | str) -> bool:
    """Open *path* (a folder opens in Explorer). Returns False when that failed."""
    p = Path(path)
    try:
        ok = opener(p)
    except OSError:
        log.exception("Could not open %s", p)
        return False
    if not ok:
        log.warning("Could not open %s", p)
    return ok


def open_url(url: str) -> bool:
    """Open a web *url* in the default browser."""
    try:
        return bool(opener(url))
    except OSError:
        log.exception("Could not open %s", url)
        return False
