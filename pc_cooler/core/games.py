"""Automatic game detection: is the window in front a game? (pure Python, no Windows calls).

:func:`classify` looks at the foreground window's program name, its full path and whether it
covers the screen, in this order:

1. your **exclude list** — never a game;
2. your **games list** — always a game;
3. launchers, browsers, video players, PC Cooler itself and helper programs (crash reporters,
   installers, anti-cheat services) — never a game;
4. a short list of well-known game programs that live outside store libraries;
5. the program lives in a **game library folder** (Steam ``steamapps\\common``, Epic Games, GOG,
   Xbox ``XboxGames``, Riot Games, EA, Ubisoft, Amazon Games, itch) — a game, windowed or not;
6. a Microsoft Store app (``WindowsApps``) that covers the screen;
7. an exclusive full-screen (Direct3D) app — a game;
8. any other full-screen app — a game when "treat full-screen apps as games" is on.

:class:`GameDetector` adds the debounce: a game must be seen on two checks in a row before the
mode switches, and the switch back only happens once the game's process has been gone for a few
seconds (alt-tabbing to a browser keeps the game mode while the game still runs).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from pc_cooler.core.rules import normalize_exe

__all__ = [
    "LIBRARY_MARKERS",
    "KNOWN_GAMES",
    "NEVER_GAMES",
    "Window",
    "GameConfig",
    "Verdict",
    "GameMatch",
    "classify",
    "game_title",
    "GameDetector",
    "clean_exe_list",
]

#: Path fragments (lower case, backslashes) of game libraries → store name.
LIBRARY_MARKERS: tuple[tuple[str, str], ...] = (
    ("\\steamapps\\common\\", "Steam"),
    ("\\epic games\\", "Epic Games"),
    ("\\gog galaxy\\games\\", "GOG"),
    ("\\gog games\\", "GOG"),
    ("\\xboxgames\\", "Xbox"),
    ("\\riot games\\", "Riot Games"),
    ("\\ea games\\", "EA"),
    ("\\origin games\\", "EA"),
    ("\\ubisoft game launcher\\games\\", "Ubisoft"),
    ("\\amazon games\\library\\", "Amazon Games"),
    ("\\itch\\apps\\", "itch.io"),
    ("\\battle.net\\games\\", "Battle.net"),
)
_STORE_APPS = "\\windowsapps\\"

#: Games that usually install outside the library folders above (Battle.net, Riot, launchers).
KNOWN_GAMES: frozenset[str] = frozenset({
    "valorant-win64-shipping.exe", "league of legends.exe", "overwatch.exe", "wow.exe", "wowclassic.exe",
    "diablo iv.exe", "diablo iii64.exe", "hearthstone.exe", "sc2_x64.exe", "cod.exe", "fortniteclient-win64-shipping.exe",
    "robloxplayerbeta.exe", "minecraft.windows.exe", "genshinimpact.exe", "starrail.exe", "zenlesszonezero.exe",
    "gta5.exe", "gta5_enhanced.exe", "rdr2.exe", "r5apex.exe", "cs2.exe", "dota2.exe", "rocketleague.exe",
    "eldenring.exe", "cyberpunk2077.exe", "witcher3.exe", "bg3.exe", "bg3_dx11.exe", "fc26.exe", "fc25.exe",
    "destiny2.exe", "pubg-win64-shipping.exe", "tslgame.exe", "osu!.exe", "warframe.x64.exe",
})

#: Programs that are never games (launchers, browsers, players, tools, Windows shell).
NEVER_GAMES: frozenset[str] = frozenset({
    # launchers and store helpers
    "steam.exe", "steamwebhelper.exe", "epicgameslauncher.exe", "epicwebhelper.exe", "galaxyclient.exe",
    "galaxyclient helper.exe", "battle.net.exe", "agent.exe", "riotclientservices.exe", "riotclientux.exe",
    "riotclientuxrender.exe", "eadesktop.exe", "eabackgroundservice.exe", "origin.exe", "upc.exe", "ubisoftconnect.exe",
    "amazongames.exe", "xboxpcapp.exe", "xboxapp.exe", "gamebar.exe", "gamebarftserver.exe", "gamingservices.exe",
    "itch.exe", "playnite.desktopapp.exe", "playnite.fullscreenapp.exe", "heroic.exe",
    # browsers, players, communication, office, dev tools
    "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "opera_gx.exe", "brave.exe", "vivaldi.exe", "arc.exe",
    "vlc.exe", "mpc-hc.exe", "mpc-hc64.exe", "mpc-be64.exe", "potplayermini64.exe", "potplayermini.exe", "wmplayer.exe",
    "microsoft.media.player.exe", "video.ui.exe", "mpv.exe", "spotify.exe", "discord.exe", "teams.exe", "ms-teams.exe",
    "zoom.exe", "slack.exe", "obs64.exe", "powerpnt.exe", "winword.exe", "excel.exe", "code.exe", "devenv.exe",
    "windowsterminal.exe", "mstsc.exe", "vmware.exe", "vmware-vmx.exe", "virtualboxvm.exe",
    # Windows shell and PC Cooler itself
    "explorer.exe", "applicationframehost.exe", "lockapp.exe", "searchhost.exe", "startmenuexperiencehost.exe",
    "shellexperiencehost.exe", "textinputhost.exe", "screenclippinghost.exe", "snippingtool.exe", "taskmgr.exe",
    "pccooler.exe", "pc cooler.exe",
})

#: Helper programs that sit in game folders but aren't the game.
_HELPER = re.compile(
    r"crash|report|setup|install|unins|redist|vcredist|dxsetup|prereq|launcher|updater|patcher|anticheat|"
    r"easyanticheat|battleye|beservice|helper|webview|cefprocess|overlay",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Window:
    """The foreground window as the detector sees it."""

    exe: str | None
    path: str | None = None
    fullscreen: bool = False
    exclusive: bool = False
    pid: int | None = None


@dataclass(frozen=True)
class GameConfig:
    """The user's choices (normalized program names)."""

    games: frozenset[str] = frozenset()
    excludes: frozenset[str] = frozenset()
    fullscreen_games: bool = True

    @classmethod
    def from_lists(cls, games: Iterable[str], excludes: Iterable[str], fullscreen_games: bool = True) -> GameConfig:
        """Build from raw settings lists."""
        return cls(frozenset(clean_exe_list(games)), frozenset(clean_exe_list(excludes)), bool(fullscreen_games))


