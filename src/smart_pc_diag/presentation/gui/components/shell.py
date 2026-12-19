"""The window frame: sidebar navigation and the header bar."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QHBoxLayout, QLabel, QMenu, QPushButton, QToolButton, QVBoxLayout, QWidget, QWidgetAction,
)

from .themed import set_icon
from .widgets import StatusDot, divider, icon_label, label


class Sidebar(QWidget):
    page_selected = Signal(str)

    def __init__(self, version: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedWidth(250)
        column = QVBoxLayout(self)
        column.setContentsMargins(12, 18, 12, 14)
        column.setSpacing(4)
        brand = QHBoxLayout()
        brand.setContentsMargins(8, 0, 0, 14)
        brand.setSpacing(10)
        brand.addWidget(icon_label("shield", "accent", 26))
        names = QVBoxLayout()
        names.setSpacing(0)
        names.addWidget(label("Smart PC Diagnostic", "AppName"))
        names.addWidget(label("Auto-Repair System", "AppTagline"))
        brand.addLayout(names, 1)
        column.addLayout(brand)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons: dict[str, QPushButton] = {}
        self._column = column
        self._version = version

    def add_page(self, key: str, title: str, icon_name: str) -> None:
        nav = QPushButton("  " + title)
        nav.setObjectName("NavButton")
        nav.setCheckable(True)
        nav.setCursor(Qt.CursorShape.PointingHandCursor)
        nav.setAccessibleName(title)
        set_icon(nav, icon_name, "muted", 18)
        nav.clicked.connect(lambda: self.page_selected.emit(key))
        self.group.addButton(nav)
        self.buttons[key] = nav
        if key == "settings":
            self._column.addStretch(1)
            self._column.addWidget(divider())
            self._column.addSpacing(4)
        self._column.addWidget(nav)

    def finish(self) -> None:
        foot = label(f"Version {self._version} \N{MIDDLE DOT} works offline", "SidebarFoot")
        foot.setContentsMargins(10, 8, 0, 0)
        self._column.addWidget(foot)

    def select(self, key: str) -> None:
        if key in self.buttons:
            self.buttons[key].setChecked(True)


class Header(QWidget):
    notifications_opened = Signal()

    def __init__(self, user: str, is_admin: bool, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Header")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        row = QHBoxLayout(self)
        row.setContentsMargins(28, 16, 20, 14)
        row.setSpacing(14)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.title = label("", "PageTitle")
        self.description = label("", "PageDescription")
        titles.addWidget(self.title)
        titles.addWidget(self.description)
        row.addLayout(titles, 1)

        status = QHBoxLayout()
        status.setSpacing(7)
        self.dot = StatusDot("success")
        self.status = label("Ready", "StatusText")
        status.addWidget(self.dot)
        status.addWidget(self.status)
        row.addLayout(status)

        self.bell = QToolButton()
        self.bell.setObjectName("HeaderButton")
        self.bell.setToolTip("Notifications")
        self.bell.setAccessibleName("Notifications")
        self.bell.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.bell.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        set_icon(self.bell, "bell", "muted", 20)
        self.menu = QMenu(self.bell)
        self.bell.setMenu(self.menu)
        self.menu.aboutToShow.connect(self.notifications_opened.emit)
        bell_box = QWidget()
        bell_layout = QHBoxLayout(bell_box)
        bell_layout.setContentsMargins(0, 0, 0, 0)
        bell_layout.setSpacing(0)
        bell_layout.addWidget(self.bell)
        self.count = QLabel("", bell_box)
        self.count.setObjectName("CountBubble")
        self.count.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.count.setFixedHeight(16)
        self.count.move(20, 0)
        self.count.hide()
        row.addWidget(bell_box)

        profile = QHBoxLayout()
        profile.setSpacing(9)
        initials = "".join(part[0] for part in user.replace(".", " ").split()[:2]).upper() or "?"
        self.avatar = label(initials, "Avatar")
        self.avatar.setFixedSize(30, 30)
        self.avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        profile.addWidget(self.avatar)
        names = QVBoxLayout()
        names.setSpacing(0)
        names.addWidget(label(user, "ProfileName"))
        role = label("Administrator" if is_admin else "Standard user", "ProfileRole")
        role.setToolTip("Most fixes need administrator rights." if not is_admin else
                        "Running with administrator rights.")
        names.addWidget(role)
        profile.addLayout(names)
        row.addLayout(profile)

    def set_page(self, title: str, description: str) -> None:
        self.title.setText(title)
        self.description.setText(description)

    def set_status(self, text: str, tone: str) -> None:
        self.status.setText(text)
        self.dot.set_tone(tone)

    def set_unread(self, count: int) -> None:
        self.count.setText(str(count) if count < 100 else "99+")
        self.count.adjustSize()
        self.count.setMinimumWidth(16)
        self.count.setVisible(count > 0)
        self.count.raise_()

    def set_notifications(self, items, empty_text: str = "No notifications yet.") -> None:
        self.menu.clear()
        head = QWidgetAction(self.menu)
        title = label("Notifications", "CardTitle")
        title.setContentsMargins(10, 6, 10, 6)
        head.setDefaultWidget(title)
        self.menu.addAction(head)
        if not items:
            action = self.menu.addAction(empty_text)
            action.setEnabled(False)
            return
        for note in items[:12]:
            entry = QWidgetAction(self.menu)
            box = QWidget()
            box.setMaximumWidth(380)
            line = QHBoxLayout(box)
            line.setContentsMargins(10, 6, 10, 6)
            line.setSpacing(10)
            icon_name = {"success": "check-circle", "warning": "alert-circle", "critical": "x-circle"}.get(
                note.kind, "info")
            line.addWidget(icon_label(icon_name, note.kind if note.kind != "info" else "info", 16), 0,
                           Qt.AlignmentFlag.AlignTop)
            text = QVBoxLayout()
            text.setSpacing(1)
            text.addWidget(label(note.title, "CardTitle", wrap=True))
            text.addWidget(label(note.text, "Muted", wrap=True))
            text.addWidget(label(note.when.strftime("%H:%M:%S"), "Caption"))
            line.addLayout(text, 1)
            entry.setDefaultWidget(box)
            self.menu.addAction(entry)
