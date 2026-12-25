#!/usr/bin/env python3
"""
FelxiSuite Lite – Hauptfenster (BelegApp).

Nach der Service-Zerlegung enthält diese Datei nur noch:
- Firmen-Snapshot (Logo als Base64)
- Geschäftsprozess-Konstanten (QSS jetzt in ui/app_styles.py)
- ErstellAktionDialog, ExterneRechnungDialog
- BelegApp: Tab-Orchestrierung + Service-Delegation, Beleganlage,
  Lager, Storno, SEPA-Mandat, Mahnung

Druck/PDF/E-Mail liegen in services/, die Seiten in tabs/ und ui/.
"""
import os
import sys
import time
import threading
import types
import uuid
import base64
import subprocess
import tempfile
from datetime import date, datetime, timedelta

from PySide6.QtCore import Qt, QRect, QSize, QTimer, QPoint, Slot
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut, QFont
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
    QLabel, QLineEdit, QPlainTextEdit, QPushButton, QComboBox, QCheckBox,
    QDialog, QDialogButtonBox, QMessageBox, QFileDialog, QInputDialog,
    QStatusBar, QTreeWidget, QTreeWidgetItem, QHeaderView,
)

# ---- eigene Module ---------------------------------------------------------
# Datenfreie Importzeiten werden nach der Anmeldung in performance.log notiert.
# Module werden weiterhin vollständig vor dem ersten Tabwechsel geladen.
_import_abschnitte = []
_import_t0 = time.perf_counter()
def _import_markierung(titel):
    global _import_t0
    jetzt = time.perf_counter()
    _import_abschnitte.append((titel, (jetzt - _import_t0) * 1000))
    _import_t0 = jetzt

from core.auftragstypen import wiederkehrend as _art_wiederkehrend
from core.storage import (IS_WINDOWS, IS_MAC, load_belege, save_belege,
                          load_kunden, load_artikelstamm,
                          ensure_kundennrn,
                          ensure_artikelnrn, load_profiles,
                          load_last_profile_name, save_last_profile_name)
from ui.browser_dialogs import install_browser_dialogs
from ui.browser_shell import BrowserShell
from ui.shell import SidebarShell
from ui.ribbon import (RibbonShell, load_ribbon_config, load_ribbon_tabs,
                        load_ribbon_baender, load_ribbon_reihenfolge,
                        _default_config as _ribbon_default_config)
from ui.frameless import FramelessHelper

try:
    from settings import (MODUL_TABS, IMMER_SICHTBAR, load_settings,
                          load_ui_state, save_ui_state)
except ImportError:            # Settings-Modul optional halten
    MODUL_TABS, IMMER_SICHTBAR = {}, set()

    def load_settings(**_kwargs):
        return {}

    def load_ui_state():
        return {}

    def save_ui_state(_state):
        return None
from ui.sizing import app_icon, editable_columns, fit_to_screen, wrap_in_scroll
from core.girocode import girocode_for_record
from core.mailer import open_outlook_mail

from services.pdf_service import PdfService
from services.druck_service import DruckService
from services.mail_service import MailService
from application.abo_verwaltung import AboVerwaltungMixin
from ui.ribbon_actions import RibbonActionsMixin
from ui.globale_suche import GlobaleSucheMixin

_import_markierung("Import Kern UI und Dienste")
from tabs.firma_tab import FirmaTab
from tabs.dashboard_tab import DashboardTab
from tabs.uebersicht_tab import UebersichtTab
from tabs.kunden_tab import KundenTab
from tabs.artikelverwaltung_tab import ArtikelverwaltungTab
from tabs.bondruck_tab import BondruckTab
_import_markierung("Import Basis Tabs und Stammdaten")
try:
    from tabs.dokumente_tab import DokumenteTab
except ImportError as exc:
    print(f"Dokumente & Vorlagen nicht ladbar: {exc}", file=sys.stderr)
    DokumenteTab = None


_import_markierung("Import Dokumente und Vorlagen")
try:
    from warenwirtschaft import WarenwirtschaftTab
except ImportError as exc:
    print(f"Warenwirtschaft nicht ladbar: {exc}", file=sys.stderr)
    WarenwirtschaftTab = None
_import_markierung("Import Warenwirtschaft")
try:
    from settings import SettingsTab
except ImportError as exc:
    print(f"Settings nicht ladbar: {exc}", file=sys.stderr)
    SettingsTab = None
_import_markierung("Import Einstellungen")
try:
    from pos.kasse_tab import KasseTab
    from pos.verwaltung import KassenverwaltungTab
except ImportError as exc:
    print(f"Kassen-Modul nicht ladbar: {exc}", file=sys.stderr)
    KasseTab = KassenverwaltungTab = None
_import_markierung("Import Kassenmodule")
try:
    from reports import ReportsTab
except ImportError as exc:
    print(f"Reports nicht ladbar: {exc}", file=sys.stderr)
    ReportsTab = None
_import_markierung("Import Reports")
try:
    from personal import PersonalTab
except ImportError as exc:
    print(f"Personal nicht ladbar: {exc}", file=sys.stderr)
    PersonalTab = None


_import_markierung("Import Personal")

# ---------------------------------------------------------------------------
# Firmen-Snapshot (Logo als Base64 einbetten)
# ---------------------------------------------------------------------------
from core.firmen_snapshot import company_data_to_storage, storage_to_company_data


# ---------------------------------------------------------------------------
# Konstanten & Stylesheet
# ---------------------------------------------------------------------------
from core.beleg_konstanten import (
    STATUS_LABELS, STATUS_COLORS, TYP_PREFIX, TYP_GENUS,
    ZAHLUNGSMETHODEN, typ_artikel,
)


# Kompatibilität: bestehende Aufrufer von app.build_app_qss bleiben gültig.
from ui.app_styles import (EXCEL_GREEN, EXCEL_GREEN_HOVER, BG_DARK,
                           BG_PANEL, BG_INPUT, BORDER, TEXT, APP_QSS,
                           RIBBON_QSS, TABELLEN_QSS_MODERN, build_app_qss)


def style_btn(btn, cls):
    btn.setProperty("class", cls)
    return btn


# ---------------------------------------------------------------------------
# Dialoge
# ---------------------------------------------------------------------------
# Bestehende Importpfade aus app.py bleiben verfügbar.
from ui.beleg_dialoge import ErstellAktionDialog, ExterneRechnungDialog


# ---------------------------------------------------------------------------
# Hauptfenster
# ---------------------------------------------------------------------------
# Unterseite des Moduls Warenwirtschaft, die den Simpel-Modus zeigt
# (früher ein eigener Haupttab "Artikelverwaltung").
ARTIKEL_UNTERSEITE = "Artikel"
# Unterseite, die im erweiterten Modus die Simpel-Seite 'Artikel'
# vertritt: Der Einstiegs-Tab 'Artikel' verschwindet beim Umschalten
# und 'Bestand' übernimmt seinen Platz (Anwender-Wunsch).
ARTIKEL_ERSETZ = "Bestand"

# Stabile Seiten-IDs des UI-Layouts (``ui_layout.json`` -> Abschnitt
# ``seiten``). Schlüssel = ID im Dokument, Wert = Attribut des
# Hauptfensters, das das Seiten-Widget trägt. Diese Tabelle ist die
# Brücke zwischen Designer und Software: nur was hier steht, ist ohne
# Codeänderung erreichbar.
SEITEN_WERKZEUGE = {
    "dashboard": "dashboard_tab",
    "auftraege": "uebersicht_tab",
    "kunden": "kunden_tab",
    "kasse": "kasse_tab",
    "kassenverwaltung": "kassenverwaltung_tab",
    "warenwirtschaft": "wws_tab",
    "reports": "reports_tab",
    "bondruck": "bondruck_tab",
    "personal": "personal_tab",
    "dokumente": "dokumente_tab",
    "kommunikation": "kommunikation_tab",
    "einstellungen": "settings_tab",
}


