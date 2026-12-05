<div align="center">

<img src="pc_cooler/assets/icon.png" width="96" height="96" alt="PC Cooler logo: a white snowflake on a deep-blue rounded square">

<h1>PC Cooler</h1>

<p><strong>Cool and quiet when you don't need the power. Full speed when you do.</strong></p>

<p>A Windows app that keeps your laptop cooler by tuning its processor power settings:<br>
pick a mode, switch with a hotkey, and let Glide follow the load for you.</p>

<p>
<a href="https://github.com/snehccurry/PC-cooler/actions/workflows/ci.yml"><img src="https://github.com/snehccurry/PC-cooler/actions/workflows/ci.yml/badge.svg" alt="CI status"></a>
<a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-5CC8FF" alt="MIT License"></a>
</p>

<p>
<a href="https://github.com/snehccurry/PC-cooler/releases/latest"><strong>Download for Windows</strong></a> ·
<a href="#the-modes">Modes</a> ·
<a href="#how-glide-works">How Glide works</a> ·
<a href="#automatic-game-mode">Automatic game mode</a> ·
<a href="#sharing-plans">Sharing plans</a> ·
<a href="#hotkeys">Hotkeys</a> ·
<a href="#safety">Safety</a> ·
<a href="CHANGELOG.md">Changelog</a>
</p>

<img src="docs/mockups/01-hero.webp" width="900" alt="PC Cooler on a laptop: the Dashboard in Glide mode with the CPU limit at 50%, gauges and a ten-minute chart, and the tray menu beside it">

<sub>Screenshots show simulated data, not measurements of a real PC.</sub>

</div>

## What you get

- **A cooler, quieter laptop for everyday work.** Arctic and Focus hold the processor back while you browse, write, study or sit in calls, so the fans can stay quiet.
- **Full speed the moment you need it.** One global hotkey switches modes from anywhere, even mid-game. Automatic game mode switches to Turbo while you play and gives your own mode back when the game closes.
- **No sudden jolts.** Glide follows the CPU load and moves the limit in small steps: fast up, slow down.
- **Your own power plan, untouched.** PC Cooler works in its own plan and gives yours back when you pause or quit.
- **A clear record of what it did.** Time in each mode, cool time and temperatures, kept on your PC.

## Why PC Cooler

Most of the time a laptop doesn't need its full turbo clock. Browsing, writing, calls and video
run just as well with the processor held back a little, and the fans stay quiet. Windows makes
that hard to do quickly: the settings that matter (maximum processor state, turbo boost mode,
cooling policy) are hidden inside power plans.

PC Cooler gives them names. **Arctic** for silence, **Focus** for work, **Turbo** for games,
**Glide** for "decide for me", and **Auto**, the original PC Cooler engine. Switch with one
hotkey from anywhere, even mid-game, and PC Cooler moves the limits **gradually**, so the
change is smooth instead of a jolt.

- **Your power plan is never touched.** PC Cooler works in its own plan, and yours comes back when you quit or pause.
- **No made-up numbers.** A temperature is shown only when it can be trusted, labelled *CPU package* or *Thermal zone* so you know what it measures.
- **Everything stays on your PC.** No account, no cloud, no telemetry.

PC Cooler 2.0 is a complete rebuild of the original script. See [what changed](CHANGELOG.md).

## Screenshots

Framed mockups of the real app, rendered from the screenshots in [`docs/screenshots/`](docs/screenshots). They show simulated data, not measurements of a real PC.

