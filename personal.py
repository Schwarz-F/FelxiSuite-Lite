"""Personalverwaltung: Mitarbeiter, Zeiterfassung, Urlaub, Dienstplan,

Formulare und Detaildialoge sind in ui/personal_dialoge.py ausgelagert.
Lohnabrechnung (Abrechnungslauf), Meldewesen, Einstellungen.

Sub-Tab-Struktur wie Warenwirtschaft/Einstellungen; app.py hängt die
Seiten über defineSubPages in die Sub-Sidebar. Rechenlogik liegt in
core.payroll (steuer/sv/lauf/...), hier nur UI + Persistenz-Aufrufe.

HINWEIS: Lohnabrechnung VEREINFACHT – Parameter aus core.payroll/parameter
(offizielle Quellen 2025/2026), kein Ersatz für zertifizierte Lohnsoftware.
"""
import os
import uuid
from datetime import date, datetime, timedelta

from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDialog,
    QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QGridLayout, QGroupBox,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton,
    QInputDialog,
    QScrollArea, QSizePolicy, QSpinBox, QSplitter, QStackedWidget, QTabBar, QTabWidget, QTextEdit, QTimeEdit, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)
from PySide6.QtWidgets import QApplication

from core import storage as _S
from core import auth as _auth
from core.firmenprofile import profilnamen, profile_nach_name
from core.payroll import daten as _daten
from application.personal_buchungen_service import PersonalBuchungsService
from application.personal_service import PersonalService, MitarbeiterHatAbhaengigkeiten
from core.record_operations import DatensatzKonflikt
from core.payroll import dienstplan as _plan
from core.payroll import dokumente as _dok
from core.payroll import entgeltarten as _arten
from core.payroll import feiertage as _ft
from core.payroll import lauf as _lauf
from core.payroll import meldewesen as _mw
from core.payroll import parameter as _param
from core.payroll import sozialversicherung as _sv
from core.payroll import steuer as _steuer
from core.payroll import urlaub as _urlaub
from core.payroll import zeitregeln as _zeit
from core.payroll import abteilungen as _abt
from core.payroll import stundenzettel as _stundenzettel
from core.payroll import zuschlaege as _zus
from ui.context_menu import attach_standard_context_menu
from ui.kit import SEGMENTED_QSS, badge, kpi_card
from ui.sizing import editable_columns, wrap_in_scroll
from ui.action_overflow import ActionOverflow
from ui.spalten_wahl import installiere_spaltenwahl
from ui.tree_bulk_update import ersetze_baumzeilen
from ui.stammdaten_splitview import splitter_absichern, DetailEditMode
from ui.flat_detail_tabs import ohne_register_trennlinie
from ui.formular_zeitfelder import DatumIsoFeld

# Farb- und Statuskonstanten bleiben aus Kompatibilitaetsgruenden hier importierbar.
from ui.personal_portal import (
    MitarbeiterPortalMixin, _Segment, GRUEN, GELB, ROT,
    _W_BEANTRAGT, _W_GENEHMIGT, _W_ABGELEHNT, _W_STORNIERT, _W_TAGE,
)

# Ziele der klickbaren Management-Kacheln. Diese Konstante gehoert zur
# Personal-Uebersicht und nicht zum ausgelagerten Mitarbeiterportal.
# Beim Refactoring der Portalkonstanten darf sie nicht entfernt werden.
KACHEL_ZIELE = {
    "kpi_aktiv": ("Mitarbeiter", "Aktive Mitarbeiter verwalten"),
    "kpi_anwesend": ("Zeiterfassung", "Heute anwesend – Zeiterfassung"),
    "kpi_offen": ("Zeiterfassung", "Offene Stempelungen – Zeiterfassung"),
    "kpi_urlaub": ("Urlaub & Krankheit", "Urlaubstage – Urlaub & Krankheit"),
    "kpi_ueb": ("Zeiterfassung", "Überstunden – Zeiterfassung"),
    "kpi_brutto": ("Lohnabrechnung", "Brutto – Lohnabrechnung"),
    "kpi_ag": ("Lohnabrechnung", "AG-Kosten – Lohnabrechnung"),
    "kpi_meld": ("Meldungen", "Offene Meldungen – Meldewesen"),
}

from ui.literal_tabs import LiteralTabWidget as QTabWidget
from ui.zeit_eingabe import ZeitEingabe


def load_mitarbeiter():
    return _daten.load_mitarbeiter()


def save_mitarbeiter(m):
    _daten.save_mitarbeiter(m)


class _KlickKarte(QFrame):
    """Klickbare KPI-Kachel: echte Klasse statt Instanz-Attribut-Override
    (PySide6 ignoriert Overrides virtueller C++-Handler, wenn sie erst
    zur Laufzeit gesetzt werden — deshalb waren die Kachel-Klicks ohne
    Wirkung). Klicks auf Kind-Labels werden über den eigenen
    Event-Filter mitgenommen."""

    def __init__(self, eltern=None):
        super().__init__(eltern)
        self._aktion = None
        self.setCursor(Qt.PointingHandCursor)

    def aktion_setzen(self, fn):
        """Klick-Aktion setzen (wird bei Release im Frame ausgeführt)."""
        self._aktion = fn
        for kind in self.findChildren(QWidget):
            kind.installEventFilter(self)

    def mousePressEvent(self, event):
        if event is not None:
            event.accept()   # nicht weiterreichen (kein Drag/Move)

    def mouseReleaseEvent(self, event):
        # event=None (Tests rufen direkt auf): als Klick im Frame werten
        innen = event is None or self.rect().contains(event.pos())
        if self._aktion and innen:
            self._aktion()
        if event is not None:
            event.accept()

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent
        if self._aktion and event.type() == QEvent.MouseButtonRelease:
            self._aktion()
        return super().eventFilter(obj, event)


