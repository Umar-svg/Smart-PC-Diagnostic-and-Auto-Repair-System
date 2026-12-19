"""System Scan: choose quick or full, watch progress, cancel at any time.

The scan runs in a background thread (``ScanWorker``); the four categories run
at the same time inside it (asyncio). Progress events arrive as Qt signals.

Honest progress: the percentage is "categories finished / categories
started". Findings are counted by the diagnosis step, which runs once
collection is complete, so the counter shows the real number at the end
instead of a guess during the scan.
"""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QProgressBar, QVBoxLayout

from ....application.overview_service import FULL_SCAN, QUICK_SCAN
from ....application.scan_coordinator import ProgressEvent
from ....common.models import Category, Severity
from ..components.widgets import (
    Badge, Banner, Card, OptionCard, Spinner, button, clear_layout, format_duration, icon_label, label,
)
from ..services import ScanOutcome
from .base import Page

CATEGORY_INFO = {
    Category.DISK: ("disk", "Disk",
                    "Free space, SMART health, file-system and disk errors in the event log."),
    Category.DRIVERS: ("drivers", "Drivers", "Device Manager problem codes and recent driver crashes."),
    Category.PROCESSES: ("processes", "Processes", "Programs not responding, and high CPU or memory use "
                                                   "over a 10-second sample."),
    Category.NETWORK: ("network", "Network", "Adapters, IP address, gateway reachability and DNS lookups."),
}

NOT_COVERED = ("Start-up apps, Windows services and a full hardware inventory are not part of this "
               "version's scan (they are outside the SRS scope). Hardware details are shown on the "
               "Dashboard for reference only.")


class _CategoryRow:
    def __init__(self, category: Category) -> None:
        icon_name, name, text = CATEGORY_INFO[category]
        self.layout = QHBoxLayout()
        self.layout.setSpacing(12)
        self.layout.addWidget(icon_label(icon_name, "muted", 20))
        column = QVBoxLayout()
        column.setSpacing(2)
        column.addWidget(label(name, "CardTitle"))
        self.detail = label(text, "Caption", wrap=True)
        column.addWidget(self.detail)
        self.layout.addLayout(column, 1)
        self.spinner = Spinner(16)
        self.spinner.hide()
        self.layout.addWidget(self.spinner)
        self.time = label("", "Caption")
        self.layout.addWidget(self.time)
        self.badge = Badge("Waiting", "neutral")
        self.badge.setMinimumWidth(92)
        self.layout.addWidget(self.badge)
        self.default_text = text

    def set_state(self, state: str, tone: str, seconds: float | None = None, reason: str = "") -> None:
        self.badge.set_text(state, tone)
        self.time.setText(format_duration(seconds) if seconds is not None else "")
        self.detail.setText(reason or self.default_text)
        if state == "Running":
            self.spinner.start()
        else:
            self.spinner.stop()


