"""Housekeeping that runs every time the program starts (SRS Table 30).

* Snapshots older than 30 days are deleted; their actions become "expired"
  and can no longer be undone.
* Quarantine folders older than the retention period (14 days by default,
  1-90 configurable) are permanently deleted, as Table 30 specifies. A fix
  whose quarantine is gone can no longer be undone either, so its action is
  marked "expired" at the same moment (decision D41).
* Anything belonging to an action whose undo failed is kept until the
  problem is resolved.
* Only the newest 50 scans are kept.
* Actions left half-done by a crash are reported, so the CLI can offer to
  undo them (FR-ERR-005); that part is done by ``FixInvoker.recover``.

Every step is defensive: a problem is reported and the next step still runs.
Nothing here runs when the audit log cannot be written.
"""
from __future__ import annotations

import logging
import os
import shutil
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..common.errors import SmartPcDiagError
from ..common.models import ActionRecord, ActionState, Outcome
from ..common.timeutil import to_iso, utc_now
from .context import AppContext

log = logging.getLogger(__name__)

QUARANTINE_FIX = "FIX-DSK-01"


@dataclass
class MaintenanceReport:
    expired_actions: list[str] = field(default_factory=list)
    removed_quarantine: list[str] = field(default_factory=list)
    removed_scans: int = 0
    unfinished: list[ActionRecord] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def quarantine_age_start(folder: Path) -> datetime:
    """When a quarantine folder was made: from its name (20261209T170000-ab12cd34) or its timestamp."""
    try:
        return datetime.strptime(folder.name[:15], "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return datetime.fromtimestamp(folder.stat().st_mtime, tz=timezone.utc)


def _expire(ctx: AppContext, action: ActionRecord, reason: str, report: MaintenanceReport) -> None:
    ctx.actions.transition(action.action_id, ActionState.EXPIRED, Outcome.EXPIRED, reason)
    ctx.actions.delete_snapshot(action.action_id)
    report.expired_actions.append(action.action_id)


def _expire_snapshots(ctx: AppContext, now: datetime, report: MaintenanceReport) -> None:
    for action in ctx.actions.applied_with_expired_snapshots(to_iso(now)):
        _expire(ctx, action, "snapshot older than the retention period", report)


def _sweep_quarantine(ctx: AppContext, now: datetime, report: MaintenanceReport) -> None:
    root = ctx.config.quarantine_dir
    if not root.is_dir():
        return
    limit = timedelta(days=ctx.config.remediation.quarantine_retention_days)
    owners = {os.path.normcase(os.path.realpath(snap.prior_state.get("quarantine", ""))): (action, snap)
              for action, snap in ctx.actions.snapshots_of_fix(QUARANTINE_FIX)}
    real_root = os.path.realpath(root)
    for folder in sorted(root.iterdir()):
        if folder.is_symlink() or not folder.is_dir():
            continue                                  # never follow a link out of the quarantine
        real = os.path.realpath(folder)
        if os.path.dirname(real) != real_root or now - quarantine_age_start(folder) <= limit:
            continue
        owner = owners.get(os.path.normcase(real))
        if owner and owner[0].state is ActionState.UNDO_FAILED:
            continue                                  # kept until resolved (Table 30)
        if owner and owner[0].state is ActionState.APPLIED:
            _expire(ctx, owner[0], "quarantine retention period ended", report)
        try:
            shutil.rmtree(real)
        except OSError as exc:
            report.problems.append(f"Could not delete expired quarantine {folder.name}: {exc}")
            continue
        report.removed_quarantine.append(folder.name)


def run_maintenance(ctx: AppContext, now: datetime | None = None) -> MaintenanceReport:
    report = MaintenanceReport()
    now = now or utc_now()
    if not ctx.database.is_writable():
        report.problems.append("The audit log is read-only, so start-up maintenance was skipped.")
        report.unfinished = ctx.actions.unfinished()
        return report
    for step in (_expire_snapshots, _sweep_quarantine):
        try:
            step(ctx, now, report)
        except (SmartPcDiagError, sqlite3.Error, OSError) as exc:
            log.warning("Maintenance step %s failed: %s", step.__name__, exc)
            report.problems.append(f"Maintenance step failed: {exc}")
    try:
        report.removed_scans = ctx.scans.enforce_retention(ctx.config.scan_retention_count)
    except (SmartPcDiagError, sqlite3.Error) as exc:
        report.problems.append(f"Old scans could not be removed: {exc}")
    report.unfinished = ctx.actions.unfinished()
    return report
