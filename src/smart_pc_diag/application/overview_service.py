"""Read-only summaries for the GUI dashboard, findings and history pages.

Everything here is computed from what is already stored (scans, findings,
action records) or read live from the machine. Nothing is estimated or
invented: when a value is unknown the result says so.

Health score
------------
Not part of the SRS; it is a simple, documented summary of the latest scan so
a person can see at a glance whether anything needs attention::

    score = 100 - 25 x open Critical - 10 x open Warning - 2 x open Info   (never below 0)

"Open" means the finding has not been fixed since the scan (see
``finding_status``). Bands: 85-100 Good, 60-84 Fair, 0-59 Needs attention.
The formula is shown in the GUI next to the number.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..common.models import ActionRecord, ActionState, Category, Finding, Scan, Severity
from ..common.timeutil import from_iso
from .context import AppContext

QUICK_SCAN = (Category.DISK, Category.DRIVERS, Category.NETWORK)   # skips the 10 s CPU sample
FULL_SCAN = tuple(Category)

HEALTH_WEIGHTS = {Severity.CRITICAL: 25, Severity.WARNING: 10, Severity.INFO: 2}
HEALTH_FORMULA = "100 - 25 per Critical - 10 per Warning - 2 per Info (open findings only)"


# ---------------------------------------------------------------- finding status

OPEN, FIXED, IN_PROGRESS, FIX_FAILED, UNDONE, UNDO_FAILED = (
    "Open", "Fixed", "In progress", "Fix failed", "Undone", "Undo failed")

_STATUS_BY_STATE = {
    ActionState.APPLIED: FIXED,
    ActionState.EXPIRED: FIXED,            # still fixed, only the undo window has closed
    ActionState.ROLLED_BACK: FIX_FAILED,
    ActionState.UNDONE: UNDONE,
    ActionState.UNDO_FAILED: UNDO_FAILED,
    ActionState.DECLINED: OPEN,
    ActionState.CANCELLED: OPEN,
    ActionState.PROPOSED: OPEN,
    ActionState.CONFIRMED: IN_PROGRESS,
    ActionState.SNAPSHOT_SAVED: IN_PROGRESS,
    ActionState.APPLYING: IN_PROGRESS,
    ActionState.VERIFYING: IN_PROGRESS,
}


def status_from_actions(actions: list[ActionRecord]) -> str:
    """Status of a finding given its actions (newest first)."""
    for action in actions:
        if action.state in (ActionState.DECLINED, ActionState.CANCELLED, ActionState.PROPOSED):
            continue     # asking and saying no does not change the finding
        return _STATUS_BY_STATE[action.state]
    return OPEN


def finding_status(context: AppContext, finding: Finding) -> str:
    if finding.finding_id is None:
        return OPEN
    return status_from_actions(context.actions.for_finding(finding.finding_id))


def is_open(status: str) -> bool:
    return status in (OPEN, FIX_FAILED, UNDONE, UNDO_FAILED)


# ---------------------------------------------------------------- health score

@dataclass(frozen=True)
class HealthScore:
    score: int
    label: str
    open_counts: dict[str, int]
    formula: str = HEALTH_FORMULA


def health_score(findings_with_status: list[tuple[Finding, str]]) -> HealthScore:
    counts = {s.value: 0 for s in Severity}
    for finding, status in findings_with_status:
        if is_open(status):
            counts[finding.severity.value] += 1
    penalty = sum(HEALTH_WEIGHTS[s] * counts[s.value] for s in Severity)
    score = max(0, 100 - penalty)
    label = "Good" if score >= 85 else "Fair" if score >= 60 else "Needs attention"
    return HealthScore(score, label, counts)


# ---------------------------------------------------------------- scan summaries

@dataclass(frozen=True)
class ScanSummary:
    scan_id: str
    started_at: str
    finished_at: str | None
    categories: list[str]
    status: str
    findings: int
    critical: int
    warning: int
    info: int
    elevated: bool

    @property
    def duration_seconds(self) -> float | None:
        if not self.finished_at:
            return None
        return max(0.0, (from_iso(self.finished_at) - from_iso(self.started_at)).total_seconds())

    @property
    def scan_type(self) -> str:
        cats = set(self.categories)
        if cats == {c.value for c in FULL_SCAN}:
            return "Full"
        if cats == {c.value for c in QUICK_SCAN}:
            return "Quick"
        return "Custom"


def list_scan_summaries(context: AppContext, limit: int = 50) -> list[ScanSummary]:
    return [ScanSummary(scan_id=r["scan_id"], started_at=r["started_at"], finished_at=r["finished_at"],
                        categories=r["categories"], status=r["status"], findings=r["findings"],
                        critical=r["critical"], warning=r["warning"], info=r["info"],
                        elevated=r["elevated"])
            for r in context.scans.summaries(limit)]


# ---------------------------------------------------------------- dashboard

@dataclass
class Overview:
    """Everything the dashboard shows that comes from the audit log."""

    latest_scan: Scan | None
    findings: list[tuple[Finding, str]] = field(default_factory=list)
    health: HealthScore | None = None
    pending_repairs: int = 0          # open findings that have an automatic fix
    applied_repairs: int = 0          # actions currently applied (undo still possible)
    scan_count: int = 0


def build_overview(context: AppContext) -> Overview:
    latest = context.scans.latest()
    overview = Overview(latest_scan=latest, scan_count=context.scans.count())
    if latest is None:
        return overview
    overview.findings = [(f, finding_status(context, f)) for f in latest.findings]
    overview.health = health_score(overview.findings)
    overview.pending_repairs = sum(1 for f, s in overview.findings if f.fix_id and is_open(s))
    overview.applied_repairs = sum(
        1 for a in context.actions.history() if a.state is ActionState.APPLIED)
    return overview
