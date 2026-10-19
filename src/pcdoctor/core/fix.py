"""The contract every repair in the project must follow.

A scanner produces Finding objects. A Fix knows how to repair one kind of
finding and, just as importantly, how to take that repair back.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class Severity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class Reversibility(str, Enum):
    FULL = "full"                  # undo restores the previous state exactly
    BEST_EFFORT = "best_effort"    # undo approximates it (e.g. relaunching a killed process)
    REPORT_ONLY = "report_only"    # nothing is changed, the user is only told


@dataclass
class Finding:
    id: str                        # stable id, e.g. "net.dns.unresolved"
    module: str                    # "network", "disk", "drivers", "processes"
    title: str
    detail: str
    severity: Severity
    fix_id: str | None = None      # None means there is no automatic fix
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["severity"] = self.severity.value
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Finding":
        d = dict(d)
        d["severity"] = Severity(d["severity"])
        return cls(**d)


class Fix(ABC):
    fix_id: str
    description: str
    reversibility: Reversibility

    @abstractmethod
    def snapshot(self, finding: Finding) -> dict[str, Any]:
        """Capture whatever undo() will need. Must be JSON-serialisable and
        must not change the system."""

    @abstractmethod
    def apply(self, finding: Finding, snapshot: dict[str, Any]) -> None:
        """Make the change."""

    @abstractmethod
    def verify(self, finding: Finding) -> bool:
        """Return True if the problem is actually gone."""

    @abstractmethod
    def undo(self, finding: Finding, snapshot: dict[str, Any]) -> None:
        """Put things back the way snapshot() found them."""