<p>
<img src="docs/mockups/02-modes.webp" width="49%" alt="The Modes page with Arctic, Focus, Glide, Turbo, Auto and a custom Library mode, and the Arctic mode-switch toast">
<img src="docs/mockups/03-glide.webp" width="49%" alt="The Glide detail card: the CPU limit rises from 50% to 100% as load grows, with the Glide toast">
<img src="docs/mockups/04-mode-editor-and-hotkeys.webp" width="49%" alt="The mode editor for a custom mode, and Settings, Hotkeys with one global hotkey per action">
<img src="docs/mockups/05-app-rules.webp" width="49%" alt="The App rules page with rules for steam.exe, obs64.exe, kindle.exe and blender.exe, and the Turbo toast for steam.exe">
<img src="docs/mockups/06-insights.webp" width="49%" alt="The Insights page in light and dark: live gauges, cool time, average CPU limit and temperature, and time in each mode">
<img src="docs/mockups/07-cpu-range.webp" width="49%" alt="The CPU range slider for Turbo in dark and light: Min 35% and Max 90%, with Reset to default">
<img src="docs/mockups/08-automatic-game-mode.webp" width="49%" alt="Automatic game mode: ELDEN RING detected and Turbo in charge, on the App rules page and the Dashboard">
<img src="docs/mockups/09-share-plans.webp" width="49%" alt="The Share a plan sheet with a PCC1 share code, and the Import a plan sheet previewing every change">
</p>

