"""What every interface does when it starts (shared by the CLI and the GUI).

1. Housekeeping from SRS Table 30 (``maintenance.run_maintenance``).
2. Crash recovery (FR-ERR-005): every action a crash left half-done is handed
   to ``FixInvoker.recover``, which asks the person through the given UI.

The function returns plain messages; each interface decides how to show them.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .context import AppContext
from .fix_invoker import FixOutcome, FixUI, build_invoker
from .maintenance import run_maintenance


@dataclass
class StartupResult:
    notes: list[str] = field(default_factory=list)       # informational
    warnings: list[str] = field(default_factory=list)
    recoveries: list[FixOutcome] = field(default_factory=list)


def start_up(context: AppContext, ui: FixUI) -> StartupResult:
    result = StartupResult()
    report = run_maintenance(context)
    for action_id in report.expired_actions:
        result.notes.append(f"{action_id} can no longer be undone (its saved state expired).")
    if report.removed_quarantine:
        result.notes.append(f"Deleted {len(report.removed_quarantine)} expired quarantine folder(s).")
    result.warnings.extend(report.problems)
    if report.unfinished:
        invoker = build_invoker(context, ui)
        for action in report.unfinished:
            result.recoveries.append(invoker.recover(action.action_id))
    return result
