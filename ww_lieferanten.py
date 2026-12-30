"""Lieferantenverwaltung (Warenwirtschaft → Tab 'Lieferanten').

Analog zur Kundenverwaltung:
- LieferantenPanel: Liste mit Suche + Rechtsklick, Spaltenwahl
  (Rechtsklick → 'Spalten ein-/ausblenden …', persistiert), Neu/
  Bearbeiten/Löschen.
- LieferantenForm: alle Stammdaten (Name, Adresse, Kontakt, USt-ID,
  Zahlungsbedingungen/Skonto, Lieferkonditionen, Notizen, Status).
- LieferantAuswahlDialog: kompakte Auswahl für Buchungsdialoge
  (Wareneingang, Bestellung).

Ablage: core.storage (lieferanten.json) mit load_/save_lieferanten.
"""
from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
                               QLabel, QLineEdit, QPushButton, QComboBox,
                               QCheckBox, QGroupBox, QTreeWidget,
                               QTreeWidgetItem, QHeaderView,
                               QAbstractItemView, QMessageBox, QDialog,
                               QPlainTextEdit, QSpinBox, QDoubleSpinBox, QSplitter)

from core.storage import (load_lieferanten, load_lieferanten_auswahl, save_lieferanten,
                          next_lieferantennr_in, lieferant_ist_referenz)
from ui.sizing import editable_columns, fit_to_screen

LEERE_FELDER = {
    "name": "", "name2": "", "ansprechpartner": "", "strasse": "", "adresszusatz": "", "plz": "", "ort": "",
    "land": "Deutschland", "telefon": "", "email": "", "web": "",
    "ust_id": "", "zahlungsziel_tage": 14, "skonto_prozent": 0.0,
    "skonto_tage": 0, "lieferkonditionen": "", "notizen": "",
    "status": "Aktiv",
}


def _f(v):
    """Zahl-Text -> float (Komma erlaubt)."""
    try:
        return float(str(v).replace(",", ".").strip() or 0)
    except (TypeError, ValueError):
        return 0.0


def lieferanten_profil_von_app(app):
    picker = getattr(getattr(app, 'tabs', None), 'company_pick', None)
    if picker is not None:
        return picker.currentText().strip()
    return None


def _lieferant_schluessel(record):
    ident = str(record.get("id") or "")
    nr = str(record.get("lieferantennr") or "")
    return ("id", ident) if ident else (("nr", nr) if nr else None)


def _lieferant_finden(rows, key):
    if not key:
        return None
    matches = [r for r in rows if _lieferant_schluessel(r) == tuple(key)]
    return matches[0] if len(matches) == 1 else None


