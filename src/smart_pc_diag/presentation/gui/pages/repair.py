"""Repair Center: fixes for the latest scan, applied fixes to undo, and recent activity.

Nothing here changes the system by itself. "Apply" and "Undo" start the same
fix invoker the CLI uses; it shows a preview, and the change only happens
after the person confirms it in a dialog (FR-REM-001, BR-01). The invoker
then saves a snapshot, applies, verifies, and rolls back if the check fails.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ....application import overview_service as ov
from ....common.catalogue import fix_info
from ....common.models import ActionRecord, Scan
from ..components.table import Column, fit_rows, make_table, selected_record
from ..components.widgets import (
    Badge, Banner, Card, Spinner, StateView, button, clear_layout, format_local, key_value_grid, label,
)
from ..services import FindingRow
from .base import Page


def _fix_title(fix_id: str) -> str:
    info = fix_info(fix_id)
    return info.title if info else fix_id


class RepairPage(Page):
    key = "repair"
    title = "Repair Center"
    description = "Review, apply and undo fixes. Every change is previewed and needs your confirmation."
    icon_name = "repair"

    def __init__(self, controller, parent=None) -> None:
        super().__init__(controller, parent)
        self.content.addWidget(Banner(
            "How repairs work: you see exactly what will change and confirm it. The current state is "
            "saved first, the fix is checked afterwards, and it is rolled back automatically if the check "
            "fails. Applied fixes can be undone below.", "info"))
        self.admin_banner = Banner()
        self.content.addWidget(self.admin_banner)

        self.running_box = QWidget()
        running = QHBoxLayout(self.running_box)
        running.setContentsMargins(0, 0, 0, 0)
        self.spinner = Spinner(18)
        self.spinner.hide()
        running.addWidget(self.spinner)
        self.running_text = label("", "Muted", wrap=True)
        running.addWidget(self.running_text, 1)
        self.running_box.hide()
        self.content.addWidget(self.running_box)

        # -- available repairs -------------------------------------------------------
        available = Card("Available repairs", "repair")
        self.available_caption = label("", "Caption", wrap=True)
        available.body.addWidget(self.available_caption)
        columns = [
            Column("Repair", lambda r: r.fix.title, stretch=True),
            Column("For finding", lambda r: f"{r.finding.finding_id}: {r.finding.title}", width=260),
            Column("Component", lambda r: r.finding.target, width=150),
            Column("Risk", lambda r: r.fix.risk, pill=True, width=95,
                   sort_key=lambda r: {"Low": 0, "Medium": 1, "High": 2}[r.fix.risk]),
            Column("Status", lambda r: r.status, pill=True, width=110),
        ]
        self.available_table, self.available_model, _ = make_table(columns)
        self.available_table.sortByColumn(3, Qt.SortOrder.DescendingOrder)
        self.available_state = StateView()
        self.available_state.retry.connect(self.refresh)
        available.body.addWidget(self.available_state)
        available.body.addWidget(self.available_table)
        self.repair_detail = QVBoxLayout()
        self.repair_detail.setSpacing(8)
        available.body.addLayout(self.repair_detail)
        self.content.addWidget(available)

        # -- applied (undo) ---------------------------------------------------------------
        applied = Card("Applied fixes you can undo", "undo")
        applied.body.addWidget(label("Undo puts back the saved state from before the fix. Saved states are "
                                     "kept for 30 days.", "Caption", wrap=True))
        columns = [
            Column("Action", lambda a: a.action_id or "", width=90),
            Column("Repair", lambda a: _fix_title(a.fix_id), stretch=True),
            Column("Target", lambda a: a.target, width=170),
            Column("Applied", lambda a: format_local(a.updated_at), sort_key=lambda a: a.updated_at,
                   width=170),
        ]
        self.undo_table, self.undo_model, _ = make_table(columns)
        self.undo_table.sortByColumn(3, Qt.SortOrder.DescendingOrder)
        self.undo_empty = label("No applied fixes to undo.", "Muted")
        applied.body.addWidget(self.undo_empty)
        applied.body.addWidget(self.undo_table)
        row = QHBoxLayout()
        self.undo_reason = label("", "Caption", wrap=True)
        row.addWidget(self.undo_reason, 1)
        self.undo_button = button("Undo...", "undo")
        self.undo_button.clicked.connect(self._undo)
        row.addWidget(self.undo_button)
        applied.body.addLayout(row)
        self.content.addWidget(applied)

        # -- activity ----------------------------------------------------------------------
        activity = Card("Recent repair activity", "history")
        columns = [
            Column("When", lambda a: format_local(a.updated_at), sort_key=lambda a: a.updated_at, width=170),
            Column("Action", lambda a: a.action_id or "", width=90),
            Column("Repair", lambda a: _fix_title(a.fix_id), stretch=True),
            Column("Target", lambda a: a.target, width=160),
            Column("Outcome", lambda a: a.outcome.value.capitalize(), pill=True, width=150),
        ]
        self.activity_table, self.activity_model, _ = make_table(columns)
        self.activity_table.sortByColumn(0, Qt.SortOrder.DescendingOrder)
        self.activity_empty = label("No repairs have been attempted yet.", "Muted")
        activity.body.addWidget(self.activity_empty)
        activity.body.addWidget(self.activity_table)
        more = button("See full history", "history", kind="Link")
        more.clicked.connect(lambda: controller.navigate_requested.emit("history"))
        activity.body.addWidget(more, 0, Qt.AlignmentFlag.AlignRight)
        self.content.addWidget(activity)
        self.content.addStretch(1)

        self.available_table.selectionModel().selectionChanged.connect(self._show_repair)
        self.undo_table.selectionModel().selectionChanged.connect(self._update_undo)
        controller.activity_changed.connect(self._on_activity)
        controller.repair_message.connect(self._on_message)
        self._show_repair()
        self._update_undo()

    # ---------------------------------------------------------------- loading

    def refresh(self) -> None:
        admin = self.backend.is_admin
        self.admin_banner.set_message(
            "" if admin else "You are running as a standard user. Only fixes marked as not needing "
                             "administrator rights can run. To use the others, close the app and start it "
                             "with 'Run as administrator'.", "warning")
        self.available_state.show_loading("Loading repairs...")
        self.available_state.show()
        self.available_table.hide()
        self.controller.run(self.backend.finding_rows, self._show_available,
                            lambda msg: self.available_state.show_error(msg))
        self.controller.run(self.backend.undoable_actions, self._show_undoable,
                            lambda msg: self.undo_reason.setText(f"Could not load: {msg}"))
        self.controller.run(lambda: self.backend.actions()[:30], self._show_activity,
                            lambda msg: self.activity_empty.setText(f"Could not load: {msg}"))

    def _show_available(self, result: tuple[Scan | None, list[FindingRow]]) -> None:
        scan, rows = result
        fixable = [r for r in rows if r.fix is not None]
        self.available_model.set_records(fixable)
        fit_rows(self.available_table, len(fixable), minimum=1, maximum=8)
        if scan is None:
            self.available_state.show_empty("No scan yet", "Repairs are suggested by a scan. Run one from "
                                                           "the System Scan page.", "scan")
        elif not fixable:
            self.available_state.show_empty("Nothing to repair", "The latest scan found no problem that "
                                                                 "has an automatic fix.", "check-circle")
        self.available_state.setVisible(scan is None or not fixable)
        self.available_table.setVisible(bool(fixable))
        self.available_caption.setText(f"From the latest scan {scan.scan_id} "
                                       f"({format_local(scan.started_at)})."
                                       if scan else "")
        if fixable:
            self.available_table.selectRow(0)
        self._show_repair()

    def _show_undoable(self, actions: list[ActionRecord]) -> None:
        self.undo_model.set_records(actions)
        fit_rows(self.undo_table, len(actions), minimum=1, maximum=6)
        self.undo_table.setVisible(bool(actions))
        self.undo_empty.setVisible(not actions)
        self._update_undo()

    def _show_activity(self, actions: list[ActionRecord]) -> None:
        self.activity_model.set_records(actions)
        fit_rows(self.activity_table, len(actions), minimum=1, maximum=10)
        self.activity_table.setVisible(bool(actions))
        self.activity_empty.setVisible(not actions)

    # ---------------------------------------------------------------- detail & actions

    def _show_repair(self, *_args) -> None:
        clear_layout(self.repair_detail)
        row: FindingRow | None = selected_record(self.available_table)
        if row is None:
            return
        info = row.fix
        top = QHBoxLayout()
        top.addWidget(label(info.title, "CardTitle"))
        top.addWidget(Badge(f"{info.risk} risk", info.risk))
        top.addStretch(1)
        top.addWidget(label(info.fix_id, "Caption"))
        self.repair_detail.addLayout(top)
        self.repair_detail.addWidget(key_value_grid([
            ("Finding", f"{row.finding.finding_id}: {row.finding.title}"),
            ("Affected component", f"{row.finding.category.value.capitalize()}: {row.finding.target}"),
            ("Why this risk level", info.risk_reason),
            ("Fix class", info.fix_class.value + (" (undo cannot restore everything)"
                                                  if info.fix_class.value == "best-effort" else "")),
            ("How to undo", info.undo_action),
            ("Needs administrator", "Yes" if info.needs_admin else "No"),
        ]))
        reason = row.fix_blocked_reason if row.failed_before else ""
        if row.status in (ov.FIXED, ov.IN_PROGRESS):
            reason = ("Already fixed; undo it below if needed." if row.status == ov.FIXED
                      else "A fix is in progress.")
        elif self.controller.busy:
            reason = "Another scan or repair is running."
        elif info.needs_admin and not self.backend.is_admin:
            reason = "Needs administrator rights."
        actions = QHBoxLayout()
        note = label(reason, "Caption", wrap=True)
        actions.addWidget(note, 1)
        preview = button("Preview", "eye")
        preview.setEnabled(not self.controller.busy)
        preview.clicked.connect(lambda: self._preview(row))
        actions.addWidget(preview)
        if row.failed_before is not None and row.status not in (ov.FIXED, ov.IN_PROGRESS) \
                and not self.controller.busy and not (info.needs_admin and not self.backend.is_admin):
            retry = button("Try again anyway...", "repair")
            retry.clicked.connect(lambda: self.controller.apply_fix(row, force=True))
            actions.addWidget(retry)
        else:
            apply = button("Apply fix...", "repair", "Primary")
            apply.setEnabled(not reason)
            apply.clicked.connect(lambda: self.controller.apply_fix(row))
            actions.addWidget(apply)
        self.repair_detail.addLayout(actions)

    def _preview(self, row: FindingRow) -> None:
        from ..components.dialogs import ResultDialog

        def done(text: str, outcome) -> None:
            self.controller.result_handler(ResultDialog(
                f"Preview: {row.fix.title}", outcome.status,
                (text or outcome.message)
                + ("\n\nNothing was changed." if outcome.status == "dry-run" else ""),
                None, self.controller.window))
        self.controller.preview_fix(row.finding.finding_id or "", done)

    def _update_undo(self, *_args) -> None:
        action: ActionRecord | None = selected_record(self.undo_table)
        reason = ""
        if action is None:
            reason = "Select an applied fix to undo it." if self.undo_model.rowCount() else ""
        elif self.controller.busy:
            reason = "Another scan or repair is running."
        self.undo_reason.setText(reason)
        self.undo_button.setEnabled(action is not None and not self.controller.busy)

    def _undo(self) -> None:
        action: ActionRecord | None = selected_record(self.undo_table)
        if action is not None and action.action_id:
            self.controller.undo(action.action_id, action.fix_id, action.target)

    def _on_activity(self, activity: str) -> None:
        if activity == "repair":
            self.spinner.start()
            self.running_text.setText("A repair is running. Answer the confirmation dialog to continue.")
        else:
            self.spinner.stop()
            self.running_text.setText("")
        self.running_box.setVisible(activity == "repair")
        self._show_repair()
        self._update_undo()

    def _on_message(self, text: str) -> None:
        first = text.strip().splitlines()[0] if text.strip() else ""
        if first and self.controller.activity == "repair":
            self.running_text.setText(first)
