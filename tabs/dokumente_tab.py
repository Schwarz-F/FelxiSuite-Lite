#!/usr/bin/env python3
"""
Tab 'Dokumente & Vorlagen' – zentrale Konfiguration des Dokumentenwesens.

Untertabs:
- Dokumenttypen:  Registriy-Tabelle aller Typen (Präfix, nächste Nummer,
                  Zahlungsziel, erstellbare Folgetypen, aktiv) mit
                  Inline-Editor. Ersetzt das alte DoktypenPanel aus den
                  Einstellungen – gleiche Datenbasis (dokumenttypen.json).
- Auftragstypen:  Auftragsarten für 'Neuer Auftrag' (aus den
                  Einstellungen hierher umgezogen; gleiche Datenbasis:
                  settings['auftragsarten'] + auftragstypen.json).
- Word-Layouts: Vorlagen-Auswahl mit Editor (links) und echter
                  PDF-Ausgabevorschau (rechts, QtPdf) – exakt dieselben
                  Builder wie in der Dokumentenerstellung; ungespeicherte
                  Formularänderungen werden live gerendert.
                  Ersetzt PdfVorlagenPanel + PersonalisierungPanel.
                  Kopfdaten (Logo, Firmenname, Adresse) kommen zentral
                  aus den Firmeneinstellungen – hier bewusst nicht
                  editierbar.
"""
import os
from datetime import datetime, timedelta

from PySide6.QtCore import Qt, QTimer, QFileSystemWatcher, QThread, Signal, Slot, QSignalBlocker, QProcess
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
                               QLabel, QLineEdit, QComboBox, QCheckBox,
                               QPushButton, QTableWidget, QTableWidgetItem,
                               QHeaderView, QMessageBox, QInputDialog,
                               QPlainTextEdit, QTabWidget, QGroupBox,
                               QColorDialog, QListWidget,
                               QStackedWidget, QScrollArea, QAbstractItemView,
                               QButtonGroup, QToolButton, QSplitter, QFileDialog, QDialog, QSizePolicy)

from core.doktypen import (load_doktypen, save_doktypen, doktyp, _voll,
                           default_folgetypen, engine_fuer_layout)
from ui.literal_tabs import LiteralTabWidget as QTabWidget
from core.storage import peek_naechste_nummer, set_fortlaufend
# Local registry modules resolve profile paths when imported. Keep their
# dependencies lazy so importing the shared widgets is safe in server mode.
from importlib import import_module

def _local_function(module, name):
    def call(*args, **kwargs):
        return getattr(import_module(module), name)(*args, **kwargs)
    return call

for _name in ('load_overrides', 'save_overrides', 'design_fuer', 'reset_vorlage',
              'neue_vorlage', 'word_template_path', 'registrierte_vorlagen',
              'word_vorlage_importieren', 'bearbeitbare_word_vorlage',
              'eigene_vorlage_entfernen', 'system_vorlage_zuruecksetzen'):
    globals()[_name] = _local_function('documents.layouts', _name)

def __getattr__(name):
    if name == 'KNOWN_VORLAGEN':
        return import_module('documents.layouts').KNOWN_VORLAGEN
    if name in ('DEFAULT_DESIGN', 'FONT_MAP'):
        return getattr(import_module('documents.settings'), name)
    raise AttributeError(name)

def load_settings(*args, **kwargs):
    from settings import load_settings as fn
    return fn(*args, **kwargs)


def save_settings(*args, **kwargs):
    from settings import save_settings as fn
    return fn(*args, **kwargs)


def save_design(*args, **kwargs):
    from documents.settings import save_design as fn
    return fn(*args, **kwargs)
from ui.sizing import wrap_in_scroll
from ui.action_overflow import ActionOverflow
from ui.adaptive_master_detail import splitter_ausrichtung_anpassen
def VorlagenSelector(*args, **kwargs):
    from ui.vorlagen_selector import VorlagenSelector as widget
    return widget(*args, **kwargs)
from ui.vorlagen_sync import formular_vorlage_synchronisieren
from ui.kit import SEGMENTED_QSS
from ui.typ_editor_common import markierten_typ_loeschen, bon_design_sicher_entfernen
from ui.registry_form_layout import (editor_dialog_einsetzen,
    kompakte_formulare, folgetypen_raster,
    tab_reihenfolge, filter_tabelle, suchfeld)


from ui.tab_style import RIBBON_TABS_QSS as TAB_QSS

VORLAGEN = ["standard", "lieferschein", "gutschein", "quittung",
            "brief", "uebersicht"]
ZAHLUNG = ["pflicht", "optional", "keine"]
NUMMERN = ["zeitstempel", "fortlaufend", "lieferschein", "gutschein"]

AKZENT_FARBEN = ["#1e3d2f", "#217346", "#2d6f9e", "#7a2e2e", "#366c5a",
                 "#b8862b", "#333333"]

# Anzeigetitel der Vorlagen (Preview + Beispiel-PDF); eigene Vorlagen
# fallen auf den kapitalisierten Namen zurück.
from services.vorlagen_preview import VORLAGE_TITEL, PV_META, _designer_vorlage_pdf_erzeugen

def alle_vorlagen_namen():
    """Alle Word-Layoutn: bekannte System-Vorlagen + eigene Kopien
    (gemeinsame Quelle für Dokumenttypen- UND Auftragstypen-Panel)."""
    KNOWN_VORLAGEN = __getattr__('KNOWN_VORLAGEN')
    try:
        extra = [n for n in sorted(load_overrides())
                 if n not in KNOWN_VORLAGEN]
    except Exception:
        extra = []
    return sorted(set(list(KNOWN_VORLAGEN) + extra))


# Die blockierende Vorschau-Engine liegt in services/ (ohne Qt).
# Öffentliche Funktionsnamen bleiben für bestehende Tests/Plugins erhalten.
from services.vorlagen_preview import _demo_record, _vorlage_pdf_erzeugen




class _VorlageRenderThread(QThread):
    """Füllt die Vorlage und konvertiert sie außerhalb des GUI-Threads
    (Word-Konvertierung kann beim Kaltstart mehrere Sekunden dauern).
    Ergebnis: fertig(pdf_pfad) oder fehler(Text)."""
    fertig = Signal(str)
    fehler = Signal(str)

    def __init__(self, auftrag, ziel_pdf, eltern=None, app=None):
        super().__init__(eltern)
        self._auftrag = auftrag
        self._ziel = ziel_pdf
        self._app = app

    def run(self):
        try:
            if self._auftrag.get("engine") == "designer":
                pdf = _designer_vorlage_pdf_erzeugen(self._auftrag, self._ziel)
            else:
                pdf = _vorlage_pdf_erzeugen(self._auftrag, self._ziel,
                                            self._app)
            if pdf:
                self.fertig.emit(pdf)
            else:
                from services.docx2pdf import konverter_hinweis
                self.fehler.emit(konverter_hinweis())
        except Exception as exc:
            self.fehler.emit(str(exc))


# ===========================================================================
# Untertab 1: Dokumenttypen
# ===========================================================================
# Sichtbare Standardbereiche werden ausschließlich im Formulardesigner
# verwaltet. Der frühere zweite Schalterkatalog ``editor_felder`` wurde entfernt.


