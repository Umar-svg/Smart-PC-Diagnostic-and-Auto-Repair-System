"""Diagnostic Findings: filter, sort and inspect every finding of a scan.

Severity uses the SRS's three levels (Critical, Warning, Info; VR-01).
"Detected" is the start time of the scan that produced the finding. "Status"
comes from the audit log: whether a fix was applied, failed or undone since.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLineEdit, QSplitter, QStackedWidget, QVBoxLayout, QWidget,
)

from ....application import overview_service as ov
from ....application.overview_service import ScanSummary
from ....common.models import Category, Scan, Severity
from ..components.table import Column, make_table, selected_record
from ..components.widgets import (
    Badge, Banner, Card, StateView, button, clear_layout, divider, format_local, label,
)
from ..services import FindingRow
from .base import Page

CATEGORY_LABEL = {c: c.value.capitalize() for c in Category}
CATEGORY_COLUMN = 6


def recommended_action(row: FindingRow) -> str:
    if row.fix is None:
        return ("No automatic fix exists. Follow the explanation above; the finding is reported "
                "for information.")
    if row.failed_before is not None:
        return (f"{row.fix.title}. It already failed on this item ({row.failed_before.action_id}); "
                "you can try it again, but check the history first.")
    if row.status == ov.FIXED:
        return f"{row.fix.title} was applied. It can be undone from the Repair Center."
    return f"{row.fix.title} ({row.fix.fix_class.value}). Undo: {row.fix.undo_action}."


class FindingsPage(Page):
    key = "findings"
    title = "Diagnostic Findings"
    description = "Every problem found by a scan, most serious first. Select one to see its evidence."
    icon_name = "findings"
    scrollable = False

    def __init__(self, controller, parent=None) -> None:
        super().__init__(controller, parent)
        self.scan: Scan | None = None
        self.is_latest = True

        # -- filters -------------------------------------------------------------
        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search title, component or ID")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(220)
        bar.addWidget(self.search, 2)
        self.severity = self._combo(["All severities"] + [s.value for s in reversed(list(Severity))])
        self.category = self._combo(["All categories"] + [CATEGORY_LABEL[c] for c in Category])
        self.status = self._combo(["All statuses", ov.OPEN, ov.FIXED, ov.FIX_FAILED, ov.UNDONE,
                                   ov.IN_PROGRESS, ov.UNDO_FAILED])
        self.scan_choice = QComboBox()
        self.scan_choice.setMinimumWidth(250)
        for combo in (self.severity, self.category, self.status):
            bar.addWidget(combo, 1)
        bar.addWidget(self.scan_choice, 1)
        self.content.addLayout(bar)
        self.notice = Banner()
        self.content.addWidget(self.notice)

        # -- table + detail -----------------------------------------------------
        columns = [
            Column("Severity", lambda r: r.finding.severity.value,
                   sort_key=lambda r: -r.finding.severity.rank, pill=True, width=104),
            Column("Finding", lambda r: r.finding.title, stretch=True),
            Column("Component",
                   lambda r: f"{CATEGORY_LABEL[r.finding.category]} \N{MIDDLE DOT} {r.finding.target}",
                   width=190),
            Column("Status", lambda r: r.status, pill=True, width=104),
            Column("Fix", lambda r: "Available" if r.fix else "Report only", width=108),
            Column("ID", lambda r: r.finding.finding_id or "", width=70),
            Column("Category", lambda r: CATEGORY_LABEL[r.finding.category]),   # hidden; used to filter
        ]
        self.table, self.model, self.proxy = make_table(columns)
        self.table.setColumnHidden(CATEGORY_COLUMN, True)
        self.table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self.stack = QStackedWidget()
        self.state = StateView()
        self.state.retry.connect(self.refresh)
        self.stack.addWidget(self.state)
        self.stack.addWidget(self.table)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self.stack)
        self.detail = Card(padding=20)
        self.detail.setMinimumWidth(320)
        detail_holder = QWidget()
        holder = QVBoxLayout(detail_holder)
        holder.setContentsMargins(0, 0, 0, 0)
        holder.addWidget(self.detail)
        splitter.addWidget(detail_holder)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([820, 380])
        self.content.addWidget(splitter, 1)
        self.count = label("", "Caption")
        self.content.addWidget(self.count)

        self.search.textChanged.connect(self._apply_filters)
        for combo in (self.severity, self.category, self.status):
            combo.currentIndexChanged.connect(self._apply_filters)
        self.scan_choice.currentIndexChanged.connect(self._scan_chosen)
        self.table.selectionModel().selectionChanged.connect(self._show_selected)
        controller.activity_changed.connect(lambda _a: self._show_selected())
        self._show_detail(None)

    @staticmethod
    def _combo(items: list[str]) -> QComboBox:
        combo = QComboBox()
        combo.addItems(items)
        return combo

    # ---------------------------------------------------------------- loading

    def refresh(self) -> None:
        self.stack.setCurrentWidget(self.state)
        self.state.show_loading("Loading findings...")
        self.controller.run(self.backend.scan_summaries, self._fill_scans, self._failed)

    def _fill_scans(self, summaries: list[ScanSummary]) -> None:
        current = self.scan_choice.currentData()
        self.scan_choice.blockSignals(True)
        self.scan_choice.clear()
        for i, s in enumerate(summaries):
            text = f"{s.scan_id} \N{MIDDLE DOT} {format_local(s.started_at)}"
            text += "  (latest)" if i == 0 else ""
            self.scan_choice.addItem(text, s.scan_id)
        index = self.scan_choice.findData(current) if current else 0
        self.scan_choice.setCurrentIndex(max(0, index))
        self.scan_choice.setEnabled(bool(summaries))
        self.scan_choice.blockSignals(False)
        if not summaries:
            self.state.show_empty("No findings yet", "Run a scan to see what it finds. Scanning only "
                                                     "reads information.", "search")
            self.model.set_records([])
            self.count.setText("")
            self._show_detail(None)
            return
        self._load_scan(self.scan_choice.currentData())

    def select_scan(self, scan_id: str) -> None:
        index = self.scan_choice.findData(scan_id)
        if index >= 0:
            self.scan_choice.setCurrentIndex(index)

    def _scan_chosen(self) -> None:
        scan_id = self.scan_choice.currentData()
        if scan_id:
            self._load_scan(scan_id)

    def _load_scan(self, scan_id: str) -> None:
        self.is_latest = self.scan_choice.currentIndex() == 0
        self.controller.run(lambda: self.backend.finding_rows(scan_id), self._show_rows, self._failed)

    def _failed(self, message: str) -> None:
        self.stack.setCurrentWidget(self.state)
        self.state.show_error(message, "Findings could not be loaded")

    def _show_rows(self, result: tuple[Scan | None, list[FindingRow]]) -> None:
        self.scan, rows = result
        self.model.set_records(rows)
        if self.scan is not None and not self.is_latest:
            self.notice.set_message("You are looking at an older scan. Fixes can only be applied to "
                                    "findings of the latest scan, so its results are still current.", "info")
        else:
            self.notice.set_message("")
        if not rows:
            self.stack.setCurrentWidget(self.state)
            self.state.show_empty("No problems found", "This scan found nothing in the categories it "
                                                       "checked.", "check-circle")
        else:
            self.stack.setCurrentWidget(self.table)
        self._apply_filters()
        if rows:
            self.table.selectRow(0)
        else:
            self._show_detail(None)

    # ---------------------------------------------------------------- filters

    def _apply_filters(self) -> None:
        self.proxy.set_text(self.search.text())
        self.proxy.set_rule(0, None if self.severity.currentIndex() == 0 else {self.severity.currentText()})
        self.proxy.set_rule(3, None if self.status.currentIndex() == 0 else {self.status.currentText()})
        self.proxy.set_rule(CATEGORY_COLUMN,
                            None if self.category.currentIndex() == 0 else {self.category.currentText()})
        shown, total = self.proxy.rowCount(), self.model.rowCount()
        self.count.setText(f"Showing {shown} of {total} finding(s)" if total else "")

    # ---------------------------------------------------------------- detail

    def _show_selected(self, *_args) -> None:
        self._show_detail(selected_record(self.table))

    def _show_detail(self, row: FindingRow | None) -> None:
        body = self.detail.body
        clear_layout(body)
        if row is None:
            body.addStretch(1)
            hint = label("Select a finding to see its explanation, evidence and recommended action.",
                         "Muted", wrap=True)
            hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
            body.addWidget(hint)
            body.addStretch(1)
            return
        f = row.finding
        badges = QHBoxLayout()
        badges.addWidget(Badge(f.severity.value, f.severity.value))
        badges.addWidget(Badge(row.status, row.status))
        badges.addStretch(1)
        badges.addWidget(label(f.finding_id or "", "Caption"))
        body.addLayout(badges)
        body.addWidget(label(f.title, "SectionTitle", wrap=True, selectable=True))
        body.addWidget(label(f.explanation, wrap=True, selectable=True))
        body.addWidget(divider())
        for title, value in (("Affected component", f"{CATEGORY_LABEL[f.category]}: {f.target}"),
                             ("Detected", format_local(self.scan.started_at) if self.scan else "-"),
                             ("Recommended action", recommended_action(row))):
            body.addWidget(label(title, "Caption"))
            body.addWidget(label(value, wrap=True, selectable=True))
        if f.rule_id:
            body.addWidget(label("Correlation rule", "Caption"))
            body.addWidget(label(f"{f.rule_id}: this finding links evidence from more than one category.",
                                 wrap=True))
        body.addWidget(label(f"Evidence ({len(f.evidence)})", "Caption"))
        for evidence in f.evidence[:8]:
            when = format_local(evidence.observed_at)
            item = label(f"\N{BULLET} {evidence.source}, {when}: {evidence.detail}",
                         "Muted", wrap=True, selectable=True)
            body.addWidget(item)
        if len(f.evidence) > 8:
            body.addWidget(label(f"... and {len(f.evidence) - 8} more", "Caption"))
        body.addStretch(1)
        self._add_actions(row)

    def _add_actions(self, row: FindingRow) -> None:
        body = self.detail.body
        reason = ""
        if row.fix is None:
            return
        if not self.is_latest:
            reason = "Fixes are available for the latest scan only."
        elif row.status in (ov.FIXED, ov.IN_PROGRESS):
            reason = "Already fixed." if row.status == ov.FIXED else "A fix is in progress."
        elif self.controller.busy:
            reason = "Another scan or repair is running."
        elif row.fix.needs_admin and not self.backend.is_admin:
            reason = "This fix needs administrator rights. Restart the app with 'Run as administrator'."
        actions = QHBoxLayout()
        preview = button("Preview", "eye")
        preview.setToolTip("Show exactly what would change. Nothing is changed.")
        preview.setEnabled(self.is_latest and not self.controller.busy)
        preview.clicked.connect(lambda: self._preview(row))
        actions.addWidget(preview)
        actions.addStretch(1)
        if row.failed_before is not None and not reason:
            retry = button("Try again anyway", "repair")
            retry.clicked.connect(lambda: self.controller.apply_fix(row, force=True))
            actions.addWidget(retry)
        else:
            apply = button("Apply fix...", "repair", "Primary")
            apply.setEnabled(not reason)
            apply.clicked.connect(lambda: self.controller.apply_fix(row))
            actions.addWidget(apply)
        if reason or row.fix_blocked_reason:
            body.addWidget(label(reason or row.fix_blocked_reason, "Caption", wrap=True))
        body.addLayout(actions)

    def _preview(self, row: FindingRow) -> None:
        from ..components.dialogs import ResultDialog

        def done(text: str, outcome) -> None:
            status = "dry-run" if outcome.status == "dry-run" else outcome.status
            self.controller.result_handler(ResultDialog(
                f"Preview of the fix for {row.finding.finding_id}", status,
                (text or outcome.message) + ("\n\nNothing was changed." if status == "dry-run" else ""),
                None, self.controller.window))
        self.controller.preview_fix(row.finding.finding_id or "", done)
