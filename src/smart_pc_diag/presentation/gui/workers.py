"""Background threads, so the window never freezes (the brief's async requirement).

* ``CallWorker`` runs any backend call and reports the result or the error.
* ``ScanWorker`` runs a scan; ``cancel()`` stops it and keeps partial results.
* ``FixWorker`` runs a repair, an undo or start-up recovery. The fix invoker
  asks its yes/no question from the worker thread; ``GuiFixUI`` forwards that
  question to the window as a signal and waits until the person answers in a
  dialog. The invoker therefore keeps its exact order (preview, ask, snapshot,
  apply, verify) and nothing runs before the answer is "yes" (FR-REM-001).

All results reach the window through Qt signals, which Qt delivers on the
main thread, so widgets are only ever touched from the main thread.
"""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QThread, Signal

from ...application.scan_coordinator import ProgressEvent
from ...common.errors import SmartPcDiagError
from ...common.models import Category
from .services import GuiBackend

log = logging.getLogger(__name__)

ANSWER_TIMEOUT_SECONDS = 15 * 60     # an unanswered question counts as "no"


def describe_error(exc: BaseException) -> str:
    if isinstance(exc, SmartPcDiagError):
        return str(exc)
    return f"Unexpected error ({type(exc).__name__}): {exc}"


class CallWorker(QThread):
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, work: Callable[[], Any], parent=None) -> None:
        super().__init__(parent)
        self._work = work

    def run(self) -> None:
        try:
            result = self._work()
        except Exception as exc:  # reported to the window, never swallowed
            log.exception("Background task failed")
            self.failed.emit(describe_error(exc))
        else:
            self.succeeded.emit(result)


class ScanWorker(QThread):
    progressed = Signal(object)        # ProgressEvent
    finished_scan = Signal(object)     # ScanOutcome
    failed = Signal(str)

    def __init__(self, backend: GuiBackend, categories: list[Category], parent=None) -> None:
        super().__init__(parent)
        self._backend = backend
        self._categories = categories
        self._cancel = threading.Event()

    @property
    def cancel_requested(self) -> bool:
        return self._cancel.is_set()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            outcome = self._backend.scan(self._categories, self._cancel, self._emit_progress)
        except Exception as exc:
            log.exception("Scan failed")
            self.failed.emit(describe_error(exc))
        else:
            self.finished_scan.emit(outcome)

    def _emit_progress(self, event: ProgressEvent) -> None:
        self.progressed.emit(event)


class GuiFixUI:
    """The invoker's ``FixUI``, answered by the window (lives in the worker thread)."""

    def __init__(self, worker: "FixWorker") -> None:
        self._worker = worker
        self.shown: list[str] = []
        self._answer = False
        self._answered = threading.Event()

    def show(self, text: str) -> None:
        self.shown.append(text)
        self._worker.message.emit(text)

    def confirm(self, question: str) -> bool:
        self._answered.clear()
        self._answer = False
        self._worker.confirm_needed.emit("\n\n".join(self.shown), question)
        if not self._answered.wait(ANSWER_TIMEOUT_SECONDS):
            return False
        return self._answer

    def answer(self, yes: bool) -> None:
        self._answer = bool(yes)
        self._answered.set()


class FixWorker(QThread):
    message = Signal(str)
    confirm_needed = Signal(str, str)     # (preview text, question)
    finished_fix = Signal(object)         # FixOutcome or StartupResult
    failed = Signal(str)

    APPLY, PREVIEW, UNDO, STARTUP = "apply", "preview", "undo", "startup"

    def __init__(self, backend: GuiBackend, mode: str, target: str = "", *, force: bool = False,
                 parent=None) -> None:
        super().__init__(parent)
        self._backend = backend
        self.mode = mode
        self.target = target
        self._force = force
        self.ui = GuiFixUI(self)

    def answer(self, yes: bool) -> None:
        self.ui.answer(yes)

    def run(self) -> None:
        try:
            if self.mode == self.APPLY:
                result = self._backend.apply_fix(self.target, self.ui, force=self._force)
            elif self.mode == self.PREVIEW:
                result = self._backend.preview_fix(self.target, self.ui)
            elif self.mode == self.UNDO:
                result = self._backend.undo(self.target, self.ui)
            elif self.mode == self.STARTUP:
                result = self._backend.start_up(self.ui)
            else:
                raise ValueError(f"unknown mode {self.mode!r}")
        except Exception as exc:
            log.exception("Repair task failed")
            self.failed.emit(describe_error(exc))
        else:
            self.finished_fix.emit(result)
