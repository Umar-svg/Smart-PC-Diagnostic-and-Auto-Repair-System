"""Live readings for the dashboard: CPU, memory, disks, temperature, hardware.

These are read-only snapshots taken on demand. They are not scan findings and
are never stored; the dashboard simply shows what the machine reports right now.

Temperature: Windows offers no reliable, general temperature API. The only
built-in source is the ACPI thermal zone in WMI
(``root\\wmi:MSAcpi_ThermalZoneTemperature``). Many machines do not fill it in,
and reading it needs administrator rights. When it is missing the reading is
``None`` and the interface says "Not available"; a value is never guessed.
"""
from __future__ import annotations

import logging
import platform
from dataclasses import dataclass, field
from typing import Protocol

from ..common.errors import SmartPcDiagError
from .wmi_client import WmiClient, as_int

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class DiskUsage:
    mountpoint: str
    total_bytes: int
    free_bytes: int

    @property
    def used_percent(self) -> float:
        if self.total_bytes <= 0:
            return 0.0
        return 100.0 * (self.total_bytes - self.free_bytes) / self.total_bytes


@dataclass(frozen=True)
class LiveMetrics:
    cpu_percent: float | None
    memory_percent: float | None
    memory_total_bytes: int | None
    memory_used_bytes: int | None
    disks: list[DiskUsage] = field(default_factory=list)
    temperature_celsius: float | None = None
    temperature_note: str = ""


@dataclass(frozen=True)
class HardwareSummary:
    computer_name: str
    windows_version: str
    processor: str
    logical_cpus: int | None
    physical_cpus: int | None
    memory_total_bytes: int | None


class MetricsReader(Protocol):
    def read(self) -> LiveMetrics: ...

    def hardware(self) -> HardwareSummary: ...


def kelvin_tenths_to_celsius(value: int) -> float:
    """``MSAcpi_ThermalZoneTemperature.CurrentTemperature`` is in tenths of a kelvin."""
    return round(value / 10.0 - 273.15, 1)


def plausible_celsius(value: float) -> bool:
    # Some firmware reports 0 K or fixed nonsense; treat those as "not available".
    return 1.0 <= value <= 125.0


class PsutilMetricsReader:
    """Real readings through psutil (all versions of Windows 10/11; works elsewhere too)."""

    def __init__(self, wmi: WmiClient | None = None) -> None:
        self._wmi = wmi

    def read(self) -> LiveMetrics:
        import psutil

        try:
            cpu = float(psutil.cpu_percent(interval=0.3))
        except (OSError, RuntimeError) as exc:
            log.warning("CPU reading failed: %s", exc)
            cpu = None
        try:
            mem = psutil.virtual_memory()
            memory = (float(mem.percent), int(mem.total), int(mem.total - mem.available))
        except (OSError, RuntimeError) as exc:
            log.warning("Memory reading failed: %s", exc)
            memory = (None, None, None)
        temperature, note = self._temperature()
        return LiveMetrics(cpu_percent=cpu, memory_percent=memory[0], memory_total_bytes=memory[1],
                           memory_used_bytes=memory[2], disks=self._disks(),
                           temperature_celsius=temperature, temperature_note=note)

    def hardware(self) -> HardwareSummary:
        import psutil

        processor = platform.processor() or platform.machine()
        if self._wmi is not None:
            try:
                rows = self._wmi.query("SELECT Name FROM Win32_Processor")
                if rows and rows[0].get("Name"):
                    processor = str(rows[0]["Name"]).strip()
            except SmartPcDiagError as exc:
                log.info("Processor name not available from WMI: %s", exc)
        try:
            total = int(psutil.virtual_memory().total)
        except (OSError, RuntimeError):
            total = None
        return HardwareSummary(
            computer_name=platform.node(), windows_version=platform.platform(terse=True),
            processor=processor or "Unknown", logical_cpus=psutil.cpu_count(logical=True),
            physical_cpus=psutil.cpu_count(logical=False), memory_total_bytes=total)

    @staticmethod
    def _disks() -> list[DiskUsage]:
        import psutil

        disks: list[DiskUsage] = []
        try:
            partitions = psutil.disk_partitions(all=False)
        except OSError as exc:
            log.warning("Disk list failed: %s", exc)
            return disks
        for part in partitions:
            if "cdrom" in part.opts or not part.fstype:
                continue
            try:
                usage = psutil.disk_usage(part.mountpoint)
            except OSError:       # e.g. a card reader with no card
                continue
            disks.append(DiskUsage(part.mountpoint, int(usage.total), int(usage.free)))
        return disks

    def _temperature(self) -> tuple[float | None, str]:
        if self._wmi is None:
            return None, "Not available on this system"
        try:
            rows = self._wmi.query("SELECT CurrentTemperature FROM MSAcpi_ThermalZoneTemperature",
                                   namespace="root\\wmi")
        except SmartPcDiagError as exc:
            log.info("Temperature not available: %s", exc)
            return None, "Not reported by this PC's firmware (or needs administrator rights)"
        values = [kelvin_tenths_to_celsius(v) for v in
                  (as_int(r.get("CurrentTemperature")) for r in rows) if v]
        values = [v for v in values if plausible_celsius(v)]
        if not values:
            return None, "Not reported by this PC's firmware"
        return max(values), "ACPI thermal zone (the board sensor, not always the CPU core)"


class FakeMetricsReader:
    """Fixed readings for tests; never used by the real program."""

    def __init__(self, metrics: LiveMetrics, hardware: HardwareSummary) -> None:
        self._metrics = metrics
        self._hardware = hardware
        self.reads = 0

    def read(self) -> LiveMetrics:
        self.reads += 1
        return self._metrics

    def hardware(self) -> HardwareSummary:
        return self._hardware
