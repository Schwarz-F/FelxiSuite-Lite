"""Unabhaengiger Verantwortungsbereich des Dokumenteditors (FormularEditorMixin).
Methoden bleiben an derselben öffentlichen API über Mixins erreichbar.
Die Logik ist bewusst unverändert, um gespeicherte Belege zu schützen."""
from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGroupBox,
    QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QVBoxLayout, QWidget)
from ui.sizing import wrap_in_scroll


_FELDGRUPPEN_NACH_TYP = {
    "Anforderung": "Anforderungsdaten", "Angebot": "Angebotsdaten",
    "Abbruch": "Abbruchdaten", "Bestellbestätigung": "Bestätigungsdaten",
    "Bestellung": "Auftragsdaten", "Brief": "Briefdaten",
    "Dienstleistungsvertrag": "Vertragsdaten", "Reisevertrag": "Vertragsdaten",
    "Gutschein": "Gutscheindaten", "Kassenbon": "Bondaten",
    "Leistungsnachweis": "Leistungsdaten", "Lieferschein": "Lieferdaten",
    "Mahnung": "Mahndaten", "Quittung": "Quittungsdaten",
    "Rechnung": "Rechnungsdaten", "Rechnungskorrektur": "Korrekturdaten",
    "Sammelrechnung": "Rechnungsdaten", "Sammelübersicht": "Übersichtsdaten",
    "Storno": "Stornodaten",
    "Reiseplanung": "Reisedaten", "Reisekostenabrechnung": "Reisekostendaten",
    "Abonnement": "Abonnementdaten",
}


def _formular_feldtitel(typ, tab, *, reise=False):
    """Fachliche Standardüberschrift; bewusst benannte Gruppen bleiben erhalten."""
    if tab.get("feldtitel"):
        return tab["feldtitel"]
    if reise:
        return "Reisedaten"
    return _FELDGRUPPEN_NACH_TYP.get(typ, "Zusätzliche Angaben")


