"""Coordinates the window: background tasks, scans, repairs and notifications.

Pages never start threads or open repair dialogs themselves; they ask the
controller. That keeps three rules in one place:

* only one scan or repair runs at a time (the backend's operation lock
  enforces this too, FR-REM-010; the GUI simply disables the buttons);
* every repair and undo is confirmed in a dialog before anything changes;
* after a scan or repair, ``data_changed`` tells every page to reload.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QDialog, QWidget

from ...application.fix_invoker import FixOutcome
from ...application.startup import StartupResult
from ...common.catalogue import fix_info
from ...common.models import Category, Severity
from .components.dialogs import ConfirmRepairDialog, ResultDialog
from .services import FindingRow, GuiBackend, ScanOutcome
from .settings_store import GuiSettings, SettingsStore
from .workers import CallWorker, FixWorker, ScanWorker

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Notification:
    when: datetime
    title: str
    text: str
    kind: str = "info"      # info, success, warning, critical


class _CollectingUI:
    """FixUI for dry runs: keeps the preview text and answers every question "no"."""

    def __init__(self) -> None:
        self.shown: list[str] = []

    def show(self, text: str) -> None:
        self.shown.append(text)

    def confirm(self, _question: str) -> bool:
        return False


def friendly_message(message: str) -> str:
    """Point to the GUI instead of CLI commands in the invoker's messages."""
    import re
    message = re.sub(r"To reverse it: undo (A-\d+)", r"To reverse it, use Undo for \1 in the Repair Center.",
                     message)
    return message.replace("Add --force to try anyway.", "Use \"Try again anyway\" to retry it.")


