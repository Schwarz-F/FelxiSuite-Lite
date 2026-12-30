"""Tab 'Kunden' – Kundenverwaltung im Listen/Detail-Layout.

Aufbau (angelehnt an klassische Warenwirtschafts-UIs):
- Werkzeugleiste oben: Hinzufügen / Speichern / Löschen / Aktualisieren /
  Historie + Filter
- Große Kundentabelle in der Mitte
- Detailbereich unten: Kunde | Kontakt | Notiz | Dateien
- USt-IdNr. mit VIES-Prüfung (nur sichtbar bei Kundentyp 'Geschäft')
Bestehende Funktionen (SEPA-Mandat, Kauf auf Rechnung) bleiben erhalten.

Registriert auf app: refresh_kunden_view.
"""
import os
import shutil
from datetime import datetime

from PySide6.QtCore import Qt, QEvent
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout,
                               QFormLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QPushButton, QCheckBox,
                               QGroupBox, QTreeWidget, QTreeWidgetItem,
                               QHeaderView, QAbstractItemView, QMessageBox,
                               QFileDialog, QComboBox, QListWidget,
                               QListWidgetItem, QSplitter, QDialog, QTabWidget,
                               QTabBar, QSpinBox, QDoubleSpinBox, QSizePolicy,
                               QToolButton, QMenu)

from core import kontakte as kontakt_store
from core import kunden_scope
from core.kunden_adresse import LAENDER, adressfelder, adresszeilen
from application.kunden_service import KundenService
from core.record_operations import DatensatzKonflikt
from core.normalized_store import _digest
from ui.placeholder_images import set_placeholder
from core.storage import load_profiles, load_last_profile_name
from core.storage import (load_kunden, save_kunden, store_mandat_file,
                          data_dir)
from ui.sizing import editable_columns, fit_to_screen
from ui.tree_bulk_update import ersetze_baumzeilen
from ui.adaptive_master_detail import splitter_ausrichtung_anpassen

ANREDEN = ["", "Herr", "Frau", "Firma", "Divers"]


from ui.literal_tabs import LiteralTabWidget as QTabWidget


class _KundenStammBlock(QGroupBox):
    """Logo und Felder bleiben auch in schmalen Dialogen im selben Block."""
    def resizeEvent(self, event):
        super().resizeEvent(event)
        from PySide6.QtWidgets import QBoxLayout
        self.layout().setDirection(QBoxLayout.LeftToRight if event.size().width() >= 545
                                   else QBoxLayout.BottomToTop)


class _KundenKontaktSplit(QSplitter):
    def resizeEvent(self, event):
        richtung = Qt.Horizontal if event.size().width() >= 500 else Qt.Vertical
        if richtung != self.orientation():
            self.setOrientation(richtung)
        super().resizeEvent(event)


def _kunden_aktion(name, symbol, slot, *, gefahr=False):
    from ui.shell import svg_icon
    from ui.ribbon import ICONS
    button = QPushButton()
    button.setProperty("class", "danger" if gefahr else "secondary")
    button.setFixedSize(32, 30)
    button.setIcon(svg_icon(ICONS[symbol], "#dedede", 17))
    button.setToolTip(name)
    button.setAccessibleName(name)
    button.clicked.connect(slot)
    return button


