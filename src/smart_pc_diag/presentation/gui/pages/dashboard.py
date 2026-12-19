"""Dashboard: the latest scan at a glance, live usage and quick actions.

Two kinds of data, never mixed up:
* scan results (health score, issues, pending repairs) come from the audit log;
* live usage (CPU, memory, drives, temperature) is read from the machine every
  few seconds while this page is open, and is not stored.
"""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QVBoxLayout

from ....application.overview_service import FULL_SCAN, QUICK_SCAN, Overview, is_open
from ....common.models import Category, Severity
from ....windows.live_metrics import HardwareSummary, LiveMetrics
from ..components.widgets import (
    Badge, BarList, Card, Meter, ScoreRing, Sparkline, StateView, StatusDot, button, clear_layout,
    divider, format_bytes, format_local, format_relative, icon_label, key_value_grid, label,
)
from .base import Page

CATEGORY_NAMES = {Category.DISK: "Disk", Category.DRIVERS: "Drivers", Category.PROCESSES: "Processes",
                  Category.NETWORK: "Network"}
SEVERITY_ROLE = {Severity.CRITICAL: "critical", Severity.WARNING: "warning", Severity.INFO: "info"}


def greeting(now: datetime | None = None) -> str:
    hour = (now or datetime.now()).hour
    return "Good morning" if hour < 12 else "Good afternoon" if hour < 18 else "Good evening"


