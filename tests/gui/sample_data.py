"""Sample audit-log contents for GUI tests and screenshots ONLY.

Never imported by the application. The findings imitate what the real
collectors produce (titles and evidence written the same way) so the pages can
be checked with realistic text lengths. Live CPU/memory/drive readings in
screenshots are real readings of the test machine.
"""
from __future__ import annotations

from datetime import timedelta

from smart_pc_diag.common.models import (
    ActionRecord, ActionState, Category, CategoryResult, Evidence, Finding, Outcome, Scan, ScanStatus,
    Severity, Snapshot,
)
from smart_pc_diag.common.timeutil import iso_after, to_iso, utc_now


def _ago(**delta) -> str:
    return to_iso(utc_now() - timedelta(**delta))


def _scan(started: str, seconds: float, categories, findings, status=ScanStatus.COMPLETED, results=None):
    finished = to_iso(utc_now().fromisoformat(started) + timedelta(seconds=seconds))
    return Scan(started_at=started, finished_at=finished, categories=list(categories), status=status,
                findings=findings, windows_user="Umer", elevated=True,
                category_results=results or [CategoryResult(c, True) for c in categories])


def seed(context) -> dict[str, str]:
    """Write three scans and a few repair actions; returns useful IDs."""
    full = list(Category)
    quick = [Category.DISK, Category.DRIVERS, Category.NETWORK]
    old = context.scans.save(_scan(_ago(days=3, hours=2), 14.2, full, [
        Finding(Category.NETWORK, Severity.WARNING, "DNS server not answering",
                "The DNS server 192.168.1.1 on Wi-Fi did not answer a lookup of www.microsoft.com "
                "within 3 seconds.", "Wi-Fi", [Evidence("DNS test", _ago(days=3, hours=2), "no answer after 3.0 s")],
                fix_id="FIX-NET-01", kind="network.dns_failed"),
    ]))
    context.scans.save(_scan(_ago(days=1, hours=5), 3.6, quick, [], ScanStatus.INCOMPLETE, [
        CategoryResult(Category.DISK, False, "SMART status needs administrator rights (access denied)"),
        CategoryResult(Category.DRIVERS, True), CategoryResult(Category.NETWORK, True)]))
    t = _ago(hours=2, minutes=14)
    latest = context.scans.save(_scan(t, 13.8, full, [
        Finding(Category.DRIVERS, Severity.CRITICAL, "Display driver keeps crashing",
                "The display driver stopped responding 4 times in the last 7 days, and Windows recorded "
                "an application crash within 10 minutes of two of them. Rolling back the driver usually helps.",
                "NVIDIA GeForce GTX 1650", [
                    Evidence("System event log", _ago(days=1), "Display driver nvlddmkm stopped responding "
                             "and has successfully recovered. (event 4101)"),
                    Evidence("System event log", _ago(days=2), "Display driver nvlddmkm stopped responding "
                             "and has successfully recovered. (event 4101)"),
                    Evidence("Application event log", _ago(days=2), "Faulting application name: game.exe"),
                ], fix_id="FIX-DRV-02", rule_id="R-001", kind="driver.display_crash"),
        Finding(Category.DISK, Severity.WARNING, "Low disk space on C:",
                "Drive C: has 11.8% free (28.1 GB of 237.9 GB). Below 15% Windows updates and the page "
                "file can start to fail.", "C:", [
                    Evidence("WMI Win32_LogicalDisk", t, "C: 28.1 GB free of 237.9 GB (11.8%)")],
                fix_id="FIX-DSK-01", kind="disk.low_space"),
        Finding(Category.NETWORK, Severity.WARNING, "DNS server not answering",
                "The DNS server 192.168.1.1 on Wi-Fi did not answer a lookup of www.microsoft.com within "
                "3 seconds. Web pages may load slowly or not at all.", "Wi-Fi", [
                    Evidence("DNS test", t, "no answer after 3.0 s"),
                    Evidence("DNS test", t, "second attempt: no answer after 3.0 s")],
                fix_id="FIX-NET-01", kind="network.dns_failed"),
        Finding(Category.DRIVERS, Severity.WARNING, "Driver failed to start during boot",
                "Windows reported that a boot-start or system-start driver did not load (event 7026). "
                "No automatic fix exists; check the driver named in the evidence.", "System event 7026", [
                    Evidence("System event log", _ago(hours=9), "The following boot-start or system-start "
                             "driver(s) did not load: dam")], kind="driver.event.boot_driver"),
        Finding(Category.PROCESSES, Severity.INFO, "High memory use by chrome.exe",
                "chrome.exe (PID 11840) used 27% of memory on average during the 10-second sample. This is "
                "reported for information; no fix is applied to busy programs.", "chrome.exe (PID 11840)", [
                    Evidence("psutil sample", t, "average 27.4% memory over 10 s")], kind="process.high_memory"),
    ]))
    ids = {"latest": latest.scan_id, "old": old.scan_id}
    now = to_iso(utc_now())
    old_finding = old.findings[0]
    applied = context.actions.create(ActionRecord("FIX-NET-01", "Wi-Fi", Category.NETWORK, "Umer", True,
                                                  _ago(days=3), _ago(days=3), finding_id=old_finding.finding_id))
    for state in (ActionState.CONFIRMED, ActionState.SNAPSHOT_SAVED):
        context.actions.transition(applied.action_id, state)
    context.actions.save_snapshot(Snapshot(applied.action_id, {"cache": "flushed"}, now, iso_after(27)))
    for state in (ActionState.APPLYING, ActionState.VERIFYING):
        context.actions.transition(applied.action_id, state)
    context.actions.transition(applied.action_id, ActionState.APPLIED, Outcome.SUCCESS, "DNS lookups work again")
    declined = context.actions.create(ActionRecord("FIX-DSK-01", "C:", Category.DISK, "Umer", True, _ago(hours=1),
                                                   _ago(hours=1), finding_id=latest.findings[1].finding_id))
    context.actions.transition(declined.action_id, ActionState.DECLINED, Outcome.DECLINED, "user said no")
    ids["applied_action"] = applied.action_id
    return ids
