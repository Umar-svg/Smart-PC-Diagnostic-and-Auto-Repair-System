"""Action records and snapshots: the state of every fix attempt.

Each state change goes through ``ActionRepository.transition``. That method
checks the change against the state machine in ``common.models`` (VR-02),
updates the record and appends an audit event, all inside one transaction.
"""
from __future__ import annotations

import json
from dataclasses import replace

from ..common.errors import NotFoundError, ValidationError
from ..common.models import (
    IN_PROGRESS_STATES, ActionRecord, ActionState, Category, Outcome, Snapshot,
    check_transition, format_action_id, parse_action_id, validate_fix_id,
)
from ..common.timeutil import utc_now_iso
from .database import Database
from .journal import AuditJournal, EventType


class ActionRepository:
    def __init__(self, database: Database, journal: AuditJournal) -> None:
        self._db = database
        self._journal = journal

    # -- action records ------------------------------------------------------

    def create(self, record: ActionRecord) -> ActionRecord:
        """Store a new action in state "proposed" and log it."""
        validate_fix_id(record.fix_id)
        if record.action_id is not None:
            raise ValidationError(f"Action {record.action_id} has already been saved.")
        if record.state is not ActionState.PROPOSED:
            raise ValidationError("New actions must start in the 'proposed' state.")
        with self._db.transaction() as conn:
            number = int(conn.execute(
                "INSERT INTO action_records (finding_ref, fix_id, target, category, state,"
                " outcome, message, windows_user, elevated, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (record.finding_id, record.fix_id, record.target, record.category.value,
                 record.state.value, record.outcome.value, record.message,
                 record.windows_user, int(record.elevated),
                 record.created_at, record.updated_at),
            ).lastrowid)
            self._journal.record(
                EventType.FIX_PROPOSED, windows_user=record.windows_user,
                elevated=record.elevated, action_id=number, fix_id=record.fix_id,
                target=record.target, outcome=record.outcome.value,
            )
        return replace(record, action_id=format_action_id(number))

    def transition(self, action_id: str, new_state: ActionState,
                   outcome: Outcome | None = None, message: str = "") -> ActionRecord:
        """Move an action to ``new_state`` if the state machine allows it."""
        with self._db.transaction() as conn:
            current = self.get(action_id)
            check_transition(current.state, new_state)
            now = utc_now_iso()
            new_outcome = outcome or current.outcome
            conn.execute(
                "UPDATE action_records SET state = ?, outcome = ?, message = ?, updated_at = ?"
                " WHERE id = ?",
                (new_state.value, new_outcome.value, message, now, parse_action_id(action_id)),
            )
            self._journal.record(
                EventType.STATE_CHANGE, windows_user=current.windows_user,
                elevated=current.elevated, action_id=parse_action_id(action_id),
                fix_id=current.fix_id, target=current.target, outcome=new_outcome.value,
                detail=f"{current.state.value} -> {new_state.value}" + (f": {message}" if message else ""),
            )
        return replace(current, state=new_state, outcome=new_outcome,
                       message=message, updated_at=now)

    def get(self, action_id: str) -> ActionRecord:
        row = self._db.connection.execute(
            "SELECT * FROM action_records WHERE id = ?", (parse_action_id(action_id),)
        ).fetchone()
        if row is None:
            raise NotFoundError(f"There is no action {action_id}.")
        return self._to_record(row)

    def history(self, *, category: Category | None = None, since: str | None = None,
                until: str | None = None, outcomes: list[Outcome] | None = None,
                limit: int = 500) -> list[ActionRecord]:
        """Past actions, newest first, with optional filters (FR-LOG-003).

        ``since`` and ``until`` are stored-format UTC timestamps.
        """
        clauses: list[str] = []
        params: list[object] = []
        if category is not None:
            clauses.append("category = ?")
            params.append(category.value)
        if since is not None:
            clauses.append("created_at >= ?")
            params.append(since)
        if until is not None:
            clauses.append("created_at <= ?")
            params.append(until)
        if outcomes:
            clauses.append(f"outcome IN ({', '.join('?' for _ in outcomes)})")
            params.extend(o.value for o in outcomes)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        rows = self._db.connection.execute(
            f"SELECT * FROM action_records {where} ORDER BY id DESC LIMIT ?", params
        ).fetchall()
        return [self._to_record(row) for row in rows]

    def for_finding(self, finding_id: str) -> list[ActionRecord]:
        """Every action taken on one finding, newest first."""
        rows = self._db.connection.execute(
            "SELECT * FROM action_records WHERE finding_ref = ? ORDER BY id DESC", (finding_id,)
        ).fetchall()
        return [self._to_record(row) for row in rows]

    def failed_since(self, fix_id: str, target: str, since: str) -> list[ActionRecord]:
        """Earlier failures of the same fix on the same target (FR-LOG-002)."""
        failed = Outcome.filter_group("failed")
        rows = self._db.connection.execute(
            "SELECT * FROM action_records WHERE fix_id = ? AND target = ? AND created_at >= ?"
            f" AND outcome IN ({', '.join('?' for _ in failed)}) ORDER BY id DESC",
            (fix_id, target, since, *[o.value for o in failed]),
        ).fetchall()
        return [self._to_record(row) for row in rows]

    def unfinished(self) -> list[ActionRecord]:
        """Actions left half-done by a crash or power loss (FR-ERR-005)."""
        states = [s.value for s in IN_PROGRESS_STATES]
        rows = self._db.connection.execute(
            f"SELECT * FROM action_records WHERE state IN ({', '.join('?' for _ in states)})"
            " ORDER BY id", states,
        ).fetchall()
        return [self._to_record(row) for row in rows]

    # -- snapshots -------------------------------------------------------------

    def save_snapshot(self, snapshot: Snapshot) -> Snapshot:
        """Store the prior state for an action. Must succeed before a fix runs (BR-02)."""
        try:
            prior_json = json.dumps(snapshot.prior_state, sort_keys=True)
        except (TypeError, ValueError) as exc:
            raise ValidationError(f"Snapshot data cannot be stored as JSON: {exc}") from exc
        with self._db.transaction() as conn:
            self.get(snapshot.action_id)  # the action must exist
            number = conn.execute(
                "INSERT INTO snapshots (action_id, prior_state, restore_point_id, created_at,"
                " expires_at) VALUES (?, ?, ?, ?, ?)",
                (parse_action_id(snapshot.action_id), prior_json, snapshot.restore_point_id,
                 snapshot.created_at, snapshot.expires_at),
            ).lastrowid
        return replace(snapshot, snapshot_id=int(number))

    def get_snapshot(self, action_id: str) -> Snapshot | None:
        row = self._db.connection.execute(
            "SELECT * FROM snapshots WHERE action_id = ?", (parse_action_id(action_id),)
        ).fetchone()
        if row is None:
            return None
        return Snapshot(
            snapshot_id=row["id"], action_id=action_id,
            prior_state=json.loads(row["prior_state"]),
            restore_point_id=row["restore_point_id"],
            created_at=row["created_at"], expires_at=row["expires_at"],
        )

    def applied_with_expired_snapshots(self, now: str) -> list[ActionRecord]:
        """Applied actions whose undo window has passed (Table 30)."""
        rows = self._db.connection.execute(
            "SELECT a.* FROM action_records a JOIN snapshots s ON s.action_id = a.id "
            "WHERE a.state = ? AND s.expires_at < ? ORDER BY a.id",
            (ActionState.APPLIED.value, now),
        ).fetchall()
        return [self._to_record(row) for row in rows]

    def delete_snapshot(self, action_id: str) -> None:
        """Remove an expired snapshot. Never for "undo failed" actions (Table 30)."""
        with self._db.transaction() as conn:
            if self.get(action_id).state is ActionState.UNDO_FAILED:
                raise ValidationError(f"The snapshot of {action_id} is kept until the problem is resolved.")
            conn.execute("DELETE FROM snapshots WHERE action_id = ?", (parse_action_id(action_id),))

    def snapshots_of_fix(self, fix_id: str) -> list[tuple[ActionRecord, Snapshot]]:
        """Every stored snapshot of one fix, with its action (used for quarantine clean-up)."""
        rows = self._db.connection.execute(
            "SELECT a.id FROM action_records a JOIN snapshots s ON s.action_id = a.id "
            "WHERE a.fix_id = ? ORDER BY a.id", (fix_id,)).fetchall()
        result = []
        for row in rows:
            action_id = format_action_id(row["id"])
            snapshot = self.get_snapshot(action_id)
            if snapshot is not None:
                result.append((self.get(action_id), snapshot))
        return result

    def purge_before(self, cutoff: str) -> tuple[int, int]:
        """Delete audit entries older than ``cutoff`` (FR-LOG-005). Administrator only.

        This is the one place that switches on the purge guard, and only inside
        a transaction, so the guard can never stay on. Actions that are still in
        progress or whose undo failed are kept, together with their events.
        Returns (actions deleted, events deleted). The caller records the purge
        itself as a new audit entry.
        """
        keep = [s.value for s in IN_PROGRESS_STATES] + [ActionState.UNDO_FAILED.value]
        marks = ", ".join("?" for _ in keep)
        with self._db.transaction() as conn:
            conn.execute("UPDATE purge_guard SET enabled = 1 WHERE id = 1")
            old_actions = f"SELECT id FROM action_records WHERE created_at < ? AND state NOT IN ({marks})"
            conn.execute(f"DELETE FROM snapshots WHERE action_id IN ({old_actions})", (cutoff, *keep))
            events = conn.execute(
                "DELETE FROM audit_events WHERE occurred_at < ? AND (action_id IS NULL OR action_id IN "
                f"({old_actions}))", (cutoff, cutoff, *keep)).rowcount
            actions = conn.execute(f"DELETE FROM action_records WHERE id IN ({old_actions})",
                                   (cutoff, *keep)).rowcount
            conn.execute("UPDATE purge_guard SET enabled = 0 WHERE id = 1")
        return actions, events

    # -- helpers ---------------------------------------------------------------

    @staticmethod
    def _to_record(row) -> ActionRecord:
        return ActionRecord(
            action_id=format_action_id(row["id"]),
            finding_id=row["finding_ref"],
            fix_id=row["fix_id"],
            target=row["target"],
            category=Category(row["category"]),
            state=ActionState(row["state"]),
            outcome=Outcome(row["outcome"]),
            message=row["message"],
            windows_user=row["windows_user"],
            elevated=bool(row["elevated"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )
