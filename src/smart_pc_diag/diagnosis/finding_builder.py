"""Turns raw collected data into findings (FR-DIA-001, FR-DIA-005, FR-SCN-003 to 012).

Each ``_xxx_findings`` function handles one category and decides:
* whether something is a problem at all,
* its severity (Info / Warning / Critical),
* a plain-language explanation of two sentences or fewer (NFR-USA-001),
* the evidence behind it,
* which fix from Table 12 applies, or none (report-only).

The thresholds come from the configuration; nothing here touches Windows.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from ..collection.models import (
    CollectionResult, DiskData, DriverData, NetworkData, ProcessData,
)
from ..common.models import Category, Evidence, Finding, Severity
from ..config import AppConfig
from ..windows.event_log import EventRecord

MB = 1024 ** 2
GB = 1024 ** 3
MIN_RECLAIMABLE_BYTES = 50 * MB      # below this, temp clean-up is not worth offering
MAX_EVIDENCE_PER_FINDING = 50        # keep reports readable when a log is flooded

# Device Manager codes that are a state the user chose, not a fault.
INFO_DEVICE_CODES = {22, 45, 47}     # disabled by user, not connected, prepared for removal
# Codes where turning the device off and on again is a sensible first step.
RESTART_DEVICE_CODES = {10, 31, 43}
# Codes that point at a damaged or bad driver package, where rollback helps.
ROLLBACK_DRIVER_CODES = {39, 52}

# What driver-related events mean, by (provider, event ID).
DRIVER_EVENT_KINDS = {
    ("Display", 4101): ("driver.event.display_reset",
                        "The display driver stopped responding and recovered",
                        "Windows restarted the graphics driver because it stopped responding. "
                        "Repeated resets usually mean an unstable or faulty display driver."),
    ("Microsoft-Windows-Kernel-PnP", 219): ("driver.event.load_failure",
                                            "A device driver failed to load",
                                            "Windows could not load the driver for a device at start-up. "
                                            "That device may not work until the driver problem is fixed."),
    ("Microsoft-Windows-Kernel-PnP", 411): ("driver.event.device_problem",
                                            "A device had a problem while starting",
                                            "Windows logged a problem while starting a device. "
                                            "It may work only partly or not at all."),
    ("Service Control Manager", 7026): ("driver.event.boot_driver_failure",
                                        "A start-up driver failed to load",
                                        "One or more drivers that load while Windows starts did not load. "
                                        "The hardware they control may be unavailable."),
}


def _gb(value: int) -> str:
    return f"{value / GB:.1f} GB"


def _event_evidence(events: Iterable[EventRecord]) -> list[Evidence]:
    evidence = []
    for e in list(events)[:MAX_EVIDENCE_PER_FINDING]:
        # First non-empty text field, flattened (some events start with an empty one).
        first = next((" ".join(p.split()) for p in e.properties if p.strip()), "")
        extra = f" ({first})" if first else ""
        evidence.append(Evidence(f"{e.log_name} event log", e.time_created,
                                 f"{e.provider} event {e.event_id}{extra}"))
    return evidence


# ---------------------------------------------------------------------------
# Disk
# ---------------------------------------------------------------------------

def _disk_findings(data: DiskData, config: AppConfig, now: str) -> list[Finding]:
    findings: list[Finding] = []
    for volume in data.volumes:
        percent = volume.free_percent
        if percent < config.disk.critical_free_percent:
            severity = Severity.CRITICAL
        elif percent < config.disk.warning_free_percent:
            severity = Severity.WARNING
        else:
            continue
        can_clean = volume.reclaimable_temp_bytes >= MIN_RECLAIMABLE_BYTES
        explanation = (f"Drive {volume.drive} has only {percent:.0f}% free space left, and Windows "
                       "slows down or fails to update when a drive is this full. ")
        explanation += (f"About {_gb(volume.reclaimable_temp_bytes)} of temporary files can be moved "
                        "out of the way." if can_clean else
                        "There are no temporary files worth cleaning, so you will need to remove "
                        "or move files yourself.")
        findings.append(Finding(
            category=Category.DISK, severity=severity, kind="disk.low_space",
            title=f"Drive {volume.drive} is running out of space",
            explanation=explanation, target=volume.drive,
            fix_id="FIX-DSK-01" if can_clean else None,
            details={"drive": volume.drive, "reclaimable_bytes": volume.reclaimable_temp_bytes},
            evidence=[Evidence("WMI Win32_LogicalDisk", now,
                               f"{_gb(volume.free_bytes)} free of {_gb(volume.total_bytes)} "
                               f"({percent:.1f}%)"),
                      Evidence("Temp folder measurement", now,
                               f"{_gb(volume.reclaimable_temp_bytes)} in configured temp folders")],
        ))

    for disk in data.health or []:
        if disk.predict_failure:
            findings.append(Finding(
                category=Category.DISK, severity=Severity.CRITICAL, kind="disk.smart_failure",
                title=f"Disk '{disk.model}' predicts it will fail soon",
                explanation="The disk's own health monitoring (SMART) reports that it is likely to "
                            "fail. Back up your files now and plan to replace the disk; software "
                            "cannot repair this.",
                target=disk.model, fix_id=None,
                evidence=[Evidence("WMI MSStorageDriver_FailurePredictStatus", now,
                                   f"PredictFailure = True, reason code {disk.reason_code}")],
            ))

    hardware = [e for e in data.events if e.provider == "disk"]
    filesystem = [e for e in data.events if e.provider != "disk"]
    if hardware:
        findings.append(Finding(
            category=Category.DISK, severity=Severity.WARNING, kind="disk.event.io_error",
            title=f"The disk reported {len(hardware)} read or write error(s) this week",
            explanation="Windows logged errors while reading from or writing to a disk. A few can "
                        "come from a loose cable, but a steady stream often means the disk is wearing out.",
            target="disk", evidence=_event_evidence(hardware),
        ))
    if filesystem:
        findings.append(Finding(
            category=Category.DISK, severity=Severity.WARNING, kind="disk.event.filesystem_error",
            title=f"The file system reported {len(filesystem)} error(s) this week",
            explanation="Windows found problems in how files are stored on a drive (NTFS). "
                        "Running a disk check (chkdsk) from an administrator terminal can repair them.",
            target="file system", evidence=_event_evidence(filesystem),
        ))
    return findings


# ---------------------------------------------------------------------------
# Drivers
# ---------------------------------------------------------------------------

def _driver_findings(data: DriverData, now: str) -> list[Finding]:
    findings: list[Finding] = []
    for device in data.devices:
        code = device.error_code
        if code in INFO_DEVICE_CODES:
            severity, fix_id = Severity.INFO, None
        else:
            severity = Severity.WARNING
            fix_id = ("FIX-DRV-01" if code in RESTART_DEVICE_CODES
                      else "FIX-DRV-02" if code in ROLLBACK_DRIVER_CODES else None)
        findings.append(Finding(
            category=Category.DRIVERS, severity=severity, kind="driver.device_problem",
            title=f"'{device.name}' has a problem (code {code})",
            explanation=f"Device Manager code {code} means: {device.error_meaning}",
            target=device.device_id or device.name, fix_id=fix_id,
            details={"device_id": device.device_id, "device_name": device.name,
                     "device_class": device.device_class, "error_code": code},
            evidence=[Evidence("WMI Win32_PnPEntity", now,
                               f"ConfigManagerErrorCode {code}, class {device.device_class or '-'}, "
                               f"driver {device.driver_version or 'unknown'}")],
        ))

    grouped: dict[tuple[str, int], list[EventRecord]] = defaultdict(list)
    for event in data.events:
        grouped[(event.provider, event.event_id)].append(event)
    for key, events in sorted(grouped.items()):
        kind, title, explanation = DRIVER_EVENT_KINDS.get(
            key, ("driver.event.other", f"{key[0]} logged a driver-related error",
                  "Windows logged a driver-related error. Check whether the device still works."))
        findings.append(Finding(
            category=Category.DRIVERS, severity=Severity.WARNING, kind=kind,
            title=f"{title} ({len(events)} time(s) this week)", explanation=explanation,
            target=key[0], evidence=_event_evidence(events),
            details={"provider": key[0], "event_id": key[1]},
        ))
    return findings


# ---------------------------------------------------------------------------
# Processes
# ---------------------------------------------------------------------------

def _process_findings(data: ProcessData, config: AppConfig, now: str) -> list[Finding]:
    findings: list[Finding] = []
    for process in data.hung:
        findings.append(Finding(
            category=Category.PROCESSES, severity=Severity.WARNING, kind="process.hung",
            title=f"{process.name} is not responding",
            explanation=f"Windows reports that {process.name} has stopped responding to input. "
                        "Ending it frees the PC, but any unsaved work in that program will be lost.",
            target=process.exe or process.name, fix_id="FIX-PRC-01",
            details={"pid": process.pid, "name": process.name, "exe": process.exe,
                     "cmdline": list(process.cmdline), "username": process.username},
            evidence=[Evidence("Win32 IsHungAppWindow", now, f"PID {process.pid} owns a hung window")],
        ))

    cpu_limit = config.processes.cpu_percent_threshold
    memory_limit = config.processes.memory_percent_threshold
    for process in data.heavy:
        evidence, reasons = [], []
        if process.cpu_percent > cpu_limit:
            reasons.append(f"{process.cpu_percent:.0f}% of the CPU")
            evidence.append(Evidence("psutil CPU sample", now,
                                     f"{process.cpu_percent:.1f}% average CPU over "
                                     f"{data.sampling_seconds:.0f} s (limit {cpu_limit:.0f}%)"))
        if process.memory_percent > memory_limit:
            reasons.append(f"{process.memory_percent:.0f}% of the memory")
            evidence.append(Evidence("psutil memory", now,
                                     f"{process.memory_percent:.1f}% of physical RAM "
                                     f"(limit {memory_limit:.0f}%)"))
        findings.append(Finding(
            category=Category.PROCESSES, severity=Severity.WARNING, kind="process.heavy",
            title=f"{process.name} is using {' and '.join(reasons)}",
            explanation=f"{process.name} is using more of the PC than expected, which can make "
                        "everything else slow. Close it if you do not need it right now.",
            target=process.name, fix_id=None,
            details={"pid": process.pid, "name": process.name},
            evidence=evidence,
        ))

    crashes: dict[str, list[EventRecord]] = defaultdict(list)
    for event in data.crashes:
        app = event.properties[0] if event.properties and event.properties[0] else "a program"
        crashes[app].append(event)
    for app, events in sorted(crashes.items()):
        findings.append(Finding(
            category=Category.PROCESSES,
            severity=Severity.WARNING if len(events) >= 3 else Severity.INFO,
            kind="process.crash",
            title=f"{app} crashed {len(events)} time(s) this week",
            explanation=f"Windows recorded that {app} closed unexpectedly. "
                        "Repeated crashes are often caused by a faulty driver or an outdated "
                        "version of the program.",
            target=app, evidence=_event_evidence(events), details={"application": app},
        ))
    return findings


# ---------------------------------------------------------------------------
# Network
# ---------------------------------------------------------------------------

def _network_findings(data: NetworkData, now: str) -> list[Finding]:
    findings: list[Finding] = []
    if data.offline:
        findings.append(Finding(
            category=Category.NETWORK, severity=Severity.INFO, kind="network.offline",
            title="This PC is not connected to a network",
            explanation="No connected network adapter has a route to the internet, so the network "
                        "tests were skipped. Connect a cable or Wi-Fi and scan again to check the network.",
            target="network",
            evidence=[Evidence("WMI Win32_NetworkAdapter", now,
                               "no connected adapter with a default gateway")],
        ))
        return findings

    adapters = {a.name: a for a in data.adapters}
    for adapter in data.adapters:
        if adapter.connected and adapter.has_apipa:
            findings.append(Finding(
                category=Category.NETWORK, severity=Severity.WARNING, kind="network.apipa",
                title=f"{adapter.name} did not get an address from the router",
                explanation=f"{adapter.name} gave itself a 169.254.x.x address, which means the router "
                            "did not answer its request for an address (DHCP). "
                            "Renewing the lease asks again.",
                target=adapter.name, fix_id="FIX-NET-04",
                details={"adapter": adapter.name, "guid": adapter.guid},
                evidence=[Evidence("WMI Win32_NetworkAdapterConfiguration", now,
                                   f"IPv4 {', '.join(adapter.ipv4_addresses)}")],
            ))

    for check in data.gateway_checks:
        if check.reachable or check.error:
            continue  # check.error = the test itself could not run (category incomplete)
        findings.append(Finding(
            category=Category.NETWORK, severity=Severity.WARNING,
            kind="network.gateway_unreachable",
            title=f"The router ({check.gateway}) is not answering on {check.adapter}",
            explanation="Your PC could not reach its router, so nothing beyond it will work either. "
                        "Turning the adapter off and on again often clears this.",
            target=check.adapter, fix_id="FIX-NET-03",
            details={"adapter": check.adapter, "gateway": check.gateway},
            evidence=[Evidence("ICMP echo (IcmpSendEcho)", now,
                               f"no reply from {check.gateway} within 2 s per attempt")],
        ))

    for check in data.dns_checks:
        if check.resolved:
            continue
        adapter = adapters.get(check.adapter)
        static = bool(adapter and adapter.static_dns_servers
                      and check.server in adapter.static_dns_servers)
        if check.answered:
            fix_id, problem = "FIX-NET-01", "answered but could not look up names"
            detail = f"replied with response code {check.response_code} for {data.test_host}"
        else:
            fix_id = "FIX-NET-02" if static else "FIX-NET-03"
            problem, detail = "is not answering", check.error or "no reply"
        findings.append(Finding(
            category=Category.NETWORK, severity=Severity.WARNING, kind="network.dns_failure",
            title=f"DNS server {check.server} {problem}",
            explanation="Your PC uses this server to turn website names into addresses, so pages may "
                        "not open even though the connection works. "
                        + ("It was set by hand, and switching back to automatic DNS usually fixes this."
                           if fix_id == "FIX-NET-02" else
                           "The suggested fix resets the cached or assigned DNS settings."),
            target=check.adapter, fix_id=fix_id,
            details={"adapter": check.adapter, "server": check.server, "static": static,
                     "guid": adapter.guid if adapter else ""},
            evidence=[Evidence("DNS query (UDP 53)", now, f"{check.server}: {detail}")],
        ))
    return findings


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def build_findings(results: Iterable[CollectionResult], config: AppConfig, now: str) -> list[Finding]:
    """Findings for every category that produced data (incomplete categories still count)."""
    findings: list[Finding] = []
    for result in results:
        data = result.data
        if isinstance(data, DiskData):
            findings += _disk_findings(data, config, now)
        elif isinstance(data, DriverData):
            findings += _driver_findings(data, now)
        elif isinstance(data, ProcessData):
            findings += _process_findings(data, config, now)
        elif isinstance(data, NetworkData) and data.adapters_read:
            findings += _network_findings(data, now)
    return findings
