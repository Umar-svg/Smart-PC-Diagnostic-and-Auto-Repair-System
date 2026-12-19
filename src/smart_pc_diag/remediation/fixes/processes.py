"""FIX-PRC-01: end a not-responding program (best-effort, Table 12)."""
from __future__ import annotations

from ...common.models import Finding
from ..base import (
    FixCommand, FixNotApplicableError, FixPreview, PlannedChange, Snapshot, VerifyResult,
)
from ..registry import register

END_TIMEOUT_SECONDS = 10.0


def _same_user(owner: str | None, current_user: str) -> bool:
    """psutil reports 'PC\\alice'; Windows user name is 'alice'."""
    if not owner:
        return False
    return owner.split("\\")[-1].lower() == current_user.split("\\")[-1].lower()


@register
class EndNotRespondingProcess(FixCommand):
    fix_id = "FIX-PRC-01"

    def _process(self, finding: Finding):
        pid = finding.details.get("pid")
        if not isinstance(pid, int):
            raise FixNotApplicableError("The finding does not say which process to end.")
        info = self.context.processes.process_info(pid)
        expected = finding.details.get("name")
        if info is None or (expected and info.name.lower() != str(expected).lower()):
            raise FixNotApplicableError(f"{expected or 'The program'} (PID {pid}) is no longer "
                                        "running, so there is nothing to end. Scan again.")
        return info

    def needs_admin(self, finding: Finding) -> bool:
        """A standard user may end their own programs only (FR-AUT-004)."""
        try:
            info = self._process(finding)
        except FixNotApplicableError:
            return False
        return not _same_user(info.username, self.context.current_user)

    def preview(self, finding: Finding) -> FixPreview:
        info = self._process(finding)
        restart = " ".join(info.cmdline) if info.cmdline else (info.exe or "unknown")
        return FixPreview(
            [PlannedChange(f"Program {info.name} (PID {info.pid})", "running, not responding", "ended")],
            notes=[f"Undo starts it again with: {restart}"],
            warnings=["Any unsaved work in this program will be lost (best-effort fix)."])   # BR-06

    def snapshot(self, finding: Finding) -> Snapshot:
        info = self._process(finding)
        return {"pid": info.pid, "name": info.name, "create_time": info.create_time,
                "exe": info.exe, "cmdline": list(info.cmdline), "cwd": info.cwd}

    def execute(self, finding: Finding, snapshot: Snapshot) -> None:
        self.context.processes.end_process(snapshot["pid"], snapshot["create_time"], END_TIMEOUT_SECONDS)

    def verify(self, finding: Finding, snapshot: Snapshot) -> VerifyResult:
        running = self.context.processes.is_running(snapshot["pid"], snapshot["create_time"])
        return VerifyResult(not running, "the program has ended" if not running else "it is still running")

    def undo(self, snapshot: Snapshot) -> None:
        exe = snapshot.get("exe")
        if not exe:
            raise FixNotApplicableError("The program's path was not readable, so it cannot be restarted.")
        args = list(snapshot.get("cmdline") or [])[1:]
        self.context.processes.start_process(exe, args, snapshot.get("cwd"))

    def manual_recovery(self, snapshot: Snapshot) -> list[str]:
        return [f"Start {snapshot.get('name')} again from the Start menu"
                + (f" or run: {snapshot.get('exe')}" if snapshot.get("exe") else "") + "."]
