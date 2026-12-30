"""Maximierter Positions-Editor (öffnet aus dem DokumentEditor).

Features:
- Große editierbare Tabelle (Name, Artikelnr, Bemerkung/Beschreibung,
  Menge, Preis, MwSt, Summe)
- Artikelsuche mit Auto-Vervollständigung (Name ODER Artikelnr),
  Preis/MwSt/Beschreibung werden übernommen
- Zeilen duplizieren, hoch/runter schieben, entfernen
- Rabatt-Position (%- oder EUR) hinzufügen
- Excel-/CSV-Import und -Export der Positionsliste
- Live-Summenleiste (Netto / MwSt / Brutto)

Wiederverwendbar: `PositionenWidget` ist das eigentliche Editor-Widget
(auch inline einbettbar, z. B. im Bondruck-Modus 'Kassenbon');
`PositionenEditor` ist der klassische Modal-Dialog darum herum.
"""
import csv

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QComboBox,
                               QCompleter, QTableWidget,
                               QHeaderView, QAbstractItemView, QMessageBox,
                               QFileDialog, QInputDialog, QWidget)

from core.optional_dependencies import excel_bibliothek as _excel_bibliothek

from core.storage import load_artikelstamm
from core.berechnung import compute_tax_breakdown,brutto_summe,nachlass_betrag,nachlass_positionen
from core.dokument_rabatt import anlegen,rabattfaehig,positionsbetrag,synchronisieren,verschieben,auswahl_entfernen,belegrabatt_anlegen,belegrabatte_sync
from copy import deepcopy
from core.positionen_bearbeitung import position_aendern
from ui.positionen_tabellen import fuelle_positionstabelle,rabattspalte_einrichten,rabattzelle_aendern
from ui.sizing import fit_to_screen

COL_NAME, COL_NR, COL_BEM, COL_MENGE, COL_PREIS, COL_MWST, COL_SUMME = \
    range(7)


