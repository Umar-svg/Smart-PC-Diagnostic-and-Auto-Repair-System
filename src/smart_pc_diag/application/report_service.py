"""Builds the data for reports and the local API (FR-UI-002, FR-UI-003).

One function turns a stored scan into a plain dictionary that follows the
data model in SRS section 6.1. The JSON report, the HTML report and the local
API all use this same dictionary, so they can never disagree.
"""
from __future__ import annotations

import platform
from typing import Any

from .. import __version__
from ..common.catalogue import fix_info
from ..common.errors import NotFoundError
from ..common.models import ActionRecord, Finding, Scan
from ..common.timeutil import utc_now_iso
from .context import AppContext
from .history_service import recent_failure

REPORT_FORMAT_VERSION = 1


def _recommended_action(finding: Finding, failed: ActionRecord | None) -> str:
    """Plain-language next step shown in reports ("recommended actions")."""
    info = fix_info(finding.fix_id) if finding.fix_id else None
    if info is None:
        return "No automatic fix. Follow the explanation above."
    if failed is not None:
        return (f"{info.title} failed on this item before ({failed.action_id}); "
                f"it is offered again only with: fix {finding.finding_id} --force")
    return f"{info.title} ({info.fix_class.value}). Preview it with: fix {finding.finding_id} --dry-run"


def finding_to_dict(finding: Finding, failed: ActionRecord | None = None) -> dict[str, Any]:
    info = fix_info(finding.fix_id) if finding.fix_id else None
    return {
        "finding_id": finding.finding_id,
        "scan_id": finding.scan_id,
        "category": finding.category.value,
        "severity": finding.severity.value,
        "title": finding.title,
        "explanation": finding.explanation,
        "target": finding.target,
        "fix_id": finding.fix_id,
        "fix": None if info is None else {"title": info.title, "class": info.fix_class.value,
                                          "undo": info.undo_action, "needs_admin": info.needs_admin},
        "report_only": finding.report_only,
        "rule_id": finding.rule_id,
        "kind": finding.kind,
        "recommended_action": _recommended_action(finding, failed),
        "previously_failed_action": failed.action_id if failed else None,
        "evidence": [{"evidence_id": e.evidence_id, "source": e.source, "observed_at": e.observed_at,
                      "detail": e.detail} for e in finding.evidence],
    }


def scan_to_dict(scan: Scan) -> dict[str, Any]:
    return {
        "scan_id": scan.scan_id, "started_at": scan.started_at, "finished_at": scan.finished_at,
        "categories": [c.value for c in scan.categories], "status": scan.status.value,
        "category_results": [{"category": r.category.value, "complete": r.complete, "reason": r.reason}
                             for r in scan.category_results],
        "windows_user": scan.windows_user, "elevated": scan.elevated,
    }


def action_to_dict(action: ActionRecord) -> dict[str, Any]:
    return {
        "action_id": action.action_id, "finding_id": action.finding_id, "fix_id": action.fix_id,
        "target": action.target, "category": action.category.value, "state": action.state.value,
        "outcome": action.outcome.value, "message": action.message,
        "windows_user": action.windows_user, "elevated": action.elevated,
        "created_at": action.created_at, "updated_at": action.updated_at,
    }


def build_report(context: AppContext, scan_id: str | None = None) -> dict[str, Any]:
    """The full report for one scan (the latest by default)."""
    scan = context.scans.get(scan_id) if scan_id else context.scans.latest()
    if scan is None:
        raise NotFoundError("There are no scans yet. Run 'scan' first.")
    findings = [finding_to_dict(f, recent_failure(context, f)) for f in scan.findings]
    counts = {level: sum(1 for f in findings if f["severity"] == level)
              for level in ("Critical", "Warning", "Info")}
    return {
        "report_format": REPORT_FORMAT_VERSION,
        "generated_at": utc_now_iso(),
        "tool": {"name": "Smart PC Diagnostic and Auto-Repair System", "version": __version__},
        "computer": {"name": platform.node(), "windows": platform.platform()},
        "scan": scan_to_dict(scan),
        "summary": {"findings": len(findings), **{k.lower(): v for k, v in counts.items()},
                    "fixable": sum(1 for f in findings if not f["report_only"])},
        "findings": findings,
    }
