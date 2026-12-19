"""Domain model shared by every layer.

This module is the "shared kernel" of the application. It holds plain data
classes and enumerations only: no I/O, no Windows calls and no imports from
any other package in ``smart_pc_diag``. Because it depends on nothing, every
layer can import it without breaking the "lower layers never import higher
layers" rule (NFR-MNT-001).

Requirement references:
    FR-DIA-001  Finding fields
    VR-01       Severity values
    VR-02       Action states (Figure 3 of the SRS)
    VR-04       ID formats (F-NNNN, A-NNNN, FIX-AAA-NN)
    Table 28    Scan, Finding, Evidence, ActionRecord, Snapshot entities
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from .errors import ValidationError


# --------------------------------------------------------------------------
# Enumerations
# --------------------------------------------------------------------------

class Category(str, Enum):
    """The four scan categories (FR-SCN-001)."""

    DISK = "disk"
    DRIVERS = "drivers"
    PROCESSES = "processes"
    NETWORK = "network"

    @classmethod
    def parse_list(cls, text: str) -> list["Category"]:
        """Turn ``"network,disk"`` into ``[Category.NETWORK, Category.DISK]``.

        Duplicates are removed and the user's order is kept. An unknown name
        raises ``ValidationError`` that lists the valid names.
        """
        names = [part.strip().lower() for part in text.split(",") if part.strip()]
        if not names:
            raise ValidationError("No category given.")
        valid = {c.value: c for c in cls}
        result: list[Category] = []
        for name in names:
            if name not in valid:
                raise ValidationError(
                    f"Unknown category '{name}'. Valid categories: {', '.join(valid)}."
                )
            if valid[name] not in result:
                result.append(valid[name])
        return result


class Severity(str, Enum):
    """Finding severity (VR-01). ``rank`` is used for sorting (FR-DIA-004)."""

    INFO = "Info"
    WARNING = "Warning"
    CRITICAL = "Critical"

    @property
    def rank(self) -> int:
        return {"Info": 0, "Warning": 1, "Critical": 2}[self.value]


class FixClass(str, Enum):
    """How far a fix can be reversed (FR-REM-007, Table 12)."""

    REVERSIBLE = "reversible"
    BEST_EFFORT = "best-effort"
    REPORT_ONLY = "report-only"


class ScanStatus(str, Enum):
    """Overall scan status (Table 28)."""

    COMPLETED = "completed"
    CANCELLED = "cancelled"
    INCOMPLETE = "incomplete"


class ActionState(str, Enum):
    """States a fix action passes through (SRS Figure 3, VR-02)."""

    PROPOSED = "proposed"
    CONFIRMED = "confirmed"
    DECLINED = "declined"
    SNAPSHOT_SAVED = "snapshot saved"
    APPLYING = "applying"
    VERIFYING = "verifying"
    APPLIED = "applied"
    ROLLED_BACK = "rolled back"
    UNDONE = "undone"
    EXPIRED = "expired"
    UNDO_FAILED = "undo failed"
    # Not in SRS Figure 3 (proposed for v1.1): the fix stopped before changing
    # anything, e.g. no restore point (BR-03) or no snapshot (BR-02).
    CANCELLED = "cancelled"


# Which state may follow which. Anything not listed here is rejected, so a
# bug elsewhere can never move an action into an impossible state.
ALLOWED_TRANSITIONS: dict[ActionState, frozenset[ActionState]] = {
    ActionState.PROPOSED: frozenset({ActionState.CONFIRMED, ActionState.DECLINED}),
    ActionState.CONFIRMED: frozenset({ActionState.SNAPSHOT_SAVED, ActionState.CANCELLED}),
    ActionState.SNAPSHOT_SAVED: frozenset({
        ActionState.APPLYING,
        ActionState.CANCELLED,        # crash before the change started: nothing to undo
        ActionState.ROLLED_BACK,
        ActionState.UNDO_FAILED,
    }),
    ActionState.APPLYING: frozenset({
        ActionState.VERIFYING, ActionState.ROLLED_BACK, ActionState.UNDO_FAILED,
    }),
    ActionState.VERIFYING: frozenset({
        ActionState.APPLIED, ActionState.ROLLED_BACK, ActionState.UNDO_FAILED,
    }),
    ActionState.APPLIED: frozenset({
        ActionState.UNDONE, ActionState.EXPIRED, ActionState.UNDO_FAILED,
    }),
    ActionState.DECLINED: frozenset(),
    ActionState.ROLLED_BACK: frozenset(),
    ActionState.UNDONE: frozenset(),
    ActionState.EXPIRED: frozenset(),
    ActionState.UNDO_FAILED: frozenset(),
    ActionState.CANCELLED: frozenset(),
}

# States that mean "a change may be half-done". Found at start-up, these
# trigger crash recovery (FR-ERR-005).
IN_PROGRESS_STATES: frozenset[ActionState] = frozenset({
    ActionState.CONFIRMED,
    ActionState.SNAPSHOT_SAVED,
    ActionState.APPLYING,
    ActionState.VERIFYING,
})


def check_transition(current: ActionState, new: ActionState) -> None:
    """Raise ``ValidationError`` unless ``current -> new`` is allowed."""
    if new not in ALLOWED_TRANSITIONS[current]:
        raise ValidationError(
            f"An action cannot move from '{current.value}' to '{new.value}'."
        )


class Outcome(str, Enum):
    """Short result recorded with an action and used by ``history --outcome``."""

    PENDING = "pending"
    SUCCESS = "success"
    DECLINED = "declined"
    ROLLED_BACK = "rolled back"                  # verification failed (FR-REM-005)
    FAILED_ROLLED_BACK = "failed, rolled back"   # error or timeout (FR-ERR-002)
    UNDONE = "undone"
    UNDO_FAILED = "undo failed"                  # FR-ERR-003
    EXPIRED = "expired"
    CANCELLED = "cancelled"                      # stopped before any change

    @classmethod
    def filter_group(cls, name: str) -> list["Outcome"]:
        """Map a user-facing filter word to the outcomes it covers.

        ``failed`` covers every outcome where something went wrong, which is
        what ``history --outcome failed`` in the SRS examples asks for.
        """
        key = name.strip().lower()
        groups = {
            "failed": [cls.ROLLED_BACK, cls.FAILED_ROLLED_BACK, cls.UNDO_FAILED],
            "success": [cls.SUCCESS],
            "applied": [cls.SUCCESS],
        }
        if key in groups:
            return groups[key]
        for outcome in cls:
            if outcome.value == key:
                return [outcome]
        valid = sorted(set(groups) | {o.value for o in cls})
        raise ValidationError(
            f"Unknown outcome '{name}'. Valid values: {', '.join(valid)}."
        )


# --------------------------------------------------------------------------
# IDs (VR-04)
# --------------------------------------------------------------------------

_FINDING_ID = re.compile(r"^F-(\d{4,})$")
_ACTION_ID = re.compile(r"^A-(\d{4,})$")
_SCAN_ID = re.compile(r"^S-(\d{4,})$")
FIX_ID_PATTERN = re.compile(r"^FIX-[A-Z]{3}-\d{2}$")


def format_finding_id(number: int) -> str:
    return f"F-{number:04d}"


def format_action_id(number: int) -> str:
    return f"A-{number:04d}"


def format_scan_id(number: int) -> str:
    return f"S-{number:04d}"


def _parse_id(text: str, pattern: re.Pattern[str], example: str, kind: str) -> int:
    match = pattern.match(text.strip().upper())
    if not match:
        raise ValidationError(f"'{text}' is not a valid {kind} ID. Expected a value like {example}.")
    return int(match.group(1))


def parse_finding_id(text: str) -> int:
    return _parse_id(text, _FINDING_ID, "F-0007", "finding")


def parse_action_id(text: str) -> int:
    return _parse_id(text, _ACTION_ID, "A-0012", "action")


def parse_scan_id(text: str) -> int:
    return _parse_id(text, _SCAN_ID, "S-0003", "scan")


def validate_fix_id(fix_id: str) -> str:
    if not FIX_ID_PATTERN.match(fix_id):
        raise ValidationError(f"'{fix_id}' is not a valid fix ID. Expected a value like FIX-NET-01.")
    return fix_id


# --------------------------------------------------------------------------
# Entities (Table 28)
# --------------------------------------------------------------------------

@dataclass
class Evidence:
    """One observation that supports a finding."""

    source: str          # e.g. "WMI Win32_LogicalDisk", "System event log"
    observed_at: str     # UTC ISO 8601
    detail: str
    evidence_id: int | None = None


@dataclass
class Finding:
    """A problem or observation produced by a scan (FR-DIA-001).

    ``finding_id`` is ``None`` until the finding has been saved; the database
    assigns the number so IDs stay unique across scans.
    """

    category: Category
    severity: Severity
    title: str
    explanation: str
    target: str
    evidence: list[Evidence] = field(default_factory=list)
    fix_id: str | None = None
    rule_id: str | None = None
    finding_id: str | None = None
    scan_id: str | None = None
    # Machine-readable type, e.g. "disk.low_space" or "driver.event.display_reset".
    # Correlation rules match on it (never on the human-readable title).
    kind: str = ""
    # Parameters a fix will need later (adapter name, PID, device ID, ...).
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.title.strip():
            raise ValidationError("A finding needs a title.")
        if self.fix_id is not None:
            validate_fix_id(self.fix_id)

    @property
    def report_only(self) -> bool:
        """True when no fix applies (FR-DIA-005)."""
        return self.fix_id is None


@dataclass
class CategoryResult:
    """Outcome of scanning one category (FR-ERR-001)."""

    category: Category
    complete: bool
    reason: str = ""


@dataclass
class Scan:
    """One run of the scanner."""

    started_at: str
    categories: list[Category]
    status: ScanStatus = ScanStatus.COMPLETED
    finished_at: str | None = None
    findings: list[Finding] = field(default_factory=list)
    category_results: list[CategoryResult] = field(default_factory=list)
    windows_user: str = ""
    elevated: bool = False
    scan_id: str | None = None


@dataclass
class ActionRecord:
    """One fix attempt or purge, with its current state (FR-LOG-001)."""

    fix_id: str
    target: str
    category: Category
    windows_user: str
    elevated: bool
    created_at: str
    updated_at: str
    state: ActionState = ActionState.PROPOSED
    outcome: Outcome = Outcome.PENDING
    finding_id: str | None = None
    message: str = ""
    action_id: str | None = None


@dataclass
class Snapshot:
    """Saved prior state of everything a fix is about to change (FR-REM-003)."""

    action_id: str
    prior_state: dict[str, Any]
    created_at: str
    expires_at: str
    restore_point_id: int | None = None
    snapshot_id: int | None = None