@dataclass(frozen=True)
class Verdict:
    """The outcome of :func:`classify`."""

    is_game: bool
    reason: str
    store: str | None = None


@dataclass(frozen=True)
class GameMatch:
    """A detected game."""

    exe: str
    title: str
    reason: str
    since: float
    pid: int | None = None


def clean_exe_list(items: Iterable[str]) -> list[str]:
    """Normalized, de-duplicated program names (order kept, blanks dropped)."""
    out: list[str] = []
    for item in items or []:
        exe = normalize_exe(str(item))
        if exe and exe not in out:
            out.append(exe)
    return out


def _norm_path(path: str | None) -> str:
    return ("\\" + (path or "").replace("/", "\\").lower()) if path else ""


def _library(path: str) -> tuple[str, str] | None:
    for marker, store in LIBRARY_MARKERS:
        if marker in path:
            return marker, store
    return None


def classify(window: Window, config: GameConfig | None = None) -> Verdict:
    """Is *window* a game? (see module docstring for the order of the checks)."""
    config = config or GameConfig()
    exe = normalize_exe(window.exe or "")
    if not exe:
        return Verdict(False, "no window")
    if exe in config.excludes:
        return Verdict(False, "on your exclude list")
    if exe in config.games:
        return Verdict(True, "on your games list")
    if exe in NEVER_GAMES:
        return Verdict(False, "not a game")
    if exe in KNOWN_GAMES:
        return Verdict(True, "known game")
    path = _norm_path(window.path)
    lib = _library(path)
    helper = bool(_HELPER.search(exe[:-4] if exe.endswith(".exe") else exe))
    if lib is not None and not helper:
        return Verdict(True, f"{lib[1]} library", lib[1])
    if helper:
        return Verdict(False, "game helper program")
    if _STORE_APPS in path and window.fullscreen:
        return Verdict(True, "Microsoft Store app, full screen", "Microsoft Store")
    if window.exclusive:
        return Verdict(True, "exclusive full-screen")
    if window.fullscreen and config.fullscreen_games:
        return Verdict(True, "full-screen app")
    return Verdict(False, "not a game")


def game_title(exe: str, path: str | None = None) -> str:
    """A friendly name: the library folder (``steamapps\\common\\ELDEN RING\\…`` → "ELDEN RING"),
    else the program name without ``.exe``."""
    p = _norm_path(path)
    lib = _library(p)
    if lib is not None and path:
        original = "\\" + path.replace("/", "\\")
        start = p.index(lib[0]) + len(lib[0])
        folder = original[start:].split("\\", 1)[0].strip()
        if folder:
            return folder
    name = normalize_exe(exe)
    return name[:-4] if name.endswith(".exe") else name


@dataclass
class GameDetector:
    """Debounces :func:`classify` results into a stable "game running" state.

    ``update(t, window, verdict, alive)`` is called every few seconds. *alive(match)* says whether
    the detected game's process still exists (None = only trust the foreground window).
    """

    confirm_s: float = 2.0
    release_s: float = 6.0
    active: GameMatch | None = None
    _candidate: str | None = field(default=None, repr=False)
    _candidate_since: float = field(default=0.0, repr=False)
    _gone_since: float | None = field(default=None, repr=False)

    def reset(self) -> None:
        """Forget everything (automatic mode turned off)."""
        self.active = None
        self._candidate = None
        self._gone_since = None

    def update(
        self,
        t: float,
        window: Window,
        verdict: Verdict,
        alive: Callable[[GameMatch], bool] | None = None,
    ) -> GameMatch | None:
        exe = normalize_exe(window.exe or "")
        # 1. a new game in front, seen on two checks in a row
        if verdict.is_game and exe and (self.active is None or exe != self.active.exe):
            if self._candidate == exe:
                if t - self._candidate_since >= self.confirm_s:
                    self.active = GameMatch(exe, game_title(exe, window.path), verdict.reason, t, window.pid)
                    self._candidate = None
                    self._gone_since = None
            else:
                self._candidate = exe
                self._candidate_since = t
        elif not verdict.is_game or not exe:
            self._candidate = None
        # 2. is the active game still there?
        if self.active is not None:
            in_front = exe == self.active.exe
            still = in_front or (alive(self.active) if alive is not None else False)
            if still:
                self._gone_since = None
            else:
                if self._gone_since is None:
                    self._gone_since = t
                if t - self._gone_since >= self.release_s:
                    self.active = None
                    self._gone_since = None
        return self.active
