"""Settings: appearance, scanning, notifications, repair safety, data and About.

Changes are saved as soon as they are made. Diagnostic thresholds belong to
the shared ``config.json`` (they also drive the CLI) and are shown read-only.
"""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QButtonGroup, QComboBox, QHBoxLayout, QRadioButton, QWidget

from ....application.context import FIRST_RUN_NOTICE
from ..components.toggle import ToggleSwitch
from ..components.widgets import (
    Banner, Card, button, format_bytes, icon_label, key_value_grid, label,
)
from ..services import DatabaseInfo
from ..settings_store import REFRESH_CHOICES, SEVERITY_LEVELS
from .base import Page

COMPONENTS = [
    ("PySide6 / Qt", "LGPL-3.0", "the graphical interface"),
    ("psutil", "BSD-3-Clause", "processes, CPU, memory and drives"),
    ("pywin32", "PSF-2.0", "WMI and other Windows APIs"),
    ("aiohttp, Beautiful Soup", "Apache-2.0, MIT", "optional knowledge-base update"),
]


def _row(title: str, text: str, control) -> QHBoxLayout:
    from PySide6.QtWidgets import QVBoxLayout
    row = QHBoxLayout()
    row.setSpacing(16)
    column = QVBoxLayout()
    column.setSpacing(2)
    column.addWidget(label(title))
    if text:
        column.addWidget(label(text, "Caption", wrap=True))
    row.addLayout(column, 1)
    if control is not None:
        row.addWidget(control)
    return row