class DashboardPage(Page):
    key = "dashboard"
    title = "Dashboard"
    description = "Your PC's health from the latest scan, and live usage right now."
    icon_name = "dashboard"

    def __init__(self, controller, parent=None) -> None:
        super().__init__(controller, parent)
        self._metrics_busy = False
        self._hardware_loaded = False
        self.overview: Overview | None = None

        # -- welcome -------------------------------------------------------
        welcome = Card(padding=22)
        row = QHBoxLayout()
        text = QVBoxLayout()
        text.setSpacing(4)
        self.hello = label("", "SectionTitle")
        self.last_scan = label("", "Muted", wrap=True)
        text.addWidget(self.hello)
        text.addWidget(self.last_scan)
        row.addLayout(text, 1)
        self.quick_button = button("Quick scan", "zap", "Primary")
        self.quick_button.setToolTip("Disk, drivers and network (about 3-5 seconds). Read-only.")
        self.full_button = button("Full scan", "scan")
        self.full_button.setToolTip("All four categories, including a 10-second CPU sample. Read-only.")
        self.quick_button.clicked.connect(lambda: self._scan(QUICK_SCAN))
        self.full_button.clicked.connect(lambda: self._scan(FULL_SCAN))
        row.addWidget(self.full_button, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.quick_button, 0, Qt.AlignmentFlag.AlignVCenter)
        welcome.body.addLayout(row)
        self.content.addWidget(welcome)

        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(16)

        # -- health ----------------------------------------------------------
        health = Card("Health score", "shield")
        inner = QHBoxLayout()
        inner.setSpacing(18)
        self.ring = ScoreRing(120)
        inner.addWidget(self.ring)
        right = QVBoxLayout()
        right.setSpacing(6)
        self.health_label = Badge("No data", "neutral")
        right.addWidget(self.health_label, 0, Qt.AlignmentFlag.AlignLeft)
        self.severity_counts = label("", "Muted", wrap=True)
        right.addWidget(self.severity_counts)
        self.formula = label("", "Caption", wrap=True)
        right.addWidget(self.formula)
        right.addStretch(1)
        inner.addLayout(right, 1)
        health.body.addLayout(inner)
        grid.addWidget(health, 0, 0)

        # -- system status ----------------------------------------------------
        status = Card("System status", "monitor")
        top = QHBoxLayout()
        self.status_dot = StatusDot("faint")
        top.addWidget(self.status_dot)
        self.status_text = label("", "CardTitle")
        top.addWidget(self.status_text, 1)
        status.body.addLayout(top)
        self.status_rows = QVBoxLayout()
        self.status_rows.setSpacing(6)
        status.body.addLayout(self.status_rows)
        status.body.addStretch(1)
        self.repairs_button = button("Open Repair Center", "repair")
        self.repairs_button.clicked.connect(lambda: controller.navigate_requested.emit("repair"))
        status.body.addWidget(self.repairs_button, 0, Qt.AlignmentFlag.AlignLeft)
        grid.addWidget(status, 0, 1)

        # -- issues -------------------------------------------------------------
        issues = Card("Issues by category", "findings", clickable=True)
        issues.setToolTip("Open Diagnostic Findings")
        issues.clicked.connect(lambda: controller.navigate_requested.emit("findings"))
        self.issue_bars = BarList()
        issues.body.addWidget(self.issue_bars)
        self.issue_note = label("", "Caption", wrap=True)
        issues.body.addWidget(self.issue_note)
        issues.body.addStretch(1)
        grid.addWidget(issues, 0, 2)

        # -- live usage -----------------------------------------------------------
        cpu = Card("Processor", "cpu")
        self.cpu_meter = Meter("Usage now", "processes")
        self.cpu_chart = Sparkline()
        cpu.body.addWidget(self.cpu_meter)
        cpu.body.addWidget(self.cpu_chart)
        cpu.body.addStretch(1)
        grid.addWidget(cpu, 1, 0)

        memory = Card("Memory", "memory")
        self.mem_meter = Meter("In use", "memory")
        self.mem_chart = Sparkline(role="info")
        memory.body.addWidget(self.mem_meter)
        memory.body.addWidget(self.mem_chart)
        memory.body.addStretch(1)
        grid.addWidget(memory, 1, 1)

        temperature = Card("Temperature", "thermometer")
        self.temp_value = label("-", "BigNumber")
        self.temp_note = label("", "Caption", wrap=True)
        temperature.body.addWidget(self.temp_value)
        temperature.body.addWidget(self.temp_note)
        temperature.body.addStretch(1)
        self.live_note = label("", "Caption", wrap=True)
        temperature.body.addWidget(self.live_note)
        grid.addWidget(temperature, 1, 2)

        drives = Card("Drives", "disk")
        self.drive_box = QVBoxLayout()
        self.drive_box.setSpacing(12)
        drives.body.addLayout(self.drive_box)
        drives.body.addStretch(1)
        grid.addWidget(drives, 2, 0)

        hardware = Card("This computer", "monitor")
        self.hardware_box = QVBoxLayout()
        hardware.body.addLayout(self.hardware_box)
        hardware.body.addStretch(1)
        grid.addWidget(hardware, 2, 1)

        recent = Card("Needs attention", "alert-circle", clickable=True)
        recent.clicked.connect(lambda: controller.navigate_requested.emit("findings"))
        self.recent_box = QVBoxLayout()
        self.recent_box.setSpacing(8)
        recent.body.addLayout(self.recent_box)
        recent.body.addStretch(1)
        grid.addWidget(recent, 2, 2)

        for c in range(3):
            grid.setColumnStretch(c, 1)
        self.content.addLayout(grid)
        self.error = StateView()
        self.error.retry.connect(self.refresh)
        self.error.hide()
        self.content.addWidget(self.error)
        self.content.addStretch(1)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._read_metrics)
        controller.activity_changed.connect(self._update_buttons)
        controller.settings_changed.connect(lambda _s: self._restart_timer())
        self._update_buttons(controller.activity)

    # ---------------------------------------------------------------- lifecycle

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._restart_timer()
        self._read_metrics()
        if not self._hardware_loaded:
            self.controller.run(self.backend.hardware, self._show_hardware,
                                lambda msg: self._show_hardware(None, msg))

    def hideEvent(self, event) -> None:  # noqa: N802
        self.timer.stop()
        super().hideEvent(event)

    def _restart_timer(self) -> None:
        seconds = self.controller.settings.metrics_refresh_seconds
        self.timer.stop()
        if seconds and self.isVisible():
            self.timer.start(seconds * 1000)
        self.live_note.setText("Live readings are off (Settings)." if not seconds
                               else f"Live readings refresh every {seconds} s while this page is open.")

    def refresh(self) -> None:
        self.hello.setText(f"{greeting()}, {self.backend.windows_user}")
        self.controller.run(self.backend.overview, self._show_overview, self._show_error)

    def _scan(self, categories) -> None:
        if self.controller.start_scan(list(categories)):
            self.controller.navigate_requested.emit("scan")

    def _update_buttons(self, activity: str) -> None:
        self.quick_button.setEnabled(not activity)
        self.full_button.setEnabled(not activity)
        tip = "A scan is running." if activity == "scan" else "A repair is running." if activity else ""
        for b in (self.quick_button, self.full_button):
            b.setStatusTip(tip)

    # ---------------------------------------------------------------- scan data

    def _show_error(self, message: str) -> None:
        self.error.show_error(message, "The audit log could not be read")
        self.error.show()

    def _show_overview(self, overview: Overview) -> None:
        self.error.hide()
        self.overview = overview
        scan = overview.latest_scan
        if scan is None:
            self.last_scan.setText("No scan has been run yet. Start with a quick scan: it only reads "
                                   "information and changes nothing.")
            self.ring.set_score(None, "no scan yet")
            self.health_label.set_text("No data", "neutral")
            self.severity_counts.setText("Run a scan to calculate the score.")
            self.formula.setText("")
            self.issue_bars.set_items([(CATEGORY_NAMES[c], 0, "faint") for c in Category])
            self.issue_note.setText("")
            self._set_status(overview)
            self._set_recent(overview)
            return
        kind = "Full" if set(scan.categories) == set(FULL_SCAN) else \
            "Quick" if set(scan.categories) == set(QUICK_SCAN) else "Custom"
        status_word = "" if scan.status.value == "completed" else f" ({scan.status.value})"
        self.last_scan.setText(f"Last scan {format_relative(scan.finished_at or scan.started_at)}: "
                               f"{kind.lower()} scan {scan.scan_id} on {format_local(scan.started_at)}"
                               f"{status_word}.")
        health = overview.health
        self.ring.set_score(health.score, "of 100")
        self.health_label.set_text(health.label, {"Good": "good", "Fair": "warning"}.get(health.label,
                                                                                         "critical"))
        c = health.open_counts
        self.severity_counts.setText(f"Open findings: {c['Critical']} critical, {c['Warning']} warning, "
                                     f"{c['Info']} info.")
        self.formula.setText(f"Score = {health.formula}.")
        open_by_cat = {cat: 0 for cat in Category}
        for finding, status in overview.findings:
            if is_open(status):
                open_by_cat[finding.category] += 1
        items = []
        for cat in Category:
            scanned = cat in scan.categories
            items.append((CATEGORY_NAMES[cat] + ("" if scanned else "*"), open_by_cat[cat],
                          "warning" if open_by_cat[cat] else "success"))
        self.issue_bars.set_items(items)
        skipped = [CATEGORY_NAMES[c] for c in Category if c not in scan.categories]
        incomplete = [CATEGORY_NAMES[r.category] for r in scan.category_results if not r.complete]
        notes = []
        if skipped:
            notes.append("* not part of the last scan: " + ", ".join(skipped))
        if incomplete:
            notes.append("Incomplete: " + ", ".join(incomplete) + " (see Scan History).")
        self.issue_note.setText("  ".join(notes))
        self._set_status(overview)
        self._set_recent(overview)

    def _set_status(self, overview: Overview) -> None:
        clear_layout(self.status_rows)
        health = overview.health
        if health is None:
            self.status_dot.set_tone("faint")
            self.status_text.setText("Not scanned yet")
        elif health.open_counts["Critical"]:
            self.status_dot.set_tone("critical")
            self.status_text.setText("Critical issues found")
        elif health.open_counts["Warning"]:
            self.status_dot.set_tone("warning")
            self.status_text.setText("Needs attention")
        else:
            self.status_dot.set_tone("success")
            self.status_text.setText("No problems found")
        admin = self.backend.is_admin
        rows = [
            ("Pending repairs", str(overview.pending_repairs)),
            ("Fixes that can be undone", str(overview.applied_repairs)),
            ("Scans recorded", str(overview.scan_count)),
            ("Running as", "Administrator" if admin else "Standard user"),
        ]
        self.status_rows.addWidget(key_value_grid(rows))
        if not admin:
            self.status_rows.addWidget(label("Some scans (SMART) and most fixes need administrator rights.",
                                             "Caption", wrap=True))
        self.repairs_button.setEnabled(overview.pending_repairs > 0 or overview.applied_repairs > 0)

    def _set_recent(self, overview: Overview) -> None:
        clear_layout(self.recent_box)
        open_items = [(f, s) for f, s in overview.findings if is_open(s)][:5]
        if overview.latest_scan is None:
            self.recent_box.addWidget(label("Nothing yet. Findings appear here after a scan.", "Muted",
                                            wrap=True))
            return
        if not open_items:
            row = QHBoxLayout()
            row.addWidget(icon_label("check-circle", "success", 18))
            row.addWidget(label("No open findings in the last scan.", "Muted", wrap=True), 1)
            self.recent_box.addLayout(row)
            return
        for finding, _status in open_items:
            row = QHBoxLayout()
            row.setSpacing(8)
            badge = Badge(finding.severity.value, finding.severity.value)
            badge.setFixedWidth(74)
            row.addWidget(badge)
            title = label(finding.title, wrap=False)
            title.setToolTip(finding.explanation)
            title.setMinimumWidth(10)
            row.addWidget(title, 1)
            self.recent_box.addLayout(row)
        remaining = sum(1 for _f, s in overview.findings if is_open(s)) - len(open_items)
        if remaining > 0:
            self.recent_box.addWidget(label(f"and {remaining} more...", "Caption"))

    # ---------------------------------------------------------------- live data

    def _read_metrics(self) -> None:
        if self._metrics_busy:
            return
        self._metrics_busy = True
        self.controller.run(self.backend.metrics, self._show_metrics, self._metrics_failed)

    def _metrics_failed(self, message: str) -> None:
        self._metrics_busy = False
        self.cpu_meter.set_value(None, f"Could not read: {message}")

    def _show_metrics(self, m: LiveMetrics) -> None:
        self._metrics_busy = False
        self.cpu_meter.set_value(m.cpu_percent, "", warn_at=80, bad_at=95)
        self.cpu_chart.add(m.cpu_percent)
        detail = ""
        if m.memory_used_bytes is not None and m.memory_total_bytes:
            detail = f"{format_bytes(m.memory_used_bytes)} of {format_bytes(m.memory_total_bytes)}"
        self.mem_meter.set_value(m.memory_percent, detail, warn_at=80, bad_at=92)
        self.mem_chart.add(m.memory_percent)
        if m.temperature_celsius is None:
            self.temp_value.setText("Not available")
            self.temp_value.setObjectName("CardTitle")
        else:
            self.temp_value.setText(f"{m.temperature_celsius:.0f} \N{DEGREE SIGN}C")
            self.temp_value.setObjectName("BigNumber")
        self.temp_value.style().unpolish(self.temp_value)
        self.temp_value.style().polish(self.temp_value)
        self.temp_note.setText(m.temperature_note)
        clear_layout(self.drive_box)
        if not m.disks:
            self.drive_box.addWidget(label("No drives could be read.", "Muted"))
        for disk in m.disks[:3]:
            meter = Meter(disk.mountpoint, "disk")
            free_pct = 100 - disk.used_percent
            meter.set_value(disk.used_percent, f"{format_bytes(disk.free_bytes)} free of "
                                               f"{format_bytes(disk.total_bytes)} ({free_pct:.0f}% free)",
                            warn_at=85, bad_at=95)
            self.drive_box.addWidget(meter)

    def _show_hardware(self, hw: HardwareSummary | None, error: str = "") -> None:
        clear_layout(self.hardware_box)
        if hw is None:
            self.hardware_box.addWidget(label(f"Hardware details could not be read: {error}", "Muted",
                                              wrap=True))
            return
        self._hardware_loaded = True
        cores = "-" if hw.logical_cpus is None else (
            f"{hw.physical_cpus} cores, {hw.logical_cpus} threads" if hw.physical_cpus
            else f"{hw.logical_cpus} threads")
        self.hardware_box.addWidget(key_value_grid([
            ("Name", hw.computer_name or "-"),
            ("System", hw.windows_version),
            ("Processor", hw.processor),
            ("Cores", cores),
            ("Memory", format_bytes(hw.memory_total_bytes)),
        ]))
        self.hardware_box.addWidget(divider())
        self.hardware_box.addWidget(label("Read live from this PC; shown for reference only.", "Caption",
                                          wrap=True))
