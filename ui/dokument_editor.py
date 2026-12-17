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
from core.doktypen import doktyp
from ui.sizing import wrap_in_scroll
from settings import load_settings
_s = load_settings(include_secrets=False)

from ui.document_editor_layout import form_tabs_qss


from ui.literal_tabs import LiteralTabWidget as QTabWidget


ZAHLUNGSMETHODEN = _s.get("zahlungsmethoden", ["Bar", "PayPal", "Überweisung", "SEPA-Lastschrift", "Andere"])
OHNE_ZAHLUNG = {"Lieferschein"}     # Bestellung RAUS -> Zahlung ist Pflicht


AUFTRAGSARTEN = _s.get("auftragsarten") or ["Bestellung", "Auftrag",
                                            "Abonnement"]
ABO_INTERVALLE = _s.get("abo_intervalle", ["monatlich", "quartalsweise", "halbjährlich", "jährlich"])


class DokumentEditor(DokumentVorschauMixin, DokumentDesignerMixin,
                     DokumentWordMixin, FormularEditorMixin, BelegdatenEditorMixin,
                     DokumentWorkflowMixin, DokumentAusgabeMixin,
                     DokumentEmpfaengerMixin, DokumentEditorUiMixin,
                     EditablePositionsTable, QDialog):
    def __init__(self, app, typ, bestellnr=None, rec=None, parent=None,
                 vorlage_record=None, rechnung_fuer=None):
        super().__init__(parent)
        self.app = app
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
        self._reportlab_dokument_spec = (rec or {}).get('reportlab_dokument_spec')
        self._reportlab_dokument_session = None
        self._reportlab_dokument_revision = 0
        self._reportlab_dokument_quellvorlage = None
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
        setup_editor_window(self)
        self.setModal(True)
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
        self.finished.connect(lambda _: prefs.setValue("splitter", splitter.saveState()))
        def restore_splitter():
            state = prefs.value("splitter")
            if state and splitter.restoreState(state): self._preview_splitter_manual = True
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, restore_splitter)
        # Der Formularinhalt scrollt innerhalb der Tabs. Auch bei geringer
        # Displayhoehe darf er die darunterliegende Aktionszeile nie
        # aus dem sichtbaren Fenster verdraengen.
        splitter.setMinimumHeight(0)
        outer.addWidget(splitter, 1)
        left_host = QWidget()
        left_host.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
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
        gesperrt = self._baue_kopf_empfaenger(
            left, rec, AUFTRAGSARTEN, ABO_INTERVALLE)

        self._baue_standardbereiche(left, ZAHLUNGSMETHODEN)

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
            (rec or {}).get("anhaenge", []), self,
            on_change=lambda: self._anhaenge_geaendert() if getattr(self, "_init_done", False) else None,
            ocr_enabled=bool(self._aktive_formular_cfg().get("ocr_anhaenge", False)),
            on_ocr_amount=self._ocr_betrag_uebernommen)
        self._formular_aufbauen()
        self._perf_phase("Formularaufbau und Anlagen")
        left_col.insertWidget(0, self.form_tabs, 1)

        self._baue_vorschau_und_aktionen(outer, splitter, rec, titel_typ)

        # ---------------- Live-Vorschau an Eingaben koppeln ----------
        for w in (self.e_nummer, self.e_betreff, self.e_email, self.e_telefon):
            w.textChanged.connect(self._update_preview)
        self.t_adresse.textChanged.connect(self._update_preview)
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
        if self._kunden_namen_geladen or self._empfaenger_quelle != "kunden":
            return
        self._kunden_namen_geladen = True
        eingabe = self.name_combo.currentText()
        from PySide6.QtCore import QSignalBlocker
        with QSignalBlocker(self.name_combo):
            self.name_combo.addItems([k.get("name", "") for k in self._sichtbare_kunden()
                                      if k.get("name")])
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
        from ui.browser_shell import browser_exec
        embedded = browser_exec(self)
        if embedded is not None:
            return embedded
        result = super().exec()
        if getattr(self, '_designer_detached', False):
            # QDialog.exec restores its former modality on return. Reset it
            # afterwards as well, otherwise the main application stays blocked.
            with QSignalBlocker(self):
                self.hide()
                self.setModal(False)
                self.setWindowModality(Qt.NonModal)
                self.show()
        return result


    def _entwurf_speichern_beim_abbrechen(self):
        """Kein Workflow, kein Lagerabzug, kein Druck, keine Signierung.

        Auch unvollständige Eingaben werden gesichert. Ein bereits
        ausgestellter Beleg wird beim Abbrechen niemals überschrieben.
        """
        try:
            nummer = self.e_nummer.text().strip() or self._neue_nummer()
            nummer = nummer if nummer.endswith('-ENTWURF') else nummer + '-ENTWURF'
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
        if not getattr(self, '_dirty', False):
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
            if self.rec:
                self._speichern_geschuetzt()
                return False  # Speicherworkflow schließt selbst bei Erfolg.
            return self._entwurf_speichern_beim_abbrechen()
        return dlg.clickedButton() is verwerfen

    def reject(self):
        """Abbrechen bietet Entwurf, Verwerfen und Weiterbearbeiten an."""
        if not self._abbrechen_abfragen():
            return
        self._docx_prev_gen += 1
        super().reject()

    def closeEvent(self, event):
        """Fenster-X und Abbrechen folgen derselben Entwurfsentscheidung."""
        QDialog.closeEvent(self, event)
        if event.isAccepted():
            self._vorschau_bei_dialogende_stoppen(self.result())

    # ------------------------------------------------- Blickfang-Hinweis
    def showEvent(self, event):
        super().showEvent(event)
        # Nach dem Aufbau hat Qt die echten Groessen der eingebetteten
        # Formular-Tabs ermittelt. Auf kleinen Bildschirmen kontrollieren wir
        # erst dann die Begrenzung auf die verfuegbare Arbeitsflaeche.
        from ui.document_editor_layout import fit_editor_window_after_show
        QTimer.singleShot(0, lambda: fit_editor_window_after_show(self))
        view = getattr(self, "pdf_view", None)
        if view is not None and view.objectName() == "documentPdfPreview":
            # QtPdf uses the Dark role for the space around the page.
            palette = view.palette()
            palette.setColor(QPalette.Dark, palette.color(QPalette.Window))
            view.setPalette(palette)

    def _vorschau_seitenabstand(self, seiten):
        self.pdf_view.setPageSpacing(8 if seiten > 1 else 0)

    def _vorschau_teiler_verschoben(self, *_):
        self._preview_splitter_manual = True

    def resizeEvent(self, event):
        super().resizeEvent(event)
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
        self.lbl_blickfang.setText(
            "Hinweis: Der Speichern-Button liegt außerhalb des sichtbaren "
            "Bereichs. Fenster vergrößern oder Taste EINGABE drücken "
            "(= Speichern).")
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
        incoming = visible and self.rechnung_richtung.currentData() == "eingang"
        self.rechnung_originalnr.setVisible(incoming)
        self.rechnung_originalnr_label.setVisible(incoming)
        if getattr(self, "gb_e", None) is not None:
            self.gb_e.setTitle("Lieferant (Eingangsrechnung)" if incoming else "Empfänger")
        if getattr(self, "_init_done", False):
            if getattr(self, 'btn_ok', None) is not None and self.rec is None:
                self.btn_ok.setText('Eingangsrechnung erfassen' if incoming else
                                    f'{self.typ} erstellen')
            self._kaeuferreferenz_aktualisieren()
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
        self.gb_k.setTitle(neuer_typ
                           + (f" (Auftrag {self.bestellnr})"
                              if self.bestellnr else ""))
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
        if self.typ == 'Rechnung':
            with QSignalBlocker(self.rechnung_richtung):
                self.rechnung_richtung.setCurrentIndex(max(0, self.rechnung_richtung.findData(
                    rec.get('beleg_richtung') or 'ausgang')))
            self.rechnung_originalnr.setText(str(rec.get('originalbelegnummer') or ''))
            with QSignalBlocker(self.rechnungsangaben):
                self.rechnungsangaben.laden(rec)
            self._rechnung_richtung_geaendert()
        self._formular_laden(rec.get("formular_werte") or {},
                             rec.get("formular_datensaetze") or {})
        empf = rec.get("empfaenger") or {}
        self.name_combo.setEditText(empf.get("name", ""))
        self.e_kundennr.setText(
            empf.get("objekt_id", "") if empf.get("quelle") == "unternehmen"
            else empf.get("kundennr", ""))
        self.t_adresse.setPlainText("\n".join(
            empf.get("adresse_zeilen", [])))
        self.e_email.setText(empf.get("email", ""))
        self.e_telefon.setText(empf.get("telefon", ""))
        self._empfaenger_auswahl_id = str(empf.get("objekt_id") or "")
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
        dlg = PositionenEditor(self.items, self)
        if dlg.exec() == QDialog.Accepted:
            vorher = list(self.items)
            self.items = dlg.items
            self._rabatt_positionen_geaendert(vorher)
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