class AppController(QObject):
    data_changed = Signal()
    activity_changed = Signal(str)            # "", "scan", "repair"
    notifications_changed = Signal()
    scan_started = Signal(object)             # list[Category]
    scan_progress = Signal(object)            # ProgressEvent
    scan_finished = Signal(object)            # ScanOutcome
    scan_failed = Signal(str)
    repair_message = Signal(str)
    settings_changed = Signal(object)         # GuiSettings
    navigate_requested = Signal(str)          # page key
    show_scan_requested = Signal(str)         # scan ID to open on the findings page

    def __init__(self, backend: GuiBackend, store: SettingsStore, settings: GuiSettings) -> None:
        super().__init__()
        self.backend = backend
        self.store = store
        self.settings = settings
        self.window: QWidget | None = None
        self.activity = ""
        self.notifications: list[Notification] = []
        self.unread = 0
        self._workers: set[QObject] = set()
        self._scan: ScanWorker | None = None
        # Tests replace these to answer dialogs without a person.
        self.confirm_handler: Callable[[ConfirmRepairDialog],
                                       bool] = lambda d: d.exec() == QDialog.DialogCode.Accepted
        self.result_handler: Callable[[ResultDialog], None] = lambda d: d.exec()

    # ---------------------------------------------------------------- generic tasks

    def run(self, work: Callable[[], Any], on_success: Callable[[Any], None],
            on_error: Callable[[str], None] | None = None) -> CallWorker:
        worker = CallWorker(work)
        worker.succeeded.connect(on_success)
        worker.failed.connect(on_error or (lambda msg: self.notify("Error", msg, "critical")))
        self._keep(worker)
        worker.start()
        return worker

    def _keep(self, worker: QObject) -> None:
        self._workers.add(worker)
        worker.finished.connect(lambda: self._workers.discard(worker))

    def wait_for_workers(self, timeout_ms: int = 3000) -> None:
        if self._scan is not None:
            self._scan.cancel()
        for worker in list(self._workers):
            if isinstance(worker, FixWorker):
                worker.answer(False)          # a question left open means "no"
            worker.wait(timeout_ms)

    # ---------------------------------------------------------------- activity

    def _set_activity(self, activity: str) -> None:
        self.activity = activity
        self.activity_changed.emit(activity)

    @property
    def busy(self) -> bool:
        return bool(self.activity)

    # ---------------------------------------------------------------- notifications

    def notify(self, title: str, text: str, kind: str = "info") -> None:
        self.notifications.insert(0, Notification(datetime.now(), title, text, kind))
        del self.notifications[50:]
        self.unread += 1
        self.notifications_changed.emit()

    def mark_read(self) -> None:
        self.unread = 0
        self.notifications_changed.emit()

    # ---------------------------------------------------------------- settings

    def save_settings(self, settings: GuiSettings) -> str:
        """Save and apply; returns an error message or ""."""
        self.settings = settings.normalised()
        try:
            self.store.save(self.settings)
            error = ""
        except OSError as exc:
            error = f"Settings could not be saved: {exc}"
        self.settings_changed.emit(self.settings)
        return error

    # ---------------------------------------------------------------- scanning

    def start_scan(self, categories: list[Category]) -> bool:
        if self.busy:
            return False
        worker = ScanWorker(self.backend, categories)
        worker.progressed.connect(self.scan_progress.emit)
        worker.finished_scan.connect(self._scan_done)
        worker.failed.connect(self._scan_error)
        self._scan = worker
        self._keep(worker)
        self._set_activity("scan")
        self.scan_started.emit(categories)
        worker.start()
        return True

    def cancel_scan(self) -> None:
        if self._scan is not None:
            self._scan.cancel()

    @property
    def scan_cancel_requested(self) -> bool:
        return self._scan is not None and self._scan.cancel_requested

    def _scan_done(self, outcome: ScanOutcome) -> None:
        self._scan = None
        self._set_activity("")
        self.scan_finished.emit(outcome)
        self.data_changed.emit()
        if not self.settings.notify_scan_finished:
            return
        scan = outcome.report.scan
        threshold = Severity(self.settings.notify_min_severity).rank
        serious = [f for f in scan.findings if f.severity.rank >= threshold]
        if outcome.report.diagnosis_error:
            self.notify("Scan finished with an error", outcome.report.diagnosis_error, "critical")
        elif scan.status.value == "cancelled":
            self.notify("Scan cancelled", "Results that finished before cancelling were kept.", "warning")
        elif serious:
            worst = "critical" if any(f.severity is Severity.CRITICAL for f in serious) else "warning"
            self.notify("Scan finished", f"{len(serious)} finding(s) at {self.settings.notify_min_severity} "
                                         "or above need your attention.", worst)
        else:
            self.notify("Scan finished", f"{len(scan.findings)} finding(s); nothing at "
                                         f"{self.settings.notify_min_severity} or above.", "success")

    def _scan_error(self, message: str) -> None:
        self._scan = None
        self._set_activity("")
        self.scan_failed.emit(message)
        self.notify("Scan failed", message, "critical")

    # ---------------------------------------------------------------- repairs

    def apply_fix(self, row: FindingRow, *, force: bool = False) -> bool:
        return self._start_fix(FixWorker.APPLY, row.finding.finding_id or "", force=force,
                               target_label=row.finding.target, title=f"Apply fix for "
                                                                      f"{row.finding.finding_id}",
                               info_id=row.finding.fix_id)

    def preview_fix(self, finding_id: str, on_done: Callable[[str, FixOutcome], None]) -> None:
        """Dry run (FR-REM-002): collect what would change; nothing is changed or asked."""
        collected = _CollectingUI()

        def work() -> tuple[str, FixOutcome]:
            outcome = self.backend.preview_fix(finding_id, collected)
            return "\n\n".join(collected.shown), outcome

        self.run(work, lambda result: on_done(*result))

    def undo(self, action_id: str, fix_id: str, target: str) -> bool:
        return self._start_fix(FixWorker.UNDO, action_id, target_label=target,
                               title=f"Undo {action_id}", info_id=fix_id, action_word="Undo")

    def start_up(self, on_done: Callable[[StartupResult], None],
                 on_error: Callable[[str], None] | None = None) -> None:
        """Housekeeping and crash recovery in the background (shared with the CLI)."""
        worker = FixWorker(self.backend, FixWorker.STARTUP)
        self._wire_fix(worker, "Finish an interrupted fix", None, "", "Continue")
        worker.finished_fix.connect(on_done)
        worker.failed.connect(on_error or (lambda msg: self.notify("Start-up check failed", msg, "critical")))
        self._keep(worker)
        worker.start()

    def _start_fix(self, mode: str, target: str, *, target_label: str, title: str,
                   info_id: str | None, force: bool = False, action_word: str = "Apply fix") -> bool:
        if self.busy:
            return False
        worker = FixWorker(self.backend, mode, target, force=force)
        self._wire_fix(worker, title, info_id, target_label, action_word)
        worker.finished_fix.connect(lambda outcome: self._fix_done(title, outcome))
        worker.failed.connect(lambda msg: self._fix_failed(title, msg))
        self._keep(worker)
        self._set_activity("repair")
        worker.start()
        return True

    def _wire_fix(self, worker: FixWorker, title: str, info_id: str | None, target_label: str,
                  action_word: str) -> None:
        worker.message.connect(self.repair_message.emit)

        def ask(preview: str, question: str) -> None:
            info = fix_info(info_id) if info_id else None
            dialog = ConfirmRepairDialog(
                title=title, preview=preview, question=question, info=info, target=target_label,
                require_typed_id=self.settings.type_fix_id_for_high_risk,
                show_preview=self.settings.show_technical_preview or worker.mode == FixWorker.STARTUP,
                action_word=action_word, parent=self.window)
            worker.answer(self.confirm_handler(dialog))

        worker.confirm_needed.connect(ask)

    def _fix_done(self, title: str, outcome: FixOutcome) -> None:
        self._set_activity("")
        self.data_changed.emit()
        kind = {"applied": "success", "undone": "success", "declined": "info",
                "dry-run": "info"}.get(outcome.status, "warning" if outcome.status in
                                       ("refused", "cancelled", "expired") else "critical")
        message = friendly_message(outcome.message)
        if self.settings.notify_repair_result:
            self.notify(f"{title}: {outcome.status}", message, kind)
        if outcome.status != "declined":
            self.result_handler(ResultDialog(title, outcome.status, message, outcome.manual_steps,
                                             self.window))

    def _fix_failed(self, title: str, message: str) -> None:
        self._set_activity("")
        self.data_changed.emit()
        self.notify(f"{title} failed", message, "critical")
        self.result_handler(ResultDialog(title, "error", message, None, self.window))
