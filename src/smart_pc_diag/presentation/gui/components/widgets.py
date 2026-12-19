"""Small reusable building blocks: cards, badges, banners, states and charts.

Charts are drawn with QPainter instead of a charting library. The dashboard
needs only a score ring, usage meters, a sparkline and a bar list; drawing
them directly avoids shipping numpy and PyQtGraph (about 30 MB) in the .exe.
"""
from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Sequence
from datetime import datetime

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from ....common.timeutil import from_iso
from ..theme import severity_colors
from .themed import manager, role_color, set_icon, theme


# ---------------------------------------------------------------- formatting

def format_bytes(value: int | None) -> str:
    if value is None:
        return "Unknown"
    size = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit in ("B", "KB") else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def format_duration(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    if seconds < 60:
        return f"{seconds:.1f} s" if seconds < 10 else f"{seconds:.0f} s"
    minutes, rest = divmod(int(round(seconds)), 60)
    return f"{minutes} min {rest:02d} s"


def format_local(iso_text: str | None, with_seconds: bool = False) -> str:
    if not iso_text:
        return "-"
    moment = from_iso(iso_text).astimezone()
    return moment.strftime("%d %b %Y, %H:%M:%S" if with_seconds else "%d %b %Y, %H:%M")


def format_relative(iso_text: str | None, now: datetime | None = None) -> str:
    if not iso_text:
        return "never"
    moment = from_iso(iso_text)
    delta = ((now or datetime.now(moment.tzinfo)) - moment).total_seconds()
    if delta < 60:
        return "just now"
    if delta < 3600:
        return f"{int(delta // 60)} min ago"
    if delta < 86400:
        hours = int(delta // 3600)
        return f"{hours} hour{'s' if hours != 1 else ''} ago"
    days = int(delta // 86400)
    return f"{days} day{'s' if days != 1 else ''} ago"


# ---------------------------------------------------------------- labels & layout

def label(text: str = "", name: str = "", *, wrap: bool = False, selectable: bool = False) -> QLabel:
    widget = QLabel(text)
    if name:
        widget.setObjectName(name)
    widget.setWordWrap(wrap)
    if selectable:
        widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return widget


def icon_label(icon_name: str, role: str = "muted", size: int = 18) -> QLabel:
    widget = QLabel()
    widget.setFixedSize(size + 2, size + 2)
    widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
    set_icon(widget, icon_name, role, size)
    return widget


def button(text: str, icon_name: str | None = None, kind: str = "", role: str | None = None) -> QPushButton:
    widget = QPushButton(text)
    if kind:
        widget.setObjectName(kind)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    if icon_name:
        set_icon(widget, icon_name, role or ("accent_text" if kind == "Primary" else
                                             "critical" if kind == "Danger" else "text"), 16)
    return widget


def divider() -> QFrame:
    line = QFrame()
    line.setObjectName("Divider")
    return line


def clear_layout(layout) -> None:
    """Remove and delete everything in a layout (widgets disappear at once)."""
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()
        elif item.layout() is not None:
            clear_layout(item.layout())
            item.layout().deleteLater()


class Card(QFrame):
    clicked = Signal()

    def __init__(self, title: str = "", icon_name: str | None = None, *, padding: int = 18,
                 spacing: int = 10, clickable: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self.setProperty("clickable", clickable)
        if clickable:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(padding, padding, padding, padding)
        self.body.setSpacing(spacing)
        self.header: QHBoxLayout | None = None
        if title:
            self.header = QHBoxLayout()
            self.header.setSpacing(8)
            if icon_name:
                self.header.addWidget(icon_label(icon_name, "muted", 18))
            self.title_label = label(title, "CardTitle")
            self.header.addWidget(self.title_label)
            self.header.addStretch(1)
            self.body.addLayout(self.header)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        if self.property("clickable") and event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class OptionCard(QFrame):
    """A large selectable choice (title, description); behaves like a radio button."""

    selected = Signal()

    def __init__(self, title: str, text: str, icon_name: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("OptionCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(title)
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 14, 16, 14)
        row.setSpacing(12)
        self._icon = icon_label(icon_name, "accent", 22)
        row.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignTop)
        column = QVBoxLayout()
        column.setSpacing(3)
        column.addWidget(label(title, "CardTitle"))
        column.addWidget(label(text, "Caption", wrap=True))
        row.addLayout(column, 1)
        self.set_selected(False)

    def set_selected(self, on: bool) -> None:
        self.setProperty("selected", on)
        self.style().unpolish(self)
        self.style().polish(self)

    def is_selected(self) -> bool:
        return bool(self.property("selected"))

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.selected.emit()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.selected.emit()
        else:
            super().keyPressEvent(event)


class Badge(QLabel):
    """A rounded pill with a word in it (severity, status, risk)."""

    def __init__(self, text: str = "", tone: str | None = None, parent=None) -> None:
        super().__init__(parent)
        self._tone = tone
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.set_text(text, tone)
        manager().changed.connect(lambda _p: self._restyle())

    def set_text(self, text: str, tone: str | None = None) -> None:
        self.setText(text)
        self._tone = tone or text
        self._restyle()
        self.updateGeometry()

    def _restyle(self) -> None:
        fg, bg = severity_colors(theme(), self._tone or "")
        self.setStyleSheet(f"background:{bg}; color:{fg}; border-radius:10px; padding:2px 9px;"
                           "font-size:8.5pt; font-weight:600;")

    def sizeHint(self) -> QSize:  # noqa: N802
        hint = super().sizeHint()
        return QSize(hint.width(), 22)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()


class StatusDot(QWidget):
    def __init__(self, tone: str = "info", parent=None) -> None:
        super().__init__(parent)
        self.tone = tone
        self.setFixedSize(10, 10)
        manager().changed.connect(lambda _p: self.update())

    def set_tone(self, tone: str) -> None:
        self.tone = tone
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(role_color(theme(), self.tone)))
        painter.drawEllipse(QRectF(1, 1, 8, 8))


class Banner(QFrame):
    """An inline message: info, success, warning or error."""

    ICONS = {"info": "info", "success": "check-circle", "warning": "alert-circle", "critical": "x-circle"}

    def __init__(self, text: str = "", kind: str = "info", parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Banner")
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 10, 12, 10)
        row.setSpacing(10)
        self._icon = QLabel()
        self._icon.setFixedSize(18, 18)
        row.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignTop)
        self.text = label(text, wrap=True, selectable=True)
        row.addWidget(self.text, 1)
        self.action_row = QHBoxLayout()
        row.addLayout(self.action_row)
        self.kind = kind
        self.set_message(text, kind)
        manager().changed.connect(lambda _p: self._restyle())

    def set_message(self, text: str, kind: str = "info") -> None:
        self.kind = kind
        self.text.setText(text)
        self._restyle()
        self.setVisible(bool(text))

    def _restyle(self) -> None:
        p = theme()
        fg, bg = {"info": (p.info, p.info_bg), "success": (p.success, p.success_bg),
                  "warning": (p.warning, p.warning_bg), "critical": (p.critical, p.critical_bg)}[self.kind]
        self.setStyleSheet(f"QFrame#Banner {{ background:{bg}; border:1px solid {bg}; }}")
        self.text.setStyleSheet(f"color:{p.text};")
        set_icon(self._icon, self.ICONS[self.kind], self.kind, 18)


class StateView(QWidget):
    """Empty, loading or error state shown in place of content."""

    retry = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        column = QVBoxLayout(self)
        column.setContentsMargins(24, 40, 24, 40)
        column.setSpacing(10)
        column.addStretch(1)
        self._icon = QLabel()
        self._icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(self._icon)
        self.title = label("", "SectionTitle")
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(self.title)
        self.text = label("", "Muted", wrap=True)
        self.text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.text.setMaximumWidth(520)
        column.addWidget(self.text, 0, Qt.AlignmentFlag.AlignHCenter)
        self.busy = QProgressBar()
        self.busy.setRange(0, 0)
        self.busy.setFixedWidth(180)
        column.addWidget(self.busy, 0, Qt.AlignmentFlag.AlignHCenter)
        self.actions = QHBoxLayout()
        self.actions.addStretch(1)
        self.retry_button = button("Try again", "refresh")
        self.retry_button.clicked.connect(self.retry.emit)
        self.actions.addWidget(self.retry_button)
        self.extra_actions = QHBoxLayout()
        self.actions.addLayout(self.extra_actions)
        self.actions.addStretch(1)
        column.addLayout(self.actions)
        column.addStretch(2)

    def show_empty(self, title: str, text: str, icon_name: str = "info") -> None:
        self._set(icon_name, "faint", title, text, busy=False, retry=False)

    def show_loading(self, text: str = "Loading...") -> None:
        self._set(None, "faint", "", text, busy=True, retry=False)

    def show_error(self, text: str, title: str = "Something went wrong") -> None:
        self._set("alert-circle", "critical", title, text, busy=False, retry=True)

    def _set(self, icon_name, role, title, text, *, busy: bool, retry: bool) -> None:
        if icon_name:
            set_icon(self._icon, icon_name, role, 40)
        self._icon.setVisible(bool(icon_name))
        self.title.setText(title)
        self.title.setVisible(bool(title))
        self.text.setText(text)
        self.busy.setVisible(busy)
        self.retry_button.setVisible(retry)


# ---------------------------------------------------------------- charts

class ScoreRing(QWidget):
    """Health score 0-100 as a ring with the number inside."""

    def __init__(self, size: int = 132, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.score: int | None = None
        self.caption = ""
        manager().changed.connect(lambda _p: self.update())

    def set_score(self, score: int | None, caption: str = "") -> None:
        self.score, self.caption = score, caption
        self.update()

    def _tone(self) -> str:
        if self.score is None:
            return "faint"
        return "success" if self.score >= 85 else "warning" if self.score >= 60 else "critical"

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = theme()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        stroke = 10
        rect = QRectF(stroke / 2 + 1, stroke / 2 + 1, self.width() - stroke - 2, self.height() - stroke - 2)
        painter.setPen(QPen(QColor(p.raised), stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawArc(rect, 0, 360 * 16)
        if self.score is not None and self.score > 0:
            painter.setPen(QPen(QColor(role_color(p, self._tone())), stroke, Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.RoundCap))
            painter.drawArc(rect, 90 * 16, -int(360 * 16 * self.score / 100))
        painter.setPen(QColor(p.text))
        font = QFont(self.font())
        font.setPointSizeF(24)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        number_rect = QRectF(0, self.height() * 0.24, self.width(), self.height() * 0.38)
        painter.drawText(number_rect, Qt.AlignmentFlag.AlignCenter,
                         "-" if self.score is None else str(self.score))
        font.setPointSizeF(8.5)
        font.setWeight(QFont.Weight.Normal)
        painter.setFont(font)
        painter.setPen(QColor(p.text_faint))
        painter.drawText(QRectF(0, self.height() * 0.6, self.width(), 18), Qt.AlignmentFlag.AlignCenter,
                         self.caption or "of 100")


class Sparkline(QWidget):
    """Recent values (0-100) as a small line chart, newest on the right."""

    def __init__(self, capacity: int = 60, role: str = "accent", parent=None) -> None:
        super().__init__(parent)
        self.values: deque[float] = deque(maxlen=capacity)
        self.role = role
        self.setMinimumHeight(54)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        manager().changed.connect(lambda _p: self.update())

    def add(self, value: float | None) -> None:
        if value is not None:
            self.values.append(max(0.0, min(100.0, float(value))))
            self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = theme()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        painter.setPen(QPen(QColor(p.chart_grid), 1, Qt.PenStyle.DashLine))
        for frac in (0.0, 0.5, 1.0):
            y = 2 + (h - 4) * frac
            painter.drawLine(QPointF(0, y), QPointF(w, y))
        if len(self.values) < 2:
            return
        cap = self.values.maxlen or len(self.values)
        step = w / max(1, cap - 1)
        start = w - step * (len(self.values) - 1)
        points = [QPointF(start + i * step, 2 + (h - 4) * (1 - v / 100)) for i, v in enumerate(self.values)]
        color = QColor(role_color(p, self.role))
        area = QPainterPath(QPointF(points[0].x(), h))
        for point in points:
            area.lineTo(point)
        area.lineTo(QPointF(points[-1].x(), h))
        fill = QColor(color)
        fill.setAlpha(40)
        painter.fillPath(area, fill)
        line = QPainterPath(points[0])
        for point in points[1:]:
            line.lineTo(point)
        painter.setPen(QPen(color, 2))
        painter.drawPath(line)


class Meter(QWidget):
    """A label, a value and a thin bar (used for CPU, memory and each drive)."""

    def __init__(self, title: str, icon_name: str, parent=None) -> None:
        super().__init__(parent)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(icon_label(icon_name, "muted", 16))
        top.addWidget(label(title, "Muted"))
        top.addStretch(1)
        self.value = label("-", "CardTitle")
        top.addWidget(self.value)
        column.addLayout(top)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        column.addWidget(self.bar)
        self.detail = label("", "Caption")
        column.addWidget(self.detail)

    def set_value(self, percent: float | None, detail: str = "", warn_at: float = 80,
                  bad_at: float = 92) -> None:
        if percent is None:
            self.value.setText("Not available")
            self.bar.setValue(0)
        else:
            self.value.setText(f"{percent:.0f}%")
            self.bar.setValue(int(percent * 10))
        p = theme()
        if percent is None or percent < warn_at:
            color = p.accent
        else:
            color = p.warning if percent < bad_at else p.critical
        self.bar.setStyleSheet(f"QProgressBar::chunk {{ background:{color}; border-radius:3px; }}")
        self.detail.setText(detail)
        self.detail.setVisible(bool(detail))


class BarList(QWidget):
    """Horizontal bars with a label and a count each (e.g. findings by category)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.items: list[tuple[str, int, str]] = []
        self.setMinimumHeight(30)
        manager().changed.connect(lambda _p: self.update())

    def set_items(self, items: Sequence[tuple[str, int, str]]) -> None:
        self.items = list(items)
        self.setFixedHeight(max(30, 30 * len(self.items)))
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = theme()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        biggest = max([count for _, count, _ in self.items] + [1])
        label_w, count_w = 92, 34
        for row, (name, count, role) in enumerate(self.items):
            y = row * 30
            painter.setPen(QColor(p.text_muted))
            painter.drawText(QRectF(0, y, label_w, 22), Qt.AlignmentFlag.AlignVCenter, name)
            track = QRectF(label_w, y + 7, max(10, self.width() - label_w - count_w), 8)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(p.raised))
            painter.drawRoundedRect(track, 4, 4)
            if count:
                fill = QRectF(track.x(), track.y(), max(8.0, track.width() * count / biggest), track.height())
                painter.setBrush(QColor(role_color(p, role)))
                painter.drawRoundedRect(fill, 4, 4)
            painter.setPen(QColor(p.text))
            painter.drawText(QRectF(self.width() - count_w, y, count_w, 22),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, str(count))


class Spinner(QWidget):
    """A small rotating arc for "working" states."""

    def __init__(self, size: int = 18, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._step)

    def start(self) -> None:
        self._timer.start(30)
        self.show()

    def stop(self) -> None:
        self._timer.stop()
        self.hide()

    def _step(self) -> None:
        self._angle = (self._angle + 12) % 360
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(theme().accent), 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        r = QRectF(2, 2, self.width() - 4, self.height() - 4)
        painter.drawArc(r, -self._angle * 16, 270 * 16)


def key_value_grid(rows: Iterable[tuple[str, str]]) -> QWidget:
    """Two-column "label: value" block used in detail panels and settings."""
    from PySide6.QtWidgets import QGridLayout
    box = QWidget()
    grid = QGridLayout(box)
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setHorizontalSpacing(18)
    grid.setVerticalSpacing(8)
    for row, (key, value) in enumerate(rows):
        grid.addWidget(label(key, "Caption"), row, 0, Qt.AlignmentFlag.AlignTop)
        grid.addWidget(label(value, wrap=True, selectable=True), row, 1)
    grid.setColumnStretch(1, 1)
    return box
