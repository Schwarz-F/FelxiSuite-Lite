"""Tab 'Artikelverwaltung' – Master-Detail mit Tab-Detailpanel.

Links: Artikeltabelle (Bezeichnung, Art.-Nr., Lagerplatz, MHD/Charge,
Kategorie, Bestand, EK, VK + Icon für Foto/Bundle). Klick auf eine Zeile
klappt rechts das tab-basierte Detailpanel auf (Stammdaten / Lager /
Lieferanten / Logistik / Historie / Inventur); Klick in die leere
Fläche (oder Auswahl leeren) klappt es wieder zu.

Neue Lager-/Logistik-Parameter (mit KI-Vorschlag für den Meldebestand):
meldebestand, maximalbestand, stellplatz, mhd, chargenpflicht (FEFO),
gewicht, hs_code, ursprungsland, gefahrenklasse, ean, warengruppe,
einheit, aktiv, lieferanten (Verknüpfungen), komponenten (Bundle).

Registriert auf app: refresh_artikelverwaltung."""
import csv
import os

from PySide6.QtCore import Qt, QEvent
from PySide6.QtGui import QColor, QFont, QPixmap
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout,
                               QFormLayout, QGridLayout, QLabel, QLineEdit,
                               QPushButton, QComboBox, QCheckBox, QTreeWidget,
                               QTreeWidgetItem, QHeaderView,
                               QAbstractItemView, QMessageBox, QFileDialog,
                               QSplitter, QPlainTextEdit, QTabWidget, QSizePolicy)

from ui.placeholder_images import set_placeholder
from core.storage import load_artikelstamm
from core.record_operations import DatensatzKonflikt
from application.artikel_service import ArtikelService
from repositories.artikel_repository import ArtikelRepository
from core.artikelbilder import (bild_pfad, bild_speichern,
                                bild_entfernen, BILD_FILTER)
from ui.sizing import editable_columns
from ui.tree_bulk_update import ersetze_baumzeilen
from ui.adaptive_master_detail import splitter_ausrichtung_anpassen
from warenwirtschaft import (load_lagerorte, hauptlager_id,
                             load_journal, artikel_an_ort)


def _f(text, default=0.0):
    try:
        return float(str(text).replace(",", ".").strip())
    except (TypeError, ValueError):
        return default


