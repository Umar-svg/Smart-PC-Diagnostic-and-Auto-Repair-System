"""Runs a scan: all requested collectors at the same time (FR-SCN-001, 002).

Responsibilities:
* start one asyncio task per category and report progress (FR-SCN-013);
* turn a collector that crashes or hangs into an "incomplete" category
  instead of a failed scan (FR-ERR-001);
* support cancelling with Ctrl+C; whatever finished is kept and the scan is
  recorded as "cancelled" (FR-SCN-013);
* write the scan record to the audit log, but still show results if the log
  cannot be written (FR-ERR-004 allows scans then).

After collection the diagnosis layer turns the raw data into ranked
findings (Phase 3); they are saved with the scan.
"""
from __future__ import annotations

import asyncio
import logging
import sqlite3
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ..audit import AuditJournal, EventType, ScanRepository
from ..collection.base import Collector
from ..collection.models import CollectionResult
from ..common.errors import SmartPcDiagError
from ..common.models import Category, CategoryResult, Finding, Scan, ScanStatus, parse_scan_id
from ..common.timeutil import utc_now_iso
from ..diagnosis import Diagnoser

if TYPE_CHECKING:
    from .context import AppContext

log = logging.getLogger(__name__)

COLLECTOR_TIMEOUT_SECONDS = 90.0   # safety net; a full scan should take under 60 s (NFR-PER-001)


@dataclass(frozen=True)
class ProgressEvent:
    category: Category
    stage: str                  # "started" or "finished"
    complete: bool = True
    duration_seconds: float = 0.0
    reason: str = ""


@dataclass(frozen=True)
class ScanRecorder:
    """Where to save scans. Optional: scans still run when the log is unavailable."""

    scans: ScanRepository
    journal: AuditJournal
    retention_count: int


@dataclass
class ScanReport:
    scan: Scan
    results: dict[Category, CollectionResult] = field(default_factory=dict)
    recorded: bool = False
    record_error: str = ""
    diagnosis_error: str = ""

    @property
    def findings(self) -> list[Finding]:
        return self.scan.findings


