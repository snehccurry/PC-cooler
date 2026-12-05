"""Temperature conversions, thermal-zone filtering, HWiNFO parsing and smoothing (pure, no Windows)."""

from __future__ import annotations

import struct

import pytest

from pc_cooler.platform import sensors
from pc_cooler.platform.sensors import (
    TemperatureMonitor,
    TempReading,
    ZoneFilter,
    acpi_to_celsius,
    fahrenheit_to_celsius,
    median,
    parse_hwinfo,
    plausible,
)

# ============================================================================ conversions


@pytest.mark.parametrize(
    ("tenths", "celsius"),
    [(2732, 0.0), (3582, 85.0), (3632, 90.0), (3010, 27.8), (2982, 25.0), (3472, 74.0)],
)
def test_acpi_tenths_of_kelvin_use_the_2732_offset(tenths: int, celsius: float) -> None:
    assert acpi_to_celsius(tenths) == pytest.approx(celsius)


def test_old_offset_was_off_by_five_hundredths() -> None:
    # The previous code used 273.15 and showed 85.05 °C for the firmware's 85 °C.
    assert 3582 / 10.0 - 273.15 == pytest.approx(85.05)
    assert acpi_to_celsius(3582) == 85.0


def test_fahrenheit() -> None:
    assert fahrenheit_to_celsius(212) == pytest.approx(100.0)
    assert fahrenheit_to_celsius(32) == pytest.approx(0.0)
    assert fahrenheit_to_celsius(176) == pytest.approx(80.0)


def test_plausible_range() -> None:
    assert plausible(None) is None
    assert plausible(14.9) is None
    assert plausible(15.0) == 15.0
    assert plausible(115.0) == 115.0
    assert plausible(116) is None
    assert plausible(-273.15) is None
    assert plausible("nope") is None  # type: ignore[arg-type]


def test_median() -> None:
    assert median([3.0]) == 3.0
    assert median([80.0, 95.0, 81.0]) == 81.0
    assert median([1.0, 2.0, 3.0, 10.0]) == 2.5


def test_reading_kind_and_caption() -> None:
    assert TempReading(60.0, "lhm", 0).kind == "cpu"
    assert TempReading(60.0, "hwinfo", 0).caption == "CPU package"
    zone = TempReading(60.0, "acpi", 0)
    assert zone.kind == "zone" and zone.caption == "Thermal zone"
    assert "not the CPU package" in zone.label
    assert TempReading(60.0, "sim", 0).caption == "Simulated"
    for label in sensors.SOURCE_LABELS.values():
        assert "demo" not in label.lower()


# ============================================================================ thermal zones


def test_zone_filter_hides_a_placeholder_until_it_moves() -> None:
    f = ZoneFilter()
    assert f.update({r"\_TZ.TZ00": 3010}, 0.0) is None  # 27.8 °C BIOS default
    assert f.note and "27" in f.note
    assert f.update({r"\_TZ.TZ00": 3010}, 30.0) is None
    assert f.update({r"\_TZ.TZ00": 3232}, 32.0) == pytest.approx(50.0)  # it moved: a live sensor after all
    assert f.note is None


def test_zone_filter_drops_a_stuck_zone() -> None:
    f = ZoneFilter(stuck_after_s=180)
    assert f.update({"z": 3332}, 0.0) == pytest.approx(60.0)
    assert f.update({"z": 3332}, 179.0) == pytest.approx(60.0)
    assert f.update({"z": 3332}, 181.0) is None
    assert f.note and "without changing" in f.note
    assert f.update({"z": 3342}, 183.0) == pytest.approx(61.0)


def test_zone_filter_prefers_cpu_zones_then_the_hottest() -> None:
    f = ZoneFilter()
    assert f.update({r"\_TZ.TZ01": 3432, r"\_TZ.CPUZ": 3332}, 0.0) == pytest.approx(60.0)
    assert f.zone == r"\_TZ.CPUZ"
    g = ZoneFilter()
    assert g.update({r"\_TZ.TZ00": 3132, r"\_TZ.TZ01": 3432}, 0.0) == pytest.approx(70.0)
    assert g.zone == r"\_TZ.TZ01"


