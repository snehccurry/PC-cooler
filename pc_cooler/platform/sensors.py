"""Read-only sensors: CPU load, effective CPU frequency and (when the PC exposes one) temperature.

* **Load** comes from ``psutil.cpu_percent`` (non-blocking, since the previous call).
* **Frequency** is the effective clock: Windows' ``% Processor Performance`` counter (what Task
  Manager shows) times the base clock, read through the PDH API with ``ctypes``. Falls back to
  ``psutil.cpu_freq()``.
* **Temperature** is tried from several sources, best first, and the UI always shows which one
  is used. When none works the value is ``None`` and the UI says *"Not available"*. PC Cooler
  never estimates a temperature.

  1. LibreHardwareMonitor's WMI namespace (``root\\LibreHardwareMonitor``) — CPU package sensor,
     present while LibreHardwareMonitor runs.
  2. OpenHardwareMonitor's WMI namespace (``root\\OpenHardwareMonitor``).
  3. The ACPI thermal zone performance counter (``\\Thermal Zone Information(*)\\High Precision
     Temperature``) — no admin rights needed; it's the motherboard's thermal zone, often close to
     but not the same as the CPU core temperature, and on some laptops it barely changes.
  4. ``MSAcpi_ThermalZoneTemperature`` (``root\\WMI``) — usually needs administrator rights.

WMI queries (1, 2, 4) use pywin32 when it's installed. Temperature reads run on a background
thread every few seconds so a slow WMI provider never stalls the UI.
"""

from __future__ import annotations

import ctypes
import logging
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass

from pc_cooler.log import warn_once

__all__ = [
    "TempReading",
    "TempSource",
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
    "lhm": "LibreHardwareMonitor (CPU package)",
    "ohm": "OpenHardwareMonitor (CPU package)",
    "acpi": "ACPI thermal zone",
    "msacpi": "ACPI thermal zone (WMI)",
    "demo": "Demo data",
}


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
        size = ctypes.c_ulong(0)
        count = ctypes.c_ulong(0)
        status = pdh.PdhGetFormattedCounterArrayW(self._counter, _PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), None)
        if status & 0xFFFFFFFF != _PDH_MORE_DATA or size.value == 0:
            return None
        buf = (ctypes.c_byte * size.value)()
        status = pdh.PdhGetFormattedCounterArrayW(self._counter, _PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), buf)
        if status != 0:
            return None
        items = ctypes.cast(buf, ctypes.POINTER(_PDH_FMT_COUNTERVALUE_ITEM_W))
        values = [items[i].FmtValue.doubleValue for i in range(count.value) if items[i].FmtValue.CStatus in (0, 1)]
        return max(values) if values else None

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


# =========================================================================== temperature sources


def _kelvin_tenths_to_c(value: float) -> float:
    return value / 10.0 - 273.15


def _plausible(celsius: float | None) -> float | None:
    if celsius is None:
        return None
    return float(celsius) if 5.0 <= celsius <= 125.0 else None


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
            value = _plausible(float(row.Value))
            if value is None:
                continue
            if "package" in name or "tctl" in name or "tdie" in name:
                best = value if best is None else max(best, value)
            else:
                fallback = value if fallback is None else max(fallback, value)
        return best if best is not None else fallback

    return read


def _acpi_counter_source() -> Callable[[], float | None]:
    counter: list[PdhCounter] = []

    def read() -> float | None:
        if not counter:
            counter.append(PdhCounter(r"\Thermal Zone Information(*)\High Precision Temperature"))
        value = counter[0].read()
        return None if value is None else _plausible(_kelvin_tenths_to_c(value))

    return read


def _msacpi_source() -> Callable[[], float | None]:
    state: dict[str, object] = {}

    def read() -> float | None:
        svc = state.get("svc")
        if svc is None:
            svc = _wmi("root\\WMI")
            state["svc"] = svc
        values = [
            _plausible(_kelvin_tenths_to_c(float(row.CurrentTemperature)))
            for row in svc.ExecQuery("SELECT CurrentTemperature FROM MSAcpi_ThermalZoneTemperature")  # type: ignore[attr-defined]
        ]
        values = [v for v in values if v is not None]
        return max(values) if values else None

    return read


def default_temperature_sources() -> list[TempSource]:
    """The real sources in priority order (empty off Windows)."""
    if not IS_WINDOWS:
        return []
    return [
        ("lhm", _hardware_monitor_source("root\\LibreHardwareMonitor")),
        ("ohm", _hardware_monitor_source("root\\OpenHardwareMonitor")),
        ("acpi", _acpi_counter_source()),
        ("msacpi", _msacpi_source()),
    ]


class TemperatureMonitor:
    """Polls temperature sources on a worker thread and caches the latest reading.

    The first source that returns a value wins and is used from then on; every
    ``rescan_s`` seconds the better (earlier) sources are retried, so starting
    LibreHardwareMonitor later upgrades the reading. ``synchronous=True`` (tests) polls inline.
    """

    def __init__(
        self,
        sources: list[TempSource] | None = None,
        *,
        interval_s: float = 5.0,
        max_age_s: float = 60.0,
        rescan_s: float = 300.0,
        synchronous: bool = False,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._sources = list(default_temperature_sources() if sources is None else sources)
        self.interval_s = interval_s
        self.max_age_s = max_age_s
        self.rescan_s = rescan_s
        self._sync = synchronous
        self._clock = clock
        self._lock = threading.Lock()
        self._latest: TempReading | None = None
        self._source_index: int | None = None
        self._last_scan: float | None = None
        self._last_poll: float | None = None
        self._failed: set[str] = set()
        self._executor: ThreadPoolExecutor | None = None
        self._future: Future[None] | None = None
        self.scanned = False

    @property
    def has_sources(self) -> bool:
        """False when there is nothing to try (non-Windows, or tests without sources)."""
        return bool(self._sources)

    def latest(self) -> TempReading | None:
        """The newest reading if it's fresh enough, else None."""
        with self._lock:
            reading = self._latest
        if reading is None or self._clock() - reading.t > self.max_age_s:
            return None
        return reading

    def status(self) -> tuple[str, str]:
        """(state, text) for the UI: ``("ok", source)``, ``("searching", …)`` or ``("unavailable", why)``."""
        reading = self.latest()
        if reading is not None:
            return "ok", reading.label
        if not self.scanned and self.has_sources:
            return "searching", "Looking for a temperature sensor…"
        return (
            "unavailable",
            "This PC doesn't share a CPU temperature with Windows apps. Run LibreHardwareMonitor "
            "to add one. PC Cooler uses CPU load and frequency instead.",
        )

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
        return _plausible(value)

    def _read_once(self) -> None:
        now = self._clock()
        rescan = self._source_index is None or self._last_scan is None or now - self._last_scan >= self.rescan_s
        order = range(len(self._sources)) if rescan else [self._source_index]  # type: ignore[list-item]
        found: tuple[int, float] | None = None
        for i in order:
            name, fn = self._sources[i]
            value = self._try(name, fn)
            if value is not None:
                found = (i, value)
                break
        if rescan:
            self._last_scan = now
        if found is None and not rescan:
            self._source_index = None  # lost the source: rescan next time
        if found is not None:
            i, value = found
            if self._source_index != i:
                log.info("Temperature source: %s", SOURCE_LABELS.get(self._sources[i][0], self._sources[i][0]))
            self._source_index = i
            with self._lock:
                self._latest = TempReading(value, self._sources[i][0], now)
        self.scanned = True

    def close(self) -> None:
        """Stop the worker thread."""
        if self._executor is not None:
            self._executor.shutdown(wait=False, cancel_futures=True)
            self._executor = None
