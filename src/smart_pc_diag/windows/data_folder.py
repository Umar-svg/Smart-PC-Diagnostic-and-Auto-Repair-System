"""Lets standard users write the shared audit log (design decision D10).

The audit log lives in ``%ProgramData%\\SmartPCDiag``. When an administrator
runs the tool first, Windows makes ``audit.db`` (and its WAL and shared-memory
files) owned by that administrator, and the Users group can only read it.
A later standard-user session then fails with "attempt to write a readonly
database": its scans are not recorded and no fix can run (FR-AUT-001,
FR-LOG-001).

So whenever the tool runs elevated it grants the local Users group:

* Modify on ``audit.db``, ``audit.db-wal`` and ``audit.db-shm``;
* "write data / add file" on the data folder itself, without inheritance,
  so SQLite can create its WAL files. Nothing inside ``quarantine\\`` is
  touched, so quarantined files stay administrator-only.

The group is named by its well-known SID (S-1-5-32-545), which is the same on
every language version of Windows (NFR-POR-003). A failure here never stops
the program; it is returned so the caller can log it.
"""
from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

from ..common.errors import WindowsApiError
from .commands import CommandResult, run_tool

USERS_SID = "*S-1-5-32-545"
DB_SUFFIXES = ("", "-wal", "-shm")

Runner = Callable[[str, list[str]], CommandResult]


def _default_runner(tool: str, args: list[str]) -> CommandResult:
    return run_tool(tool, args, timeout_seconds=30.0)


def share_audit_log(database_path: Path | str, *, runner: Runner | None = None,
                    platform: str | None = None) -> list[str]:
    """Grant the Users group write access to the audit log files.

    Call only from an elevated process. Returns a list of problems (empty on
    success, and always empty off Windows).
    """
    if (platform or sys.platform) != "win32" or str(database_path) == ":memory:":
        return []
    run = runner or _default_runner
    db = Path(database_path)
    problems: list[str] = []
    targets: list[tuple[Path, str]] = [(db.parent, f"{USERS_SID}:(RX,WD,AD)")]
    for suffix in DB_SUFFIXES:
        path = db.with_name(db.name + suffix)
        if path.exists():
            targets.append((path, f"{USERS_SID}:(M)"))
    for path, grant in targets:
        try:
            run("icacls", [str(path), "/grant", grant, "/q"])
        except WindowsApiError as exc:
            problems.append(f"Could not let standard users write {path}: {exc}")
    return problems
