"""Common page frame: a scrollable column with consistent margins."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QScrollArea, QVBoxLayout, QWidget

from ..controller import AppController


class Page(QWidget):
    key = ""
    title = ""
    description = ""
    icon_name = "dashboard"
    scrollable = True

    def __init__(self, controller: AppController, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self.controller = controller
        self.backend = controller.backend
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        content = QWidget()
        content.setObjectName("Page")
        self.content = QVBoxLayout(content)
        self.content.setContentsMargins(28, 20, 28, 28)
        self.content.setSpacing(16)
        if self.scrollable:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setWidget(content)
            outer.addWidget(scroll)
        else:
            outer.addWidget(content)
        self._stale = True
        controller.data_changed.connect(self._mark_stale)

    def _mark_stale(self) -> None:
        self._stale = True
        if self.isVisible():
            self.refresh()
            self._stale = False

    def on_shown(self) -> None:
        """Called each time the page is opened; reloads if data changed meanwhile."""
        if self._stale:
            self._stale = False
            self.refresh()

    def refresh(self) -> None:
        """Reload data from the backend (override)."""
