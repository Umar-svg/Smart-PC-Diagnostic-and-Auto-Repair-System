"""Runs fixes safely: snapshot, journal, apply, verify, and roll back on failure."""
from __future__ import annotations

from dataclasses import dataclass

from .fix import Finding, Fix, Reversibility
from .journal import Journal


@dataclass
class FixResult:
    status: str            # applied | undone | rolled_back | error | skipped | dry_run
    message: str = ""
    entry_id: int | None = None


class Engine:
    def __init__(self, journal: Journal, fixes: dict[str, Fix]) -> None:
        self.journal = journal
        self.fixes = fixes

    def run_fix(self, finding: Finding, dry_run: bool = False) -> FixResult:
        fix = self.fixes.get(finding.fix_id) if finding.fix_id else None
        if fix is None or fix.reversibility == Reversibility.REPORT_ONLY:
            return FixResult("skipped", "No automatic fix for this finding.")

        if dry_run:
            return FixResult("dry_run", fix.description)

        try:
            snapshot = fix.snapshot(finding)
        except Exception as exc:  # nothing has been changed yet
            return FixResult("error", f"Could not take snapshot, nothing changed: {exc}")

        entry_id = self.journal.open_entry(fix.fix_id, finding, snapshot)

        try:
            fix.apply(finding, snapshot)
        except Exception as exc:
            return self._roll_back(fix, finding, snapshot, entry_id, f"apply failed: {exc}")

        try:
            ok = fix.verify(finding)
        except Exception as exc:
            return self._roll_back(fix, finding, snapshot, entry_id, f"verify crashed: {exc}")
        if not ok:
            return self._roll_back(fix, finding, snapshot, entry_id, "verification failed")

        self.journal.set_status(entry_id, "applied")
        return FixResult("applied", fix.description, entry_id)

    def undo(self, entry_id: int) -> FixResult:
        entry = self.journal.get(entry_id)
        if entry is None:
            return FixResult("error", f"No journal entry {entry_id}.")
        if entry["status"] != "applied":
            return FixResult("error", f"Entry {entry_id} is '{entry['status']}', only applied fixes can be undone.")
        fix = self.fixes.get(entry["fix_id"])
        if fix is None:
            return FixResult("error", f"Fix '{entry['fix_id']}' is not registered.")
        try:
            fix.undo(entry["finding"], entry["snapshot"])
        except Exception as exc:
            self.journal.set_status(entry_id, "applied", f"undo failed: {exc}")
            return FixResult("error", f"Undo failed: {exc}", entry_id)
        self.journal.set_status(entry_id, "undone")
        return FixResult("undone", "Fix undone.", entry_id)

    def _roll_back(self, fix: Fix, finding: Finding, snapshot: dict, entry_id: int, reason: str) -> FixResult:
        try:
            fix.undo(finding, snapshot)
        except Exception as exc:
            msg = f"{reason}; automatic rollback ALSO failed: {exc}"
            self.journal.set_status(entry_id, "error", msg)
            return FixResult("error", msg, entry_id)
        self.journal.set_status(entry_id, "rolled_back", reason)
        return FixResult("rolled_back", reason, entry_id)
