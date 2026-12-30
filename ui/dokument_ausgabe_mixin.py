"""Ausgabe- und Formatwahl des Dokumenteditors.
Unveraenderte Methoden-API fuer bestehende Auftraege und Vorlagen."""
from PySide6.QtWidgets import QComboBox
from settings import load_settings


def _brief_umSchlaege_geordnet():
    """Umschlag-Optionen (documents.layouts.UMSCHLAGE) in stabiler
    Reihenfolge für die Ausgabe-Combo — Fehler toleriert (leere Liste)."""
    try:
        from documents.layouts import UMSCHLAGE
        reihen = ["din-lang", "c6-5", "c5", "c4"]
        return [UMSCHLAGE[k] | {"key": k} if k in UMSCHLAGE
                else {"label": k, "key": k} for k in reihen
                if k in UMSCHLAGE] \
            + [v | {"key": k} for k, v in UMSCHLAGE.items()
               if k not in reihen]
    except Exception:
        return []



class DokumentAusgabeMixin:

    def _bon_only_ui_aktualisieren(self):
        if getattr(self, "_vertragsmodus", False):
            self._vertragsmodus_aktionen()
            return
        nur_bon = bool((self.cfg or {}).get("bon_only"))
        if getattr(self, "pdf_preview_host", None) is not None:
            self.pdf_preview_host.setVisible(not nur_bon)
        if getattr(self, "lbl_pdf_vorschau", None) is not None:
            self.lbl_pdf_vorschau.setVisible(not nur_bon)
        if getattr(self, "ausgabe", None) is not None:
            self._ausgabe_ui_aktualisieren()
        if getattr(self, "bon_preview", None) is not None:
            self.bon_preview.setVisible(nur_bon)
        if getattr(self, "btn_bon_prev", None) is not None:
            self.btn_bon_prev.setVisible(not nur_bon and bool(
                (self.cfg or {}).get("bon_druck", True)))
        if nur_bon and getattr(self, "_prev_timer", None) is not None:
            self._prev_timer.stop()
        self._word_button_aktualisieren()


    def _ausgabe_typ_cfg(self):
        """Aktive Engine für die Ausgabeauswahl – bei Aufträgen die Auftragsart."""
        if self.typ == 'Bestellung' and getattr(self, 'auftragsart', None) is not None:
            from core.auftragstypen import auftragsart_cfg
            return auftragsart_cfg(self.auftragsart.currentText())
        return self.cfg or {}


    def _ausgabe_ui_aktualisieren(self):
        """Die Word-Vorlage entscheidet, nicht ein altes Combo-Vorwahlfeld."""
        from core.dokument_ausgabe_regeln import ausgabetyp_erlaubt
        erlaubt = ausgabetyp_erlaubt(self._ausgabe_typ_cfg())
        # Auch eine falsch konfigurierte Regel kann die technische Word-Sperre
        # NICHT aufheben: ausgabetyp_erlaubt ist die harte Obergrenze.
        sichtbar, aktiv = self._element_zustand(
            'ausgabe', sichtbar=erlaubt, aktiv=erlaubt,
            werte=self._formular_rohwerte() if getattr(self, '_formular_widgets', None) else {})
        combo = getattr(self, 'ausgabe', None)
        if combo is not None:
            combo.setVisible(sichtbar)
            combo.setEnabled(aktiv and sichtbar)
        label = getattr(self, 'ausgabe_label', None)
        if label is not None:
            label.setVisible(sichtbar)


    def _word_button_aktualisieren(self):
        """Sichtbarkeit folgt dem gewählten Dokument- ODER Auftragstyp."""
        if getattr(self, "_vertragsmodus", False):
            self._vertragsmodus_aktionen()
            return
        self._ausgabe_ui_aktualisieren()
        b = getattr(self, "b_word", None)
        if b is None:
            return
        from core.doktypen import word_bearbeitbar
        sichtbar = bool(word_bearbeitbar(self.typ)) and not (self.cfg or {}).get("bon_only") and not self._rechnung_ist_eingang()
        if self.typ == "Bestellung" and getattr(self, "auftragsart", None) is not None:
            from core.auftragstypen import auftragsart_cfg
            art = self.auftragsart.currentText()
            if art:
                sichtbar = auftragsart_cfg(art).get("pdf_engine", "reportlab") != "reportlab"
        sichtbar, aktiv = self._element_zustand(
            "word_bearbeiten", sichtbar=sichtbar, aktiv=sichtbar,
            werte=self._formular_rohwerte() if getattr(self, '_formular_widgets', None) else {})
        b.setVisible(sichtbar)
        b.setEnabled(aktiv and sichtbar)
        btn_doc = getattr(self, "b_reportlab_dokument", None)
        if btn_doc is not None:
            from services.pdf_service import _engine
            is_reportlab = _engine({"typ":self.typ,"beleg_richtung":"eingang" if self._rechnung_ist_eingang() else "ausgang",
                                    "auftragsart": self.auftragsart.currentText()
                                        if getattr(self, "auftragsart", None) is not None else None}) == "reportlab"
            btn_doc.setVisible(bool(is_reportlab and not (self.cfg or {}).get("bon_only")
                                    and self.typ not in ('Kassenbon','Kassenbeleg','Z-Bon','Z-Bericht')))


    @staticmethod
    def _ausgabe_index(combo, wahl):
        """Historische Namen/Briefarten auf aktive, versionierte Formate abbilden."""
        if isinstance(wahl, dict):
            art = wahl.get('art')
            if art == 'digital':
                builtin = 'digital'
            elif art == 'brief':
                builtin = 'brief-' + str(wahl.get('umschlag') or 'din-lang')
            else:
                return -1
        else:
            wahl = str(wahl or '')
            if wahl:
                for i in range(combo.count()):
                    data = combo.itemData(i)
                    if isinstance(data, dict) and data.get('format_id') == wahl:
                        return i
                index = combo.findText(wahl)
                if index >= 0:
                    return index
            builtin = 'digital' if wahl.casefold() == 'digital' else ''
            for u in _brief_umSchlaege_geordnet():
                if wahl == f"Brief ({u['label']})":
                    builtin = 'brief-' + u['key']
                    break
        if not builtin:
            return -1
        return next((i for i in range(combo.count())
                     if ((combo.itemData(i) or {}).get('format_spec', {})
                         .get('output_format', {}).get('builtin_key')) == builtin), -1)

    def _ausgabe_combo(self):
        """Nur verwaltete Ausgabetypen; historische Format-Snapshots bleiben wählbar."""
        combo = QComboBox()
        from ui.ausgabetypen_dialog import output_library
        from integrations.reportlab_designer.vendor.output_formats import output_choice

        library = output_library()
        for meta in library.liste():
            doc = library.hole(meta['id'])
            combo.addItem(meta['name'], output_choice(doc))

        cfg = self._ausgabe_typ_cfg()
        einstellungen = load_settings(include_secrets=False)
        prioritaeten = (cfg.get("ausgabetyp_standard"),
                        (cfg.get("nach_erstellung") or {}).get("ausgabe"),
                        einstellungen.get("ausgabe_vorbelegung"), "Digital")
        for wahl in prioritaeten:
            if (index := self._ausgabe_index(combo, wahl)) >= 0:
                combo.setCurrentIndex(index)
                break

        saved = (self.rec or {}).get('ausgabe') or {}
        if saved.get('format_id') and saved.get('format_spec'):
            index = next((i for i in range(combo.count()) if combo.itemData(i) == saved), -1)
            if index < 0:
                combo.addItem((saved.get('label') or 'Ausgabetyp')
                              + f" (gespeichert · v{saved.get('format_revision', 1)})", saved)
                index = combo.count() - 1
            combo.setCurrentIndex(index)
        elif saved.get('art'):
            index = self._ausgabe_index(combo, saved)
            if index >= 0:
                combo.setCurrentIndex(index)

        combo.setToolTip(
            "Digital: PDF/E-Mail. Brief: druckoptimiertes Layout mit "
            "Adressfeld exakt am Umschlagfenster — 'Brief ohne Fenster' "
            "druckt die Adresse im Kopf und bietet ein Adressetikett an.")
        combo.currentTextChanged.connect(
            lambda _t: self._update_preview()
            if getattr(self, "_init_done", False) else None)
        return combo


    def _ausgabe_combo_art(self):
        """Ausgabe-Combo für Aufträge: Vorbelegung aus der Auftragsart
        (auftragstypen.json 'nach_erstellung.ausgabe'), sonst global."""
        return self._ausgabe_combo()


    def _ausgabe_wahl(self):
        """Gewählte Ausgabe als Dict — {'art': 'digital'} oder
        {'art': 'brief', 'umschlag': 'din-lang', 'label': …}.
        None, wenn der Editor keine Ausgabe-Combo hat (Bestell-
        unterdokumente erben die Wahl des Auftrags)."""
        combo = getattr(self, "ausgabe", None)
        from core.dokument_ausgabe_regeln import ausgabetyp_erlaubt
        if combo is None or not ausgabetyp_erlaubt(self._ausgabe_typ_cfg()):
            return None
        return self._ausgabe_wahl_aus_combo(combo)

    @staticmethod
    def _ausgabe_wahl_aus_combo(combo):
        if isinstance(combo.currentData(),dict):
            from copy import deepcopy
            return deepcopy(combo.currentData())
        text = combo.currentText()
        if text == "Digital":
            return {"art": "digital"}
        for u in _brief_umSchlaege_geordnet():
            if text == f"Brief ({u['label']})":
                return {"art": "brief", "umschlag": u.get("key",
                       "din-lang"), "label": u.get("label", "")}
        return {"art": "digital"}


    def _ausgabe_ist_brief(self):
        """True, wenn Brief-Ausgabe gewählt ist (steuert die Nach-
        Erstellung-Option 'Jetzt drucken')."""
        w = self._ausgabe_wahl()
        return bool(w and w.get("art") == "brief")