def test_zone_filter_ignores_impossible_values() -> None:
    f = ZoneFilter()
    assert f.update({"z": 0.0}, 0.0) is None
    assert f.note and "no CPU could have" in f.note
    assert f.update({}, 1.0) is None and f.note is None


# ============================================================================ HWiNFO


def _hwinfo_buffer(readings: list[tuple[int, str, str, float]], *, signature: int = 0x53695748, element: int = 460) -> bytes:
    header_size = 44
    header = struct.pack("<IIIqIIIIII", signature, 2, 0, 0, header_size, 0, 0, header_size, element, len(readings))
    body = b""
    for i, (kind, label, unit, value) in enumerate(readings):
        el = bytearray(element)
        struct.pack_into("<III", el, 0, kind, 0, i)
        el[12:12 + len(label)] = label.encode("latin-1")
        el[140:140 + len(label)] = label.encode("latin-1")
        el[268:268 + len(unit)] = unit.encode("latin-1")
        struct.pack_into("<dddd", el, 284, value, value, value, value)
        body += bytes(el)
    return header + body


def test_parse_hwinfo_picks_the_cpu_package() -> None:
    buf = _hwinfo_buffer([
        (1, "GPU Temperature", "\xb0C", 66.0),
        (1, "Core Max", "\xb0C", 91.0),
        (6, "Core 0 Clock", "MHz", 4800.0),
        (1, "CPU Package", "\xb0C", 78.0),
    ])
    assert parse_hwinfo(buf) == pytest.approx(78.0)


def test_parse_hwinfo_falls_back_and_converts_fahrenheit() -> None:
    assert parse_hwinfo(_hwinfo_buffer([(1, "Core Max", "\xb0F", 176.0)])) == pytest.approx(80.0)
    assert parse_hwinfo(_hwinfo_buffer([(1, "CPU (Tctl/Tdie)", "\xb0C", 70.5)])) == pytest.approx(70.5)


def test_parse_hwinfo_rejects_bad_input() -> None:
    assert parse_hwinfo(b"") is None
    assert parse_hwinfo(_hwinfo_buffer([(1, "CPU Package", "\xb0C", 70.0)], signature=0x44414544)) is None  # "DEAD"
    assert parse_hwinfo(_hwinfo_buffer([(1, "CPU Package", "\xb0C", 70.0)])[:100]) is None  # truncated
    assert parse_hwinfo(_hwinfo_buffer([(1, "CPU Package", "\xb0C", 0.0)])) is None  # implausible
    assert parse_hwinfo(_hwinfo_buffer([(1, "Motherboard", "\xb0C", 40.0)])) is None  # not the CPU


# ============================================================================ monitor


def test_monitor_shows_the_median_so_spikes_do_not_count() -> None:
    now = [0.0]
    values = iter([80.0, 95.0, 81.0, 82.0])
    mon = TemperatureMonitor([("acpi", lambda: next(values))], synchronous=True, interval_s=2.0, smooth_s=8.0,
                             clock=lambda: now[0])
    readings = []
    for _ in range(4):
        mon.poll()
        reading = mon.latest()
        assert reading is not None
        readings.append(reading.celsius)
        now[0] += 2.0
    assert readings == [80.0, 87.5, 81.0, 81.5]
    raw = mon.raw_latest()
    assert raw is not None and raw.celsius == 82.0


def test_monitor_reports_the_source_note_when_unavailable() -> None:
    class Stuck:
        note: str | None = None

        def __call__(self) -> float | None:
            self.note = "The firmware thermal zone keeps reporting 28°C without changing"
            return None

    mon = TemperatureMonitor([("acpi", Stuck())], synchronous=True)
    mon.poll()
    state, text = mon.status()
    assert state == "unavailable" and "28°C" in text


def test_monitor_upgrades_to_a_better_source_and_drops_old_history() -> None:
    now = [0.0]
    lhm: list[float | None] = [None]
    mon = TemperatureMonitor([("lhm", lambda: lhm[0]), ("acpi", lambda: 85.0)], synchronous=True, rescan_s=10.0,
                             clock=lambda: now[0])
    mon.poll()
    assert mon.latest() is not None and mon.latest().source == "acpi"  # type: ignore[union-attr]
    lhm[0] = 71.0
    now[0] = 12.0
    mon.poll()
    reading = mon.latest()
    assert reading is not None and reading.source == "lhm" and reading.celsius == 71.0
