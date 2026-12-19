"""The one place where the GUI talks to the application layer.

Every method here is a thin call into code the CLI already uses (scan
coordinator, diagnosis, fix invoker, history, report builder). Nothing is
re-implemented for the GUI, so the GUI and the CLI can never disagree.

Threading: SQLite connections belong to the thread that opened them, so the
methods are called from worker threads and each call opens its own
``AppContext`` (``_session``). Opening one is cheap (a file open plus a schema
check). Live metrics do not need the database at all.
"""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ... import __version__
from ...application import overview_service
from ...application.context import AppContext, build_context
from ...application.fix_invoker import FixOutcome, FixUI, build_invoker
from ...application.history_service import HistoryFilter, list_history, recent_failure
from ...application.overview_service import Overview, ScanSummary
from ...application.report_service import build_report
from ...application.scan_coordinator import (
    ProgressEvent, ScanCoordinator, ScanReport, create_scan_coordinator,
)
from ...application.startup import StartupResult, start_up
from ...audit.database import SCHEMA_VERSION
from ...common.catalogue import FixInfo, fix_info
from ...common.errors import AuditLogUnavailable
from ...common.models import ActionRecord, ActionState, Category, Finding, Scan
from ...config import AppConfig, load_config
from ...diagnosis import Diagnoser
from ...windows import SystemInfo, WindowsSystemInfo
from ...windows.live_metrics import HardwareSummary, LiveMetrics, MetricsReader, PsutilMetricsReader
from ..reports import render_html, render_json

log = logging.getLogger(__name__)


@dataclass
class FindingRow:
    """A finding with everything the findings and repair pages show about it."""

    finding: Finding
    status: str
    fix: FixInfo | None
    failed_before: ActionRecord | None = None

    @property
    def fix_blocked_reason(self) -> str:
        if self.fix is None:
            return "Report only: no automatic fix exists for this finding."
        if self.failed_before is not None:
            return (f"This fix already failed on this item ({self.failed_before.action_id}, "
                    f"{self.failed_before.outcome.value}) in the last 30 days.")
        return ""


@dataclass
class ScanOutcome:
    report: ScanReport
    rule_warnings: list[str] = field(default_factory=list)
    unrecorded_reason: str = ""


@dataclass(frozen=True)
class DatabaseInfo:
    path: str
    size_bytes: int | None
    schema_version: int
    journal_mode: str
    writable: bool
    integrity_ok: bool | None
    scans: int
    actions: int
    data_dir: str


