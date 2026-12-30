"""Firmenprofile mit Liste, Detailregistern und separater aktiver Firma."""
import os

from PySide6.QtCore import Qt, QSize, QSignalBlocker, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
    QLabel, QLineEdit, QPlainTextEdit, QPushButton, QCheckBox, QGroupBox,
    QTableWidget, QTableWidgetItem, QHeaderView, QMessageBox, QFileDialog,
    QAbstractItemView,
    QSplitter, QTreeWidget, QTreeWidgetItem, QTabWidget, QComboBox, QToolButton)

def load_profiles(*args, **kwargs):
    from core import storage
    return storage.load_profiles(*args, **kwargs)


def load_last_profile_name(*args, **kwargs):
    from core import storage
    return storage.load_last_profile_name(*args, **kwargs)


def save_last_profile_name(*args, **kwargs):
    from core import storage
    return storage.save_last_profile_name(*args, **kwargs)
from core.firmen_snapshot import company_data_to_storage, storage_to_company_data
from core.record_operations import DatensatzKonflikt
from application.firmen_service import FirmenService
from repositories.firmen_repository import FirmenRepository
from ui.responsive_forms import form_scroll
from ui.stammdaten_splitview import (DetailEditMode, abschlussleiste,
    installiere_detailfenster, splitter_absichern)
from ui.tab_style import RIBBON_TABS_QSS
from ui.tabellen_seitenlayout import tabellen_seitenrand


def _formularaktion(beschriftung, pfad, farbe, slot):
    """Eindeutige kleine Aktion im zugehörigen Formularblock."""
    from ui.shell import svg_icon

    knopf = QToolButton()
    knopf.setAccessibleName(beschriftung)
    knopf.setToolTip(beschriftung)
    knopf.setIcon(svg_icon(pfad, farbe, 16))
    knopf.setIconSize(QSize(16, 16))
    knopf.setFixedSize(30, 30)
    knopf.setStyleSheet("QToolButton { padding: 2px; }")
    knopf.clicked.connect(slot)
    return knopf