class SettingsPage(Page):
    key = "settings"
    title = "Settings"
    description = "Preferences for this app. They are saved for your Windows account only."
    icon_name = "settings"

    def __init__(self, controller, parent=None) -> None:
        super().__init__(controller, parent)
        s = controller.settings
        self.problem = Banner(controller.store.load_problem, "warning")
        self.content.addWidget(self.problem)

        # -- appearance ---------------------------------------------------------------
        look = Card("Appearance", "monitor", spacing=14)
        self.theme_group = QButtonGroup(self)
        theme_row = QHBoxLayout()
        self.dark = QRadioButton("Dark")
        self.light = QRadioButton("Light")
        for b in (self.dark, self.light):
            self.theme_group.addButton(b)
            theme_row.addWidget(b)
        (self.dark if s.theme == "dark" else self.light).setChecked(True)
        theme_row.setSpacing(24)
        theme_box = QWidget()
        theme_box.setLayout(theme_row)
        look.body.addLayout(_row("Theme", "Dark follows the Windows 11 dark style.", theme_box))
        self.content.addWidget(look)

        # -- scanning -------------------------------------------------------------------
        scanning = Card("Scanning", "scan", spacing=14)
        self.default_scan = QComboBox()
        self.default_scan.addItem("Quick scan", "quick")
        self.default_scan.addItem("Full scan", "full")
        self.default_scan.setCurrentIndex(0 if s.default_scan == "quick" else 1)
        scanning.body.addLayout(_row("Default scan", "Pre-selected on the System Scan page.",
                                     self.default_scan))
        self.refresh_rate = QComboBox()
        for seconds in REFRESH_CHOICES:
            self.refresh_rate.addItem("Off" if seconds == 0 else f"Every {seconds} seconds", seconds)
        self.refresh_rate.setCurrentIndex(REFRESH_CHOICES.index(s.metrics_refresh_seconds))
        scanning.body.addLayout(_row("Live readings on the Dashboard",
                                     "How often CPU, memory and drive usage is read while the Dashboard is "
                                     "open.",
                                     self.refresh_rate))
        cfg = controller.backend.config
        scanning.body.addWidget(label("Diagnostic thresholds (from config.json, shared with the command "
                                      "line)",
                                      "Caption"))
        scanning.body.addWidget(key_value_grid([
            ("Low disk space", f"Warning below {cfg.disk.warning_free_percent:g}% free, "
                               f"Critical below {cfg.disk.critical_free_percent:g}%"),
            ("High CPU / memory", f"{cfg.processes.cpu_percent_threshold:g}% CPU or "
                                  f"{cfg.processes.memory_percent_threshold:g}% memory over "
                                  f"{cfg.processes.sampling_seconds} s"),
            ("Network", f"Gateway {cfg.network.gateway_timeout_seconds:g} s \N{MULTIPLICATION SIGN} "
                        f"{cfg.network.gateway_ping_count}, DNS {cfg.network.dns_timeout_seconds:g} s "
                        f"({cfg.network.dns_test_host})"),
            ("Config file", str(cfg.source_path)),
        ]))
        self.content.addWidget(scanning)

        # -- notifications ------------------------------------------------------------------
        notes = Card("Notifications", "bell", spacing=14)
        self.notify_scan = ToggleSwitch(s.notify_scan_finished)
        notes.body.addLayout(_row("When a scan finishes", "Adds a notification to the bell in the header.",
                                  self.notify_scan))
        self.min_severity = QComboBox()
        self.min_severity.addItems(list(SEVERITY_LEVELS))
        self.min_severity.setCurrentText(s.notify_min_severity)
        notes.body.addLayout(_row("Highlight findings from", "Lower severities are still shown on the "
                                                             "Findings page.", self.min_severity))
        self.notify_repair = ToggleSwitch(s.notify_repair_result)
        notes.body.addLayout(_row("When a repair or undo finishes", "", self.notify_repair))
        self.content.addWidget(notes)

        # -- repair safety --------------------------------------------------------------------
        safety = Card("Repair confirmation", "shield", spacing=14)
        always = ToggleSwitch(True)
        always.setEnabled(False)
        always.setToolTip("Required by the design (FR-REM-001, BR-01).")
        lock_row = _row("Always ask before a repair or undo",
                        "Required and cannot be turned off: no change is ever made without your yes.", always)
        lock_row.insertWidget(0, icon_label("lock", "faint", 16))
        safety.body.addLayout(lock_row)
        self.type_id = ToggleSwitch(s.type_fix_id_for_high_risk)
        safety.body.addLayout(_row("Type the fix ID for high-risk repairs",
                                   "For driver changes, also type the fix ID (for example FIX-DRV-02) to "
                                   "confirm.",
                                   self.type_id))
        self.show_preview = ToggleSwitch(s.show_technical_preview)
        safety.body.addLayout(_row("Show the technical preview",
                                   "The confirmation dialog lists every setting that will change.",
                                   self.show_preview))
        self.content.addWidget(safety)

        # -- data ---------------------------------------------------------------------------------
        data = Card("Database and application data", "database")
        self.db_box = data.body
        self.db_info = label("Loading...", "Muted")
        data.body.addWidget(self.db_info)
        actions = QHBoxLayout()
        self.check_button = button("Check integrity", "shield")
        self.check_button.clicked.connect(lambda: self._load_db(check=True))
        folder = button("Open data folder", "folder")
        folder.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(cfg.data_dir))))
        actions.addWidget(self.check_button)
        actions.addWidget(folder)
        actions.addStretch(1)
        data.body.addLayout(actions)
        self.content.addWidget(data)

        # -- about --------------------------------------------------------------------------------
        about = Card("About", "info")
        about.body.addWidget(label(f"Smart PC Diagnostic and Auto-Repair System "
                                   f"{controller.backend.version()}",
                                   "CardTitle"))
        about.body.addWidget(label("Scans Windows for disk, driver, process and network problems, links "
                                   "related evidence, and applies reversible fixes only after you confirm. "
                                   "Everything stays on this PC: nothing is uploaded.", "Muted", wrap=True))
        about.body.addWidget(label(FIRST_RUN_NOTICE, "Caption", wrap=True))
        about.body.addWidget(label("Built with", "Caption"))
        about.body.addWidget(key_value_grid([(name, f"{lic}: {use}") for name, lic, use in COMPONENTS]))
        about.body.addWidget(label("Settings file: " + str(controller.store.path), "Caption", wrap=True))
        self.content.addWidget(about)
        self.content.addStretch(1)

        self.save_problem = Banner()
        self.content.insertWidget(1, self.save_problem)
        for widget in (self.dark, self.light, self.notify_scan, self.notify_repair, self.type_id,
                       self.show_preview):
            widget.toggled.connect(self._save)
        for combo in (self.default_scan, self.refresh_rate, self.min_severity):
            combo.currentIndexChanged.connect(self._save)

    # ---------------------------------------------------------------- saving

    def _save(self, *_args) -> None:
        settings = replace(
            self.controller.settings,
            theme="dark" if self.dark.isChecked() else "light",
            default_scan=self.default_scan.currentData(),
            metrics_refresh_seconds=int(self.refresh_rate.currentData()),
            notify_scan_finished=self.notify_scan.isChecked(),
            notify_min_severity=self.min_severity.currentText(),
            notify_repair_result=self.notify_repair.isChecked(),
            type_fix_id_for_high_risk=self.type_id.isChecked(),
            show_technical_preview=self.show_preview.isChecked(),
        )
        error = self.controller.save_settings(settings)
        self.save_problem.set_message(error, "critical")

    # ---------------------------------------------------------------- database

    def refresh(self) -> None:
        self._load_db(check=False)

    def _load_db(self, check: bool) -> None:
        self.check_button.setEnabled(False)
        self.controller.run(lambda: self.backend.database_info(check_integrity=check), self._show_db,
                            self._db_failed)

    def _db_failed(self, message: str) -> None:
        self.check_button.setEnabled(True)
        self.db_info.setText(f"The audit log could not be opened: {message}")

    def _show_db(self, info: DatabaseInfo) -> None:
        self.check_button.setEnabled(True)
        self.db_info.hide()
        for i in reversed(range(self.db_box.count())):
            item = self.db_box.itemAt(i)
            if item.widget() is not None and item.widget().property("dbgrid"):
                item.widget().deleteLater()
        if info.integrity_ok is None:
            integrity = "Not checked"
        else:
            integrity = "OK" if info.integrity_ok else "PROBLEM FOUND"
        grid = key_value_grid([
            ("Audit log", info.path),
            ("Size", format_bytes(info.size_bytes)),
            ("Format",
             f"SQLite, schema version {info.schema_version}, journal mode {info.journal_mode.upper()}"),
            ("Writable", "Yes" if info.writable else "No: fixes are blocked until this is solved"),
            ("Integrity", integrity),
            ("Records", f"{info.scans} scan(s), {info.actions} repair action(s)"),
            ("Data folder", info.data_dir),
        ])
        grid.setProperty("dbgrid", True)
        self.db_box.insertWidget(self.db_box.count() - 1, grid)
