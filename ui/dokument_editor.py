"""Eigenständiges Erstell-/Bearbeitungsfenster für Dokumente.

- Auftragsarten: Bestellung / Auftrag / Abonnement (Intervall nur bei Abo)
- EIN Empfänger-Block inkl. Telefon + Kunden-Auswahl-Dialog
- Positionen: Toolbar (+ − ▲ ▼ ⛶), Hinzufügen über eigenes Fenster
- Betragsaufschlüsselung Netto/MwSt/Gesamt
- Live-PDF-Vorschau (QtPdf, debounced) mit Text-Fallback
- Bon-Vorschau zeigt den Dokumenttyp auf dem Bon
- Zahlungsmethode ist Pflicht (auch bei Aufträgen)
- Aufträge erzeugen automatisch eine Bestellbestätigung; Versand von
  Rechnung UND Bestätigung in EINEM Dialog""" 
import os
import time
import uuid
from datetime import datetime
from copy import deepcopy

from PySide6.QtCore import Qt, QTimer, QSignalBlocker
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
                               QCheckBox, QGroupBox, QMessageBox, QSplitter,
                               QLayout, QWidget, QSizePolicy)

from core.storage import (load_kunden, save_belege, next_lieferscheinnr,
                          next_gutscheinnr, load_last_profile_name)
from core import kunden_scope
from ui.positionen_editor import PositionenEditor
from ui.positions_table import EditablePositionsTable
from ui.dokument_vorschau import DokumentVorschauMixin
from ui.dokument_designer_actions import DokumentDesignerMixin
from ui.dokument_word_actions import DokumentWordMixin
from ui.dokument_formular_mixin import FormularEditorMixin
from ui.dokument_belegdaten_mixin import BelegdatenEditorMixin
from ui.dokument_workflow_mixin import DokumentWorkflowMixin
from ui.dokument_ausgabe_mixin import DokumentAusgabeMixin
from ui.dokument_empfaenger_mixin import DokumentEmpfaengerMixin
from ui.dokument_editor_ui_parts import DokumentEditorUiMixin
from ui.dokument_auftragsvertrag_mixin import AuftragsvertragMixin
from core.doktypen import doktyp
from ui.sizing import wrap_in_scroll
from ui.document_editor_layout import form_tabs_qss


from ui.literal_tabs import LiteralTabWidget as QTabWidget


OHNE_ZAHLUNG = {"Lieferschein"}     # Bestellung RAUS -> Zahlung ist Pflicht


def lade_lokale_editor_optionen():
    """Lokale Formulareinstellungen erst beim tatsächlichen Öffnen laden."""
    from settings import load_settings, DEFAULT
    cfg = load_settings(include_secrets=False)
    return (list(cfg.get("zahlungsmethoden", DEFAULT["zahlungsmethoden"])),
            list(cfg.get("auftragsarten") or DEFAULT["auftragsarten"]),
            list(cfg.get("abo_intervalle", DEFAULT["abo_intervalle"])))


def _verlange_lokalen_editor(app, data_context):
    """Bis zum eigenen Fachport keinen lokalen Ablauf im Serverkontext zulassen."""
    from services.server_client import ServerSession
    if (data_context != "local" or hasattr(app, "_shared_ui")
            or isinstance(getattr(app, "session", None), ServerSession)):
        raise PermissionError("Der Dokumenteditor ist für diese zentrale Datenquelle noch nicht freigegeben.")


