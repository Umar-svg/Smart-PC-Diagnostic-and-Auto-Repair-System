"""Append-only audit journal (FR-LOG-001, FR-LOG-004).

The journal only has ``record`` and read methods. There is deliberately no
``update`` or ``delete`` method, and the database triggers in
``database.py`` would refuse them anyway.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from ..common.timeutil import utc_now_iso
from .database import Database


class EventType(str, Enum):
    """Everything FR-LOG-001 asks us to record."""

    SCAN_STARTED = "scan started"
    SCAN_FINISHED = "scan finished"
    FIX_PROPOSED = "fix proposed"
    FIX_DECLINED = "fix declined"
    SNAPSHOT_SAVED = "snapshot saved"
    RESTORE_POINT = "restore point"
    FIX_EXECUTED = "fix executed"
    VERIFICATION = "verification"
    ROLLBACK = "rollback"
    UNDO = "undo"
    STATE_CHANGE = "state change"
    PURGE = "purge"
    FIX_REFUSED = "fix refused"          # a precondition failed; nothing was attempted
    UNDO_REFUSED = "undo refused"


@dataclass(frozen=True)
class AuditEvent:
    event_id: int
    occurred_at: str
    event_type: str
    windows_user: str
    elevated: bool
    scan_id: int | None = None
    action_id: int | None = None
    fix_id: str | None = None
    target: str | None = None
    outcome: str = ""
    detail: str = ""


class AuditJournal:
    """Writes and reads rows of the ``audit_events`` table."""

    def __init__(self, database: Database) -> None:
        self._db = database

    def record(self, event_type: EventType, *, windows_user: str, elevated: bool,
               scan_id: int | None = None, action_id: int | None = None,
               fix_id: str | None = None, target: str | None = None,
               outcome: str = "", detail: str = "") -> int:
        """Append one event and return its number."""
        with self._db.transaction() as conn:
            cursor = conn.execute(
                "INSERT INTO audit_events (occurred_at, event_type, scan_id, action_id,"
                " fix_id, target, windows_user, elevated, outcome, detail)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (utc_now_iso(), event_type.value, scan_id, action_id, fix_id, target,
                 windows_user, int(elevated), outcome, detail),
            )
            return int(cursor.lastrowid)

    def events_for_action(self, action_id: int) -> list[AuditEvent]:
        rows = self._db.connection.execute(
            "SELECT * FROM audit_events WHERE action_id = ? ORDER BY id", (action_id,)
        ).fetchall()
        return [self._to_event(row) for row in rows]

    def recent(self, limit: int = 100) -> list[AuditEvent]:
        rows = self._db.connection.execute(
            "SELECT * FROM audit_events ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [self._to_event(row) for row in rows]

    @staticmethod
    def _to_event(row) -> AuditEvent:
        return AuditEvent(
            event_id=row["id"], occurred_at=row["occurred_at"], event_type=row["event_type"],
            windows_user=row["windows_user"], elevated=bool(row["elevated"]),
            scan_id=row["scan_id"], action_id=row["action_id"], fix_id=row["fix_id"],
            target=row["target"], outcome=row["outcome"], detail=row["detail"],
        )
