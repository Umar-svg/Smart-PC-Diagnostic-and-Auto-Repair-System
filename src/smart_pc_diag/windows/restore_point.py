"""Creating a Windows restore point before driver fixes (FR-REM-008, BR-03).

Windows silently skips a new restore point when one was created in the last
24 hours, and ``Checkpoint-Computer`` only prints a warning. So the script
compares the newest restore point number before and after: if no new one
appeared, creation is treated as failed and the driver fix is cancelled.
"""
from __future__ import annotations

from typing import Protocol

from ..common.errors import WindowsApiError
from .commands import run_powershell
from .powershell import quote

SKIPPED_MARKER = "SPD-RESTORE-POINT-SKIPPED"


class RestorePointCreator(Protocol):
    def create(self, description: str) -> int:
        """Create a restore point and return its sequence number, or raise WindowsApiError."""
        ...


def build_script(description: str) -> str:
    return (
        "$before = (@(Get-ComputerRestorePoint -ErrorAction SilentlyContinue) | "
        "Measure-Object -Property SequenceNumber -Maximum).Maximum; "
        f"Checkpoint-Computer -Description {quote(description[:200])} "
        "-RestorePointType 'MODIFY_SETTINGS' -WarningAction SilentlyContinue; "
        "$after = (@(Get-ComputerRestorePoint) | Measure-Object -Property SequenceNumber -Maximum).Maximum; "
        f"if (-not $after -or ($before -and $after -le $before)) {{ '{SKIPPED_MARKER}' }} "
        "else { [string]$after }"
    )


def parse_result(stdout: str) -> int:
    text = stdout.strip().splitlines()[-1].strip() if stdout.strip() else ""
    if text == SKIPPED_MARKER:
        raise WindowsApiError("Windows did not create a new restore point. It allows only one "
                              "every 24 hours by default, or System Restore is turned off.")
    try:
        return int(text)
    except ValueError as exc:
        raise WindowsApiError(f"Unexpected answer while creating a restore point: {text[:100]}") from exc


class PowerShellRestorePointCreator:
    def __init__(self, timeout_seconds: float = 300.0) -> None:
        self._timeout = timeout_seconds

    def create(self, description: str) -> int:
        try:
            result = run_powershell(build_script(description), self._timeout)
        except WindowsApiError as exc:
            raise WindowsApiError(f"A restore point could not be created: {exc}") from exc
        return parse_result(result.stdout)
