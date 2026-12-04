r"""Read-only sensors: CPU load, effective CPU frequency and (when the PC exposes one) temperature.

* **Load** comes from ``psutil.cpu_percent`` (non-blocking, since the previous call).
* **Frequency** is the effective clock: Windows' ``% Processor Performance`` counter (what Task
  Manager shows) times the base clock, read through the PDH API with ``ctypes``. Falls back to
  ``psutil.cpu_freq()``.
* **Temperature** is tried from several sources, best first, and the UI always shows which one
  is used and whether it is the **CPU package** sensor or a firmware **thermal zone**. When none
  works the value is ``None`` and the UI says *"Not available"*. PC Cooler never estimates a
  temperature, and it hides readings it knows are wrong (a thermal zone stuck on one value, or a
  BIOS placeholder such as 27.8 °C).

  1. LibreHardwareMonitor's WMI namespace (``root\LibreHardwareMonitor``) — CPU package sensor,
     present while LibreHardwareMonitor runs.
  2. OpenHardwareMonitor's WMI namespace (``root\OpenHardwareMonitor``).
  3. HWiNFO's shared memory (``Global\HWiNFO_SENS_SM2``) — CPU package sensor, present while
     HWiNFO runs with "Shared Memory Support" on.
  4. The ACPI thermal zones (``\Thermal Zone Information(*)\High Precision Temperature``) — no
     admin rights needed. This is the firmware's (embedded controller's) zone: on many laptops it
     follows the CPU, but it is not the CPU package sensor, it is reported in whole degrees and it
     jumps by several degrees from one second to the next.
  5. ``MSAcpi_ThermalZoneTemperature`` (``root\WMI``) — the same zones; needs administrator rights.

  ACPI reports tenths of a kelvin with 0 °C = 2732 (not 2731.5), see :func:`acpi_to_celsius`.
  Readings are taken every 2 seconds on a background thread and the value shown is the median
  of the last few seconds, so a one-second spike neither shows up as "the" temperature nor
  trips the thermal guard.

WMI queries (1, 2, 5) use pywin32 when it's installed.
"""

from __future__ import annotations

import ctypes
import logging
import re
import struct
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass

from pc_cooler.log import warn_once

__all__ = [
    "TempReading",
    "TempSource",
    "SOURCE_KINDS",
    "KIND_CAPTIONS",
    "acpi_to_celsius",
    "fahrenheit_to_celsius",
    "plausible",
    "ZoneFilter",
    "median",
    "parse_hwinfo",
    "PdhCounter",
    "cpu_load",
    "prime_cpu_load",
    "CpuFrequency",
    "TemperatureMonitor",
    "default_temperature_sources",
    "running_process_names",
    "SOURCE_LABELS",
]

log = logging.getLogger(__name__)
IS_WINDOWS = sys.platform == "win32"
_warned: set[str] = set()

SOURCE_LABELS: dict[str, str] = {
    "lhm": "CPU package · LibreHardwareMonitor",
    "ohm": "CPU package · OpenHardwareMonitor",
    "hwinfo": "CPU package · HWiNFO",
    "acpi": "Thermal zone (firmware, not the CPU package)",
    "msacpi": "Thermal zone (firmware, not the CPU package)",
    "sim": "Simulated readings",
}
#: ``"cpu"`` = the processor's own package sensor; ``"zone"`` = a firmware thermal zone.
SOURCE_KINDS: dict[str, str] = {
    "lhm": "cpu",
    "ohm": "cpu",
    "hwinfo": "cpu",
    "acpi": "zone",
    "msacpi": "zone",
    "sim": "sim",
}
#: Short captions for gauges.
KIND_CAPTIONS: dict[str, str] = {"cpu": "CPU package", "zone": "Thermal zone", "sim": "Simulated"}


