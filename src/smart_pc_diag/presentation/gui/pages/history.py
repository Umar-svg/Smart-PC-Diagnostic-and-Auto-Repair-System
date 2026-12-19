"""Scan History: earlier scans (newest first) and the full repair log.

The repair log uses the same filters as ``history`` in the CLI (FR-LOG-003),
through ``history_service.list_history``.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QVBoxLayout

from ....application.history_service import HistoryFilter
from ....application.overview_service import ScanSummary
from ....common.models import ActionRecord, Category, Scan
from ..components.table import Column, fit_rows, make_table, selected_record
from ..components.widgets import (
    Badge, Banner, Card, StateView, button, clear_layout, format_duration, format_local, key_value_grid,
    label,
)
from ..services import FindingRow
from .base import Page
from .repair import _fix_title

OUTCOME_FILTERS = [("All outcomes", ""), ("Succeeded", "success"), ("Failed or rolled back", "failed"),
                   ("Undone", "undone"), ("Declined", "declined"), ("Cancelled", "cancelled"),
                   ("Expired", "expired")]


class HistoryPage(Page):
    key = "history"
    title = "Scan History"
    description = "Earlier scans and every repair ever attempted, from the audit log."
    icon_name = "history"

    def __init__(self, controller, parent=None) -> None:
        super().__init__(controller, parent)

        scans = Card("Scans", "scan")
        scans.body.addWidget(label(f"The newest {controller.backend.config.scan_retention_count} scans are "
                                   f"kept. "
                                   "Double-click a scan to see its findings.", "Caption", wrap=True))
        columns = [
            Column("Date and time", lambda s: format_local(s.started_at), sort_key=lambda s: s.started_at,
                   width=170),
            Column("Type", lambda s: s.scan_type, width=80),
            Column("Status", lambda s: s.status.capitalize(), pill=True, width=115),
            Column("Findings", lambda s: str(s.findings), sort_key=lambda s: s.findings, width=85,
                   align_right=True),
            Column("Critical / Warning", lambda s: f"{s.critical} / {s.warning}",
                   sort_key=lambda s: (s.critical, s.warning), width=150),
            Column("Duration", lambda s: format_duration(s.duration_seconds),
                   sort_key=lambda s: s.duration_seconds or 0, width=90),
            Column("Scan", lambda s: s.scan_id, stretch=True),
        ]
        self.scan_table, self.scan_model, _ = make_table(columns)
        self.scan_table.sortByColumn(0, Qt.SortOrder.DescendingOrder)
        self.scan_state = StateView()
        self.scan_state.retry.connect(self.refresh)
        scans.body.addWidget(self.scan_state)
        scans.body.addWidget(self.scan_table)
        self.scan_detail = QVBoxLayout()
        self.scan_detail.setSpacing(8)
        scans.body.addLayout(self.scan_detail)
        self.content.addWidget(scans)

        repairs = Card("Repair log", "repair")
        filters = QHBoxLayout()
        self.outcome = QComboBox()
        for text, value in OUTCOME_FILTERS:
            self.outcome.addItem(text, value)
        self.category = QComboBox()
        self.category.addItem("All categories", "")
        for c in Category:
            self.category.addItem(c.value.capitalize(), c.value)
        self.since = QLineEdit()
        self.since.setPlaceholderText("From (YYYY-MM-DD)")
        self.until = QLineEdit()
        self.until.setPlaceholderText("To (YYYY-MM-DD)")
        apply = button("Apply filters", "filter")
        apply.clicked.connect(self._load_actions)
        for widget in (self.outcome, self.category, self.since, self.until):
            filters.addWidget(widget, 1)
        filters.addWidget(apply)
        repairs.body.addLayout(filters)
        self.filter_error = Banner()
        repairs.body.addWidget(self.filter_error)
        columns = [
            Column("When", lambda a: format_local(a.created_at), sort_key=lambda a: a.created_at, width=160),
            Column("Action", lambda a: a.action_id or "", width=80),
            Column("Repair", lambda a: _fix_title(a.fix_id), width=230),
            Column("Target", lambda a: a.target, width=150),
            Column("Outcome", lambda a: a.outcome.value.capitalize(), pill=True, width=150),
            Column("Details", lambda a: a.message, stretch=True),
        ]
        self.action_table, self.action_model, _ = make_table(columns)
        self.action_table.sortByColumn(0, Qt.SortOrder.DescendingOrder)
        self.action_empty = label("No repairs match these filters.", "Muted")
        repairs.body.addWidget(self.action_empty)
        repairs.body.addWidget(self.action_table)
        self.content.addWidget(repairs)
        self.content.addStretch(1)

        self.scan_table.selectionModel().selectionChanged.connect(self._scan_selected)
        self.scan_table.doubleClicked.connect(lambda _i: self._open_findings())
        self.outcome.currentIndexChanged.connect(self._load_actions)
        self.category.currentIndexChanged.connect(self._load_actions)

    def refresh(self) -> None:
        self.scan_state.show_loading("Loading scans...")
        self.scan_state.show()
        self.scan_table.hide()
        self.controller.run(self.backend.scan_summaries, self._show_scans,
                            lambda msg: self.scan_state.show_error(msg, "History could not be loaded"))
        self._load_actions()

    def _show_scans(self, summaries: list[ScanSummary]) -> None:
        self.scan_model.set_records(summaries)
        fit_rows(self.scan_table, len(summaries), maximum=8)
        if not summaries:
            self.scan_state.show_empty("No scans yet", "Scans you run appear here.", "history")
        self.scan_state.setVisible(not summaries)
        self.scan_table.setVisible(bool(summaries))
        if summaries:
            self.scan_table.selectRow(0)
        else:
            clear_layout(self.scan_detail)

    def _scan_selected(self, *_args) -> None:
        summary: ScanSummary | None = selected_record(self.scan_table)
        clear_layout(self.scan_detail)
        if summary is None:
            return
        self.scan_detail.addWidget(label("Loading details...", "Caption"))
        self.controller.run(lambda: self.backend.finding_rows(summary.scan_id),
                            lambda result: self._show_scan_detail(summary, result),
                            lambda msg: self.scan_detail.addWidget(label(msg, "Muted", wrap=True)))

    def _show_scan_detail(self, summary: ScanSummary, result: tuple[Scan | None, list[FindingRow]]) -> None:
        if selected_record(self.scan_table) is not summary:
            return          # the selection moved on while loading
        clear_layout(self.scan_detail)
        scan, _rows = result
        if scan is None:
            return
        top = QHBoxLayout()
        top.addWidget(label(f"{scan.scan_id}: {summary.scan_type} scan", "CardTitle"))
        top.addWidget(Badge(scan.status.value.capitalize(), scan.status.value))
        top.addStretch(1)
        open_button = button("View findings", "findings")
        open_button.clicked.connect(self._open_findings)
        top.addWidget(open_button)
        self.scan_detail.addLayout(top)
        parts = []
        for result_row in scan.category_results:
            text = "complete" if result_row.complete else f"incomplete: {result_row.reason}"
            parts.append((result_row.category.value.capitalize(), text))
        parts += [("Started", format_local(scan.started_at, with_seconds=True)),
                  ("Finished", format_local(scan.finished_at, with_seconds=True)),
                  ("Run by",
                   f"{scan.windows_user} ({'administrator' if scan.elevated else 'standard user'})")]
        self.scan_detail.addWidget(key_value_grid(parts))

    def _open_findings(self) -> None:
        summary: ScanSummary | None = selected_record(self.scan_table)
        if summary is not None:
            self.controller.show_scan_requested.emit(summary.scan_id)

    def _load_actions(self) -> None:
        filters = HistoryFilter(category=self.category.currentData() or None,
                                since=self.since.text().strip() or None,
                                until=self.until.text().strip() or None,
                                outcome=self.outcome.currentData() or None)
        self.filter_error.set_message("")
        self.controller.run(lambda: self.backend.actions(filters), self._show_actions,
                            lambda msg: self.filter_error.set_message(msg, "warning"))

    def _show_actions(self, actions: list[ActionRecord]) -> None:
        self.action_model.set_records(actions)
        fit_rows(self.action_table, len(actions), maximum=12)
        self.action_table.setVisible(bool(actions))
        self.action_empty.setVisible(not actions)
