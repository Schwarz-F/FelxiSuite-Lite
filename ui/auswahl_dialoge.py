"""Auswahl-Dialoge mit Filter: Kunden, Aufträge/Bestellungen, Artikel."""
from sqlite3 import Error as SQLiteFehler

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
                               QLineEdit, QComboBox, QTreeWidget,
                               QTreeWidgetItem, QHeaderView, QPushButton,
                               QAbstractItemView, QDialogButtonBox, QFormLayout,
                               QMessageBox)
from application.kunden_service import KundenService
from core.kunden_adresse import LAENDER, adresszeilen
from core.record_operations import DatensatzKonflikt
from core.storage import load_kunden, load_last_profile_name
from core import kunden_scope
from ui.sizing import editable_columns, fit_to_screen


class _BasisAuswahl(QDialog):
    """Suchfeld + optionale Filter-Combo + Tabelle + Doppelklick=Übernehmen."""
    def __init__(self, titel, headers, filter_items=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(titel)
        self.setModal(True)
        fit_to_screen(self, 760, 520, min_w=560, min_h=400)
        self.selected = None
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(QLabel("Suchen:"))
        self.e_search = QLineEdit()
        self.e_search.textChanged.connect(self.refresh)
        row.addWidget(self.e_search, 1)
        self.filter_combo = None
        if filter_items:
            row.addWidget(QLabel("Filter:"))
            self.filter_combo = QComboBox()
            self.filter_combo.addItems(filter_items)
            self.filter_combo.currentIndexChanged.connect(self.refresh)
            row.addWidget(self.filter_combo)
        lay.addLayout(row)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(len(headers))
        self.tree.setHeaderLabels(headers)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        editable_columns(self.tree)
        self.tree.itemDoubleClicked.connect(lambda *_: self._uebernehmen())
        lay.addWidget(self.tree, 1)
        self.buttons = QDialogButtonBox()
        b_ok = self.buttons.addButton("Übernehmen", QDialogButtonBox.AcceptRole)
        self.buttons.addButton("Abbrechen", QDialogButtonBox.RejectRole)
        b_ok.clicked.connect(self._uebernehmen)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        self.refresh()

    def _uebernehmen(self):
        sel = self.tree.selectedItems()
        if sel:
            self.selected = sel[0].data(0, Qt.UserRole)
            self.accept()

    def refresh(self):            # von Subklassen implementiert
        raise NotImplementedError


def _aktives_unternehmen(app):
    top = getattr(app, "tabs", None)
    pick = getattr(top, "company_pick", None)
    if pick is not None and pick.currentText().strip():
        return pick.currentText().strip()
    return load_last_profile_name() or ""


def _sichtbare_kunden(app):
    aktive_firma = _aktives_unternehmen(app) if app is not None else ""
    result = []
    for k in load_kunden():
        if kunden_scope.sichtbar(k, "aktuell", aktive_firma, "aktiv", "alle", "alle"):
            result.append(k)
    return result


class NeuerKundeDialog(QDialog):
    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Neuer Kunde")
        self.setMinimumWidth(380)
        self.selected = None
        self._firma = _aktives_unternehmen(app)
        self._service = KundenService(session=getattr(app, "session", None))
        layout = QFormLayout(self)
        self._felder = {}
        self._typ = QComboBox()
        self._typ.addItems(["Privat", "Geschäft"])
        layout.addRow("Kundentyp:", self._typ)
        for key, label in (("name", "Name / Empfänger:"),
                           ("name2", "Namenszusatz:"),
                           ("strasse", "Straße, Hausnummer:"),
                           ("plz", "Postleitzahl:"), ("ort", "Ort:")):
            self._felder[key] = QLineEdit()
            layout.addRow(label, self._felder[key])
        self._land = QComboBox()
        self._land.setEditable(True)
        self._land.addItems(LAENDER)
        layout.addRow("Land:", self._land)
        for key, label in (("email", "E-Mail:"), ("telefon", "Telefon:")):
            self._felder[key] = QLineEdit()
            layout.addRow(label, self._felder[key])
        buttons = QDialogButtonBox()
        buttons.addButton("Speichern", QDialogButtonBox.AcceptRole)
        buttons.addButton("Abbrechen", QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self._speichern)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)
        self._felder["name"].setFocus()

    def _speichern(self):
        daten = {key: feld.text().strip() for key, feld in self._felder.items()}
        daten.update(kundentyp=self._typ.currentText(),
                     unternehmen_profil=self._firma,
                     land=self._land.currentText().strip())
        daten["adresse_zeilen"] = adresszeilen(
            daten["name2"], daten["strasse"], daten["plz"], daten["ort"], daten["land"])
        try:
            self.selected = self._service.speichern(daten)
        except (ValueError, PermissionError, DatensatzKonflikt, SQLiteFehler) as exc:
            QMessageBox.warning(self, "Neuer Kunde", str(exc))
            return
        self.accept()


