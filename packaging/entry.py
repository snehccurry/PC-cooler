"""PyInstaller entry point for ``pc_cooler.spec`` — runs PC Cooler from the frozen bundle.

It lives outside the package on purpose: PyInstaller puts the entry script's folder on its
module search path, and ``pc_cooler/`` holds modules named ``platform``, ``log`` and ``paths``
that would then shadow the standard library's during the build's import analysis.
"""

from __future__ import annotations

from pc_cooler.app import main

if __name__ == "__main__":
    raise SystemExit(main())
