"""Dialogs for repairs: the confirmation before any change, and the result after.

The confirmation dialog shows the invoker's own preview text (exactly what
the CLI prints: what will change, fix class and undo action, NFR-USA-003).
"Cancel" is the default button, so pressing Enter never applies a fix by
accident. High-risk fixes additionally need a tick box, and optionally the
fix ID typed in, before "Apply" becomes clickable.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QLineEdit, QPlainTextEdit, QVBoxLayout, QWidget,
)

from ....common.catalogue import FixInfo
from .widgets import Badge, Banner, button, icon_label, label


class ConfirmRepairDialog(QDialog):
    def __init__(self, *, title: str, preview: str, question: str, info: FixInfo | None,
                 target: str = "", require_typed_id: bool = False, show_preview: bool = True,
                 action_word: str = "Apply fix", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(560)
        self._info = info
        column = QVBoxLayout(self)
        column.setContentsMargins(24, 22, 24, 20)
        column.setSpacing(12)

        top = QHBoxLayout()
        top.addWidget(icon_label("shield-alert", "warning", 26))
        heading = label(title, "SectionTitle", wrap=True)
        top.addWidget(heading, 1)
        if info is not None:
            top.addWidget(Badge(f"{info.risk} risk", info.risk))
        column.addLayout(top)

        if info is not None:
            summary = (f"<b>{info.title}</b>" + (f" on <b>{target}</b>" if target else "")
                       + f"<br>Fix class: {info.fix_class.value}. Undo: {info.undo_action}."
                       + (f"<br>{info.risk_reason}" if info.risk_reason else ""))
            text = label(summary, "Muted", wrap=True)
            text.setTextFormat(Qt.TextFormat.RichText)
            column.addWidget(text)
            if info.fix_class.value == "best-effort":
                column.addWidget(Banner("This is a best-effort fix: undo cannot restore everything "
                                        "(for example, a closed program's unsaved work).", "warning"))

        self.preview = QPlainTextEdit(preview)
        self.preview.setReadOnly(True)
        self.preview.setObjectName("PreviewText")
        self.preview.setMinimumHeight(150)
        self.preview.setVisible(show_preview and bool(preview.strip()))
        column.addWidget(self.preview)

        column.addWidget(label(question, wrap=True))

        self.understand = QCheckBox("I understand what this change does and how to undo it.")
        self.typed = QLineEdit()
        high_risk = info is not None and info.risk == "High"
        self._needs_tick = high_risk
        self._needs_typed_id = high_risk and require_typed_id
        self.understand.setVisible(self._needs_tick)
        self.typed.setVisible(self._needs_typed_id)
        if info is not None:
            self.typed.setPlaceholderText(f"Type {info.fix_id} to confirm")
        column.addWidget(self.understand)
        column.addWidget(self.typed)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel_button = button("Cancel")
        self.cancel_button.setDefault(True)
        self.cancel_button.setAutoDefault(True)
        self.cancel_button.clicked.connect(self.reject)
        self.apply_button = button(action_word, "check", "Primary")
        self.apply_button.setAutoDefault(False)
        self.apply_button.clicked.connect(self.accept)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.apply_button)
        column.addLayout(buttons)

        self.understand.toggled.connect(self._update)
        self.typed.textChanged.connect(self._update)
        self._update()
        self.cancel_button.setFocus()

    def _update(self) -> None:
        ok = True
        if self._needs_tick and not self.understand.isChecked():
            ok = False
        if self._needs_typed_id and self._info is not None \
                and self.typed.text().strip().upper() != self._info.fix_id:
            ok = False
        self.apply_button.setEnabled(ok)


class ResultDialog(QDialog):
    TONES = {"applied": ("check-circle", "success"), "undone": ("check-circle", "success"),
             "dry-run": ("info", "info"), "declined": ("info", "info"),
             "refused": ("alert-circle", "warning"), "cancelled": ("alert-circle", "warning"),
             "expired": ("alert-circle", "warning")}

    def __init__(self, title: str, status: str, message: str, manual_steps: list[str] | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(480)
        column = QVBoxLayout(self)
        column.setContentsMargins(24, 22, 24, 20)
        column.setSpacing(12)
        icon_name, tone = self.TONES.get(status, ("x-circle", "critical"))
        top = QHBoxLayout()
        top.addWidget(icon_label(icon_name, tone, 26))
        top.addWidget(label(title, "SectionTitle", wrap=True), 1)
        top.addWidget(Badge(status.capitalize(), tone if tone != "info" else "info"))
        column.addLayout(top)
        column.addWidget(label(message, wrap=True, selectable=True))
        if manual_steps:
            column.addWidget(label("Please do these steps by hand:", "CardTitle"))
            for number, step in enumerate(manual_steps, start=1):
                column.addWidget(label(f"{number}. {step}", wrap=True, selectable=True))
        row = QHBoxLayout()
        row.addStretch(1)
        close = button("Close", kind="Primary")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        column.addLayout(row)
