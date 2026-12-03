"""OS integration (Windows first). Every module here is guarded: on other platforms, or when a
call fails, functions return ``None``/``False`` instead of raising. Nothing here changes system
settings except :class:`pc_cooler.platform.powercfg.PowercfgBackend`, the registry entry of
:mod:`pc_cooler.platform.autostart` and the screen brightness in
:mod:`pc_cooler.platform.brightness` — all three only on explicit user action and all three
replaced by fakes in tests."""

from __future__ import annotations

import sys

IS_WINDOWS = sys.platform == "win32"

__all__ = ["IS_WINDOWS"]
