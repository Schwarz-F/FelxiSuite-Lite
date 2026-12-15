"""Ein einheitlicher und signalgeschützter Renderer für Positionslisten.

Die Reihenfolge bleibt der Positionsliste zugeordnet; Auswahl und aktuelle
Zelle werden bei Neuberechnungen erhalten. Mit 6 oder 7 Spalten nutzbar.
"""
from PySide6.QtCore import Qt, QSignalBlocker, QItemSelectionModel
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QTableWidget, QTableWidgetItem
from core.positionen_bearbeitung import ist_textposition


def fuelle_positionstabelle(table, positionen, *, mit_artikelnr=False):
    """Alle Positionszellen gebündelt ersetzen, ohne Zwischen-Events."""
    if not isinstance(table, QTableWidget):
        raise TypeError("QTableWidget erwartet")
    if table.columnCount() not in ((7, 8) if mit_artikelnr else (6, 7)):
        raise ValueError("Positionsspalten passen nicht zum Tabellenlayout")

    ausgewaehlt = {index.row() for index in table.selectionModel().selectedRows()}
    aktuelle_zeile = table.currentRow()
    aktuelle_spalte = table.currentColumn()
    scrollwert = table.verticalScrollBar().value()
    updates = table.updatesEnabled()
    # Die Positionsreihenfolge ist fachlich relevant (Rabatte, Drag/Move,
    # Löschen). Eine automatische Sortierung würde Zeilenindex und Datensatz
    # entkoppeln. Deshalb bleibt Sortieren auch nach dem Rendern deaktiviert.
    with QSignalBlocker(table):
        table.setUpdatesEnabled(False)
        try:
            table.setSortingEnabled(False)
            table.setRowCount(len(positionen))
            for zeile, position in enumerate(positionen):
                menge = position["menge"]
                preis = position["preis"]
                basis = [position.get("name", "")]
                if mit_artikelnr:
                    basis.append(position.get("artikelnr", ""))
                textzeile = ist_textposition(position)
                basis += [position.get("beschreibung", ""), "" if textzeile else f"{menge:g}"]
                if mit_artikelnr:
                    basis += ["" if textzeile else f"{preis:.2f}",
                              "" if textzeile else f"{position['mwst']:.0f}"]
                else:
                    basis += ["" if textzeile else f"{preis:.2f} EUR",
                              "" if textzeile else f"{position.get('mwst', 0):.0f}%"]
                basis.append("" if textzeile else f"{menge * preis:.2f} EUR")
                start_zahlen = 3 if mit_artikelnr else 2
                for spalte, text in enumerate(basis):
                    zelle = QTableWidgetItem(str(text))
                    if spalte >= start_zahlen:
                        zelle.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    if spalte == len(basis) - 1:
                        zelle.setFlags(zelle.flags() & ~Qt.ItemIsEditable)
                    if preis < 0:
                        zelle.setForeground(QColor("#d9a441"))
                    table.setItem(zeile, spalte, zelle)
            # Auch bei weniger Zeilen die bisherige Mehrfachauswahl erhalten.
            selection = table.selectionModel()
            selection.clearSelection()
            for zeile in sorted(ausgewaehlt):
                if zeile < len(positionen):
                    selection.select(table.model().index(zeile, 0),
                                     QItemSelectionModel.Select | QItemSelectionModel.Rows)
            if 0 <= aktuelle_zeile < len(positionen):
                table.setCurrentCell(
                    aktuelle_zeile, min(max(aktuelle_spalte, 0), table.columnCount() - 1),
                    QItemSelectionModel.NoUpdate)
            table.verticalScrollBar().setValue(scrollwert)
        finally:
            table.setUpdatesEnabled(updates)
