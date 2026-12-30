"""Vollflächiger Stammdaten-Formulardesigner in Einstellungen → Daten.

Kein modaler Eigenschaftseditor: Stammdatentypen, Registerkarten, Felder,
Anzeigemodus, Regeln und Vorschau werden innerhalb der Einstellungsseite
bearbeitet. Konfigurationen liegen profilabhängig in SQLite.
"""
from copy import deepcopy

from PySide6.QtCore import Qt, QSize, Signal, QTimer
from PySide6.QtWidgets import (
    QWidget, QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QLineEdit,
    QComboBox, QCheckBox, QListWidget, QTableWidget, QTableWidgetItem,
    QGridLayout, QBoxLayout,
    QAbstractItemView, QHeaderView, QFormLayout, QGroupBox, QSplitter,
    QMessageBox, QPlainTextEdit, QToolButton, QInputDialog,
    QSizePolicy, QTabWidget, QListView, QStyle, QMenu, QToolBar, QTreeWidget, QTreeWidgetItem, QStackedWidget,
)

from core.stammdaten_eigenschaften import FELDTYPEN, laden, speichern, validiere
from ui.stammdaten_eigenschaften import _key_vorschlag
from core.stammdaten_feldkatalog import editor_konfiguration, speicher_konfiguration
from core import stammdaten_bereiche
from core.sichtbarkeitsregeln import registerregeln, sichtbar_wenn

ZIELE = (("kunden", "Kunden"), ("firmen", "Firmen"),
         ("personal", "Personal"), ("artikel", "Artikel"),
         ("lieferanten", "Lieferanten"))
MODI = (("beide", "Einfach & erweitert"), ("einfach", "Nur einfach"),
        ("erweitert", "Nur erweitert"))


class StammdatenZielwahl(QComboBox):
    """Platzsparender, DPI-stabiler Selektor mit Listen-Kompatibilität."""

    currentRowChanged = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.currentIndexChanged.connect(self.currentRowChanged.emit)

    def currentRow(self):
        return self.currentIndex()

    def setCurrentRow(self, index):
        self.setCurrentIndex(index)

    def addItem(self, *args):
        return super().addItem(*args)