@dataclass(frozen=True)
class TempReading:
    """One temperature reading in °C, with where it came from."""

    celsius: float
    source: str
    t: float

    @property
    def label(self) -> str:
        """Human name of the source."""
        return SOURCE_LABELS.get(self.source, self.source)

    @property
    def kind(self) -> str:
        """``"cpu"`` (package sensor), ``"zone"`` (thermal zone) or ``"sim"``."""
        return SOURCE_KINDS.get(self.source, "zone")

    @property
    def caption(self) -> str:
        """Short source caption: "CPU package", "Thermal zone" or "Simulated"."""
        return KIND_CAPTIONS.get(self.kind, "Thermal zone")


#: A temperature source: returns °C or None (may raise; failures are logged once).
TempSource = tuple[str, Callable[[], "float | None"]]


# =========================================================================== load


def prime_cpu_load() -> None:
    """Start psutil's CPU-time baseline (the first ``cpu_percent(None)`` call returns 0)."""
    try:
        import psutil

        psutil.cpu_percent(interval=None)
    except Exception:  # noqa: BLE001
        warn_once(log, _warned, "load", "Could not read the CPU load")


def cpu_load() -> float:
    """Total CPU load in percent since the previous call (0 when unknown)."""
    try:
        import psutil

        return float(psutil.cpu_percent(interval=None))
    except Exception:  # noqa: BLE001
        warn_once(log, _warned, "load", "Could not read the CPU load")
        return 0.0


def running_process_names() -> set[str]:
    """Lower-case names of all running processes (for per-app rules)."""
    try:
        import psutil

        names: set[str] = set()
        for proc in psutil.process_iter(["name"]):
            name = proc.info.get("name")
            if name:
                names.add(str(name).lower())
        return names
    except Exception:  # noqa: BLE001
        warn_once(log, _warned, "procs", "Could not list running processes")
        return set()


# =========================================================================== PDH


class _PDH_FMT_COUNTERVALUE(ctypes.Structure):
    _fields_ = [("CStatus", ctypes.c_ulong), ("doubleValue", ctypes.c_double)]


class _PDH_FMT_COUNTERVALUE_ITEM_W(ctypes.Structure):
    _fields_ = [("szName", ctypes.c_wchar_p), ("FmtValue", _PDH_FMT_COUNTERVALUE)]


_PDH_FMT_DOUBLE = 0x00000200
_PDH_MORE_DATA = 0x800007D2