Regenerate them with `node tools/mockups/generate.mjs` after `python tools/screenshots.py` (see [Development](#development)).

## The modes

<img src="docs/screenshots/modes-dark.png" width="900" alt="The Modes page: cards for Arctic, Focus, Glide (active), Turbo, Auto and a custom mode called Library, each with its CPU limit range and hotkey, above the Glide detail card">

| Mode | CPU limit (plugged in) | Turbo boost | Cooling policy | On battery | Best for |
| --- | --- | --- | --- | --- | --- |
| ❄ **Arctic** | 55 % | Off | Passive | at most 45 % | Reading, browsing, video, downloads, battery life |
| ◎ **Focus** | 85 % | Efficient | Passive | at most 70 % | Office apps, coding, meetings, studying |
| ∿ **Glide** | 50 → 100 %, follows the load | Off → On | Passive → Active | at most 85 % | Everyday work with bursts of heavy tasks |
| ⚡ **Turbo** | 100 % | Aggressive | Active | no extra cap | Games, rendering, compiling, exports |
| ↻ **Auto** | 50 → 100 %, follows you | Off → On | Passive → Active | at most 90 % | Hands-off cooling that follows what you're doing |

- **Fixed modes** (Arctic, Focus, Turbo) apply the same settings all the time.
- **Glide** adapts to the **CPU load**: see [How Glide works](#how-glide-works).
- **Auto** adapts to **you**. It runs at full speed while you use the mouse or keyboard (within
  the last 3 seconds), while a full-screen app is in front, or while the CPU is busy (60 %+). It
  eases back down to cool 6 seconds after all of those stop. This is the original PC Cooler idea,
  now done gradually inside one plan instead of by flipping between plans.
- PC Cooler also sets the **minimum processor state** and the **energy-performance preference**
  (how eagerly the CPU clocks up) for every mode.

### Your own modes

<img src="docs/screenshots/mode-editor-dark.png" width="900" alt="The mode editor for a custom Glide mode named Library: name, tagline, colour and icon pickers, behavior, CPU limit sliders, minimum state, battery cap, energy preference, turbo boost and cooling policy">

Create a mode from scratch or **duplicate** a built-in one, then edit everything:

- name, tagline, colour and icon;
- behavior (fixed, Glide or Auto);
- the fastest and coolest CPU limits, the minimum state and the cap on battery;
- turbo boost, cooling policy and energy preference;
- whether it's in the hotkey cycle;
- an optional screen brightness.

Custom modes work everywhere: in hotkeys, in the tray and in app rules. Deleting one can be undone.

### CPU range for every mode

<img src="docs/screenshots/mode-range-dark.png" width="900" alt="The Turbo detail card with its CPU range slider set to Min 35% and Max 90%, the default 10–100% noted next to Reset to default">

Every mode, built-in ones included, has a **CPU range** slider on the Modes page. Drag the two
handles (or use the arrow keys; Tab moves between them) to set the lowest and highest processor
state Windows may use:

- In **fixed modes** (Arctic, Focus, Turbo) the handles are the **minimum** and **maximum
  processor state**. A lower maximum runs cooler and quieter; a higher minimum keeps the CPU from
  slowing down.
- In **Glide** and **Auto** they are the **coolest** and **fastest** CPU limit the mode moves
  between, from 20 % up.
- The minimum can never pass the maximum: dragging one handle into the other stops there. Steps
  are 1 %, the values show above the handles while you drag, and the change is saved when you let
  go.
- The new range goes through the same soft ramp as a mode switch, so it never jolts.
- **Reset to default** appears once a range differs from the mode's default, and brings it back.
  Ranges are saved per mode and travel with [shared plans](#sharing-plans).

<img src="docs/screenshots/mode-range-light.png" width="900" alt="The same CPU range slider in the light theme">

## How Glide works

<img src="docs/screenshots/glide-detail-dark.png" width="900" alt="The Glide detail card: the CPU limit is 50% below 12% load, rises along a line to 100% at 65% load, with notes on rising fast, easing down slowly and never reversing within 6 seconds">

Glide is a hybrid: it cools while the PC is idle and gives the processor its full speed as soon
as there's real work. Every second:

```mermaid
flowchart LR
    L["CPU load<br/>(every second)"] --> S["Smooth it<br/>rises fast · falls slow"]
    S --> M["Map 12–65 % load<br/>to a 50–100 % limit"]
    M --> H{"Changed by more<br/>than the dead band?<br/>Not reversing<br/>within 6 s?"}
    H -- yes --> T["New target"]
    H -- no --> K["Keep the target"]
    T --> R["Ramp the applied limit<br/>≈25 %/s up · ≈6 %/s down"]
    K --> R
    R --> W["Write to the PC Cooler plan<br/>(only meaningful steps)"]
```

1. **Smooth the load.** Rises are followed within a second or two, while drops take about ten
   seconds to count. One idle second in the middle of a compile therefore doesn't throttle it.
2. **Map it to a limit.** Below 12 % load the limit stays at 50 % with boost off and passive
   cooling. At 65 % load or more it gets the full 100 % with boost on. In between it slides
   along the line in 5 % steps. A **full-screen** app keeps it at least 70 % of the way up.
3. **Hysteresis.** Small wobbles inside a dead band are ignored. The direction can't reverse
   within 6 seconds of the last change, so a bursty load never makes the limit flap.
4. **Soft ramp.** The applied limit moves toward the target at a limited speed (*Smooth*,
   the default: about 25 % a second up, 6 % a second down). Boost and active cooling come back
   at once when the limit rises. On the way down they switch off only once the limit has settled.
5. **Thermal guard.** If a real temperature reading goes over 90 °C (adjustable from 70 °C to
   100 °C), Glide and Auto ease the limit down until it recovers. Without a temperature sensor
   the guard simply does nothing.

The same ramp makes **switching modes** soft: going from Turbo to Arctic glides from 100 % down
to 55 % over several seconds. **Instant** and **Gentle** switching are in Settings → Control.

## Hotkeys

<img src="docs/screenshots/hotkeys-dark.png" width="900" alt="Settings → Hotkeys: the global hotkeys switch and one field per action, from Cycle modes to Switch to Library and Pause / resume control">

Global hotkeys work anywhere in Windows, including in games.

| Keys | Action |
| --- | --- |
| <kbd>Ctrl</kbd>+<kbd>Alt</kbd>+<kbd>Shift</kbd>+<kbd>C</kbd> | Cycle modes: Arctic → Focus → Glide → Turbo → Auto → … |
| <kbd>Ctrl</kbd>+<kbd>Alt</kbd>+<kbd>Shift</kbd>+<kbd>1</kbd> | Arctic |
| <kbd>Ctrl</kbd>+<kbd>Alt</kbd>+<kbd>Shift</kbd>+<kbd>2</kbd> | Focus |
| <kbd>Ctrl</kbd>+<kbd>Alt</kbd>+<kbd>Shift</kbd>+<kbd>3</kbd> | Glide |
| <kbd>Ctrl</kbd>+<kbd>Alt</kbd>+<kbd>Shift</kbd>+<kbd>4</kbd> | Turbo |
| <kbd>Ctrl</kbd>+<kbd>Alt</kbd>+<kbd>Shift</kbd>+<kbd>5</kbd> | Auto |
| *(not set)* | Pause / resume control |

- Change any of them in **Settings → Hotkeys**: click a field and press the new combination.
  <kbd>Backspace</kbd> clears it.
- Custom modes get a field too.
- A combination must include <kbd>Ctrl</kbd>, <kbd>Alt</kbd> or <kbd>Win</kbd>, or be one of
  F13–F24, so normal typing is never blocked.
- PC Cooler warns when two actions share a combination or another app already owns it.
- The cycle visits the five built-in modes plus every custom mode that has *Include in the
  "next mode" hotkey cycle* turned on in the mode editor.

Inside the window: <kbd>Ctrl</kbd>+<kbd>1</kbd>…<kbd>4</kbd> open Dashboard, Modes, App rules
and Insights, <kbd>Ctrl</kbd>+<kbd>,</kbd> opens Settings and <kbd>Ctrl</kbd>+<kbd>Q</kbd> quits.

### The mode-switch toast

<img src="docs/screenshots/toast-dark.png" width="800" alt="Four examples of the mode-switch toast: Arctic (CPU limit 55%, boost off), Glide (CPU 50–100%, adapts to load), Turbo started by an app rule for steam.exe, and Paused">

A small card names the new mode when you switch by hotkey, from the tray or by an app rule. It
shows the mode's position in the cycle and never takes keyboard focus. It can sit at the top or
bottom of the screen, or be turned off.

## App rules

<img src="docs/screenshots/rules-dark.png" width="900" alt="The App rules page: a banner saying a rule is active (Turbo, because steam.exe is running), the full-screen apps setting, and rules for steam.exe, obs64.exe, kindle.exe and blender.exe">

- **"Use Turbo while `game.exe` runs"**, or only **while it's in front**. When the program
  closes, your own mode comes back.
- **Full-screen apps** (games, full-screen video) can switch to a mode of your choice. Rules for
  specific programs take priority.
- The first matching rule wins, and the order can be changed. **Picking a mode yourself
  overrides a rule** until that program closes.

### Automatic game mode

<img src="docs/screenshots/automatic-dark.png" width="900" alt="App rules with Automatic game mode on: a banner saying ELDEN RING was detected and Turbo is in charge until it closes, the mode for games, the full-screen option, the program in front now, and the Always a game and Never a game lists">

Turn on **Automatic game mode** (on the Dashboard, on App rules or in the tray) and PC Cooler
switches to the mode of your choice (Turbo by default) while you play, then gives your own mode
back a few seconds after the game closes. Every 3 seconds it looks at the window in front:

1. **Your lists win.** Programs on *Always a game* always count; programs on *Never a game*
   never do.
2. **Game libraries:** anything started from a Steam, Epic Games, GOG, Xbox (`XboxGames`),
   Riot, Battle.net, EA / Origin, Ubisoft or Amazon Games library folder, plus a short list of
   well-known games that install elsewhere (VALORANT, League of Legends, Overwatch, Fortnite,
   Minecraft, Genshin Impact and others).
3. **Full screen:** an exclusive full-screen game always counts. Other full-screen windows
   count only if *Treat other full-screen apps as games* is on. Browsers, video players,
   launchers, crash reporters and anti-cheat helpers never count.

A game has to stay in front for a moment before PC Cooler switches (one check is never enough),
and it stays in charge while the game runs in the background, so alt-tabbing doesn't flip
modes. **App rules still win** over a detected game, and the App rules page shows what is in
front right now with one-click *It's a game* / *Not a game* buttons.

<img src="docs/screenshots/dashboard-game-dark.png" width="900" alt="The Dashboard while ELDEN RING runs: Turbo in charge with a Game: ELDEN RING chip, and the automatic game mode row saying Turbo stays until the game closes, then back to Glide">

Detection uses only the foreground window's program name, folder and full-screen state. It reads
nothing inside the game and sends nothing anywhere.

## Sharing plans

<img src="docs/screenshots/share-dark.png" width="900" alt="The Share a plan sheet for the Library mode: Just Library or All my modes + automatic, a summary, the PCC1 share code with its length, Save file and Copy code">

Share one mode, or everything (your custom modes, the CPU ranges you changed, automatic game
mode and your app rules), from **Modes → Share** or the **Share** button on any mode:

- **Copy code** puts a short **share code** on the clipboard, ready to paste in a chat or a
  forum post. A single mode is about 400 characters.
- **Save file…** writes a **`.pccplan`** file (readable JSON) to attach or keep.

To use one, open **Modes → Import**, paste the code (or open the file) and read the preview
first. It lists every change, then you choose:

- **Add as new modes**: every mode is added next to yours (renamed if a name is taken), their
  games are added to your lists and their app rules are added where you have none for that
  program. Nothing of yours is replaced.
- **Overwrite matching modes**: modes with the same name tag are replaced, built-in modes take
  the plan's CPU range, and the automatic game settings and app rules are replaced too.

<img src="docs/screenshots/import-light.png" width="900" alt="The Import a plan sheet in the light theme: a pasted share code, Add as new modes selected, and the preview: two new modes, your switches kept, one game added and an existing app rule kept">

Plans contain processor settings and program names only, nothing about you or your PC.
Everything is checked on import: unknown fields are dropped, values are clamped to safe limits,
and a damaged, truncated or newer-format code is refused with a plain explanation.

<details>
<summary>The format</summary>

A `.pccplan` file is UTF-8 JSON:

```json
{
  "format": "pccooler-plan",
  "version": 1,
  "kind": "mode",
  "name": "Library",
  "app": "PC Cooler 2.1.0",
  "modes": [{ "key": "custom-library", "name": "Library", "behavior": "glide",
              "low": { "max_cpu": 40, "min_cpu": 5, "boost": "off", "cooling": "passive", "epp": 90 },
              "high": { "max_cpu": 75, "min_cpu": 5, "boost": "efficient", "cooling": "passive", "epp": 60 },
              "...": "icon, colour, tagline, battery cap, tuning" }]
}
```

A plan of `"kind": "all"` adds `"automatic"` (the game-mode switches and lists) and `"rules"`.
A built-in mode with a changed range carries `"based_on": "glide"`.

A share code is the same JSON, compacted, compressed with zlib and written in URL-safe base64
without padding, after the prefix `PCC1:` (the `1` is the format version):

```
PCC1:eNp9UUFOwzAQ_Eq0XNMqRU0jcuTAiRtHhCLXXSerbuzIdgpRIL-zThASAnHc8cx4…
```

Spaces and line breaks that chat apps add are ignored when you paste it back.

</details>

## Insights

<img src="docs/screenshots/insights-dark.png" width="900" alt="Insights for 7 days: live gauges, cool time 37h (86% of 44h tracked), average CPU limit 74%, average temperature 53°C, 19 mode switches, time in each mode per day, a chart of CPU limit, load and temperature, temperature by mode and the mode-switch history">

For the last **24 hours, 7 days or 30 days**:

- **Cool time**: how long PC Cooler held the processor below full speed (a limit under 100 % or
  boost off). It describes what PC Cooler did, not a measured temperature.
- **Average CPU limit**, average load, **average and peak temperature**, and the number of mode
  switches.
- **Time in each mode**, per hour or per day.
- **CPU limit, load and temperature** over time. Gaps (sleep, PC off) stay gaps.
- **Temperature by mode**: average and peak readings while each mode was in charge. Modes run
  different workloads, so this is a guide, not a lab test, and the page says so.
- **Mode switches** with the reason: you (hotkey, tray, app), an app rule, pause or resume.
- **Export** the range as CSV (minutes or switches) or JSON.

<details>
<summary>Light theme</summary>

<img src="docs/screenshots/insights-light.png" width="900" alt="The Insights page in the light theme">
<img src="docs/screenshots/dashboard-light.png" width="900" alt="The Dashboard in the light theme">

</details>

## The tray

<img src="docs/screenshots/tray-menu-dark.png" width="380" alt="The tray menu: the current mode and CPU limit, Open PC Cooler, every mode with its hotkey, Next mode, Pause control and Quit">

Closing the window keeps PC Cooler running in the tray. The menu shows the current mode and CPU
limit, lets you pick any mode, cycle, pause, and quit. Hover the icon for the current state.

## Download & install

### Windows

1. Download **`PCCooler-<version>-windows-x64.zip`** from the [latest release](https://github.com/snehccurry/PC-cooler/releases/latest).
2. Unzip it anywhere you like (for example `%LOCALAPPDATA%\Programs\PC Cooler`). Keep the folder together.
3. Run **`PCCooler.exe`**. The build isn't code-signed, so Windows SmartScreen may warn the first time. Choose *More info → Run anyway*.
4. Optional: turn on **Settings → Startup and window → Launch at login**. PC Cooler then starts in the tray when you sign in.

Windows 10 or 11, 64-bit. No administrator rights are needed.

**Uninstall:**

1. Open **Settings → Power plan → Remove the PC Cooler plan** (or run `PCCooler.exe --restore`).
   This switches back to your original plan and deletes PC Cooler's plan.
2. Turn off *Launch at login*, quit from the tray and delete the folder.
3. Your history is in `%LOCALAPPDATA%\PC Cooler`. Delete that folder too if you don't want to keep it.

### From source

Requires Python 3.10 or newer on Windows.

```powershell
git clone https://github.com/snehccurry/PC-cooler.git
cd PC-cooler
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
python -m pc_cooler
```

`python -m pip install .` also adds a `pc-cooler` command.

### Command line

| Option | What it does |
| --- | --- |
| `--mode KEY` | Start in, or switch the running app to, a mode (`arctic`, `focus`, `glide`, `turbo`, `auto` or a custom mode's key). |
| `--cycle` | Switch the running app to the next mode. |
| `--pause`, `--resume` | Pause control (your own plan comes back) or resume it. |
| `--minimized` | Start in the tray. |
| `--headless` | Run without a window or tray icon (hotkeys and rules still work). Ctrl+C quits and restores your plan. |
| `--restore` | Give your original plan back, delete the PC Cooler plan, and exit (or tell the running app to). |
| `--preview` | Simulated readings and a pretend power plan, with nothing changed in Windows. Uses a separate data folder. |
| `--version` | Print the version. |

A second launch never starts a second copy. It forwards its command to the running one.

## Safety

PC Cooler changes Windows power settings, so it's careful about it:

- **It uses its own plan.** On first start it makes a copy of *Balanced* called **"PC Cooler"**
  and activates it. It only ever writes settings of that plan, and only these processor
  settings:
  - maximum and minimum processor state;
  - processor performance boost mode;
  - system cooling policy;
  - energy-performance preference.

  Each setting is written separately for plugged in and on battery. Your other plans are never
  edited.
- **Your plan comes back:**
  - when you quit (*Give my plan back when PC Cooler quits*, on by default);
  - when you pause;
  - when you remove the plan in Settings;
  - with `--restore`.
- **It doesn't fight you.** If you pick another power plan in Windows, PC Cooler notices within
  about 30 seconds and pauses itself until you resume.
- **Settings this PC doesn't have are skipped.** Some PCs hide boost mode or cooling policy. PC
  Cooler checks what exists before writing.
- **Writes are few.** The ramp only writes meaningful steps, a few times per mode switch, not
  once a second.
- **Brightness is opt-in.** A mode can set the built-in screen's brightness only if you turn on
  *Brightness control*. The previous brightness comes back when you leave the mode.
- **No admin rights, no services, no drivers.** *Launch at login* is a normal per-user startup
  entry, and it's off unless you turn it on.

If PC Cooler is ever killed (Task Manager, a crash, power loss), its plan simply stays active.
Start PC Cooler again and quit it, or run `PCCooler.exe --restore`, to get your plan back. You
can also pick your plan in Windows' power settings at any time.

## Analytics & privacy

**Everything stays on your PC.** PC Cooler has no account and sends nothing anywhere: no cloud,
no analytics, no update checks. The only network-related thing is the *Project page* button in
Settings → About, which opens this page in your browser.

Data lives in `%LOCALAPPDATA%\PC Cooler` (or the folder in the `PCCOOLER_DATA_DIR` environment
variable). Settings → Data and privacy and the Insights page have buttons that open it.

- `pc_cooler.db`: one SQLite database with one row per minute and mode, holding:
  - the time spent and the cool time;
  - the average CPU limit, average and peak load and average clock;
  - average and peak temperature (empty when there's no sensor);
  - plugged in or on battery.

  It also records each mode switch and its reason. History is kept for 90 days by default
  (7–365, in Settings) and can be cleared.
- `settings.json`: preferences, custom modes, hotkeys and app rules.
- `logs\pc_cooler.log`: a small rotating log (also `crash.log` after a crash), useful for bug
  reports.
- `exports\`: your CSV and JSON exports.

## Temperatures

Windows has no standard way for apps to read the **CPU package** temperature (the one tools like
HWiNFO show): that needs a kernel driver. Without one, the only temperature Windows shares is
the firmware's **ACPI thermal zone**, a sensor the laptop maker defines. It is often not the CPU
at all, and on many laptops it jumps by several degrees from one second to the next.

PC Cooler shows a temperature only when it can trust it, and the gauge always says which kind it
is. It tries these sources in order:

| Source | Label | Needs |
| --- | --- | --- |
| [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) or OpenHardwareMonitor, while running | **CPU package** | the free app running (as administrator for the CPU sensor) |
| [HWiNFO](https://www.hwinfo.com/) shared memory | **CPU package** | the free HWiNFO running with *Shared Memory Support* on |
| ACPI thermal zone (performance counter) | **Thermal zone** | nothing |
| `MSAcpi_ThermalZoneTemperature` (WMI) | **Thermal zone** | administrator rights |

To keep the number honest:

- Readings are taken every 2 seconds and the gauge shows the **median of the last 8 seconds**,
  so a single spike can't move it (or trip the [thermal guard](#safety)).
- Thermal zones are read one by one. Zones with a firmware placeholder value (such as exactly
  27.8 °C) or that haven't changed for 3 minutes are ignored; a zone named for the CPU is
  preferred.
- Anything outside 15–115 °C is treated as not a reading.
- When nothing trustworthy is left, the gauge says **Unavailable** and Settings explains why.
  Load, clock, CPU limit and cool time keep working.

For the real CPU package temperature, run LibreHardwareMonitor (as administrator) or HWiNFO
with shared memory on; PC Cooler picks it up within seconds.

## FAQ & troubleshooting

<details>
<summary><strong>Does it actually make my laptop cooler?</strong></summary>

Capping the maximum processor state and turning turbo boost off lowers the clock the CPU is
allowed to reach. That lowers power draw and heat on almost every laptop. How much depends on
your CPU, the cooling and the workload. Insights → *Temperature by mode* shows what your own
readings say. PC Cooler doesn't promise a number of degrees.
</details>

<details>
<summary><strong>The CPU limit changes, but the clock doesn't drop much.</strong></summary>

Some PCs, especially ones with vendor tools (Armoury Crate, Lenovo Vantage, Dragon Center, …),
override Windows' processor settings. Others hide some of them: Settings → Power plan names any
setting this PC doesn't expose. Also check that "PC Cooler" is the active plan in Windows' power
settings.
</details>

<details>
<summary><strong>Temperature says "Not available".</strong></summary>

Your PC doesn't share a CPU temperature with normal apps. Run LibreHardwareMonitor in the
background, and PC Cooler picks it up within a few minutes. Everything else works without a
temperature.
</details>

<details>
<summary><strong>A hotkey says "In use by another app".</strong></summary>

Another program registered that combination first. Pick a different one in Settings → Hotkeys,
or close the other program and toggle *Global hotkeys* off and on.
</details>

<details>
<summary><strong>PC Cooler paused itself.</strong></summary>

You (or another program, such as a vendor tool) switched the Windows power plan. PC Cooler steps
aside instead of switching back. Press *Resume* on the Dashboard, in the tray or with the pause
hotkey.
</details>

<details>
<summary><strong>Where did <code>main.py</code> go?</strong></summary>

The original script (`main.py`, `get_uid.py`, `brightnesscontroller.py` and the `GUI_tests/`
prototypes) was replaced by the app. Its idea lives on as the **Auto** mode. It no longer needs
hand-made "supercool" and "cool with balanced" plans, and it works within one plan, so it doesn't
flip plans on every mouse move. To run PC Cooler without a window, use
`python -m pc_cooler --headless`.
</details>

## Build the Windows app yourself

In PowerShell, from the repository folder:

```powershell
python -m pip install -r requirements-dev.txt
pyinstaller --noconfirm pc_cooler.spec
Start-Process dist\PCCooler\PCCooler.exe -ArgumentList '--self-test','report.txt' -Wait
Get-Content report.txt
```

`pc_cooler.spec` builds a windowed, one-folder app in `dist\PCCooler\` (`PCCooler.exe` plus
`_internal\`) with the app icon and a version resource. Zip the folder to share it.

`--self-test [REPORT]` checks that an install or build is complete. It imports every module,
checks the assets, then runs the whole app headless on a throwaway data folder with a **pretend**
power plan: every page, the hotkey cycle, the toast and the mode editor. It exits with `0` when
everything works and never touches your power settings or your data.

[CI](.github/workflows/ci.yml) lints, tests and builds on every push and pull request. A tag
`vX.Y.Z`, which must match `__version__` in `pc_cooler/__init__.py`, publishes the zip as a
GitHub release.

## Development

```powershell
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements-dev.txt
$env:QT_QPA_PLATFORM = "offscreen"
python -m pytest -q
python -m ruff check .
```

The test suite runs headless in a few seconds. It never changes your real power settings:
- every test uses a recording fake power backend;
- a guard fails any test that would run a mutating `powercfg` command;
- global hotkeys are faked, or tested by posting `WM_HOTKEY` to the test's own thread.

Handy tools:

- `python tools/screenshots.py` renders the README images into `docs/screenshots/` from
  simulated data, offscreen (`--list`, `--only`, `--scale`, `--out`).
- `python tools/seed_demo.py --data-dir C:\Temp\pcc-demo` seeds 35 days of simulated history. Then run
  `set PCCOOLER_DATA_DIR=C:\Temp\pcc-demo` and `python -m pc_cooler --preview`.
- `node tools/mockups/generate.mjs` frames those screenshots into the mockups in `docs/mockups/`
  (run `npm install` in `tools/mockups/` once; it uses your installed Chrome or Edge).
- `python tools/make_assets.py` re-renders the app icon.

Environment switches:

| Variable | Effect |
| --- | --- |
| `PCCOOLER_DATA_DIR` | The data folder. |
| `PCCOOLER_FAKE_POWER=1` | Use the pretend power backend, scripted sensors and fake hotkeys. |
| `PCCOOLER_NO_SINGLE_INSTANCE=1` | Allow a second copy. |
| `PCCOOLER_FORCE_TRAY=0\|1` | Override tray detection. |

```text
PC-cooler/
├── pc_cooler/               the application package
│   ├── app.py               startup, shutdown, command line
│   ├── core/                pure logic: modes, governor, rules, hotkeys, analytics
│   ├── data/                settings.json, the SQLite history, exports
│   ├── platform/            Windows: powercfg, sensors, hotkeys, autostart, brightness
│   ├── services/            engine, power plan, probe, recorder, hotkeys, rules
│   ├── ui/                  window, pages, tray, toast, widget kit
│   └── assets/              icon and fonts
├── tests/                   pytest + pytest-qt
├── tools/                   screenshots, demo data, icon
├── docs/                    ARCHITECTURE.md, screenshots and mockups
├── packaging/entry.py       PyInstaller entry script
├── pc_cooler.spec           PyInstaller build
└── .github/workflows/ci.yml CI: lint, tests, build, releases
```

How it fits together (the governor, the power plan, the data model, tests and packaging) is in
**[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**.

## Credits & license

- Built by Abhay Gaur ([snehccurry](https://github.com/snehccurry)), founder of [Longai Industries](https://longai-industries.pages.dev/). Released under the [MIT License](LICENSE).
- The UI kit is shared with [Madhura](https://github.com/snehccurry/Madhura), by the same author.
- Typeface when Segoe UI isn't available: [Inter](https://rsms.me/inter/) by The Inter Project
  Authors, bundled under the [SIL Open Font License 1.1](pc_cooler/assets/fonts/OFL.txt).
- Built with [Qt for Python (PySide6)](https://doc.qt.io/qtforpython-6/) and
  [psutil](https://github.com/giampaolo/psutil). The Windows build bundles Qt and PySide6, which
  are available under the LGPLv3.