# ---------------------------------------------------------------- Panel
class LieferantenPanel(QWidget):
    """Tab 'Lieferanten' in der Warenwirtschaft."""

    SPALTEN = ["L-Nr.", "Name / Firma", "Ansprechpartner", "Telefon",
               "E-Mail", "PLZ", "Ort", "USt-ID", "Zahlungsziel",
               "Skonto", "Status"]

    def __init__(self, app, *, data_source=None):
        super().__init__()
        self.app = app
        self._data_source = data_source
        self._server_source = data_source is not None
        v = QVBoxLayout(self)
        from ui.tabellen_seitenlayout import tabellen_seitenrand
        tabellen_seitenrand(v)
        self._suchtext = ""
        self._neu_offen = False
        self._loaded_version = None
        self._server_baseline = None

        row = QHBoxLayout()
        row.addWidget(QLabel("Suchen:"))
        self.e_search = QLineEdit()
        self.e_search.setProperty("glasSuchfeld", True)
        self.e_search.setMinimumWidth(110)
        self.e_search.setMaximumWidth(320)
        self.e_search.setPlaceholderText("Name, Ort, USt-ID …")
        self.e_search.textChanged.connect(self._suche_geaendert)
        row.addWidget(self.e_search, 1)
        row.addStretch(1)
        v.addLayout(row)

        self.setProperty("wwsListenSeite", True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.tree = QTreeWidget()
        self.tree.setProperty("wwsListenTabelle", True)
        self.tree.setColumnCount(len(self.SPALTEN))
        self.tree.setHeaderLabels(self.SPALTEN)
        self.tree.setAlternatingRowColors(True)
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tree.setSortingEnabled(True)
        editable_columns(self.tree)
        from ui.responsive_tables import dynamische_spalten
        dynamische_spalten(self.tree)
        self.tree.itemSelectionChanged.connect(self._sel_changed)
        from ui.stammdaten_splitview import DetailEditMode, installiere_detailfenster, splitter_absichern, abschlussleiste
        from ui.responsive_forms import form_scroll
        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(self.tree)
        self.detail = QWidget()
        rechts = QVBoxLayout(self.detail)
        rechts.setContentsMargins(0, 0, 0, 0)
        self.form = LieferantenForm(read_only=self._server_source)
        rechts.addWidget(form_scroll(self.form, rahmen=False, detail=True), 1)
        footer, self.b_speichern, self.b_loeschen = abschlussleiste(
            self.detail, speichern=self._speichern, loeschen=self._loeschen)
        rechts.addLayout(footer)
        splitter.addWidget(self.detail)
        self.splitter = splitter_absichern(splitter)
        self.edit_mode = DetailEditMode(self.form, direkt=True, on_save=self._speichern,
                                        on_cancel=self._sel_changed,
                                        on_editing=self.form._referenz_bearbeitung_aktualisieren)
        self.detail_manager = installiere_detailfenster(
            splitter, self.tree, self.detail, titel="Lieferant bearbeiten",
            edit_mode=self.edit_mode, can_edit=lambda: self._neu_offen or bool(self.tree.selectedItems()),
            leer_klick_geschlossen=self._sel_changed)
        self.detail_manager.set_detail_requested(False)
        v.addWidget(splitter, 1)

        # Rechtsklick: Standardmenü (Kopieren) + Spaltenauswahl
        from ui.context_menu import (attach_standard_context_menu,
                                     attach_keyboard_navigation)
        if not self._server_source:
            from ui.spalten_wahl import installiere_spaltenwahl
            installiere_spaltenwahl(self.tree, "wws.lieferanten")
        attach_standard_context_menu(
            self.tree,
            actions=([("Details anzeigen", self._bearbeiten,
                      lambda: bool(self.tree.selectedItems())),
                      ("Neuer Lieferant …", self._neu,
                       lambda: self._erlaubt("lieferant.neu")),
                      ("Freigabe aufheben",self._loeschen,self.can_revoke_reference)] if self._server_source else [
                ("Bearbeiten …", self._bearbeiten,
                 lambda: bool(self.tree.selectedItems())),
                ("Neuer Lieferant …", self._neu),
                None,
                ("Löschen", self._loeschen,
                 lambda: bool(self.tree.selectedItems())),
            ]))
        attach_keyboard_navigation(self.tree, on_open=self._bearbeiten)

        if self._server_source:
            self.b_speichern.setVisible(not self._data_source.read_only)
            self.b_loeschen.hide()
        self.refresh()

    def _suppliers(self):
        return self._data_source.register_suppliers() if self._server_source else load_lieferanten()

    def set_server_supplier_source(self, source):
        if not self._server_source or source is None:
            raise RuntimeError("Kein Server-Lieferantenbereich")
        if source is not self._data_source:
            self._data_source.clear()
        self._reset_server_view()
        self._data_source = source
        self.b_speichern.setVisible(not source.read_only)
        self.setEnabled(True)
        self.refresh()

    def clear_server_scope(self):
        """Alte Firmenwerte und offene Detailansicht vor Kontextwechsel entfernen."""
        if not self._server_source:
            raise RuntimeError("Kein Server-Lieferantenbereich")
        self._data_source.clear()
        self._reset_server_view()

    def _reset_server_view(self):
        self._neu_offen = False
        self._loaded_version = None
        self._server_baseline = None
        self.edit_mode.reset(bearbeitbar=False)
        if self.detail_manager.dialog is not None:
            self.detail_manager.dialog.reject()
        with QSignalBlocker(self.tree), QSignalBlocker(self.e_search):
            self.tree.clear()
            self.e_search.clear()
        self._suchtext = ""
        self.form.laden(None)
        self.detail_manager.set_detail_requested(False)
        self.setEnabled(False)

    # -------------------------------------------------- Hilfsfunktionen
    def _sel_lieferant(self, quiet=False):
        sel = self.tree.selectedItems()
        if not sel:
            if not quiet:
                QMessageBox.information(self, "Lieferanten",
                                        "Bitte einen Lieferanten auswählen.")
            return None
        key = sel[0].data(0, Qt.UserRole)
        return _lieferant_finden(self._suppliers(), key)

    def _kontakt_datensatz(self):
        sel=self.tree.selectedItems()
        if len(sel) != 1:
            return None
        return _lieferant_finden(self._suppliers(), sel[0].data(0, Qt.UserRole))

    def kontaktieren(self):
        if self._server_source:
            from ui.server_contact_binding import contact
            return contact(self,"suppliers")
        from ui.stammdaten_kontakt import kontaktieren
        return kontaktieren(self,self.app,self._kontakt_datensatz(),"lieferanten")

    def kontaktierbar(self):
        if self._server_source:
            from ui.server_contact_binding import can_contact
            return can_contact(self,"suppliers")
        from ui.stammdaten_kontakt import kontakt_scope
        rec=self._kontakt_datensatz()
        return bool(rec and kontakt_scope(self.app,rec,"lieferanten"))

    def _erlaubt(self, key):
        if self._server_source:
            if self._data_source.read_only:
                return False
            if key == "lieferant.bearbeiten":
                return True
            if key == "lieferant.neu":
                return self.app._shared_can_create_resource("suppliers")
            if key == "lieferant.loeschen":return self.can_revoke_reference()
            return False  # Keine zentralen Lösch- oder Mailfunktionen.
        session = getattr(self.app, "session", None)
        return session is None or session.darf_aktion(key)

    def _suche_geaendert(self, text):
        if not self.edit_mode.pruefe_verlassen(self):
            with QSignalBlocker(self.e_search):
                self.e_search.setText(self._suchtext)
            return
        self._suchtext = text
        self.refresh()

    def _sel_changed(self):
        self._neu_offen = False
        lieferant = self._sel_lieferant(quiet=True)
        self.form.laden(lieferant)
        if self._server_source:
            self._loaded_version = self._data_source.revision(lieferant["lieferantennr"]) if lieferant and not lieferant_ist_referenz(lieferant) else None
            self._server_baseline = self.form._values() if lieferant else None
        self.detail_manager.set_detail_requested(bool(lieferant))
        referenz = bool(lieferant and lieferant_ist_referenz(lieferant))
        if referenz and self._server_source:
            from types import SimpleNamespace
            editable=self._data_source.reference_fields(lieferant)
            if editable:self.form._referenzstand=SimpleNamespace(editable=editable)
        if referenz and not self._server_source and self._erlaubt("lieferant.bearbeiten") and lieferant.get('quelle_bereich') in ('kunden','firmen'):
            from application.lieferanten_referenz_service import stand_erstellen
            from core.record_operations import DatensatzKonflikt
            try:
                self.form._referenzstand = stand_erstellen(lieferant,lieferanten_profil_von_app(self.app),getattr(self.app,'session',None))
            except (ValueError, PermissionError, DatensatzKonflikt):
                pass  # Fehlende/ehemalige/uneindeutige Referenz bleibt lesend.
        erlaubt = bool(lieferant and (not referenz or self.form._referenzstand is not None) and self._erlaubt("lieferant.bearbeiten"))
        self.edit_mode.reset(bearbeitbar=erlaubt)
        self.b_speichern.setEnabled(erlaubt)
        self.b_loeschen.setText("Freigabe aufheben" if referenz else "Löschen")
        self.b_loeschen.setEnabled(erlaubt and self._erlaubt("lieferant.loeschen"))
        if self._server_source:self.b_loeschen.setVisible(self.can_revoke_reference())

    def refresh(self, *_):
        if self.edit_mode.is_dirty():
            return
        q = self._suchtext.strip().casefold()
        gewaehlt = self._sel_lieferant(quiet=True)
        key = _lieferant_schluessel(gewaehlt or {})
        blocker = QSignalBlocker(self.tree)
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        for l in self._suppliers():
            hay = " ".join(str(l.get(k, "")) for k in
                           ("name", "ort", "ust_id", "lieferantennr",
                            "ansprechpartner")).lower()
            if q and q not in hay:
                continue
            node = QTreeWidgetItem([
                *[str(l.get(k) or "") for k in (
                    "lieferantennr", "name", "ansprechpartner", "telefon",
                    "email", "plz", "ort", "ust_id")],
                ("—" if self._server_source and lieferant_ist_referenz(l) else f"{_f(l.get('zahlungsziel_tage')):g} Tage"),
                ("—" if self._server_source and lieferant_ist_referenz(l) else f"{_f(l.get('skonto_prozent')):.2f} %".replace(".", ",")),
                str(l.get("status") or "Aktiv")])
            if str(l.get("status", "Aktiv")).lower() != "aktiv":
                node.setForeground(10, Qt.gray)
            node.setData(0, Qt.UserRole, _lieferant_schluessel(l))
            self.tree.addTopLevelItem(node)
            if key and _lieferant_schluessel(l) == key:
                self.tree.setCurrentItem(node)
        self.tree.setSortingEnabled(True)
        del blocker
        if not self._neu_offen:
            self._sel_changed()

    # -------------------------------------------------- Aktionen
    def _neu(self):
        if not self._erlaubt("lieferant.neu") or not self.edit_mode.pruefe_verlassen(self):
            return
        self.tree.clearSelection()
        self._neu_offen = True
        self._loaded_version = None
        self._server_baseline = None
        self.form.laden(None)
        self.edit_mode.reset()
        self.b_loeschen.setText("Löschen")
        self.b_speichern.setEnabled(True)
        self.b_loeschen.setEnabled(False)
        self.detail_manager.set_detail_requested(True)
        self.detail_manager.oeffnen()
        self.form.e_name.setFocus()

    def _bearbeiten(self):
        if self.tree.selectedItems():
            return self.detail_manager.oeffnen()

    def _ursprung_aktualisieren(self, stand):
        """Aktiven Quellcache nach bestaetigtem atomarem Speichern erneuern.

        Ungespeicherte offene Formulare werden nicht ersetzt; deren eigene
        Revisionspruefung entdeckt den Konflikt beim naechsten Speichern.
        """
        if stand is None:return
        if stand.bereich=='kunden':
            view=getattr(self.app,'kunden_tab',None)
            if view is not None and not view.detail_edit_mode.is_dirty():
                view.refresh()
                if view._original_nr==stand.key and view.tree.selectedItems():view.load_selected()
        elif stand.bereich=='firmen':
            from repositories.firmen_repository import FirmenRepository
            row,revision=FirmenRepository().hole(stand.key)
            view=getattr(getattr(self.app,'settings_tab',None),'firma',None)
            if row is not None and view is not None:
                if view._aktiver_name==stand.key:view._setze_aktive_firma(stand.key,row)
                if view._geladenes_profil==stand.key and not view.detail_edit_mode.is_dirty():view._formular_laden(row,revision)
                view.refresh_profile_list(sync_app=False)
            refresh=getattr(self.app,'_firmenprofile_aktualisieren',None)
            if callable(refresh):refresh()

    def _speichern(self):
        if self._server_source:
            if lieferant_ist_referenz(self.form._alt or {}):
                old=self.form._alt;editable=self._data_source.reference_fields(old)
                if not editable or not self.edit_mode.editing:return False
                changes={k:v for k,v in self.form._values().items() if k in editable and self._server_baseline.get(k)!=v}
                if not changes:return False
                callback=getattr(self.app,"_save_shared_supplier_reference",None)
                return callback(old,changes,revoke=False) if callable(callback) else False
            if self._data_source.read_only or not self.app._shared_can_save_resource("suppliers"):
                return False
            old = self.form._alt
            if not self._neu_offen and not old:
                return False
            values = self.form._values()
            # Unveränderte Felder nicht durch GUI-Defaults, Rundungen oder
            # fehlende optionale Werte ersetzen (Server-API ist Full Replace).
            if not self._neu_offen:
                if self._server_baseline is None:
                    return False
                values = {k:v for k,v in values.items() if self._server_baseline[k] != v}
                if not values:
                    return False
            return self.app._save_shared_supplier(values, None if self._neu_offen else old["lieferantennr"],
                                                   self._loaded_version)
        if not self._erlaubt("lieferant.neu" if self._neu_offen else "lieferant.bearbeiten"):
            return False
        if not self._neu_offen and not self._sel_lieferant(quiet=True):
            return False
        if lieferant_ist_referenz(self.form._alt or {}):
            if not self.form._speichern_referenz(profil=lieferanten_profil_von_app(self.app),session=getattr(self.app,'session',None)):
                return False
            self._ursprung_aktualisieren(self.form._referenzstand)
        elif not self.form._speichern():
            return False
        key = self.form._gespeicherter_schluessel
        if self._neu_offen:
            self._suchtext = ""
            with QSignalBlocker(self.e_search):
                self.e_search.clear()
        self._neu_offen = False
        self.edit_mode.reset()
        self.refresh()
        for i in range(self.tree.topLevelItemCount()):
            zeile = self.tree.topLevelItem(i)
            if tuple(zeile.data(0, Qt.UserRole) or ()) == tuple(key or ()):
                self.tree.setCurrentItem(zeile)
                break
        return True

    def acknowledge_server_save(self, number):
        """Erst nach bestätigtem HTTP-Write und empfangenem Snapshot aufrufen."""
        if not self._server_source:
            raise RuntimeError("Kein Server-Lieferantenbereich")
        if self._neu_offen:
            self._suchtext = ""
            with QSignalBlocker(self.e_search):
                self.e_search.clear()
        self._neu_offen = False
        self.edit_mode.reset(bearbeitbar=False)
        self.refresh()
        for i in range(self.tree.topLevelItemCount()):
            node = self.tree.topLevelItem(i)
            if node.text(0) == number:
                self.tree.setCurrentItem(node)
                self._sel_changed()
                break

    def can_revoke_reference(self):
        if not self._server_source:return False
        selected=self._sel_lieferant(quiet=True)
        return bool(selected and self._data_source.reference_fields(selected))

    def _loeschen(self):
        if self._server_source:
            if not self.can_revoke_reference() or not self.edit_mode.pruefe_verlassen(self):return False
            record=self._sel_lieferant(quiet=True)
            source=self._data_source
            if QMessageBox.question(self,"Freigabe aufheben",
                       f"Lieferantenfreigabe für '{record['name']}' aufheben? Die ursprünglichen Stammdaten bleiben erhalten.",
                       QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return False
            if source is not self._data_source or record!=self._sel_lieferant(quiet=True) or not source.reference_fields(record):return False
            callback=getattr(self.app,"_save_shared_supplier_reference",None)
            return callback(record,{},revoke=True) if callable(callback) else False
        if not self.edit_mode.pruefe_verlassen(self):
            return
        l = self._sel_lieferant()
        if not l or not self._erlaubt("lieferant.loeschen"):
            return False
        if lieferant_ist_referenz(l):
            if self.form._referenzstand is None or _lieferant_schluessel(l)!=_lieferant_schluessel(self.form._alt or {}):
                return False
            if QMessageBox.question(self,"Freigabe aufheben",
                f"Lieferantenfreigabe für '{l.get('name')}' aufheben? Der ursprüngliche Kunden- bzw. Firmendatensatz und seine Angaben bleiben erhalten.") != QMessageBox.Yes:
                return False
            from application.lieferanten_referenz_service import aendern
            from core.record_operations import DatensatzKonflikt
            try:
                aendern(self.form._alt,self.form._referenzstand,{},profil=lieferanten_profil_von_app(self.app),session=getattr(self.app,'session',None),entfernen=True)
                self._ursprung_aktualisieren(self.form._referenzstand)
            except (ValueError, PermissionError, DatensatzKonflikt) as exc:
                QMessageBox.warning(self,"Lieferant",str(exc));return False
            self.edit_mode.reset()
            self.refresh()
            return True
        if QMessageBox.question(
                self, "Löschen",
                f"Lieferant '{l.get('name')}' löschen?") != QMessageBox.Yes:
            return
        from core.storage import transaction
        with transaction():
            alle = load_lieferanten()
            aktuell = _lieferant_finden(alle, _lieferant_schluessel(l))
            if aktuell is None or aktuell != l or lieferant_ist_referenz(aktuell):
                QMessageBox.warning(self, "Lieferant", "Datensatz wurde geändert. Bitte neu auswählen.")
                return
            save_lieferanten([x for x in alle if x is not aktuell])
        self.refresh()


# ---------------------------------------------------------------- Dialog
class LieferantenForm(QWidget):
    """Stammdaten-Dialog (neu/bearbeiten)."""

    def __init__(self, parent=None, lieferant=None, *, read_only=False):
        super().__init__(parent)
        self._read_only_source = read_only
        self._alt = lieferant
        self._referenzstand = None
        self._referenz_baseline = None
        v = QVBoxLayout(self)
        gb = QGroupBox("Stammdaten")
        f = QFormLayout(gb)
        self._master_form=f
        f.setHorizontalSpacing(12)
        from ui.responsive_forms import DETAIL_FELDABSTAND, detail_gruppentrenner
        f.setVerticalSpacing(DETAIL_FELDABSTAND)
        f.setRowWrapPolicy(QFormLayout.WrapLongRows)

        self.e_name = QLineEdit((lieferant or {}).get("name", ""))
        self.e_name2 = QLineEdit((lieferant or {}).get("name2", ""))
        self.e_ansprech = QLineEdit((lieferant or {}).get("ansprechpartner", ""))
        f.addRow("Name / Firma:*", self.e_name)
        f.addRow("Namenszusatz:", self.e_name2)
        f.setRowVisible(self.e_name2, not read_only)
        f.addRow("Ansprechpartner:", self.e_ansprech)
        self.e_strasse = QLineEdit((lieferant or {}).get("strasse", ""))
        f.addRow("Straße:", self.e_strasse)
        self.e_adresszusatz = QLineEdit((lieferant or {}).get("adresszusatz", ""))
        f.addRow("Adresszusatz:", self.e_adresszusatz)
        f.setRowVisible(self.e_adresszusatz, not read_only)
        prow = QHBoxLayout()
        prow.setSpacing(8)
        self.e_plz = QLineEdit((lieferant or {}).get("plz", ""))
        self.e_plz.setFixedWidth(90)
        self.e_ort = QLineEdit((lieferant or {}).get("ort", ""))
        prow.addWidget(self.e_plz)
        prow.addWidget(self.e_ort, 1)
        f.addRow("PLZ / Ort:", prow)
        self.e_land = QLineEdit((lieferant or {}).get("land", "Deutschland"))
        f.addRow("Land:", self.e_land)
        detail_gruppentrenner(f)
        self.e_telefon = QLineEdit((lieferant or {}).get("telefon", ""))
        self.e_email = QLineEdit((lieferant or {}).get("email", ""))
        f.addRow("Telefon:", self.e_telefon)
        f.addRow("E-Mail:", self.e_email)
        self.e_web = QLineEdit((lieferant or {}).get("web", ""))
        f.addRow("Web:", self.e_web)
        self.e_ust = QLineEdit((lieferant or {}).get("ust_id", ""))
        self.e_ust.setPlaceholderText("DE123456789")
        f.addRow("USt-ID:", self.e_ust)
        v.addWidget(gb)

        gb2 = QGroupBox("Zahlungs- & Lieferkonditionen")
        f2 = QFormLayout(gb2)
        f2.setHorizontalSpacing(12)
        f2.setVerticalSpacing(DETAIL_FELDABSTAND)
        f2.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.sp_ziel = QSpinBox()
        self.sp_ziel.setRange(0, 180)
        self.sp_ziel.setSuffix(" Tage")
        self.sp_ziel.setValue(int((lieferant or {}).get("zahlungsziel_tage", 14)))
        self.d_skonto = QDoubleSpinBox()
        self.d_skonto.setRange(0, 30)
        self.d_skonto.setDecimals(2)
        self.d_skonto.setSuffix(" %")
        self.d_skonto.setValue(_f((lieferant or {}).get("skonto_prozent")))
        self.sp_skonto_tage = QSpinBox()
        self.sp_skonto_tage.setRange(0, 180)
        self.sp_skonto_tage.setSuffix(" Tage")
        self.sp_skonto_tage.setValue(
            int((lieferant or {}).get("skonto_tage", 0)))
        f2.addRow("Zahlungsziel:", self.sp_ziel)
        f2.addRow("Skonto:", self.d_skonto)
        f2.addRow("Skontofrist:", self.sp_skonto_tage)
        self.e_konditionen = QLineEdit((lieferant or {}).get("lieferkonditionen", ""))
        self.e_konditionen.setPlaceholderText(
            "z. B. frei Haus, Mindestbestellwert 100 €, Lieferzeit 3 Tage")
        f2.addRow("Lieferkonditionen:", self.e_konditionen)
        self.t_notizen = QPlainTextEdit((lieferant or {}).get("notizen", ""))
        self.t_notizen.setFixedHeight(64)
        f2.addRow("Notizen:", self.t_notizen)
        self.cb_status = QComboBox()
        self.cb_status.addItems(["Aktiv", "Inaktiv"])
        self.cb_status.setCurrentText(
            (lieferant or {}).get("status", "Aktiv"))
        detail_gruppentrenner(f2)
        f2.addRow("Status:", self.cb_status)
        v.addWidget(gb2)
        if self._read_only_source:
            self.sp_ziel.setRange(0, 3650)
            self.sp_skonto_tage.setRange(0, 3650)
            self.d_skonto.setRange(0, 100)
            self.laden(lieferant)

    def laden(self, lieferant):
        self._alt = lieferant
        self._referenzstand = None
        self._referenz_baseline = None
        d = {**LEERE_FELDER, **(lieferant or {})}
        if self._read_only_source:
            visible=lieferant_ist_referenz(lieferant or {})
            self._master_form.setRowVisible(self.e_name2,visible)
            self._master_form.setRowVisible(self.e_adresszusatz,visible)
        for feld, key in ((self.e_name, "name"), (self.e_name2,"name2"), (self.e_ansprech, "ansprechpartner"), (self.e_adresszusatz,"adresszusatz"),
                          (self.e_strasse, "strasse"), (self.e_plz, "plz"),
                          (self.e_ort, "ort"), (self.e_land, "land"),
                          (self.e_telefon, "telefon"), (self.e_email, "email"),
                          (self.e_web, "web"), (self.e_ust, "ust_id"),
                          (self.e_konditionen, "lieferkonditionen")):
            feld.setText(str(d[key] or ""))
        self.sp_ziel.setValue(int(_f(d["zahlungsziel_tage"])))
        self.d_skonto.setValue(_f(d["skonto_prozent"]))
        self.sp_skonto_tage.setValue(int(_f(d["skonto_tage"])))
        self.t_notizen.setPlainText(str(d["notizen"] or ""))
        status = str(d["status"] or "Aktiv")
        if self._read_only_source:
            with QSignalBlocker(self.cb_status):
                self.cb_status.clear()
                self.cb_status.addItems(["Aktiv", "Inaktiv"])
                if status not in ("Aktiv", "Inaktiv"):
                    self.cb_status.addItem(status)
        self.cb_status.setCurrentText(status)
        self._referenz_baseline = self._values()

    def _felder(self):
        return {'name':self.e_name,'name2':self.e_name2,'ansprechpartner':self.e_ansprech,
                'strasse':self.e_strasse,'adresszusatz':self.e_adresszusatz,'plz':self.e_plz,'ort':self.e_ort,'land':self.e_land,
                'telefon':self.e_telefon,'email':self.e_email,'web':self.e_web,'ust_id':self.e_ust,
                'zahlungsziel_tage':self.sp_ziel,'skonto_prozent':self.d_skonto,'skonto_tage':self.sp_skonto_tage,
                'lieferkonditionen':self.e_konditionen,'notizen':self.t_notizen,'status':self.cb_status}

    def _referenz_bearbeitung_aktualisieren(self, editing):
        if not lieferant_ist_referenz(self._alt or {}):
            for widget in self._felder().values():widget.setToolTip('')
            return
        editable = self._referenzstand.editable if self._referenzstand else frozenset()
        for name, widget in self._felder().items():
            if name not in editable:
                widget.setEnabled(False)
                widget.setToolTip('Dieses Feld kann nicht eindeutig in den Ursprung zurückgeschrieben werden. Bitte im Ursprungsbereich bearbeiten.')
            else:
                widget.setToolTip('Wird im ursprünglichen Kunden- bzw. Firmendatensatz gespeichert.')

    def _speichern_referenz(self, *, profil=None, session=None):
        if self._read_only_source or self._referenzstand is None:
            return False
        from application.lieferanten_referenz_service import aendern
        from core.record_operations import DatensatzKonflikt
        changes = {key:value for key,value in self._values().items() if self._referenz_baseline.get(key)!=value}
        try:
            if not aendern(self._alt,self._referenzstand,changes,profil=profil,session=session):return False
        except (ValueError,PermissionError,DatensatzKonflikt) as exc:
            QMessageBox.warning(self,"Lieferant",str(exc));return False
        self._gespeicherter_schluessel=_lieferant_schluessel(self._alt)
        self._nr=self._alt.get('lieferantennr')
        return True

    def _speichern(self):
        if self._read_only_source:
            return False
        if lieferant_ist_referenz(self._alt or {}):
            return False
        name = self.e_name.text().strip()
        if not name:
            QMessageBox.information(self, "Lieferant", "Bitte einen Namen eingeben.")
            return False
        daten = self._values()
        from core.storage import transaction
        with transaction():
            alle = load_lieferanten()
            if self._alt:
                rec = _lieferant_finden(alle, _lieferant_schluessel(self._alt))
                if rec is None or rec != self._alt or lieferant_ist_referenz(rec):
                    QMessageBox.warning(self, "Lieferant",
                                        "Datensatz nicht mehr gefunden.")
                    return False
                rec.update(daten)
                nr = rec.get("lieferantennr")
                key = _lieferant_schluessel(rec)
            else:
                nr = next_lieferantennr_in(alle)
                import uuid
                daten.update({"id": uuid.uuid4().hex, "lieferantennr": nr})
                alle.append(daten)
                key = _lieferant_schluessel(daten)
            save_lieferanten(alle)
        self._gespeicherter_schluessel = key
        self._nr = nr
        return True

    def _values(self):
        return {
            "name": self.e_name.text().strip(),
            **({"name2":self.e_name2.text().strip(),"adresszusatz":self.e_adresszusatz.text().strip()} if not self._read_only_source or lieferant_ist_referenz(self._alt or {}) else {}),
            "ansprechpartner": self.e_ansprech.text().strip(),
            "strasse": self.e_strasse.text().strip(),
            "plz": self.e_plz.text().strip(),
            "ort": self.e_ort.text().strip(),
            "land": self.e_land.text().strip(),
            "telefon": self.e_telefon.text().strip(),
            "email": self.e_email.text().strip(),
            "web": self.e_web.text().strip(),
            "ust_id": self.e_ust.text().strip(),
            "zahlungsziel_tage": self.sp_ziel.value(),
            "skonto_prozent": self.d_skonto.value(),
            "skonto_tage": self.sp_skonto_tage.value(),
            "lieferkonditionen": self.e_konditionen.text().strip(),
            "notizen": self.t_notizen.toPlainText().strip(),
            "status": self.cb_status.currentText(),
        }


# ---------------------------------------------------------------- Auswahl
class LieferantAuswahlDialog(QDialog):
    """Lieferanten-Auswahl (für Wareneingang/Bestellung)."""

    def __init__(self, parent=None, vorwahl="", *, server_records=None, records=None, profil=None):
        super().__init__(parent)
        if records is not None and server_records is not None:
            raise ValueError('Nur eine Lieferantenquelle zulässig.')
        self._server_records=server_records
        self._records=tuple(dict(r) for r in records) if records is not None else None
        self._profil=profil
        self.setWindowTitle("Lieferant auswählen")
        fit_to_screen(self, 520, 460, min_w=460, min_h=380)
        self.gewaehlt = None
        v = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(QLabel("Suchen:"))
        self.e_search = QLineEdit()
        self.e_search.textChanged.connect(self._filter)
        row.addWidget(self.e_search, 1)
        v.addLayout(row)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(5)
        self.tree.setHeaderLabels(["L-Nr.", "Name / Firma", "Ort",
                                   "Telefon", "Zahlungsziel"])
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tree.itemDoubleClicked.connect(lambda *_: self._ok())
        v.addWidget(self.tree, 1)

        brow = QHBoxLayout()
        brow.addStretch()
        abbr = QPushButton("Abbrechen")
        abbr.setProperty("class", "secondary")
        abbr.clicked.connect(self.reject)
        ok = QPushButton("Übernehmen")
        ok.clicked.connect(self._ok)
        brow.addWidget(abbr)
        brow.addWidget(ok)
        v.addLayout(brow)

        self._fuellen()
        if vorwahl:
            self.e_search.setText(vorwahl)

    def _auswahl_records(self):
        if self._server_records is not None:
            return list(self._server_records.values())
        if self._records is not None:
            return list(self._records)
        return load_lieferanten_auswahl(self._profil)

    def _fuellen(self):
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        for l in self._auswahl_records():
            if l.get("archiviert") or str(l.get("status", "Aktiv")).lower() != "aktiv":
                continue
            item = QTreeWidgetItem([
                str(l.get("lieferantennr") or ""), str(l.get("name") or ""),
                str(l.get("ort") or ""), str(l.get("telefon") or ""),
                f"{_f(l.get('zahlungsziel_tage')):g} Tage"])
            item.setData(0, Qt.UserRole, l["id"] if self._server_records is not None else _lieferant_schluessel(l))
            quelle = ('Kunde (freigegeben)' if l.get('quelle_bereich') == 'kunden'
                      else 'Unternehmen (freigegeben)' if l.get('quelle_firma')
                      else 'Lieferant')
            item.setToolTip(1, quelle)
            self.tree.addTopLevelItem(item)
        self.tree.setSortingEnabled(True)

    def _filter(self, text):
        text = (text or "").strip().lower()
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            hay = " ".join(it.text(c) for c in range(3)).lower()
            it.setHidden(bool(text) and text not in hay)

    def _ok(self):
        sel = self.tree.selectedItems()
        if not sel:
            return QMessageBox.information(self, "Lieferant",
                                           "Bitte einen Lieferanten wählen.")
        self.gewaehlt = self._server_records.get(sel[0].data(0,Qt.UserRole)) if self._server_records is not None else _lieferant_finden(self._auswahl_records(), sel[0].data(0, Qt.UserRole))
        if self.gewaehlt is None or self.gewaehlt.get("archiviert") or str(self.gewaehlt.get("status", "Aktiv")).lower() != "aktiv":
            self.gewaehlt = None
            return QMessageBox.warning(self, "Lieferant", "Lieferant ist nicht mehr verfügbar.")
        self.accept()