class PersonalTab(MitarbeiterPortalMixin, QWidget):
    def __init__(self, app, initial_refresh=True, *, server_master=False):
        super().__init__()
        self.app = app
        self._server_master=bool(server_master)
        if getattr(self,"_server_master",False):
            from ui.server_personal_master_binding import PersonalMasterBinding
            self._personal_binding=PersonalMasterBinding(self)
            self._management_modus=True;self._lazy_personal_seiten={};self._initial_refresh_pending=False
            layout=QVBoxLayout(self);layout.setContentsMargins(0,0,0,0);self.sub=QTabWidget();self.sub.setObjectName("segmented");layout.addWidget(self.sub,1)
            self._build_mitarbeiter();return
        # Beim Hauptfensterstart existiert der Tab bereits, wird aber noch
        # nicht angezeigt. Seine Daten erst bei der ersten Aktivierung laden.
        self._initial_refresh_pending = not initial_refresh
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        self.warn = QLabel("Lohnabrechnung VEREINFACHT – Parameter aus "
                           "offiziellen Quellen (2025/2026), kein Ersatz "
                           "für zertifizierte Lohnsoftware")
        self.warn.setStyleSheet(f"color:{GELB};")
        v.addWidget(self.warn)
        self._management_modus = False
        self._zeige_alle_unternehmen = False
        self._modus_bar = QWidget()
        modus = QHBoxLayout(self._modus_bar)
        modus.setContentsMargins(10, 4, 10, 4)
        modus.addWidget(QLabel('Personalbereich'))
        self.b_ansicht_portal = QPushButton('Mitarbeiterportal')
        self.b_ansicht_management = QPushButton('Managementansicht')
        self.b_ansicht_portal.clicked.connect(lambda: self.ansicht_wechseln(False))
        self.b_ansicht_management.clicked.connect(lambda: self.ansicht_wechseln(True))
        modus.addWidget(self.b_ansicht_portal)
        modus.addWidget(self.b_ansicht_management)
        modus.addStretch()
        v.addWidget(self._modus_bar)
        self._modus_bar.hide()
        self.sub = QTabWidget()
        self.sub.setObjectName("segmented")
        self.sub.tabBar().setUsesScrollButtons(True)
        self.sub.setStyleSheet(SEGMENTED_QSS)
        v.addWidget(self.sub, 1)
        # Beim Hauptfensterstart werden nur die unmittelbar benoetigten
        # Portal- und die von Ribbon-Aktionen abgefragten Mitarbeiter-/Zeit-
        # und Urlaubswidgets konstruiert. Die Unterseiten behalten bereits
        # jetzt STABILE Container, da Sidebar/Ribbon deren Qt-Objekte spaeter
        # direkt in ihre eigenen Stacks uebernehmen.
        self._lazy_personal_seiten = {} if not initial_refresh else None
        self._seite_vormerken("Übersicht", self._build_uebersicht)
        self._build_mitarbeiter()
        self._build_zeit()
        self._build_urlaub()
        self._seite_vormerken("Dienstplan", self._build_plan)
        self._seite_vormerken("Lohnabrechnung", self._build_lohn)
        self._seite_vormerken("Meldungen", self._build_meldungen)
        self._seite_vormerken("Personal-Einstellungen", self._build_einstellungen)
        self._seite_vormerken("Abteilungen", self._build_abteilungen)
        self._build_portal()
        self._build_portal_hub()
        self._build_portal_navigation()
        # ansicht_wechseln() führt bereits den kompletten Refresh aus.
        # Ein zweites Laden aller Personal-/Zeit-/Lohnsammlungen verzögert
        # jeden Programmstart, besonders bei umfangreichen Datenbanken.
        self.ansicht_wechseln(False, refresh=initial_refresh)

    def _seite_vormerken(self, titel, builder):
        """Gleichbleibende Seiten-Identitaet fuer beide Shell-Varianten.

        Die normale (auch von externen Aufrufern genutzte) Konstruktion
        bleibt komplett eager. Nur der App-Start benutzt Platzhalter.
        """
        if self._lazy_personal_seiten is None:
            builder()
            return
        container = QWidget()
        container.setObjectName("personalLazy" + titel.replace(" ", ""))
        container._no_outer_scroll = True
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._lazy_personal_seiten[titel] = (container, builder)
        self.sub.addTab(container, titel)

    def _seite_sicherstellen(self, titel):
        """Erzeugt Widget-Inhalt nur einmal, im bereits registrierten Host.

        Ein spaeterer Austausch des Host-Widgets wuerde die Referenzen in
        SidebarShell/RibbonShell ungueltig machen und die Navigation brechen.
        """
        if not self._lazy_personal_seiten or titel not in self._lazy_personal_seiten:
            return False
        container, builder = self._lazy_personal_seiten[titel]
        # Falls ein Builder scheitert, wird die Seite NICHT als geladen
        # markiert; ein Folgeversuch ist moeglich.
        vorher = self.sub.count()
        builder()  # Bestehende Builder fügen genau eine Seite zu self.sub hinzu.
        if self.sub.count() != vorher + 1:
            raise RuntimeError(f"Personal-Unterseite {titel!r} nicht erstellt")
        index = self.sub.count() - 1
        widget = self.sub.widget(index)
        if self.sub.tabText(index) != titel:
            raise RuntimeError(f"Falsche Personal-Unterseite erzeugt: {titel!r}")
        self.sub.removeTab(index)
        container.layout().addWidget(widget)
        # removeTab/reparenting hides the page explicitly in Qt.
        widget.show()
        del self._lazy_personal_seiten[titel]
        # Eine nach dem Start erstellte Aktionszeile muss denselben
        # Ribbon-/Sidebar-Sichtbarkeitszustand erhalten wie eager Widgets.
        anpassen = getattr(self.app, "_hide_native_buttons_for", None) if self.app else None
        if callable(anpassen):
            tabs = getattr(self.app, "tabs", None)
            anpassen(bool(getattr(tabs, "_band_sichtbar", False)))
        return True

    def _alle_seiten_sicherstellen(self):
        if self._lazy_personal_seiten:
            for titel in tuple(self._lazy_personal_seiten):
                self._seite_sicherstellen(titel)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, '_ma_action_overflow'):
            self._ma_action_overflow.aktualisieren(self.width())
        # Personal nutzt bei schmalen Fenstern bereits ein separates
        # Detailfenster. Ein zusaetzliches Umschalten des Splitters auf
        # vertikal wuerde die Tabelle unnoetig mehrfach neu layouten.
        # Die horizontale Aufteilung bleibt deshalb stabil.

    # ================================================================ Seiten
    def _build_uebersicht(self):
        w = QWidget()
        v = QVBoxLayout(w)
        row = QGridLayout()
        row.setSpacing(12)
        heading = QLabel("Personal · Management")
        heading.setStyleSheet("font-size:20px; font-weight:600; color:#e7eee9;")
        v.addWidget(heading)
        subtitle = QLabel("Team, Arbeitszeit und Abrechnung auf einen Blick")
        subtitle.setStyleSheet("color:#98aaa0; font-size:12px; margin-bottom:8px;")
        v.addWidget(subtitle)
        # Kacheln sind echte _KlickKarte-Instanzen (ein Override per
        # Instanz-Attribut greift in PySide6 NICHT — der virtuelle C++-
        # Dispatch braucht die Methode zur Klassendefinition, genau
        # das war der Grund für die toten Kachel-Klicks).
        self.kpi_aktiv, self.lbl_aktiv = kpi_card(
            "Aktive Mitarbeiter", frame_klasse=_KlickKarte)
        self.kpi_anwesend, self.lbl_anwesend = kpi_card(
            "Heute anwesend", frame_klasse=_KlickKarte)
        self.kpi_offen, self.lbl_offen = kpi_card(
            "Offene Stempelungen", frame_klasse=_KlickKarte)
        self.kpi_urlaub, self.lbl_urlaub = kpi_card(
            "Urlaubstage offen", frame_klasse=_KlickKarte)
        self.kpi_ueb, self.lbl_ueb = kpi_card(
            "Überstunden gesamt", frame_klasse=_KlickKarte)
        self.kpi_brutto, self.lbl_brutto = kpi_card(
            "Brutto (lauf. Monat)", frame_klasse=_KlickKarte)
        self.kpi_ag, self.lbl_ag = kpi_card(
            "AG-Kosten (lauf. Monat)", frame_klasse=_KlickKarte)
        self.kpi_meld, self.lbl_meld = kpi_card(
            "Offene Meldungen", frame_klasse=_KlickKarte)
        for index, k in enumerate((self.kpi_aktiv, self.kpi_anwesend, self.kpi_offen,
                  self.kpi_urlaub, self.kpi_ueb, self.kpi_brutto,
                  self.kpi_ag, self.kpi_meld)):
            k.setMinimumHeight(98)
            row.addWidget(k, index // 4, index % 4)
            row.setColumnStretch(index % 4, 1)
        # Alle Kacheln klickbar: Sprung zur passenden Unterseite
        # (Cursor + Hover + Tooltip wie bei den Dashboard-KPI-Karten);
        # Klicks auf die Kind-Labels nimmt der Event-Filter der Karte
        # mit (aktion_setzen installiert ihn auf die Kinder).
        for name, (ziel, tooltip) in KACHEL_ZIELE.items():
            karte = getattr(self, name, None)
            if karte is None:
                continue
            karte.setCursor(Qt.PointingHandCursor)
            karte.setToolTip(tooltip)
            karte.aktion_setzen(lambda t=ziel: self.zeige_unterseite(t))
        v.addLayout(row)

        mitte = QHBoxLayout()
        gb = QGroupBox("Heute anwesend / offene Stempelungen "
                       "(Doppelklick = ansehen)")
        gl = QVBoxLayout(gb)
        self.tree_anwesend = QTreeWidget()
        self.tree_anwesend.setColumnCount(5)
        self.tree_anwesend.setHeaderLabels(
            ["Mitarbeiter", "Kommen", "Bisher", "Status", "Letzter Tag"])
        editable_columns(self.tree_anwesend)
        self.tree_anwesend.itemDoubleClicked.connect(self._anwesend_oeffnen)
        attach_standard_context_menu(
            self.tree_anwesend,
            actions=[
                ("Mitarbeiter ansehen/bearbeiten …", self._anwesend_oeffnen,
                 lambda: bool(self.tree_anwesend.selectedItems())),
                ("Zeiterfassung öffnen", self._anwesend_zeit,
                 lambda: bool(self.tree_anwesend.selectedItems())),
            ])
        gl.addWidget(self.tree_anwesend)
        mitte.addWidget(gb, 2)

        gb2 = QGroupBox("Warnungen (Klick = direkt ansehen)")
        gl2 = QVBoxLayout(gb2)
        self.tree_warn = QTreeWidget()
        self.tree_warn.setColumnCount(1)
        self.tree_warn.setHeaderLabels(["Hinweis"])
        self.tree_warn.setRootIsDecorated(False)
        self.tree_warn.itemClicked.connect(self._warn_springen)
        attach_standard_context_menu(
            self.tree_warn,
            actions=[
                ("Ansehen …", self._warn_springen,
                 lambda: bool(self.tree_warn.selectedItems())),
            ])
        gl2.addWidget(self.tree_warn)
        mitte.addWidget(gb2, 1)
        v.addLayout(mitte)
        self.sub.addTab(wrap_in_scroll(w), "Übersicht")

    def _build_mitarbeiter(self):
        w = QWidget()
        v = QVBoxLayout(w)

        zeile = QHBoxLayout()
        # Diese Aktions-Buttons liegen auch im Band 'Mitarbeiter' (Ribbon-
        # Modus) – die App blendet sie dort über _hide_native_buttons_for
        # aus (Instanz-Attribute b_ma_*); im Sidebar-Modus bleiben sie.
        self.b_ma_neu = QPushButton("Neu")
        self.b_ma_neu.setProperty("class", "secondary")
        self.b_ma_neu.clicked.connect(self._ma_neu)
        self.b_ma_edit = QPushButton("Bearbeiten")
        self.b_ma_edit.clicked.connect(self._ma_bearbeiten)
        self.b_del = QPushButton("Löschen")
        self.b_del.setProperty("class", "danger")
        self.b_del.clicked.connect(self._del_ma)
        self.b_ma_deak = QPushButton("Deaktivieren / Reaktivieren")
        self.b_ma_deak.setProperty("class", "secondary")
        self.b_ma_deak.clicked.connect(self._toggle_aktiv)
        self.b_ma_detail = QPushButton("Detailansicht")
        self.b_ma_detail.setProperty("class", "secondary")
        self.b_ma_detail.clicked.connect(self._detail_dialog)
        zeile.addWidget(self.b_ma_neu)
        zeile.addWidget(self.b_ma_edit)
        zeile.addWidget(self.b_del)
        zeile.addWidget(self.b_ma_deak)
        # Die vollständige Detailmaske öffnet nun automatisch bei Auswahl
        # bzw. per Doppelklick im eigenständigen Fenster.
        self.b_ma_detail.hide()
        self._ma_action_overflow = ActionOverflow(
            zeile, (self.b_ma_neu, self.b_ma_edit, self.b_del,
                    self.b_ma_deak),
            grenze=1080, behalten=2)
        zeile.addStretch()
        v.addLayout(zeile)

        fb = QHBoxLayout()
        self.ma_search = QLineEdit()
        self.ma_search.setProperty("glasSuchfeld", True)
        self.ma_search.setPlaceholderText("Mitarbeiter suchen …")
        self.ma_search.textChanged.connect(self.refresh_mitarbeiter)
        self.ma_filter_status = QComboBox()
        self.ma_filter_status.setProperty("glasSuchfeld", True)
        self.ma_filter_status.addItems(["Alle", "Aktiv", "Inaktiv"])
        self.ma_filter_status.currentIndexChanged.connect(
            self.refresh_mitarbeiter)
        self.ma_filter_abt = QComboBox()
        self.ma_filter_abt.setProperty("glasSuchfeld", True)
        self.ma_filter_abt.currentTextChanged.connect(
            self.refresh_mitarbeiter)
        fb.addWidget(self.ma_search, 2)
        fb.addWidget(QLabel("Status:"))
        fb.addWidget(self.ma_filter_status)
        fb.addWidget(QLabel("Abteilung:"))
        fb.addWidget(self.ma_filter_abt, 1)
        self.lbl_ma_count = QLabel("")
        self.lbl_ma_count.setStyleSheet("color:#8a8a8a;")
        fb.addWidget(self.lbl_ma_count)
        v.addLayout(fb)

        self.ma_tree = QTreeWidget()
        self.ma_tree.setColumnCount(10)
        self.ma_tree.setHeaderLabels(
            ["Pers.-Nr.", "Name", "Abteilung", "Lohnart", "Satz",
             "Wochenstd.", "Steuerkl.", "Status", "Urlaub offen",
             "Benutzerkonto"])
        self.ma_tree.setAlternatingRowColors(True)
        self.ma_tree.setRootIsDecorated(False)
        from ui.responsive_tables import dynamische_spalten
        # Die 10 Spalten müssen bei geöffnetem Detailfenster auch wieder
        # SCHMALER werden können. Ein zweiter editable_columns-Controller
        # maß nach dem Einblenden die Inhalte erneut und überschreibt die
        # responsive berechneten Breiten. Nur eine Instanz darf skalieren.
        dynamische_spalten(self.ma_tree, mindestbreite=72)
        self.ma_tree.setSortingEnabled(True)
        self.ma_tree.sortByColumn(0, Qt.AscendingOrder)
        # Der zentrale Detail-Manager verarbeitet den Doppelklick.
        # Eine zweite Verbindung wuerde zwei Editoren oeffnen.
        # Abteilungsfilter nur beim Daten-Refresh ändern, nicht bei jeder
        # Auswahl in der Liste: das Lesen und Neufüllen der Combo ist teuer.
        self.ma_tree.viewport().installEventFilter(self)
        attach_standard_context_menu(
            self.ma_tree,
            actions=[
                ("Bearbeiten …", self._ma_bearbeiten,
                 lambda: bool(self.ma_tree.selectedItems())),
                ("Neu …", self._ma_neu, lambda: True),
                None,
                ("Detailansicht öffnen …", self._detail_dialog,
                 lambda: bool(self.ma_tree.selectedItems())),
                ("Deaktivieren / Reaktivieren", self._toggle_aktiv,
                 lambda: bool(self.ma_tree.selectedItems())),
                ("Mitarbeiter löschen", self._delete_ma,
                 lambda: bool(self.ma_tree.selectedItems())),
            ])
        if not getattr(self,"_server_master",False):self.ma_spalten_oeffnen = installiere_spaltenwahl(self.ma_tree, "personal.mitarbeiter")
        else:
            for column in (3,4,5,6,8,9):self.ma_tree.setColumnHidden(column,True)
            self.b_del.setEnabled(False);self.b_ma_deak.setEnabled(False)
        # Wie in Kunden und WWS: Liste links, Details rechts; bei kleiner
        # Breite automatisch untereinander. Die alten Mitarbeiteraktionen
        # und die vollständig editierbare Dialogmaske bleiben erhalten.
        self.ma_splitter = QSplitter(Qt.Horizontal)
        self.ma_splitter.setChildrenCollapsible(False)
        self.ma_splitter.setHandleWidth(2)
        self.ma_splitter.addWidget(self.ma_tree)
        self.ma_detail_host = QWidget()
        self.ma_detail_layout = QVBoxLayout(self.ma_detail_host)
        self.ma_detail_layout.setContentsMargins(0, 0, 0, 0)
        self.ma_detail_tabs = QTabWidget()
        from ui.flat_detail_tabs import ohne_register_trennlinie
        ohne_register_trennlinie(self.ma_detail_tabs)
        self.ma_detail_layout.addWidget(self.ma_detail_tabs, 1)
        self.ma_inline_dialog = None
        self.ma_edit_mode = DetailEditMode(self.ma_detail_host, direkt=True,
                                         on_save=self._ma_inline_speichern,
                                         on_cancel=self._ma_detail_aktualisieren)
        self.ma_edit_mode.in_tab_leiste(self.ma_detail_tabs)
        from ui.stammdaten_splitview import abschlussleiste
        bar, self.ma_bottom_save, self.ma_bottom_delete = abschlussleiste(
            self.ma_detail_host, speichern=self._ma_inline_speichern, loeschen=self._del_ma)
        self.ma_detail_layout.addLayout(bar)
        self.ma_splitter.addWidget(self.ma_detail_host)
        self.ma_detail_host.hide()  # ohne Auswahl niemals leere Detailmaske
        # Die Personal-Tabelle hat zehn Spalten. Bei einer offenen
        # Detailmaske darf ihr linker Bereich nicht auf eine schmale
        # Spalte reduziert werden; bei sehr wenig Platz oeffnet die
        # Detailmaske ohnehin separat.
        # Zehn Spalten benoetigen ggf. horizontales Scrollen. Eine fixe
        # Untergrenze von 800 px verhinderte jedoch, den Splitter nach
        # dem Oeffnen wieder an seine Ausgangsposition zu ziehen.
        splitter_absichern(self.ma_splitter, table_minimum=340)
        self.ma_splitter.setStretchFactor(0, 2)
        self.ma_splitter.setStretchFactor(1, 3)
        self.ma_splitter.setSizes([520,650])
        from ui.stammdaten_splitview import installiere_detailfenster
        self.ma_detail_manager = installiere_detailfenster(
            self.ma_splitter, self.ma_tree, self.ma_detail_host,
            titel='Mitarbeiter bearbeiten', edit_mode=self.ma_edit_mode,
            on_double_click=self._ma_bearbeiten)
        self.ma_tree.itemSelectionChanged.connect(self._ma_detail_aktualisieren)
        v.addWidget(self.ma_splitter, 1)
        self._ma_detail_aktualisieren()
        # ---- Software-Konten: Zuordnung im Mitarbeiter-Dialog und
        # über die Ribbon-Aktion 'Konto zuweisen' (KontoDialog) --
        # die frühere Inline-Sektion hier ist entfallen.
        self._server_ma_page=w
        self.sub.addTab(w, "Mitarbeiter")

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent
        from shiboken6 import isValid
        tree = getattr(self, 'ma_tree', None)
        if getattr(self,"_server_master",False) and tree is not None and isValid(tree) and obj is tree.viewport() and getattr(self,"ma_edit_mode",None) and self.ma_edit_mode.is_dirty() and event.type()==QEvent.MouseButtonPress:return True
        if (tree is not None and isValid(tree) and obj is tree.viewport()
                and event.type() == QEvent.MouseButtonPress
                and tree.itemAt(event.position().toPoint()) is None):
            tree.clearSelection()
            host = getattr(self, 'ma_detail_host', None)
            if host is not None and isValid(host):
                host.hide()
        return super().eventFilter(obj, event)

    def _ma_detail_aktualisieren(self):
        if getattr(self,"_server_master",False):return self._personal_binding.select()
        """Echtes Personalformular eingebettet, initial nur lesbar.

        Beide Bedienwege verwenden MitarbeiterFormDialog, sodass keine
        zweite, unvollstaendige Formularimplementierung entsteht.
        """
        if not hasattr(self, 'ma_detail_layout'):
            return
        persnr = self._ausgewaehlte_persnr()
        if not self.ma_tree.selectedItems() and not persnr:
            self.ma_detail_host.hide()
            self.ma_bottom_save.setEnabled(False)
            self.ma_bottom_delete.setEnabled(False)
            return
        self.ma_detail_host.show()
        self.ma_detail_manager.aktualisieren()
        from ui.personal_dialoge import MitarbeiterFormDialog
        mitarbeiter = self._ma_laden(persnr) if persnr else None
        bisher = getattr(self, 'ma_inline_dialog', None)
        if bisher is not None:
            bisher.editor_tabs.setParent(None)
            bisher.deleteLater()
            self.ma_inline_dialog = None
        if self.ma_detail_tabs is not None:
            self.ma_detail_layout.removeWidget(self.ma_detail_tabs)
            self.ma_detail_tabs.setParent(None)
            self.ma_detail_tabs.deleteLater()
        if mitarbeiter is None:
            self.ma_detail_tabs = QTabWidget(self.ma_detail_host)
            ohne_register_trennlinie(self.ma_detail_tabs)
            page=QWidget()
            lay=QVBoxLayout(page)
            msg=QLabel('Mitarbeiter auswählen, um das vollständige Formular zu sehen.')
            msg.setAlignment(Qt.AlignCenter)
            lay.addStretch();lay.addWidget(msg);lay.addStretch()
            self.ma_detail_tabs.addTab(page,'Details')
            self.ma_detail_layout.insertWidget(0,self.ma_detail_tabs,1)
            self.ma_edit_mode.in_tab_leiste(self.ma_detail_tabs)
            self.ma_bottom_save.setEnabled(False)
            self.ma_bottom_delete.setEnabled(False)
            return
        dlg=MitarbeiterFormDialog(self, _daten.normalisiere_mitarbeiter(dict(mitarbeiter)))
        self.ma_inline_dialog=dlg
        self.ma_detail_tabs=dlg.editor_tabs
        ohne_register_trennlinie(self.ma_detail_tabs)
        dlg.layout().removeWidget(self.ma_detail_tabs)
        self.ma_detail_tabs.setParent(self.ma_detail_host)
        self.ma_detail_layout.insertWidget(0,self.ma_detail_tabs,1)
        self.ma_edit_mode.in_tab_leiste(self.ma_detail_tabs)
        self.ma_bottom_save.setEnabled(True)
        self.ma_bottom_delete.setEnabled(True)
        self.ma_edit_mode.reset()

    def _ma_inline_speichern(self):
        if getattr(self,"_server_master",False):return self._personal_binding.save_inline()
        """Inline-Bearbeitung nutzt denselben konfliktgesicherten Service
        wie der bestehende Mitarbeiterdialog.
        """
        from ui.personal_dialoge import MitarbeiterFormDialog
        dlg = self.ma_inline_dialog
        persnr = self._ausgewaehlte_persnr()
        if dlg is None or not persnr:
            return False
        service=PersonalService(session=getattr(self.app,'session',None))
        original, version = service.repository.hole(persnr)
        if not original:
            QMessageBox.warning(self,'Mitarbeiter','Datensatz wurde entfernt.')
            return False
        # Die Dialogvalidierung wird wiederverwendet. Diese setzt nach
        # Erfolg die Personalnummer fuer eine Neuanlage zurueck; bei der
        # Inline-Bearbeitung muss die bestehende Nummer erhalten bleiben.
        dlg._speichern()
        if dlg.result() != QDialog.Accepted:
            return False
        dlg.e_persnr.setText(persnr)
        try:
            m=service.speichern(self._mitarbeiter_unternehmen_fixieren(dlg.ergebnis()),original_persnr=persnr,
                                erwartet=version)
        except (ValueError,DatensatzKonflikt,RuntimeError) as exc:
            QMessageBox.warning(self,'Mitarbeiter',f'Speichern fehlgeschlagen: {exc}')
            return False
        self._foto_uebernehmen(dlg,m['persnr'])
        if getattr(dlg,'konto_wahl',None) or self._persnr_gewechselt(original,m):
            if original.get('persnr')!=m['persnr']:
                _auth.zuordnung_setzen('',original['persnr'])
            self._konto_nach_speichern(dlg,m['persnr'])
        self.refresh()
        return True

    def _build_zeit(self):
        w = QWidget()
        v = QVBoxLayout(w)
        gb = QGroupBox("Stempeluhr")
        row = QHBoxLayout(gb)
        row.addWidget(QLabel("Mitarbeiter:"))
        self.zeit_ma = QComboBox()
        self.zeit_ma.setMinimumWidth(220)
        row.addWidget(self.zeit_ma, 1)
        self.lbl_clock = QLabel("--:--:--")
        self.lbl_clock.setStyleSheet(
            "font-family:'IBM Plex Mono',Consolas,monospace; font-size:22px;"
            " padding:0 12px;")
        row.addWidget(self.lbl_clock)
        self.b_zeit_kommen = QPushButton("KOMMEN")
        self.b_zeit_kommen.setMinimumHeight(40)
        self.b_zeit_kommen.clicked.connect(lambda: self._stempeln("kommen"))
        self.b_zeit_gehen = QPushButton("GEHEN")
        self.b_zeit_gehen.setMinimumHeight(40)
        self.b_zeit_gehen.setProperty("class", "danger")
        self.b_zeit_gehen.clicked.connect(lambda: self._stempeln("gehen"))
        row.addWidget(self.b_zeit_kommen)
        row.addWidget(self.b_zeit_gehen)
        v.addWidget(gb)

        gb2 = QGroupBox("Manuelle Buchung")
        form = QHBoxLayout(gb2)
        self.mz_ma = QComboBox()
        self.mz_datum = DatumIsoFeld()
        self.mz_datum.setText(date.today().isoformat())
        self.mz_von = ZeitEingabe()
        self.mz_von.setPlaceholderText("HHMM · z. B. 0930")
        self.mz_bis = ZeitEingabe()
        self.mz_bis.setPlaceholderText("HHMM (leer = offen)")
        self.mz_pause = QSpinBox()
        self.mz_pause.setRange(0, 600)
        self.mz_pause.setValue(30)
        self.mz_pause.setSuffix(" min")
        self.mz_typ = QComboBox()
        self.mz_typ.addItems(["arbeit", "urlaub", "krank",
                              "ueberstundenabbau", "sonstige"])
        for lbl, wd in (("MA", self.mz_ma), ("Datum", self.mz_datum),
                        ("Von", self.mz_von), ("Bis", self.mz_bis),
                        ("Pause", self.mz_pause), ("Typ", self.mz_typ)):
            col = QVBoxLayout()
            col.addWidget(QLabel(lbl))
            col.addWidget(wd)
            form.addLayout(col)
        b_buch = QPushButton("Buchen")
        b_buch.clicked.connect(self._manuelle_buchung)
        form.addWidget(b_buch)
        v.addWidget(gb2)

        fb = QHBoxLayout()
        self.zeit_filter_ma = QComboBox()
        self.zeit_filter_ma.setProperty("glasSuchfeld", True)
        self.zeit_filter_ma.addItem("Alle Mitarbeiter", "")
        self.zeit_filter_typ = QComboBox()
        self.zeit_filter_typ.setProperty("glasSuchfeld", True)
        self.zeit_filter_typ.addItems(["Alle Typen", "arbeit", "urlaub",
                                       "krank", "ueberstundenabbau",
                                       "sonstige"])
        self.zeit_filter_monat = QLineEdit()
        self.zeit_filter_monat.setProperty("glasSuchfeld", True)
        self.zeit_filter_monat.setPlaceholderText("JJJJ-MM (leer = alle)")
        for wd in (self.zeit_filter_ma, self.zeit_filter_typ,
                   self.zeit_filter_monat):
            fb.addWidget(wd)
        for sig, wd in ((self.zeit_filter_ma.currentIndexChanged, None),
                        (self.zeit_filter_typ.currentIndexChanged, None),
                        (self.zeit_filter_monat.textChanged, None)):
            if sig is self.zeit_filter_ma.currentIndexChanged:
                sig.connect(self.refresh_zeit)
            elif sig is self.zeit_filter_typ.currentIndexChanged:
                sig.connect(self.refresh_zeit)
            else:
                sig.connect(self.refresh_zeit)
        self.lbl_zeit_summe = QLabel("")
        self.lbl_zeit_summe.setStyleSheet("color:#8a8a8a;")
        fb.addWidget(self.lbl_zeit_summe)
        self.zeit_stunden_monat = QDateEdit()
        self.zeit_stunden_monat.setCalendarPopup(True)
        self.zeit_stunden_monat.setDisplayFormat('MM.yyyy')
        self.zeit_stunden_monat.setDate(date.today())
        fb.addWidget(self.zeit_stunden_monat)
        self.zeit_stundenzettel = QPushButton('Stundenzettel (PDF)')
        self.zeit_stundenzettel.setToolTip('Monatlicher Nachweis für den ausgewählten Mitarbeiter')
        self.zeit_stundenzettel.clicked.connect(self.stundenzettel_management)
        fb.addWidget(self.zeit_stundenzettel)
        v.addLayout(fb)

        self.zeit_tree = QTreeWidget()
        self.zeit_tree.setColumnCount(8)
        self.zeit_tree.setHeaderLabels(
            ["Mitarbeiter", "Datum", "Von", "Bis", "Pause", "Netto (Std.)",
             "Typ", "Status"])
        self.zeit_tree.setAlternatingRowColors(True)
        editable_columns(self.zeit_tree)
        self.zeit_tree.itemDoubleClicked.connect(self._zeit_bearbeiten)
        attach_standard_context_menu(
            self.zeit_tree,
            actions=[
                ("Buchung bearbeiten …", self._zeit_bearbeiten,
                 lambda: bool(self.zeit_tree.selectedItems())),
                ("Buchung löschen", self._zeit_loeschen,
                 lambda: bool(self.zeit_tree.selectedItems())),
            ])
        v.addWidget(self.zeit_tree, 1)
        self._clock_timer = None            # wird in showEvent gestartet
        self.sub.addTab(wrap_in_scroll(w), "Zeiterfassung")

    def _build_urlaub(self):
        w = QWidget()
        v = QVBoxLayout(w)
        gb = QGroupBox("Abwesenheit beantragen")
        form = QFormLayout(gb)
        self._ua_edit_id = None
        self._ua_original = None
        self.ua_ma = QComboBox()
        self.ua_typ = QComboBox()
        self.ua_typ.addItems(["urlaub", "krank", "ueberstundenabbau",
                              "unbezahlt", "sonstige"])
        self.ua_von = DatumIsoFeld()
        self.ua_bis = DatumIsoFeld()
        self.ua_halb = QCheckBox("halbe Tage")
        for lbl, wd in (("MA", self.ua_ma), ("Typ", self.ua_typ),
                        ("Von", self.ua_von), ("Bis", self.ua_bis)):
            form.addRow(lbl, wd)
        form.addRow(self.ua_halb)
        self.ua_bemerkung = QTextEdit()
        self.ua_bemerkung.setPlaceholderText("Bemerkung zum Antrag")
        self.ua_bemerkung.setMaximumHeight(80)
        form.addRow("Bemerkung", self.ua_bemerkung)
        b_antrag = QPushButton("Antrag stellen")
        b_antrag.clicked.connect(self._antrag_stellen)
        self.b_ua_speichern = b_antrag
        form.addRow(b_antrag)
        neu = QPushButton("Neuer Antrag")
        neu.clicked.connect(self._antrag_neu)
        form.addRow(neu)

        row = QHBoxLayout()
        self.urlaub_jahr = QSpinBox()
        self.urlaub_jahr.setRange(2000, 2100)
        self.urlaub_jahr.setValue(date.today().year)
        self.urlaub_jahr.valueChanged.connect(self.refresh_urlaub)
        row.addWidget(QLabel("Jahr:"))
        row.addWidget(self.urlaub_jahr)
        self.b_urlaub_ok = QPushButton("Genehmigen")
        self.b_urlaub_ok.clicked.connect(
            lambda: self._antrag_status(_urlaub.STATUS_GENEHMIGT))
        self.b_urlaub_no = QPushButton("Ablehnen")
        self.b_urlaub_no.setProperty("class", "danger")
        self.b_urlaub_no.clicked.connect(
            lambda: self._antrag_status(_urlaub.STATUS_ABGELEHNT))
        b_ok, b_no = self.b_urlaub_ok, self.b_urlaub_no
        b_storno = QPushButton("Stornieren")
        b_storno.setProperty("class", "secondary")
        b_storno.clicked.connect(lambda: self._antrag_status(_urlaub.STATUS_STORNIERT))
        row.addWidget(b_ok)
        row.addWidget(b_no)
        row.addWidget(b_storno)
        row.addStretch()
        v.addLayout(row)

        mitte = QHBoxLayout()
        gb2 = QGroupBox("Anträge")
        v2 = QVBoxLayout(gb2)
        self.antrag_tree = QTreeWidget()
        self.antrag_tree.setColumnCount(7)
        self.antrag_tree.setHeaderLabels(
            ["Mitarbeiter", "Typ", "Von", "Bis", "Tage", "Status", "Bemerkung"])
        editable_columns(self.antrag_tree)
        from ui.responsive_tables import dynamische_spalten
        dynamische_spalten(self.antrag_tree)
        self.antrag_tree.itemSelectionChanged.connect(self._antrag_details)
        v2.addWidget(self.antrag_tree)
        mitte.addWidget(gb2, 2)

        gb3 = QGroupBox("Jahresübersicht je Mitarbeiter")
        v3 = QVBoxLayout(gb3)
        self.saldo_tree = QTreeWidget()
        self.saldo_tree.setColumnCount(6)
        self.saldo_tree.setHeaderLabels(
            ["Mitarbeiter", "Anspruch", "Übertrag", "Genommen",
             "Beantragt", "Rest"])
        editable_columns(self.saldo_tree)
        v3.addWidget(self.saldo_tree)
        mitte.addWidget(gb, 2)
        v.addLayout(mitte, 2)

        gb4 = QGroupBox("Abwesenheitskalender (Monat)")
        v4 = QVBoxLayout(gb4)
        kal_row = QHBoxLayout()
        self.kal_monat = QSpinBox()
        self.kal_monat.setRange(1, 12)
        self.kal_monat.setValue(date.today().month)
        self.kal_monat.valueChanged.connect(self.refresh_kalender)
        self.kal_jahr = QSpinBox()
        self.kal_jahr.setRange(2000, 2100)
        self.kal_jahr.setValue(date.today().year)
        self.kal_jahr.valueChanged.connect(self.refresh_kalender)
        kal_row.addWidget(QLabel("Monat:"))
        kal_row.addWidget(self.kal_monat)
        kal_row.addWidget(QLabel("Jahr:"))
        kal_row.addWidget(self.kal_jahr)
        kal_row.addStretch()
        v4.addLayout(kal_row)
        self.kal_tree = QTreeWidget()
        self.kal_tree.setColumnCount(8)
        self.kal_tree.setHeaderLabels(
            ["Mitarbeiter"] + [d[:2] for d in
                               ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")])
        v4.addWidget(self.kal_tree)
        ueberblick = QTabWidget()
        ueberblick.addTab(gb3, "Urlaubskonten")
        ueberblick.addTab(gb4, "Abwesenheitskalender")
        v.addWidget(ueberblick, 1)
        self.sub.addTab(wrap_in_scroll(w), "Urlaub & Krankheit")

    def _build_plan(self):
        """Klarer Wochenkalender mit Ribbon-Aktionen und optionaler Wunschliste."""
        w = QWidget()
        v = QVBoxLayout(w)
        from ui.tabellen_seitenlayout import tabellen_seitenrand
        tabellen_seitenrand(v, oben=12, unten=12)
        v.setSpacing(10)

        kopf = QHBoxLayout()
        titel = QLabel("Dienstplan · Wochenübersicht")
        titel.setStyleSheet("font-size:17px; font-weight:600; color:#e1e9e5;")
        kopf.addWidget(titel)
        kopf.addStretch()
        kopf.addWidget(QLabel("Jahr"))
        self.plan_jahr = QSpinBox()
        self.plan_jahr.setRange(2000, 2100)
        self.plan_jahr.setValue(date.today().isocalendar()[0])
        kopf.addWidget(self.plan_jahr)
        kopf.addWidget(QLabel("KW"))
        self.plan_kw = QSpinBox()
        self.plan_kw.setRange(1, 53)
        self.plan_kw.setValue(date.today().isocalendar()[1])
        kopf.addWidget(self.plan_kw)
        kopf.addWidget(QLabel("Datum"))
        self.plan_kalender = QDateEdit()
        self.plan_kalender.setCalendarPopup(True)
        self.plan_kalender.setDisplayFormat("dd.MM.yyyy")
        self.plan_kalender.setDate(date.today())
        self.plan_kalender.setToolTip("Datum im Kalender wählen, um zur zugehörigen Woche zu springen")
        self.plan_kalender.dateChanged.connect(self._plan_kalender_gewechselt)
        kopf.addWidget(self.plan_kalender)
        v.addLayout(kopf)

        info_row = QHBoxLayout()
        self.lbl_plan_summe = QLabel("")
        self.lbl_plan_summe.setStyleSheet("color:#89cbaa; font-weight:600;")
        info_row.addWidget(self.lbl_plan_summe)
        self.plan_abteilung = QComboBox()
        self.plan_abteilung.addItem("Alle Abteilungen")
        self.plan_abteilung.setMinimumWidth(160)
        self.plan_abteilung.currentTextChanged.connect(self.refresh_plan)
        info_row.addStretch(1)
        info_row.addWidget(QLabel("Abteilung"))
        info_row.addWidget(self.plan_abteilung)
        v.addLayout(info_row)

        self.plan_hinweis = QLabel(
            "Mitarbeiter und Wochentag anklicken, dann im Ribbon „Schicht bearbeiten“ wählen. "
            "Doppelklick auf einen Tag öffnet die Schicht direkt. ")
        self.plan_hinweis.setWordWrap(True)
        self.plan_hinweis.setStyleSheet("color:#aab7b1; font-size:12px;")
        v.addWidget(self.plan_hinweis)

        self.plan_tree = QTreeWidget()
        self.plan_tree.setObjectName("dienstplanWochenraster")
        self.plan_tree.setColumnCount(11)
        self.plan_tree.setHeaderLabels(["Mitarbeiter", "Mo", "Di", "Mi", "Do", "Fr", "Sa", "So", "Geplant", "Ist", "Soll"])
        self.plan_tree.setRootIsDecorated(False)
        self.plan_tree.setAlternatingRowColors(True)
        self.plan_tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.plan_tree.header().setStretchLastSection(False)
        self.plan_tree.header().setSectionResizeMode(0, QHeaderView.Interactive)
        self.plan_tree.setColumnWidth(0, 175)
        for col in range(1, 8):
            self.plan_tree.header().setSectionResizeMode(col, QHeaderView.Stretch)
        for col in range(8, 11):
            self.plan_tree.header().setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.plan_tree.setUniformRowHeights(False)
        self.plan_tree.itemDoubleClicked.connect(self._plan_schicht_dialog)
        self.plan_tree.itemClicked.connect(self._plan_zelle_ausgewaehlt)
        v.addWidget(self.plan_tree, 5)
        self.plan_leger = QLabel(
            "● Eingeteilte Schicht    ★ Genehmigter Wunsch    "
            "☼ Feiertag    · Noch keine Schicht")
        self.plan_leger.setStyleSheet("color:#8faaa0; font-size:12px;")
        v.addWidget(self.plan_leger)

        gw = QGroupBox("Wünsche aus dem Mitarbeiterportal  ·  zur Bearbeitung öffnen")
        gw.setCheckable(True)
        gw.setChecked(False)
        self.plan_wunsch_group = gw
        wv = QVBoxLayout(gw)
        wrow = QHBoxLayout()
        self.cb_wunsch_woche = QCheckBox("Nur diese Woche")
        self.cb_wunsch_woche.setChecked(True)
        self.cb_wunsch_woche.stateChanged.connect(self.refresh_plan_wuensche)
        self.cb_wunsch_status = QComboBox()
        self.cb_wunsch_status.setProperty("glasSuchfeld", True)
        self.cb_wunsch_status.addItems(
            ["Alle", _W_BEANTRAGT, _W_GENEHMIGT, _W_ABGELEHNT, _W_STORNIERT])
        self.cb_wunsch_status.currentIndexChanged.connect(self.refresh_plan_wuensche)
        wrow.addWidget(self.cb_wunsch_woche)
        wrow.addWidget(QLabel("Status"))
        wrow.addWidget(self.cb_wunsch_status)
        wrow.addStretch()
        wv.addLayout(wrow)
        self.plan_wunsch_tree = QTreeWidget()
        self.plan_wunsch_tree.setColumnCount(7)
        self.plan_wunsch_tree.setHeaderLabels(
            ["Mitarbeiter", "KW", "Tag", "Von", "Bis", "Notiz", "Status"])
        self.plan_wunsch_tree.setRootIsDecorated(False)
        self.plan_wunsch_tree.setAlternatingRowColors(True)
        self.plan_wunsch_tree.setMinimumHeight(140)
        self.plan_wunsch_tree.setMaximumHeight(205)
        wv.addWidget(self.plan_wunsch_tree)
        v.addWidget(gw)
        self.plan_jahr.valueChanged.connect(self.refresh_plan)
        self.plan_kw.valueChanged.connect(self.refresh_plan)
        self.sub.addTab(wrap_in_scroll(w), "Dienstplan")

    def _plan_kalender_gewechselt(self, qdatum):
        d = qdatum.toPython()
        iso = d.isocalendar()
        self.plan_jahr.blockSignals(True)
        self.plan_kw.blockSignals(True)
        self.plan_jahr.setValue(iso.year)
        self.plan_kw.setValue(iso.week)
        self.plan_jahr.blockSignals(False)
        self.plan_kw.blockSignals(False)
        self.refresh_plan()

    def _plan_zelle_ausgewaehlt(self, item, spalte):
        if not 1 <= spalte <= 7:
            self.plan_hinweis.setText(
                "Wähle in der Mitarbeiterzeile einen konkreten Wochentag aus.")
        else:
            tag = self.plan_tree.headerItem().text(spalte)
            self.plan_hinweis.setText(
                f"{item.text(0)} · {tag}: "
                "Doppelklick oder Ribbon → Schicht bearbeiten. "
                "Änderungen gelten nur für berechtigte Abteilungen.")

    def _build_lohn(self):
        w = QWidget()
        v = QVBoxLayout(w)
        gb = QGroupBox("Abrechnungslauf")
        row = QHBoxLayout(gb)
        row.addWidget(QLabel("Monat:"))
        self.lohn_monat = QSpinBox()
        self.lohn_monat.setRange(1, 12)
        self.lohn_monat.setValue(date.today().month)
        row.addWidget(self.lohn_monat)
        self.lohn_jahr = QSpinBox()
        self.lohn_jahr.setRange(2000, 2100)
        self.lohn_jahr.setValue(date.today().year)
        row.addWidget(self.lohn_jahr)
        self.lbl_lauf_status = QLabel("—")
        row.addWidget(self.lbl_lauf_status)
        self.b_lohn_berechnen = QPushButton("Berechnen")
        self.b_lohn_berechnen.clicked.connect(self._lauf_berechnen)
        row.addWidget(self.b_lohn_berechnen)
        self.b_lohn_plausi = QPushButton("Plausibilitätsprüfung")
        self.b_lohn_plausi.clicked.connect(self._lauf_plausi)
        row.addWidget(self.b_lohn_plausi)
        self.b_lohn_freigabe = QPushButton("Freigeben")
        self.b_lohn_freigabe.clicked.connect(
            lambda: self._lauf_status(_lauf.STATUS_FREIGEGEBEN))
        row.addWidget(self.b_lohn_freigabe)
        self.b_lohn_abschluss = QPushButton("Monat abschließen")
        self.b_lohn_abschluss.setProperty("class", "danger")
        self.b_lohn_abschluss.clicked.connect(
            lambda: self._lauf_status(_lauf.STATUS_ABGESCHLOSSEN))
        row.addWidget(self.b_lohn_abschluss)
        v.addWidget(gb)

        gb2 = QGroupBox("Dokumente & Exporte")
        row2 = QHBoxLayout(gb2)
        for text, fn in (("Lohnjournal", lambda: self._lauf_pdf(_dok.lohnjournal_pdf)),
                         ("AG-Kosten", lambda: self._lauf_pdf(_dok.ag_kosten_pdf)),
                         ("SV-Übersicht", lambda: self._lauf_pdf(_dok.sv_uebersicht_pdf)),
                         ("LSt-Übersicht", lambda: self._lauf_pdf(_dok.lst_uebersicht_pdf)),
                         ("Überweisungsliste (CSV)", self._lauf_sepa),
                         ("Ordner öffnen", self._lauf_ordner)):
            b = QPushButton(text)
            b.setProperty("class", "secondary")
            b.clicked.connect(fn)
            row2.addWidget(b)
        row2.addStretch()
        v.addWidget(gb2)

        self.lohn_tree = QTreeWidget()
        self.lohn_tree.setColumnCount(10)
        self.lohn_tree.setHeaderLabels(
            ["Mitarbeiter", "Ist (Std.)", "Soll", "Brutto", "LSt", "Soli",
             "SV-AN", "Netto", "AG-Kosten", "Status"])
        self.lohn_tree.setAlternatingRowColors(True)
        editable_columns(self.lohn_tree)
        self.lohn_tree.itemDoubleClicked.connect(self._abrechnung_detail)
        attach_standard_context_menu(
            self.lohn_tree,
            actions=[
                ("Abrechnung als PDF …", self._abrechnung_pdf,
                 lambda: bool(self.lohn_tree.selectedItems())),
            ])
        v.addWidget(self.lohn_tree, 1)
        self.sub.addTab(wrap_in_scroll(w), "Lohnabrechnung")

    def _build_meldungen(self):
        w = QWidget()
        v = QVBoxLayout(w)
        row = QHBoxLayout()
        self.b_meld_an = QPushButton("Fehlende Anmeldungen erzeugen")
        self.b_meld_an.clicked.connect(self._meldungen_anmeldungen)
        self.b_meld_jahr = QPushButton("Jahresmeldungen erzeugen")
        self.b_meld_jahr.clicked.connect(self._meldungen_jahr)
        self.b_meld_export = QPushButton("DEÜV-Export (CSV) …")
        self.b_meld_export.clicked.connect(self._meldungen_export)
        b_import = QPushButton("ELStAM-Rückmeldung importieren …")
        b_import.clicked.connect(self._elstam_import)
        b_anmeldungen, b_jahr, b_export = (self.b_meld_an, self.b_meld_jahr,
                                           self.b_meld_export)
        row.addWidget(b_anmeldungen)
        row.addWidget(b_jahr)
        row.addWidget(b_export)
        row.addWidget(b_import)
        row.addStretch()
        v.addLayout(row)
        self.meld_tree = QTreeWidget()
        self.meld_tree.setColumnCount(7)
        self.meld_tree.setHeaderLabels(
            ["Mitarbeiter", "Typ", "Meldegrund", "SV-Nr.", "Kasse", "Status",
             "Erstellt"])
        editable_columns(self.meld_tree)
        v.addWidget(self.meld_tree, 1)
        v.addWidget(QLabel("Hinweis: KEIN zertifiziertes Online-Meldeverfahren. "
                           "Die Export-Datei wird über einen Übermittlungsdienst "
                           "(z. B. TAUEN, sv.net) eingereicht."))
        self.sub.addTab(wrap_in_scroll(w), "Meldungen")

    def _build_einstellungen(self):
        w = QWidget()
        v = QVBoxLayout(w)
        gb = QGroupBox("Abrechnungsparameter (Jahr)")
        row = QHBoxLayout(gb)
        self.param_jahr = QSpinBox()
        self.param_jahr.setRange(2000, 2100)
        self.param_jahr.setValue(_param.standard_jahr())
        self.param_jahr.valueChanged.connect(self._param_anzeigen)
        row.addWidget(QLabel("Parameterjahr:"))
        row.addWidget(self.param_jahr)
        self.lbl_param_quelle = QLabel("")
        self.lbl_param_quelle.setStyleSheet("color:#8a8a8a;")
        self.lbl_param_quelle.setWordWrap(True)
        row.addWidget(self.lbl_param_quelle, 1)
        b_override = QPushButton("Parameter als Override exportieren …")
        b_override.setProperty("class", "secondary")
        b_override.clicked.connect(self._param_override)
        row.addWidget(b_override)
        v.addWidget(gb)

        self.param_tree = QTreeWidget()
        self.param_tree.setColumnCount(3)
        self.param_tree.setHeaderLabels(["Parameter", "Wert", "Quelle"])
        editable_columns(self.param_tree)
        v.addWidget(self.param_tree, 2)

        gb2 = QGroupBox("Feiertage")
        v2 = QVBoxLayout(gb2)
        frow = QHBoxLayout()
        self.ft_bundesland = QComboBox()
        self.ft_bundesland.addItems(_ft._BUNDESLAENDER)
        self.ft_bundesland.currentTextChanged.connect(self._feiertage_anzeigen)
        self.ft_jahr = QSpinBox()
        self.ft_jahr.setRange(2000, 2100)
        self.ft_jahr.setValue(date.today().year)
        self.ft_jahr.valueChanged.connect(self._feiertage_anzeigen)
        b_ft = QPushButton("Betriebsfeiertag hinzufügen …")
        b_ft.clicked.connect(self._feiertag_hinzu)
        frow.addWidget(QLabel("Bundesland:"))
        frow.addWidget(self.ft_bundesland)
        frow.addWidget(QLabel("Jahr:"))
        frow.addWidget(self.ft_jahr)
        frow.addWidget(b_ft)
        frow.addStretch()
        v2.addLayout(frow)
        self.ft_tree = QTreeWidget()
        self.ft_tree.setColumnCount(2)
        self.ft_tree.setHeaderLabels(["Datum", "Name"])
        editable_columns(self.ft_tree)
        v2.addWidget(self.ft_tree)
        v.addWidget(gb2, 2)

        gb3 = QGroupBox("Entgeltarten")
        v3 = QVBoxLayout(gb3)
        self.arten_tree = QTreeWidget()
        self.arten_tree.setColumnCount(6)
        self.arten_tree.setHeaderLabels(
            ["Key", "Bezeichnung", "Richtung", "steuerpflichtig",
             "SV-pflichtig", "laufend"])
        editable_columns(self.arten_tree)
        v3.addWidget(self.arten_tree)
        arow = QHBoxLayout()
        b_art_neu = QPushButton("Entgeltart hinzufügen …")
        b_art_neu.clicked.connect(self._entgeltart_hinzu)
        b_art_del = QPushButton("Benutzerdefinierte löschen")
        b_art_del.setProperty("class", "danger")
        b_art_del.clicked.connect(self._entgeltart_loeschen)
        arow.addWidget(b_art_neu)
        arow.addWidget(b_art_del)
        arow.addStretch()
        v3.addLayout(arow)
        v.addWidget(gb3, 2)

        gb4 = QGroupBox("Änderungshistorie (Audit-Log)")
        v4 = QVBoxLayout(gb4)
        self.audit_tree = QTreeWidget()
        self.audit_tree.setColumnCount(3)
        self.audit_tree.setHeaderLabels(["Zeit", "Typ", "Beschreibung"])
        editable_columns(self.audit_tree)
        v4.addWidget(self.audit_tree)
        v.addWidget(gb4, 1)
        self.sub.addTab(wrap_in_scroll(w), "Personal-Einstellungen")

    # ============================================================= Personalführung
    def _session(self):
        return getattr(self.app, 'session', None) if self.app else None

    def _management_ist_erlaubt(self):
        session = self._session()
        return _abt.vollzugriff(session) or bool(_abt.geleitete_abteilungen(session))

    def _personalnummern_sichtbar(self):
        # Innerhalb eines vollständigen Refreshs werden Rechte und
        # Mitarbeiterliste nur einmal ermittelt, niemals dauerhaft gecacht.
        schon = getattr(self, '_refresh_personalnummern', None)
        if schon is not None:
            return schon
        return _abt.sichtbare_personalnummern(self._session())

    def _sichtbarer_mitarbeiter(self, persnr):
        # Vorberechnete, berechtigte Datensätze: O(1) statt für jeden
        # Urlaubsantrag / Kalendertag die ganze Personalliste zu lesen.
        sichtbare = getattr(self, '_refresh_sichtbare_personalnummern', None)
        if sichtbare is not None:
            return str(persnr) in sichtbare
        if str(persnr) not in self._personalnummern_sichtbar():
            return False
        mitarbeiter = next((m for m in load_mitarbeiter()
                            if str(m.get("persnr")) == str(persnr)), None)
        return self._mitarbeiter_im_aktiven_unternehmen(mitarbeiter or {})

    def _nur_eigene_abteilung(self, persnr):
        try:
            _abt.pruefe_abteilung(self._session(), persnr)
        except PermissionError as exc:
            QMessageBox.warning(self, 'Abteilungsrechte', str(exc))
            return False
        return True

    def erlaubte_unterseite(self, titel):
        if getattr(self,"_server_master",False):return titel=="Mitarbeiter" and self._personal_binding.active()
        if self.app is None:  # Nur UI-Isolationstests ohne authentifizierte App
            return True
        if titel in ('Mein Portal', 'Mitarbeiterportal'):
            return not self._management_modus
        if not self._management_modus or not self._management_ist_erlaubt():
            return False
        if _abt.vollzugriff(self._session()):
            return True
        return titel in ('Zeiterfassung', 'Urlaub & Krankheit', 'Dienstplan', 'Abteilungen')

    def ansicht_wechseln(self, management=False, *, refresh=True):
        if getattr(self,"_server_master",False):return False
        self._management_modus = bool(management and self._management_ist_erlaubt())
        self.b_ansicht_management.setVisible(self._management_ist_erlaubt())
        self.b_ansicht_portal.setChecked(not self._management_modus)
        self.b_ansicht_management.setChecked(self._management_modus)
        for i in range(self.sub.count()):
            self.sub.setTabVisible(i, self.erlaubte_unterseite(self.sub.tabText(i)))
        self.warn.setVisible(self._management_modus and
                             _abt.vollzugriff(self._session()))
        ziel = 'Übersicht' if self._management_modus and _abt.vollzugriff(self._session()) else (
            'Abteilungen' if self._management_modus else 'Mein Portal')
        self.zeige_unterseite(ziel)
        shell = getattr(self.app, 'tabs', None) if self.app else None
        if shell is not None and hasattr(shell, 'personal_navigationsmodus_aktualisieren'):
            shell.personal_navigationsmodus_aktualisieren()
        if refresh:
            if self._lazy_personal_seiten is not None:
                self.refresh_sichtbar(ziel)
            else:
                self.refresh()

        if refresh and shell is not None and callable(getattr(shell, "refresh", None)):
            shell.refresh()

    def _build_abteilungen(self):
        w = QWidget()
        v = QVBoxLayout(w)
        intro = QLabel('Abteilungen und ihre Leitungen. Abteilungsleitende dürfen nur '
                       'Dienstpläne, Urlaub/Krankheit und Zeiten der zugeordneten '
                       'Mitarbeitenden bearbeiten; keine Lohn- oder Personaldaten.')
        intro.setWordWrap(True)
        v.addWidget(intro)
        self.abt_tree = QTreeWidget()
        self.abt_tree.setColumnCount(3)
        self.abt_tree.setHeaderLabels(['Abteilung', 'Leitung', 'Mitarbeitende'])
        self.abt_tree.setRootIsDecorated(False)
        self.abt_tree.itemDoubleClicked.connect(lambda *_: self._abteilung_leitung())
        v.addWidget(self.abt_tree)
        row = QHBoxLayout()
        self.b_abt_neu = QPushButton('Abteilung anlegen')
        self.b_abt_neu.clicked.connect(self._abteilung_neu)
        self.b_abt_leitung = QPushButton('Leitung zuweisen')
        self.b_abt_leitung.clicked.connect(self._abteilung_leitung)
        self.b_abt_loeschen = QPushButton('Abteilung löschen')
        self.b_abt_loeschen.clicked.connect(self._abteilung_loeschen)
        for b in (self.b_abt_neu, self.b_abt_leitung, self.b_abt_loeschen):
            row.addWidget(b)
        row.addStretch()
        self.abt_button_bar = QWidget()
        self.abt_button_bar.setLayout(row)
        v.addWidget(self.abt_button_bar)
        self.sub.addTab(wrap_in_scroll(w), 'Abteilungen')

    def refresh_abteilungen(self):
        self.abt_tree.clear()
        personal = load_mitarbeiter()
        namen = {str(m.get('persnr')): m.get('name') or
                 (str(m.get('vorname') or '') + ' ' + str(m.get('nachname') or '')).strip()
                 for m in personal}
        allowed = _abt.geleitete_abteilungen(self._session())
        for a in _abt.laden():
            if not _abt.vollzugriff(self._session()) and a['name'] not in allowed:
                continue
            count = sum(1 for m in personal if m.get('abteilung') == a['name'])
            item = QTreeWidgetItem([a['name'], namen.get(a.get('leitung_persnr'), '—'), str(count)])
            item.setData(0, Qt.UserRole, a['name'])
            self.abt_tree.addTopLevelItem(item)
        for b in (self.b_abt_neu, self.b_abt_leitung, self.b_abt_loeschen):
            b.setEnabled(_abt.vollzugriff(self._session()))

    def _abteilung_gewaehlt(self):
        items = self.abt_tree.selectedItems()
        return items[0].data(0, Qt.UserRole) if items else ''

    def _abteilung_neu(self):
        if not _abt.vollzugriff(self._session()):
            return
        name, ok = QInputDialog.getText(self, 'Abteilung anlegen', 'Abteilungsname:')
        if not ok or not name.strip():
            return
        try:
            _abt.speichern(_abt.laden() + [{'name': name.strip(), 'leitung_persnr': ''}])
        except ValueError as exc:
            return QMessageBox.warning(self, 'Abteilung', str(exc))
        self.refresh_abteilungen()
        matches = self.abt_tree.findItems(name.strip(), Qt.MatchExactly, 0)
        if matches:
            self.abt_tree.setCurrentItem(matches[0])

    def _abteilung_leitung(self):
        if not _abt.vollzugriff(self._session()):
            return QMessageBox.warning(self, 'Abteilungsleitung',
                'Für die Zuweisung ist das Recht „Personalstamm“ erforderlich.')
        name = self._abteilung_gewaehlt()
        if not name:
            return QMessageBox.information(self, 'Abteilungsleitung',
                'Bitte zuerst eine Abteilung in der Tabelle markieren.')
        personal = load_mitarbeiter()
        # IDs instead of the displayed text: repeated names, spaces and
        # changing sorting order can no longer assign the wrong person.
        options = [('— keine Leitung —', '')]
        options.extend((
            (f"{str(m.get('name') or (str(m.get('vorname') or '') + ' ' + str(m.get('nachname') or '')).strip() or 'Unbenannt').strip()} "
             f"(Personalnr. {m.get('persnr')})", str(m.get('persnr')))
            for m in sorted(personal, key=lambda m: (str(m.get('name') or '').casefold(),
                                                   str(m.get('persnr') or '')))
            if str(m.get('persnr') or '').strip()
        ))
        current = next((str(a.get('leitung_persnr') or '') for a in _abt.laden()
                        if str(a.get('name')) == name), '')
        initial = next((index for index, (_, ident) in enumerate(options)
                        if ident == current), 0)
        selected, ok = QInputDialog.getItem(self, 'Abteilungsleitung',
            f'Leitung für {name}:', [label for label, _ in options], initial, False)
        if not ok:
            return
        ident = options[[label for label, _ in options].index(selected)][1]
        try:
            _abt.leitung_zuweisen(name, ident)
        except (ValueError, OSError, RuntimeError) as exc:
            return QMessageBox.warning(self, 'Abteilungsleitung',
                                        f'Die Zuweisung konnte nicht gespeichert werden: {exc}')
        self.refresh_abteilungen()
        matches = self.abt_tree.findItems(name, Qt.MatchExactly, 0)
        if matches:
            self.abt_tree.setCurrentItem(matches[0])
        if ident and not _auth.login_fuer_mitarbeiter(ident):
            QMessageBox.information(self, 'Abteilungsleitung gespeichert',
                'Die Leitung wurde zugewiesen. Damit die Person ihre '
                'Abteilungsrechte beim Anmelden nutzen kann, muss ihr in '
                'der Mitarbeiterverwaltung noch ein Software-Konto '
                'zugeordnet werden.')


    def _abteilung_loeschen(self):
        if not _abt.vollzugriff(self._session()):
            return
        name = self._abteilung_gewaehlt()
        if not name:
            return
        if any(m.get('abteilung') == name for m in load_mitarbeiter()):
            return QMessageBox.warning(self, 'Abteilung',
                'Die Abteilung hat Mitarbeitende. Ordne sie zuerst einer anderen Abteilung zu.')
        if QMessageBox.question(self, 'Abteilung löschen',
              f'Abteilung „{name}“ wirklich löschen?') != QMessageBox.Yes:
            return
        _abt.speichern([a for a in _abt.laden() if a['name'] != name])
        self.refresh_abteilungen()

    def _stundenzettel_erstellen(self, persnr, monat, portal=False):
        session = self._session()
        if portal:
            eigen = _abt.personalnummer_fuer_session(session)
            if session is not None and (not eigen or str(persnr) != eigen):
                return QMessageBox.warning(self, 'Stundenzettel',
                        'Im Portal darf nur der eigene Stundenzettel geöffnet werden.')
        elif not self._nur_eigene_abteilung(persnr):
            return
        person = next((m for m in load_mitarbeiter()
                       if str(m.get('persnr')) == str(persnr)), None)
        if not person:
            return QMessageBox.warning(self, 'Stundenzettel', 'Mitarbeiter nicht gefunden.')
        pfad, _ = QFileDialog.getSaveFileName(
            self, 'Stundenzettel speichern',
            f"Stundenzettel_{persnr}_{monat.year}_{monat.month:02d}.pdf",
            'PDF-Dateien (*.pdf)')
        if not pfad:
            return
        try:
            from core.payroll.stundenzettel import monat_aufbereiten, pdf_bytes
            doc = monat_aufbereiten(person, monat.year, monat.month)
            firma = self._mitarbeiter_unternehmen(person) or (getattr(self.app, 'firmenname', '') if self.app else self._aktives_unternehmen())
            with open(pfad, 'wb') as fh:
                fh.write(pdf_bytes(doc, firma=firma))
        except (ValueError, OSError, ImportError) as exc:
            QMessageBox.warning(self, 'Stundenzettel', str(exc))
            return
        QMessageBox.information(self, 'Stundenzettel', f'PDF erstellt:\n{pfad}')

    def stundenzettel_portal(self):
        m = self._portal_mitarbeiter()
        if m:
            monat = self._portal_dokument_monat() if hasattr(self, 'portal_dok_monat') else date.today().replace(day=1)
            self._stundenzettel_erstellen(m['persnr'], monat, portal=True)
        else:
            QMessageBox.information(self, 'Stundenzettel',
                                    'Bitte das Benutzerkonto einem Mitarbeiter zuordnen.')

    def stundenzettel_management(self):
        persnr = self.zeit_filter_ma.currentData() or self.zeit_ma.currentData()
        if not persnr:
            return QMessageBox.information(self, 'Stundenzettel',
                                           'Bitte einen Mitarbeiter auswählen.')
        self._stundenzettel_erstellen(persnr,
             self.zeit_stunden_monat.date().toPython(), portal=False)

    # ============================================================= Übersicht
    def refresh_sichtbar(self, titel=None):
        if getattr(self,"_server_master",False):return self._personal_binding.reload() if titel in (None,"Mitarbeiter") else False
        """Nur die sichtbare Personal-Unterseite aktualisieren.

        Der direkte Aufruf von refresh() bleibt als Vollaktualisierung fuer
        Daten-/Profilwechsel und bestehende Dialogaktionen erhalten. Diese
        Methode wird ausschliesslich bei der Navigation verwendet.
        """
        if titel is None:
            shell = getattr(self.app, "tabs", None) if self.app else None
            page = next((p for p in getattr(shell, "_pages", [])
                         if p.get("title") == "Personal"), None)
            items = (page or {}).get("sub", {}).get("items", [])
            index = (page or {}).get("sub", {}).get("current", 0)
            if items and 0 <= index < len(items):
                titel = items[index]["title"]
            else:
                titel = self.sub.tabText(self.sub.currentIndex())
        if not self.erlaubte_unterseite(titel):
            return False
        if titel == "Einstellungen":
            titel = "Personal-Einstellungen"
        self._seite_sicherstellen(titel)
        if titel in ("Mein Portal", "Mitarbeiterportal"):
            # Rechte und Personenzuordnung werden im Portal bei jedem
            # Besuch neu ermittelt, nicht beim Programmstart.
            with _daten.gemeinsamer_lesedurchlauf():
                self.refresh_portal()
                if self.portal_wechsler.currentIndex() == 1:
                    self.refresh_portal_hub()
        else:
            funktionen = {
                "Übersicht": (self.refresh_uebersicht,),
                "Mitarbeiter": (self.refresh_mitarbeiter,),
                "Zeiterfassung": (self.refresh_zeit,),
                "Urlaub & Krankheit": (self.refresh_urlaub, self.refresh_kalender),
                "Dienstplan": (self.refresh_plan,),
                "Lohnabrechnung": (self.refresh_lohn,),
                "Meldungen": (self.refresh_meldungen,),
                "Abteilungen": (self.refresh_abteilungen,),
                "Personal-Einstellungen": (
                    self._param_anzeigen, self._feiertage_anzeigen,
                    self._arten_anzeigen, self._audit_anzeigen),
                "Einstellungen": (
                    self._param_anzeigen, self._feiertage_anzeigen,
                    self._arten_anzeigen, self._audit_anzeigen),
            }
            jobs = funktionen.get(titel)
            if not jobs:
                return False
            with _daten.gemeinsamer_lesedurchlauf():
                self._refresh_firmenname = self._aktives_unternehmen()
                try:
                    self._refresh_personalnummern = _abt.sichtbare_personalnummern(self._session())
                    self._refresh_sichtbare_personalnummern = frozenset(
                        str(m.get("persnr")) for m in load_mitarbeiter()
                        if str(m.get("persnr")) in self._refresh_personalnummern
                        and self._mitarbeiter_im_aktiven_unternehmen(m))
                    for job in jobs:
                        job()
                finally:
                    del self._refresh_firmenname
                    del self._refresh_personalnummern
                    del self._refresh_sichtbare_personalnummern
        self._initial_refresh_pending = False
        return True

    def refresh(self):
        if getattr(self,"_server_master",False):return self._personal_binding.reload()
        # Explizite Vollaktualisierung bleibt vollstaendig: auch noch nicht
        # geoeffnete Seiten werden dabei wie bisher vorbereitet.
        self._alle_seiten_sicherstellen()
        # Vollständige Oberfläche wird synchron vorbereitet – kein Lazy
        # Loading auf Kosten späterer Tabwechsel. Berechtigungs- und
        # Firmen-Filter werden genau einmal für diesen Durchlauf bestimmt.
        with _daten.gemeinsamer_lesedurchlauf():
            self._refresh_firmenname = self._aktives_unternehmen()
            try:
                self._refresh_personalnummern = _abt.sichtbare_personalnummern(self._session())
                self._refresh_sichtbare_personalnummern = frozenset(
                    str(m.get('persnr')) for m in load_mitarbeiter()
                    if str(m.get('persnr')) in self._refresh_personalnummern
                    and self._mitarbeiter_im_aktiven_unternehmen(m)
                )
                self.refresh_mitarbeiter()
                self.refresh_zeit()
                self.refresh_urlaub()
                self.refresh_kalender()
                self.refresh_plan()
                self.refresh_lohn()
                self.refresh_meldungen()
                self.refresh_uebersicht()
                self.refresh_portal()
                self.refresh_portal_hub()
                self._param_anzeigen()
                self._feiertage_anzeigen()
                self._arten_anzeigen()
                self._audit_anzeigen()
                self.refresh_abteilungen()
            finally:
                del self._refresh_firmenname
                del self._refresh_personalnummern
                del self._refresh_sichtbare_personalnummern
        self._initial_refresh_pending = False

    def profil_gewechselt(self, _name=None):
        self.refresh()

    def _profilnamen(self):
        return profilnamen()

    def _firmenprofile(self):
        return profile_nach_name()

    def _aktives_unternehmen(self):
        # Firma während eines Refreshs einmal bestimmen; bei Firmenwechsel
        # wird ein neuer Refresh mit neuer Auswahl ausgeführt.
        if hasattr(self, '_refresh_firmenname'):
            return self._refresh_firmenname
        top = getattr(self.app, "tabs", None) if self.app is not None else None
        pick = getattr(top, "company_pick", None) if top is not None else None
        if pick is not None and pick.currentText().strip():
            return pick.currentText().strip()
        try:
            from core.storage import load_last_profile_name
            return load_last_profile_name() or ""
        except Exception:
            return ""

    def _unternehmen_filter_aktiv(self):
        name = self._aktives_unternehmen()
        return (not self._zeige_alle_unternehmen), name

    def _mitarbeiter_unternehmen(self, mitarbeiter):
        m = _daten.normalisiere_mitarbeiter(dict(mitarbeiter or {}))
        firma = str(m.get("unternehmen_profil") or "").strip()
        if firma:
            return firma
        return self._aktives_unternehmen()

    def _mitarbeiter_im_aktiven_unternehmen(self, mitarbeiter):
        alle, firma = self._unternehmen_filter_aktiv()
        if not alle or not firma:
            return True
        return self._mitarbeiter_unternehmen(mitarbeiter) == firma

    def _firma_fuer_persnr(self, persnr):
        person = next((m for m in load_mitarbeiter() if str(m.get("persnr")) == str(persnr)), None)
        firma_name = self._mitarbeiter_unternehmen(person or {})
        return self._firmenprofile().get(firma_name, self._firma())

    def _mitarbeiter_unternehmen_fixieren(self, datensatz):
        m = dict(datensatz or {})
        firma = str(m.get("unternehmen_profil") or "").strip() or self._aktives_unternehmen()
        if firma:
            m["unternehmen_profil"] = firma
        return m

    def _aktive(self):
        erlaubt = self._personalnummern_sichtbar()
        out = []
        for m in load_mitarbeiter():
            n = _daten.normalisiere_mitarbeiter(dict(m))
            if (n.get("aktiv", True) and str(n.get('persnr')) in erlaubt
                    and self._mitarbeiter_im_aktiven_unternehmen(n)):
                out.append(n)
        return out

    def refresh_uebersicht(self):
        erlaubt = self._personalnummern_sichtbar()
        sichtbare = {str(m.get("persnr")) for m in load_mitarbeiter()
                     if str(m.get('persnr')) in erlaubt and self._mitarbeiter_im_aktiven_unternehmen(m)}
        mitarbeiter = [m for m in load_mitarbeiter() if str(m.get('persnr')) in sichtbare]
        aktive = self._aktive()
        zeiten = [z for z in _daten.load_zeiten() if str(z.get('persnr')) in sichtbare]
        heute = date.today().isoformat()
        anwesend = [z for z in zeiten if (z.get("typ") or "arbeit") == "arbeit"
                    and (z.get("datum") == heute or z.get("bis_datum") == heute
                         or not z.get("bis"))]
        offen = [z for z in anwesend if not z.get("bis")]
        self.lbl_aktiv.setText(str(len(aktive)))
        self.lbl_anwesend.setText(str(len(set(z["persnr"] for z in anwesend))))
        self.lbl_offen.setText(str(len(offen)))
        jahr = date.today().year
        urlaub_offen = 0.0
        antraege = _daten.load_antraege()
        for m in aktive:
            urlaub_offen += _urlaub.urlaubssaldo(jahr, m, antraege).get("rest", 0)
        self.lbl_urlaub.setText(f"{urlaub_offen:g}")
        self.lbl_urlaub.setStyleSheet(
            f"color:{ROT};" if urlaub_offen < 0 else "")
        self.lbl_aktiv.setStyleSheet("" if aktive else "color:#8a8a8a;")
        p = _param.parameter_fuer(jahr)
        bundesland = (aktive[0].get("bundesland") if aktive else None) \
            or "Nordrhein-Westfalen"
        feiertage = [f["datum"] for f in _ft.feiertage(jahr, bundesland)]
        ueb = 0.0
        for m in aktive:
            ueb += _zeit.saldo_ueberstunden(
                zeiten, m["persnr"], m.get("wochenstunden", 40), feiertage)
        self.lbl_ueb.setText(f"{ueb:g}")
        self.lbl_ueb.setStyleSheet(f"color:{ROT};" if ueb < 0 else "")
        brutto, ag = 0.0, 0.0
        vorhandene = _daten.lauf_fuer_monat(jahr, date.today().month)
        if vorhandene:
            brutto = vorhandene.get("summe_brutto", 0.0)
            ag = vorhandene.get("summe_ag_kosten", 0.0)
        self.lbl_brutto.setText(f"{brutto:,.2f} €")
        self.lbl_brutto.setStyleSheet(f"color:{ROT};" if brutto < 0 else "")
        self.lbl_ag.setText(f"{ag:,.2f} €")
        self.lbl_ag.setStyleSheet(f"color:{ROT};" if ag < 0 else "")
        self.lbl_meld.setText(str(sum(
            1 for m in _mw.meldungen_laden() if m.get("status") == "offen")))

        for label in (self.lbl_aktiv, self.lbl_anwesend, self.lbl_offen, self.lbl_urlaub,
                      self.lbl_ueb, self.lbl_brutto, self.lbl_ag, self.lbl_meld):
            farbe = ROT if (label is self.lbl_urlaub and urlaub_offen < 0) or (label is self.lbl_ueb and ueb < 0) else "#e5eee8"
            label.setStyleSheet(f"font-size:26px; font-weight:600; color:{farbe}; background:transparent;")

        self.tree_anwesend.clear()
        namen = {m["persnr"]: m.get("name") or
                 f"{m.get('vorname', '')} {m.get('nachname', '')}".strip()
                 for m in mitarbeiter}
        von_map = {}
        for z in anwesend:
            von_map.setdefault(z["persnr"], []).append(z)
        for persnr, liste in von_map.items():
            liste.sort(key=lambda z: z.get("von") or "")
            erster = liste[0]
            laufende = [z for z in liste if not z.get("bis")]
            netto = round(sum(_zeit.netto_stunden(z) for z in liste
                              if z.get("bis")), 2)
            status = "OFFEN seit " + (laufende[-1].get("von") or "?") \
                if laufende else "abgeschlossen"
            it = QTreeWidgetItem([
                namen.get(persnr, persnr), erster.get("von", ""),
                f"{netto:g} Std." if netto else "—", status, heute])
            if laufende:
                it.setForeground(3, QColor(GRUEN))
            if netto < 0:
                it.setForeground(2, QColor(ROT))
            it.setData(0, Qt.UserRole, persnr)
            self.tree_anwesend.addTopLevelItem(it)

        self.tree_warn.clear()
        for m in aktive:
            fehlend = []
            if not m.get("steuer_id"):
                fehlend.append("Steuer-ID")
            if not m.get("sv_nr"):
                fehlend.append("SV-Nr.")
            if not m.get("krankenkasse"):
                fehlend.append("Krankenkasse")
            if not m.get("iban"):
                fehlend.append("IBAN")
            if fehlend:
                self._warn(
                    f"{m.get('name') or (m.get('vorname', '') + ' ' + m.get('nachname', '')).strip()}: "
                    f"fehlend: {', '.join(fehlend)}",
                    typ="stamm", persnr=m["persnr"])
        for z in zeiten:
            if not z.get("bis") and z.get("datum") != heute:
                self._warn(f"Offene Stempelung vom {z.get('datum')} – "
                           f"{namen.get(z['persnr'], z['persnr'])} "
                           f"(Kommen {z.get('von')})",
                           typ="stempel", persnr=z["persnr"],
                           datum=z.get("datum", ""))
        for m in aktive:
            sal = _urlaub.urlaubssaldo(jahr, m, antraege)
            if sal.get("rest", 0) < 0:
                self._warn(f"{m.get('name', m.get('persnr'))}: Urlaub über "
                           f"Anspruch ({sal['rest']:g} Tage)",
                           typ="urlaub", persnr=m["persnr"])

    def _warn(self, text, typ="", persnr="", datum=""):
        it = QTreeWidgetItem([text])
        it.setForeground(0, QColor(GELB))
        # Kontext für den Direkt-Sprung (Klick/Kontextmenü):
        it.setData(0, Qt.UserRole, (typ, persnr, datum))
        self.tree_warn.addTopLevelItem(it)

    # ------------------------------------- Übersicht: Klick-Aktionen
    def _anwesend_oeffnen(self, item=None, spalte=None):
        """Doppelklick auf 'Anwesend': Mitarbeiter-Detail öffnen
        (geklicktes Item bevorzugt, sonst Selektion)."""
        if item is None:
            sel = self.tree_anwesend.selectedItems()
            item = sel[0] if sel else None
        persnr = item.data(0, Qt.UserRole) if item else None
        if not persnr:
            return
        m = self._ma_laden(persnr)
        if m:
            MitarbeiterDetailDialog(self,
                                    _daten.normalisiere_mitarbeiter(dict(m))).exec()

    def _anwesend_zeit(self):
        """Kontext: Zeiterfassung mit diesem Mitarbeiter gefiltert."""
        sel = self.tree_anwesend.selectedItems()
        persnr = sel[0].data(0, Qt.UserRole) if sel else None
        self.zeige_unterseite("Zeiterfassung")
        if persnr:
            i = self.zeit_filter_ma.findData(persnr)
            if i >= 0:
                self.zeit_filter_ma.setCurrentIndex(i)
            self.refresh_zeit()

    def _warn_springen(self, item=None, *_):
        """Klick auf eine Warnung: direkt zur passenden Stelle springen
        (Mitarbeiter-Detail / Zeiterfassung gefiltert / Urlaub)."""
        if item is None:
            sel = self.tree_warn.selectedItems()
            item = sel[0] if sel else None
        if item is None:
            return
        daten = item.data(0, Qt.UserRole) or ("", "", "")
        typ, persnr, datum = (list(daten) + ["", "", ""])[:3]
        if typ == "stempel":
            # Offene Stempelung: direkt in der Zeiterfassung zeigen
            self.zeige_unterseite("Zeiterfassung")
            if datum:
                self.zeit_filter_monat.setText(str(datum)[:7])
            i = self.zeit_filter_ma.findData(persnr)
            if i >= 0:
                self.zeit_filter_ma.setCurrentIndex(i)
            self.refresh_zeit()
            return
        if typ == "urlaub":
            self.zeige_unterseite("Urlaub & Krankheit")
            if persnr:
                i = self.ua_ma.findData(persnr)
                if i >= 0:
                    self.ua_ma.setCurrentIndex(i)
            self.refresh_urlaub()
            return
        # typ == "stamm": fehlende Stammdaten -> Detail des Mitarbeiters
        m = self._ma_laden(persnr) if persnr else None
        if m:
            MitarbeiterDetailDialog(
                self, _daten.normalisiere_mitarbeiter(dict(m))).exec()

    # ============================================================ Mitarbeiter
    def _sync_abt_filter(self, mitarbeiter=None):
        """Abteilungen aus dem bereits geladenen Mitarbeiterbestand ableiten."""
        if mitarbeiter is None:
            mitarbeiter = load_mitarbeiter()
        abteilungen = sorted({m.get("abteilung") for m in mitarbeiter
                              if m.get("abteilung") and
                              str(m.get("abteilung")).strip().casefold() != 'alle'})
        cur = self.ma_filter_abt.currentText()
        # Gleiche Auswahlmöglichkeiten brauchen weder einen Combo-Neuaufbau
        # noch einen Repaint (insbesondere bei großen Personallisten).
        if ([self.ma_filter_abt.itemText(i) for i in range(self.ma_filter_abt.count())]
                == ["Alle", *abteilungen]):
            return
        with QSignalBlocker(self.ma_filter_abt):
            self.ma_filter_abt.clear()
            self.ma_filter_abt.addItem("Alle")
            self.ma_filter_abt.addItems(abteilungen)
            if cur and cur in abteilungen:
                self.ma_filter_abt.setCurrentText(cur)

    def refresh_mitarbeiter(self):
        if getattr(self,"_server_master",False):return self._personal_binding.render()
        q = self.ma_search.text().strip().lower()
        status = self.ma_filter_status.currentText()
        abt = self.ma_filter_abt.currentText()
        mitarbeiter = load_mitarbeiter()
        antraege = _daten.load_antraege()
        # Ein Berechtigungsabgleich pro Refresh statt eines neuen Lese- und
        # Firmenabgleichs für jede dargestellte Person.
        sichtbare = getattr(self, '_refresh_sichtbare_personalnummern', None)
        if sichtbare is None:
            erlaubt = _abt.sichtbare_personalnummern(
                self._session(), mitarbeiter=mitarbeiter)
            sichtbare = {str(m.get('persnr')) for m in mitarbeiter
                        if str(m.get('persnr')) in erlaubt
                        and self._mitarbeiter_im_aktiven_unternehmen(m)}
        gefiltert = []
        for m in mitarbeiter:
            if str(m.get('persnr')) not in sichtbare:
                continue
            n = _daten.normalisiere_mitarbeiter(dict(m))
            if q and q not in (n.get("name", "") + n.get("persnr", "")
                               + n.get("email", "")).lower():
                continue
            if status == "Aktiv" and not n.get("aktiv", True):
                continue
            if status == "Inaktiv" and n.get("aktiv", True):
                continue
            if abt and abt != "Alle" and n.get("abteilung") != abt:
                continue
            gefiltert.append(n)
        # Urlaubssaldo darf weiter die bewährte fachliche Berechnung
        # benutzen. Statt O(Mitarbeitern * Anträgen) werden Anträge zuvor
        # nur einmal nach Personalnummer gruppiert.
        antraege_pro_person = {}
        for antrag in antraege:
            antraege_pro_person.setdefault(str(antrag.get('persnr')), []).append(antrag)
        jahr = date.today().year
        items = []
        for m in gefiltert:
            satz = f"{float(m.get('satz') or 0):.2f} €" + \
                ("/h" if m.get("lohnart") == "Stundenlohn" else "")
            sal = _urlaub.urlaubssaldo(jahr, m,
                        antraege_pro_person.get(str(m.get('persnr')), ()))
            login = str(m.get("login", "") or "")
            it = QTreeWidgetItem([
                m["persnr"], m.get("name", ""), m.get("abteilung", ""),
                m.get("lohnart", ""), satz,
                f"{float(m.get('wochenstunden') or 0):g}",
                str(m.get("steuerklasse", "")),
                "aktiv" if m.get("aktiv", True) else "inaktiv",
                f"{sal.get('rest', 0):g}",
                login or "—"])
            it.setData(0, Qt.UserRole, m["persnr"])
            if login:
                it.setForeground(9, QColor(GRUEN))
            if not m.get("aktiv", True):
                it.setForeground(7, QColor(ROT))
            items.append(it)
        ersetze_baumzeilen(self.ma_tree, items)
        firma = self._aktives_unternehmen()
        zusatz = "alle Unternehmen" if self._zeige_alle_unternehmen or not firma else firma
        self.lbl_ma_count.setText(f"{len(gefiltert)} Mitarbeiter · {zusatz}")
        self._sync_abt_filter(mitarbeiter)
        self._ma_detail_aktualisieren()

    # ================================================= Software-Konten
    def _konto_zuweisen(self):
        if getattr(self,"_server_master",False):return False
        """Software-Konto zuweisen/lösen im minimalen Dialog
        (Mitarbeiter + Login; Ribbon-Aktion 'Konto zuweisen').
        Die Zuordnung wird beidseitig gespiegelt; '— kein Konto —'
        löst eine bestehende Zuordnung."""
        if not self._darf("akt_personal_stamm"):
            return
        dlg = KontoZuweisungDialog(self)
        if dlg.exec() != QDialog.Accepted:
            return
        persnr, login = dlg.ergebnis
        if not persnr:
            return
        if (login or "") == (_auth.login_fuer_mitarbeiter(persnr) or ""):
            return
        try:
            _auth.zuordnung_setzen(login or "", persnr)
        except ValueError as exc:
            QMessageBox.warning(self, "Konto zuweisen", str(exc))
            return
        _daten.audit("mitarbeiter",
                     f"Konto '{login or '—'}' zugeordnet",
                     {"persnr": persnr})
        self.refresh()

    # ================================================= Portal (Stempel)
    def _darf(self, recht):
        """Rechteprüfung gegen die Session (Portal-Feinsteuerung).
        Ohne Anmeldung/Session (Boot, Tests): alles erlaubt — die
        Einschränkung gilt nur für echte Anmeldungen."""
        session = getattr(self.app, "session", None) \
            if self.app is not None else None
        if session is None:
            return True
        try:
            return bool(session.darf(recht))
        except Exception:
            return False

    def _portal_mitarbeiter(self):
        """Mitarbeiter, der zum angemeldeten Login gehört (Portal-Filter)."""
        login = ""
        try:
            login = getattr(self.app.session, "login", "") or ""
        except Exception:
            login = ""
        quelle = getattr(getattr(self.app, "session", None), "quelle", None)
        return _auth.mitarbeiter_fuer_login(login, quelle)

    def _stempel_mit_pause(self, art):
        """Portal-Stempeluhr über die transaktionale Buchungsschicht."""
        if not self._darf("akt_personal_zeit"):
            return QMessageBox.information(self, "Keine Berechtigung",
                "Für Zeitbuchungen fehlt Ihnen das Recht 'Zeitbuchungen'.")
        m = self._portal_mitarbeiter()
        if not m:
            return QMessageBox.information(self, "Stempeluhr",
                "Ihrem Benutzerkonto ist kein Mitarbeiter zugeordnet.")
        try:
            # Die von der Oberfläche ermittelte Uhrzeit an den Dienst geben.
            # So verwenden Anzeige und Buchung denselben Zeitpunkt (auch
            # bei Test-Uhren und einem Datumswechsel um Mitternacht).
            jetzt = datetime.now()
            PersonalBuchungsService().stempeln(
                m.get("persnr"), art, datum=jetzt.date().isoformat(),
                zeit=jetzt.strftime("%H:%M"), name=m.get("name"))
        except ValueError as exc:
            return QMessageBox.information(self, "Stempeluhr", str(exc))
        self.refresh()

    def _pause_umschalten(self, m, start):
        try:
            jetzt = datetime.now()
            PersonalBuchungsService().stempeln(
                m.get("persnr"), "pause_start" if start else "pause_ende",
                datum=jetzt.date().isoformat(), zeit=jetzt.strftime("%H:%M"),
                name=m.get("name"))
        except ValueError as exc:
            return QMessageBox.information(self, "Stempeluhr", str(exc))
        self.refresh()


    def _formular_zu_ma(self, m):
        self.e_persnr.setText(m.get("persnr", ""))
        self.e_vorname.setText(m.get("vorname", ""))
        self.e_nachname.setText(m.get("nachname", ""))
        self.e_anrede.setCurrentText(m.get("anrede", ""))
        self.e_geburt.setText(m.get("geburtsdatum", ""))
        self.e_adresse.setText(m.get("adresse", ""))
        self.e_telefon.setText(m.get("telefon", ""))
        self.e_email.setText(m.get("email", ""))
        self.e_eintritt.setText(m.get("eintritt", ""))
        self.e_austritt.setText(m.get("austritt", ""))
        self.cb_aktiv.setChecked(m.get("aktiv", True))
        self.e_position.setText(m.get("position", ""))
        self.e_abteilung.setText(m.get("abteilung", ""))
        self.az_modell.setCurrentText(m.get("arbeitszeitmodell", "Vollzeit"))
        self.lohnart.setCurrentText(m.get("lohnart", "Stundenlohn"))
        self.e_satz.setValue(float(m.get("satz") or 0))
        self.e_wochenstunden.setValue(float(m.get("wochenstunden") or 40))
        self.e_urlaub.setValue(int(m.get("urlaubsanspruch") or 24))
        self.e_steuerid.setText(m.get("steuer_id", ""))
        self.cb_stkl.setCurrentText(str(m.get("steuerklasse") or 1))
        self.e_kinder.setValue(float(m.get("kinderfreibetraege") or 0))
        self.cb_kirche.setCurrentText(m.get("kirchensteuer", ""))
        self.cb_bundesland.setCurrentText(
            m.get("bundesland") or "Nordrhein-Westfalen")
        self.cb_freibetrag.setValue(float(m.get("elstam_freibetrag") or 0))
        self.e_svnr.setText(m.get("sv_nr", ""))
        self.e_kasse.setText(m.get("krankenkasse", ""))
        # Beide Key-Varianten lesen: Altdateien fuehren nur
        # 'kv_zusatzbeitrag', das Formular schreibt den anderen.
        _kvz = m.get("krankenkasse_zusatzbeitrag")
        if _kvz is None:
            _kvz = m.get("kv_zusatzbeitrag")
        self.e_kvz.setValue(float(_kvz) if _kvz is not None else 2.9)
        self.cb_pvz.setChecked(int(m.get("pvz") or 0) == 1)
        self.e_pva.setValue(int(m.get("pva") or 0))
        self.cb_sachsen.setChecked(int(m.get("pvs") or 0) == 1)
        self.cb_krv.setChecked(int(m.get("krv") or 0) == 0)
        self.e_bg_name.setText(m.get("bg_name", ""))
        self.e_bg_betrnr.setText(m.get("bg_betriebsnummer", ""))
        self.e_bg_gts.setText(m.get("bg_gefahrtarifstelle", ""))
        satz = m.get("bg_beitragssatz_promille")
        self.e_bg_satz.setValue(float(satz) if satz is not None else 0)
        self.e_iban.setText(m.get("iban", ""))
        self.e_bic.setText(m.get("bic", ""))
        self.e_notizen.setPlainText(m.get("notizen", ""))

    def _ma_zu_formular(self):
        m = {"persnr": self.e_persnr.text().strip() or _daten.next_persnr()}
        if self.e_nachname.text().strip() or self.e_vorname.text().strip():
            m["vorname"] = self.e_vorname.text().strip()
            m["nachname"] = self.e_nachname.text().strip()
            m["name"] = f"{m['vorname']} {m['nachname']}".strip()
        for key, widget in (("anrede", self.e_anrede),
                            ("geburtsdatum", self.e_geburt),
                            ("adresse", self.e_adresse),
                            ("telefon", self.e_telefon),
                            ("email", self.e_email),
                            ("eintritt", self.e_eintritt),
                            ("austritt", self.e_austritt),
                            ("position", self.e_position),
                            ("abteilung", self.e_abteilung),
                            ("steuer_id", self.e_steuerid),
                            ("sv_nr", self.e_svnr),
                            ("krankenkasse", self.e_kasse),
                            ("bg_name", self.e_bg_name),
                            ("bg_betriebsnummer", self.e_bg_betrnr),
                            ("bg_gefahrtarifstelle", self.e_bg_gts),
                            ("iban", self.e_iban),
                            ("bic", self.e_bic)):
            m[key] = widget.text().strip() if hasattr(widget, "text") \
                else widget.currentText()
        m["aktiv"] = self.cb_aktiv.isChecked()
        m["arbeitszeitmodell"] = self.az_modell.currentText()
        m["lohnart"] = self.lohnart.currentText()
        m["satz"] = self.e_satz.value()
        m["wochenstunden"] = self.e_wochenstunden.value()
        m["urlaubsanspruch"] = self.e_urlaub.value()
        m["steuerklasse"] = int(self.cb_stkl.currentText())
        m["kinderfreibetraege"] = self.e_kinder.value()
        m["kirchensteuer"] = self.cb_kirche.currentText()
        m["bundesland"] = self.cb_bundesland.currentText()
        m["elstam_freibetrag"] = self.cb_freibetrag.value()
        m["krankenkasse_zusatzbeitrag"] = self.e_kvz.value()
        m["pvz"] = 1 if self.cb_pvz.isChecked() else 0
        m["pva"] = self.e_pva.value()
        m["pvs"] = 1 if self.cb_sachsen.isChecked() else 0
        m["krv"] = 0 if self.cb_krv.isChecked() else 1
        if self.e_bg_satz.value() > 0:
            m["bg_beitragssatz_promille"] = self.e_bg_satz.value()
        m["notizen"] = self.e_notizen.toPlainText()
        return m

    def _ausgewaehlte_persnr(self):
        sel = self.ma_tree.selectedItems()
        return sel[0].data(0, Qt.UserRole) if sel else None

    @staticmethod
    def _foto_uebernehmen(dlg, persnr):
        """Foto-Entscheidung des Dialogs persistieren."""
        if dlg._foto_geloescht:
            _daten.foto_loeschen(persnr)
        elif dlg._foto_temp:
            _daten.foto_speichern(persnr, dlg._foto_temp)

    def _ma_laden(self, persnr):
        if getattr(self,"_server_master",False):return next((r for r in self._personal_binding.rows if r["id"]==persnr and self._personal_binding.active()),None)
        return next((x for x in load_mitarbeiter()
                     if x.get("persnr") == persnr), None)

    def _konto_nach_speichern(self, dlg, persnr):
        """Im Mitarbeiter-Dialog gewähltes Software-Konto zuordnen.
        Erst NACH dem Speichern aufrufen (Spiegel braucht den
        persistierten Mitarbeiter). Leere Wahl löst die Zuordnung."""
        login = getattr(dlg, "konto_wahl", "")
        alt = _auth.login_fuer_mitarbeiter(persnr)
        if (login or "") == (alt or ""):
            return
        _auth.zuordnung_setzen(login, persnr)
        _daten.audit("mitarbeiter",
                     f"Konto '{login or '—'}' zugeordnet",
                     {"persnr": persnr})

    def _ma_neu(self):
        if getattr(self,"_server_master",False):return self._personal_binding.create()
        """Neuen Mitarbeiter atomar anlegen, ohne die Mitarbeiterliste zu ersetzen."""
        dlg = MitarbeiterFormDialog(self, None)
        aktiv = self._aktives_unternehmen()
        if aktiv and hasattr(dlg, "e_unternehmen"):
            idx = dlg.e_unternehmen.findData(aktiv)
            if idx >= 0:
                dlg.e_unternehmen.setCurrentIndex(idx)
        if dlg.exec() != QDialog.Accepted:
            return
        try:
            m = PersonalService(session=getattr(self.app, "session", None)).speichern(self._mitarbeiter_unternehmen_fixieren(dlg.ergebnis()), nummer_automatisch=True)
        except (ValueError, DatensatzKonflikt, RuntimeError) as exc:
            QMessageBox.warning(self, "Mitarbeiter", f"Speichern fehlgeschlagen: {exc}")
            return
        self._foto_uebernehmen(dlg, m["persnr"])
        if getattr(dlg, "konto_wahl", None):
            self._konto_nach_speichern(dlg, m["persnr"])
        self.refresh()

    def _ma_bearbeiten(self):
        if getattr(self,"_server_master",False):return self._personal_binding.open_detail()
        """Mitarbeiter nach Bearbeitung konfliktgesichert aktualisieren."""
        persnr = self._ausgewaehlte_persnr()
        if not persnr:
            return
        service = PersonalService(session=getattr(self.app, "session", None))
        original, version = service.repository.hole(persnr)
        if not original:
            QMessageBox.warning(self, "Mitarbeiter", "Mitarbeiter existiert nicht mehr.")
            return
        dlg = MitarbeiterFormDialog(self, _daten.normalisiere_mitarbeiter(dict(original)))
        if dlg.exec() != QDialog.Accepted:
            return
        try:
            m = service.speichern(self._mitarbeiter_unternehmen_fixieren(dlg.ergebnis()), original_persnr=persnr,
                                  erwartet=version)
        except (ValueError, DatensatzKonflikt, RuntimeError) as exc:
            QMessageBox.warning(self, "Mitarbeiter", f"Speichern fehlgeschlagen: {exc}")
            self.refresh()
            return
        self._foto_uebernehmen(dlg, m["persnr"])
        # Konto-Zuordnung (ggf. auch Pers.-Nr.-Wechsel: alte Nr. lösen,
        # neue setzen); Fakes ohne konto_wahl (Tests) => unverändert.
        if getattr(dlg, "konto_wahl", None) \
                or self._persnr_gewechselt(original, m):
            if original.get("persnr") != m["persnr"]:
                _auth.zuordnung_setzen("", original["persnr"])
            self._konto_nach_speichern(dlg, m["persnr"])
        self.refresh()

    @staticmethod
    def _persnr_gewechselt(original, m):
        return bool(original.get("persnr")) \
            and original.get("persnr") != m.get("persnr")

    def _save_ma(self):
        if getattr(self,"_server_master",False):return self._personal_binding.save_inline()
        """Kompat: Ribbon 'Speichern' = Bearbeiten-Dialog der Auswahl."""
        if not self.ma_tree.selectedItems():
            return QMessageBox.information(
                self, "Mitarbeiter", "Mitarbeiter in der Tabelle wählen.")
        self._ma_bearbeiten()

    def _delete_ma(self):
        if getattr(self,"_server_master",False):return False
        sel = self.ma_tree.selectedItems()
        if not sel:
            return
        persnr = sel[0].data(0, Qt.UserRole)
        service = PersonalService(session=getattr(self.app, "session", None))
        original, version = service.repository.hole(persnr)
        if original is None:
            QMessageBox.warning(self, "Mitarbeiter", "Mitarbeiter existiert nicht mehr.")
            self.refresh()
            return
        name = original.get("name", persnr)
        abhaengigkeiten = service.abhaengigkeiten(persnr)
        if any(abhaengigkeiten.values()):
            text = ", ".join(f"{k}: {v}" for k, v in abhaengigkeiten.items() if v)
            QMessageBox.warning(self, "Mitarbeiter",
                                f"Mitarbeiter hat abhängige Daten ({text}).\n"
                                "Löschen nicht möglich – bitte deaktivieren.")
            return
        if QMessageBox.question(self, "Mitarbeiter",
                                f"'{name}' ({persnr}) wirklich löschen?") != QMessageBox.Yes:
            return
        try:
            service.loeschen(persnr, erwartet=version)
        except (MitarbeiterHatAbhaengigkeiten, DatensatzKonflikt, ValueError,
                RuntimeError) as exc:
            QMessageBox.warning(self, "Mitarbeiter", str(exc))
            return
        self.refresh()

    def _del_ma(self):
        """Kompat: Ribbon 'Löschen' = Löschen der Tabellen-Auswahl."""
        if not self.ma_tree.selectedItems():
            return QMessageBox.information(
                self, "Mitarbeiter", "Mitarbeiter in der Tabelle wählen.")
        self._delete_ma()

    def _toggle_aktiv(self):
        if getattr(self,"_server_master",False):return self._personal_binding.toggle()
        sel = self.ma_tree.selectedItems()
        if not sel:
            return
        persnr = sel[0].data(0, Qt.UserRole)
        service = PersonalService(session=getattr(self.app, "session", None))
        original, version = service.repository.hole(persnr)
        if original is None:
            QMessageBox.warning(self, "Mitarbeiter", "Mitarbeiter existiert nicht mehr.")
            self.refresh()
            return
        try:
            service.aktiv_setzen(persnr, not original.get("aktiv", True),
                                erwartet=version)
        except (DatensatzKonflikt, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "Mitarbeiter", str(exc))
            self.refresh()
            return
        self.refresh()

    def _detail_dialog(self):
        if getattr(self,"_server_master",False):return self._personal_binding.open_detail()
        sel = self.ma_tree.selectedItems()
        if not sel:
            return
        persnr = sel[0].data(0, Qt.UserRole)
        m = next((x for x in load_mitarbeiter()
                  if x.get("persnr") == persnr), None)
        if not m:
            return
        m = _daten.normalisiere_mitarbeiter(dict(m))
        dlg = MitarbeiterDetailDialog(self, m)
        dlg.exec()

    # ============================================================= Zeit
    def _tick(self):
        self.lbl_clock.setText(datetime.now().strftime("%H:%M:%S"))
        try:
            self.lbl_portal_uhr.setText(
                datetime.now().strftime("%H:%M:%S"))
        except AttributeError:
            pass

    def _stempeln(self, art):
        persnr = self.zeit_ma.currentData() or ""
        if persnr and not self._nur_eigene_abteilung(persnr):
            return
        if not persnr:
            return QMessageBox.information(self, "Zeit", "Mitarbeiter wählen.")
        try:
            jetzt = datetime.now()
            PersonalBuchungsService().stempeln(
                persnr, art, datum=jetzt.date().isoformat(),
                zeit=jetzt.strftime("%H:%M"),
                name=self.zeit_ma.currentText())
        except ValueError as exc:
            return QMessageBox.warning(self, "Zeit", str(exc))
        self.refresh()

    def _manuelle_buchung(self):
        persnr = self.mz_ma.currentData() or ""
        if persnr and not self._nur_eigene_abteilung(persnr):
            return
        if not persnr:
            return QMessageBox.information(self, "Buchung",
                                           "Mitarbeiter wählen.")
        datum = self.mz_datum.text().strip()
        try:
            datetime.strptime(datum, "%Y-%m-%d")
        except ValueError:
            return QMessageBox.warning(self, "Buchung",
                                       "Datum als JJJJ-MM-TT angeben.")
        von = self.mz_von.text().strip()
        bis = self.mz_bis.text().strip()
        if not von:
            return QMessageBox.warning(self, "Buchung", "Von-Zeit angeben.")
        _abt.sichern_fuer_abteilungsleiter(self._session(), "zeiten", "anlegen",
            persnr, {"persnr": persnr, "datum": datum, "von": von, "bis": bis,
            "pause_min": self.mz_pause.value(),
            "typ": self.mz_typ.currentText()},
            beschreibung=f"Manuelle Buchung {datum} {von}–{bis or 'offen'}")
        self.refresh()

    def refresh_zeit(self):
        cur = self.zeit_filter_ma.currentData()
        typ = self.zeit_filter_typ.currentText()
        monat = self.zeit_filter_monat.text().strip()
        self.zeit_tree.clear()
        namen = {m.get("persnr"): m.get("name") or
                 f"{m.get('vorname', '')} {m.get('nachname', '')}".strip()
                 for m in load_mitarbeiter()}
        summe = 0.0
        erlaubt = self._personalnummern_sichtbar()
        for z in reversed(_daten.load_zeiten()[-500:]):
            if str(z.get('persnr')) not in erlaubt:
                continue
            z_typ = z.get("typ") or "arbeit"
            if cur and str(z.get("persnr")) != str(cur):
                continue
            if typ != "Alle Typen" and z_typ != typ:
                continue
            if monat and not str(z.get("datum", "")).startswith(monat):
                continue
            netto = _zeit.netto_stunden(z)
            offen = not z.get("bis")
            if z_typ == "arbeit" and not offen:
                summe += netto
            it = QTreeWidgetItem([
                namen.get(z["persnr"], z["persnr"]), z.get("datum", ""),
                z.get("von", ""), z.get("bis") or "—",
                f"{z.get('pause_min', 0)}",
                f"{netto:g}" if not offen else "läuft",
                z_typ, "OFFEN" if offen else ""])
            if offen:
                it.setForeground(7, QColor(GELB))
            it.setData(0, Qt.UserRole, z.get("id"))
            self.zeit_tree.addTopLevelItem(it)
        self.lbl_zeit_summe.setText(
            f"Netto-Arbeitszeit (Filter): {round(summe, 2):g} Std.")
        # ComboBoxen der Zeiterfassung füllen (Erhalt der Auswahl);
        # die Konto-Combos füllt _konto_combos_fuellen (in
        # refresh_mitarbeiter).
        for cb in (self.zeit_ma, self.mz_ma, self.zeit_filter_ma, self.ua_ma):
            prev = cb.currentData()
            cb.blockSignals(True)
            cb.clear()
            if cb is self.zeit_filter_ma:
                cb.addItem("Alle Mitarbeiter", "")
            for m in self._aktive():
                cb.addItem(m.get("name", m["persnr"]), m["persnr"])
            if prev:
                idx = cb.findData(prev)
                if idx >= 0:
                    cb.setCurrentIndex(idx)
            cb.blockSignals(False)

    def _zeit_gefilterte_id(self):
        sel = self.zeit_tree.selectedItems()
        return sel[0].data(0, Qt.UserRole) if sel else None

    def _zeit_bearbeiten(self, *_):
        eid = self._zeit_gefilterte_id()
        if not eid:
            return
        z = next((x for x in _daten.load_zeiten() if x.get("id") == eid), None)
        if not z:
            return
        if not self._nur_eigene_abteilung(z.get('persnr')):
            return
        service = PersonalBuchungsService()
        original = service.fingerprint(z)
        dlg = ZeitBuchungDialog(self, z)
        if dlg.exec() and dlg.ergebnis:
            try:
                _abt.sichern_fuer_abteilungsleiter(self._session(),
                    "zeiten", "aendern", z['persnr'], eid,
                    dlg.ergebnis, erwartet=original,
                                beschreibung=f"Buchung bearbeitet {z.get('datum')}")
            except (ValueError, DatensatzKonflikt) as exc:
                return QMessageBox.warning(self, "Zeitbuchung", str(exc))
            self.refresh()

    def _zeit_loeschen(self):
        eid = self._zeit_gefilterte_id()
        if not eid:
            return
        z = next((x for x in _daten.load_zeiten() if x.get("id") == eid), None)
        if not z:
            return
        if not self._nur_eigene_abteilung(z.get('persnr')):
            return
        if QMessageBox.question(self, "Buchung löschen",
                                f"Buchung {z.get('datum')} "
                                f"{z.get('von')}–{z.get('bis') or 'offen'} "
                                "löschen?") == QMessageBox.Yes:
            try:
                _abt.sichern_fuer_abteilungsleiter(self._session(),
                    "zeiten", "loeschen", z['persnr'], eid,
                    erwartet=PersonalBuchungsService.fingerprint(z),
                    beschreibung=f"Buchung gelöscht {z.get('datum')}")
            except DatensatzKonflikt as exc:
                return QMessageBox.warning(self, "Zeitbuchung", str(exc))
            self.refresh()

    def _antrag_neu(self):
        self._ua_edit_id = None
        self._ua_original = None
        self.ua_ma.setEnabled(True)
        self.ua_von.setText("")
        self.ua_bis.setText("")
        self.ua_bemerkung.clear()
        self.ua_halb.setChecked(False)
        self.b_ua_speichern.setText("Antrag einreichen")
        self.b_ua_speichern.setEnabled(True)
        with QSignalBlocker(self.antrag_tree):
            self.antrag_tree.clearSelection()

    def _antrag_details(self):
        sel = self.antrag_tree.selectedItems()
        if not sel:
            return
        original = next((a for a in _daten.load_antraege() if a.get("id") == sel[0].data(0, Qt.UserRole)), None)
        if not original or not self._sichtbarer_mitarbeiter(original.get("persnr")):
            return
        self._ua_edit_id = original["id"]
        self._ua_original = dict(original)
        self.ua_ma.setCurrentIndex(self.ua_ma.findData(original["persnr"]))
        self.ua_ma.setEnabled(False)
        self.ua_typ.setCurrentText(original.get("typ", "urlaub"))
        self.ua_von.setText(original.get("von", ""))
        self.ua_bis.setText(original.get("bis", ""))
        self.ua_halb.setChecked(original.get("halbe_tage", False))
        self.ua_bemerkung.setPlainText(original.get("bemerkung", ""))
        self.b_ua_speichern.setText("Änderungen speichern")
        self.b_ua_speichern.setEnabled(original.get("status") == "beantragt")

    def _antrag_stellen(self):
        persnr = self.ua_ma.currentData() or ""
        if not persnr:
            return QMessageBox.information(self, "Antrag", "Mitarbeiter wählen.")
        if not self._nur_eigene_abteilung(persnr):
            return
        try:
            von, bis = date.fromisoformat(self.ua_von.text()), date.fromisoformat(self.ua_bis.text())
            if bis < von:
                raise ValueError("Das Enddatum liegt vor dem Startdatum.")
            werte = {"persnr": persnr, "typ": self.ua_typ.currentText(), "von": von.isoformat(),
                     "bis": bis.isoformat(), "halbe_tage": self.ua_halb.isChecked(),
                     "bemerkung": self.ua_bemerkung.toPlainText().strip()}
            if self._ua_edit_id:
                if (self._ua_original or {}).get("status") != "beantragt":
                    raise ValueError("Nur offene Anträge bearbeiten; für neue Abwesenheiten einen neuen Antrag beginnen.")
                _abt.sichern_fuer_abteilungsleiter(self._session(), "urlaubsantraege", "aendern", persnr,
                    self._ua_edit_id, werte, erwartet=PersonalBuchungsService.fingerprint(self._ua_original))
            else:
                _abt.sichern_fuer_abteilungsleiter(self._session(), "urlaubsantraege", "anlegen", persnr,
                    {**werte, "status": "beantragt", "erstellt": datetime.now().isoformat(timespec="seconds")})
        except (ValueError, PermissionError, DatensatzKonflikt) as exc:
            return QMessageBox.warning(self, "Antrag", str(exc))
        self._antrag_neu()
        self.refresh()

    def _antrag_status(self, status):
        sel = self.antrag_tree.selectedItems()
        if not sel:
            return
        aid = sel[0].data(0, Qt.UserRole)
        original = next((a for a in _daten.load_antraege()
                         if str(a.get('id')) == str(aid)), None)
        if not original or not self._nur_eigene_abteilung(original.get('persnr')):
            return
        try:
            _abt.sichern_fuer_abteilungsleiter(self._session(),
                "urlaubsantraege", "aendern", original['persnr'], aid,
                {"status": status}, beschreibung=f"Antrag: {status}")
        except DatensatzKonflikt as exc:
            return QMessageBox.warning(self, "Urlaub", str(exc))
        self.refresh()

    def refresh_urlaub(self):
        block = QSignalBlocker(self.antrag_tree)
        self.antrag_tree.clear()
        jahr = self.urlaub_jahr.value()
        namen = {m.get("persnr"): m.get("name") or
                 f"{m.get('vorname', '')} {m.get('nachname', '')}".strip()
                 for m in load_mitarbeiter()}
        for a in _daten.load_antraege():
            if not self._sichtbarer_mitarbeiter(a.get('persnr')):
                continue
            if str(a.get("von", ""))[:4] != str(jahr) and \
                    str(a.get("bis", ""))[:4] != str(jahr):
                continue
            tage = _urlaub.antrag_tage(a)
            it = QTreeWidgetItem([
                namen.get(a.get("persnr"), a.get("persnr", "")),
                a.get("typ", ""), a.get("von", ""), a.get("bis", ""),
                f"{tage:g}", a.get("status", ""), a.get("bemerkung", "")])
            it.setData(0, Qt.UserRole, a.get("id"))
            farbe = {"genehmigt": GRUEN, "abgelehnt": ROT,
                     "beantragt": GELB}.get(a.get("status"))
            if farbe:
                it.setForeground(5, QColor(farbe))
            self.antrag_tree.addTopLevelItem(it)
        self.saldo_tree.clear()
        antraege = _daten.load_antraege()
        for m in load_mitarbeiter():
            n = _daten.normalisiere_mitarbeiter(dict(m))
            if not self._sichtbarer_mitarbeiter(n.get('persnr')):
                continue
            if not n.get("aktiv", True):
                continue
            sal = _urlaub.urlaubssaldo(jahr, n, antraege)
            it = QTreeWidgetItem([
                n.get("name", n["persnr"]), f"{sal['anspruch']:g}",
                f"{sal['uebertrag']:g}", f"{sal['genommen']:g}",
                f"{sal['beantragt']:g}", f"{sal['rest']:g}"])
            it.setData(0, Qt.UserRole, n["persnr"])
            if sal["rest"] < 0:
                it.setForeground(5, QColor(ROT))
            self.saldo_tree.addTopLevelItem(it)

    def refresh_kalender(self):
        self.kal_tree.clear()
        jahr = self.kal_jahr.value()
        monat = self.kal_monat.value()
        praefix = f"{jahr:04d}-{monat:02d}"
        antraege = [a for a in _daten.load_antraege()
                    if self._sichtbarer_mitarbeiter(a.get('persnr'))
                    and (str(a.get("von", "")).startswith(praefix)
                    or str(a.get("bis", "")).startswith(praefix))]
        if not antraege:
            return
        namen = {m.get("persnr"): m.get("name") or
                 f"{m.get('vorname', '')} {m.get('nachname', '')}".strip()
                 for m in load_mitarbeiter()}
        tage_im_monat = (date(jahr + monat // 12, monat % 12 + 1, 1)
                         - date(jahr, monat, 1)).days
        for persnr in sorted({a.get("persnr") for a in antraege}):
            row = [namen.get(persnr, persnr)] + [""] * 7
            for a in antraege:
                if a.get("persnr") != persnr:
                    continue
                d = date(*map(int, a["von"].split("-")))
                ende = date(*map(int, a["bis"].split("-")))
                while d <= ende:
                    if d.year == jahr and d.month == monat:
                        spalte = d.weekday()
                        if spalte < 7:
                            k = {"urlaub": "U", "krank": "K",
                                 "ueberstundenabbau": "A",
                                 "unbezahlt": "u", "sonstige": "s"}.get(
                                a.get("typ"), "?")
                            row[1 + spalte] = row[1 + spalte] + k
                    d += timedelta(days=1)
            self.kal_tree.addTopLevelItem(QTreeWidgetItem(row))

    # ============================================================= Plan
    def _plan_verschieben(self, wochen):
        try:
            montag = date.fromisocalendar(self.plan_jahr.value(),
                                           self.plan_kw.value(), 1)
        except ValueError:
            montag = date.today() - timedelta(days=date.today().weekday())
        ziel = montag + timedelta(weeks=wochen)
        self.plan_kalender.setDate(ziel)

    def _plan_prev(self):
        self._plan_verschieben(-1)

    def _plan_next(self):
        self._plan_verschieben(1)

    def _plan_aktuell(self):
        self.plan_kalender.setDate(date.today())

    def _plan_woche_kopieren(self):
        if not _abt.vollzugriff(self._session()):
            return QMessageBox.warning(self, 'Dienstplan',
                 'Die ganze Woche kopieren darf nur die Personalverwaltung. '
                 'Abteilungsleitende bearbeiten die eigenen Schichten einzeln.')
        dlg = WocheKopierenDialog(self, self.plan_jahr.value(),
                                  self.plan_kw.value())
        if not dlg.exec() or not dlg.ergebnis:
            return
        e = dlg.ergebnis
        try:
            anzahl = PersonalBuchungsService().woche_kopieren(
                e["quell_jahr"], e["quell_kw"], e["ziel_jahr"], e["ziel_kw"])
        except (ValueError, DatensatzKonflikt) as exc:
            return QMessageBox.warning(self, "Dienstplan", str(exc))
        if not anzahl:
            return QMessageBox.information(self, "Dienstplan",
                                           "Quellwoche hat keine Schichten.")
        self.plan_jahr.setValue(e["ziel_jahr"])
        self.plan_kw.setValue(e["ziel_kw"])
        self.refresh()

    def refresh_plan(self):
        self.plan_tree.clear()
        jahr, kw = self.plan_jahr.value(), self.plan_kw.value()
        try:
            date.fromisocalendar(jahr, kw, 1)
        except ValueError:
            # KW 53 existiert nicht in jedem ISO-Kalenderjahr.
            self.plan_kw.setValue(52)
            return
        schichten = _daten.load_schichten()
        alle_aktive = self._aktive()
        abteilungen = sorted({str(m.get("abteilung") or "").strip()
                              for m in alle_aktive if str(m.get("abteilung") or "").strip()})
        auswahl = self.plan_abteilung.currentText()
        self.plan_abteilung.blockSignals(True)
        self.plan_abteilung.clear()
        self.plan_abteilung.addItem("Alle Abteilungen")
        self.plan_abteilung.addItems(abteilungen)
        if auswahl in abteilungen:
            self.plan_abteilung.setCurrentText(auswahl)
        self.plan_abteilung.blockSignals(False)
        aktive = [m for m in alle_aktive if auswahl not in abteilungen
                  or str(m.get("abteilung") or "").strip() == auswahl]
        raster = _plan.woche_planen(
            schichten, [m["persnr"] for m in aktive], jahr, kw)
        tage = _plan.kw_tage(jahr, kw)
        self.plan_tree.setHeaderLabels(
            ["Mitarbeiter"] + [f"{n} {d:%d.%m.}" for n, d in zip(
                ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"), tage)] + ["Geplant", "Ist", "Soll"])
        # Das Kalenderfeld folgt auch Änderungen direkt an Jahr/KW.
        montag = tage[0]
        self.plan_kalender.blockSignals(True)
        self.plan_kalender.setDate(montag)
        self.plan_kalender.blockSignals(False)
        feiertage = _ft.feiertage(jahr)
        # Genehmigte Wünsche dieser Woche je (persnr, wochentag) sammeln
        # -> Kennzeichnung im Raster ('★ 09:00–14:00').
        wunsch_map = {}
        for w in _daten.load_plan_wuensche():
            if w.get("status") != _W_GENEHMIGT:
                continue
            if int(w.get("jahr", 0)) != jahr or int(w.get("kw", 0)) != kw:
                continue
            key = (str(w.get("persnr")), int(w.get("wochentag", -1)))
            wunsch_map.setdefault(key, []).append(w)
        zeiten_kw = [z for z in _daten.load_zeiten() if tage[0].isoformat() <= str(z.get("datum", "")) <= tage[-1].isoformat() and z.get("typ", "arbeit") == "arbeit"]
        for m in aktive:
            zeile = [f"{m.get('name', m['persnr'])}"]
            for i, zelle in enumerate(raster[m["persnr"]]):
                s = zelle["schicht"]
                if s:
                    txt = f"{s.get('von', '')}–{s.get('bis', '')}"
                elif zelle["feiertag"]:
                    ft_name = next((f["name"] for f in feiertage
                                    if f["datum"] == zelle["datum"]), "Feiertag")
                    txt = f"{ft_name[:12]}"
                else:
                    txt = "· frei"
                wishes = wunsch_map.get((str(m["persnr"]), i), [])
                if wishes:
                    stueck = " | ".join(
                        f"★ {w.get('von', '')}–{w.get('bis', '')}".strip()
                        for w in wishes)
                    txt = f"{txt} {stueck}".strip()
                zeile.append(txt)
            geplant = _plan.woche_stunden(schichten, m["persnr"], jahr, kw)
            ist = sum(_zeit.netto_stunden(z) for z in zeiten_kw if str(z.get("persnr")) == str(m["persnr"]))
            ft = {f["datum"] for kalenderjahr in {d.year for d in tage}
                  for f in _ft.feiertage(kalenderjahr, m.get("bundesland") or "Nordrhein-Westfalen")}
            soll = sum(_zeit.sollstunden_pro_tag(m.get("wochenstunden", 40)) for d in tage if d.weekday() < 5 and d.isoformat() not in ft)
            zeile.extend((f"{geplant:.1f} h", f"{ist:.1f} h", f"{soll:.1f} h"))
            it = QTreeWidgetItem(zeile)
            it.setToolTip(8, "Geplante Nettoarbeitszeit dieser Woche")
            it.setToolTip(9, "Erfasste Nettoarbeitszeit dieser Woche")
            it.setToolTip(10, "Vertragliches Wochensoll unter Berücksichtigung von Feiertagen")
            it.setData(0, Qt.UserRole, m["persnr"])
            for col, zelle in enumerate(raster[m["persnr"]], 1):
                it.setToolTip(col, f"{tage[col-1]:%d.%m.%Y} · {m.get('name', m['persnr'])}\n"
                              "Zum Bearbeiten doppelklicken.")
                if col >= 6:
                    it.setBackground(col, QColor("#2c2a30"))
                if zelle["schicht"]:
                    it.setForeground(col, QColor(GRUEN))
            self.plan_tree.addTopLevelItem(it)
        schichtzahl = sum(1 for m in aktive for z in raster[m["persnr"]]
                           if z["schicht"])
        self.lbl_plan_summe.setText(
            f"KW {kw}/{jahr}  ·  {tage[0]:%d.%m.} – {tage[-1]:%d.%m.%Y}  ·  "
            f"{len(aktive)} Mitarbeiter  ·  {schichtzahl} Schichten")
        self.refresh_plan_wuensche()

    def _plan_schicht_dialog(self, item, spalte):
        if not 1 <= spalte <= 7:
            return
        persnr = item.data(0, Qt.UserRole)
        jahr, kw, wt = self.plan_jahr.value(), self.plan_kw.value(), spalte - 1
        if not self._nur_eigene_abteilung(persnr):
            return
        schichten = _daten.load_schichten()
        s = next((x for x in schichten
                  if str(x.get("persnr")) == str(persnr)
                  and int(x.get("jahr", 0)) == jahr
                  and int(x.get("kw", 0)) == kw
                  and int(x.get("wochentag", -1)) == wt), None)
        dlg = SchichtDialog(self, s, jahr, kw, wt)
        if not dlg.exec():
            return
        try:
            _abt.sichern_fuer_abteilungsleiter(self._session(),
                "dienstplan", "schicht_setzen", persnr,
                persnr, jahr, kw, wt, dlg.ergebnis)
        except (ValueError, DatensatzKonflikt) as exc:
            return QMessageBox.warning(self, "Dienstplan", str(exc))
        self.refresh()

    def _plan_wunsch_gefilterte(self):
        """Nur Wünsche, die der aktuelle Wochen-/Statusfilter zeigt
        (Grundlage für Buttons)."""
        alle = self.plan_wunsch_tree.selectedItems()
        return alle

    def refresh_plan_wuensche(self):
        """Wunschliste im Dienstplan-Tab füllen (Filter: KW + Status).
        Zeigt nur aktive Mitarbeiter (Verwaltungssicht)."""
        self.plan_wunsch_tree.clear()
        nur_kw = self.cb_wunsch_woche.isChecked()
        jahr, kw = self.plan_jahr.value(), self.plan_kw.value()
        status = self.cb_wunsch_status.currentText()
        namen = {m.get("persnr"): m.get("name")
                 or f"{m.get('vorname', '')} {m.get('nachname', '')}".strip()
                 for m in load_mitarbeiter()}
        for w in _daten.load_plan_wuensche():
            if not self._sichtbarer_mitarbeiter(w.get("persnr")):
                continue
            if nur_kw and (int(w.get("jahr", 0)) != jahr
                           or int(w.get("kw", 0)) != kw):
                continue
            if status != "Alle" and w.get("status") != status:
                continue
            wt = int(w.get("wochentag", 0))
            tag = _W_TAGE[wt] if 0 <= wt < len(_W_TAGE) else str(wt)
            it = QTreeWidgetItem([
                namen.get(w.get("persnr"), w.get("persnr", "")),
                f"{w.get('kw', 0)}/{w.get('jahr', 0)}", tag,
                w.get("von", ""), w.get("bis", ""),
                w.get("notiz", ""), w.get("status", "")])
            it.setData(0, Qt.UserRole, w.get("id"))
            farbe = {_W_GENEHMIGT: GRUEN, _W_ABGELEHNT: ROT,
                     _W_BEANTRAGT: GELB}.get(w.get("status"))
            if farbe:
                it.setForeground(6, QColor(farbe))
            self.plan_wunsch_tree.addTopLevelItem(it)

    def _plan_wunsch_id(self):
        sel = self.plan_wunsch_tree.selectedItems()
        return sel[0].data(0, Qt.UserRole) if sel else None

    def _plan_wunsch_status(self, status):
        wid = self._plan_wunsch_id()
        if not wid:
            return QMessageBox.information(self, "Dienstplan",
                                           "Wunsch in der Liste wählen.")
        original = next((w for w in _daten.load_plan_wuensche()
                         if str(w.get("id")) == str(wid)), None)
        if not original or not self._nur_eigene_abteilung(original.get("persnr")):
            return
        try:
            PersonalBuchungsService().wunsch_status(wid, status)
        except (ValueError, DatensatzKonflikt) as exc:
            return QMessageBox.warning(self, "Dienstplan", str(exc))
        self.refresh()

    def _plan_wunsch_loeschen(self):
        wid = self._plan_wunsch_id()
        if not wid:
            return QMessageBox.information(self, "Dienstplan",
                                           "Wunsch in der Liste wählen.")
        original = next((w for w in _daten.load_plan_wuensche()
                         if str(w.get("id")) == str(wid)), None)
        if not original or not self._nur_eigene_abteilung(original.get("persnr")):
            return
        if QMessageBox.question(self, "Dienstplan", "Wunsch löschen?") == QMessageBox.Yes:
            try:
                PersonalBuchungsService().loeschen("plan_wuensche", wid,
                                                  beschreibung="Wunsch gelöscht")
            except DatensatzKonflikt as exc:
                return QMessageBox.warning(self, "Dienstplan", str(exc))
            self.refresh()

    def _lauf_id(self):
        return f"{self.lohn_jahr.value()}-{self.lohn_monat.value():02d}"

    def _aktuelle_lauf(self):
        return _daten.lauf_fuer_monat(self.lohn_jahr.value(),
                                      self.lohn_monat.value())

    def _lauf_berechnen(self):
        vorhanden = self._aktuelle_lauf()
        if vorhanden and vorhanden.get("status") == _lauf.STATUS_FREIGEGEBEN:
            return QMessageBox.warning(self, "Abrechnung", "Freigegebener Lauf kann nicht neu berechnet werden.")
        if vorhanden and vorhanden.get("status") == _lauf.STATUS_ABGESCHLOSSEN:
            antwort = QMessageBox.question(
                self, "Abrechnung",
                "Monat ist abgeschlossen. Korrektur-Lauf erstellen?")
            if antwort != QMessageBox.Yes:
                return
            neu = _lauf.korrigiere_lauf(vorhanden, load_mitarbeiter(),
                                        _daten.load_zeiten(),
                                        _param.parameter_fuer(self.lohn_jahr.value()))
            neu["id"] = f"{self._lauf_id()}-K{datetime.now().strftime('%H%M%S')}"
            _daten.lauf_speichern(neu)
        else:
            p = _param.parameter_fuer(self.lohn_jahr.value())
            jahr, monat = self.lohn_jahr.value(), self.lohn_monat.value()
            feiertage = [f["datum"] for f in _ft.feiertage(jahr)]
            l = _lauf.berechne_lauf(load_mitarbeiter(), _daten.load_zeiten(),
                                    jahr, monat, p, feiertage=feiertage,
                                    vorhandene=dict(vorhanden) if vorhanden else None)
            _daten.lauf_speichern(l)
        _daten.audit("lohn", f"Lauf {self._lauf_id()} berechnet")
        self.refresh()

    def _lauf_status(self, neu):
        l = self._aktuelle_lauf()
        if not l:
            return QMessageBox.information(self, "Abrechnung",
                                           "Zuerst berechnen.")
        if neu == _lauf.STATUS_FREIGEGEBEN:
            pl = _lauf.plausibilitaetspruefung(
                l, load_mitarbeiter(), _daten.load_zeiten(),
                _param.parameter_fuer(self.lohn_jahr.value()),
                _daten.load_antraege())
            if not pl["ok"]:
                return QMessageBox.warning(
                    self, "Plausibilitätsprüfung",
                    "Fehler gefunden – Freigabe blockiert:\n"
                    + "\n".join(pl["fehler"][:10]))
        try:
            _lauf.status_wechseln(l, neu)
        except _lauf.StatusFehler as exc:
            return QMessageBox.warning(self, "Abrechnung", str(exc))
        if neu == _lauf.STATUS_ABGESCHLOSSEN:
            jahreswerte = _lauf.jahresabschluss_vorbereiten(
                self.lohn_jahr.value(),
                [r for r in _daten.load_laeufe() if r.get("id") != l.get("id")] + [l],
                load_mitarbeiter(), _daten.load_antraege())
            l["jahresabschluss"] = jahreswerte
        try:
            _daten.lauf_speichern(l)
        except _lauf.StatusFehler as exc:
            return QMessageBox.warning(self, "Abrechnung", str(exc))
        _daten.audit("lohn", f"Lauf {self._lauf_id()}: Status {neu}")
        self.refresh()

    def _lauf_plausi(self):
        l = self._aktuelle_lauf()
        if not l:
            return QMessageBox.information(self, "Abrechnung",
                                           "Zuerst berechnen.")
        pl = _lauf.plausibilitaetspruefung(
            l, load_mitarbeiter(), _daten.load_zeiten(),
            _param.parameter_fuer(self.lohn_jahr.value()),
            _daten.load_antraege())
        text = ("Keine Fehler." if pl["ok"] else
                "FEHLER (blockieren Freigabe):\n" + "\n".join(pl["fehler"]))
        if pl["warnungen"]:
            text += "\n\nWarnungen:\n" + "\n".join(pl["warnungen"])
        QMessageBox.information(self, "Plausibilitätsprüfung", text)

    def refresh_lohn(self):
        l = self._aktuelle_lauf()
        self.lohn_tree.clear()
        self.lbl_lauf_status.setText(
            f"Lauf {self._lauf_id()}: {l.get('status', 'nicht vorhanden')}"
            if l else f"Lauf {self._lauf_id()}: nicht vorhanden")
        if not l:
            return
        for a in l.get("abrechnungen", []):
            st, sv = a.get("steuer", {}), a.get("sv", {})
            it = QTreeWidgetItem([
                a.get("name", a.get("persnr")), f"{a['ist_stunden']:g}",
                f"{a['soll_stunden']:g}", f"{a['brutto']:.2f}",
                f"{float(st.get('lohnsteuer', 0)):.2f}",
                f"{float(st.get('soli', 0)):.2f}",
                f"{float(sv.get('sv_an', 0)):.2f}", f"{a['netto']:.2f}",
                f"{a['ag_kosten']:.2f}", a.get("_differenz", "")])
            it.setData(0, Qt.UserRole, a.get("persnr"))
            self.lohn_tree.addTopLevelItem(it)

    def _lauf_pdf(self, fn):
        l = self._aktuelle_lauf()
        if not l:
            return QMessageBox.information(self, "Abrechnung",
                                           "Zuerst berechnen.")
        try:
            pfad = fn(l)
            self.app._open_file(pfad)
        except Exception as exc:                 # reportlab fehlt o. ä.
            QMessageBox.warning(self, "Dokument", f"Fehler: {exc}")

    def _abrechnung_pdf(self):
        sel = self.lohn_tree.selectedItems()
        if not sel:
            return
        l = self._aktuelle_lauf()
        persnr = sel[0].data(0, Qt.UserRole)
        a = next((x for x in l.get("abrechnungen", [])
                  if x.get("persnr") == persnr), None)
        if not a:
            return
        m = next((x for x in load_mitarbeiter()
                  if x.get("persnr") == persnr), {}) or {}
        try:
            pfad = _dok.datev_abrechnung_pdf(
                dict(a), m, self._jahr_params(), self._firma(), l)
            self.app._open_file(pfad)
        except Exception as exc:
            QMessageBox.warning(self, "Dokument", f"Fehler: {exc}")

    def _jahr_params(self):
        return _param.parameter_fuer(self.lohn_jahr.value())

    def _firma(self):
        profile = self._firmenprofile()
        aktiv = self._aktives_unternehmen()
        if aktiv and aktiv in profile:
            return profile.get(aktiv) or {}
        return next(iter(profile.values()), {}) if profile else {}

    def _abrechnung_detail(self, item, spalte):
        self._abrechnung_pdf()

    def _lauf_sepa(self):
        l = self._aktuelle_lauf()
        if not l:
            return QMessageBox.information(self, "Abrechnung",
                                           "Zuerst berechnen.")
        try:
            pfad = _dok.sepa_ueberweisungsliste_csv(l)
            self.app._open_file(os.path.dirname(pfad))
        except Exception as exc:
            QMessageBox.warning(self, "Export", f"Fehler: {exc}")

    def _lauf_ordner(self):
        d = os.path.join(_S.data_dir(), "lohn",
                         f"{self.lohn_jahr.value()}-{self.lohn_monat.value():02d}")
        os.makedirs(d, exist_ok=True)
        self.app._open_file(d)

    # ============================================================= Meldungen
    def refresh_meldungen(self):
        self.meld_tree.clear()
        namen = {m.get("persnr"): m.get("name") or
                 f"{m.get('vorname', '')} {m.get('nachname', '')}".strip()
                 for m in load_mitarbeiter()}
        for ds in _mw.meldungen_laden():
            it = QTreeWidgetItem([
                namen.get(ds.get("persnr"), ds.get("persnr", "")),
                ds.get("typ", ""), ds.get("meldegrund", ""),
                ds.get("sv_nr", ""), ds.get("krankenkasse", ""),
                ds.get("status", ""), ds.get("erstellt", "")])
            it.setData(0, Qt.UserRole, ds.get("id"))
            self.meld_tree.addTopLevelItem(it)

    def _meldungen_anmeldungen(self):
        fehlen = _mw.anmeldebedarf_pruefen(load_mitarbeiter(),
                                           _mw.meldungen_laden())
        if not fehlen:
            return QMessageBox.information(self, "Meldungen",
                                           "Keine fehlenden Anmeldungen.")
        meldungen = _mw.meldungen_laden()
        neu = 0
        for m in fehlen:
            ds = _mw.datensatz_erstellen("anmeldung", m,
                                         beginn=m.get("eintritt") or
                                         date.today().isoformat())
            meldungen.append(ds)
            neu += 1
        _mw.meldungen_speichern(meldungen)
        _daten.audit("meldewesen", f"{neu} Anmeldungen erzeugt")
        self.refresh()

    def _meldungen_jahr(self):
        jahr = self.lohn_jahr.value()
        meldungen = _mw.meldungen_laden()
        neu = 0
        for m in self._aktive():
            ds = _mw.datensatz_erstellen("jahresmeldung", m, jahr=jahr)
            meldungen.append(ds)
            neu += 1
        _mw.meldungen_speichern(meldungen)
        _daten.audit("meldewesen", f"{neu} Jahresmeldungen {jahr} erzeugt")
        self.refresh()

    def _meldungen_export(self):
        meldungen = _mw.meldungen_laden()
        if not meldungen:
            return QMessageBox.information(self, "Meldungen",
                                           "Keine Meldungen vorhanden.")
        fehlerliste = []
        for ds in meldungen:
            f = _mw.validiere_datensatz(ds)
            if f:
                fehlerliste.append(f"{ds.get('persnr')}: {f}")
        if fehlerliste:
            antwort = QMessageBox.question(
                self, "Validierung",
                "Ungültige Datensätze:\n" + "\n".join(fehlerliste[:8])
                + "\n\nTrotzdem exportieren?")
            if antwort != QMessageBox.Yes:
                return
        pfad = _mw.export_csv(meldungen, jahr=self.lohn_jahr.value())
        _daten.audit("meldewesen", f"DEÜV-Export ({len(meldungen)} Sätze)")
        self.app._open_file(os.path.dirname(pfad))

    def _elstam_import(self):
        pfad, _ = QFileDialog.getOpenFileName(
            self, "ELStAM-Rückmeldung (CSV)", "", "CSV (*.csv)")
        if not pfad:
            return
        n, fehler = _mw.elstam_rueckmeldung_importieren(pfad)
        text = f"{n} Mitarbeiter aktualisiert."
        if fehler:
            text += "\n\nFehler:\n" + "\n".join(fehler[:8])
        QMessageBox.information(self, "ELStAM-Import", text)
        _daten.audit("meldewesen", f"ELStAM-Import: {n} aktualisiert")
        self.refresh()

    # ============================================================= Settings
    def _param_anzeigen(self):
        jahr = self.param_jahr.value()
        p = _param.parameter_fuer(jahr)
        self.param_tree.clear()

        def add(schluessel, wert):
            it = QTreeWidgetItem([schluessel, str(wert),
                                  _param.quelle(p, schluessel)])
            self.param_tree.addTopLevelItem(it)

        for k in ("bbg.kv_pv_monat", "bbg.kv_pv_jahr", "bbg.rv_av_monat",
                  "bbg.rv_av_jahr", "beitragssaetze.kv_allgemein",
                  "beitragssaetze.kv_zusatz_durchschnitt",
                  "beitragssaetze.rv_gesamt", "beitragssaetze.av_gesamt",
                  "beitragssaetze.pv_grundsatz_an",
                  "beitragssaetze.pv_zuschlag_kinderlose",
                  "minijob.grenze_monat", "minijob.pauschal.kv",
                  "minijob.pauschal.rv", "minijob.pauschal.umlage_u1",
                  "minijob.pauschal.umlage_u2",
                  "minijob.pauschal.insolvenzgeldumlage",
                  "midijob.untergrenze", "midijob.obergrenze",
                  "midijob.faktor_f", "midijob.gsvbs_prozent",
                  "umlagen.u1.satz_standard", "umlagen.u2.satz",
                  "umlagen.ugl.satz", "pap.grundfreibetrag",
                  "pap.solzfrei_grundtarif", "pap.w1stkl5",
                  "pap.w2stkl5", "pap.w3stkl5"):
            add(k, _param.wert(p, k, "—"))
        meta = p.get("_meta", {})
        self.lbl_param_quelle.setText(
            "Quellen: " + " | ".join(meta.get("quellen", []))[:300]
            + ("  [NUTZER-OVERRIDE AKTIV]" if meta.get("override") else ""))

    def _param_override(self):
        jahr = self.param_jahr.value()
        p = _param.parameter_fuer(jahr)
        pfad, _ = QFileDialog.getSaveFileName(
            self, "Parameterdatei speichern (Override)",
            os.path.join(_S.data_dir(), "payroll", f"{jahr}.json"),
            "JSON (*.json)")
        if not pfad:
            return
        os.makedirs(os.path.dirname(pfad), exist_ok=True)
        import json
        with open(pfad, "w", encoding="utf-8") as f:
            json.dump(p, f, ensure_ascii=False, indent=2)
        QMessageBox.information(
            self, "Parameter",
            f"Datei gespeichert:\n{pfad}\n\nAls Override wirksam nach "
            f"Neustart (Datei nach {os.path.join(_S.data_dir(), 'payroll')} "
            "kopieren oder direkt dort speichern).")

    def _feiertage_anzeigen(self):
        jahr = self.ft_jahr.value()
        zusatz = _daten.load_feiertage_zusatz()
        self.ft_tree.clear()
        for f in _ft.feiertage(jahr, self.ft_bundesland.currentText(), zusatz):
            self.ft_tree.addTopLevelItem(QTreeWidgetItem([f["datum"],
                                                          f["name"]]))

    def _feiertag_hinzu(self):
        dlg = FeiertagDialog(self)
        if dlg.exec() and dlg.ergebnis:
            zusatz = _daten.load_feiertage_zusatz()
            zusatz.append(dlg.ergebnis)
            _daten.save_feiertage_zusatz(zusatz)
            _daten.audit("feiertag",
                         f"Betriebsfeiertag {dlg.ergebnis['datum']}")
            self._feiertage_anzeigen()

    def _arten_anzeigen(self):
        self.arten_tree.clear()
        for a in _daten.load_entgeltarten():
            it = QTreeWidgetItem([
                a.get("key", ""), a.get("bezeichnung", ""),
                a.get("richtung", ""), "ja" if a.get("steuerpflichtig") else "nein",
                "ja" if a.get("sv_pflichtig") else "nein",
                "ja" if a.get("laufend") else "nein"])
            self.arten_tree.addTopLevelItem(it)

    def _entgeltart_hinzu(self):
        dlg = EntgeltartDialog(self)
        if dlg.exec() and dlg.ergebnis:
            eigene = _daten._laden("entgeltarten", [])
            eigene.append(dlg.ergebnis)
            _daten.save_entgeltarten_eigene(eigene)
            _daten.audit("entgeltarten",
                         f"Entgeltart {dlg.ergebnis.get('key')} hinzugefügt")
            self._arten_anzeigen()

    def _entgeltart_loeschen(self):
        sel = self.arten_tree.selectedItems()
        if not sel:
            return
        key = sel[0].text(0)
        eigene = [e for e in _daten._laden("entgeltarten", [])
                  if e.get("key") != key]
        _daten.save_entgeltarten_eigene(eigene)
        _daten.audit("entgeltarten", f"Entgeltart {key} entfernt")
        self._arten_anzeigen()

    def _audit_anzeigen(self):
        self.audit_tree.clear()
        for e in _daten.load_audit(limit=200):
            self.audit_tree.addTopLevelItem(QTreeWidgetItem([
                e.get("zeit", ""), e.get("typ", ""),
                e.get("beschreibung", "")]))

    # ============================================================= Ribbon
    def sub_index(self, titel):
        for i in range(self.sub.count()):
            if self.sub.tabText(i) == titel:
                return i
        return -1

    def zeige_unterseite(self, titel):
        if titel == "Mitarbeiterportal":
            self._portal_oeffnen(1)
            return
        if not self.erlaubte_unterseite(titel):
            return
        if titel == "Einstellungen":
            titel = "Personal-Einstellungen"
        self._seite_sicherstellen(titel)
        """Unterseite zeigen — in BEIDEN Shell-Modi wirksam:
        Ribbon-Modus: QTabWidget setCurrentIndex; Sidebar-Modus: der
        Modul-Tab liegt im Shell-Stack als Unterseiten-Container, dort
        muss shell.unterseite_oeffnen() den Stack schalten (nur
        setCurrentIndex am versteckten QTabWidget war wirkungslos —
        genau das ließ die Kachel-Klicks tot wirken)."""
        idx = self.sub_index(titel)
        if idx >= 0:
            self.sub.setCurrentIndex(idx)
        shell = getattr(self.app, "tabs", None) if self.app else None
        if shell is not None and hasattr(shell, "unterseite_oeffnen"):
            try:
                shell.unterseite_oeffnen("Personal", titel)
            except Exception:
                pass

    # ---- Ribbon-Aktionen (Bindings aus app.py) ----
    def _vollzugriff_personal(self):
        return _abt.vollzugriff(self._session())

    def management_toggle(self):
        if self._management_ist_erlaubt():
            self.ansicht_wechseln(not self._management_modus)

    def plan_wunsch_genehmigen(self):
        self._plan_wunsch_status(_W_GENEHMIGT)

    def plan_wunsch_ablehnen(self):
        self._plan_wunsch_status(_W_ABGELEHNT)

    def _toggle_alle_unternehmen(self):
        self._zeige_alle_unternehmen = not self._zeige_alle_unternehmen
        self.refresh()

    def _abteilung_neu_ribbon(self):
        self.zeige_unterseite("Abteilungen")
        self._abteilung_neu()

    def _abteilung_leitung_ribbon(self):
        self.zeige_unterseite("Abteilungen")
        self._abteilung_leitung()

    def _abteilung_loeschen_ribbon(self):
        self.zeige_unterseite("Abteilungen")
        self._abteilung_loeschen()

    def _portal_hub_anzeigen(self):
        self._portal_oeffnen(1)

    def _clear_ma_ribbon(self):
        self.zeige_unterseite("Mitarbeiter")
        self._ma_neu()

    def _save_ma_ribbon(self):
        self.zeige_unterseite("Mitarbeiter")
        self._save_ma()

    def _del_ma_ribbon(self):
        self.zeige_unterseite("Mitarbeiter")
        self._del_ma()

    def _ma_bearbeiten_ribbon(self):
        """Ribbon 'Bearbeiten': Dialog der in der Tabelle gewählten Zeile."""
        self.zeige_unterseite("Mitarbeiter")
        if not self.ma_tree.selectedItems():
            return QMessageBox.information(
                self, "Mitarbeiter", "Mitarbeiter in der Tabelle wählen.")
        self._ma_bearbeiten()

    def _konto_zuweisen_ribbon(self):
        """Ribbon 'Konto zuweisen': minimaler Dialog, sonst wie oben."""
        self.zeige_unterseite("Mitarbeiter")
        self._konto_zuweisen()

    def _ma_urlaubskonto_ribbon(self):
        """Ribbon 'Urlaubskonto': Urlaub-Subtab der gewählten Person."""
        persnr = self._ausgewaehlte_persnr()
        if not persnr:
            self.zeige_unterseite("Urlaub & Krankheit")
            return QMessageBox.information(
                self, "Urlaubskonto", "Mitarbeiter in der Tabelle wählen.")
        self.zeige_unterseite("Urlaub & Krankheit")
        i = self.ua_ma.findData(persnr)
        if i >= 0:
            self.ua_ma.setCurrentIndex(i)
        self.refresh_urlaub()

    def _zeit_kommen(self):
        self.zeige_unterseite("Zeiterfassung")
        self._stempeln("kommen")

    def _zeit_gehen(self):
        self.zeige_unterseite("Zeiterfassung")
        self._stempeln("gehen")

    def _zeit_buchung(self):
        self.zeige_unterseite("Zeiterfassung")
        self._manuelle_buchung()

    def _zeit_buchung_loeschen(self):
        self.zeige_unterseite("Zeiterfassung")
        self._zeit_loeschen()

    def _urlaub_genehmigen(self):
        self.zeige_unterseite("Urlaub & Krankheit")
        self._antrag_status(_urlaub.STATUS_GENEHMIGT)

    def _urlaub_ablehnen(self):
        self.zeige_unterseite("Urlaub & Krankheit")
        self._antrag_status(_urlaub.STATUS_ABGELEHNT)

    def _plan_schicht(self):
        self.zeige_unterseite("Dienstplan")
        sel = self.plan_tree.currentItem()
        spalte = self.plan_tree.currentColumn()
        if sel and 1 <= spalte <= 7:
            self._plan_schicht_dialog(sel, spalte)
        else:
            QMessageBox.information(self, "Dienstplan",
                                    "Bitte zuerst Mitarbeiter UND Wochentag im Wochenraster wählen.")

    def _plan_woche_kopieren_ribbon(self):
        self.zeige_unterseite("Dienstplan")
        self._plan_woche_kopieren()

    def _lohn_oeffnen(self):
        self.zeige_unterseite("Lohnabrechnung")

    def _lohn_berechnen(self):
        self.zeige_unterseite("Lohnabrechnung")
        self._lauf_berechnen()

    def _lohn_plausi(self):
        self.zeige_unterseite("Lohnabrechnung")
        self._lauf_plausi()

    def _lohn_freigeben(self):
        self.zeige_unterseite("Lohnabrechnung")
        self._lauf_status(_lauf.STATUS_FREIGEGEBEN)

    def _lohn_abschliessen(self):
        self.zeige_unterseite("Lohnabrechnung")
        self._lauf_status(_lauf.STATUS_ABGESCHLOSSEN)

    def _lohn_pdf_ribbon(self):
        self.zeige_unterseite("Lohnabrechnung")
        self._lauf_pdf(_dok.lohnjournal_pdf)

    def _meldungen_export_ribbon(self):
        self.zeige_unterseite("Meldungen")
        self._meldungen_export()

    def _meldungen_jahr_ribbon(self):
        self.zeige_unterseite("Meldungen")
        self._meldungen_jahr()

    def _lst_bescheinigungen(self):
        jahr = self.lohn_jahr.value()
        jw = _lauf.jahresabschluss_vorbereiten(jahr, _daten.load_laeufe(),
                                               load_mitarbeiter(),
                                               _daten.load_antraege())
        erzeugt = []
        for persnr in jw.get("mitarbeiter", {}):
            m = next((x for x in load_mitarbeiter()
                      if x.get("persnr") == persnr), {}) or {}
            erzeugt.append(_dok.lohnsteuerbescheinigung_pdf(persnr, jahr, jw, m))
        if erzeugt:
            self.app._open_file(os.path.dirname(erzeugt[0]))

    def _ueberweisungsliste(self):
        self.zeige_unterseite("Lohnabrechnung")
        self._lauf_sepa()

    # ---- Alt-Kompatibilität (app.py-Bindings) ----
    def _zeit_dialog(self):
        self.zeige_unterseite("Zeiterfassung")

    def _lohn_dialog(self):
        self.zeige_unterseite("Lohnabrechnung")

    # ============================================================= Timer
    def showEvent(self, event):
        super().showEvent(event)
        if self._clock_timer is None:
            from PySide6.QtCore import QTimer
            self._clock_timer = QTimer(self)
            self._clock_timer.timeout.connect(self._tick)
            self._clock_timer.start(1000)
        self._tick()


# Kompatibilität: Dialoge liegen nun in eigenem Modul; alte Imports
# aus personal.py bleiben über diese expliziten Namen erhalten.
from ui.personal_dialoge import (  # noqa: E402,F401
    KontoZuweisungDialog, ZeitBuchungDialog, SchichtDialog,
    WocheKopierenDialog, FeiertagDialog, EntgeltartDialog,
    MitarbeiterFormDialog, MitarbeiterDetailDialog,
)