class FormularEditorMixin:

    def _aktive_formular_cfg(self):
        if self.typ == "Bestellung" and self.auftragsart is not None:
            from core.auftragstypen import auftragsart_cfg
            return auftragsart_cfg(self.auftragsart.currentText())
        return self.cfg or {}


    def _formular_aufbauen(self):
        """Widgets nach Profilkonfiguration zwischen Tabs verschieben.

        Keines der Standardfelder wird neu erstellt; nur benutzerdefinierte
        Widgets werden bei Typwechsel neu generiert. Keine QSS-/PDF-Arbeit.
        """
        from core.formular_schema import DEFAULT_TABS
        from core.formular_vorschau import vorschau_daten
        cfg = self._aktive_formular_cfg()
        from core.reiseoptionen import ist_reiseformular
        is_travel = self.typ == 'Reiseplanung' or ist_reiseformular(cfg)
        if is_travel:
            from core.reiseoptionen import _apply_standard_reisevergleich_layout
            # Repair the view without silently overwriting stored custom tabs.
            cfg = dict(cfg)
            cfg['formular_tabs'] = [dict(t) for t in cfg.get('formular_tabs', [])]
            cfg['formular_felder'] = [dict(f) for f in cfg.get('formular_felder', [])]
            _apply_standard_reisevergleich_layout(cfg)
        if hasattr(self, "zahlungsziel_label"):
            show_payment = cfg.get("zahlung") != "keine"
            self.zahlungsziel_label.setVisible(show_payment)
            self.e_zahlungsziel.setVisible(show_payment)
        tabs, felder, warnungen = vorschau_daten(
            cfg.get("formular_tabs") if cfg.get("formular_tabs") is not None else DEFAULT_TABS,
            cfg.get("formular_felder") or [],
            empfaenger=cfg.get("formular_empfaenger", True))
        from core.formular_bereiche import rechnungsangaben_in_tabs
        tabs = rechnungsangaben_in_tabs(tabs, cfg, self.typ)
        self._formular_konfig_fehler = "; ".join(warnungen)
        if warnungen:
            from core.diagnose import dokument_logger
            dokument_logger().warning(
                "Formular-Konfiguration %s: %s", self.typ, self._formular_konfig_fehler)
        vorher = self._formular_werte() if self._formular_widgets else {}
        vorher_auswahl = (self._formular_datensaetze() if self._formular_widgets
                         else (self.rec or {}).get("formular_datensaetze") or {})
        gruppen = {"kopf": self.gb_k, "empfaenger": self.gb_e,
                   "positionen": self.gb_p, "text": self.gb_t,
                   "summe": self.gb_s, "bemerkung": self.gb_b,
                   "zahlung": self.gb_z, "skonto": self.gb_sk,
                   "rechnungsangaben": self.rechnungsangaben}
        sichtbarkeit = {key: not g.isHidden() for key, g in gruppen.items()}
        sichtbarkeit["rechnungsangaben"] = self.typ == "Rechnung"
        # Ein per Wenn-Dann-Regel vorübergehend versteckter Bereich darf beim
        # Dokumenttypwechsel nicht als dauerhaft deaktiviert übernommen werden.
        for key in getattr(self, "_formular_von_regel_versteckt", set()):
            if key == "positionen" and self.typ == "Gutschein":
                continue
            if key == "summe" and self.typ != "Gutschein":
                continue
            if key == "text" and self.typ == "Gutschein":
                continue
            if key in ("skonto", "rechnungsangaben") and self.typ != "Rechnung":
                continue
            if key == "zahlung" and cfg.get("zahlung") == "keine":
                continue
            sichtbarkeit[key] = True
        # Ein Standardbereich kann zuvor allein deshalb verborgen worden
        # sein, weil die vorige Auftragsart ihn nicht auf einem Tab hatte.
        # Beim Wechsel darf das NICHT auf die neue Auftragsart abfärben.
        vorige_ausgelassen = getattr(self, "_formular_ausgelassene_gruppen", set())
        # Die Registerkartenkonfiguration ist alleinige Quelle für sichtbare
        # Bereiche. Alte editor_felder-Listen dürfen keine zweite Sperre sein.
        def erlaubt(key):
            return True
        for key in vorige_ausgelassen:
            if key == "kopf":
                sichtbarkeit[key] = True
            elif key == "positionen":
                sichtbarkeit[key] = self.typ != "Gutschein" and erlaubt(key)
            elif key == "summe":
                sichtbarkeit[key] = self.typ == "Gutschein"
            elif key == "text":
                sichtbarkeit[key] = self.typ != "Gutschein" and erlaubt(key)
            elif key == "zahlung":
                sichtbarkeit[key] = cfg.get("zahlung") != "keine" and erlaubt(key)
            elif key == "skonto":
                sichtbarkeit[key] = self.typ == "Rechnung"
            elif key == "bemerkung":
                sichtbarkeit[key] = erlaubt(key)
        sichtbarkeit["empfaenger"] = bool(cfg.get("formular_empfaenger", True))
        for g in gruppen.values():
            # Kinder vor dem Entfernen alter Tab-Seiten umhängen.
            g.setParent(self)
        self._rechnungsangaben_tab = None
        for key in getattr(self, "_reise_angebotsfelder_kopf", ()):
            feld = self._formular_widgets.pop(key, None)
            if feld is not None:
                self.gb_k.layout().removeRow(feld)
        self._reise_angebotsfelder_kopf = set()
        for w in self._formular_widgets.values():
            w.deleteLater()
        self._formular_widgets = {}
        anhang_page = getattr(self, "anhaenge_editor", None)
        if anhang_page is not None:
            idx = self.form_tabs.indexOf(anhang_page)
            if idx >= 0:
                self.form_tabs.removeTab(idx)
        for page in getattr(self, "_formular_pages", []):
            idx = self.form_tabs.indexOf(page)
            if idx >= 0:
                self.form_tabs.removeTab(idx)
            page.deleteLater()
        self._formular_pages = []
        from core.reiseoptionen import HOTEL_KEY
        hotel_definitions = ([f for f in felder if HOTEL_KEY.fullmatch(f['key'])]
                             if is_travel else [])
        hotel_tab = hotel_definitions[0]['tab'] if hotel_definitions else None
        from core.reisezusatzleistungen import LEISTUNG_KEY
        leistungs_definitions = ([f for f in felder if LEISTUNG_KEY.fullmatch(f['key'])]
                                 if is_travel else [])
        leistung_tab = leistungs_definitions[0]['tab'] if leistungs_definitions else None
        self._hotel_panel = None
        self._leistung_panel = None
        felder = [f for f in felder if f not in hotel_definitions and f not in leistungs_definitions]
        kopf = self.gb_k.layout()
        betreffzeile, _ = kopf.getWidgetPosition(self.e_betreff)
        angebotsfelder = [f for f in felder if f["key"].startswith("vertrag.")] if is_travel and betreffzeile >= 0 else []
        angebotsfelder.sort(key=lambda feld: feld["key"] != "vertrag.modus")
        kopfschluessel = {f["key"] for f in angebotsfelder}
        if is_travel:
            # The hotel panel owns *all* hotel1.* fields. Its historic tab
            # headings therefore have no widgets of their own and should not
            # occupy empty pages in the editor. Keep custom tabs with real
            # fields and keep the actual hotel-panel tab.
            visible_tab_names = {f['tab'] for f in felder if f['key'] not in kopfschluessel}
            tabs = [t for t in tabs if (t['titel'] == leistung_tab
                    or t['titel'] == hotel_tab
                    or t['titel'] == 'Allgemein'
                    or t['titel'] in visible_tab_names
                    or any(b in ('kopf', 'empfaenger', 'positionen', 'text',
                                 'bemerkung', 'zahlung', 'skonto', 'summe')
                           for b in t['bereiche']))]
        self._reisedaten_bedingtegruppe = None
        self._formular_felder = list(felder)
        self._formular_element_regeln = list(cfg.get("formular_element_regeln") or [])
        self._bedingte_form_rows = {}
        self._autofill_snapshot = {}
        self._empfaenger_quelle = cfg.get("formular_empfaenger_quelle", "kunden")
        if self._empfaenger_quelle not in ("kunden", "mitarbeiter", "lieferanten", "unternehmen"):
            self._empfaenger_quelle = "kunden"
        if self._empfaenger_quelle != "kunden":
            self._kunden_stamm_basis = None
        with QSignalBlocker(self.name_combo):
            self.name_combo.clear()
            self.name_combo.addItem("")
            # Empfängerliste für neue Formulararten bei Bedarf neu laden.
            self._kunden_namen_geladen = False
        if self.gb_e.layout() is not None:
            self.gb_e.layout().setRowVisible(
                self.b_kundendaten_speichern, self._empfaenger_quelle == "kunden")
            # Firmen haben keine Kundennummer. Die interne Firmenprofil-ID
            # bleibt im gespeicherten Beleg, wird aber nicht als Kundennr angezeigt.
            self.gb_e.layout().setRowVisible(
                self._empfaenger_nummern_row,
                self._empfaenger_quelle != "unternehmen"
                and self.typ != "Reisekostenabrechnung")
            label = self.gb_e.layout().labelForField(self._empfaenger_nummern_row)
            if label is not None:
                label.setText({"kunden": "Kundennr:", "mitarbeiter": "Personalnr:",
                               "lieferanten": "Lieferantennr:",
                               "unternehmen": "Firmenprofil:"}[self._empfaenger_quelle])
        self.e_kundennr.setPlaceholderText(
            "Firmenprofil eingeben und EINGABE drücken, um zu suchen"
            if self._empfaenger_quelle == "unternehmen" else
            "Nummer eingeben und EINGABE drücken, um zu suchen")
        self.name_combo.setToolTip("Empfänger über »auswählen …« suchen")
        for zeile, feld in enumerate(angebotsfelder, start=betreffzeile + 1):
            key = feld["key"]
            field = self._formular_feld_widget(feld)
            self._reise_angebotsfelder_kopf.add(key)
            self._formular_widgets[key] = field
            kopf.insertRow(zeile, ("Angebotsart" if key == "vertrag.modus" else feld["label"])
                           + (" *" if feld["pflicht"] else "") + ":", field)
            if key == "vertrag.modus":
                if isinstance(field, QComboBox):
                    field.currentTextChanged.connect(self._mark_dirty)
            else:
                self._bedingte_form_rows[key] = (kopf, field)
        verteilen = {}
        for tab in tabs:
            host = QWidget()
            column = QVBoxLayout(host)
            column.setContentsMargins(4, 4, 4, 4)
            column.setSpacing(6)
            scroll = wrap_in_scroll(host)
            self.form_tabs.addTab(scroll, tab["titel"])
            self._formular_pages.append(scroll)
            verteilen[tab["titel"]] = column
            if len(self._formular_pages) == 1:
                self.form_scroll = scroll
                if self._formular_konfig_fehler:
                    meldung = QLabel(
                        "Formulareinstellungen konnten nicht vollständig geladen "
                        "werden. Bitte den Dokumenttyp unter ‚Dokumente & Vorlagen‘ "
                        "prüfen.\nGrund: " + self._formular_konfig_fehler)
                    meldung.setWordWrap(True)
                    meldung.setStyleSheet(
                        "QLabel { color: #f3c27b; padding: 10px; "
                        "border: 1px solid #a57036; border-radius: 6px; }")
                    column.addWidget(meldung)
            for key in tab["bereiche"]:
                if key == "text":
                    continue   # Eingabe ausschließlich über Positionen
                if key in ("kopf", "empfaenger"):
                    column.addWidget(gruppen[key], 0, Qt.AlignTop)
                elif key == "positionen":
                    column.addWidget(gruppen[key], 1)
                else:
                    column.addWidget(gruppen[key])
                # QWidget.setParent() versteckt das Widget – den zuvor
                # konfigurierten Anzeigezustand wiederherstellen.
                gruppen[key].setVisible(sichtbarkeit[key])
                if key == "rechnungsangaben" and sichtbarkeit[key]:
                    self._rechnungsangaben_tab = scroll
            eig = [f for f in felder if f["tab"] == tab["titel"]
                   and f["key"] not in kopfschluessel]
            if not eig and tab["titel"] not in (hotel_tab, leistung_tab, "Reisedaten" if is_travel else None) and not any(sichtbarkeit.get(key, False)
                                   for key in tab["bereiche"]):
                hinweis = QLabel("Keine aktiven Eingabefelder")
                hilfe = "Diese Registerkarte kann im Formulardesigner bearbeitet oder entfernt werden."
                hinweis.setToolTip(hilfe)
                hinweis.setAccessibleDescription(hilfe)
                hinweis.setStyleSheet("color: palette(mid);")
                column.addWidget(hinweis)
            if eig:
                box = QGroupBox(_formular_feldtitel(self.typ, tab, reise=is_travel))
                fl = QFormLayout(box)
                fl.setHorizontalSpacing(12)
                fl.setVerticalSpacing(8)
                if not hasattr(self, "_bedingte_form_rows"):
                    self._bedingte_form_rows = {}
                for f in eig:
                    field = self._formular_feld_widget(f)
                    if f.get("typ") == "Datensatz-Auswahl":
                        # Die Suche enthält sämtliche gleichrangigen Feldzeilen.
                        # Keinen zusätzlichen Gruppenrahmen und kein verschachteltes
                        # QFormLayout als Eingabefeld eines weiteren Labels erzeugen.
                        fl.addRow(field)
                    else:
                        fl.addRow(f["label"] + (" *" if f["pflicht"] else "") + ":", field)
                    self._formular_widgets[f["key"]] = field
                    if f.get("sichtbar_wenn") or any(
                            rule.get("ziel") == "feld:" + f["key"]
                            for rule in self._formular_element_regeln):
                        self._bedingte_form_rows[f["key"]] = (fl, field)
                column.addWidget(box)
                if is_travel and tab["titel"] == "Reisedaten":
                    self._reisedaten_bedingtegruppe = (box, fl)
            if tab['titel'] == hotel_tab:
                from ui.reiseoptionen_panel import HoteloptionenPanel
                self._hotel_panel = HoteloptionenPanel(
                    self, hotel_definitions, vorher or (self.rec or {}).get('formular_werte') or {})
                column.addWidget(self._hotel_panel)
                from ui.reiseplanung_import import reise_import_aktion
                reise_import_aktion(self, column)
            if tab['titel'] == leistung_tab:
                from ui.reisezusatzleistungen_panel import ReisezusatzleistungenPanel
                self._leistung_panel = ReisezusatzleistungenPanel(
                    self, leistungs_definitions, vorher or (self.rec or {}).get('formular_werte') or {})
                column.insertWidget(0, self._leistung_panel)
            if "positionen" not in tab["bereiche"]:
                column.addStretch(1)
        # Nicht ausgewählte Standardbereiche NICHT erneut in Allgemein
        # einfügen. Ein bewusst entfernter Bereich muss verschwunden bleiben.
        # Die Widgets existieren intern weiterhin für die Geschäftslogik.
        platziert = {b for tab in tabs for b in tab["bereiche"] if b != "text"}
        self._formular_ausgelassene_gruppen = set(gruppen) - platziert
        for key, widget in gruppen.items():
            if key not in platziert:
                widget.hide()
        if (anhang_page is not None and cfg.get("formular_anhaenge_aktiv", True)
                and self.form_tabs.indexOf(anhang_page) < 0):
            from core.formular_reihenfolge import anhaenge_position
            position = anhaenge_position(cfg, len(tabs))
            self.form_tabs.insertTab(position, anhang_page, "Anhänge")
        self._formular_regel_basis = {
            key: bool(sichtbarkeit.get(key, False)) and key in platziert
            for key in gruppen}
        self._formular_laden(vorher or (self.rec or {}).get("formular_werte") or {},
                             vorher_auswahl)
        self._formular_summe_aktualisieren()
        self._formular_sichtbarkeit_aktualisieren()
        self._word_button_aktualisieren()
        from ui.document_editor_layout import fit_editor_forms
        fit_editor_forms(self)
        if anhang_page is not None:
            anhang_page._ocr_enabled = bool(cfg.get("ocr_anhaenge", False))
            anhang_page.ocr_button.setVisible(anhang_page._ocr_enabled)
        if self.typ == "Bestellung":
            self.gb_z.setVisible(cfg.get("zahlung", "pflicht") != "keine")
            self._formular_sichtbarkeit_aktualisieren()


    def _ocr_kosten_aktualisieren(self):
        """Nur verifizierte OCR-Beträge addieren; entfernte Belege abziehen."""
        if self.typ != "Reisekostenabrechnung" or not hasattr(self, "anhaenge_editor"):
            return
        from services.beleg_ocr import summe_bestaetigter_anhaenge
        kategorien = {"Fahrt": "fahrt", "Übernachtung": "uebernachtung",
                      "Verpflegung": "verpflegung", "Bewirtung": "bewirtung",
                      "Sonstige": "sonstige"}
        eintraege = self.anhaenge_editor.eintraege()
        aktive = {e.get("kategorie") for e in eintraege
                  if e.get("ocr_betrag_geprueft")}
        self._ocr_gesteuerte_kategorien.update(aktive)
        for name in self._ocr_gesteuerte_kategorien:
            kat = kategorien.get(name)
            if kat is None:
                continue
            w = self._formular_widgets.get("reise.kosten." + kat)
            if isinstance(w, QLineEdit):
                gesamt = summe_bestaetigter_anhaenge(eintraege, name)
                ziel = f"{gesamt:.2f}".replace(".", ",")
                if w.text() != ziel:
                    w.setText(ziel)
        self._formular_summe_aktualisieren()


    def _ocr_betrag_uebernommen(self, anhang):
        """Erst nach Nutzerfreigabe Reisekostenwerte aktualisieren."""
        if self.typ == "Reisekostenabrechnung":
            self._ocr_gesteuerte_kategorien.add(anhang.get("kategorie"))
            self._ocr_kosten_aktualisieren()
        self._dirty = True
        self._update_preview()


    def _anhaenge_geaendert(self):
        """Reisekosten-Belegnummern in die Word-Variablen übernehmen."""
        zuordnung = {"Fahrt": "fahrt", "Übernachtung": "uebernachtung",
                     "Verpflegung": "verpflegung", "Bewirtung": "bewirtung",
                     "Sonstige": "sonstige"}
        from services.dokument_anhaenge import ist_mailanlage
        for e in self.anhaenge_editor.eintraege():
            if ist_mailanlage(e) or e.get("mail_pdf"):
                continue
            key = "reise.belegnr." + zuordnung.get(e.get("kategorie", ""), "")
            w = self._formular_widgets.get(key)
            if isinstance(w, QLineEdit) and e.get("belegnr"):
                w.setText(e["belegnr"])
        self._ocr_kosten_aktualisieren()
        self._dirty = True
        if getattr(self,"_vertragsmodus",False):
            self._contract_dirty = True
        self._update_preview()


    def _formular_feld_widget(self, feld):
        typ = feld["typ"]
        if typ == "Bild":
            from ui.formular_bildfeld import BildFeld
            from core.reiseoptionen import HOTEL_KEY
            hotel_feld = HOTEL_KEY.fullmatch(str(feld.get('key') or ''))
            widget = BildFeld(self, hover_aktionen=bool(hotel_feld and hotel_feld[2] == 'foto'))
            widget.changed.connect(self._formular_geaendert)
        elif typ == "Datensatz-Auswahl":
            from ui.datensatz_auswahl import DatensatzFeld
            widget = DatensatzFeld(feld, session=getattr(self.app, "session", None),
                                   parent=self)
            widget.changed.connect(
                lambda key=feld["key"]: self._formular_datensatz_geaendert(key))
        elif typ == "Ja/Nein":
            widget = QCheckBox()
            widget.toggled.connect(self._formular_geaendert)
        elif typ == "Auswahl":
            widget = QComboBox()
            widget.addItems([x.strip() for x in feld.get("optionen", "").split(",")
                             if x.strip()])
            widget.currentTextChanged.connect(self._formular_geaendert)
        elif typ in ("Datum", "Uhrzeit"):
            from ui.formular_zeitfelder import DatumFeld, UhrzeitFeld
            widget = DatumFeld(self) if typ == "Datum" else UhrzeitFeld(self)
            widget.changed.connect(self._formular_geaendert)
        elif typ == "Mehrzeilig":
            widget = QPlainTextEdit()
            widget.setFixedHeight(85)
            widget.textChanged.connect(self._formular_geaendert)
        else:
            widget = QLineEdit()
            if typ == "Datum":
                widget.setPlaceholderText("TT.MM.JJJJ")
            elif typ in ("Zahl", "Betrag"):
                widget.setPlaceholderText("0,00")
            if typ == "Summe":
                widget.setReadOnly(True)
                widget.setToolTip("Automatisch aus konfigurierten Feldern berechnet")
            else:
                widget.textChanged.connect(self._formular_geaendert)
        return widget


    def _ziel_widget(self, ziel):
        """Ein Ziel kann ein eigenes Feld oder ein Standard-Empfängerfeld sein."""
        standard = {
            "empfaenger.name": getattr(self, "name_combo", None),
            "empfaenger.email": getattr(self, "e_email", None),
            "empfaenger.telefon": getattr(self, "e_telefon", None),
            "empfaenger.adresse": getattr(self, "t_adresse", None),
            "empfaenger.nummer": getattr(self, "e_kundennr", None),
        }
        return standard.get(ziel) if ziel in standard else self._formular_widgets.get(ziel)


    def _zielwert(self, ziel):
        w = self._ziel_widget(ziel)
        if isinstance(w, QCheckBox):
            return "Ja" if w.isChecked() else ""
        if isinstance(w, QComboBox):
            return w.currentText()
        if isinstance(w, QPlainTextEdit):
            return w.toPlainText()
        if isinstance(w, QLineEdit):
            return w.text()
        if hasattr(w, "text"):
            return w.text()
        return ""


    def _ziel_setzen(self, ziel, wert):
        w = self._ziel_widget(ziel)
        if w is None or not w.isEnabled():
            return False
        with QSignalBlocker(w):
            if isinstance(w, QCheckBox):
                w.setChecked(str(wert).strip().casefold() in ("ja", "1", "true", "yes"))
            elif isinstance(w, QComboBox):
                if w.isEditable():
                    w.setEditText(str(wert))
                elif w.findText(str(wert)) >= 0:
                    w.setCurrentText(str(wert))
                else:
                    return False
            elif isinstance(w, QPlainTextEdit):
                w.setPlainText(str(wert))
            elif isinstance(w, QLineEdit) and not w.isReadOnly():
                w.setText(str(wert))
            elif hasattr(w, 'setText'):
                w.setText(str(wert))
            else:
                return False
        return True


    def _formular_datensatz_geaendert(self, feld_key):
        """Eine Systemsuche füllt alle verknüpften Formularfelder auf einmal.

        Bereits manuell geänderte Felder bleiben beim Leeren der Suche
        erhalten; nur unveränderte, zuvor automatisch gesetzte Werte werden
        zurückgesetzt. Signale werden geblockt, um PDF-Render-Schleifen zu
        verhindern: ein Suchvorgang löst genau eine Vorschauaktualisierung aus.
        """
        from core.formular_quellen import auswahl_fuellt_felder
        feld = next((f for f in self._formular_felder if f["key"] == feld_key), None)
        widget = self._formular_widgets.get(feld_key)
        if not feld or widget is None:
            return
        snapshots = getattr(self, "_autofill_snapshot", {})
        vorher = snapshots.get(feld_key, {})
        datensatz = widget.datensatz if hasattr(widget, "datensatz") else {}
        neu = auswahl_fuellt_felder(feld, datensatz) if datensatz else {}
        for ziel, wert in vorher.items():
            if ziel not in neu and self._zielwert(ziel) == wert:
                self._ziel_setzen(ziel, "")
        gesetzt = {}
        for ziel, wert in neu.items():
            if self._ziel_setzen(ziel, wert):
                gesetzt[ziel] = wert
        snapshots[feld_key] = gesetzt
        self._autofill_snapshot = snapshots
        self._formular_geaendert()


    def _formular_regelkontext(self, feldwerte=None):
        from core.formular_element_regeln import regelkontext
        return regelkontext(self._ausgabe_typ_cfg(), feldwerte)


    def _element_zustand(self, ziel, *, sichtbar=True, aktiv=True, werte=None):
        from core.formular_element_regeln import element_zustand
        return element_zustand(
            (self._ausgabe_typ_cfg() or {}).get("formular_element_regeln") or [],
            ziel, self._formular_regelkontext(werte), sichtbar=sichtbar, aktiv=aktiv)


    def _formular_sichtbarkeit_aktualisieren(self):
        from core.formular_schema import feld_sichtbar
        werte = self._formular_rohwerte()
        for f in getattr(self, "_formular_felder", []):
            pair = getattr(self, "_bedingte_form_rows", {}).get(f["key"])
            if not pair:
                continue
            layout, widget = pair
            sichtbar = feld_sichtbar(f, werte)
            sicht, aktiv = self._element_zustand(
                "feld:" + f["key"], sichtbar=sichtbar, werte=werte)
            sichtbar = sicht
            if any(r.get("ziel") == "feld:" + f["key"] for r in
                   getattr(self, "_formular_element_regeln", [])):
                widget.setEnabled(aktiv)
            if hasattr(layout, "setRowVisible"):
                layout.setRowVisible(widget, sichtbar)
            else:
                widget.setVisible(sichtbar)
                label = layout.labelForField(widget)
                if label is not None:
                    label.setVisible(sichtbar)
        bedingt = getattr(self, "_reisedaten_bedingtegruppe", None)
        if bedingt:
            box, form = bedingt
            box.setVisible(any(form.isRowVisible(i) for i in range(form.rowCount())))
        # Native Bereiche und Registerkarten werden anhand derselben Regeln
        # wie eigene Felder gesteuert. Basiseinschränkungen (z.B. Zahlung=keine)
        # werden niemals durch eine Benutzerregel aufgehoben.
        basis = getattr(self, "_formular_regel_basis", {})
        self._formular_von_regel_versteckt = set()
        native = {"empfaenger": getattr(self, "gb_e", None),
                  "positionen": getattr(self, "gb_p", None),
                  "text": getattr(self, "gb_t", None),
                  "summe": getattr(self, "gb_s", None),
                  "bemerkung": getattr(self, "gb_b", None),
                  "zahlung": getattr(self, "gb_z", None),
                  "skonto": getattr(self, "gb_sk", None),
                  "rechnungsangaben": self.rechnungsangaben}
        for ziel, widget in native.items():
            if widget is None or ziel not in basis:
                continue
            sichtbar, aktiv = self._element_zustand(
                ziel, sichtbar=basis[ziel], werte=werte)
            if basis[ziel] and not sichtbar:
                self._formular_von_regel_versteckt.add(ziel)
            # setVisible kann Standardrestriktionen nur weiter verschärfen.
            widget.setVisible(sichtbar)
            widget.setEnabled(aktiv)
        planungs_host = getattr(self, "_reiseplanungs_host", None)
        native_planungsseiten = getattr(planungs_host or self, "_reiseplanungsseiten", ())
        for i in range(self.form_tabs.count()):
            ist_planungsseite = self.form_tabs.widget(i) in native_planungsseiten
            if (planungs_host and (not ist_planungsseite or not planungs_host._reisevertragsmodus)
                    or not planungs_host and ist_planungsseite):
                continue
            name = self.form_tabs.tabText(i)
            if name == "Allgemein":
                continue
            basis_sichtbar = True
            if name == "Reisedaten" and (self._ausgabe_typ_cfg() or {}).get("word_layout") == "reiseplanung":
                seite = self.form_tabs.widget(i)
                hat_aktive_gruppe = any(
                    widget is not None and seite.isAncestorOf(widget) and not widget.isHidden()
                    for widget in (self.gb_k, *native.values()))
                hat_aktive_felder = bool(bedingt and not bedingt[0].isHidden())
                basis_sichtbar = hat_aktive_gruppe or hat_aktive_felder
            sichtbar, aktiv = self._element_zustand("tab:" + name, sichtbar=basis_sichtbar, werte=werte)
            self.form_tabs.setTabVisible(i, sichtbar)
            self.form_tabs.setTabEnabled(i, aktiv)
        if getattr(self, "ausgabe", None) is not None and any(
                r.get("ziel") == "ausgabe" for r in
                getattr(self, "_formular_element_regeln", [])):
            self._ausgabe_ui_aktualisieren()
        if getattr(self, "b_word", None) is not None and any(
                r.get("ziel") == "word_bearbeiten" for r in
                getattr(self, "_formular_element_regeln", [])):
            self._word_button_aktualisieren()


    def _reise_angebotsbedingungen_aktualisieren(self):
        widgets = getattr(self, "_formular_widgets", {})
        art, hinweise = widgets.get("vertrag.modus"), widgets.get("reise.hinweise")
        if art is None or hinweise is None or not isinstance(hinweise, QPlainTextEdit):
            return
        from core.reiseplanung import angebotsbedingungen
        vorher = hinweise.toPlainText()
        text = angebotsbedingungen({"vertrag.modus": self._zielwert("vertrag.modus"),
                                     "reise.hinweise": vorher})
        if text != vorher:
            with QSignalBlocker(hinweise):
                hinweise.setPlainText(text)


    def _formular_geaendert(self, *_):
        self._reise_angebotsbedingungen_aktualisieren()
        self._formular_sichtbarkeit_aktualisieren()
        self._formular_summe_aktualisieren()
        if getattr(self, '_hotel_panel', None) is not None:
            self._hotel_panel.refresh_prices(self._formular_rohwerte())
        self._update_preview()


    def _formular_laden(self, values, auswahl=None):
        values = values if isinstance(values, dict) else {}
        auswahl = auswahl if isinstance(auswahl, dict) else {}
        for f in getattr(self, "_formular_felder", []):
            key = f["key"]
            widget = self._formular_widgets.get(key)
            if widget is None:
                continue
            wert = values.get(key, f.get("standard", ""))
            with QSignalBlocker(widget):
                if f["typ"] == "Datensatz-Auswahl":
                    record = auswahl.get(key) or {}
                    if not record:
                        # Frühere Belege besitzen nur bereits exportierte Werte.
                        record = {src: values.get(word_key, "")
                                  for src, word_key in f.get("zuordnungen", {}).items()}
                        record[f["anzeigefeld"]] = values.get(key, record.get(f["anzeigefeld"], ""))
                    widget.set_datensatz(record, emit=False)
                    for source in f.get("editierbare_quellfelder", []):
                        word = f.get("zuordnungen", {}).get(source)
                        if word and word in values:
                            widget.set_quellwert(source, values[word])
                elif isinstance(widget, QCheckBox):
                    widget.setChecked(wert is True or str(wert).lower() in
                                      ("true", "ja", "1"))
                elif isinstance(widget, QComboBox):
                    widget.setCurrentText(str(wert or ""))
                elif isinstance(widget, QPlainTextEdit):
                    widget.setPlainText(str(wert or ""))
                elif f["typ"] == "Summe":
                    continue
                else:
                    widget.setText(str(wert if wert is not None else ""))
        self._reise_angebotsbedingungen_aktualisieren()
        # Bei bereits gespeicherten Dokumenten nachvollziehen, welche
        # Werte aus einer Datensatz-Auswahl stammen. So setzt ein späteres
        # Leeren dieser Auswahl die zugehörigen (unveränderten) Werte zurück.
        from core.formular_quellen import auswahl_fuellt_felder
        self._autofill_snapshot = {}
        for f in getattr(self, "_formular_felder", []):
            if f.get("typ") != "Datensatz-Auswahl":
                continue
            widget = self._formular_widgets.get(f["key"])
            if widget is None or not getattr(widget, "datensatz", None):
                continue
            abgeleitet = auswahl_fuellt_felder(f, widget.datensatz)
            self._autofill_snapshot[f["key"]] = {
                ziel: wert for ziel, wert in abgeleitet.items()
                if self._zielwert(ziel) == wert}
        self._formular_summe_aktualisieren()
        self._formular_sichtbarkeit_aktualisieren()
        if getattr(self, '_hotel_panel', None) is not None:
            self._hotel_panel.refresh_titles()
            self._hotel_panel.refresh_prices(self._formular_rohwerte())
        if getattr(self, '_leistung_panel', None) is not None:
            self._leistung_panel.refresh_titles()


    def _formular_datensaetze(self):
        """Persistiert ausschließlich die freigegebenen Spalten als Snapshot."""
        result = {}
        for f in getattr(self, "_formular_felder", []):
            if f["typ"] == "Datensatz-Auswahl":
                widget = self._formular_widgets.get(f["key"])
                if widget is not None and widget.datensatz:
                    from core.formular_quellen import QUELLEN
                    from core.formular_quellen import freigegebene_felder
                    erlaubt = freigegebene_felder(f["quelle"], f.get("bankdaten_erlaubt", False))
                    result[f["key"]] = {k: str(v) for k, v in widget.datensatz.items()
                                        if k in erlaubt}
        return result


    def _formular_rohwerte(self):
        result = {}
        for f in getattr(self, "_formular_felder", []):
            w = self._formular_widgets.get(f["key"])
            if isinstance(w, QCheckBox):
                result[f["key"]] = w.isChecked()
            elif isinstance(w, QComboBox):
                result[f["key"]] = w.currentText()
            elif isinstance(w, QPlainTextEdit):
                result[f["key"]] = w.toPlainText()
            elif w is not None:
                result[f["key"]] = w.text()
        return self._reisevergleich_ableiten(result)


    def _reisevergleich_ableiten(self, result):
        """Compact hotel form -> normalized derived fields for output/rendering."""
        data = dict(result or {})
        from core.reiseoptionen import hotel_ids
        from core.reisegesamtpreis import _price, _format_amount

        for ident in hotel_ids(data, include_empty=True):
            prefix = f'hotel{ident}.'
            price = data.get(prefix + 'preis_wert')
            ptype = str(data.get(prefix + 'preis_typ') or '').strip()
            currency = data.get(prefix + 'waehrung') or 'EUR'
            field = {'Gesamtpreis': 'gesamtpreis', 'Preis pro Nacht': 'preis_pro_nacht',
                     'Preis pro Person': 'preis_pro_person', 'Referenzpreis': 'referenzpreis'}.get(ptype)
            parsed = _price(price, currency) if field else None
            if price and ptype and not data.get(prefix + 'preisbasis'):
                data[prefix + 'preisbasis'] = ptype
            if parsed and not data.get(prefix + field):
                data[prefix + field] = _format_amount(*parsed)
            meal = str(data.get(prefix + 'verpflegung') or '').strip()
            if meal:
                for key, label in (('fruehstueck', 'Frühstück'), ('halbpension', 'Halbpension'),
                                   ('vollpension', 'Vollpension'), ('all_inclusive', 'All Inclusive')):
                    if prefix + key not in data:
                        data[prefix + key] = meal == label
        return data


    def _formular_werte(self):
        from core.formular_schema import form_werte
        from core.formular_quellen import uebernahme_werte
        felder = getattr(self, "_formular_felder", [])
        result = form_werte(felder, self._formular_rohwerte())
        # Sämtliche konfigurierten Quell-zu-Word-Zuordnungen auflösen.
        result.update(uebernahme_werte(felder, self._formular_datensaetze()))
        # User-edited lookup-derived fields override the original record snapshot.
        # Only configured editable sources are allowed to be replaced.
        for f in felder:
            if f.get("typ") == "Datensatz-Auswahl":
                widget = self._formular_widgets.get(f["key"])
                if widget is None:
                    continue
                for src in f.get("editierbare_quellfelder", []):
                    target = f.get("zuordnungen", {}).get(src)
                    if target and hasattr(widget, "quellwert"):
                        result[target] = widget.quellwert(src)
        if getattr(self, "_hotel_panel", None) is not None:
            result["reise.hotel_ids"] = self._hotel_panel.state()
        if getattr(self, "_leistung_panel", None) is not None:
            result["reise.leistungs_ids"] = self._leistung_panel.state()
        from core.formular_schema import leere_suchvariablen
        return leere_suchvariablen(felder, result)


    def _formular_summe_aktualisieren(self):
        from core.formular_schema import form_werte
        werte = form_werte(getattr(self, "_formular_felder", []),
                           self._formular_rohwerte())
        for f in getattr(self, "_formular_felder", []):
            if f["typ"] != "Summe":
                continue
            w = self._formular_widgets.get(f["key"])
            if w is not None:
                with QSignalBlocker(w):
                    w.setText(f"{werte.get(f['key'], 0):.2f}".replace(".", ","))


    def _formular_pflicht_ok(self):
        werte = self._formular_rohwerte()
        for f in getattr(self, "_formular_felder", []):
            from core.formular_schema import feld_sichtbar
            if (f["pflicht"] and f["typ"] != "Summe" and feld_sichtbar(f, werte)
                    and (werte.get(f["key"]) is False
                         or not str(werte.get(f["key"], "")).strip())):
                for page in self._formular_pages:
                    i = self.form_tabs.indexOf(page)
                    ist_kopffeld = f["key"] in getattr(self, "_reise_angebotsfelder_kopf", ())
                    if i >= 0 and (page.isAncestorOf(self.gb_k) if ist_kopffeld
                                   else self.form_tabs.tabText(i) == f["tab"]):
                        self.form_tabs.setCurrentIndex(i)
                        break
                QMessageBox.warning(self, "Pflichtfeld",
                                    f"Bitte '{f['label']}' ausfüllen.")
                return False
        from core.formular_eingaben import fehlende_standardfelder
        z = self._zahlung() or {}
        werte_standard = {
            "empfaenger.name": self.name_combo.currentText().strip(),
            "empfaenger.adresse": self.t_adresse.toPlainText().strip(),
            "empfaenger.email": self.e_email.text().strip(),
            "beleg.betreff": self.e_betreff.text().strip(),
            "beleg.positionen": any(str(i.get("name") or i.get("beschreibung") or "").strip()
                                      for i in self._items_final()),
            "beleg.leistungsdatum": (self.rechnungsangaben.felder['leistungsdatum'].text()
                                    or (self.rechnungsangaben.felder['leistungszeitraum_von'].text()
                                        and self.rechnungsangaben.felder['leistungszeitraum_bis'].text()))
                                    if self.typ == "Rechnung" else True,
            "zahlung.methode": bool(z.get('methoden')),
        }
        fehlend = fehlende_standardfelder(self._aktive_formular_cfg(), werte_standard)
        if fehlend:
            QMessageBox.warning(self, "Pflichtangaben", "Bitte ausfüllen:\n• " + "\n• ".join(fehlend))
            return False
        return True