class PositionenWidget(QWidget):
    """Vollwertiger Positions-Editor als Widget (inline einbettbar).

    Arbeitet auf einer eigenen Positionsliste `self.items`; Änderungen
    werden live in die Tabelle gerendert und die Summen aktualisiert.
    """

    def __init__(self, items=None, parent=None, *, anzahlungen=None, anzahlungen_darf=None, datumsspalte=False):
        super().__init__(parent)
        self._positions_date_mode = "always" if datumsspalte else "auto"
        self.items = deepcopy(items or [])
        self._deposit_controller = None
        if anzahlungen is not None:
            from ui.anzahlungen import AnzahlungenListe
            self._deposit_controller = AnzahlungenListe(self, lambda: brutto_summe(self.items), anzahlungen_darf or (lambda: False))
            self._deposit_controller.hide()
            self._deposit_controller.set_rows(anzahlungen)
            self._deposit_controller.changed.connect(lambda *_: self._render())
        self._updating = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)

        # ---------------- Artikelsuche + Schnellerfassung ----------------
        srow = QHBoxLayout()
        
        self.such_combo = QComboBox()
        self.such_combo.setEditable(True)
        self.such_combo.setInsertPolicy(QComboBox.NoInsert)
        self.such_combo.setMinimumWidth(180)
        self.such_combo.lineEdit().setPlaceholderText("Artikel suchen (Name oder Artikelnr)")
        self._fill_suche()
        comp = QCompleter(self.such_combo.model(), self)
        comp.setCaseSensitivity(Qt.CaseInsensitive)
        comp.setFilterMode(Qt.MatchContains)
        self.such_combo.setCompleter(comp)
        comp.activated.connect(self._artikel_hinzufuegen)
        self.such_combo.activated.connect(
            lambda _i: self._artikel_hinzufuegen(
                self.such_combo.currentText()))
        self.such_combo.lineEdit().returnPressed.connect(
            lambda: self._artikel_hinzufuegen(
                self.such_combo.currentText()))
        srow.addWidget(self.such_combo, 1)
        outer.addLayout(srow)

        # ---------------- Tabelle ----------------
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["Artikelname", "Artikelnr", "Bemerkung", "Menge",
             "Einzelpreis", "MwSt %", "Summe"])
        rabattspalte_einrichten(self.table,7)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(COL_NAME, QHeaderView.Stretch)
        hdr.setSectionResizeMode(COL_BEM, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.itemChanged.connect(self._cell_changed)
        self.table.itemDoubleClicked.connect(self._position_double_clicked)
        outer.addWidget(self.table, 1)

        # Full-width search above, all commands together below the table.
        from ui.aerion_layout import mail_icon_button
        trow = QHBoxLayout()
        trow.setContentsMargins(0, 0, 0, 0)
        trow.setSpacing(6)
        self._positions_toolbar = trow
        def bottom_command(icon, label, slot):
            button = mail_icon_button(icon, label, self, slot)
            button.setFixedSize(28, 28)
            trow.addWidget(button, 0, Qt.AlignVCenter)
            return button
        bottom_command("plus", "Leere Position hinzufügen", self._leere_zeile)
        bottom_command("up", "Position nach oben", lambda: self._move(-1))
        bottom_command("down", "Position nach unten", lambda: self._move(1))
        bottom_command("copy", "Position duplizieren", self._duplizieren)
        bottom_command("trash", "Auswahl entfernen", self._entfernen)
        bottom_command("minus", "Alle Artikelpositionen entfernen", self._alle_leeren)
        self.btn_position_datum = bottom_command("calendar", "Datum der markierten Position", self._date_selected)
        bottom_command("percent", "Rabatt", self._rabatt)
        if self._deposit_controller is not None:
            self.btn_anzahlungen = bottom_command("euro", "Anzahlung hinzufügen / bearbeiten", lambda *_: self._deposit_edit())
            self.btn_anzahlungen.setObjectName("positions_anzahlung")
            self.btn_anzahlungen.setStyleSheet(self.btn_anzahlungen.styleSheet().replace("mailInlineAction","positions_anzahlung"))
        bottom_command("upload", "Positionen importieren (Excel/CSV)", self._import)
        bottom_command("download", "Positionen exportieren (Excel/CSV)", self._export)
        trow.addStretch()
        outer.addLayout(trow)

        # Separate slim totals, so the toolbar never collides on narrow windows.
        self.lbl_summen = QLabel("")
        f = QFont(); f.setPointSize(11); f.setBold(True)
        self.lbl_summen.setFont(f)
        self.lbl_summen.setWordWrap(True)
        self.lbl_summen.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        outer.addWidget(self.lbl_summen)
        self._render()

    # ------------------------------------------------------ Artikelstamm
    def _fill_suche(self):
        self.such_combo.clear()
        self.such_combo.addItem("")
        for a in load_artikelstamm():
            nr = a.get("artikelnr", "")
            self.such_combo.addItem(
                f"{a.get('name', '')}" + (f"  [{nr}]" if nr else ""))

    def refresh_artikel(self):
        """Artikelstamm neu einlesen (z. B. nach Änderungen in der Wawi)."""
        self._fill_suche()

    def _find_artikel(self, text):
        text = (text or "").strip().lower()
        if not text:
            return None
        if "[" in text:                       # "Name  [A-0001]"
            text = text.split("[")[0].strip()
        stamm = load_artikelstamm()
        return next((a for a in stamm
                     if a.get("name", "").lower() == text
                     or a.get("artikelnr", "").lower() == text), None) \
            or next((a for a in stamm
                     if text in a.get("name", "").lower()
                     or text in a.get("artikelnr", "").lower()), None)

    def _artikel_hinzufuegen(self, text):
        art = self._find_artikel(text)
        if not art:
            return
        # identische Position (ohne Bemerkung) zusammenführen
        from ui.positions_dates import default_date
        datum = default_date(self)
        for it in self.items:
            if it.get("leistungsdatum", "") == datum and it["name"] == art.get("name") \
                    and it.get("artikel_id") == art.get("id") \
                    and not it.get("beschreibung") \
                    and abs(it["preis"] - art.get("vk_preis", 0)) < 0.005:
                it["menge"] += 1
                break
        else:
            self.items.append({"leistungsdatum": datum, "name": art.get("name", ""),
                               "artikel_id": art.get("id"),
                               "artikelnr": art.get("artikelnr", ""),
                               "beschreibung": art.get("beschreibung", ""),
                               "menge": 1,
                               "preis": art.get("vk_preis", 0.0),
                               "mwst": art.get("mwst", 19.0),
                               "aus_lager": True,
                               "art": (art.get("art")
                                       if art.get("art")
                                       in ("Ware", "Dienstleistung")
                                       else "Ware")})
        self.such_combo.setEditText("")
        self._render()

    def _leere_zeile(self):
        self.items.append({"name": "", "artikelnr": "", "beschreibung": "",
                           "menge": 1, "preis": 0.0, "mwst": 19.0,
                           "aus_lager": False, "art": "Ware"})
        self._render()
        self.table.editItem(self.table.item(len(self.items) - 1, COL_NAME))

    def _rabatt(self):
        if getattr(self,"_rabatt_offen",False):return
        from pos.rabatt_dialog import RabattDialog
        self._rabatt_offen=True
        try:
            total=brutto_summe(self.items)
            rows=self._sel_rows();index=rows[0] if len(rows)==1 else None
            if any(r >= len(self.items) for r in rows): return
            position=None
            if index is not None and 0<=index<len(self.items) and rabattfaehig(self.items[index]):
                available=brutto_summe([self.items[index]])
                if available>0:position=(self.items[index].get("name","Artikel"),available)
            if total<=0 and position is None:return QMessageBox.information(self,"Rabatt","Keine rabattfähigen Positionen vorhanden.")
            vorher=deepcopy(self.items)
            dlg=RabattDialog(total,self,position=position)
            if dlg.exec()!=QDialog.Accepted or dlg.rabatt is None:return
            if vorher!=self.items:return QMessageBox.warning(self,"Rabatt","Der Beleg hat sich geändert. Bitte erneut auswählen.")
            wert,unit=dlg.rabatt
            try:
                if dlg.positionsrabatt and position is not None:anlegen(self.items,index,wert,unit)
                else:
                    belegrabatt_anlegen(self.items,wert,unit)
                self._render()
            except ValueError as exc:QMessageBox.warning(self,"Rabatt",str(exc))
        finally:self._rabatt_offen=False
    # ------------------------------------------------------ Zeilenaktionen
    def _sel_rows(self):
        return sorted({i.row() for i in self.table.selectedIndexes()})

    def _move(self, delta):
        rows = self._sel_rows()
        if len(rows) != 1:
            return
        r = rows[0]
        if not (0 <= r < len(self.items) and 0 <= r + delta < len(self.items)):
            return
        n=verschieben(self.items,r,delta)
        self._render()
        self.table.selectRow(n)

    def _duplizieren(self):
        if any(r >= len(self.items) for r in self._sel_rows()): return
        for r in reversed(self._sel_rows()):
            kopie=dict(self.items[r])
            if kopie.get("doc_rabatt_ziel") or kopie.get("pos_rabatt_ziel") or kopie.get("doc_belegrabatt_id"):continue
            kopie.pop("doc_position_id",None)
            kopie.pop("pos_position_id",None)
            self.items.insert(r + 1,kopie)
        self._render()

    def _position_double_clicked(self, cell):
        if cell.row() >= len(self.items):
            if cell.column() == 7:
                self._date_selected(row=cell.row())
            else:
                self._deposit_edit(cell.row())

    def _date_selected(self, *_args, row=None):
        rows = self._sel_rows() if row is None else [row]
        if len(rows) != 1:
            return
        row = rows[0]
        if row >= len(self.items):
            index = self._deposit_index(row)
            if index is not None:
                self._deposit_controller.change_date(index, dialog_parent=self)
        else:
            from ui.positions_dates import pick_position_date
            pick_position_date(self, row, self._render)

    def _deposit_index(self, row):
        if self._deposit_controller is None:
            return None
        rows = self._deposit_controller.rows()
        start = getattr(self.table, "_deposit_start", len(self.items))
        index = row - start
        return index if (start == len(self.items) and self.table._deposit_rows == rows and 0 <= index < len(rows)) else None

    def _deposit_edit(self, row=None):
        controller = self._deposit_controller
        if controller is None or not controller._darf():
            return
        if row is None:
            rows = self._sel_rows()
            row = rows[0] if len(rows) == 1 else -1
        index = self._deposit_index(row)
        if row >= len(self.items) and index is None:
            return
        controller._edit(index if index is not None else -1, dialog_parent=self)

    @property
    def anzahlungen(self):
        return self._deposit_controller.rows() if self._deposit_controller is not None else None

    def _entfernen(self):
        rows = self._sel_rows()
        if any(r >= len(self.items) for r in rows):
            if len(rows) == 1:
                index = self._deposit_index(rows[0])
                if index is not None:
                    self._deposit_controller.remove_index(index, dialog_parent=self)
            return
        auswahl_entfernen(self.items,rows)
        self._render()

    def _alle_leeren(self):
        if self.items and QMessageBox.question(
                self, "Leeren", "Alle Artikelpositionen entfernen? Anzahlungen bleiben erhalten.") \
                == QMessageBox.Yes:
            self.items.clear()
            self._render()

    # ------------------------------------------------------ Bearbeitung
    def _cell_changed(self, item):
        if self._updating:
            return
        zeile, spalte = item.row(), item.column()
        if not 0 <= zeile < len(self.items):
            return
        if spalte==8:
            try:rabattzelle_aendern(self.items,zeile,item.text())
            except ValueError as exc:QMessageBox.warning(self,"Rabatt",str(exc))
            self._render();return
        if self.items[zeile].get("doc_rabatt_ziel") or self.items[zeile].get("doc_belegrabatt_id"):
            self._render()
            return
        from ui.positions_dates import change_date
        if spalte == 7:
            change_date(self, item, 7)
            self._render()
            return
        felder = ("name", "artikelnr", "beschreibung", "menge", "preis", "mwst", None)
        feld = felder[spalte] if 0 <= spalte < len(felder) else None
        if feld is None:
            return
        position_aendern(self.items[zeile], feld, item.text())
        self._render()

    # ------------------------------------------------------ Darstellung
    def _render(self):
        synchronisieren(self.items)
        belegrabatte_sync(self.items)
        self._updating = True
        try:
            fuelle_positionstabelle(self.table, self.items, mit_artikelnr=True, anzahlungen=self.anzahlungen or ())
            from ui.positions_dates import render_dates
            render_dates(self, 7)
        finally:
            self._updating = False
        try:
            bd = compute_tax_breakdown(self.items)
        except ValueError as exc:
            self.lbl_summen.setText(str(exc))
            return
        brutto = sum(b["brutto"] for b in bd)
        netto = sum(b["netto"] for b in bd)
        mwst = sum(b["mwst"] for b in bd)
        self.lbl_summen.setText(
            f"Netto: {netto:.2f} EUR   MwSt: {mwst:.2f} EUR   "
            f"GESAMT: {brutto:.2f} EUR")
        if self._deposit_controller is not None:
            from core.beleg_regeln import anzahlungen_pruefen, zahlungssaldo
            self.btn_anzahlungen.setEnabled(bool(self._deposit_controller._darf()))
            try:
                _, paid = anzahlungen_pruefen(self.anzahlungen, float(brutto))
                label, saldo = zahlungssaldo(float(brutto), paid)
                self.lbl_summen.setText(self.lbl_summen.text() + f"   |   Anzahlungen: {paid:.2f} EUR   |   {label}: {saldo:.2f} EUR")
            except ValueError as exc:
                self.lbl_summen.setText(str(exc))

    # ------------------------------------------------------ Import/Export
    def _export(self):
        if not self.items:
            return QMessageBox.information(self, "Export",
                                           "Keine Positionen.")
        path, _ = QFileDialog.getSaveFileName(
            self, "Positionen exportieren", "Positionen.xlsx",
            "Excel (*.xlsx);;CSV (*.csv)")
        if not path:
            return
        header = ["Name", "Artikelnr", "Bemerkung", "Menge",
                  "Einzelpreis", "MwSt"]
        rows = [[i.get("name", ""), i.get("artikelnr", ""),
                 i.get("beschreibung", ""), i["menge"], i["preis"],
                 i["mwst"]] for i in self.items]
        try:
            if path.lower().endswith(".xlsx"):
                if not _excel_bibliothek():
                    return QMessageBox.critical(self, "Fehler",
                                                "openpyxl fehlt.")
                wb = _excel_bibliothek().Workbook()
                ws = wb.active
                ws.title = "Positionen"
                ws.append(header)
                for row in rows:
                    ws.append(row)
                wb.save(path)
            else:
                with open(path, "w", encoding="utf-8", newline="") as f:
                    w = csv.writer(f, delimiter=";")
                    w.writerow(header)
                    w.writerows(rows)
            QMessageBox.information(self, "Export", f"Exportiert:\n{path}")
        except Exception as exc:
            QMessageBox.critical(self, "Fehler", str(exc))

    def _import(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Positionen importieren", "",
            "Tabellen (*.xlsx *.csv)")
        if not path:
            return
        try:
            if path.lower().endswith(".xlsx"):
                if not _excel_bibliothek():
                    return QMessageBox.critical(self, "Fehler",
                                                "openpyxl fehlt.")
                wb = _excel_bibliothek().load_workbook(path)
                rows = [list(r) for r in
                        wb.active.iter_rows(min_row=2, values_only=True)]
            else:
                with open(path, encoding="utf-8-sig", newline="") as f:
                    sample = f.read(2048)
                    f.seek(0)
                    delim = ";" if sample.count(";") >= sample.count(",") \
                        else ","
                    rows = list(csv.reader(f, delimiter=delim))[1:]
        except Exception as exc:
            return QMessageBox.critical(self, "Fehler", str(exc))
        neu = 0
        for r in rows:
            if not r or not str(r[0] or "").strip():
                continue
            try:
                self.items.append({
                    "name": str(r[0]).strip(),
                    "artikelnr": str(r[1] or "").strip()
                    if len(r) > 1 else "",
                    "beschreibung": str(r[2] or "").strip()
                    if len(r) > 2 else "",
                    "menge": float(str(r[3] or 1).replace(",", "."))
                    if len(r) > 3 else 1.0,
                    "preis": float(str(r[4] or 0).replace(",", "."))
                    if len(r) > 4 else 0.0,
                    "mwst": float(str(r[5] or 19).replace(",", "."))
                    if len(r) > 5 else 19.0,
                    "aus_lager": False})
                neu += 1
            except ValueError:
                continue
        self._render()
        QMessageBox.information(self, "Import",
                                f"{neu} Position(en) importiert.")


class PositionenEditor(QDialog):
    """Modaler Dialog um das PositionenWidget (DokumentEditor & Co.).

    Arbeitet auf einer KOPIE der übergebenen Positionsliste; bei OK wird
    self.items übernommen (wie bisher).
    """

    def __init__(self, items, parent=None, *, anzahlungen=None, anzahlungen_darf=None):
        super().__init__(parent)
        self.setWindowTitle("Positionen bearbeiten")
        self.setModal(True)
        fit_to_screen(self, 1200, 760, min_w=900, min_h=560)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.setSpacing(8)
        self.widget = PositionenWidget(items, self, anzahlungen=anzahlungen, anzahlungen_darf=anzahlungen_darf, datumsspalte=True)
        outer.addWidget(self.widget, 1)

        # ---------------- OK/Abbrechen ----------------
        brow = QHBoxLayout()
        b_cancel = QPushButton("Abbrechen")
        b_cancel.setProperty("class", "secondary")
        b_cancel.clicked.connect(self.reject)
        b_ok = QPushButton("Übernehmen")
        for button in (b_cancel, b_ok):
            button.setFixedSize(120, 34)
        self.btn_cancel, self.btn_ok = b_cancel, b_ok
        b_ok.clicked.connect(self.accept)
        brow.setSpacing(8)
        brow.addStretch()
        brow.addWidget(b_cancel)
        brow.addWidget(b_ok)
        outer.addLayout(brow)

    @property
    def anzahlungen(self):
        return self.widget.anzahlungen

    @property
    def items(self):
        return self.widget.items

    @items.setter
    def items(self, value):
        self.widget.items = value
        self.widget._render()