class PdhCounter:
    """A Windows performance counter read through PDH (``ctypes``; Windows only).

    ``read()`` returns the formatted value (for wildcard paths: the maximum over instances) or
    None. Rate counters need two collections: the first ``read()`` after creation returns None.
    """

    def __init__(self, path: str) -> None:
        self.path = path
        self._query = ctypes.c_void_p()
        self._counter = ctypes.c_void_p()
        self.ok = False
        if not IS_WINDOWS:
            return
        try:
            pdh = ctypes.windll.pdh
            if pdh.PdhOpenQueryW(None, None, ctypes.byref(self._query)) != 0:
                return
            if pdh.PdhAddEnglishCounterW(self._query, path, None, ctypes.byref(self._counter)) != 0:
                pdh.PdhCloseQuery(self._query)
                return
            pdh.PdhCollectQueryData(self._query)
            self.ok = True
        except (OSError, AttributeError):
            warn_once(log, _warned, f"pdh:{path}", "Performance counter %s is not available", path)

    def read(self) -> float | None:
        """Collect and return the current value (None when unavailable)."""
        if not self.ok:
            return None
        try:
            pdh = ctypes.windll.pdh
            if pdh.PdhCollectQueryData(self._query) != 0:
                return None
            if "(*)" in self.path:
                return self._read_array(pdh)
            value = _PDH_FMT_COUNTERVALUE()
            status = pdh.PdhGetFormattedCounterValue(self._counter, _PDH_FMT_DOUBLE, None, ctypes.byref(value))
            if status != 0 or value.CStatus not in (0, 1):
                return None
            return float(value.doubleValue)
        except (OSError, AttributeError):
            warn_once(log, _warned, f"pdhread:{self.path}", "Reading %s failed", self.path)
            return None

    def _read_array(self, pdh: ctypes.WinDLL) -> float | None:  # type: ignore[name-defined]
        values = self._instances(pdh)
        return max(values.values()) if values else None

    def _instances(self, pdh: ctypes.WinDLL) -> dict[str, float]:  # type: ignore[name-defined]
        size = ctypes.c_ulong(0)
        count = ctypes.c_ulong(0)
        status = pdh.PdhGetFormattedCounterArrayW(self._counter, _PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), None)
        if status & 0xFFFFFFFF != _PDH_MORE_DATA or size.value == 0:
            return {}
        buf = (ctypes.c_byte * size.value)()
        status = pdh.PdhGetFormattedCounterArrayW(self._counter, _PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), buf)
        if status != 0:
            return {}
        items = ctypes.cast(buf, ctypes.POINTER(_PDH_FMT_COUNTERVALUE_ITEM_W))
        out: dict[str, float] = {}
        for i in range(count.value):
            if items[i].FmtValue.CStatus in (0, 1):
                out[str(items[i].szName or f"#{i}")] = float(items[i].FmtValue.doubleValue)
        return out

    def read_instances(self) -> dict[str, float]:
        """Collect and return every instance of a wildcard counter (``{}`` when unavailable)."""
        if not self.ok:
            return {}
        try:
            pdh = ctypes.windll.pdh
            if pdh.PdhCollectQueryData(self._query) != 0:
                return {}
            return self._instances(pdh)
        except (OSError, AttributeError):
            warn_once(log, _warned, f"pdhread:{self.path}", "Reading %s failed", self.path)
            return {}

    def close(self) -> None:
        """Release the query."""
        if self.ok:
            try:
                ctypes.windll.pdh.PdhCloseQuery(self._query)
            except (OSError, AttributeError):
                pass
            self.ok = False


# =========================================================================== frequency


class CpuFrequency:
    """Effective CPU clock in MHz: ``% Processor Performance`` × base clock, else psutil."""

    def __init__(self) -> None:
        self.base_mhz: float | None = None
        self.max_mhz: float | None = None
        try:
            import psutil

            freq = psutil.cpu_freq()
            if freq is not None:
                self.base_mhz = float(freq.max or freq.current or 0) or None
                self.max_mhz = self.base_mhz
        except Exception:  # noqa: BLE001
            warn_once(log, _warned, "freq", "Could not read the CPU frequency")
        self._perf = PdhCounter(r"\Processor Information(_Total)\% Processor Performance") if IS_WINDOWS else None

    def read(self) -> float | None:
        """Current effective MHz, or None."""
        if self._perf is not None and self._perf.ok and self.base_mhz:
            pct = self._perf.read()
            if pct is not None:
                mhz = self.base_mhz * pct / 100.0
                if self.max_mhz is None or mhz > self.max_mhz:
                    self.max_mhz = mhz
                return mhz
        try:
            import psutil

            freq = psutil.cpu_freq()
            return float(freq.current) if freq is not None else None
        except Exception:  # noqa: BLE001
            return None

    def close(self) -> None:
        """Release the performance counter."""
        if self._perf is not None:
            self._perf.close()


# =========================================================================== conversions

#: ACPI temperatures are tenths of a kelvin with 0 °C = 2732 (the spec rounds 273.15 to 273.2).
ACPI_ZERO_TENTHS = 2732
#: The range a working CPU (or a thermal zone that tracks it) can report while Windows runs.
PLAUSIBLE_C: tuple[float, float] = (15.0, 115.0)
#: Values thermal zones report when the BIOS wires nothing up: 0, 25, 27, 27.8, 28 and 30 °C.
PLACEHOLDER_TENTHS: frozenset[int] = frozenset({2732, 2982, 3002, 3010, 3012, 3032})