class ScanCoordinator:
    def __init__(self, collectors: Mapping[Category, Collector], *, windows_user: str,
                 elevated: bool, recorder: ScanRecorder | None = None,
                 diagnoser: Diagnoser | None = None,
                 progress: Callable[[ProgressEvent], None] | None = None,
                 collector_timeout: float = COLLECTOR_TIMEOUT_SECONDS) -> None:
        self._collectors = dict(collectors)
        self._recorder = recorder
        self._diagnoser = diagnoser
        self._progress = progress or (lambda _event: None)
        self._timeout = collector_timeout
        self._user = windows_user
        self._elevated = elevated
        self._categories: list[Category] = []
        self._results: dict[Category, CollectionResult] = {}
        self._started_at = ""

    # -- public ----------------------------------------------------------------

    def run_blocking(self, categories: Sequence[Category] | None = None) -> ScanReport:
        """Entry point for the CLI. Ctrl+C cancels and keeps partial results."""
        try:
            return asyncio.run(self.run(categories))
        except KeyboardInterrupt:
            return self.finish(ScanStatus.CANCELLED)

    def run_cancellable(self, categories: Sequence[Category] | None,
                        cancel: threading.Event, poll_seconds: float = 0.1) -> ScanReport:
        """Entry point for the GUI worker thread: setting ``cancel`` stops the scan.

        Runs its own event loop in the calling thread. Whatever finished before
        the cancel is kept and the scan is recorded as "cancelled" (FR-SCN-013).
        """
        async def supervise() -> ScanReport:
            task = asyncio.ensure_future(self.run(categories))
            while not task.done():
                if cancel.is_set():
                    task.cancel()
                await asyncio.wait({task}, timeout=poll_seconds)
            return task.result()

        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(supervise())
        except asyncio.CancelledError:
            return self.finish(ScanStatus.CANCELLED)
        finally:
            # Collector threads that are still busy finish on their own; they only read.
            loop.close()

    async def run(self, categories: Sequence[Category] | None = None) -> ScanReport:
        self._categories = list(dict.fromkeys(categories or list(Category)))
        self._results = {}
        self._started_at = utc_now_iso()
        self._record_event(EventType.SCAN_STARTED,
                           detail="categories: " + ", ".join(c.value for c in self._categories))
        await asyncio.gather(*(self._run_one(c) for c in self._categories))
        status = (ScanStatus.COMPLETED if all(r.complete for r in self._results.values())
                  else ScanStatus.INCOMPLETE)
        return self.finish(status)

    def finish(self, status: ScanStatus) -> ScanReport:
        """Build the Scan from whatever finished and record it."""
        for category in self._categories:   # categories cut off by cancelling
            if category not in self._results:
                cut = CollectionResult(category)
                cut.add_problem("scan was cancelled before this category finished")
                self._results[category] = cut
        scan = Scan(
            started_at=self._started_at or utc_now_iso(), finished_at=utc_now_iso(),
            categories=self._categories, status=status, windows_user=self._user,
            elevated=self._elevated,
            category_results=[CategoryResult(c, self._results[c].complete, self._results[c].reason)
                              for c in self._categories],
        )
        report = ScanReport(scan=scan, results=dict(self._results))
        self._diagnose(report)
        self._save(report)
        return report

    # -- internals ---------------------------------------------------------------

    async def _run_one(self, category: Category) -> None:
        self._progress(ProgressEvent(category, "started"))
        started = time.perf_counter()
        collector = self._collectors.get(category)
        if collector is None:
            result = CollectionResult(category)
            result.add_problem("no collector is available for this category")
        else:
            try:
                result = await asyncio.wait_for(collector.collect(), self._timeout)
            except asyncio.TimeoutError:
                result = CollectionResult(category)
                result.add_problem(f"stopped after {self._timeout:.0f} s without finishing")
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # one broken collector must not stop the scan (FR-ERR-001)
                log.exception("Collector for %s failed", category.value)
                result = CollectionResult(category)
                result.add_problem(f"collector failed: {exc}")
        result.duration_seconds = time.perf_counter() - started
        self._results[category] = result
        self._progress(ProgressEvent(category, "finished", result.complete,
                                     result.duration_seconds, result.reason))

    def _diagnose(self, report: ScanReport) -> None:
        if self._diagnoser is None:
            return
        try:
            report.scan.findings = self._diagnoser.diagnose(
                [report.results[c] for c in report.scan.categories])
        except Exception as exc:  # a diagnosis bug must not lose the collected data
            log.exception("Diagnosis failed")
            report.diagnosis_error = str(exc)

    def _save(self, report: ScanReport) -> None:
        if self._recorder is None:
            report.record_error = "the audit log is not available"
            return
        try:
            self._recorder.scans.save(report.scan)
            self._record_event(EventType.SCAN_FINISHED, scan_id=parse_scan_id(report.scan.scan_id),
                               outcome=report.scan.status.value)
            self._recorder.scans.enforce_retention(self._recorder.retention_count)
            report.recorded = True
        except (sqlite3.Error, SmartPcDiagError) as exc:
            log.warning("Scan could not be recorded: %s", exc)
            report.record_error = str(exc)

    def _record_event(self, event_type: EventType, **fields: object) -> None:
        if self._recorder is None:
            return
        try:
            self._recorder.journal.record(event_type, windows_user=self._user,
                                          elevated=self._elevated, **fields)
        except (sqlite3.Error, SmartPcDiagError) as exc:
            log.warning("Audit event '%s' could not be written: %s", event_type.value, exc)


def create_scan_coordinator(context: "AppContext",
                            progress: Callable[[ProgressEvent], None] | None = None,
                            ) -> tuple[ScanCoordinator, list[str]]:
    """The coordinator every interface uses, plus any warnings from loading rules.json."""
    diagnoser = Diagnoser(context.config)
    recorder = ScanRecorder(context.scans, context.journal, context.config.scan_retention_count)
    coordinator = ScanCoordinator(context.collectors(), windows_user=context.windows_user,
                                  elevated=context.is_admin, recorder=recorder,
                                  diagnoser=diagnoser, progress=progress)
    return coordinator, list(diagnoser.rules.errors)