class GuiBackend:
    def __init__(self, config: AppConfig | None = None, *,
                 context_factory: Callable[[], AppContext] | None = None,
                 system: SystemInfo | None = None,
                 metrics_reader: MetricsReader | None = None) -> None:
        self.config = config or load_config()
        self._system = system or WindowsSystemInfo()
        self._context_factory = context_factory or (lambda: build_context(self.config, self._system))
        self._metrics = metrics_reader
        self._metrics_lock = threading.Lock()

    # ---------------------------------------------------------------- context

    @contextmanager
    def _session(self) -> Iterator[AppContext]:
        context = self._context_factory()
        try:
            yield context
        finally:
            context.close()

    @property
    def windows_user(self) -> str:
        return self._system.windows_user()

    @property
    def is_admin(self) -> bool:
        return self._system.is_admin()

    # ---------------------------------------------------------------- live data

    def _reader(self) -> MetricsReader:
        with self._metrics_lock:
            if self._metrics is None:
                from ...windows.wmi_client import WindowsWmiClient
                self._metrics = PsutilMetricsReader(WindowsWmiClient())
            return self._metrics

    def metrics(self) -> LiveMetrics:
        return self._reader().read()

    def hardware(self) -> HardwareSummary:
        return self._reader().hardware()

    # ---------------------------------------------------------------- overview & findings

    def overview(self) -> Overview:
        with self._session() as ctx:
            return overview_service.build_overview(ctx)

    def finding_rows(self, scan_id: str | None = None) -> tuple[Scan | None, list[FindingRow]]:
        """Findings of one scan (the latest by default), most serious first."""
        with self._session() as ctx:
            scan = ctx.scans.get(scan_id) if scan_id else ctx.scans.latest()
            if scan is None:
                return None, []
            rows = [FindingRow(f, overview_service.finding_status(ctx, f),
                               fix_info(f.fix_id) if f.fix_id else None, recent_failure(ctx, f))
                    for f in scan.findings]
            return scan, rows

    def scan_summaries(self, limit: int = 50) -> list[ScanSummary]:
        with self._session() as ctx:
            return overview_service.list_scan_summaries(ctx, limit)

    def actions(self, filters: HistoryFilter | None = None) -> list[ActionRecord]:
        with self._session() as ctx:
            return list_history(ctx, filters or HistoryFilter())

    def undoable_actions(self) -> list[ActionRecord]:
        """Applied fixes whose saved state still exists, newest first."""
        with self._session() as ctx:
            return [a for a in ctx.actions.history() if a.state is ActionState.APPLIED]

    def report(self, scan_id: str | None = None) -> dict[str, Any]:
        with self._session() as ctx:
            data = build_report(ctx, scan_id)
            refs = {f["finding_id"] for f in data["findings"]}
            data["actions"] = [a for a in ctx.actions.history() if a.finding_id in refs]
            return data

    @staticmethod
    def export_report(data: dict[str, Any], path: Path, fmt: str) -> None:
        """Write the report as ``html`` or ``json`` (OSError on failure)."""
        from ...common.files import write_atomically
        payload = {k: v for k, v in data.items() if k != "actions"}
        text = render_html(payload) if fmt == "html" else render_json(payload)
        write_atomically(path, text)

    # ---------------------------------------------------------------- scanning

    def scan(self, categories: list[Category], cancel: threading.Event,
             progress: Callable[[ProgressEvent], None]) -> ScanOutcome:
        try:
            with self._session() as ctx:
                coordinator, warnings = create_scan_coordinator(ctx, progress)
                return ScanOutcome(coordinator.run_cancellable(categories, cancel), warnings)
        except AuditLogUnavailable as exc:   # FR-ERR-004: scanning is still allowed
            from ...application.collector_factory import build_default_collectors
            diagnoser = Diagnoser(self.config)
            coordinator = ScanCoordinator(build_default_collectors(self.config),
                                          windows_user=self.windows_user, elevated=self.is_admin,
                                          diagnoser=diagnoser, progress=progress)
            return ScanOutcome(coordinator.run_cancellable(categories, cancel),
                               list(diagnoser.rules.errors), str(exc))

    # ---------------------------------------------------------------- repairs

    def apply_fix(self, finding_id: str, ui: FixUI, *, force: bool = False) -> FixOutcome:
        with self._session() as ctx:
            return build_invoker(ctx, ui).apply(finding_id, force=force)

    def preview_fix(self, finding_id: str, ui: FixUI) -> FixOutcome:
        """Dry run: shows what would change through ``ui.show``; changes nothing (FR-REM-002)."""
        with self._session() as ctx:
            return build_invoker(ctx, ui).apply(finding_id, dry_run=True)

    def undo(self, action_id: str, ui: FixUI) -> FixOutcome:
        with self._session() as ctx:
            return build_invoker(ctx, ui).undo(action_id)

    def start_up(self, ui: FixUI) -> StartupResult:
        with self._session() as ctx:
            return start_up(ctx, ui)

    # ---------------------------------------------------------------- settings page

    def database_info(self, check_integrity: bool = False) -> DatabaseInfo:
        path = self.config.database_path
        with self._session() as ctx:
            db = ctx.database
            size = Path(path).stat().st_size if Path(path).exists() else None
            return DatabaseInfo(
                path=str(path), size_bytes=size, schema_version=SCHEMA_VERSION,
                journal_mode=db.journal_mode, writable=db.is_writable(),
                integrity_ok=db.integrity_ok() if check_integrity else None,
                scans=ctx.scans.count(), actions=len(ctx.actions.history(limit=100000)),
                data_dir=str(self.config.data_dir))

    @staticmethod
    def version() -> str:
        return __version__