class DokumenttypenPanel(QWidget):
    """Registriy-Tabelle + Inline-Editor für Dokumenttypen.

    Die Oberfläche richtet sich nach der Registry: Jede Spalte/Zeile
    entspricht einer Konfigurationsoption aus dokumenttypen.json –
    neue Typen sind ohne Codeänderung anlegbar.
    """

    def __init__(self, app):
        super().__init__()
        self.app = app
        self._edit_name = None          # Name des bearbeiteten Typs
        self._loading = False
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)

        # ---- Aktionsleiste ----
        top = QHBoxLayout()
        top.setSpacing(8)
        self.b_neu = QPushButton("+ Neuer Dokumenttyp")
        self.b_neu.clicked.connect(self._neu)
        top.addWidget(self.b_neu)
        top.addStretch()
        hint = QLabel("Ohne Code erweiterbar — die Oberfläche richtet sich "
                      "nach dieser Registry")
        hint.setStyleSheet("color: #8a8a8a; font-size: 11px;")
        top.addWidget(hint)
        v.addLayout(top)

        # ---- Registry-Tabelle ----
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["Typ", "Präfix", "Nächste Nr.", "Zahlungsziel",
             "Erstellbare Folgetypen", "Aktiv", ""])
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(
            4, QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.cellDoubleClicked.connect(
            lambda _row, _column: self._bearbeiten_aktuell())
        from ui.context_menu import attach_standard_context_menu
        attach_standard_context_menu(
            self.table,
            actions=[
                ("Bearbeiten…", self._bearbeiten_aktuell,
                 lambda: bool(self.table.selectedItems())),
                ("Neuer Dokumenttyp", self._neu),
                None,
                ("Löschen", self._loeschen_markiert,
                 lambda: bool(self.table.selectedItems())),
            ])
        self.suche = suchfeld("Dokumenttypen suchen…", self.table)
        top.insertWidget(1, self.suche)
        self.table.setMinimumHeight(270)
        v.addWidget(self.table, 1)

        # ---- Inline-Editor (unter der Tabelle, als Tabs gegliedert) ----
        from ui.registry_form_layout import RegistryEditorInhalt, RegistryTabWidget
        self.editor = RegistryEditorInhalt("Neuer Dokumenttyp")
        self.editor.setObjectName("registryEditorGroup")
        ev = QVBoxLayout(self.editor)
        ev.setContentsMargins(0, 0, 0, 0)
        self.editor_tabs = RegistryTabWidget()
        self.editor_tabs.setDocumentMode(False)
        self.editor_tabs.setStyleSheet(TAB_QSS)
        ev.addWidget(self.editor_tabs)
        from ui.formular_designer import FormularDesigner
        self.formular_designer = FormularDesigner(inline_formular=True)
        self.formular_designer.regelnGeaendert.connect(self._formular_vorlage_synchronisieren)
        self.editor_tabs.addTab(self.formular_designer, "Formular & Variablen")
        self.w_workflow = QWidget()
        self.workflow_form = QFormLayout(self.w_workflow)
        self.workflow_form.setContentsMargins(22, 22, 22, 16)
        self.workflow_form.setVerticalSpacing(12)

        # ===== Tab 1: Allgemein =====
        w_allg = QWidget()
        form = QFormLayout(w_allg)
        form.setHorizontalSpacing(14)

        self.e_name = QLineEdit()
        self.e_name.setMaxLength(40)
        form.addRow("Bezeichnung:", self.e_name)
        from ui.beleg_kategorie_editor import BelegKategorieEditor
        self.kategorie_editor = BelegKategorieEditor(w_allg)
        form.addRow("Kategorie:", self.kategorie_editor)

        self.e_prefix = QLineEdit()
        self.e_prefix.setMaxLength(3)
        self.e_prefix.setMaximumWidth(120)
        form.addRow("Präfix:", self.e_prefix)

        self.e_naechste = QLineEdit()
        self.e_naechste.setMaximumWidth(170)
        self.e_naechste.setPlaceholderText("z. B. 1")
        form.addRow("Nächste Nr.:", self.e_naechste)

        self.nummern = QComboBox()
        self.nummern.addItems(NUMMERN)
        form.addRow("Nummernkreis:", self.nummern)

        self.e_faellig = QLineEdit()
        self.e_faellig.setMaximumWidth(190)
        self.e_faellig.setPlaceholderText("leer = keine Frist")
        form.addRow("Zahlungsziel (Tage):", self.e_faellig)

        self.zahlung = QComboBox()
        self.zahlung.addItems(ZAHLUNG)
        form.addRow("Zahlung:", self.zahlung)

        # Eine einzige Vorlagenzuordnung im Tab Allgemein.
        self.ausgabe_art = QComboBox()
        self.ausgabe_art.addItem("Dokument und Bondruck", "dokument_bon")
        self.ausgabe_art.addItem("Dokument ohne Bon", "dokument")
        self.ausgabe_art.addItem("Nur Bon (keine Dokumentvorlage)", "bon")
        form.addRow("Ausgabeformat:", self.ausgabe_art)
        self.ausgabe_art.currentIndexChanged.connect(self._bon_only_gewechselt)
        self.vorlagen_selector = VorlagenSelector(w_allg)
        self.word_layout = self.vorlagen_selector.vorlage
        self.pdf_engine = self.vorlagen_selector.engine
        self.lbl_dokumentvorlage = QLabel("Dokumentvorlage:")
        form.addRow(self.lbl_dokumentvorlage, self.vorlagen_selector)
        for combo in (self.word_layout, self.pdf_engine):
            combo.currentIndexChanged.connect(self._formular_vorlage_synchronisieren)
        # Der Dokumenttyp legt einen Ausgabetyp für neue Dokumente fest.
        # Ein bereits gespeicherter Beleg behält immer seine Ausgabeversion.
        self.ausgabetyp_standard = QComboBox(w_allg)
        self.ausgabetyp_standard.setToolTip(
            "Vorbelegung für neue Dokumente. Gespeicherte Belege behalten ihre Formatversion.")
        self.ausgabetyp_standard.currentIndexChanged.connect(self._typ_vorschau_laden)
        self.lbl_ausgabetyp = QLabel("Automatischer Ausgabetyp:")
        form.addRow(self.lbl_ausgabetyp, self.ausgabetyp_standard)
        from ui.registry_form_layout import registry_symbolknopf
        self.b_vorlage_design = registry_symbolknopf(
            self.vorlagen_selector, "edit", "Im Dokumentendesigner bearbeiten",
            self._vorlage_im_designer_bearbeiten)
        self.vorlagen_selector.vorlagenaktion(self.b_vorlage_design)
        # Doppelklick-Ansicht je Typ: unabhängig von der Druck-Freigabe.
        self.vorschau_pdf = QCheckBox("PDF")
        self.vorschau_bon = QCheckBox("Bon")
        self.vorschau_standard = QComboBox()
        self.vorschau_standard.addItem("PDF", "pdf")
        self.vorschau_standard.addItem("Bon", "bon")
        preview_controls = QWidget(w_allg)
        preview_row = QHBoxLayout(preview_controls)
        preview_row.setContentsMargins(0, 0, 0, 0)
        preview_row.addWidget(self.vorschau_pdf)
        preview_row.addWidget(self.vorschau_bon)
        preview_row.addWidget(QLabel("Doppelklick:"))
        preview_row.addWidget(self.vorschau_standard)
        preview_row.addStretch()
        self.vorschau_controls = preview_controls
        self.vorschau_label = QLabel("Erlaubte Vorschauen:")
        form.addRow(self.vorschau_label, preview_controls)
        self.vorschau_pdf.toggled.connect(self._vorschau_optionen_ui)
        self.vorschau_bon.toggled.connect(self._vorschau_optionen_ui)
        self.anbieterliste_allgemein = QComboBox(w_allg)
        self.anbieterliste_allgemein.setAccessibleName("Anbieterliste")
        self.anbieterliste_oeffnen = QPushButton("Liste bearbeiten", w_allg)
        self.anbieterliste_oeffnen.setProperty("class", "secondary")
        self.anbieterliste_oeffnen.clicked.connect(self._anbieterliste_oeffnen)
        self.anbieterliste_zeile = QWidget(w_allg)
        anbieterzeile = QHBoxLayout(self.anbieterliste_zeile)
        anbieterzeile.setContentsMargins(0, 0, 0, 0)
        anbieterzeile.addWidget(self.anbieterliste_allgemein, 1)
        anbieterzeile.addWidget(self.anbieterliste_oeffnen)
        self.anbieterliste_form = form
        form.addRow("Anbieterliste:", self.anbieterliste_zeile)
        form.setRowVisible(self.anbieterliste_zeile, False)
        self.b_wordvariablen = QPushButton("Word-Platzhalter vorschlagen …")
        self.b_wordvariablen.setToolTip(
            "Unbekannte Platzhalter aus der gewählten Word-Vorlage zur Feldzuordnung vorschlagen.")
        self.b_wordvariablen.clicked.connect(self.formular_designer._variablen_ermitteln)
        form.addRow("", self.b_wordvariablen)
        self.reportlab_feldinfo = QLabel("")
        self.reportlab_feldinfo.setWordWrap(True)
        self.reportlab_feldinfo.setStyleSheet("color:#80caa4; font-size:11px;")
        form.addRow("", self.reportlab_feldinfo)

        # Folgetypen als umschaltbare Chips (QToolButton, checkable)
        def _chip_fuer_folge(name):
            chip = QToolButton(text=name, checkable=True)
            chip.setStyleSheet(
                "QToolButton { border: 1px solid #555; border-radius: 8px; "
                "padding: 3px 7px; color: palette(text); }"
                "QToolButton:hover { border-color: #3e9b72; }"
                "QToolButton:checked { background: #217346; "
                "border-color: #329768; color: white; }")
            return chip
        chips_widget, self.folge_chips = folgetypen_raster(
            [n for n, cfg in sorted(load_doktypen().items())
             if n != "Kassenbon" and cfg.get("art") != "vertrag"], _chip_fuer_folge)
        self.workflow_form.addRow("Erstellbare Folgetypen:", chips_widget)

        self.editor_tabs.addTab(w_allg, "Allgemein")

        # ===== Tab 2: Verhalten =====
        w_verh = QWidget()
        fv = QFormLayout(w_verh)
        fv.setHorizontalSpacing(14)
        fv.setVerticalSpacing(8)

        self.cb_aktiv = QCheckBox("Typ freigegeben (im 'Neues Dokument'-"
                                  "Dialog wählbar)")
        self.cb_aktiv.setChecked(True)
        # Die interne Checkbox bleibt nur zur Kompatibilität mit Alt-Konfigurationen.
        self.sichtbarkeit = QComboBox()
        self.sichtbarkeit.addItem("Öffentlich – im Dialog auswählbar", "oeffentlich")
        self.sichtbarkeit.addItem("Nur intern", "intern")
        self.sichtbarkeit.addItem("Deaktiviert", "deaktiviert")
        form.addRow("Sichtbarkeit:", self.sichtbarkeit)

        self.cb_standalone = QCheckBox("Ohne Auftrag erstellbar")
        self.cb_standalone.setChecked(True)
        self.workflow_form.addRow(self.cb_standalone)

        self.cb_mit_auftrag = QCheckBox("Mit Auftrag erstellbar")
        self.cb_mit_auftrag.setChecked(True)
        self.workflow_form.addRow(self.cb_mit_auftrag)

        self.cb_intern = QCheckBox(
            "Intern (nicht im 'Neues Dokument'-Dialog, nicht in der "
            "Bestellungsübersicht)")
        # Sichtbarkeit wird bereits unter Allgemein mit einer Auswahl gepflegt.

        self.cb_lager = QCheckBox("Lagerbestand abziehen")
        fv.addRow(self.cb_lager)
        self.cb_betrag = QCheckBox("Betrag zählt (Forderung / Verbindlichkeit)")
        self.cb_betrag.setChecked(True)
        fv.addRow(self.cb_betrag)

        self.cb_bezahlt = QCheckBox("Gilt sofort als bezahlt")
        fv.addRow(self.cb_bezahlt)

        self.cb_rabatt = QCheckBox("Rabatt im Dokument-Editor erlaubt "
                                   "(% / EUR, wie im POS)")
        fv.addRow(self.cb_rabatt)

        

        self.cb_storno = QCheckBox(
            "Stornorechnung möglich (Storno-Button auf diesem Typ)")
        self.workflow_form.addRow(self.cb_storno)
        self.cb_storno_bon = QCheckBox(
            "Bei Storno automatisch Stornobon drucken")
        self.cb_storno_bon.setChecked(False)
        self.cb_storno_bon.setToolTip(
            "Standardmäßig AUS. Gilt auch für Kassenbons dieses Dokumenttyps."
            " Ein manueller Nachdruck bleibt jederzeit möglich.")
        self.workflow_form.addRow(self.cb_storno_bon)
        self.cb_storno_pdf = QCheckBox(
            "Bei Storno automatisch PDF erzeugen (ggf. über Word)")
        self.cb_storno_pdf.setChecked(False)
        self.cb_storno_pdf.setToolTip(
            "Standardmäßig AUS: Storno ohne Word-PDF-Konvertierung. "
            "Nur bei aktivierter Option erstellt und speichert Sortware "
            "automatisch eine PDF; ein späterer manueller Export bleibt möglich.")
        self.workflow_form.addRow(self.cb_storno_pdf)

        self.cb_storno_pflicht = QCheckBox("Stornierung vor dem Löschen verlangen")
        self.cb_storno_pflicht.setToolTip(
            "Ist die Option aus, darf der Beleg ohne vorherige Stornierung gelöscht werden.")
        self.cb_storno_pflicht.setChecked(True)
        self.workflow_form.addRow(self.cb_storno_pflicht)

        # Fuer Auftragstypen zentraler Workflow: dieselben Regeln fuer
        # den Auftragstab, das Dokumentfenster und alle Datenansichten.
        self.auftrag_folgen = QGroupBox("Unterdokumente bei Auftraegen")
        folgen_form = QFormLayout(self.auftrag_folgen)
        folgen_form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.auftrag_abbruch_folge = QComboBox()
        self.auftrag_abbruch_folge.addItem(
            "Ausgestellte Dokumente stornieren, Entwuerfe entfernen (Standard)", "stornieren")
        self.auftrag_abbruch_folge.addItem("Alle Unterdokumente behalten", "behalten")
        self.auftrag_abbruch_folge.addItem(
            "Nur Entwuerfe entfernen, ausgestellte behalten", "entwuerfe_loeschen")
        folgen_form.addRow("Bei Abbruch:", self.auftrag_abbruch_folge)
        self.auftrag_loeschen_folge = QComboBox()
        self.auftrag_loeschen_folge.addItem(
            "Unterdokumente behalten (empfohlen)", "behalten")
        self.auftrag_loeschen_folge.addItem(
            "Nur Entwuerfe entfernen", "entwuerfe")
        self.auftrag_loeschen_folge.addItem(
            "Alle rechtlich loeschbaren entfernen, Nachweise behalten", "alle_erlaubten")
        folgen_form.addRow("Beim Loeschen:", self.auftrag_loeschen_folge)
        self.auftrag_folgen.setToolTip(
            "Storno-, Abbruch- und Zahlungsnachweise werden niemals automatisch geloescht. "
            "Ausgestellte Unterdokumente bleiben standardmaessig erhalten.")
        for combo in (self.auftrag_abbruch_folge, self.auftrag_loeschen_folge):
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(16)
            for i in range(combo.count()):
                combo.setItemData(i, combo.itemText(i), Qt.ToolTipRole)
        self.workflow_form.addRow(self.auftrag_folgen)

        self.beleg_richtung = QComboBox()
        self.beleg_richtung.addItem("Debitor · Ausgang / Forderung", "ausgang")
        self.beleg_richtung.addItem("Kreditor · Eingang / Verbindlichkeit", "eingang")
        self.workflow_form.addRow("Finanzrichtung:", self.beleg_richtung)
        self.cb_bearbeiten_storno = QCheckBox("Vor Bearbeitung stornieren und neu ausstellen")
        self.workflow_form.addRow(self.cb_bearbeiten_storno)
        self.cb_aenderungsdokument = QCheckBox("Bei Bearbeiten Änderungsdokument erstellen")
        self.workflow_form.addRow(self.cb_aenderungsdokument)
        self.aenderungs_typ = QComboBox()
        self.aenderungs_typ.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.aenderungs_typ.setMinimumContentsLength(15)
        self.workflow_form.addRow("Änderungsdokument (Typ / dessen Vorlage):", self.aenderungs_typ)
        self.cb_aenderungsdokument.toggled.connect(self.aenderungs_typ.setEnabled)

        self.cb_unterschrift = QCheckBox("Unterschriftszeile auf PDF")
        

        self.cb_preise = QCheckBox("Preise auf PDF anzeigen")
        self.cb_preise.setChecked(True)
        

        self.editor_tabs.addTab(w_verh, "Verhalten")
        self.editor_tabs.addTab(self.w_workflow, "Workflow")

        # ===== Nach-Erstellung (dieser Dokumenttyp) =====
        ne = QWidget()
        nv = QFormLayout(ne)
        nv.setHorizontalSpacing(14)
        nv.setVerticalSpacing(8)
        self.ne_ausgabe = QComboBox()
        from core.dokument_ausgabe_regeln import format_vorwahlen
        self.ne_ausgabe.addItems(format_vorwahlen())
        self.ne_ausgabe.setToolTip(
            "Ausgabe, die im Editor für NEUE Dokumente dieses Typs "
            "vorbelegt ist. 'Brief ohne Fenster' bietet das Adressetikett "
            "an (kein Brief-Fensterdruck).")
        nv.addRow("Ausgabe vorbelegen:", self.ne_ausgabe)
        nv.addRow(QLabel("Vorauswahl im Abschlussdialog"))
        self.ne_email = QCheckBox("E-Mail senden")
        self.ne_email.setChecked(True)
        nv.addRow(self.ne_email)
        self.ne_pdf = QCheckBox("PDF öffnen")
        nv.addRow(self.ne_pdf)
        self.ne_speichern = QCheckBox("PDF speichern unter")
        nv.addRow(self.ne_speichern)
        self.ne_druck = QCheckBox("Jetzt drucken")
        nv.addRow(self.ne_druck)
        self.ne_skip = QCheckBox("Abschlussdialog überspringen")
        nv.addRow(self.ne_skip)
        self.nach_erstellung_tab = ne
        self.editor_tabs.addTab(ne, "Nach-Erstellung")

        # Dokument- und Auftragsarten: gleiche Editor-Struktur. Status und
        # Grammatik gehören zu Allgemein statt in einen zusätzlichen Tab.
        self.genus = QComboBox()
        self.genus.addItems(["f", "m"])
        form.addRow("Genus (der/die):", self.genus)
        self.e_status = QLineEdit()
        self.e_status.setPlaceholderText("ausgestellt")
        form.addRow("Status neu:", self.e_status)

        # ===== Tab 4: Bon-Druck (Design je Dokumenttyp) =====
        try:
            from ui.bon_designer import BonDesignerWidget
            self.bon_designer = BonDesignerWidget(
                app, zeige_zielwahl=False, mit_buttons=False, externe_vorschau=True)
            w_bon = QWidget()
            fb = QVBoxLayout(w_bon)
            fb.setContentsMargins(0, 4, 0, 0)
            fb.addWidget(self.bon_designer)
            self.bon_tab = w_bon
            self.editor_tabs.addTab(w_bon, "Bon-Druck")
        except Exception as exc:      # Qt-Extras fehlen (Tests): ohne Bon
            self.bon_designer = None
            print(f"Bon-Designer nicht ladbar: {exc}")

        # Die Vorlage wird unter Allgemein, OCR im Anhänge-Register
        # und Feldbereiche im Formulardesigner konfiguriert. Dadurch gibt es
        # keinen zweiten Satz widersprüchlicher Optionen mehr.
        self.cb_ocr_anhaenge = self.formular_designer.ocr_anhaenge

        # ---- Buttons (unter den Tabs, rechtsbündiger Footer) ----
        btns = QHBoxLayout()
        btns.setSpacing(8)
        b_save = QPushButton("Änderungen speichern")
        b_save.clicked.connect(self._speichern)
        b_del = QPushButton("Löschen")
        b_del.setProperty("class", "danger")
        b_del.clicked.connect(self._loeschen)
        b_close = QPushButton("Abbrechen")
        b_close.setProperty("class", "secondary")
        b_close.clicked.connect(self._editor_zu)
        btns.addStretch()
        btns.addWidget(b_close)
        btns.addWidget(b_del)
        btns.addWidget(b_save)

        from ui.typ_email_editor import TypEmailEditor
        self.email_editor = TypEmailEditor(kompakt=True)
        self.editor_tabs.addTab(self.email_editor, "E-Mail & Rückmeldungen")
        from ui.reise_anbieterlisten_editor import ReiseAnbieterlistenEditor
        self.anbieterlisten_editor = ReiseAnbieterlistenEditor()
        listen_index = self.editor_tabs.addTab(self.anbieterlisten_editor, "Listen")
        self.editor_tabs.setTabVisible(listen_index, False)
        self.editor_tabs.currentChanged.connect(self._anbieterlisten_aktualisieren)
        self.anbieterliste_allgemein.currentTextChanged.connect(self._anbieterliste_fokus)
        self.anbieterlisten_editor.liste.currentTextChanged.connect(self._anbieterliste_spiegeln)
        tab_reihenfolge(self.editor_tabs, ["Allgemein", "Formular & Variablen",
            "Listen", "Workflow", "Verhalten", "Nach-Erstellung",
            "E-Mail & Rückmeldungen", "Bon-Druck"])
        kompakte_formulare(self.editor_tabs)
        from ui.pdf_render import PdfPreviewWidget
        self._typ_preview = QWidget()
        preview_layout = QVBoxLayout(self._typ_preview)
        preview_layout.setContentsMargins(4, 0, 0, 0)
        self._typ_preview_info = QLabel("Dokumentvorschau mit Beispieldaten")
        self._typ_preview_info.setWordWrap(True)
        self._typ_preview_pdf = PdfPreviewWidget(breite=500, ganze_seite=True)
        self._bon_preview_info = QLabel("Bondruck mit Beispieldaten")
        self._bon_preview_info.setWordWrap(True)
        self._bon_preview_scroll = QScrollArea()
        self._bon_preview_scroll.setWidgetResizable(True)
        self._bon_preview_scroll.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self._bon_preview_image = QLabel()
        self._bon_preview_image.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self._bon_preview_image.setStyleSheet("background: palette(base); padding: 8px;")
        self._bon_preview_scroll.setWidget(self._bon_preview_image)
        self._bon_preview_box = QWidget()
        bon_preview_layout = QVBoxLayout(self._bon_preview_box)
        bon_preview_layout.setContentsMargins(0, 0, 0, 0)
        bon_preview_layout.addWidget(self._bon_preview_info)
        bon_preview_layout.addWidget(self._bon_preview_scroll, 1)
        self._typ_pdf_box = QWidget()
        pdf_preview_layout = QVBoxLayout(self._typ_pdf_box)
        pdf_preview_layout.setContentsMargins(0, 0, 0, 0)
        pdf_preview_layout.addWidget(self._typ_preview_info)
        pdf_preview_layout.addWidget(self._typ_preview_pdf, 1)
        self._vorschau_stack = QStackedWidget()
        self._vorschau_stack.addWidget(self._typ_pdf_box)
        self._vorschau_stack.addWidget(self._bon_preview_box)
        preview_layout.addWidget(self._vorschau_stack, 1)
        self._typ_preview.hide()
        self.preview_toggle = QPushButton("Vorschau öffnen")
        self.preview_toggle.setProperty("class", "secondary")
        self.preview_toggle.setToolTip("Vorschau in eigenem Fenster öffnen")
        self.preview_toggle.clicked.connect(self._vorschau_popup_oeffnen)
        btns.insertWidget(0, self.preview_toggle)
        self._editor_dialog = editor_dialog_einsetzen(
            self, self.editor, self.editor_tabs, preview=self._typ_preview, aktionen=btns,
            feste_register=True)
        self._editor_dialog.platzGeaendert.connect(self._vorschau_layout_aktualisieren)
        self.editor_tabs.currentChanged.connect(self._vorschau_layout_aktualisieren)
        self.word_layout.currentIndexChanged.connect(self._typ_vorschau_laden)
        self.pdf_engine.currentIndexChanged.connect(self._typ_vorschau_laden)
        self.ausgabe_art.currentIndexChanged.connect(self._typ_vorschau_laden)
        self.ausgabe_art.currentIndexChanged.connect(self._vorschau_layout_aktualisieren)
        if self.bon_designer is not None:
            self.bon_designer.vorschauGeaendert.connect(self._bon_vorschau_aktualisieren)
        self._editor_dialog.finished.connect(self._dialog_beendet)

        self.refresh()

    # ------------------------------------------------------------- Table
    def refresh(self):
        self._loading = True
        daten = load_doktypen()
        # Der historische Kassenbon bleibt im Archiv/Bestand erhalten,
        # ist aber kein eigener neu konfigurierbarer Dokumenttyp mehr.
        zeilen = [(name, cfg) for name, cfg in sorted(daten.items())
                  if name not in ("Kassenbon", "Bestellung")]
        # "Bestellung" bleibt intern als historisches Auftrags-Record-
        # Kennzeichen erhalten; bearbeiten lässt sich die Auftragsart im
        # eigenen Auftragstypen-Editor. Bestellbestätigung ist das Dokument.
        self.table.setRowCount(len(zeilen))
        for r, (name, cfg) in enumerate(zeilen):
            # Typ (mit Präfix-Badge)
            typ_item = QTableWidgetItem(name if name.strip() else "Unbenannter Alt-Dokumenttyp (inaktiv)")
            typ_item.setData(Qt.UserRole, name)
            self.table.setItem(r, 0, typ_item)
            self.table.setItem(r, 1, QTableWidgetItem(cfg.get("prefix", "")))
            self.table.setItem(r, 2, QTableWidgetItem(
                str(peek_naechste_nummer(name))))
            faellig = cfg.get("faellig_tage")
            self.table.setItem(r, 3, QTableWidgetItem(
                f"{faellig} Tage" if faellig else "—"))
            folge = cfg.get("folgetypen") or []
            self.table.setItem(r, 4, QTableWidgetItem(
                ", ".join(folge) if folge else "—"))
            aktiv = QTableWidgetItem("Ja" if cfg.get("aktiv", True)
                                     else "Nein")
            aktiv.setForeground(QColor("#4caf7d" if cfg.get("aktiv", True)
                                       else "#e05c5c"))
            self.table.setItem(r, 5, aktiv)
            self.table.setItem(r, 6, QTableWidgetItem("Bearbeiten"))
        self._loading = False
        filter_tabelle(self.table, self.suche.text())

    def _zeile_gewaehlt(self):
        """Einfacher Klick markiert nur. Der Editor öffnet per Doppelklick."""
        return

    def _bearbeiten_aktuell(self):
        """Kontextmenü: markierten Typ im Editor öffnen (ohne die
        Auswahl-Logik anzustoßen)."""
        items = self.table.selectedItems()
        if items and items[0].data(Qt.UserRole):
            self._editor_oeffnen(items[0].data(Qt.UserRole))

    def _loeschen_markiert(self):
        """Markierten Typ löschen (auch ohne offenen Editor)."""
        return markierten_typ_loeschen(self, Qt.UserRole)

    # ------------------------------------------------------------- Editor
    def _editor_oeffnen(self, name):
        cfg = load_doktypen().get(name) or {}
        if cfg.get("docx_vorlage"):
            from core.vorlagen_migration import migriere_alte_word_vorlage
            try:
                cfg, geaendert = migriere_alte_word_vorlage(name, cfg)
                if geaendert:
                    typen = load_doktypen()
                    typen[name] = cfg
                    save_doktypen(typen)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "Alte Word-Vorlage", str(exc))
        self._edit_name = name
        self._anbieterlisten_setzen(name, cfg)
        self.email_editor.laden(name, cfg=cfg)
        self.email_editor.rechnungsanlage_laden(cfg)
        self.email_editor.rueckmeldung_laden(cfg)
        self.formular_designer.set_typ_name(name)
        self.formular_designer.laden(cfg)
        self.editor.setTitle(f"Dokumenttyp bearbeiten — {name}")
        self.e_name.setText(name)
        self.kategorie_editor.laden(name, "dokument")
        self.e_prefix.setText(cfg.get("prefix", ""))
        kreis = cfg.get("nummernkreis", "zeitstempel")
        self.nummern.setCurrentText(kreis)
        if kreis == "fortlaufend":
            self.e_naechste.setText(
                str(int(peek_naechste_nummer(name).split("-")[-1]) or 1))
        else:
            self.e_naechste.setText("")
        self.e_faellig.setText("" if cfg.get("faellig_tage") is None
                               else str(cfg["faellig_tage"]))
        self.zahlung.setCurrentText(cfg.get("zahlung", "optional"))
        folge = cfg.get("folgetypen") or []
        for n, chip in self.folge_chips.items():
            chip.setChecked(n in folge)
        self.cb_aktiv.setChecked(cfg.get("aktiv", True))
        status = ("deaktiviert" if not cfg.get("aktiv", True)
                  else "intern" if cfg.get("intern", False) else "oeffentlich")
        self.sichtbarkeit.setCurrentIndex(max(0, self.sichtbarkeit.findData(status)))
        self.cb_standalone.setChecked(cfg.get("standalone", True))
        self.cb_mit_auftrag.setChecked(cfg.get("mit_auftrag", True))
        self.cb_intern.setChecked(cfg.get("intern", False))
        self.cb_lager.setChecked(cfg.get("lagerabzug", False))
        self.cb_betrag.setChecked(cfg.get("zaehlt_betrag", True))
        self.cb_bezahlt.setChecked(cfg.get("gilt_als_bezahlt", False))
        self.cb_rabatt.setChecked(cfg.get("rabatt_erlaubt", False))
        modus = "bon" if cfg.get("bon_only") else ("dokument_bon" if cfg.get("bon_druck", True) else "dokument")
        self.ausgabe_art.setCurrentIndex(self.ausgabe_art.findData(modus))
        self._bon_only_gewechselt()
        self.cb_ocr_anhaenge.setChecked(bool(cfg.get("ocr_anhaenge", False)))
        self.cb_storno.setChecked(cfg.get("stornierbar", False))
        self.cb_storno_bon.setChecked(cfg.get("storno_bon_automatisch", False))
        self.cb_storno_pdf.setChecked(cfg.get("storno_pdf_automatisch", False))
        self.cb_storno_pflicht.setChecked(cfg.get("storno_pflicht", True))
        self._auftragsfolgen_laden(name, cfg)
        self._aenderungsoptionen_laden(cfg)
        self.cb_unterschrift.setChecked(cfg.get("unterschrift", False))
        self.cb_preise.setChecked(cfg.get("preise_anzeigen", True))
        self.genus.setCurrentText(cfg.get("genus", "f"))
        self.e_status.setText(cfg.get("status_neu", "ausgestellt"))
        vorlage = cfg.get("word_layout") or ""
        engine = "reportlab" if cfg.get("pdf_engine") == "reportlab" \
            else "word"
        self._vorlage_waehlen(vorlage, engine)
        self._ausgabetypen_befuellen(cfg.get("ausgabetyp_standard"))
        from core.beleg_vorschau_optionen import vorschau_optionen
        opts = vorschau_optionen({"typ": name}, cfg)
        with QSignalBlocker(self.vorschau_pdf), QSignalBlocker(self.vorschau_bon):
            self.vorschau_pdf.setChecked(bool(cfg.get("vorschau_pdf", True)))
            self.vorschau_bon.setChecked(bool(cfg.get("vorschau_bon", True)))
            if not (self.vorschau_pdf.isChecked() or self.vorschau_bon.isChecked()):
                self.vorschau_pdf.setChecked(True)
        self._vorschau_optionen_ui()
        self.vorschau_standard.setCurrentIndex(max(0,
            self.vorschau_standard.findData(cfg.get("vorschau_standard") or opts["standard"])))
        # Nach-Erstellung-Optionen dieses Typs
        from settings import load_settings
        global_options = load_settings(include_secrets=False)
        ne = dict(ausgabe=global_options.get('ausgabe_vorbelegung', 'Digital'),
                  email=global_options.get('nach_erstellung_email', True),
                  pdf=global_options.get('nach_erstellung_pdf', False),
                  druck=global_options.get('nach_erstellung_druck', False),
                  ueberspringen=global_options.get('nach_erstellung_ueberspringen', False))
        ne.update(cfg.get('nach_erstellung') or {})
        _ausgabe = ne.get("ausgabe", "Digital")
        if self.ne_ausgabe.findText(_ausgabe) < 0:
            self.ne_ausgabe.addItem(_ausgabe)
        self.ne_ausgabe.setCurrentText(_ausgabe)
        self.ne_email.setChecked(ne.get("email", True))
        self.ne_pdf.setChecked(ne.get("pdf", False))
        self.ne_speichern.setChecked(ne.get("speichern", False))
        self.ne_druck.setChecked(ne.get("druck", False))
        self.ne_skip.setChecked(ne.get("ueberspringen", False))
        # Bon-Design dieses Typs in den Bon-Druck-Tab laden
        if getattr(self, "bon_designer", None) is not None:
            self.bon_designer.set_typ(name)
        # Titel/Einleitungstext werden im Vorlagen-Editor gepflegt und
        # beim Speichern unveraendert gelassen – hier waehlt man nur
        # die Vorlage (Layout + Ausgabe in einem Auswahlwert).
        self.editor_tabs.setCurrentIndex(0)
        self._editor_dialog.setWindowTitle(self.editor.title())
        self.editor.show()
        self._vorschau_layout_aktualisieren()
        self._editor_dialog._sortware_resize()
        self._typ_vorschau_laden()
        self._editor_dialog.exec()

    def _bon_only_gewechselt(self, *_):
        """Bon-Only blendet Vorlagen-/Nach-Erstellungspfad aus.

        Der FormularDesigner bleibt aktiv; seine Feldschlüssel erscheinen
        später im gespeicherten Beleg und können im Bondesigner benutzt werden.
        """
        nur_bon = self.ausgabe_art.currentData() == "bon"
        self.vorlagen_selector.setVisible(not nur_bon)
        self.lbl_dokumentvorlage.setVisible(not nur_bon)
        self.b_wordvariablen.setVisible(not nur_bon and self.vorlagen_selector.auswahl()[1] == "word")
        self.reportlab_feldinfo.setVisible(not nur_bon and self.vorlagen_selector.auswahl()[1] == "reportlab")
        if hasattr(self, "nach_erstellung_tab"):
            for i in range(self.editor_tabs.count()):
                seite = self.editor_tabs.widget(i)
                formular = seite.widget() if isinstance(seite, QScrollArea) else seite
                if formular is self.nach_erstellung_tab:
                    self.editor_tabs.setTabVisible(i, not nur_bon)
                    break
        selbst_bon = self.ausgabe_art.currentData() != "dokument"
        if getattr(self, "bon_tab", None) is not None:
            self.editor_tabs.setTabVisible(self.editor_tabs.indexOf(self.bon_tab), selbst_bon)
        beide = selbst_bon and not nur_bon
        self.vorschau_controls.setVisible(beide)
        self.vorschau_label.setVisible(beide)
        # Auch das vorbelegte Ausgabeformat und die Word-Hilfen richten sich
        # nach der aktuellen Ausgabeart, nicht nur nach dem Engine-Wechsel.
        self._formular_vorlage_synchronisieren()

    # ------------------------------------- Einheitliche Vorlagen-Auswahl
    def _formular_vorlage_synchronisieren(self, *_):
        # Bestehende Slot-Signatur für die Qt-Signalverbindungen beibehalten.
        formular_vorlage_synchronisieren(self)
        self._ausgabetyp_aktivieren()

    def _vorschau_optionen_ui(self, *_):
        pdf = self.vorschau_pdf.isChecked()
        bon = self.vorschau_bon.isChecked()
        if not (pdf or bon):
            # Ein Dokumenttyp darf nicht mit zwei gesperrten Ansichten
            # gespeichert werden; die zuletzt abgewählte Option bleibt an.
            source = self.sender()
            if source is self.vorschau_pdf:
                self.vorschau_pdf.setChecked(True)
            else:
                self.vorschau_bon.setChecked(True)
            return
        selected = self.vorschau_standard.currentData()
        self.vorschau_standard.clear()
        if pdf:
            self.vorschau_standard.addItem("PDF", "pdf")
        if bon:
            self.vorschau_standard.addItem("Bon", "bon")
        idx = self.vorschau_standard.findData(selected)
        self.vorschau_standard.setCurrentIndex(max(0, idx))

    def _ausgabetyp_aktivieren(self):
        if not hasattr(self, "ausgabetyp_standard"):
            return
        aktiv = (self.ausgabe_art.currentData() != "bon"
                 and self.pdf_engine.currentData() == "reportlab")
        self.ausgabetyp_standard.setEnabled(aktiv)
        self.lbl_ausgabetyp.setEnabled(aktiv)
        self.ausgabetyp_standard.setVisible(self.ausgabe_art.currentData() != "bon")
        self.lbl_ausgabetyp.setVisible(self.ausgabe_art.currentData() != "bon")
        self.b_vorlage_design.setVisible(self.ausgabe_art.currentData() != "bon")
        self.ausgabetyp_standard.setToolTip(
            "Nur bei ReportLab-Ausgabe verfügbar; bei Word-Vorlagen wird kein Ausgabetyp angewendet."
            if not aktiv else "Standard-Ausgabetyp für neue Dokumente dieses Typs")
        self.b_vorlage_design.setEnabled(self.ausgabe_art.currentData() != "bon")

    def _ausgabetypen_befuellen(self, vorher=None):
        if not hasattr(self, "ausgabetyp_standard"):
            return
        from PySide6.QtCore import QSignalBlocker
        from ui.ausgabetypen_dialog import output_library
        with QSignalBlocker(self.ausgabetyp_standard):
            combo = self.ausgabetyp_standard
            combo.clear()
            combo.addItem("Automatisch (globale Einstellung)", None)
            # Die Bibliothek enthält selbst den Ausgabetyp »Digital«.
            # Nicht zusätzlich einen Eintrag mit gleicher Beschriftung erzeugen.
            for meta in output_library().liste():
                wert = "Digital" if meta["name"].strip().casefold() == "digital" else meta["id"]
                if combo.findText(meta["name"]) < 0:
                    combo.addItem(meta["name"], wert)
            if combo.findData("Digital") < 0:
                combo.insertItem(1, "Digital", "Digital")
            idx = combo.findData(vorher)
            combo.setCurrentIndex(max(0, idx))
        self._ausgabetyp_aktivieren()

    def _vorlage_im_designer_bearbeiten(self):
        """Direkt den passenden ReportLab-Entwurf öffnen; keine PDF-Änderung
        an bereits erstellten Dokumenten oder ungespeicherten Typdaten."""
        from ui.reportlab_bibliothek_dialog import ReportLabBibliothekDialog
        dialog = ReportLabBibliothekDialog(self.app, self._editor_dialog)
        dialog.refresh()
        typ = self._edit_name or self.e_name.text().strip()
        layout = self._vorlage_wahl()[0]
        entries = dialog._bibliothek.liste()
        match = next((m for m in entries if m.get("dokumenttyp") == typ
                      and (m.get("word_counterpart") == layout or not m.get("word_counterpart"))), None)
        if match is None:
            match = next((m for m in entries if m.get("word_counterpart") == layout), None)
        if match is not None:
            dialog.waehlen(match["id"])
            dialog.bearbeiten()
        else:
            QMessageBox.information(self, "Dokumentendesigner",
                "Für diese Vorlage ist noch kein bearbeitbarer Designer-Entwurf vorhanden. "
                "Du kannst in der geöffneten Bibliothek einen neuen Entwurf anlegen.")
        dialog.exec()
        self._typ_vorschau_laden()

    def _vorlagen_befuellen(self, schluessel="", engine="word"):
        self.vorlagen_selector.setzen(schluessel, engine)

    def _vorlage_waehlen(self, schluessel, engine):
        self.vorlagen_selector.setzen(schluessel, engine)
        self._formular_vorlage_synchronisieren()

    def _anbieterlisten_setzen(self, name, cfg):
        sichtbar = name == "Reiseplanung"
        self.editor_tabs.setTabVisible(self.editor_tabs.indexOf(self.anbieterlisten_editor), sichtbar)
        self.anbieterliste_form.setRowVisible(self.anbieterliste_zeile, sichtbar)
        if sichtbar:
            self.anbieterlisten_editor.laden(cfg)
            self._anbieterliste_spiegeln()

    def _anbieterliste_spiegeln(self, *_):
        quelle = self.anbieterlisten_editor.liste
        ziel = self.anbieterliste_allgemein
        daten = [quelle.itemText(i) for i in range(quelle.count())]
        with QSignalBlocker(ziel):
            if daten != [ziel.itemText(i) for i in range(ziel.count())]:
                ziel.clear()
                ziel.addItems(daten)
            ziel.setCurrentText(quelle.currentText())

    def _anbieterliste_fokus(self, name):
        if self._edit_name == "Reiseplanung":
            self.anbieterlisten_editor.liste.setCurrentText(name)

    def _anbieterliste_oeffnen(self):
        if self._edit_name != "Reiseplanung":
            return
        self.editor_tabs.setCurrentWidget(self.anbieterlisten_editor)
        self.anbieterlisten_editor.eintraege.setFocus()

    def _anbieterlisten_aktualisieren(self, *_):
        if self._edit_name != "Reiseplanung":
            return
        if self.editor_tabs.currentIndex() not in (
                0, self.editor_tabs.indexOf(self.anbieterlisten_editor)):
            return
        try:
            cfg = self.formular_designer.konfiguration()
        except ValueError:
            return  # Unvollständige Formularänderungen erst beim Speichern prüfen.
        self.anbieterlisten_editor.gruppen_aktualisieren(cfg)
        self._anbieterliste_spiegeln()

    def _vorschau_layout_aktualisieren(self, *_):
        """Gleicher Fensterrahmen; Vorschau folgt nur dem verfügbaren Platz."""
        register = self.editor_tabs.tabText(self.editor_tabs.currentIndex())
        bon = register == "Bon-Druck"
        geeignet = bon or (register != "Formular & Variablen"
                            and self.ausgabe_art.currentData() != "bon")
        sichtbar = geeignet and self._editor_dialog.width() >= 1050 and register in ("Allgemein", "Bon-Druck")
        war_sichtbar = not self._typ_preview.isHidden()
        vorher = self._vorschau_stack.currentWidget()
        self._vorschau_stack.setCurrentWidget(self._bon_preview_box if bon else self._typ_pdf_box)
        self._typ_preview.setVisible(sichtbar)
        self.preview_toggle.setVisible(geeignet and not sichtbar)
        if sichtbar and bon:
            self._bon_vorschau_aktualisieren()
        elif sichtbar and (not war_sichtbar or vorher is not self._typ_pdf_box):
            self._typ_vorschau_laden()

    def _bon_vorschau_aktualisieren(self):
        if self.bon_designer is None:
            return
        pm = getattr(self.bon_designer, "_preview_original", None)
        if pm is None or pm.isNull():
            self._bon_preview_image.setText("Das Druckbild ist momentan nicht verfügbar.")
            return
        breite = max(230, self._bon_preview_scroll.viewport().width() - 30)
        bild = pm.scaledToWidth(min(pm.width(), breite), Qt.SmoothTransformation)
        self._bon_preview_image.setPixmap(bild)

    def _vorschau_popup_oeffnen(self):
        register = self.editor_tabs.tabText(self.editor_tabs.currentIndex())
        popup = QDialog(self._editor_dialog)
        popup.setWindowTitle("Bon-Druckbild" if register == "Bon-Druck" else "Dokumentvorschau")
        layout = QVBoxLayout(popup)
        if register == "Bon-Druck":
            self._bon_vorschau_aktualisieren()
            scroller = QScrollArea(popup)
            scroller.setWidgetResizable(True)
            scroller.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
            bild = QLabel(popup)
            bild.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
            pm = getattr(self.bon_designer, "_preview_original", None)
            if pm is not None and not pm.isNull():
                bild.setPixmap(pm)
            else:
                bild.setText("Bonvorschau nicht verfügbar")
            scroller.setWidget(bild)
            layout.addWidget(scroller, 1)
        else:
            from ui.pdf_render import PdfPreviewWidget
            self._typ_vorschau_laden(force=True)
            viewer = PdfPreviewWidget(popup, ganze_seite=True)
            layout.addWidget(viewer, 1)
            if getattr(self, "_typ_vorschau_bytes", None):
                viewer.load(self._typ_vorschau_bytes)
        close = QPushButton("Schließen")
        close.clicked.connect(popup.accept)
        layout.addWidget(close)
        from ui.sizing import fit_to_screen
        fit_to_screen(popup, 850, 800, min_w=420, min_h=440)
        popup.exec()

    def _typ_vorschau_laden(self, *_, force=False):
        if self._typ_preview.isHidden() and not force:
            return
        self._typ_vorschau_bytes = None
        self._typ_preview_pdf._leeren()
        if self.ausgabe_art.currentData() == "bon":
            self._typ_preview_info.setText("Die Bonvorschau für diesen Typ befindet sich im Register Bon-Druck.")
            return
        try:
            from integrations.reportlab_designer.system_templates import systemvorlage
            from integrations.reportlab_designer.vendor.sortware_bindings import beispieldaten, bind_spec
            from integrations.reportlab_designer.vendor.app.spec import load_spec
            from integrations.reportlab_designer.vendor.app.render import render_pdf
            from integrations.reportlab_designer.standard_layout import korrektur_layout

            key, engine = self._vorlage_wahl()
            typ = self._edit_name or self.e_name.text().strip() or "Dokument"
            spec = None
            data = beispieldaten()
            data["beleg"].update(typ=typ, titel=typ)
            ausgabe_id = self.ausgabetyp_standard.currentData()
            from services.vorlagen_preview import (reise_typvorschau_pdf,
                reise_typvorschau_daten, vorschau_ausgabe)
            ausgabe = {}
            if engine == "reportlab":
                from settings import load_settings
                from ui.ausgabetypen_dialog import output_library
                ausgabe = vorschau_ausgabe(
                    output_library(), ausgabe_id, self.ne_ausgabe.currentText(),
                    load_settings(include_secrets=False).get("ausgabe_vorbelegung"))
            if engine == "reportlab" and self._edit_name:
                from pathlib import Path
                from core.storage import data_dir
                from integrations.reportlab_designer.document_output import quellvorlage
                company = self.app.get_company_data().get("name", "")
                demo = {}
                if typ == "Reiseplanung" and key == "reiseplanung":
                    demo, meta = reise_typvorschau_daten(typ, data, ausgabe)
                spec = quellvorlage(Path(data_dir()) / "vorlagen" / "reportlab_designer",
                                   typ, company, demo, key)
                if demo and spec and spec.get("_sortware_reiseplanung") and not spec.get("_sortware_reiseplanung_template"):
                    data["beleg"].update(meta, _word_record=demo)
            reise_pdf = (reise_typvorschau_pdf(key, typ, data, ausgabe)
                         if engine == "reportlab" and spec is None else None)
            if reise_pdf is not None:
                self._typ_vorschau_bytes = reise_pdf
            else:
                if spec is None:
                    spec = systemvorlage(key)
                    if typ == "Rechnungskorrektur" and key == "rechnung_kompakt":
                        spec = korrektur_layout(spec)
                if ausgabe:
                    data["beleg"].setdefault("_word_record", {})["ausgabe"] = ausgabe
                self._typ_vorschau_bytes = render_pdf(load_spec(bind_spec(spec, data)))
            self._typ_preview_pdf.load(self._typ_vorschau_bytes)
            self._typ_preview_info.setText(f"{typ} · Vorschau mit Beispieldaten"
                + (" · Word-Layout angenähert" if engine == "word" else ""))
        except (ValueError, OSError, RuntimeError) as exc:
            self._typ_preview_info.setText(f"Vorschau nicht verfügbar: {exc}")

    def _vorlage_wahl(self):
        return self.vorlagen_selector.auswahl()

    def _neu(self):
        self._edit_name = None
        self._anbieterlisten_setzen(None, {})
        self.email_editor.laden("Neuer Dokumenttyp")
        self.email_editor.rechnungsanlage_laden({})
        self.email_editor.rueckmeldung_laden({})
        self.formular_designer.laden({})
        self.formular_designer.set_typ_name("Neuer Dokumenttyp")
        self.editor.setTitle("Neuer Dokumenttyp")
        self.e_name.clear()
        self.kategorie_editor.laden("", "dokument")
        self.e_prefix.clear()
        self.e_naechste.clear()
        self.e_faellig.clear()
        self.nummern.setCurrentText("fortlaufend")
        self.zahlung.setCurrentText("optional")
        for chip in self.folge_chips.values():
            chip.setChecked(False)
        self.cb_aktiv.setChecked(True)
        self.sichtbarkeit.setCurrentIndex(0)
        self.cb_standalone.setChecked(True)
        self.cb_mit_auftrag.setChecked(True)
        self.cb_intern.setChecked(False)
        self.cb_lager.setChecked(False)
        self.cb_betrag.setChecked(True)
        self.cb_bezahlt.setChecked(False)
        self.cb_rabatt.setChecked(False)
        self.ausgabe_art.setCurrentIndex(0)
        self._bon_only_gewechselt()
        self.cb_storno.setChecked(False)
        self.cb_storno_bon.setChecked(False)
        self.cb_storno_pdf.setChecked(False)
        self.cb_storno_pflicht.setChecked(True)
        self._auftragsfolgen_laden("", {})
        self.cb_ocr_anhaenge.setChecked(False)
        self._aenderungsoptionen_laden({})
        self.cb_unterschrift.setChecked(False)
        self.cb_preise.setChecked(True)
        self.genus.setCurrentText("f")
        self.e_status.clear()
        self._vorlage_waehlen("", "word")
        self._ausgabetypen_befuellen(None)
        self.vorschau_pdf.setChecked(True)
        self.vorschau_bon.setChecked(True)
        self._vorschau_optionen_ui()
        self.vorschau_standard.setCurrentIndex(max(0,
            self.vorschau_standard.findData("pdf")))
        # Bon-Designer: Startbeispiel (noch nicht gespeichert)
        if getattr(self, "bon_designer", None) is not None:
            self.bon_designer._typ_gewechselt()
        self.editor_tabs.setCurrentIndex(0)
        self._editor_dialog.setWindowTitle(self.editor.title())
        self._editor_dialog._sortware_resize()
        self.editor.show()
        self._vorschau_layout_aktualisieren()
        self.e_name.setFocus()
        self._editor_dialog.exec()

    def _dialog_beendet(self, _result):
        self._edit_name = None
        self.table.clearSelection()

    def _editor_zu(self):
        self._editor_dialog.accept()
        self._edit_name = None
        self.table.clearSelection()

    def _name_final(self):
        """Name: bei bestehendem Typ fix; neu = Eingabe (Pflicht)."""
        name = self.e_name.text().strip()
        if not name:
            QMessageBox.warning(self, "Dokumenttyp",
                                "Bitte eine Bezeichnung angeben.")
            return None
        daten = load_doktypen()
        if self._edit_name and self._edit_name != name \
                and name in daten:
            QMessageBox.warning(self, "Dokumenttyp",
                                f"Typ '{name}' existiert bereits.")
            return None
        return name

    def _auftragsfolgen_laden(self, name, cfg):
        self.auftrag_folgen.setVisible(name == "Bestellung")
        for combo, key, default in (
                (self.auftrag_abbruch_folge, "auftrag_abbruch_unterdokumente", "stornieren"),
                (self.auftrag_loeschen_folge, "auftrag_loeschen_unterdokumente", "behalten")):
            index = combo.findData(cfg.get(key, default))
            combo.setCurrentIndex(index if index >= 0 else 0)

    def _aenderungsoptionen_laden(self, cfg):
        if self._edit_name == "Rechnung":
            cfg = {**cfg, "bearbeiten_storno_pflicht": False,
                   "aenderungsdokument_erstellen": True,
                   "aenderungsdokument_typ": "Rechnungskorrektur"}
        self.beleg_richtung.setCurrentIndex(max(0, self.beleg_richtung.findData(cfg.get("beleg_richtung", "ausgang"))))
        self.cb_bearbeiten_storno.setChecked(cfg.get("bearbeiten_storno_pflicht", False))
        self.cb_aenderungsdokument.setChecked(cfg.get("aenderungsdokument_erstellen", False))
        self.aenderungs_typ.clear()
        self.aenderungs_typ.addItem("Bitte Dokumenttyp mit Vorlage auswählen", "")
        for typ, konfig in sorted(load_doktypen().items()):
            if (konfig.get("aktiv", True) and konfig.get("art") != "vertrag"
                    and typ not in ("Bestellung", "Storno", "Abbruch")):
                self.aenderungs_typ.addItem(f"{typ} · {konfig.get('word_layout') or 'Standardvorlage'}", typ)
        self.aenderungs_typ.setCurrentIndex(max(0, self.aenderungs_typ.findData(cfg.get("aenderungsdokument_typ", ""))))
        self.aenderungs_typ.setEnabled(self.cb_aenderungsdokument.isChecked())
        gesetzlich_fix = self._edit_name == "Rechnung"
        self.cb_bearbeiten_storno.setEnabled(not gesetzlich_fix)
        self.cb_aenderungsdokument.setEnabled(not gesetzlich_fix)
        self.aenderungs_typ.setEnabled(not gesetzlich_fix and self.cb_aenderungsdokument.isChecked())

    def _speichern(self):
        name = self._name_final()
        if not name:
            return
        try:
            self.email_editor.pruefen(nur_aenderungen=True)
        except ValueError as exc:
            return QMessageBox.warning(self, "E-Mail & Rückmeldungen", str(exc))
        if self.cb_aenderungsdokument.isChecked() and not self.aenderungs_typ.currentData():
            return QMessageBox.warning(self, "Änderungsdokument", "Bitte einen Dokumenttyp und dessen Vorlage auswählen.")
        try:
            faellig = (int(self.e_faellig.text())
                       if self.e_faellig.text().strip() else None)
        except ValueError:
            return QMessageBox.warning(self, "Dokumenttyp",
                                       "Zahlungsziel muss eine Zahl sein.")
        try:
            formular_cfg = self.formular_designer.konfiguration()
        except ValueError as exc:
            return QMessageBox.warning(self, "Formular", str(exc))
        folge = [n for n, chip in self.folge_chips.items()
                 if chip.isChecked()]
        daten = load_doktypen()
        cfg = daten.get(name, _voll({}))
        cfg.update({
            "prefix": self.e_prefix.text().strip() or "X",
            "genus": self.genus.currentText(),
            "nummernkreis": self.nummern.currentText(),
            "standalone": self.cb_standalone.isChecked(),
            "mit_auftrag": self.cb_mit_auftrag.isChecked(),
            "intern": self.sichtbarkeit.currentData() == "intern",
            "aktiv": self.sichtbarkeit.currentData() != "deaktiviert",
            "zahlung": self.zahlung.currentText(),
            "faellig_tage": faellig,
            "lagerabzug": self.cb_lager.isChecked(),
            "zaehlt_betrag": self.cb_betrag.isChecked(),
            "gilt_als_bezahlt": self.cb_bezahlt.isChecked(),
            "status_neu": self.e_status.text().strip() or "ausgestellt",
            "unterschrift": self.cb_unterschrift.isChecked(),
            "preise_anzeigen": self.cb_preise.isChecked(),
            "bon_druck": self.ausgabe_art.currentData() != "dokument",
            "bon_only": self.ausgabe_art.currentData() == "bon",
            "ocr_anhaenge": self.cb_ocr_anhaenge.isChecked(),
            "rabatt_erlaubt": self.cb_rabatt.isChecked(),
            "stornierbar": self.cb_storno.isChecked(),
            "storno_bon_automatisch": self.cb_storno_bon.isChecked(),
            "storno_pdf_automatisch": self.cb_storno_pdf.isChecked(),
            "storno_pflicht": self.cb_storno_pflicht.isChecked(),
            "auftrag_abbruch_unterdokumente": self.auftrag_abbruch_folge.currentData(),
            "auftrag_loeschen_unterdokumente": self.auftrag_loeschen_folge.currentData(),
            "beleg_richtung": self.beleg_richtung.currentData(),
            "bearbeiten_storno_pflicht": self.cb_bearbeiten_storno.isChecked(),
            "aenderungsdokument_erstellen": self.cb_aenderungsdokument.isChecked(),
            "aenderungsdokument_typ": self.aenderungs_typ.currentData() or "",
            "folgetypen": folge,
            "word_layout": self._vorlage_wahl()[0],
            "pdf_engine": self._vorlage_wahl()[1],
            "vorschau_pdf": self.vorschau_pdf.isChecked(),
            "vorschau_bon": self.vorschau_bon.isChecked(),
            "vorschau_standard": self.vorschau_standard.currentData() or "pdf",
            "email_rechnung_anlage": (
                self.email_editor.rechnungsanlage.currentData() or "normal"
                if name == "Rechnung" else cfg.get("email_rechnung_anlage", "normal")),
            "ausgabetyp_standard": (self.ausgabetyp_standard.currentData()
                if self.pdf_engine.currentData() == "reportlab" else None),
            # Formularbereiche besitzen nur eine Quelle: formular_tabs.
            "nach_erstellung": {
                "ausgabe": self.ne_ausgabe.currentText(),
                "email": self.ne_email.isChecked(),
                "pdf": self.ne_pdf.isChecked(),
                "speichern": self.ne_speichern.isChecked(),
                "druck": self.ne_druck.isChecked(),
                "ueberspringen": self.ne_skip.isChecked(),
            },
        })
        cfg.update(formular_cfg)
        if name == "Reiseplanung":
            listen = self.anbieterlisten_editor.konfiguration()
            if listen:
                cfg[self.anbieterlisten_editor.SCHLUESSEL] = listen
            else:
                cfg.pop(self.anbieterlisten_editor.SCHLUESSEL, None)
            try:
                cfg.update(self.email_editor.rueckmeldung_einstellungen())
            except ValueError as exc:
                QMessageBox.warning(self, "E-Mail-Rückmeldungen", str(exc))
                return
        cfg.pop("editor_felder", None)  # bisher doppelte, überholte Auswahl
        if name == "Reisekostenabrechnung":
            # Nach einer bewusst gespeicherten Formularänderung dürfen
            # historische Selbstheilungs-Migrationen keine entfernten Felder
            # oder Registerkarten erneut anlegen.
            cfg["_reise_formular_upgrade_v2"] = True
            cfg["_reise_layout_repariert_v3"] = True
        # Auswahl ist nun der eindeutige Vorlagenbezug, nicht ein lokaler DOCX-Pfad.
        # Bestehende Datei wird nicht gelöscht (Altbestände bleiben rekonstruierbar).
        cfg["docx_vorlage"] = ""
        daten[name] = cfg
        try:
            save_doktypen(daten)
        except ValueError as exc:
            QMessageBox.warning(self, "Dokumenttyp", str(exc))
            return
        self.kategorie_editor.speichern(name, "dokument")
        # Bon-Design des Typs persistieren (aus dem Bon-Druck-Tab)
        if getattr(self, "bon_designer", None) is not None:
            self.bon_designer.speichern_in(name)
        self.email_editor.typ = name
        self.email_editor.speichern()
        # 'Nächste Nr.' nur beim fortlaufenden Nummernkreis
        if self.nummern.currentText() == "fortlaufend" \
                and self.e_naechste.text().strip():
            set_fortlaufend(self._cfg_prefix(),
                            self.e_naechste.text().strip())
        self._editor_zu()
        self.refresh()
        try:
            self.app.statusBar().showMessage(
                f"Dokumenttyp '{name}' gespeichert.", 5000)
        except Exception:
            pass

    def _cfg_prefix(self):
        prefix = self.e_prefix.text().strip() or "X"
        return prefix

    def _loeschen(self):
        if not self._edit_name:
            return QMessageBox.information(
                self, "Dokumenttyp", "Kein Typ zum Löschen ausgewählt.")
        daten = load_doktypen()
        if daten.get(self._edit_name, {}).get("system"):
            return QMessageBox.warning(self, "Dokumenttyp",
                                       "System-Typen sind nicht löschbar.")
        if QMessageBox.question(self, "Dokumenttyp",
                                f"Typ '{self._edit_name}' löschen?") \
                == QMessageBox.Yes:
            geloescht = self._edit_name
            daten.pop(geloescht, None)
            save_doktypen(daten)
            # Bon-Design des gelöschten Typs mit entfernen
            bon_design_sicher_entfernen(geloescht)
            self._editor_zu()
            self.refresh()


