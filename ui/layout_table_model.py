# -*- coding: utf-8 -*-
"""Read-only, demand-formatted Qt model for large UI-layout tables.

Keeps Python record dictionaries as the single data source. Cells are
formatted only when Qt asks for them; no QTableWidgetItem objects are made.
"""
from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt

from core.tabellen_formeln import anzeige_text, normalisiere_datum


class LayoutTabellenModell(QAbstractTableModel):
    """Data model for the large-data path in :class:`TabellenSeite`."""

    CACHE_LIMIT = 8192

    def __init__(self, parent=None):
        super().__init__(parent)
        self.spalten = ()
        self.zeilen = []
        self._display_cache = {}
        self._sort_column = None
        self._sort_order = Qt.AscendingOrder

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.zeilen)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.spalten)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if (orientation == Qt.Horizontal and role == Qt.DisplayRole
                and 0 <= section < len(self.spalten)):
            return self.spalten[section][1]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row, col = index.row(), index.column()
        if not (0 <= row < len(self.zeilen) and 0 <= col < len(self.spalten)):
            return None
        key, _titel, typ, _breite = self.spalten[col]
        if role == Qt.UserRole:
            return key  # original QTableWidgetItem API contract
        if role == Qt.TextAlignmentRole and typ in ('zahl', 'waehrung'):
            return Qt.AlignRight | Qt.AlignVCenter
        if role != Qt.DisplayRole:
            return None
        cache_key = (row, col)
        text = self._display_cache.get(cache_key)
        if text is None:
            text = anzeige_text(self.zeilen[row].get(key), typ)
            if len(self._display_cache) >= self.CACHE_LIMIT:
                self._display_cache.clear()
            self._display_cache[cache_key] = text
        return text

    def set_table(self, spalten, zeilen):
        """Replace the rows atomically; retain a user-chosen sort, if any."""
        self.beginResetModel()
        try:
            self.spalten = tuple(tuple(s) for s in spalten)
            self.zeilen = list(zeilen)
            self._display_cache.clear()
            if self._sort_column is not None:
                if 0 <= self._sort_column < len(self.spalten):
                    self._sort_in_place(self._sort_column, self._sort_order)
                else:
                    self._sort_column = None
        finally:
            self.endResetModel()

    def _sort_in_place(self, column, order):
        key, _title, typ, _width = self.spalten[column]

        def sort_key(record):
            value = record.get(key)
            if typ in ('zahl', 'waehrung', 'bool'):
                if typ == 'bool':
                    truthy = value in (True, 1, '1', 'ja', 'Ja')
                    falsy = value in (False, 0, '0', 'nein', 'Nein')
                    if truthy or falsy:
                        return (0, int(truthy), '')
                elif isinstance(value, (int, float)) and not isinstance(value, bool):
                    return (0, float(value), '')
                return (1, 0, '')
            if typ == 'datum':
                iso = normalisiere_datum(anzeige_text(value, typ))
                return (0, iso, '') if iso else (1, '', '')
            return (0, str(value if value is not None else '').casefold(), '')

        self.zeilen.sort(key=sort_key, reverse=(order == Qt.DescendingOrder))

    def sort(self, column, order=Qt.AscendingOrder):
        if not 0 <= column < len(self.spalten):
            return
        self.layoutAboutToBeChanged.emit()
        try:
            self._sort_column = column
            self._sort_order = order
            self._sort_in_place(column, order)
            self._display_cache.clear()
        finally:
            self.layoutChanged.emit()
