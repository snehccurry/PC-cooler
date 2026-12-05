"""PC Cooler: keep your laptop cool and quiet, with performance on tap.

PC Cooler owns one Windows power plan ("PC Cooler", a copy of Balanced) and tunes its processor
settings (maximum/minimum processor state, turbo boost, cooling policy and energy-performance
preference) for the mode you pick: Arctic, Focus, Glide, Turbo, Auto or your own. Your original
plan is restored when you quit.
"""

from __future__ import annotations

__version__ = "2.1.0"
APP_NAME = "PC Cooler"
#: Windows AppUserModelID and the single-instance / data-folder identity.
APP_ID = "snehccurry.PCCooler"

__all__ = ["__version__", "APP_NAME", "APP_ID"]