# ===========================================================================
# Untertab 2: Auftragstypen (gleiche Oberfläche wie der Dokumenttypen-Editor)
# ===========================================================================
class AuftragstypenPanel(QWidget):
    """Registriy-Tabelle + Inline-Editor für Auftragsarten (gleiche
    Bedienung wie der Dokumenttypen-Editor): Tabelle links/oben, Editor
    als Tabs (Allgemein / Verhalten / Word & PDF / Bon-Druck). Die
    NAMEN liegen in settings['auftragsarten'], die Einstellungen je
    Art in auftragstypen.json (core/auftragstypen.py)."""

    def __init__(self, app):
        super().__init__()
        from core.auftragstypen import load_auftragstypen, save_auftragstypen
        self.app = app
        self._laden_cfg = load_auftragstypen
        self._speichern_cfg = save_auftragstypen
        self._edit_name = None          # Name der bearbeiteten Art
        self._loading = False
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)

        # ---- Aktionsleiste ----
        top = QHBoxLayout()
        top.setSpacing(8)
        self.b_neu = QPushButton("+ Neue Auftragsart")
        self.b_neu.clicked.connect(self._neu)
        top.addWidget(self.b_neu)
        top.addStretch()
        hint = QLabel("Auftragsarten für 'Neuer Auftrag' — gleiche "
                      "Bedienung wie der Dokumenttypen-Editor")
        hint.setStyleSheet("color: #8a8a8a; font-size: 11px;")
        top.addWidget(hint)
        v.addLayout(top)

        # ---- Registry-Tabelle ----
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["Auftragsart", "PDF-Titel", "Layout", "Zahlungsziel",
             "Wiederkehrend", ""])
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.cellDoubleClicked.connect(
            lambda _row, _column: self._bearbeiten_aktuell())
        from ui.context_menu import attach_standard_context_menu
        attach_standard_context_menu(
            self.table,
            actions=[
                ("Bearbeiten…", self._bearbeiten_aktuell,
                 lambda: bool(self.table.selectedItems())),
                ("Neue Auftragsart…", self._neu),
                None,
                ("Löschen", self._loeschen_markiert,
                 lambda: bool(self.table.selectedItems())),
            ])
        self.suche = suchfeld("Auftragsarten suchen…", self.table)
        top.insertWidget(1, self.suche)
        self.table.setMinimumHeight(270)
        v.addWidget(self.table, 1)

        # ---- Inline-Editor (unter der Tabelle, als Tabs gegliedert) ----
        self.editor = QGroupBox("Neue Auftragsart")
        self.editor.setObjectName("registryEditorGroup")
        self.editor.setStyleSheet("""
            QGroupBox#registryEditorGroup {
                border: 0px; background: transparent;
                margin-top: 20px; padding: 0px;
            }
            QGroupBox#registryEditorGroup::title {
                subcontrol-origin: margin; left: 0px;
                padding: 0px; color: #6fbf92;
            }
            QGroupBox#registryEditorGroup QTableWidget::item:selected {
                background: #217346; color: #ffffff;
            }
            QGroupBox#registryEditorGroup QPushButton:default {
                background: #217346; color: #ffffff;
            }
        """)
        ev = QVBoxLayout(self.editor)
        ev.setContentsMargins(10, 8, 10, 8)
        self.editor_tabs = QTabWidget()
        self.editor_tabs.setDocumentMode(False)
        self.editor_tabs.setStyleSheet(TAB_QSS)
        ev.addWidget(self.editor_tabs)
        from ui.formular_designer import FormularDesigner
        self.formular_designer = FormularDesigner()
        self.formular_designer.regelnGeaendert.connect(self._formular_vorlage_synchronisieren)
        self.editor_tabs.addTab(self.formular_designer, "Formular & Variablen")

        # ===== Tab 1: Allgemein =====
        w_allg = QWidget()
        form = QFormLayout(w_allg)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(8)

        self.e_name = QLineEdit()
        self.e_name.setMaxLength(40)
        form.addRow("Bezeichnung:", self.e_name)

        self.e_titel = QLineEdit()
        self.e_titel.setPlaceholderText("leer = Name der Art")
        form.addRow("PDF-Titel:", self.e_titel)

        self.t_intro = QPlainTextEdit()
        self.t_intro.setFixedHeight(60)
        self.t_intro.setPlaceholderText(
            "Einleitungstext über der Positionstabelle (leer = keiner)…")
        form.addRow("Einleitungstext:", self.t_intro)

        self.zahlung = QComboBox()
        self.zahlung.addItems(["pflicht", "optional", "keine"])
        form.addRow("Zahlung:", self.zahlung)

        self.e_faellig = QLineEdit()
        self.e_faellig.setMaximumWidth(190)
        self.e_faellig.setPlaceholderText("leer = keine Frist")
        form.addRow("Zahlungsziel (Tage):", self.e_faellig)

        self.e_status = QLineEdit()
        self.e_status.setPlaceholderText("entwurf")
        form.addRow("Status neu:", self.e_status)

        from ui.beleg_kategorie_editor import BelegKategorieEditor
        self.kategorie_editor = BelegKategorieEditor(w_allg)
        form.addRow("Kategorie:", self.kategorie_editor)
        self.vorlagen_selector = VorlagenSelector(w_allg)
        self.vorlage = self.vorlagen_selector.vorlage
        self.pdf_engine = self.vorlagen_selector.engine
        form.addRow("Auftragsvorlage:", self.vorlagen_selector)
        for combo in (self.vorlage, self.pdf_engine):
            combo.currentIndexChanged.connect(self._formular_vorlage_synchronisieren)
        self.b_wordvariablen = QPushButton("Word-Platzhalter vorschlagen …")
        self.b_wordvariablen.clicked.connect(self.formular_designer._variablen_ermitteln)
        form.addRow("", self.b_wordvariablen)
        self.reportlab_feldinfo = QLabel("")
        self.reportlab_feldinfo.setWordWrap(True)
        self.reportlab_feldinfo.setStyleSheet("color:#80caa4; font-size:11px;")
        form.addRow("", self.reportlab_feldinfo)

        self.editor_tabs.addTab(w_allg, "Allgemein")

        # ===== Tab 2: Verhalten =====
        w_verh = QWidget()
        fv = QFormLayout(w_verh)
        fv.setHorizontalSpacing(14)
        fv.setVerticalSpacing(8)

        self.cb_wiederkehrend = QCheckBox(
            "Wiederkehrend (Abo-Verhalten: Intervall, Laufzeit-Ende, "
            "Abrechnungstag; wird beim Start automatisch abgerechnet)")
        fv.addRow(self.cb_wiederkehrend)

        # Standard-Kopfzeilen der Auftragsart einzeln konfigurierbar.
        # Auftragsart und Nummer sind notwendige Systemfelder und bleiben sichtbar.
        self.auftrag_kopffelder = {}
        for key, titel in (("ausgabe", "Ausgabeart im Erstellungsfenster anzeigen"),
                           ("inhalt", "Art des Inhalts im Erstellungsfenster anzeigen"),
                           ("intervall", "Bei Abos Intervall und Laufzeit anzeigen"),
                           ("abrechnungstag", "Bei Abos Abrechnungstag anzeigen")):
            checkbox = QCheckBox(titel)
            checkbox.setChecked(True)
            self.auftrag_kopffelder[key] = checkbox
            fv.addRow(checkbox)

        def kopf_vorschau_aktualisieren(_state=None):
            fd = self.formular_designer
            if not getattr(fd, "_preview_cfg", None):
                return
            fd._preview_cfg["auftrag_kopffelder"] = {
                key: cb.isChecked() for key, cb in self.auftrag_kopffelder.items()}
            fd._refresh_preview()

        for checkbox in self.auftrag_kopffelder.values():
            checkbox.toggled.connect(kopf_vorschau_aktualisieren)
        self.cb_wiederkehrend.toggled.connect(
            lambda checked: (setattr(self.formular_designer, "_preview_cfg",
                                     {**(getattr(self.formular_designer, "_preview_cfg", {}) or {}),
                                      "wiederkehrend": checked}),
                             self.formular_designer._refresh_preview()))

        self.cb_rabatt = QCheckBox("Rabatt im Dokument-Editor erlaubt")
        fv.addRow(self.cb_rabatt)

        self.cb_bon = QCheckBox("Bondruck (reduzierte Form) erlaubt")
        self.cb_bon.setChecked(True)


        self.cb_unterschrift = QCheckBox("Unterschriftszeile auf PDF")


        self.cb_preise = QCheckBox("Preise auf PDF anzeigen")
        self.cb_preise.setChecked(True)


        self.cb_intern = QCheckBox(
            "Intern (nicht in Übersichten/Berichten)")
        fv.addRow(self.cb_intern)

        self.editor_tabs.addTab(w_verh, "Verhalten")
        from ui.typ_workflow_editor import AuftragWorkflowEditor
        self.workflow_editor = AuftragWorkflowEditor()
        self.editor_tabs.addTab(self.workflow_editor, "Workflow")

        # ===== Nach-Erstellung (diese Auftragsart) =====
        ne2 = QWidget()
        nv2 = QFormLayout(ne2)
        nv2.setHorizontalSpacing(14)
        nv2.setVerticalSpacing(8)
        self.art_ne_ausgabe = QComboBox()
        from core.dokument_ausgabe_regeln import format_vorwahlen
        self.art_ne_ausgabe.addItems(format_vorwahlen())
        self.art_ne_ausgabe.setToolTip(
            "Ausgabe, die im Editor für NEUE Aufträge dieser Art "
            "vorbelegt ist. 'Brief ohne Fenster' bietet das Adressetikett "
            "an.")
        nv2.addRow("Ausgabe vorbelegen:", self.art_ne_ausgabe)
        nv2.addRow(QLabel("Vorauswahl im Abschlussdialog"))
        self.art_ne_email = QCheckBox("E-Mail senden")
        self.art_ne_email.setChecked(True)
        nv2.addRow(self.art_ne_email)
        self.art_ne_pdf = QCheckBox("PDF öffnen")
        nv2.addRow(self.art_ne_pdf)
        self.art_ne_druck = QCheckBox("Jetzt drucken (bei Brief)")
        nv2.addRow(self.art_ne_druck)
        self.art_ne_skip = QCheckBox("Abschlussdialog überspringen")
        nv2.addRow(self.art_ne_skip)
        self.editor_tabs.addTab(ne2, "Nach-Erstellung")

        self.cb_ocr_anhaenge = self.formular_designer.ocr_anhaenge

        # ===== Tab 4: Bon-Druck =====
        try:
            from ui.bon_designer import BonDesignerWidget
            self.bon_designer = BonDesignerWidget(
                app, zeige_zielwahl=False, mit_buttons=False)
            w_bon = QWidget()
            fb = QVBoxLayout(w_bon)
            fb.setContentsMargins(0, 4, 0, 0)
            fb.addWidget(self.cb_bon)
            fb.addWidget(self.bon_designer)
            self.editor_tabs.addTab(w_bon, "Bon-Druck")
        except Exception as exc:      # Qt-Extras fehlen (Tests): ohne Bon
            self.bon_designer = None
            print(f"Bon-Designer nicht ladbar: {exc}")

        # ---- Buttons (unter den Tabs, rechtsbündiger Footer) ----
        btns = QHBoxLayout()
        btns.setSpacing(8)
        b_save = QPushButton("Änderungen speichern")
        b_save.clicked.connect(self._speichern_art)
        b_del = QPushButton("Löschen")
        b_del.setProperty("class", "danger")
        b_del.clicked.connect(self._loeschen)
        b_close = QPushButton("Abbrechen")
        b_close.setProperty("class", "secondary")
        b_close.clicked.connect(self._editor_zu)
        btns.addStretch()
        btns.addWidget(b_close)
        btns.addWidget(b_del)
        btns.addWidget(b_save)
        ev.addLayout(btns)

        from ui.typ_email_editor import TypEmailEditor
        self.email_editor = TypEmailEditor()
        self.editor_tabs.addTab(self.email_editor, "E-Mail & Rückmeldungen")
        tab_reihenfolge(self.editor_tabs, ["Allgemein", "Formular & Variablen",
            "Workflow", "Verhalten", "Nach-Erstellung",
            "E-Mail & Rückmeldungen", "Bon-Druck"])
        kompakte_formulare(self.editor_tabs)
        self._editor_dialog = editor_dialog_einsetzen(self, self.editor, self.editor_tabs)
        self._editor_dialog.finished.connect(self._dialog_beendet)

        self.refresh()

    # ------------------------------------------------------------- Table
    def _arten(self):
        """Aktuelle Artliste (settings['auftragsarten'], Import/Export
        kann die Liste ändern)."""
        try:
            self.settings = load_settings()
            return list(self.settings.get("auftragsarten")
                        or ["Bestellung", "Auftrag", "Abonnement"])
        except Exception:
            return ["Bestellung", "Auftrag", "Abonnement"]

    def refresh(self):
        self._loading = True
        arten = self._arten()
        daten = self._laden_cfg()
        self.table.setRowCount(len(arten))
        for r, name in enumerate(arten):
            cfg = daten.get(name) or {}
            name_item = QTableWidgetItem(name)
            name_item.setData(Qt.UserRole, name)
            self.table.setItem(r, 0, name_item)
            self.table.setItem(r, 1, QTableWidgetItem(
                cfg.get("pdf_titel") or name))
            self.table.setItem(r, 2, QTableWidgetItem(
                cfg.get("word_layout") or "uebersicht"))
            faellig = cfg.get("faellig_tage")
            self.table.setItem(r, 3, QTableWidgetItem(
                f"{faellig} Tage" if faellig else "—"))
            self.table.setItem(r, 4, QTableWidgetItem(
                "Ja" if cfg.get("wiederkehrend") else "—"))
            self.table.setItem(r, 5, QTableWidgetItem("Bearbeiten"))
        self._loading = False
        filter_tabelle(self.table, self.suche.text())

    def _zeile_gewaehlt(self):
        """Einfacher Klick markiert nur. Der Editor öffnet per Doppelklick."""
        return

    def _bearbeiten_aktuell(self):
        """Kontextmenü: markierte Art im Editor öffnen."""
        items = self.table.selectedItems()
        if items and items[0].data(Qt.UserRole):
            self._editor_oeffnen(items[0].data(Qt.UserRole))

    def _loeschen_markiert(self):
        """Markierten Typ löschen (auch ohne offenen Editor)."""
        return markierten_typ_loeschen(self, Qt.UserRole)

    # ------------------------------------------------------------- Editor
    def _editor_oeffnen(self, name):
        cfg = self._laden_cfg().get(name) or {}
        if cfg.get("docx_vorlage"):
            from core.vorlagen_migration import migriere_alte_word_vorlage
            try:
                cfg, geaendert = migriere_alte_word_vorlage(name, cfg)
                if geaendert:
                    daten = self._laden_cfg()
                    daten[name] = cfg
                    self._speichern_cfg(daten)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "Alte Word-Vorlage", str(exc))
        self._edit_name = name
        self.kategorie_editor.laden(name, "auftrag")
        self.email_editor.laden(name, auftrag=True)
        self.workflow_editor.laden(name)
        self.formular_designer.set_typ_name(name, auftrag=True)
        self.formular_designer.laden(cfg)
        self.editor.setTitle(f"Auftragsart bearbeiten — {name}")
        self.e_name.setText(name)
        self.e_name.setReadOnly(True)   # Name ist der Registry-Schlüssel
        self.e_titel.setText(cfg.get("pdf_titel") or "")
        self.t_intro.setPlainText(cfg.get("intro_text") or "")
        self.cb_wiederkehrend.setChecked(cfg.get("wiederkehrend", False))
        sichtbar = cfg.get("auftrag_kopffelder") or {}
        for key, checkbox in self.auftrag_kopffelder.items():
            checkbox.setChecked(bool(sichtbar.get(key, True)))
        self.zahlung.setCurrentText(cfg.get("zahlung", "pflicht"))
        self.e_faellig.setText("" if cfg.get("faellig_tage") is None
                               else str(cfg["faellig_tage"]))
        self.cb_rabatt.setChecked(cfg.get("rabatt_erlaubt", True))
        self.cb_bon.setChecked(cfg.get("bon_druck", True))
        self.cb_ocr_anhaenge.setChecked(bool(cfg.get("ocr_anhaenge", False)))
        self.cb_unterschrift.setChecked(cfg.get("unterschrift", False))
        self.cb_preise.setChecked(cfg.get("preise_anzeigen", True))
        self.cb_intern.setChecked(cfg.get("intern", False))
        self.e_status.setText(cfg.get("status_neu", "entwurf"))
        # Nach-Erstellung-Optionen dieser Art
        from settings import load_settings
        global_options = load_settings(include_secrets=False)
        ne = dict(ausgabe=global_options.get('ausgabe_vorbelegung', 'Digital'),
                  email=global_options.get('nach_erstellung_email', True),
                  pdf=global_options.get('nach_erstellung_pdf', False),
                  druck=global_options.get('nach_erstellung_druck', False),
                  ueberspringen=global_options.get('nach_erstellung_ueberspringen', False))
        ne.update(cfg.get('nach_erstellung') or {})
        _ausgabe2 = ne.get("ausgabe", "Digital")
        if self.art_ne_ausgabe.findText(_ausgabe2) < 0:
            self.art_ne_ausgabe.addItem(_ausgabe2)
        self.art_ne_ausgabe.setCurrentText(_ausgabe2)
        self.art_ne_email.setChecked(ne.get("email", True))
        self.art_ne_pdf.setChecked(ne.get("pdf", False))
        self.art_ne_druck.setChecked(ne.get("druck", False))
        self.art_ne_skip.setChecked(ne.get("ueberspringen", False))
        self.vorlagen_selector.setzen(cfg.get("word_layout") or "uebersicht",
                                       cfg.get("pdf_engine") or "reportlab")
        self._formular_vorlage_synchronisieren()
        # Bon-Design dieser Art in den Bon-Druck-Tab laden
        if getattr(self, "bon_designer", None) is not None:
            self.bon_designer.set_typ(name)
        self.editor_tabs.setCurrentIndex(0)
        self._editor_dialog.setWindowTitle(self.editor.title())
        self.editor.show()
        QTimer.singleShot(0, self._editor_dialog._sortware_resize)
        self._editor_dialog.exec()

    def _formular_vorlage_synchronisieren(self, *_):
        # Bestehende Slot-Signatur für die Qt-Signalverbindungen beibehalten.
        formular_vorlage_synchronisieren(self)

    def _vorlagen_fuellen(self):
        self.vorlagen_selector._vorlagen_erneuern()
        self._formular_vorlage_synchronisieren()

    def _neu(self):
        name, ok = QInputDialog.getText(self, "Auftragsart",
                                        "Name der Auftragsart:")
        if not ok or not name.strip():
            return
        name = name.strip()
        if name in ("Reiseplanung", "Reiseauftrag"):
            return QMessageBox.information(self, "Auftragsart",
                "Reiseplanungen können nur als Dokument erstellt werden. "
                "Dafür bitte unter ‚Neues Dokument‘ den Typ ‚Reiseplanung‘ wählen.")
        if name in self._arten() or name in self._laden_cfg():
            return QMessageBox.warning(self, "Auftragsart",
                                       f"'{name}' existiert bereits.")
        daten = self._laden_cfg()
        daten[name] = {"pdf_titel": name}
        self._speichern_cfg(daten)
        self.settings = load_settings()
        self.settings["auftragsarten"] = self._arten() + [name]
        save_settings(self.settings)
        self.refresh()
        for r in range(self.table.rowCount()):
            if self.table.item(r, 0).data(Qt.UserRole) == name:
                self.table.selectRow(r)
                break
        self._editor_oeffnen(name)

    def _dialog_beendet(self, _result):
        self._edit_name = None
        self.table.clearSelection()

    def _editor_zu(self):
        self._editor_dialog.accept()
        self._edit_name = None
        self.table.clearSelection()

    def _loeschen(self):
        if not self._edit_name:
            return QMessageBox.information(
                self, "Auftragsart", "Keine Auftragsart ausgewählt.")
        name = self._edit_name
        if self._laden_cfg().get(name, {}).get("system"):
            return QMessageBox.warning(
                self, "Auftragsart",
                "System-Arten sind nicht löschbar.")
        if QMessageBox.question(self, "Auftragsart",
                                f"Auftragsart '{name}' löschen?") \
                == QMessageBox.Yes:
            self._editor_zu()
            rest = [self.table.item(r, 0).text()
                    for r in range(self.table.rowCount())
                    if self.table.item(r, 0).text() != name]
            self.settings = load_settings()
            self.settings["auftragsarten"] = rest or ["Bestellung"]
            save_settings(self.settings)
            daten = self._laden_cfg()
            daten.pop(name, None)
            self._speichern_cfg(daten)
            # Bon-Design der gelöschten Art mit entfernen
            bon_design_sicher_entfernen(name)
            self.refresh()

    def _speichern_art(self):
        if not self._edit_name:
            return
        name = self._edit_name
        try:
            self.email_editor.pruefen(nur_aenderungen=True)
        except ValueError as exc:
            return QMessageBox.warning(self, "E-Mail & Rückmeldungen", str(exc))
        try:
            faellig = (int(self.e_faellig.text())
                       if self.e_faellig.text().strip() else None)
        except ValueError:
            return QMessageBox.warning(self, "Auftragsart",
                                       "Zahlungsziel muss eine Zahl sein.")
        try:
            formular_cfg = self.formular_designer.konfiguration()
        except ValueError as exc:
            return QMessageBox.warning(self, "Formular", str(exc))
        daten = self._laden_cfg()
        cfg = daten.get(name) or {}
        cfg.update({
            "word_layout": self.vorlagen_selector.auswahl()[0],
            "pdf_engine": self.vorlagen_selector.auswahl()[1],
            "pdf_titel": self.e_titel.text().strip(),
            "intro_text": self.t_intro.toPlainText().strip(),
            "wiederkehrend": self.cb_wiederkehrend.isChecked(),
            "auftrag_kopffelder": {key: cb.isChecked()
                                   for key, cb in self.auftrag_kopffelder.items()},
            "zahlung": self.zahlung.currentText(),
            "faellig_tage": faellig,
            "rabatt_erlaubt": self.cb_rabatt.isChecked(),
            "bon_druck": self.cb_bon.isChecked(),
            "ocr_anhaenge": self.cb_ocr_anhaenge.isChecked(),
            "unterschrift": self.cb_unterschrift.isChecked(),
            "preise_anzeigen": self.cb_preise.isChecked(),
            "intern": self.cb_intern.isChecked(),
            "status_neu": self.e_status.text().strip() or "entwurf",
            "nach_erstellung": {
                "ausgabe": self.art_ne_ausgabe.currentText(),
                "email": self.art_ne_email.isChecked(),
                "pdf": self.art_ne_pdf.isChecked(),
                "druck": self.art_ne_druck.isChecked(),
                "ueberspringen": self.art_ne_skip.isChecked(),
            },
        })
        cfg.update(formular_cfg)
        cfg["docx_vorlage"] = ""  # alte Pfad-Zuordnung nicht weiter bevorzugen
        daten[name] = cfg
        self._speichern_cfg(daten)
        self.kategorie_editor.speichern(name, "auftrag")
        # Keine lokale Pfad-Vorlage mehr: die zentrale Registry ist maßgeblich.
        # Bon-Design der Art persistieren (aus dem Bon-Druck-Tab)
        if getattr(self, "bon_designer", None) is not None:
            self.bon_designer.speichern_in(name)
        self.email_editor.speichern()
        self.workflow_editor.speichern()
        self._editor_zu()
        self.refresh()
        try:
            self.app.statusBar().showMessage(
                f"Auftragsart '{name}' gespeichert.", 5000)
        except Exception:
            pass

    def _speichern(self):
        """Extern aufrufbar (Settings-Panel): Artliste persistieren."""
        self.settings = load_settings()
        self.settings["auftragsarten"] = self._arten()
        save_settings(self.settings)