def acpi_to_celsius(tenths_kelvin: float) -> float:
    """ACPI tenths of a kelvin → °C (``3582`` → ``85.0``)."""
    return (float(tenths_kelvin) - ACPI_ZERO_TENTHS) / 10.0


def fahrenheit_to_celsius(value: float) -> float:
    """°F → °C."""
    return (float(value) - 32.0) * 5.0 / 9.0


def plausible(celsius: float | None) -> float | None:
    """*celsius* when it is a believable CPU temperature, else None."""
    if celsius is None:
        return None
    try:
        value = float(celsius)
    except (TypeError, ValueError):
        return None
    lo, hi = PLAUSIBLE_C
    return value if lo <= value <= hi else None


# Kept for callers of the old private names.
_plausible = plausible


def median(values: list[float]) -> float:
    """Median of a non-empty list."""
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    return ordered[mid] if n % 2 else (ordered[mid - 1] + ordered[mid]) / 2.0


# =========================================================================== thermal zones


@dataclass
class _ZoneTrack:
    value: float
    since: float
    moved: bool = False


class ZoneFilter:
    """Chooses which ACPI thermal zone to show and drops zones that are known to be wrong.

    ``update({zone: tenths_of_kelvin}, t)`` returns °C or None. A zone is ignored while

    * its value is out of the plausible range,
    * it shows a BIOS placeholder (e.g. 27.8 °C) and has never changed, or
    * it has not changed at all for ``stuck_after_s`` seconds (a live temperature always moves).

    Of the zones left, one whose name mentions the CPU wins; otherwise the hottest (the CPU is
    the hottest part a thermal zone can see). ``note`` explains why nothing was returned.
    """

    def __init__(self, stuck_after_s: float = 180.0) -> None:
        self.stuck_after_s = float(stuck_after_s)
        self._zones: dict[str, _ZoneTrack] = {}
        self.note: str | None = None
        self.zone: str | None = None

    def update(self, raw: dict[str, float], t: float) -> float | None:
        candidates: list[tuple[str, float]] = []
        stuck: list[float] = []
        for name, tenths in raw.items():
            track = self._zones.get(name)
            if track is None:
                track = self._zones[name] = _ZoneTrack(float(tenths), t)
            elif float(tenths) != track.value:
                track.value, track.since, track.moved = float(tenths), t, True
            celsius = plausible(acpi_to_celsius(tenths))
            if celsius is None:
                continue
            if not track.moved and int(round(float(tenths))) in PLACEHOLDER_TENTHS:
                stuck.append(celsius)
                continue
            if t - track.since >= self.stuck_after_s:
                stuck.append(celsius)
                continue
            candidates.append((name, celsius))
        if not candidates:
            self.zone = None
            if stuck:
                self.note = (
                    f"The firmware thermal zone keeps reporting {_fmt_c(stuck[0])}°C without changing, so it isn't a "
                    "live temperature and PC Cooler doesn't show it."
                )
            elif raw:
                self.note = "The firmware thermal zone reports values no CPU could have, so PC Cooler doesn't show them."
            else:
                self.note = None
            return None
        self.note = None
        cpu = [c for c in candidates if _CPU_ZONE.search(c[0])]
        name, celsius = max(cpu or candidates, key=lambda c: c[1])
        self.zone = name
        return celsius


def _fmt_c(value: float) -> str:
    text = f"{value:.1f}"
    return text[:-2] if text.endswith(".0") else text


_CPU_ZONE = re.compile(r"cpu|tcpu|pkg|package|core", re.IGNORECASE)


# =========================================================================== temperature sources


class _Source:
    """A temperature source: ``__call__()`` returns °C or None (may raise); ``note`` says why not."""

    note: str | None = None

    def __call__(self) -> float | None:  # pragma: no cover - interface
        raise NotImplementedError