class BelegApp(AboVerwaltungMixin, RibbonActionsMixin, GlobaleSucheMixin, QMainWindow):
    def __init__(self, session=None, *, startpruefung=False):
        self.session = session
        self._logged_out = False
        from core.perf_diagnostics import PerformanceLog
        self._perf_log = PerformanceLog()
        super().__init__()
        self.setWindowTitle("FelxiSuite Lite")
        self.setWindowIcon(app_icon())
        _anzeige = load_settings(include_secrets=False)
        from ui.fensterglas import erstelle_fensterglas, glas_einstellungen
        _glas_modus, _glas_stufe = glas_einstellungen(_anzeige)
        # Der Glas-Controller braucht die vom Theme gesetzte Anwendungs-
        # palette, nicht die bereits durch transparentes Fenster-QSS
        # veränderte Widgetpalette (Window kann dabei transparent werden).
        # Die dynamische Quelle folgt auch späteren Themewechseln.
        self.fensterglas = erstelle_fensterglas(self, _glas_modus, _glas_stufe,
                                               palette_provider=QGuiApplication.palette)
        fit_to_screen(self, 1400, 940, min_w=1000, min_h=640)
        # Mindestgröße: verhindert, dass Topbar/Tab-Leiste kollabieren,
        # wenn das Fenster (Frameless) an der Oberkante verkleinert
        # wird. NACH fit_to_screen (überschreibt dessen Minimum 1000x640
        # zugunsten der flexibleren Unter Grenze); der FramelessHelper
        # erzwingt sie zusätzlich nativ (WM_GETMINMAXINFO).
        self.setMinimumSize(560, 420)
        # Gespeicherte Fenstergröße/-position wiederherstellen (nach
        # fit_to_screen, das nur den Erststart-Fallback setzt)
        self._fenster_geometrie_anwenden()

        # Im Normalbetrieb sind die Stammdaten bereits vollständig. Eine
        # gezielte SQL-Existenzprüfung spart zwei große Full Loads beim Start.
        # Alte Daten werden weiterhin über die bisherigen Reparaturen migriert.
        from core.record_operations import sammlung_braucht_stammdaten_reparatur
        from core import storage as _stamm_storage
        if sammlung_braucht_stammdaten_reparatur(
                _stamm_storage.KUNDEN_PATH, 'kunden',
                nummernfeld='kundennr', standardfelder=('kundentyp',)):
            ensure_kundennrn()
        if sammlung_braucht_stammdaten_reparatur(
                _stamm_storage.ARTIKEL_PATH, 'artikel', nummernfeld='artikelnr'):
            ensure_artikelnrn()

        self.items = []
        self.logo_path = None
        self.belege_records = load_belege()
        # Historische, von der alten Mahnlogik automatisch in offene
        # Rechnungen eingetragene Gebühren einmalig auslagern. Die zugehörigen
        # Mahnungen/PDFs bleiben unverändert; Korrekturdaten sind archiviert.
        from core.mahnungen import getrennte_rechnung
        alte_mahnpositionen_korrigiert = False
        for beleg in self.belege_records:
            alte_mahnpositionen_korrigiert = (getrennte_rechnung(beleg)
                or alte_mahnpositionen_korrigiert)
        if alte_mahnpositionen_korrigiert:
            save_belege(self.belege_records)
        from ui.startbildschirm import start_phase
        start_phase("Datenbestand wurde geladen")
        self.loaded_from_record_id = None
        self.pending_bestellnr = None
        # Word-Einbahnstraße: Ablage für geprüfte PDFs (aus der
        # Word-Rückwandlung) + zuletzt erzeugtes geprüftes PDF.
        self.word_geprueft_dir = os.path.join(
            os.path.dirname(self._belege_pfad()), "word_geprueft")
        os.makedirs(self.word_geprueft_dir, exist_ok=True)
        self.letztes_word_pdf = None

        # Ansichtsmodus SOFORT bei der Shell-Wahl berücksichtigen.
        # Profil der Startzeit (8,97 s): früher wurde IMMER erst die
        # Sidebar-Shell gebaut und nach dem Aufbau aller Seiten per
        # _switch_shell() verworfen - das Umhängen sämtlicher Seiten
        # (QStackedWidget.addWidget/insertWidget) plus zwei
        # setCentralWidget-/setWindowFlags-Rundreisen beim vollen
        # Widget-Baum kosteten dabei ~4,5 s. Die Ziel-Shell wird jetzt
        # direkt gebaut; der Live-Wechsel (_switch_shell) bleibt unverändert.
        _modus = _anzeige.get("ansicht_modus")
        _modus = _modus if _modus in ("ribbon", "frameless", "browser") else "sidebar"
        if self.fensterglas and not IS_MAC:
            # DWM integriert die nativen Schaltflächen ins Ribbon. Die
            # eigentliche Navigationspräferenz bleibt unverändert gespeichert.
            _modus = "ribbon"
        self._ansicht_modus = _modus
        from ui.workspace_shell import create_workspace_shell
        self.tabs = create_workspace_shell(_modus)
        self.setCentralWidget(self.tabs)
        # Fenster-Flags/Frameless JETZT - der Widget-Baum ist noch leer.
        # setWindowFlags bei vollem Baum kostet ~0,9 s (Qt polit den
        # kompletten QSS-Stil aller Seiten neu).
        self._frameless_anwenden(self.tabs, _modus)
        self.setStatusBar(QStatusBar())
        # TSE-Hinweis + Kassen-Status leben in der Statusleiste (die
        # Zeile mit 'Ansicht: …') – links neben den Meldungen bzw. ganz
        # rechts, ohne Umrandung (dezenter Text).
        self.lbl_tse_status = QLabel(
            "TSE: SIMULIERT – Produktivbetrieb erfordert "
            "zertifizierte TSE (§146a AO)!")
        self.lbl_tse_status.setStyleSheet(
            "QLabel { color: #d9a441; font-size: 11px;"
            " background: transparent; border: none; }")
        _sf = QFont(); _sf.setPointSize(8)
        self.lbl_tse_status.setFont(_sf)
        self.lbl_tse_status.setToolTip(
            "Simulations-Hinweis: Für den Produktivbetrieb ist eine "
            "zertifizierte Technische Sicherheitseinrichtung "
            "vorgeschrieben.")
        # Permanent-Widgets: bleiben auch bei show-Meldungen sichtbar
        # (normale Widgets würden von 'Ansicht: …' & Co. verdeckt).
        self.statusBar().insertPermanentWidget(0, self.lbl_tse_status)
        self.kassen_badge = QLabel("")
        self.kassen_badge.setObjectName("kassenBadge")
        self.statusBar().addPermanentWidget(self.kassen_badge)

        # unsichtbare Bondrucker-Datenquelle (aus Einstellungen)
        self.kb_printer_combo = QComboBox()
        self.kb_printer_combo.setVisible(False)
        self.a4_open_check = QCheckBox()
        self.a4_open_check.setChecked(True)
        self.a4_open_check.setVisible(False)

        start_phase("Programmoberfläche wird eingerichtet")
        def _modul_laden(name, aufbau):
            with self._perf_log.section('Aufbau ' + name):
                return aufbau()

        # ---- Tabs (Reihenfolge: FirmaTab zuerst wg. _collect_konten) ----
        # Dashboard = Standard-Startscreen (erster Eintrag der Sidebar)
        self.dashboard_tab = _modul_laden("Dashboard", lambda: DashboardTab(self))
        self.tabs.addTab(self.dashboard_tab, "Dashboard")      # Haupttab
        self.uebersicht_tab = _modul_laden("Aufträge", lambda: UebersichtTab(self, initial_refresh=False))
        self.tabs.addTab(self.uebersicht_tab, "Aufträge")       # Dokumente/Belege
        self.beleg_dokumente_tab = _modul_laden("Belegdokumente", lambda: UebersichtTab(
            self, bereich="dokumente", verankern=False,
            initial_refresh=False))
        self.tabs.addTab(self.beleg_dokumente_tab, "Dokumente")
        self._get_selected_belege = lambda quiet=False: self._aktive_belegansicht()._get_selected_belege(quiet)
        self.refresh_belege_view = self._belegansichten_refresh
        self.kunden_tab = _modul_laden("Kunden", lambda: KundenTab(self))
        self.tabs.addTab(self.kunden_tab, "Kunden")
        # KEIN eigener Tab mehr: Die Artikelverwaltung läuft künftig als
        # Unterseite 'Artikel' im Modul Warenwirtschaft (Umschalter
        # Simpel/Erweitert). Die Instanz bleibt erhalten, weil zahlreiche
        # Module app.artikelverwaltung_tab / refresh_artikelverwaltung
        # ansprechen.
        self.artikelverwaltung_tab = _modul_laden("Artikelverwaltung", lambda: ArtikelverwaltungTab(self, initial_refresh=False))

        self.kasse_tab = _modul_laden("Kasse", lambda: KasseTab(self, initial_refresh=False) if KasseTab else None)
        if self.kasse_tab:
            self.tabs.addTab(self.kasse_tab, "Kasse")
        self.kassenverwaltung_tab = _modul_laden("Kassenverwaltung", lambda: (KassenverwaltungTab(self)
                                     if KassenverwaltungTab else None))
        if self.kassenverwaltung_tab:
            idx_kv = self.tabs.addTab(self.kassenverwaltung_tab,
                                      "Kassenverwaltung")
            self.tabs.defineSubPages(
                idx_kv, self._subpages(self.kassenverwaltung_tab.sub))
        # Artikelverwaltung wandert als erste Unterseite 'Artikel' in das
        # Modul Warenwirtschaft (siehe WarenwirtschaftTab(artikel=…)).
        self.wws_tab = _modul_laden("Warenwirtschaft", lambda: (WarenwirtschaftTab(
            self, artikel=self.artikelverwaltung_tab, initial_refresh=False)
            if WarenwirtschaftTab else None))
        if self.wws_tab:
            idx_wws = self.tabs.addTab(self.wws_tab, "Warenwirtschaft")
            self.tabs.defineSubPages(
                idx_wws, self._subpages(self.wws_tab.sub))
        from ui.kommunikation_tab import KommunikationTab
        self.kommunikation_tab = _modul_laden("Kommunikation", lambda: KommunikationTab(self))
        self.tabs.addTab(self.kommunikation_tab, "Kommunikation")
        self.reports_tab = _modul_laden("Reports", lambda: ReportsTab(self, initial_refresh=False) if ReportsTab else None)
        if self.reports_tab:
            self.tabs.addTab(self.reports_tab, "Reports")
        self.bondruck_tab = _modul_laden("Bondruck", lambda: BondruckTab(self))
        self.tabs.addTab(self.bondruck_tab, "Bondruck")
        self.personal_tab = _modul_laden("Personal", lambda: PersonalTab(self, initial_refresh=False) if PersonalTab else None)
        if self.personal_tab:
            idx_per = self.tabs.addTab(self.personal_tab, "Personal")
            self.tabs.defineSubPages(
                idx_per, self._subpages(self.personal_tab.sub))
            if hasattr(self.tabs, "personal_navigationsmodus_aktualisieren"):
                self.tabs.personal_navigationsmodus_aktualisieren()
        self.dokumente_tab = _modul_laden("Dokumente und Vorlagen", lambda: DokumenteTab(self) if DokumenteTab else None)
        if self.dokumente_tab:
            idx_dok = self.tabs.addTab(self.dokumente_tab,
                                       "Dokumente & Vorlagen")
            # Vereinte Dokument-/Auftragsartenverwaltung: keine zweite Sidebar.
            # Aktionen werden in der lokalen Ribbon-Leiste angeboten.
        self.settings_tab = _modul_laden("Einstellungen", lambda: SettingsTab(self) if SettingsTab else None)
        if self.settings_tab:
            idx_st = self.tabs.addTab(self.settings_tab, "Einstellungen")
            self.tabs.defineSubPages(
                idx_st, self._subpages(self.settings_tab.sub))
        # Ansichtsmodus wurde bereits bei der Shell-Wahl gesetzt
        # (siehe oben); hier KEIN Zurücksetzen auf "sidebar", sonst
        # hielte _switch_shell() die Ziel-Shell für gebraucht und
        # würde sie ein zweites Mal aufbauen.

        start_phase("Module wurden geladen – Zugriffsrechte werden geprüft")
        # ---- Rechte + Module auf Tabs anwenden (shell-unabhängig) ----
        TAB_RECHT = {"Dashboard": "tab_uebersicht", "Aufträge": "tab_uebersicht", "Finanzen": "tab_uebersicht", "Dokumente": "tab_uebersicht", "Kunden": "tab_kunden",
                     "Kasse": "tab_kasse",
                     "Kassenverwaltung": "tab_kassenverwaltung",
                     # Zusammengeführtes Modul (Artikelverwaltung +
                     # Warenwirtschaft): eines der beiden Rechte genügt
                     # für den Tab. Der Umschalter 'Erweitert' prüft
                     # zusätzlich tab_warenwirtschaft (siehe
                     # _wws_erweitert_erlaubt).
                     "Warenwirtschaft": ("tab_warenwirtschaft",
                                         "tab_artikel"),
                     "Reports": "tab_reports", "Bondruck": "tab_bondruck",
                     "Personal": "tab_personal",
                     "Dokumente & Vorlagen": "tab_einstellungen",
                     "Einstellungen": "tab_einstellungen",
                     "Kommunikation": "tab_kommunikation"}
        self.TAB_RECHT = TAB_RECHT
        # ---- Eigene Seiten des UI-Layouts (Designer) anlegen ----------
        # VOR den Rechten: die neuen Tabs brauchen ihren Schlüssel in
        # TAB_RECHT, sonst blieben sie für Nutzer ohne Recht sichtbar.
        # Fehler dürfen den Start nie blockieren (Layout ist Bonus-
        # Ausstattung), werden aber sichtbar gemacht.
        try:
            self._layout_seiten_erzeugen()
        except Exception as exc:        # noqa: BLE001
            self._layout_seiten = getattr(self, "_layout_seiten", None) or {}
            meldung = f"UI-Layout: eigene Seiten nicht anlegbar: {exc}"
            self._ui_layout_seiten_probleme = list(
                getattr(self, "_ui_layout_seiten_probleme", []))
            self._ui_layout_seiten_probleme.append(meldung)
            print(meldung)
        self._eigene_stammdaten_bereiche_aktualisieren()
        self._apply_rights_to_tabs_for(self.tabs)
        self._belegansicht_anwenden(refresh=False)
        # Seiten-Wechsel-Refresh (Lazy Loading): WICHTIG auch für den
        # Sidebar-Modus - der Wechsel zur Ziel-Shell (_switch_shell)
        # verdrahtet das Signal erst spät, eine reine Sidebar-Startansicht
        # käme sonst nie an. _switch_shell trennt hier beim Shell-Tausch.
        self.tabs.before_tab_change = lambda old, new: self._unbearbeitetes_vor_tabwechsel(old)
        self.tabs.before_subpage_change = self._unbearbeitetes_im_bereich
        self.tabs.currentChanged.connect(self._on_tab_changed)
        if self.session:
            self.statusBar().showMessage(
                f"Angemeldet: {self.session.name} ({self.session.quelle})")

        # Ribbon-Aktionen erst NACH der Rechte-Anwendung aufbauen: nicht
        # sichtbare Tabs (= keine Berechtigung / Modul aus) bekommen
        # keinen Slot und erscheinen im Band gedimmt.
        self._ribbon_aktionen = self._ribbon_actions()

        # ---- Undo-Puffer für destruktive Aktionen ----
        try:
            from core.undo import install as _undo_install
            _undo_install(self)
        except Exception as exc:
            print(f"Undo-System nicht ladbar: {exc}")

        # ---- Tastatursteuerung: globale Shortcuts + Navigation ----
        # Bindet u. a. Strg+1..9 (Tabs), Strg+N/Strg+D (Aufträge),
        # Strg+P (drucken) ein; Belegung editierbar in
        # Einstellungen -> Tastatur.
        try:
            from ui.tastatur import TastaturManager
            self.tastatur_manager = TastaturManager(self)
        except Exception as exc:
            print(f"Tastatursteuerung nicht ladbar: {exc}")

        # ---- Topbar: Firmenauswahl + Benutzer ----
        self._firmenprofile_aktualisieren()
        self.tabs.company_changed.connect(self._on_company_changed)
        self.tabs.logout_requested.connect(self._logout)
        self.tabs.sperren_requested.connect(self._anwendung_sperren)
        self.tabs.act_profil.triggered.connect(
            self._benutzerprofil_bearbeiten)
        self.tabs.act_passwort.triggered.connect(self._passwort_aendern)
        self.tabs.global_search.connect(self._globale_suche)
        if self.session:
            self.tabs.set_user(self.session.name, self.session.quelle)

        start_phase("Dokument- und Ausgabedienste werden vorbereitet")
        # ---- Services + Kompatibilitäts-Aliase ----
        self.pdf_service = PdfService(self)
        self.druck_service = DruckService(self)
        self.mail_service = MailService(self)
        self._build_record_pdf = self.pdf_service.build_record_pdf
        self._build_versand_pdf = self.pdf_service.build_versand_pdf
        self.export_record_pdf = self.pdf_service.export_record_pdf
        self.export_uebersicht_pdf = self.pdf_service.export_uebersicht_pdf
        self.print_record = self.druck_service.print_record
        self.print_bon_for_record = self.druck_service.print_bon_for_record
        self._email_for_record = self.mail_service.email_for_record
        self.email_record = self.mail_service.email_record
        self.email_bestellung_komplett = \
            self.mail_service.email_bestellung_komplett

        self._sync_bon_drucker()
        # Seiten-Buttons registrieren, die Ribbon-Aktionen doppeln
        # (werden im ausgeklappten Band ausgeblendet)
        self._seiten_aktions_buttons = self._scan_seiten_aktions_buttons()
        self.tabs.setCurrentIndex(0)
        self._letzter_haupttab = self.tabs.currentIndex()
        self.statusBar().showMessage("Bereit.")

        # Generelles Rechtsklick-Menü: Navigation + Ansichtswechsel auf
        # freien Flächen des Hauptfensters (Modulrechte werden respektiert,
        # da nur sichtbare Tabs angeboten werden).
        from ui.context_menu import attach_window_context_menu
        attach_window_context_menu(self, self)
        from ui.context_menu import install_missing_context_menus
        install_missing_context_menus(self)
        from ui.browser_dialogs import install_browser_dialogs
        install_browser_dialogs(self)

        # Ansichtsmodus: Die passende Shell wurde direkt zu Beginn von
        # __init__ gebaut - hier KEIN _switch_shell() mehr (das hätte
        # alle Seiten ein zweites Mal umgehängt). Ribbon-spezifische
        # Vorbereitung läuft jetzt hier, NACH Rechten, Aktionen und der
        # Seiten-Button-Registrierung (gleiche Reihenfolge wie beim
        # Live-Wechsel über _switch_shell()).
        if isinstance(self.tabs, RibbonShell):
            with self._perf_log.section('Ribbon Initialisierung'):
                self._ribbon_shell_vorbereiten(self.tabs)
        if isinstance(self.tabs, (RibbonShell, SidebarShell)):
            try:
                self._ribbon_zustandsquellen(self.tabs)
            except Exception as exc:
                print(f"Ribbon-Zustandssignale: {exc}")

        # Unterseiten-Navigation der Warenwirtschaft direkt beim Start
        # dem gespeicherten Modus angleichen - sonst bliebe im
        # erweiterten Modus der Reiter 'Artikel' stehen, obwohl
        # 'wws_ansicht = erweitert' in den Einstellungen steht (und der
        # Umschalter wirkte scheinbar nicht). Fehler werden angezeigt,
        # nicht verschluckt - sonst scheint die Ansicht einfach tot.
        try:
            self._wws_ansicht_anwenden()
        except Exception as exc:   # noqa: BLE001 - Start nie abbrechen
            self.statusBar().showMessage(
                f"Warenwirtschaft-Ansicht nicht anwendbar: {exc}", 8000)
            print(f"Warenwirtschaft-Ansicht nicht anwendbar: {exc}")

        self._reiseabruf_thread = None
        if not startpruefung:
            self._hintergrundstarts_planen()

        # F12 = Abmelden (global im Hauptfenster, wie der Benutzer-
        # Chip oben rechts; POS-Kurzbefehle nutzen F12 nicht)
        _f12 = QShortcut(QKeySequence(Qt.Key_F12), self)
        _f12.setContext(Qt.ApplicationShortcut)
        _f12.activated.connect(self._logout)
        self._logout_shortcut = _f12
        self._vollbild_vorher_maximiert = False
        _f11 = QShortcut(QKeySequence(Qt.Key_F11), self)
        _f11.setContext(Qt.ApplicationShortcut)
        _f11.activated.connect(self._vollbild_umschalten)
        self._vollbild_shortcut = _f11
        self._perf_log.record('Gesamter Hauptfensteraufbau',
                              (time.perf_counter() - self._perf_log._start) * 1000)
        self._perf_log.flush('Programmstart und Module')

    def _hintergrundstarts_planen(self):
        # Fällige Abonnements beim Start automatisch abrechnen
        # (nach dem Anzeigen des Fensters, damit der Hinweis-Dialog
        # nicht das Hochladen blockiert; QTimer am Fenster gekoppelt)
        _abo_timer = QTimer(self)
        _abo_timer.setSingleShot(True)
        _abo_timer.timeout.connect(self.abonnements_abbuchen)
        _abo_timer.start(0)

        self._reiseabruf_timer = QTimer(self)
        self._reiseabruf_timer.setInterval(120_000)
        self._reiseabruf_timer.timeout.connect(self._reiseantworten_abrufen)
        self._reiseabruf_timer.start()

        # Nichtbindende Reiseplanungspost unabhängig vom Vertragsannahme-Workflow.
        self._reisehinweise_timer = QTimer(self)
        self._reisehinweise_timer.setInterval(30_000)
        self._reisehinweise_timer.timeout.connect(self._reisehinweise_pruefen)
        self._reisehinweise_timer.start()
        self._reisehinweise_job = False
        self._reisehinweise_legacy_zuletzt = None
        self._reisehinweise_signatur = None
        self._reisehinweise_aktualisieren(force=True)

        # Word-Daemon vorwärmen: EINE dauerhafte Word-Instanz für alle
        # PDF-Konvertierungen (statt 2–5 s Kaltstart je Vorschau/Export).
        # Im Hintergrund-Thread, damit der Fensterstart nicht wartet;
        # scheitert es (kein Word/kaputt), läuft alles wie bisher über
        # die Einzellauf-Wege.
        _word_warm = QTimer(self)
        _word_warm.setSingleShot(True)
        _word_warm.timeout.connect(
            lambda: threading.Thread(target=self._word_daemon_warmen,
                                     daemon=True).start())
        _word_warm.start(1200)

        # PDF-Cache aufräumen + Startzeit: Der Cache beschleunigt
        # Vorschau/Export deutlich (kein Word-Aufruf für unveränderte
        # Belege); tote Einträge fliegen im Hintergrund raus.
        QTimer.singleShot(800, self._pdf_cache_warten_starten)

        # Verwaiste Word-Roundtrip-Dateien (Belege gelöscht) beim
        # Start ermitteln; Nachfrage-Fenster nach dem Hochfahren.
        QTimer.singleShot(2000, self._word_versionen_pruefen_start)

    def _word_daemon_warmen(self):
        """Warmer Word-Daemon hochfahren (Hintergrund-Thread). Bereit-
        schaft kurz in der Statusbar melden — Thread-sicher per
        Queued invokeMethod zurück in den GUI-Thread."""
        if os.environ.get("FELXI_KEIN_WARMLAUF"):
            return
        try:
            from services.docx2pdf import daemon_warmstart
            bereit = daemon_warmstart()
        except Exception:
            bereit = False
        if bereit:
            try:
                from PySide6.QtCore import QMetaObject, Q_ARG, Qt as _Qt
                QMetaObject.invokeMethod(
                    self, "_word_bereitschaft", _Qt.QueuedConnection,
                    Q_ARG(str, "PDF-Konvertierung bereit (Word wird "
                          "gehalten — Vorschauen jetzt schnell)."))
            except Exception:
                pass

    @Slot(str)
    def _word_bereitschaft(self, text):
        sb = self.statusBar()
        if sb is not None:
            sb.showMessage(text, 5000)

    # ------------------------------------------------ Wartung beim Start
    def _pdf_cache_warten_starten(self):
        """PDF-Cache aufräumen (Hintergrund-Thread, GUI bleibt flüssig)."""
        def _arbeit():
            try:
                from services.pdf_cache import cache_aufraeumen
                cache_aufraeumen()
            except Exception:
                pass
        threading.Thread(target=_arbeit, daemon=True).start()

    _WORD_SCAN_TIMEOUT_SECONDS = 30.0

    def _word_versionen_pruefen_start(self):
        """Word-Dateien ausserhalb des GUI-Threads auf verwaiste Versionen pruefen.

        Das anschliessende Bestaetigungsfenster und jedes Loeschen bleiben
        ausschliesslich im GUI-Thread. Ein Profilwechsel verwirft alte
        Suchergebnisse, bevor sie dem Benutzer angezeigt werden.
        """
        from queue import Queue, Empty
        from core import storage as _storage

        if getattr(self, '_word_scan_timer', None) is not None:
            return
        profil_pfad = os.path.abspath(str(_storage.DATA_DIR))
        # Snapshot vor Threadstart — der Worker greift nicht auf Qt-Widgets zu.
        belege = tuple(self.belege_records or ())
        ergebnis = Queue(maxsize=1)
        start_zeit = time.monotonic()

        def _suche():
            try:
                from services.word_import import verwaiste_word_versionen
                tote = verwaiste_word_versionen(belege)
            except Exception:
                tote = []
            ergebnis.put(tote)

        timer = QTimer(self)
        timer.setInterval(100)
        self._word_scan_timer = timer

        def _empfangen():
            try:
                tote = ergebnis.get_nowait()
            except Empty:
                # Wenn z.B. eine gesperrte Netzwerkdatei den Scanner
                # blockiert, darf der Qt-Timer nicht unbegrenzt laufen.
                # Der Daemon-Worker beendet sich nach Freigabe eigenständig;
                # verspätete Ergebnisse dürfen keine Löschfrage auslösen.
                if time.monotonic() - start_zeit < getattr(self, '_WORD_SCAN_TIMEOUT_SECONDS', 30.0):
                    return
                timer.stop()
                self._word_scan_timer = None
                timer.deleteLater()
                statusbar = getattr(self, 'statusBar', None)
                if callable(statusbar):
                    statusbar().showMessage(
                        'Prüfung verwaister Word-Versionen abgebrochen '
                        '(Zeitlimit überschritten).', 6000)
                return
            timer.stop()
            self._word_scan_timer = None
            timer.deleteLater()
            # Bei einem Profilwechsel koennte die Liste aus dem vorigen
            # Datenverzeichnis stammen. Dann auf keinen Fall anbieten.
            if os.path.abspath(str(_storage.DATA_DIR)) != profil_pfad:
                return
            if tote:
                self._word_versionen_pruefen_ergebnis(tote)

        timer.timeout.connect(_empfangen)
        threading.Thread(target=_suche, name='word-versionen-pruefung',
                         daemon=True).start()
        timer.start()

    def _word_versionen_pruefen_ergebnis(self, tote):
        """Rueckfrage und Loeschen ausschliesslich nach Benutzerbestaetigung."""
        namen = "\n".join("• " + os.path.basename(p) for p in tote[:12])
        if len(tote) > 12:
            namen += f"\n• … und {len(tote) - 12} weitere"
        antwort = QMessageBox.question(
            self, "Verwaiste Word-Versionen",
            f"{len(tote)} Word-Version(en) gehören zu nicht mehr "
            "existierenden Belegen:\n\n" + namen
            + "\n\nDiese Dateien jetzt löschen?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
        if antwort != QMessageBox.Yes:
            return
        # Zwischen Thread-Snapshot und Bestaetigung koennten Belege
        # gespeichert worden sein. Vor dem Loeschen erneut abgleichen.
        try:
            from services.word_import import verwaiste_word_versionen
            weiterhin_verwaist = set(verwaiste_word_versionen(
                getattr(self, 'belege_records', None) or []))
        except Exception:
            return
        geloescht = 0
        for p in tote:
            if p not in weiterhin_verwaist:
                continue
            try:
                os.remove(p)
                geloescht += 1
            except OSError:
                continue
        self.statusBar().showMessage(
            f"{geloescht} verwaiste Word-Version(en) gelöscht.", 6000)

    def _apply_ribbon_config(self):
        """Ribbon-Konfiguration aus den Einstellungen live anwenden
        (Einstellungen → Ribbon → 'Übernehmen & speichern')."""
        tabs = getattr(self, "tabs", None)
        if isinstance(tabs, SidebarShell):
            tabs.zustand_aktualisieren()
            return
        if isinstance(tabs, RibbonShell):
            s = load_settings(include_secrets=False)
            tabs.band_groesse(
                "kompakt" if s.get("ribbon_hoehe") == "kompakt"
                else "normal")
            tabs.configure(load_ribbon_config(s),
                           redundanz=s.get("ribbon_redundanz", True))
            # Band-Abwahl je Tab (Häkchen im Ribbon-Editor-Baum):
            # NACH configure anwenden (configure baut sonst wieder alle
            # Bänder auf).
            self._apply_ribbon_tabs(tabs)
            self._hide_native_buttons_for(tabs._band_sichtbar)

    def _apply_ribbon_tabs(self, shell=None):
        """Nutzer-Einstellungen ('ribbon_tabs' = Band ja/nein je Tab,
        'ribbon_reihenfolge' = Tab-Sortierung, beides Ribbon-Editor) auf
        die Shell anwenden.

        Tab-Sichtbarkeit steuern NUR Rechte + Moduleinstellungen - ein
        abgewählter Tab bekommt kein Band, bleibt aber sichtbar und
        nutzbar (Anforderung: 'die Haken definieren nur, welche Tabs
        ein Ribbon bekommen, nicht sie direkt ausblenden').
        """
        sh = shell or getattr(self, "tabs", None)
        if not isinstance(sh, RibbonShell):
            return
        s = load_settings(include_secrets=False)
        baender = load_ribbon_baender(s)
        # Der Stammdaten-Designer ist zwingend Ribbon-basiert. Ältere
        # Ribbon-Editor-Einstellungen dürfen das Datenband nicht ausblenden.
        baender["Einstellungen"] = True
        baender["Daten"] = True
        for bereich in ("Personal", "Mein Portal", "Übersicht", "Mitarbeiter",
                        "Zeiterfassung", "Urlaub & Krankheit", "Dienstplan",
                        "Abteilungen", "Lohnabrechnung", "Meldungen",
                        "Personal-Einstellungen"):
            baender[bereich] = True
        for bereich in getattr(self, "_stammdaten_extra_tabs", {}).values():
            baender[bereich.title_label.text()] = True
        # apply_band_map matched über ALLE Bandkörper-Titel (Haupt- UND
        # Unterseiten) - je Unterseite eigenes Häkchen im Ribbon-Editor.
        sh.apply_band_map(baender)
        reihenfolge = load_ribbon_reihenfolge(s)
        if reihenfolge:
            sh._apply_tab_order(reihenfolge)

    def _scan_seiten_aktions_buttons(self):
        """Lokale Aktions-Buttons der Module finden, die im
        ausgeklappten Ribbon redundant wären (derselbe Befehl liegt
        im Band). Sidebar-Modus: Liste bleibt unbenutzt."""
        buttons = []
        ueb = getattr(self, "uebersicht_tab", None)
        if not ueb:
            return buttons
        # Übersicht: Aktionsleiste scannen (Neuer Auftrag, Neues Dokument,
        # Stornieren, Löschen, E-Mail, PDF exportieren, Sammelrechnung)
        return [w for view in (ueb, getattr(self, "beleg_dokumente_tab", None))
                if view is not None for w in view.aktionsleiste.findChildren(QPushButton)]

    # ------------------------------------------------------------ Hilfen
    def _vollbild_umschalten(self):
        """F11 wechselt zuverlässig zwischen Vollbild und vorherigem Zustand."""
        glas = getattr(self, "fensterglas", None)
        if glas is not None and glas.arbeitsflaeche_verfuegbar():
            if glas.modus == "macos":
                glas.arbeitsflaeche_umschalten()
                return
            if not glas.arbeitsflaeche_umschalten():
                self.statusBar().showMessage("Arbeitsfläche konnte nicht übernommen werden.", 3500)
            elif glas.arbeitsflaeche_aktiv():
                self.statusBar().showMessage("Bildschirmfüllend mit Glas aktiv · F11 zum Zurückwechseln", 4500)
            else:
                self.statusBar().clearMessage()
            return
        if self.isFullScreen():
            if self._vollbild_vorher_maximiert:
                self.showMaximized()
            else:
                self.showNormal()
        else:
            self._vollbild_vorher_maximiert = self.isMaximized()
            self.showFullScreen()

    def _ticket_glocke_datenschutz(self):
        glocke = getattr(getattr(self, 'tabs', None), 'ticket_bell', None)
        if glocke is not None:
            glocke.privacy_changed()
        kommunikation = getattr(self, "kommunikation_tab", None)
        if kommunikation is not None and hasattr(kommunikation, "privacy_changed"):
            kommunikation.privacy_changed()
        firma=getattr(getattr(self,"settings_tab",None),"firma",None)
        panel=getattr(firma,"mail_panel",None)
        if panel is not None:
            if getattr(self,"_gesperrt",False) or getattr(self,"_logged_out",False):panel.invalidate()
            else:panel.set_company(getattr(firma,"_geladenes_profil",None))
        self._reisehinweise_aktualisieren(force=True)

    def _anwendung_sperren(self):
        from ui.sperrbildschirm import pin_vorbereiten, Sperrbildschirm
        if not pin_vorbereiten(self.session, self):
            return
        self._gesperrt = True
        from ui.designer_host_security import suspend_designers, resume_designers, active_designers, close_designers
        designer_state = suspend_designers(self)
        self._ticket_glocke_datenschutz()
        # Globale Shortcuts dürfen die PIN-Sperre nicht umgehen oder den
        # Fensterzustand unter dem modalen Bildschirm verändern.
        from PySide6.QtGui import QShortcut
        shortcuts = [(s, s.isEnabled()) for s in self.findChildren(QShortcut)]
        for shortcut, _enabled in shortcuts:
            shortcut.setEnabled(False)
        try:
            from PySide6.QtCore import QEventLoop
            screen = Sperrbildschirm(self.session, self)
            self._sperr_overlay = screen
            loop = QEventLoop(screen)
            screen.entsperrt.connect(lambda _ab: loop.quit())
            screen.setGeometry(self.rect())
            screen.show()
            screen.raise_()
            screen.aktiviere_tastatureingabe()
            screen.pin.setFocus()
            try:
                while True:
                    loop.exec()  # Hauptfenster bleibt durch Overlay unbedienbar
                    if not screen.abmelden:
                        break
                    confirmed = (not active_designers(self) or QMessageBox.question(self, "Abmelden",
                            "Es sind noch Dokumenteditoren geöffnet. Beim Abmelden werden deren "
                            "ungespeicherte Änderungen verworfen. Trotzdem abmelden?",
                            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes)
                    if confirmed:
                        # Keep the PIN overlay visible until the main close
                        # actually succeeds; another open form may veto it.
                        close_designers(self, locked_discard=True)
                        self._logged_out = True
                        if self.close():
                            break
                        self._logged_out = False
                    # Logout cancelled: stay locked, do not reveal documents.
                    screen.abmelden = False
                    screen._erlaubt = False
                    screen.aktiviere_tastatureingabe()
                    screen.pin.setFocus()
            finally:
                screen.beende_tastatureingabe()
            screen.hide()
            screen.deleteLater()
            self._sperr_overlay = None
        finally:
            self._gesperrt = False
            if not getattr(self, "_logged_out", False):
                resume_designers(designer_state)
            self._ticket_glocke_datenschutz()
            for shortcut, vorher_an in shortcuts:
                try:
                    shortcut.setEnabled(vorher_an)
                except RuntimeError:
                    pass

    def _logout(self):
        """Abmelden über das Benutzer-Menü: Fenster schließen, main.py
        zeigt danach erneut den Login-Dialog."""
        if self.ask("Abmelden", "Möchten Sie sich wirklich abmelden?"):
            from ui.designer_host_security import close_designers
            if not close_designers(self):
                return
            self._logged_out = True
            self._ticket_glocke_datenschutz()
            if not self.close():
                self._logged_out = False
                self._ticket_glocke_datenschutz()

    def info(self, title, text):
        QMessageBox.information(self, title, text)

    @staticmethod
    def typ_artikel(typ, capital=True):
        from core.doktypen import doktyp
        genus = doktyp(typ).get("genus") or TYP_GENUS.get(typ, "f")
        art = "Der" if genus == "m" else "Die"
        return art if capital else art.lower()

    def error(self, title, text):
        from core.fehlerbericht import record_action
        record_action("Fehlerdialog angezeigt")
        QMessageBox.critical(self, title, text)

    def ask(self, title, text):
        return QMessageBox.question(self, title, text) == QMessageBox.Yes

    @staticmethod
    def _subpages(tabwidget):
        """Unterseiten eines Modul-QTabWidgets für die Sidebar Drill-Downs.

        Jede Seite bekommt einen Scroll-Fallback (wrap_in_scroll), damit
        hohe Panels nicht zusammengequetscht werden. Seiten, die bereits
        eine ScrollArea enthalten (z. B. Einstellungen/Personal) oder
        explizit _no_outer_scroll markieren (verzögerter Dateneditor),
        bleiben unverändert, um doppelte Scrollleisten zu vermeiden.
        """
        if tabwidget is None:
            return []
        from PySide6.QtWidgets import QScrollArea
        # Erst alle Seiten einsammeln: wrap_in_scroll reparentet jedes Widget
        # aus dem QTabWidget heraus, wodurch count() WAEHREND der Iteration
        # schrumpfen wuerde und Seiten verloren gehen wuerden.
        snap = [(tabwidget.widget(i), tabwidget.tabText(i))
                for i in range(tabwidget.count()) if tabwidget.widget(i)]
        out = []
        for w, titel in snap:
            if (getattr(w, "_no_outer_scroll", False)
                    or isinstance(w, QScrollArea) or w.findChild(QScrollArea)):
                out.append((w, titel))
            else:
                out.append((wrap_in_scroll(w), titel))
        return out

    def _firmenprofile_aktualisieren(self, profiles=None, *, aktivieren=False):
        if profiles is None:
            profiles = load_profiles()
        from core.firmen_snapshot import firmenprofil_index
        self.firmenprofile = tuple(p["profil_name"] for p in profiles if p.get("profil_name"))
        self.firmenprofil_index = firmenprofil_index(profiles)
        shell = getattr(self, "tabs", None)
        if shell is None:
            return
        vorher = shell.company_pick.currentText()
        shell.set_companies(self.firmenprofile, load_last_profile_name())
        aktuell = shell.company_pick.currentText()
        shell.set_company_label(aktuell)
        if aktivieren and aktuell and aktuell != vorher:
            self._on_company_changed(aktuell)
        elif aktivieren and getattr(self, "kunden_tab", None) is not None:
            self.kunden_tab.profil_gewechselt(aktuell)
        for view in (getattr(self, "uebersicht_tab", None),
                     getattr(self, "beleg_dokumente_tab", None)):
            if view is not None:
                view._firmenfilter_aktualisieren()
        if aktivieren:
            self._ribbon_buttons_aktualisieren()

    def _on_company_changed(self, name):
        """Firmenauswahl in der Topbar -> Profil in 'Firma & Logo' laden."""
        if not name:
            return
        from ui.designer_host_security import company_change_allowed
        if not company_change_allowed(self, name):
            return
        kommunikation = getattr(self, "kommunikation_tab", None)
        if kommunikation is not None and hasattr(kommunikation, "mail"):
            composer = kommunikation.mail._composer
            if composer is not None and composer.isVisible():
                if QMessageBox.question(self, "Firma wechseln",
                    "Der offene Mailentwurf wird beim Firmenwechsel geschlossen. Fortfahren?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                    old = kommunikation.mail.ctx
                    if old is not None:
                        pick=self.tabs.company_pick
                        pick.blockSignals(True);pick.setCurrentText(old.firma);pick.blockSignals(False)
                    return
            kommunikation.privacy_changed()
        from core.fehlerbericht import record_action
        record_action("Firmenprofil gewechselt")
        firma = (getattr(self.settings_tab, "firma", None)
                 if self.settings_tab else None)
        if firma is not None and hasattr(firma, "_load_profile"):
            firma._load_profile(name)
        save_last_profile_name(name)
        self.tabs.set_company_label(name)
        kunden = getattr(self, "kunden_tab", None)
        if kunden is not None and hasattr(kunden, "profil_gewechselt"):
            kunden.profil_gewechselt(name)
        personal = getattr(self, "personal_tab", None)
        if personal is not None and hasattr(personal, "profil_gewechselt"):
            personal.profil_gewechselt(name)
        for view in (self.uebersicht_tab, getattr(self, "beleg_dokumente_tab", None)):
            if view is not None:
                view.profil_gewechselt()
        view = getattr(self, "kommunikation_tab", None)
        if view is not None and (view.profil is not None or self.tabs.currentWidget() is view):
            view.refresh()
        self._reisehinweise_aktualisieren(force=True)

    def _sync_bon_drucker(self):
        try:
            from settings import load_settings
            drucker = load_settings(include_secrets=False).get("etikettendrucker", "")
        except ImportError:
            drucker = ""
        self.kb_printer_combo.clear()
        if drucker:
            self.kb_printer_combo.addItem(drucker)
            self.kb_printer_combo.setCurrentText(drucker)

    # ------------------------------------------------------ Benutzer-Konto
    def _benutzerprofil_bearbeiten(self):
        """Name/E-Mail des angemeldeten lokalen Benutzers ändern."""
        if not self.session:
            return self.info("Profil", "Keine Anmeldung aktiv.")
        if self.session.quelle != "lokal":
            return self.info(
                "Profil", "Der Benutzer wird über AD/LDAP verwaltet – "
                "das Profil kann hier nicht bearbeitet werden.")
        from core.auth import load_benutzer, save_benutzer
        benutzer = load_benutzer()
        u = next((b for b in benutzer
                  if b.get("login", "").lower()
                  == self.session.login.lower()), None)
        if not u:
            return self.info("Profil", "Benutzerkonto nicht gefunden.")
        dlg = QDialog(self)
        dlg.setWindowTitle("Benutzerprofil bearbeiten")
        fit_to_screen(dlg, 440, 240, min_w=360, min_h=200)
        v = QVBoxLayout(dlg)
        f = QFormLayout()
        e_login = QLineEdit(u.get("login", ""))
        e_login.setEnabled(False)
        e_name = QLineEdit(u.get("name", ""))
        e_email = QLineEdit(u.get("email", ""))
        f.addRow("Login:", e_login)
        f.addRow("Anzeigename:", e_name)
        f.addRow("E-Mail:", e_email)
        v.addLayout(f)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        v.addWidget(bb)
        if dlg.exec() != QDialog.Accepted:
            return
        neuer_name = e_name.text().strip()
        if not neuer_name:
            return self.info("Profil", "Der Anzeigename darf nicht leer "
                                         "sein.")
        u["name"] = neuer_name
        u["email"] = e_email.text().strip()
        save_benutzer(benutzer)
        self.session.name = neuer_name
        self.tabs.set_user(neuer_name, self.session.quelle)
        self.info("Profil", "Benutzerprofil gespeichert.")

    def _passwort_aendern(self):
        """Passwort des angemeldeten lokalen Benutzers ändern."""
        if not self.session:
            return self.info("Passwort", "Keine Anmeldung aktiv.")
        if self.session.quelle != "lokal":
            return self.info(
                "Passwort", "Das Passwort wird über AD/LDAP verwaltet "
                "und kann hier nicht geändert werden.")
        from core.auth import (load_benutzer, save_benutzer, check_pw,
                               _hash_pw)
        benutzer = load_benutzer()
        u = next((b for b in benutzer
                  if b.get("login", "").lower()
                  == self.session.login.lower()), None)
        if not u:
            return self.info("Passwort", "Benutzerkonto nicht gefunden.")
        dlg = QDialog(self)
        dlg.setWindowTitle("Passwort ändern")
        fit_to_screen(dlg, 440, 280, min_w=360, min_h=240)
        v = QVBoxLayout(dlg)
        f = QFormLayout()
        e_alt = QLineEdit(); e_alt.setEchoMode(QLineEdit.Password)
        e_neu = QLineEdit(); e_neu.setEchoMode(QLineEdit.Password)
        e_neu2 = QLineEdit(); e_neu2.setEchoMode(QLineEdit.Password)
        f.addRow("Altes Passwort:", e_alt)
        f.addRow("Neues Passwort:", e_neu)
        f.addRow("Wiederholen:", e_neu2)
        v.addLayout(f)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        v.addWidget(bb)
        while True:
            if dlg.exec() != QDialog.Accepted:
                return
            if not check_pw(e_alt.text(), u.get("salt", ""),
                            u.get("hash", "")):
                self.info("Passwort", "Das alte Passwort ist falsch.")
                continue
            if len(e_neu.text()) < 4:
                self.info("Passwort",
                          "Das neue Passwort muss mindestens 4 Zeichen "
                          "lang sein.")
                continue
            if e_neu.text() != e_neu2.text():
                self.info("Passwort",
                          "Die neuen Passwörter stimmen nicht überein.")
                continue
            break
        salt, h = _hash_pw(e_neu.text())
        u["salt"], u["hash"] = salt, h
        save_benutzer(benutzer)
        self.info("Passwort", "Passwort erfolgreich geändert.")

    def set_kassen_status(self, offen, seit="", bargeld=0.0,
                          card_only=False):
        """Einen gemeinsamen Kassenstatus in der dauerhaften Fußleiste zeigen."""
        from core.format_de import fmt_eur
        badge = getattr(self, "kassen_badge", None)
        if badge is None:
            return
        if offen:
            modus = "Nur Karte" if card_only else "Bargeld: " + fmt_eur(bargeld or 0)
            text = "Kasse geöffnet · " + (modus if card_only else fmt_eur(bargeld or 0))
            kurzinfo = "Kasse geöffnet · " + modus
            if seit:
                kurzinfo += f" · seit {seit}"
        else:
            text = kurzinfo = "Kasse geschlossen"
        badge.setText(text)
        badge.setAccessibleName(kurzinfo)
        badge.setToolTip(kurzinfo)
        farbe = "#4caf7d" if offen else "#e05c5c"
        stil = ("QLabel#kassenBadge { font-size: 11px; font-weight: 600;"
                f" color: {farbe}; background: transparent; border: none; }}")
        if badge.styleSheet() != stil:
            badge.setStyleSheet(stil)
        badge.setVisible(True)

    def _unbearbeitetes_vor_tabwechsel(self, previous):
        """Nur den tatsächlich verlassenen Formularbereich fragen.

        Der RibbonShell meldet den Wechsel erst nach der Navigation; bei
        Abbrechen stellen wir den alten Tab ohne weitere Signalschleife her.
        """
        pages = getattr(self.tabs, '_pages', ())
        if not (0 <= previous < len(pages)):
            return True
        page = pages[previous]
        substack = (page.get('sub') or {}).get('stack')
        if substack is not None and not self._unbearbeitetes_im_bereich(substack.currentWidget()):
            return False
        return self._unbearbeitetes_im_bereich(page.get('orig') or page.get('widget'))

    def _unbearbeitetes_im_bereich(self, root):
        if root is None:
            return True
        widgets = [root] + root.findChildren(QWidget)
        checked = set()
        for widget in widgets:
            for name in ('detail_edit_mode', 'ma_edit_mode', 'lagerort_edit_mode', 'edit_mode'):
                mode = getattr(widget, name, None)
                if mode is None or id(mode) in checked:
                    continue
                checked.add(id(mode))
                fn = getattr(mode, 'pruefe_verlassen', None)
                if callable(fn) and not fn(self):
                    return False
            # Der Daten-Designer hat einen eigenen persistenten Dirty-Status.
            if getattr(widget, '_dirty', False) and hasattr(widget, 'speichern') and hasattr(widget, '_zuruecksetzen'):
                answer = QMessageBox.question(self, 'Ungespeicherte Änderungen',
                    'Die Stammdatenkonfiguration enthält ungespeicherte Änderungen.\n'
                    'Vor dem Wechsel speichern?',
                    QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
                    QMessageBox.Save)
                if answer == QMessageBox.Cancel:
                    return False
                if answer == QMessageBox.Save:
                    if widget.speichern() is False:
                        return False
                else:
                    widget._zuruecksetzen()
        return True

    def _on_tab_changed(self, _idx):
        if getattr(self, '_tabwechsel_wiederherstellen', False):
            return
        # Die Prüfung läuft bereits in setCurrentIndex() der jeweiligen
        # Shell, noch vor dem sichtbaren Wechsel. Nicht hier nachfragen.
        self._letzter_haupttab = self.tabs.currentIndex()
        # Bedienungs-Lags auf dem Mac sichtbar machen, ohne Dokument- oder
        # Personendaten zu protokollieren. Unter 120 ms kein Log-Eintrag.
        pages = getattr(self.tabs, "_pages", [])
        i = self.tabs.currentIndex()
        title = pages[i].get("title", "Tab") if 0 <= i < len(pages) else "Tab"
        from core.fehlerbericht import record_area
        record_area(title)
        with self._perf_log.section(f"Tabwechsel {title}", threshold_ms=120):
            self._on_tab_changed_arbeit(_idx)
        self._perf_log.flush("Langsamer Tabwechsel")

    def _on_tab_changed_arbeit(self, _idx):
        """Refresh nur die ANGEZEIGTE Seite (Lazy Loading).

        Frueher lief hier bei jedem Tab-Wechsel pauschal das refresh()
        aller Module - bei groesseren Datenmengen dauerte jeder
        Klick Sekunden. Datennderungen refreshen ihre Tabs inzwischen
        selbst (ereignisbasiert); hier bleibt nur der Auffrisch-
        Lauf beim Aktivieren einer Seite uebrig.
        """
        pages = getattr(self.tabs, "_pages", [])
        i = self.tabs.currentIndex()
        titel = pages[i].get("title") if 0 <= i < len(pages) else None
        if titel == "Dashboard" and getattr(self, "dashboard_tab", None):
            self.dashboard_tab.refresh()
        elif titel == "Kommunikation":
            self.tabs.currentWidget().refresh()
        elif titel in ("Aufträge", "Finanzen", "Dokumente") and getattr(self, "uebersicht_tab", None):
            self.belege_tree = self._aktive_belegansicht().tree
            # Nur geänderte Belege neu rendern. Das erstmalige Öffnen
            # baut den Baum auf allen Plattformen einmalig auf.
            self._aktive_belegansicht().refresh_bei_aktivierung()
        elif titel == "Kasse" and getattr(self, "kasse_tab", None):
            # Nach dem ersten Aufbau übernimmt die Kasse Änderungen über
            # ihre gezielten Änderungs-Signale. Bei jedem Tabwechsel
            # alle Produktkacheln zu löschen ist unnötig und teuer.
            if not getattr(self.kasse_tab, "_artikel_ansicht_bereit", False):
                self.kasse_tab.refresh_produkte()
        elif titel == "Warenwirtschaft" and getattr(self, "wws_tab", None):
            # Simpel/Erweitert nachziehen (die Shell schaltet beim
            # Eintritt alle Unterseiten-Buttons wieder ein), dann nur
            # das Modul refreshen, das tatsächlich sichtbar ist.
            self._wws_ansicht_anwenden()
            # Der erste Besuch holt genau EINEN vollständigen Stand aller
            # Unterseiten; danach nur noch die jeweils sichtbare Ansicht.
            # Das vermeidet veraltete Daten bei späterer Unterseitennavigation.
            _erstes_wws_laden = getattr(self.wws_tab, "_initial_refresh_pending", False)
            if _erstes_wws_laden:
                self.wws_tab.refresh()
                self.wws_tab._initial_refresh_pending = False
            if self._wws_modus() == "simpel":
                art = getattr(self, "artikelverwaltung_tab", None)
                if art is not None and callable(getattr(art, "refresh", None)):
                    art.refresh()
            elif not _erstes_wws_laden:
                # Nur den aktuell angezeigten WWS-Bereich aktualisieren;
                # .refresh() baute auch Lagerorte, Reports und Journal neu.
                refresh_sichtbar = getattr(self.wws_tab, "refresh_sichtbar", None)
                if callable(refresh_sichtbar):
                    refresh_sichtbar()
                else:
                    self.wws_tab.refresh()
        elif titel == "Kassenverwaltung" \
                and getattr(self, "kassenverwaltung_tab", None):
            self.kassenverwaltung_tab.refresh()
        elif titel == "Reports" and getattr(self, "reports_tab", None):
            self.reports_tab.refresh()
        elif titel == "Personal" and getattr(self, "personal_tab", None):
            # Die Shell lädt ihre gewählte Unterseite bereits beim Öffnen.
            # Nur der Übergang ohne Subpage-Stack benötigt diesen Fallback.
            if not (isinstance(self.tabs, (RibbonShell, SidebarShell))
                    and 0 <= i < len(pages) and pages[i].get("sub")):
                self.personal_tab.refresh_sichtbar()

        # Band immer nachziehen: die Auswahl-/Status-Prädikate hängen an
        # den Seiten, und ein beim Start abgebrochener Kopplungsversuch
        # soll beim ersten Tab-Wechsel heilen, statt die Band-Buttons
        # dauerhaft grau zu lassen.
        try:
            self._ribbon_zustandsquellen(self.tabs)
            zustand = getattr(self.tabs, "zustand_aktualisieren", None)
            if callable(zustand):
                zustand()
        except Exception:
            pass

    def _update_mode_label(self):
        pass                       # kein Modus-Label mehr (Editor-Fenster)

    # ------------------------------------------------ Fenstergeometrie
    def _fenster_geometrie_anwenden(self):
        """Gespeicherte Fenstergeometrie aus ui_state.json anwenden
        (Größe/Position/maximiert). Ungültig/außerhalb aller Screens
        -> nichts tun (fit_to_screen-Fallback bleibt)."""
        st = load_ui_state().get("fenster")
        if not isinstance(st, dict):
            return
        try:
            w = int(st.get("w") or 0)
            h = int(st.get("h") or 0)
            x = st.get("x")
            y = st.get("y")
        except (TypeError, ValueError):
            return
        if w >= self.minimumWidth() and h >= self.minimumHeight():
            self.resize(w, h)
        if isinstance(x, int) and isinstance(y, int):
            probe = QRect(QPoint(x, y), QSize(120, 80))
            on_screen = any(probe.intersects(s.availableGeometry())
                            for s in QGuiApplication.screens())
            if on_screen:
                self.move(x, y)
        if st.get("maximiert") or st.get("glas_arbeitsflaeche"):
            if self.fensterglas is not None:
                # Nie vor dem ersten HWND in das native Windows-Maximum starten:
                # Das wuerde die DWM-Transparenz nach dem Login abdunkeln.
                self.fensterglas.start_arbeitsflaeche_vormerken()
            else:
                self.setWindowState(Qt.WindowMaximized)

    def _fenster_geometrie_speichern(self):
        """Aktuelle Fenstergeometrie in ui_state.json schreiben
        (maximiert: Flag + die Normalgeometrie zum Wiederherstellen)."""
        d = load_ui_state()
        glas = getattr(self, "fensterglas", None)
        vorher = glas.arbeitsflaeche_vorher() if glas is not None else None
        if vorher is not None:
            norm, maximiert = vorher
            d["fenster"] = {"maximiert": maximiert, "glas_arbeitsflaeche": True,
                            "w": norm.width(), "h": norm.height(),
                            "x": norm.x(), "y": norm.y()}
        elif self.windowState() & Qt.WindowMaximized:
            norm = self.normalGeometry()
            d["fenster"] = {"maximiert": True, "w": norm.width(),
                            "h": norm.height(), "x": norm.x(),
                            "y": norm.y()}
        else:
            g = self.geometry()
            d["fenster"] = {"maximiert": False, "w": g.width(),
                            "h": g.height(), "x": self.x(), "y": self.y()}
        save_ui_state(d)

    def _reisehinweise_aktualisieren(self, force=False):
        from services import reise_benachrichtigungen as hinweise
        try:
            meldungen = hinweise.notifications(self)
        except (RuntimeError, ValueError, OSError):
            meldungen = []
        signatur = tuple((e["id"],e.get("beleg_id"),e.get("status"),e.get("firma"))
                         for e in meldungen)
        if not force and signatur==getattr(self,"_reisehinweise_signatur",None):
            return
        self._reisehinweise_signatur=signatur
        glocke=getattr(getattr(self,"tabs",None),"ticket_bell",None)
        update=getattr(glocke,"reise_aktualisieren",None)
        if callable(update):update()
        for view in (getattr(self,"uebersicht_tab",None),getattr(self,"beleg_dokumente_tab",None)):
            update=getattr(view,"reise_hinweise_aktualisieren",None)
            if callable(update):update()
        klient=getattr(getattr(self,"kommunikation_tab",None),"mail",None)
        update=getattr(klient,"reise_hinweise_aktualisieren",None)
        if callable(update):update()

    def _reisehinweise_pruefen(self):
        """Während der freigegebenen Sitzung im Hintergrund alle aktiven Firmenkonten lesen."""
        if getattr(self,"_reisehinweise_job",False):return
        from services import reise_benachrichtigungen as hinweise, aerion_mail
        from ui.aerion_composer import run_job
        import time
        s,accounts,shared=hinweise.collect_sources(self)
        if not s:return
        generation=getattr(self,"_mail_scope_generation",0)
        session=getattr(self,"session",None)
        active=lambda: (not getattr(self,"_gesperrt",False)
                        and not getattr(self,"_logged_out",False)
                        and self.session is session
                        and generation==getattr(self,"_mail_scope_generation",0))
        if not accounts:
            last=getattr(self,"_reisehinweise_legacy_zuletzt",None)
            now=time.monotonic()
            if last and last[0]==s and now-last[1]<120:
                self._reisehinweise_aktualisieren();return
            self._reisehinweise_legacy_zuletzt=(s,now)
            # Kein unerwarteter Legacy-Abruf, wenn ein natives Konto vorhanden ist.
            work=lambda:hinweise.scan_legacy(s,active)
        else:
            work=lambda:hinweise.scan_native(s,accounts,shared,active)
        self._reisehinweise_job=True
        def fertig(result,error):
            self._reisehinweise_job=False
            if active() and aerion_mail.scope(self)==s:
                self._reisehinweise_aktualisieren(force=bool(result))
        run_job(self,work,fertig)

    def reise_benachrichtigung_oeffnen(self, entry):
        from services import reise_benachrichtigungen as hinweise
        aktueller=next((e for e in hinweise.notifications(self) if e["id"]==entry.get("id")),None)
        if aktueller is None:return False
        view=getattr(self,"kommunikation_tab",None)
        if view is None:return False
        self._tab_aktiv_setzen("Kommunikation")
        if self.tabs.currentWidget() is not view:return False
        anzeige=getattr(view.mail,"reise_benachrichtigung_anzeigen",None)
        if not callable(anzeige) or not anzeige(aktueller):return False
        hinweise.mark_seen(self,aktueller["id"])
        return True

    def _reiseantworten_abrufen(self):
        if (getattr(self, '_logged_out', False) or getattr(self, '_gesperrt', False)
                or not self._recht_ok('akt_auftraege_workflow')
                or (self._reiseabruf_thread is not None and self._reiseabruf_thread.is_alive())):
            return
        from core.storage import data_dir
        from services.reisevertrag_postfach import automatische_antworten_abrufen
        quellen = {}
        from services import aerion_mail
        s = aerion_mail.scope(self)
        ident = aerion_mail.receive_preference(s)
        if s and ident:
            profil = next((p for p in load_profiles() if p.get("profil_name") == s.firma), None)
            quellen[s.firma] = False  # no unapproved legacy fallback
            if profil and aerion_mail.darf(self, "akt_mail_lesen"):
                try:
                    generation = getattr(self, "_mail_scope_generation", 0)
                    abruf = aerion_mail._fachvertragsabruf_for(s, ident, profil,
                        active=lambda: not getattr(self,"_gesperrt",False) and not self._logged_out
                        and generation==getattr(self,"_mail_scope_generation",0))
                    # No Qt calls from worker; revocation by the main GUI.
                    def guarded(stand):
                        if getattr(self,"_gesperrt",False) or self._logged_out or generation!=getattr(self,"_mail_scope_generation",0):
                            raise RuntimeError("Mailzugriff gesperrt.")
                        result = abruf(stand)
                        if getattr(self,"_gesperrt",False) or self._logged_out or generation!=getattr(self,"_mail_scope_generation",0):
                            raise RuntimeError("Mailzugriff gesperrt.")
                        return result
                    quellen[s.firma] = guarded
                except aerion_mail.MailError:
                    pass
        self._reiseabruf_thread = threading.Thread(target=automatische_antworten_abrufen,
                                                   args=(data_dir(), quellen), daemon=True)
        self._reiseabruf_thread.start()

    def closeEvent(self, event):
        """Fenstergeometrie sichern, bevor das Fenster weg ist."""
        if getattr(self, "_gesperrt", False) and not getattr(self, "_logged_out", False):
            event.ignore()  # Alt+F4 darf die Sperre nicht umgehen.
            return
        from ui.designer_host_security import close_designers
        if not close_designers(self, locked_discard=bool(getattr(self, "_gesperrt", False)
                                                        and getattr(self, "_logged_out", False))):
            event.ignore()
            return
        if getattr(self.tabs, "is_browser", False) and not self.tabs.close_documents():
            event.ignore()
            return
        firma = getattr(getattr(self, "settings_tab", None), "firma", None)
        if firma is not None and not firma.detail_edit_mode.pruefe_verlassen(self):
            event.ignore()
            return
        try:
            self._fenster_geometrie_speichern()
        except Exception:
            pass
        reise_timer = getattr(self, '_reiseabruf_timer', None)
        if reise_timer is not None:
            reise_timer.stop()
        hinweis_timer=getattr(self,'_reisehinweise_timer',None)
        if hinweis_timer is not None:hinweis_timer.stop()
        self._mail_scope_generation=getattr(self,'_mail_scope_generation',0)+1
        super().closeEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        glas = getattr(self, "fensterglas", None)
        if glas is not None:
            kopf = glas.transparenter_kopf()
            if not kopf.isEmpty():
                # Alpha vollständig löschen statt transparent über die alten
                # Pixel zu malen. Danach zeichnet Qt seine Bedienelemente.
                from PySide6.QtGui import QPainter
                p = QPainter(self)
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
                glas.arbeitsflaeche_malen(p)
                p.fillRect(kopf, glas.kopf_toenung())
                glas.max_hover_zeichnen(p, kopf)
                glas.arbeitsflaechen_rand_malen(p)
                p.end()

    def nativeEvent(self, event_type, message):
        """Windows: WM_NCCALCSIZE/WM_NCHITTEST an den Frameless-Helper
        delegieren (Rand-Resize + Aero-Snap im rahmenlosen Modus)."""
        helper = getattr(self, "_frameless_helper", None)
        if helper is not None:
            res = helper.handle_native_event(event_type, message)
            if isinstance(res, tuple):        # ("ht", HTxxx) NCHITTEST
                return True, res[1]
            if res:                           # sonst behandelte Nachricht
                return True, 0
        return super().nativeEvent(event_type, message)

    def _ist_topbar_drag_flaeche(self, gx, gy):
        """Topbar-Hit-Auswertung für den Frameless-Hit-Test:
        - True  -> freie Topbar-Fläche -> Windows meldet HTCAPTION
                   (Drag MIT Aero-Snap); macOS/Linux nutzen den nativen
                   Drag-Pfad der Shell.
        - 'client' -> interaktives Widget (z. B. Schließen-Button)
                   unter der Maus -> kein Drag, Widget bekommt den Klick.
        - False -> außerhalb der Topbar.
        """
        shell = getattr(self, "tabs", None)
        if shell is None or not hasattr(shell, "topbar"):
            return False
        if not shell.isVisible():
            return False
        pos = shell.topbar.mapFromGlobal(QPoint(gx, gy))
        if not 0 <= pos.x() < shell.topbar.width() \
                or not 0 <= pos.y() < shell.topbar.height():
            return False
        child = shell.topbar.childAt(pos)
        if child is None:
            return True                     # freie Fläche -> Drag/HTCAPTION
        # childAt liefert z. B. das Namens-Label IM anklickbaren
        # Benutzerrahmen. Die gesamte Elternkette entscheidet, nicht das Blatt.
        from PySide6.QtWidgets import QAbstractButton, QComboBox, QLineEdit
        while child is not None and child is not shell.topbar:
            if (isinstance(child, (QAbstractButton, QComboBox, QLineEdit))
                    or child is getattr(shell, "user_btn", None)
                    or child is getattr(shell, "ticket_bell", None)):
                return "client"
            child = child.parentWidget()
        return True

    # ------------------------------------------------------- Ribbon-Aktionen
    def _ribbon_shell_vorbereiten(self, neuer):
        """Ribbon-Shell fertig machen: Band-Buttons mit den Aktionen
        belegen, Bandhöhe/-Konfiguration anwenden, Band-Abwahl aus dem
        Ribbon-Editor ziehen und die Seiten-Buttons der Module synchron.

        Wird beim Start gebraucht (die Ziel-Shell existiert bereits,
        _switch_shell() läuft nicht) UND vom Live-Wechsel - deshalb
        an beiden Stellen NACH Rechten, _ribbon_aktionen und
        _seiten_aktions_buttons aufzurufen.
        """
        # Die Aktions-Map geht direkt an configure() (finalize wird dort
        # genau einmal aufgerufen). Früher entstanden zunächst Hunderte
        # Standard-Buttons, die configure() sofort wieder löschen musste.
        if hasattr(neuer, "personal_navigationsmodus_aktualisieren"):
            neuer.personal_navigationsmodus_aktualisieren()
        for eigenes in getattr(self, '_stammdaten_extra_tabs', {}).values():
            eigenes.actions_host.hide()
        # Bandhöhe aus den Einstellungen (normal/kompakt)
        neuer.band_groesse(
            "kompakt" if load_settings(include_secrets=False).get("ribbon_hoehe") == "kompakt"
            else "normal")
        # Band-Inhalte aus der gespeicherten Ribbon-Konfiguration
        # (Einstellungen -> Ribbon); ohne Konfiguration gilt der
        # Standard. Redundanz-Schalter ebenfalls übernehmen.
        ribbon_einstellungen = load_settings(include_secrets=False)
        band_konfiguration = load_ribbon_config(ribbon_einstellungen)
        if ribbon_einstellungen.get("ribbon_config_explizit") is not True:
            # Historische, teils automatisch geleerte Bänder dürfen die
            # neuen Daten- und Personalbefehle nicht unzugänglich machen.
            # Eine bewusste Änderung im neuen Editor hat dagegen Vorrang.
            for bereich in ("Daten", "Personal", "Mein Portal", "Übersicht", "Mitarbeiter",
                            "Zeiterfassung", "Urlaub & Krankheit", "Dienstplan", "Abteilungen",
                            "Lohnabrechnung", "Meldungen", "Personal-Einstellungen"):
                band_konfiguration.pop(bereich, None)
        neuer.configure(
            band_konfiguration,
            redundanz=load_settings(include_secrets=False).get("ribbon_redundanz", True),
            actions=self._ribbon_aktionen)
        # Band-Abwahl + Tab-Sortierung aus dem Ribbon-Editor
        # (Häkchen = Band ja/nein; Reihenfolge = Drag & Drop im Baum)
        self._apply_ribbon_tabs(neuer)
        # UI-Layout des Designers NACH dem Ribbon-Editor: dessen
        # Reihenfolge würde die Layout-Reihenfolge sonst wieder
        # zurückdrehen (die Datei ist die jüngste Nutzer-Absicht).
        self._apply_ui_layout(neuer)
        # In den Ribbon übernommene Aktionen: originale Buttons in den
        # Modulen ausblenden, solange das Band sichtbar ist; das Signal
        # folgt Tab-Wechsel UND Einklapp-Knopf.
        neuer.band_visible_changed.connect(self._hide_native_buttons_for)
        # Zustand erzwingen: Beim Start hat sich der Tab-Index später
        # nicht geändert - das Signal käme sonst nie und die Seiten-
        # Buttons würden doppelt neben dem Band stehen.
        neuer._update_body_visible()
        self._hide_native_buttons_for(neuer._band_sichtbar)

    def _frameless_anwenden(self, neuer, modus):
        """Rahmenlos-Hebel und Fenster-Flags der Ziel-Shell setzen.

        Möglichst AUFRUFEN, SOLANGE DER WIDGET-BAUM NOCH LEER IST:
        jede setWindowFlags-Rundreise bei vollem Baum kostet ~0,9 s
        (Qt polit den kompletten QSS-Stil aller Seiten neu - gemessen
        beim Profil der Startzeit). Fenster, die vorher sichtbar
        waren, werden nach Flag-Änderungen wieder gezeigt
        (setWindowFlags versteckt sie sonst).
        """
        war_sichtbar = self.isVisible()
        alter_helper = getattr(self, "_frameless_helper", None)
        if alter_helper is not None:
            alter_helper.set_enabled(False)
        if isinstance(neuer, RibbonShell):
            # Neuen Hebel an das aktuelle Hauptfenster binden; erst den
            # Original-Stil sichern, DANN den Rahmen entfernen.
            helper = FramelessHelper(self)
            helper.caption_probe = self._ist_topbar_drag_flaeche
            self._frameless_helper = helper
            if modus == "frameless":
                helper.capture_style()
                if IS_MAC:
                    # macOS: nativer Rahmenlos-Pfad (Ampel-Buttons,
                    # natives Resize + Snap) statt Qt-Flag + Fallbacks
                    neuer.set_frameless(True, native_mac=True)
                    helper.set_enabled(True)
                    neuer.set_mac_traffic_lights(helper.mac_native)
                else:
                    neuer.set_frameless(True)
                    helper.set_enabled(True)
            else:
                neuer.set_frameless(False)
        else:
            # Sicherheitsnetz: Bei der Sidebar muss der
            # FramelessWindowHint garantiert weg (war das Fenster schon
            # mal rahmenlos, setzt setWindowFlags-Wege ihn sonst nicht
            # zurück -> Sidebar ohne native Titelleiste/Close-Button).
            f = self.windowFlags()
            if f & Qt.FramelessWindowHint:
                self.setWindowFlags(f & ~Qt.FramelessWindowHint)
        # Nach JEDEM Flag-Wechsel (Rahmenlos <-> Rahmen): Close-Hint
        # sicherstellen + SC_CLOSE freigeben - der vom System gezeichnete
        # Schließen-Block reagiert sonst nicht mehr (genau das Bild im
        # Ribbon-Modus mit Rahmen).
        if modus != "frameless":
            f = self.windowFlags()
            if not (f & Qt.WindowCloseButtonHint):
                self.setWindowFlags(f | Qt.WindowCloseButtonHint)
            FramelessHelper.close_button_freigeben(self)
        if war_sichtbar:
            self.show()

    def _switch_shell(self, modus):
        """Ansichtsmodus live wechseln (Sidebar <-> Top-Ribbon).

        Baut die Ziel-Shell auf, überträgt Rechte, Module, Firmen-Auswahl
        und Benutzer und springt zum zuletzt aktiven Modul. Die alte
        Shell wird verworfen; die Seiten-Widgets wandern um.
        """
        modus = modus if modus in ("ribbon", "frameless", "browser") else "sidebar"
        if modus == self._ansicht_modus:
            return
        alt = self.tabs
        if getattr(alt, "is_browser", False) and not alt.close_documents():
            return
        glas = getattr(self, "fensterglas", None)
        if glas is not None:
            glas.rahmen_stoppen()
        from core.fehlerbericht import record_action
        record_action("Oberflächenmodus gewechselt")
        aktiv_widget = alt.currentWidget()
        alt.currentChanged.disconnect(self._on_tab_changed)
        neuer = (RibbonShell() if modus in ("ribbon", "frameless")
                 else BrowserShell() if modus == "browser" else SidebarShell())

        # ---- Seiten umhängen (Reihenfolge wie beim ersten Aufbau) ----
        for i in range(alt.count()):
            titel = alt.tabText(i).replace("&&", "&")
            widget = alt.widget(i)
            idx = neuer.addTab(widget, titel)
            # Anzeigename mitnehmen (Designer-Umbenennung) - der
            # Schlüssel (tabText) bleibt ohnehin identisch.
            if hasattr(alt, "tabLabel"):
                alt_label = alt.tabLabel(i)
                if alt_label and alt_label != titel:
                    neuer.setTabLabel(idx, alt_label)
            if hasattr(alt, "_pages"):
                sub = alt._pages[i].get("sub")
                if sub:
                    seiten = [(it["widget"], it["title"])
                              for it in sub["items"]]
                    neuer.defineSubPages(idx, seiten,
                                         start=sub.get("current", 0))

        # ---- Rechte/Module anwenden ----
        self._apply_rights_to_tabs_for(neuer)
        # (Nutzer-Tab-Sichtbarkeit folgt in _apply_rights_to_tabs_for)

        # ---- Topbar-Zustand übernehmen ----
        neuer.set_companies([alt.company_pick.itemText(k)
                             for k in range(alt.company_pick.count())],
                            alt.company_pick.currentText())
        neuer.set_company_label(alt.lbl_title.toolTip())
        neuer.company_changed.connect(self._on_company_changed)
        neuer.logout_requested.connect(self._logout)
        neuer.sperren_requested.connect(self._anwendung_sperren)
        neuer.act_profil.triggered.connect(
            self._benutzerprofil_bearbeiten)
        neuer.act_passwort.triggered.connect(self._passwort_aendern)
        neuer.global_search.connect(self._globale_suche)
        if self.session:
            neuer.set_user(self.session.name, self.session.quelle)

        # ---- Ribbon-Buttons verdrahten ----
        if isinstance(neuer, RibbonShell):
            self._ribbon_shell_vorbereiten(neuer)

        self.tabs = neuer
        install_browser_dialogs(self)
        self.setCentralWidget(neuer)
        # Auswahl-/Status-Signale an den entprellten Ribbon-Refresh
        # koppeln (jetzt klappt window(); finalize lief vor dem
        # Re-Parenting, deshalb hier explizit).
        if isinstance(neuer, RibbonShell):
            try:
                self._ribbon_zustandsquellen(neuer)
            except Exception as exc:
                print(f"Ribbon-Zustandssignale: {exc}")
        neuer.show()        # zentral getauschte Shell explizit zeigen
                            # (setCentralWidget zeigt nicht automatisch)
        # Frameless erst nach setCentralWidget: window() muss das echte
        # Hauptfenster liefern (Flag sonst beim Re-Parenting verloren).
        # Enthält auch das Sicherheitsnetz für die Sidebar (rahmenlos
        # darf sie nie sein) und den Close-Hint nach jeder Flag-Rundreise.
        self._frameless_anwenden(neuer, modus)
        glas = getattr(self, "fensterglas", None)
        if glas is not None:
            glas.ansicht_gewechselt()
        neuer.before_tab_change = lambda old, new: self._unbearbeitetes_vor_tabwechsel(old)
        neuer.before_subpage_change = self._unbearbeitetes_im_bereich
        neuer.currentChanged.connect(self._on_tab_changed)
        alt.deleteLater()
        # Zuvor aktives Modul wieder wählen
        ziel = neuer.indexOf(aktiv_widget) if aktiv_widget else -1
        if ziel >= 0 and neuer.widget(ziel) is aktiv_widget \
                and getattr(neuer, "_pages", [{}])[ziel].get("visible",
                                                             True):
            neuer.setCurrentIndex(ziel)
        else:
            for i in range(neuer.count()):
                if getattr(neuer, "_pages", [{}])[i].get("visible", True):
                    neuer.setCurrentIndex(i)
                    break
            else:
                neuer.setCurrentIndex(0)
        self._ansicht_modus = modus
        self._belegansicht_anwenden()
        # Bei unverändertem Bandzustand gibt es kein neues Signal. Die
        # lokalen Aktionen müssen zur jetzt aktiven Shell passen.
        self._hide_native_buttons_for(self._ribbon_aktions_versteckt())
        for view in (self.uebersicht_tab, getattr(self, "beleg_dokumente_tab", None)):
            if view is not None:
                view._fit_filters()
        for eigenes in getattr(self, "_stammdaten_extra_tabs", {}).values():
            eigenes.actions_host.setVisible(modus == "sidebar")
        # Close-Hint + SC_CLOSE-Freigabe liegen jetzt in
        # _frameless_anwenden() (direkt bei den Flag-Änderungen, nicht
        # erst am Ende - spart beim Start eine zweite teure Rundreise).

        # Statusleiste (Zeile mit 'Ansicht: …' + TSE-Hinweis +
        # Kassen-Badge) bleibt in ALLEN Modi sichtbar – auch rahmenlos,
        # sonst würden TSE-Hinweis und Kassen-Status verschwinden.
        self.statusBar().setVisible(True)
        # Keine dauerhafte, redundante Ansicht-Beschriftung.
        # Kassenzustand und TSE-Badge bleiben eigene Statusbar-Widgets.
        self.statusBar().clearMessage()

    def _hide_native_buttons_for(self, hidden):
        """Originale Aktions-Buttons der Module zeigen/verbergen.

        Im Ribbon-Modus sind die wichtigsten Aktionen ins Menüband
        übernommen; die entsprechenden Buttons in den Modul-Seiten
        werden ausgeblendet (Ribbon-Modus) bzw. wieder angezeigt
        (Sidebar-Modus). Filter/Suche/Kombos bleiben sichtbar, sofern sie
        nicht wie in der Kassenverwaltung im kompakten Band liegen.

        Auswahl-abhängige Buttons (Auftrag/Rechnung-Menü der Übersicht)
        übernimmt _update_buttons() der Übersicht selbst - es fragt den
        Band-Zustand über _ribbon_aktions_versteckt() ab und hält die
        Buttons verborgen, solange das Band sie ersetzt.
        """
        def _set(widgets, show=None):
            for w in widgets:
                if w is not None:
                    w.setVisible(show if show is not None else not hidden)

        ueb = getattr(self, "uebersicht_tab", None)
        if ueb:
            for view in (ueb, getattr(self, "beleg_dokumente_tab", None)):
                if view is not None:
                    view.aktionsleiste.setVisible(not hidden)
            _set([ueb.btn_drucken])
            if hidden:
                # Auswahl-abhängige sofort weg; das Nachführen bei
                # Selektionswechsel macht _update_buttons() selbst
                ueb.btn_bestellung_menu.setVisible(False)
                ueb.btn_rechnung.setVisible(False)
            else:
                # Freigeben und Zustand sofort neu bewerten
                ueb._update_buttons()
        # Lokale Aktions-Buttons der Übersicht (keine Instanz-Attribute):
        # über das Registry-Verzeichnis ausblenden, solange das Band
        # ausgeklappt ist; beim Einklappen kommen alle zurück.
        for w in getattr(self, "_seiten_aktions_buttons", []) or []:
            if w is not None:
                w.setVisible(not hidden)
        kun = getattr(self, "kunden_tab", None)
        if kun:
            # 'Hinzufügen'/'Historie' liegen im Kunden-Band als
            # 'Neu'/'Historie' - wie Speichern/Löschen ohnehin.
            # Die Kundenaktionen existieren nur noch im Band.
            # Auch beim Moduswechsel keine losgelösten Altbuttons anzeigen.
            for b in (kun.b_add, kun.b_save, kun.b_del, kun.b_hist):
                b.hide()
        art = getattr(self, "artikelverwaltung_tab", None)
        if art:
            # 'Artikel anlegen …' liegt als 'Neu / Leeren' im Artikel-Band
            _set([art.b_neu, art.b_save, art.b_del])
            # Bild-Pflege liegt im Band (Gruppe 'Bild')
            _set([getattr(art, "b_foto", None),
                  getattr(art, "b_foto_weg", None)])
        wws = getattr(self, "wws_tab", None)
        if wws:
            # Dynamische Artikel-Aktionszeile (mit '_dyn' markiert):
            # alle Buttons, die das Bestand-Band ebenfalls anbietet
            # (Anlegen/Bearbeiten/Etikett/Mindestbestand/Foto) plus die
            # Buchungen-/Lieferschein-Zeile der Bestand-Seite (dieselbe
            # Gruppe steckt im Modul- UND Bestand-Band).
            dyn = getattr(wws, "_dyn_aktions_buttons", None)
            if callable(dyn):
                try:
                    _set(dyn())
                except Exception:
                    pass
            # Unterseiten: Lagerorte-/Report-Buttons, die ihre Bänder
            # ('Lagerorte'/'WWS-Reports') ebenfalls zeigen ('_dyn').
            unter = getattr(wws, "_dyn_unterseiten_widgets", None)
            if callable(unter):
                try:
                    _set(unter())
                except Exception:
                    pass
            _set([getattr(wws, "b_eti", None),
                  getattr(wws, "b_min", None)])
            # Unterseite 'Lagerjournal': 'Filter zurücksetzen' steht im
            # Journal-Band (Instanz-Attribut self.b_reset).
            _set([getattr(wws, "b_reset", None)])
        self._kv_ribbon_seitensteuerung()
        bon = getattr(self, "bondruck_tab", None)
        if bon:
            _set([getattr(bon, "b_vs", None), getattr(bon, "b_vd", None)])
        per = getattr(self, "personal_tab", None)
        if per:
            # Mitarbeiter-Seite: Aktionszeile ist im Band (Mitarbeiter)
            # enthalten -> im Ribbon-Modus ausblenden (b_del bleibt
            # Kompat-Attribut; die übrigen Buttons tragen b_ma_*).
            # 'Detailansicht' (b_ma_detail) hat KEIN Band-Gegenstück
            # und bleibt deshalb sichtbar.
            _set([getattr(per, "b_ma_neu", None),
                  getattr(per, "b_ma_edit", None),
                  getattr(per, "b_del", None),
                  getattr(per, "b_ma_deak", None)])
            # Zeiterfassung: Stempeluhr-Buttons sind im Portal/Band
            # (Kommen/Gehen) ebenfalls vorhanden -> dort ausblenden.
            _set([getattr(per, "b_zeit_kommen", None),
                  getattr(per, "b_zeit_gehen", None)])
            # Lohnabrechnung: Lauf-Steuerung komplett im Band 'Abrechnung'
            # (früher blieben die Seiten-Buttons sichtbar -> doppelt).
            _set([getattr(per, "b_lohn_berechnen", None),
                  getattr(per, "b_lohn_plausi", None),
                  getattr(per, "b_lohn_freigabe", None),
                  getattr(per, "b_lohn_abschluss", None)])
            # Auch Meldungen, Abwesenheiten und Abteilungen haben jetzt
            # eigene Ribbons. Im Sidebar-Modus bleiben lokale Aktionen
            # als barrierearmer Fallback sichtbar.
            _set([getattr(per, "b_meld_an", None),
                  getattr(per, "b_meld_jahr", None),
                  getattr(per, "b_meld_export", None),
                  getattr(per, "b_urlaub_ok", None),
                  getattr(per, "b_urlaub_no", None),
                  getattr(per, "abt_button_bar", None),
                  getattr(per, "zeit_stundenzettel", None)])

    def _kv_ribbon_seitensteuerung(self):
        kv = getattr(self, "kassenverwaltung_tab", None)
        tabs = getattr(self, "tabs", None)
        umschalten = getattr(kv, "set_ribbon_aktiv", None)
        aktiv = getattr(tabs, "_hat_kassen_command_ribbon", None)
        if callable(umschalten):
            # Die Kassenverwaltung nutzt immer das kompakte Band. Eine
            # bewusst leere Nutzer-Konfiguration reaktiviert keine Duplikate.
            umschalten(bool(callable(aktiv) and aktiv()))

    def _ribbon_aktions_versteckt(self):
        """True, solange das ausgeklappte Menüband die Aktions-Buttons
        der Übersicht ersetzt (Ribbon-/Frameless-Modus, Band offen und
        mit Inhalt). _update_buttons() der Übersicht respektiert das.
        """
        tabs = getattr(self, "tabs", None)
        if isinstance(tabs, SidebarShell):
            return bool(tabs.command_ribbon.has_commands)
        if not isinstance(tabs, RibbonShell):
            return False
        return bool(getattr(tabs, "_band_sichtbar", False))

    def _ribbon_buttons_aktualisieren(self):
        """Enabled-Zustand der Band-Buttons (hat_auswahl, kasse.offen, …)
        nachziehen. Direktaufruf der Auslöser (Auswahlwechsel,
        Kassen-Status, …) - die RibbonShell bündelt die Aufrufe
        entprellt (früher: 150-ms-Poll, jetzt signalgetrieben).
        """
        tabs = getattr(self, "tabs", None)
        if isinstance(tabs, (RibbonShell, SidebarShell)):
            tabs.zustand_aktualisieren()
        self._kv_ribbon_seitensteuerung()

    def _ribbon_zustandsquellen(self, shell):
        """Auswahl-/Status-Signale der Seiten an den entprellten
        Ribbon-Refresh koppeln (einmalig - die Aufrufe landen immer
        bei der JEWILS aktuellen Shell, auch nach Ansichtswechseln).
        Ersetzt den früheren 150-ms-Timer: die Band-Buttons
        (hat_auswahl, kv.offen, …) reagieren jetzt sofort.

        Jede Quelle wird EINZELN gekoppelt und als erledigt gemerkt:
        eine Quelle, die noch nicht bereit ist, darf weder die übrigen
        Quellen noch einen späteren Versuch sperren. Früher wurde das
        'erledigt'-Flag VOR dem Koppeln gesetzt und ein einziger Fehler
        landete still in einem print - danach reagierten die Band-Buttons
        bis zum Neustart auf nichts mehr ('konstant grau', weil die
        Auswahl-Prädikate nie neu ausgewertet wurden)."""
        if getattr(self, "_ribbon_zustand_verdrahtet", False):
            return
        erledigt = getattr(self, "_ribbon_quellen_erledigt", None)
        if erledigt is None:
            erledigt = self._ribbon_quellen_erledigt = set()
        zus = self._ribbon_buttons_aktualisieren
        fehler = []

        def schalte(name, fn):
            """EINE Quelle koppeln - Fehler bleiben lokal und sind beim
            nächsten Aufruf erneut dran."""
            if name in erledigt:
                return
            try:
                fn()
            except Exception as exc:
                fehler.append(f"{name}: {exc}")
                return
            erledigt.add(name)

        def _baum(view, *, bestaetigt=False):
            sel = getattr(view, "auswahlBestaetigt", None) if bestaetigt else None
            if sel is None:
                sel = getattr(view, "itemSelectionChanged", None)
            if callable(getattr(sel, "connect", None)):
                sel.connect(zus)

        def q_uebersicht():
            ueb = getattr(self, "uebersicht_tab", None)
            if ueb is None:
                raise RuntimeError("Aufträge-Seite fehlt")
            _baum(ueb.tree, bestaetigt=True)
            ueb.refresh = self._nachziehen_um(ueb.refresh, zus)
            docs = getattr(self, "beleg_dokumente_tab", None)
            if docs is not None:
                _baum(docs.tree, bestaetigt=True)
                docs.refresh = self._nachziehen_um(docs.refresh, zus)

        def q_kunden():
            kun = getattr(self, "kunden_tab", None)
            if kun is None:
                raise RuntimeError("Kunden-Seite fehlt")
            _baum(kun.tree)

        def q_artikel():
            art = getattr(self, "artikelverwaltung_tab", None)
            if art is None:
                raise RuntimeError("Artikelverwaltung fehlt")
            _baum(art.tree)
            # Auch Bildpflege nachziehen: 'Bild entfernen' steht im
            # Artikel-Band und folgt dem enabled_key 'artikel.bild_da' -
            # ohne Neuberechnung bliebe der Knopf nach dem Wählen eines
            # Bildes grau (kein Selektionssignal, das sonst zuständig ist).
            for meth in ("save_artikel", "delete_artikel", "clear_form",
                         "foto_auswaehlen", "foto_entfernen"):
                if callable(getattr(art, meth, None)):
                    setattr(art, meth,
                            self._nachziehen_um(getattr(art, meth), zus))

        schalte("uebersicht", q_uebersicht)
        schalte("kunden", q_kunden)
        schalte("artikel", q_artikel)
        def q_wws():
            wws = getattr(self, "wws_tab", None)
            if wws is None:
                return                      # Modul nicht geladen
            _baum(getattr(wws, "t_bestand", None))
            # Lieferanten-Baum ist Zustandsquelle für das neue
            # Lieferanten-Band ('lieferant.gewaehlt'): ohne diese Kopplung
            # blieben Bearbeiten/Löschen nach dem Wählen eines Lieferanten
            # dauerhaft grau (kein Selektionssignal, das den Refresh triggert).
            lp = getattr(wws, "panel_lieferanten", None)
            if lp is not None:
                _baum(getattr(lp, "tree", None))
            for meth in ("refresh_bestand", "_set_min", "_etikett_drucken",
                         "_umlagerung_dialog"):
                if callable(getattr(wws, meth, None)):
                    setattr(wws, meth,
                            self._nachziehen_um(getattr(wws, meth), zus))

        def q_kv():
            kv = getattr(self, "kassenverwaltung_tab", None)
            if kv is None:
                return                      # Modul nicht geladen
            ap, gp = kv.abschluss_panel, kv.gruppen_panel
            tp = getattr(kv, "terminals_panel", None)
            pp = getattr(kv, "profile_panel", None)
            sp = getattr(kv, "shortcuts_panel", None)
            for panel in (ap, gp, tp):
                _baum(getattr(panel, "tree", None))
            for panel in (pp, sp):
                combo = getattr(panel, "combo", None)
                if combo is not None:
                    combo.currentIndexChanged.connect(lambda *_: zus())
            profil_signal = getattr(pp, "zustand_geaendert", None)
            if callable(getattr(profil_signal, "connect", None)):
                profil_signal.connect(zus)
            # Kasse öffnen/schließen, Einlage/Entnahme, Z-Bericht:
            # Aktionen, die save_kasse_state() schreiben.
            for panel, methoden in (
                    (ap, ("kasse_oeffnen", "_bewegung", "kassenabschluss",
                          "refresh")),
                    (gp, ("_anlegen", "_abrechnen", "_aendern",
                          "_loeschen", "refresh")),
                    (tp, ("_toggle", "refresh")),
                    (pp, ("_neu", "_speichern", "_loeschen", "refresh")),
                    (sp, ("_neu", "_speichern", "_loeschen", "refresh"))):
                if panel is None:
                    continue
                for meth in methoden:
                    if callable(getattr(panel, meth, None)):
                        setattr(panel, meth,
                                self._nachziehen_um(getattr(panel, meth),
                                                    zus))

        def q_kasse():
            kas = getattr(self, "kasse_tab", None)
            if kas is None:
                return                      # Modul nicht geladen
            # POS: Öffnen/Schließen (über KV) + Verkauf finalisiert
            # (_finalisieren -> _update_status) ändern den Kassen-State.
            for meth in ("_finalisieren", "_kasse_toggle", "_update_status"):
                if callable(getattr(kas, meth, None)):
                    setattr(kas, meth,
                            self._nachziehen_um(getattr(kas, meth), zus))

        schalte("wws", q_wws)
        schalte("kassenverwaltung", q_kv)
        schalte("kasse", q_kasse)
        # Kopplungs-Schutz erst NACH vollständigem Erfolg setzen -
        # sonst wäre der Versuch für den Rest der Sitzung gesperrt.
        self._ribbon_zustand_verdrahtet = not fehler
        if fehler and fehler != getattr(self, "_ribbon_zustand_fehler", None):
            self._ribbon_zustand_fehler = list(fehler)
            print("Ribbon-Zustandssignale: " + "; ".join(fehler))
        elif not fehler:
            self._ribbon_zustand_fehler = None

    @staticmethod
    def _nachziehen_um(orig, zus):
        """Methode einwickeln: erst Original, dann entprellter
        Ribbon-Refresh (idempotent, billig). Bei erneutem Verdrahten
        (Ansichtswechsel) wird bis zur Grundmethode entpackt, damit
        sich keine Wrapper-Ketten stapeln.

        Wird als echte gebundene Methode (types.MethodType) zurück-
        gegeben, falls `orig` eine gebundene Methode ist. Eine reine
        Funktion im Instance-__dict__ führt bei PySide6 connect()
        zu "SystemError ... 'function' object has no attribute
        'im_func'" (isMethodDecorator in qobjectconnect.cpp)."""
        roh = orig
        while hasattr(roh, "_ribbon_roh"):
            roh = roh._ribbon_roh

        def wrapper(_selbst=None, *a, _roh=roh, _zus=zus, **kw):
            erg = _roh(*a, **kw)
            try:
                _zus()
            except Exception:
                pass
            return erg
        wrapper._ribbon_roh = roh
        empf = getattr(orig, "__self__", None)
        if empf is not None:
            return types.MethodType(wrapper, empf)
        return wrapper

    def _recht_ok(self, recht):
        """Ein Rechts-Key ODER eine Alternative aus Rechts-Keys prüfen.

        Einige Tabs nehmen ein Recht aus mehreren Kandidaten (z. B.
        'Warenwirtschaft': tab_warenwirtschaft ODER tab_artikel), weil
        die Artikelverwaltung in dieses Modul gewandert ist."""
        if isinstance(recht, (list, tuple, set)):
            return any(self.session.darf(r) for r in recht)
        return self.session.darf(recht)

    def _apply_rights_to_tabs_for(self, shell):
        """Rechte + Modul-Sichtbarkeit auf eine Shell anwenden.

        Modulkonfiguration einmal pro Durchlauf lesen. Die Live-Änderungen
        bleiben erhalten, weil jeder erneute Rechte-Abgleich neu lädt.
        """
        moduleinstellungen = load_settings(include_secrets=False)
        for i in range(shell.count()):
            titel = shell.tabText(i).replace("&&", "&")
            ok = True
            recht = self.TAB_RECHT.get(titel)
            if recht and self.session and not self._recht_ok(recht):
                ok = False
            if ok:
                ok = self._modul_aktiv_fuer(titel, moduleinstellungen)
            shell.setTabVisible(i, ok)
        # Nutzer-Einstellung (Ribbon-Editor) zuletzt - nur wo kein Recht
        # dazwischenfunkt (die App-Logik oben hat Vorrang).
        self._apply_ribbon_tabs(shell)
        # UI-Layout des Designers ganz zuletzt: es ist die jüngste
        # Nutzer-Absicht (Sichtbarkeit, Reihenfolge, Name, Bandhöhe).
        self._apply_ui_layout(shell)

    # ------------------------------------------ UI-Layout (PySide6 Designer)
    def _ui_layout_laden(self, neu=False):
        """UI-Layout (ui_layout.json) holen - einmal pro Prozess, damit
        der Start nur EINE kleine JSON liest (Performance-Vorgabe).

        Fehlerhafte Dokumente kommen NICHT zur Anwendung und werden in
        der Statuszeile gemeldet (Regel: Ausfälle sichtbar machen)."""
        if neu or getattr(self, "_ui_layout", None) is None:
            import core.ui_layout as ui_layout
            layout, probleme = ui_layout.lesen()
            self._ui_layout = layout
            self._ui_layout_probleme = list(probleme)
        return (self._ui_layout,
                list(getattr(self, "_ui_layout_probleme", [])))

    def _layout_seiten_erzeugen(self):
        """NEUE Seiten aus dem UI-Layout anlegen (Typ 'tabelle').

        Einmaliger Aufruf VOR der Rechte-Anwendung: Der Designer legt
        Tabs mit Quelle, Spalten, Filtern und eigenen Formeln an, die
        Software baut daraus hier ein Tab - ohne Codeänderung. Die
        stabile ID aus dem Dokument wird zum Tab-Schlüssel, der
        Anzeigename (``titel``) hängt nur an der Darstellung; damit
        greifen Rechte, Reihenfolge, Icons und das Band weiterhin am
        Designer-Eintrag.

        Geschwindigkeit: Das Gerüst entsteht sofort, die Daten werden
        erst gelesen, wenn der Nutzer den Tab betritt (lazy) - der
        Start zahlt nur den kleinen Layout-Header.

        Nicht angelegte Seiten werden GEMELDET, nie still
        übersprungen (Projektregel: Ausfälle sichtbar machen)."""
        probleme = []
        if getattr(self, "_layout_seiten", None) is not None:
            return probleme                  # schon angelegt (idempotent)
        self._layout_seiten = {}
        self._ui_layout_seiten_probleme = probleme
        layout, _datei_probleme = self._ui_layout_laden()
        if not layout:
            return probleme
        import core.ui_layout as ui_layout
        from tabs.tabellen_seite import QUELLEN_LESER, TabellenSeite
        # Vorhandene Tab-Schlüssel: eine eigene Seite darf keinen davon
        # übernehmen (sonst hingen Rechte/Band/Icons an zwei Seiten).
        belegte = {self.tabs.tabText(i) for i in range(self.tabs.count())}
        for eintrag in ui_layout.seiten(layout):
            sid = str(eintrag.get("id") or "").strip()
            typ = eintrag.get("typ", "fest")
            if typ == "fest":
                continue
            if typ == "dashboard":
                probleme.append(
                    f"Seite {sid!r} (Typ 'dashboard') wird noch nicht "
                    f"angelegt - bitte im Designer entfernen")
                continue
            if typ != "tabelle":
                probleme.append(
                    f"Seite {sid!r}: unbekannter Seitentyp {typ!r} - "
                    f"Seite nicht angelegt")
                continue
            if not sid or sid in SEITEN_WERKZEUGE or sid in belegte \
                    or sid in self._layout_seiten:
                probleme.append(
                    f"Seite {sid!r}: ID ist schon vergeben (andere Seite "
                    f"oder Modul-Schlüssel) - Seite nicht angelegt")
                continue
            quelle = eintrag.get("quelle")
            if quelle not in QUELLEN_LESER:
                probleme.append(
                    f"Seite {sid!r}: Datenquelle {quelle!r} ist dieser "
                    f"Software nicht bekannt - Seite nicht angelegt")
                continue
            try:
                widget = TabellenSeite(self, eintrag)
            except Exception as exc:         # noqa: BLE001
                probleme.append(
                    f"Seite {sid!r} konnte nicht gebaut werden: {exc}")
                continue
            idx = self.tabs.addTab(widget, sid)
            titel = str(eintrag.get("titel") or "").strip() or sid
            self.tabs.setTabLabel(idx, titel)
            self._layout_seiten[sid] = widget
            recht = eintrag.get("rechte")
            if recht:
                # Recht NUR einschränkend zulassen (nie aufweichen):
                # _apply_rights_to_tabs_for prüft es ohnehin als Hürde.
                self.TAB_RECHT[sid] = recht
        return probleme

    def _eigene_stammdaten_bereiche_aktualisieren(self):
        """Vom Daten-Designer definierte Stammdatenbereiche als echte Tabs zeigen.

        Die Identität basiert auf einer UUID und nicht auf dem Anzeigetitel;
        Umbenennen ändert daher weder gespeicherte Datensätze noch Tab-Rechte.
        """
        from core.stammdaten_bereiche import laden as bereiche_laden
        from ui.stammdaten_generic_tab import EigeneStammdatenTab
        from ui.ribbon import RIBBON_GROUPS, A
        from core.auth import AKTIONS_RECHTE
        if not hasattr(self, '_stammdaten_extra_tabs'):
            self._stammdaten_extra_tabs = {}
        areas=bereiche_laden()
        active={x['id'] for x in areas}
        for ident in list(self._stammdaten_extra_tabs):
            if ident in active:
                continue
            widget = self._stammdaten_extra_tabs.pop(ident)
            index = self.tabs.indexOf(widget)
            if index >= 0:
                self.tabs.setTabVisible(index, False)
            # Das ausgeblendete Widget bleibt bis zum nächsten Neuaufbau
            # der Shell im Stack. Es ist weder navigierbar noch aktiv.
            old_title = widget.title_label.text()
            self.TAB_RECHT.pop(old_title, None)
            RIBBON_GROUPS.pop(old_title, None)
            for suffix in ('neu','bearbeiten','speichern','loeschen','aktualisieren','spalten'):
                AKTIONS_RECHTE.pop(ident + '.' + suffix, None)
        for entry in areas:
            ident=entry['id']
            titel=entry['name']
            widget=self._stammdaten_extra_tabs.get(ident)
            # Eigene Bereiche bekommen standardmaessig ein funktionsfaehiges
            # Ribbon, mit denselben Aktionsschluesseln wie Systemmodule.
            RIBBON_GROUPS[titel] = [
                {"titel": "Datensaetze", "aktionen": [
                    A("Neu", "plus", ident+".neu"),
                    A("Bearbeiten", "edit", ident+".bearbeiten", size="small"),
                    A("Speichern", "save", ident+".speichern", size="small"),
                    A("Loeschen", "trash", ident+".loeschen", size="small"),
                    A("Aktualisieren", "refresh", ident+".aktualisieren", size="small"),
                ]},
                {"titel": "Ansicht", "aktionen": [
                    A("Spalten", "grid", ident+".spalten", size="small"),
                ]},
            ]
            for suffix in ('neu','bearbeiten','speichern','loeschen','aktualisieren','spalten'):
                AKTIONS_RECHTE[ident+'.'+suffix] = (
                    'akt_loeschen' if suffix=='loeschen' else 'tab_einstellungen')
            if widget is None:
                widget=EigeneStammdatenTab(ident,titel,self)
                self._stammdaten_extra_tabs[ident]=widget
                index=self.tabs.addTab(widget,titel)
                self.TAB_RECHT[titel]='tab_einstellungen'
                self.tabs.setTabVisible(index,True)
            else:
                widget.title_label.setText(titel)
                index=self.tabs.indexOf(widget)
                if index>=0 and hasattr(self.tabs,'setTabLabel'):
                    self.tabs.setTabLabel(index,titel)
                elif index>=0 and hasattr(self.tabs,'setTabText'):
                    self.tabs.setTabText(index,titel)
                widget.refresh()
        # Auch unmittelbar nach 'Neuer Bereich' (ohne Neustart) wird das
        # neue Band eingebunden, die veraltete Schaltflaeche verschwindet.
        if hasattr(self, '_ribbon_aktionen') and isinstance(self.tabs, RibbonShell):
            self._ribbon_aktionen = self._ribbon_actions()
            self.tabs.finalize(self._ribbon_aktionen)
            for widget in self._stammdaten_extra_tabs.values():
                widget.actions_host.hide()

    def _ui_layout_melden(self, probleme, quelle="UI-Layout"):
        if not probleme:
            return
        text = f"{quelle}: {probleme[0]}"
        if len(probleme) > 1:
            text += f" (+{len(probleme) - 1} weitere)"
        try:
            self.statusBar().showMessage(text, 12000)
        except Exception:        # noqa: BLE001 - Meldung nie crashen
            pass
        print(text)

    def _apply_ui_layout(self, shell=None):
        """Seiten- und Band-Einstellungen aus dem UI-Layout anwenden.

        Reihenfolge der Prüfungen:
        1. Bandhöhe (freier Pixel-Wert des Designers)
        2. Sichtbarkeit  -> nur EINSCHRÄNKEN, nie Rechte aufweichen
        3. Anzeigename   -> nur Anzeige, der Schlüssel bleibt stabil
        4. Reihenfolge   -> nur die genannten Seiten tauschen untereinander

        Ein Eintrag, den die Software nicht kennt, wird GEMELDET statt
        stillschweigend übersprungen."""
        import core.ui_layout as ui_layout
        shell = getattr(self, "tabs", None) if shell is None else shell
        if shell is None:
            return
        layout, probleme = self._ui_layout_laden()

        # 1) Bandhöhe ---------------------------------------------------
        hoehe, maximum = ui_layout.band_werte(layout)
        if hasattr(shell, "set_bandhoehe"):
            shell.set_bandhoehe(hoehe, maximum)

        # 1b) Eigene Kacheln des Dashboards (Typ kpi/liste/tabelle/
        #     diagramm/text) - idempotent, füllen erst beim Sichtbar-
        #     werden der Seite, damit der Start unberührt bleibt.
        if getattr(self, "dashboard_tab", None) is not None:
            try:
                self.dashboard_tab.eigene_kacheln_anwenden(
                    ui_layout.kacheln(layout))
            except Exception as exc:        # noqa: BLE001
                probleme.append(
                    f"Eigene Dashboard-Kacheln nicht anlegbar: {exc}")

        # 1c) Widget-Überschreibungen und Struktur-Eingriffe (das ist der
        #     visuelle Teil des Designers: Text, Sichtbarkeit, Mindest-
        #     größen, Einfügen/Entfernen/Verschieben). Ohne Einträge
        #     kostet der Aufruf nichts (kein Baum-Lauf).
        try:
            from ui import layout_spiegel
            layout_spiegel.anwenden(layout, self, probleme, besitzer=self)
        except Exception as exc:            # noqa: BLE001
            probleme.append(f"Widget-Überschreibungen nicht anwendbar: {exc}")

        # Seiten des Layouts auflösen -----------------------------------
        # Eigene Seiten (Typ 'tabelle'/'dashboard') kommen aus
        # _layout_seiten_erzeugen(); schlägt der Aufbau fehl, steht der
        # Grund bereits in _ui_layout_seiten_probleme und wird unten
        # übernommen - hier nicht doppelt melden.
        genannt = []          # (EINTRAG, widget) in Layout-Reihenfolge
        eigene = getattr(self, "_layout_seiten", None) or {}
        for eintrag in ui_layout.seiten(layout):
            sid = eintrag.get("id")
            typ = eintrag.get("typ", "fest")
            if typ != "fest":
                widget = eigene.get(sid)
                if widget is None:
                    continue                 # Grund schon gemeldet
                if shell.indexOf(widget) < 0:
                    probleme.append(
                        f"Seite {sid!r} ist nicht (mehr) in dieser "
                        f"Ansicht vorhanden - Eintrag übersprungen")
                    continue
                genannt.append((eintrag, widget))
                continue
            attr = SEITEN_WERKZEUGE.get(sid)
            widget = getattr(self, attr, None) if attr else None
            if widget is None or shell.indexOf(widget) < 0:
                probleme.append(
                    f"Seite {sid!r} kennt diese Software nicht - "
                    f"Eintrag übersprungen")
                continue
            genannt.append((eintrag, widget))

        # Fehler der Seiten-Erzeugung (unbekannte Quelle, ID-Konflikt …)
        probleme.extend(getattr(self, "_ui_layout_seiten_probleme", []))

        # 2) Sichtbarkeit + Name ---------------------------------------
        for eintrag, widget in genannt:
            idx = shell.indexOf(widget)
            if "titel" in eintrag and eintrag["titel"]:
                shell.setTabLabel(idx, eintrag["titel"])
            # Recht aus dem Layout darf NUR einschränken (Sicherheit:
            # ein Modul sichtbar machen, das die App versteckt, ginge
            # nicht - die Module prüfen ihre Rechte selbst).
            recht = eintrag.get("rechte")
            if recht and self.session and not self._recht_ok(recht):
                shell.setTabVisible(idx, False)
                continue
            if "sichtbar" in eintrag:
                bislang = True
                seitenliste = getattr(shell, "_pages", None)
                if seitenliste and 0 <= idx < len(seitenliste):
                    bislang = seitenliste[idx].get("visible", True)
                shell.setTabVisible(idx,
                                    bool(bislang and eintrag["sichtbar"]))

        # 3) Reihenfolge: nur die genannten Seiten tauschen untereinander
        #    (alles andere behält seinen Platz - vorhersehbar) -----------
        # WICHTIG: nicht mit shell.widget() arbeiten - defineSubPages
        # ersetzt den Original-Controller durch einen Container, die
        # Seiten-Liste (_pages) ist aber immer identisch.
        seitenliste = getattr(shell, "_pages", None)
        genannt_eintraege = []
        slots = []
        for eintrag, widget in genannt:
            idx = shell.indexOf(widget)
            if 0 <= idx < len(seitenliste):
                slots.append(idx)
                genannt_eintraege.append(seitenliste[idx])
        if slots:
            aktuell = list(seitenliste)
            ziel = list(aktuell)
            for pos, eintrag_seite in zip(sorted(slots), genannt_eintraege):
                ziel[pos] = eintrag_seite
            if ziel != aktuell:
                for z_idx, eintrag_seite in enumerate(ziel):
                    if seitenliste[z_idx] is eintrag_seite:
                        continue
                    akt = next((k for k, q in enumerate(seitenliste)
                                if q is eintrag_seite), -1)
                    if akt >= 0:
                        shell.move_tab(akt, z_idx)

        # Fehlerliste für die Oberfläche festhalten (Dateiprobleme aus
        # _ui_layout_laden PLUS die hier gefundenen Seiteneinträge).
        self._ui_layout_meldungen = list(probleme)
        self._ui_layout_melden(probleme)

    def _apply_rights_to_tabs(self):
        """Rechte + Modul-Sichtbarkeit auf die aktuelle Shell anwenden."""
        self._apply_rights_to_tabs_for(self.tabs)
        self._belegansicht_anwenden()

    def _aktive_belegansicht(self):
        docs = getattr(self, "beleg_dokumente_tab", None)
        if docs is not None and self.tabs.currentWidget() is docs:
            return docs
        return self.uebersicht_tab

    def _belegansichten_refresh(self, *_):
        """Nur die sichtbare Belegansicht sofort aktualisieren.

        Finanzen und Dokumente verwenden zwei unterschiedliche Filter- und
        Baumzustände. Beim Speichern beide vollständigen Qt-Modelle neu
        aufzubauen, obwohl nur eines sichtbar ist, verursacht unnötige Arbeit.
        Eine nicht sichtbare Ansicht wird beim nächsten Tabwechsel zwingend
        aktualisiert; auch ein späterer expliziter refresh() bleibt möglich.
        """
        docs = getattr(self, "beleg_dokumente_tab", None)
        views = (self.uebersicht_tab, docs)
        tabs = getattr(self, "tabs", None)
        sichtbar = tabs.currentWidget() if tabs is not None else None
        for view in views:
            if view is None:
                continue
            if view is sichtbar:
                view.refresh()
            else:
                view._beleg_refresh_ausstehend = True
        self.belege_tree = self._aktive_belegansicht().tree

    def _belegansicht_anwenden(self, *, refresh=True):
        docs = getattr(self, "beleg_dokumente_tab", None)
        if docs is None:
            return
        owner = getattr(self, "settings_tab", None)
        cfg = owner.settings if owner is not None else load_settings(include_secrets=False)
        getrennt = cfg.get("auftraege_getrennte_tabs", False)
        idx = self.tabs.indexOf(docs)
        sichtbar = self.session is None or self._recht_ok("tab_uebersicht")
        self.tabs.setTabLabel(self.tabs.indexOf(self.uebersicht_tab), "Finanzen" if getrennt else "Aufträge")
        if not getrennt and self.tabs.currentWidget() is docs:
            self.tabs.setCurrentIndex(self.tabs.indexOf(self.uebersicht_tab))
        self.tabs.setTabVisible(idx, bool(getrennt and sichtbar and cfg.get("rechnungen", True)))
        # Während des Logins sind beide Listen noch unsichtbar. Ein
        # vollständiger Refresh würde sie unnötig zweimal aufbauen.
        if refresh:
            self._belegansichten_refresh()

    def _modul_aktiv_fuer(self, titel, einstellungen=None):
        """Ist das Modul des Tabs in den Einstellungen aktiviert?

        Ein direkter Aufruf bleibt dynamisch; die Haupttab-Schleife kann
        dieselbe Konfiguration ohne wiederholte SQLite-/Keyring-Abfragen
        anreichen.
        """
        if titel in IMMER_SICHTBAR:
            return True
        benoetigt = MODUL_TABS.get(titel)
        if benoetigt is None:
            return True
        if einstellungen is None:
            einstellungen = load_settings(include_secrets=False)
        from settings import modul_aktiv
        return any(modul_aktiv(m, einstellungen) for m in benoetigt)

    def _tab_aktiv_setzen(self, titel):
        """Zum Modul mit dem Titel springen (falls sichtbar)."""
        for i in range(self.tabs.count()):
            if self.tabs.tabText(i).replace("&&", "&") == titel:
                if getattr(self.tabs, "_pages", [{}])[i].get("visible",
                                                             True):
                    self.tabs.setCurrentIndex(i)
                return

    def _setze_bondruck_modus(self, modus):
        """Bondruck-Modus umschalten (Kassenbon/Parkticket/Freitext/
        Designer) und zum Bondruck-Modul springen."""
        if not getattr(self, "bondruck_tab", None):
            return
        self.bondruck_tab.modus_combo.setCurrentText(modus)
        self._tab_aktiv_setzen("Bondruck")

    # -------------------------------- Warenwirtschaft: Simpel/Erweitert
    def _wws_erweitert_erlaubt(self):
        """Der Umschalter 'Erweitert' setzt das Recht auf die volle
        Warenwirtschaft voraus; 'tab_artikel' allein genügt nur für den
        Simpel-Modus (nur Artikel-Stamm)."""
        if not self.session:
            return True
        return self.session.darf("tab_warenwirtschaft")

    def _wws_modus(self):
        """Aktive Ansicht des Moduls Warenwirtschaft: 'simpel' zeigt
        nur die (frühere) Artikelverwaltung, 'erweitert' das gesamte
        Modul. Liegt 'wws_ansicht' in den Einstellungen, gilt es (bei
        fehlendem Recht zurückgestuft); sonst entscheidet das WWS-Modul
        - bestehende Installationen landen damit wie bisher im
        erweiterten Modul."""
        from core.storage import data_dir
        profile = data_dir()
        gespeichert = getattr(self, "_wws_modus_cache", None)
        if getattr(self, "_wws_cache_profil", None) != profile:
            gespeichert = None
        if gespeichert is None:
            settings = load_settings(include_secrets=False)
            gespeichert = settings.get("wws_ansicht") or (
                "erweitert" if settings.get("warenwirtschaft") else "simpel")
            self._wws_modus_cache = gespeichert
            self._wws_cache_profil = profile
        if gespeichert == "simpel":
            return "simpel"
        if gespeichert == "erweitert":
            return "erweitert" if self._wws_erweitert_erlaubt() else "simpel"
        return "erweitert" if gespeichert == "erweitert" else "simpel"

    def _setze_wws_modus(self, modus):
        """Ansicht des Moduls Warenwirtschaft umschalten (Ribbon-Eintrag
        'Simpel'/'Erweitert'), Auswahl speichern und Unterseite
        nachziehen.

        Jede Abbruchursache wird in der Statusleiste benannt: früher
        verschwand sowohl ein fehlendes Recht als auch ein fehlgeschla-
        genes Speichern in einem 'except: pass' - aus Nutzersicht tat
        der Knopf dann schlicht nichts (und die gespeicherte Ansicht
        blieb unverändert)."""
        import time
        _start_wws = time.perf_counter()
        modus = "erweitert" if modus == "erweitert" else "simpel"
        if self._wws_modus() == modus:
            return  # kein SQLite-Schreiben für erneuten Klick
        if modus == "erweitert" and not self._wws_erweitert_erlaubt():
            # Gespeicherte Präferenz NICHT überschreiben - sonst ist sie
            # verloren, sobald das Recht erteilt wird.
            self._wws_modus_hinweis(
                "Ansicht 'Erweitert' nicht möglich - das Recht "
                "'tab_warenwirtschaft' fehlt.")
            return
        # Vor dem Ansichtswechsel den aktuellen Artikel sowie Suche
        # erfassen. Beide Tabellen behalten ihren individuellen
        # Lagerortfilter; die gemeinsame Suchanfrage wird übertragen.
        _wws_zustand = None
        _wws = getattr(self, "wws_tab", None)
        if _wws is not None and hasattr(_wws, "ansichtszustand"):
            _wws_zustand = _wws.ansichtszustand(self._wws_modus())
        # UI-Umschalter benötigen keine Secrets und dürfen nicht auf
        # Windows Credential Manager warten.
        # Keine umfangreiche settings-Datenstruktur lesen/neu schreiben:
        # ein Moduswechsel betrifft nur ein bis zwei skalare Werte.
        changes = {"wws_ansicht": modus}
        if modus == "erweitert":
            changes["warenwirtschaft"] = True
        try:
            from core.storage import update_scalar_fields, SETTINGS_PATH
            update_scalar_fields(SETTINGS_PATH, changes)
        except Exception as exc:
            self._wws_modus_hinweis(
                f"Ansicht '{modus}' konnte nicht gespeichert werden: {exc}")
            return
        self._perf_log.record("WWS - Einstellungen speichern",
                              (time.perf_counter() - _start_wws) * 1000)
        self._wws_modus_cache = modus
        from core.storage import data_dir
        self._wws_cache_profil = data_dir()
        if self._wws_modus() != modus:
            self._wws_modus_hinweis(
                f"Ansicht '{modus}' konnte nicht aktiviert werden.")
            return
        self._wws_modus_hinweis("")
        _navigation_start = time.perf_counter()
        self._wws_ansicht_anwenden()
        self._perf_log.record("WWS - Navigation und Ribbon",
                              (time.perf_counter() - _navigation_start) * 1000,
                              threshold_ms=10)
        # Nur die durch den Ribbon-Wechsel neu sichtbare Unterseite
        # aktualisieren, nicht das komplette WWS-Modul.
        _refresh_start = time.perf_counter()
        idx, _page = self._wws_seite()
        if idx is not None and self.tabs.currentIndex() == idx:
            fn = getattr(self.wws_tab, "refresh_sichtbar", None)
            if callable(fn):
                fn()
        if _wws is not None and hasattr(_wws, "ansichtszustand_uebernehmen"):
            _wws.ansichtszustand_uebernehmen(modus, _wws_zustand)
        self._perf_log.record("WWS - Sichtbare Tabelle aktualisieren",
                              (time.perf_counter() - _refresh_start) * 1000,
                              threshold_ms=10)
        self._perf_log.record("WWS - Wechsel inklusive Navigation",
                              (time.perf_counter() - _start_wws) * 1000)
        self._perf_log.flush("WWS-Ansichtswechsel")

    def _wws_modus_hinweis(self, text):
        """Meldung zur WWS-Ansicht in der Statusleiste (leerer Text
        räumt die Meldung). Fehler sollen sichtbar bleiben, nicht in
        einem 'except: pass' verschwinden."""
        try:
            bar = self.statusBar()
            if text:
                bar.showMessage(text, 8000)
            else:
                bar.clearMessage()
        except Exception:
            pass

    def _wws_seite(self):
        """(Index, Seiten-Dict) des Moduls Warenwirtschaft, sonst None."""
        pages = getattr(self.tabs, "_pages", [])
        i = next((k for k, p in enumerate(pages)
                  if p.get("title") == "Warenwirtschaft"), -1)
        return (i, pages[i]) if i >= 0 else (None, None)

    def _wws_ansicht_anwenden(self):
        """Unterseiten-Navigation des Moduls dem Modus anpassen.

        Simpel: nur die Unterseite 'Artikel' ist erreichbar. Erweitert:
        alle WWS-Unterseiten außer 'Artikel' - 'Bestand' ersetzt die
        Simpel-Seite und wird beim Umschalten geöffnet.
        Wird beim Betreten des Moduls erneut aufgerufen, weil beide
        Shells beim Eintritt alle Unterseiten-Buttons einschalten."""
        if not getattr(self, "wws_tab", None):
            return
        i, p = self._wws_seite()
        if p is None:
            return
        sub = p.get("sub") or {}
        items = sub.get("items", [])
        if not items:
            return
        simpel = self._wws_modus() == "simpel"
        modus = "simpel" if simpel else "erweitert"
        # Wechsel aus dem Simpel-Modus: Dort war 'Artikel' erzwungen.
        # Im erweiterten Modus gibt es diese Seite nicht mehr - 'Bestand'
        # vertritt sie (siehe ARTIKEL_ERSETZ).
        wechsel = (getattr(self, "_wws_modus_vorher", modus) == "simpel"
                   and not simpel)
        cur = sub.get("current", 0)
        aktuell = items[cur]["title"] if 0 <= cur < len(items) else None
        ersatz = next((it["title"] for it in items
                       if it["title"] == ARTIKEL_ERSETZ),
                      next((it["title"] for it in items
                            if it["title"] != ARTIKEL_UNTERSEITE), None))
        if simpel:
            ziel = ARTIKEL_UNTERSEITE
        elif wechsel or not aktuell or aktuell == ARTIKEL_UNTERSEITE:
            # Nie auf der ausgeblendeten Simpel-Seite verharren:
            # 'Bestand' ist deren Ersatz im erweiterten Modus.
            ziel = ersatz
        else:
            ziel = aktuell
        self._wws_modus_vorher = modus
        # Die Shell baut beim expliziten Oeffnen einer Unterseite deren
        # Ribbon-/Sidebar-Kontext neu auf. Das nur bei echtem Seitenwechsel
        # tun (nicht bei jedem Ribbon-/Tab-Refresh erneut).
        if self.tabs.currentIndex() == i and ziel and ziel != aktuell:
            self.tabs.unterseite_oeffnen("Warenwirtschaft", ziel)
        # Nur die Buttons der TATSÄCHLICH eingeblendeten Unterseiten-Nav
        # verändern. Die übrigen stecken noch außerhalb des Layouts
        # (Modul nicht betreten) - sie zu zeigen würde sie entweder als
        # schwebendes EINZELFENSTER freistellen (QWidget ohne Eltern =
        # Fenster; das waren die 'viele kleinen Fenster mit den einzelnen
        # WWS-Bereichen') oder als Knopf mitten in die Sidebar malen.
        # Beim Betreten des Moduls läuft dieser Aufruf erneut: Reihen-
        # folge ist _enter_sub_mode -> currentChanged -> hier.
        lay = getattr(self.tabs, "sub_lay", None)

        def _im_nav(btn):
            if lay is None:
                return False
            for k in range(lay.count()):
                item = lay.itemAt(k)
                if item is not None and item.widget() is btn:
                    return True
            return False

        offen = 0
        for it in items:
            # Simpel: nur 'Artikel'. Erweitert: 'Artikel' verschwindet,
            # 'Bestand' nimmt seinen Platz in der Navigation ein.
            sichtbar = (it["title"] == ARTIKEL_UNTERSEITE) if simpel \
                else (it["title"] != ARTIKEL_UNTERSEITE)
            if _im_nav(it["btn"]):
                it["btn"].setVisible(sichtbar)
                offen += 1 if sichtbar else 0
            else:
                it["btn"].hide()
        nav = getattr(self.tabs, "sub_nav_zeigen", None)
        if callable(nav):
            # Simpel-Modus bleibt genau EIN Eintrag übrig - eine fast
            # leere Sidebar nur mit 'Artikel' ist Platzverschwendung.
            nav(offen > 1)
        zustand = getattr(self.tabs, "zustand_aktualisieren", None)
        if callable(zustand):
            zustand()

    def _artikel_oeffnen(self, suche=None):
        """Zum Artikel-Stamm springen (globale Suche, Kontextmenü):
        Modul öffnen und die Unterseite 'Artikel' wählen."""
        if not getattr(self, "artikelverwaltung_tab", None):
            return
        from core.fehlerbericht import record_action
        record_action("Artikelstamm geöffnet")
        if suche:
            try:
                self.artikelverwaltung_tab.e_search.setText(suche)
            except AttributeError:
                pass
        self._tab_aktiv_setzen("Warenwirtschaft")
        # Im erweiterten Modus ist die Simpel-Seite 'Artikel' ausge-
        # blendet (Bestand vertritt sie) - dorthin springen.
        ziel = ARTIKEL_UNTERSEITE if self._wws_modus() == "simpel" \
            else ARTIKEL_ERSETZ
        self.tabs.unterseite_oeffnen("Warenwirtschaft", ziel)

    def _dokumente_untersite(self, titel):
        """Zur Untertab-Seite 'titel' in 'Dokumente & Vorlagen'."""
        if not getattr(self, "dokumente_tab", None):
            return
        from core.fehlerbericht import record_action
        record_action("Dokumentbereich geöffnet")
        self._tab_aktiv_setzen("Dokumente & Vorlagen")
        if hasattr(self.dokumente_tab, "open_section"):
            self.dokumente_tab.open_section(titel)
            return
        try:
            for i in range(self.dokumente_tab.sub.count()):
                if self.dokumente_tab.sub.tabText(i).replace("&&", "&") \
                        == titel:
                    self.dokumente_tab.sub.setCurrentIndex(i)
                    return
        except AttributeError:
            pass

    # (_setze_bondruck_modus/_dokumente_untersite bleiben erhalten: Sie
    # werden von Kontextmenü/Shortcuts weiterverwendet, auch wenn das
    # Band keine Bondruck-/Dokumente-Aktionen mehr enthält.)

    # Ribbon-Aktionsregister wird durch RibbonActionsMixin bereitgestellt.

    def _aktion_erlaubt(self, key):
        """Ribbon-Aktions-Key gegen die Rechte der Session prüfen
        (AKTIONS_RECHTE). Ohne Anmeldung/Session: alles erlaubt (Boot,
        Smoke-Umgebungen)."""
        try:
            return self.session.darf_aktion(key) \
                if self.session else True
        except AttributeError:
            return True

    def _create_sepa_mandat_aus_tab(self):
        """SEPA-Mandat für den in der Kundenliste gewählten Kunden."""
        if not getattr(self, "kunden_tab", None):
            return
        k = self.kunden_tab._selected_kunde()
        if k:
            self._create_sepa_mandat(k)

    # -------------------------------------------------------- Datenzugriff
    def get_zahlung_data(self):
        konten = self._collect_konten() if hasattr(self, "_collect_konten") else []
        return {"methoden": ["Überweisung"] if konten else ["Bar"],
                "andere_text": "", "konten": konten,
                "primaer_iban": konten[0].get("iban") if konten else None,
                "qr_auf_bon": True}

    def get_company_data(self):
        firma = getattr(getattr(self, "settings_tab", None), "firma", None)
        if firma is not None:
            return dict(firma.aktive_firmendaten())
        # Andere Module (z. B. der Bondruck) dürfen vor dem Firma-Tab
        # initialisiert werden. Eine Vorschau darf deshalb keine noch
        # nicht erzeugten Eingabefelder voraussetzen.
        def zeile(attribut):
            widget = getattr(self, attribut, None)
            return widget.text().strip() if widget is not None else ""

        adresse = getattr(self, "t_adresse", None)
        return {
            "name": zeile("e_firma"),
            "adresse_zeilen": [line for line in
                               (adresse.toPlainText().splitlines() if adresse is not None else [])
                               if line.strip()],
            "kontakt": zeile("e_kontakt"),
            "email": zeile("e_email_firma"),
            "telefon": zeile("e_telefon_firma"),
            "ustid": zeile("e_ustid"),
            "konten": self._collect_konten() if hasattr(self, "_collect_konten") else [],
            "logo_path": getattr(self, "logo_path", None),
        }

    def _belege_pfad(self):
        """Aktiver Ablagepfad der Belege (dynamisches Datenverzeichnis)."""
        import core.storage as _S
        return _S.BELEGE_PATH

    def get_footer_text(self):
        firma = getattr(getattr(self, "settings_tab", None), "firma", None)
        if firma is not None:
            footer = firma.aktive_firmendaten().get("footer")
            return footer if isinstance(footer, str) else "Danke für Ihren Einkauf!"
        return self.t_footer.toPlainText().strip()

    def _word_fehler_melden(self, rec, docx_pfad, fehler):
        """Meta-Abweichungen nach dem Word-Speichern melden (globaler
        Pfad, Beleg-Liste): Der Nutzer kann das Dokument in Word ERNEUT
        öffnen (zur Korrektur), die AUTOMATISCHE KORREKTUR annehmen
        (Original-Meta im Record wiederherstellen, Word-Inhalte
        übernehmen) oder verwerfen."""
        from PySide6.QtWidgets import QMessageBox
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Word-Prüfung")
        box.setText(
            f"Das in Word gespeicherte Dokument "
            f"({rec.get('typ')} {rec.get('rechnungsnummer', '')}) "
            f"weicht von den Belegdaten ab:")
        box.setInformativeText("\n".join("• " + f for f in fehler))
        b_oeffnen = box.addButton("Erneut öffnen", QMessageBox.ActionRole)
        b_auto = box.addButton("Automatisch korrigieren",
                               QMessageBox.ActionRole)
        box.addButton("Verwerfen", QMessageBox.RejectRole)
        box.exec()
        gedrueckt = box.clickedButton()
        if gedrueckt is b_oeffnen:
            try:
                self._open_file(docx_pfad)
            except Exception:
                pass
            return
        if gedrueckt is b_auto:
            try:
                from services.word_import import docx_inhalt
                from services.word_export import _meta_zeichnung
                inhalt = docx_inhalt(
                    docx_pfad,
                    logo_pfad=(self.get_company_data() or {})
                    .get("logo_path"))
                titel, nummer_label, _v = _meta_zeichnung(self, rec)
                inhalt["meta"]["nummer"] = rec.get("rechnungsnummer", "")
                inhalt["meta"]["nummer_label"] = nummer_label
                inhalt["titel"] = None
                # Auto-Korrektur: Der Parser kann bei verändertem Layout
                # die Bereiche verfehlen — dann Bemerkung/global aus dem
                # Record halten statt die Felder zu leeren.
                if not inhalt.get("bemerkung") \
                        and not inhalt.get("freitext") \
                        and not inhalt.get("items"):
                    inhalt["bemerkung"] = rec.get("bemerkung", "")
                zeilen = inhalt.get("empfaenger_zeilen") or []
                if zeilen:
                    zeilen[0] = ((rec.get("empfaenger") or {})
                                 .get("name") or zeilen[0])
                from services.word_import import uebernehme_in_record
                from copy import deepcopy
                alter_stand = deepcopy(rec)
                from application.beleg_batch_service import BelegBatch
                batch = BelegBatch(self.belege_records)
                bearbeitet = batch.bearbeiten(rec)
                try:
                    changed = uebernehme_in_record(bearbeitet, inhalt)
                    if changed:
                        if (alter_stand.get('typ') == 'Rechnung' and
                                not alter_stand.get('entwurf') and alter_stand.get('status') != 'entwurf'):
                            from core.beleg_regeln import aenderungsbeleg, ist_eingang
                            ausweis = aenderungsbeleg(
                                alter_stand, bearbeitet, 'Rechnungskorrektur',
                                self._make_belegnr('Rechnungskorrektur'))
                            ausweis['korrektur_ausgestellt_von'] = (
                                'Lieferant erforderlich' if ist_eingang(alter_stand)
                                else 'Eigener Rechnungsaussteller')
                            ausweis['aenderung_fuer_id'] = alter_stand.get('id')
                            if ist_eingang(alter_stand):
                                ausweis['pdf_titel_override'] = 'Interner Änderungsnachweis zur Eingangsrechnung'
                            try:
                                ausweis['betrag_delta'] = round(float(bearbeitet.get('gesamtbetrag', 0)) -
                                                                float(alter_stand.get('gesamtbetrag', 0)), 2)
                                ausweis['umsatzsteuer_pruefung_erforderlich'] = ausweis['betrag_delta'] != 0
                            except (TypeError, ValueError):
                                ausweis['umsatzsteuer_pruefung_erforderlich'] = True
                            bearbeitet['letzte_rechnungskorrektur'] = ausweis['rechnungsnummer']
                            batch.hinzufuegen(ausweis)
                        batch.commit()
                except Exception:
                    # Vor dem Commit wurde nur die private Belegkopie
                    # verändert; die UI-Datensätze bleiben unverändert.
                    raise
                if changed:
                    self.refresh_belege_view()
                    sb = self.statusBar()
                    if sb is not None:
                        sb.showMessage(
                            "Automatische Korrektur übernommen: "
                            f"{rec.get('typ')} "
                            f"{rec.get('rechnungsnummer', '')}", 6000)
            except Exception as exc:
                # Keine stillen Speicherfehler bei einer Rechnungsänderung:
                # der nicht übernommene Word-Stand bleibt extern erhalten.
                import logging
                logging.getLogger(__name__).exception(
                    "Word-Korrektur konnte nicht übernommen werden")
                QMessageBox.warning(
                    self, "Word-Korrektur nicht übernommen",
                    "Die Änderungen wurden nicht gespeichert. Das bestehende "
                    f"Dokument bleibt unverändert.\n\n{exc}")

    def _make_belegnr(self, typ):
        """Belegnummer je nach konfiguriertem Nummernkreis des Typs:
        fortlaufend ({prefix}-0001) oder Zeitstempel ({prefix}-JJJJMMTT-
        HHMMSS). Die Sonderkreise (Lieferschein/Gutschein) werden von den
        Aufrufern direkt über core.storage bedient."""
        from core.doktypen import doktyp
        from core.storage import next_fortlaufend
        cfg = doktyp(typ)
        prefix = cfg.get("prefix") or TYP_PREFIX.get(typ, "R")
        if cfg.get("nummernkreis") == "fortlaufend":
            return next_fortlaufend(prefix, typ)
        return f"{prefix}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    # ------------------------------------------------------------- Lager
    def _deduct_stock(self, items):
        from application.lagerbewegung_service import LagerbewegungService
        from warenwirtschaft import verkaufsort_id
        betroffen = LagerbewegungService().dokument_buchen(
            items, verkaufsort_id(), info="Dokument",
            benutzer=self.session.name if self.session else "System")
        if betroffen:
            f = getattr(self, "refresh_artikelverwaltung", None)
            if callable(f):
                f()

    def _return_stock(self, items, refresh=True, original=None):
        """Storno-Rückbuchung ohne ersetzenden Ganzlisten-Speichervorgang."""
        from application.lagerbewegung_service import LagerbewegungService
        if original and original.get("kasse"):
            from application.storno_service import pos_storno_lagerort
            ort = pos_storno_lagerort(original)
            if ort is None:
                return []
        else:
            try:
                from warenwirtschaft import verkaufsort_id
                ort = verkaufsort_id() or 'hl'
            except (ImportError, AttributeError):
                ort = 'hl'
        betroffen = LagerbewegungService().storno_rueckbuchen(
            items, ort, info='Storno',
            benutzer=(self.session.name if self.session else 'System'))
        if refresh and betroffen:
            aktualisieren = getattr(self, 'refresh_artikelverwaltung', None)
            if callable(aktualisieren):
                aktualisieren()
        return betroffen

    # ------------------------------------------------------------- Storno
    def _storno_datensatz(self, orig):
        """Erstellt einen Stornodatensatz ohne Datenbank- oder Druckzugriff."""
        orig_num = orig.get("rechnungsnummer", "")
        from core.beleg_regeln import ist_eingang
        storno = {
            "id": uuid.uuid4().hex,
            "rechnungsnummer": f"S-{orig_num}",
            "typ": "Storno",
            "firma_snapshot": orig.get("firma_snapshot", {}),
            "empfaenger": orig.get("empfaenger", {}),
            # Bemerkungs-/Freitextpositionen besitzen absichtlich keinen Preis.
            # Sie bleiben beim Storno reine Textzeilen ohne erfundene 0,00 EUR.
            "items": [({**it, "preis": -float(it["preis"])}
                       if it.get("preis") is not None else dict(it))
                      for it in orig.get("items", [])],
            "footer_notes": orig.get("footer_notes", ""),
            "datum": datetime.now().strftime("%d.%m.%Y"),
            "uhrzeit": datetime.now().strftime("%H:%M:%S"),
            "faellig": None,
            "gesamtbetrag": -orig.get("gesamtbetrag", 0.0),
            "bezahlter_betrag": 0.0, "status": "storniert",
            "mahnstufe": 0, "mahnungen": [], "pdf_pfad": None,
            "zahlung": orig.get("zahlung"), "storno_fuer": orig_num,
            "bestellnr": orig.get("bestellnr"),
            "beleg_richtung": "eingang" if ist_eingang(orig) else "ausgang",
        }
        session = getattr(self, "session", None)
        if session:
            storno["ersteller"] = storno["bearbeiter"] = session.name or session.login
        return storno

    def _create_storno_record(self, orig, export_dialog=True):
        from core.beleg_regeln import storno_bucht_lager_zurueck
        storno = self._storno_datensatz(orig)
        # Belegstatus, Stornobeleg und Lager-Rückbuchung bilden eine einzige
        # Datenbanktransaktion. Keine UI-Aktualisierung vor dem Commit.
        from application.storno_service import StornoService, StornoKonflikt
        try:
            StornoService(session=self.session).buchen(
                self.belege_records, orig, storno,
                bestand_rueckbuchen=(
                    (lambda items: self._return_stock(items, refresh=False, original=orig))
                    if storno_bucht_lager_zurueck(orig)
                    else None))
        except (StornoKonflikt, ValueError, OSError, RuntimeError) as exc:
            QMessageBox.warning(self, "Stornierung fehlgeschlagen", str(exc))
            return None
        if orig.get("typ") not in ("Bestellung", "Lieferschein"):
            f = getattr(self, "refresh_artikelverwaltung", None)
            if callable(f):
                f()
        self.refresh_belege_view()
        self._storno_ausgaben_nach_commit(orig, storno)
        return storno

    def _storno_ausgaben_nach_commit(self, orig, storno):
        """Optionaler PDF-/Bondruck erst nach erfolgreich gebuchtem Storno."""
        # KEIN PDF-/Word-Aufruf beim Standard-Storno. Nur eine explizit
        # aktivierte Konfiguration des ORIGINALTYPS darf konvertieren.
        from core.doktypen import storno_pdf_automatisch
        if storno_pdf_automatisch(orig.get("typ", "")):
            try:
                from services.storno_pdf import pdf_erstellen
                from core.storage import data_dir
                pdf_erstellen(self.pdf_service, storno, data_dir(),
                              speichern=lambda: save_belege(self.belege_records))
            except Exception as exc:
                # Die fachlich bereits gebuchte Stornierung bleibt bestehen.
                QMessageBox.warning(self, "Storno-PDF nicht erstellt", str(exc))
        # Druckentscheidung richtet sich IMMER nach dem Originaltyp und
        # ist für alte und neue Dokumenttypen standardmäßig deaktiviert.
        # Den erzeugten Stornobeleg selbst fragen wäre falsch, denn dieser
        # hat den Typ "Storno" und keine eigene Ersteller-Konfiguration.
        from core.doktypen import storno_bon_automatisch
        if storno_bon_automatisch(orig.get("typ", "")):
            try:
                self.print_bon_for_record(storno)
            except Exception as exc:
                # Ein Druckfehler darf die bereits gespeicherte Stornierung
                # nicht zurückrollen oder einen zweiten Stornobeleg erzeugen.
                QMessageBox.warning(self, "Stornobon nicht gedruckt", str(exc))
        # Keine zweite automatische Word-Konvertierung und keine
        # zusätzliche Export-Nachfrage. Manueller PDF-Export bleibt über
        # die normale Beleg-Aktion weiterhin möglich.

    def bestellung_log(self, bestellnr, text):
        """Verlaufseintrag zu einer Bestellung (für den Abbruchbericht)."""
        if not bestellnr:
            return
        best = next((r for r in self.belege_records
                     if r.get("typ") == "Bestellung"
                     and r.get("rechnungsnummer") == bestellnr), None)
        if best is not None:
            best.setdefault("verlauf", []).append(
                {"zeit": datetime.now().strftime("%d.%m.%Y %H:%M:%S"),
                 "text": text})
            save_belege(self.belege_records)

    # Abonnements: unveränderte öffentliche Methoden via AboVerwaltungMixin.

    def storno_beleg(self, bestellung=None):
        """Auftraege und Einzelbelege erst nach allen Dialogen gemeinsam buchen.

        Der alte Qt-Ablauf hat den Auftragsstatus und den Verlauf vor der
        Massenstorno-Bestaetigung veraendert. Die eigentliche Fachlogik liegt
        nun im atomaren Auftragsabbruch-Service; PDF/Druck folgen dem Commit.
        """
        from core.doktypen import doktyp, stornierbar as _typ_stornierbar
        from core.beleg_regeln import storno_bucht_lager_zurueck
        from core.auftrag_folgeregeln import storno_auswahl_aufteilen
        from application.beleg_batch_service import BelegBatch, BelegKonflikt
        from application.auftrags_abbruch_service import bereite_auftragsabbruch_vor
        from ui.massen_storno_dialog import massenstorno_bestaetigen
        from core.fehlerbericht import record_action
        record_action("Belegstorno aufgerufen")

        alle = ([bestellung] if isinstance(bestellung, dict)
                else self._get_selected_belege())
        bestellungen, einzelbelege, gesperrt = storno_auswahl_aufteilen(
            alle, _typ_stornierbar)
        if gesperrt:
            typen = sorted({r.get('typ', '?') for r in gesperrt
                            if r.get('typ') != 'Bestellung'})
            hinweis = []
            if typen:
                hinweis.append(
                    f"Auf {'/'.join(typen)} kann keine Stornorechnung "
                    'ausgestellt werden (Dokumente & Vorlagen → '
                    'Dokumenttypen → Workflow).')
            if not einzelbelege and not bestellungen:
                return self.info('Storno nicht möglich', '\n'.join(hinweis))
            QMessageBox.information(
                self, 'Teilweise stornierbar',
                '\n'.join(hinweis) + '\n\nDie übrigen '
                f'{len(einzelbelege)} Dokument(e) werden storniert, '
                f'{len(bestellungen)} Auftrag/Aufträge abgebrochen.')
        if not einzelbelege and not bestellungen:
            return self.info('Hinweis', 'Keiner der ausgewählten Einträge '
                             'kann storniert werden.')

        gruende = {}
        gemeinsam = None
        if len(bestellungen) > 1:
            gemeinsam, ok = QInputDialog.getText(
                self, 'Bestellungen abbrechen',
                f'Gemeinsamer Grund für den Abbruch von '
                f'{len(bestellungen)} Bestellungen (Pflicht). '
                'Die Nummern stehen in der Bestellliste.')
            if not ok or not gemeinsam.strip():
                return self.info('Abbruch', 'Ohne Grund kein Abbruch '
                                 '(Nachvollziehbarkeit).')
        for auftrag in bestellungen:
            nr = auftrag.get('rechnungsnummer')
            if gemeinsam is not None:
                grund = gemeinsam
            else:
                grund, ok = QInputDialog.getText(
                    self, 'Bestellung abbrechen',
                    f'Grund für den Abbruch von {nr or ""} (Pflicht):')
                if not ok or not grund.strip():
                    # Abbruch betrifft die gesamte Auswahl, nicht einzelne
                    # bereits bearbeitete Belege.
                    return self.info('Abbruch', 'Ohne Grund kein Abbruch '
                                     '(Nachvollziehbarkeit).')
            gruende[nr] = grund.strip()

        # Auch eine zusaetzliche Einzelstorno-Auswahl muss abgeschlossen
        # werden, bevor ein Belegstatus oder eine Lagerbewegung angefasst wird.
        if einzelbelege and not massenstorno_bestaetigen(
                self, [r.get('rechnungsnummer') for r in einzelbelege]):
            return

        batch = BelegBatch(self.belege_records)
        try:
            result = bereite_auftragsabbruch_vor(
                batch, bestellungen, einzelbelege,
                gruende=gruende,
                unterdokumente_modus=doktyp('Bestellung').get(
                    'auftrag_abbruch_unterdokumente', 'stornieren'),
                stornierbar=_typ_stornierbar,
                storno_erstellen=self._storno_datensatz,
                lager_relevant=storno_bucht_lager_zurueck,
                session=self.session)

            def lager_vor_commit():
                for record in result.lager_rueckgaben:
                    if record.get('kasse'):
                        self._return_stock(record.get('items', []), refresh=False, original=record)
                    else:
                        self._return_stock(record.get('items', []), refresh=False)

            batch.commit(pruefe_bestand=True,
                         vor_commit=lager_vor_commit if result.lager_rueckgaben
                         else None)
        except (BelegKonflikt, ValueError, OSError, RuntimeError) as exc:
            QMessageBox.warning(self, 'Stornierung fehlgeschlagen', str(exc))
            return

        if result.lager_rueckgaben:
            aktualisieren = getattr(self, 'refresh_artikelverwaltung', None)
            if callable(aktualisieren):
                aktualisieren()
        self.refresh_belege_view()
        # PDF und Druck sind bewusst erst NACH dem Datenbank-Commit moeglich.
        # Bei mehrfachen Stornos entsteht dadurch kein teilweiser Belegstapel.
        for original, storno in result.stornos:
            self._storno_ausgaben_nach_commit(original, storno)

    # ------------------------------------------------------------ Mahnung
    # Mahnstufen: eskalierende Titel, Einleitungstexte und Gebühren-
    # faktoren (Gebühr = Basis aus den Zahlungsbedingungen × Faktor).
    MAHN_STUFEN = {
        1: {
            "titel": "Zahlungserinnerung",
            "faktor": 1.0,
            "text": ("Trotz Fälligkeit konnten wir noch keinen "
                     "vollständigen Zahlungseingang feststellen. Bitte "
                     "begleichen Sie den offenen Betrag bis zum "
                     "{faellig}. Sollten Sie bereits gezahlt haben, "
                     "bitte wir diese Mahnung als gegenstandslos."),
        },
        2: {
            "titel": "2. Mahnung",
            "faktor": 2.0,
            "text": ("Unsere Zahlungserinnerung blieb bislang ohne "
                     "Antwort. Wir bitten Sie erneut, den offenen "
                     "Betrag bis zum {faellig} zu begleichen. Nach "
                     "Ablauf dieser Frist wird eine weitere Mahnung "
                     "mit zusätzlichen Gebühren erhoben."),
        },
        3: {
            "titel": "Letzte Mahnung",
            "faktor": 3.0,
            "text": ("Trotz zweier Mahnungen ist der offene Betrag "
                     "bislang nicht eingegangen. Hiermit fordern wir "
                     "Sie letztmalig auf, den Betrag bis zum "
                     "{faellig} zu bezahlen. Sollte auch diese Frist "
                     "verstreichen, geben wir die Forderung ohne "
                     "weitere Ankündigung an ein Inkassobüro weiter "
                     "und behalten uns gerichtliche Schritte vor."),
        },
    }

    @classmethod
    def _mahn_stufe_konfig(cls, stufe):
        """Konfiguration der Mahnstufe (Titel, Gebührenfaktor, Text).
        Stufen über 3 fallen auf die letzte Stufe zurück."""
        return cls.MAHN_STUFEN.get(min(max(int(stufe), 1), 3))

    def create_mahnung_for(self, rec):
        """Mahnung mit eigenem Beleg-PDF und Dokumenttyp-Nachaktionen.

        Mahngebühren bleiben *außerhalb* der Ursprungsrechnung. Der PDF-
        Export ist keine zwingende Vorbedingung mehr: das fertige PDF liegt
        in der internen Mahnungsablage und kann anschließend gespeichert,
        geöffnet, gedruckt oder als E-Mail-Anhang verwendet werden.
        """
        from core.beleg_regeln import ist_eingang
        from core.fehlerbericht import record_action
        record_action("Mahnung aufgerufen")
        from core.sammelrechnung import ist_sammelbeleg,historische_sammelbindung
        if ist_sammelbeleg(rec) or historische_sammelbindung(rec,self.belege_records):return self.info("Sammelbeleg", "Bitte Originalbelege und historische Sammelzahlungen zuerst prüfen; keine zusätzliche Mahnung erzeugen.")
        if ist_eingang(rec):
            return self.info("Eingangsrechnung", "Für Verbindlichkeiten können nur empfangene Mahnungen erfasst werden.")
        if rec.get("typ") not in ("Rechnung", "Anforderung"):
            return self.info("Hinweis", "Mahnungen nur für Rechnungen und Anforderungen.")
        if rec.get("entwurf") or rec.get("historische_fassung") or rec.get("status") in ("bezahlt", "storniert", "abgebrochen", "entwurf") or rec.get("bezahlter_betrag",0) >= rec.get("gesamtbetrag",0):
            return self.info("Hinweis", "Beleg ist bezahlt/storniert.")
        try:
            d = datetime.strptime(rec.get("faellig") or "", "%d.%m.%Y").date()
            if d >= datetime.now().date() and not self.ask(
                    "Noch nicht überfällig",
                    "Noch nicht überfällig. Trotzdem Mahnung erstellen?"):
                return
        except (ValueError, TypeError):
            pass
        try:
            from settings import load_settings as _lade_zs
            mahn_zahlung = _lade_zs()
        except ImportError:
            mahn_zahlung = {}
        stufe = int(rec.get("mahnstufe") or 0) + 1
        if stufe > 3:
            return self.info("Hinweis",
                "Alle 3 Mahnstufen sind bereits erstellt. Für weitere Schritte "
                "(Inkasso/gerichtliche Mahnung) legen Sie bitte ein Dokument "
                "vom Typ Mahnung manuell an.")
        stufe_cfg = self._mahn_stufe_konfig(stufe)
        try:
            frist_vorgabe = int(mahn_zahlung.get(
                f"mahn_frist_tage_{stufe}", mahn_zahlung.get("mahn_frist_tage", 7)))
        except (ValueError, TypeError):
            frist_vorgabe = 7
        frist, ok = QInputDialog.getInt(self,
            f"Neue Zahlungsfrist ({stufe_cfg['titel']})",
            f"Zahlungsfrist in Tagen (Stufe {stufe}) ab heute:",
            frist_vorgabe, 1, 365)
        if not ok:
            return
        try:
            grundgebuehr = float(mahn_zahlung.get('mahn_gebuehr', 5.0) or 0)
        except (ValueError, TypeError):
            grundgebuehr = 0.0
        try:
            geb_vorgabe = round(float(mahn_zahlung.get(
                f'mahn_gebuehr_{stufe}', grundgebuehr * stufe_cfg['faktor'])), 2)
        except (ValueError, TypeError):
            geb_vorgabe = round(grundgebuehr * stufe_cfg['faktor'], 2)
        gebuehr, ok = QInputDialog.getDouble(self,
            f"Mahngebühr ({stufe_cfg['titel']})",
            f"Mahngebühr in EUR (Stufe {stufe}):",
            geb_vorgabe, 0.0, 10000.0, 2)
        if not ok:
            return
        neues_faellig = (datetime.now() + timedelta(days=frist)).strftime("%d.%m.%Y")
        rechnr = rec.get('rechnungsnummer', '')
        mahn_nummer = f'M-{stufe}{rechnr}'
        intro = stufe_cfg['text'].format(faellig=neues_faellig)
        from core.mahnungen import mahndokument, getrennte_rechnung
        from core.doktypen import doktyp
        from core.storage import data_dir
        from services.tmp_datei import _safe_name
        from ui.nach_erstellung_aktionen import auswahl_nach_erstellung
        from pathlib import Path
        import shutil

        # Altlasten bei offenen Rechnungen in-place trennen, bevor eine
        # weitere Mahnstufe erstellt wird. Kein Seiteneffekt bei Abbruch.
        mahn_rec = mahndokument(rec, nummer=mahn_nummer, stufe=stufe,
            gebuehr=gebuehr, faellig=neues_faellig,
            titel=stufe_cfg['titel'], intro=intro)
        ablage = Path(data_dir()) / 'mahnungen'
        try:
            ablage.mkdir(parents=True, exist_ok=True)
            pfad = ablage / (_safe_name('Mahnung', mahn_nummer) +
                             '_' + uuid.uuid4().hex[:10] + '.pdf')
            # Ein PDF-Renderfehler darf weder den Rechnungsbetrag noch die
            # Mahnstufe und die Fälligkeit verändern.
            self.pdf_service.build_record_pdf(mahn_rec, str(pfad))
            if not pfad.is_file() or pfad.stat().st_size == 0:
                raise RuntimeError('Die Mahnungs-PDF wurde nicht erstellt.')
        except Exception as exc:
            try:
                if 'pfad' in locals():
                    pfad.unlink(missing_ok=True)
            except OSError:
                pass
            return self.error('Mahnung konnte nicht erstellt werden', str(exc))

        getrennte_rechnung(rec)  # Nur historisch automatisch angehängte Gebühren
        rec.setdefault('mahnungen', []).append({
            'nummer': mahn_nummer,
            'datum': datetime.now().strftime('%d.%m.%Y'),
            'stufe': stufe,
            'gebuehr': round(float(gebuehr), 2),
            'faellig': neues_faellig,
            'status': 'ausstehend',
            'pdf_pfad': str(pfad),
            'mailstand': {feld: mahn_rec[feld] for feld in
                          ('gesamtbetrag', 'bezahlter_betrag', 'zahlung', 'firma_snapshot', 'empfaenger')
                          if feld in mahn_rec},
        })
        rec['mahnstufe'] = stufe
        rec['faellig'] = neues_faellig
        rec['status'] = ('ausstehend' if rec.get('bezahlter_betrag', 0) <= 0
                         else 'teilweise')
        save_belege(self.belege_records)
        self.refresh_belege_view()

        # Die Optionen und Vorauswahlen stammen ausschließlich aus dem
        # konfigurierten Dokumenttyp »Mahnung« → Nach-Erstellung.
        auswahl = auswahl_nach_erstellung(
            self, [mahn_rec], doktyp('Mahnung'), alle_druckbar=True)
        for _dokument, aktionen in auswahl or []:
            if aktionen.get('speichern'):
                ziel, _ = QFileDialog.getSaveFileName(
                    self, 'Mahnung als PDF speichern', f'{mahn_nummer}.pdf',
                    'PDF (*.pdf)')
                if ziel:
                    try:
                        if Path(ziel).resolve() != pfad.resolve():
                            shutil.copy2(pfad, ziel)
                    except OSError as exc:
                        QMessageBox.warning(self, 'PDF speichern', str(exc))
            if aktionen.get('druck'):
                try:
                    if self.druck_service._print_pdf_native(str(pfad)) is False:
                        QMessageBox.information(self, 'Drucken',
                            'Der Druckauftrag wurde abgebrochen.')
                except Exception as exc:
                    QMessageBox.warning(self, 'Drucken', str(exc))
            if aktionen.get('email'):
                try:
                    # Mahn-Mailvorlage statt Rechnungsvorlage, aber Original-
                    # Rechnungsnummer als Referenz in Betreff/Anschreiben.
                    self._email_for_record(rec, attachment=str(pfad),
                                           mahn_stufe=stufe, ausloeser="nach_erstellung")
                except Exception as exc:
                    QMessageBox.warning(self, 'E-Mail', str(exc))
            if aktionen.get('pdf'):
                try:
                    self._open_file(str(pfad))
                except Exception as exc:
                    QMessageBox.warning(self, 'PDF öffnen', str(exc))
        return mahn_rec

    # ------------------------------------------------------- SEPA-Mandat
    def _create_sepa_mandat(self, kunde):
        path, _ = QFileDialog.getSaveFileName(
            self, "SEPA-Lastschriftmandat speichern",
            f"SEPA-Mandat_{(kunde.get('name') or 'Kunde').replace(' ', '_')}"
            ".pdf", "PDF (*.pdf)")
        if not path:
            return
        # Vorrangig über die DOCX-Kette (Design & Vorlagen wirken mit);
        # ohne Word/LibreOffice fällt das ReportLab-PDF zurück.
        try:
            import tempfile
            from pdfs.sepa import build_sepa_mandat_docx
            from services.docx2pdf import konvertiere
            fd, docx = tempfile.mkstemp(suffix=".docx")
            os.close(fd)
            try:
                build_sepa_mandat_docx(docx, self.get_company_data(), kunde)
                if konvertiere(docx, path):
                    pdf_ok = True
                else:
                    pdf_ok = False
            finally:
                try:
                    os.remove(docx)
                except OSError:
                    pass
        except Exception:
            pdf_ok = False
        if not pdf_ok:
            try:
                # Der ReportLab-Fallback wird erst bei SEPA-Nutzung geladen.
                # Ein normaler Programmstart benoetigt diesen Import nicht.
                from pdfs.sepa import build_sepa_mandat_pdf
                build_sepa_mandat_pdf(path, self.get_company_data(), kunde)
            except Exception as exc:
                return self.error("Fehler", str(exc))
        if kunde.get("email") and self.ask(
                "Per E-Mail senden",
                f"Mandat jetzt an {kunde['email']} senden?"):
            betreff = (f"SEPA-Lastschriftmandat zur Unterschrift – "
                       f"{self.get_company_data().get('name', '')}")
            text = (f"Sehr geehrte(r) {kunde.get('name', '')},\n\n"
                    "anbei das vorausgefüllte SEPA-Lastschriftmandat. "
                    "Bitte ergänzen, unterschreiben und zurücksenden.\n\n"
                    f"Mit freundlichen Grüßen\n"
                    f"{self.get_company_data().get('name', '')}")
            ok, hint = open_outlook_mail(kunde["email"], betreff, text, path)
            if hint:
                self.info("E-Mail", hint)
        if self.ask("SEPA-Mandat", f"Gespeichert:\n{path}\n\nJetzt öffnen?"):
            self._open_file(path)

    # ------------------------------------------------------------- Extras
    @staticmethod
    def _open_file(path):
        try:
            if IS_WINDOWS:
                os.startfile(path)
            elif IS_MAC:
                subprocess.run(["open", path])
            else:
                subprocess.run(["xdg-open", path])
        except Exception:
            pass
