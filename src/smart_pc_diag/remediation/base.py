"""The Command pattern for fixes (CON-02, FR-REM-002 to 007).

In Command-pattern terms:
* **Command** = ``FixCommand``: one repair, packaged as an object that knows
  how to preview, snapshot, execute, verify and undo itself.
* **Concrete commands** = the eight classes in ``remediation/fixes``.
* **Receiver** = the Windows adapters in ``FixContext`` (network, devices,
  processes), which do the actual work.
* **Invoker** = ``application.fix_invoker.FixInvoker``, which runs any command
  through the same safe sequence (confirm, snapshot, execute, verify, roll
  back) without knowing what the command does.
* **Client** = the registry, which creates the right command for a fix ID.

Because every fix follows this one interface, adding a fix means writing one
new class and registering it; no existing fix or the invoker changes
(NFR-MNT-002).

Rules for every command:
* ``preview`` and ``snapshot`` must not change anything.
* ``snapshot`` must capture everything ``undo`` needs; ``undo`` gets only the
  snapshot, because the finding may have been removed by the time the user
  undoes the fix.
* Snapshots are stored as JSON, so they hold only plain values.
"""
from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

from ..common.catalogue import FixInfo, fix_info
from ..common.errors import SmartPcDiagError
from ..common.models import Finding
from ..config import AppConfig
from ..windows.device_control import DeviceControl
from ..windows.network_control import NetworkControl
from ..windows.process_control import ProcessControl

Snapshot = dict[str, Any]


class FixNotApplicableError(SmartPcDiagError):
    """The fix cannot run on this target (for example, no older driver exists). Nothing changed."""


@dataclass(frozen=True)
class PlannedChange:
    """One line of a dry-run: what changes, from what, to what (FR-REM-002)."""

    item: str
    current: str
    new: str


@dataclass
class FixPreview:
    changes: list[PlannedChange]
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class VerifyResult:
    ok: bool
    detail: str


@dataclass
class FixContext:
    """Everything a command may use. Tests build one with fakes."""

    config: AppConfig
    network: NetworkControl
    devices: DeviceControl
    processes: ProcessControl
    current_user: str
    is_admin: bool
    sleep: Callable[[float], None] = time.sleep

    @property
    def quarantine_dir(self) -> Path:
        return self.config.quarantine_dir


class FixCommand(ABC):
    fix_id: ClassVar[str]
    restore_point_required: ClassVar[bool] = False   # driver fixes (FR-REM-008)

    def __init__(self, context: FixContext) -> None:
        self.context = context

    @property
    def info(self) -> FixInfo:
        info = fix_info(self.fix_id)
        if info is None:   # guarded by the registry; kept as a defensive check
            raise SmartPcDiagError(f"{self.fix_id} is not in the fix catalogue.")
        return info

    def needs_admin(self, finding: Finding) -> bool:
        """Whether this fix needs administrator rights for this particular target."""
        return self.info.needs_admin

    @abstractmethod
    def preview(self, finding: Finding) -> FixPreview:
        """Describe exactly what would change. Read-only. May raise FixNotApplicableError."""

    @abstractmethod
    def snapshot(self, finding: Finding) -> Snapshot:
        """Save the current state of everything the fix will change. Read-only."""

    @abstractmethod
    def execute(self, finding: Finding, snapshot: Snapshot) -> None:
        """Make the change."""

    @abstractmethod
    def verify(self, finding: Finding, snapshot: Snapshot) -> VerifyResult:
        """Check that the problem is gone."""

    @abstractmethod
    def undo(self, snapshot: Snapshot) -> None:
        """Put back the state saved in the snapshot."""

    def verify_undo(self, snapshot: Snapshot) -> VerifyResult:
        """Check that undo really restored the saved state (NFR-REL-001)."""
        return VerifyResult(True, "nothing to compare")

    def manual_recovery(self, snapshot: Snapshot) -> list[str]:
        """Step-by-step instructions if automatic undo fails (FR-ERR-003)."""
        return [f"Undo action: {self.info.undo_action}."]
