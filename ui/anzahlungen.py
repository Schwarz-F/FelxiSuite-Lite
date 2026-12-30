"""Native deposit list shared by the inline payment area and position shortcut."""
from copy import deepcopy
from uuid import uuid4
from datetime import datetime
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFrame, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel,
    QTreeWidget, QTreeWidgetItem, QHeaderView, QDialog, QDialogButtonBox, QLineEdit,
    QComboBox, QMessageBox, QAbstractItemView, QCheckBox)
from core.beleg_regeln import anzahlungen_pruefen, zahlungssaldo
from ui.formular_zeitfelder import DatumFeld
from ui.aerion_layout import mail_icon_button
from ui.sizing import fit_to_screen


class AnzahlungenListe(QFrame):
    changed = Signal(object)

    def __init__(self, parent, brutto, darf, *, kompakt=False, entwurf=False):
        super().__init__(parent)
        self.setFrameShape(QFrame.NoFrame)
        self._brutto = brutto
        self._darf = darf
        self._rows = []
        self._kompakt = kompakt
        self._entwurf = entwurf
        self.setObjectName("anzahlungen_liste")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Anzahlungen (Vormerkungen)" if entwurf else "Anzahlungen"))
        bar.addStretch()
        self.add = mail_icon_button("plus", "Anzahlung hinzuf\u00fcgen", self, lambda *_: self._edit())
        self.edit = mail_icon_button("edit", "Anzahlung bearbeiten", self, lambda *_: self._edit(self._selected()))
        self.remove = mail_icon_button("trash", "Anzahlung entfernen", self, self._remove)
        for button in (self.add, self.edit, self.remove):
            bar.addWidget(button)
        outer.addLayout(bar)
        self.tree = QTreeWidget(self)
        self.tree.setObjectName("anzahlungen_tabelle")
        self.tree.setHeaderLabels(["Datum", "Bezeichnung", "Zahlungsart", "Betrag (EUR)", "Referenz / Vermerk"])
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tree.setTextElideMode(Qt.ElideRight)
        head = self.tree.header()
        for col in (0, 2, 3):
            head.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        head.setSectionResizeMode(1, QHeaderView.Stretch)
        head.setSectionResizeMode(4, QHeaderView.Stretch)
        self.tree.setMinimumHeight(116 if kompakt else 150)
        if kompakt:
            self.tree.setMaximumHeight(205)
        self.tree.currentItemChanged.connect(lambda *_: self._buttons())
        self.tree.itemDoubleClicked.connect(lambda *_: self._edit(self._selected()))
        outer.addWidget(self.tree, 1)
        self.summe = QLabel()
        self.summe.setWordWrap(True)
        self.summe.setAlignment(Qt.AlignRight)
        outer.addWidget(self.summe)
        self._buttons()

    def rows(self):
        return deepcopy(self._rows)

    def _selected(self):
        item = self.tree.currentItem()
        return self.tree.indexOfTopLevelItem(item) if item else -1

    def _buttons(self):
        allowed = bool(self._darf())
        self.add.setEnabled(allowed and len(self._rows) < 100)
        self.edit.setEnabled(allowed and self._selected() >= 0)
        self.remove.setEnabled(allowed and self._selected() >= 0)

    def set_rows(self, rows):
        rows = deepcopy(rows)
        if rows != self._rows or self.tree.topLevelItemCount() != len(rows):
            old = self._selected()
            self.tree.blockSignals(True)
            self.tree.clear()
            self._rows = rows
            for row in rows:
                method = row.get("methode") or "Nicht angegeben"
                text = str(row.get("vermerk") or "")
                name = str(row.get("bezeichnung") or "Anzahlung")
                item = QTreeWidgetItem([str(row.get("datum") or ""), name, method,
                                        str(row.get("betrag") or ""), text])
                item.setTextAlignment(3, Qt.AlignRight | Qt.AlignVCenter)
                item.setToolTip(1, name + (("\nQuittungswunsch vorgemerkt" if self._entwurf else "\nQuittung beim Abschluss") if row.get("quittung_anlegen") else ""))
                item.setToolTip(4, text)
                self.tree.addTopLevelItem(item)
            if 0 <= old < self.tree.topLevelItemCount():
                self.tree.setCurrentItem(self.tree.topLevelItem(old))
            self.tree.blockSignals(False)
        try:
            gross = self._brutto()
            _, paid = anzahlungen_pruefen(self._rows, gross)
            summary = f"Vorgemerkt (nicht verbucht, nicht im PDF): {paid:.2f} EUR" if self._entwurf else f"Anzahlungen: {paid:.2f} EUR"
            if self._darf() and not self._entwurf:
                label, saldo = zahlungssaldo(gross, paid)
                summary += f"   |   {label}: {saldo:.2f} EUR"
            self.summe.setText(summary)
        except ValueError as exc:
            self.summe.setText(str(exc))
        self._buttons()

    def _edit(self, index=-1, *, dialog_parent=None):
        if not self._darf() or (index < 0 and len(self._rows) >= 100):
            return
        before = self.rows()
        data = before[index] if 0 <= index < len(before) else {}
        dlg = QDialog(dialog_parent or self)
        dlg.setWindowTitle("Anzahlung bearbeiten" if data else "Anzahlung erfassen")
        outer = QVBoxLayout(dlg)
        form = QFormLayout()
        datum = DatumFeld(dlg)
        datum.setObjectName("anzahlung_datum")
        datum.setText(data.get("datum") or datetime.now().strftime("%d.%m.%Y"))
        betrag = QLineEdit(str(data.get("betrag") or ""), dlg)
        betrag.setObjectName("anzahlung_betrag")
        betrag.setPlaceholderText("0,00 EUR")
        methode = QComboBox(dlg)
        methode.setObjectName("anzahlung_methode")
        for value in ("", "Bar", "\u00dcberweisung", "Karte", "PayPal", "SEPA-Lastschrift", "Andere"):
            methode.addItem(value or "Nicht angegeben", value)
        legacy = str(data.get("methode") or "")
        if methode.findData(legacy) < 0:
            methode.addItem(legacy, legacy)
        methode.setCurrentIndex(max(0, methode.findData(legacy)))
        referenz = QLineEdit(str(data.get("vermerk") or ""), dlg)
        referenz.setObjectName("anzahlung_referenz")
        referenz.setMaxLength(160)
        name = QLineEdit(str(data.get("bezeichnung") or ""), dlg)
        name.setObjectName("anzahlung_bezeichnung")
        name.setMaxLength(80)
        name.setPlaceholderText("Anzahlung")
        form.addRow("Bezeichnung:", name)
        form.addRow("Datum:", datum)
        form.addRow("Zahlungsart:", methode)
        form.addRow("Betrag (EUR):", betrag)
        form.addRow("Referenz / Vermerk:", referenz)
        quittung = QCheckBox("Quittungswunsch vormerken" if self._entwurf else "Quittung anlegen", dlg)
        quittung.setObjectName("anzahlung_quittung")
        quittung.setChecked(bool(data.get("quittung_anlegen")))
        quittung.setToolTip("Nur Entwurfsangabe, keine Quittung oder Zahlung wird erzeugt." if self._entwurf else "Erst beim Abschließen der Rechnung wird die Quittung für diese Zahlung angelegt.")
        form.addRow("", quittung)
        outer.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, parent=dlg)
        buttons.button(QDialogButtonBox.Ok).setText("\u00dcbernehmen")
        buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        buttons.button(QDialogButtonBox.Cancel).setProperty("class", "secondary")
        outer.addWidget(buttons)
        result = []
        def accept():
            if not self._darf() or self.rows() != before:
                return dlg.reject()
            candidate = deepcopy(before)
            row = {"datum": datum.text(), "betrag": betrag.text(),
                   "methode": methode.currentData(), "vermerk": referenz.text(),
                   "bezeichnung": name.text(), "id": data.get("id") or uuid4().hex,
                   "quittung_anlegen": quittung.isChecked()}
            if index >= 0:
                candidate[index] = row
            else:
                candidate.append(row)
            try:
                result[:] = anzahlungen_pruefen(candidate, self._brutto())[0]
            except ValueError as exc:
                return QMessageBox.warning(dlg, "Anzahlung", str(exc))
            dlg.accept()
        buttons.accepted.connect(accept)
        buttons.rejected.connect(dlg.reject)
        fit_to_screen(dlg, 520, 325, min_w=360, min_h=290)
        betrag.setFocus()
        if dlg.exec() == QDialog.Accepted and self._darf() and self.rows() == before:
            self.set_rows(result)
            self.changed.emit(self.rows())

    def change_date(self, index, *, dialog_parent=None):
        from PySide6.QtCore import QDate
        from ui.formular_zeitfelder import datum_im_kalender_waehlen
        before = self.rows()
        if not self._darf() or not 0 <= index < len(before):
            return
        chosen = datum_im_kalender_waehlen(dialog_parent or self, before[index].get("datum", ""),
                    max_date=QDate.currentDate(), titel="Anzahlungsdatum")
        if chosen is None or not chosen.isValid() or not self._darf() or self.rows() != before:
            return
        candidate = deepcopy(before)
        candidate[index]["datum"] = chosen.toString("dd.MM.yyyy")
        try:
            normal, _ = anzahlungen_pruefen(candidate, self._brutto())
        except ValueError as exc:
            return QMessageBox.warning(dialog_parent or self, "Anzahlung", str(exc))
        if normal != before:
            self.set_rows(normal)
            self.changed.emit(self.rows())

    def _remove(self, *_):
        self.remove_index(self._selected())

    def remove_index(self, index, *, dialog_parent=None):
        if not self._darf() or index < 0:
            return
        before = self.rows()
        if QMessageBox.question(dialog_parent or self, "Anzahlung entfernen", "Ausgew\u00e4hlte Anzahlung aus dem Entwurf entfernen?",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        if not self._darf() or self.rows() != before:
            return
        del before[index]
        self.set_rows(before)
        self.changed.emit(self.rows())