class KundenTab(QWidget):
    def __init__(self, app, *, data_source=None):
        super().__init__()
        self.setMinimumSize(1, 1)
        self.app = app
        self._data_source = data_source
        self._server_source = data_source is not None
        self._source_read_only = bool(self._server_source and data_source.read_only)
        self._server_form_baseline = None
        self._mandat_datei = None
        self._original_name = None
        self._original_nr = None
        self._loaded_version = None
        self.kunden_service = (None if self._server_source else
                               KundenService(session=getattr(app, "session", None)))
        self._kontakt_id = None
        outer = QVBoxLayout(self)
        from ui.tabellen_seitenlayout import tabellen_seitenrand
        tabellen_seitenrand(outer, oben=12, unten=12)
        outer.setSpacing(12)

        # ================= Werkzeugleiste =================
        tools = QHBoxLayout()
        b_add = QPushButton("Hinzufügen")
        b_add.clicked.connect(self.neu)
        b_add.setProperty("_dyn", True)
        self.b_add = b_add          # Ribbon: 'Neu' übernimmt diese Aktion
        self.b_save = QPushButton("Speichern / Ändern")
        self.b_save.clicked.connect(self.save_kunde)
        self.b_save.setProperty("_dyn", True)
        self.b_del = QPushButton("Löschen")
        self.b_del.setProperty("class", "danger")
        self.b_del.clicked.connect(self.delete_kunde)
        self.b_del.setProperty("_dyn", True)
        b_hist = QPushButton("Historie")
        b_hist.setProperty("class", "secondary")
        b_hist.clicked.connect(self._historie)
        self.b_hist = b_hist        # Ribbon: 'Historie'-Gruppe doppelt
        # Keine doppelten Aktionsbuttons: Neu, Speichern, Löschen,
        # Aktualisieren und Historie liegen bereits im zentralen Ribbon.
        # Die Widget-Referenzen bleiben für bestehende Aufrufer bestehen,
        # werden aber bewusst nicht in die Kundenoberfläche eingefügt.
        for hidden_button in (self.b_add, self.b_save, self.b_del, self.b_hist):
            hidden_button.setParent(self)  # nicht als eigenständiges Fenster öffnen
            hidden_button.hide()
        self._suche_label = QLabel("Kunden suchen:")
        tools.addWidget(self._suche_label)
        self.e_search = QLineEdit()
        self.e_search.setProperty("glasSuchfeld", True)
        self.e_search.setMinimumWidth(110)
        self.e_search.setMaximumWidth(320)
        self.e_search.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.e_search.setPlaceholderText("Name, Kundennummer, Ort …")
        self.e_search.textChanged.connect(self.refresh)
        tools.addWidget(self.e_search, 1)
        self._firma_label = QLabel("Unternehmen:")
        tools.addWidget(self._firma_label)
        self.firmen_filter = QComboBox()
        self.firmen_filter.setProperty("glasSuchfeld", True)
        self.firmen_filter.setMinimumWidth(130)
        self.firmen_filter.setMaximumWidth(250)
        self.firmen_filter.setToolTip("Kunden nach zugeordnetem Unternehmen filtern")
        self.firmen_filter.currentIndexChanged.connect(self._firmenfilter_gewechselt)
        tools.addWidget(self.firmen_filter)
        self.archiv_filter = QComboBox()
        self.archiv_filter.setProperty("glasSuchfeld", True)
        self.archiv_filter.addItem("Aktiv", "aktiv")
        self.archiv_filter.addItem("Archiviert", "archiv")
        self.archiv_filter.addItem("Alle Status", "alle")
        self.archiv_filter.currentIndexChanged.connect(self.refresh)
        tools.addWidget(self.archiv_filter)
        # Kompatibilitätsattribut: kein zusätzlicher Ansicht-Filter im UI.
        self._ansicht_label = QLabel()
        self.ansicht_modus = QComboBox()
        self.ansicht_modus.addItem("Einfach", "einfach")
        self.ansicht_modus.addItem("Erweitert", "erweitert")
        self.ansicht_modus.setToolTip("Erweiterte Stammdatenfelder und Register anzeigen")
        self.ansicht_modus.currentIndexChanged.connect(self._ansicht_gewechselt)
        # Ansichtsmodus ist ausschliesslich eine Ribbon-Funktion, kein Filter.
        self._ansicht_label.hide()
        self.ansicht_modus.hide()
        # Für kleine Fenster bleiben ALLE Filter über ein Menü zugänglich.
        # Die QComboBoxen sind die einzige Zustandsquelle; Menüeinträge
        # wählen lediglich deren Index (inklusive bestehender Signale).
        self.filter_menu_button = QToolButton(self)
        self.filter_menu_button.setText("Filter ▾")
        self.filter_menu_button.setToolTip("Unternehmen und Archivstatus wählen")
        self.filter_menu_button.setPopupMode(QToolButton.InstantPopup)
        self.filter_menu = QMenu(self.filter_menu_button)
        # Die Untermenüs bekommen explizit einen dauerhaften QObject-Parent.
        # Besonders unter Windows/Python 3.14 darf QMenu.clear() nicht bei
        # jedem Öffnen die C++-Untermenüs wieder zerstören: Bereits geholte
        # QAction.menu()-Wrapper würden dadurch ungültig.
        self._filter_submenus = []
        for titel in ("Unternehmen", "Status"):
            untermenue = QMenu(titel, self.filter_menu)
            self.filter_menu.addMenu(untermenue)
            self._filter_submenus.append(untermenue)
        self.filter_menu.aboutToShow.connect(self._filter_menu_aufbauen)
        self.filter_menu_button.setMenu(self.filter_menu)
        tools.addWidget(self.filter_menu_button)
        # Registerauswahl auf derselben Höhe wie die Suchleiste: spart
        # eine komplette Zeile im Detailpanel.
        self.tab_selector = QTabBar()
        self.tab_selector.setExpanding(False)
        self.tab_selector.setUsesScrollButtons(True)
        self.tab_selector.setDocumentMode(True)
        from ui.flat_detail_tabs import ohne_register_trennlinie
        ohne_register_trennlinie(self.tab_selector)
        self.tab_selector.currentChanged.connect(self._register_gewechselt)
        # Die Registerleiste gehört nur zur rechten Detailhälfte,
        # nicht über die gesamte (verschiebbare) Tabelle.
        tools.addStretch()
        # Fachliche Stammdatenregister bleiben zugänglich; die vom
        # Daten-Designer verwalteten Felder/Tabs richten sich nach dem Modus.
        self._typ_filter = "alle"
        outer.addLayout(tools)

        # ================= Tabelle + Details im Splitter =================
        # Kleine Fenster: Nur Tabelle + Details scrollen (Werkzeugleiste
        # bleibt immer sichtbar). Der Splitter behält seine Mindesthöhen,
        # der Scrollbereich macht sie erreichbar.
        # Gleiche Master-Detail-Anordnung wie die vereinfachte WWS.
        # Kein äußerer Scrollcontainer: Baum und Detail-Tabs behalten
        # ihre Höhen und skalieren beim Fenster-Resize ordentlich.
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(2)
        self.splitter = split
        outer.addWidget(split, 1)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(13)
        self.tree.setHeaderLabels(
            ["Kundennummer", "Empfänger", "Straße, Hausnummer", "PLZ",
             "Ort", "Land", "Anrede", "Ansprechpartner", "E-Mail",
             "Telefon", "Unternehmen", "Sichtbar in", "Status"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setSortingEnabled(True)
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        # Die responsive Spaltenlogik darf nicht von einem zusätzlichen
        # einmaligen ResizeToContents- oder Stretch-Controller überstimmt werden.
        from ui.responsive_tables import dynamische_spalten
        dynamische_spalten(self.tree, mindestbreite=95)
        # Rechtsklick -> Spalten ein-/ausblenden (persistiert)
        if self._server_source:
            for i in range(self.tree.columnCount()):
                self.tree.setColumnHidden(i, i not in (0,1,4,10,12))
        else:
            try:
                from ui.spalten_wahl import installiere_spaltenwahl
                installiere_spaltenwahl(
                    self.tree, "kunden.liste",
                    default_sichtbar=("Kundennummer", "Empfänger", "Ort",
                                     "Unternehmen", "Übergreifend", "Status"))
            except Exception:
                pass
        # Mindesthöhe: bei kleinen Fenstern scrollt der umgebende
        # Scrollbereich, statt die Tabelle zusammenzudrücken.
        self.tree.setMinimumHeight(260)
        self.tree.itemSelectionChanged.connect(self._auswahl_geaendert)
        self.tree.viewport().installEventFilter(self)
        # Tastatur: Eingabe lädt den Kunden ins Formular, Entf löscht
        # (mit Bestätigung) - nur wenn der Baum den Fokus hat.
        from ui.context_menu import attach_keyboard_navigation
        attach_keyboard_navigation(self.tree,
                                   on_open=self.load_selected,
                                   on_delete=self.delete_kunde)
        from ui.context_menu import attach_standard_context_menu
        attach_standard_context_menu(
            self.tree,
            actions=[
                ("Neuer Kunde", self.neu),
                ("Kundenformular füllen", self.load_selected),
                None,
                ("Kunde speichern", self.save_kunde,
                 lambda: bool(self.e_name.text().strip())),
                ("Kunde löschen", self.delete_kunde,
                 lambda: bool(self._selected_kunde())),
            ])
        split.addWidget(self.tree)

        # ---------------- Rechter Detailbereich mit Registerkarten ----------------
        detail_host = QWidget()
        detail_host.setObjectName('stammdatenDetailHost')
        # Derselbe Panel-Hintergrund wie in Personal/WWS. Transparent
        # zeigte bislang die dunklere Fensterfläche durch den Kundeneditor.
        # Theme-Farben kommen zentral aus app_styles/qss_builder.
        detail_host.setAutoFillBackground(True)
        self.detail_host = detail_host
        details = QVBoxLayout(detail_host)
        details.setContentsMargins(6, 2, 8, 8)
        details.setSpacing(2)
        tab_row = QHBoxLayout()
        tab_row.setContentsMargins(0, 0, 0, 0)
        tab_row.setSpacing(8)
        tab_row.addWidget(self.tab_selector, 1)
        # Kein zweiter Modusschalter im Detailbereich (nur Ribbon).
        details.addLayout(tab_row)
        self.detail_tabs = QTabWidget()
        self.detail_tabs.setObjectName("segmented")
        self.detail_tabs.tabBar().setFixedHeight(0)
        self.detail_tabs.tabBar().hide()
        ohne_register_trennlinie(self.detail_tabs)
        self.detail_tabs.currentChanged.connect(self._detail_tab_gewechselt)
        details.addWidget(self.detail_tabs, 1)

        # --- Kunde ---
        gb_k = _KundenStammBlock("Kunde")
        kunden_felder = QWidget(gb_k)
        kunden_felder.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        fk = QFormLayout(kunden_felder)
        self._kunden_adressform = fk
        fk.setRowWrapPolicy(QFormLayout.WrapLongRows)
        fk.setHorizontalSpacing(12)
        from ui.responsive_forms import DETAIL_FELDABSTAND, detail_gruppentrenner
        fk.setVerticalSpacing(DETAIL_FELDABSTAND)
        fk.setContentsMargins(0, 0, 0, 0)
        self.e_kundennr = QLineEdit()
        self.e_kundennr.setReadOnly(True)
        self.e_kundennr.setFixedWidth(110)
        krow = QHBoxLayout()
        krow.setSpacing(10)
        krow.addWidget(self.e_kundennr)
        self.typ_combo = QComboBox()
        self.typ_combo.addItems(["Privat", "Geschäft"])
        krow.addWidget(self.typ_combo)
        krow.addStretch()
        fk.addRow("Kundennummer:", krow)
        self.e_unternehmen = QComboBox()
        self.e_unternehmen.setMinimumWidth(0)
        self.e_unternehmen.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.e_unternehmen.setToolTip("Unternehmen auswählen oder 'Alle Unternehmen' für globale Sichtbarkeit")
        fk.addRow("Zugeordnet zu:", self.e_unternehmen)
        self.cb_lieferant = QCheckBox("Kann auch als Lieferant ausgewählt werden")
        self.cb_lieferant.setObjectName("kundenKannAlsLieferant")
        self.cb_lieferant.setToolTip("Der Kunde wird als aktuelle Referenz im Lieferantenpicker angeboten; es entsteht kein zweiter Stammdatensatz.")
        fk.addRow("", self.cb_lieferant)

        # USt-IdNr. (nur bei Geschäftskunden sichtbar)
        self.lbl_ustid = QLabel("USt-IdNr.:")
        urow = QHBoxLayout()
        urow.setSpacing(8)
        self.e_ustid = QLineEdit()
        self.e_ustid.setPlaceholderText("z. B. DE123456789")
        self.b_ust = QPushButton("Prüfen")
        self.b_ust.setProperty("class", "secondary")
        self.b_ust.clicked.connect(self._ustid_pruefen)
        urow.addWidget(self.e_ustid, 1)
        urow.addWidget(self.b_ust)
        fk.addRow(self.lbl_ustid, urow)
        self.typ_combo.currentTextChanged.connect(self._typ_changed)

        detail_gruppentrenner(fk)
        self.e_name = QLineEdit()
        self.e_name2 = QLineEdit()
        self.e_name2.setPlaceholderText("Namenszusatz / 2. Zeile (optional)")
        fk.addRow("Empfänger:", self.e_name)
        fk.addRow("", self.e_name2)
        self.e_strasse = QLineEdit()
        fk.addRow("Straße, Hausnummer:", self.e_strasse)
        self.e_adresszusatz = QLineEdit()
        self.e_adresszusatz.setPlaceholderText("z. B. Gebäude, Etage oder Postfachzusatz")
        fk.addRow("Adresszusatz:", self.e_adresszusatz)
        prow = QHBoxLayout()
        prow.setSpacing(8)
        self.e_plz = QLineEdit()
        self.e_plz.setFixedWidth(80)
        prow.addWidget(self.e_plz)
        prow.addWidget(QLabel("Ort:"))
        self.e_ort = QLineEdit()
        prow.addWidget(self.e_ort, 1)
        fk.addRow("PLZ:", prow)
        self.land_combo = QComboBox()
        self.land_combo.setEditable(True)
        self.land_combo.addItems(LAENDER)
        fk.addRow("Land:", self.land_combo)
        detail_gruppentrenner(fk)
        self.e_email = QLineEdit()
        self.e_email.setObjectName("kundenRechnungsEmail")
        self.e_email.setPlaceholderText("rechnungen@beispiel.de")
        self.e_email.setToolTip("E-Mail-Adresse des Kunden für Rechnungen und E-Rechnungen")
        fk.addRow("E-Mail-Adresse:", self.e_email)
        self.e_telefon = QLineEdit()
        fk.addRow("Telefon:", self.e_telefon)
        detail_gruppentrenner(fk)
        self.cb_lieferadresse = QCheckBox("Abweichende Lieferadresse")
        fk.addRow("", self.cb_lieferadresse)
        self._lieferblock = QGroupBox("Lieferempfänger und Anschrift")
        liefer = QFormLayout(self._lieferblock)
        liefer.setContentsMargins(10, 10, 10, 8)
        liefer.setHorizontalSpacing(12)
        liefer.setVerticalSpacing(6)
        liefer.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self._lieferfelder = {}
        for key, label in (("anrede", "Anrede"), ("name", "Empfänger"), ("name2", "Namenszusatz"),
                           ("strasse", "Straße, Hausnummer"), ("adresszusatz", "Adresszusatz"),
                           ("plz", "PLZ"), ("ort", "Ort"), ("land", "Land")):
            if key in ("anrede", "land"):
                feld = QComboBox()
                feld.setEditable(True)
                feld.addItems(ANREDEN if key == "anrede" else ["", *LAENDER])
                feld.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            else:
                feld = QLineEdit()
            feld.setAccessibleName("Lieferadresse: " + label)
            self._lieferfelder[key] = feld
            if key not in ("plz", "ort"):
                liefer.addRow(label + ":", feld)
            elif key == "ort":
                zeile = QHBoxLayout()
                zeile.setSpacing(8)
                plz = self._lieferfelder["plz"]
                plz.setMaximumWidth(80)
                zeile.addWidget(plz)
                ort_label = QLabel("Ort:")
                ort_label.setBuddy(feld)
                zeile.addWidget(ort_label)
                zeile.addWidget(feld, 1)
                liefer.addRow("PLZ:", zeile)
        self.e_lieferadresse = QPlainTextEdit()
        self.e_lieferadresse.setMaximumHeight(70)
        self.e_lieferadresse.setPlaceholderText("Vorhandener Freitext, falls noch nicht aufgeteilt")
        liefer.addRow("Bisherige Anschrift:", self.e_lieferadresse)
        self._lieferform = liefer
        liefer.setRowVisible(self.e_lieferadresse, False)
        fk.addRow(self._lieferblock)
        self.cb_lieferadresse.toggled.connect(lambda sichtbar: fk.setRowVisible(self._lieferblock, sichtbar))
        fk.setRowVisible(self._lieferblock, False)
        # Firmenlogo gehört zu den Stammdaten (statt als Fremdblock über
        # der Dateiliste zu stehen), nach dem Vorbild der Artikelverwaltung.
        stamm_page = QWidget()
        # Vertical root is required: user-defined fields attach below the
        # main form instead of becoming an accidental third horizontal pane.
        stamm_outer = QVBoxLayout(stamm_page)
        stamm_outer.setContentsMargins(0, 0, 0, 0)
        stamm_outer.setSpacing(4)
        from PySide6.QtWidgets import QBoxLayout
        stamm_row = QBoxLayout(QBoxLayout.TopToBottom, gb_k)
        stamm_row.setContentsMargins(10, 12, 10, 8)
        stamm_row.setSpacing(12)
        self.logo_vorschau = QLabel("")
        self.logo_vorschau.setObjectName("kundenLogoVorschau")
        self.logo_vorschau.setAlignment(Qt.AlignCenter)
        self.logo_vorschau.setFixedSize(136, 112)
        self.logo_vorschau.setStyleSheet(
            "QLabel#kundenLogoVorschau { border: 1px dashed palette(mid); "
            "border-radius: 7px; background: palette(base); color: palette(placeholder-text); }")
        self._logo_pfad = ""
        from ui.bild_aktionen import BildAktionen
        logo_host = BildAktionen(self.logo_vorschau, self.logo_waehlen,
                                 self.logo_entfernen, titel="Logo")
        stamm_row.addWidget(kunden_felder, 1)
        stamm_row.addWidget(logo_host, 0, Qt.AlignTop | Qt.AlignRight)
        if self._server_source:
            logo_host.hide()
            fk.setRowVisible(self.cb_lieferadresse, False)
            supported=bool(getattr(self._data_source,"supplier_references",False))
            fk.setRowVisible(self.cb_lieferant,supported)
            self.cb_lieferant.setToolTip("Zentrale Lieferantenreferenz; Einkaufs- und Kreditorenverknuepfung folgt.")
            fk.setRowVisible(self._lieferblock, False)
            self.e_unternehmen.setEnabled(False)
        stamm_outer.addWidget(gb_k)
        stamm_outer.addStretch(1)
        from ui.responsive_forms import form_scroll
        self.detail_tabs.addTab(form_scroll(stamm_page, rahmen=False, detail=True), "Stammdaten")

        # Vorgänge direkt beim Kunden, statt nur im modalen Historie-Dialog.
        vorg_page = QWidget()
        vorg_layout = QVBoxLayout(vorg_page)
        vorg_layout.setContentsMargins(0, 0, 0, 0)
        vorg_layout.setSpacing(0)
        self.vorgaenge_tabelle = QTreeWidget()
        self.vorgaenge_tabelle.setObjectName("kundenVorgaenge")
        self.vorgaenge_tabelle.setColumnCount(5)
        self.vorgaenge_tabelle.setHeaderLabels(
            ["Beleg-Nr.", "Typ", "Datum", "Betrag", "Status"])
        self.vorgaenge_tabelle.setRootIsDecorated(False)
        self.vorgaenge_tabelle.setAlternatingRowColors(True)
        for spalte in range(5):
            self.vorgaenge_tabelle.header().setSectionResizeMode(
                spalte, QHeaderView.Stretch if spalte == 1 else QHeaderView.ResizeToContents)
        self.vorgaenge_tabelle.itemDoubleClicked.connect(self._vorgang_vorschau)
        vorg_layout.addWidget(self.vorgaenge_tabelle, 1)
        self.vorgaenge_tab_index=self.detail_tabs.addTab(vorg_page, "Vorgänge")
        if self._server_source:
            self.detail_tabs.currentChanged.connect(self._server_history_tab_changed)

        # Abrechnungs- und SEPA-Angaben bewusst aus dem Stammdaten-Tab
        # ausgelagert: alle primären Eingaben passen ohne Scrollen hinein.
        gb_billing = QGroupBox("Bank & SEPA")
        fbilling = QFormLayout(gb_billing)
        fbilling.setRowWrapPolicy(QFormLayout.WrapLongRows)
        fbilling.setHorizontalSpacing(12)
        fbilling.setVerticalSpacing(9)
        self.cb_rechnung = QCheckBox("Kauf auf Rechnung erlaubt")
        mrow = QHBoxLayout()
        self.cb_sepa = QCheckBox("SEPA-Mandat")
        self.e_iban = QLineEdit()
        self.e_bic = QLineEdit()
        self.e_bankname = QLineEdit()
        self.e_mandatsreferenz = QLineEdit()
        fbilling.addRow("IBAN:", self.e_iban)
        fbilling.addRow("BIC:", self.e_bic)
        fbilling.addRow("Bankname:", self.e_bankname)
        fbilling.addRow("Mandatsreferenz:", self.e_mandatsreferenz)
        mrow.addWidget(self.cb_sepa)
        self.lbl_mandat = QLabel("(keine Datei)")
        self.lbl_mandat.setStyleSheet("color:#8a8a8a;")
        mrow.addStretch()
        fbilling.addRow("SEPA:", mrow)
        mandatsdatei = QHBoxLayout()
        mandatsdatei.setSpacing(6)
        self.lbl_mandat.setWordWrap(True)
        self.lbl_mandat.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        mandatsdatei.addWidget(self.lbl_mandat, 1)
        mandatsdatei.addWidget(_kunden_aktion("Unterschriebenes Mandat hinterlegen …", "upload", self._pick_mandat))
        mandatsdatei.addWidget(_kunden_aktion("Mandat ansehen", "eye", self._open_mandat))
        fbilling.addRow("Mandatsdatei:", mandatsdatei)
        self.detail_tabs.addTab(self._tab_with_group(gb_billing), "Bank & SEPA")

        gb_konditionen = QGroupBox("Konditionen")
        fcond = QFormLayout(gb_konditionen)
        self.e_zahlungsziel = QComboBox()
        self.e_zahlungsziel.setEditable(True)
        self.e_zahlungsziel.addItems(["0 Tage", "7 Tage", "14 Tage", "30 Tage", "60 Tage"])
        self.e_zahlungsziel.setCurrentText("14 Tage")
        self.e_skonto = QLineEdit("0,00 %")
        self.e_kreditlimit = QLineEdit("0,00 €")
        self.e_rabattgruppe = QLineEdit()
        self.e_preisliste = QLineEdit()
        fcond.setRowWrapPolicy(QFormLayout.WrapLongRows)
        fcond.addRow(self.cb_rechnung)
        fcond.addRow("Zahlungsziel:", self.e_zahlungsziel)
        fcond.addRow("Skonto:", self.e_skonto)
        fcond.addRow("Kreditlimit:", self.e_kreditlimit)
        fcond.addRow("Rabattgruppe:", self.e_rabattgruppe)
        fcond.addRow("Preisliste:", self.e_preisliste)
        self.detail_tabs.addTab(self._tab_with_group(gb_konditionen), "Konditionen")



        # --- Ansprechpartner ---
        gb_c = QGroupBox("Ansprechpartner")
        kontakt_bereich = QVBoxLayout(gb_c)
        fc = QFormLayout()
        fc.setRowWrapPolicy(QFormLayout.WrapLongRows)
        kontakt_bereich.addLayout(fc)
        arow = QHBoxLayout()
        self.anrede_combo = QComboBox()
        self.anrede_combo.addItems(ANREDEN)
        self.anrede_combo.setFixedWidth(90)
        arow.addWidget(self.anrede_combo)
        self.e_ansprech = QLineEdit()
        arow.addWidget(self.e_ansprech, 1)
        fc.addRow("Ansprechpartner:", arow)
        contact_page = QWidget()
        contact_layout = QVBoxLayout(contact_page)
        contact_layout.setContentsMargins(0, 0, 0, 0)
        contact_layout.setSpacing(6)
        contact_layout.addWidget(gb_c, 1)
        kontakt_bar = QHBoxLayout()
        self.kontakt_suche = QLineEdit()
        self.kontakt_suche.setProperty("glasSuchfeld", True)
        self.kontakt_suche.setPlaceholderText("Ansprechpartner suchen …")
        self.kontakt_suche.setProperty("splitDetailIgnoreDirty", True)
        self.kontakt_suche.textChanged.connect(self._kontakte_anzeigen)
        kontakt_bar.addWidget(self.kontakt_suche, 1)
        self.b_kontakt_neu = _kunden_aktion("Ansprechpartner hinzufügen", "plus", self.kontakt_neu)
        kontakt_bar.addWidget(self.b_kontakt_neu)
        self.b_kontakt_speichern = _kunden_aktion("Ansprechpartner speichern", "save", self.kontakt_speichern)
        kontakt_bar.addWidget(self.b_kontakt_speichern)
        self.b_kontakt_loeschen = _kunden_aktion("Ansprechpartner löschen", "trash", self.kontakt_loeschen, gefahr=True)
        kontakt_bar.addWidget(self.b_kontakt_loeschen)
        kontakt_bereich.addLayout(kontakt_bar)
        contact_split = _KundenKontaktSplit(Qt.Horizontal)
        contact_split.setChildrenCollapsible(False)
        self.kontakt_liste = QListWidget()
        self.kontakt_liste.currentItemChanged.connect(self._kontakt_auswahl)
        contact_split.addWidget(self.kontakt_liste)
        kontakt_rechts = QWidget()
        kontakt_rechts_form = QVBoxLayout(kontakt_rechts)
        edit_form = QFormLayout()
        edit_form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.kontakt_name = QLineEdit()
        self.kontakt_name.setPlaceholderText("Vor- und Nachname")
        self.kontakt_position = QLineEdit()
        self.kontakt_position.setPlaceholderText("z. B. Einkauf, Buchhaltung, Geschäftsführung")
        self.kontakt_email = QLineEdit()
        self.kontakt_telefon = QLineEdit()
        self.kontakt_anrede = QComboBox()
        self.kontakt_anrede.addItems(ANREDEN)
        edit_form.addRow("Anrede:", self.kontakt_anrede)
        edit_form.addRow("Name:", self.kontakt_name)
        edit_form.addRow("Position:", self.kontakt_position)
        edit_form.addRow("E-Mail:", self.kontakt_email)
        edit_form.addRow("Telefon:", self.kontakt_telefon)
        kontakt_rechts_form.addLayout(edit_form)
        kontakt_rechts_form.addStretch()
        contact_split.addWidget(kontakt_rechts)
        contact_split.setStretchFactor(0, 3)
        contact_split.setStretchFactor(1, 2)
        kontakt_bereich.addWidget(contact_split, 1)
        kontakt_bereich.setStretch(1, 1)
        self.ansprechpartner_tab_index = self.detail_tabs.addTab(contact_page, "Ansprechpartner")

        # --- Notiz ---
        gb_n = QGroupBox("Notiz")
        vn = QVBoxLayout(gb_n)
        self.t_notiz = QPlainTextEdit()
        self.t_notiz.setPlaceholderText("Neue Notiz …")
        self.t_notiz.setMaximumHeight(86)
        vn.addWidget(self.t_notiz)
        self.notiz_kategorie = QComboBox()
        self.notiz_kategorie.addItems(["Allgemein", "Vertrieb", "Service", "Buchhaltung", "Sonstiges"])
        notiz_aktionen = QHBoxLayout()
        notiz_aktionen.addWidget(self.notiz_kategorie, 1)
        self.notiz_historie = QTreeWidget()
        self.notiz_historie.setColumnCount(4)
        self.notiz_historie.setHeaderLabels(["Datum", "Benutzer", "Kategorie", "Notiz"])
        self.notiz_historie.header().setSectionResizeMode(QHeaderView.Stretch)
        b_notiz_speichern = _kunden_aktion("Notiz hinzufügen", "plus", self.notiz_hinzufuegen)
        notiz_aktionen.addWidget(b_notiz_speichern)
        vn.addLayout(notiz_aktionen)
        vn.addWidget(self.notiz_historie, 1)
        self._notiz_eintraege = []
        self.detail_tabs.addTab(self._tab_with_group(gb_n, expand=True), "Notizen")

        # --- Dokumente: lokale Aktionen beim jeweiligen Inhalt ---
        gb_d = QGroupBox("Kundendokumente")
        vd = QVBoxLayout(gb_d)
        vd.setSpacing(7)
        datei_aktionen = QHBoxLayout()
        self.b_datei_upload = _kunden_aktion("Dokument hochladen …", "upload", self._datei_hinzufuegen)
        datei_aktionen.addWidget(self.b_datei_upload)
        self.b_datei_ansehen = _kunden_aktion("Dokument ansehen", "eye", self._datei_oeffnen)
        datei_aktionen.addWidget(self.b_datei_ansehen)
        self.b_datei_loeschen = _kunden_aktion("Dokument entfernen", "trash", self._datei_entfernen, gefahr=True)
        datei_aktionen.addWidget(self.b_datei_loeschen)
        datei_aktionen.addStretch(1)
        vd.addLayout(datei_aktionen)
        self.datei_liste = QListWidget()
        self.datei_liste.currentItemChanged.connect(self._datei_aktionen_aktualisieren)
        self.datei_liste.itemDoubleClicked.connect(
            lambda *_: self._datei_oeffnen())
        from ui.context_menu import attach_standard_context_menu
        attach_standard_context_menu(
            self.datei_liste,
            actions=[
                ("Datei öffnen", self._datei_oeffnen,
                 lambda: bool(self.datei_liste.selectedItems())),
                ("Dateien hinzufügen…", self._datei_hinzufuegen,
                 lambda: bool(self.e_name.text().strip())),
                ("Datei entfernen", self._datei_entfernen,
                 lambda: bool(self.datei_liste.selectedItems())),
            ])
        vd.addWidget(self.datei_liste, 1)
        self._datei_aktionen_aktualisieren()
        self.detail_tabs.addTab(self._tab_with_group(gb_d, expand=True), "Dokumente")

        # Gemeinsames, konfigurierbares Feldsystem wie in Dokument-/Auftragsmasken.
        from ui.stammdaten_eigenschaften import EigenschaftenBereich
        # Eigene Felder werden fachlich in die bestehenden Tabs eingebettet.
        self.eigenschaften = EigenschaftenBereich("kunden", self, configuration_loader=self._properties)
        self.eigenschaften.einbetten(self.detail_tabs, "Stammdaten")
        firma_page = QWidget()
        firma_layout = QVBoxLayout(firma_page)
        firma_layout.setContentsMargins(0, 0, 0, 0)
        firma_layout.addStretch()
        self.firmen_tab_index = self.detail_tabs.addTab(firma_page, "Firma")
        self.firmen_eigenschaften = EigenschaftenBereich("firmen", self, configuration_loader=self._properties)
        self.firmen_eigenschaften.einbetten(self.detail_tabs, "Firma")
        self.detail_tabs.tabBar().hide()
        for index in range(self.detail_tabs.count()):
            self.tab_selector.addTab(self.detail_tabs.tabText(index))
        self._firmen_filter_fuellen()
        self._unternehmen_felder_fuellen()
        self.eigenschaften.set_modus(self.ansicht_modus.currentData())
        self.firmen_eigenschaften.set_modus(self.ansicht_modus.currentData())
        self._register_synchronisieren()

        actions = QHBoxLayout()
        actions.setContentsMargins(4, 6, 4, 4)
        actions.setSpacing(8)
        actions.addStretch()
        # Aktionsbuttons sind jetzt immer direkt unter den Tabs;
        # Ribbon kann diese Duplikate bei aufgeklapptem Band verbergen.
        # Löschen ausschließlich im Ribbon; nur Speichern hier unten.
        self.b_save_bottom = QPushButton("Speichern")
        self.b_save_bottom.setProperty("_dyn", True)
        self.b_save_bottom.clicked.connect(self.save_kunde)
        self.b_delete_bottom = QPushButton('Löschen')
        self.b_delete_bottom.setObjectName('splitDetailLoeschen')
        self.b_delete_bottom.setProperty('class','danger')
        self.b_delete_bottom.clicked.connect(self.delete_kunde)
        actions.insertWidget(1, self.b_delete_bottom)
        actions.addWidget(self.b_save_bottom)
        details.addLayout(actions)

        from ui.stammdaten_splitview import splitter_absichern, DetailEditMode
        for feld in (self.kontakt_name, self.kontakt_position, self.kontakt_email,
                     self.kontakt_telefon, self.kontakt_anrede):
            # Ansprechpartner haben eine eigene Speichern-Aktion.
            feld.setProperty("splitDetailIgnoreDirty", True)
        self.detail_edit_mode=DetailEditMode(self.detail_tabs, direkt=True,
            on_save=self.save_kunde,on_cancel=self.load_selected,
            zusatzwerte=lambda page: self._logo_pfad if page.isAncestorOf(self.logo_vorschau) else None)
        # Die sichtbare Registerleiste ist der externe tab_selector; die
        # interne QTabWidget-Leiste hat Hoehe 0. Aktionen daher IN diese
        # Registerzeile setzen, statt darunter zu schweben.
        tab_row.addSpacing(14)  # Luft zur rechten Splitview-Fensterkante
        self.detail_edit_mode.tabwechsel_schuetzen(self.tab_selector)
        split.addWidget(detail_host)
        splitter_absichern(split)
        split.setStretchFactor(0, 11)
        split.setStretchFactor(1, 10)
        detail_host.setMinimumWidth(0)
        detail_host.hide()
        split.setSizes([650, 590])
        from ui.stammdaten_splitview import installiere_detailfenster
        self.detail_manager = installiere_detailfenster(
            split, self.tree, detail_host, titel='Kunde bearbeiten',
            edit_mode=self.detail_edit_mode)
        self.e_name.textChanged.connect(self._aktualisiere_bearbeitungsaktionen)

        app.kunden_tree = self.tree                 # Kompatibilität
        app.refresh_kunden_view = self.refresh
        self.refresh()
        if self._server_source:
            self.detail_edit_mode.reset(bearbeitbar=False)
            self.b_save_bottom.hide()
            self.b_delete_bottom.hide()
        else:
            self.neu()
        self._panel_zu()
        self._filter_responsive_aktualisieren(self.width())
        self._splitter_responsive_aktualisieren(self.width())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._filter_responsive_aktualisieren(event.size().width())
        self._splitter_responsive_aktualisieren(event.size().width())

    def _splitter_responsive_aktualisieren(self, breite):
        # Schmale Displays: Liste oberhalb des Detailpanels statt zwei
        # nebeneinander eingezwängte Ansichten. Keine zusätzliche
        # horizontale Scrollfläche und keine Änderung der Auswahl.
        schmal = breite < 1100
        self.tree.setMinimumHeight(140 if schmal else 260)
        # Der bereits vorhandene DetailFenster-Manager übernimmt unterhalb
        # der Schwelle die Einzelansicht. Niemals vertikal stapeln.
        self.splitter.setOrientation(Qt.Horizontal)
        self.detail_manager.aktualisieren()

    def _filter_responsive_aktualisieren(self, breite):
        """Die Suchzeile bleibt auch in schmalen Verwaltungsfenstern nutzbar.

        Filter und Modus sind nie deaktiviert, sondern bei Platzmangel
        im selben Menü erreichbar. Suchbegriff und alle Filterwerte
        bleiben beim Größenwechsel unverändert.
        """
        kompakt = breite < 1280
        sehr_kompakt = breite < 950
        self._suche_label.setVisible(not kompakt)
        self._firma_label.setVisible(not kompakt)
        self._ansicht_label.hide()  # Ansicht ausschließlich über das Ribbon
        self.firmen_filter.setVisible(not sehr_kompakt)
        self.archiv_filter.setVisible(not kompakt)
        self.ansicht_modus.hide()
        self.filter_menu_button.setVisible(kompakt)
        from ui.tabellen_seitenlayout import tabellen_seitenrand
        vertikal = 8 if kompakt else 12
        tabellen_seitenrand(self.layout(), oben=vertikal, unten=vertikal)

    def _filter_menu_aufbauen(self):
        """Filteraktionen aktualisieren, ohne die Untermenüs zu zerstören."""
        felder = (self.firmen_filter, self.archiv_filter)
        for untermenue, combo in zip(self._filter_submenus, felder):
            # Nur die wechselnden Einträge ersetzen. Das QMenu selbst und
            # sein Qt-Parent bleiben auch nach wiederholtem Öffnen bestehen.
            untermenue.clear()
            for index in range(combo.count()):
                action = untermenue.addAction(combo.itemText(index))
                action.setCheckable(True)
                action.setChecked(index == combo.currentIndex())
                action.triggered.connect(
                    lambda _checked=False, c=combo, i=index: c.setCurrentIndex(i))

    @staticmethod
    def _tab_with_group(group, expand=False):
        """Kompakte Detailseite, Tabellen nutzen ihre gesamte Fläche.

        Formulare bleiben oben. Für datenhaltige Unterregister wächst
        die Tabelle direkt bis zum unteren Rand statt einer Leerfläche.
        """
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        if expand:
            group.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            column.addWidget(group, 1)
        else:
            column.addWidget(group)
            column.addStretch(1)
        if not expand:
            from ui.responsive_forms import form_scroll
            return form_scroll(page, rahmen=False, detail=True)
        return page

    def eventFilter(self, obj, event):
        if obj is self.tree.viewport() and event.type() == QEvent.MouseButtonPress:
            if self.tree.itemAt(event.position().toPoint()) is None:
                if not self.detail_edit_mode.pruefe_verlassen(self):
                    return True
                self.tree.clearSelection()
                self._panel_zu()
        return super().eventFilter(obj, event)

    def _panel_auf(self):
        manager = getattr(self, 'detail_manager', None)
        if manager is not None:
            manager.set_detail_requested(True)
        if manager is not None and manager.separat() and manager.dialog is None:
            self.detail_host.hide()
        else:
            self.detail_host.show()
        self.tab_selector.show()
        self._aktualisiere_bearbeitungsaktionen()

    def _panel_zu(self):
        if self._server_source:
            from ui.server_customer_history_binding import clear
            clear(self)
            from ui.server_customer_contacts_binding import clear as clear_contacts
            clear_contacts(self)
        if getattr(self, "detail_edit_mode", None) is not None:
            self.detail_edit_mode.reset()
        manager = getattr(self, 'detail_manager', None)
        if manager is not None:
            manager.set_detail_requested(False)
        self.detail_host.hide()
        self.tab_selector.hide()
        self._aktualisiere_bearbeitungsaktionen()

    def _auswahl_geaendert(self):
        if self.tree.selectedItems():
            self.load_selected()
        else:
            self._panel_zu()

    def _aktualisiere_bearbeitungsaktionen(self, *_):
        offen = self.detail_host.isVisible()
        speichern = bool(self.e_name.text().strip())
        loeschen = offen and bool(self._original_nr)
        # Parent controls visibility; before a detached dialog is shown,
        # isVisible() is still false and must not hide its save button.
        self.b_save_bottom.setVisible(not self._source_read_only)
        self.b_save_bottom.setEnabled(not self._source_read_only and speichern and self.detail_edit_mode.editing)
        # Nicht im Layout befindliche Widget-Referenzen sind ausschließlich
        # für Altaufrufer da und dürfen keine zusätzlichen Buttons erzeugen.
        self.b_save.hide()
        self.b_del.hide()
        self.b_add.hide()
        self.b_hist.hide()
        fn = getattr(self.app, "_ribbon_buttons_aktualisieren", None)
        if callable(fn):
            fn()

    def duplizieren(self):
        if self._server_source:
            return False  # no local operation in a remote view
        """Ausgewählten Kunden als neuen Entwurf übernehmen."""
        if not self._original_nr:
            return
        self._original_name = None
        self._original_nr = None
        self._loaded_version = None
        self.e_kundennr.clear()
        self._unternehmen_vorbelegen()
        self._archivstatus = False
        self.e_name.setText(self.e_name.text().strip() + " (Kopie)")
        self._mandat_datei = None
        self.cb_sepa.setChecked(False)
        self._notiz_eintraege = []
        self._notizen_anzeigen()
        self.t_notiz.clear()
        self.lbl_mandat.setText("(keine Datei)")
        self.tree.clearSelection()
        self._panel_auf()
        self.detail_edit_mode.reset()
        self.detail_edit_mode.set_editing(True)
        self.detail_tabs.setCurrentIndex(0)
        self.detail_manager.oeffnen()
        self._aktualisiere_bearbeitungsaktionen()

    def suche_fokus(self):
        self.e_search.setFocus()
        self.e_search.selectAll()

    # ========================= Tabs / einfache und erweiterte Ansicht
    def _ansicht_gewechselt(self, *_):
        """Der Modus filtert ausschließlich Darstellung, nie Datenwerte."""
        modus = self.ansicht_modus.currentData() or "einfach"
        if not hasattr(self, "eigenschaften"):
            return
        self.eigenschaften.set_modus(modus)
        self.firmen_eigenschaften.set_modus(modus)
        self._register_synchronisieren()

    def _register_synchronisieren(self):
        if not hasattr(self, "tab_selector"):
            return
        self.tab_selector.blockSignals(True)
        index = self.detail_tabs.currentIndex()
        while self.tab_selector.count():
            self.tab_selector.removeTab(0)
        for i in range(self.detail_tabs.count()):
            self.tab_selector.addTab(self.detail_tabs.tabText(i))
            self.tab_selector.setTabVisible(i, self.detail_tabs.isTabVisible(i))
        self.tab_selector.setCurrentIndex(index)
        self.tab_selector.blockSignals(False)

    def _register_gewechselt(self, index):
        if index >= 0 and self.detail_tabs.currentIndex() != index:
            self.detail_tabs.setCurrentIndex(index)

    def _detail_tab_gewechselt(self, index):
        if index >= 0 and self.tab_selector.currentIndex() != index:
            self.tab_selector.setCurrentIndex(index)

    def set_server_customer_source(self,source):
        if not self._server_source:raise RuntimeError("Not a server customer view")
        from ui.server_customer_history_binding import clear
        clear(self)
        from ui.server_customer_contacts_binding import clear as clear_contacts
        clear_contacts(self)
        self._data_source=source
        self._source_read_only=source.read_only
        self._server_form_baseline=None
        self.refresh_server_properties()
        self.detail_edit_mode.reset(bearbeitbar=False)
        self._aktualisiere_bearbeitungsaktionen()

    def refresh_server_properties(self):
        """Only verified server definitions enter native form widgets."""
        if not self._server_source:return
        changed=False
        customer=next((k for k in self._customers() if k.get("kundennr")==self._original_nr),{})
        for area,field in ((self.eigenschaften,"formular_werte"),(self.firmen_eigenschaften,"firmen_formular_werte")):
            if area.konfiguration==self._properties(area.ziel):continue
            area.laden({});area.aktualisieren();area.laden(customer.get(field,{}))
            changed=True
        if changed:
            self._typ_changed(self.typ_combo.currentText())
            self._register_synchronisieren()
            self.detail_edit_mode.reset(bearbeitbar=not self._source_read_only and bool(self._original_nr))
            self._server_properties_baseline=self._server_property_raw()

    def _server_property_raw(self):
        return {"formular_werte":self.eigenschaften.rohwerte(),"firmen_formular_werte":self.firmen_eigenschaften.rohwerte()}

    def _server_property_changes(self):
        if self._data_source.property_revision is None:return {}
        result={};baseline=getattr(self,"_server_properties_baseline",{}) or {}
        for area,name in ((self.eigenschaften,"formular_werte"),(self.firmen_eigenschaften,"firmen_formular_werte")):
            if name=="firmen_formular_werte" and self.typ_combo.currentText()!="Geschäft":continue
            keys={f["key"] for f in area.konfiguration["felder"]}
            if not keys:continue
            raw=area.rohwerte()
            if self._original_nr and baseline.get(name)==raw:continue
            values=area.werte()
            result[name]={k:values[k] for k in keys}
        if result:result["properties_revision"]=self._data_source.property_revision
        return result

    def _customers(self):
        return self._data_source.customers() if self._data_source is not None else load_kunden()

    def _profiles(self):
        return self._data_source.profiles() if self._data_source is not None else load_profiles()

    def _contacts(self):
        if self._server_source:
            from ui.server_customer_contacts_binding import records
            return records(self)
        return kontakt_store.laden()

    def _properties(self, target):
        if self._data_source is not None:
            return self._data_source.properties(target)
        from core.stammdaten_eigenschaften import laden
        return laden(target)

    def _aktives_unternehmen(self):
        """Ausgewähltes Firmenprofil der Hauptnavigation, ohne DB-Neulesung."""
        if self._data_source is not None:
            return self._data_source.company()
        top = getattr(self.app, "tabs", None)
        auswahl = getattr(top, "company_pick", None)
        if auswahl is not None and auswahl.currentText().strip():
            return auswahl.currentText().strip()
        return load_last_profile_name() or ""

    def _firmen_filter_fuellen(self):
        vorher = self.firmen_filter.currentData()
        self.firmen_filter.blockSignals(True)
        self.firmen_filter.clear()
        for title, value in (("Aktuelles Unternehmen", "aktuell"),
                             ("Alle Unternehmen", "alle"),
                             ("Übergreifend geteilt", "geteilt"),
                             ("Ohne Zuordnung (Altbestand)", "unzugeordnet")):
            self.firmen_filter.addItem(title, value)
        for profil in self._profiles():
            name = kunden_scope.profilname(profil)
            if name:
                self.firmen_filter.addItem(name, "firma:" + name)
        index = self.firmen_filter.findData(vorher or "aktuell")
        self.firmen_filter.setCurrentIndex(max(0, index))
        self.firmen_filter.blockSignals(False)

    def profil_gewechselt(self, _name):
        self._firmen_filter_fuellen()
        self._firmenfilter_gewechselt()

    def _firmenfilter_gewechselt(self, *_):
        mode = getattr(self, "detail_edit_mode", None)
        if (getattr(self, "_original_nr", None) is None and hasattr(self, "e_unternehmen")
                and (mode is None or not mode.is_dirty())):
            self._unternehmen_vorbelegen()
            if mode is not None:
                mode.register_aktiviert()
        self.refresh()

    def filter_setzen(self, *, archiv=None, typ=None, freigabe=None):
        if archiv is not None:
            idx = self.archiv_filter.findData(archiv)
            if idx >= 0:
                self.archiv_filter.setCurrentIndex(idx)
        if typ is not None:
            self._typ_filter = typ
        self.refresh()

    def filter_zuruecksetzen(self):
        self._typ_filter = "alle"
        self.archiv_filter.setCurrentIndex(0)
        self.firmen_filter.setCurrentIndex(0)
        self.e_search.clear()
        self.refresh()

    def aktuellem_unternehmen_zuordnen(self):
        if self._server_source:
            return False  # no local operation in a remote view
        if not self.detail_host.isVisible():
            return
        self._unternehmen_vorbelegen()


    def archivieren_umschalten(self):
        if self._server_source:
            callback=getattr(self.app,"_shared_archive_customer",None)
            return callback() if callable(callback) else False
        if not self._original_nr:
            return
        kunde, _fingerprint = self.kunden_service.repository.hole(self._original_nr)
        if kunde is None:
            return
        wert = not bool(kunde.get("archiviert"))
        verb = "archivieren" if wert else "wiederherstellen"
        if QMessageBox.question(self, "Kundenstatus",
                                f"Kunden '{kunde.get('name')}' {verb}?") != QMessageBox.Yes:
            return
        try:
            self.kunden_service.archivieren(self._original_nr, wert, self._loaded_version)
        except (ValueError, DatensatzKonflikt) as exc:
            return QMessageBox.warning(self, "Kunde nicht aktualisiert", str(exc))
        self.neu()
        self.refresh()

    def _unternehmen_felder_fuellen(self, auswahl=None):
        aktuelle_daten = self.e_unternehmen.currentData() if hasattr(self, "e_unternehmen") else None
        self.e_unternehmen.blockSignals(True)
        self.e_unternehmen.clear()
        self.e_unternehmen.addItem("Alle Unternehmen", "__ALLE__")
        profile = []
        for profil in self._profiles():
            name = kunden_scope.profilname(profil)
            if name:
                profile.append(name)
        for name in sorted(set(profile), key=str.casefold):
            self.e_unternehmen.addItem(name, name)
        ziel = auswahl if auswahl is not None else aktuelle_daten
        idx = self.e_unternehmen.findData(ziel)
        if idx < 0 and ziel:
            idx = self.e_unternehmen.findText(str(ziel))
        if idx < 0:
            idx = self.e_unternehmen.findData(self._aktives_unternehmen())
        if idx < 0:
            idx = 0 if self.e_unternehmen.count() else -1
        if idx >= 0:
            self.e_unternehmen.setCurrentIndex(idx)
        self.e_unternehmen.blockSignals(False)
        if self._server_source:self.e_unternehmen.setEnabled(False)

    def _unternehmen_vorbelegen(self):
        self._unternehmen_felder_fuellen(self._aktives_unternehmen())

    def _kontakt_firma_nummer(self):
        return self.e_kundennr.text().strip()

    def _kontakte_anzeigen(self, *_):
        if not hasattr(self, "kontakt_liste"):
            return
        nummer = self._kontakt_firma_nummer()
        kontakte = [k for k in self._contacts()
                    if str(k.get("firma_kundennr") or "").strip() == nummer]
        suche = self.kontakt_suche.text().strip().casefold()
        if suche:
            kontakte = [kontakt for kontakt in kontakte if suche in " ".join(
                str(kontakt.get(key, "")) for key in
                ("name", "funktion", "email", "telefon", "anrede")).casefold()]
        old_id = getattr(self, "_kontakt_id", None)
        self.kontakt_liste.blockSignals(True)
        self.kontakt_liste.clear()
        current_row = -1
        for kontakt in kontakte:
            pos = str(kontakt.get("funktion") or "").strip()
            subtitle = f" · {pos}" if pos else ""
            meta = " · ".join([x for x in [kontakt.get("email", ""), kontakt.get("telefon", "")] if x])
            label = f"{kontakt.get('name', '')}{subtitle}"
            if meta:
                label += f"\n{meta}"
            row = QListWidgetItem(label)
            row.setData(Qt.UserRole, kontakt.get("id"))
            self.kontakt_liste.addItem(row)
            if kontakt.get("id") == old_id:
                current_row = self.kontakt_liste.count() - 1
        self.kontakt_liste.blockSignals(False)
        if current_row >= 0:
            self.kontakt_liste.setCurrentRow(current_row)
        else:
            self.kontakt_neu()

    def _kontakt_auswahl(self, item, *_):
        if item is None:
            return
        kontakt = next((x for x in self._contacts()
                        if x.get("id") == item.data(Qt.UserRole)), None)
        if kontakt is None:
            return
        self._kontakt_id = kontakt["id"]
        self.kontakt_name.setText(kontakt.get("name", ""))
        self.kontakt_position.setText(kontakt.get("funktion", ""))
        self.kontakt_email.setText(kontakt.get("email", ""))
        self.kontakt_telefon.setText(kontakt.get("telefon", ""))
        self.kontakt_anrede.setCurrentText(kontakt.get("anrede", ""))

    def kontakt_neu_ribbon(self):
        if self._server_source:
            from ui.server_customer_contacts_binding import available,context
            if not available(self,True) or context(self) is None:return False
        if self.typ_combo.currentText() != "Geschäft":
            QMessageBox.information(self, "Ansprechpartner",
                "Dieser Bereich ist für Geschäftskunden vorgesehen.")
            return
        if not self.detail_host.isVisible():
            self.neu()
        for i in range(self.detail_tabs.count()):
            if self.detail_tabs.tabText(i) == "Ansprechpartner":
                self.detail_tabs.setCurrentIndex(i)
                break
        self.kontakt_neu()
        self.kontakt_name.setFocus()

    def kontakt_neu(self):
        self._kontakt_id = None
        for edit in (self.kontakt_name, self.kontakt_position, self.kontakt_email, self.kontakt_telefon):
            edit.clear()
        self.kontakt_anrede.setCurrentIndex(0)
        self.kontakt_liste.blockSignals(True)
        self.kontakt_liste.clearSelection()
        self.kontakt_liste.setCurrentRow(-1)
        self.kontakt_liste.blockSignals(False)

    def kontakt_speichern(self):
        if self._server_source:
            from ui.server_customer_contacts_binding import write
            return write(self)
        if not self._original_nr and not self.e_kundennr.text().strip():
            QMessageBox.information(self, "Kontakt", "Bitte zuerst den Kunden speichern.")
            return
        name = self.kontakt_name.text().strip()
        if not name:
            QMessageBox.warning(self, "Kontakt", "Bitte einen Kontaktnamen eingeben.")
            return
        kontakte = self._contacts()
        original = next((x for x in kontakte if x.get("id") == self._kontakt_id), None)
        nummer = self._kontakt_firma_nummer()
        record = dict(original) if original else kontakt_store.neu(name, nummer)
        record.update(name=name,
                      firma_kundennr=nummer,
                      funktion=self.kontakt_position.text().strip(),
                      email=self.kontakt_email.text().strip(),
                      telefon=self.kontakt_telefon.text().strip(),
                      anrede=self.kontakt_anrede.currentText())
        kontakte = [x for x in kontakte if x.get("id") != record.get("id")]
        kontakte.append(record)
        try:
            kontakt_store.speichern(kontakte)
        except ValueError as exc:
            QMessageBox.warning(self, "Kontakt", str(exc))
            return
        self._kontakt_id = record["id"]
        self._kontakte_anzeigen()

    def kontakt_loeschen(self):
        if self._server_source:
            from ui.server_customer_contacts_binding import write
            return write(self,delete=True)
        if self._kontakt_id is None:
            return
        if QMessageBox.question(self, "Kontakt löschen",
                                "Diesen Ansprechpartner wirklich entfernen?") != QMessageBox.Yes:
            return
        kontakte = [x for x in self._contacts() if x.get("id") != self._kontakt_id]
        kontakt_store.speichern(kontakte)
        self.kontakt_neu()
        self._kontakte_anzeigen()

    def _typ_changed(self, t):
        """Native Register beachten die Regeln aus Einstellungen → Daten.

        Bestandsregel (Geschäft) wird nur als Standard angeboten; nach dem
        ersten Speichern im Daten-Designer ist sie vollständig überschreibbar.
        Verborgene Register verlieren keine gespeicherten Daten.
        """
        from core.sichtbarkeitsregeln import registerregeln, sichtbar_wenn
        from core.stammdaten_eigenschaften import laden
        cfg = self._properties('kunden')
        conditions = registerregeln(cfg, 'kunden')
        values = {'kundentyp': t}
        for attr, title in (('firmen_tab_index', 'Firma'),
                            ('ansprechpartner_tab_index', 'Ansprechpartner')):
            if not hasattr(self, attr):
                continue
            index = getattr(self, attr)
            visible = sichtbar_wenn(conditions.get(title), values)
            if not visible and self.detail_tabs.currentIndex() == index:
                self.detail_tabs.setCurrentIndex(0)
            self.detail_tabs.setTabVisible(index, visible)
            self.tab_selector.setTabVisible(index, visible)
        # Auch das bisherige Firmen-Steuerfeld lässt sich wie ein natives
        # Systemfeld über eine eigene Anzeigebedingung konfigurieren.
        system = (cfg.get('system_felder') or {}).get('ustid') or {}
        condition = system.get('sichtbar_wenn',
                              {'feld': 'kundentyp', 'werte': ['Geschäft']})
        steuer_visible = sichtbar_wenn(condition, values)
        self.lbl_ustid.setVisible(steuer_visible)
        self.e_ustid.setVisible(steuer_visible)
        self.b_ust.hide()  # Ribbon ist der einzige Aufrufweg
        zusatz_cfg = (cfg.get('system_felder') or {}).get('adresszusatz') or {}
        self._kunden_adressform.setRowVisible(
            self.e_adresszusatz, sichtbar_wenn(zusatz_cfg.get('sichtbar_wenn'), values))
        if self._server_source:
            from ui.server_customer_history_binding import available
            from ui.server_customer_contacts_binding import available as contacts_available
            for i in range(1, self.detail_tabs.count()):
                supported=(i==getattr(self,'vorgaenge_tab_index',-1) and available(self) or
                           i==getattr(self,'ansprechpartner_tab_index',-1) and t=="Geschäft" and contacts_available(self) or
                           i==getattr(self,'firmen_tab_index',-1) and t=="Geschäft" and bool(self._properties("firmen")["felder"]))
                self.detail_tabs.setTabVisible(i, supported)
                self.tab_selector.setTabVisible(i, supported)

    def _adresse_zeilen(self):
        return self._postzeilen(self.e_name2.text(), self.e_strasse.text(),
                                self.e_adresszusatz.text(), self.e_plz.text(),
                                self.e_ort.text(), self.land_combo.currentText())

    @staticmethod
    def _postzeilen(name2, strasse, zusatz, plz, ort, land):
        return adresszeilen(name2, strasse, plz, ort, land, adresszusatz=zusatz)

    def _lieferdaten(self):
        return {key: (feld.currentText() if isinstance(feld, QComboBox) else feld.text()).strip()
                for key, feld in self._lieferfelder.items()}

    def _lieferadresse_laden(self, kunde):
        daten = kunde.get("lieferadresse_daten")
        if not isinstance(daten, dict):
            daten = {}
        for key, feld in self._lieferfelder.items():
            text = str(daten.get(key) or "")
            if isinstance(feld, QComboBox):
                feld.setCurrentText(text)
            else:
                feld.setText(text)
        bisher = str(kunde.get("lieferadresse_alttext") or
                     (kunde.get("lieferadresse") if not any(daten.values()) else "") or "")
        self.e_lieferadresse.setPlainText(bisher)
        self._lieferform.setRowVisible(self.e_lieferadresse, bool(bisher))

    def _form_kunde(self):
        liefer = self._lieferdaten()
        alttext = self.e_lieferadresse.toPlainText().strip()
        lieferzeilen = [" ".join(liefer[key] for key in ("anrede", "name") if liefer[key])]
        lieferzeilen += self._postzeilen(*(liefer[k] for k in ("name2", "strasse", "adresszusatz", "plz", "ort", "land")))
        return {"name": self.e_name.text().strip(),
                "name2": self.e_name2.text().strip(),
                "strasse": self.e_strasse.text().strip(),
                "adresszusatz": self.e_adresszusatz.text().strip(),
                "plz": self.e_plz.text().strip(),
                "ort": self.e_ort.text().strip(),
                "land": self.land_combo.currentText().strip(),
                "anrede": self.anrede_combo.currentText(),
                "ansprechpartner": self.e_ansprech.text().strip(),
                "adresse_zeilen": self._adresse_zeilen(),
                "email": self.e_email.text().strip(),
                "telefon": self.e_telefon.text().strip(),
                "ustid": self.e_ustid.text().strip(),
                "notiz": self.t_notiz.toPlainText().strip(),
                "notiz_eintraege": list(self._notiz_eintraege),
                "logo_pfad": self._logo_pfad,
                "dateien": [self.datei_liste.item(i).data(Qt.UserRole)
                            for i in range(self.datei_liste.count())],
                "kauf_auf_rechnung": self.cb_rechnung.isChecked(),
                "kann_als_lieferant": self.cb_lieferant.isChecked(),
                "sepa_mandat": self.cb_sepa.isChecked(),
                "mandat_datei": self._mandat_datei,
                "kundennr": self.e_kundennr.text().strip(),
                "kundentyp": self.typ_combo.currentText(),
                "unternehmen_profil": ("" if self.e_unternehmen.currentData() == "__ALLE__" else str(self.e_unternehmen.currentData() or self.e_unternehmen.currentText()).strip()),
                "unternehmensuebergreifend": (self.e_unternehmen.currentData() == "__ALLE__"),
                "archiviert": self._aktueller_archivstatus(),
                "lieferadresse_abweichend": self.cb_lieferadresse.isChecked(),
                "lieferadresse": "\n".join(filter(None, lieferzeilen)) or alttext,
                "lieferadresse_daten": liefer,
                "lieferadresse_alttext": alttext,
                "iban": self.e_iban.text().strip(),
                "bic": self.e_bic.text().strip(),
                "bankname": self.e_bankname.text().strip(),
                "mandatsreferenz": self.e_mandatsreferenz.text().strip(),
                "zahlungsziel": self._zahlungsziel_wert(),
                "skonto": self._skonto_wert(),
                "kreditlimit": self._kreditlimit_wert(),
                "rabattgruppe": self.e_rabattgruppe.text().strip(),
                "preisliste": self.e_preisliste.text().strip()}

    def _aktueller_archivstatus(self):
        return bool(getattr(self, "_archivstatus", False))

    def _zahlungsziel_wert(self):
        return int(kunden_scope.numerisch(self.e_zahlungsziel.currentText(), 14))

    def _skonto_wert(self):
        return kunden_scope.numerisch(self.e_skonto.text(), 0)

    def _kreditlimit_wert(self):
        return kunden_scope.numerisch(self.e_kreditlimit.text(), 0)


    def _vorgaenge_anzeigen(self):
        if self._server_source:
            from ui.server_customer_history_binding import refreshed
            return refreshed(self)
        self.vorgaenge_tabelle.clear()
        kundennr = self.e_kundennr.text().strip()
        if not kundennr:
            return
        for r in getattr(self.app, "belege_records", []) or []:
            emp = r.get("empfaenger") or {}
            if emp.get("kundennr") != kundennr:
                continue
            betrag = kunden_scope.numerisch(r.get("gesamtbetrag"), 0)
            item = QTreeWidgetItem([
                str(r.get("rechnungsnummer") or r.get("bestellnr") or ""),
                str(r.get("typ") or ""), str(r.get("datum") or ""),
                f"{float(betrag):.2f}".replace(".", ","), str(r.get("status") or "")])
            item.setTextAlignment(3, Qt.AlignRight | Qt.AlignVCenter)
            item.setData(0, Qt.UserRole, r.get("id"))
            self.vorgaenge_tabelle.addTopLevelItem(item)

    def _vorgang_vorschau(self, item, _spalte):
        """Doppelklick im Kunden-Reiter Vorgänge öffnet den Originalbeleg."""
        if self._server_source:
            from ui.server_customer_history_binding import preview
            return preview(self,item)
        rid = item.data(0, Qt.UserRole)
        rec = next((r for r in getattr(self.app, 'belege_records', [])
                    if r.get('id') == rid), None)
        if rec is None:
            QMessageBox.information(self, "Vorgang", "Dieser Beleg ist nicht mehr vorhanden.")
            return
        from ui.vorschau_dialog import VorschauDialog
        VorschauDialog(self.app, rec, self).exec()

    def _server_history_tab_changed(self,index):
        if self._server_source and index==self.vorgaenge_tab_index:
            self._vorgaenge_anzeigen()
        if self._server_source and index==getattr(self,"ansprechpartner_tab_index",-1):
            from ui.server_customer_contacts_binding import load
            load(self)

    def _notizen_anzeigen(self):
        self.notiz_historie.clear()
        for entry in self._notiz_eintraege:
            self.notiz_historie.addTopLevelItem(QTreeWidgetItem([
                str(entry.get("datum") or ""), str(entry.get("benutzer") or ""),
                str(entry.get("kategorie") or "Allgemein"), str(entry.get("text") or "")]))

    def notiz_hinzufuegen(self):
        if self._server_source:
            return False  # no local operation in a remote view
        text = self.t_notiz.toPlainText().strip()
        if not text:
            return
        if not self._original_nr:
            QMessageBox.information(self, "Notiz", "Bitte zuerst den Kunden speichern.")
            return
        self._notiz_eintraege.append({
            "datum": datetime.now().strftime("%d.%m.%Y %H:%M"),
            "kategorie": self.notiz_kategorie.currentText(),
            "text": text,
            "benutzer": str(getattr(getattr(self.app, "session", None), "benutzer", "") or "")})
        self._notizen_anzeigen()
        self.t_notiz.clear()
        # Der neue Notizeintrag wird gespeichert, ohne einen alten Entwurf
        # erneut als gerade erstellte Notiz zu präsentieren.
        self.save_kunde()

    # ====================================================== Aktionen
    def neu(self):
        if self._source_read_only:
            return False  # no local operation in a remote view
        if self._server_source:
            from ui.server_customer_history_binding import clear
            clear(self)
            from ui.server_customer_contacts_binding import clear as clear_contacts
            clear_contacts(self)
        self._original_nr = None
        self._original_name = None
        self._loaded_version = None
        self._server_form_baseline = None
        self._archivstatus = False
        self._unternehmen_vorbelegen()
        self.cb_lieferadresse.setChecked(False)
        self._lieferadresse_laden({})
        self.e_iban.clear()
        self.e_bic.clear()
        self.e_mandatsreferenz.clear()
        self.e_zahlungsziel.setCurrentText("14 Tage")
        self.e_skonto.setText("0,00 %")
        self.e_kreditlimit.setText("0,00 €")
        self.e_rabattgruppe.clear()
        self.e_preisliste.clear()
        self.vorgaenge_tabelle.clear()
        self._mandat_datei = None
        self.e_bankname.clear()
        for w in (self.e_kundennr, self.e_name, self.e_name2,
                  self.e_strasse, self.e_adresszusatz, self.e_plz, self.e_ort, self.e_ansprech,
                  self.e_email, self.e_telefon, self.e_ustid):
            w.clear()
        self.land_combo.setCurrentText("Deutschland")
        self.anrede_combo.setCurrentIndex(0)
        self.typ_combo.setCurrentIndex(0)
        self._typ_changed(self.typ_combo.currentText())
        self.t_notiz.clear()
        self._notiz_eintraege = []
        self._notizen_anzeigen()
        self.datei_liste.clear()
        self._logo_pfad = ""
        self._logo_anzeigen()
        self.cb_rechnung.setChecked(False)
        self.cb_lieferant.setChecked(False)
        self.cb_sepa.setChecked(False)
        self.lbl_mandat.setText("(keine Datei)")
        # Neuer Kunde darf keine Eigenschaften des vorherigen erhalten.
        self.eigenschaften.laden({})
        self.firmen_eigenschaften.laden({})
        self.kontakt_neu()
        self._kontakte_anzeigen()
        self.tree.clearSelection()
        self._panel_auf()
        self.detail_edit_mode.reset()
        self.detail_edit_mode.set_editing(True)
        self.detail_tabs.setCurrentIndex(0)
        self._aktualisiere_bearbeitungsaktionen()
        if self.isVisible() and self.detail_manager.separat():
            self.detail_manager.oeffnen(force=True)
        self.e_name.setFocus()

    # Kompatibilität: falls anderer Code noch clear_form() aufruft
    clear_form = neu

    def save_kunde(self):
        if self._source_read_only:
            return False
        if self._server_source:
            if not self.app._shared_can_save():return False
            values=self._form_kunde()
            try:properties=self._server_property_changes()
            except (ValueError,KeyError) as exc:
                QMessageBox.warning(self,"Eigenschaften",str(exc));return False
            if self._original_nr:
                if self._server_form_baseline is None:return False
                # The API is a full replacement: unused UI defaults must not
                # silently overwrite absent or unchanged server fields.
                values={k:v for k,v in values.items() if self._server_form_baseline.get(k)!=v or k=="kundennr"}
                if len(values)==1 and not properties:return False
            values.update(properties)
            return self.app._save_shared_customer(values, self._original_nr, self._loaded_version)
        try:
            eigene_werte = self.eigenschaften.werte()
            firmenwerte = (self.firmen_eigenschaften.werte()
                           if self.typ_combo.currentText() == "Geschäft" else None)
        except ValueError as exc:
            bereich = (self.firmen_eigenschaften if
                       self.typ_combo.currentText() == "Geschäft" else self.eigenschaften)
            self.detail_tabs.setCurrentWidget(bereich)
            QMessageBox.warning(self, "Eigenschaften", str(exc))
            return False
        k = self._form_kunde()
        if not k["name"]:
            QMessageBox.information(self, "Kunde", "Bitte Empfänger-Namen eingeben.")
            return False
        if not k["unternehmen_profil"] and not self._original_nr and self._profiles():
            QMessageBox.warning(self, "Unternehmenszuordnung",
                "Bitte vor dem Anlegen ein Unternehmen auswählen.")
            return False
        # In der Service-Schicht werden Namensprüfung und Nummernvergabe
        # zusammen mit dem gezielten SQLite-Write atomar ausgeführt.
        k["formular_werte"] = eigene_werte
        if firmenwerte is not None:
            k["firmen_formular_werte"] = firmenwerte
        try:
            k = self.kunden_service.speichern(
                k, original_nummer=self._original_nr,
                erwartet=self._loaded_version)
        except (ValueError, DatensatzKonflikt) as exc:
            QMessageBox.warning(self, "Kunde nicht gespeichert", str(exc))
            return False
        self._loaded_version = _digest(k)
        self._original_name = k["name"]
        self._original_nr = k["kundennr"]
        self.e_kundennr.setText(k["kundennr"])
        self._typ_changed(self.typ_combo.currentText())
        self._kontakte_anzeigen()
        self._aktualisiere_bearbeitungsaktionen()
        self.refresh()
        self.detail_edit_mode.reset()
        self.app.statusBar().showMessage(
            f"Kunde '{k['name']}' gespeichert.", 4000)
        return True

    def delete_kunde(self):
        if self._server_source:
            return False  # no local operation in a remote view
        # Niemals mit dem Namen aus einem noch ungespeicherten Entwurf
        # einen fremden Datensatz löschen.
        name = self._original_name
        nr = self._original_nr
        if not nr:
            return
        if QMessageBox.question(self, "Löschen",
                                f"Kunde '{name}' löschen?") \
                != QMessageBox.Yes:
            return
        try:
            geloescht = self.kunden_service.loeschen(nr, self._loaded_version)
        except (ValueError, DatensatzKonflikt) as exc:
            return QMessageBox.warning(self, "Kunde nicht gelöscht", str(exc))
        # Undo anbieten (Snapshot vor dem Löschen gesichert)
        mgr = getattr(self.app, "undo_manager", None)
        if mgr is not None and geloescht:
            from core.undo import snapshot_kunde
            mgr.push(*snapshot_kunde(geloescht))
        self.neu()
        self.refresh()

    def _kontakt_datensatz(self):
        sel=self.tree.selectedItems()
        if len(sel)!=1 or not sel[0].text(0):return None
        nr=sel[0].text(0)
        matches=[k for k in self._customers() if str(k.get("kundennr") or "")==nr]
        return matches[0] if len(matches)==1 else None

    def kontaktieren(self):
        if self._server_source:
            from ui.server_contact_binding import contact
            return contact(self,"customers")
        from ui.stammdaten_kontakt import kontaktieren
        return kontaktieren(self,self.app,self._kontakt_datensatz(),"kunden")

    def kontaktierbar(self):
        if self._server_source:
            from ui.server_contact_binding import can_contact
            return can_contact(self,"customers")
        from ui.stammdaten_kontakt import kontakt_scope
        rec=self._kontakt_datensatz()
        return bool(rec and kontakt_scope(self.app,rec,"kunden"))

    def _selected_kunde(self):
        """Ausgewählten Kunden als dict (oder None) – z. B. für globale
        Aktionen wie das SEPA-Mandat aus dem Ribbon."""
        sel = self.tree.selectedItems()
        if not sel:
            return None
        nr = sel[0].text(0)
        records = self._customers()
        if nr:
            return next((k for k in records if k.get("kundennr") == nr), None)
        return next((k for k in records if k.get("name") == sel[0].text(1)), None)

    def load_selected(self):
        sel = self.tree.selectedItems()
        if not sel:
            return
        nr = sel[0].text(0)
        records = self._customers()
        if nr:
            kunde = next((k for k in records if k.get("kundennr") == nr), None)
        else:
            kunde = next((k for k in records if k.get("name") == sel[0].text(1)), None)
        if not kunde:
            return
        self._original_name = kunde.get("name")
        self._original_nr = kunde.get("kundennr")
        self._loaded_version = (self._data_source.revision(self._original_nr) if self._server_source else _digest(kunde))
        self._archivstatus = bool(kunde.get("archiviert"))
        auswahl = "__ALLE__" if kunde.get("unternehmensuebergreifend") else (kunde.get("unternehmen_profil") or "")
        self._unternehmen_felder_fuellen(auswahl)
        self.cb_lieferadresse.setChecked(bool(kunde.get("lieferadresse_abweichend")))
        self._lieferadresse_laden(kunde)
        for widget, key in ((self.e_iban, "iban"), (self.e_bic, "bic"),
                            (self.e_bankname, "bankname"),
                            (self.e_mandatsreferenz, "mandatsreferenz"),
                            (self.e_rabattgruppe, "rabattgruppe"),
                            (self.e_preisliste, "preisliste")):
            widget.setText(str(kunde.get(key) or ""))
        self.e_zahlungsziel.setCurrentText(f"{int(kunden_scope.numerisch(kunde.get('zahlungsziel'), 14))} Tage")
        self.e_skonto.setText(f"{kunden_scope.numerisch(kunde.get('skonto')):.2f}".replace('.', ',') + " %")
        self.e_kreditlimit.setText(f"{kunden_scope.numerisch(kunde.get('kreditlimit')):.2f}".replace('.', ',') + " €")
        self._mandat_datei = kunde.get("mandat_datei")
        self.eigenschaften.laden(kunde.get("formular_werte"))
        self.firmen_eigenschaften.laden(kunde.get("firmen_formular_werte"))
        self.e_kundennr.setText(kunde.get("kundennr", ""))
        self.typ_combo.setCurrentText(kunde.get("kundentyp", "Privat"))
        self._typ_changed(self.typ_combo.currentText())
        self._kontakte_anzeigen()
        self.e_ustid.setText(kunde.get("ustid", ""))
        self.e_name.setText(kunde.get("name", ""))
        adresse = kunde
        if (kunde.get("adresse_zeilen")
                and not any(kunde.get(key) for key in ("name2", "strasse", "plz", "ort"))):
            adresse = adressfelder(kunde["adresse_zeilen"], kunde)
        self.e_name2.setText(adresse.get("name2", ""))
        self.e_strasse.setText(adresse.get("strasse", ""))
        self.e_adresszusatz.setText(adresse.get("adresszusatz", ""))
        self.e_plz.setText(adresse.get("plz", ""))
        self.e_ort.setText(adresse.get("ort", ""))
        self.land_combo.setCurrentText(adresse.get("land", "Deutschland"))
        self.anrede_combo.setCurrentText(kunde.get("anrede", ""))
        self.e_ansprech.setText(kunde.get("ansprechpartner", ""))
        self.e_email.setText(kunde.get("email", ""))
        self.e_telefon.setText(kunde.get("telefon", ""))
        self._notiz_eintraege = list(kunde.get("notiz_eintraege") or [])
        alt_notiz = str(kunde.get("notiz") or "").strip()
        if alt_notiz and not any(e.get("text") == alt_notiz
                                  for e in self._notiz_eintraege):
            self._notiz_eintraege.insert(0, {
                "datum": "Altbestand", "benutzer": "", "kategorie": "Allgemein",
                "text": alt_notiz})
        # Bestandsnotiz ist im Verlauf gesichert, nicht als ungespeicherter
        # neuer Entwurf vorgespiegelt.
        self.t_notiz.clear()
        self._notizen_anzeigen()
        self.datei_liste.clear()
        self._logo_pfad = str(kunde.get("logo_pfad") or "")
        self._logo_anzeigen()
        for pfad in kunde.get("dateien", []):
            it = QListWidgetItem(os.path.basename(pfad))
            it.setData(Qt.UserRole, pfad)
            self.datei_liste.addItem(it)
        self.cb_rechnung.setChecked(bool(kunde.get("kauf_auf_rechnung")))
        self.cb_lieferant.setChecked(kunde.get("kann_als_lieferant") is True)
        self.cb_sepa.setChecked(bool(kunde.get("sepa_mandat")))
        self.lbl_mandat.setText(
            os.path.basename(self._mandat_datei)
            if self._mandat_datei else "(keine Datei)")
        self._panel_auf()
        self._vorgaenge_anzeigen()

        self.detail_edit_mode.reset(bearbeitbar=not self._source_read_only)
        if self._server_source:
            self._server_form_baseline=self._form_kunde()
            self._server_properties_baseline=self._server_property_raw()
            from ui.server_customer_contacts_binding import refreshed,controls
            refreshed(self);controls(self)
        self._aktualisiere_bearbeitungsaktionen()

    # ====================================================== USt-ID / Historie


    def _ustid_pruefen(self):
        if self._server_source:
            return False  # no local operation in a remote view
        """Prüfung über die offizielle VIES-REST-API der EU-Kommission."""
        ustid = self.e_ustid.text().strip().replace(" ", "").upper()
        if len(ustid) < 4 or not ustid[:2].isalpha():
            return QMessageBox.warning(self, "USt-IdNr.",
                                       "Format: Länderkürzel + Nummer, "
                                       "z. B. DE123456789")
        land, nummer = ustid[:2], ustid[2:]
        try:
            import json as _json
            import urllib.request
            url = ("https://ec.europa.eu/taxation_customs/vies/"
                   f"rest-api/ms/{land}/vat/{nummer}")
            with urllib.request.urlopen(url, timeout=10) as r:
                daten = _json.load(r)
            if daten.get("isValid") or daten.get("valid"):
                name = daten.get("name") or "(Name nicht übermittelt)"
                adresse = (daten.get("address") or "").strip()
                QMessageBox.information(
                    self, "USt-IdNr. gültig",
                    f"{ustid} ist GÜLTIG.\n\nName: {name}"
                    + (f"\nAdresse: {adresse}" if adresse else ""))
            else:
                QMessageBox.warning(self, "USt-IdNr.",
                                    f"{ustid} ist laut VIES UNGÜLTIG.")
        except Exception as exc:
            QMessageBox.warning(self, "USt-IdNr.",
                                f"Prüfung nicht möglich (offline?):\n{exc}")

    def _historie(self):
        name = self.e_name.text().strip() or self._original_name
        nr = self.e_kundennr.text().strip()
        if not name and not nr:
            return QMessageBox.information(self, "Historie",
                                           "Bitte Kunden auswählen.")
        if self._server_source:
            from ui.server_customer_history_binding import records,context,displayed,preview,navigate
            if context(self) is None:return False
            if self._history_context!=context(self):
                self._vorgaenge_anzeigen()
                return False
            recs=records(self)
        else:
            recs = [r for r in self.app.belege_records
                if (nr and (r.get("empfaenger") or {}).get("kundennr") == nr)
                or (not nr and name and (r.get("empfaenger") or {}).get("name")
                    == name)]
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Historie – {name or nr}")
        fit_to_screen(dlg, 860, 520, min_w=620, min_h=400)
        v = QVBoxLayout(dlg)
        if self._server_source:
            self._history_dialog=dlg
            count='Neueste '+str(len(recs)) if self._history_truncated else str(len(recs))
            v.addWidget(QLabel(f"{count} zentrale Vorgänge - Zahlungsdaten nicht verfügbar"))
        else:
            umsatz = sum(r.get("bezahlter_betrag", 0) for r in recs
                         if r.get("typ") not in ("Storno", "Bestellung"))
            v.addWidget(QLabel(f"{len(recs)} Vorgänge - "
                               f"Umsatz (bezahlt): {umsatz:.2f} EUR"))
        tree = QTreeWidget()
        tree.setColumnCount(6)
        tree.setHeaderLabels(["Nummer", "Typ", "Datum", "Betrag",
                              "Bezahlt", "Status"])
        tree.setAlternatingRowColors(True)
        tree.setSortingEnabled(True)
        tree.setRootIsDecorated(False)
        if not self._server_source:editable_columns(tree)
        for r in recs:
            if self._server_source:
                number,typ,datum,betrag,status=displayed(r)
                it=QTreeWidgetItem([number,typ,datum,betrag,'—',status])
            else:it = QTreeWidgetItem([
                r.get("rechnungsnummer", ""), r.get("typ", ""),
                r.get("datum", ""), f"{r.get('gesamtbetrag', 0):.2f} EUR",
                f"{r.get('bezahlter_betrag', 0):.2f} EUR",
                r.get("status", "")])
            it.setData(0, Qt.UserRole, r.get("id"))
            tree.addTopLevelItem(it)
        v.addWidget(tree, 1)

        def _hist_beleg(item):
            """Beleg anhand der gespeicherten ID frisch auflösen –
            zwischenzeitlich gelöschte Belege melden sich."""
            rid = item.data(0, Qt.UserRole)
            return next((r for r in self.app.belege_records
                         if r["id"] == rid), None)

        def _hist_oeffnen(item, _col):
            if self._server_source:return preview(self,item)
            rec = _hist_beleg(item)
            if not rec:
                return QMessageBox.information(
                    dlg, "Historie",
                    "Dieser Beleg ist nicht mehr vorhanden "
                    "(gelöscht).")
            from ui.vorschau_dialog import VorschauDialog
            VorschauDialog(self.app, rec, dlg).exec()

        def _hist_in_uebersicht(item):
            if self._server_source:return navigate(self,item,dlg)
            rec = _hist_beleg(item)
            if not rec:
                return QMessageBox.information(
                    dlg, "Historie",
                    "Dieser Beleg ist nicht mehr vorhanden "
                    "(gelöscht) und kann nicht in der Übersicht "
                    "angezeigt werden.")
            self.app.tabs.setCurrentWidget(self.app.uebersicht_tab)
            self.app.uebersicht_tab.refresh()
            self.app.uebersicht_tab.beleg_vorauswaehlen(rec["id"])
            dlg.accept()

        tree.itemDoubleClicked.connect(_hist_oeffnen)
        tree.setContextMenuPolicy(Qt.CustomContextMenu)

        def _hist_menu(pos):
            item = tree.itemAt(pos)
            if not item:
                return
            from PySide6.QtWidgets import QMenu
            menu = QMenu(tree)
            act_ueb = menu.addAction("In Übersicht anzeigen")
            act = menu.exec(tree.viewport().mapToGlobal(pos))
            if act == act_ueb:
                _hist_in_uebersicht(item)

        tree.customContextMenuRequested.connect(_hist_menu)
        b = QPushButton("Schließen")
        b.clicked.connect(dlg.accept)
        v.addWidget(b, alignment=Qt.AlignRight)
        try:dlg.exec()
        finally:
            if self._server_source:
                self._history_dialog=None
                tree.clear()
                dlg.deleteLater()

    # ====================================================== Dateien
    def _logo_anzeigen(self):
        bild = QPixmap(self._logo_pfad) if self._logo_pfad and os.path.isfile(self._logo_pfad) else QPixmap()
        self.logo_vorschau.setText("")
        if not bild.isNull():
            self.logo_vorschau.setPixmap(bild.scaled(
                128, 104, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            set_placeholder(self.logo_vorschau, "kunden_placeholder.svg")

    def logo_waehlen(self):
        if self._server_source:
            return False  # no local operation in a remote view
        if not self.e_name.text().strip():
            QMessageBox.information(self, "Kundenlogo", "Bitte zuerst einen Kundennamen eingeben.")
            return
        pfad, _ = QFileDialog.getOpenFileName(
            self, "Kundenlogo auswählen", "", "Bilder (*.png *.jpg *.jpeg *.webp)")
        if not pfad:
            return
        unterordner = os.path.join(data_dir(), "kunden_dateien",
                                  self.e_kundennr.text().strip() or "entwurf")
        os.makedirs(unterordner, exist_ok=True)
        import uuid
        ziel = os.path.join(unterordner, "logo_" + uuid.uuid4().hex + os.path.splitext(pfad)[1])
        shutil.copy2(pfad, ziel)
        self._logo_pfad = ziel
        self._logo_anzeigen()

    def logo_entfernen(self):
        if self._server_source:
            return False  # no local operation in a remote view
        # Datei bleibt als potentiell historisch referenzierter Anhang erhalten.
        self._logo_pfad = ""
        self._logo_anzeigen()

    def _datei_aktionen_aktualisieren(self, *_):
        vorhanden = bool(self.datei_liste.selectedItems())
        self.b_datei_ansehen.setEnabled(vorhanden)
        self.b_datei_loeschen.setEnabled(vorhanden)

    def _datei_hinzufuegen(self):
        if self._server_source:
            return False  # no local operation in a remote view
        if not self.e_name.text().strip():
            return QMessageBox.information(self, "Dateien",
                                           "Bitte zuerst Kunden anlegen/"
                                           "auswählen.")
        pfade, _ = QFileDialog.getOpenFileNames(
            self, "Dateien anhängen", "", "Alle Dateien (*.*)")
        if not pfade:
            return
        ziel_dir = os.path.join(
            os.path.join(data_dir(), "kunden_dateien"),
            self.e_kundennr.text().strip() or
            self.e_name.text().strip().replace(" ", "_"))
        os.makedirs(ziel_dir, exist_ok=True)
        for p in pfade:
            ziel = os.path.join(ziel_dir, os.path.basename(p))
            # Niemals bestehende Kundendokumente mit gleichem Dateinamen
            # überschreiben. Eine neue Datei bekommt einen eindeutigen Namen.
            if os.path.exists(ziel):
                import uuid
                basis, ext = os.path.splitext(os.path.basename(p))
                ziel = os.path.join(ziel_dir, f"{basis}_{uuid.uuid4().hex[:8]}{ext}")
            try:
                shutil.copy2(p, ziel)
            except OSError as exc:
                QMessageBox.warning(self, "Dateien", str(exc))
                continue
            it = QListWidgetItem(os.path.basename(ziel))
            it.setData(Qt.UserRole, ziel)
            self.datei_liste.addItem(it)
        self._datei_aktionen_aktualisieren()

    def _datei_entfernen(self):
        if self._server_source:
            return False  # no local operation in a remote view
        # Verknüpfung lösen, Datei nicht unwiderruflich vom Laufwerk
        # löschen (kann auch in alten Belegen referenziert sein).
        for it in self.datei_liste.selectedItems():
            self.datei_liste.takeItem(self.datei_liste.row(it))
        self._datei_aktionen_aktualisieren()

    def _datei_oeffnen(self):
        if self._server_source:
            return False  # no local operation in a remote view
        sel = self.datei_liste.selectedItems()
        if not sel:
            return QMessageBox.information(self, "Dateien",
                                           "Bitte Datei auswählen.")
        pfad = sel[0].data(Qt.UserRole)
        if pfad and os.path.exists(pfad):
            self.app._open_file(pfad)
        else:
            QMessageBox.warning(self, "Dateien", "Datei nicht gefunden.")

    # ====================================================== Mandat
    def _pick_mandat(self):
        if self._server_source:
            return False  # no local operation in a remote view
        name = self.e_name.text().strip()
        if not name:
            return QMessageBox.information(self, "Mandat",
                                           "Bitte zuerst Namen eingeben.")
        path, _ = QFileDialog.getOpenFileName(
            self, "Unterschriebenes Mandat auswählen", "",
            "PDF / Bilder (*.pdf *.png *.jpg *.jpeg)")
        if not path:
            return
        try:
            self._mandat_datei = store_mandat_file(
                path, name, self._original_nr or self.e_kundennr.text().strip())
        except OSError as exc:
            return QMessageBox.warning(self, "Mandat", f"Mandat konnte nicht abgelegt werden: {exc}")
        self.lbl_mandat.setText(os.path.basename(self._mandat_datei))
        self.cb_sepa.setChecked(True)

    def _mandat_erstellen(self):
        if self._server_source:
            return False  # no local operation in a remote view
        self.app._create_sepa_mandat(self._form_kunde())

    def _open_mandat(self):
        if self._server_source:
            return False  # no local operation in a remote view
        if self._mandat_datei and os.path.exists(self._mandat_datei):
            mandat = os.path.normcase(os.path.realpath(self._mandat_datei))
            if any(k.get("kundennr") != self._original_nr and k.get("mandat_datei")
                   and os.path.normcase(os.path.realpath(k["mandat_datei"])) == mandat
                   for k in self._customers()):
                return QMessageBox.warning(self, "Mandat",
                    "Diese Mandatsdatei ist mehreren Kunden zugeordnet. "
                    "Bitte das Original prüfen und dem richtigen Kunden erneut zuordnen.")
            self.app._open_file(self._mandat_datei)
        else:
            QMessageBox.information(self, "Mandat",
                                    "Keine Mandat-Datei hinterlegt.")

    # ====================================================== Liste
    def refresh(self, *_):
        q = self.e_search.text().strip().lower() \
            if hasattr(self, "e_search") else ""
        # Neuaufbau darf keine Selektionssignale auslösen: Das würde
        # den gerade geöffneten Kundendetailbereich wieder schließen.
        keep_nr = (self.e_kundennr.text().strip()
                   if self._original_name and self.detail_host.isVisible()
                   else "")
        keep_name = self._original_name if keep_nr else ""
        items = []
        # Die aktive Firma und Filterwerte während dieses Durchlaufs nicht
        # für jeden Kunden erneut aus der Navigation bzw. DB bestimmen.
        firma = self._aktives_unternehmen()
        firmenfilter = self.firmen_filter.currentData() or "aktuell"
        archivfilter = self.archiv_filter.currentData() or "aktiv"
        from core import storage as _storage
        from ui.collection_snapshot import geladene_liste
        kunden = (self._customers() if self._data_source is not None else geladene_liste(
            self, '_kunden_such_snapshot', _storage.KUNDEN_PATH, load_kunden))
        # Suchtexte nur bei aktiver Suche berechnen. Bei jedem Tastendruck
        # bleiben sie fuer denselben SQLite-Lesesnapshot wiederverwendbar.
        suchtexte = None
        if q:
            from ui.collection_snapshot import suchtexte_fuer_liste

            def kundensuchtext(k):
                return " ".join([
                    k.get("name", ""), k.get("kundennr", ""),
                    k.get("email", ""), k.get("telefon", ""),
                    k.get("ansprechpartner", ""), k.get("ort", ""),
                    k.get("ustid", ""),
                    " ".join(k.get("adresse_zeilen", [])),
                    " ".join(str(v) for v in
                             (k.get("formular_werte") or {}).values())])

            suchtexte = suchtexte_fuer_liste(
                self, '_kunden_suchtexte', kunden, kundensuchtext)
        for index, k in enumerate(kunden):
            if not kunden_scope.sichtbar(
                    k, firmenfilter, firma, archivfilter,
                    self._typ_filter, "alle"):
                continue
            if q and q not in suchtexte[index]:
                continue
            items.append(QTreeWidgetItem([
                k.get("kundennr", ""), k.get("name", ""),
                k.get("strasse", "") or ", ".join(
                    k.get("adresse_zeilen", [])[:1]),
                k.get("plz", ""), k.get("ort", ""),
                k.get("land", "Deutschland"), k.get("anrede", ""),
                k.get("ansprechpartner", ""), k.get("email", ""),
                k.get("telefon", ""), k.get("unternehmen_profil", ""),
                ("Alle Unternehmen" if k.get("unternehmensuebergreifend") else (k.get("unternehmen_profil", "") or "—")),
                "Archiviert" if k.get("archiviert") else "Aktiv"]))
        ersetze_baumzeilen(self.tree, items,
                           auswahl=keep_nr or keep_name or None,
                           auswahl_spalte=0 if keep_nr else 1)
        if self._server_source:
            from ui.server_customer_history_binding import clear,context
            current=context(self)
            loaded=getattr(self,'_history_context',None)
            pending=getattr(self,'_history_pending_context',None)
            if (current is None and (loaded is not None or pending is not None)) or (current is not None and current not in (loaded,pending)):
                clear(self)
            from ui.server_customer_contacts_binding import refreshed as contacts_refreshed
            contacts_refreshed(self)
        self._aktualisiere_bearbeitungsaktionen()
