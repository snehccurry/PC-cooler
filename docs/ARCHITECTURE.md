# PC Cooler architecture

This guide explains how PC Cooler 2.0 is built. It covers the layers, the governor that makes
switching soft, how the power plan is managed safely, the data model, the tests and the
packaging. For using the app, see the [README](../README.md).

PC Cooler is a single-process PySide6 (Qt Widgets) desktop app for Python ≥ 3.10. It needs
`PySide6-Essentials`, `psutil` and (on Windows) `pywin32`. It is built for Windows. On other
systems it runs only with simulated backends (demo, tests, screenshots).

## Ground rules

- **Power settings go through one interface.** Everything that changes Windows' power settings
  goes through `platform/powercfg.py`'s `PowerBackend`. `PowercfgBackend` runs `powercfg.exe`,
  and `FakePowerBackend` keeps plans in memory and records every command. Tests, screenshots,
  `--demo` and `PCCOOLER_FAKE_POWER=1` always use the fake. The test suite also fails any test
  that would run a mutating `powercfg` command (`tests/conftest.py`).
- **Only PC Cooler's own plan is edited.** The app duplicates Balanced into a plan named
  "PC Cooler" and only writes processor settings of that plan. It never edits your other plans.
- **The user's plan always comes back.** It comes back on quit (when *restore on exit* is on,
  the default), on pause, with *Remove the PC Cooler plan*, and with `--restore`.
- **Temperatures are never estimated.** A missing reading is `None` everywhere: in the governor,
  the database, the charts and the exports.
- **Pure logic is Qt-free.** `core/` has no Qt and no Windows calls. It is unit-tested with
  plain values and a `FakeClock`.
- **Slow calls stay off the UI thread.** `powercfg` runs on a one-thread executor
  (`PowerService`), and temperature reads run on another (`TemperatureMonitor`). Everything else
  is driven by `QTimer`s on the main thread.
- `from __future__ import annotations`, type hints and docstrings on public classes.

## Layers

```mermaid
flowchart TB
    app["app.py<br/>composition root · CLI · start/shutdown"]
    ctx["context.py<br/>AppContext"]
    subgraph ui ["ui/"]
        shell["main_window · sidebar · tray"]
        pages["pages/<br/>Dashboard · Modes · App rules · Insights · Settings"]
        overlays["overlays/mode_toast"]
        kit["theme · icons · fonts · widgets/"]
    end
    subgraph services ["services/"]
        engine["engine.py<br/>ModeEngine"]
        power["power.py<br/>PlanManager · PowerService"]
        probe["probe.py<br/>SystemProbe · ScriptedProbe"]
        telemetry["telemetry.py<br/>Recorder"]
        hk["hotkeys.py · rules.py · single_instance.py"]
    end
    subgraph core ["core/ (pure)"]
        governor["governor.py"]
        modes["modes.py"]
        corerest["rules · hotkeys · analytics · clock"]
    end
    subgraph data ["data/"]
        repo["repository.py (SQLite)"]
        settings["settings.py (JSON)"]
        export["export.py"]
    end
    subgraph platform ["platform/ (Windows)"]
        powercfg["powercfg.py"]
        sensors["sensors.py · system.py"]
        plat["hotkeys.py · autostart.py · brightness.py"]
    end
    app --> ctx
    app --> ui
    ui --> services
    services --> core
    services --> data
    services --> platform
    ui --> core
```

| Package | What lives there |
| --- | --- |
| `core/` | `modes.py` (`CpuProfile`, `Mode`, the five built-ins, (de)serialization), `governor.py` (controllers, thermal guard, ramp, write throttling), `rules.py`, `hotkeys.py` (parsing, conflicts), `analytics.py` (summaries, buckets, temperatures by mode), `clock.py`, `timefmt.py`. |
| `data/` | `settings.py` (validated `settings.json`, debounced saves), `repository.py` (SQLite in WAL mode: minute rows, mode switches, mode labels; it quarantines a damaged file), `export.py` (CSV/JSON). |
| `platform/` | `powercfg.py` (real and fake backends, output parsing), `sensors.py` (load, PDH frequency, temperature sources), `system.py` (idle time, foreground/full-screen window, AC power), `hotkeys.py` (`RegisterHotKey` plus a native event filter, and a fake), `autostart.py` (HKCU Run key, and an in-memory store), `brightness.py` (WMI, and a fake). |
| `services/` | `engine.py` (the 1-second loop), `power.py` (plan setup/apply/restore/remove), `probe.py` (one `Sample` per tick), `telemetry.py` (minute aggregation and the live buffer), `hotkeys.py`, `rules.py`, `single_instance.py`. |
| `ui/` | The window, sidebar, tray, five pages, the mode editor sheet, the mode-switch toast and a widget kit shared with Madhura (theme, cards, charts, gauges, sheets, toasts). |

