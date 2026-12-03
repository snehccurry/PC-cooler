# Changelog

All notable changes to PC Cooler are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [2.0.0] — 2026-12-03

PC Cooler 2.0 is a complete rebuild. The original script switched between hand-made power plans
whenever the mouse moved. 2.0 keeps that idea as the **Auto** mode and builds a full desktop app
around it: named modes, soft switching, global hotkeys, app rules, a dedicated power plan that is
always given back, and local insights. It is written in Qt 6 (PySide6), and CI produces a
Windows build.

### Added

- **A desktop app** with a Dashboard, Modes, App rules, Insights and Settings, light and dark
  themes, and a tray icon with a mode menu. A single instance runs at a time: a second launch
  shows the window or forwards its command.
- **Five named modes:**
  - **Arctic**: CPU limit 55 %, turbo boost off, passive cooling. The coolest and quietest.
  - **Focus**: CPU limit 85 %, efficient boost, passive cooling. For work.
  - **Glide**: new. The CPU limit follows the load between 50 % and 100 %.
  - **Turbo**: 100 %, aggressive boost, active cooling. For games.
  - **Auto**: the original engine, improved. Full speed while you're active, cool a few seconds
    after you stop.
- **Custom modes.** Create, duplicate, edit and delete them, with undo for deletes. Each has a
  name, tagline, colour, icon, behavior (fixed / Glide / Auto), limits, boost, cooling policy,
  energy preference, a cap on battery and an optional screen brightness.
- **Soft switching.** Between modes and inside Glide/Auto, the applied CPU limit ramps: about
  25 %/s up and 6 %/s down by default, with *Instant* and *Gentle* options. Glide adds smoothing,
  a dead band and a 6-second reversal dwell, so it never flaps.
- **A dedicated "PC Cooler" power plan**: a copy of Balanced whose processor settings PC Cooler
  tunes, separately for plugged in and on battery. Your original plan comes back on quit, on
  pause, with **Settings → Remove the PC Cooler plan** and with `--restore`. If you pick another
  plan in Windows, PC Cooler steps aside instead of fighting you.
- **Global hotkeys.** Ctrl+Alt+Shift+C cycles the modes and Ctrl+Alt+Shift+1…5 pick one
  directly. All of them can be changed, cleared or added (including for custom modes and
  pause/resume), with conflict detection. A **mode-switch toast** names the new mode.
- **App rules.** A mode follows a program while it runs or while it's in front, with an optional
  mode for full-screen apps. Picking a mode yourself overrides a rule until that app closes.
- **A thermal guard** for Glide and Auto: above 90 °C (adjustable) the limit eases off until the
  reading recovers. It only acts on real readings.
- **Sensors.** CPU load (psutil), the effective clock (Windows performance counters) and a
  temperature from LibreHardwareMonitor, OpenHardwareMonitor or the ACPI thermal zone. The UI
  always names the source. Without one it says *Not available*: temperatures are never made up.
- **Insights**, kept on this PC: time in each mode, cool time, average CPU limit, load and
  temperature for 24 hours, 7 days and 30 days. Also temperature by mode (with an honest note on
  what that comparison means) and the mode-switch history. Export to CSV or JSON.
- **Settings**: switching speed, thermal guard, optional brightness control, the toast,
  restore-on-quit, launch at login, start in the tray, close to the tray, theme, reduce motion,
  history length, clearing the history, and opening the data and logs folders.
- **Command line**: `--mode KEY`, `--cycle`, `--pause`, `--resume`, `--minimized`, `--headless`,
  `--restore`, `--demo` and `--version`.
- Rotating logs, a crash log, recovery from a damaged history database, and a built-in
  `--self-test` that CI runs against the frozen build.
- Tests (pytest + pytest-qt), CI on Windows, a PyInstaller spec and an app icon.

### Changed

- PC Cooler no longer needs power plans named "supercool" or "cool with balanced". It creates and
  manages its own plan and never edits your other plans.
- Switching is gradual instead of jumping between plans every time the mouse moves.

### Removed

- `main.py`, `get_uid.py`, `brightnesscontroller.py` and the `GUI_tests/` prototypes. The app
  replaces them (`python -m pc_cooler`, or `--headless` for a window-less run), and the
  `keyboard` and `screen_brightness_control` dependencies went with them.

[2.0.0]: https://github.com/snehccurry/PC-cooler/releases/tag/v2.0.0
