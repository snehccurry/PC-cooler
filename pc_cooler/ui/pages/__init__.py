"""Main-window pages: Dashboard, Modes, Rules, Insights and Settings."""

from __future__ import annotations

#: (key, label, icon, shortcut) in sidebar order.
PAGES: tuple[tuple[str, str, str, str], ...] = (
    ("dashboard", "Dashboard", "gauge", "Ctrl+1"),
    ("modes", "Modes", "snowflake", "Ctrl+2"),
    ("rules", "App rules", "rules", "Ctrl+3"),
    ("insights", "Insights", "chart", "Ctrl+4"),
    ("settings", "Settings", "settings", "Ctrl+,"),
)
PAGE_KEYS: tuple[str, ...] = tuple(p[0] for p in PAGES)

__all__ = ["PAGES", "PAGE_KEYS"]
