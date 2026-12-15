"""Reine Qt-Oberflächenbausteine des Dokumenteditors.

Die Komponenten erhalten ausschliesslich den bereits initialisierten Editor.
Fachlogik (Speichern, Nummern, Rendern, Zahlungen) bleibt in den
zugehörigen Mixins. Alle Widget-Attribute und Signals bleiben identisch.
"""
from PySide6.QtCore import Qt, QMargins, QTimer, QSignalBlocker
from PySide6.QtGui import QFont, QStandardItemModel
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea,
    QSizePolicy, QTableWidget, QVBoxLayout, QWidget,
)

from settings import load_settings
from core.auftragstypen import wiederkehrend as _art_wiederkehrend
from core.doktypen import erstellbare_typen

from core.girocode import girocode_aktiv
from ui.positionen_toolbar import positionen_werkzeug


class _KundennrEdit(QLineEdit):
    """Kundennr-Feld: EINGABE startet die Kundensuche und wird NICHT an
    den Standard-Button des Dialogs (z.B. 'Auftrag erstellen')
    weitergereicht – wie das Namensfeld (editable ComboBox)."""
    def __init__(self, suchen, parent=None):
        super().__init__(parent)
        self._suchen = suchen

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self._suchen()
            event.accept()
            return
        super().keyPressEvent(event)