class KundenAuswahlDialog(_BasisAuswahl):
    def __init__(self, parent=None, app=None):
        self.app = app or getattr(parent, "app", None)
        super().__init__("Kunde auswählen",
                         ["Name", "Kundennr", "Adresse", "E-Mail"],
                         ["Alle", "Privat", "Geschäft",
                          "Kauf auf Rechnung", "SEPA-Mandat"], parent)
        neu = self.buttons.addButton("Neuer Kunde …", QDialogButtonBox.ActionRole)
        neu.setAutoDefault(False)
        session = getattr(self.app, "session", None)
        neu.setEnabled(session is None or session.darf("akt_kunden_bearbeiten"))
        neu.clicked.connect(self._neuer_kunde)

    def _neuer_kunde(self):
        dialog = NeuerKundeDialog(self.app, self)
        if dialog.exec() == QDialog.Accepted:
            self.selected = dialog.selected
            refresh = getattr(self.app, "refresh_kunden_view", None)
            if refresh is not None:
                refresh()
            self.accept()

    def refresh(self):
        q = self.e_search.text().strip().lower()
        f = self.filter_combo.currentText()
        self.tree.clear()
        for k in _sichtbare_kunden(self.app):
            if f == "Privat" and k.get("kundentyp") != "Privat": continue
            if f == "Geschäft" and k.get("kundentyp") != "Geschäft": continue
            if f == "Kauf auf Rechnung" and not k.get("kauf_auf_rechnung"): continue
            if f == "SEPA-Mandat" and not k.get("sepa_mandat"): continue
            hay = " ".join([k.get("name", ""), k.get("kundennr", ""),
                            k.get("email", "")]).lower()
            if q and q not in hay: continue
            it = QTreeWidgetItem([k.get("name", ""), k.get("kundennr", ""),
                                  ", ".join(k.get("adresse_zeilen", [])),
                                  k.get("email", "")])
            it.setData(0, Qt.UserRole, k)
            self.tree.addTopLevelItem(it)


class AuftragAuswahlDialog(_BasisAuswahl):
    def __init__(self, app, parent=None):
        self.app = app
        super().__init__("Auftrag auswählen",
                         ["Nummer", "Art", "Kunde", "Datum", "Betrag", "Status"],
                         ["Alle offenen", "Nur Standard", "Nur Abonnements",
                          "Auch abgeschlossene"], parent)

    def refresh(self):
        q = self.e_search.text().strip().lower()
        f = self.filter_combo.currentText()
        self.tree.clear()
        for r in self.app.belege_records:
            if r.get("typ") != "Bestellung": continue
            art = r.get("auftragsart", "Standard")
            if f == "Nur Standard" and art != "Standard": continue
            if f == "Nur Abonnements" and art != "Abonnement": continue
            if f != "Auch abgeschlossene" and r.get("status") in (
                    "storniert", "abgebrochen", "bezahlt"): continue
            kunde = (r.get("empfaenger") or {}).get("name", "")
            hay = " ".join([r.get("rechnungsnummer", ""), kunde,
                            art]).lower()
            if q and q not in hay: continue
            it = QTreeWidgetItem([r.get("rechnungsnummer", ""), art, kunde,
                                  r.get("datum", ""),
                                  f"{r.get('gesamtbetrag', 0):.2f} EUR",
                                  r.get("status", "")])
            it.setData(0, Qt.UserRole, r)
            self.tree.addTopLevelItem(it)
