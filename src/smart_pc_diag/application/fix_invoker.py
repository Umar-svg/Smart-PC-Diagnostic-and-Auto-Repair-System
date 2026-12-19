"""Runs fixes and undos safely: the Invoker of the Command pattern.

``apply`` follows SRS Table 13 step by step:

    Preconditions                         Processing
    - finding is in the latest scan        1. earlier failure on this target? (FR-LOG-002)
      and has a fix (BR-04)                2. show what will change, the fix class and the
    - one change at a time (FR-REM-010)       undo action; stop here for --dry-run (FR-REM-002)
    - audit log writable (FR-ERR-004)      3. ask; record "declined" on no (FR-REM-001)
    - admin rights if needed (FR-AUT-002)  4. driver fix -> restore point or cancel (FR-REM-008)
                                           5. save snapshot or cancel (FR-REM-003, BR-02)
                                           6. execute (120 s limit), then verify (FR-REM-004)
                                           7. success -> "applied"; error, timeout or failed
                                              check -> undo from snapshot (FR-REM-005,
                                              FR-ERR-002); undo fails -> manual steps (FR-ERR-003)

The invoker never needs to know what a fix does; it only calls the command's
methods. That is what keeps every fix equally safe.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from typing import Protocol, TypeVar

from ..audit import EventType
from ..common.errors import NotFoundError, SmartPcDiagError
from ..common.models import (
    ActionRecord, ActionState, Finding, FixClass, Outcome, Snapshot as SnapshotRecord,
    parse_action_id,
)
from ..common.timeutil import from_iso, iso_after, iso_before, utc_now, utc_now_iso
from ..remediation import FixCommand, FixNotApplicableError, FixPreview, VerifyResult, create_command
from ..windows.restore_point import RestorePointCreator
from .context import AppContext
from .operation_lock import OperationBusyError, OperationLock

log = logging.getLogger(__name__)
T = TypeVar("T")


# Test hooks for the VM test plan (SRS Table 33 mentions "a test hook that makes
# verification fail"). They can only make a fix wait or roll back, never do more.
TEST_HOOK_FAIL_VERIFY = "SMART_PC_DIAG_TEST_FAIL_VERIFY"        # "1": the check after a fix fails
TEST_HOOK_PAUSE = "SMART_PC_DIAG_TEST_PAUSE_AFTER_EXECUTE"      # seconds (max 60) to wait while "applying"


def _test_pause_seconds() -> float:
    try:
        return max(0.0, min(60.0, float(os.environ.get(TEST_HOOK_PAUSE, "0"))))
    except ValueError:
        return 0.0


class FixUI(Protocol):
    """How the invoker talks to the person (the CLI prints and asks; tests script it)."""

    def show(self, text: str) -> None: ...

    def confirm(self, question: str) -> bool: ...


@dataclass
class FixOutcome:
    status: str          # applied, dry-run, declined, refused, cancelled, rolled back, undo failed,
    #                      undone, expired
    message: str
    action_id: str | None = None
    manual_steps: list[str] = field(default_factory=list)

    @property
    def succeeded(self) -> bool:
        return self.status in ("applied", "dry-run", "declined", "undone")


class _Timeout(SmartPcDiagError):
    pass


def describe_preview(command: FixCommand, finding: Finding, preview: FixPreview,
                     needs_admin: bool) -> str:
    """The text shown before asking (NFR-USA-003: class and undo action before yes/no)."""
    info = command.info
    lines = [f"Fix {info.fix_id}: {info.title}", f"For finding {finding.finding_id}: {finding.title}",
             "", "What will change:"]
    lines += [f"  - {c.item}: {c.current}  ->  {c.new}" for c in preview.changes]
    lines += ["", f"Fix class: {info.fix_class.value}", f"Undo: {info.undo_action}"]
    if needs_admin:
        lines.append("Needs administrator rights.")
    lines += [f"Note: {n}" for n in preview.notes]
    if info.fix_class is FixClass.BEST_EFFORT:   # BR-06
        lines.append("WARNING: this is a best-effort fix; undo cannot fully restore everything.")
    lines += [f"WARNING: {w}" for w in preview.warnings]
    return "\n".join(lines)


class FixInvoker:
    def __init__(self, context: AppContext, ui: FixUI, *,
                 command_factory: Callable[[str], FixCommand],
                 restore_points: RestorePointCreator, lock: OperationLock) -> None:
        self._ctx = context
        self._ui = ui
        self._commands = command_factory
        self._restore_points = restore_points
        self._lock = lock
        self._timeout = context.config.remediation.fix_timeout_seconds

    # ------------------------------------------------------------------ apply

    def apply(self, finding_id: str, *, dry_run: bool = False, force: bool = False) -> FixOutcome:
        try:
            finding, command = self._finding_and_command(finding_id, force)
            preview = command.preview(finding)
        except (FixNotApplicableError, NotFoundError, _Refused) as exc:
            return self._refused(str(exc), finding_id=finding_id)

        needs_admin = command.needs_admin(finding)
        self._ui.show(describe_preview(command, finding, preview, needs_admin))
        if dry_run:
            return FixOutcome("dry-run", "Dry run only: nothing was changed.")

        if needs_admin and not self._ctx.is_admin:      # FR-AUT-002
            return self._refused("This fix needs administrator rights. Open a terminal with "
                                 "'Run as administrator' and try again. Nothing was changed.",
                                 finding_id=finding_id, fix_id=command.fix_id, target=finding.target)
        if not self._ctx.database.is_writable():        # FR-ERR-004
            return FixOutcome("refused", "The audit log cannot be written, so no fix may run. "
                                         "Nothing was changed.")
        try:
            with self._lock:                            # FR-REM-010
                return self._run(command, finding, needs_admin)
        except OperationBusyError as exc:
            return self._refused(str(exc), finding_id=finding_id, fix_id=command.fix_id,
                                 target=finding.target)

    def _finding_and_command(self, finding_id: str, force: bool) -> tuple[Finding, FixCommand]:
        latest = self._ctx.scans.latest()
        finding = self._ctx.scans.get_finding(finding_id)
        if latest is None or finding.scan_id != latest.scan_id:
            raise _Refused(f"{finding_id} is from an older scan. Run 'scan' again and use the new ID.")
        if finding.fix_id is None:                       # BR-04, even with --force
            raise _Refused(f"{finding_id} is report-only: no automatic fix exists for it.")
        command = self._commands(finding.fix_id)
        lookback = iso_before(self._ctx.config.remediation.failed_fix_lookback_days)
        earlier = self._ctx.actions.failed_since(finding.fix_id, finding.target, lookback)
        if earlier and not force:                        # FR-LOG-002, BR-05
            raise _Refused(f"{finding.fix_id} already failed on '{finding.target}' "
                           f"({earlier[0].action_id}, {earlier[0].outcome.value}) in the last 30 days, "
                           "so it is not offered again. Add --force to try anyway.")
        return finding, command

    def _run(self, command: FixCommand, finding: Finding, needs_admin: bool) -> FixOutcome:
        actions, now = self._ctx.actions, utc_now_iso()
        action = actions.create(ActionRecord(
            fix_id=command.fix_id, target=finding.target, category=finding.category,
            windows_user=self._ctx.windows_user, elevated=self._ctx.is_admin,
            created_at=now, updated_at=now, finding_id=finding.finding_id))
        action_id = action.action_id

        info = command.info
        question = (f"Apply {info.fix_id} ({info.fix_class.value}; undo: {info.undo_action})?")
        if not self._ui.confirm(question):               # FR-REM-001, BR-01
            actions.transition(action_id, ActionState.DECLINED, Outcome.DECLINED, "user said no")
            return FixOutcome("declined", "Nothing was changed.", action_id)
        actions.transition(action_id, ActionState.CONFIRMED)

        restore_point_id = None
        if command.restore_point_required:               # FR-REM-008, BR-03
            self._ui.show("Creating a Windows restore point (this can take a minute)...")
            try:
                restore_point_id = self._restore_points.create(f"Smart PC Diagnostic {action_id}")
            except SmartPcDiagError as exc:
                actions.transition(action_id, ActionState.CANCELLED, Outcome.CANCELLED, str(exc))
                return FixOutcome("cancelled", f"{exc} The driver fix was cancelled; nothing was changed.",
                                  action_id)
            self._event(EventType.RESTORE_POINT, action, outcome=str(restore_point_id))

        try:                                             # FR-REM-003, BR-02
            state = command.snapshot(finding)
            state["_needs_admin"] = needs_admin         # FR-AUT-003: undo needs the same rights
            actions.save_snapshot(SnapshotRecord(
                action_id=action_id, prior_state=state, created_at=utc_now_iso(),
                expires_at=iso_after(self._ctx.config.remediation.snapshot_retention_days),
                restore_point_id=restore_point_id))
        except (SmartPcDiagError, OSError, sqlite3.Error) as exc:
            actions.transition(action_id, ActionState.CANCELLED, Outcome.CANCELLED,
                               f"snapshot failed: {exc}")
            return FixOutcome("cancelled", f"The current state could not be saved ({exc}), so the fix "
                                           "did not start. Nothing was changed.", action_id)
        actions.transition(action_id, ActionState.SNAPSHOT_SAVED)

        actions.transition(action_id, ActionState.APPLYING)
        try:
            self._with_timeout(lambda: command.execute(finding, state))
            self._event(EventType.FIX_EXECUTED, action, outcome="done")
            pause = _test_pause_seconds()
            if pause:
                self._ui.show(f"TEST HOOK: pausing {pause:.0f} s in the 'applying' state.")
                time.sleep(pause)
        except Exception as exc:                         # FR-ERR-002: error or timeout
            log.warning("Fix %s failed: %s", action_id, exc)
            return self._roll_back(command, action, state, Outcome.FAILED_ROLLED_BACK,
                                   f"the fix failed: {exc}")

        actions.transition(action_id, ActionState.VERIFYING)
        try:
            check = self._with_timeout(lambda: command.verify(finding, state))
        except Exception as exc:
            check = VerifyResult(False, f"the check itself failed: {exc}")
        if os.environ.get(TEST_HOOK_FAIL_VERIFY) == "1":
            check = VerifyResult(False, f"forced by the test hook {TEST_HOOK_FAIL_VERIFY}")
        self._event(EventType.VERIFICATION, action, outcome="passed" if check.ok else "failed",
                    detail=check.detail)
        if not check.ok:                                 # FR-REM-005
            return self._roll_back(command, action, state, Outcome.ROLLED_BACK,
                                   f"the check after the fix failed: {check.detail}")

        actions.transition(action_id, ActionState.APPLIED, Outcome.SUCCESS, check.detail)
        return FixOutcome("applied", f"Fixed: {check.detail}. To reverse it: undo {action_id}", action_id)

    def _roll_back(self, command: FixCommand, action: ActionRecord, state: dict,
                   outcome: Outcome, reason: str) -> FixOutcome:
        action_id = action.action_id
        try:
            self._with_timeout(lambda: command.undo(state))
            restored = command.verify_undo(state)
            if not restored.ok:
                raise SmartPcDiagError(restored.detail)
        except Exception as exc:                         # FR-ERR-003
            steps = command.manual_recovery(state)
            self._event(EventType.ROLLBACK, action, outcome="failed", detail=str(exc))
            self._ctx.actions.transition(action_id, ActionState.UNDO_FAILED, Outcome.UNDO_FAILED,
                                         f"{reason}; automatic undo also failed: {exc}")
            return FixOutcome("undo failed", f"{reason}. Automatic undo also failed ({exc}). "
                                             "The saved state is kept; follow these steps:",
                              action_id, steps)
        self._event(EventType.ROLLBACK, action, outcome="restored", detail=reason)
        self._ctx.actions.transition(action_id, ActionState.ROLLED_BACK, outcome, reason)
        return FixOutcome("rolled back", f"{reason[0].upper()}{reason[1:]}. The change was undone "
                                         "automatically and the previous state is back.", action_id)

    # ------------------------------------------------------------------- undo

    def undo(self, action_id: str) -> FixOutcome:
        actions = self._ctx.actions
        try:
            action = actions.get(action_id)
        except NotFoundError as exc:
            return FixOutcome("refused", str(exc))
        if action.state is not ActionState.APPLIED:      # FR-REM-006
            return self._undo_refused(action, f"{action_id} is '{action.state.value}'; only applied "
                                              "fixes can be undone.")
        snapshot = actions.get_snapshot(action_id)
        if snapshot is None:
            return self._undo_refused(action, f"{action_id} has no saved state to restore.")
        if from_iso(snapshot.expires_at) < utc_now():    # Table 30
            actions.transition(action_id, ActionState.EXPIRED, Outcome.EXPIRED, "snapshot expired")
            return FixOutcome("expired", f"The saved state of {action_id} expired after 30 days, "
                                         "so it can no longer be undone.", action_id)
        state = snapshot.prior_state
        if state.get("_needs_admin") and not self._ctx.is_admin:   # FR-AUT-003
            return self._undo_refused(action, "This fix needed administrator rights, so undoing it does "
                                              "too. Open a terminal with 'Run as administrator'.")
        if not self._ctx.database.is_writable():
            return FixOutcome("refused", "The audit log cannot be written, so no undo may run.")

        command = self._commands(action.fix_id)
        try:
            with self._lock:
                if not self._ui.confirm(f"Undo {action_id} ({command.info.title} on {action.target}): "
                                        f"{command.info.undo_action}?"):
                    self._event(EventType.UNDO, action, outcome="declined")
                    return FixOutcome("declined", "Nothing was changed.", action_id)
                try:
                    self._with_timeout(lambda: command.undo(state))
                    check = command.verify_undo(state)
                    if not check.ok:
                        raise SmartPcDiagError(check.detail)
                except Exception as exc:                 # FR-ERR-003
                    self._event(EventType.UNDO, action, outcome="failed", detail=str(exc))
                    actions.transition(action_id, ActionState.UNDO_FAILED, Outcome.UNDO_FAILED, str(exc))
                    return FixOutcome("undo failed", f"Undo failed ({exc}). The saved state is kept; "
                                                     "follow these steps:", action_id,
                                      command.manual_recovery(state))
                self._event(EventType.UNDO, action, outcome="restored", detail=check.detail)
                actions.transition(action_id, ActionState.UNDONE, Outcome.UNDONE, check.detail)
                return FixOutcome("undone", f"Undone: {check.detail}.", action_id)
        except OperationBusyError as exc:
            return self._undo_refused(action, str(exc))

    # -------------------------------------------------------- crash recovery

    def recover(self, action_id: str) -> FixOutcome:
        """Deal with an action a crash or power cut left half-done (FR-ERR-005).

        * confirmed / snapshot saved: the change never started, so the action is
          simply marked "cancelled".
        * applying / verifying: the system may be half-changed, so the person is
          asked whether to undo it from the snapshot.
        """
        actions = self._ctx.actions
        action = actions.get(action_id)
        if action.state in (ActionState.CONFIRMED, ActionState.SNAPSHOT_SAVED):
            actions.transition(action_id, ActionState.CANCELLED, Outcome.CANCELLED,
                               "interrupted before the change started")
            return FixOutcome("cancelled", f"{action_id} was interrupted before it changed anything; "
                                           "it is now marked cancelled.", action_id)
        if action.state not in (ActionState.APPLYING, ActionState.VERIFYING):
            return FixOutcome("refused", f"{action_id} is not an interrupted action.", action_id)

        snapshot = actions.get_snapshot(action_id)
        command = self._commands(action.fix_id)
        if snapshot is None:      # should not happen: the snapshot is saved before "applying"
            actions.transition(action_id, ActionState.UNDO_FAILED, Outcome.UNDO_FAILED, "no snapshot found")
            return FixOutcome("undo failed", f"{action_id} was interrupted and has no saved state.",
                              action_id, command.manual_recovery({}))
        state = snapshot.prior_state
        if state.get("_needs_admin") and not self._ctx.is_admin:
            return FixOutcome("refused", f"{action_id} ({action.fix_id} on {action.target}) was interrupted. "
                                         "Run this program as administrator to undo it.", action_id)
        try:
            with self._lock:
                question = (f"{action_id} ({command.info.title} on {action.target}) was interrupted by a "
                            f"crash or power loss on {action.updated_at[:16].replace('T', ' ')} UTC. "
                            f"Undo it now ({command.info.undo_action})?")
                if not self._ui.confirm(question):
                    return FixOutcome("declined", f"{action_id} was left as it is; you will be asked "
                                                  "again next time.", action_id)
                return self._roll_back(command, action, state, Outcome.FAILED_ROLLED_BACK,
                                       "the fix was interrupted by a crash or power loss")
        except OperationBusyError as exc:
            return FixOutcome("refused", str(exc), action_id)

    # ---------------------------------------------------------------- helpers

    def _with_timeout(self, work: Callable[[], T]) -> T:
        """Run ``work`` with the fix time limit (120 s by default, FR-ERR-002)."""
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="fix")
        future = pool.submit(work)
        try:
            return future.result(timeout=self._timeout)
        except FutureTimeout as exc:
            raise _Timeout(f"it did not finish within {self._timeout} s") from exc
        finally:
            pool.shutdown(wait=False)

    def _event(self, event_type: EventType, action: ActionRecord, outcome: str = "",
               detail: str = "") -> None:
        self._ctx.journal.record(event_type, windows_user=self._ctx.windows_user,
                                 elevated=self._ctx.is_admin, action_id=parse_action_id(action.action_id),
                                 fix_id=action.fix_id, target=action.target, outcome=outcome, detail=detail)

    def _refused(self, reason: str, *, finding_id: str = "", fix_id: str | None = None,
                 target: str | None = None) -> FixOutcome:
        try:
            self._ctx.journal.record(EventType.FIX_REFUSED, windows_user=self._ctx.windows_user,
                                     elevated=self._ctx.is_admin, fix_id=fix_id, target=target,
                                     outcome="refused", detail=f"{finding_id}: {reason}")
        except (sqlite3.Error, SmartPcDiagError):
            pass   # refusing must work even when the log is broken
        return FixOutcome("refused", reason)

    def _undo_refused(self, action: ActionRecord, reason: str) -> FixOutcome:
        try:
            self._event(EventType.UNDO_REFUSED, action, outcome="refused", detail=reason)
        except (sqlite3.Error, SmartPcDiagError):
            pass
        return FixOutcome("refused", reason, action.action_id)


class _Refused(SmartPcDiagError):
    """A precondition failed before anything was proposed."""


def build_invoker(context: AppContext, ui: FixUI) -> FixInvoker:
    """An invoker wired to the context's real (or test) receivers. Used by the CLI and the GUI."""
    fix_context = context.fix_context()
    return FixInvoker(context, ui,
                      command_factory=lambda fix_id: create_command(fix_id, fix_context),
                      restore_points=context.restore_point_factory(),
                      lock=OperationLock(context.lock_path))
