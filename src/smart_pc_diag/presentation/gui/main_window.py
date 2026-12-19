"""The main window: sidebar, header and the seven pages in a stack."""
from __future__ import annotations

from PySide6.QtCore import QSize
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QMainWindow, QStackedWidget, QVBoxLayout, QWidget

from .controller import AppController
from .components.shell import Header, Sidebar
from .components.themed import manager
from .pages.base import Page
from .pages.dashboard import DashboardPage
from .pages.findings import FindingsPage
from .pages.history import HistoryPage
from .pages.repair import RepairPage
from .pages.reports import ReportsPage
from .pages.scan import ScanPage
from .pages.settings import SettingsPage

PAGE_CLASSES = (DashboardPage, ScanPage, FindingsPage, RepairPage, HistoryPage, ReportsPage, SettingsPage)


class MainWindow(QMainWindow):
    def __init__(self, controller: AppController) -> None:
        super().__init__()
        self.controller = controller
        controller.window = self
        self.setWindowTitle("Smart PC Diagnostic and Auto-Repair System")
        self.setMinimumSize(QSize(1100, 700))
        self.resize(1360, 860)

        root = QWidget()
        root.setObjectName("Root")
        row = QHBoxLayout(root)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.sidebar = Sidebar(controller.backend.version())
        row.addWidget(self.sidebar)
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        self.header = Header(controller.backend.windows_user, controller.backend.is_admin)
        right.addWidget(self.header)
        self.stack = QStackedWidget()
        right.addWidget(self.stack, 1)
        row.addLayout(right, 1)
        self.setCentralWidget(root)

        self.pages: dict[str, Page] = {}
        for page_class in PAGE_CLASSES:
            page = page_class(controller)
            self.pages[page.key] = page
            self.stack.addWidget(page)
            self.sidebar.add_page(page.key, page.title, page.icon_name)
        self.sidebar.finish()
        # Keyboard access (NFR-USA-004): Ctrl+1 ... Ctrl+7 open the pages in sidebar order;
        # everything else is reachable with Tab, the arrow keys, Space and Enter.
        for number, key in enumerate(self.pages, start=1):
            shortcut = QShortcut(QKeySequence(f"Ctrl+{number}"), self)
            shortcut.activated.connect(lambda key=key: self.show_page(key))
            self.sidebar.buttons[key].setToolTip(f"{self.pages[key].title} (Ctrl+{number})")

        self.sidebar.page_selected.connect(self.show_page)
        controller.navigate_requested.connect(self.show_page)
        controller.show_scan_requested.connect(self._show_scan)
        controller.activity_changed.connect(self._update_status)
        controller.notifications_changed.connect(self._update_notifications)
        self.header.notifications_opened.connect(self._notifications_opened)
        controller.settings_changed.connect(lambda s: manager().apply(s.theme))
        self._db_problem = ""
        self._update_notifications()
        self._update_status("")
        self.show_page("dashboard")

    @property
    def current_page(self) -> Page:
        return self.stack.currentWidget()

    def show_page(self, key: str) -> None:
        page = self.pages.get(key)
        if page is None:
            return
        self.stack.setCurrentWidget(page)
        self.sidebar.select(key)
        self.header.set_page(page.title, page.description)
        page.on_shown()

    def _show_scan(self, scan_id: str) -> None:
        self.show_page("findings")
        self.pages["findings"].select_scan(scan_id)

    def set_database_problem(self, text: str) -> None:
        self._db_problem = text
        self._update_status(self.controller.activity)

    def _update_status(self, activity: str) -> None:
        if activity == "scan":
            self.header.set_status("Scanning...", "accent")
        elif activity == "repair":
            self.header.set_status("Repair in progress", "warning")
        elif self._db_problem:
            self.header.set_status("Audit log unavailable", "critical")
            self.header.status.setToolTip(self._db_problem)
        else:
            self.header.set_status("Ready", "success")

    def _update_notifications(self) -> None:
        self.header.set_unread(self.controller.unread)
        self.header.set_notifications(self.controller.notifications)

    def _notifications_opened(self) -> None:
        self.controller.mark_read()

    def closeEvent(self, event) -> None:  # noqa: N802
        # Never leave a question unanswered or a thread running when the window closes.
        self.controller.wait_for_workers()
        super().closeEvent(event)