# ===========================================================================
# Untertab 3: Design & Vorlagen
# ===========================================================================
class DesignVorlagenPanel(QWidget):
    """Untertab 'Design & Vorlagen' – Vorlagen-Auswahl + Design-Formular
    + grafisches Live-Preview."""

    def __init__(self, app, *, data_source=None):
        super().__init__()
        self.app = app
        self._source = data_source
        self._loading = True
        self._system_bearbeitung = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)

        # ---- Registrierte Vorlagen nach Ausgabeart ----
        row = QHBoxLayout()
        self.engine_combo = QComboBox()
        self.engine_combo.addItem("ReportLab (direktes PDF)", "reportlab")
        self.engine_combo.addItem("Word (DOCX → PDF)", "word")
        self.engine_combo.currentIndexChanged.connect(self._engine_gewechselt)
        self._engine_label = QLabel("Ausgabeart:")
        row.addWidget(self._engine_label)
        row.addWidget(self.engine_combo)
        # Die tatsächliche Auswahl geschieht in der einheitlichen
        # Vorlagenliste; das alte Engine-Combo bleibt als Controller erhalten.
        self._engine_label.hide()
        self.engine_combo.hide()
        self.vorlage_combo = QComboBox()
        self.vorlage_combo.setMinimumWidth(240)
        self.vorlage_combo.currentTextChanged.connect(self._vorlage_gewaehlt)
        self._word_vorlage_label = QLabel("DOCX-Vorlage:")
        row.addWidget(self._word_vorlage_label)
        row.addWidget(self.vorlage_combo)
        self.b_import = QPushButton("+ Word-Vorlage importieren")
        self.b_import.clicked.connect(self._word_vorlage_importieren)
        row.addWidget(self.b_import)
        b_neu = QPushButton("+ Vorlage kopieren")
        self.b_neu = b_neu
        b_neu.setProperty("class", "secondary")
        b_neu.clicked.connect(self._neu)
        b_del = QPushButton("Löschen")
        b_del.setProperty("class", "danger")
        b_del.clicked.connect(self._loeschen)
        b_reset = QPushButton("Zurücksetzen")
        b_reset.clicked.connect(self._zuruecksetzen)
        self.b_system_update = QPushButton("Systemvorlage aktualisieren")
        self.b_system_update.setToolTip(
            "Gespeicherte ältere Kopien und Typzuordnungen sichern und "
            "die aktuelle mitgelieferte System-DOCX aktivieren.")
        self.b_system_update.clicked.connect(self._systemvorlage_aktualisieren)
        b_word = QPushButton("DOCX in Word öffnen")
        self.b_word = b_word
        b_word.setProperty("class", "secondary")
        b_word.setToolTip(
            "Öffnet eine bearbeitbare Kopie im aktuellen Datenprofil in Word. "
            "Mitgelieferte Systemvorlagen bleiben unverändert.")
        b_word.clicked.connect(self._word_vorlage_oeffnen)
        b_preview = QPushButton("Beispiel-PDF")
        b_preview.setProperty("class", "secondary")
        b_preview.clicked.connect(self._beispiel_pdf)
        # ReportLab-Vorlagen werden unten DIREKT in Design & Vorlagen verwaltet.
        # Nur die eigentliche Layoutbearbeitung startet eine eigene EXE.
        self._reportlab_dialog = None
        # Word-Verbindung reparieren: sichtbar, wenn die COM-
        # Automatisierung defekt ist (sonst verdeckt) — behebt das
        # Problem endlos hängender DOCX->PDF-Konvertierungen.
        self.b_word_rep = QPushButton("Word-Verbindung reparieren")
        self.b_word_rep.setProperty("class", "secondary")
        self.b_word_rep.clicked.connect(self._word_reparieren)
        try:
            if self._source is None:
                from services.docx2pdf import word_com_kaputt
                self.b_word_rep.setVisible(word_com_kaputt())
            else:
                self.b_word_rep.setVisible(False)
        except Exception:
            self.b_word_rep.setVisible(False)
        row.addStretch(1)
        outer.addLayout(row)
        # Reine DOCX-Aktionen. In der ReportLab-Ansicht hat die dort
        # eingebettete Bibliothek ihre eigene, vollständige Werkzeugleiste.
        self.word_actions_host = QWidget(self)
        actions = QHBoxLayout(self.word_actions_host)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(6)
        for button in (b_neu, b_del, b_reset, self.b_system_update,
                       b_word, b_preview, self.b_word_rep):
            actions.addWidget(button)
        self._actions_overflow = ActionOverflow(
            actions, (b_word, b_preview, b_neu, b_del, b_reset,
                      self.b_system_update, self.b_word_rep),
            grenze=1180, behalten=2, immer_kompakt=True)
        actions.addStretch(1)
        outer.addWidget(self.word_actions_host)
        if self._source is None:
            self._init_layout(outer)
        else:
            # The hidden legacy form is local-only; the visible layout is
            # built by the exact same method for either data provider.
            split = QSplitter(Qt.Horizontal, self)
            split.setChildrenCollapsible(False)
            split.setHandleWidth(7)
            self._init_visible_layout(outer, split, QWidget(), QWidget())
            self._source.changed.connect(self._vorlagen_liste_aktualisieren)
        self._loading = False
        self._vorlagen_liste_aktualisieren()
        self._aktionen_nach_engine()

    def _vorlagen_liste_aktualisieren(self, *_):
        """Vereinheitlichte Bibliothek wie Dokumente/Vorlagen, ohne Duplikate."""
        if not hasattr(self, "vorlagen_tabelle") or getattr(self, "_liste_fuellt", False):
            return
        if self._source is not None:
            from ui.server_design_binding import list_templates
            return list_templates(self)
        self._liste_fuellt = True
        try:
            from documents.layouts import registrierte_vorlagen, vorlagen_anzeigename
            bibliothek = self._reportlab_bibliothek
            bibliothek.refresh()
            records = []
            # Standard: ReportLab zuerst anzeigen. Die automatisch aus Word
            # abgeleiteten editierbaren Gegenstücke ersetzen den gleichnamigen
            # eingebauten ReportLab-Eintrag, damit nichts doppelt erscheint.
            try:
                from integrations.reportlab_designer.contract_templates import VERTRAGSTYPEN
                eigene = bibliothek.sichtbare_eintraege()
            except (OSError, ValueError):
                eigene = []
            gegenstuecke = {m.get("word_counterpart") for m in eigene}
            for meta in eigene:
                typ = meta.get("dokumenttyp") or "-"
                status = meta.get("status") or "Eigene Vorlage"
                key = meta.get("word_counterpart")
                if key in __getattr__("KNOWN_VORLAGEN"):
                    from integrations.reportlab_designer.standard_layout import TEMPLATES
                    import hashlib
                    builtin = TEMPLATES / (key + ".docx")
                    if int(meta.get("revision", 1)) > int(meta.get("generated_revision", 1)):
                        status = "Eigen bearbeitet"
                    elif builtin.is_file() and meta.get("word_hash") != hashlib.sha256(builtin.read_bytes()).hexdigest():
                        status = "Profilkopie (abweichend)"
                records.append(("reportlab", meta["id"], meta.get("anzeigename") or meta.get("name") or meta["id"],
                                "ReportLab", VERTRAGSTYPEN.get(typ, vorlagen_anzeigename(typ)), status))
            try:
                for key, titel in registrierte_vorlagen("reportlab").items():
                    if key not in gegenstuecke:
                        records.append(("reportlab_builtin", key, titel, "ReportLab", vorlagen_anzeigename(key),
                                        "System"))
            except Exception:
                pass
            for key, titel in registrierte_vorlagen("word").items():
                records.append(("word", key, titel, "Word", vorlagen_anzeigename(key), "System / Eigene"))
            records.sort(key=lambda r: (str(r[2]).casefold(), 1 if r[0] == "word" else 0, str(r[1])))
            from core.beleg_kategorien import konfiguration, kategorie
            from PySide6.QtCore import QSignalBlocker
            selected_cat = self.vorlagen_kategorie_filter.currentData()
            with QSignalBlocker(self.vorlagen_kategorie_filter):
                self.vorlagen_kategorie_filter.clear()
                self.vorlagen_kategorie_filter.addItem("Alle Kategorien", "")
                for cat in konfiguration()["kategorien"]:
                    self.vorlagen_kategorie_filter.addItem(cat, cat)
                self.vorlagen_kategorie_filter.setCurrentIndex(
                    max(0, self.vorlagen_kategorie_filter.findData(selected_cat)))
            selected_cat = self.vorlagen_kategorie_filter.currentData()
            wanted = self.vorlagen_filter.currentData() or "alle"
            term = self.vorlagen_suche.text().strip().casefold()
            records = [r for r in records if
                       (wanted == "alle" or ("word" if r[0] == "word" else "reportlab") == wanted)
                       and (not term or term in " ".join(str(x) for x in r[2:]).casefold())
                       and (not selected_cat or kategorie(str(r[1]), art="vorlage:" + str(r[0])) == selected_cat)]
            old = getattr(self, "_vorlagen_auswahl", None)
            from PySide6.QtCore import QSignalBlocker
            with QSignalBlocker(self.vorlagen_tabelle):
                self.vorlagen_tabelle.setRowCount(len(records))
                found = -1
                for i, rec in enumerate(records):
                    for col, txt in enumerate(rec[2:]):
                        item = QTableWidgetItem(str(txt))
                        item.setData(Qt.UserRole, (rec[0], rec[1]))
                        self.vorlagen_tabelle.setItem(i, col, item)
                    if (rec[0], rec[1]) == old:
                        found = i
                if found < 0 and records:
                    found = 0
                if found >= 0:
                    self.vorlagen_tabelle.setCurrentCell(found, 0)
                    self.vorlagen_tabelle.selectRow(found)
                else:
                    self._vorlagen_auswahl = None
            self.vorlagen_count.setText(f"{len(records)} Vorlagen")
        finally:
            self._liste_fuellt = False
        self._vorlagen_liste_gewaehlt()

    def _vorlage_kategorie_anlegen(self):
        if self._source is not None:
            return
        from core.beleg_kategorien import anlegen
        name, ok = QInputDialog.getText(self, "Kategorie anlegen", "Kategoriename:")
        if ok:
            try:
                anlegen(name)
            except ValueError as exc:
                QMessageBox.warning(self, "Kategorie", str(exc))
            self._vorlagen_liste_aktualisieren()

    def _vorlage_kategorie_zuordnen(self):
        if self._source is not None:
            return
        from core.beleg_kategorien import konfiguration, zuordnen
        selection = getattr(self, "_vorlagen_auswahl", None)
        if not selection:
            return QMessageBox.information(self, "Kategorie", "Bitte eine Vorlage auswählen.")
        cat, ok = QInputDialog.getItem(self, "Vorlagenkategorie",
                                       "Kategorie:", konfiguration()["kategorien"], 0, False)
        if ok and cat:
            zuordnen("vorlage:" + selection[0], selection[1], cat)
            self._vorlagen_liste_aktualisieren()

    def _vorlagen_liste_gewaehlt(self):
        if getattr(self, "_liste_fuellt", False):
            return
        if self._source is not None:
            from ui.server_design_binding import select_template
            return select_template(self)
        row = self.vorlagen_tabelle.currentRow()
        item = self.vorlagen_tabelle.item(row, 0) if row >= 0 else None
        if item is None:
            return
        kind, key = item.data(Qt.UserRole)
        alt = getattr(self, "_vorlagen_auswahl", None)
        self._vorlagen_auswahl = (kind, key)
        engine = "word" if kind == "word" else "reportlab"
        index = self.engine_combo.findData(engine)
        if index != self.engine_combo.currentIndex():
            self.engine_combo.setCurrentIndex(index)
        if kind == "word":
            idx = self.vorlage_combo.findData(key)
            if idx >= 0 and idx != self.vorlage_combo.currentIndex():
                self.vorlage_combo.setCurrentIndex(idx)
        elif kind == "reportlab":
            from PySide6.QtCore import QSignalBlocker
            with QSignalBlocker(self._reportlab_bibliothek.table):
                self._reportlab_bibliothek.waehlen(key)
            self._reportlab_bibliothek._auswahl_aktualisieren()
        self._aktionen_nach_engine()
        if alt != self._vorlagen_auswahl:
            self._vorschau_anstossen()

    def _ausgewaehlte_vorlage_bearbeiten(self):
        if self._source is not None:
            if getattr(self, '_vorlagen_auswahl', None):
                self._source.open_selected(self._vorlagen_auswahl[1])
            return
        auswahl = getattr(self, "_vorlagen_auswahl", None)
        if not auswahl:
            return
        if auswahl[0] == "word":
            self._word_vorlage_oeffnen()
        elif auswahl[0] == "reportlab":
            self._reportlab_bibliothek.bearbeiten()
        else:
            QMessageBox.information(self, "Systemvorlage",
                "Zum Bearbeiten bitte eine editierbare ReportLab-Kopie aus der "
                "Bibliothek auswählen oder eine neue Vorlage erstellen.")

    def _einheitlich_neu(self):
        if self._source is not None:
            return self._source.new('template')
        if self.engine_combo.currentData() == 'word':
            self._neu()
        else:
            self._reportlab_bibliothek.neu()
            self._vorlagen_liste_aktualisieren()

    def _einheitlich_aktivieren(self):
        if self._source is not None:
            if getattr(self, '_vorlagen_auswahl', None):
                self._source.activate(self._vorlagen_auswahl[1])
            return
        if self.engine_combo.currentData() == 'word':
            self._word_vorlage_oeffnen()
        else:
            self._reportlab_bibliothek.aktivieren()
            self._vorlagen_liste_aktualisieren()

    def _einheitlich_mehr(self):
        if self._source is not None:
            from ui.server_design_binding import template_menu
            return template_menu(self)
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        if self.engine_combo.currentData() == 'word':
            items = [
                ('Word-Vorlage importieren', self._word_vorlage_importieren),
                ('Vorlage löschen', self._loeschen),
                ('Auf Standard zurücksetzen', self._zuruecksetzen),
                ('Beispiel-PDF', self._beispiel_pdf),
            ]
        else:
            lib = self._reportlab_bibliothek
            items = [
                ('Duplizieren', lib.duplizieren),
                ('Version wiederherstellen', lib.wiederherstellen),
                ('Archivieren', lib.archivieren),
                ('Standardvorlage nutzen', lib.standard_wiederherstellen),
                ('Mitgeliefertes Systemlayout aktualisieren (mit Sicherung)', self._systemvorlage_aktualisieren),
                ('JSON-Vorlage importieren', lib.importieren),
                ('Aktualisieren', lib.refresh),
            ]
        for caption, fn in items:
            menu.addAction(caption, fn)
        menu.exec(self._vorlage_mehr.mapToGlobal(self._vorlage_mehr.rect().bottomLeft()))

    def _reportlab_studio_oeffnen(self):
        """Historischer Shortcut: nie mehr die separate Bibliotheksliste zeigen."""
        idx = self.engine_combo.findData("reportlab")
        if idx >= 0:
            self.engine_combo.setCurrentIndex(idx)
        ix = self.vorlagen_filter.findData("reportlab")
        if ix >= 0:
            self.vorlagen_filter.setCurrentIndex(ix)
        self._vorlagen_liste_aktualisieren()

    def _aktionen_nach_engine(self):
        """Werkzeuge nach Ausgabeformat trennen, auch bei schmalen Fenstern.

        ActionOverflow kann sonst beim Resizing unsichtbare Word-Buttons
        erneut im Menü sichtbar machen.
        """
        if self._source is not None:
            self._word_vorlage_label.hide()
            self.vorlage_combo.hide()
            self.b_import.hide()
            self.word_actions_host.hide()
            self._actions_overflow.more.hide()
            chosen = getattr(self, '_vorlagen_auswahl', None)
            write = self._source.can_write()
            self._vorlage_neu.setEnabled(write)
            self._vorlage_bearbeiten.setEnabled(bool(chosen and write))
            self._vorlage_aktivieren.setEnabled(bool(chosen and write))
            self._ausgabetypen_bearbeiten.setEnabled(self._source._active())
            return
        word = self.engine_combo.currentData() == "word"
        self._word_vorlage_label.hide()
        self.vorlage_combo.hide()  # keine zweite Auswahl neben der Tabelle
        self.b_import.hide()
        self.word_actions_host.hide()
        if hasattr(self, '_actions_overflow'):
            self._actions_overflow.more.hide()
        if hasattr(self, '_vorlage_aktivieren'):
            self._vorlage_aktivieren.setText(
                'In Word öffnen' if word else 'Für Dokumenttyp aktivieren')
            chosen = getattr(self, '_vorlagen_auswahl', None)
            enabled = bool(chosen and chosen[0] != 'reportlab_builtin')
            if enabled and chosen[0] == "reportlab":
                enabled = self._reportlab_bibliothek.vorlage_bearbeitbar(chosen[1])
            self._vorlage_aktivieren.setEnabled(enabled)
            self._vorlage_bearbeiten.setEnabled(enabled)
        # Bibliotheks-Refresh erfolgt beim Öffnen/Wechsel der Liste, nicht
        # bei jedem Qt-Resize (das würde wiederholt DOCX-Dateien prüfen).

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, '_vorlage_aktivieren'):
            self._aktionen_nach_engine()

    def set_system_bearbeitung(self, aktiv):
        self._system_bearbeitung = bool(aktiv)
        self._system_edit_status()

    def _system_edit_status(self):
        if getattr(self, '_source', None) is not None:
            return
        # "In Word öffnen" verändert NIE die mitgelieferte Systemdatei:
        # bearbeitbare_word_vorlage() legt zuvor eine Kopie im aktiven
        # Datenprofil an. Daher ist dafür keine System-Edit-Berechtigung
        # nötig. Nur das Aktualisieren/Zurücksetzen echter Systemdateien
        # bleibt weiterhin geschützt.
        system = self._is_system()
        word_ausgewaehlt = self.engine_combo.currentData() == "word"
        hat_vorlage = bool(word_template_path(self._name()))
        darf_lokal_bearbeiten = word_ausgewaehlt and hat_vorlage
        self.b_word.setEnabled(darf_lokal_bearbeiten)
        if getattr(self, "b_edit_word", None) is not None:
            self.b_edit_word.setEnabled(darf_lokal_bearbeiten)
        self.b_system_update.setEnabled(
            word_ausgewaehlt and system and self._system_bearbeitung)

    def _word_reparieren(self):
        """Defekte Word-COM-Registrierung MIT NACHFRAGE pro Benutzer
        reparieren (keine Adminrechte nötig) — danach funktionieren
        DOCX->PDF-Konvertierung, PDF-Vorschau und Word-Roundtrip."""
        from PySide6.QtWidgets import QMessageBox
        from services import docx2pdf
        if not docx2pdf.word_com_kaputt():
            QMessageBox.information(
                self, "Word-Verbindung",
                "Die Word-Verbindung ist in Ordnung.")
            self.b_word_rep.setVisible(False)
            return
        antwort = QMessageBox.question(
            self, "Word-Verbindung reparieren",
            "Die Word-Verbindung (COM-Automatisierung) ist beschädigt "
            "— deshalb können Word-Dokumente nicht nach PDF "
            "konvertiert werden (Konvertierungen hingen/endeten "
            "leer).\n\nJetzt reparieren? Es werden nur Registry-"
            "Einträge für diesen Benutzer geschrieben — keine "
            "Administratorrechte nötig.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
        if antwort != QMessageBox.Yes:
            return
        ok, meldung = docx2pdf.repariere_word_com()
        if ok:
            QMessageBox.information(self, "Word-Verbindung", meldung)
        else:
            QMessageBox.warning(self, "Word-Verbindung", meldung)
        self.b_word_rep.setVisible(docx2pdf.word_com_kaputt())

    def _init_layout(self, outer):
        # ---- Layout: Formular links, Preview rechts ----
        split = QSplitter(Qt.Horizontal, self)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(7)

        form_host = QWidget()
        form_col = QVBoxLayout(form_host)
        form_col.setContentsMargins(0, 0, 0, 0)

        # ===== Gruppe: Kopfbereich =====
        # Kopfdaten (Logo, Firmenname, Adresse) kommen zentral aus den
        # Firmeneinstellungen ('Firma & Logo') – hier bewusst NICHT
        # editierbar, nur als Info angezeigt.
        gb_kopf = QGroupBox("Kopfbereich (aus Firmeneinstellungen)")
        fk = QFormLayout(gb_kopf)
        self.lbl_firma = QLabel("")
        self.lbl_firma.setStyleSheet("color: #8a8a8a; font-size: 10.5px;")
        self.lbl_firma.setWordWrap(True)
        fk.addRow(self.lbl_firma)
        b_firma = QPushButton("In den Firmeneinstellungen bearbeiten…")
        b_firma.setProperty("class", "ghost")
        b_firma.clicked.connect(self._firma_einstellungen_oeffnen)
        fk.addRow(b_firma)
        form_col.addWidget(gb_kopf)

        # ===== Gruppe: Farben =====
        gb_farb = QGroupBox("Farben")
        ff = QFormLayout(gb_farb)
        sw_row = QHBoxLayout()
        self.swatches = QButtonGroup(self)
        self.swatches.setExclusive(True)   # genau EINE Auswahl, kein Kuddelmuddel
        for hexval in AKZENT_FARBEN:
            b = QToolButton()
            b.setFixedSize(24, 24)
            b.setCheckable(True)
            b.setToolTip(hexval)
            b.setStyleSheet(
                f"QToolButton {{ background: {hexval}; border: 2px solid "
                f"transparent; border-radius: 6px; }}"
                f"QToolButton:checked {{ border-color: #ffffff; }}")
            b.clicked.connect(lambda checked=False, hv=hexval:
                              self._swatch_geklickt(hv))
            self.swatches.addButton(b)
            sw_row.addWidget(b)
        sw_row.addStretch()
        ff.addRow("Akzentfarbe:", sw_row)
        self.e_accent = QLineEdit()
        self.e_accent.setPlaceholderText("#RRGGBB")
        self.e_accent.setFixedWidth(120)
        self.e_accent.textChanged.connect(self._accent_text_geaendert)
        ff.addRow("Eigener Wert:", self.e_accent)
        b_text = QPushButton("Textfarbe wählen…")
        b_text.setProperty("class", "secondary")
        b_text.clicked.connect(self._text_farbe)
        ff.addRow("", b_text)
        form_col.addWidget(gb_farb)

        # ===== Gruppe: Typografie =====
        gb_typo = QGroupBox("Typografie")
        ft = QFormLayout(gb_typo)
        self.schrift = QComboBox()
        for fname in __getattr__('FONT_MAP'):
            label = {"Helvetica": "Sans (modern)",
                     "Times": "Serif (klassisch)",
                     "Courier": "Mono (technisch)"}.get(fname, fname)
            self.schrift.addItem(label, userData=fname)
        self.schrift.currentIndexChanged.connect(self._dirty)
        ft.addRow("Schriftart:", self.schrift)
        self.titel_groesse = QComboBox()
        for label, wert in (("Klein", 16), ("Standard", 20), ("Groß", 26)):
            self.titel_groesse.addItem(label, userData=wert)
        self.titel_groesse.currentIndexChanged.connect(self._dirty)
        ft.addRow("Titelgröße:", self.titel_groesse)
        self.e_basis = QLineEdit()
        self.e_basis.setFixedWidth(70)
        self.e_basis.setPlaceholderText("9")
        self.e_basis.textChanged.connect(self._dirty)
        ft.addRow("Basisgröße (pt):", self.e_basis)
        self.e_logo_mm = QLineEdit()
        self.e_logo_mm.setFixedWidth(70)
        self.e_logo_mm.setPlaceholderText("40")
        self.e_logo_mm.textChanged.connect(self._dirty)
        ft.addRow("Logo-Breite (mm):", self.e_logo_mm)
        self.logo_pos = QComboBox()
        self.logo_pos.addItem("links", userData="links")
        self.logo_pos.addItem("rechts", userData="rechts")
        self.logo_pos.currentIndexChanged.connect(self._dirty)
        ft.addRow("Logo-Position:", self.logo_pos)
        self.e_margin = QLineEdit()
        self.e_margin.setFixedWidth(70)
        self.e_margin.setPlaceholderText("20")
        self.e_margin.textChanged.connect(self._dirty)
        ft.addRow("Seitenrand (mm):", self.e_margin)
        form_col.addWidget(gb_typo)

        # ===== Gruppe: Brief-Format (nur Vorlage 'brief') =====
        gb_brief = QGroupBox("Brief-Format (DIN 5008)")
        fbr = QFormLayout(gb_brief)
        self.cb_brief_native = QCheckBox(
            "Nativer Regelbrief (Adressfeld für Umschlagfenster)")
        self.cb_brief_native.setToolTip(
            "DIN-5008-Layout: Adressfeld sitzt millimetergenau hinter dem "
            "Fenster des gewählten Umschlags, Falzmarken links/rechts.")
        self.cb_brief_native.stateChanged.connect(self._dirty)
        fbr.addRow(self.cb_brief_native)
        self.brief_umschlag = QComboBox()
        from documents.layouts import UMSCHLAGE
        for key, info in UMSCHLAGE.items():
            self.brief_umschlag.addItem(info["label"], userData=key)
        self.brief_umschlag.currentIndexChanged.connect(self._dirty)
        fbr.addRow("Umschlag:", self.brief_umschlag)
        self.gb_brief = gb_brief
        form_col.addWidget(gb_brief)

        # ===== Gruppe: Tabelle =====
        gb_tbl = QGroupBox("Tabelle")
        fb = QFormLayout(gb_tbl)
        self.cb_zebra = QCheckBox("Zebra-Zeilen")
        self.cb_zebra.stateChanged.connect(self._dirty)
        fb.addRow(self.cb_zebra)
        b_zebra = QPushButton("Zebra-Farbe…")
        b_zebra.setProperty("class", "secondary")
        b_zebra.clicked.connect(lambda: self._farbe_waehlen("zebra_color"))
        fb.addRow("", b_zebra)
        self.cb_grid = QCheckBox("Tabellengitter")
        self.cb_grid.stateChanged.connect(self._dirty)
        fb.addRow(self.cb_grid)
        b_grid = QPushButton("Gitterfarbe…")
        b_grid.setProperty("class", "secondary")
        b_grid.clicked.connect(lambda: self._farbe_waehlen("grid_color"))
        fb.addRow("", b_grid)
        form_col.addWidget(gb_tbl)

        # ===== Gruppe: Fußzeile & Elemente =====
        gb_fuss = QGroupBox("Fußzeile & Elemente")
        fu = QFormLayout(gb_fuss)
        self.cb_qr = QCheckBox("Girocode / QR")
        self.cb_qr.setChecked(True)
        self.cb_qr.stateChanged.connect(self._dirty)
        fu.addRow(self.cb_qr)
        self.cb_zahlung = QCheckBox("Zahlungsblock anzeigen")
        self.cb_zahlung.setChecked(True)
        self.cb_zahlung.stateChanged.connect(self._dirty)
        fu.addRow(self.cb_zahlung)
        self.footer_align = QComboBox()
        self.footer_align.addItem("links", userData="links")
        self.footer_align.addItem("mitte", userData="mitte")
        self.footer_align.currentIndexChanged.connect(self._dirty)
        fu.addRow("Fußzeile:", self.footer_align)
        self.t_kopf = QPlainTextEdit()
        self.t_kopf.setFixedHeight(44)
        self.t_kopf.setPlaceholderText(
            "Einleitungstext über der Positionstabelle…")
        self.t_kopf.textChanged.connect(self._dirty)
        fu.addRow("Kopftext:", self.t_kopf)
        self.t_schluss = QPlainTextEdit()
        self.t_schluss.setFixedHeight(44)
        self.t_schluss.setPlaceholderText(
            "Schlusstext unter den Zahlungsinfos…")
        self.t_schluss.textChanged.connect(self._dirty)
        fu.addRow("Schlusstext:", self.t_schluss)
        self.e_thanks = QLineEdit()
        self.e_thanks.setText("Danke für Ihren Einkauf!")
        self.e_thanks.textChanged.connect(self._dirty)
        fu.addRow("Dankestext:", self.e_thanks)
        form_col.addWidget(gb_fuss)

        # ---- Buttons ----
        btns = QHBoxLayout()
        b_save = QPushButton("Design speichern")
        b_save.clicked.connect(self._speichern)
        b_reset_g = QPushButton("Auf Standard zurücksetzen")
        b_reset_g.setProperty("class", "secondary")
        b_reset_g.clicked.connect(self._design_reset)
        b_pdf = QPushButton("Beispiel-PDF")
        b_pdf.setProperty("class", "secondary")
        b_pdf.clicked.connect(self._beispiel_pdf)
        btns.addWidget(b_save)
        btns.addWidget(b_reset_g)
        btns.addWidget(b_pdf)
        btns.addStretch()
        form_col.addLayout(btns)
        form_col.addStretch()

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(form_host)
        # Die DOCX-Datei ist die Gestaltungsvorlage. Die früheren
        # Formularregler für den PDF-Renderer bleiben für die Migration
        # alter Einstellungen verborgen — sie hängen am ReportLab-Reiter,
        # dort setzt später der eigene ReportLab-Designer an.
        scroll.hide()
        word_host = QWidget()
        word_col = QVBoxLayout(word_host)
        word_col.setContentsMargins(8, 8, 8, 8)
        word_col.setSpacing(8)
        from ui.bedienhinweise import als_kurzinfo
        word_actions = QHBoxLayout()
        b_help = QPushButton("Platzhalter anzeigen")
        als_kurzinfo(b_help, "Platzhalter und Positionsblöcke werden mit den Belegdaten gefüllt.")
        b_help.clicked.connect(self._platzhalter_anzeigen)
        word_actions.addWidget(b_help)
        b_edit = QPushButton("Ausgewählte DOCX in Word bearbeiten")
        self.b_edit_word = b_edit
        b_edit.setToolTip(
            "Öffnet die editierbare DOCX des aktuellen Datenprofils. "
            "Auch bei Standardvorlagen bleibt das installierte Original geschützt.")
        b_edit.clicked.connect(self._word_vorlage_oeffnen)
        word_actions.addWidget(b_edit)
        word_actions.addStretch()
        word_col.addLayout(word_actions)

        # ---- Hinweis: Bon-Design je Typ (kein zweiter Editor hier) ----
        # Das Bon-Design wird ausschließlich im Bon-Druck-Tab des
        # Dokumenttypen-/Auftragstypen-Editors gepflegt (eine Quelle,
        # ein Editor). Hier nur noch ein Hinweis, wo das geht.
        self.bon_designer = None
        als_kurzinfo(word_host, "Bon-Design je Dokumenttyp bzw. Auftragsart unter Bearbeiten → Bon-Druck. "
                     "Ohne eigenes Design wird der Standard-Bon verwendet.")
        word_col.addStretch()

        # ---- Obere Tabs: ReportLab | Word ----
        # ReportLab: vorerst nur die Vorschau rechts — der eigene
        # ReportLab-Designer mit Reglern setzt an diesem Reiter an.
        # Word: die volle Vorlagen-Information inkl. Platzhalter.
        # Der aktive Reiter bestimmt zugleich, auf welchem Weg die
        # Vorschau rechts erzeugt wird.
        rl_host = QWidget()
        rl_col = QVBoxLayout(rl_host)
        rl_col.setContentsMargins(8, 8, 8, 8)
        rl_col.setSpacing(8)
        from ui.reportlab_bibliothek_dialog import ReportLabBibliothekDialog
        self._reportlab_bibliothek = ReportLabBibliothekDialog(
            self.app, rl_host, eingebettet=True)
        rl_col.addWidget(self._reportlab_bibliothek, 0)
        # Auswahl/Versionen bleiben in der Bibliothek verwaltet. Ihre zweite
        # Tabelle entfällt zugunsten der gemeinsamen Liste darüber.
        self._reportlab_bibliothek.table.hide()
        # Alte Regler bleiben für die Kompatibilität im Objektbaum, aber
        # erscheinen nicht nochmals im neuen Designer-Arbeitsbereich.
        rl_col.addWidget(scroll)

        self._init_visible_layout(outer, split, rl_host, word_host)

    def _init_visible_layout(self, outer, split, rl_host, word_host):
        # Wie die Typenverwaltung: oben ein gemeinsamer Filter und eine
        # Tabelle für Word + ReportLab, darunter die Werkzeuge zur Auswahl.
        links = QWidget(self)
        links_layout = QVBoxLayout(links)
        links_layout.setContentsMargins(0, 0, 0, 0)
        links_layout.setSpacing(8)
        filter_bar = QHBoxLayout()
        filter_bar.addWidget(QLabel("Vorlagen anzeigen:"))
        self.vorlagen_filter = QComboBox()
        self.vorlagen_filter.setProperty("glasSuchfeld", True)
        self.vorlagen_filter.addItem("Alle", "alle")
        self.vorlagen_filter.addItem("Word", "word")
        self.vorlagen_filter.addItem("ReportLab", "reportlab")
        self.vorlagen_filter.setCurrentIndex(self.vorlagen_filter.findData("reportlab"))
        self.vorlagen_filter.currentIndexChanged.connect(self._vorlagen_liste_aktualisieren)
        filter_bar.addWidget(self.vorlagen_filter)
        filter_bar.addWidget(QLabel("Kategorie:"))
        self.vorlagen_kategorie_filter = QComboBox()
        self.vorlagen_kategorie_filter.setProperty("glasSuchfeld", True)
        self.vorlagen_kategorie_filter.currentIndexChanged.connect(self._vorlagen_liste_aktualisieren)
        filter_bar.addWidget(self.vorlagen_kategorie_filter)
        b_vor_kat = QPushButton("Zuordnen …")
        b_vor_kat.clicked.connect(self._vorlage_kategorie_zuordnen)
        filter_bar.addWidget(b_vor_kat)
        from ui.registry_form_layout import registry_symbolknopf
        b_vor_kat_neu = registry_symbolknopf(
            links, "plus", "Neue Vorlagenkategorie anlegen", self._vorlage_kategorie_anlegen)
        filter_bar.addWidget(b_vor_kat_neu)
        if self._source is not None:
            self.vorlagen_kategorie_filter.addItem('Alle Kategorien', '')
            self.vorlagen_kategorie_filter.setEnabled(False)
            b_vor_kat.setEnabled(False)
            b_vor_kat_neu.setEnabled(False)
            self.vorlagen_filter.model().item(1).setEnabled(False)
        self.vorlagen_suche = QLineEdit()
        self.vorlagen_suche.setProperty("glasSuchfeld", True)
        self.vorlagen_suche.setPlaceholderText("Vorlagen durchsuchen …")
        self.vorlagen_suche.textChanged.connect(self._vorlagen_liste_aktualisieren)
        filter_bar.addWidget(self.vorlagen_suche, 1)
        self.vorlagen_count = QLabel("")
        filter_bar.addWidget(self.vorlagen_count)
        links_layout.addLayout(filter_bar)
        self.vorlagen_tabelle = QTableWidget(0, 4, self)
        self.vorlagen_tabelle.setHorizontalHeaderLabels(
            ["Bezeichnung", "Format", "Dokumenttyp", "Status"])
        self.vorlagen_tabelle.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.Stretch)
        self.vorlagen_tabelle.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.Stretch)
        self.vorlagen_tabelle.verticalHeader().setVisible(False)
        self.vorlagen_tabelle.setSelectionMode(QAbstractItemView.SingleSelection)
        self.vorlagen_tabelle.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.vorlagen_tabelle.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.vorlagen_tabelle.setAlternatingRowColors(True)
        self.vorlagen_tabelle.setShowGrid(False)
        self.vorlagen_tabelle.itemSelectionChanged.connect(self._vorlagen_liste_gewaehlt)
        self.vorlagen_tabelle.itemDoubleClicked.connect(
            lambda *_: self._ausgewaehlte_vorlage_bearbeiten())
        # Einheitlicher Aktionsstreifen direkt unter der Tabelle. Dieselben
        # Positionen/Höhen bei Word und ReportLab – keine springenden Buttons.
        self.vorlagen_tabelle.setMinimumHeight(380)
        self.vorlagen_tabelle.setMaximumHeight(620)
        links_layout.addWidget(self.vorlagen_tabelle, 0)
        self._vorlagen_actions = QWidget(self)
        bar = QHBoxLayout(self._vorlagen_actions)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(6)
        self._vorlage_neu = QPushButton("+ Neue Vorlage")
        self._vorlage_bearbeiten = QPushButton("Bearbeiten")
        self._vorlage_aktivieren = QPushButton("Für Dokumenttyp aktivieren")
        self._vorlage_mehr = QPushButton("Weitere Aktionen ▾")
        self._ausgabetypen_bearbeiten = QPushButton("Ausgabetypen bearbeiten")
        self._ausgabetypen_bearbeiten.setToolTip(
            "Papierformate, Briefköpfe und Fensterpositionen anlegen oder im Document Designer gestalten.")
        for btn in (self._vorlage_neu, self._vorlage_bearbeiten,
                    self._vorlage_aktivieren, self._vorlage_mehr):
            btn.setMinimumHeight(36)
            btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            bar.addWidget(btn, 1)
        self._vorlage_neu.clicked.connect(self._einheitlich_neu)
        self._vorlage_bearbeiten.clicked.connect(self._ausgewaehlte_vorlage_bearbeiten)
        self._vorlage_aktivieren.clicked.connect(self._einheitlich_aktivieren)
        self._vorlage_mehr.clicked.connect(self._einheitlich_mehr)
        self._ausgabetypen_bearbeiten.clicked.connect(self._ausgabetypen_verwalten)
        links_layout.addWidget(self._vorlagen_actions, 0)
        # The extra action stays on its own compact row. Five equal-width
        # buttons would overflow the split view on small displays.
        self._ausgabetypen_bearbeiten.setMinimumHeight(34)
        self._ausgabetypen_bearbeiten.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        links_layout.addWidget(self._ausgabetypen_bearbeiten, 0)
        links_layout.addStretch(1)
        self.design_tabs = QTabWidget()
        self.design_tabs.setObjectName("segmented")
        self.design_tabs.setStyleSheet(SEGMENTED_QSS)
        self.design_tabs.addTab(rl_host, "ReportLab")
        self.design_tabs.addTab(word_host, "Word")
        self.design_tabs.tabBar().hide()  # Nur der zentrale Ausgabeart-Selektor ist sichtbar.
        self.design_tabs.currentChanged.connect(
            self._design_reiter_geaendert)
        # Die bisherigen Engine-spezifischen Controller bleiben verfügbar,
        # werden aber nicht noch einmal als zweite Werkzeugleiste angezeigt.
        self.design_tabs.hide()
        split.addWidget(links)

        # ---- Echte PDF-Ausgabevorschau rechts (wie in der Dokument-
        #      erstellung: echte Builder + QtPdf-Viewer, debounced) ----
        preview_host = QWidget()
        pv = QVBoxLayout(preview_host)
        pv.setContentsMargins(0, 0, 0, 0)
        self.lbl_preview = QLabel("PDF-Vorschau (live):")
        pv.addWidget(self.lbl_preview)
        from ui.pdf_render import (PdfPreviewWidget, kann_rendern,
                                   raster_vorschau_bevorzugt)
        self._pdf_raster = False
        self.pdf_view = None
        # Central previews are received as bytes, not a local PDF file.
        # Reuse the native raster widget (the stock macOS/fallback viewer)
        # to avoid asynchronous QPdfDocument/QBuffer lifetime races.
        if kann_rendern():
            self._pdf_raster = True
            self._pdf_doc = PdfPreviewWidget(self, prefer_pymupdf=True)
            self.pdf_view = self._pdf_doc
            pv.addWidget(self.pdf_view, 1)
            self.preview = None
        else:
            try:
                from PySide6.QtPdf import QPdfDocument
                from PySide6.QtPdfWidgets import QPdfView
                self._pdf_doc = QPdfDocument(self)
                self.pdf_view = QPdfView()
                self.pdf_view.setDocument(self._pdf_doc)
                self.pdf_view.setPageMode(QPdfView.PageMode.MultiPage)
                self.pdf_view.setZoomMode(QPdfView.ZoomMode.FitInView)
                pv.addWidget(self.pdf_view, 1)
                self.preview = None
            except (ImportError, RuntimeError):
                if kann_rendern():
                    self._pdf_raster = True
                    self._pdf_doc = PdfPreviewWidget(self)
                    self.pdf_view = self._pdf_doc
                    pv.addWidget(self.pdf_view, 1)
                    self.preview = None
                else:
                    self._pdf_doc = None
                    self.preview = QPlainTextEdit()
                    self.preview.setReadOnly(True)
                    self.preview.setFont(QFont("Consolas", 9))
                    pv.addWidget(self.preview, 1)

        if self._source is None:
            from services.vorschau_planung import (einzel_vorschau_timer,
                vorlagen_intervall_ms)
            self._prev_timer = einzel_vorschau_timer(
                self, self._render_pdf_preview, vorlagen_intervall_ms())
            self._reportlab_bibliothek.vorlage_gewaehlt.connect(
                lambda _ident: self._vorschau_anstossen() if not getattr(self, "_loading", False) else None)
            self._reportlab_bibliothek.liste_aktualisiert.connect(
                self._vorlagen_liste_aktualisieren)
            self._tmp_preview_pdf = None

            # Local DOCX watchers are never started for central templates.
            self._vorlage_watcher = QFileSystemWatcher(self)
            self._vorlage_watcher.directoryChanged.connect(self._vorlage_datei_geaendert)
            self._vorlage_watcher.fileChanged.connect(self._vorlage_datei_geaendert)
            self._watch_pfad = None
            self._watch_timer = einzel_vorschau_timer(
                self, self._render_pdf_preview,
                vorlagen_intervall_ms(dateiaenderung=True))
            self._render_laeuft = False
            self._render_wiederholen = False
            self._render_key_aktiv = None
            self._render_key_anzeige = None
            self._render_thread = None
            self._render_process = None
            self._render_job_path = None
            self._render_auswahl_aktiv = None
            self._render_pngs = None
            self._render_timeout = QTimer(self)
            self._render_timeout.setSingleShot(True)
            self._render_timeout.timeout.connect(self._designer_preview_timeout)
            self._vorlage_watcher_erneuern()
        else:
            self._central_preview_serial = 0

        self._word_preview_host = preview_host
        split.addWidget(preview_host)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)
        split.setSizes([790, 580])
        outer.addWidget(split, 1)

        if self._source is None:
            self._fill_vorlagen()
            self._loading = False
            self._reiter_aus_engine()
            self._aktionen_nach_engine()
            self._design_to_form(design_fuer(None))

    # ------------------------------------------------------------- Helpers
    def _ausgabetypen_verwalten(self):
        if self._source is not None:
            return self._source.parent._ausgabetypen_oeffnen()
        """Same format manager as the ribbon, accessible from the templates tab."""
        allowed = getattr(self.app, "_aktion_erlaubt", None)
        if callable(allowed) and not allowed("dokumente.ausgabetypen"):
            QMessageBox.warning(self, "Berechtigung fehlt",
                                "Für das Bearbeiten von Ausgabetypen fehlt die Berechtigung.")
            return
        documents_tab = getattr(self.app, "dokumente_tab", None)
        action = getattr(documents_tab, "_ausgabetypen_oeffnen", None)
        if callable(action):
            action()
        else:
            # Standalone tests and embedded preview panels do not always have
            # an initialized main-window documents_tab.
            from ui.ausgabetypen_dialog import AusgabetypenDialog
            dialog = AusgabetypenDialog(self.app, parent=self)
            dialog.exec()

    def _firma_daten(self):
        """Firmen-Snapshot robust lesen (Dokumente-Tab wird vor 'Firma
        & Logo' initialisiert; e_firma existiert dann noch nicht)."""
        try:
            d = self.app.get_company_data() or {}
        except Exception:
            d = {}
        return {"name": d.get("name") or "Musterbetrieb GmbH",
                "adresse_zeilen": d.get("adresse_zeilen") or [],
                "kontakt": d.get("kontakt", ""),
                "ustid": d.get("ustid", ""),
                "logo_path": d.get("logo_path"),
                "konten": d.get("konten") or []}

    def _fill_vorlagen(self):
        voriges = self.vorlage_combo.currentData()
        engine = self.engine_combo.currentData() or "word"
        self.vorlage_combo.blockSignals(True)
        self.vorlage_combo.clear()
        registriert = registrierte_vorlagen(engine)
        for key, titel in registriert.items():
            self.vorlage_combo.addItem(f"{titel}  ({key})", userData=key)
        idx = self.vorlage_combo.findData(voriges)
        if idx < 0:
            idx = self.vorlage_combo.findData("standard")
        if idx >= 0:
            self.vorlage_combo.setCurrentIndex(idx)
        self.vorlage_combo.blockSignals(False)
        self.b_import.setEnabled(engine == "word")
        self.b_neu.setEnabled(engine == "word")
        # ReportLab hat die Vorlagenbibliothek unmittelbar unterhalb des
        # Ausgabeart-Selektors; keine zweite Schaltfläche/zweiter Dialog.
        self._system_edit_status()
        self._reiter_aus_engine()
        self._aktionen_nach_engine()

    def _engine_gewechselt(self, _idx):
        if self._source is not None:
            return
        self._fill_vorlagen()
        self._aktionen_nach_engine()
        if not self._loading and self.engine_combo.currentData() == 'word':
            self._vorlage_gewaehlt("")

    def _word_vorlage_importieren(self):
        datei, _ = QFileDialog.getOpenFileName(self, "Word-Vorlage importieren", "",
                                              "Word-Vorlage (*.docx)")
        if not datei:
            return
        name, ok = QInputDialog.getText(self, "Vorlage registrieren", "Vorlagenname:")
        if not ok or not name.strip():
            return
        try:
            key = word_vorlage_importieren(datei, name)
        except (OSError, ValueError, Exception) as exc:
            QMessageBox.warning(self, "Vorlagenimport", str(exc))
            return
        self.engine_combo.setCurrentIndex(self.engine_combo.findData("word"))
        self._fill_vorlagen()
        idx = self.vorlage_combo.findData(key)
        if idx >= 0:
            self.vorlage_combo.setCurrentIndex(idx)
        self._vorlagen_auswahl = ("word", key)
        self._vorlagen_liste_aktualisieren()
        QMessageBox.information(self, "Vorlage registriert",
            f"Die Vorlage '{key}' steht jetzt allen Dokument- und Auftragsarten zur Auswahl.")

    def _name(self):
        return self.vorlage_combo.currentData()

    def _is_system(self):
        return self._name() in __getattr__('KNOWN_VORLAGEN')

    def _design_to_form(self, d):
        self._loading = True
        self.e_accent.setText(d.get("accent", "#1e3d2f"))
        # Swatches strikt anhand des Werts setzen (ein ODER keiner)
        accent = (d.get("accent") or "").strip().lower()
        for b in self.swatches.buttons():
            b.setChecked(b.toolTip().lower() == accent)
        self.schrift.setCurrentIndex(
            max(0, self.schrift.findData(d.get("font", "Helvetica"))))
        titel = int(float(d.get("title_size", 20)))
        idx = self.titel_groesse.findData(titel)
        if idx < 0:
            idx = 1
        self.titel_groesse.setCurrentIndex(idx)
        self.e_basis.setText(str(d.get("base_size", 9)))
        self.e_logo_mm.setText(str(d.get("logo_mm", 40)))
        self.logo_pos.setCurrentIndex(
            max(0, self.logo_pos.findData(d.get("logo_pos", "links"))))
        self.e_margin.setText(str(d.get("margin_mm", 20)))
        self.cb_zebra.setChecked(bool(d.get("zebra", True)))
        self.cb_grid.setChecked(bool(d.get("show_grid", True)))
        self.cb_qr.setChecked(bool(d.get("show_qr", True)))
        self.cb_zahlung.setChecked(bool(d.get("show_zahlung", True)))
        self.footer_align.setCurrentIndex(
            max(0, self.footer_align.findData(
                d.get("footer_align", "links"))))
        self.t_kopf.setPlainText(d.get("kopf_text", ""))
        self.t_schluss.setPlainText(d.get("schluss_text", ""))
        self.cb_brief_native.setChecked(
            bool(d.get("brief_native", True)))   # Default: nativer Brief
        self.brief_umschlag.setCurrentIndex(max(0, self.brief_umschlag.findData(
            d.get("brief_umschlag", "din-lang"))))
        self._firma_info_aktualisieren()
        self._loading = False
        self._brief_gruppe_aktualisieren()
        self._dirty()

    def _beispiel_zahlung(self):
        """Zahlungs-Beispiel aus den echten Firmenkonten (wie im Druck).
        Ohne konfigurierte Konten None -> Paint zeigt neutralen Fallback."""
        try:
            firma = self._firma_daten()
            konten = firma.get("konten") or []
        except Exception:
            konten = []
        if not konten:
            return None
        return {"methoden": ["Überweisung"], "konten": konten}

    def _firma_info_aktualisieren(self):
        """Anzeige der zentralen Firmendaten (nur Info, kein Edit)."""
        firma = self._firma_daten()
        zeilen = [firma.get("name", "")] \
            + list(firma.get("adresse_zeilen", []))
        if firma.get("logo_path"):
            zeilen.append(f"Logo: {firma['logo_path']}")
        self.lbl_firma.setText("\n".join(z for z in zeilen if z))

    def _collect(self):
        """Nur geänderte Felder als Override-Dict (leer = global)."""
        ov = {}
        if self.e_accent.text().strip():
            ov["accent"] = self.e_accent.text().strip()
        if self.schrift.currentData():
            ov["font"] = self.schrift.currentData()
        for feld, key in ((self.e_basis, "base_size"),
                          (self.e_logo_mm, "logo_mm"),
                          (self.e_margin, "margin_mm")):
            if feld.text().strip():
                try:
                    ov[key] = float(feld.text().replace(",", "."))
                except ValueError:
                    raise ValueError(
                        f"'{key}' muss eine Zahl sein.")
        ov["title_size"] = self.titel_groesse.currentData()
        ov["logo_pos"] = self.logo_pos.currentData()
        ov["zebra"] = self.cb_zebra.isChecked()
        ov["show_grid"] = self.cb_grid.isChecked()
        ov["show_qr"] = self.cb_qr.isChecked()
        ov["show_zahlung"] = self.cb_zahlung.isChecked()
        ov["footer_align"] = self.footer_align.currentData()
        if self.t_kopf.toPlainText().strip():
            ov["kopf_text"] = self.t_kopf.toPlainText().strip()
        if self.t_schluss.toPlainText().strip():
            ov["schluss_text"] = self.t_schluss.toPlainText().strip()
        # Brief-Format (nur bei Vorlage 'brief' relevant)
        ov["brief_native"] = self.cb_brief_native.isChecked()  # Default an
        ov["brief_umschlag"] = self.brief_umschlag.currentData() \
            or "din-lang"
        return ov

    def _current_design(self):
        try:
            ov = self._collect()
        except ValueError:
            ov = {}
        # Basis: gespeichertes Design der aktuellen Vorlage (globale Werte
        # + Overrides), NICHT DEFAULT_DESIGN – sonst würde die Vorschau
        # gespeicherte Vorlagen-Einstellungen ignorieren.
        d = design_fuer(self._name())
        d.update(ov)
        return d

    # ------------------------------------------------------------- Events
    def _brief_gruppe_aktualisieren(self):
        """Brief-Format-Gruppe nur bei der Vorlage 'brief' zeigen."""
        if getattr(self, "gb_brief", None) is not None:
            self.gb_brief.setVisible(self._name() == "brief")

    def _vorlage_watcher_erneuern(self):
        """Watcher auf die DOCX der gewählten Vorlage setzen (Bearbeitungs-
        kopie im Datenordner ODER System-Datei) + sonstige Quellen leeren."""
        if getattr(self, "_vorlage_watcher", None) is None:
            return
        try:
            pfad = word_template_path(self._name() or "standard")
            pfad = os.path.abspath(pfad) if pfad and os.path.isfile(pfad) else None
            # Ein Formular-Keystroke soll NICHT den FileSystemWatcher
            # entfernen und erneut einhängen. Auch Word-Speichern
            # (atomarer Rename) muss zuverlässig neu beobachtet werden.
            if (pfad == self._watch_pfad and
                    (not pfad or pfad in self._vorlage_watcher.files())):
                return
            dateien = self._vorlage_watcher.files()
            verzeichnisse = self._vorlage_watcher.directories()
            if dateien:
                self._vorlage_watcher.removePaths(dateien)
            if verzeichnisse:
                self._vorlage_watcher.removePaths(verzeichnisse)
            self._watch_pfad = pfad
            if pfad:
                self._vorlage_watcher.addPath(pfad)
                verzeichnis = os.path.dirname(pfad)
                if os.path.isdir(verzeichnis):
                    self._vorlage_watcher.addPath(verzeichnis)
        except OSError:
            pass

    def _vorlage_datei_geaendert(self, *_):
        """DOCX wurde (in Word) gespeichert -> Vorschau kurz warten, bis
        Word fertig geschrieben hat, dann neu rendern. Wichtige Eigenheit:
        Word ersetzt die Datei beim Speichern (Watcher-Eintrag leert sich)
        — deshalb nach dem Rendern den Pfad frisch setzen."""
        if self._loading:
            return
        self._watch_timer.start()

    def _vorlage_gewaehlt(self, _text):
        if self._loading:
            return
        self._design_to_form(design_fuer(self._name()))
        self._system_edit_status()
        self._brief_gruppe_aktualisieren()
        self._vorlage_watcher_erneuern()
        self._reiter_aus_engine()
        self._vorschau_anstossen()

    def _vorschau_anstossen(self, _=None):
        if self._source is not None:
            return
        """Live-Vorschau debounced neu rendern (Formular, Vorlagenwechsel
        oder geänderte Vorlagen-DOCX)."""
        if self._loading:
            return
        if getattr(self, "_pdf_doc", None) is not None \
                and getattr(self, "_prev_timer", None) is not None:
            self._prev_timer.start()
        elif getattr(self, "preview", None) is not None:
            self._update_text_preview()

    def _dirty(self, *_):
        if self._source is not None:
            return
        """Formular geändert -> Live-Vorschau (debounced) anstoßen."""
        self._vorschau_anstossen()

    def _beispiel_record_daten(self):
        """Demo-Daten für die Vorschau (wie 'Beispiel-PDF'): Firmen-
        daten zentral, Empfänger/Positionen als Beispiel."""
        firma = self._firma_daten()
        empf = {"name": "Max Mustermann",
                "adresse_zeilen": ["Musterstraße 1",
                                   "12345 Musterstadt"],
                "email": "max@beispiel.de"}
        items = [{"name": "Beispielartikel", "beschreibung": "",
                  "menge": 2, "preis": 49.0, "mwst": 19}]
        d = self._current_design()
        # Farbwahlen aus QColorDialog sind noch nicht im Formularfeld
        # (werden erst beim Speichern übernommen) -> hier live mischen.
        d.update(getattr(self, "_pending_farben", {}) or {})
        return firma, empf, items, d

    def _render_pdf_preview(self):
        """Vorschau asynchron neu rendern: Daten sammeln (GUI-Thread,
        schnell), Füllen + Word-Konvertierung im Hintergrund-Thread
        (Low-Priority), Ergebnis in den QtPdf-Viewer laden. Läuft schon
        ein Rendervorgang, wird eine Nachaufnahme markiert (Koaleszenz).
        Ungespeicherte Formularwerte werden als design-Dict mitgegeben,
        ohne sie auf Disk zu schreiben."""
        import tempfile
        from services.vorlagen_render_cache import render_signatur
        self._vorlage_watcher_erneuern()
        vorlage_pfad = getattr(self, "_watch_pfad", None)
        try:
            auftrag = self._vorlage_render_auftrag()
            signatur = render_signatur(auftrag)
        except Exception as exc:
            if getattr(self, "_render_laeuft", False):
                # Aktiven Worker bei voruebergehend ungueltiger Eingabe
                # nicht als beendet markieren; nach Abschluss neu pruefen.
                self._render_wiederholen = True
            else:
                self._vorschau_fehler(exc)
            return
        if getattr(self, "_render_laeuft", False):
            # Nur neu rendern, wenn waehrend des Workers tatsaechlich
            # andere Eingaben entstanden sind. Wiederholte Qt-Signale
            # allein duerfen keine teure Word-Konvertierung starten.
            self._render_wiederholen = (
                signatur != getattr(self, "_render_key_aktiv", None))
            return
        angezeigt = getattr(self, "_render_key_anzeige", None)
        vorhanden = getattr(self, "_tmp_preview_pdf", None)
        if signatur == angezeigt and vorhanden and os.path.isfile(vorhanden):
            return
        # Ueberschrift nennt IMMER den Weg, der gerade gerendert wird
        # (aktiver Reiter 'ReportLab'/'Word') — sonst melden Reiter-
        # Wechsel und Renderlauf unterschiedliche Titel.
        weg = "reportlab" if self._aktiv_engine() == "reportlab" else "Word"
        if weg == "Word" and vorlage_pfad:
            self.lbl_preview.setText(
                f"PDF-Vorschau (live, Word) — Vorlage: "
                f"{os.path.basename(vorlage_pfad)}")
        else:
            self.lbl_preview.setText(
                f"PDF-Vorschau (Beispieldaten, {weg}) – "
                f"{self.vorlagen_tabelle.item(self.vorlagen_tabelle.currentRow(), 0).text() if self.vorlagen_tabelle.currentRow() >= 0 and self.vorlagen_tabelle.item(self.vorlagen_tabelle.currentRow(), 0) else 'Standard'}")
        try:
            # Die Eingaben sind bereits vor der Signaturpruefung gesammelt.
            fd, pfad = tempfile.mkstemp(suffix=".pdf",
                                        prefix="vorlage_vorschau_")
            os.close(fd)
        except Exception as exc:
            self._vorschau_fehler(exc)
            return
        self._render_pdf_pfad_pending = pfad
        self._render_key_aktiv = signatur
        self._render_auswahl_aktiv = getattr(self, "_vorlagen_auswahl", None)
        self._render_laeuft = True
        self._render_wiederholen = False
        try:
            if auftrag.get("engine") == "designer":
                self._designer_preview_start(auftrag, pfad)
                return
            self._render_thread = _VorlageRenderThread(auftrag, pfad, self,
                                                       self.app)
            self._render_thread.fertig.connect(self._vorschau_geladen, Qt.QueuedConnection)
            self._render_thread.fehler.connect(self._vorschau_fehler, Qt.QueuedConnection)
            # QThread mit Parent bleibt ohne deleteLater() sonst auch nach
            # Abschluss aller Vorschauen im QObject-Baum erhalten.
            self._render_thread.finished.connect(self._render_thread.deleteLater)
            self._render_thread.start(QThread.Priority.LowPriority)
        except Exception as exc:
            # Auch beim Fehlschlag des Thread-Starts muss die Preview
            # erneut gestartet werden koennen; keine leeren Tempdateien.
            self._vorschau_fehler(exc)

    def showEvent(self, event):
        super().showEvent(event)
        if getattr(self, "_source", None) is None and hasattr(self, "_prev_timer"):
            self._vorschau_anstossen()

    def hideEvent(self, event):
        if getattr(self, "_source", None) is None and hasattr(self, "_render_timeout"):
            self._prev_timer.stop()
            self._watch_timer.stop()
            self._render_wiederholen = False
            process = self._render_process
            if process is not None and process.state() != QProcess.NotRunning:
                self._render_vorschau_abgebrochen = True
                self._render_timeout.stop()
                process.kill()
        super().hideEvent(event)

    def _designer_worker_argv(self, job, pdf):
        return ["-B", "-m", "services.vorlagen_preview_worker", str(job), str(pdf)]

    def _designer_preview_start(self, auftrag, pfad):
        import json, sys
        from pathlib import Path
        job = Path(str(pfad) + ".job.json")
        job.write_text(json.dumps(auftrag, ensure_ascii=False), encoding="utf-8")
        self._render_job_path = str(job)
        self._render_pngs = None
        self._render_timed_out = False
        self._render_vorschau_abgebrochen = False
        process = QProcess(self)
        self._render_process = process
        process.setWorkingDirectory(str(Path(__file__).resolve().parents[1]))
        executable = Path(sys.executable)
        # Pythonw plus private sidecar protocol avoids visible console windows.
        if os.name == "nt" and executable.with_name("pythonw.exe").is_file():
            executable = executable.with_name("pythonw.exe")
        process.setProgram(str(executable))
        process.setArguments(self._designer_worker_argv(job, pfad))
        process.finished.connect(self._designer_preview_finished)
        process.errorOccurred.connect(self._designer_preview_process_error)
        self._render_timeout.start(getattr(self, '_designer_timeout_ms', 25000))
        process.start()

    @Slot()
    def _designer_preview_timeout(self):
        process = self._render_process
        if process is not None and process.state() != QProcess.NotRunning:
            self._render_timed_out = True
            process.kill()

    def _designer_preview_cleanup(self, pdf):
        from pathlib import Path
        job = getattr(self, "_render_job_path", None)
        if job:
            for name in (job, job + ".error"):
                try:
                    Path(name).unlink(missing_ok=True)
                except OSError:
                    pass
        self._render_job_path = None
        raster = Path(str(pdf) + ".pages")
        # Only the unique preview staging directory and expected worker files
        # are reached; no recursive removal and no user document paths.
        if raster.is_dir() and not raster.is_symlink():
            for child in raster.iterdir():
                if child.name == "manifest.json" or (child.suffix == ".png" and child.stem.isdigit()):
                    try:
                        child.unlink()
                    except OSError:
                        pass
            try:
                raster.rmdir()
            except OSError:
                pass
        self._render_pngs = None

    def _designer_preview_process_error(self, error):
        if error == QProcess.FailedToStart and self._render_process is not None:
            self._designer_preview_finished(-1, QProcess.CrashExit)

    @Slot(int, QProcess.ExitStatus)
    def _designer_preview_finished(self, exit_code, exit_status):
        import json
        from pathlib import Path
        process = self._render_process
        if process is None:
            return
        self._render_process = None
        self._render_timeout.stop()
        process.deleteLater()
        pdf = getattr(self, "_render_pdf_pfad_pending", None)
        if not pdf:
            return
        if getattr(self, "_render_vorschau_abgebrochen", False):
            self._render_laeuft = False
            self._render_pdf_pfad_pending = None
            self._render_key_aktiv = None
            self._render_wiederholen = False
            self._designer_preview_cleanup(pdf)
            try:
                Path(pdf).unlink(missing_ok=True)
            except OSError:
                pass
            if self.isVisible():
                self._vorschau_anstossen()
            return
        raster = Path(str(pdf) + ".pages")
        try:
            if getattr(self, "_render_timed_out", False):
                raise ValueError("Vorlagenvorschau hat das Zeitlimit erreicht.")
            if exit_code != 0 or exit_status != QProcess.NormalExit:
                error = Path(str(self._render_job_path) + ".error")
                detail = error.read_text(encoding="utf-8")[:500] if error.is_file() else "Renderer wurde beendet."
                raise ValueError(detail)
            manifest = json.loads((raster / "manifest.json").read_text(encoding="utf-8"))
            count = manifest["pages"]
            if type(count) is not int or not 1 <= count <= 20:
                raise ValueError("Ungültige Vorschauseiten.")
            images = [raster / f"{i:03d}.png" for i in range(count)]
            if any(not p.is_file() or p.stat().st_size > 8_000_000 for p in images):
                raise ValueError("Vorschauseite fehlt oder ist zu groß.")
            self._render_pngs = images
            if manifest.get("total", count) > count:
                self.lbl_preview.setText(f"Vorschau: erste {count} von {manifest['total']} Seiten")
            self._vorschau_geladen(pdf)
        except Exception as exc:
            self._vorschau_fehler(exc)
        finally:
            # _vorschau_geladen may synchronously start a pending render, so
            # cleanup must never delete the next job's state.
            if getattr(self, "_render_pdf_pfad_pending", None) in (None, pdf):
                self._designer_preview_cleanup(pdf)

    @Slot(str)
    def _vorschau_geladen(self, pfad):
        self._render_laeuft = False
        self._render_pdf_pfad_pending = None
        stale = (getattr(self, "_render_auswahl_aktiv", None) != getattr(self, "_vorlagen_auswahl", None))
        if stale or (self._render_wiederholen and getattr(self, '_render_job_path', None)):
            try:
                os.unlink(pfad)
            except OSError:
                pass
            if getattr(self, "_render_job_path", None):
                self._designer_preview_cleanup(pfad)
            self._render_key_aktiv = None
            self._render_wiederholen = False
            QTimer.singleShot(0, self._render_pdf_preview)
            return
        if not os.path.isfile(pfad) or os.path.getsize(pfad) < 500:
            # Ein unvollstaendiger Worker-Output darf weder als gueltiger
            # Cacheeintrag gelten noch den Vorschau-Fehler verschweigen.
            try:
                os.unlink(pfad)
            except OSError:
                pass
            self._vorschau_fehler(ValueError(
                "PDF-Vorschau fehlt oder ist unvollstaendig"))
            return
        try:
            if getattr(self, "_render_pngs", None) is not None:
                self._pdf_doc.load_rasterbilder(self._render_pngs)
                fehler = None
            else:
                fehler = self._pdf_doc.load(pfad)
            # QtPdf.load() meldet Formatfehler ueber einen Rueckgabewert
            # statt einer Exception. Kaputte Dateien nicht als erfolgreich
            # angezeigte Cachetreffer speichern.
            ohne_fehler = getattr(type(fehler), "None_", None)
            if ohne_fehler is not None and fehler != ohne_fehler:
                raise ValueError(f"Ungueltige PDF-Vorschau: {fehler}")
            # QPdfView-Quirk: nach load() kann das alte Seitenraster
            # stehen bleiben, wenn sich der Zoom nicht ändert -> Dokument
            # neu setzen + Repaint erzwingen.
            if not getattr(self, '_pdf_raster', False):
                self.pdf_view.setDocument(self._pdf_doc)
                self.pdf_view.update()
            alt = getattr(self, "_tmp_preview_pdf", None)
            self._tmp_preview_pdf = pfad
            self._render_key_anzeige = getattr(self, "_render_key_aktiv", None)
            self._render_key_aktiv = None
            if alt and alt != pfad and os.path.exists(alt):
                try:
                    os.remove(alt)
                except OSError:
                    pass
        except Exception as exc:
            try:
                os.unlink(pfad)
            except OSError:
                pass
            self._vorschau_fehler(exc)
            return
        if self._render_wiederholen:
            self._render_wiederholen = False
            self._render_pdf_preview()

    def _vorschau_fehler(self, exc):
        self._render_laeuft = False
        self._render_key_aktiv = None
        offen = getattr(self, "_render_pdf_pfad_pending", None)
        self._render_pdf_pfad_pending = None
        if offen:
            if getattr(self, "_render_job_path", None):
                self._designer_preview_cleanup(offen)
            try:
                os.unlink(offen)
            except OSError:
                pass
        # Fehler sichtbar machen (kein stilles Verschlucken)
        try:
            self.app.statusBar().showMessage(
                f"Vorschau-Fehler: {exc}", 6000)
        except Exception:
            pass
        if getattr(self, "preview", None) is not None:
            self.preview.setPlainText(f"(Vorschau-Fehler: {exc})")
        else:
            self.lbl_preview.setText(f"PDF-Vorschau (Fehler: {exc})")
        if self._render_wiederholen:
            self._render_wiederholen = False
            QTimer.singleShot(300, self._render_pdf_preview)

    def _update_text_preview(self):
        """Text-Hinweis anzeigen, wenn QtPdf für die Vorschau fehlt."""
        name = self._name() or "standard"
        pfad = word_template_path(name) or "(fehlt)"
        if self.preview is not None:
            self.preview.setPlainText(
                f"Word-Vorlage: {name}\n{pfad}\n\n"
                "Für die PDF-Ausgabevorschau PyMuPDF installieren.")

    def _swatch_geklickt(self, hexval):
        """Swatch gewählt: Textfeld synchron setzen (exklusiv)."""
        self._loading = True
        self.e_accent.setText(hexval)
        self._loading = False
        self._dirty()

    def _accent_text_geaendert(self, text):
        """Textfeld geändert: Swatch-Auswahl daran angleichen (nur wenn
        der Wert genau einem Swatch entspricht; sonst kein Swatch)."""
        if self._loading:
            return
        wert = (text or "").strip().lower()
        for b in self.swatches.buttons():
            b.setChecked(b.toolTip().lower() == wert)
        self._dirty()

    def _firma_einstellungen_oeffnen(self):
        """Springt zum Untertab 'Firma & Logo' in den Einstellungen."""
        try:
            tabs = self.app.tabs
            for i in range(tabs.count()):
                if tabs.tabText(i).replace("&&", "\x00").replace("&", "") \
                        .replace("\x00", "&") == "Einstellungen":
                    tabs.setCurrentIndex(i)
                    break
            st = getattr(self.app, "settings_tab", None)
            if st is not None:
                for i in range(st.sub.count()):
                    if st.sub.tabText(i) == "Firma & Logo":
                        st.sub.setCurrentIndex(i)
                        break
        except Exception:
            pass

    def _text_farbe(self):
        self._farbe_waehlen("text_color")

    def _farbe_waehlen(self, key):
        d = self._current_design()
        c = QColorDialog.getColor(QColor(d.get(key, "#000000")), self,
                                  "Farbe wählen")
        if c.isValid():
            self._pending_farben = getattr(self, "_pending_farben", {})
            self._pending_farben[key] = c.name()
            self._dirty()

    def _neu(self):
        if self.engine_combo.currentData() != "word":
            QMessageBox.information(self, "ReportLab-Vorlagen",
                "ReportLab bietet vordefinierte Layouts. Neue frei gestaltete Vorlagen "
                "können als Word-Datei importiert werden.")
            return
        name, ok = QInputDialog.getText(self, "Neue Vorlage",
                                        "Name der Vorlage:")
        if not ok or not name.strip():
            return
        name = name.strip()
        basis, ok = QInputDialog.getItem(
            self, "Basis", "Kopie von:",
            list(registrierte_vorlagen("word")), 0, False)
        if not ok:
            return
        try:
            neue_vorlage(name, basis)
        except ValueError:
            return QMessageBox.warning(self, "Vorlage",
                                       "Existiert bereits.")
        self._fill_vorlagen()
        idx = self.vorlage_combo.findData(name)
        if idx >= 0:
            self.vorlage_combo.setCurrentIndex(idx)
        self._vorlagen_auswahl = ("word", name)
        self._vorlagen_liste_aktualisieren()
        self._vorschau_anstossen()

    def _loeschen(self):
        name = self._name()
        if not name:
            return
        if self._is_system():
            return QMessageBox.warning(
                self, "Vorlage",
                "System-Vorlagen sind nicht löschbar (aber zurücksetzbar).")
        if QMessageBox.question(self, "Vorlage",
                                f"Vorlage '{name}' löschen?") \
                == QMessageBox.Yes:
            eigene_vorlage_entfernen(name)
            self._fill_vorlagen()
            self._vorlagen_auswahl = None
            self._vorlagen_liste_aktualisieren()

    def _systemvorlage_aktualisieren(self):
        """Mitgelieferte DOCX aktivieren, alte Fassungen gesichert aufheben."""
        if self._source is not None:
            return
        if not self._system_bearbeitung:
            return QMessageBox.warning(self, "Berechtigung",
                "Bitte zuerst den berechtigten Systemvorlagen-Modus im Ribbon aktivieren.")
        selection = getattr(self, "_vorlagen_auswahl", None)
        if selection and selection[0] == "reportlab":
            try:
                entry = self._reportlab_bibliothek.bibliothek_fuer(selection[1]).hole(selection[1])
                name = entry["meta"].get("word_counterpart")
            except (OSError, ValueError):
                name = None
        elif selection and selection[0] == "reportlab_builtin":
            name = selection[1]
        else:
            name = self._name()
        if not name:
            return QMessageBox.information(self, "Systemvorlage", "Bitte eine mitgelieferte Systemvorlage wählen.")
        try:
            from core.systemvorlage_update import (systemvorlage_status,
                                                     systemvorlage_aktualisieren)
            status = systemvorlage_status(name)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "Systemvorlage", str(exc))
            return
        if status["aktuell"]:
            QMessageBox.information(self, "Systemvorlage aktuell",
                "Es ist keine abweichende Kopie und keine ältere Typzuordnung aktiv. "
                "Die aktuell mitgelieferte Systemvorlage wird bereits verwendet.")
            return
        typ_namen = list(status["typ_zuordnungen"])
        info = (
            f"Systemvorlage: {name}\n\n"
            f"Abweichende persönliche Vorlage: "
            f"{'Ja' if status['datenkopie_abweichend'] else 'Nein'}\n"
            f"Vorrangige Typ-Vorlagen: {', '.join(typ_namen) if typ_namen else 'Keine'}\n\n"
            "Die bisherigen Word-Dateien werden vorher in einem datierten "
            "ZIP-Archiv gesichert. Vorhandene externe Dateien bleiben unverändert. "
            "Die neue Systemversion wird anschließend für zukünftige Standarddokumente aktiv. "
            "Individuell bearbeitete ReportLab-Vorlagen und bereits ausgestellte Dokumente bleiben erhalten.\n\n"
            "Jetzt aktualisieren?")
        if QMessageBox.question(self, "Systemvorlage aktualisieren", info,
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            result = systemvorlage_aktualisieren(name)
            self._vorlagen_liste_aktualisieren()
            self._vorlage_watcher_erneuern()
            self._vorschau_anstossen()
        except Exception as exc:
            QMessageBox.critical(self, "Systemvorlage aktualisieren",
                                 f"Aktualisierung fehlgeschlagen:\n{exc}")
            return
        QMessageBox.information(self, "Systemvorlage aktualisiert",
            "Die mitgelieferte Vorlage ist jetzt als Standardquelle aktiv.\n\n"
            f"Sicherung: {result['sicherung']}\n"
            "Bereits individuell in Word bearbeitete Einzeldokumente "
            "bleiben unverändert.")

    def _zuruecksetzen(self):
        if self._is_system() and not self._system_bearbeitung:
            return QMessageBox.warning(self, "Berechtigung",
                "Systemvorlagen dürfen nur im freigegebenen Bearbeitungsmodus zurückgesetzt werden.")
        name = self._name()
        if not name:
            return
        if not self._is_system():
            return QMessageBox.information(
                self, "Word-Vorlage", "Eigene Word-Layouts bitte löschen "
                "und bei Bedarf als neue Kopie der Systemvorlage anlegen.")
        if QMessageBox.question(
                self, "Zurücksetzen",
                f"Eigene Änderungen an der System-DOCX-Vorlage '{name}' "
                "verwerfen und die mitgelieferte Word-Datei wiederverwenden?") \
                == QMessageBox.Yes:
            reset_vorlage(name)
            system_vorlage_zuruecksetzen(name)
            self._design_to_form(design_fuer(self._name()))
            self._vorlage_watcher_erneuern()
            self._vorschau_anstossen()

    def _word_vorlage_oeffnen(self):
        # Standardvorlagen dürfen als PROFILKOPIE bearbeitet werden. Die
        # schreibgeschützte mitgelieferte DOCX wird nicht direkt geöffnet.
        # Ein System-Bearbeitungsrecht ist nur für globale Systemänderungen
        # nötig und darf das Bearbeiten einer Profilvorlage nicht sperren.
        name = self._name()
        if not name:
            return
        # reportlab-Vorlage: kein DOCX zum Bearbeiten — Hinweis statt Fehler
        if self._aktiv_engine(name) == "reportlab":
            QMessageBox.information(
                self, "Word-Vorlage",
                f"Die Vorlage '{name}' wird über reportlab erzeugt "
                "(kein Word-Layout).\nLayoutfarben und -texte pflegen Sie "
                "rechts im Design-Formular — die Vorschau rendert "
                "direkt.")
            return
        try:
            pfad = bearbeitbare_word_vorlage(name)
            # Kontrollieren, dass Word nicht die installierte System-DOCX
            # öffnet. Die lokale Kopie wird von word_template_path()
            # anschließend automatisch für Vorschau/Dokumente verwendet.
            if self._is_system():
                from core.storage import data_dir
                profilordner = os.path.realpath(os.path.join(
                    data_dir(), "word_templates", "layouts"))
                if os.path.commonpath((os.path.realpath(pfad), profilordner)) != profilordner:
                    raise RuntimeError("Die Word-Vorlage konnte nicht sicher "
                                       "in das Datenprofil kopiert werden.")
            from services.word_vorlage_oeffnen import in_word_oeffnen
            in_word_oeffnen(pfad)
            self.app.statusBar().showMessage(
                f"Word-Vorlage geöffnet: {pfad} — Vorschau aktualisiert "
                "automatisch nach dem Speichern", 7000)
            self._vorlage_watcher_erneuern()
            self._vorschau_anstossen()
        except Exception as exc:
            QMessageBox.critical(self, "Word-Vorlage", str(exc))

    def _platzhalter_anzeigen(self):
        """Platzhalter-Referenz als PDF erzeugen (Cache) und im System-
        PDF-Viewer öffnen — gedruckt/archivierbar, statt eines Text-
        Dialogs."""
        try:
            from documents.referenz import platzhalter_referenz_pdf
            pfad = platzhalter_referenz_pdf(self.app)
            if pfad and os.path.isfile(pfad):
                self.app._open_file(pfad)
                self.app.statusBar().showMessage(
                    f"Platzhalter-Referenz geöffnet: {pfad}", 6000)
                return
            raise RuntimeError("PDF konnte nicht erzeugt werden "
                               "(Word/LibreOffice fehlt — im Tab "
                               "'Dokumente' reparierbar).")
        except Exception as exc:
            # Fallback: Textdialog (wie bisher), wenn keine PDF-
            # Konvertierung verfügbar ist.
            from documents.fill import platzhalter_hilfe
            zeilen = [f"{code} — {beschreibung}"
                      for code, beschreibung in platzhalter_hilfe()]
            QMessageBox.information(
                self, "DOCX-Platzhalter",
                f"(PDF nicht verfügbar: {exc})\n\n" + "\n".join(zeilen))

    def _design_reset(self):
        if QMessageBox.question(
                self, "Design",
                "Das GLOBALE Design auf Standard zurücksetzen? "
                "(Vorlagen-Overrides bleiben erhalten)") == QMessageBox.Yes:
            d = dict(__getattr__('DEFAULT_DESIGN'))
            save_design(d)
            self._design_to_form(d)

    # ------------------------------------------------------------- Save
    def _speichern(self):
        try:
            ov = self._collect()
        except ValueError as exc:
            return QMessageBox.warning(self, "Vorlage", str(exc))
        ov.update(getattr(self, "_pending_farben", {}))
        name = self._name()
        data = load_overrides()
        data[name] = ov
        save_overrides(data)
        # Globales Design aus der 'standard'-Vorlage ableiten
        if name == "standard":
            from documents.settings import DESIGN as GLOBALES_DESIGN
            GLOBALES_DESIGN.clear()
            GLOBALES_DESIGN.update({**dict(__getattr__('DEFAULT_DESIGN')), **ov})
            save_design(GLOBALES_DESIGN)
        self._pending_farben = {}
        QMessageBox.information(self, "Vorlage",
                                f"Vorlage '{name}' gespeichert.")
        self.refresh_forms()
        # Word-Vorlage des Typs kann durch den Save geändert/erstellt
        # worden sein — Watcher frisch setzen + Vorschau neu rendern.
        self._vorlage_watcher_erneuern()
        self._vorschau_anstossen()

    def refresh_forms(self):
        """Extern aufrufbar (Import/Export)."""
        if self._source is not None:
            self._source.refresh()
            return
        self._design_to_form(design_fuer(self._name()))
        bd = getattr(self, "bon_designer", None)
        if bd is not None:
            bd.refresh_typen()

    def _beispiel_pdf(self):
        """Aktuelle Vorlage (inkl. ungespeicherten Formularwerten) als
        echte PDF-Datei öffnen – derselbe Renderpfad wie die Live-Vorschau."""
        try:
            import tempfile
            fd, pfad = tempfile.mkstemp(suffix=".pdf",
                                        prefix="design_vorschau_")
            os.close(fd)
            self._vorlage_pdf_schreiben(pfad)
            self.app._open_file(pfad)
        except Exception as exc:
            QMessageBox.critical(self, "Beispiel-PDF", str(exc))

    def _layout_engine(self, name=None):
        """Ausgabe-Engine der gewählten Vorlage: 'reportlab' nur wenn
        ausschließlich reportlab-Typen sie nutzen, sonst 'word'
        (Word gewinnt bei gemischter Nutzung)."""
        gewaehlt = name if name is not None else (self._name() or "standard")
        genutzt = engine_fuer_layout(gewaehlt)
        if "reportlab" in genutzt and "word" not in genutzt:
            return "reportlab"
        return "word"

    # --------------------------------------------- Obere Reiter (Tabs)
    def _reiter_aus_engine(self):
        """Der zentrale Engine-Selektor steuert die interne Designer-Seite."""
        tabs = getattr(self, "design_tabs", None)
        if tabs is None:
            return
        idx = 0 if self.engine_combo.currentData() == "reportlab" else 1
        # Die Live-PDF-Vorschau bleibt für ALLE Formate rechts sichtbar.
        if tabs.currentIndex() != idx:
            tabs.blockSignals(True)
            tabs.setCurrentIndex(idx)
            tabs.blockSignals(False)

    def _design_reiter_geaendert(self, _idx):
        if self._source is not None:
            return
        if not self._loading:
            self._vorschau_anstossen()

    def _aktiv_engine(self, name=None):
        return self.engine_combo.currentData() or "reportlab"

    def _vorlage_render_auftrag(self):
        """Alle Daten für einen Vorlagen-Renderlauf sammeln (Vorlagen-
        pfad, Demo-Record, Firma, Meta, Footer, Design)."""
        auswahl = getattr(self, "_vorlagen_auswahl", None)
        name = (auswahl[1] if auswahl and auswahl[0] in ("word", "reportlab_builtin")
                else self._name() or "standard")
        firma, empf, items, d = self._beispiel_record_daten()
        nr_label, nr_wert = PV_META.get(name, ("Nummer", "X-000001"))
        titel = VORLAGE_TITEL.get(name, name.capitalize())
        meta = {"titel": titel,
                "typ": titel,
                "nummer": nr_wert,
                "nummer_label": nr_label,
                "datum": datetime.now().strftime("%d.%m.%Y"),
                "preise_anzeigen": True,
                "unterschrift_anzeigen": name in ("quittung",
                                                  "lieferschein")}
        if d.get("kopf_text"):
            meta["intro_text"] = d["kopf_text"]
        global_footer = (self.app.get_footer_text()
                         if hasattr(self.app, "get_footer_text") else "")
        # Die ausgewählte benutzerdefinierte ReportLab-Spezifikation wird
        # genauso wie im unabhängigen Designer mit Demodaten gerendert.
        if self._aktiv_engine(name) == "reportlab":
            bibliothek = getattr(self, "_reportlab_bibliothek", None)
            ident = (auswahl[1] if auswahl and auswahl[0] == "reportlab" else None)
            if ident:
                return {"engine": "designer", "template_id": ident,
                        "bibliothek": str(bibliothek.bibliothek_fuer(ident).root)}
            return {"engine": "reportlab", "name": name,
                    "firma": firma, "empfaenger": empf, "items": items,
                    "meta": meta, "footer": global_footer, "design": d,
                    "titel": titel}
        from documents.layouts import word_template_path
        vorlage_docx = word_template_path(name)
        if not vorlage_docx:
            raise FileNotFoundError(f"Word-Vorlage '{name}' fehlt")
        return {"engine": "word", "vorlage": vorlage_docx, "name": name,
                "firma": firma, "empfaenger": empf, "items": items,
                "meta": meta, "footer": global_footer, "design": d,
                "titel": titel}

    def _vorlage_pdf_schreiben(self, pfad):
        """Vorlage füllen und als PDF schreiben (synchron — für
        'Beispiel-PDF'). Der Weg (Word/DOCX oder reportlab) folgt der
        aktiven Reiter-Auswahl; der Import der Konvertierung sitzt erst
        dort, wo sie wirklich gebraucht wird."""
        auftrag = self._vorlage_render_auftrag()
        pdf = (_designer_vorlage_pdf_erzeugen(auftrag, pfad)
               if auftrag.get("engine") == "designer"
               else _vorlage_pdf_erzeugen(auftrag, pfad, self.app))
        if not pdf:
            raise RuntimeError(
                "Keine PDF-Konvertierung verfügbar (Word/LibreOffice "
                "fehlt oder Word-Verbindung defekt — im Tab 'Dokumente' "
                "reparierbar).")
        return pdf


# ===========================================================================
# Untertab 4: Workflows (dynamischer Dokument-Baukasten je Auftragstyp)
# ===========================================================================
class WorkflowsPanel(QWidget):
    """Untertab 'Workflows' — konfigurierbarer Dokument-Baukasten:

    - auto_dokumente:      welche Dokumente werden beim Erstellen/
                           Abschluss eines Auftrags automatisch erzeugt
                           (Standard: nur die Bestellbestätigung).
    - rechnung_auf:        zulässige Mutterdokumente für Rechnungen
                           (Lieferschein/Leistungsnachweis).
    - quittung_bei_zahlung: beim Bezahlen automatisch Quittung erzeugen.

    Tabelle links = Auftragstypen + Zeile '(Alle anderen)' für den
    Default-Workflow; rechts der Editor mit Live-Vorschau der Kette.
    """

    def __init__(self, app):
        super().__init__()
        self.setMinimumSize(1, 1)
        self.app = app
        self._edit_name = None
        self._loading = False
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(8)
        hint = QLabel("Workflow je Auftragstyp: automatische Dokumente, "
                      "Rechnungs-Mutterdokumente und Quittungsoption")
        hint.setStyleSheet("color: #8a8a8a; font-size: 11px;")
        top.addWidget(hint)
        top.addStretch()
        self.workflow_editor_button = QPushButton('Workflow bearbeiten …')
        self.workflow_editor_button.setObjectName('workflowEditorKompakt')
        top.addWidget(self.workflow_editor_button)
        b_default = QPushButton("Auf Standard zurücksetzen")
        b_default.setProperty("class", "secondary")
        b_default.clicked.connect(self._zuruecksetzen)
        top.addWidget(b_default)
        v.addLayout(top)

        h = QSplitter(Qt.Horizontal)
        h.setObjectName("workflowEditorSplitter")
        h.setHandleWidth(7)
        h.setChildrenCollapsible(False)

        # ---- Tabelle: Auftragstypen + Default ----
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(
            ["Auftragstyp", "Auto-Dokumente", "Quittung bei Zahlung"])
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.itemSelectionChanged.connect(self._zeile_gewaehlt)
        h.addWidget(self.table)

        # ---- Editor ----
        editor = QGroupBox("Workflow bearbeiten")
        ev = QVBoxLayout(editor)
        ev.setContentsMargins(10, 8, 10, 8)
        ev.setSpacing(8)

        self.lbl_name = QLabel("—")
        f = QFont(); f.setBold(True); self.lbl_name.setFont(f)
        ev.addWidget(self.lbl_name)

        ev.addWidget(QLabel(
            "Automatisch erzeugte Dokumente (beim Abschluss des Auftrags):"))
        def _chip_workflow(name):
            chip = QToolButton(text=name, checkable=True)
            chip.setStyleSheet(
                "QToolButton { border: 1px solid #555; border-radius: 8px; "
                "padding: 3px 7px; color: palette(text); }"
                "QToolButton:hover { border-color: #3e9b72; }"
                "QToolButton:checked { background: #217346; "
                "border-color: #329768; color: white; }")
            return chip
        chip_widget, self.auto_chips = folgetypen_raster(
            self._auto_kandidaten(), _chip_workflow, spalten=3)
        ev.addWidget(chip_widget)

        ev.addWidget(QLabel("Rechnung wird ausgestellt auf:"))
        self.cb_re_ls = QCheckBox("Lieferschein (Warenpositionen)")
        self.cb_re_ln = QCheckBox("Leistungsnachweis (Dienstleistungen)")
        ev.addWidget(self.cb_re_ls)
        ev.addWidget(self.cb_re_ln)

        self.cb_quittung = QCheckBox(
            "Bei Zahlung automatisch eine Quittung erzeugen")
        ev.addWidget(self.cb_quittung)

        ev.addWidget(QLabel("Resultierende Kette:"))
        self.lbl_kette = QLabel("")
        self.lbl_kette.setWordWrap(True)
        self.lbl_kette.setStyleSheet("color: #8a8a8a;")
        ev.addWidget(self.lbl_kette)
        ev.addStretch()

        brow = QHBoxLayout()
        brow.setSpacing(8)
        b_save = QPushButton("Änderungen speichern")
        b_save.clicked.connect(self._speichern)
        b_reset = QPushButton("Auf Default zurücksetzen")
        b_reset.setProperty("class", "secondary")
        b_reset.clicked.connect(self._art_reset)
        brow.addWidget(b_save)
        brow.addWidget(b_reset)
        brow.addStretch()
        ev.addLayout(brow)
        h.addWidget(editor)
        h.setStretchFactor(0, 1)
        h.setStretchFactor(1, 2)
        h.setSizes([390, 800])
        self.workflow_splitter = h
        from ui.responsive_single_panel import ResponsiveSinglePanel
        self._workflow_single = ResponsiveSinglePanel(
            h, editor, self.workflow_editor_button,
            title='Auftragstyp-Workflow bearbeiten', breakpoint=1050)
        v.addWidget(h, 1)

        self.refresh()
        self._workflow_single.update(self.width())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, '_workflow_single'):
            self._workflow_single.update(self.width())

    # ------------------------------------------------------- Kandidaten
    def _auto_kandidaten(self):
        """Mögliche Auto-Dokumente: aktive, nicht-interne Typen, die
        sinnvoll automatisch erzeugt werden können (ohne Bestellung/
        Angebot/LS/LN selbst)."""
        try:
            from core.doktypen import load_doktypen, ist_aktiv, ist_intern
            ausnahme = {"Bestellung", "Angebot", "Lieferschein",
                        "Leistungsnachweis", "Kassenbon", "Storno",
                        "Abbruch"}
            return sorted(n for n, cfg in load_doktypen().items()
                          if ist_aktiv(n) and not ist_intern(n)
                          and cfg.get("art") != "vertrag" and n not in ausnahme)
        except Exception:
            return ["Bestellbestätigung"]

    # ----------------------------------------------------------- Tabelle
    def refresh(self):
        from core.workflow import alle_workflows, workflow_fuer
        from core.auftragstypen import load_auftragstypen
        self._loading = True
        try:
            from settings import load_settings
            arten = list(load_settings().get("auftragsarten") or [])
        except Exception:
            arten = list(load_auftragstypen())
        gespeichert = alle_workflows()
        zeilen = ["(Alle anderen)"] + [a for a in arten
                                       if a != "(Alle andere)"]
        self.table.setRowCount(len(zeilen))
        for r, name in enumerate(zeilen):
            key = "" if name == "(Alle anderen)" else name
            wf = workflow_fuer(key)
            item = QTableWidgetItem(name)
            item.setData(Qt.UserRole, key)
            self.table.setItem(r, 0, item)
            self.table.setItem(r, 1, QTableWidgetItem(
                ", ".join(wf["auto_dokumente"]) or "—"))
            self.table.setItem(r, 2, QTableWidgetItem(
                "Ja" if wf["quittung_bei_zahlung"] else "—"))
            if key and key in gespeichert:
                item.setForeground(QColor("#6fbf92"))
        self._loading = False

    def _zeile_gewaehlt(self):
        if self._loading:
            return
        items = self.table.selectedItems()
        if not items:
            return
        self._editor_laden(items[0].data(Qt.UserRole))

    def _editor_laden(self, key):
        from core.workflow import workflow_fuer, workflow_kette
        self._edit_name = key
        wf = workflow_fuer(key)
        self.lbl_name.setText(
            f"Workflow: {key}" if key else "Workflow: Alle anderen "
            "Auftragstypen (Default)")
        for name, chip in self.auto_chips.items():
            chip.setChecked(name in wf["auto_dokumente"])
        self.cb_re_ls.setChecked("Lieferschein" in wf["rechnung_auf"])
        self.cb_re_ln.setChecked("Leistungsnachweis" in wf["rechnung_auf"])
        self.cb_quittung.setChecked(wf["quittung_bei_zahlung"])
        self._kette_aktualisieren()

    def _kette_aktualisieren(self):
        teile = []
        autos = [n for n, c in self.auto_chips.items() if c.isChecked()]
        if autos:
            teile.append(" / ".join(autos) + " (automatisch)")
        if self.cb_re_ls.isChecked():
            teile.append("Lieferschein (Waren)")
        if self.cb_re_ln.isChecked():
            teile.append("Leistungsnachweis (Dienstleistungen)")
        if self.cb_re_ls.isChecked() or self.cb_re_ln.isChecked():
            teile.append("Rechnung")
        if self.cb_quittung.isChecked():
            teile.append("Quittung")
        self.lbl_kette.setText("  →  ".join(teile) or "(keine Schritte)")

    # ----------------------------------------------------------- Speichern
    def _speichern(self):
        from core.workflow import save_workflow
        key = self._edit_name
        if key is None:
            return
        wf = {"auto_dokumente": [n for n, c in self.auto_chips.items()
                                 if c.isChecked()],
              "rechnung_auf": ([t for t, cb in
                                (("Lieferschein", self.cb_re_ls),
                                 ("Leistungsnachweis", self.cb_re_ln))
                                if cb.isChecked()]),
              "quittung_bei_zahlung": self.cb_quittung.isChecked()}
        if not key:
            # '(Alle anderen)' = Default-Workflow überschreiben
            save_workflow("_default", wf)
        else:
            save_workflow(key, wf)
        self.refresh()
        try:
            self.app.statusBar().showMessage(
                f"Workflow für '{key or '(Alle anderen)'}' gespeichert.",
                5000)
        except Exception:
            pass

    def _art_reset(self):
        """Spezifischen Eintrag löschen -> Art fällt auf den Default
        zurück ('(Alle anderen)' stellt die Werkseinstellung wieder her)."""
        from core.workflow import workflow_entfernen
        if not self._edit_name:
            workflow_entfernen("_default")
        elif self._edit_name:
            workflow_entfernen(self._edit_name)
        self.refresh()
        self._editor_laden(self._edit_name)

    def _zuruecksetzen(self):
        from core.workflow import DEFAULT_WORKFLOWS, _roh_speichern
        _roh_speichern({})
        self.refresh()
        if self._edit_name is not None:
            self._editor_laden(self._edit_name)