def _wmi(namespace: str):  # noqa: ANN202 - returns a COM object
    import pythoncom  # type: ignore[import-not-found]
    import win32com.client  # type: ignore[import-not-found]

    pythoncom.CoInitialize()
    return win32com.client.GetObject(f"winmgmts:{{impersonationLevel=impersonate}}!\\\\.\\{namespace}")


def _hardware_monitor_source(namespace: str) -> Callable[[], float | None]:
    state: dict[str, object] = {}

    def read() -> float | None:
        svc = state.get("svc")
        if svc is None:
            svc = _wmi(namespace)
            state["svc"] = svc
        rows = svc.ExecQuery("SELECT Name, Value, Identifier FROM Sensor WHERE SensorType='Temperature'")  # type: ignore[attr-defined]
        best: float | None = None
        fallback: float | None = None
        for row in rows:
            ident = str(row.Identifier or "").lower()
            name = str(row.Name or "").lower()
            if "cpu" not in ident:
                continue
            value = plausible(float(row.Value))
            if value is None:
                continue
            if "package" in name or "tctl" in name or "tdie" in name:
                best = value if best is None else max(best, value)
            else:
                fallback = value if fallback is None else max(fallback, value)
        return best if best is not None else fallback

    return read


# --------------------------------------------------------------------------- HWiNFO shared memory

HWINFO_SHM_NAME = "Global\\HWiNFO_SENS_SM2"
_HWINFO_SIGNATURE = 0x53695748  # "HWiS"
_HWINFO_HEADER = struct.Struct("<IIIqIIIIII")
_HWINFO_TEMP = 1
_HWINFO_LABEL_AT = 12
_HWINFO_UNIT_AT = 268
_HWINFO_VALUE_AT = 284
_HWINFO_MIN_ELEMENT = 316
#: Reading labels in order of preference (lower index wins).
_HWINFO_LABELS: tuple[str, ...] = ("cpu package", "cpu (tctl/tdie)", "cpu die (average)", "cpu (tctl)", "core max")


def _cstr(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode("latin-1", errors="replace").strip()


def parse_hwinfo(buf: bytes) -> float | None:
    """The CPU package temperature (°C) from a copy of HWiNFO's shared memory, or None.

    Layout from HWiNFO's SDK (``hwisenssm2.h``, packed): a header with the signature ``"HWiS"``
    and the offset/size/count of the reading elements; each reading has its type (1 =
    temperature) at 0, the original label at 12, the unit at 268 and the value (double) at 284.
    Fahrenheit readings are converted.
    """
    if len(buf) < _HWINFO_HEADER.size:
        return None
    sig, _ver, _rev, _poll, _os, _ss, _ns, off, size, count = _HWINFO_HEADER.unpack_from(buf, 0)
    if sig != _HWINFO_SIGNATURE or size < _HWINFO_MIN_ELEMENT or count > 20000:
        return None
    best: tuple[int, float] | None = None
    for i in range(count):
        o = off + i * size
        if o + _HWINFO_MIN_ELEMENT > len(buf):
            break
        (kind,) = struct.unpack_from("<I", buf, o)
        if kind != _HWINFO_TEMP:
            continue
        label = _cstr(buf[o + _HWINFO_LABEL_AT:o + _HWINFO_LABEL_AT + 128]).lower()
        rank = next((r for r, want in enumerate(_HWINFO_LABELS) if label == want or label.startswith(want + " ")), None)
        if rank is None:
            continue
        unit = _cstr(buf[o + _HWINFO_UNIT_AT:o + _HWINFO_UNIT_AT + 16])
        (value,) = struct.unpack_from("<d", buf, o + _HWINFO_VALUE_AT)
        if "F" in unit and "C" not in unit:
            value = fahrenheit_to_celsius(value)
        celsius = plausible(value)
        if celsius is None:
            continue
        if best is None or rank < best[0] or (rank == best[0] and celsius > best[1]):
            best = (rank, celsius)
    return None if best is None else best[1]


def _hwinfo_source() -> Callable[[], float | None]:
    def read() -> float | None:
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenFileMappingW.restype = wintypes.HANDLE
        k32.OpenFileMappingW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        k32.MapViewOfFile.restype = ctypes.c_void_p
        k32.MapViewOfFile.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t]
        k32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = k32.OpenFileMappingW(0x0004, False, HWINFO_SHM_NAME)  # FILE_MAP_READ
        if not handle:
            return None  # HWiNFO isn't running (or shared memory is off)
        try:
            view = k32.MapViewOfFile(handle, 0x0004, 0, 0, 0)
            if not view:
                return None
            try:
                header = ctypes.string_at(view, _HWINFO_HEADER.size)
                fields = _HWINFO_HEADER.unpack(header)
                total = fields[7] + fields[8] * fields[9]
                if fields[0] != _HWINFO_SIGNATURE or total <= 0 or total > 8 * 1024 * 1024:
                    return None
                return parse_hwinfo(ctypes.string_at(view, total))
            finally:
                k32.UnmapViewOfFile(view)
        finally:
            k32.CloseHandle(handle)

    return read


