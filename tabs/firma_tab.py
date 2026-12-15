"""Firmenprofile mit Liste, Detailregistern und separater aktiver Firma."""
import os

from PySide6.QtCore import Qt, QSignalBlocker, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
    QLabel, QLineEdit, QPlainTextEdit, QPushButton, QCheckBox, QGroupBox,
    QTableWidget, QTableWidgetItem, QHeaderView, QMessageBox, QFileDialog,
    QSplitter, QTreeWidget, QTreeWidgetItem, QTabWidget, QComboBox)

from core.storage import load_profiles, load_last_profile_name, save_last_profile_name
from core.firmen_snapshot import company_data_to_storage, storage_to_company_data
from core.record_operations import DatensatzKonflikt
from application.firmen_service import FirmenService
from repositories.firmen_repository import FirmenRepository
from ui.responsive_forms import form_scroll
from ui.stammdaten_splitview import (DetailEditMode, abschlussleiste,
    installiere_detailfenster, splitter_absichern)
from ui.tab_style import RIBBON_TABS_QSS


class FirmaTab(QWidget):
    def __init__(self, app):
        super().__init__()
        self._no_outer_scroll = True
        self.app = app
        self.repo = FirmenRepository()
        self._loading = False
        self._geladenes_profil = None
        self._profil_fingerprint = None
        self._aktive_firma = None
        self._aktiver_name = ""
        self._logo_pfad = None

        outer = QVBoxLayout(self)
        split = QSplitter(Qt.Horizontal)
        outer.addWidget(split, 1)
        self.splitter = split
        liste = QWidget()
        listen_layout = QVBoxLayout(liste)
        listen_layout.setContentsMargins(0, 0, 6, 0)
        self.suche = QLineEdit()
        self.suche.setPlaceholderText("Firmenprofile suchen …")
        self.suche.textChanged.connect(self._liste_anzeigen)
        listen_layout.addWidget(self.suche)
        self.tree = QTreeWidget()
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
        details.setContentsMargins(6, 0, 0, 0)
        self.detail_tabs = QTabWidget()
        self.detail_tabs.setStyleSheet(RIBBON_TABS_QSS)
        details.addWidget(self.detail_tabs, 1)
        split.addWidget(self.detail_host)

        # ---------------- Firmendaten ----------------
        gb2 = QGroupBox("Firmendaten")
        form = QFormLayout(gb2)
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
        app.t_footer = QPlainTextEdit("Danke für Ihren Einkauf!")
        app.t_footer.setFixedHeight(50)
        self.cb_lieferant = QCheckBox('Kann auch als Lieferant ausgewählt werden')
        self.cb_lieferant.setObjectName('firmaKannAlsLieferant')
        form.addRow("Firmenname:", app.e_firma)
        form.addRow("Lieferantenfreigabe:", self.cb_lieferant)
        form.addRow("Adresse:", app.t_adresse)
        form.addRow("Kontakt:", app.e_kontakt)
        form.addRow("E-Mail:", app.e_email_firma)
        self.b_reisevertraege = QPushButton('Postfach und Reiseverträge …')
        self.b_reisevertraege.clicked.connect(self._reisevertraege)
        form.addRow('Reiseverträge:', self.b_reisevertraege)
        form.addRow("Telefon:", app.e_telefon_firma)
        form.addRow("USt-IdNr.:", app.e_ustid)
        form.addRow("Steuernummer:", self.e_steuernummer)
        self.e_profil = QLineEdit()
        form.insertRow(0, "Profilname:", self.e_profil)
        self.lbl_logo = QLabel("Kein Logo")
        self.lbl_logo.setAlignment(Qt.AlignCenter)
        self.lbl_logo.setFixedSize(106, 90)
        self.lbl_logo.setStyleSheet("border:1px solid #555; border-radius:6px;")
        from ui.bild_aktionen import BildAktionen
        self.logo_aktionen = BildAktionen(self.lbl_logo, self.choose_logo, self.remove_logo, titel="Logo")
        form.addRow("Logo:", self.logo_aktionen)
        form.addRow("Fußzeile:", app.t_footer)
        self.detail_tabs.addTab(form_scroll(gb2), "Stammdaten")

        bank = QWidget()
        bank_layout = QVBoxLayout(bank)
        self.konten_table = QTableWidget(0, 4)
        self.konten_table.setHorizontalHeaderLabels(["Bezeichnung", "IBAN", "BIC", "Bank"])
        self.konten_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.konten_table.setMinimumHeight(150)
        bank_layout.addWidget(self.konten_table, 1)
        self.b_konto_neu = QPushButton("Konto hinzufügen")
        self.b_konto_neu.clicked.connect(lambda: self.konten_table.insertRow(self.konten_table.rowCount()))
        self.b_konto_weg = QPushButton("Konto entfernen")
        self.b_konto_weg.clicked.connect(self._remove_konto_row)
        actions = QHBoxLayout()
        actions.addWidget(self.b_konto_neu)
        actions.addWidget(self.b_konto_weg)
        actions.addStretch(1)
        bank_layout.addLayout(actions)
        self.detail_tabs.addTab(form_scroll(bank), "Bankkonten")

        from ui.stammdaten_eigenschaften import EigenschaftenBereich
        self.eigenschaften = EigenschaftenBereich("firmen", self)
        self.eigenschaften.set_modus("erweitert")
        self.detail_tabs.addTab(form_scroll(self.eigenschaften), "Eigenschaften")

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

        self._standard_firma = self._form_daten()
        app._collect_konten = self.aktive_konten
        app._set_konten = self._set_konten
        app.apply_profile_to_form = self.apply_profile_to_form
        app.refresh_profile_list = self.refresh_profile_list
        self.refresh_profile_list(sync_app=False)
        self.detail_edit_mode.reset()
        self.detail_host.hide()
        QTimer.singleShot(0, self._startup_load)

    def _startup_load(self):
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
        """Aktivierung durch die globale Firmenauswahl, getrennt vom Entwurf."""
        profil, version = self.repo.hole(name)
        if profil is None:
            return
        self._setze_aktive_firma(name, profil)
        if not self.detail_edit_mode.is_dirty():
            self._formular_laden(profil, version)
        self._liste_anzeigen()

    def _auswahl_aktivieren(self):
        name = self._geladenes_profil
        if name and self.detail_edit_mode.pruefe_verlassen(self):
            shell = self.app.tabs
            if shell.company_pick.currentText() == name:
                self._load_profile(name)
            else:
                shell.company_pick.setCurrentText(name)

    def refresh_profile_list(self, *, sync_app=True):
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
        self.detail_host.setVisible(self.detail_manager.dialog is not None or not self.detail_manager.separat())

    def _entwurf_verwerfen(self):
        profil, version = self.repo.hole(self._geladenes_profil) if self._geladenes_profil else ({}, None)
        self._formular_laden(profil or {}, version)
        if not profil and self.detail_manager.dialog is None:
            self.detail_host.hide()

    def new_profile(self):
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
        if not self._geladenes_profil:
            return
        if self.detail_manager.separat():
            self.detail_manager.oeffnen(force=True)
        else:
            self.detail_edit_mode.set_editing(True)

    def duplizieren(self):
        if not self._geladenes_profil or not self.detail_edit_mode.pruefe_verlassen(self):
            return
        self._geladenes_profil = None
        self._profil_fingerprint = None
        self.e_profil.clear()
        self._liste_anzeigen()
        self.detail_tabs.setCurrentIndex(0)
        self.detail_edit_mode.set_editing(True)
        if self.detail_manager.separat():
            self.detail_manager.oeffnen(force=True)
        self.e_profil.setFocus()

    def _bearbeitung_anzeigen(self, editing):
        self.e_profil.setReadOnly(not editing or bool(self._geladenes_profil))
        self.konten_table.setEditTriggers(
            QTableWidget.DoubleClicked | QTableWidget.EditKeyPressed if editing
            else QTableWidget.NoEditTriggers)
        self.b_save.setEnabled(editing)
        self.b_delete.setEnabled(bool(self._geladenes_profil))
        self.b_reisevertraege.setEnabled(bool(self._geladenes_profil))
        self.logo_aktionen.setEnabled(editing)
        self.logo_aktionen.stift.setEnabled(editing)
        self.logo_aktionen.kreuz.setEnabled(editing and bool(self._logo_pfad))
        aktualisieren = getattr(self.app, "_ribbon_buttons_aktualisieren", None)
        if callable(aktualisieren):
            aktualisieren()

    def _reisevertraege(self):
        if not self._geladenes_profil:
            return
        session = getattr(self.app, 'session', None)
        if session is not None and not session.darf('akt_auftraege_workflow'):
            QMessageBox.information(self, 'Reiseverträge', 'Für Reiseverträge ist das Auftragsworkflow-Recht erforderlich.')
            return
        profil, version = self.repo.hole(self._geladenes_profil)
        if profil:
            if not any(profil.get(key) for key in ('id', 'uuid', 'uid')):
                try:
                    profil = FirmenService(self.repo).speichern(
                        profil, original_name=self._geladenes_profil, erwartet=version)
                    self._profil_fingerprint = self.repo.hole(self._geladenes_profil)[1]
                except (DatensatzKonflikt, ValueError, RuntimeError, OSError) as exc:
                    QMessageBox.warning(self, 'Reiseverträge', str(exc))
                    return
            from ui.reisevertraege_dialog import ReisevertraegeDialog
            dialog = ReisevertraegeDialog(profil, session, self)
            dialog.setAttribute(Qt.WA_DeleteOnClose)
            dialog.exec()

    def _form_daten(self):
        app = self.app
        return {"name": app.e_firma.text().strip(),
                "adresse_zeilen": [line for line in app.t_adresse.toPlainText().splitlines() if line.strip()],
                "kontakt": app.e_kontakt.text().strip(), "email": app.e_email_firma.text().strip(),
                "telefon": app.e_telefon_firma.text().strip(), "ustid": app.e_ustid.text().strip(),
                "steuernummer": self.e_steuernummer.text().strip(),
                "konten": self._collect_konten(), "logo_path": self._logo_pfad,
                "footer": app.t_footer.toPlainText().strip()}

    def _wertestand(self):
        # Vergleich über alle Register, inklusive Logos und Tabellenzellen.
        return (self.e_profil.text(), self._form_daten(), self.cb_lieferant.isChecked(),
                self.eigenschaften.rohwerte())

    def eigenschaften_aktualisieren(self):
        self.eigenschaften.aktualisieren()
        self.detail_edit_mode.set_editing(self.detail_edit_mode.editing)

    def save_current_as_profile(self, *, weiter_bearbeiten=False):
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
        if weiter_bearbeiten:
            self.detail_edit_mode.register_aktiviert()
        else:
            self.detail_edit_mode.reset()
        return True

    def delete_selected_profile(self):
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
        app = self.app
        app.e_firma.setText(company.get("name", ""))
        app.t_adresse.setPlainText("\n".join(company.get("adresse_zeilen") or []))
        for feld, key in ((app.e_kontakt, "kontakt"), (app.e_email_firma, "email"),
                          (app.e_telefon_firma, "telefon"), (app.e_ustid, "ustid")):
            feld.setText(company.get(key) or "")
        custom = company.get("formular_werte") or {}
        self.e_steuernummer.setText(company.get("steuernummer") or custom.get("steuernummer") or "")
        footer = company.get("footer")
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
            self.lbl_logo.setPixmap(pix.scaled(self.lbl_logo.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.logo_aktionen.kreuz.setEnabled(bool(self._logo_pfad))

    def choose_logo(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Logo auswählen", "", "Bilder (*.png *.jpg *.jpeg *.bmp *.gif);;Alle Dateien (*)")
        if path:
            self._logo_pfad = path
            self._logo_anzeigen()
    
    def remove_logo(self):
        self._logo_pfad = None
        self._logo_anzeigen()

    def _remove_konto_row(self):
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