class FeldOrdnerTabelle(QTreeWidget):
    """Tabelle mit Registerordnern und drag&drop-fähigen Feldern.

    Für ältere Integrationen bleiben rowCount/item/selectRow für FELDZEILEN
    verfügbar; echte Qt-Struktur ist der verschachtelte QTreeWidget-Baum.
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setColumnCount(5)
        self.setHeaderLabels(["Bezeichnung / Registerkarte", "Variablenschlüssel",
                              "Feldtyp", "Registerkarte", "Ansicht"])
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setRootIsDecorated(True)
        self.setAlternatingRowColors(True)
        self.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.setUniformRowHeights(True)
        self._on_move = None

    def field_items(self):
        return [folder.child(i) for folder in self._folders()
                for i in range(folder.childCount())]

    def _folders(self):
        return [self.topLevelItem(i) for i in range(self.topLevelItemCount())]

    def rowCount(self):
        return len(self.field_items())

    def item(self, row, col):
        fields = self.field_items()
        if not 0 <= row < len(fields):
            return None
        node = fields[row]
        class Cell:
            def text(self): return node.text(col)
            def data(self, role): return node.data(col, role)
        return Cell()

    def selectRow(self, row):
        fields=self.field_items()
        if 0 <= row < len(fields):
            self.setCurrentItem(fields[row])

    def dropEvent(self, event):
        super().dropEvent(event)
        if self._on_move:
            QTimer.singleShot(0, self._on_move)


class StammdatenDatenPanel(QWidget):
    """Eingebetteter Editor analog der Dokumenten-Vorlagenverwaltung."""

    def __init__(self, app=None, parent=None, *, data_provider=None):
        super().__init__(parent)
        # Die zweispaltige Editoransicht darf das Fenster nicht auf
        # ihre minimale Layoutbreite vergrößern, bevor sie sich stapelt.
        self.setMinimumSize(1, 1)
        self.app = app
        self._server_provider=data_provider
        self._ziele = (list(ZIELE) if data_provider is not None else list(stammdaten_bereiche.alle())) + [("auftraege", "Aufträge - Tabelle & Filter")]
        self.ziel = "kunden"
        self.cfg = self._load_config(self.ziel)
        self.cfg.setdefault("tab_modus", {})
        self.cfg.setdefault("tab_sichtbar_wenn", {} if data_provider is not None else deepcopy(registerregeln(self.cfg, self.ziel)))
        self._persisted_keys = {f["key"] for f in self.cfg["felder"]}
        self._loading = False
        self._dirty = False
        self._feld_index = -1

        # Aufbau wie „Dokumente & Vorlagen“: Bereichsfilter und zentrale
        # Registertabelle oben, integrierter Editor als Register darunter.
        # Anders als zuvor gibt es keine drei ineinander gedrückten Spalten.
        root = QVBoxLayout(self)
        from ui.tabellen_seitenlayout import tabellen_seitenrand
        tabellen_seitenrand(root)
        from ui.responsive_forms import form_scroll
        from ui.bedienhinweise import als_kurzinfo
        # Im Sidebar-Modus steht kein globales Ribbon zur Verfügung.
        # Ein kompakter Ribbon-Fallback verhindert, dass die Datenpflege
        # dort nach der Entfernung der alten Buttons unerreichbar wird.
        self._sidebar_ribbon = QToolBar("Daten", self)
        self._sidebar_ribbon.setObjectName("datenKontextRibbon")
        self._sidebar_ribbon.setMovable(False)
        self._sidebar_ribbon.setToolButtonStyle(Qt.ToolButtonTextOnly)
        for titel, aktion in (
                ("+ Eigenschaft", "feld_neu"),
                ("Duplizieren", "feld_duplizieren"),
                ("Entfernen", "feld_entfernen"),
                ("Feld ↑", "feld_hoch"),
                ("Feld ↓", "feld_runter"),
                ("Übernehmen", "feld_uebernehmen"),
                ("+ Register", "tab_neu"),
                ("Register entfernen", "tab_entfernen"),
                ("Register ↑", "tab_hoch"),
                ("Register ↓", "tab_runter"),
                ("Speichern", "speichern"),
                ("Zurücksetzen", "zuruecksetzen"),
                ("Spaltenwerte löschen", "spaltenwerte"),
                ("Datensätze löschen", "datensaetze"),
                ("Aufträge löschen", "auftraege_loeschen"),
                ("Bereich löschen", "bereich_loeschen")):
            action = self._sidebar_ribbon.addAction(titel)
            action.setData(aktion)
            action.triggered.connect(lambda _checked=False, key=aktion: self._ausloesen(key))
        root.addWidget(self._sidebar_ribbon)
        self._sidebar_ribbon.setVisible(self._sidebar_aktiv())
        top = QHBoxLayout()
        top.setSpacing(8)
        self._daten_filterzeile = top
        self.ziel_label = QLabel("Stammdatenbereich:")
        self.ziel_label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        top.addWidget(self.ziel_label)
        self.ziele = StammdatenZielwahl()
        self.ziele.setObjectName("stammdatenBereichWahl")
        self.ziele.setMinimumWidth(175)
        self.ziele.setMaximumWidth(270)
        self.ziele.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        for _key, label in self._ziele:
            self.ziele.addItem(label, _key)
            if data_provider is not None and _key not in ("kunden","firmen"):
                item=self.ziele.model().item(self.ziele.count()-1)
                item.setEnabled(False);item.setToolTip("Im Serverbetrieb noch nicht angebunden")
        self.ziele.setCurrentIndex(-1)  # Initialwechsel löst den Ladevorgang aus
        top.addWidget(self.ziele, 0, Qt.AlignLeft)
        self.suche = QLineEdit()
        self.suche.setProperty("glasSuchfeld", True)
        self.suche.setPlaceholderText("Felder durchsuchen …")
        self.suche.setClearButtonEnabled(True)
        self.suche.textChanged.connect(self._felder_anzeigen)
        top.addWidget(self.suche, 1)
        self.anzahl = QLabel("0 Eigenschaften")
        top.addWidget(self.anzahl)
        top.setStretch(0, 0)
        top.setStretch(1, 0)
        top.setStretch(2, 1)
        self.detail_oeffnen = QPushButton('Eigenschaft / Register öffnen')
        self.detail_oeffnen.setObjectName('datenDetailOeffnenKompakt')
        top.addWidget(self.detail_oeffnen)
        root.addLayout(top)

        # Aktionen sind an das kontextsensitive Ribbon "Einstellungen → Daten"
        # gebunden. Die Widgets bleiben als interne Zustands-Adapter erhalten,
        # werden jedoch NICHT in einen eigenen, platzraubenden Toolbar eingebaut.
        self.b_neues_feld = QPushButton("+ Eigenschaft", self)
        self.b_neues_feld.clicked.connect(self._feld_neu)
        self._sekundaer_buttons = {}
        self._sekundaer_aktionen = (("Duplizieren", self._feld_duplizieren),
              ("Entfernen", self._feld_loeschen),
              ("↑", lambda: self._feld_verschieben(-1)),
              ("↓", lambda: self._feld_verschieben(1)))
        for label, method in self._sekundaer_aktionen:
            button = QPushButton(label, self)
            button.clicked.connect(method)
            self._sekundaer_buttons[label] = button
            if label == "Entfernen":
                self.b_entfernen = button
        self.b_mehr = QToolButton(self)
        self.b_mehr.setText("Weitere Aktionen ▾")
        menu = QMenu(self.b_mehr)
        for label, method in self._sekundaer_aktionen:
            menu.addAction(label, method)
        self.b_mehr.setMenu(menu)
        self.b_spalte_loeschen = QPushButton("Spaltendaten löschen", self)
        self.b_spalte_loeschen.clicked.connect(self._spaltenwerte_loeschen)
        self._spalte_menu_action = menu.addAction("Spaltendaten löschen …", self._spaltenwerte_loeschen)
        self.b_uebernehmen = QPushButton("Übernehmen", self)
        self.b_uebernehmen.clicked.connect(self._feld_commit)
        self.b_uebernehmen.setEnabled(False)
        self.b_reset = QPushButton("Zurücksetzen", self)
        self.b_reset.clicked.connect(self._zuruecksetzen)
        self.b_save = QPushButton("Speichern", self)
        self.b_save.clicked.connect(self.speichern)
        self.b_save.setEnabled(False)
        self.info = QLabel("Gespeichert", self)
        # Die Zustandswidgets bleiben unsichtbar. Sämtliche Aktionen werden
        # über den RibbonShell-Controller ausgelöst.
        for button in (self.b_neues_feld, *self._sekundaer_buttons.values(),
                       self.b_mehr, self.b_spalte_loeschen, self.b_uebernehmen,
                       self.b_reset, self.b_save, self.info):
            button.hide()

        split = QSplitter(Qt.Horizontal)
        self.content_splitter = split
        split.setChildrenCollapsible(False)
        split.setHandleWidth(2)
        root.addWidget(split, 1)
        if data_provider is None:
            from ui.auftrag_ansicht_editor import AuftragsAnsichtEditor
            self.auftrag_ansicht_panel = AuftragsAnsichtEditor(self.app, self)
        else:
            self.auftrag_ansicht_panel=QWidget(self)
        self.auftrag_ansicht_panel.hide()
        root.addWidget(self.auftrag_ansicht_panel, 1)
        self.felder = FeldOrdnerTabelle(self)
        self.felder.setObjectName("stammdatenOrdnerTabelle")
        self.felder.setMinimumWidth(240)
        self.felder.setMinimumHeight(150)
        self.felder.setToolTip("Registerordner und Felder per Drag-and-drop umsortieren; Register doppelklicken zum Umbenennen")
        self.felder.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.felder.header().setSectionResizeMode(1, QHeaderView.Interactive)
        self.felder.header().setSectionResizeMode(2, QHeaderView.Interactive)
        self.felder.header().setSectionResizeMode(3, QHeaderView.Interactive)
        self.felder.header().setSectionResizeMode(4, QHeaderView.Interactive)
        self.felder.header().setMinimumSectionSize(65)
        self.felder.header().resizeSection(1, 145)
        self.felder.header().resizeSection(2, 100)
        self.felder.header().resizeSection(3, 135)
        self.felder.header().resizeSection(4, 120)
        self.felder.header().setStretchLastSection(False)
        self.felder._on_move = self._baum_synchronisieren
        self.felder.itemChanged.connect(self._baum_element_geaendert)
        self.felder.itemDoubleClicked.connect(self._baum_doppelklick)
        split.addWidget(self.felder)

        self.editor_tabs = QTabWidget()
        from ui.flat_detail_tabs import ohne_register_trennlinie
        self.editor_tabs.setUsesScrollButtons(True)
        self.editor_tabs.setMinimumHeight(180)
        from ui.tab_style import RIBBON_TABS_QSS
        self.editor_tabs.setStyleSheet(RIBBON_TABS_QSS)
        # Nach dem QSS anwenden, damit die native Pane-Basislinie
        # nicht wieder vom Plattformstil eingeblendet wird.
        ohne_register_trennlinie(self.editor_tabs)
        split.addWidget(self.editor_tabs)
        self.editor_tabs.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        from ui.stammdaten_splitview import splitter_absichern
        splitter_absichern(split, table_minimum=300, detail_minimum=340)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)
        split.splitterMoved.connect(self._tabellenbreite_geaendert)
        from ui.responsive_single_panel import ResponsiveSinglePanel
        self._single_panel = ResponsiveSinglePanel(
            split, self.editor_tabs, self.detail_oeffnen,
            title='Eigenschaft / Register bearbeiten', breakpoint=1160, scroll_popup=False)

        # Die Eigenschaftsdefinition nutzt zwei kompakte Spalten, statt den
        # halben Bildschirm dauerhaft mit einem Inspector zu belegen.
        eigenschaften = QWidget()
        props = QGridLayout(eigenschaften)
        self._property_layout = props
        props.setContentsMargins(12, 8, 12, 8)
        props.setHorizontalSpacing(16)
        props.setVerticalSpacing(8)
        left_group = QGroupBox("Definition")
        left_form = QFormLayout(left_group)
        right_group = QGroupBox("Verhalten und Regeln")
        right_form = QFormLayout(right_group)
        self.label = QLineEdit()
        self.key = QLineEdit()
        self.label.editingFinished.connect(self._auto_key)
        self.key.setToolTip("Der Variablenschlüssel ist nach dem Speichern unveränderlich.")
        self.typ = QComboBox()
        if data_provider is not None:
            from core.customer_property_fields import TYPES
            self.typ.addItems(TYPES)
        else:self.typ.addItems(FELDTYPEN)
        self.feld_tab = QComboBox()
        self.feld_modus = QComboBox()
        for key, title in MODI:
            self.feld_modus.addItem(title, key)
        self.pflicht = QCheckBox("Eingabe erforderlich")
        self.standard = QLineEdit()
        self.link_quelle = QComboBox()
        self.link_quelle.setObjectName('datenVerknuepfungQuelle')
        self.link_quelle.addItem('Quellbereich wählen', '')
        for ident, name in (stammdaten_bereiche.alle() if data_provider is None else []):
            self.link_quelle.addItem(name, ident)
        self.link_mapping = QLineEdit()
        self.link_mapping.setObjectName('datenVerknuepfungMapping')
        self.link_mapping.setPlaceholderText('name=feld_name, telefon=feld_telefon')
        self.link_mapping.setToolTip('Quellfeld=Zielfeld, kommagetrennt. Die Verknüpfung speichert die Quell-ID.')
        self.optionen = QLineEdit()
        self.optionen.setPlaceholderText("Auswahlwerte, Summenfelder …")
        self.bedingung = QComboBox()
        self.bedingung_wert = QLineEdit()
        self.bedingung_wert.setPlaceholderText("Erlaubte Werte, Komma-getrennt")
        for name, widget in (("Bezeichnung", self.label),
                             ("Variablenschlüssel", self.key),
                             ("Feldtyp", self.typ),
                             ("Registerkarte", self.feld_tab)):
            left_form.addRow(name + ":", widget)
        right_form.addRow('Verknüpfter Bereich:', self.link_quelle)
        self.link_mapping_button = QPushButton('Felder zuordnen …')
        self.link_mapping_button.setObjectName('datenVerknuepfungMappingGUI')
        self.link_mapping_button.clicked.connect(lambda: self._mapping_dialog(False))
        right_form.addRow('Feldzuordnungen:', self.link_mapping_button)
        self.link_mapping.hide()  # internes Kompatibilitätsfeld (Alt-Konfigurationen)
        self.link_quelle.setVisible(False)
        self.link_mapping_button.setVisible(False)
        # Regel für Ja/Nein-Felder: Datensatz zusätzlich in einem anderen
        # Stammdatenbereich als Referenz auswählbar machen. Keine Kopie.
        self.freigabe_ziel = QComboBox()
        self.freigabe_ziel.setObjectName('datenCheckboxFreigabeZiel')
        self.freigabe_ziel.addItem('Keine Bereichsfreigabe', '')
        for ident,name in (stammdaten_bereiche.alle() if data_provider is None else []):
            self.freigabe_ziel.addItem(name, ident)
        self.freigabe_mapping = QLineEdit()
        self.freigabe_mapping.setObjectName('datenCheckboxFreigabeMapping')
        self.freigabe_mapping.setPlaceholderText('name=name, telefon=telefon')
        self.freigabe_mapping.setToolTip(
            'Quellfeld=Zielfeld. Werte werden aus der Quelle gelesen, nicht kopiert.')
        right_form.addRow('Als Datensatz auswählbar in:', self.freigabe_ziel)
        self.freigabe_mapping_button = QPushButton('Felder zuordnen …')
        self.freigabe_mapping_button.setObjectName('datenCheckboxFreigabeMappingGUI')
        self.freigabe_mapping_button.clicked.connect(lambda: self._mapping_dialog(True))
        right_form.addRow('Freigabe-Feldmapping:', self.freigabe_mapping_button)
        self.freigabe_ziel.hide()
        self.freigabe_mapping.hide()  # Kompatibilität mit gespeicherten Mappings
        self.freigabe_mapping_button.hide()
        for name, widget in (("Anzeigen in", self.feld_modus),
                             ("Standardwert", self.standard),
                             ("Optionen / Summenfelder", self.optionen),
                             ("Sichtbar, wenn", self.bedingung),
                             ("Werte", self.bedingung_wert)):
            right_form.addRow(name + ":", widget)
        right_form.addRow("", self.pflicht)
        self.left_group = left_group
        self.right_group = right_group
        props.addWidget(left_group, 0, 0)
        props.addWidget(right_group, 0, 1)
        props.setColumnStretch(0, 1)
        props.setColumnStretch(1, 1)
        self.editor_group = eigenschaften
        # Bei null definierten Eigenschaften keine grauen, vermeintlich
        # defekten Eingabefelder anzeigen, sondern eine klare Einstiegshilfe.
        editor_page = QWidget()
        editor_page_layout = QVBoxLayout(editor_page)
        editor_page_layout.setContentsMargins(0, 0, 0, 0)
        self._leerer_editor = QWidget()
        leer_layout = QVBoxLayout(self._leerer_editor)
        leer_layout.addStretch(1)
        leer_text = QLabel("Eigenschaft oder Register auswählen")
        leer_text.setAlignment(Qt.AlignCenter)
        leer_text.setWordWrap(True)
        leer_text.setStyleSheet("color: palette(mid);")
        als_kurzinfo(leer_text, "Systemfelder sind geschützt. Eigene Felder legst du im Ribbon unter Eigenschaften an.")
        leer_layout.addWidget(leer_text)
        leer_layout.addStretch(1)
        editor_scroll = form_scroll(eigenschaften, rahmen=False)
        self.inspector_stack = QStackedWidget()
        self.inspector_stack.addWidget(self._leerer_editor)
        self.inspector_stack.addWidget(editor_scroll)
        editor_page_layout.addWidget(self.inspector_stack, 1)
        self.editor_tabs.addTab(editor_page, "Eigenschaft / Register bearbeiten")
        for entry in (self.label, self.key, self.standard,
                      self.optionen, self.bedingung_wert):
            entry.editingFinished.connect(self._feld_commit)
        for option in (self.typ, self.feld_tab, self.feld_modus, self.bedingung):
            option.currentIndexChanged.connect(self._feld_commit)
        self.pflicht.toggled.connect(self._feld_commit)
        self.link_quelle.currentIndexChanged.connect(self._feld_commit)
        self.link_mapping.editingFinished.connect(self._feld_commit)
        self.freigabe_ziel.currentIndexChanged.connect(self._feld_commit)
        self.freigabe_mapping.editingFinished.connect(self._feld_commit)

        register = QWidget()
        reg_row = QHBoxLayout(register)
        reg_row.setContentsMargins(8, 8, 8, 0)
        self._register_zeile = reg_row
        reg_row.setProperty("responsiveFixedRow", True)
        reg_links = QVBoxLayout()
        reg_links.addWidget(QLabel("Registerkarten"))
        self.tabs = QListWidget()
        reg_links.addWidget(self.tabs, 1)
        reg_row.addLayout(reg_links, 2)
        reg_rechts = QVBoxLayout()
        rename_group = QGroupBox("Registerkarte bearbeiten")
        rename_form = QFormLayout(rename_group)
        self.tab_name = QLineEdit()
        self.tab_name.setPlaceholderText("Bezeichnung der Registerkarte")
        self.tab_name.editingFinished.connect(self._tab_commit)
        rename_form.addRow("Name:", self.tab_name)
        self.tab_modus = QComboBox()
        for key, title in MODI:
            self.tab_modus.addItem(title, key)
        self.tab_modus.currentIndexChanged.connect(self._tab_modus)
        rename_form.addRow("Anzeigen in:", self.tab_modus)
        self.tab_bedingung = QComboBox()
        self.tab_bedingung.currentIndexChanged.connect(self._tab_regel_speichern)
        rename_form.addRow("Sichtbar, wenn:", self.tab_bedingung)
        self.tab_bedingung_operator = QComboBox()
        self.tab_bedingung_operator.addItem("ist einer der Werte", "ist")
        self.tab_bedingung_operator.addItem("ist keiner der Werte", "ist_nicht")
        self.tab_bedingung_operator.currentIndexChanged.connect(self._tab_regel_speichern)
        rename_form.addRow("Bedingung:", self.tab_bedingung_operator)
        self.tab_bedingung_werte = QLineEdit()
        self.tab_bedingung_werte.setPlaceholderText("z. B. Geschäft (mehrere mit Komma)")
        self.tab_bedingung_werte.editingFinished.connect(self._tab_regel_speichern)
        rename_form.addRow("Wert(e) gleich:", self.tab_bedingung_werte)
        reg_rechts.addWidget(rename_group)
        als_kurzinfo(rename_group, "Die Registerkarten gelten für alle Datensätze des Bereichs. Verborgene Felder behalten ihre Werte.")
        reg_rechts.addStretch(1)
        reg_row.addLayout(reg_rechts, 3)
        register = form_scroll(register, rahmen=False)
        self.inspector_stack.addWidget(register)
        self.register_editor = register

        vorschauseite = QWidget()
        v_root = QVBoxLayout(vorschauseite)
        v_root.setContentsMargins(12, 8, 12, 8)
        pv_top = QHBoxLayout()
        self._vorschau_leiste = pv_top
        pv_top.addWidget(QLabel("Modus:"))
        self.preview_modus = QComboBox()
        self.preview_modus.addItem("Einfach", "einfach")
        self.preview_modus.addItem("Erweitert", "erweitert")
        self.preview_modus.currentIndexChanged.connect(self._preview)
        pv_top.addWidget(self.preview_modus)
        pv_top.addWidget(QLabel("Wenn-dann testen:"))
        self.preview_regelfeld = QComboBox()
        self.preview_regelfeld.setMinimumContentsLength(8)
        self.preview_regelfeld.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.preview_regelfeld.currentIndexChanged.connect(self._preview)
        pv_top.addWidget(self.preview_regelfeld)
        self.preview_regelwert = QComboBox()
        self.preview_regelwert.setEditable(True)
        self.preview_regelwert.setMinimumContentsLength(8)
        self.preview_regelwert.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.preview_regelwert.currentTextChanged.connect(self._preview)
        pv_top.addWidget(self.preview_regelwert)
        pv_top.addStretch()
        v_root.addLayout(pv_top)
        self.preview_tabs = QTabWidget()
        ohne_register_trennlinie(self.preview_tabs)
        self.preview_tabs.setUsesScrollButtons(True)
        self.vorschau = self.preview_tabs  # kompatible Referenz für Aufrufer
        v_root.addWidget(self.preview_tabs, 1)
        self.editor_tabs.addTab(vorschauseite, "Formularvorschau")

        # Systemfilter der bestehenden Fachmasken sind fest im Modul
        # implementiert, während selbst angelegte Filter in cfg['filter']
        # gespeichert sind. Beides getrennt und ehrlich anzeigen.
        filter_page = QWidget()
        filter_layout = QVBoxLayout(filter_page)
        filter_layout.addWidget(QLabel(
            "Vorhandene Fachfilter (fest integriert, hier nur lesbar):"))
        self.system_filter_liste = QListWidget()
        self.system_filter_liste.setObjectName('datenEditorSystemfilter')
        self.system_filter_liste.setSelectionMode(QAbstractItemView.NoSelection)
        self.system_filter_liste.setFocusPolicy(Qt.NoFocus)
        self.system_filter_liste.setMaximumHeight(122)
        filter_layout.addWidget(self.system_filter_liste)
        filter_layout.addWidget(QLabel("Eigene Datensatzfilter"))
        self.filter_liste = QListWidget()
        als_kurzinfo(self.filter_liste, "Eigene Filter im Daten-Ribbon hinzufügen oder entfernen. Die Reihenfolge bestimmt die Anzeige in der Fachseite.")
        self.filter_liste.setDragDropMode(QAbstractItemView.InternalMove)
        self.filter_liste.model().rowsMoved.connect(self._filter_reihenfolge)
        filter_layout.addWidget(self.filter_liste,1)
        self.editor_tabs.addTab(filter_page, "Filter")

        # Nur als Ausweichweg für eingeklapptes oder angepasstes Ribbon.
        self._daten_footer = QWidget(self)
        footer = QHBoxLayout(self._daten_footer)
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(8)
        self.b_reset.setProperty("class", "secondary")
        footer.addStretch(1)
        footer.addWidget(self.info)
        footer.addWidget(self.b_reset)
        footer.addWidget(self.b_save)
        root.addWidget(self._daten_footer)
        self._statusleiste_label = None
        self._ribbon_pruefung = QTimer(self)
        self._ribbon_pruefung.setSingleShot(True)
        self._ribbon_pruefung.timeout.connect(self._aktionen_und_status_anzeigen)
        self._beobachtetes_ribbon = None
        self.b_save.setObjectName('datenSplitSpeichern')
        self.b_reset.setObjectName('datenSplitZuruecksetzen')

        self.ziele.currentRowChanged.connect(self._ziel_gewechselt)
        self.tabs.currentRowChanged.connect(self._tab_gewechselt)
        self.felder.itemSelectionChanged.connect(self._feld_gewechselt)
        self.ziele.setCurrentRow(0)
        self.editor_tabs.installEventFilter(self)
        self._responsive_anpassen(self.width())
        if data_provider is not None:
            data_provider.attach(self)
            self._server_controls()

    def _load_config(self,ziel):
        if self._server_provider is not None:return self._server_provider.section(ziel)
        return editor_konfiguration(ziel,laden(ziel))

    def _server_reload(self,reset_target=False):
        """Only provider snapshots may replace this remote designer."""
        if self._server_provider is None:return
        if reset_target:
            self.ziel="kunden";self.ziele.blockSignals(True);self.ziele.setCurrentRow(0);self.ziele.blockSignals(False)
            self.suche.clear()
            self._loading=True
            for widget in (self.label,self.key,self.standard,self.optionen,self.bedingung_wert,self.link_mapping,self.freigabe_mapping,self.preview_regelwert):
                widget.clear()
            self._loading=False
        self.cfg=self._load_config(self.ziel)
        self.cfg.setdefault("tab_modus",{});self.cfg.setdefault("tab_sichtbar_wenn",{})
        self._persisted_keys={f["key"] for f in self.cfg["felder"]}
        self._feld_index=-1;self._dirty=False
        self._refresh();self._status_setzen("Gespeichert" if self._server_provider.base is not None else "Zentrale Definition nicht geladen")
        self._server_controls()

    def _server_controls(self):
        p=self._server_provider
        if p is None:return
        edit=p.can_edit();selected=0<=self._feld_index<len(self.cfg["felder"])
        self.ziele.setEnabled(not p.busy and p.pending is None)
        self.felder.setDragEnabled(edit);self.felder.setAcceptDrops(edit)
        self.editor_group.setEnabled(edit and selected)
        self.b_neues_feld.setEnabled(edit)
        self.b_uebernehmen.setEnabled(edit and selected)
        self.b_entfernen.setEnabled(edit and selected)
        self._sekundaer_buttons["Duplizieren"].setEnabled(edit and selected)
        self.b_save.setEnabled(p.can_save())
        self.b_reset.setEnabled(p.active() and not p.busy)
        self.b_spalte_loeschen.setEnabled(False);self._spalte_menu_action.setEnabled(False)
        # All central fields in this stage use the existing default register
        # and both modes. Unsupported layout/lookup/release operations cannot
        # be invoked through widgets, toolbar or direct callback.
        for widget in (self.feld_tab,self.feld_modus,self.bedingung,self.bedingung_wert,
                       self.link_quelle,self.link_mapping_button,self.freigabe_ziel,self.freigabe_mapping_button,
                       self.tab_name,self.tab_modus,self.tab_bedingung,self.tab_bedingung_operator,self.tab_bedingung_werte,
                       self.filter_liste):widget.setEnabled(False)
        if selected:
            f=self.cfg["felder"][self._feld_index]
            self.typ.setEnabled(edit and f["key"] not in self._persisted_keys)
        self.editor_tabs.setTabEnabled(2,False)
        self.register_editor.setEnabled(False)
        for action in self._sidebar_ribbon.actions():
            action.setEnabled(self.server_action_allowed(action.data()))
        update=getattr(getattr(self.app,"tabs",None),"zustand_aktualisieren",None)
        if callable(update):update()

    def server_action_allowed(self,key):
        p=self._server_provider
        if p is None:return True
        if key=="speichern":return p.can_save()
        if key=="zuruecksetzen":return p.active() and not p.busy
        if not p.can_edit():return False
        selected=0<=self._feld_index<len(self.cfg["felder"])
        return key=="feld_neu" or (selected and key in ("feld_duplizieren","feld_entfernen","feld_hoch","feld_runter","feld_uebernehmen"))

    def _sidebar_aktiv(self):
        if self.app is None:
            return False
        from ui.ribbon import RibbonShell
        return not isinstance(getattr(self.app, "tabs", None), RibbonShell)

    def _ausloesen(self, aktion):
        if self._server_provider is not None and not self.server_action_allowed(aktion):return False
        if aktion == "auftraege_loeschen":
            settings_tab = getattr(self.app, "settings_tab", None)
            if settings_tab is not None:
                return settings_tab.daten_ribbon_aktion(aktion)
            return
        return self.ribbon_aktion(aktion)

    def showEvent(self, event):
        super().showEvent(event)
        self._sidebar_ribbon.setVisible(self.ziel != "auftraege" and self._sidebar_aktiv())
        self._daten_ribbon_beobachten()
        self._aktionen_und_status_anzeigen()
        self._ribbon_pruefung.start(0)

    def hideEvent(self, event):
        if self._statusleiste_label is not None:
            self._statusleiste_label.hide()
        super().hideEvent(event)

    def _daten_ribbon_beobachten(self):
        from ui.ribbon import RibbonShell
        shell = getattr(self.app, "tabs", None)
        if not isinstance(shell, RibbonShell) or shell is self._beobachtetes_ribbon:
            return
        alt = self._beobachtetes_ribbon
        if alt is not None:
            from shiboken6 import isValid
            if isValid(alt):
                # The server-shell transfer has already disconnected every
                # top-level signal before retiring the old native shell.
                if self._server_provider is None:
                    alt.currentChanged.disconnect(self._daten_ribbon_aktualisiert)
                    alt.band_visible_changed.disconnect(self._daten_ribbon_aktualisiert)
                alt.body_stack.removeEventFilter(self)
                alt.body_stack.currentChanged.disconnect(self._daten_ribbon_aktualisiert)
        self._beobachtetes_ribbon = shell
        shell.currentChanged.connect(self._daten_ribbon_aktualisiert)
        shell.band_visible_changed.connect(self._daten_ribbon_aktualisiert)
        shell.body_stack.installEventFilter(self)
        shell.body_stack.currentChanged.connect(self._daten_ribbon_aktualisiert)

    def _daten_ribbon_aktualisiert(self, *_):
        self._ribbon_pruefung.start(0)

    def _ribbon_hat_abschlussaktionen(self):
        from shiboken6 import isValid
        from ui.ribbon import RibbonShell
        shell = getattr(self.app, "tabs", None)
        if not isinstance(shell, RibbonShell) or not shell.body_stack.isVisible():
            return False
        aktuell = shell.body_stack.currentWidget()
        if aktuell is None:
            return False
        benoetigt = {"daten.speichern", "daten.zuruecksetzen"}
        erreichbar = set()
        page = shell._pages[shell._current] if 0 <= shell._current < len(shell._pages) else {}
        koerper = list(page.get("bodies", {}).values())
        koerper += [item["body"] for item in (page.get("sub") or {}).get("items", ())]
        body = next((entry for entry in koerper if entry["scroll"] is aktuell), {})
        overflow = body.get("overflow")
        menu_aktionen = ()
        if overflow is not None and isValid(overflow) and aktuell.isAncestorOf(overflow):
            if not overflow.property("datenAbschlussBeobachtet"):
                overflow.setProperty("datenAbschlussBeobachtet", True)
                overflow.installEventFilter(self)
            if overflow.menu() is not None and overflow.isVisibleTo(aktuell):
                menu_aktionen = body.get("hidden_commands", ())
        for knopf, spec, slot, _ in shell._buttons:
            key = spec.get("key")
            if key not in benoetigt or not isValid(knopf) or not aktuell.isAncestorOf(knopf):
                continue
            if not knopf.property("datenAbschlussBeobachtet"):
                knopf.setProperty("datenAbschlussBeobachtet", True)
                knopf.installEventFilter(self)
            if slot is not None and (knopf.isVisibleTo(aktuell) or knopf in menu_aktionen):
                erreichbar.add(key)
        return erreichbar == benoetigt

    def _aktionen_und_status_anzeigen(self):
        daten_aktiv = self.ziel != "auftraege"
        fallback = daten_aktiv and not self._ribbon_hat_abschlussaktionen()
        statusbar = getattr(self.app, "statusBar", None)
        if self._statusleiste_label is None and daten_aktiv and self.isVisible() and callable(statusbar):
            leiste = statusbar()
            if leiste is not None:
                label = self._statusleiste_label = QLabel(leiste)
                label.setObjectName("datenFormularStatus")
                label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                leiste.addWidget(label, 1)
                self.destroyed.connect(label.deleteLater)
        self.b_save.setVisible(fallback)
        self.b_reset.setVisible(fallback)
        lokaler_status = daten_aktiv and self._statusleiste_label is None
        self.info.setVisible(lokaler_status)
        self._daten_footer.setVisible(fallback or lokaler_status)
        if self._statusleiste_label is not None:
            text = self.info.text()
            self._statusleiste_label.setText(text)
            self._statusleiste_label.setToolTip(text)
            self._statusleiste_label.setVisible(daten_aktiv and self.isVisible())

    def _status_setzen(self, text):
        self.info.setText(text)
        self._aktionen_und_status_anzeigen()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._responsive_anpassen(event.size().width())

    def eventFilter(self, watched, event):
        from PySide6.QtCore import QEvent
        if watched is self.editor_tabs and event.type() == QEvent.Resize:
            self._eigenschaften_anpassen()
        if (self._beobachtetes_ribbon is not None and watched is self._beobachtetes_ribbon.body_stack
                and event.type() in (QEvent.Show, QEvent.Hide, QEvent.LayoutRequest,
                                     QEvent.ChildAdded, QEvent.ChildRemoved)):
            self._daten_ribbon_aktualisiert()
        if event.type() in (QEvent.Show, QEvent.Hide) and watched.property("datenAbschlussBeobachtet"):
            self._daten_ribbon_aktualisiert()
        return super().eventFilter(watched, event)

    def _tabellenbreite_geaendert(self, *_):
        self._tabellenbreite_manuell = True
        self._eigenschaften_anpassen()

    def _responsive_anpassen(self, breite):
        """Gemeinsame Master-Detail-Darstellung wie Kunden und Warenwirtschaft."""
        self.ziel_label.setVisible(breite >= 580)
        self.detail_oeffnen.setText("Details öffnen" if breite < 760 else "Eigenschaft / Register öffnen")
        self._daten_filterzeile.setDirection(QBoxLayout.TopToBottom if breite < 500 else QBoxLayout.LeftToRight)
        self.anzahl.setVisible(breite >= 760)
        # Unterhalb der Schwelle keine gestapelte Splitview: nur der Baum.
        # Die aktuelle Eigenschaft bleibt im separaten Editor abrufbar.
        from ui.sizing import compact_display
        panel = self._single_panel
        narrow = compact_display(self.content_splitter, breite, breakpoint=panel.breakpoint)
        enabled = self.ziel != 'auftraege'
        if narrow != panel._narrow or enabled != getattr(self, '_details_enabled', None):
            self._details_enabled = enabled
            panel.update(breite, enabled=enabled, is_narrow=narrow)
        if (not narrow and panel.dialog is None and enabled
                and not getattr(self, '_tabellenbreite_manuell', False)):
            left = round(breite * .58)
            self.content_splitter.setSizes([left, breite - left])
        self._eigenschaften_anpassen()

    def _eigenschaften_anpassen(self):
        layout = self._property_layout
        schmal = self.editor_tabs.width() < 540
        self._vorschau_leiste.setDirection(QBoxLayout.TopToBottom if schmal else QBoxLayout.LeftToRight)
        # Der Registerinhalt ist selbst scrollbar; keine zweite Schicht im Popup.
        self._register_zeile.setDirection(QBoxLayout.TopToBottom if schmal else QBoxLayout.LeftToRight)
        self.tabs.setMaximumHeight(145 if schmal else 16777215)
        right_row = 1 if self.editor_tabs.width() < 760 else 0
        right_col = 0 if right_row else 1
        if (layout.getItemPosition(layout.indexOf(self.right_group))[:2]
                != (right_row, right_col)):
            layout.addWidget(self.right_group, right_row, right_col)
        layout.setColumnStretch(1, 0 if right_row else 1)

    def ribbon_aktion(self, aktion):
        """Eintrittspunkt aller kontextbezogenen Ribbon-Aktionen."""
        if self._server_provider is not None and not self.server_action_allowed(aktion):return False
        funktionen = {
            "feld_neu": self._feld_neu,
            "feld_duplizieren": self._feld_duplizieren,
            "feld_entfernen": self._feld_loeschen,
            "feld_hoch": lambda: self._feld_verschieben(-1),
            "feld_runter": lambda: self._feld_verschieben(1),
            "feld_uebernehmen": self._feld_commit,
            "spaltenwerte": self._spaltenwerte_loeschen,
            "speichern": self.speichern,
            "zuruecksetzen": self._zuruecksetzen,
            "tab_neu": self._tab_neu,
            "tab_entfernen": self._tab_loeschen,
            "tab_hoch": lambda: self._tab_verschieben(-1),
            "tab_runter": lambda: self._tab_verschieben(1),
            "bereich_neu": self._bereich_neu,
            "bereich_umbenennen": self._bereich_umbenennen,
            "bereich_loeschen": self._bereich_loeschen,
            "filter_neu": self._filter_neu,
            "filter_entfernen": self._filter_entfernen,
        }
        if aktion == "datensaetze":
            return self._datensaetze_loeschen()
        if aktion not in funktionen:
            raise KeyError(aktion)
        return funktionen[aktion]()

    def _datensaetze_loeschen(self):
        """Datensätze des ausgewählten Stammdatenbereichs gesichert löschen."""
        if self._server_provider is not None:return False
        ziel = dict(self._ziele)[self.ziel]
        if self._dirty:
            QMessageBox.warning(self, "Ungespeicherte Änderungen",
                                "Bitte zuerst die Formulardefinition speichern.")
            return
        antwort = QMessageBox.warning(
            self, "Sämtliche Stammdaten löschen?",
            f"Alle Datensätze im Bereich {ziel} dauerhaft löschen?\n\n"
            "Die Felddefinitionen und Registerkarten bleiben erhalten. "
            "Verknüpfte Belege und Buchungen werden NICHT gelöscht und können "
            "danach verwaiste Referenzen enthalten.\n\n"
            "Vor der Änderung wird eine SQLite-Sicherung erstellt. "
            "Die Wiederherstellung ist nur über diese Sicherung möglich.",
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
        if antwort != QMessageBox.Yes:
            return
        wort = f"{ziel.upper()} LÖSCHEN"
        bestaetigung, ok = QInputDialog.getText(
            self, "Löschung bestätigen", f"Zur endgültigen Löschung exakt {wort} eingeben:")
        if not ok or bestaetigung.strip() != wort:
            return
        try:
            from application.stammdaten_bereinigung_service import datensaetze_loeschen
            anzahl, backup = datensaetze_loeschen(
                self.ziel, session=getattr(self.app, "session", None))
        except Exception as exc:
            QMessageBox.critical(self, "Stammdaten nicht gelöscht", str(exc))
            return
        QMessageBox.information(self, "Stammdaten gelöscht",
                                f"{anzahl} Datensätze aus {ziel} gelöscht.\n"
                                f"SQLite-Sicherung: {backup}\n"
                                "Bitte die betroffenen Ansichten neu laden.")
        if self.app is not None:
            for name in ("kunden_tab", "artikelverwaltung_tab", "personal_tab"):
                view = getattr(self.app, name, None)
                refresh = getattr(view, "refresh", None)
                if callable(refresh):
                    refresh()

    def _set_dirty(self):
        self._dirty = True
        self._status_setzen("Ungespeicherte Änderungen")
        self.b_save.setEnabled(True)
        if self._server_provider is not None:self._server_provider.controls()

    def _refresh(self):
        self._loading = True
        tab_idx = max(0, self.tabs.currentRow())
        self.tabs.clear()
        self.tabs.addItems(self.cfg["tabs"])
        # Die Vorschau hat einen editierbaren Testwert für Jede Auswahlquelle.
        # Ein Bereichswechsel darf nicht mit der alten Kundentyp-Auswahl testen.
        self.preview_regelfeld.blockSignals(True)
        self.preview_regelwert.blockSignals(True)
        self.preview_regelfeld.clear()
        for field in self.cfg['felder']:
            if field.get('typ') in ('Auswahl', 'Ja/Nein'):
                self.preview_regelfeld.addItem(field['label'], field['key'])
        default = self.preview_regelfeld.findData('kundentyp')
        if default >= 0:
            self.preview_regelfeld.setCurrentIndex(default)
        self.preview_regelwert.clear()
        if self.preview_regelfeld.currentData() == 'kundentyp':
            self.preview_regelwert.addItems(['Privat', 'Geschäft'])
        self.preview_regelwert.blockSignals(False)
        self.preview_regelfeld.blockSignals(False)
        self.tabs.setCurrentRow(min(tab_idx, self.tabs.count() - 1))
        self._loading = False
        self._tab_gewechselt(self.tabs.currentRow())
        self._felder_anzeigen()
        self._filter_anzeigen()
        self._preview()

    def _ziel_gewechselt(self, row):
        if row < 0 or self._loading:
            return
        if self._server_provider is not None:
            target=self._ziele[row][0]
            if target not in ("kunden","firmen") or self._dirty or self._server_provider.busy or self._server_provider.pending:
                self.ziele.blockSignals(True)
                self.ziele.setCurrentRow(next(i for i,entry in enumerate(self._ziele) if entry[0]==self.ziel))
                self.ziele.blockSignals(False)
                if self._dirty:self._status_setzen("Bitte zuerst speichern oder zurücksetzen.")
                return
            self.ziel=target;self._server_reload();return
        if self._dirty and not self.speichern():
            # Fehlgeschlagene Validierung darf nicht Bereich und Daten
            # gegeneinander verschieben.
            self.ziele.blockSignals(True)
            self.ziele.setCurrentRow(next((i for i, entry in enumerate(self._ziele)
                                         if entry[0] == self.ziel), 0))
            self.ziele.blockSignals(False)
            return
        self.ziel = self._ziele[row][0]
        if self.ziel == "auftraege":
            self.content_splitter.hide()
            self.detail_oeffnen.hide()
            self.auftrag_ansicht_panel.show()
            self.auftrag_ansicht_panel.aktualisieren()
            self.suche.hide()
            self.anzahl.hide()
            self._sidebar_ribbon.hide()
            self._aktionen_und_status_anzeigen()
            return
        self.auftrag_ansicht_panel.hide()
        self.content_splitter.show()
        self._responsive_anpassen(self.width())
        self.suche.show()
        self.anzahl.show()
        self._sidebar_ribbon.setVisible(self._sidebar_aktiv())
        self.cfg = editor_konfiguration(self.ziel, laden(self.ziel))
        self.cfg.setdefault("tab_modus", {})
        self.cfg.setdefault("tab_sichtbar_wenn", deepcopy(registerregeln(self.cfg, self.ziel)))
        self._persisted_keys = {f["key"] for f in self.cfg["felder"]}
        self._feld_index = -1
        self._refresh()
        self._dirty = False
        self._status_setzen("Gespeichert")
        self.b_save.setEnabled(False)

    def _tab_gewechselt(self, row):
        if self._loading:
            return
        self._loading = True
        enabled = 0 <= row < len(self.cfg["tabs"])
        self.tab_name.setEnabled(enabled)
        self.tab_modus.setEnabled(enabled)
        self.tab_bedingung.setEnabled(enabled)
        self.tab_bedingung_werte.setEnabled(enabled)
        self.tab_bedingung_operator.setEnabled(enabled)
        if enabled:
            name = self.cfg["tabs"][row]
            self.tab_name.setText(name)
            self.tab_bedingung.clear()
            self.tab_bedingung.addItem("Immer sichtbar", "")
            for feld in self.cfg['felder']:
                if feld.get('typ') in ('Auswahl', 'Ja/Nein'):
                    self.tab_bedingung.addItem(feld['label'], feld['key'])
            rule = self.cfg.get('tab_sichtbar_wenn', {}).get(name) or {}
            self.tab_bedingung.setCurrentIndex(max(0, self.tab_bedingung.findData(rule.get('feld', ''))))
            self.tab_bedingung_operator.setCurrentIndex(max(0, self.tab_bedingung_operator.findData(rule.get('operator', 'ist'))))
            self.tab_bedingung_werte.setText(', '.join(str(v) for v in rule.get('werte', [])))
            self.tab_modus.setCurrentIndex(max(0, self.tab_modus.findData(
                self.cfg.get("tab_modus", {}).get(name, "beide"))))
        else:
            self.tab_name.clear()
        self._loading = False
        if self._server_provider is not None:self._server_controls()

    def _tab_neu(self):
        if self._server_provider is not None:return False
        name = "Neue Registerkarte"
        nr = 2
        while name in self.cfg["tabs"]:
            name = f"Neue Registerkarte {nr}"
            nr += 1
        self.cfg["tabs"].append(name)
        self._set_dirty()
        self._refresh()
        self.tabs.setCurrentRow(len(self.cfg["tabs"]) - 1)
        self._felder_anzeigen()
        self.tab_name.setFocus()
        self.tab_name.selectAll()

    def _tab_commit(self):
        if self._server_provider is not None:return False
        row = self.tabs.currentRow()
        if self._loading or row < 0:
            return
        old = self.cfg["tabs"][row]
        name = self.tab_name.text().strip()
        if not name or (name != old and name in self.cfg["tabs"]):
            QMessageBox.warning(self, "Registerkarte", "Name leer oder bereits vorhanden.")
            self.tab_name.setText(old)
            return
        if old == name:
            return
        self.cfg["tabs"][row] = name
        for f in self.cfg["felder"]:
            if f["tab"] == old:
                f["tab"] = name
        self.cfg["tab_modus"][name] = self.cfg["tab_modus"].pop(old, "beide")
        rules = self.cfg.setdefault('tab_sichtbar_wenn', {})
        if old in rules:
            rules[name] = rules.pop(old)
        self._set_dirty()
        self._refresh()

    def _tab_modus(self, index):
        if self._server_provider is not None:return False
        row = self.tabs.currentRow()
        if self._loading or row < 0:
            return
        self.cfg["tab_modus"][self.cfg["tabs"][row]] = self.tab_modus.currentData()
        self._set_dirty()
        self._preview()

    def _tab_regel_speichern(self, *_):
        if self._server_provider is not None:return False
        """Auswahlfeld-Regel im selben SQLite-Konfigurationsmodell pflegen."""
        row = self.tabs.currentRow()
        if self._loading or not 0 <= row < len(self.cfg['tabs']):
            return
        name = self.cfg['tabs'][row]
        field = self.tab_bedingung.currentData()
        values = [v.strip() for v in self.tab_bedingung_werte.text().split(',') if v.strip()]
        rules = self.cfg.setdefault('tab_sichtbar_wenn', {})
        if field and values:
            rule = {'feld': field, 'werte': values, 'operator': self.tab_bedingung_operator.currentData() or 'ist'}
            if rules.get(name) == rule:
                return
            rules[name] = rule
        elif field and not values:
            # Unvollständige Regel nicht als dauerhafte Ausblendung speichern.
            return
        else:
            if name not in rules:
                return
            rules.pop(name, None)
        self._set_dirty()
        self._preview()

    def _tab_loeschen(self):
        if self._server_provider is not None:return False
        row = self.tabs.currentRow()
        if row < 0 or len(self.cfg["tabs"]) < 2:
            return
        tab = self.cfg["tabs"][row]
        if any(f["tab"] == tab for f in self.cfg["felder"]):
            QMessageBox.information(self, "Registerkarte", "Zuerst enthaltene Felder verschieben oder entfernen.")
            return
        self.cfg["tabs"].pop(row)
        self.cfg["tab_modus"].pop(tab, None)
        self.cfg.setdefault('tab_sichtbar_wenn', {}).pop(tab, None)
        self._set_dirty()
        self._refresh()

    def _tab_verschieben(self, offset):
        if self._server_provider is not None:return False
        index = self.tabs.currentRow()
        new = index + offset
        if index < 0 or not 0 <= new < len(self.cfg["tabs"]):
            return
        self.cfg["tabs"][index], self.cfg["tabs"][new] = self.cfg["tabs"][new], self.cfg["tabs"][index]
        self._set_dirty()
        self._refresh()
        self.tabs.setCurrentRow(new)

    def _felder_anzeigen(self, *_):
        """Alle Register erscheinen als Ordner in EINER Tabelle."""
        suche = self.suche.text().casefold()
        selected_key = (self.cfg['felder'][self._feld_index]['key']
                        if 0 <= self._feld_index < len(self.cfg['felder']) else None)
        self._loading = True
        self.felder.blockSignals(True)
        self.felder.clear()
        for tab in self.cfg['tabs']:
            folder = QTreeWidgetItem([tab, '', '', '', dict(MODI).get(
                self.cfg.get('tab_modus',{}).get(tab,'beide'),'')])
            folder.setData(0,Qt.UserRole,('tab',tab))
            if self._server_provider is not None:
                folder.setFlags((folder.flags()|Qt.ItemIsDropEnabled)&~Qt.ItemIsEditable&~Qt.ItemIsDragEnabled)
            else:folder.setFlags(folder.flags() | Qt.ItemIsEditable | Qt.ItemIsDragEnabled | Qt.ItemIsDropEnabled)
            folder.setToolTip(0,'Register umbenennen oder per Drag-and-drop verschieben')
            from PySide6.QtGui import QFont
            font = QFont(folder.font(0)); font.setBold(True);folder.setFont(0,font)
            self.felder.addTopLevelItem(folder)
            for i,f in enumerate(self.cfg['felder']):
                if f['tab']!=tab or (suche and suche not in
                        (f['label']+' '+f['key']+' '+tab).casefold()):
                    continue
                node=QTreeWidgetItem([f['label']+(' (Systemfeld)' if f.get('_system') else ''),
                                      f['key'],f['typ'],tab,
                                      dict(MODI).get(f.get('modus','beide'),'Beide')])
                node.setData(0,Qt.UserRole,('feld',i))
                node.setFlags((node.flags() | Qt.ItemIsDragEnabled) & ~Qt.ItemIsDropEnabled & ~Qt.ItemIsEditable)
                if f.get('_system'):
                    node.setToolTip(0,'Systemfeld: kann verschoben, aber nicht gelöscht werden')
                for spalte in range(1, node.columnCount()):
                    node.setToolTip(spalte, node.text(spalte))
                folder.addChild(node)
                if f['key']==selected_key:
                    self.felder.setCurrentItem(node)
            folder.setExpanded(True)
        self.felder.blockSignals(False)
        self._loading = False
        self.anzahl.setText(f"{len(self.cfg['felder'])} Eigenschaften · {len(self.cfg['tabs'])} Register")
        self._feld_gewechselt()
        if self._server_provider is not None:self._server_controls()

    def _feld_gewechselt(self):
        if self._loading:
            return
        node=self.felder.currentItem()
        ident=node.data(0,Qt.UserRole) if node else None
        if isinstance(ident,tuple) and ident[0]=='tab':
            self._feld_index=-1
            self.tabs.setCurrentRow(self.cfg['tabs'].index(ident[1]))
            self.inspector_stack.setCurrentWidget(self.register_editor)
            self.editor_tabs.setCurrentIndex(0)
            if self._server_provider is not None:self._server_controls()
            return
        self._feld_index = ident[1] if isinstance(ident,tuple) and ident[0]=='feld' else -1
        self.inspector_stack.setCurrentIndex(1 if self._feld_index>=0 else 0)
        if self._feld_index>=0:
            self.tabs.setCurrentRow(self.cfg['tabs'].index(self.cfg['felder'][self._feld_index]['tab']))
        self._loading = True
        f = (self.cfg["felder"][self._feld_index]
             if self._feld_index >= 0 else {})
        self.editor_group.setEnabled(bool(f))
        self.b_uebernehmen.setEnabled(bool(f))
        self.b_spalte_loeschen.setEnabled(bool(f) and not f.get("_geschuetzt"))
        self._spalte_menu_action.setEnabled(bool(f) and not f.get("_geschuetzt"))
        self.b_entfernen.setEnabled(bool(f) and not f.get("_system"))
        self._sekundaer_buttons["Duplizieren"].setEnabled(bool(f))
        self.label.setText(f.get("label", ""))
        self.key.setText(f.get("key", ""))
        self.key.setReadOnly(bool(f) and (f.get("_system") or f.get("key") in self._persisted_keys))
        self.typ.setEnabled(bool(f) and not f.get("_system"))
        self.pflicht.setEnabled(bool(f) and not f.get("_system"))
        self.standard.setEnabled(bool(f) and not f.get("_system"))
        self.optionen.setEnabled(bool(f) and not f.get("_system"))
        relation = f.get('typ') == 'Verknüpfung'
        self.link_quelle.setVisible(relation)
        self.link_mapping_button.setVisible(relation)
        self.link_quelle.setCurrentIndex(max(0,self.link_quelle.findData(f.get('quelle',''))))
        self.link_mapping.setText(', '.join(a+'='+b for a,b in (f.get('zuordnungen') or {}).items()))
        ist_checkbox = f.get('typ') == 'Ja/Nein'
        regel = f.get('freigabe') or {}
        self.freigabe_ziel.setVisible(ist_checkbox)
        self.freigabe_mapping_button.setVisible(ist_checkbox)
        # Auch die Labelspalte dynamisch ausblenden – sonst entstehen
        # leere Zeilen in den Formularen mit anderen Feldtypen.
        for widget, sichtbar in ((self.link_quelle, relation),
                                 (self.link_mapping_button, relation),
                                 (self.freigabe_ziel, ist_checkbox),
                                 (self.freigabe_mapping_button, ist_checkbox)):
            label = self.right_group.layout().labelForField(widget)
            if label is not None:
                label.setVisible(sichtbar)
        self.freigabe_ziel.setCurrentIndex(max(0,self.freigabe_ziel.findData(regel.get('ziel',''))))
        self.freigabe_mapping.setText(', '.join(a+'='+b for a,b in (regel.get('zuordnungen') or {}).items()))
        self.bedingung.setEnabled(bool(f))
        self.bedingung_wert.setEnabled(bool(f))
        self.typ.setCurrentText(f.get("typ", "Text"))
        self.feld_tab.clear()
        self.feld_tab.addItems(self.cfg["tabs"])
        self.feld_tab.setCurrentText(f.get("tab", self.cfg["tabs"][0]))
        # Echte Systemregister gehören der jeweiligen Fachoberfläche;
        # lediglich Beschriftung und Anzeigemodus lassen sich überschreiben.
        # Umzüge erfordern die eigene Layoutverwaltung des Fachmoduls.
        self.feld_tab.setEnabled(bool(f))
        self.feld_modus.setCurrentIndex(max(0, self.feld_modus.findData(f.get("modus", "beide"))))
        self.pflicht.setChecked(bool(f.get("pflicht")))
        self.standard.setText(f.get("standard", ""))
        self.optionen.setText(f.get("optionen", ""))
        self.bedingung.clear()
        self.bedingung.addItem("Immer sichtbar", "")
        for other in self.cfg["felder"]:
            if other['typ'] in ('Auswahl', 'Ja/Nein') and other['key'] != f.get('key'):
                self.bedingung.addItem(other["label"], other["key"])
        condition = f.get("sichtbar_wenn") or {}
        self.bedingung.setCurrentIndex(max(0, self.bedingung.findData(condition.get("feld", ""))))
        self.bedingung_wert.setText(", ".join(condition.get("werte", [])))
        self._loading = False
        if self._server_provider is not None:self._server_controls()

    def _feld_duplizieren(self):
        if self._server_provider is not None and not self.server_action_allowed("feld_duplizieren"):return False
        i = self._feld_index
        if i < 0 or i >= len(self.cfg["felder"]):
            return
        original = self.cfg["felder"][i]
        neu = deepcopy(original)
        if neu.pop("_system", False):
            neu.pop("_geschuetzt", None)
            neu.pop("_original_label", None)
            neu["key"] = _key_vorschlag("feld_" + str(original["key"]))
        j = 2
        while any(f["key"] == f"{neu['key']}_{j}"
                  for f in self.cfg["felder"]):
            j += 1
        neu["key"] = f"{neu['key']}_{j}"
        neu["label"] = f"{original['label']} (Kopie)"
        self.cfg["felder"].insert(i + 1, neu)
        self._feld_index = i + 1
        self.suche.clear()
        self._set_dirty()
        self._felder_anzeigen()
        self._preview()

    def _zuruecksetzen(self):
        if self._dirty and QMessageBox.question(
            self, "Änderungen verwerfen", "Ungespeicherte Änderungen am "
            "Stammdaten-Formular wirklich verwerfen?"
        ) != QMessageBox.Yes:
            return
        if self._server_provider is not None:return self._server_provider.refresh(discard=True)
        self.cfg = editor_konfiguration(self.ziel, laden(self.ziel))
        self.cfg.setdefault("tab_modus", {})
        self.cfg.setdefault("tab_sichtbar_wenn", deepcopy(registerregeln(self.cfg, self.ziel)))
        self._persisted_keys = {f["key"] for f in self.cfg["felder"]}
        self._feld_index = -1
        self._dirty = False
        self._status_setzen("Gespeichert")
        self.b_save.setEnabled(False)
        self._refresh()

    def _feld_neu(self):
        if self._server_provider is not None and not self.server_action_allowed("feld_neu"):return False
        n = 1
        while any(f["key"] == f"feld_neu_{n}" for f in self.cfg["felder"]):
            n += 1
        self.cfg["felder"].append({
            "key": f"feld_neu_{n}", "label": f"Neue Eigenschaft {n}",
            "typ": "Text", "tab": self.cfg["tabs"][max(0, self.tabs.currentRow())],
            "pflicht": False, "optionen": "", "standard": "", "modus": "beide"})
        self._feld_index = len(self.cfg["felder"]) - 1
        self.suche.clear()
        self._set_dirty()
        self._felder_anzeigen()
        self.editor_tabs.setCurrentIndex(0)
        self.label.setFocus()
        self.label.selectAll()
        self._preview()

    def _auto_key(self):
        if self._loading or self._feld_index < 0:
            return
        feld = self.cfg["felder"][self._feld_index]
        if feld["key"] not in self._persisted_keys and self.key.text() == feld["key"]:
            base = _key_vorschlag(self.label.text())
            name = base
            i = 2
            while any(x["key"] == name and x is not feld for x in self.cfg["felder"]):
                name = f"{base}_{i}"
                i += 1
            self.key.setText(name)

    def _mapping_dialog(self, freigabe=False):
        """Visuelles Schlüsselmapping, ohne Schlüssel manuell einzugeben."""
        if self._server_provider is not None:return False
        from ui.feldmapping_dialog import FeldmappingDialog
        if freigabe:
            quelle = self.ziel
            ziel = self.freigabe_ziel.currentData()
            widget = self.freigabe_mapping
        else:
            quelle = self.link_quelle.currentData()
            ziel = self.ziel
            widget = self.link_mapping
        if not quelle or not ziel:
            QMessageBox.information(self, 'Felder zuordnen',
                'Bitte zuerst den verknüpften Stammdatenbereich auswählen.')
            return
        try:
            pairs = dict(part.split('=', 1) for part in widget.text().split(',') if '=' in part)
            pairs = {k.strip(): v.strip() for k, v in pairs.items()}
            # Ungespeicherte Editor-Felder muessen bereits waehlbar sein.
            from core.stammdaten_feldkatalog import editor_konfiguration
            if not freigabe:
                # Die Konfiguration des Editors enthaelt sowohl native
                # Systemfelder als auch neue, noch nicht gespeicherte Felder.
                # Nur das aktive Verknuepfungsfeld darf sich nicht selbst
                # ueberschreiben. Eine reine Zusatzfeld-Liste blieb bei
                # einem einzigen Feld bislang vollstaendig leer.
                current_key = (self.key.text().strip() or
                               self.cfg['felder'][self._feld_index]['key'])
                from core.stammdaten_feldkatalog import system_felder
                # Immer den nativen Feldkatalog hinzunehmen, selbst wenn
                # die aktuell bearbeitete Konfiguration lediglich
                # Zusatzfelder enthaelt. Bereits geaenderte Anzeigenamen
                # aus dem Editor haben Vorrang.
                katalog = {str(f['key']): str(f.get('label') or f['key'])
                           for f in system_felder(ziel)}
                katalog.update({str(f['key']): str(f.get('label') or f['key'])
                                for f in self.cfg.get('felder', []) if f.get('key')})
                felder = list(katalog.items())
                dialog = FeldmappingDialog(quelle, ziel, pairs, self,
                                           zielfelder=felder,
                                           ausgeschlossen={current_key})
            else:
                dialog = FeldmappingDialog(quelle, ziel, pairs, self)
        except (ValueError, KeyError) as exc:
            QMessageBox.warning(self, 'Feldzuordnung', str(exc))
            return
        if dialog.exec() == QDialog.Accepted:
            mapping = dialog.ergebnis()
            widget.setText(', '.join(a+'='+b for a,b in mapping.items()))
            self._feld_commit()

    def _feld_commit(self, *_):
        if self._server_provider is not None and not self.server_action_allowed("feld_uebernehmen"):return False
        i = self._feld_index
        if self._loading or i < 0:
            return False
        f = deepcopy(self.cfg["felder"][i])
        label = self.label.text().strip()
        if not label:
            QMessageBox.warning(self, "Eigenschaft", "Bitte eine Bezeichnung eingeben.")
            return False
        if f["key"] not in self._persisted_keys:
            f["key"] = self.key.text().strip()
        f.update({"label": label, "typ": (f["typ"] if f.get("_system") else self.typ.currentText()),
                  "tab": self.feld_tab.currentText(), "modus": self.feld_modus.currentData(),
                  "pflicht": (False if f.get("_system") else self.pflicht.isChecked()),
                  "standard": ("" if f.get("_system") else self.standard.text()),
                  "optionen": ("" if f.get("_system") else self.optionen.text().strip())})
        if not f.get('_system') and f['typ'] == 'Verknüpfung':
            f['quelle'] = self.link_quelle.currentData() or self.link_quelle.itemData(1)
            mapping = {}
            for pair in self.link_mapping.text().split(','):
                if not pair.strip(): continue
                if '=' not in pair:
                    QMessageBox.warning(self, 'Verknüpfung', 'Bitte Quellfeld=Zielfeld verwenden.')
                    return False
                source,target = (x.strip() for x in pair.split('=',1))
                if not source or not target or source in mapping:
                    QMessageBox.warning(self, 'Verknüpfung', 'Ungültige oder doppelte Zuordnung.')
                    return False
                mapping[source] = target
            f['zuordnungen'] = mapping
        else:
            f.pop('quelle', None)
            f.pop('zuordnungen', None)
        # Auch native Checkboxen dürfen Freigaberegeln bekommen; ihre
        # eigentlichen Datentypen und Datensatzschlüssel bleiben geschützt.
        if f.get('typ') == 'Ja/Nein':
            ziel = self.freigabe_ziel.currentData()
            if ziel:
                mapping = {}
                for pair in self.freigabe_mapping.text().split(','):
                    if not pair.strip(): continue
                    if '=' not in pair:
                        QMessageBox.warning(self,'Bereichsfreigabe','Bitte Quellfeld=Zielfeld verwenden.')
                        return False
                    quelle,spalte = (x.strip() for x in pair.split('=',1))
                    if quelle in mapping:
                        QMessageBox.warning(self,'Bereichsfreigabe','Doppelte Quellspalte.')
                        return False
                    mapping[quelle] = spalte
                f['freigabe'] = {'ziel': ziel, 'zuordnungen': mapping}
            elif f.get('_system'):
                f['freigabe'] = None  # auch die bisherige Standardregel abschaltbar
            else:
                f.pop('freigabe', None)
        else:
            f.pop('freigabe', None)
        key = self.bedingung.currentData()
        if key:
            f["sichtbar_wenn"] = {"feld": key, "werte": [
                v.strip() for v in self.bedingung_wert.text().split(",") if v.strip()]}
        else:
            f.pop("sichtbar_wenn", None)
        probe = deepcopy(self.cfg)
        probe["felder"][i] = f
        try:
            if self._server_provider is not None:self._server_provider.proposed(self.ziel,probe)
            else:speicher_konfiguration(self.ziel, probe)
        except ValueError as exc:
            QMessageBox.warning(self, "Eigenschaft", str(exc))
            return False
        if probe == self.cfg:
            return True
        self.cfg = probe
        self._set_dirty()
        self._felder_anzeigen()
        self._preview()
        return True

    def _feld_loeschen(self):
        if self._server_provider is not None and not self.server_action_allowed("feld_entfernen"):return False
        i = self._feld_index
        if i < 0:
            return
        if self.cfg["felder"][i].get("_system"):
            QMessageBox.information(self, "Geschütztes Systemfeld",
                "Systemfelder dürfen nicht entfernt werden. Bezeichnung, Registerkarte und Ansicht "
                "können weiterhin angepasst werden.")
            return
        key = self.cfg["felder"][i]["key"]
        if any((f.get("sichtbar_wenn") or {}).get("feld") == key
               for f in self.cfg["felder"] if f["key"] != key):
            QMessageBox.warning(self, "Eigenschaft", "Zuerst abhängige Anzeigeregel entfernen.")
            return
        if QMessageBox.question(self, "Eigenschaft entfernen",
                                "Definition entfernen? Bereits gespeicherte Werte bleiben erhalten.") != QMessageBox.Yes:
            return
        self.cfg["felder"].pop(i)
        self._feld_index = -1
        self._set_dirty()
        self._felder_anzeigen()
        self._preview()

    def _feld_verschieben(self, offset):
        if self._server_provider is not None and not self.server_action_allowed("feld_hoch" if offset<0 else "feld_runter"):return False
        i = self._feld_index
        j = i + offset
        if i < 0 or not 0 <= j < len(self.cfg["felder"]):
            return
        self.cfg["felder"][i], self.cfg["felder"][j] = self.cfg["felder"][j], self.cfg["felder"][i]
        self._feld_index = j
        self._set_dirty()
        self._felder_anzeigen()
        self._preview()

    def _spaltenwerte_loeschen(self):
        if self._server_provider is not None:return False
        """Nur Werte dieser Spalte löschen, nicht Stammdatensätze/Definitionen."""
        i = self._feld_index
        if i < 0:
            return
        field = self.cfg["felder"][i]
        if field.get("_geschuetzt"):
            QMessageBox.warning(self, "Geschütztes Systemfeld",
                                "Identitäten, Verknüpfungen und Buchungsfelder dürfen nicht massenhaft geleert werden.")
            return
        if self._dirty:
            QMessageBox.warning(self, "Ungespeicherte Änderungen",
                                "Bitte zuerst die Änderungen am Formulardesigner speichern.")
            return
        ziel = dict(self._ziele)[self.ziel]
        key = field["key"]
        antwort = QMessageBox.warning(
            self, "Alle Spaltenwerte löschen?",
            f"Damit werden sämtliche gespeicherten Werte für „{field['label']}“ "
            f"({key}) in ALLEN Datensätzen von {ziel} gelöscht.\n\n"
            "Die Felddefinition bleibt bestehen. Vorher wird automatisch eine SQLite-Sicherung erstellt.\n"
            "Diese Aktion kann nur durch Wiederherstellung der Sicherung rückgängig gemacht werden.",
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
        if antwort != QMessageBox.Yes:
            return
        bestaetigung, ok = QInputDialog.getText(
            self, "Endgültig bestätigen",
            f"Zum endgültigen Löschen bitte {ziel.upper()} eingeben:")
        if not ok or bestaetigung.strip() != ziel.upper():
            return
        try:
            from application.stammdaten_spalten_service import spaltenwerte_loeschen
            geaendert, backup = spaltenwerte_loeschen(
                self.ziel, key, session=getattr(self.app, "session", None))
        except Exception as exc:
            QMessageBox.critical(self, "Spaltendaten nicht gelöscht", str(exc))
            return
        QMessageBox.information(self, "Spaltenwerte gelöscht",
            f"{geaendert} Datensätze aktualisiert.\nSicherung: {backup}")
        if self.app is not None:
            for name in ("kunden_tab", "artikelverwaltung_tab", "personal_tab"):
                view = getattr(self.app, name, None)
                refresh = getattr(view, "refresh", None)
                if callable(refresh):
                    refresh()

    def _preview(self, *_):
        """Die Vorschau zeigt echte Register und simuliert deren Wenn-dann-Regeln."""
        from core.stammdaten_eigenschaften import modus_sichtbar
        current = self.preview_tabs.currentIndex()
        self.preview_tabs.clear()
        modus = self.preview_modus.currentData() or 'einfach'
        sample = {self.preview_regelfeld.currentData(): self.preview_regelwert.currentText()}
        for tab in self.cfg['tabs']:
            if not modus_sichtbar(self.cfg.get('tab_modus',{}).get(tab), modus):
                continue
            if not sichtbar_wenn(self.cfg.get('tab_sichtbar_wenn', {}).get(tab), sample):
                continue
            from ui.responsive_forms import form_scroll
            contents=QWidget()
            form=QFormLayout(contents)
            form.setContentsMargins(12,12,12,12)
            fields=[f for f in self.cfg['felder'] if f['tab']==tab and
                    modus_sichtbar(f.get('modus'),modus)]
            # Historie und Inventur sind Fachfunktionen mit eigenen Tabellen
            # statt gespeicherten Formulareigenschaften. Die Vorschau soll
            # nicht fälschlich behaupten, dass diese Register leer seien.
            if self.ziel == 'artikel' and tab in ('Historie', 'Inventur'):
                self._vorschau_artikel_fachregister(form, tab)
            for feld in fields:
                typ=feld.get('typ','Text')
                if typ=='Ja/Nein': wd=QCheckBox()
                elif typ=='Auswahl':
                    wd=QComboBox()
                    wd.addItems([x.strip() for x in feld.get('optionen','').split(',') if x.strip()])
                elif typ=='Verknüpfung':
                    wd=QComboBox()
                    wd.addItem('— Datensatz auswählen —')
                    from core.stammdaten_verknuepfungen import auswahl
                    for _ref, label, _rec in auswahl(feld.get('quelle')):
                        wd.addItem(label)
                elif typ=='Mehrzeilig':
                    wd=QPlainTextEdit();wd.setMaximumHeight(68)
                else:
                    wd=QLineEdit()
                    wd.setPlaceholderText(str(feld.get('standard') or typ))
                wd.setEnabled(False)
                form.addRow(feld['label']+(' *' if feld.get('pflicht') else '')+':',wd)
            if not fields and not (self.ziel == 'artikel' and tab in ('Historie', 'Inventur')):
                form.addRow(QLabel('Keine konfigurierbaren Felder in diesem Register'))
            self.preview_tabs.addTab(form_scroll(contents, rahmen=False), tab)
        if self.preview_tabs.count():
            self.preview_tabs.setCurrentIndex(min(max(0,current),self.preview_tabs.count()-1))

    @staticmethod
    def _vorschau_artikel_fachregister(form, tab):
        """Bedienfreie Darstellung der realen Artikel-Fachregister.

        Hier niemals Lagerbuchungen auslösen oder Beispieldaten in die
        Produktivdatenbank schreiben: nur Tabellenstruktur und Erklärung.
        """
        if tab == 'Historie':
            info = ('Lagerjournal: Bestandsänderungen erscheinen in der Artikelverwaltung '
                    'mit Zeitpunkt, Vorgang, Lagerort, Menge, Wert und Benutzer.')
            spalten = ['Zeitpunkt', 'Vorgang', 'Lagerort', 'Menge', 'Wert', 'Benutzer']
        else:
            info = ('Inventur: Lagerorte, Sollbestand, gezählte Ist-Mengen und '
                    'Differenzen. Die Erfassung und Buchung erfolgt nur im echten Artikelregister.')
            spalten = ['Lagerort', 'Soll', 'Ist (Zählung)', 'Differenz']
        hinweis = QLabel(info)
        hinweis.setWordWrap(True)
        form.addRow(hinweis)
        table = QTreeWidget()
        table.setObjectName('datenEditorVorschau' + tab)
        table.setRootIsDecorated(False)
        table.setColumnCount(len(spalten))
        table.setHeaderLabels(spalten)
        table.setMinimumHeight(170)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setFocusPolicy(Qt.NoFocus)
        table.header().setSectionResizeMode(QHeaderView.ResizeToContents)
        table.header().setStretchLastSection(True)
        form.addRow(table)

    def _baum_doppelklick(self, node, column):
        ident=node.data(0,Qt.UserRole)
        if ident and ident[0]=='feld':
            self.editor_tabs.setCurrentIndex(0)
        if self._single_panel._narrow:
            self._single_panel.open()

    def _baum_element_geaendert(self,node,column):
        if self._server_provider is not None:return
        if self._loading or column!=0:
            return
        ident=node.data(0,Qt.UserRole)
        if ident and ident[0]=='tab':
            self.tabs.setCurrentRow(self.cfg['tabs'].index(ident[1]))
            self.tab_name.setText(node.text(0))
            self._tab_commit()

    def _baum_synchronisieren(self):
        """Qt-Drag-and-drop: Ordnerreihenfolge und Feldzuordnung übernehmen."""
        if self._server_provider is not None and not self._server_provider.can_edit():return
        if self._loading or self.suche.text().strip():
            # Ein gefilterter Drag könnte unsichtbare Felder versehentlich
            # umsortieren, daher bei aktiver Suche nur anzeigen.
            self._felder_anzeigen()
            return
        tabs=[]
        order=[]
        for folder in self.felder._folders():
            kind=folder.data(0,Qt.UserRole)
            if not kind or kind[0]!='tab':
                continue
            tab=kind[1]
            tabs.append(tab)
            for row in range(folder.childCount()):
                item=folder.child(row)
                data=item.data(0,Qt.UserRole)
                if data and data[0]=='feld':
                    order.append((data[1],tab))
        # Eine ungültige DnD-Position nie als Datenverlust übernehmen.
        if len(tabs)!=len(self.cfg['tabs']) or len(order)!=len(self.cfg['felder']):
            self._felder_anzeigen()
            return
        updated=[]
        for index,tab in order:
            field=deepcopy(self.cfg['felder'][index]);field['tab']=tab
            updated.append(field)
        if tabs!=self.cfg['tabs'] or updated!=self.cfg['felder']:
            self.cfg['tabs']=tabs
            self.cfg['felder']=updated
            self._feld_index=-1
            self._set_dirty()
            self._refresh()

    def _filter_anzeigen(self):
        from core.stammdaten_filter_katalog import eingebaute_filter
        self.system_filter_liste.clear()
        for titel, beschreibung in eingebaute_filter(self.ziel):
            item = __import__('PySide6.QtWidgets', fromlist=['QListWidgetItem']).QListWidgetItem(titel)
            item.setToolTip(beschreibung)
            self.system_filter_liste.addItem(item)
        self.system_filter_liste.setVisible(bool(self.system_filter_liste.count()))
        self.filter_liste.clear()
        labels={f['key']:f['label'] for f in self.cfg['felder']}
        for key in self.cfg.get('filter',[]):
            item=__import__('PySide6.QtWidgets',fromlist=['QListWidgetItem']).QListWidgetItem(labels.get(key,key))
            item.setData(Qt.UserRole,key)
            self.filter_liste.addItem(item)

    def _filter_reihenfolge(self,*_):
        if self._server_provider is not None:return
        if self._loading:return
        keys=[self.filter_liste.item(i).data(Qt.UserRole)
              for i in range(self.filter_liste.count())]
        if keys!=self.cfg.get('filter',[]):
            self.cfg['filter']=keys
            self._set_dirty()

    def _filter_neu(self):
        if self._server_provider is not None:return False
        available=[f for f in self.cfg['felder'] if f['key'] not in self.cfg.get('filter',[])]
        if not available:
            QMessageBox.information(self,'Filter','Alle Felder werden bereits als Filter verwendet.')
            return
        labels=[f['label']+' ('+f['key']+')' for f in available]
        label,ok=QInputDialog.getItem(self,'Filter hinzufügen','Feld auswählen:',labels,0,False)
        if ok:
            self.cfg.setdefault('filter',[]).append(available[labels.index(label)]['key'])
            self._set_dirty();self._filter_anzeigen()

    def _filter_entfernen(self):
        if self._server_provider is not None:return False
        row=self.filter_liste.currentRow()
        if row>=0:
            self.cfg.setdefault('filter',[]).pop(row)
            self._set_dirty();self._filter_anzeigen()

    def _bereich_neu(self):
        if self._server_provider is not None:return False
        name,ok=QInputDialog.getText(self,'Stammdatenbereich anlegen','Bezeichnung des neuen Bereichs:')
        if not ok:return
        try:
            ident=stammdaten_bereiche.anlegen(name)
        except ValueError as error:
            QMessageBox.warning(self,'Stammdatenbereich',str(error));return
        self._ziele=list(stammdaten_bereiche.alle()) + [("auftraege", "Aufträge – Tabelle & Filter")]
        self.ziele.addItem(name,ident)
        # Neue Stammdatenbereiche sofort auch in den dynamischen
        # Verknüpfungs-/Freigabe-Selektoren anbieten.
        self.link_quelle.addItem(name,ident)
        self.freigabe_ziel.addItem(name,ident)
        self.ziele.setCurrentIndex(self.ziele.count()-1)
        self._app_bereiche_aktualisieren()

    def _bereich_umbenennen(self):
        if self._server_provider is not None:return False
        if self.ziel in dict(ZIELE):
            QMessageBox.information(self,'Systembereich','Systembereiche können nicht umbenannt werden.')
            return
        old=dict(self._ziele)[self.ziel]
        new,ok=QInputDialog.getText(self,'Bereich umbenennen','Neuer Name:',text=old)
        if ok:
            try:stammdaten_bereiche.umbenennen(self.ziel,new)
            except ValueError as error:
                QMessageBox.warning(self,'Stammdatenbereich',str(error));return
            self.ziele.setItemText(self.ziele.currentIndex(),new)
            for combo in (self.link_quelle,self.freigabe_ziel):
                pos=combo.findData(self.ziel)
                if pos>=0: combo.setItemText(pos,new)
            self._ziele=list(stammdaten_bereiche.alle()) + [("auftraege", "Aufträge – Tabelle & Filter")]
            self._app_bereiche_aktualisieren()

    def _bereich_loeschen(self):
        if self._server_provider is not None:return False
        """Nur freie Bereiche löschen: Backup + eindeutige Bestätigung."""
        session = getattr(self.app, 'session', None)
        if session is not None and not session.darf('akt_loeschen'):
            QMessageBox.warning(self, 'Keine Berechtigung',
                                'Zum Löschen von Stammdatenbereichen fehlt das Löschrecht.')
            return False
        if self.ziel in stammdaten_bereiche.STANDARD:
            QMessageBox.information(self, 'Geschützter Systembereich',
                                    'Vordefinierte Stammdatenbereiche können nicht gelöscht werden.')
            return False
        if self._dirty:
            QMessageBox.warning(self, 'Ungespeicherte Änderungen',
                                'Bitte die Änderungen vorher speichern oder zurücksetzen.')
            return False
        ident = self.ziel
        name = dict(self._ziele)[ident]
        try:
            count = len(stammdaten_bereiche.datensaetze(ident))
            links = stammdaten_bereiche.verwendungen(ident)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, 'Bereich prüfen', str(exc))
            return False
        if links:
            QMessageBox.warning(self, 'Bereich wird verwendet',
                                'Dieser Bereich kann nicht gelöscht werden, solange andere '
                                'Eigenschaften darauf verweisen:\n\n' + '\n'.join(links[:12]))
            return False
        frage = QMessageBox.warning(
            self, 'Stammdatenbereich endgültig löschen?',
            f'Den eigenen Bereich „{name}“ einschließlich {count} Datensatz/Datensätzen, '
            'aller Felddefinitionen und Registerkarten endgültig löschen?\n\n'
            'Vorher wird automatisch eine vollständige SQLite-Sicherung erstellt. '
            'Die Löschung kann nur aus dieser Sicherung rückgängig gemacht werden.',
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
        if frage != QMessageBox.Yes:
            return False
        confirmation, ok = QInputDialog.getText(
            self, 'Löschung bestätigen', f'Zur endgültigen Löschung exakt „{name}“ eingeben:')
        if not ok or confirmation.strip() != name:
            return False
        try:
            backup = stammdaten_bereiche.loeschen(ident)
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.critical(self, 'Bereich nicht gelöscht', str(exc))
            return False
        self._ziele = list(stammdaten_bereiche.alle()) + [("auftraege", "Aufträge – Tabelle & Filter")]
        index = self.ziele.findData(ident)
        self.ziele.blockSignals(True)
        if index >= 0:
            self.ziele.removeItem(index)
        for combo in (self.link_quelle, self.freigabe_ziel):
            idx = combo.findData(ident)
            if idx >= 0:
                combo.removeItem(idx)
        self.ziele.blockSignals(False)
        self.ziel = ''
        self.ziele.setCurrentIndex(0)
        self._app_bereiche_aktualisieren()
        QMessageBox.information(self, 'Bereich gelöscht',
            f'Der Stammdatenbereich „{name}“ wurde gelöscht.\nSicherung: {backup}')
        return True

    def _app_bereiche_aktualisieren(self):
        if self.app is not None:
            refresh=getattr(self.app,'_eigene_stammdaten_bereiche_aktualisieren',None)
            if callable(refresh):refresh()

    def speichern(self):
        # Der zuletzt bearbeitete Feldentwurf muss vor dem Speichern
        # übernommen werden, auch wenn nicht explizit auf Übernehmen geklickt wurde.
        if self._server_provider is not None:
            if not self._server_provider.can_save():return False
            if self._server_provider.pending is not None:return self._server_provider.save(self.ziel,self.cfg)
            if self._feld_index>=0 and not self._feld_commit():return False
            try:return self._server_provider.save(self.ziel,self.cfg)
            except ValueError as exc:
                QMessageBox.warning(self,"Stammdaten-Formulare",str(exc));return False
        if self._feld_index >= 0 and not self._feld_commit():
            return False
        try:
            saved = speichern(self.ziel, speicher_konfiguration(self.ziel, self.cfg))
            self.cfg = editor_konfiguration(self.ziel, saved)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "Stammdaten-Formulare", str(exc))
            return False
        self._dirty = False
        self._persisted_keys = {f["key"] for f in self.cfg["felder"]}
        self._status_setzen("Gespeichert")
        self.b_save.setEnabled(False)
        self._app_bereiche_aktualisieren()
        if self.app is not None:
            for name in ("kunden_tab", "artikelverwaltung_tab"):
                view = getattr(self.app, name, None)
                eig = getattr(view, "eigenschaften", None)
                if eig is not None:
                    eig.aktualisieren()
                if name == "kunden_tab":
                    firmeneig = getattr(view, "firmen_eigenschaften", None)
                    if firmeneig is not None:
                        firmeneig.aktualisieren()
            firma = getattr(getattr(self.app, "settings_tab", None), "firma", None)
            aktualisieren = getattr(firma, "eigenschaften_aktualisieren", None)
            if callable(aktualisieren):
                aktualisieren()
        return True