class ArtikelverwaltungTab(QWidget):
    def __init__(self, app, *, initial_refresh=True, data_source=None):
        super().__init__()
        # Verhindert, dass die horizontale Qt-Minimalbreite vor dem
        # Umschalten auf den vertikalen Splitter die Zielbreite erzwingt.
        self.setMinimumSize(1, 1)
        self.app = app
        self._data_source = data_source
        self._server_source = data_source is not None
        self._original_number = None
        self._remote_draft = False
        self._remote_baseline = None
        self._original_name = None
        self._original_fingerprint = None
        self._aufbau()

        # Kontextmenü (Rechtsklick): Standard + Spaltenauswahl
        from ui.context_menu import (attach_standard_context_menu,
                                     attach_keyboard_navigation)
        if not self._server_source:
            from ui.spalten_wahl import installiere_spaltenwahl
            installiere_spaltenwahl(self.tree, "aw.artikel")
        attach_standard_context_menu(
            self.tree,
            actions=([("Details einblenden", self.load_selected,
                       lambda: bool(self.tree.selectedItems()))] if self._server_source else [
                ("Details einblenden", self.load_selected,
                 lambda: bool(self.tree.selectedItems())),
                ("Artikel-Verlauf anzeigen", self.verlauf_einblenden,
                 lambda: bool(self.tree.selectedItems())),
                ("Duplizieren …", self._duplizieren,
                 lambda: bool(self.tree.selectedItems())),
                None,
                ("Foto auswählen…", self.foto_auswaehlen,
                 lambda: bool(self.tree.selectedItems())),
                ("Foto entfernen", self.foto_entfernen,
                 lambda: bool(self.tree.selectedItems())),
                None,
                ("Artikel speichern", self.save_artikel,
                 lambda: bool(self._artikel_name_formular())),
                ("Artikel löschen", self.delete_artikel,
                 lambda: bool(self.tree.selectedItems())),
            ]))
        attach_keyboard_navigation(self.tree,
                                   on_open=self.load_selected,
                                   on_delete=None if self._server_source else self.delete_artikel)

        app.refresh_artikelverwaltung = self.refresh
        # Hauptfenster: Stammdatenliste erst beim Öffnen der Warenwirtschaft.
        # Der alte Konstruktorvertrag gilt weiterhin ohne das Flag.
        if initial_refresh:
            self.refresh()
        self._splitter_responsive_aktualisieren(self.width())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._splitter_responsive_aktualisieren(event.size().width())

    def _splitter_responsive_aktualisieren(self, breite):
        # Wechselt ohne Änderung der Artikel-Auswahl zwischen der
        # horizontalen Master/Detail- und einer gestapelten Darstellung.
        self.splitter.setOrientation(Qt.Horizontal)
        self.detail_manager.aktualisieren()

    # ---------------------------------------------------------------- UI
    def _aufbau(self):
        outer = QVBoxLayout(self)
        from ui.tabellen_seitenlayout import tabellen_seitenrand
        tabellen_seitenrand(outer, oben=12, unten=12)
        outer.setSpacing(12)

        # Aktionszeile (im Ribbon-Modus ausgeblendet – Band übernimmt)
        self._native_article_actions = QWidget()
        arow = QHBoxLayout(self._native_article_actions)
        arow.setContentsMargins(0,0,0,0)
        self.b_neu = QPushButton("Artikel anlegen …")
        self.b_neu.setProperty("class", "secondary")
        self.b_neu.setProperty("_dyn", True)
        self.b_neu.clicked.connect(self.neuer_artikel)
        arow.addWidget(self.b_neu)
        self.lbl_ziel_ort = QLabel("")
        self.lbl_ziel_ort.setStyleSheet(
            "color:#8a8a8a; font-size:11px; background:transparent;")
        # Lagerort wird im Lager-Tab gewählt und muss nicht als zweiter
        # statischer Hinweis über der Tabelle wiederholt werden.
        self.lbl_ziel_ort.hide()
        arow.addStretch()
        outer.addWidget(self._native_article_actions)

        srow = QHBoxLayout()
        srow.addWidget(QLabel("Suchen:"))
        self.e_search = QLineEdit()
        self.e_search.setProperty("glasSuchfeld", True)
        self.e_search.setPlaceholderText(
            "Bezeichnung, Art.-Nr., EAN, Kategorie …")
        self.e_search.textChanged.connect(self.refresh)
        srow.addWidget(self.e_search, 1)
        self.modus_label = QLabel()
        self.modus_label.hide()  # Ansichtswechsel nur im Ribbon
        self.modus_combo = QComboBox()
        self.modus_combo.addItems(["Einfach", "Erweitert"])
        self.modus_combo.currentTextChanged.connect(
            lambda text: self.eigenschaften.set_modus(
                "erweitert" if text == "Erweitert" else "einfach"))
        self.modus_combo.setParent(self)
        self.modus_combo.hide()
        outer.addLayout(srow)

        # Master-Detail: Baum links, Tab-Detailpanel rechts
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(2)
        outer.addWidget(self.splitter, 1)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(9)
        self.tree.setHeaderLabels(["Bezeichnung", "Art.-Nr.", "Lagerplatz",
                                   "MHD/Charge", "Kategorie", "Bestand",
                                   "EK", "VK", "POS"])
        self.tree.setAlternatingRowColors(True)
        from ui.responsive_tables import dynamische_spalten
        dynamische_spalten(self.tree, mindestbreite=95)
        self.tree.setSortingEnabled(True)
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        # Nur die responsive Spaltenberechnung verwenden, kein spaeterer
        # resizeColumnToContents aus editable_columns beim Einblenden.
        self.tree.itemSelectionChanged.connect(self._auswahl_geaendert)
        # Klick in die leere Fläche -> Detailpanel zuklappen
        self.tree.viewport().installEventFilter(self)
        self.splitter.addWidget(self.tree)

        self.panel = QWidget()
        pv = QVBoxLayout(self.panel)
        pv.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget()
        # Qt berechnet die Mindestbreite des QTabWidget aus ALLEN
        # Formularseiten. Mit Windows-Schriftmetriken kann diese weit
        # über 900 px liegen und beim Rückwechsel des Splitters auf
        # horizontal die Artikelliste bis auf ca. 70 px verdrängen.
        # Die einzelnen Formularseiten besitzen bei Platzmangel bereits
        # eigene Scrollbereiche; der Tabcontainer darf daher in der
        # Breite schrumpfen, ohne den Masterbereich zu verdrängen.
        self.tabs.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.tabs.setObjectName("segmented")
        from ui.flat_detail_tabs import ohne_register_trennlinie
        ohne_register_trennlinie(self.tabs)
        self._build_tab_stammdaten()
        self._build_tab_lager()
        self._build_tab_lieferanten()
        self._build_tab_logistik()
        from ui.stammdaten_eigenschaften import EigenschaftenBereich
        self._build_tab_historie()
        self._build_tab_inventur()
        if self._server_source:
            self.eigenschaften = EigenschaftenBereich("artikel", self,
                configuration_loader=lambda _ziel: {"tabs": ["Stammdaten"], "felder": []})
        else:
            self.eigenschaften = EigenschaftenBereich("artikel", self)
        self.eigenschaften.einbetten(self.tabs, "Stammdaten")
        from ui.stammdaten_splitview import splitter_absichern, DetailEditMode
        self.detail_edit_mode=DetailEditMode(self.tabs, direkt=True,
            on_save=self.save_artikel,on_cancel=self.load_selected,
            zusatzwerte=lambda page: self._neues_foto if page.isAncestorOf(self.lbl_foto) else None)
        self.detail_edit_mode.in_tab_leiste(self.tabs)
        pv.addWidget(self.tabs, 1)

        from ui.stammdaten_splitview import abschlussleiste
        prow, self.b_save, self.b_del = abschlussleiste(
            self.panel, speichern=self.save_artikel, loeschen=self.delete_artikel)
        self.b_save.setProperty("_dyn", True)
        self.b_del.setProperty("_dyn", True)
        # Aktionen erst anbieten, wenn ein Artikel neu angelegt oder
        # tatsächlich aus der Liste geladen ist.
        self.e_name.textChanged.connect(self._aktualisiere_bearbeitungsaktionen)
        if self._server_source:
            self.e_artikelnr.textChanged.connect(self._aktualisiere_bearbeitungsaktionen)
        # Einheitliche Abschlussaktionen unten rechts in der Split-View.
        pv.addLayout(prow)
        self.splitter.addWidget(self.panel)
        splitter_absichern(self.splitter)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 2)
        from ui.stammdaten_splitview import installiere_detailfenster
        self.detail_manager = installiere_detailfenster(
            self.splitter, self.tree, self.panel, titel='Artikel bearbeiten',
            edit_mode=self.detail_edit_mode)
        self.panel.setVisible(False)          # klappt per Klick auf

        self._neues_foto = None
        self._aktualisiere_bearbeitungsaktionen()
        if self._server_source:
            self._sync_server_native_actions()
            self.modus_combo.setEnabled(False)
            for col in (2, 3, 5):
                self.tree.setColumnHidden(col, True)
            for index in range(self.tabs.count()):
                if self.tabs.tabText(index) in ("Lieferanten", "Historie", "Inventur"):
                    self.tabs.setTabVisible(index, False)
            self._remote_editing(False)
            self.b_foto.setEnabled(False)
            self.b_foto_weg.setEnabled(False)
            self.b_ki.setEnabled(False)

    def set_native_create_visible(self, visible):
        """One native page action row; hide the empty row with the command."""
        self.b_neu.setVisible(bool(visible))
        self._native_article_actions.setVisible(bool(visible))

    def _sync_server_native_actions(self):
        if not self._server_source:
            return
        covers=getattr(self.app,"server_ribbon_covers",None)
        covered_create=bool(callable(covers) and covers("Artikel","artikel.neu"))
        covered_save=bool(callable(covers) and covers("Artikel","artikel.speichern"))
        writable=not self._data_source.read_only
        self.set_native_create_visible(writable and not covered_create)
        popup=getattr(getattr(self,"detail_manager",None),"dialog",None)
        self.b_save.setVisible(bool(self.panel.isVisible() and writable and (not covered_save or popup is not None)))

    def _aktualisiere_bearbeitungsaktionen(self, *_):
        offen = bool(self.panel.isVisible())
        hat_name = bool(self.e_name.text().strip())
        gespeichert = bool(self._original_name)
        if self._server_source:
            self._sync_server_native_actions()
            self.b_save.setEnabled(bool(offen and hat_name and self.detail_edit_mode.editing
                and self.e_artikelnr.text().strip() and not self._data_source.read_only))
            self.b_del.hide()
            fn = getattr(self.app, "_ribbon_buttons_aktualisieren", None)
            if callable(fn):
                fn()
            return
        self.b_save.setVisible(offen)
        self.b_save.setEnabled(offen and hat_name and self.detail_edit_mode.editing)
        self.b_del.setVisible(offen and gespeichert)
        fn = getattr(self.app, "_ribbon_buttons_aktualisieren", None)
        if callable(fn):
            fn()

    # ---------------------------------------------------------- Tab-Bau
    @staticmethod
    def _formseite(bauart):
        """Tab-Seite mit Formular: Felder dicht untereinander.

        Hängt das Formular-Layout direkt am Seiten-Widget, saugt es die
        Resthöhe des Detail-Panels in seine Zeilen (Qt verteilt
        Überschuss auf 'aufreibbare' Zeilen - die Preise-Zile mit dem
        verschachtelten Layout schluckt fast alles) - die Felder
        schweben dann mit Riesenlücken in der Seitenmitte.

        Deshalb: Formular in einem eigenen Widget, dahinter Stretch,
        alles in einem Scrollbereich. Bei genug Platz bleiben die Zeilen
        auf Standardabstand und der Freiraum liegt unten, bei zu wenig
        Platz scrollt die Seite, statt Felder abzuschneiden.

        Rückgabe: (Seiten-Widget, Formular-Layout 'grid'|'form')."""
        page = QWidget()
        aussen = QVBoxLayout(page)
        aussen.setContentsMargins(0, 0, 0, 0)
        aussen.setSpacing(0)
        scroll_inhalt = QWidget()
        sv = QVBoxLayout(scroll_inhalt)
        sv.setContentsMargins(0, 0, 0, 0)
        sv.setSpacing(0)
        formular = QWidget()
        if bauart == "grid":
            f = QGridLayout(formular)
        else:
            f = QFormLayout(formular)
        f.setVerticalSpacing(10)
        sv.addWidget(formular)
        sv.addStretch(1)
        from ui.responsive_forms import form_scroll
        aussen.addWidget(form_scroll(scroll_inhalt, rahmen=False, detail=True), 1)
        return page, f

    def _build_tab_stammdaten(self):
        page, f = self._formseite("grid")

        self.lbl_foto = QLabel()
        self.lbl_foto.setFixedSize(96, 96)
        self.lbl_foto.setAlignment(Qt.AlignCenter)
        self.lbl_foto.setStyleSheet(
            "border: 1px solid palette(mid); border-radius: 6px;"
            " background: palette(base); color: palette(placeholder-text); font-size: 11px;")
        set_placeholder(self.lbl_foto)
        from ui.bild_aktionen import BildAktionen
        bildbox = BildAktionen(self.lbl_foto, self.foto_auswaehlen, self.foto_entfernen)
        self.b_foto, self.b_foto_weg = bildbox.stift, bildbox.kreuz
        self.b_foto_weg.setEnabled(False)
        from ui.responsive_forms import DETAIL_FELDABSTAND
        f.setHorizontalSpacing(12)
        f.setVerticalSpacing(DETAIL_FELDABSTAND)
        f.setColumnStretch(2, 1)
        f.addWidget(bildbox, 0, 0, 4, 1, Qt.AlignTop)

        self.e_artikelnr = QLineEdit()
        self.e_artikelnr.setMaximumWidth(180)
        f.addWidget(QLabel("Artikelnummer:"), 0, 1)
        f.addWidget(self.e_artikelnr, 0, 2)
        self.e_name = QLineEdit()
        f.addWidget(QLabel("Bezeichnung:"), 1, 1)
        f.addWidget(self.e_name, 1, 2)
        self.e_ean = QLineEdit()
        self.e_ean.setPlaceholderText("Barcode / GTIN")
        f.addWidget(QLabel("EAN/Barcode:"), 2, 1)
        f.addWidget(self.e_ean, 2, 2)

        self.c_warengruppe = QComboBox()
        self.c_warengruppe.setEditable(True)
        self.c_warengruppe.setInsertPolicy(QComboBox.NoInsert)
        f.addWidget(QLabel("Warengruppe:"), 3, 1)
        f.addWidget(self.c_warengruppe, 3, 2)

        self.c_einheit = QComboBox()
        self.c_einheit.setEditable(True)
        self.c_einheit.setInsertPolicy(QComboBox.NoInsert)
        self.c_einheit.addItems(["Stück", "kg", "g", "Liter", "Pack",
                                 "Flasche", "Kiste", "Palette", "Meter"])
        f.addWidget(QLabel("Einheit:"), 4, 1)
        f.addWidget(self.c_einheit, 4, 2)

        from ui.steuersatz_feld import SteuersatzFeld
        self.mwst_combo = SteuersatzFeld()
        self.mwst_combo.setMaximumWidth(120)
        f.addWidget(QLabel("Steuersatz:"), 5, 1)
        f.addWidget(self.mwst_combo, 5, 2)

        # Preise mit Marge
        preise = QHBoxLayout()
        preise.setSpacing(6)
        self.e_ek = QLineEdit("0")
        self.e_ek.setMaximumWidth(110)
        self.e_vk = QLineEdit()
        self.e_vk.setMaximumWidth(110)
        self.lbl_marge = QLabel("Marge: –")
        self.lbl_marge.setStyleSheet(
            "color:#8a8a8a; background:transparent;")
        preise.addWidget(QLabel("EK Ø:"))
        preise.addWidget(self.e_ek)
        preise.addSpacing(6)
        preise.addWidget(QLabel("VK:"))
        preise.addWidget(self.e_vk)
        preise.addSpacing(12)
        preise.addWidget(self.lbl_marge)
        preise.addStretch()
        f.addWidget(QLabel("Preise:"), 6, 1)
        f.addLayout(preise, 6, 2)

        self.cb_steuer_verzehr = QCheckBox(
            "Kasse: Steuersatz nach Verzehrort")
        self.cb_steuer_verzehr.setToolTip(
            "Nur für Speisen mit unterschiedlicher Steuer nach Verzehrort: In-Haus 19 %, Außer-Haus 7 %.")
        self.cb_steuer_verzehr.setChecked(False)
        f.addWidget(self.cb_steuer_verzehr, 7, 2)

        self.cb_pos = QCheckBox("In der Kasse (POS) anzeigen")
        self.cb_pos.setChecked(True)
        self.cb_pos.setToolTip(
            "Nicht angezeigte Artikel bleiben an der Kasse ausgeblendet.")
        f.addWidget(self.cb_pos, 8, 2)

        self.cb_aktiv = QCheckBox(
            "Artikel aktiv (deaktiviert ≙ archiviert, bleibt für "
            "Historie erhalten)")
        self.cb_aktiv.setChecked(True)
        f.addWidget(self.cb_aktiv, 9, 2)

        self.e_beschreibung = QPlainTextEdit()
        self.e_beschreibung.setFixedHeight(72)
        f.addWidget(QLabel("Beschreibung:"), 10, 1, Qt.AlignTop)
        f.addWidget(self.e_beschreibung, 10, 2)

        f.setColumnStretch(2, 1)
        self.e_ek.textChanged.connect(self._marge_aktualisieren)
        self.e_vk.textChanged.connect(self._marge_aktualisieren)
        self.tabs.addTab(page, "Stammdaten")

    def _build_tab_lager(self):
        page, f = self._formseite("form")

        best = QHBoxLayout()
        self.e_bestand = QLineEdit("0")
        self.e_bestand.setFixedWidth(110)
        self.cb_unbegrenzt = QCheckBox("Unbegrenzt (keine Bestandsführung)")
        self.cb_unbegrenzt.toggled.connect(
            lambda on: self.e_bestand.setEnabled(not on))
        best.addWidget(self.e_bestand)
        best.addWidget(self.cb_unbegrenzt)
        best.addStretch()
        f.addRow("Bestand:", best)
        self.lbl_ziel_ort2 = QLabel("")
        self.lbl_ziel_ort2.setStyleSheet(
            "color:#8a8a8a; font-size:11px; background:transparent;")
        # Doppelter Einlagerungshinweis entfernt.
        self.lbl_ziel_ort2.hide()

        self.e_min = QLineEdit()
        self.e_min.setPlaceholderText("z. B. 10")
        f.addRow("Mindestbestand:", self.e_min)

        meld = QHBoxLayout()
        meld.setSpacing(8)
        f.setHorizontalSpacing(12)
        self.e_melde = QLineEdit()
        meld.addWidget(self.e_melde)
        from PySide6.QtWidgets import QStyle
        self.b_ki = QPushButton()
        self.b_ki.setProperty("class", "ghost")
        self.b_ki.setIcon(self.style().standardIcon(QStyle.SP_DialogApplyButton))
        self.b_ki.setAccessibleName("Vorschlag übernehmen")
        self.b_ki.setFixedWidth(36)
        self.b_ki.clicked.connect(self._ki_uebernehmen)
        self._melde_vorschlag_anzeigen(None)
        meld.addWidget(self.b_ki)
        f.addRow("Meldebestand:", meld)

        self.e_max = QLineEdit()
        f.addRow("Maximalbestand:", self.e_max)
        self.e_stellplatz = QLineEdit()
        self.e_stellplatz.setPlaceholderText(
            "z. B. HL-A/03-2-4 (Regal-Boden-Fach)")
        f.addRow("Stellplatz:", self.e_stellplatz)

        self.e_mhd = QLineEdit()
        self.e_mhd.setPlaceholderText(
            "z. B. CH-2408 · 12/2025 (wird bei Buchungen ergänzt)")
        f.addRow("MHD / Charge:", self.e_mhd)
        self.cb_chargen = QCheckBox("Chargenpflicht / MHD (FEFO)")
        f.addRow("", self.cb_chargen)
        self.tabs.addTab(page, "Lager")

    def _build_tab_lieferanten(self):
        page = QWidget()
        v = QVBoxLayout(page)
        self.lbl_lieferant_info = QLabel(
            "Verknüpfte Lieferanten des Artikels (Häkchen setzen):")
        v.addWidget(self.lbl_lieferant_info)
        self.tv_lieferanten = QTreeWidget()
        self.tv_lieferanten.setColumnCount(5)
        self.tv_lieferanten.setHeaderLabels(
            ["", "L-Nr.", "Name / Firma", "Ort", "Zahlungsziel"])
        self.tv_lieferanten.setRootIsDecorated(False)
        self.tv_lieferanten.setAlternatingRowColors(True)
        self.tv_lieferanten.setSelectionBehavior(
            QAbstractItemView.SelectRows)
        editable_columns(self.tv_lieferanten)
        self.tv_lieferanten.header().setSectionResizeMode(
            2, QHeaderView.Stretch)
        v.addWidget(self.tv_lieferanten, 1)
        self.tabs.addTab(page, "Lieferanten")

    def _build_tab_logistik(self):
        page = QWidget()
        f = QFormLayout(page)
        f.setVerticalSpacing(10)
        self.e_gewicht = QLineEdit()
        self.e_gewicht.setPlaceholderText("0,00")
        self.e_gewicht.setFixedWidth(140)
        gewrow = QHBoxLayout()
        gewrow.addWidget(self.e_gewicht)
        gewrow.addWidget(QLabel("kg"))
        gewrow.addStretch()
        f.addRow("Gewicht:", gewrow)
        self.e_hs = QLineEdit()
        self.e_hs.setPlaceholderText("z. B. 2202 99 99")
        f.addRow("Zolltarifnummer (HS-Code):", self.e_hs)
        self.e_ursprung = QLineEdit()
        f.addRow("Ursprungsland:", self.e_ursprung)
        self.c_gefahr = QComboBox()
        self.c_gefahr.setEditable(True)
        self.c_gefahr.setInsertPolicy(QComboBox.NoInsert)
        self.c_gefahr.addItems([
            "", "ADR 1 – Explosive Stoffe", "ADR 2 – Gase",
            "ADR 3 – Entzündbare Flüssigkeiten",
            "ADR 4 – Entzündbare Feststoffe",
            "ADR 5 – Oxidierende Stoffe", "ADR 6 – Toxische Stoffe",
            "ADR 7 – Radioaktive Stoffe", "ADR 8 – Ätzende Stoffe",
            "ADR 9 – Verschiedene gefährliche Stoffe"])
        f.addRow("Gefahrgutklasse:", self.c_gefahr)
        self.tabs.addTab(page, "Logistik")

    def _build_tab_historie(self):
        # Smoke-Kompatibilität: self.verlauf ist das ein-/ausgeblendete
        # Widget (Historie-Seite); tv_verlauf: [Zeitpunkt, Vorgang,
        # Lagerort, Menge, Wert, Benutzer].
        self.verlauf = QWidget()
        vv = QVBoxLayout(self.verlauf)
        vv.setContentsMargins(2, 2, 2, 2)
        vv.setSpacing(6)
        hrow = QHBoxLayout()
        hrow.setSpacing(6)
        self.lbl_verlauf = QLabel("Kein Artikel ausgewählt")
        self.lbl_verlauf.setWordWrap(True)
        hrow.addWidget(self.lbl_verlauf, 1)
        from ui.ribbon import ICONS
        from ui.shell import svg_icon
        self.b_verlauf_csv = QPushButton()
        self.b_verlauf_csv.setProperty("class", "secondary")
        self.b_verlauf_csv.setFixedSize(32, 30)
        self.b_verlauf_csv.setIcon(svg_icon(ICONS["download"], "#dedede", 17))
        self.b_verlauf_csv.setAccessibleName("Artikelverlauf als CSV exportieren")
        self.b_verlauf_csv.setToolTip("Bewegungen des gewählten Artikels als CSV-Datei speichern")
        self.b_verlauf_csv.clicked.connect(self._verlauf_export)
        hrow.addWidget(self.b_verlauf_csv)
        vv.addLayout(hrow)
        self.tv_verlauf = QTreeWidget()
        self.tv_verlauf.setColumnCount(6)
        self.tv_verlauf.setHeaderLabels(
            ["Zeitpunkt", "Vorgang", "Lagerort", "Menge", "Wert",
             "Benutzer"])
        self.tv_verlauf.setAlternatingRowColors(True)
        self.tv_verlauf.setRootIsDecorated(False)
        self.tv_verlauf.setSelectionBehavior(QAbstractItemView.SelectRows)
        editable_columns(self.tv_verlauf, stretch_last=True)
        vv.addWidget(self.tv_verlauf, 1)
        self.tabs.addTab(self.verlauf, "Historie")
        self.verlauf_folgt = True

    def _build_tab_inventur(self):
        page = QWidget()
        v = QVBoxLayout(page)
        self.lbl_inventur = QLabel(
            "Inventur: Ist-Mengen je Lagerort erfassen und Differenzen "
            "buchen.")
        v.addWidget(self.lbl_inventur)
        self.tv_inventur = QTreeWidget()
        self.tv_inventur.setColumnCount(4)
        self.tv_inventur.setHeaderLabels(
            ["Lagerort", "Soll", "Ist (Zählung)", "Differenz"])
        self.tv_inventur.setRootIsDecorated(False)
        self.tv_inventur.setAlternatingRowColors(True)
        editable_columns(self.tv_inventur)
        self.tv_inventur.header().setSectionResizeMode(
            0, QHeaderView.Stretch)
        self.tv_inventur.itemChanged.connect(self._inventur_zelle)
        v.addWidget(self.tv_inventur, 1)
        irow = QHBoxLayout()
        irow.addWidget(QLabel("Grund:"))
        self.e_inventur_grund = QLineEdit("Inventur")
        irow.addWidget(self.e_inventur_grund, 1)
        self.b_inventur_buchen = QPushButton("Differenzen buchen")
        self.b_inventur_buchen.clicked.connect(self._inventur_buchen)
        irow.addWidget(self.b_inventur_buchen)
        v.addLayout(irow)
        self.tabs.addTab(page, "Inventur")

    # ------------------------------------------------------------- Events
    def eventFilter(self, obj, event):
        """Klick in die leere Baumfläche -> Detailpanel zuklappen."""
        if obj is self.tree.viewport() and \
                event.type() == QEvent.MouseButtonPress:
            if self.tree.itemAt(event.position().toPoint()) is None:
                self.tree.clearSelection()
                self._panel_zu()
        return super().eventFilter(obj, event)

    def _panel_auf(self):
        manager = getattr(self, 'detail_manager', None)
        if manager is not None:
            manager.set_detail_requested(True)
        if not self.panel.isVisible():
            self.panel.setVisible(True)
            if self.splitter.sizes()[1] < 300:
                total = sum(self.splitter.sizes()) or self.width()
                self.splitter.setSizes(
                    [max(420, int(total * 0.6)),
                     max(360, int(total * 0.4))])
        self._aktualisiere_bearbeitungsaktionen()

    def _panel_zu(self):
        manager = getattr(self, 'detail_manager', None)
        if manager is not None:
            manager.set_detail_requested(False)
        self.panel.setVisible(False)
        self._aktualisiere_bearbeitungsaktionen()

    def _auswahl_geaendert(self):
        sel = self.tree.selectedItems()
        if not sel:
            self._panel_zu()
            return
        self.load_selected()
        if self.verlauf.isVisible() and self.verlauf_folgt:
            self._verlauf_laden()

    def _marge_aktualisieren(self, *_):
        ek = _f(self.e_ek.text())
        vk = _f(self.e_vk.text())
        if vk > 0:
            marge = vk - ek
            self.lbl_marge.setText(
                f"Marge: {marge:.2f} € ({marge / vk * 100:.1f} %)"
                .replace(".", ","))
        else:
            self.lbl_marge.setText("Marge: –")

    def _ki_vorschlag(self, name):
        if self._server_source:
            return None
        """Meldebestand-Vorschlag: Ø-Verkauf (90 T) × 14 T × 1,5."""
        eintraege = [e for e in load_journal()
                     if (e.get("artikel") or "").lower()
                     == (name or "").lower()
                     and e.get("typ") in ("Verkauf (POS)", "Ausgang",
                                          "Verkauf")]
        verkauft = sum(abs(e.get("menge", 0) or 0) for e in eintraege)
        if verkauft <= 0:
            return None
        return max(1.0, round(verkauft / 90.0 * 14 * 1.5, 0))

    def _ki_uebernehmen(self):
        if self._server_source:
            return False
        v = self.b_ki.property("vorschlag")
        if v:
            self.e_melde.setText(f"{v:g}")

    def _melde_vorschlag_anzeigen(self, wert):
        self.b_ki.setProperty("vorschlag", wert)
        self.b_ki.setEnabled(wert is not None)
        self.b_ki.setToolTip(f"Vorschlag übernehmen: {wert:g}" if wert is not None
                            else "Kein Vorschlag ohne bisherige Verkäufe")

    # --------------------------------------------------- Standard-Lagerort
    def _standard_ort_id(self):
        if self._server_source:
            return None
        """Lagerort, in den eingebucht wird – aus den Einstellungen
        ('artikel_standard_lagerort', Name); Fallback: Hauptlager."""
        from settings import load_settings
        name = load_settings().get("artikel_standard_lagerort", "")
        for o in load_lagerorte():
            if o.get("name") == name:
                return o["id"]
        return hauptlager_id()

    def _standard_ort_name(self):
        if self._server_source:
            return ""
        oid = self._standard_ort_id()
        return next((o.get("name", "?") for o in load_lagerorte()
                     if o.get("id") == oid), "Hauptlager")

    # ------------------------------------------------------------ Neu/Laden
    def neuer_artikel(self):
        if self._server_source:
            can_create = getattr(self.app, "_shared_can_create_resource", lambda _kind: False)
            if self._data_source.read_only or not can_create("products"):
                return False
            if not self.detail_edit_mode.pruefe_verlassen(self):
                return False
            self.detail_edit_mode.set_editing(False)
            self._clear_remote_fields()
            from PySide6.QtCore import QSignalBlocker
            with QSignalBlocker(self.tree):
                self.tree.clearSelection()
                self.tree.setCurrentItem(None)
            self._remote_draft = True
            self._panel_auf()
            self.tabs.setCurrentIndex(0)
            self._remote_editing(True)
            self.detail_manager.oeffnen()
            self.e_artikelnr.setFocus()
            return True
        self.clear_form()
        from core.storage import next_artikelnr_in
        self.e_artikelnr.setText(next_artikelnr_in(load_artikelstamm()))
        self._panel_auf()
        self.detail_edit_mode.reset()
        self.detail_edit_mode.set_editing(True)
        self.tabs.setCurrentIndex(0)
        self.detail_manager.oeffnen()
        self.e_name.setFocus()

    def clear_form(self):
        if self._server_source:
            self._clear_remote_fields()
            return
        self._original_name = None
        self._original_fingerprint = None
        self.e_artikelnr.clear()
        self.e_name.clear()
        self.e_ean.clear()
        self.e_beschreibung.clear()
        self.e_ek.setText("0")
        self.e_vk.clear()
        self.e_bestand.setText("0")
        self.cb_unbegrenzt.setChecked(False)
        self.e_min.clear()
        self.e_melde.clear()
        self._melde_vorschlag_anzeigen(None)
        self.e_max.clear()
        self.e_stellplatz.clear()
        self.e_mhd.clear()
        self.cb_chargen.setChecked(False)
        self.e_gewicht.clear()
        self.e_hs.clear()
        self.e_ursprung.clear()
        self.c_gefahr.setEditText("")
        set_placeholder(self.lbl_foto)
        self.b_foto_weg.setEnabled(False)
        self._neues_foto = None
        self._kategorien_laden()
        self.c_warengruppe.setEditText("")
        self.c_einheit.setEditText("Stück")
        self.mwst_combo.setWert(19)
        self.cb_steuer_verzehr.setChecked(False)
        self.cb_pos.setChecked(True)
        self.cb_aktiv.setChecked(True)
        self.tv_lieferanten.clear()
        self.tv_inventur.clear()
        self.tv_verlauf.clear()
        self.lbl_verlauf.setText("Kein Artikel ausgewählt")
        self.eigenschaften.laden({})
        self._aktualisiere_bearbeitungsaktionen()

    def _kategorien_laden(self):
        """Kategorien/Warengruppen aus dem Artikelstamm laden."""
        if self._server_source:
            kats = sorted({a["warengruppe"] for a in self._data_source.products()
                           if a.get("warengruppe")})
        else:
            kats = sorted({a.get("kategorie") for a in load_artikelstamm()
                           if a.get("kategorie")})
        cur = self.c_warengruppe.currentText()
        self.c_warengruppe.blockSignals(True)
        self.c_warengruppe.clear()
        self.c_warengruppe.addItems(kats)
        if cur:
            self.c_warengruppe.setEditText(cur)
        self.c_warengruppe.blockSignals(False)

    def _foto_laden(self, art):
        self._neues_foto = None
        if self._server_source:
            set_placeholder(self.lbl_foto)
            self.b_foto_weg.setEnabled(False)
            return
        p = bild_pfad(art)
        if p:
            pm = QPixmap(p).scaled(
                self.lbl_foto.width(), self.lbl_foto.height(),
                Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.lbl_foto.setPixmap(pm)
            self.lbl_foto.setText("")
            self.b_foto_weg.setEnabled(True)
        else:
            set_placeholder(self.lbl_foto)
            self.b_foto_weg.setEnabled(False)

    def _lieferanten_laden(self, art):
        """Lieferanten-Baum mit Häkchen für verknüpfte."""
        if self._server_source:
            self.tv_lieferanten.clear()
            return
        from core.storage import load_lieferanten
        verknuepft = set(art.get("lieferanten") or [])
        self.tv_lieferanten.setSortingEnabled(False)
        self.tv_lieferanten.clear()
        alle = load_lieferanten()
        if not alle:
            self.lbl_lieferant_info.setText(
                "Noch keine Lieferanten angelegt – Lieferanten werden in "
                "Warenwirtschaft → Lieferanten verwaltet.")
        else:
            self.lbl_lieferant_info.setText(
                "Verknüpfte Lieferanten des Artikels (Häkchen setzen):")
        for l in alle:
            node = QTreeWidgetItem([
                "", l.get("lieferantennr", ""), l.get("name", ""),
                l.get("ort", ""),
                f"{l.get('zahlungsziel_tage', 0):g} Tage"])
            node.setCheckState(0, Qt.Checked
                               if l.get("name") in verknuepft
                               else Qt.Unchecked)
            node.setFlags(node.flags() | Qt.ItemIsUserCheckable)
            if str(l.get("status", "Aktiv")).lower() != "aktiv":
                node.setForeground(2, QColor("#8a8a8a"))
            self.tv_lieferanten.addTopLevelItem(node)
        self.tv_lieferanten.setSortingEnabled(True)

    def load_selected(self):
        sel = self.tree.selectedItems()
        if not sel:
            return
        if self._server_source:
            self._load_remote_product(sel[0].text(1))
            return
        name = sel[0].text(0)
        art, fingerprint = ArtikelRepository().hole(name)
        if not art:
            return
        self._original_name = art.get("name")
        self._original_fingerprint = fingerprint
        self.eigenschaften.laden(art.get("formular_werte"))
        self.e_artikelnr.setText(art.get("artikelnr", ""))
        self.e_name.setText(art.get("name", ""))
        self.e_ean.setText(art.get("ean", ""))
        self.e_beschreibung.setPlainText(art.get("beschreibung", ""))
        self.e_ek.setText(f"{art.get('ek_preis', 0):.2f}")
        self.e_vk.setText(f"{art.get('vk_preis', 0):.2f}")
        self.mwst_combo.setWert(art.get("mwst", 19))
        from pos.steuer_modus import variabel
        self.cb_steuer_verzehr.setChecked(variabel(art))
        self._kategorien_laden()
        self.c_warengruppe.setEditText(art.get("warengruppe")
                                       or art.get("kategorie") or "")
        self.c_einheit.setEditText(art.get("einheit") or "Stück")
        self.cb_pos.setChecked(art.get("pos_sichtbar", True))
        self.cb_aktiv.setChecked(art.get("aktiv", True))
        # Lager-Parameter
        if art.get("bestand") is None:
            self.cb_unbegrenzt.setChecked(True)
        else:
            self.cb_unbegrenzt.setChecked(False)
            self.e_bestand.setText(f"{art.get('bestand', 0):g}")
        minb = art.get("min_bestand")
        self.e_min.setText("" if minb is None else f"{minb:g}")
        melde = art.get("meldebestand")
        self.e_melde.setText("" if melde is None else f"{melde:g}")
        self._melde_vorschlag_anzeigen(self._ki_vorschlag(art.get("name", "")))
        maxb = art.get("maximalbestand")
        self.e_max.setText("" if maxb is None else f"{maxb:g}")
        self.e_stellplatz.setText(art.get("stellplatz", ""))
        self.e_mhd.setText(art.get("mhd", ""))
        self.cb_chargen.setChecked(bool(art.get("chargenpflicht")))
        # Logistik
        gewicht = art.get("gewicht")
        self.e_gewicht.setText("" if gewicht is None
                               else f"{gewicht:.2f}".replace(".", ","))
        self.e_hs.setText(art.get("hs_code", ""))
        self.e_ursprung.setText(art.get("ursprungsland", ""))
        self.c_gefahr.setEditText(art.get("gefahrenklasse", ""))
        # Lieferanten + Inventur + Foto
        self._lieferanten_laden(art)
        self._inventur_laden(art)
        self._foto_laden(art)
        self._panel_auf()
        self.detail_edit_mode.reset()
        self._aktualisiere_bearbeitungsaktionen()
        if self.verlauf.isVisible() and self.verlauf_folgt:
            self._verlauf_laden()

    # ---------------------------------------------------------- Duplizieren
    def _duplizieren(self):
        if self._server_source:
            return False
        sel = self.tree.selectedItems()
        if not sel:
            return
        self.load_selected()
        eigene_werte = self.eigenschaften.rohwerte()
        name = f"{self.e_name.text().strip()} (Kopie)"
        ek, vk = self.e_ek.text(), self.e_vk.text()
        kategorie = self.c_warengruppe.currentText()
        einheit = self.c_einheit.currentText()
        self.clear_form()
        self.e_name.setText(name)
        self.e_ek.setText(ek)
        self.e_vk.setText(vk)
        self.c_warengruppe.setEditText(kategorie)
        self.c_einheit.setEditText(einheit)
        self.eigenschaften.laden(eigene_werte)
        from core.storage import next_artikelnr_in
        self.e_artikelnr.setText(next_artikelnr_in(load_artikelstamm()))
        self._panel_auf()
        self.detail_edit_mode.reset()
        self.detail_edit_mode.set_editing(True)
        self.tabs.setCurrentIndex(0)
        self.e_name.setFocus()

    # ------------------------------------------------------------- Foto
    def foto_auswaehlen(self):
        if self._server_source:
            return False
        from settings import load_settings
        start = load_settings().get("letzter_bildordner", "")
        pfad, _ = QFileDialog.getOpenFileName(self, "Foto auswählen",
                                              start, BILD_FILTER)
        if not pfad:
            return
        self._neues_foto = pfad
        pm = QPixmap(pfad).scaled(
            self.lbl_foto.width(), self.lbl_foto.height(),
            Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.lbl_foto.setPixmap(pm)
        self.lbl_foto.setText("")
        self.b_foto_weg.setEnabled(True)

    def foto_entfernen(self):
        if self._server_source:
            return False
        self._neues_foto = ""   # Entfernen erst beim Speichern
        set_placeholder(self.lbl_foto)
        self.b_foto_weg.setEnabled(False)

    def _foto_uebernehmen(self, art):
        if self._server_source:
            return False
        if self._neues_foto is None:
            return
        if self._neues_foto == "":
            bild_entfernen(art)
            return
        from settings import load_settings, save_settings
        datei, fehler = bild_speichern(art, self._neues_foto)
        if fehler:
            QMessageBox.warning(self, "Artikelfoto",
                                f"Foto konnte nicht gespeichert werden:\n"
                                f"{fehler}")
        else:
            s = load_settings()
            s["letzter_bildordner"] = os.path.dirname(self._neues_foto)
            save_settings(s)

    # ---------------------------------------------------------- Speichern
    def _aktueller_benutzer(self):
        session = getattr(self.app, "session", None)
        return (getattr(session, "name", None) or
                getattr(session, "login", None) or "System")

    def _artikel_name_formular(self):
        return self.e_name.text().strip() or self._original_name

    def save_artikel(self):
        if self._server_source:
            if self._data_source.read_only or not self.app._shared_can_save_resource("products"):
                return False
            try:
                values = self._remote_values()
                if self._original_number:
                    if self._remote_baseline is None:raise ValueError("Serverwerte konnten nicht verlustfrei geladen werden.")
                    values={k:v for k,v in values.items() if k=="artikelnr" or self._remote_baseline.get(k)!=v}
                    if len(values)==1:return False
            except ValueError as exc:
                QMessageBox.warning(self, "Artikel", str(exc))
                return False
            return self.app._save_shared_product(values, self._original_number, self._original_fingerprint)
        try:
            eigene_werte = self.eigenschaften.werte()
        except ValueError as exc:
            self.tabs.setCurrentWidget(self.eigenschaften)
            QMessageBox.warning(self, "Eigenschaften", str(exc))
            return False
        name = self.e_name.text().strip()
        if not name:
            QMessageBox.information(self, "Artikel", "Bitte Bezeichnung eingeben.")
            return False
        try:
            mwst = self.mwst_combo.wert()
        except ValueError as exc:
            QMessageBox.warning(self, "Artikel", str(exc))
            self.mwst_combo.setFocus()
            return False
        try:
            ek = float(self.e_ek.text().replace(",", ".") or 0)
            vk = float(self.e_vk.text().replace(",", "."))
            bestand = None if self.cb_unbegrenzt.isChecked() \
                else float(self.e_bestand.text().replace(",", ".") or 0)
        except ValueError:
            QMessageBox.warning(self, "Artikel", "Preise/Bestand müssen Zahlen sein.")
            return False
        neu = {}
        lieferanten = []
        for i in range(self.tv_lieferanten.topLevelItemCount()):
            it = self.tv_lieferanten.topLevelItem(i)
            if it.checkState(0) == Qt.Checked and it.text(2):
                lieferanten.append(it.text(2))
        neu.update({
            "name": name,
            "artikelnr": self.e_artikelnr.text().strip()
            or neu.get("artikelnr", ""),
            "ean": self.e_ean.text().strip(),
            "beschreibung": self.e_beschreibung.toPlainText().strip(),
            "ek_preis": ek, "vk_preis": vk, "mwst": mwst,
            "bestand": bestand,
            "kategorie": self.c_warengruppe.currentText().strip(),
            "warengruppe": self.c_warengruppe.currentText().strip(),
            "einheit": self.c_einheit.currentText().strip() or "Stück",
            "pos_sichtbar": self.cb_pos.isChecked(),
            "steuer_umschaltbar": self.cb_steuer_verzehr.isChecked(),
            "aktiv": self.cb_aktiv.isChecked(),
            # Lager-Parameter
            "min_bestand": _f(self.e_min.text())
            if self.e_min.text().strip() else None,
            "meldebestand": _f(self.e_melde.text())
            if self.e_melde.text().strip() else None,
            "maximalbestand": _f(self.e_max.text())
            if self.e_max.text().strip() else None,
            "stellplatz": self.e_stellplatz.text().strip(),
            "mhd": self.e_mhd.text().strip(),
            "chargenpflicht": self.cb_chargen.isChecked(),
            # Logistik
            "gewicht": _f(self.e_gewicht.text())
            if self.e_gewicht.text().strip() else None,
            "hs_code": self.e_hs.text().strip(),
            "ursprungsland": self.e_ursprung.text().strip(),
            "gefahrenklasse": self.c_gefahr.currentText().strip(),
            "lieferanten": lieferanten,
            "formular_werte": eigene_werte,
        })

        try:
            artikel, delta = ArtikelService(session=getattr(getattr(self, "app", None), "session", None)).speichern(
                neu, original_name=self._original_name,
                erwartet=self._original_fingerprint,
                lagerort_id=self._standard_ort_id(),
                hauptlager_id=hauptlager_id(),
                lagerort_name=self._standard_ort_name(),
                benutzer=self._aktueller_benutzer())
        except (DatensatzKonflikt, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "Artikel speichern", str(exc))
            return False
        # Bilddateien können nicht Teil einer SQLite-Transaktion sein.
        # Nach dem Commit Bild schreiben und dessen Referenz gezielt speichern.
        repo = ArtikelRepository()
        vorherige_bildreferenz = artikel.get("bild")
        self._foto_uebernehmen(artikel)
        if artikel.get("bild") != vorherige_bildreferenz:
            try:
                ArtikelService(repo, session=getattr(getattr(self, "app", None), "session", None)).bildzuordnung_setzen(
                    name, artikel.get("bild"), erwartet=repo.hole(name)[1])
            except (DatensatzKonflikt, ValueError, RuntimeError) as exc:
                QMessageBox.warning(self, "Artikelfoto",
                    f"Artikel gespeichert, aber die Bildzuordnung konnte nicht "
                    f"gespeichert werden: {exc}")
        buchung = (f"  Einbuchung {delta:+g} -> '{self._standard_ort_name()}'"
                   if abs(delta) > 0.00001 else "")
        neu = artikel
        self._original_fingerprint = repo.hole(name)[1]
        self._original_name = name
        self._aktualisiere_bearbeitungsaktionen()
        self._neues_foto = None
        self.refresh()
        f = getattr(self.app, "refresh_artikel_combo", None)
        if callable(f):
            f()
        if getattr(self.app, "kasse_tab", None):
            self.app.kasse_tab.refresh_produkte()
        try:
            self.app.statusBar().showMessage(
                f"Artikel '{name}' ({neu['artikelnr']}) gespeichert."
                f"{buchung}", 4000)
        except Exception:
            pass
        # Auswahl/Verlauf/Inventur nachziehen
        treffer = self.tree.findItems(name, Qt.MatchExactly, 0)
        if treffer:
            self.tree.blockSignals(True)
            self.tree.setCurrentItem(treffer[0])
            self.tree.blockSignals(False)
        if self.verlauf.isVisible() and self.verlauf_folgt:
            self._verlauf_laden()
        if bestand is not None:
            self._inventur_laden(neu)
        return True

    def delete_artikel(self):
        if self._server_source:
            return False
        # Nicht den Namen eines ungespeicherten Entwurfs als Löschziel
        # verwenden. Nur ein bereits geladenes Original ist löschbar.
        name = self._original_name
        if not name:
            return
        if QMessageBox.question(self, "Löschen",
                                f"Artikel '{name}' löschen?") \
                != QMessageBox.Yes:
            return
        try:
            geloescht = ArtikelService(session=getattr(getattr(self, "app", None), "session", None)).loeschen(
                name, erwartet=self._original_fingerprint)
        except (DatensatzKonflikt, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "Artikel löschen", str(exc))
            return
        mgr = getattr(self.app, "undo_manager", None)
        if mgr is not None and geloescht:
            from core.undo import snapshot_artikel
            mgr.push(*snapshot_artikel(geloescht))
        self._panel_zu()
        self.clear_form()
        self.refresh()
        fn = getattr(self.app, "refresh_artikel_combo", None)
        if callable(fn):
            fn()

    # ------------------------------------------------------------- Baum
    def refresh(self, *_):
        q = self.e_search.text().strip().lower() \
            if hasattr(self, "e_search") else ""
        if self._server_source:
            if not self.detail_edit_mode.is_dirty():
                self._refresh_remote(q)
            return
        merke = self._original_name
        # Signale blockieren: tree.clear() feuert sonst itemSelection-
        # Changed (leer) und klappt das Detailpanel zu.
        items = []
        from ui import ribbon as _ribbon
        from ui.shell import svg_icon
        from core import storage as _storage
        from ui.collection_snapshot import geladene_liste
        artikel = geladene_liste(
            self, '_artikel_such_snapshot', _storage.ARTIKEL_PATH,
            load_artikelstamm)
        suchtexte = None
        if q:
            from ui.collection_snapshot import suchtexte_fuer_liste

            def artikelsuchtext(a):
                return (" ".join(str(a.get(k, "")) for k in
                                  ("name", "beschreibung", "artikelnr", "ean",
                                   "kategorie", "warengruppe", "stellplatz"))
                        + " " + " ".join(str(v) for v in
                                          (a.get("formular_werte") or {}).values()))

            suchtexte = suchtexte_fuer_liste(
                self, '_artikel_suchtexte', artikel, artikelsuchtext)
        for index, a in enumerate(artikel):
            if q and q not in suchtexte[index]:
                continue
            bestand = a.get("bestand")
            ek = a.get("ek_preis", 0) or 0
            vk = a.get("vk_preis", 0) or 0
            if a.get("ist_bundle") or a.get("komponenten"):
                mhd_txt = "aus Komponenten"
            else:
                mhd_txt = a.get("mhd") or "–"
            node = QTreeWidgetItem([
                a.get("name", ""),
                a.get("artikelnr", ""),
                a.get("stellplatz") or "–",
                mhd_txt,
                a.get("kategorie") or "",
                "∞" if bestand is None else f"{bestand:g}",
                f"{ek:.2f} €", f"{vk:.2f} €",
                "✔" if a.get("pos_sichtbar", True) else "✘"])
            if bestand is not None and bestand <= 0:
                node.setForeground(5, QColor("#e05c5c"))
            if a.get("chargenpflicht") and not a.get("mhd"):
                node.setForeground(3, QColor("#e0a35c"))
            if a.get("pos_sichtbar", True):
                node.setForeground(8, QColor("#4caf7d"))
            else:
                node.setForeground(8, QColor("#e05c5c"))
            if a.get("aktiv", True) is False:
                for c in range(9):
                    node.setForeground(c, QColor("#8a8a8a"))
                node.setToolTip(0, "Inaktiver (archivierter) Artikel")
            # Icon: Bundle -> Boxen, Foto -> Bild
            if a.get("ist_bundle") or a.get("komponenten"):
                node.setIcon(0, svg_icon(
                    _ribbon.ICONS["boxes"], "#34d399", 14))
            elif bild_pfad(a):
                node.setIcon(0, svg_icon(
                    _ribbon.ICONS["bild"], "#94a3b8", 14))
            items.append(node)
        # Ein Qt-Update statt Sortieren/Neuzeichnen pro Artikel.
        gefunden = ersetze_baumzeilen(self.tree, items,
                                    auswahl=merke or None, auswahl_spalte=0)
        if merke:
            if gefunden:
                if self.panel.isVisible():
                    self.load_selected()
            else:
                self._panel_zu()

    # ---------------------------------------------------------- Serverlesemodus
    def set_server_product_source(self, source):
        if not self._server_source:
            raise RuntimeError("Keine Server-Artikelansicht.")
        self.clear_server_product_view()
        self._data_source = source
        self._sync_server_native_actions()
        self.setEnabled(True)
        self.refresh()

    def clear_server_product_view(self):
        """Vor Firmenwechsel oder Abmeldung keinerlei alte Daten behalten."""
        if not self._server_source:
            return
        self._data_source.clear()
        self.detail_edit_mode.set_editing(False)
        self.detail_edit_mode.original.clear()
        if self.detail_manager.dialog is not None:
            self.detail_manager.dialog.reject()
        self._panel_zu()
        from PySide6.QtCore import QSignalBlocker
        with QSignalBlocker(self.tree):
            self.tree.clear()
        with QSignalBlocker(self.e_search):
            self.e_search.clear()
        self._clear_remote_fields()
        self._artikel_suchtexte = None
        self._artikel_such_snapshot = None
        self.setEnabled(False)

    def _clear_remote_fields(self):
        self._original_number = self._original_name = self._original_fingerprint = None
        self._remote_draft = False
        self._remote_baseline = None
        self._neues_foto = None
        for widget in (self.e_artikelnr, self.e_name, self.e_ean, self.e_beschreibung,
                       self.e_ek, self.e_vk, self.e_bestand, self.e_min, self.e_melde,
                       self.e_max, self.e_stellplatz, self.e_mhd, self.e_gewicht,
                       self.e_hs, self.e_ursprung):
            widget.clear()
        for widget in (self.c_warengruppe, self.c_einheit, self.c_gefahr, self.mwst_combo):
            widget.setEditText("")
        # Warengruppen sind betrieblich; darf auch nach Sperren nicht in
        # der geöffneten Auswahlliste der vorherigen Firma verbleiben.
        self.c_warengruppe.clear()
        for widget in (self.cb_steuer_verzehr, self.cb_pos, self.cb_aktiv, self.cb_chargen):
            widget.setTristate(True)
            widget.setCheckState(Qt.PartiallyChecked)
        self.cb_unbegrenzt.setTristate(True)
        self.cb_unbegrenzt.setCheckState(Qt.PartiallyChecked)
        self.cb_unbegrenzt.setEnabled(False)
        self.e_bestand.setEnabled(False)
        self._melde_vorschlag_anzeigen(None)
        self._foto_laden({})
        self.tv_lieferanten.clear()
        self.tv_inventur.clear()
        self.tv_verlauf.clear()
        self.eigenschaften.laden({})

    def _load_remote_product(self, number):
        art, revision = self._data_source.product(number)
        if art is None:
            self._panel_zu()
            self._clear_remote_fields()
            return
        self._clear_remote_fields()
        self._original_number = number
        self._original_name = art["name"]
        self._original_fingerprint = revision
        for field, widget in (("artikelnr", self.e_artikelnr), ("name", self.e_name),
                              ("ean", self.e_ean), ("hs_code", self.e_hs),
                              ("ursprungsland", self.e_ursprung)):
            widget.setText(art.get(field, ""))
        self.e_beschreibung.setPlainText(art.get("beschreibung", ""))
        for field, widget in (("warengruppe", self.c_warengruppe),
                              ("einheit", self.c_einheit), ("gefahrenklasse", self.c_gefahr)):
            widget.setEditText(art.get(field, ""))
        for field, widget in (("ek_preis", self.e_ek), ("vk_preis", self.e_vk),
                              ("min_bestand", self.e_min), ("meldebestand", self.e_melde),
                              ("maximalbestand", self.e_max), ("gewicht", self.e_gewicht)):
            if field in art:
                widget.setText(str(art[field]).replace(".", ","))
        if "mwst" in art:
            self.mwst_combo.setWert(art["mwst"])
        for field, widget in (("steuer_umschaltbar", self.cb_steuer_verzehr),
                              ("pos_sichtbar", self.cb_pos), ("aktiv", self.cb_aktiv),
                              ("chargenpflicht", self.cb_chargen)):
            if field in art:
                widget.setCheckState(Qt.Checked if art[field] else Qt.Unchecked)
        self._panel_auf()
        self._remote_editing(not self._data_source.read_only)
        try:self._remote_baseline=self._remote_values()
        except ValueError:self._remote_baseline=None

    def _remote_editing(self, enabled):
        # DetailEditMode restores previously remembered native controls.
        # The unsupported and immutable controls must stay blocked even after
        # an authorized user enters a new/editable article.
        self.detail_edit_mode.reset(bearbeitbar=bool(enabled))
        for widget in (self.b_foto, self.b_foto_weg, self.cb_unbegrenzt,
                       self.e_bestand, self.e_stellplatz, self.e_mhd, self.b_ki,
                       self.b_inventur_buchen, self.b_verlauf_csv):
            widget.setEnabled(False)
        self.e_artikelnr.setReadOnly(not enabled or bool(self._original_number))
        # reset() may have remembered controls disabled by read-only display;
        # enable only the known supported master fields.
        for widget in (self.e_name, self.e_ean, self.e_beschreibung,
                       self.e_ek, self.e_vk, self.e_min, self.e_melde, self.e_max,
                       self.e_gewicht, self.e_hs, self.e_ursprung, self.c_warengruppe,
                       self.c_einheit, self.c_gefahr, self.mwst_combo,
                       self.cb_steuer_verzehr, self.cb_pos, self.cb_aktiv, self.cb_chargen):
            widget.setEnabled(bool(enabled))
            if isinstance(widget, (QLineEdit, QPlainTextEdit)):
                widget.setReadOnly(not enabled)
            if isinstance(widget, QComboBox) and widget.lineEdit() is not None:
                widget.lineEdit().setReadOnly(not enabled)
                widget.lineEdit().setEnabled(bool(enabled))
        self.e_artikelnr.setEnabled(bool(enabled))
        if enabled:
            self.detail_edit_mode.register_aktiviert()
        self._aktualisiere_bearbeitungsaktionen()

    def _remote_values(self):
        art, _ = self._data_source.product(self._original_number)
        art = art or {}
        values = {"artikelnr": self.e_artikelnr.text().strip(),
                  "name": self.e_name.text().strip()}
        for field, text in (("ean", self.e_ean.text()),
                            ("beschreibung", self.e_beschreibung.toPlainText()),
                            ("hs_code", self.e_hs.text()), ("ursprungsland", self.e_ursprung.text()),
                            ("warengruppe", self.c_warengruppe.currentText()),
                            ("einheit", self.c_einheit.currentText()),
                            ("gefahrenklasse", self.c_gefahr.currentText())):
            if text.strip() or field in art:
                values[field] = text.strip()
        for field, widget in (("ek_preis", self.e_ek), ("vk_preis", self.e_vk),
                              ("min_bestand", self.e_min), ("meldebestand", self.e_melde),
                              ("maximalbestand", self.e_max), ("gewicht", self.e_gewicht)):
            text = widget.text().strip()
            if not text and field in art:
                raise ValueError("Vorhandener Zahlenwert kann nicht entfernt werden: " + field)
            if text:
                try:
                    values[field] = float(text.replace(",", "."))
                except ValueError as exc:
                    raise ValueError("Ungültiger Zahlenwert: " + field) from exc
        if self.mwst_combo.currentText().strip():
            values["mwst"] = self.mwst_combo.wert()
        elif "mwst" in art:
            raise ValueError("Vorhandener Steuersatz kann nicht entfernt werden.")
        for field, widget in (("steuer_umschaltbar", self.cb_steuer_verzehr),
                              ("pos_sichtbar", self.cb_pos), ("aktiv", self.cb_aktiv),
                              ("chargenpflicht", self.cb_chargen)):
            if widget.checkState() != Qt.PartiallyChecked:
                values[field] = widget.isChecked()
        return values

    def select_server_product(self, number):
        """Nur nach bestätigtem API-Write den gewünschten Datensatz laden."""
        if not self._server_source:
            return False
        self.detail_edit_mode.set_editing(False)
        self._remote_draft = False
        self._original_number = number
        from PySide6.QtCore import QSignalBlocker
        with QSignalBlocker(self.e_search):
            self.e_search.clear()
        self._refresh_remote("")
        return self._original_number == number

    def _refresh_remote(self, query):
        rows = []
        for art in self._data_source.products():
            if query not in " ".join(str(v) for v in art.values()).lower():
                continue
            def price(key):
                return f"{art[key]:.2f} €" if key in art else "—"
            node = QTreeWidgetItem([art["name"], art["artikelnr"], "—", "—",
                                   art.get("warengruppe", ""), "—",
                                   price("ek_preis"), price("vk_preis"),
                                   ("✓" if art["pos_sichtbar"] else "✗")
                                   if "pos_sichtbar" in art else "—"])
            rows.append(node)
        number = self._original_number
        found = ersetze_baumzeilen(self.tree, rows, auswahl=number, auswahl_spalte=1)
        if found:
            self._load_remote_product(number)
        else:
            self._panel_zu()
            self._clear_remote_fields()

    # ---------------------------------------------------------- Inventur
    def _inventur_laden(self, art):
        if self._server_source:
            self.tv_inventur.clear()
            return
        self.tv_inventur.blockSignals(True)
        self.tv_inventur.setSortingEnabled(False)
        self.tv_inventur.clear()
        if art and art.get("bestand") is not None:
            for o in load_lagerorte():
                soll = artikel_an_ort(art, o["id"]) or 0
                node = QTreeWidgetItem([o["name"], f"{soll:g}",
                                        f"{soll:g}", "0"])
                node.setData(0, Qt.UserRole, o["id"])
                node.setFlags(node.flags() | Qt.ItemIsEditable)
                self.tv_inventur.addTopLevelItem(node)
        self.tv_inventur.setSortingEnabled(True)
        self.tv_inventur.blockSignals(False)

    def _inventur_zelle(self, item, col):
        if col != 2:
            return
        try:
            ist = _f(item.text(2))
            soll = _f(item.text(1))
        except Exception:
            return
        item.setText(3, f"{ist - soll:g}")
        item.setForeground(3, QColor(
            "#e0a35c" if abs(ist - soll) > 0.0001 else "#8a8a8a"))

    def _inventur_buchen(self):
        if self._server_source:
            return False
        name = self._original_name
        if not name:
            return QMessageBox.information(
                self, "Inventur", "Bitte einen gespeicherten Artikel wählen.")
        grund = self.e_inventur_grund.text().strip() or "Inventur"
        zaehlungen = []
        for i in range(self.tv_inventur.topLevelItemCount()):
            it = self.tv_inventur.topLevelItem(i)
            zaehlungen.append({
                "ort_id": it.data(0, Qt.UserRole),
                "ort_name": it.text(0),
                "soll": it.text(1).replace(",", "."),
                "ist": it.text(2).replace(",", "."),
            })
        try:
            artikel, n = ArtikelService(session=getattr(getattr(self, "app", None), "session", None)).inventur(
                name, zaehlungen, erwartet=self._original_fingerprint,
                hauptlager_id=hauptlager_id(), grund=grund,
                benutzer=self._aktueller_benutzer())
        except (DatensatzKonflikt, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "Inventur", str(exc))
            return
        self._original_fingerprint = ArtikelRepository().hole(name)[1]
        self.refresh()
        self._inventur_laden(artikel)
        if n:
            QMessageBox.information(
                self, "Inventur", f"{n} Differenzbuchungen für '{name}' verbucht.")

    # ------------------------------------------------------------ Verlauf
    def verlauf_einblenden(self):
        if self._server_source:
            return False
        """Historie-Tab anzeigen (Auswahl/Kontextmenü) und füllen."""
        self.verlauf_folgt = True
        self._panel_auf()
        self.tabs.setCurrentWidget(self.verlauf)
        self._verlauf_laden()

    def _verlauf_artikel_name(self):
        sel = self.tree.selectedItems()
        if sel:
            return sel[0].text(0)
        return self.e_name.text().strip() or None

    def _verlauf_laden(self):
        if self._server_source:
            self.tv_verlauf.clear()
            return
        """Journal-Einträge für den gewählten Artikel anzeigen."""
        name = self._verlauf_artikel_name()
        self.tv_verlauf.setSortingEnabled(False)
        self.tv_verlauf.clear()
        if not name:
            self.lbl_verlauf.setText("Kein Artikel ausgewählt")
            return
        self.lbl_verlauf.setText(
            f"Bewegungen zu '{name}' (neueste zuerst) – Quelle: "
            "Warenwirtschaft → Lagerjournal")
        eintraege = [e for e in load_journal()
                     if (e.get("artikel") or "").lower() == name.lower()]
        if not eintraege:
            node = QTreeWidgetItem(
                ["", "—", "Keine Bewegungen erfasst", "", "", ""])
            node.setForeground(2, QColor("#8a8a8a"))
            self.tv_verlauf.addTopLevelItem(node)
            return
        saldo = 0.0
        for e in reversed(eintraege[-500:]):
            saldo += float(e.get("menge") or 0)
            node = QTreeWidgetItem([
                e.get("zeit", ""), e.get("typ", ""),
                e.get("lagerort", "") or "-",
                f"{e.get('menge', 0):+g}",
                f"{e.get('wert', 0):+.2f} EUR",
                e.get("benutzer", "") or ""])
            node.setForeground(3, QColor(
                "#4caf7d" if (e.get("menge") or 0) > 0 else "#e05c5c"))
            self.tv_verlauf.addTopLevelItem(node)
        info = QTreeWidgetItem([
            "", "Summe", "", f"{saldo:+g}", "", ""])
        f = QFont()
        f.setBold(True)
        info.setFont(1, f)
        info.setFont(3, f)
        info.setForeground(3, QColor("#6fbf92"))
        self.tv_verlauf.addTopLevelItem(info)

    def _verlauf_export(self):
        if self._server_source:
            return False
        """Bewegungen des gewählten Artikels als CSV-Datei speichern."""
        name = self._verlauf_artikel_name()
        if not name:
            QMessageBox.information(
                self, "Artikel-Verlauf",
                "Kein Artikel ausgewählt – nichts zu exportieren.")
            return
        eintraege = [e for e in load_journal()
                     if (e.get("artikel") or "").lower() == name.lower()]
        if not eintraege:
            QMessageBox.information(
                self, "Artikel-Verlauf",
                f"Keine Bewegungen für '{name}' erfasst.")
            return
        import re as _re
        from datetime import datetime as _dt
        slug = _re.sub(r'[^\w\- ]+', '', name).strip().replace(' ', '_') \
            or "artikel"
        stamp = _dt.now().strftime("%y%m%d-%H%M")
        vorgabe = os.path.join(os.path.expanduser("~"), "Desktop",
                               f"Verlauf_{slug}_{stamp}.csv")
        if not os.path.isdir(os.path.dirname(vorgabe)):
            vorgabe = os.path.join(os.path.expanduser("~"),
                                   f"Verlauf_{slug}_{stamp}.csv")
        pfad, _ = QFileDialog.getSaveFileName(
            self, "Artikel-Verlauf exportieren", vorgabe,
            "CSV-Datei (*.csv)")
        if not pfad:
            return
        if not pfad.lower().endswith(".csv"):
            pfad += ".csv"
        saldo = 0.0
        try:
            with open(pfad, "w", encoding="utf-8-sig", newline="") as fh:
                w = csv.writer(fh, delimiter=";")
                w.writerow(["Zeitpunkt", "Vorgang", "Lagerort", "Menge",
                            "Wert (EUR)", "Benutzer", "Artikel"])
                for e in reversed(eintraege):
                    m = float(e.get("menge") or 0)
                    saldo += m
                    w.writerow([e.get("zeit", ""), e.get("typ", ""),
                                e.get("lagerort", "") or "",
                                f"{m:+g}",
                                f"{float(e.get('wert') or 0):.2f}"
                                .replace(".", ","),
                                e.get("benutzer", "") or "", name])
                w.writerow(["", "Summe", "", f"{saldo:+g}", "", ""])
        except OSError as exc:
            QMessageBox.warning(
                self, "Artikel-Verlauf",
                f"Speichern fehlgeschlagen:\n{exc}")
            return
        try:
            self.app.statusBar().showMessage(
                f"Verlauf exportiert: {pfad} ({len(eintraege)} Bewegungen)",
                6000)
        except Exception:
            pass
