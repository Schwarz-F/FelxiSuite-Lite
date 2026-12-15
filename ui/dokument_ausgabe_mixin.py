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
            self.btn_bon_prev.setVisible(not nur_bon)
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
        self._ausgabe_ui_aktualisieren()
        b = getattr(self, "b_word", None)
        if b is None:
            return
        from core.doktypen import word_bearbeitbar
        sichtbar = bool(word_bearbeitbar(self.typ)) and not (self.cfg or {}).get("bon_only")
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
            is_reportlab = _engine({"typ":self.typ,
                                    "auftragsart": self.auftragsart.currentText()
                                        if getattr(self, "auftragsart", None) is not None else None}) == "reportlab"
            btn_doc.setVisible(bool(is_reportlab and not (self.cfg or {}).get("bon_only")
                                    and self.typ not in ('Kassenbon','Kassenbeleg','Z-Bon','Z-Bericht')))


    def _ausgabe_combo(self):
        """Ausgabe-Combo (Digital / Brief je Umschlag inkl. 'ohne
        Fenster'). Vorbelegung: NACH_ERSTELLUNG des Dokumenttyps
        (Dokumente-Tab), sonst die globale Einstellung. Jede Änderung
        aktualisiert die Live-Vorschau sofort (Brief-Layout vs.
        Standard)."""
        umschlaege = ["Digital"] \
            + [f"Brief ({u['label']})"
               for u in _brief_umSchlaege_geordnet()]
        combo = QComboBox()
        combo.addItems(umschlaege)
        from ui.ausgabetypen_dialog import output_library
        from integrations.reportlab_designer.vendor.output_formats import output_choice
        library=output_library()
        for meta in library.liste():
            doc=library.hole(meta['id'])
            # Unchanged system choices retain their existing rendering path.
            if doc['spec']['output_format'].get('builtin_key') and doc['revision']==1:
                continue
            index=combo.findText(meta['name'])
            if index<0:
                combo.addItem(meta['name'],output_choice(doc))
            else:combo.setItemData(index,output_choice(doc))
        vorwahl = ""
        try:
            ne = (self.cfg or {}).get("nach_erstellung") or {}
            vorwahl = str(ne.get("ausgabe") or "")
        except Exception:
            vorwahl = ""
        if not vorwahl:
            vorwahl = str(load_settings(include_secrets=False).get("ausgabe_vorbelegung",
                                              "Digital"))
        if vorwahl in umschlaege:
            combo.setCurrentText(vorwahl)
        elif combo.findText(vorwahl)>=0:combo.setCurrentText(vorwahl)
        # Der Typ kann einen registrierten Standard-Ausgabetyp vorgeben.
        # Die Wahl des konkreten, bereits gespeicherten Dokuments hat Vorrang.
        standard = (self.cfg or {}).get("ausgabetyp_standard")
        if standard and not (self.rec or {}).get("ausgabe"):
            if standard == "Digital":
                combo.setCurrentText("Digital")
            else:
                for i in range(combo.count()):
                    data = combo.itemData(i)
                    if isinstance(data, dict) and data.get("format_id") == standard:
                        combo.setCurrentIndex(i)
                        break
        saved=(self.rec or {}).get('ausgabe') or {}
        if saved.get('format_id') and saved.get('format_spec'):
            index=next((i for i in range(combo.count()) if isinstance(combo.itemData(i),dict)
                        and combo.itemData(i).get('format_id')==saved['format_id']),-1)
            if index<0 or combo.itemData(index).get('format_revision')!=saved.get('format_revision'):
                combo.addItem((saved.get('label') or 'Ausgabetyp')+f" (gespeichert · v{saved.get('format_revision',1)})",saved);index=combo.count()-1
            combo.setCurrentIndex(index)
        elif saved.get('art')=='digital':combo.setCurrentText('Digital')
        elif saved.get('art')=='brief':
            for u in _brief_umSchlaege_geordnet():
                if u.get('key')==saved.get('umschlag'):combo.setCurrentText(f"Brief ({u['label']})")
        if saved.get('art') and not saved.get('format_id') and isinstance(combo.currentData(),dict) and combo.currentData().get('format_id'):
            combo.addItem(combo.currentText()+' (bisherige Ausgabe)',saved)
            combo.setCurrentIndex(combo.count()-1)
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
        combo = self._ausgabe_combo()
        if (self.rec or {}).get('ausgabe'):return combo
        try:
            from core.auftragstypen import auftragsart_cfg
            art = (self.auftragsart.currentText()
                   if getattr(self, "auftragsart", None) is not None
                   else "")
            ne = (auftragsart_cfg(art) or {}).get("nach_erstellung") or {}
            vorwahl = str(ne.get("ausgabe") or "")
            if vorwahl and combo.findText(vorwahl) >= 0:
                combo.setCurrentText(vorwahl)
        except Exception:
            pass
        return combo


    def _ausgabe_wahl(self):
        """Gewählte Ausgabe als Dict — {'art': 'digital'} oder
        {'art': 'brief', 'umschlag': 'din-lang', 'label': …}.
        None, wenn der Editor keine Ausgabe-Combo hat (Bestell-
        unterdokumente erben die Wahl des Auftrags)."""
        combo = getattr(self, "ausgabe", None)
        from core.dokument_ausgabe_regeln import ausgabetyp_erlaubt
        if combo is None or not ausgabetyp_erlaubt(self._ausgabe_typ_cfg()):
            return None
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

