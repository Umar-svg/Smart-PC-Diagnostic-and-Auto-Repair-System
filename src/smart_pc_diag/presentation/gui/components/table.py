"""A generic, sortable, filterable table for lists of records.

Pages describe their columns once (title, how to get the text, how to sort)
and hand over plain Python objects. Columns marked ``pill`` are painted as
coloured badges, with the word always written inside (not colour alone).
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import (
    QAbstractTableModel, QModelIndex, QPersistentModelIndex, QRectF, QSortFilterProxyModel, Qt,
)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QStyle, QStyledItemDelegate, QTableView

from ..theme import severity_colors
from .themed import theme

SORT_ROLE = Qt.ItemDataRole.UserRole + 1
RECORD_ROLE = Qt.ItemDataRole.UserRole + 2


@dataclass(frozen=True)
class Column:
    title: str
    text: Callable[[Any], str]
    sort_key: Callable[[Any], Any] | None = None
    pill: bool = False
    width: int | None = None           # fixed width; None = stretch/auto
    stretch: bool = False
    align_right: bool = False


class RecordTableModel(QAbstractTableModel):
    def __init__(self, columns: Sequence[Column], parent=None) -> None:
        super().__init__(parent)
        self.columns = list(columns)
        self.records: list[Any] = []

    def set_records(self, records: Sequence[Any]) -> None:
        self.beginResetModel()
        self.records = list(records)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.records)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.columns[section].title
        return None

    def data(self, index: QModelIndex | QPersistentModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        record = self.records[index.row()]
        column = self.columns[index.column()]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return column.text(record)
        if role == SORT_ROLE:
            key = column.sort_key(record) if column.sort_key else column.text(record)
            return key if isinstance(key, (int, float)) else str(key).lower()
        if role == RECORD_ROLE:
            return record
        if role == Qt.ItemDataRole.TextAlignmentRole:
            horizontal = Qt.AlignmentFlag.AlignRight if column.align_right else Qt.AlignmentFlag.AlignLeft
            return int(horizontal | Qt.AlignmentFlag.AlignVCenter)
        return None


class RecordFilterProxy(QSortFilterProxyModel):
    """Filters on free text plus any number of (column, allowed values) rules."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setSortRole(SORT_ROLE)
        self._text = ""
        self._rules: dict[int, set[str]] = {}

    def _refilter(self, change) -> None:
        # Qt 6.9+ replaced invalidateFilter() with begin/endFilterChange(); support both.
        if hasattr(self, "beginFilterChange"):
            self.beginFilterChange()
            change()
            self.endFilterChange()
        else:
            change()
            self.invalidateFilter()

    def set_text(self, text: str) -> None:
        def change() -> None:
            self._text = text.strip().lower()
        self._refilter(change)

    def set_rule(self, column: int, allowed: set[str] | None) -> None:
        def change() -> None:
            if allowed is None:
                self._rules.pop(column, None)
            else:
                self._rules[column] = {a.lower() for a in allowed}
        self._refilter(change)

    def filterAcceptsRow(self, row: int, parent) -> bool:  # noqa: N802
        model = self.sourceModel()
        for column, allowed in self._rules.items():
            value = str(model.data(model.index(row, column, parent))).lower()
            if value not in allowed:
                return False
        if not self._text:
            return True
        return any(self._text in str(model.data(model.index(row, c, parent))).lower()
                   for c in range(model.columnCount()))

    def lessThan(self, left, right) -> bool:  # noqa: N802
        a, b = left.data(SORT_ROLE), right.data(SORT_ROLE)
        try:
            return a < b
        except TypeError:
            return str(a) < str(b)


class PillDelegate(QStyledItemDelegate):
    def paint(self, painter: QPainter, option, index) -> None:
        text = str(index.data() or "")
        p = theme()
        painter.save()
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(option.rect, QColor(p.raised))
        painter.setPen(QColor(p.border))       # same row divider as the other cells
        painter.drawLine(option.rect.bottomLeft(), option.rect.bottomRight())
        if text:
            fg, bg = severity_colors(p, text)
            font = QFont(option.font)
            font.setPointSizeF(8.5)
            font.setWeight(QFont.Weight.DemiBold)
            metrics = QFontMetrics(font)
            width = metrics.horizontalAdvance(text) + 18
            rect = QRectF(option.rect.x() + 8, option.rect.center().y() - 10, width, 20)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(bg))
            painter.drawRoundedRect(rect, 10, 10)
            painter.setPen(QColor(fg))
            painter.setFont(font)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()


def make_table(columns: Sequence[Column]) -> tuple[QTableView, RecordTableModel, RecordFilterProxy]:
    model = RecordTableModel(columns)
    proxy = RecordFilterProxy()
    proxy.setSourceModel(model)
    view = QTableView()
    view.setModel(proxy)
    view.setSortingEnabled(True)
    view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    view.setShowGrid(False)
    view.setWordWrap(False)
    view.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    view.verticalHeader().setVisible(False)
    view.verticalHeader().setDefaultSectionSize(40)
    header = view.horizontalHeader()
    header.setHighlightSections(False)
    header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    pill = PillDelegate(view)
    for i, column in enumerate(columns):
        if column.pill:
            view.setItemDelegateForColumn(i, pill)
        if column.stretch:
            header.setSectionResizeMode(i, QHeaderView.ResizeMode.Stretch)
        elif column.width:
            header.setSectionResizeMode(i, QHeaderView.ResizeMode.Interactive)
            view.setColumnWidth(i, column.width)
    view.sortByColumn(0, Qt.SortOrder.AscendingOrder)   # Qt's default indicator is descending
    return view, model, proxy


def fit_rows(view: QTableView, rows: int, minimum: int = 3, maximum: int = 10) -> None:
    """Size a table to show its rows without an inner scroll bar (up to ``maximum`` rows)."""
    shown = max(minimum, min(rows, maximum))
    row_height = view.verticalHeader().defaultSectionSize()
    height = view.horizontalHeader().sizeHint().height() + shown * row_height + 4
    view.setFixedHeight(height)


def selected_record(view: QTableView) -> Any | None:
    rows = view.selectionModel().selectedRows() if view.selectionModel() else []
    return rows[0].data(RECORD_ROLE) if rows else None