# ===========================================================================
# Container-Tab
# ===========================================================================
class DokumenteTab(QWidget):
    """Vereinte Typenverwaltung mit Ribbon, ohne zweite Sidebar/Untertabs.

    Beide Registries bleiben erhalten, damit Bestandsdaten unverändert
    gelesen werden. Die umfangreichen Typeneditoren entstehen erst auf
    Anforderung; das reduziert zusätzlich die Startzeit.
    """
    def __init__(self, app, *, data_source=None):
        super().__init__()
        self.app = app
        self._source = data_source
        if data_source is not None:
            data_source.parent = self
            data_source.changed.connect(self._display_central)
        self.doktypen = None
        self.auftragstypen = None
        self.design = None
        self._design_dialog = None
        self._designer_vorlagen_dialog = None
        self._systemvorlagen_bearbeiten = False
        self._aktuell = None
        self.ribbon_buttons = {}  # Band liegt zentral in ui.ribbon.RibbonShell.

        v = QVBoxLayout(self)
        from ui.tabellen_seitenlayout import tabellen_seitenrand
        tabellen_seitenrand(v, oben=6, unten=8)
        v.setSpacing(8)
        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("Typen anzeigen:"))
        self.typ_filter = QComboBox()
        self.typ_filter.setProperty("glasSuchfeld", True)
        self.typ_filter.addItem("Alle Typen", "alle")
        self.typ_filter.addItem("Nur Dokumenttypen", "dokument")
        self.typ_filter.addItem("Nur Auftragsarten", "auftrag")
        self.typ_filter.addItem("Nur Verträge", "vertrag")
        self.typ_filter.currentIndexChanged.connect(self.refresh)
        filter_row.addWidget(self.typ_filter)
        filter_row.addWidget(QLabel("Kategorie:"))
        self.kat_filter = QComboBox()
        self.kat_filter.setProperty("glasSuchfeld", True)
        self.kat_filter.currentIndexChanged.connect(self.refresh)
        filter_row.addWidget(self.kat_filter)
        self.suche = QLineEdit()
        self.suche.setProperty("glasSuchfeld", True)
        self.suche.setPlaceholderText("Dokument-, Auftrags- und Vertragstypen durchsuchen …")
        self._suche_timer = QTimer(self)
        self._suche_timer.setSingleShot(True)
        self._suche_timer.setInterval(180)
        self._suche_timer.timeout.connect(self.refresh)
        self.suche.textChanged.connect(self._suche_geaendert)
        filter_row.addWidget(self.suche, 1)
        self.zaehler = QLabel()
        filter_row.addWidget(self.zaehler)
        v.addLayout(filter_row)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels([
            "Bezeichnung", "Art", "Kategorie", "PDF-Vorlage", "Status", "Folge/Workflow", ""])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.cellDoubleClicked.connect(lambda row, _col: self._oeffnen_zeile(row))
        self.table.itemSelectionChanged.connect(self._auswahl_aktualisieren)
        v.addWidget(self.table, 1)
        if self._source is not None:
            self.kat_filter.addItem('Alle Kategorien', '')
            self.kat_filter.setEnabled(False)
        self.refresh()

    @property
    def editor(self):
        return self._source.editor if self._source is not None else None

    @property
    def items(self):
        return self._source.items if self._source is not None else []

    def _active(self):
        return bool(self._source and self._source._active())

    def can_edit(self):
        return bool(self._source and self._source.can_write() and self._aktuell)

    def bind(self, client, session):
        if self._source is not None:
            self._source.bind(client, session)

    def clear_scope(self):
        if self._source is not None:
            self._source.clear_scope()
            for dialog in (self._design_dialog, getattr(self, '_ausgabetypen_dialog', None)):
                if dialog is not None:
                    dialog.close()
            self._aktuell = None
            self._display_central()

    def _display_central(self):
        from ui.server_design_binding import list_types
        list_types(self)

    def _panel(self, art):
        if self._source is not None:
            raise RuntimeError('Lokaler Typeneditor im Serverbetrieb nicht verfügbar.')
        if art == "dokument":
            if self.doktypen is None:
                self.doktypen = DokumenttypenPanel(self.app)
                self.doktypen.setParent(self)
                self.doktypen.hide()
            return self.doktypen
        if self.auftragstypen is None:
            self.auftragstypen = AuftragstypenPanel(self.app)
            self.auftragstypen.setParent(self)
            self.auftragstypen.hide()
        return self.auftragstypen

    def _suche_geaendert(self, *_):
        if self._source is not None:
            self._display_central()
            return
        # Bei dynamisch angelegten hunderten Dokument-/Auftragstypen
        # sollen nicht pro Tastendruck alle Konfigurationen und Qt-Zeilen
        # neu aufgebaut werden. Kleine Listen bleiben sofort interaktiv.
        if len(getattr(self, "_zeilen", ())) >= 120:
            self._suche_timer.start()
        else:
            self.refresh()

    def refresh(self, *_):
        self._suche_timer.stop()
        if self._source is not None:
            self._display_central()
            if not _ or isinstance(_[0], bool):
                self._source.refresh()
            return
        from core.typen_uebersicht import typenzeilen
        from core.beleg_kategorien import konfiguration, kategorie
        vorher = self._aktuell
        selection = self.kat_filter.currentData()
        from PySide6.QtCore import QSignalBlocker
        with QSignalBlocker(self.kat_filter):
            self.kat_filter.clear()
            self.kat_filter.addItem("Alle Kategorien", "")
            for text in konfiguration()["kategorien"]:
                self.kat_filter.addItem(text, text)
            ix = self.kat_filter.findData(selection)
            self.kat_filter.setCurrentIndex(max(0, ix))
        zeilen = typenzeilen(self.typ_filter.currentData() or "alle", self.suche.text())
        ausgew = self.kat_filter.currentData()
        if ausgew:
            zeilen = [e for e in zeilen if kategorie(e["name"], art=e["kategorie"]) == ausgew]
        self._zeilen = zeilen
        # Keine SelectionChanged-/Ribbon-Events fuer unvollstaendige
        # Zwischenstaende, keine teuren Qt-Repaints je Tabellenzelle.
        with QSignalBlocker(self.table):
            self.table.setUpdatesEnabled(False)
            try:
                self.table.clearSelection()
                self.table.setCurrentCell(-1, -1)
                self.table.setRowCount(len(zeilen))
                auswahl = -1
                for row, e in enumerate(zeilen):
                    name, art, cfg = e["name"], e.get("art", e["kategorie"]), e["cfg"]
                    self.table.setItem(row, 0, QTableWidgetItem(name))
                    self.table.setItem(row, 1, QTableWidgetItem(
                        {"dokument": "Dokument", "auftrag": "Auftrag", "vertrag": "Vertrag"}[art]))
                    self.table.setItem(row, 2, QTableWidgetItem(
                        kategorie(name, art=e["kategorie"])))
                    self.table.setItem(row, 3, QTableWidgetItem(
                        f"{cfg.get('pdf_engine', 'reportlab').title()} · "
                        f"{cfg.get('word_layout') or 'standard'}"))
                    aktiv = (cfg.get("aktiv", True) if art in ("dokument", "vertrag")
                             else not cfg.get("intern", False))
                    status = QTableWidgetItem("Aktiv" if aktiv else "Intern")
                    status.setForeground(QColor("#4caf7d" if aktiv else "#9ca3af"))
                    self.table.setItem(row, 4, status)
                    folge = (", ".join(cfg.get("folgetypen") or [])
                             if art == "dokument" else "Vertragsakte" if art == "vertrag" else
                             "Wiederkehrend" if cfg.get("wiederkehrend")
                             else "Workflow im Editor")
                    self.table.setItem(row, 5, QTableWidgetItem(folge))
                    self.table.setItem(row, 6, QTableWidgetItem("Bearbeiten"))
                    if vorher == (art, name):
                        auswahl = row
                if auswahl >= 0:
                    self.table.selectRow(auswahl)
            finally:
                self.table.setUpdatesEnabled(True)
        self.zaehler.setText(f"{len(zeilen)} Typen")
        self._auswahl_aktualisieren()

    def _auswahl_aktualisieren(self):
        row = self.table.currentRow()
        if row >= 0 and row < len(self._zeilen):
            e = self._zeilen[row]
            self._aktuell = (e.get("art", e["kategorie"]), e["name"])
        else:
            self._aktuell = None
        # Der gemeinsame Ribbon wertet 'dokumente.auswahl' aus; kein
        # zweiter Button-Satz im Tab, dessen Icons/Thema abweichen.
        shell = getattr(self.app, "tabs", None)
        if hasattr(shell, "zustand_aktualisieren"):
            shell.zustand_aktualisieren()

    def _oeffnen_zeile(self, row):
        if row < 0 or row >= len(self._zeilen):
            return
        e = self._zeilen[row]
        self._editor_oeffnen(e.get("art", e["kategorie"]), e["name"])
        self.refresh()

    def _bearbeiten_aktuell(self):
        if self._aktuell:
            self._editor_oeffnen(*self._aktuell)
            self.refresh()

    def _editor_oeffnen(self, art, name):
        if self._source is not None:
            selected = next((e for e in self._zeilen if e['name'] == name and e['art'] == art), None)
            if selected and self._source.can_write():
                self._source.assign(selected['central_code'])
            return
        if art == "vertrag":
            from ui.vertragstyp_dialog import VertragstypDialog
            VertragstypDialog(self.app, name, self).exec()
        else:
            self._panel(art)._editor_oeffnen(name)

    def _duplizieren_aktuell(self):
        if self._source is not None:
            return
        if not self._aktuell or self._aktuell[0] == "vertrag":
            return
        import copy
        art, name = self._aktuell
        neu, ok = QInputDialog.getText(self, "Typ duplizieren",
                                       "Name der Kopie:", text=name + " Kopie")
        neu = neu.strip()
        if not ok or not neu:
            return
        if art == "dokument":
            daten = load_doktypen()
            if neu in daten:
                QMessageBox.warning(self, "Duplizieren", "Dieser Dokumenttyp existiert bereits.")
                return
            cfg = copy.deepcopy(daten[name])
            cfg["system"] = False
            # Fortlaufende Nummern sind an den Dokumenttyp gebunden;
            # eine Kopie beginnt mit ihrer eigenen Sequenz.
            daten[neu] = cfg
            save_doktypen(daten)
        else:
            from core.auftragstypen import load_auftragstypen, save_auftragstypen
            daten = load_auftragstypen()
            cfg = copy.deepcopy(daten.get(name, {"pdf_titel": name}))
            if neu in daten:
                QMessageBox.warning(self, "Duplizieren", "Diese Auftragsart existiert bereits.")
                return
            cfg.update(system=False, pdf_titel=neu)
            daten[neu] = cfg
            settings = load_settings()
            arten = list(settings.get("auftragsarten") or list(daten))
            if neu not in arten:
                arten.append(neu)
            settings["auftragsarten"] = arten
            from core.storage import transaction
            with transaction():
                save_auftragstypen(daten)
                save_settings(settings)
        self.refresh()
        self._panel(art)._editor_oeffnen(neu)
        self.refresh()

    def _loeschen_aktuell(self):
        if self._source is not None:
            return
        if not self._aktuell or self._aktuell[0] == "vertrag":
            return
        art, name = self._aktuell
        panel = self._panel(art)
        panel._edit_name = name
        try:
            panel._loeschen()
        finally:
            panel._edit_name = None
        self.refresh()

    def _neu(self, art):
        if self._source is not None:
            return
        self._panel(art)._neu()
        self.refresh()

    def _systemvorlagen_umschalten(self):
        if self._source is not None:
            return
        if not self.app._aktion_erlaubt("dokumente.systembearbeitung"):
            return QMessageBox.warning(self, "Berechtigung fehlt",
                "Für das Bearbeiten von Systemvorlagen ist das Recht "
                "'Systemvorlagen bearbeiten' erforderlich.")
        self._systemvorlagen_bearbeiten = True
        if self._design_dialog is not None:
            self.design.set_system_bearbeitung(True)
        self._design_oeffnen()

    def _reportlab_designer_oeffnen(self):
        """Öffnet die gemeinsame Vorlagenverwaltung, KEIN Extrafenster."""
        self._design_oeffnen(engine='reportlab')

    def _ausgabetypen_oeffnen(self):
        from ui.ausgabetypen_dialog import AusgabetypenDialog
        dialog=getattr(self,'_ausgabetypen_dialog',None)
        if dialog is None:
            dialog=self._ausgabetypen_dialog=AusgabetypenDialog(self.app,parent=self,data_source=self._source)
        dialog.refresh()
        if self._source is not None:
            self._source.refresh()
            dialog.show()
            dialog.raise_()
        else:
            dialog.exec()

    def _design_oeffnen(self, engine=None):
        if self._design_dialog is None:
            from ui.sizing import fit_to_screen
            self._design_dialog = QDialog(self)
            self._design_dialog.setWindowTitle("Designvorlagen bearbeiten")
            self._design_dialog.setModal(self._source is None)
            lay = QVBoxLayout(self._design_dialog)
            self.design = DesignVorlagenPanel(self.app, data_source=self._source)
            self.design.set_system_bearbeitung(self._systemvorlagen_bearbeiten)
            lay.addWidget(self.design)
            fit_to_screen(self._design_dialog, 1480, 830, min_w=1150, min_h=620)
        if engine in ('word', 'reportlab'):
            ix = self.design.vorlagen_filter.findData(engine)
            if ix >= 0:
                self.design.vorlagen_filter.setCurrentIndex(ix)
        self.design._vorlagen_liste_aktualisieren()
        if self._source is not None:
            self._source.refresh()
            self._design_dialog.show()
            self._design_dialog.raise_()
        else:
            self._design_dialog.exec()

    def open_section(self, titel):
        """Kompatibilität: Navigation von alten Shortcuts/Links."""
        if titel == "Auftragstypen" or titel == "Workflows":
            self.typ_filter.setCurrentIndex(2)
        elif titel == "Design & Vorlagen":
            self._design_oeffnen()
        elif titel == "Dokumenttypen":
            self.typ_filter.setCurrentIndex(1)
        else:
            self.typ_filter.setCurrentIndex(0)