`app.create_context()` builds everything. `fake=True` (from `--demo`, `PCCOOLER_FAKE_POWER`, or
when not on Windows) swaps in `FakePowerBackend`, `ScriptedProbe`, `MemoryRunKey`,
`FakeBrightness` and `FakeHotkeyBackend`.

## The engine loop

`ModeEngine.tick()` runs once a second:

1. `probe.sample(t)` → load, effective clock, idle seconds, foreground app, full-screen, AC power
   and the latest temperature reading (or `None`).
2. `governor.tick(Signals(...))` → a `Decision`: what to write now (if anything), where the ramp
   is, where it's heading, the level and a short reason ("Load 34%", "Hot (93°C) · easing off").
3. If the decision carries a write and control isn't paused, `PowerService.apply(ac, dc)` queues
   it. Pending writes are coalesced, so only the newest values reach `powercfg`.
4. Every 30 s, `check_external()` asks whether another plan became active. If one did, the status
   turns `external` and the engine pauses itself instead of fighting the user.
5. `Recorder.add(...)` updates the current minute and the 10-minute live buffer.

The **effective mode** is the rule override (from `RulesService`, every 3 s) if there is one,
otherwise the user's mode. When the user picks a mode while a rule is active, that rule is
suppressed until it stops matching, so the user's choice wins until the app closes.

## Soft switching: the governor

All of this lives in `core/governor.py` and is pure.

```mermaid
flowchart LR
    S["Signals<br/>load · idle · full-screen · temp"] --> C["Level controller<br/>Glide / Auto / Fixed"]
    C --> T["Thermal guard<br/>cap ≤ 1 while hot"]
    T --> P["mode.profile_at(level)<br/>AC and battery"]
    P --> R["ProfileRamp<br/>≤ 25 %/s up · ≤ 6 %/s down"]
    R --> W["Write throttle<br/>≥ 3 % step · ≥ 2 s apart"]
    W --> PC["powercfg"]
```

- **A mode is two `CpuProfile`s**, `low` (coolest) and `high` (fastest). Each holds the maximum
  and minimum processor state, turbo boost mode, system cooling policy and energy-performance
  preference. Fixed modes use only `high`. Adaptive modes blend between the two by a *level*
  from 0 to 1: numbers are interpolated, and boost and cooling switch at level 0.5. On battery
  the limit is additionally capped at `battery_max`.
- **Glide** (`GlideController`):
  - The load goes through an asymmetric moving average. The attack is 0.6/s, so rises are
    followed within a second or two. The release is 0.12/s, so falls take about 10 s.
  - Load between 12 % and 65 % maps linearly to the level, in steps of 0.05. A full-screen app
    keeps the level at 0.7 or more.
  - The target only moves when the change is bigger than a 0.08 dead band. It can't reverse
    direction within 6 s of the last change. Bursty load therefore never makes it flap.
- **Auto** (`AutoController`): the level is 1 while there was input in the last 3 s, a
  full-screen app is in front, or the smoothed load is ≥ 60 %. It drops to 0 after 6 s without
  any of those. This is the original PC Cooler idea, without switching plans.
- **The thermal guard** (adaptive modes only) caps the level while a *real* reading is at or
  above the limit (90 °C by default). The cap falls 0.05 per second. It rises again once the
  reading is 5 °C below the limit. Without a reading it does nothing.
- **`ProfileRamp`** moves the applied numbers toward the target at limited rates. The *Smooth*
  preset is 25 %/s up and 6 %/s down; *Gentle* is 12 and 3; *Instant* is unlimited. Discrete
  settings that add performance (boost on, active cooling) switch at once. Settings that remove
  performance wait until the limit is within 3 % of its target, so you never lose boost while
  the limit is still high. Switching modes keeps the ramp where it is, which makes mode changes
  soft too.
- **The write throttle** emits a profile only when it moved by ≥ 3 % (or the energy preference
  by ≥ 10). Writes are at least 2 s apart, except when the ramp reaches its target, which is
  always written exactly. A typical mode switch is 3–6 `powercfg` writes, not one per second.

## The power plan

`services/power.py` → `PlanManager` (synchronous, unit-tested on the fake) and `PowerService`
(the same calls on a worker thread, reported through signals).