# --------------------------------------------------------------------------- ACPI thermal zones


class _AcpiCounterSource(_Source):
    """``\\Thermal Zone Information(*)\\High Precision Temperature`` (no admin rights needed)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._counter: PdhCounter | None = None
        self._filter = ZoneFilter()
        self._clock = clock

    def __call__(self) -> float | None:
        if self._counter is None:
            self._counter = PdhCounter(r"\Thermal Zone Information(*)\High Precision Temperature")
        value = self._filter.update(self._counter.read_instances(), self._clock())
        self.note = self._filter.note
        return value


class _MsAcpiSource(_Source):
    """``MSAcpi_ThermalZoneTemperature`` (``root\\WMI``; usually needs administrator rights)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._svc: object | None = None
        self._filter = ZoneFilter()
        self._clock = clock

    def __call__(self) -> float | None:
        if self._svc is None:
            self._svc = _wmi("root\\WMI")
        rows = self._svc.ExecQuery("SELECT InstanceName, CurrentTemperature FROM MSAcpi_ThermalZoneTemperature")  # type: ignore[attr-defined]
        raw = {str(r.InstanceName): float(r.CurrentTemperature) for r in rows}
        value = self._filter.update(raw, self._clock())
        self.note = self._filter.note
        return value


def default_temperature_sources() -> list[TempSource]:
    """The real sources in priority order (empty off Windows)."""
    if not IS_WINDOWS:
        return []
    return [
        ("lhm", _hardware_monitor_source("root\\LibreHardwareMonitor")),
        ("ohm", _hardware_monitor_source("root\\OpenHardwareMonitor")),
        ("hwinfo", _hwinfo_source()),
        ("acpi", _AcpiCounterSource()),
        ("msacpi", _MsAcpiSource()),
    ]


UNAVAILABLE_TEXT = (
    "This PC doesn't share a CPU temperature with Windows apps. Run LibreHardwareMonitor or HWiNFO "
    "(free) to add the CPU package sensor. PC Cooler uses CPU load and frequency instead."
)