class ScanPage(Page):
    key = "scan"
    title = "System Scan"
    description = "Read-only checks of disk, drivers, processes and network. Nothing is changed."
    icon_name = "scan"

    def __init__(self, controller, parent=None) -> None:
        super().__init__(controller, parent)
        self._categories: list[Category] = []
        self._finished: set[Category] = set()
        self._started = 0.0

        # -- choose --------------------------------------------------------------
        choose = Card("Choose a scan", "scan")
        options = QHBoxLayout()
        options.setSpacing(14)
        self.quick = OptionCard("Quick scan",
                                "Disk, drivers and network. Usually finishes in a few seconds.", "zap")
        self.full = OptionCard("Full scan",
                               "All four categories, including a 10-second CPU and memory sample. "
                               "About 12-20 seconds.", "scan")
        self.quick.selected.connect(lambda: self._choose("quick"))
        self.full.selected.connect(lambda: self._choose("full"))
        options.addWidget(self.quick, 1)
        options.addWidget(self.full, 1)
        choose.body.addLayout(options)
        actions = QHBoxLayout()
        self.admin_note = label("", "Caption", wrap=True)
        actions.addWidget(self.admin_note, 1)
        self.start_button = button("Start scan", "play", "Primary")
        self.start_button.clicked.connect(self._start)
        actions.addWidget(self.start_button)
        choose.body.addLayout(actions)
        self.content.addWidget(choose)

        # -- progress ---------------------------------------------------------------
        progress = Card("Progress", "processes")
        summary = QGridLayout()
        summary.setHorizontalSpacing(28)
        self.status = Badge("Idle", "neutral")
        self.percent = label("0%", "BigNumber")
        self.current = label("No scan running.", "Muted", wrap=True)
        self.elapsed = label("-", "CardTitle")
        self.issues = label("-", "CardTitle")
        for col, (title, widget) in enumerate((("Status", self.status), ("Complete", self.percent),
                                               ("Elapsed", self.elapsed), ("Findings", self.issues))):
            summary.addWidget(label(title, "Caption"), 0, col)
            summary.addWidget(widget, 1, col, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        summary.setColumnStretch(4, 1)
        self.cancel_button = button("Cancel scan", "stop", "Danger")
        self.cancel_button.clicked.connect(self._cancel)
        summary.addWidget(self.cancel_button, 1, 5)
        progress.body.addLayout(summary)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        progress.body.addWidget(self.bar)
        progress.body.addWidget(self.current)
        self.rows_box = QVBoxLayout()
        self.rows_box.setSpacing(14)
        progress.body.addSpacing(4)
        progress.body.addLayout(self.rows_box)
        self.result = Banner()
        progress.body.addWidget(self.result)
        after = QHBoxLayout()
        after.addStretch(1)
        self.findings_button = button("View findings", "findings")
        self.findings_button.clicked.connect(lambda: controller.navigate_requested.emit("findings"))
        self.repair_button = button("Open Repair Center", "repair")
        self.repair_button.clicked.connect(lambda: controller.navigate_requested.emit("repair"))
        after.addWidget(self.findings_button)
        after.addWidget(self.repair_button)
        progress.body.addLayout(after)
        self.content.addWidget(progress)

        scope = Card("What is checked", "info")
        scope.body.addWidget(label(NOT_COVERED, "Muted", wrap=True))
        self.content.addWidget(scope)
        self.content.addStretch(1)

        self.rows: dict[Category, _CategoryRow] = {}
        self._build_rows(list(FULL_SCAN))
        self.clock = QTimer(self)
        self.clock.timeout.connect(self._tick)

        controller.scan_started.connect(self._on_started)
        controller.scan_progress.connect(self._on_progress)
        controller.scan_finished.connect(self._on_finished)
        controller.scan_failed.connect(self._on_failed)
        controller.activity_changed.connect(self._on_activity)
        controller.settings_changed.connect(lambda s: self._select_default())
        self._select_default()
        self._on_activity(controller.activity)
        self._show_buttons_after(False)

    def refresh(self) -> None:
        self.admin_note.setText("" if self.backend.is_admin else
                                "Running as a standard user: disk SMART health needs administrator "
                                "rights and will be reported as incomplete.")

    def _select_default(self) -> None:
        self._choose(self.controller.settings.default_scan)

    def _choose(self, kind: str) -> None:
        self.quick.set_selected(kind != "full")
        self.full.set_selected(kind == "full")

    def _build_rows(self, categories: list[Category]) -> None:
        clear_layout(self.rows_box)
        self.rows = {}
        for category in categories:
            row = _CategoryRow(category)
            self.rows[category] = row
            self.rows_box.addLayout(row.layout)

    def _show_buttons_after(self, visible: bool) -> None:
        self.findings_button.setVisible(visible)
        self.repair_button.setVisible(visible)

    # ---------------------------------------------------------------- actions

    def _start(self) -> None:
        categories = list(FULL_SCAN if self.full.is_selected() else QUICK_SCAN)
        self.controller.start_scan(categories)

    def _cancel(self) -> None:
        self.controller.cancel_scan()
        self.status.set_text("Cancelling", "warning")
        self.current.setText("Stopping... results that already finished are kept.")
        self.cancel_button.setEnabled(False)

    def _on_activity(self, activity: str) -> None:
        self.start_button.setEnabled(not activity)
        self.cancel_button.setVisible(activity == "scan")
        self.cancel_button.setEnabled(activity == "scan" and not self.controller.scan_cancel_requested)
        if activity == "repair":
            self.current.setText("A repair is running; scanning is available when it finishes.")

    # ---------------------------------------------------------------- progress

    def _on_started(self, categories: list[Category]) -> None:
        self._choose("full" if set(categories) == set(FULL_SCAN) else "quick")
        self._categories = list(categories)
        self._finished = set()
        self._started = time.monotonic()
        self._build_rows(self._categories)
        self.status.set_text("Running", "running")
        self.bar.setValue(0)
        self.percent.setText("0%")
        self.issues.setText("-")
        self.issues.setToolTip("Findings are counted when collection finishes.")
        self.current.setText("Starting...")
        self.result.set_message("")
        self._show_buttons_after(False)
        self.clock.start(200)

    def _tick(self) -> None:
        self.elapsed.setText(format_duration(time.monotonic() - self._started))

    def _on_progress(self, event: ProgressEvent) -> None:
        row = self.rows.get(event.category)
        name = CATEGORY_INFO[event.category][1]
        if event.stage == "started":
            if row:
                row.set_state("Running", "running")
            self.current.setText(f"Checking {name.lower()}...")
            return
        self._finished.add(event.category)
        if row:
            if event.complete:
                row.set_state("Done", "completed", event.duration_seconds)
            else:
                row.set_state("Incomplete", "incomplete", event.duration_seconds, event.reason)
        total = max(1, len(self._categories))
        pct = int(100 * len(self._finished) / total)
        self.bar.setValue(pct)
        self.percent.setText(f"{pct}%")
        running = [CATEGORY_INFO[c][1].lower() for c in self._categories if c not in self._finished]
        self.current.setText(("Still checking " + ", ".join(running) + "...") if running
                             else "Diagnosing and saving results...")

    def _on_finished(self, outcome: ScanOutcome) -> None:
        self.clock.stop()
        self._tick()
        report = outcome.report
        scan = report.scan
        for result in scan.category_results:
            row = self.rows.get(result.category)
            if row and result.category not in self._finished:   # cut off by cancelling
                row.set_state("Cancelled", "cancelled", None, result.reason)
        if scan.status.value == "completed":
            self.bar.setValue(100)
            self.percent.setText("100%")
        status_tone = {"completed": "completed", "incomplete": "incomplete", "cancelled": "cancelled"}
        self.status.set_text(scan.status.value.capitalize(), status_tone[scan.status.value])
        counts = {s: sum(1 for f in report.findings if f.severity is s) for s in Severity}
        self.issues.setText(str(len(report.findings)))
        self.issues.setToolTip(", ".join(f"{counts[s]} {s.value}" for s in Severity))
        self.current.setText("Scan finished." if scan.status.value != "cancelled" else "Scan cancelled.")
        messages, kind = [], "success"
        done = [CATEGORY_INFO[r.category][1] for r in scan.category_results if r.complete]
        not_done = [CATEGORY_INFO[r.category][1] for r in scan.category_results if not r.complete]
        if scan.status.value == "cancelled":
            messages.append("The scan was cancelled. Checked: " + (", ".join(done) or "nothing") + ".")
            kind = "warning"
        elif not_done:
            messages.append("Incomplete: " + ", ".join(not_done) + " (see the reasons above).")
            kind = "warning"
        if report.findings:
            messages.append(f"{len(report.findings)} finding(s): {counts[Severity.CRITICAL]} critical, "
                            f"{counts[Severity.WARNING]} warning, {counts[Severity.INFO]} info.")
            kind = "critical" if counts[Severity.CRITICAL] else "warning" if counts[Severity.WARNING] else \
                ("info" if kind == "success" else kind)
        else:
            messages.append("No problems were found in the categories that were checked.")
        if report.recorded:
            messages.append(f"Saved as {scan.scan_id}.")
        else:
            messages.append(f"This scan was NOT saved ({report.record_error or outcome.unrecorded_reason}), "
                            "so its findings cannot be fixed from the Repair Center.")
            kind = "warning"
        if report.diagnosis_error:
            messages.append(f"Diagnosis failed: {report.diagnosis_error}")
            kind = "critical"
        messages += [f"Rules warning: {w}" for w in outcome.rule_warnings]
        self.result.set_message(" ".join(messages), kind)
        self._show_buttons_after(report.recorded)

    def _on_failed(self, message: str) -> None:
        self.clock.stop()
        self.status.set_text("Failed", "error")
        self.current.setText("The scan could not run.")
        self.result.set_message(message, "critical")
        for row in self.rows.values():
            row.spinner.stop()
