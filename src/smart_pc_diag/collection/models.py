"""Raw data produced by the collectors.

These are facts, not judgements: "C: has 4.1 GB free of 237 GB", not
"low disk space". Turning facts into findings with severities is the
diagnosis layer's job (Phase 3).

Each data class has ``summary_lines()`` so the CLI can print it without
importing this layer.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..common.models import Category
from ..windows.event_log import EventRecord

GIB = 1024 ** 3


def _ms(value: float | None) -> str:
    """IcmpSendEcho reports whole milliseconds; 0 means under 1 ms."""
    if value is None:
        return "unknown time"
    return "under 1 ms" if value < 1 else f"{value:.0f} ms"


def _gb(value: int) -> str:
    return f"{value / GIB:.1f} GB"


@dataclass(frozen=True)
class VolumeInfo:
    drive: str                  # "C:"
    label: str
    total_bytes: int
    free_bytes: int
    reclaimable_temp_bytes: int  # size of configured temp folders on this volume

    @property
    def free_percent(self) -> float:
        return 100.0 * self.free_bytes / self.total_bytes if self.total_bytes else 0.0


@dataclass(frozen=True)
class DiskHealth:
    instance: str               # WMI InstanceName of the physical disk
    model: str
    predict_failure: bool
    reason_code: int


@dataclass
class DiskData:
    volumes: list[VolumeInfo] = field(default_factory=list)
    health: list[DiskHealth] | None = None   # None = SMART could not be read
    events: list[EventRecord] = field(default_factory=list)

    def summary_lines(self) -> list[str]:
        lines = [f"{v.drive} {v.label or '(no label)'}: {_gb(v.free_bytes)} free of "
                 f"{_gb(v.total_bytes)} ({v.free_percent:.0f}%), "
                 f"{_gb(v.reclaimable_temp_bytes)} in temp folders" for v in self.volumes]
        if self.health is None:
            lines.append("Disk health (SMART): could not be read")
        elif not self.health:
            lines.append("Disk health (SMART): no disk reports SMART status")
        else:
            lines += [f"Disk health {h.model}: {'FAILURE PREDICTED' if h.predict_failure else 'OK'}"
                      for h in self.health]
        lines.append(f"Disk/NTFS error events in the last 7 days: {len(self.events)}")
        return lines


@dataclass(frozen=True)
class DeviceProblem:
    name: str
    device_id: str
    device_class: str
    error_code: int
    error_meaning: str
    driver_version: str | None


@dataclass
class DriverData:
    devices: list[DeviceProblem] = field(default_factory=list)
    events: list[EventRecord] = field(default_factory=list)

    def summary_lines(self) -> list[str]:
        lines = [f"{d.name}: code {d.error_code} - {d.error_meaning} "
                 f"(driver {d.driver_version or 'unknown'})" for d in self.devices]
        if not self.devices:
            lines.append("No devices report a problem code")
        lines.append(f"Driver-related events in the last 7 days: {len(self.events)}")
        return lines


@dataclass(frozen=True)
class ProcessUsage:
    pid: int
    name: str
    cpu_percent: float          # average share of TOTAL CPU over the window
    memory_percent: float       # share of physical RAM
    hung: bool
    exe: str | None = None
    cmdline: tuple[str, ...] = ()
    username: str | None = None


@dataclass
class ProcessData:
    sampling_seconds: float = 0.0
    hung: list[ProcessUsage] = field(default_factory=list)
    heavy: list[ProcessUsage] = field(default_factory=list)   # above a CPU or memory threshold
    crashes: list[EventRecord] = field(default_factory=list)  # Application Error 1000

    def summary_lines(self) -> list[str]:
        lines = [f"Not responding: {p.name} (PID {p.pid})" for p in self.hung]
        lines += [f"Heavy: {p.name} (PID {p.pid}) CPU {p.cpu_percent:.0f}%, "
                  f"memory {p.memory_percent:.0f}%" for p in self.heavy]
        if not self.hung and not self.heavy:
            lines.append(f"No hung or heavy processes over {self.sampling_seconds:.0f} s")
        lines.append(f"Application crash events in the last 7 days: {len(self.crashes)}")
        return lines


@dataclass(frozen=True)
class AdapterInfo:
    name: str                   # "Ethernet0", "Wi-Fi"
    description: str
    guid: str
    interface_index: int
    connected: bool
    dhcp_enabled: bool
    ipv4_addresses: tuple[str, ...]
    subnets: tuple[str, ...]
    gateways: tuple[str, ...]
    dns_servers: tuple[str, ...]
    static_dns_servers: tuple[str, ...] | None   # None = could not be read

    @property
    def has_apipa(self) -> bool:
        return any(a.startswith("169.254.") for a in self.ipv4_addresses)


@dataclass(frozen=True)
class GatewayCheck:
    adapter: str
    gateway: str
    reachable: bool
    round_trip_ms: float | None
    error: str = ""


@dataclass(frozen=True)
class DnsCheck:
    adapter: str
    server: str
    answered: bool
    resolved: bool
    response_code: int | None
    round_trip_ms: float | None
    error: str = ""


@dataclass
class NetworkData:
    adapters: list[AdapterInfo] = field(default_factory=list)
    gateway_checks: list[GatewayCheck] = field(default_factory=list)
    dns_checks: list[DnsCheck] = field(default_factory=list)
    test_host: str = ""
    adapters_read: bool = True   # False when the adapter list itself could not be read

    @property
    def offline(self) -> bool:
        """No connected adapter has a default gateway (NFR-REL-004).

        Only meaningful when the adapters could be read; otherwise we do not know.
        """
        return self.adapters_read and not any(a.connected and a.gateways for a in self.adapters)

    def summary_lines(self) -> list[str]:
        lines: list[str] = []
        for a in self.adapters:
            state = "connected" if a.connected else "not connected"
            lines.append(f"{a.name} ({state}): IP {', '.join(a.ipv4_addresses) or '-'}, "
                         f"gateway {', '.join(a.gateways) or '-'}, DNS {', '.join(a.dns_servers) or '-'}"
                         + (" [APIPA address]" if a.has_apipa else ""))
        for g in self.gateway_checks:
            lines.append(f"Gateway {g.gateway} via {g.adapter}: "
                         + (f"answered in {_ms(g.round_trip_ms)}" if g.reachable else "no answer"))
        for d in self.dns_checks:
            result = ("resolved" if d.resolved else "answered but did not resolve") if d.answered \
                else "no answer"
            lines.append(f"DNS {d.server} via {d.adapter}: {result} {self.test_host}")
        if self.offline:
            lines.append("Offline: no connected adapter has a default gateway")
        return lines


@dataclass
class CollectionResult:
    """What one collector returns. ``complete`` False = category incomplete (FR-ERR-001)."""

    category: Category
    data: Any = None
    complete: bool = True
    problems: list[str] = field(default_factory=list)
    duration_seconds: float = 0.0

    def add_problem(self, text: str) -> None:
        self.problems.append(text)
        self.complete = False

    @property
    def reason(self) -> str:
        return "; ".join(self.problems)

    def summary_lines(self) -> list[str]:
        lines = self.data.summary_lines() if self.data is not None else []
        return lines + [f"Incomplete: {p}" for p in self.problems]
