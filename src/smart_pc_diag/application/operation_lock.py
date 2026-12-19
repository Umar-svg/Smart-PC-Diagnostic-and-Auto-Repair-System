"""One fix or undo at a time, across every copy of the program (FR-REM-010, BR-07).

The lock is an operating-system lock on a file in the data folder
(``msvcrt.locking`` on Windows, ``fcntl.flock`` elsewhere). The OS releases it
automatically if the program crashes, so a crash can never leave the tool
permanently "busy". A second fix started while one is running is refused
straight away rather than waiting silently.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from types import TracebackType

from ..common.errors import SmartPcDiagError


class OperationBusyError(SmartPcDiagError):
    """Another fix or undo is running right now."""


class OperationLock:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._handle = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.path, "a+b")
        try:
            if sys.platform == "win32":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            handle.close()
            raise OperationBusyError("Another fix or undo is running. Wait for it to finish "
                                     "and try again.") from exc
        handle.seek(0)
        handle.truncate()
        handle.write(str(os.getpid()).encode())
        handle.flush()
        self._handle = handle

    def release(self) -> None:
        if self._handle is None:
            return
        try:
            if sys.platform == "win32":
                import msvcrt
                self._handle.seek(0)
                msvcrt.locking(self._handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
        finally:
            self._handle.close()
            self._handle = None

    def __enter__(self) -> "OperationLock":
        self.acquire()
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                 tb: TracebackType | None) -> None:
        self.release()
