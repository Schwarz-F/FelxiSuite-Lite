"""Ein einheitlicher und signalgeschützter Renderer für Positionslisten.

Die Reihenfolge bleibt der Positionsliste zugeordnet; Auswahl und aktuelle
Zelle werden bei Neuberechnungen erhalten. Mit 6 oder 7 Spalten nutzbar.
"""
from PySide6.QtCore import Qt, QSignalBlocker, QItemSelectionModel
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QTableWidget, QTableWidgetItem
from core.positionen_bearbeitung import ist_textposition
from core.dokument_rabatt import rabattgruppen,rabatttext,rabattfaehig
from core.berechnung import brutto_summe


def fuelle_positionstabelle(table, positionen, *, mit_artikelnr=False):
    """Alle Positionszellen gebündelt ersetzen, ohne Zwischen-Events."""
    if not isinstance(table, QTableWidget):
        raise TypeError("QTableWidget erwartet")
    base=7 if mit_artikelnr else 6
    rabattspalte=getattr(table,"_rabattspalte",False)
    if table.columnCount() not in ((base,base+1,base+2) if rabattspalte else (base,base+1)):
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
            groups=rabattgruppen(positionen) if rabattspalte else {}
            hidden={i for rows in groups.values() for i in rows}
            nr=0
            for zeile, position in enumerate(positionen):
                table.setRowHidden(zeile,zeile in hidden)
                if zeile in hidden:continue
                nr+=1
                table.setVerticalHeaderItem(zeile,QTableWidgetItem(str(nr)))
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
                basis.append("" if textzeile else f"{brutto_summe([position]+[positionen[i] for i in groups.get(zeile,[]) ]):.2f} EUR" if zeile in groups else f"{menge * preis:.2f} EUR")
                start_zahlen = 3 if mit_artikelnr else 2
                for spalte, text in enumerate(basis):
                    zelle = QTableWidgetItem(str(text))
                    if spalte >= start_zahlen:
                        zelle.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    if spalte == len(basis) - 1 or position.get("doc_rabatt_ziel") or position.get("doc_belegrabatt_id"):
                        zelle.setFlags(zelle.flags() & ~Qt.ItemIsEditable)
                    if preis < 0:
                        zelle.setForeground(QColor("#d9a441"))
                    table.setItem(zeile, spalte, zelle)
                if rabattspalte:
                    rabatt=QTableWidgetItem(rabatttext(positionen,zeile,groups))
                    rabatt.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    rabatt.setToolTip("Positionsrabatt: z. B. 10 % oder 5 EUR; 0 entfernt den Rabatt.")
                    if not rabattfaehig(position):rabatt.setFlags(rabatt.flags() & ~Qt.ItemIsEditable)
                    table.setItem(zeile,base+1,rabatt)
            # Auch bei weniger Zeilen die bisherige Mehrfachauswahl erhalten.
            selection = table.selectionModel()
            selection.clearSelection()
            for zeile in sorted(ausgewaehlt):
                if zeile < len(positionen) and zeile not in hidden:
                    selection.select(table.model().index(zeile, 0),
                                     QItemSelectionModel.Select | QItemSelectionModel.Rows)
            if 0 <= aktuelle_zeile < len(positionen) and aktuelle_zeile not in hidden:
                table.setCurrentCell(
                    aktuelle_zeile, min(max(aktuelle_spalte, 0), table.columnCount() - 1),
                    QItemSelectionModel.NoUpdate)
            table.verticalScrollBar().setValue(scrollwert)
        finally:
            table.setUpdatesEnabled(updates)


def rabattspalte_einrichten(table,base):
    table._rabattspalte=True
    table.setColumnCount(base+2)
    table.setHorizontalHeaderItem(base,QTableWidgetItem("Datum"))
    table.setColumnHidden(base,True)
    table.setHorizontalHeaderItem(base+1,QTableWidgetItem("Rabatt"))
    header=table.horizontalHeader()
    header.moveSection(header.visualIndex(base+1),header.visualIndex(base-1))
    table.setCornerButtonEnabled(False)
    # Flat corner section uses the same palette/rule as the header, not a
    # native raised push button on top of the rounded table frame.
    table.setStyleSheet(table.styleSheet()+" QTableCornerButton::section { border: 0; border-radius: 0; padding: 0; }")


def rabattzelle_aendern(items,index,text):
    from core.dokument_rabatt import anlegen,rabatt_entfernen
    value=str(text).strip()
    if not value or value in ('0','0%','0 %','0 EUR'):
        rabatt_entfernen(items,index);return
    # Display text includes amount in brackets for percentages. When the
    # unchanged value is committed, only the leading percentage is parsed.
    value=value.split('(',1)[0].strip()
    unit="%" if value.endswith('%') else "EUR"
    value=value.rstrip('%').replace('EUR','').replace('€','').strip()
    num=float(value.replace(',','.'))
    if num==0:rabatt_entfernen(items,index)
    else:anlegen(items,index,num,unit)
