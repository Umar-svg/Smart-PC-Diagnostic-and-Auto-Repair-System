"""Reports: review a scan's summary, issues and repairs, and export it.

The data comes from ``report_service.build_report``, the same dictionary the
CLI's ``report`` command and the local API use, so all three always agree.
Export writes the same offline HTML page or JSON file as the CLI (FR-UI-002/003).
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QComboBox, QFileDialog, QGridLayout, QHBoxLayout, QVBoxLayout

from ....application.overview_service import ScanSummary
from ....common.models import ActionRecord
from ..components.table import Column, fit_rows, make_table
from ..components.widgets import (
    Banner, Card, StateView, button, clear_layout, format_local, key_value_grid, label,
)
from .base import Page
from .repair import _fix_title


class ReportsPage(Page):
    key = "reports"
    title = "Reports"
    description = "Review a scan's results and the repairs made, then save them as HTML or JSON."
    icon_name = "reports"

    def __init__(self, controller, parent=None) -> None:
        super().__init__(controller, parent)
        self.data: dict[str, Any] | None = None

        bar = QHBoxLayout()
        bar.addWidget(label("Scan", "Muted"))
        self.scan_choice = QComboBox()
        self.scan_choice.setMinimumWidth(330)
        bar.addWidget(self.scan_choice)
        bar.addStretch(1)
        self.open_button = button("Open in browser", "external")
        self.html_button = button("Export HTML...", "download", "Primary")
        self.json_button = button("Export JSON...", "download")
        for b in (self.open_button, self.json_button, self.html_button):
            bar.addWidget(b)
        self.content.addLayout(bar)
        self.export_banner = Banner()
        self.content.addWidget(self.export_banner)

        self.state = StateView()
        self.state.retry.connect(self.refresh)
        self.content.addWidget(self.state)

        self.summary = Card("Summary", "reports")
        self.tiles = QGridLayout()
        self.tiles.setHorizontalSpacing(12)
        self.summary.body.addLayout(self.tiles)
        self.meta = QVBoxLayout()
        self.summary.body.addLayout(self.meta)
        self.content.addWidget(self.summary)

        self.issues = Card("Issues found", "findings")
        columns = [
            Column("Severity", lambda f: f["severity"], pill=True, width=105,
                   sort_key=lambda f: {"Critical": 0, "Warning": 1, "Info": 2}[f["severity"]]),
            Column("Finding", lambda f: f["title"], width=300),
            Column("Component", lambda f: f"{f['category'].capitalize()}: {f['target']}", width=200),
            Column("Recommended action", lambda f: _plain_action(f), stretch=True),
        ]
        self.issue_table, self.issue_model, _ = make_table(columns)
        self.issue_empty = label("No issues were found in this scan.", "Muted")
        self.issues.body.addWidget(self.issue_empty)
        self.issues.body.addWidget(self.issue_table)
        self.content.addWidget(self.issues)

        self.repairs = Card("Repairs for these issues", "repair")
        columns = [
            Column("When", lambda a: format_local(a.created_at), sort_key=lambda a: a.created_at, width=160),
            Column("Action", lambda a: a.action_id or "", width=80),
            Column("Repair", lambda a: _fix_title(a.fix_id), width=240),
            Column("Finding", lambda a: a.finding_id or "", width=80),
            Column("Outcome", lambda a: a.outcome.value.capitalize(), pill=True, stretch=True),
        ]
        self.repair_table, self.repair_model, _ = make_table(columns)
        self.repair_table.sortByColumn(0, Qt.SortOrder.DescendingOrder)
        self.repair_empty = label("No repairs were attempted for this scan's findings.", "Muted")
        self.repairs.body.addWidget(self.repair_empty)
        self.repairs.body.addWidget(self.repair_table)
        self.repairs.body.addWidget(label("Exported files contain the scan and its findings. The repair log "
                                          "stays in the app (see Scan History).", "Caption", wrap=True))
        self.content.addWidget(self.repairs)
        self.content.addStretch(1)

        self.scan_choice.currentIndexChanged.connect(self._load_report)
        self.html_button.clicked.connect(lambda: self._export("html"))
        self.json_button.clicked.connect(lambda: self._export("json"))
        self.open_button.clicked.connect(self._open_in_browser)
        self._set_content_visible(False)

    def _set_content_visible(self, visible: bool) -> None:
        for widget in (self.summary, self.issues, self.repairs):
            widget.setVisible(visible)
        for b in (self.open_button, self.html_button, self.json_button):
            b.setEnabled(visible)

    # ---------------------------------------------------------------- loading

    def refresh(self) -> None:
        self.state.show_loading("Loading reports...")
        self.state.show()
        self.controller.run(self.backend.scan_summaries, self._fill_scans,
                            lambda msg: self.state.show_error(msg, "Reports could not be loaded"))

    def _fill_scans(self, summaries: list[ScanSummary]) -> None:
        current = self.scan_choice.currentData()
        self.scan_choice.blockSignals(True)
        self.scan_choice.clear()
        for i, s in enumerate(summaries):
            self.scan_choice.addItem(f"{s.scan_id} \N{MIDDLE DOT} {format_local(s.started_at)} "
                                     "\N{MIDDLE DOT} "
                                     f"{s.scan_type}" + ("  (latest)" if i == 0 else ""), s.scan_id)
        self.scan_choice.setCurrentIndex(max(0, self.scan_choice.findData(current) if current else 0))
        self.scan_choice.blockSignals(False)
        self.scan_choice.setEnabled(bool(summaries))
        if not summaries:
            self.state.show_empty("No reports yet", "A report is made from a scan. Run a scan first.",
                                  "reports")
            self._set_content_visible(False)
            return
        self._load_report()

    def _load_report(self) -> None:
        scan_id = self.scan_choice.currentData()
        if not scan_id:
            return
        self.export_banner.set_message("")
        self.controller.run(lambda: self.backend.report(scan_id), self._show_report,
                            lambda msg: self.state.show_error(msg, "This report could not be built"))

    def _show_report(self, data: dict[str, Any]) -> None:
        self.data = data
        self.state.hide()
        self._set_content_visible(True)
        clear_layout(self.tiles)
        s = data["summary"]
        tiles = [("Findings", s["findings"], "text"), ("Critical", s["critical"], "critical"),
                 ("Warning", s["warning"], "warning"), ("Info", s["info"], "info"),
                 ("Fixable", s["fixable"], "accent")]
        for col, (name, value, role) in enumerate(tiles):
            tile = Card(padding=14, spacing=2)
            tile.setObjectName("InsetCard")
            tile.body.addWidget(label(name, "Caption"))
            number = label(str(value), "BigNumber")
            if role != "text":
                from ..components.themed import role_color, theme
                number.setStyleSheet(f"color: {role_color(theme(), role)};")
            tile.body.addWidget(number)
            self.tiles.addWidget(tile, 0, col)
        clear_layout(self.meta)
        scan = data["scan"]
        incomplete = [r["category"] for r in scan["category_results"] if not r["complete"]]
        self.meta.addWidget(key_value_grid([
            ("Scan", f"{scan['scan_id']} ({scan['status']}), "
                     f"{', '.join(c.capitalize() for c in scan['categories'])}"),
            ("When", f"{format_local(scan['started_at'])} to {format_local(scan['finished_at'])}"),
            ("Computer", f"{data['computer']['name']} \N{MIDDLE DOT} {data['computer']['windows']}"),
            ("Incomplete categories", ", ".join(incomplete) if incomplete else "None"),
            ("Generated by", f"{data['tool']['name']} {data['tool']['version']}"),
        ]))
        findings = data["findings"]
        self.issue_model.set_records(findings)
        fit_rows(self.issue_table, len(findings), maximum=12)
        self.issue_table.setVisible(bool(findings))
        self.issue_empty.setVisible(not findings)
        actions: list[ActionRecord] = data.get("actions", [])
        self.repair_model.set_records(actions)
        fit_rows(self.repair_table, len(actions), minimum=2)
        self.repair_table.setVisible(bool(actions))
        self.repair_empty.setVisible(not actions)

    # ---------------------------------------------------------------- export

    def _default_name(self, fmt: str) -> str:
        scan_id = self.data["scan"]["scan_id"] if self.data else "report"
        return f"SmartPCDiag-report-{scan_id}.{fmt}"

    def _export(self, fmt: str) -> None:
        if self.data is None:
            return
        start = str(Path.home() / "Documents" / self._default_name(fmt))
        path, _ = QFileDialog.getSaveFileName(self, f"Save report as {fmt.upper()}", start,
                                              "HTML page (*.html)" if fmt == "html" else "JSON file (*.json)")
        if path:
            self.save_to(Path(path), fmt)

    def save_to(self, path: Path, fmt: str) -> bool:
        try:
            self.backend.export_report(self.data or {}, path, fmt)
        except OSError as exc:
            self.export_banner.set_message(f"The report could not be saved: {exc}", "critical")
            return False
        self.export_banner.set_message(f"Saved to {path}", "success")
        return True

    def _open_in_browser(self) -> None:
        if self.data is None:
            return
        folder = Path(tempfile.gettempdir()) / "SmartPCDiag"
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.export_banner.set_message(f"Could not create a temporary folder: {exc}", "critical")
            return
        path = folder / self._default_name("html")
        if self.save_to(path, "html"):
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
            self.export_banner.set_message(f"Opened a copy in your browser ({path}).", "info")


def _plain_action(finding: dict[str, Any]) -> str:
    fix = finding.get("fix")
    if not fix:
        return "No automatic fix; see the explanation."
    if finding.get("previously_failed_action"):
        return f"{fix['title']} (failed before: {finding['previously_failed_action']})"
    return f"{fix['title']} ({fix['class']})"
