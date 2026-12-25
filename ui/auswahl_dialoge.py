"""Auswahl-Dialoge mit Filter: Kunden, Aufträge/Bestellungen, Artikel."""
from sqlite3 import Error as SQLiteFehler

from PySide6.QtCore import Qt, QDate
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
                               QLineEdit, QComboBox, QTreeWidget,
                               QTreeWidgetItem, QHeaderView, QPushButton,
                               QAbstractItemView, QDialogButtonBox, QFormLayout,
                               QMessageBox, QStyledItemDelegate)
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
        layout.setHorizontalSpacing(12)
        layout.setVerticalSpacing(6)
        self._felder = {}
        self._typ = QComboBox()
        self._typ.addItems(["Privat", "Geschäft"])
        layout.addRow("Kundentyp:", self._typ)
        for key, label in (("name", "Name / Empfänger:"),
                           ("name2", "Namenszusatz:"),
                           ("strasse", "Straße, Hausnummer:"),
                           ("adresszusatz", "Adresszusatz:"),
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
            daten["name2"], daten["strasse"], daten["plz"], daten["ort"], daten["land"],
            adresszusatz=daten["adresszusatz"])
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


_VORGANG_DATUM_ROLLE=Qt.ItemDataRole.UserRole+1


def _vorgang_datum(wert):
    """Sichtbares deutsches Datum und chronologischer Schlüssel (Kalendertag)."""
    from datetime import date,datetime
    import re
    roh=str(wert or "").strip()
    if not roh:return "",0
    d=None
    try:
        # YYYY-MM-DD oder ISO-Zeit, auch mit Zeitzone. Der Belegtag ist
        # das ausgewiesene lokale Kalenderdatum, nicht der UTC-Tag.
        if len(roh)>=10 and roh[4:5]=="-" and roh[7:8]=="-":
            d=date.fromisoformat(roh[:10])
        else:
            m=re.match(r"^(\d{1,2})\.(\d{1,2})\.(\d{2}|\d{4})(?!\d)",roh)
            if m:
                tag,monat,jahr=m.groups()
                d=datetime.strptime(f"{tag}.{monat}.{jahr}","%d.%m.%Y" if len(jahr)==4 else "%d.%m.%y").date()
    except (ValueError,TypeError):
        pass
    return (d.strftime("%d.%m.%Y"),d.toordinal()) if d else (roh,0)


class _VorgangDatumDelegate(QStyledItemDelegate):
    """Native QDate-Sortierung, deutsches Datum nur bei der Darstellung."""
    def initStyleOption(self,option,index):
        super().initStyleOption(option,index)
        wert=index.data(Qt.DisplayRole)
        if isinstance(wert,QDate) and wert.isValid():
            option.text=wert.toString("dd.MM.yyyy")
        else:
            option.text=str(index.data(_VORGANG_DATUM_ROLLE) or "")


class VorgangAuswahlDialog(_BasisAuswahl):
    """Standard-Auswahl für eine vom Aufrufer eingegrenzte Vorgangsliste."""

    def __init__(self, vorgaenge, *, titel="Vorgang auswählen",
                 aktuell=None, parent=None):
        self._vorgaenge = [dict(v) for v in vorgaenge if v.get("id")]
        arten = sorted({str(v.get("typ") or "") for v in self._vorgaenge} - {""})
        super().__init__(titel, ["Nummer", "Typ", "Kunde / Empfänger",
                                 "Datum", "Status"], ["Alle Typen", *arten], parent)
        self.e_search.setPlaceholderText("Nummer, Typ, Kunde, Datum oder Status")
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tree.setItemDelegateForColumn(3,_VorgangDatumDelegate(self.tree))
        self.tree.setSortingEnabled(True)
        self.tree.sortByColumn(3, Qt.DescendingOrder)
        self._ok = next(b for b in self.buttons.buttons()
                        if self.buttons.buttonRole(b) == QDialogButtonBox.AcceptRole)
        self._ok.setEnabled(False)
        self.tree.itemSelectionChanged.connect(
            lambda: self._ok.setEnabled(bool(self.tree.selectedItems())))
        if aktuell:
            loesen = self.buttons.addButton("Zuordnung aufheben", QDialogButtonBox.ActionRole)
            loesen.setAutoDefault(False)
            loesen.clicked.connect(self._aufheben)
            for i in range(self.tree.topLevelItemCount()):
                it = self.tree.topLevelItem(i)
                if str(it.data(0, Qt.UserRole)["id"]) == str(aktuell):
                    self.tree.setCurrentItem(it)
                    break
        self.e_search.setFocus()

    def _aufheben(self):
        self.selected = None
        self.accept()

    def refresh(self):
        suchwoerter = self.e_search.text().casefold().split()
        typ = self.filter_combo.currentText()
        selected=self.tree.selectedItems()
        rid=str((selected[0].data(0,Qt.UserRole) or {}).get("id")) if selected else None
        sorting=self.tree.isSortingEnabled()
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        items=[];auswahl=None
        for v in self._vorgaenge:
            art = str(v.get("typ") or "")
            if self.filter_combo.currentIndex() and art != typ:
                continue
            kunde = str((v.get("empfaenger") or {}).get("name") or v.get("name") or "")
            datum,sortwert=_vorgang_datum(v.get("datum"))
            zeile = [str(v.get("rechnungsnummer") or v.get("nummer") or ""),
                     art, kunde, datum, str(v.get("status") or "")]
            hay = " ".join(zeile + [str(v.get("datum") or "")]).casefold()
            if all(w in hay for w in suchwoerter):
                item = QTreeWidgetItem(zeile)
                item.setData(0, Qt.UserRole, v)
                item.setData(3,_VORGANG_DATUM_ROLLE,datum)
                item.setData(3,Qt.DisplayRole,QDate.fromString(datum,"dd.MM.yyyy") if sortwert else QDate())
                items.append(item)
                if rid==str(v["id"]):auswahl=item
        self.tree.addTopLevelItems(items)
        self.tree.setSortingEnabled(sorting)
        if auswahl is not None:self.tree.setCurrentItem(auswahl)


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