class DokumentEditor(DokumentVorschauMixin, DokumentDesignerMixin,
                     DokumentWordMixin, FormularEditorMixin, BelegdatenEditorMixin,
                     DokumentWorkflowMixin, DokumentAusgabeMixin,
                     DokumentEmpfaengerMixin, DokumentEditorUiMixin, AuftragsvertragMixin,
                     EditablePositionsTable, QDialog):
    def __init__(self, app, typ, bestellnr=None, rec=None, parent=None,
                 vorlage_record=None, rechnung_fuer=None, *, vertragsanlage=False,
                 vorgabe_auftragsart=None, reiseplanung_vorlage=None,
                 vertragsakte=None, vertragsprofil=None, vertrags_folge=None,
                 data_context="local", server_draft=None, server_confirmed=None, server_followup=None, server_invoice=None, server_contract=None, server_travel=None, server_creditor=None):
        if server_creditor is not None:
            from ui.server_creditor_invoice import CreditorContext
            if (data_context!="server" or typ!="Rechnung" or not isinstance(server_creditor,CreditorContext) or not server_creditor.valid_host(app)
                    or any(v is not None for v in (server_draft,server_confirmed,server_followup,server_invoice,server_contract,server_travel,bestellnr,rec,vorlage_record,rechnung_fuer,vorgabe_auftragsart,reiseplanung_vorlage,vertragsakte,vertragsprofil,vertrags_folge)) or vertragsanlage):
                raise PermissionError("Nicht freigegebener Eingangsrechnungsentwurf.")
            super().__init__(parent,Qt.Dialog)
            self.app=app;self._is_server_draft=True;self._is_server_invoice=True;self._is_server_creditor=True
            self._is_server_confirmed=not server_creditor.editable
            self._baue_server_entwurf(server_creditor)
            if not server_creditor.editable:
                self.gb_e.setEnabled(False);self.gb_p.setEnabled(False);self._invoice_tabs.setEnabled(False)
                self.btn_ok.hide();self._invoice_check_button.hide();self.btn_cancel.setText("Schließen")
            return
        if server_travel is not None:
            from ui.server_travel_draft import TravelContext,build
            if (data_context!='server' or typ!='Bestellung' or not isinstance(server_travel,TravelContext) or not server_travel.valid_host(app)
                    or any(v is not None for v in (server_draft,server_confirmed,server_followup,server_invoice,server_contract,bestellnr,rec,vorlage_record,rechnung_fuer,vorgabe_auftragsart,reiseplanung_vorlage,vertragsakte,vertragsprofil,vertrags_folge)) or vertragsanlage):
                raise PermissionError('Nicht freigegebener Reiseplanungsentwurf.')
            super().__init__(parent,Qt.Dialog)
            self.app=app;self._is_server_draft=True;self._is_server_travel=True
            build(self,server_travel);return
        if server_contract is not None:
            from ui.server_contract_draft import ContractContext,build
            if (data_context!="server" or typ!="Bestellung" or not isinstance(server_contract,ContractContext) or not server_contract.valid_host(app)
                    or any(v is not None for v in (server_draft,server_confirmed,server_followup,server_invoice,bestellnr,rec,vorlage_record,rechnung_fuer,vorgabe_auftragsart,reiseplanung_vorlage,vertragsakte,vertragsprofil,vertrags_folge)) or vertragsanlage):
                raise PermissionError("Nicht freigegebener zentraler Vertragsentwurf.")
            super().__init__(parent,Qt.Dialog)
            self.app=app;self._is_server_draft=True;self._is_server_contract=True
            build(self,server_contract);return
        if server_invoice is not None:
            from application.order_draft_data_source import ServerInvoiceEditorContext,ServerInvoiceReadContext
            if (server_draft is not None or server_confirmed is not None or server_followup is not None or data_context!="server"
                    or not isinstance(server_invoice,(ServerInvoiceEditorContext,ServerInvoiceReadContext))
                    or not server_invoice.valid_host(app) or typ!="Rechnung"
                    or any(v is not None for v in (bestellnr,rec,vorlage_record,rechnung_fuer,vorgabe_auftragsart,
                                                  reiseplanung_vorlage,vertragsakte,vertragsprofil,vertrags_folge)) or vertragsanlage):
                raise PermissionError("Nicht freigegebener eigenständiger Rechnungsentwurf.")
            super().__init__(parent,Qt.Dialog)
            self.app=app;self._is_server_draft=True;self._is_server_invoice=True
            self._is_server_confirmed=isinstance(server_invoice,ServerInvoiceReadContext)
            if self._is_server_confirmed:self._baue_server_eigenrechnung_lesen(server_invoice)
            else:self._baue_server_entwurf(server_invoice)
            return
        if server_followup is not None:
            from application.order_draft_data_source import ServerFollowupContext,FOLLOWUP_KINDS
            if (server_draft is not None or server_confirmed is not None or data_context!="server"
                or not isinstance(server_followup,ServerFollowupContext) or not server_followup.valid_host(app)
                or typ not in FOLLOWUP_KINDS or any(v is not None for v in (bestellnr,rec,vorlage_record,
                    rechnung_fuer,vorgabe_auftragsart,reiseplanung_vorlage,vertragsakte,vertragsprofil,vertrags_folge))
                or vertragsanlage):
                raise PermissionError("Nicht freigegebener zentraler Folgebelegkontext.")
            super().__init__(parent,Qt.Dialog)
            self.app=app;self._is_server_draft=True;self._is_server_confirmed=not server_followup.editable
            self._is_server_followup_create=server_followup.create;self._is_server_followup_edit=server_followup.edit
            self._baue_server_folgebeleg(server_followup)
            return
        if server_confirmed is not None:
            from application.order_draft_data_source import ServerConfirmedOrderContext
            if (server_draft is not None or data_context!="server" or not isinstance(server_confirmed,ServerConfirmedOrderContext)
                    or not server_confirmed.valid_host(app) or typ!="Bestellung"
                    or any(v is not None for v in (bestellnr,rec,vorlage_record,rechnung_fuer,vorgabe_auftragsart,
                                                  reiseplanung_vorlage,vertragsakte,vertragsprofil,vertrags_folge)) or vertragsanlage):
                raise PermissionError("Nicht freigegebener interner Auftragskontext.")
            super().__init__(parent,Qt.Dialog)
            self.app=app;self._is_server_draft=True;self._is_server_confirmed=True
            self._baue_server_bestaetigten_auftrag(server_confirmed)
            return
        if server_draft is not None:
            from application.order_draft_data_source import ServerDraftEditorContext
            if (data_context != "server" or not isinstance(server_draft,ServerDraftEditorContext)
                    or not server_draft.valid_host(app) or typ != "Bestellung"
                    or any(v is not None for v in (bestellnr,rec,vorlage_record,rechnung_fuer,vorgabe_auftragsart,
                                                  reiseplanung_vorlage,vertragsakte,vertragsprofil,vertrags_folge))
                    or vertragsanlage):
                raise PermissionError("Nicht freigegebener zentraler Dokumentkontext.")
            super().__init__(parent, Qt.Dialog)
            self.app = app
            self._is_server_draft = True
            self._baue_server_entwurf(server_draft)
            return
        _verlange_lokalen_editor(app, data_context)
        # Vertrag und regulärer Auftrag teilen sich dasselbe Formular.
        # Den nativen Rahmen vor exec() festlegen, nicht beim Klick
        # das von Windows bereits verwaltete modale Fenster neu erzeugen.
        vertragsfenster = typ == "Bestellung" and bool(vertragsanlage or vertragsakte)
        flags = (Qt.Window | Qt.WindowCloseButtonHint | Qt.WindowMinMaxButtonsHint
                 if vertragsfenster else Qt.Dialog)
        # Native Verträge nutzen ab ihrem ersten show/exec denselben HWND
        # ohne Owner; Wechsel in den Designer erhält das Fenster.
        super().__init__(None if vertragsfenster else parent, flags)
        if vertragsfenster:
            self.setWindowModality(Qt.ApplicationModal)
        self.app = app
        self._vertrags_folge = vertrags_folge
        self.created_contract_id = None
        self.created_reisevertrag = None
        self._reiseplanung_vorlage = dict(reiseplanung_vorlage or {})
        self._offene_vertragsakte = vertragsakte if (vertragsakte and vertragsprofil and
            (vertragsakte.get("entwurf") or {}).get("werte") and not
            vertragsakte["entwurf"].get("nachtrag")) else None
        self._vorgegebenes_vertragsprofil = dict(vertragsprofil or {}) if self._offene_vertragsakte else None
        self._vertragsmodus = self._reisevertragsmodus = self._contract_dirty = False
        self._vertragsanlage = ((vertragsanlage or self._offene_vertragsakte) and typ == "Bestellung" and rec is None
                                and not (bestellnr or vorlage_record or rechnung_fuer)
                                and self._vertragsanlage_erlaubt())
        self._perf = getattr(app, "_perf_log", None)
        self._perf_enabled = bool(getattr(self._perf, "enabled", False))
        self._perf_started = time.perf_counter() if self._perf_enabled else None
        self._perf_last = self._perf_started
        self.typ = rec.get("typ") if rec else typ
        # Auch Aufträge bauen die Ausgabeauswahl vor den Formular-Tabs auf.
        # Die Konfiguration muss deshalb vor _ausgabe_combo_art existieren.
        self.cfg = doktyp(self.typ)
        self.bestellnr = (rec.get("bestellnr") if rec else bestellnr)
        self.rec = rec
        from ui.designer_host_security import capture_editor_context
        capture_editor_context(self, rec)
        self._reportlab_dokument_spec = (rec or {}).get('reportlab_dokument_spec')
        self._reportlab_dokument_session = None
        self._reportlab_dokument_revision = 0
        self._reportlab_dokument_quellvorlage = (rec or {}).get('reportlab_dokument_quellvorlage')
        self._reportlab_dokument_letzter_bind = None
        # Native Python-ReportLab-Belege haben keine Designer-JSON-Vorlage.
        # Niemals eine Nachbauvorlage als Original ausgeben.
        self._reportlab_original_session = None
        self._reportlab_original_revision = 0
        self._reportlab_original_pdf = (rec or {}).get('reportlab_original_pdf')
        # Vorlage (z. B. Angebot -> Bestellung): Empfänger/Positionen/
        # Bemerkung werden übernommen; die Zuordnung landet im Record.
        self.vorlage_record = vorlage_record
        # Mutterdokument einer Rechnung (Lieferschein/Leistungsnachweis)
        self.rechnung_fuer = rechnung_fuer or (rec or {}).get("rechnung_fuer") or ""
        if self.rechnung_fuer and not self.bestellnr:
            mutter = next((r for r in app.belege_records
                           if r.get("rechnungsnummer") == self.rechnung_fuer),
                          None)
            self.bestellnr = (mutter or {}).get("bestellnr") or None
        # Zuordnung Angebot -> Bestellung: das ANGEBOT erhält den
        # Verweis auf die angenommene Bestellung ('bestellung_fuer' —
        # das Angebot wird der Bestellung zugeordnet, nicht umgekehrt).
        self._angebot_fuer = ""
        if vorlage_record and vorlage_record.get("typ") == "Angebot":
            self._angebot_fuer = vorlage_record.get("rechnungsnummer", "")
        self.created_record = None
        self.items = []
        self._anzahlungen = deepcopy((rec or {}).get("anzahlungen") or [])
        # Einmal bestätigte OCR-Kostenarten auch nach Entfernen eines
        # Anhangs neu berechnen, damit keine alten Kosten stehen bleiben.
        self._ocr_gesteuerte_kategorien = set()
        self._tmp_preview_pdf = None
        self._word_pfad = None        # aktuell überwachte Word-Datei
        self._word_titel = None       # in Word geänderter Dokumenttitel
        self._word_bilder = []        # in Word eingefügte Bilder
        # Pro-Beleg Footer-Override (aus Word adoptiert oder aus einem
        # bestehenden Beleg) — hat Vorrang vor dem globalen Text aus den
        # Einstellungen.
        self._word_footer_override = (
            (rec or {}).get("global_footer_override") or None)
        titel_typ = ("Auftrag" if self.typ == "Bestellung" else self.typ)
        self.setWindowTitle(f"{titel_typ} "
                            + ("bearbeiten" if rec else "erstellen")
                            + (f" – Auftrag {self.bestellnr}"
                               if self.bestellnr else ""))
        from ui.document_editor_layout import setup_editor_window
        setup_editor_window(self, contract_window=vertragsfenster,
                            parent_screen=parent.screen() if vertragsfenster and parent is not None else None)
        self.setModal(True)
        glas_quelle = getattr(app, "fensterglas", None)
        if glas_quelle is not None:
            from ui.fensterglas import erstelle_dialogglas
            self._dokument_glas = erstelle_dialogglas(self, glas_quelle)
        if self.rechnung_fuer:
            self.setWindowTitle(self.windowTitle()
                                + f" – zu {self.rechnung_fuer}")

        outer = QVBoxLayout(self)
        # Kein automatisches Hochsetzen der Dialog-Mindestgroesse auf die
        # komplette Formularhoehe. Die Tabs haben eigene Scrollbereiche;
        # andernfalls kann Qt den Footer auf kleinen Displays abschneiden.
        outer.setSizeConstraint(QLayout.SetNoConstraint)
        outer.setContentsMargins(8, 0, 8, 8)
        outer.setSpacing(6)
        splitter = QSplitter(Qt.Horizontal)
        splitter.setOpaqueResize(True)
        splitter.setChildrenCollapsible(False)
        splitter.splitterMoved.connect(self._vorschau_teiler_verschoben)
        self._layout_splitter = splitter
        from PySide6.QtCore import QSettings
        prefs = QSettings("FelxiSuite", "Dokumenteditor")
        # Alte QSplitter-States konnten eine fast unsichtbare Formularspalte
        # speichern. Nur manuell gewählte, gültige Anteile wiederherstellen.
        try:
            anteil = float(prefs.value("preview_fraction_v3", 0))
        except (ValueError, TypeError):
            anteil = 0
        self._preview_fraction = anteil if .26 <= anteil <= .58 else None
        def save_splitter(_):
            if self._preview_fraction is not None and not getattr(self, "_embedded_designer", False):
                prefs.setValue("preview_fraction_v3", self._preview_fraction)
        self.finished.connect(save_splitter)
        # Der Formularinhalt scrollt innerhalb der Tabs. Auch bei geringer
        # Displayhoehe darf er die darunterliegende Aktionszeile nie
        # aus dem sichtbaren Fenster verdraengen.
        splitter.setMinimumHeight(0)
        outer.addWidget(splitter, 1)
        left_host = QWidget()
        left_host.setObjectName("glasDokumentFormular")
        left_host.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        left_host.setMinimumWidth(300)
        left_col = QVBoxLayout(left_host)      # Scrollbereich + Button-Leiste
        left_col.setContentsMargins(0, 0, 8, 0)
        left_col.setSpacing(6)
        form_host = QWidget()
        left = QVBoxLayout(form_host)          # das eigentliche Formular
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(10)
        form_scroll = wrap_in_scroll(form_host)
        self.form_scroll = form_scroll   # Referenz für Tests/Blickfang
        left_col.addWidget(form_scroll, 1)
        splitter.addWidget(left_host)

        self._perf_phase("Grundgeruest und Layout")
        zahlungsarten, auftragsarten, abo_intervalle = lade_lokale_editor_optionen()
        gesperrt = self._baue_kopf_empfaenger(
            left, rec, auftragsarten, abo_intervalle)

        self._baue_standardbereiche(left, zahlungsarten)

        self._typ_wechsel_ui()      # Gutschein/Rabatt-Felder je nach Typ
        # Früher lagen alle Gruppen in einem langen Scrollformular.
        # Jetzt werden sie anhand der im Dokumente-Tab konfigurierten
        # Tab- und Feldstruktur angeordnet. Die vorhandenen Widgets bleiben
        # erhalten, sodass die bisherige Geschäftslogik unverändert arbeitet.
        left_col.removeWidget(form_scroll)
        form_scroll.hide()
        form_scroll.deleteLater()
        self.form_tabs = QTabWidget()
        self.form_tabs.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.form_tabs.setMinimumHeight(0)
        self.form_tabs.setDocumentMode(True)
        self.form_tabs.setUsesScrollButtons(True)
        self.form_tabs.setElideMode(Qt.ElideNone)
        self.form_tabs.tabBar().setExpanding(False)
        self.form_tabs.tabBar().setDrawBase(False)
        self.form_tabs.setStyleSheet(form_tabs_qss())
        self._formular_pages = []
        self._formular_widgets = {}
        from ui.anhaenge_editor import AnlagenEditor
        self.anhaenge_editor = AnlagenEditor(
            (rec or self._offene_vertragsakte or {}).get("anhaenge", []), self,
            on_change=lambda: self._anhaenge_geaendert() if getattr(self, "_init_done", False) else None,
            ocr_enabled=bool(self._aktive_formular_cfg().get("ocr_anhaenge", False)),
            on_ocr_amount=self._ocr_betrag_uebernommen)
        self._formular_aufbauen()
        self._perf_phase("Formularaufbau und Anlagen")
        left_col.insertWidget(0, self.form_tabs, 1)

        self._baue_vorschau_und_aktionen(outer, splitter, rec, titel_typ)
        if self._vertragsanlage:
            self._vertragsanlage_aufbauen()

        # ---------------- Live-Vorschau an Eingaben koppeln ----------
        for w in (self.e_nummer, self.e_betreff, self.e_email, self.e_telefon):
            w.textChanged.connect(self._update_preview)
        self.t_adresse.textChanged.connect(self._update_preview)
        self.e_zahlungsziel.textChanged.connect(self._update_preview)
        self.name_combo.editTextChanged.connect(self._update_preview)
        self.name_combo.lineEdit().textEdited.connect(self._kunden_namen_laden)
        self.e_nummer.textChanged.connect(self._kaeuferreferenz_aktualisieren)
        self.e_kundennr.textChanged.connect(self._kaeuferreferenz_aktualisieren)
        self.e_kundennr.editingFinished.connect(self._referenz_kunde_laden)

        # ---------------- Daten laden ----------------
        if rec:
            self._load_record(rec)
        elif self.bestellnr:
            self._load_von_bestellung()
        elif vorlage_record:
            self._vorlage_uebernehmen(vorlage_record)
            if not (self._zahlung() or {}).get("methoden"):
                # Angebote tragen keine Zahlungsmethode -> Bar vorbelegen,
                # damit die Bestellung direkt speicherbar ist.
                self.method_checks["Bar"].setChecked(True)
        else:
            self.method_checks["Bar"].setChecked(True)
        self._kunden_stamm_basis = self._empfaenger() if self._empfaenger_quelle == "kunden" else None
        if gesperrt:
            for w in (self.name_combo, self.t_adresse, self.e_email,
                      self.e_telefon):
                w.setEnabled(False)
        self._referenz_kunde_laden()
        self._init_done = True
        self._bon_only_ui_aktualisieren()
        # Erst das Fenster aufbauen und anzeigen: kostspielige Word/PDF-
        # Vorschauen erst im nächsten Eventloop-Durchlauf anstoßen.
        # Ein erster Textstatus bleibt sofort sichtbar.
        QTimer.singleShot(0, self._render)
        # ---------------- Dirty-Tracking (ungespeicherte Änderungen) ---
        self._dirty = False
        self._verbinde_dirty_signals()
        if self._vertragsanlage:
            from ui.dokument_auftragsvertrag_mixin import VERTRAG, DIENSTLEISTUNGSVERTRAG
            if self._offene_vertragsakte:
                vorgabe_auftragsart = self._offene_vertragsakte.get("typ", DIENSTLEISTUNGSVERTRAG)
                self.auftragsart.setEnabled(False)
                self._vertragsart.setEnabled(False)
            index = self._vertragsart.findData(self._vertragsart_code(vorgabe_auftragsart)) if vorgabe_auftragsart else -1
            if vorgabe_auftragsart == VERTRAG or index >= 0:
                if index >= 0:
                    self._vertragsart.setCurrentIndex(index)
                self.auftragsart.setCurrentText(VERTRAG)
            elif vorgabe_auftragsart:
                self.auftragsart.setCurrentText(vorgabe_auftragsart)
            if self.auftragsart.currentText() == VERTRAG and not self._vertragsmodus:
                self._vertragsart_gewechselt()
            self._dirty = False
        self._perf_phase("Daten und Signale")
        # Den ersten Eventloop-Zyklus nach show/exec messen; dies ist
        # ausdrücklich NICHT die PDF-Renderdauer oder die Bildausgabe.
        if self._perf_enabled:
            QTimer.singleShot(0, self._perf_fenster_eventloop)

    def _perf_phase(self, label):
        if not getattr(self, "_perf_enabled", False):
            return
        now = time.perf_counter()
        self._perf.record("Dokumentdialog - " + label,
                          (now - self._perf_last) * 1000)
        self._perf_last = now

    def _perf_fenster_eventloop(self):
        if self._perf_enabled:
            self._perf_phase("bis erster Dialog Eventloop")
            self._perf.record("Dokumentdialog - Konstruktor bis Eventloop gesamt",
                              (time.perf_counter() - self._perf_started) * 1000)
            self._perf.flush("Neues Dokument Dialogaufbau")

    def _aktives_unternehmen(self):
        top = getattr(self.app, "tabs", None)
        pick = getattr(top, "company_pick", None)
        if pick is not None and pick.currentText().strip():
            return pick.currentText().strip()
        return load_last_profile_name() or ""

    def _sichtbare_kunden(self):
        aktive_firma = self._aktives_unternehmen()
        return [k for k in load_kunden()
                if kunden_scope.sichtbar(k, "aktuell", aktive_firma, "aktiv", "alle", "alle")]

    def _kunden_namen_laden(self, *_):
        """Namen bei der ersten Eingabe nachladen, ohne Editorstart-I/O.

        Aktuell eingegebene Zeichen nicht verwerfen; QCompleter benutzt
        dasselbe Modell und wird dadurch automatisch aktualisiert.
        """
        if self._kunden_namen_geladen or self._empfaenger_quelle not in ("kunden","lieferanten"):
            return
        self._kunden_namen_geladen = True
        eingabe = self.name_combo.currentText()
        from PySide6.QtCore import QSignalBlocker
        with QSignalBlocker(self.name_combo):
            quelle=self._sichtbare_lieferanten() if self._empfaenger_quelle=="lieferanten" else self._sichtbare_kunden()
            self.name_combo.addItems([k.get("name", "") for k in quelle if k.get("name")])
            self.name_combo.setEditText(eingabe)

    # ------------------------------------------------ Konfigurierbare Formulare
    def _dokument_import_oeffnen(self):
        """Import aus dem Erstellungsfenster starten, ohne Rekursion.

        Der importierte Beleg wird in demselben vollwertigen Editor
        bearbeitet und erst nach der Bestätigung gespeichert.
        """
        from PySide6.QtWidgets import QFileDialog
        datei, _ = QFileDialog.getOpenFileName(
            self, "Dokument importieren", "",
            "Dokumente (*.xml *.pdf *.docx *.png *.jpg *.jpeg *.tif *.tiff)")
        if not datei:
            return
        from ui.dokument_import import DokumentImportDialog
        dialog = DokumentImportDialog(self.app, datei, self)
        if dialog.exec() == QDialog.Accepted:
            self.accept()


    def _ls_ln_aufteilen_dialog(self, best):
        """Lieferschein/Leistungsnachweis aus einem Auftrag anlegen: die
        Positionen werden nach ihrer Art getrennt (Ware -> Lieferschein,
        Dienstleistung -> Leistungsnachweis); der Dialog zeigt die
        Aufteilung VOR dem Erstellen. Rückgabe: Liste der erzeugten
        Records (leer = abgebrochen)."""
        from core.workflow import aufteilen_nach_art
        teile = aufteilen_nach_art(best.get("items") or [])
        if not teile:
            QMessageBox.information(
                self, "Aushang",
                "Der Auftrag hat keine Positionen zum Aushängen.")
            return []
        dlg = QDialog(self)
        dlg.setWindowTitle("Lieferschein / Leistungsnachweis anlegen")
        v = QVBoxLayout(dlg)
        v.addWidget(QLabel(
            "Die Positionen werden nach ihrer Art getrennt:\n"))
        checks = []
        cfgs = {"Lieferschein": ("Ware aushängen (Lieferschein)"),
                "Leistungsnachweis": ("Dienstleistungen quittieren "
                                      "(Leistungsnachweis)")}
        for typ, pos in teile.items():
            gb = QGroupBox(f"{typ} — {len(pos)} Position(en)")
            gv = QVBoxLayout(gb)
            for it in pos[:8]:
                gv.addWidget(QLabel(
                    f"• {it.get('name') or it.get('beschreibung', '')} "
                    f"({it.get('menge', 1):g}×)"))
            if len(pos) > 8:
                gv.addWidget(QLabel(f"… und {len(pos) - 8} weitere"))
            cb = QCheckBox(cfgs.get(typ, typ))
            cb.setChecked(True)
            gv.addWidget(cb)
            checks.append((typ, cb))
            v.addWidget(gb)
        br = QHBoxLayout()
        b_no = QPushButton("Abbrechen")
        b_no.setProperty("class", "secondary")
        b_no.clicked.connect(dlg.reject)
        b_ok = QPushButton("Anlegen")
        b_ok.clicked.connect(dlg.accept)
        br.addWidget(b_no)
        br.addStretch()
        br.addWidget(b_ok)
        v.addLayout(br)
        if dlg.exec() != QDialog.Accepted:
            return []
        nummer_mutter = best.get("rechnungsnummer", "")
        bestellnr = best.get("bestellnr") or nummer_mutter
        erstellte = []
        for typ, cb in checks:
            if not cb.isChecked():
                continue
            nummer = (next_lieferscheinnr() if typ == "Lieferschein"
                      else self.app._make_belegnr(typ))
            rec = {"id": uuid.uuid4().hex, "rechnungsnummer": nummer,
                   "typ": typ,
                   "firma_snapshot": best.get("firma_snapshot", {}),
                   "empfaenger": dict(best.get("empfaenger") or {}),
                   "items": [dict(it) for it in teile[typ]],
                   "footer_notes": "", "bemerkung": "", "freitext": "",
                   "datum": datetime.now().strftime("%d.%m.%Y"),
                   "uhrzeit": datetime.now().strftime("%H:%M:%S"),
                   "faellig": None,
                   "gesamtbetrag": 0.0, "bezahlter_betrag": 0.0,
                   "status": "ausgestellt", "mahnstufe": 0,
                   "mahnungen": [], "pdf_pfad": None, "zahlung": None,
                   "bestellnr": bestellnr}
            self.app.belege_records.append(rec)
            erstellte.append(rec)
            self.app.bestellung_log(
                bestellnr,
                f"{typ} {nummer} aus Auftrag angelegt "
                f"({len(teile[typ])} Position(en))")
        if erstellte:
            save_belege(self.app.belege_records)
        return erstellte

    def _rechnung_auf_mutter(self, mutter):
        """Rechnung auf ein Mutterdokument (Lieferschein/Leistungs-
        nachweis) ausstellen: Doppelrechnung wird verhindert, die
        Rechnung erhält 'rechnung_fuer' (und die bestellnr der Kette)."""
        nr = mutter.get("rechnungsnummer", "")
        vorhanden = [r for r in self.app.belege_records
                     if r.get("rechnung_fuer") == nr
                     and r.get("typ") == "Rechnung"
                     and r.get("status") != "storniert"]
        if vorhanden:
            QMessageBox.information(
                self, "Rechnung",
                f"Für {nr} existiert bereits die Rechnung "
                f"{vorhanden[0].get('rechnungsnummer', '')}.")
            return None
        dlg = DokumentEditor(self.app, "Rechnung",
                             rechnung_fuer=nr, parent=self)
        dlg.exec()
        return dlg.created_record

    def _vorlage_uebernehmen(self, vorlage):
        """Vorlage-Dokument (z. B. Angebot für eine Bestellung) übernehmen:
        Empfänger, Positionen (inkl. 'art' je Position) und Bemerkung."""
        empf = dict(vorlage.get("empfaenger") or {})
        if empf.get("name"):
            self.name_combo.setCurrentText(empf.get("name", ""))
        self.t_adresse.setPlainText("\n".join(
            empf.get("adresse_zeilen") or []))
        self.e_email.setText(empf.get("email", "") or "")
        self.e_telefon.setText(empf.get("telefon", "") or "")
        if empf.get("quelle") == "unternehmen" and empf.get("objekt_id"):
            self.e_kundennr.setText(empf["objekt_id"])
        elif empf.get("kundennr"):
            self.e_kundennr.setText(empf["kundennr"])
        self._empfaenger_auswahl_id = str(empf.get("objekt_id") or "")
        self.items = [dict(it) for it in vorlage.get("items") or []]
        bem = str(vorlage.get("bemerkung", "") or "")
        if bem:
            self.t_bemerkung.setPlainText(bem)

    def _verbinde_dirty_signals(self):
        """Alle Benutzereingaben markieren den Dialog als geändert;
        wird erst NACH dem initialen Laden verbunden, damit das Befüllen
        selbst nicht als Änderung zählt."""
        for w in (self.name_combo, self.e_kundennr, self.e_email,
                  self.e_telefon, self.e_nummer, self.e_betreff, self.e_zahlungsziel,
                  self.e_rabatt_wert, self.e_skonto_prozent,
                  self.e_skonto_tage, self.e_freitext):
            try:
                w.textChanged.connect(self._mark_dirty)
                continue
            except AttributeError:
                pass
            try:
                w.editTextChanged.connect(self._mark_dirty)
            except AttributeError:
                pass
        for w in (self.t_adresse, self.t_bemerkung, self.e_summe):
            w.textChanged.connect(self._mark_dirty)
        for cb in list(self.method_checks.values()) + [self.cb_skonto,
                self.cb_rabatt]:
            cb.toggled.connect(self._mark_dirty)
        self.zahlungs_konto.currentIndexChanged.connect(self._mark_dirty)
        self.zahlungs_girocode.toggled.connect(self._mark_dirty)
        if getattr(self, 'ausgabe', None) is not None:
            self.ausgabe.currentTextChanged.connect(self._mark_dirty)
        try:
            self.rabatt_einheit.currentTextChanged.connect(self._mark_dirty)
        except AttributeError:
            pass
        try:
            self.typ_combo.currentTextChanged.connect(self._mark_dirty)
            self.auftragsart.currentTextChanged.connect(self._mark_dirty)
            self.abo_intervall.currentTextChanged.connect(
                self._abo_vorschau)
            self.e_abo_tag.valueChanged.connect(self._abo_vorschau)
        except AttributeError:
            pass

    def _abo_vorschau(self, *_):
        """Auftragsfeld-Änderungen: dirty markieren + Live-Vorschau."""
        self._mark_dirty()
        if getattr(self, "_init_done", False):
            self._update_preview()

    def _mark_dirty(self, *_):
        if getattr(self, "_init_done", False):
            self._dirty = True

    def exec(self):
        # A local event loop preserves the existing synchronous caller result
        # but does not impose QDialog.exec's forced application modality.
        # The normal form starts modal; native Designer promotion releases it.
        from PySide6.QtCore import QEventLoop
        loop = QEventLoop(self)
        result = [QDialog.Rejected]
        finished = [False]
        def completed(code):
            result[0] = code
            finished[0] = True
            loop.quit()
        self.finished.connect(completed)
        try:
            self.setResult(QDialog.Rejected)
            self.show()
            if not finished[0]:
                loop.exec()
            return result[0]
        finally:
            self.finished.disconnect(completed)
            loop.deleteLater()

    def _entwurf_speichern_beim_abbrechen(self):
        """Kein Workflow, kein Lagerabzug, kein Druck, keine Signierung.

        Auch unvollständige Eingaben werden gesichert. Ein bereits
        ausgestellter Beleg wird beim Abbrechen niemals überschrieben.
        """
        from ui.designer_host_security import validate_editor_write
        if not validate_editor_write(self, draft=True):
            return False
        try:
            nummer = self.e_nummer.text().strip() or self._neue_nummer()
            from core.entwurfsablage import entwurfsnummer
            nummer = entwurfsnummer(nummer)
            record = self._build_record(self.typ, nummer, self._zahlung(),
                                         status_override='entwurf')
            record.update(entwurf=True, status='entwurf',
                          entwurf_erstellt=datetime.now().isoformat(timespec='seconds'))
            if self.typ == 'Bestellung':
                record['bestellnr'] = nummer
                record['auftragsart'] = (self.auftragsart.currentText()
                                        if self.auftragsart else 'Bestellung')
                if getattr(self, 'leistung_art', None) is not None:
                    record['inhalt_art'] = self.leistung_art.currentText()
            if getattr(self, 'anhaenge_editor', None) is not None:
                from services.dokument_anhaenge import persistieren
                record['anhaenge'] = persistieren(
                    self.anhaenge_editor.eintraege(), uuid.uuid4().hex)
            from core.entwurfsablage import entwurf_einfuegen
            vorher = list(self.app.belege_records)
            neue_liste, record = entwurf_einfuegen(
                vorher, record, original=self.rec)
            try:
                self.app.belege_records[:] = neue_liste
                save_belege(self.app.belege_records)
            except Exception:
                self.app.belege_records[:] = vorher
                raise
            self.created_record = record
            self.app.refresh_belege_view()
            self._dirty = False
            return True
        except Exception as exc:
            QMessageBox.warning(self, 'Entwurf nicht gespeichert',
                                f'Der Entwurf konnte nicht gespeichert werden:\n{exc}')
            return False

    def _abbrechen_abfragen(self):
        planung = getattr(self, "_reiseplanungseditor", None)
        if planung and planung._dirty:
            return QMessageBox.question(self, "Ungespeicherte Planungsdetails",
                                        "Ungespeicherte Planungsänderungen verwerfen?",
                                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes
        workspace = getattr(self, "_native_designer_workspace", None)
        original = bool(getattr(self, "_embedded_original_designer", False))
        if workspace is not None and not (workspace.commit_pending() if original else workspace._commit()):
            return False
        native_dirty = bool(workspace is not None and (workspace.dirty if original else workspace.model.dirty))
        if not native_dirty and (self._reisevertragsmodus or
                (self._vertragsmodus and not self._contract_dirty)):
            return True
        if not native_dirty and not getattr(self, '_dirty', False):
            return True
        dlg = QMessageBox(self)
        dlg.setWindowTitle('Ungespeicherte Änderungen')
        dlg.setIcon(QMessageBox.Question)
        dlg.setText('Die Änderungen sind noch nicht gespeichert.')
        dlg.setInformativeText('Möchten Sie die Änderungen speichern?' if self.rec else 'Möchten Sie den aktuellen Stand als Entwurf sichern?')
        speichern = dlg.addButton('Speichern' if self.rec else 'Als Entwurf speichern', QMessageBox.AcceptRole)
        verwerfen = dlg.addButton('Verwerfen', QMessageBox.DestructiveRole)
        dlg.addButton('Weiter bearbeiten', QMessageBox.RejectRole)
        dlg.setDefaultButton(speichern)
        dlg.exec()
        if dlg.clickedButton() is speichern:
            if native_dirty:
                try:
                    if original:
                        if not workspace.speichern():
                            return False
                    else:
                        workspace.model.save()
                    if self._vertragsmodus:
                        if not self._vertragseditor_pruefen(vorschau=False):
                            return False
                    else:
                        self._reportlab_dokument_pruefen()
                except Exception as exc:
                    QMessageBox.warning(self, "Dokumenteditor", str(exc))
                    return False
            if self.rec:
                self._speichern_geschuetzt()
                return False  # Speicherworkflow schließt selbst bei Erfolg.
            if self._vertragsmodus:
                from ui.designer_host_security import validate_editor_write
                return validate_editor_write(self, draft=True) and self._vertragsentwurf_speichern()
            return self._entwurf_speichern_beim_abbrechen()
        return dlg.clickedButton() is verwerfen

    def accept(self):
        if getattr(self,"_is_server_travel",False):
            from ui.server_travel_draft import accept
            return accept(self)
        if getattr(self,"_is_server_contract",False):
            from ui.server_contract_draft import accept
            return accept(self)
        if getattr(self,"_is_server_followup_create",False) or getattr(self,"_is_server_followup_edit",False):
            context=self._server_draft_context
            if context is None or not context.valid_host(self.app):self.force_close_server_draft();return
            kind=self.typ_combo.currentData()
            if kind not in context.options:return
            try:
                details=self._server_followup_values(kind)
                values={"kind":kind,"details":details}
                if kind=="Rechnung" and hasattr(self,"_server_deposits"):
                    from core.invoice_draft_deposits import normalize
                    values["deposit_proposals"]=normalize(self._server_deposits.rows())
            except ValueError as exc:self.error.setText(str(exc));return
            self.data=values;QDialog.accept(self);return
        if getattr(self,"_is_server_confirmed",False):
            self.reject();return
        if getattr(self,"_is_server_draft",False) and not self._server_entwurf_uebernehmen():
            return
        super().accept()

    def reject(self):
        """Abbrechen bietet Entwurf, Verwerfen und Weiterbearbeiten an."""
        if getattr(self,"_is_server_draft",False):
            QDialog.reject(self)
            return
        if not self._abbrechen_abfragen():
            return
        if self._vertragsmodus and self.created_contract_id:
            self.accept()
            return
        self._docx_prev_gen += 1
        super().reject()

    def closeEvent(self, event):
        """Fenster-X und Abbrechen folgen derselben Entwurfsentscheidung."""
        QDialog.closeEvent(self, event)
        if event.isAccepted() and not getattr(self,"_is_server_draft",False):
            self._vorschau_bei_dialogende_stoppen(self.result())

    # ------------------------------------------------- Blickfang-Hinweis
    def centralWidget(self):
        """Die native volle Designer-Chrome ist für DWM die Arbeitsfläche."""
        return getattr(self, "_native_designer_workspace", None)

    def _ist_topbar_drag_flaeche(self, gx, gy):
        workspace = self.centralWidget()
        if workspace is None or not workspace.topbar.isVisible():
            return False
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QAbstractButton, QComboBox, QLineEdit
        top = workspace.topbar
        pos = top.mapFromGlobal(QPoint(gx, gy))
        if not top.rect().contains(pos):
            return False
        child = top.childAt(pos)
        while child is not None and child is not top:
            if isinstance(child, (QAbstractButton, QComboBox, QLineEdit)):
                return "client"
            child = child.parentWidget()
        return True

    def _vollbild_umschalten(self):
        glas = getattr(self, "_native_designer_glass", None)
        if glas is not None and glas.arbeitsflaeche_verfuegbar():
            if glas.arbeitsflaeche_umschalten():
                return
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def paintEvent(self, event):
        super().paintEvent(event)
        native = getattr(self, "_native_designer_glass", None)
        if (native is not None and (native.aktiv or native.modus == 'macos')
                and self.isWindow()):
            from PySide6.QtGui import QPainter
            kopf = native.transparenter_kopf()
            if not kopf.isEmpty():
                with QPainter(self) as p:
                    p.setCompositionMode(QPainter.CompositionMode_Source)
                    native.arbeitsflaeche_malen(p)
                    p.fillRect(kopf, native.kopf_toenung())
                    native.max_hover_zeichnen(p, kopf)
                    native.arbeitsflaechen_rand_malen(p)
                return
        glas = getattr(self, "_dokument_glas", None)
        if glas is not None and glas.aktiv and self.isWindow():
            from PySide6.QtGui import QPainter
            with QPainter(self) as pinsel:
                glas.grund_zeichnen(pinsel, event.rect())

    def showEvent(self, event):
        super().showEvent(event)
        if getattr(self,"_is_server_draft",False):
            return
        # Nach dem Aufbau hat Qt die echten Groessen der eingebetteten
        # Formular-Tabs ermittelt. Auf kleinen Bildschirmen kontrollieren wir
        # erst dann die Begrenzung auf die verfuegbare Arbeitsflaeche.
        from ui.document_editor_layout import fit_editor_window_after_show
        if not getattr(self, "_embedded_native_designer", False):
            QTimer.singleShot(0, self, lambda: fit_editor_window_after_show(self)
                              if not getattr(self, "_embedded_native_designer", False) else None)
        self._pdf_vorschau_palette()

    def _pdf_vorschau_palette(self):
        view = getattr(self, "pdf_view", None)
        if view is not None and view.objectName() == "documentPdfPreview":
            # QtPdf uses the Dark role for the space around the page.
            palette = view.palette()
            grund = palette.color(QPalette.Window)
            glas = getattr(self, "_dokument_glas", None)
            durchsichtig = bool(glas and glas.aktiv and self.isWindow())
            if durchsichtig:
                grund.setAlpha(0)
            palette.setColor(QPalette.Dark, grund)
            if view.palette() != palette:
                view.setPalette(palette)
            viewport = view.viewport()
            viewport.setAutoFillBackground(not durchsichtig)
            if durchsichtig:
                viewport.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
            viewport.update()

    def _vorschau_seitenabstand(self, seiten):
        self.pdf_view.setPageSpacing(8 if seiten > 1 else 0)

    def _vorschau_teiler_verschoben(self, *_):
        if getattr(self, "_preview_fitting", False) or getattr(self, "_embedded_designer", False):
            return
        links, rechts = self._layout_splitter.sizes()
        if min(links, rechts) > 0:
            self._preview_splitter_manual = True
            self._preview_fraction = max(.26, min(.58, rechts / (links + rechts)))
            from ui.document_editor_layout import fit_editor_preview
            fit_editor_preview(self)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self,"_is_server_draft",False):
            return
        from ui.document_editor_layout import fit_editor_preview
        fit_editor_preview(self)

    def _pruefe_blickfang(self):
        """Fällt der Speichern-Button unter den Bildschirmrand (z. B. sehr
        kleines Fenster/Display), ihn kurz blinken lassen und einen Hinweis
        in der Vorschau-Spalte einblenden."""
        try:
            from PySide6.QtCore import QPoint, QRect
            sichtbar = self.rect().contains(QRect(self.btn_ok.mapTo(self, QPoint()),
                                                   self.btn_ok.size()))
        except Exception:
            return
        if sichtbar:
            self.lbl_blickfang.hide()
            return
        self.lbl_blickfang.setText("Speichern außerhalb des Fensters · Eingabetaste nutzen")
        self.lbl_blickfang.setToolTip("Fenster vergrößern oder Eingabetaste zum Speichern drücken.")
        self.lbl_blickfang.show()
        self._blink_zaehler = 0

        def _blink():
            self._blink_zaehler += 1
            self.btn_ok.setVisible((self._blink_zaehler // 2) % 2 == 0
                                   or self._blink_zaehler >= 12)
            if self._blink_zaehler < 12:
                QTimer.singleShot(450, _blink)
            else:
                self.btn_ok.setVisible(True)
        _blink()

    def keyPressEvent(self, event):
        # EINGABE im Dialog = Speichern (falls der Button mal unerreichbar ist)
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self._speichern()
            return
        super().keyPressEvent(event)

    # ------------------------------------------------------ Nummern
    def _neue_nummer(self):
        if self.rec and not self.cfg.get("bearbeiten_storno_pflicht", False):
            return self.rec.get("rechnungsnummer", "")
        kreis = self.cfg.get("nummernkreis", "zeitstempel")
        if kreis == "lieferschein":
            return next_lieferscheinnr()
        if kreis == "gutschein":
            return next_gutscheinnr()
        if kreis == "fortlaufend":
            from core.storage import next_fortlaufend
            return next_fortlaufend(
                self.cfg.get("prefix") or "X", self.typ)
        return self.app._make_belegnr(self.typ)

    def _rechnung_richtung_geaendert(self, *_):
        """Show debtor/creditor choice only for Rechnungen, never for orders."""
        visible = self.typ == "Rechnung" and not getattr(self, '_import_modus', False)
        self.rechnung_richtung.setVisible(visible)
        self.rechnung_richtung_label.setVisible(visible)
        incoming = self._rechnung_ist_eingang()
        self._anzahlungen_ui()
        if self.typ=="Rechnung":
            if incoming:
                if not hasattr(self,"_kreditor_ausgang_bon"):
                    self._kreditor_ausgang_bon={k:self.cfg.get(k) for k in ("bon_only","bon_druck")}
                self.cfg={**self.cfg,"bon_only":False,"bon_druck":False}
            elif hasattr(self,"_kreditor_ausgang_bon"):
                self.cfg={**self.cfg,**self._kreditor_ausgang_bon};del self._kreditor_ausgang_bon
        elif hasattr(self,"_kreditor_ausgang_bon"):
            del self._kreditor_ausgang_bon
        if hasattr(self,"gb_z"):
            self.gb_z.setVisible(not incoming and self.cfg.get("zahlung")!="keine")
        if getattr(self,"_init_done",False) and self.rec is None and self.typ=="Rechnung":
            richtung="eingang" if incoming else "ausgang"
            alt=getattr(self,"_rechnung_layout_richtung","ausgang")
            if alt!=richtung:
                # Preserve independent unsaved designer revisions; never render
                # an edited debtor layout as a creditor form or lose it on switch.
                layouts=getattr(self,"_rechnung_layouts",{})
                namen=("_reportlab_dokument_spec","_reportlab_dokument_quellvorlage","_reportlab_dokument_letzter_bind","_reportlab_original_pdf")
                layouts[alt]={name:getattr(self,name,None) for name in namen}
                for name in namen:setattr(self,name,layouts.get(richtung,{}).get(name))
                self._rechnung_layouts=layouts
            self._rechnung_layout_richtung=richtung
        self.rechnung_originalnr.setVisible(incoming and visible)
        self.rechnung_originalnr_label.setVisible(incoming and visible)
        for label,field in getattr(self,"_kreditor_felder",[]):
            label.setVisible(incoming and visible);field.setVisible(incoming and visible)
        if incoming and visible and self.rec is None and not self.rechnung_eingangsdatum.text():
            from datetime import date
            with QSignalBlocker(self.rechnung_eingangsdatum):self.rechnung_eingangsdatum.setText(date.today().strftime("%d.%m.%Y"))
        if hasattr(self,"e_kundennr"):
            self._empfaenger_quelle_aktualisieren(wechsel=bool(getattr(self,"_init_done",False) and self.rec is None))
        if getattr(self, "gb_e", None) is not None:
            self.gb_e.setTitle("Lieferant (Eingangsrechnung)" if incoming else "Empfänger")
        if getattr(self, "_init_done", False):
            if getattr(self, 'btn_ok', None) is not None and self.rec is None:
                if self.typ=="Rechnung":self.setWindowTitle("Eingangsrechnung erfassen" if incoming else "Rechnung erstellen")
                self.btn_ok.setText('Eingangsrechnung erfassen' if incoming else
                                    f'{self.typ} erstellen')
            self._kaeuferreferenz_aktualisieren()
            if getattr(self,"pdf_preview_host",None) is not None:self._bon_only_ui_aktualisieren()
            elif getattr(self,"b_reportlab_dokument",None) is not None:self._word_button_aktualisieren()
            self._update_preview()

    # ------------------------------------------------- Dokumenttypwechsel
    def _typ_wechsel_ui(self):
        """Felder je nach Typ ein-/ausblenden: Beim Gutschein entfällt die
        Positionstabelle zugunsten des Summenfelds; der Rabatt-Block ist
        nur bei Typen mit rabatt_erlaubt sichtbar. Sichtbare Standardbereiche
        bestimmt ausschließlich die Formularkonfiguration; die historische
        editor_felder-Liste wird nicht mehr verwendet."""
        cfg = getattr(self, "cfg", None) or {}

        def _zeigt(feld):
            return True

        ist_gs = (self.typ == "Gutschein")
        zeigt_pos = _zeigt("positionen")
        self.gb_p.setVisible(not ist_gs and zeigt_pos)
        self.gb_s.setVisible(ist_gs)
        # Freitext ist nur noch eine normale Position, keine eigene Gruppe.
        self.gb_t.hide()
        rabatt_ok = (bool(cfg.get("rabatt_erlaubt")) and not ist_gs
                     and zeigt_pos)
        self.btn_rabatt.setVisible(rabatt_ok)
        self._anzahlungen_ui()
        if not rabatt_ok and self.cb_rabatt.isChecked():
            self.cb_rabatt.setChecked(False)
            self._rabatt_items_entfernen()
            self._render()
        # Fachliche Sichtbarkeit; Tab-Zuordnung erfolgt in _formular_aufbauen.
        self.gb_z.setVisible(_zeigt("zahlung")
                             and cfg.get("zahlung") != "keine")
        self.gb_b.setVisible(_zeigt("bemerkung"))

    # ------------------------------------------------------ Freitext
    def _add_freitext(self):
        """Freitext-Position anhängen (reiner Text, kein Betrag)."""
        self.items.append({"name": "", "beschreibung": "", "leerzeile": True,
                           "menge": 1, "preis": 0.0, "mwst": 0.0,
                           "aus_lager": False})
        self._pos_refresh()
        self.table.selectRow(len(self.items) - 1)
        zelle = self.table.item(len(self.items) - 1, 1)
        if zelle is not None:
            self.table.editItem(zelle)

    def _freitext_sync(self, *_):
        """Alte Signal-Anbindung: neues UI pflegt Text direkt in der Tabelle."""
        return


    def _typ_geaendert(self, neuer_typ):
        """Dokumenttyp im Editor gewechselt: Konfiguration, Nummer
        (anderer Präfix/Nummernkreis), Zahlungsziel und Zahlungsblock
        an den neuen Typ anpassen."""
        neuer_typ = (neuer_typ or "").strip()
        if not neuer_typ or neuer_typ == self.typ:
            return
        from core.doktypen import doktyp
        self.typ = neuer_typ
        self.cfg = doktyp(neuer_typ)
        self._rechnung_richtung_geaendert()
        self.e_nummer.setText(self._neue_nummer())
        ziel = self.cfg.get("faellig_tage")
        self.e_zahlungsziel.setText(str(ziel if ziel is not None else 14))
        self.e_zahlungsziel.setEnabled(ziel is not None)
        self.gb_z.setVisible(self.cfg.get("zahlung") != "keine")
        if self.typ == "Gutschein":
            gesamt = round(sum(i["menge"] * i["preis"]
                               for i in self.items if i["preis"] > 0), 2)
            self.e_summe.setText(f"{gesamt:.2f}".replace(".", ","))
            self._summe_geaendert()
        self._typ_wechsel_ui()
        self._formular_aufbauen()
        self._referenz_kunde_laden()
        self.gb_sk.setVisible(neuer_typ == "Rechnung")
        self.gb_k.setTitle(self._kopfgruppen_titel(neuer_typ))
        self.setWindowTitle(f"{neuer_typ} erstellen"
                            + (f" – Auftrag {self.bestellnr}"
                               if self.bestellnr else ""))
        self.btn_ok.setText(f"{neuer_typ} erstellen")
        self._rechnung_richtung_geaendert()
        self._zahlungsdetails_aktualisieren()
        self.btn_import.setVisible(self.rec is None and neuer_typ != "Bestellung"
                                   and not getattr(self, "_import_modus", False))
        # 'In Word öffnen' folgt der Engine des neuen Typs
        self._word_button_aktualisieren()
        self._bon_only_ui_aktualisieren()
        self._update_preview()
    # ------------------------------------------------------ Laden
    def _load_record(self, rec):
        if self.rec is rec and self.e_zahlungsziel.isEnabled():
            from datetime import datetime
            datum,faellig=rec.get("datum"),rec.get("faellig")
            def parsed(value):
                for fmt in ("%d.%m.%Y","%Y-%m-%d"):
                    try:return datetime.strptime(str(value),fmt)
                    except (ValueError,TypeError):pass
                return None
            start,ende=parsed(datum),parsed(faellig)
            if start is not None and ende is not None:
                self.e_zahlungsziel.setText(str((ende-start).days))
            if not (rec.get("entwurf") or rec.get("status")=="entwurf"
                    or (self.typ!="Rechnung" and self.cfg.get("bearbeiten_storno_pflicht"))):
                if start is None or ende is None:
                    self.e_zahlungsziel.clear()
                self.e_zahlungsziel.setReadOnly(True)
                self.e_zahlungsziel.setToolTip("Die Fälligkeit dieses ausgestellten Belegs bleibt erhalten.")
        if self.typ == 'Rechnung':
            with QSignalBlocker(self.rechnung_richtung):
                self.rechnung_richtung.setCurrentIndex(max(0, self.rechnung_richtung.findData(
                    rec.get('beleg_richtung') or 'ausgang')))
            self.rechnung_originalnr.setText(str(rec.get('originalbelegnummer') or ''))
            if self._rechnung_ist_eingang():
                self.rechnung_originaldatum.setText(rec.get("originalbelegdatum") or "")
                self.rechnung_eingangsdatum.setText(rec.get("eingangsdatum") or "")
                self.rechnung_faelligdatum.setText(rec.get("original_faellig") or rec.get("faellig") or "")
                if not (rec.get("entwurf") or rec.get("status")=="entwurf"):self.rechnung_faelligdatum.setEnabled(False)
                self.rechnung_kostenkategorie.setText(str(rec.get("kostenkategorie") or ""))
                self.rechnung_zahlungsreferenz.setText(str(rec.get("zahlungsreferenz") or ""))
            with QSignalBlocker(self.rechnungsangaben):
                self.rechnungsangaben.laden(rec)
            self._rechnung_richtung_geaendert()
        self._formular_laden(rec.get("formular_werte") or {},
                             rec.get("formular_datensaetze") or {})
        empf = rec.get("empfaenger") or {}
        self.name_combo.setEditText(empf.get("name", ""))
        if self._rechnung_ist_eingang() and empf.get("quelle")!="lieferanten":
            # Older versions recorded customer references in the creditor form.
            # Never reinterpret a legacy customer number as a supplier number.
            self.e_kundennr.clear()
        else:
            self.e_kundennr.setText(empf.get("objekt_id", "") if empf.get("quelle") == "unternehmen" else empf.get("lieferantennr") or empf.get("kundennr", ""))
        self.t_adresse.setPlainText("\n".join(
            empf.get("adresse_zeilen", [])))
        self.e_email.setText(empf.get("email", ""))
        self.e_telefon.setText(empf.get("telefon", ""))
        self._empfaenger_auswahl_id = str(empf.get("objekt_id") or "")
        if self._rechnung_ist_eingang() and empf.get("quelle")=="lieferanten":self._lieferant_auswahl={**empf,"lieferantennr":empf.get("lieferantennr") or empf.get("kundennr") or ""}
        self.items = [dict(it) for it in rec.get("items", [])]
        if rec.get("freitext") and not any(i.get("text") == "Freitext" for i in self.items):
            self.items.append({"name": "", "text": "Freitext",
                               "beschreibung": str(rec["freitext"]),
                               "menge": 1, "preis": 0.0, "mwst": 0.0,
                               "aus_lager": False})
        # Art des Auftrags (Produkt/Dienstleistung/gemischt) laden
        if getattr(self, "leistung_art", None) is not None \
                and rec.get("inhalt_art"):
            idx = self.leistung_art.findText(rec["inhalt_art"])
            if idx >= 0:
                self.leistung_art.setCurrentIndex(idx)
        if self.typ == "Gutschein":
            self.e_summe.setText(
                f"{sum(i['menge'] * i['preis'] for i in self.items):.2f}"
                .replace(".", ","))
        self.e_betreff.setText(str(rec.get('betreff') or ''))
        self.t_bemerkung.setPlainText(rec.get("bemerkung", ""))
        # Freitextzeile wiederherstellen (erste Text-Position ohne Betrag)
        self.e_freitext.setPlainText(next(
            (i.get("beschreibung", "") for i in self.items
             if i.get("text") == "Freitext"), ""))
        # PDF-Optionen kommen aus der Dokumenttypen-Verwaltung (keine
        # pro-Dokument-Checkboxen mehr im Editor).
        z = rec.get("zahlung") or {}
        for m, cb in self.method_checks.items():
            cb.setChecked(m in z.get("methoden", []))
        if hasattr(self,"zahlungs_paypal_email"):
            self.zahlungs_paypal_email.setText(z.get("paypal_email") or "")
            self.zahlungs_paypal_link.setText(z.get("paypal_link") or "")
            self.zahlungs_paypal_qr.setChecked(bool(z.get("paypal_qr_anzeigen")))
        if "girocode_anzeigen" in z:
            self.zahlungs_girocode.setChecked(bool(z["girocode_anzeigen"]))
        self._zahlungsdetails_konten_laden()
        self._zahlungsdetails_aktualisieren()
        sk = rec.get("skonto") or {}
        self.cb_skonto.setChecked(bool(sk.get("prozent")))
        if sk.get("prozent"):
            self.e_skonto_prozent.setText(f"{sk['prozent']:g}")
        if sk.get("tage"):
            self.e_skonto_tage.setText(str(sk["tage"]))
        if self.auftragsart is not None:
            self.auftragsart.setCurrentText(
                rec.get("auftragsart", "Bestellung"))
            abo = rec.get("abo") or {}
            if abo:
                self.abo_intervall.setCurrentText(
                    abo.get("intervall", "monatlich"))
                self.e_abo_ende.setText(abo.get("ende") or "")
                try:
                    self.e_abo_tag.setValue(int(abo.get("abrechnung_tag") or 0))
                except (ValueError, TypeError):
                    self.e_abo_tag.setValue(0)
        # Rabatt dauerhaft wiederherstellen (gespeicherte Konfiguration;
        # Fallback: aus vorhandener Rabatt-Position ableiten)
        r = rec.get("rabatt")
        if r is None:
            r = self._rabatt_aus_items(rec.get("items", []))
        with QSignalBlocker(self.cb_rabatt), \
                QSignalBlocker(self.e_rabatt_wert), \
                QSignalBlocker(self.rabatt_einheit):
            self.cb_rabatt.setChecked(bool(r and r.get("aktiv")))
            self.e_rabatt_wert.setText(
                f"{(r or {}).get('wert', 0) or 0:g}"
                if r and r.get("aktiv") else "")
            if r and r.get("einheit"):
                idx = self.rabatt_einheit.findText(r["einheit"])
                self.rabatt_einheit.setCurrentIndex(max(idx, 0))


    def _bestellung_rec(self):
        return next((r for r in self.app.belege_records
                     if r.get("typ") == "Bestellung"
                     and r.get("rechnungsnummer") == self.bestellnr), None)

    def _load_von_bestellung(self):
        best = self._bestellung_rec()
        quelle = best or next(
            (r for r in reversed(self.app.belege_records)
             if r.get("bestellnr") == self.bestellnr), None)
        if not quelle:
            return
        empf = quelle.get("empfaenger") or {}
        self.name_combo.setEditText(empf.get("name", ""))
        self.e_kundennr.setText(
            empf.get("objekt_id", "") if empf.get("quelle") == "unternehmen"
            else empf.get("kundennr", ""))
        self.t_adresse.setPlainText("\n".join(
            empf.get("adresse_zeilen", [])))
        self.e_email.setText(empf.get("email", ""))
        self.e_telefon.setText(empf.get("telefon", ""))
        self._empfaenger_auswahl_id = str(empf.get("objekt_id") or "")
        self.items = [dict(it) for it in quelle.get("items", [])]
        self.method_checks["Überweisung"].setChecked(True)


    # ------------------------------------------------------ Kunde


    # ------------------------------------------------------ Positionen
    def _positions_editor(self):
        original = deepcopy(self._anzahlungen)
        show_payments = self._anzahlungen_passend() or bool(original)
        dlg = PositionenEditor(self.items, self, anzahlungen=original if show_payments else None,
                               anzahlungen_darf=self._anzahlungen_editierbar)
        if dlg.exec() == QDialog.Accepted:
            if original != self._anzahlungen:
                return QMessageBox.warning(self, "Positionen", "Anzahlungen wurden zwischenzeitlich geändert.")
            rows = dlg.anzahlungen
            if rows is not None and rows != original and not self._anzahlungen_editierbar():
                return QMessageBox.warning(self, "Positionen", "Anzahlungen sind nicht mehr bearbeitbar.")
            vorher = list(self.items)
            self.items = dlg.items
            self._rabatt_positionen_geaendert(vorher)
            if rows is not None and rows != original:
                self._anzahlungen_uebernehmen(rows)
            else:
                if vorher != self.items:
                    self._mark_dirty()
                self._render()

    # Mixin-Anbindung (ui.positions_table): nach Zell-/Toolbar-Änderungen
    # neu rendern; Rabatt-Dialog einarbeiten.
    def _pos_refresh(self):
        """Änderungen aus jeder Positionszelle unverändert rendern."""
        self._mark_dirty()
        self._render()



    # ------------------------------------------------------ Vorschau

    # ------------------------------------------------------ Vorschau
    # ReportLab-/Word-Editoraktionen liegen in den jeweiligen Mixins.



    # ------------------------------------------------------ Speichern


    def cfg_fuer(self, typ):
        """Doktyp-Konfiguration eines (Auto-)Typs (für zaehlt_betrag)."""
        from core.doktypen import doktyp
        return doktyp(typ)