class DokumentEditorUiMixin:
    """Separate Oberfläche für Standardfelder, Aktionen und Vorschau."""

    def _baue_kopf_empfaenger(self, left, rec, auftragsarten, abo_intervalle):
        # ---------------- Kopf ----------------
        # Typ direkt in der Gruppenüberschrift (kein separates Typ-Feld)
        # Fixe Gruppenüberschrift: bei Dokumenten 'Dokument', bei
        # Bestellungen/Aufträgen 'Auftrag' – wechselt NICHT mit der
        # Auftragsart.
        gb_titel = "Auftrag" if self.typ == "Bestellung" else "Dokument"
        self.gb_k = QGroupBox(gb_titel
                              + (f" (Auftrag {self.bestellnr})"
                                 if self.bestellnr else ""))
        gb_k = self.gb_k
        fk = QFormLayout(gb_k)
        fk.setHorizontalSpacing(12)

        # ----- Auftragsart (nur bei 'Neuer Auftrag') -----
        self.ausgabe = None
        if self.typ == "Bestellung":
            self.auftragsart = QComboBox()
            # Liste bei jedem Öffnen neu lesen: im Dokumenten-Tab
            # angelegte Auftragsarten sind sofort auswählbar.
            from core.auftragstypen import load_auftragstypen
            konfig_arten = list(load_auftragstypen())
            arten = list(dict.fromkeys(
                (load_settings(include_secrets=False).get("auftragsarten") or auftragsarten)
                + konfig_arten))
            self.auftragsart.addItems([a for a in arten
                                      if a not in ("Reiseplanung", "Reiseauftrag")])
            fk.addRow("Auftragsart:", self.auftragsart)

            # ----- Ausgabe: digital oder Brief (umschlagoptimiert) -----
            # Digital (Standard): PDF/E-Mail — Brief: druckoptimiertes
            # Layout mit Adressfeld je Umschlag (DIN lang/C6-5/C5/C4/
            # ohne Fenster); steuert den Nach-Erstellung-Dialog.
            # Vorbelegung aus der Auftragsart (Dokumente-Tab), sonst
            # global.
            self.ausgabe = self._ausgabe_combo_art()
            self.ausgabe_label = QLabel("Ausgabe:")
            fk.addRow(self.ausgabe_label, self.ausgabe)

            # Art des Auftrags: Product/Dienstleistung/gemischt — steuert
            # den Workflow-Aushang (Lieferschein für Waren,
            # Leistungsnachweis für Dienstleistungen) automatisch.
            self.leistung_art = QComboBox()
            self.leistung_art.addItems(
                ["Automatisch (nach Positionen)", "Produkt",
                 "Dienstleistung", "Gemischt"])
            self.leistung_art.setToolTip(
                "Produkt: nur Waren (Lieferschein); Dienstleistung: nur "
                "Dienstleistungen (Leistungsnachweis); Gemischt: beide "
                "Dokumente. 'Automatisch' rät aus den Positionen.")
            fk.addRow("Inhalt:", self.leistung_art)

            self.lbl_abo = QLabel("Intervall:")
            abo_row = QHBoxLayout()
            self.abo_intervall = QComboBox()
            self.abo_intervall.addItems(abo_intervalle)
            from ui.formular_zeitfelder import DatumEingabe
            self.e_abo_ende = DatumEingabe()
            self.e_abo_ende.setPlaceholderText(
                "Ende TT.MM.JJJJ (leer = unbefristet)")
            abo_row.addWidget(self.abo_intervall)
            abo_row.addWidget(self.e_abo_ende, 1)
            fk.addRow(self.lbl_abo, abo_row)

            # Abweichender Abrechnungstag (z. B. zum 1. statt zum
            # Auftragsdatum); 0 = Auftragsdatum verwenden
            from PySide6.QtWidgets import QSpinBox as _QSpin
            self.lbl_abo_tag = QLabel("Abrechnungstag:")
            abo_tag_row = QHBoxLayout()
            self.e_abo_tag = _QSpin()
            self.e_abo_tag.setRange(0, 31)
            self.e_abo_tag.setSpecialValueText("Auftragsdatum")
            self.e_abo_tag.setFixedWidth(140)
            abo_tag_row.addWidget(self.e_abo_tag)
            self.lbl_abo_tag_hinweis = QLabel(
                "(0 = am Tag des Auftragsdatums abrechnen; in "
                "kürzeren Monaten zum Monatsende)")
            abo_tag_row.addWidget(self.lbl_abo_tag_hinweis, 1)
            fk.addRow(self.lbl_abo_tag, abo_tag_row)

            def _art_changed(t):
                # Intervall/Laufzeit/Abrechnungstag nur bei wiederkehrenden
                # Auftragsarten (Registry, Standard: 'Abonnement')
                if getattr(self, "form_tabs", None) is not None:
                    self._formular_aufbauen()
                self._word_button_aktualisieren()
                vis = _art_wiederkehrend(t)
                if getattr(self, "gb_z", None) is not None:
                    self.gb_z.setVisible(
                        self._aktive_formular_cfg().get("zahlung") != "keine")
                self.lbl_abo.setVisible(vis)
                self.abo_intervall.setVisible(vis)
                self.e_abo_ende.setVisible(vis)
                self.lbl_abo_tag.setVisible(vis)
                self.e_abo_tag.setVisible(vis)
                self.lbl_abo_tag_hinweis.setVisible(vis)
                # Benutzerdefinierte Kopfbereiche pro Auftragsart.
                # Pflichtfelder Auftragsart und Nummer bleiben immer sichtbar.
                kopffelder = self._aktive_formular_cfg().get("auftrag_kopffelder") or {}
                for feld_key, widget in (("ausgabe", self.ausgabe),
                                         ("inhalt", self.leistung_art)):
                    sichtbar = bool(kopffelder.get(feld_key, True))
                    widget.setVisible(sichtbar)
                    beschriftung = fk.labelForField(widget)
                    if beschriftung is not None:
                        beschriftung.setVisible(sichtbar)
                self.lbl_abo.setVisible(vis and kopffelder.get("intervall", True))
                self.abo_intervall.setVisible(vis and kopffelder.get("intervall", True))
                self.e_abo_ende.setVisible(vis and kopffelder.get("intervall", True))
                self.lbl_abo_tag.setVisible(vis and kopffelder.get("abrechnungstag", True))
                self.e_abo_tag.setVisible(vis and kopffelder.get("abrechnungstag", True))
                self.lbl_abo_tag_hinweis.setVisible(vis and kopffelder.get("abrechnungstag", True))
                # Button/Vorschau an die Auftragsart anpassen
                if getattr(self, "btn_ok", None):
                    self.btn_ok.setText(f"{t} erstellen")
                self._word_button_aktualisieren()
                if getattr(self, "_init_done", False):
                    self.setWindowTitle(
                        f"{t} erstellen"
                        + (f" – Auftrag {self.bestellnr}"
                           if self.bestellnr else ""))
                    self._update_preview()
            self.auftragsart.currentTextChanged.connect(_art_changed)
            _art_changed(self.auftragsart.currentText())
        else:
            self.auftragsart = None

        # ----- Dokumenttyp + Ausgabe: Dokumenttyp zuerst, direkt darunter
        # der Ausgabetyp (Digital/Brief) — wie bei Aufträgen (Auftragsart
        # → Ausgabe). Bewusst OHNE editor_felder-Sperre: 'ausgabe' ist
        # eine Render-/Ausgabe-Option und steht in keinen bestehenden
        # editor_felder-Listen — mit Sperre erschiene das Feld bei
        # Bestandstypen nie.
        # self.cfg wurde bereits ganz am Anfang initialisiert.
        # KEIN lokaler Import von doktyp: sonst ist der frühere Zugriff
        # im selben __init__ ein UnboundLocalError.
        self.typ_combo = None
        if self.typ != "Bestellung":
            erlaubt = erstellbare_typen(mit_auftrag=bool(self.bestellnr))
            if self.typ not in erlaubt:
                erlaubt = sorted(erlaubt + [self.typ])
            else:
                erlaubt = list(erlaubt)
            self.typ_combo = QComboBox()
            self.typ_combo.blockSignals(True)
            self.typ_combo.addItems(erlaubt)
            self.typ_combo.setCurrentText(self.typ)
            self.typ_combo.blockSignals(False)
            self.typ_combo.setEnabled(self.rec is None)
            fk.addRow("Dokumenttyp:", self.typ_combo)
        # A single Rechnung type covers receivables and payables. For imported
        # documents the existing import-specific selector is authoritative.
        self.rechnung_richtung = QComboBox(self)
        self.rechnung_richtung.addItem("Debitoren · Ausgang", "ausgang")
        self.rechnung_richtung.addItem("Kreditoren · Eingang", "eingang")
        direction = ((self.rec or {}).get('beleg_richtung') or 'ausgang')
        self.rechnung_richtung.setCurrentIndex(max(0, self.rechnung_richtung.findData(direction)))
        self.rechnung_richtung.setEnabled(self.rec is None and not getattr(self, '_import_modus', False))
        self.rechnung_richtung_label = QLabel("Rechnungsart:")
        fk.addRow(self.rechnung_richtung_label, self.rechnung_richtung)
        self.rechnung_originalnr = QLineEdit(self)
        self.rechnung_originalnr.setPlaceholderText("Rechnungsnummer des Lieferanten")
        self.rechnung_originalnr_label = QLabel("Original-Rechnungsnr.:")
        fk.addRow(self.rechnung_originalnr_label, self.rechnung_originalnr)
        self.rechnung_richtung.currentIndexChanged.connect(self._rechnung_richtung_geaendert)
        self.rechnung_originalnr.textChanged.connect(
            lambda *_: self._update_preview() if getattr(self, '_init_done', False) else None)
        if self.typ != "Bestellung":
            self.ausgabe = self._ausgabe_combo()
            self.ausgabe_label = QLabel("Ausgabe:")
            fk.addRow(self.ausgabe_label, self.ausgabe)
            self.typ_combo.currentTextChanged.connect(self._typ_geaendert)
        krow = QHBoxLayout()
        self.e_nummer = QLineEdit(self._neue_nummer())
        if self.rec and not self.cfg.get("bearbeiten_storno_pflicht", False):
            self.e_nummer.setReadOnly(True)
        krow.addWidget(self.e_nummer, 1)
        self.e_zahlungsziel = QLineEdit(str(self.cfg.get("faellig_tage") or 14))
        self.e_zahlungsziel.setFixedWidth(55)
        self.e_zahlungsziel.setEnabled(self.cfg.get("faellig_tage") is not None
                                       or self.typ == "Bestellung")
        fk.addRow("Nummer:", krow)
        # Freier Betreff: Der dynamische Ausgabeblock positioniert sich
        # unterhalb des Brief-Fensters und verschiebt folgenden Inhalt.
        self.e_betreff = QLineEdit(self)
        self.e_betreff.setPlaceholderText("Automatisch: Dokumenttitel")
        self.e_betreff.setToolTip("Optionaler dynamischer Betreff. Ohne Angabe wird der Dokumenttitel verwendet.")
        self.e_betreff.textChanged.connect(self._update_preview)
        fk.addRow("Betreff:", self.e_betreff)
        self.zahlungsziel_label = QLabel("Zahlungsziel (Tage):")
        fk.addRow(self.zahlungsziel_label, self.e_zahlungsziel)
        from ui.rechnungsangaben import Rechnungsangaben
        self.rechnungsangaben = Rechnungsangaben(self)
        self.rechnungsangaben.hide()
        self.rechnungsangaben.changed.connect(lambda: self._pos_render_table() if getattr(self, "_init_done", False) else None)
        self.rechnungsangaben.changed.connect(self._abo_vorschau)
        self._rechnung_richtung_geaendert()
        left.addWidget(gb_k)

        # ---------------- Empfänger (EIN Block) ----------------
        gesperrt = bool(self.bestellnr and not rec)
        gb_e = QGroupBox("Empfänger"
                         + (" (durch Auftrag vorgegeben)"
                            if gesperrt else ""))
        self.gb_e = gb_e
        self._rechnung_richtung_geaendert()
        fe = QFormLayout(gb_e)
        fe.setHorizontalSpacing(12)
        nrow = QHBoxLayout()
        nrow.setSpacing(8)
        self.name_combo = QComboBox()
        self._kunden_name_model = QStandardItemModel(self.name_combo)
        self.name_combo.setModel(self._kunden_name_model)
        self.name_combo.setEditable(True)
        self.name_combo.setInsertPolicy(QComboBox.NoInsert)
        self.name_combo.addItem("")
        # Kundenliste ist oft groß und SQLite-Zugriffe beim Öffnen der
        # Dialogmaske blockieren die GUI. Completer erst bei Eingabe laden.
        self._kunden_namen_geladen = False
        # The editable combo already owns a completer; keep and configure it
        # instead of replacing it while its model is attached.
        self._kunden_completer = self.name_combo.completer()
        comp = self._kunden_completer
        comp.setModel(self._kunden_name_model)
        comp.setCaseSensitivity(Qt.CaseInsensitive)
        comp.setFilterMode(Qt.MatchContains)
        self.name_combo.setCompleter(comp)
        comp.activated.connect(self._kunde_laden)
        self.name_combo.activated.connect(
            lambda _i: self._kunde_laden(self.name_combo.currentText()))
        nrow.addWidget(self.name_combo, 1)
        b_kunde = QPushButton("Auswählen …")
        b_kunde.setProperty("class", "secondary")
        b_kunde.setAutoDefault(False)
        b_kunde.clicked.connect(self._kunde_waehlen)
        nrow.addWidget(b_kunde)
        fe.addRow("Name:", nrow)
        # Kein Dropdown-Pfeil am Namensfeld (Eingabe + Completer genügt)
        self.name_combo.setStyleSheet(
            "QComboBox::drop-down { border: none; width: 0px; }"
            "QComboBox::down-arrow { image: none; }")
        krow = QHBoxLayout()
        self.e_kundennr = _KundennrEdit(self._kunde_suchen)
        self.e_kundennr.setPlaceholderText(
            "Kundennr eingeben und EINGABE drücken, um zu suchen")
        self.e_kundennr.returnPressed.connect(self._kunde_suchen)
        krow.addWidget(self.e_kundennr, 1)
        fe.addRow("Kundennr:", krow)
        self._empfaenger_nummern_row = krow
        self.t_adresse = QPlainTextEdit()
        self.t_adresse.setFixedHeight(64)
        fe.addRow("Adresse:", self.t_adresse)
        self.e_email = QLineEdit()
        fe.addRow("E-Mail:", self.e_email)
        self.e_telefon = QLineEdit()
        fe.addRow("Telefon:", self.e_telefon)
        self.b_kundendaten_speichern = QPushButton("Kundendaten speichern")
        self.b_kundendaten_speichern.setProperty("class", "secondary")
        self.b_kundendaten_speichern.setAutoDefault(False)
        session = getattr(self.app, "session", None)
        self.b_kundendaten_speichern.setEnabled(
            not gesperrt and (session is None or session.darf("akt_kunden_bearbeiten")))
        self.b_kundendaten_speichern.clicked.connect(self._kundendaten_speichern)
        fe.addRow("", self.b_kundendaten_speichern)
        left.addWidget(gb_e)
        self._perf_phase("Kopf und Empfaenger")

        return gesperrt

    def _baue_standardbereiche(self, left, zahlungsmethoden):
        # ---------------- Positionen ----------------
        gb_p = QGroupBox("Positionen")
        hp = QHBoxLayout(gb_p)
        hp.setSpacing(8)

        tools = QVBoxLayout()

        def _tool(text, tip, slot, cls="secondary"):
            return positionen_werkzeug(tools, text, tip, slot, cls=cls)

        _tool("+", "Artikel hinzufügen...", self._add_item_dialog, cls=None)
        _tool("T", "Text-/Leerzeile in den Positionen hinzufügen", self._add_freitext)
        _tool("−", "Markierte Position entfernen", self._remove_item)
        _tool("▲", "Position nach oben", lambda: self._move_item(-1))
        _tool("▼", "Position nach unten", lambda: self._move_item(1))
        _tool("⛶", "Großer Positions-Editor (Excel-Import/Export, ...)",
              self._positions_editor)
        # Rabatt-Button an der früheren Text-Button-Stelle (die Rabatt-
        # Sektion unten ist in den Positions-Editor/Dialog gezogen).
        tools.addWidget(self._rabatt_button())
        tools.addStretch()
        hp.addLayout(tools)

        vp = QVBoxLayout()
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["Artikel", "Bemerkung", "Menge", "Preis", "MwSt", "Summe"])
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.Stretch)
        self.table.setMinimumHeight(180)
        self.table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        gb_p.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        # ALLE Felder per Doppelklick auf die jeweilige Zelle editierbar –
        # der große Positions-Editor öffnet sich nur noch über ⛶.
        # Freitext und Leerzeilen gehören als editierbare Positionen
        # in diese Tabelle; es gibt kein zusätzliches Textfeld.
        self._pos_setup_table(mit_freitext=True)
        vp.addWidget(self.table, 1)

        prow = QHBoxLayout()
        self.lbl_netto = QLabel("Netto: 0.00 EUR")
        self.lbl_mwst = QLabel("MwSt: 0.00 EUR")
        for w in (self.lbl_netto, self.lbl_mwst):
            w.setStyleSheet("color:#9a9a9a;")
            prow.addWidget(w)
            prow.addSpacing(14)
        prow.addStretch()
        self.lbl_total = QLabel("Gesamt: 0.00 EUR")
        f = QFont(); f.setBold(True); f.setPointSize(12)
        self.lbl_total.setFont(f)
        prow.addWidget(self.lbl_total)
        vp.addLayout(prow)
        hp.addLayout(vp, 1)
        left.addWidget(gb_p, 1)
        self.gb_p = gb_p            # Referenz für _typ_wechsel_ui

        # ---------------- Freitext (eigene Gruppe, unabhängig von der
        # Positionstabelle ein-/ausblendbar) ----------------
        self.gb_t = QGroupBox("Text (erscheint ohne Betrag im Dokument)")
        ft = QVBoxLayout(self.gb_t)
        self.e_freitext = QPlainTextEdit()
        self.e_freitext.setPlaceholderText(
            "Freitext, z. B. Anschreiben – mehrzeilig möglich. Wird ohne "
            "Betrag ins Dokument übernommen.")
        self.e_freitext.setMinimumHeight(56)
        ft.addWidget(self.e_freitext)
        # Bestandskompatibilität: alter Freitext wird beim Laden in eine
        # editierbare Textposition überführt. Kein zweites Eingabefeld mehr.
        self.gb_t.hide()
        # Keine zweite Textgruppe im Layout: alte Dokumente werden beim
        # Laden als reguläre Textpositionen übernommen.

        # ---------------- Summe (nur Gutschein) ----------------
        self.gb_s = QGroupBox("Summe")
        hs = QHBoxLayout(self.gb_s)
        hs.addWidget(QLabel("Gutscheinwert (EUR):"))
        self.e_summe = QLineEdit()
        self.e_summe.setPlaceholderText("z. B. 50,00")
        hs.addWidget(self.e_summe, 1)
        left.addWidget(self.gb_s)
        self.e_summe.textChanged.connect(self._summe_geaendert)

        # ---------------- Rabatt (Headless-Widgets) ----------------
        # Die Rabatt-SEKTION ist aus dem Editor entfernt (der Rabatt
        # lebt jetzt im Positions-Editor/Rabatt-Dialog, Button "%" in
        # der Toolbar). Die Widgets bleiben unsichtbar erhalten — der
        # Rabatt-Dialog arbeitet mit ihnen (_rabatt_anwenden/_config).
        self.gb_r = QGroupBox("Rabatt")
        hr = QHBoxLayout(self.gb_r)
        self.cb_rabatt = QCheckBox("Rabatt gewähren")
        self.e_rabatt_wert = QLineEdit()
        self.e_rabatt_wert.setPlaceholderText("z. B. 5")
        self.e_rabatt_wert.setFixedWidth(80)
        self.rabatt_einheit = QComboBox()
        self.rabatt_einheit.addItems(["%", "EUR"])
        hr.addWidget(self.cb_rabatt)
        hr.addWidget(QLabel("Wert:"))
        hr.addWidget(self.e_rabatt_wert)
        hr.addWidget(self.rabatt_einheit)
        hr.addStretch()
        # NICHT ins Layout: self.gb_r bleibt unsichtbar.
        self.gb_r.setVisible(False)
        self.cb_rabatt.toggled.connect(self._rabatt_sync)
        self.e_rabatt_wert.textChanged.connect(self._rabatt_sync)
        self.rabatt_einheit.currentTextChanged.connect(self._rabatt_sync)

        # ---------------- Bemerkung ----------------
        self.gb_b = QGroupBox("Bemerkung (erscheint auf dem Dokument)")
        vb = QVBoxLayout(self.gb_b)
        self.t_bemerkung = QPlainTextEdit()
        self.t_bemerkung.setMinimumHeight(48)
        self.t_bemerkung.setPlaceholderText(
            "Optionale Bemerkung, z. B. Lieferhinweise, Dankestext ...")
        self.t_bemerkung.textChanged.connect(self._update_preview)
        vb.addWidget(self.t_bemerkung)
        left.addWidget(self.gb_b)

        # PDF-Optionen (Unterschrift/Preise) werden NICHT mehr pro
        # Dokument im Editor gestellt — Einstellung ausschließlich in
        # der Dokumentenverwaltung (Dokumenttypen-Tab).

        # ---------------- Zahlung ----------------
        self.gb_z = QGroupBox("Zahlung (Pflicht)")
        zahlung_spalte = QVBoxLayout(self.gb_z)
        vz = QHBoxLayout()
        zahlung_spalte.addLayout(vz)
        self.method_checks = {}
        for m in zahlungsmethoden:
            cb = QCheckBox(m)
            cb.toggled.connect(self._update_preview)
            cb.toggled.connect(self._zahlungsdetails_aktualisieren)
            self.method_checks[m] = cb
            vz.addWidget(cb)
        vz.addStretch()
        self.zahlungs_details = QWidget(self.gb_z)
        details_form = QFormLayout(self.zahlungs_details)
        details_form.setContentsMargins(0, 5, 0, 0)
        self.zahlungs_konto = QComboBox(self.zahlungs_details)
        self.zahlungs_konto.currentIndexChanged.connect(self._update_preview)
        self.zahlungs_girocode = QCheckBox("Girocode auf dem Beleg ausgeben")
        self.zahlungs_girocode.setChecked(girocode_aktiv())
        self.zahlungs_girocode.toggled.connect(self._update_preview)
        details_form.addRow("Konto:", self.zahlungs_konto)
        details_form.addRow("", self.zahlungs_girocode)
        zahlung_spalte.addWidget(self.zahlungs_details)
        self._zahlungsdetails_konten_laden()
        self._zahlungsdetails_aktualisieren()
        left.addWidget(self.gb_z)
        self.gb_z.setVisible(self.cfg.get("zahlung") != "keine")

        # ---------------- Skonto (nur Rechnung) ----------------
        # Vorbelegung aus den Zahlungsbedingungen (Einstellungen), frisch
        # geladen, damit Änderungen ohne Neustart greifen.
        _zs = load_settings(include_secrets=False)
        _sk_p = float(_zs.get("skonto_prozent", 2) or 0)
        _sk_t = int(_zs.get("skonto_tage", 14) or 14)
        self.gb_sk = QGroupBox("Skonto")
        hsk = QHBoxLayout(self.gb_sk)
        self.cb_skonto = QCheckBox("Skonto anbieten")
        self.cb_skonto.setChecked(bool(_zs.get("skonto_aktiv"))
                                  and _sk_p > 0)
        self.e_skonto_prozent = QLineEdit(f"{_sk_p:g}")
        self.e_skonto_prozent.setFixedWidth(60)
        self.e_skonto_tage = QLineEdit(str(_sk_t))
        self.e_skonto_tage.setFixedWidth(60)
        hsk.addWidget(self.cb_skonto)
        hsk.addWidget(QLabel("Prozent:"))
        hsk.addWidget(self.e_skonto_prozent)
        hsk.addWidget(QLabel("Bei Zahlung innerhalb (Tage):"))
        hsk.addWidget(self.e_skonto_tage)
        hsk.addStretch()
        left.addWidget(self.gb_sk)
        self.gb_sk.setVisible(self.typ == "Rechnung")
        # Skonto-Änderungen sofort in die Vorschau übernehmen
        self.cb_skonto.toggled.connect(self._update_preview)
        self.e_skonto_prozent.textChanged.connect(self._update_preview)
        self.e_skonto_tage.textChanged.connect(self._update_preview)


    def _baue_vorschau_und_aktionen(self, outer, splitter, rec, titel_typ):
        # ---------------- Buttons ----------------
        # Alle Aktionen in einer Zeile: Abbrechen links, alle Arbeits- und
        # Abschlussaktionen rechts. Das bleibt auch für die Reiseplanung
        # kompakt und entspricht der gewünschten Reihenfolge.
        # Das Footer-Raster bleibt auf grossen Monitoren einzeilig und
        # wird unterhalb von 930 logischen Pixeln automatisch zweizeilig.
        # Dadurch bleiben alle Buttons auch bei Windows-DPI-Skalierung
        # erreichbar, ohne die Formularspalte unnoetig breit zu machen.
        brow = QGridLayout()
        brow.setContentsMargins(0, 0, 0, 0)
        brow.setHorizontalSpacing(8)
        brow.setVerticalSpacing(5)
        b_cancel = QPushButton("Abbrechen")
        b_cancel.setProperty("class", "secondary")
        b_cancel.setMinimumHeight(32)
        b_cancel.clicked.connect(self.reject)
        b_word = QPushButton("In Word öffnen")
        b_word.setProperty("class", "secondary")
        b_word.setMinimumHeight(32)
        b_word.setToolTip(
            "Aktuellen Stand als Word-Datei (.docx) exportieren und in "
            "Word/LibreOffice öffnen – dort wird final gestaltet; nach dem "
            "Speichern werden die Änderungen automatisch ins Dokument "
            "übernommen und als PDF zurückgewandelt.")
        b_word.clicked.connect(self._in_word_oeffnen)
        # 'In Word öffnen' hängt nur an der Ausgabe-Engine des Typs:
        # reportlab zeichnet das PDF direkt (Button wäre wirkungslos),
        # alle Word-Vorlagen bieten ihn IMMER an — es gibt keine
        # zusätzliche Freigabe-Checkbox mehr.
        self.b_word = b_word
        self.b_reportlab_dokument = QPushButton("Im Dokumenteditor bearbeiten")
        self.b_reportlab_dokument.setProperty("class", "secondary")
        self.b_reportlab_dokument.setMinimumHeight(32)
        self.b_reportlab_dokument.setToolTip(
            "Eigenständigen Dokumenteditor öffnen. Bei einer aktivierten "
            "Designer-Vorlage oder einem unterstützten Word-Layout: "
            "Dokumentbausteine direkt bearbeiten. Bei den "
            "ursprünglichen ReportLab-Systemlayouts: das echte PDF mit "
            "identischem Logo, Steuerblock und Seitenaufbau öffnen; "
            "Text und Bilder lassen sich dort punktuell bearbeiten. "
            "Die globale Vorlage wird nicht verändert.")
        self.b_reportlab_dokument.clicked.connect(self._im_reportlab_dokument_editor)
        self._word_button_aktualisieren()
        b_ok = QPushButton("Speichern" if rec
                           else f"{titel_typ} erstellen")
        b_ok.setMinimumHeight(32)
        b_ok.setMinimumWidth(180)
        b_ok.clicked.connect(self._speichern_geschuetzt)
        b_ok.setDefault(True)
        # Import gehört zum selben Erstellungsschritt. Der bisherige
        # Importdialog verwendet denselben DokumentEditor für Korrekturen.
        # Für vorhandene Belege keinen versehentlichen Zweitimport anbieten.
        self.btn_import = QPushButton("Dokument importieren")
        self.btn_import.setProperty("class", "secondary")
        self.btn_import.setMinimumHeight(32)
        self.btn_import.setToolTip("PDF, Word oder Bild importieren und die erkannten Daten im Dokumenteditor prüfen")
        self.btn_import.clicked.connect(self._dokument_import_oeffnen)
        self.btn_import.setVisible(rec is None and self.typ != "Bestellung")
        brow.addWidget(b_cancel, 0, 0)
        brow.setColumnStretch(2, 1)
        brow.addWidget(b_word, 0, 3)
        brow.addWidget(self.b_reportlab_dokument, 0, 4)
        brow.addWidget(self.btn_import, 0, 5)
        brow.addWidget(b_ok, 0, 6)
        self.btn_ok = b_ok          # Referenz für den Blickfang-Hinweis
        self._editor_footer = QWidget(self)
        self._editor_footer.setLayout(brow)
        outer.addWidget(self._editor_footer)

        # ---------------- Vorschau (rechts) ----------------
        right_host = QWidget()
        right_host.setMinimumWidth(240)
        right_host.setMinimumHeight(0)
        self._designer_right_host = right_host
        right = QVBoxLayout(right_host)
        right.setContentsMargins(8, 0, 0, 0)
        self.lbl_blickfang = QLabel("")
        self.lbl_blickfang.setStyleSheet(
            "color:#d9a441; font-weight:600; padding:2px 0;")
        self.lbl_blickfang.setWordWrap(True)
        self.lbl_blickfang.hide()
        right.addWidget(self.lbl_blickfang)
        self.lbl_pdf_vorschau = QLabel("PDF-Vorschau (live):")
        right.addWidget(self.lbl_pdf_vorschau)
        from ui.pdf_render import (PdfPreviewWidget, kann_rendern,
                                   raster_vorschau_bevorzugt)
        self._pdf_raster = False
        self.pdf_view = None
        if kann_rendern() and raster_vorschau_bevorzugt():
            self._pdf_raster = True
            self._pdf_doc = PdfPreviewWidget(self, ganze_seite=True)
            self.pdf_view = self._pdf_doc
            right.addWidget(self.pdf_view, 1)
            self.preview = None
        else:
            try:
                from PySide6.QtPdf import QPdfDocument
                from PySide6.QtPdfWidgets import QPdfView
                self._pdf_doc = QPdfDocument(self)
                self.pdf_view = QPdfView()
                self.pdf_view.setObjectName("documentPdfPreview")
                self.pdf_view.setDocument(self._pdf_doc)
                self.pdf_view.verticalScrollBar().setTracking(True)
                self.pdf_view.setPageMode(QPdfView.PageMode.MultiPage)
                self.pdf_view.setZoomMode(QPdfView.ZoomMode.FitInView)
                # QtPdf adds its margins to the fitted document size.
                self.pdf_view.setDocumentMargins(QMargins())
                self.pdf_view.setPageSpacing(0)
                self._pdf_doc.pageCountChanged.connect(self._vorschau_seitenabstand)
                right.addWidget(self.pdf_view, 1)
                self.preview = None
            except (ImportError, RuntimeError):
                if kann_rendern():
                    self._pdf_raster = True
                    self._pdf_doc = PdfPreviewWidget(self, ganze_seite=True)
                    self.pdf_view = self._pdf_doc
                    right.addWidget(self.pdf_view, 1)
                    self.preview = None
                else:
                    self._pdf_doc = None
                    self.preview = QPlainTextEdit()
                    self.preview.setReadOnly(True)
                    self.preview.setFont(QFont("Consolas", 9))
                    right.addWidget(self.preview, 1)

        # Gleiche Taktungs-/Timerlogik fuer Dokument- und Vorlageneditor.
        from services.vorschau_planung import (einzel_vorschau_timer,
            dokument_intervall_ms)
        from core.doktypen import pdf_engine_fuer
        self._prev_timer = einzel_vorschau_timer(
            self, self._render_pdf_preview,
            dokument_intervall_ms(pdf_engine_fuer(self.typ), erste_anzeige=True))
        self.finished.connect(self._vorschau_bei_dialogende_stoppen)

        # Buttons unter dem Bildschirmrand? -> Hinweis + Blickfang einblenden
        QTimer.singleShot(0, self._pruefe_blickfang)

        self.btn_bon_prev = QPushButton("▸ Bon-Vorschau")
        self.btn_bon_prev.setProperty("class", "secondary")
        self.btn_bon_prev.clicked.connect(self._toggle_bon_preview)
        right.addWidget(self.btn_bon_prev)
        # Druckbild-Vorschau (dieselben Druckdaten wie ein echter Bon),
        # keine separate veraltete ASCII-Textsimulation mehr.
        self.bon_preview = QScrollArea()
        self.bon_preview.setWidgetResizable(True)
        self.bon_preview.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.bon_preview_image = QLabel()
        self.bon_preview_image.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.bon_preview_image.setStyleSheet(
            "background:#303030; color:palette(text); padding:6px;")
        self.bon_preview.setWidget(self.bon_preview_image)
        self.bon_preview.setVisible(bool(self.cfg.get("bon_only")))
        right.addWidget(self.bon_preview, 1)
        self.pdf_preview_host = (self.pdf_view if getattr(self, "pdf_view", None) is not None
                                 else (self._pdf_doc if getattr(self, "_pdf_doc", None) is not None
                                       else self.preview))
        if self.cfg.get("bon_only"):
            if self.pdf_preview_host is not None:
                self.pdf_preview_host.hide()
            self.btn_bon_prev.setText("Bon-Vorschau")
        splitter.addWidget(right_host)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        self.b_preview_separat = QPushButton('Vorschau')
        self.b_preview_separat.setProperty('class', 'secondary')
        brow.addWidget(self.b_preview_separat, 0, 1)
        self._editor_footer_buttons = (
            b_cancel, self.b_preview_separat, b_word,
            self.b_reportlab_dokument, self.btn_import, b_ok)
        self._editor_footer_layout = brow
        self._editor_footer_compact = None
        from ui.responsive_single_panel import ResponsiveSinglePanel
        self._preview_single_panel = ResponsiveSinglePanel(
            splitter, right_host, self.b_preview_separat,
            title=self.windowTitle() + ' – Vorschau', breakpoint=1400)
        self.finished.connect(lambda _result: (
            self._preview_single_panel.dialog.reject()
            if self._preview_single_panel.dialog is not None else None))
        self._editor_footer_labels = [(b_word, b_word.text(), 'Word'),
                                      (self.b_reportlab_dokument,
                                       self.b_reportlab_dokument.text(), 'Dokumenteditor'),
                                      (self.btn_import, self.btn_import.text(), 'Import')]
        from ui.document_editor_layout import fit_editor_preview
        fit_editor_preview(self)
        self._perf_phase("PDF Widgets ohne Rendering")

