# -*- coding: utf-8 -*-
"""Schlankes, schreibgeschuetztes Qt-Modell fuer tabellarische Suchtreffer.

Die Daten bleiben Python-Dictionaries; beim Filtern werden nur die Zeilen
im Modell ersetzt. Es werden keine QTableWidgetItem-Objekte pro Zelle erzeugt.
"""
from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt


class ReadonlyRowsModel(QAbstractTableModel):
    """Tabellendaten fuer eine beliebige Menge konfigurierter Feldschluessel."""

    def __init__(self, columns, labels=None, parent=None):
        super().__init__(parent)
        self.columns = tuple(columns)
        self.labels = tuple(labels if labels is not None else columns)
        self.rows = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or role != Qt.DisplayRole:
            return None
        row, column = index.row(), index.column()
        if not (0 <= row < len(self.rows) and 0 <= column < len(self.columns)):
            return None
        value = self.rows[row].get(self.columns[column], '')
        return str(value)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role != Qt.DisplayRole or orientation != Qt.Horizontal:
            return None
        return self.labels[section] if 0 <= section < len(self.labels) else None

    def set_rows(self, rows):
        """Ersetzt die sichtbaren Treffer; keine Qt-Items pro Zelle anlegen."""
        self.beginResetModel()
        try:
            self.rows = list(rows)
        finally:
            self.endResetModel()