class TemperatureMonitor:
    """Polls temperature sources on a worker thread and keeps a short, smoothed history.

    The first source that returns a value wins and is used from then on; every ``rescan_s``
    seconds the better (earlier) sources are retried, so starting LibreHardwareMonitor or HWiNFO
    later upgrades the reading. :meth:`latest` is the median of the readings from the last
    ``smooth_s`` seconds. ``synchronous=True`` (tests) polls inline.
    """

    def __init__(
        self,
        sources: list[TempSource] | None = None,
        *,
        interval_s: float = 2.0,
        max_age_s: float = 60.0,
        rescan_s: float = 300.0,
        smooth_s: float = 8.0,
        synchronous: bool = False,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._sources = list(default_temperature_sources() if sources is None else sources)
        self.interval_s = interval_s
        self.max_age_s = max_age_s
        self.rescan_s = rescan_s
        self.smooth_s = smooth_s
        self._sync = synchronous
        self._clock = clock
        self._lock = threading.Lock()
        self._history: deque[TempReading] = deque(maxlen=64)
        self._source_index: int | None = None
        self._last_scan: float | None = None
        self._last_poll: float | None = None
        self._failed: set[str] = set()
        self._executor: ThreadPoolExecutor | None = None
        self._future: Future[None] | None = None
        self._note: str | None = None
        self.scanned = False

    @property
    def has_sources(self) -> bool:
        """False when there is nothing to try (non-Windows, or tests without sources)."""
        return bool(self._sources)

    def latest(self) -> TempReading | None:
        """The smoothed reading (median of the last ``smooth_s`` seconds), or None when stale."""
        with self._lock:
            history = list(self._history)
        if not history:
            return None
        newest = history[-1]
        if self._clock() - newest.t > self.max_age_s:
            return None
        recent = [r.celsius for r in history if r.source == newest.source and newest.t - r.t <= self.smooth_s]
        return TempReading(round(median(recent), 1), newest.source, newest.t)

    def raw_latest(self) -> TempReading | None:
        """The newest single reading, unsmoothed (diagnostics)."""
        with self._lock:
            return self._history[-1] if self._history else None

    def status(self) -> tuple[str, str]:
        """(state, text) for the UI: ``("ok", source)``, ``("searching", …)`` or ``("unavailable", why)``."""
        reading = self.latest()
        if reading is not None:
            return "ok", reading.label
        if not self.scanned and self.has_sources:
            return "searching", "Looking for a temperature sensor…"
        return "unavailable", self._note or UNAVAILABLE_TEXT

    def poll(self) -> None:
        """Start a read if one is due (call often; it rate-limits itself)."""
        now = self._clock()
        if self._last_poll is not None and now - self._last_poll < self.interval_s:
            return
        if not self._sources:
            self.scanned = True
            return
        self._last_poll = now
        if self._sync:
            self._read_once()
            return
        if self._future is not None and not self._future.done():
            return
        if self._executor is None:
            self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pc-cooler-temp")
        self._future = self._executor.submit(self._read_once)

    def _try(self, name: str, fn: Callable[[], float | None]) -> float | None:
        try:
            value = fn()
        except Exception:  # noqa: BLE001 - any provider error just means "not this source"
            if name not in self._failed:
                self._failed.add(name)
                log.info("Temperature source %s is not available", name, exc_info=log.isEnabledFor(logging.DEBUG))
            return None
        return plausible(value)

    def _read_once(self) -> None:
        now = self._clock()
        rescan = self._source_index is None or self._last_scan is None or now - self._last_scan >= self.rescan_s
        order = range(len(self._sources)) if rescan else [self._source_index]  # type: ignore[list-item]
        found: tuple[int, float] | None = None
        note: str | None = None
        for i in order:
            name, fn = self._sources[i]
            value = self._try(name, fn)
            if value is not None:
                found = (i, value)
                break
            note = note or getattr(fn, "note", None)
        if rescan:
            self._last_scan = now
        if found is None and not rescan:
            self._source_index = None  # lost the source: rescan next time
        if found is not None:
            i, value = found
            name = self._sources[i][0]
            if self._source_index != i:
                log.info("Temperature source: %s", SOURCE_LABELS.get(name, name))
            self._source_index = i
            with self._lock:
                if self._history and self._history[-1].source != name:
                    self._history.clear()
                self._history.append(TempReading(value, name, now))
            self._note = None
        else:
            self._note = note
        self.scanned = True

    def close(self) -> None:
        """Stop the worker thread."""
        if self._executor is not None:
            self._executor.shutdown(wait=False, cancel_futures=True)
            self._executor = None