| Operation | What happens |
| --- | --- |
| `setup()` | Looks for a remembered plan, then for a leftover plan named "PC Cooler". Otherwise it runs `powercfg /duplicatescheme` on Balanced and `/changename`. It remembers the active plan as the *original* unless that is ours (after a crash, the original from `settings.json` is kept). It queries each processor setting with `/qh` to learn what this PC supports, then runs `/setactive` on our plan. |
| `apply(ac, dc)` | Sends `/setacvalueindex` and `/setdcvalueindex` only for values that changed and are supported, then `/setactive` on our plan again so Windows applies them. A setting that fails once is treated as unsupported. |
| `restore()` | Activates the original plan (Balanced if it was deleted). It does nothing when the user already picked another plan. |
| `remove()` | Restores, then runs `/delete` on our plan. |
| `external_change()` | The active plan's GUID when it isn't ours. |

The settings used are in `SUB_PROCESSOR`: `PROCTHROTTLEMAX`, `PROCTHROTTLEMIN`, `PERFBOOSTMODE`,
`SYSCOOLPOL` and `PERFEPP`. They are addressed by GUID, because hidden settings' aliases aren't
accepted everywhere.

## Data

- `settings.json` holds preferences, custom modes, the cycle order, hotkeys, app rules and the
  plan bookkeeping (`plan_guid`, `original_plan_guid`). Every key is validated on load and on
  update. Unknown or invalid values fall back to defaults, and new hotkey actions get their
  default bindings.
- `pc_cooler.db` (SQLite, WAL):
  - `minutes`: one row per minute and mode, with seconds, cool seconds, average CPU limit,
    average and peak load, average clock, average and peak temperature (NULL without a reading)
    and AC/battery. Partial minutes from the same mode are merged with time-weighted averages.
  - `switches`: the time, from, to and reason (hotkey, tray, app, rule, rule-ended, paused,
    resumed, plan changed in Windows, …).
  - `mode_labels`: names and colours, so history stays readable after a custom mode is deleted.
- History older than *Keep history for* (90 days by default) is pruned at start and every 6 h.
- "Cool time" is time when the applied profile held the CPU back (a limit below 100 % or boost
  off). It describes what PC Cooler did, not a measured temperature.

Everything lives in `%LOCALAPPDATA%\PC Cooler` (or `PCCOOLER_DATA_DIR`): `settings.json`,
`pc_cooler.db`, `logs\pc_cooler.log` (1 MB × 4, rotating), `logs\crash.log` and `exports\`.

## Hotkeys

`platform/hotkeys.py` calls `RegisterHotKey` with `MOD_NOREPEAT` and no window: `WM_HOTKEY`
arrives on the GUI thread's message queue, and a `QAbstractNativeEventFilter` picks it up.
`HotkeyService` re-registers everything whenever the bindings, the on/off switch or the custom
modes change. It reports per action whether the binding is invalid, conflicts with another
action, or is taken by another app. Everything is unregistered on quit. The test suite never
registers a real hotkey. It drives the native filter by posting a `WM_HOTKEY` to its own thread.

## Tests

`pytest` + `pytest-qt`, offscreen. `tests/conftest.py` forces `QT_QPA_PLATFORM=offscreen`,
`PCCOOLER_FAKE_POWER=1` and a fresh data folder per test. It replaces the shell opener, fails any
mutating `powercfg` call and cleans up leftover windows after every test.

| File | Covers |
| --- | --- |
| `test_modes.py` | Profiles, blending, battery caps, validation, round trips, custom keys. |
| `test_governor.py` | Glide/Auto controllers, dead band and no-flap dwell, thermal guard, ramps, write throttling. |
| `test_core_misc.py` | Hotkey parsing and conflicts, app-rule matching, analytics. |
| `test_power.py` | `powercfg` parsing, the real backend with an injected runner, the fake, `PlanManager`, `PowerService`. |
| `test_data.py` | Settings, the repository (merge, prune, corrupt-file recovery), exports, the demo seeder. |
| `test_services.py` | The engine end to end on fakes, the recorder, hotkeys (including the native filter), rules, autostart, temperature sources. |
| `test_app_ui.py` | App wiring and commands, every page, the mode editor, rules, exports, hotkey settings, tray, toast, self-test completeness. |

## Screenshots and demo data

`tools/seed_demo.py` writes 35 days of **simulated** history: weekday work in Focus and Glide,
evening games in Turbo (partly through an app rule), and reading in Arctic. It is deterministic
for a seed. `tools/screenshots.py` builds the app on fake backends with a `FakeClock` and that
history. It simulates the last 10 minutes of engine ticks and renders every PNG with
`QWidget.grab()` at 2× scale, without touching the real screen. `tools/make_assets.py` renders
the icon.

## Packaging

`pc_cooler.spec` builds a one-folder, windowed `dist/PCCooler/PCCooler.exe` with the icon and a
version resource. Its entry point (`packaging/entry.py`) lives outside the package because
`pc_cooler/platform` would otherwise shadow the standard library's `platform` during analysis.
`PCCooler.exe --self-test [REPORT]` runs the whole app headless on fake backends and a throwaway
data folder. CI runs it on every build.