class FirmaTab(QWidget):
    def __init__(self, app, *, data_source=None):
        super().__init__()
        self._no_outer_scroll = True
        self.app = app
        self._data_source = data_source
        self._server_source = data_source is not None
        self.repo = None if self._server_source else FirmenRepository()
        self._loading = False
        self._geladenes_profil = None
        self._profil_fingerprint = None
        self._aktive_firma = None
        self._aktiver_name = ""
        self._logo_pfad = None

        outer = QVBoxLayout(self)
        tabellen_seitenrand(outer, oben=6, unten=6, rahmen=3)
        split = QSplitter(Qt.Horizontal)
        outer.addWidget(split, 1)
        self.splitter = split
        liste = QWidget()
        listen_layout = QVBoxLayout(liste)
        listen_layout.setContentsMargins(0, 0, 0, 0)
        listen_layout.setSpacing(6)
        self.suche = QLineEdit()
        self.e_search = self.suche
        self.suche.setProperty("glasSuchfeld", True)
        self.suche.setPlaceholderText("Firmenprofile suchen …")
        self.suche.textChanged.connect(self._liste_anzeigen)
        suche_zeile = QHBoxLayout()
        suche_zeile.setContentsMargins(4, 4, 4, 0)
        suche_zeile.addWidget(self.suche)
        listen_layout.addLayout(suche_zeile)
        self.tree = QTreeWidget()
        # Der Splitter ist bereits der Rahmen der gesamten Profilansicht.
        self.tree.setProperty("joinedPane", "left")
        self.tree.setHeaderLabels(["Profil", "Unternehmen", "Status"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.tree.itemSelectionChanged.connect(self._auswahl_geaendert)
        listen_layout.addWidget(self.tree, 1)
        self.b_neu = QPushButton("Neu")
        self.b_neu.clicked.connect(self.new_profile)
        self.b_aktivieren = QPushButton("Unternehmen aktivieren")
        self.b_aktivieren.setProperty("class", "secondary")
        self.b_aktivieren.clicked.connect(self._auswahl_aktivieren)
        self.b_neu.hide()
        self.b_aktivieren.hide()
        split.addWidget(liste)

        self.detail_host = QWidget()
        details = QVBoxLayout(self.detail_host)
        details.setContentsMargins(8, 0, 8, 0)
        details.setSpacing(6)
        self.detail_tabs = QTabWidget()
        self.detail_tabs.setStyleSheet(RIBBON_TABS_QSS)
        details.addWidget(self.detail_tabs, 1)
        split.addWidget(self.detail_host)

        # ---------------- Firmendaten ----------------
        gb2 = QGroupBox("Firmendaten")
        form = QFormLayout(gb2)
        form.setFormAlignment(Qt.AlignTop | Qt.AlignLeft)
        form.setContentsMargins(7, 7, 7, 7)
        form.setHorizontalSpacing(10)
        from ui.responsive_forms import DETAIL_FELDABSTAND
        form.setVerticalSpacing(DETAIL_FELDABSTAND)
        app.e_firma = QLineEdit("Meine Firma GmbH")
        app.t_adresse = QPlainTextEdit("Musterstraße 1\n41812 Erkelenz")
        app.t_adresse.setFixedHeight(56)
        app.e_kontakt = QLineEdit("Tel. 02431 123456 – info@meinefirma.de")
        app.e_email_firma = QLineEdit()
        app.e_email_firma.setPlaceholderText("info@unternehmen.de")
        app.e_telefon_firma = QLineEdit()
        app.e_telefon_firma.setPlaceholderText("Telefonnummer")
        app.e_ustid = QLineEdit("USt-IdNr. DE123456789")
        self.e_steuernummer = QLineEdit()
        self.e_steuernummer.setObjectName("firmaSteuernummer")
        self.e_paypal_email = QLineEdit()
        self.e_paypal_email.setPlaceholderText("zahlung@unternehmen.de")
        self.e_paypal_link = QLineEdit()
        self.e_paypal_link.setPlaceholderText("https://paypal.me/Name")
        app.t_footer = QPlainTextEdit("Danke für Ihren Einkauf!")
        app.t_footer.setFixedHeight(50)
        self.cb_lieferant = QCheckBox('Kann auch als Lieferant ausgewählt werden')
        self.cb_lieferant.setObjectName('firmaKannAlsLieferant')
        form.addRow("Firmenname:", app.e_firma)
        form.addRow("Lieferantenfreigabe:", self.cb_lieferant)
        form.addRow("Adresse:", app.t_adresse)
        form.addRow("Kontakt:", app.e_kontakt)
        form.addRow("E-Mail:", app.e_email_firma)
        form.addRow("Telefon:", app.e_telefon_firma)
        form.addRow("USt-IdNr.:", app.e_ustid)
        form.addRow("Steuernummer:", self.e_steuernummer)
        form.addRow("PayPal-E-Mail:",self.e_paypal_email)
        form.addRow("PayPal.Me-Link:",self.e_paypal_link)
        self.e_profil = QLineEdit()
        form.insertRow(0, "Profilname:", self.e_profil)
        self.lbl_logo = QLabel("Kein Logo")
        self.lbl_logo.setAlignment(Qt.AlignCenter)
        self.lbl_logo.setFixedSize(108, 72)
        self.lbl_logo.setMargin(4)
        self.lbl_logo.setStyleSheet("border: 1px solid palette(mid); border-radius: 6px;")
        from ui.bild_aktionen import BildAktionen
        self.logo_aktionen = BildAktionen(self.lbl_logo, self.choose_logo, self.remove_logo, titel="Logo")
        form.addRow("Logo:", self.logo_aktionen)
        form.addRow("Fußzeile:", app.t_footer)
        self.e_name = app.e_firma
        if self._server_source:
            supported=bool(getattr(self._data_source,"supplier_references",False))
            self.cb_lieferant.setToolTip("Zentrale Lieferantenreferenz; Einkaufs- und Kreditorenverknuepfung folgt.")
            for field in ((self.logo_aktionen,self.e_paypal_email,self.e_paypal_link) if supported else (self.cb_lieferant,self.logo_aktionen,self.e_paypal_email,self.e_paypal_link)):
                form.setRowVisible(field, False)
                field.setEnabled(False)
        self.detail_tabs.addTab(form_scroll(gb2, rahmen=False, detail=True), "Stammdaten")

        bank = QWidget()
        bank_layout = QVBoxLayout(bank)
        bank_layout.setContentsMargins(0, 0, 0, 0)
        bank_layout.setSpacing(6)
        self.konten_table = QTableWidget(0, 4)
        # Nur die Tabelle selbst rahmen; die Registerkarte ist kein zweiter Rahmen.
        self.konten_table.setHorizontalHeaderLabels(["Bezeichnung", "IBAN", "BIC", "Bank"])
        self.konten_table.setAccessibleName("Bankkonten des Unternehmens")
        self.konten_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.konten_table.verticalHeader().hide()
        self.konten_table.setCornerButtonEnabled(False)
        header = self.konten_table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setMinimumSectionSize(82)
        header.setSectionResizeMode(QHeaderView.Stretch)
        for spalte in (1, 2):
            header.setSectionResizeMode(spalte, QHeaderView.ResizeToContents)
        self.konten_table.setMinimumHeight(150)
        self.b_konto_neu = _formularaktion(
            "Konto hinzufügen", '<path d="M12 5v14M5 12h14"/>', "#6fbf92",
            lambda: self.konten_table.insertRow(self.konten_table.rowCount()))
        self.b_konto_weg = _formularaktion(
            "Ausgewählte Konten entfernen", '<path d="m6 6 12 12M18 6 6 18"/>',
            "#e08a8a", self._remove_konto_row)
        actions = QHBoxLayout()
        actions.addStretch(1)
        actions.addWidget(self.b_konto_neu)
        actions.addWidget(self.b_konto_weg)
        bank_layout.addLayout(actions)
        bank_layout.addWidget(self.konten_table, 1)
        self.detail_tabs.addTab(bank, "Bankkonten")


        self.eigenschaften = self.mail_panel = None
        if not self._server_source:
            from ui.stammdaten_eigenschaften import EigenschaftenBereich
            self.eigenschaften = EigenschaftenBereich("firmen", self)
            self.eigenschaften.set_modus("erweitert")
            self.detail_tabs.addTab(form_scroll(self.eigenschaften, rahmen=False, detail=True), "Eigenschaften")

            from ui.firmen_mail_panel import FirmenMailPanel
            self.mail_panel = FirmenMailPanel(app, self)
            self.detail_tabs.addTab(self.mail_panel, "Mailkonten")
            self.detail_tabs.currentChanged.connect(lambda i: self.mail_panel.set_company(self._geladenes_profil) if self.detail_tabs.widget(i) is self.mail_panel else None)

        else:
            self.detail_tabs.setTabVisible(1, False)
            self.detail_tabs.widget(1).setEnabled(False)
            from ui.firmen_mail_panel import ServerFirmenMailPanel
            self.mail_panel = ServerFirmenMailPanel(app, self)
            self.detail_tabs.addTab(self.mail_panel, "Mailkonten")
            self.detail_tabs.setTabVisible(self.detail_tabs.indexOf(self.mail_panel), False)
            self.detail_tabs.currentChanged.connect(lambda i: self.mail_panel.set_company(self._geladenes_profil) if self.detail_tabs.widget(i) is self.mail_panel else None)

        footer, self.b_save, self.b_delete = abschlussleiste(
            self.detail_host, speichern=self.save_current_as_profile,
            loeschen=self.delete_selected_profile)
        details.addLayout(footer)
        self.detail_edit_mode = DetailEditMode(
            self.detail_tabs, direkt=True, on_save=self.save_current_as_profile,
            on_cancel=self._entwurf_verwerfen, wertestand=self._wertestand,
            on_editing=self._bearbeitung_anzeigen)
        self.detail_edit_mode.in_tab_leiste(schutz=False)
        splitter_absichern(split)
        split.setSizes([560, 620])
        self.detail_manager = installiere_detailfenster(
            split, self.tree, self.detail_host, titel="Firmenprofil bearbeiten",
            edit_mode=self.detail_edit_mode, can_edit=lambda: bool(self._geladenes_profil)
            or self.detail_edit_mode.editing)

        self._standard_firma = {} if self._server_source else self._form_daten()
        if self._server_source:
            self.b_delete.hide()
            self._profile=[]
            self.clear_server_company_view(clear_source=False)
            self.refresh()
            return
        app._collect_konten = self.aktive_konten
        app._set_konten = self._set_konten
        app.apply_profile_to_form = self.apply_profile_to_form
        app.refresh_profile_list = self.refresh_profile_list
        self.refresh_profile_list(sync_app=False)
        self.detail_edit_mode.reset()
        self.detail_host.hide()
        QTimer.singleShot(0, self._startup_load)

    def _startup_load(self):
        if self._server_source:return
        namen = [p["profil_name"] for p in self._profile]
        name = load_last_profile_name()
        if namen and not self._aktiver_name:
            name = name if name in namen else namen[0]
            save_last_profile_name(name)
            self._load_profile(name)

    def aktive_firmendaten(self):
        return self._aktive_firma or self._standard_firma

    def aktive_konten(self):
        return self.aktive_firmendaten().get("konten") or []

    def _setze_aktive_firma(self, name, profil=None):
        if self._server_source:return False
        self._aktiver_name = name
        self._aktive_firma = storage_to_company_data(profil) if profil else None
        if self._aktive_firma and not self._aktive_firma.get("konten") and self._aktive_firma.get("iban"):
            self._aktive_firma["konten"] = [{"bezeichnung": "Hauptkonto", "iban": profil["iban"],
                                              "bic": profil.get("bic", ""), "bank": ""}]
        self.app.logo_path = (self._aktive_firma or {}).get("logo_path")
        refresh = getattr(self.app, "refresh_zahlung_konten", None)
        if callable(refresh):
            refresh()

    def _load_profile(self, name):
        if self._server_source:return
        """Aktivierung durch die globale Firmenauswahl, getrennt vom Entwurf."""
        profil, version = self.repo.hole(name)
        if profil is None:
            return
        self._setze_aktive_firma(name, profil)
        if not self.detail_edit_mode.is_dirty():
            self._formular_laden(profil, version)
        self._liste_anzeigen()

    def _auswahl_aktivieren(self):
        if self._server_source:return False
        name = self._geladenes_profil
        if name and self.detail_edit_mode.pruefe_verlassen(self):
            shell = self.app.tabs
            if shell.company_pick.currentText() == name:
                self._load_profile(name)
            else:
                shell.company_pick.setCurrentText(name)

    def refresh_profile_list(self, *, sync_app=True):
        if self._server_source:return self.refresh()
        self._profile = load_profiles()
        self._liste_anzeigen()
        aktualisieren = getattr(self.app, "_firmenprofile_aktualisieren", None)
        if sync_app and callable(aktualisieren):
            aktualisieren(self._profile, aktivieren=True)

    def _liste_anzeigen(self, *_):
        q = self.suche.text().strip().casefold()
        with QSignalBlocker(self.tree):
            self.tree.clear()
            for profil in sorted(self._profile, key=lambda p: p["profil_name"].casefold()):
                name = profil["profil_name"]
                firma = profil.get("name") or ""
                if q and q not in f"{name} {firma}".casefold():
                    continue
                item = QTreeWidgetItem([name, firma, "Aktiv" if name == self._aktiver_name else ""])
                self.tree.addTopLevelItem(item)
                if name == self._geladenes_profil:
                    self.tree.setCurrentItem(item)
        self.b_aktivieren.setEnabled(bool(self.tree.selectedItems())
                                      and self._geladenes_profil != self._aktiver_name)

    def _auswahl_geaendert(self):
        if self._server_source:
            self.detail_manager.set_detail_requested(bool(self.tree.selectedItems()))
            return
        item = self.tree.currentItem()
        if item is None or not item.isSelected():
            self.b_aktivieren.setEnabled(False)
            return
        name = item.text(0)
        if name == self._geladenes_profil:
            return
        if not self.detail_edit_mode.pruefe_verlassen(self):
            self._liste_anzeigen()
            return
        profil, version = self.repo.hole(name)
        if profil:
            self._formular_laden(profil, version)
            self._liste_anzeigen()

    def _formular_laden(self, profil, version):
        if self._server_source:return False
        self._loading = True
        try:
            self._geladenes_profil = profil.get("profil_name")
            self._profil_fingerprint = version
            self.e_profil.setText(self._geladenes_profil or "")
            self.apply_profile_to_form(storage_to_company_data(profil))
            self.eigenschaften.laden(profil.get("formular_werte"))
            self.cb_lieferant.setChecked(bool(profil.get("kann_als_lieferant")))
        finally:
            self._loading = False
        self.detail_edit_mode.reset()
        self.mail_panel.set_company(self._geladenes_profil)
        self.detail_host.setVisible(self.detail_manager.dialog is not None or not self.detail_manager.separat())

    def _entwurf_verwerfen(self):
        if self._server_source:return self.refresh()
        profil, version = self.repo.hole(self._geladenes_profil) if self._geladenes_profil else ({}, None)
        self._formular_laden(profil or {}, version)
        if not profil and self.detail_manager.dialog is None:
            self.detail_host.hide()

    def new_profile(self):
        if self._server_source:return False
        if not self.detail_edit_mode.pruefe_verlassen(self):
            return
        self._formular_laden({}, None)
        self._liste_anzeigen()
        self.detail_tabs.setCurrentIndex(0)
        self.detail_edit_mode.set_editing(True)
        if self.detail_manager.separat():
            self.detail_manager.oeffnen(force=True)
        self.e_profil.setFocus()

    def bearbeiten(self):
        if self._server_source:
            if not self._data_source.ready:return False
            if self.detail_manager.separat():return self.detail_manager.oeffnen(force=True)
            self.detail_manager.set_detail_requested(True)
            return True
        if not self._geladenes_profil:
            return
        if self.detail_manager.separat():
            self.detail_manager.oeffnen(force=True)
        else:
            self.detail_edit_mode.set_editing(True)

    def duplizieren(self):
        if self._server_source:return False
        if not self._geladenes_profil or not self.detail_edit_mode.pruefe_verlassen(self):
            return
        self._geladenes_profil = None
        self._profil_fingerprint = None
        self.mail_panel.set_company(None)
        self.e_profil.clear()
        self._liste_anzeigen()
        self.detail_tabs.setCurrentIndex(0)
        self.detail_edit_mode.set_editing(True)
        if self.detail_manager.separat():
            self.detail_manager.oeffnen(force=True)
        self.e_profil.setFocus()

    def _bearbeitung_anzeigen(self, editing):
        if self._server_source:
            writable=bool(editing and self._data_source.ready and not self._data_source.read_only)
            self.e_profil.setReadOnly(True)
            self.e_profil.setEnabled(False)
            self.b_save.setEnabled(writable)
            self.b_save.setVisible(writable)
            self.b_delete.hide()
            self.logo_aktionen.setEnabled(False)
            self.cb_lieferant.setEnabled(writable and bool(getattr(self._data_source,"supplier_references",False)))
            self.konten_table.setEditTriggers(QTableWidget.NoEditTriggers)
            return
        self.e_paypal_email.setReadOnly(not editing)
        self.e_paypal_link.setReadOnly(not editing)
        self.e_profil.setReadOnly(not editing or bool(self._geladenes_profil))
        self.konten_table.setEditTriggers(
            QTableWidget.DoubleClicked | QTableWidget.EditKeyPressed if editing
            else QTableWidget.NoEditTriggers)
        self.b_save.setEnabled(editing)
        session=getattr(self.app,"session",None)
        self.b_delete.setEnabled(bool(self._geladenes_profil) and (session is None or (session.darf("tab_einstellungen") and session.darf("akt_loeschen"))))
        self.mail_panel._buttons()
        self.logo_aktionen.setEnabled(editing)
        self.logo_aktionen.stift.setEnabled(editing)
        self.logo_aktionen.kreuz.setEnabled(editing and bool(self._logo_pfad))
        aktualisieren = getattr(self.app, "_ribbon_buttons_aktualisieren", None)
        if callable(aktualisieren):
            aktualisieren()

    def _form_daten(self):
        app = self.app
        return {"name": app.e_firma.text().strip(),
                "adresse_zeilen": [line for line in app.t_adresse.toPlainText().splitlines() if line.strip()],
                "kontakt": app.e_kontakt.text().strip(), "email": app.e_email_firma.text().strip(),
                "telefon": app.e_telefon_firma.text().strip(), "ustid": app.e_ustid.text().strip(),
                "steuernummer": self.e_steuernummer.text().strip(),
                "paypal_email":self.e_paypal_email.text().strip(), "paypal_link":self.e_paypal_link.text().strip(),
                "konten": self._collect_konten(), "logo_path": self._logo_pfad,
                "footer": app.t_footer.toPlainText().strip()}

    def _wertestand(self):
        if self._server_source:return self._server_values()
        # Vergleich über alle Register, inklusive Logos und Tabellenzellen.
        return (self.e_profil.text(), self._form_daten(), self.cb_lieferant.isChecked(),
                self.eigenschaften.rohwerte())

    def eigenschaften_aktualisieren(self):
        if self._server_source:return False
        self.eigenschaften.aktualisieren()
        self.detail_edit_mode.set_editing(self.detail_edit_mode.editing)

    def save_current_as_profile(self, *, weiter_bearbeiten=False):
        if self._server_source:
            can_save=getattr(self.app,"_shared_can_save_resource",lambda _kind:False)
            if not can_save("company-profile") or self._data_source.read_only:return False
            values=self._server_values()
            if self._profil_fingerprint and self._server_baseline is not None:
                values={k:v for k,v in values.items() if self._server_baseline.get(k)!=v}
                if not values:return False
            return self.app._save_shared_company(values,self._profil_fingerprint)
        from core.paypal_zahlung import validierungsfehler
        fehler=validierungsfehler({"methoden":["PayPal"],"paypal_email":self.e_paypal_email.text().strip(),"paypal_link":self.e_paypal_link.text().strip()})
        if fehler:
            QMessageBox.warning(self,"PayPal",fehler)
            return False
        name = self._geladenes_profil or self.e_profil.text().strip()
        if not name or not self.app.e_firma.text().strip():
            QMessageBox.warning(self, "Firmenprofil", "Bitte Profilname und Unternehmen eingeben.")
            return False
        try:
            profil = FirmenService(self.repo).speichern({
                **company_data_to_storage(self._form_daten()),
                "profil_name": name, "formular_werte": self.eigenschaften.werte(),
                "kann_als_lieferant": self.cb_lieferant.isChecked(),
            }, original_name=self._geladenes_profil, erwartet=self._profil_fingerprint)
        except (DatensatzKonflikt, ValueError, RuntimeError, OSError) as exc:
            QMessageBox.warning(self, "Firmenprofil", str(exc))
            return False
        self._geladenes_profil = name
        self._profil_fingerprint = self.repo.hole(name)[1]
        if not self._aktiver_name or self._aktiver_name == name:
            save_last_profile_name(name)
            self._setze_aktive_firma(name, profil)
        self.refresh_profile_list()
        self.mail_panel.set_company(name)
        if weiter_bearbeiten:
            self.detail_edit_mode.register_aktiviert()
        else:
            self.detail_edit_mode.reset()
        return True

    def delete_selected_profile(self):
        if self._server_source:return False
        session=getattr(self.app,"session",None)
        if session is not None and not (session.darf("tab_einstellungen") and session.darf("akt_loeschen")):
            QMessageBox.information(self,"Firmenprofil löschen","Für das Löschen von Firmenprofilen ist das Löschrecht erforderlich.")
            return False
        name = self._geladenes_profil
        if not name or QMessageBox.question(
                self, "Firmenprofil löschen", f"Profil „{name}“ löschen?") != QMessageBox.Yes:
            return
        try:
            FirmenService(self.repo).loeschen(name, erwartet=self._profil_fingerprint)
        except (DatensatzKonflikt, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "Firmenprofil löschen", str(exc))
            return
        if name == self._aktiver_name:
            self._setze_aktive_firma("")
            save_last_profile_name("")
        self._formular_laden({}, None)
        self.refresh_profile_list()
        if not self._geladenes_profil:
            self.detail_host.hide()

    def apply_profile_to_form(self, company):
        if self._server_source:
            from application.company_data_source import FIELDS
            company={k:v for k,v in company.items() if k in FIELDS}
        app = self.app
        app.e_firma.setText(company.get("name", ""))
        app.t_adresse.setPlainText("\n".join(company.get("adresse_zeilen") or []))
        for feld, key in ((app.e_kontakt, "kontakt"), (app.e_email_firma, "email"),
                          (app.e_telefon_firma, "telefon"), (app.e_ustid, "ustid")):
            feld.setText(company.get(key) or "")
        custom = company.get("formular_werte") or {}
        self.e_steuernummer.setText(company.get("steuernummer") or custom.get("steuernummer") or "")
        self.e_paypal_email.setText(company.get("paypal_email") or "")
        self.e_paypal_link.setText(company.get("paypal_link") or "")
        footer = company.get("footer")
        if not isinstance(footer, str) and self._server_source:
            footer = ""
        if not isinstance(footer, str):
            footer = "Danke für Ihren Einkauf!" if company.get("name") else ""
        app.t_footer.setPlainText(footer)
        konten = company.get("konten") or []
        if not konten and company.get("iban"):
            konten = [{"bezeichnung": "Hauptkonto", "iban": company["iban"],
                       "bic": company.get("bic", ""), "bank": ""}]
        self._set_konten(konten)
        self._logo_pfad = company.get("logo_path")
        self._logo_anzeigen()

    def _logo_anzeigen(self):
        pix = QPixmap(self._logo_pfad) if self._logo_pfad else QPixmap()
        if pix.isNull():
            self.lbl_logo.setText("Kein Logo")
        else:
            inset = 2 * self.lbl_logo.margin()
            innen = self.lbl_logo.contentsRect().size() - QSize(inset, inset)
            self.lbl_logo.setPixmap(pix.scaled(innen, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.logo_aktionen.kreuz.setEnabled(bool(self._logo_pfad))

    def choose_logo(self):
        if self._server_source:return False
        path, _ = QFileDialog.getOpenFileName(
            self, "Logo auswählen", "", "Bilder (*.png *.jpg *.jpeg *.bmp *.gif);;Alle Dateien (*)")
        if path:
            self._logo_pfad = path
            self._logo_anzeigen()
    
    def remove_logo(self):
        if self._server_source:return False
        self._logo_pfad = None
        self._logo_anzeigen()

    def _remove_konto_row(self):
        if self._server_source:return False
        for row in sorted({i.row() for i in self.konten_table.selectedIndexes()}, reverse=True):
            self.konten_table.removeRow(row)

    def _collect_konten(self):
        konten = []
        for r in range(self.konten_table.rowCount()):
            def cell(c):
                it = self.konten_table.item(r, c)
                return it.text().strip() if it else ""
            k = {"bezeichnung": cell(0), "iban": cell(1),
                 "bic": cell(2), "bank": cell(3)}
            if k["iban"] or k["bezeichnung"]:
                konten.append(k)
        return konten

    def _set_konten(self, konten):
        self.konten_table.blockSignals(True)
        self.konten_table.setRowCount(0)
        for k in konten or []:
            r = self.konten_table.rowCount()
            self.konten_table.insertRow(r)
            for c, key in enumerate(("bezeichnung", "iban", "bic", "bank")):
                self.konten_table.setItem(
                    r, c, QTableWidgetItem(k.get(key, "")))
        self.konten_table.blockSignals(False)

    def _server_values(self):
        from application.company_data_source import FIELDS
        values={k:v for k,v in self._form_daten().items() if k in FIELDS}
        if getattr(self._data_source,"supplier_references",False):values["kann_als_lieferant"]=self.cb_lieferant.isChecked()
        return values

    def clear_server_company_view(self, *, clear_source=True):
        if not self._server_source:return
        if clear_source:self._data_source.clear()
        if self.mail_panel is not None:
            self.mail_panel.invalidate()
            self.detail_tabs.setTabVisible(self.detail_tabs.indexOf(self.mail_panel),False)
        self.detail_edit_mode.set_editing(False)
        if self.detail_manager.dialog is not None:self.detail_manager.dialog.reject()
        self.detail_manager.set_detail_requested(False)
        with QSignalBlocker(self.tree),QSignalBlocker(self.suche):
            self.tree.clear();self.suche.clear()
        self._profile=[]
        self._geladenes_profil=self._profil_fingerprint=None
        self._aktiver_name=""
        self._aktive_firma=None
        self._server_baseline=None
        self.e_profil.clear();self.apply_profile_to_form({});self.cb_lieferant.setChecked(False)
        self.detail_edit_mode.reset(bearbeitbar=False)
        self.setEnabled(False)

    def set_server_company_source(self,source):
        if not self._server_source or source is None:raise ValueError("Keine Server-Firmenansicht.")
        self.clear_server_company_view(clear_source=source is not self._data_source)
        self._data_source=source
        self.refresh()

    def refresh(self,*_):
        if not self._server_source:return self.refresh_profile_list()
        row=self._data_source.record()
        if row is None:
            self.clear_server_company_view(clear_source=False)
            return
        self._geladenes_profil=self._aktiver_name=row["profile_name"]
        self._profil_fingerprint=row["revision"]
        self._aktive_firma=row["data"] or None
        self._profile=[{"profil_name":row["profile_name"],**row["data"]}]
        self.e_profil.setText(self._geladenes_profil)
        self.apply_profile_to_form(row["data"])
        self.cb_lieferant.setChecked(row["data"].get("kann_als_lieferant") is True)
        self._server_baseline=self._server_values()
        self._liste_anzeigen()
        self.setEnabled(True)
        self.detail_edit_mode.reset(bearbeitbar=not self._data_source.read_only)
        self.detail_manager.set_detail_requested(True)
        if self.mail_panel is not None:
            visible=self.mail_panel._session() is not None
            self.detail_tabs.setTabVisible(self.detail_tabs.indexOf(self.mail_panel),visible)
            if visible and self.detail_tabs.currentWidget() is self.mail_panel:
                self.mail_panel.set_company(self._geladenes_profil)
