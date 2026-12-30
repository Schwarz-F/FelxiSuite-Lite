"""Unabhaengiger Verantwortungsbereich des Dokumenteditors (BelegdatenEditorMixin).
Methoden bleiben an derselben öffentlichen API über Mixins erreichbar.
Die Logik ist bewusst unverändert, um gespeicherte Belege zu schützen."""
import uuid
from datetime import datetime, timedelta
from copy import deepcopy
from PySide6.QtCore import QSignalBlocker
from core.berechnung import brutto_summe, compute_tax_breakdown, nachlass_betrag, nachlass_positionen
from core.doktypen import doktyp
from core.dokument_rabatt import ist_alt_belegrabatt, ist_positionsrabatt, synchronisieren, belegrabatt_basis, belegrabatt_anlegen, belegrabatte_sync
from core.positionen_bearbeitung import ist_textposition
from core.auftragstypen import wiederkehrend as _art_wiederkehrend


class BelegdatenEditorMixin:

    def _items_final(self):
        """Positionen einschließlich Textzeilen in Originalreihenfolge speichern."""
        from ui.positions_dates import period
        synchronisieren(self.items)
        belegrabatte_sync(self.items)
        zeitraum = period(self)
        positionen = []
        for it in self.items:
            if (it.get("leerzeile") or str(it.get("name", "")).strip()
                    or str(it.get("beschreibung", "")).strip()
                    or float(it.get("preis", 0) or 0) != 0):
                position = dict(it)
                if zeitraum is None or ist_textposition(it):
                    position.pop("leistungsdatum", None)
                positionen.append(position)
        return positionen

    def _brutto_fuer_editor(self, typ, items):
        alt = self.rec or {}
        gesamt = brutto_summe(items)
        if (alt.get("typ") == typ and alt.get("gesamtbetrag") is not None
                and brutto_summe(alt.get("items") or []) == gesamt):
            return alt["gesamtbetrag"]
        return gesamt


    def _summe_geaendert(self, *_):
        """Gutschein: Summenfeld wird zu genau einer Position."""
        if self.typ != "Gutschein":
            return
        try:
            betrag = round(float(self.e_summe.text().replace(",", ".")), 2)
        except ValueError:
            betrag = 0.0
        if betrag > 0:
            self.items = [{"name": "Gutschein",
                           "beschreibung": "",
                           "menge": 1, "preis": betrag, "mwst": 0.0}]
        else:
            self.items = []
        self._render()


    def _rabatt_items_entfernen(self):
        self.items = [i for i in self.items
                      if not ist_alt_belegrabatt(i)]


    def _rabatt_positionen_geaendert(self, vorher):
        """Gelöschten oder manuell geänderten Nachlass nicht neu erzeugen."""
        def nachlaesse(items):
            return [i for i in items if not ist_positionsrabatt(i) and (i.get("rabatt_manuell")
                    or ist_alt_belegrabatt(i))]
        alt, neu = nachlaesse(vorher), nachlaesse(self.items)
        if alt != neu:
            with QSignalBlocker(self.cb_rabatt), QSignalBlocker(self.e_rabatt_wert):
                self.cb_rabatt.setChecked(False)
                self.e_rabatt_wert.clear()
            for it in neu:
                it["rabatt_manuell"] = True

    def _rabatt_config(self):
        """Aktuelle Rabatt-Einstellung als dauerhafter Satz am Record:
        {'aktiv': bool, 'wert': float, 'einheit': '%'|'EUR'} oder None,
        wenn der Typ keinen Rabatt erlaubt. Dadurch reproduziert das
        spätere Bearbeiten den Rabatt exakt (Prozent = von der Basis
        abgeleitet, EUR = fester Wert)."""
        if any(it.get("rabatt_manuell") for it in self.items):
            return None  # Manuell editierter Nachlass hat Vorrang
        if self.typ == "Gutschein" or self.cfg is None:
            return None
        if not self.cfg.get("rabatt_erlaubt"):
            return None
        if not self.cb_rabatt.isChecked():
            return {"aktiv": False, "wert": 0.0, "einheit": "%"}
        try:
            wert = float(self.e_rabatt_wert.text().replace(",", "."))
        except ValueError:
            return {"aktiv": False, "wert": 0.0, "einheit": "%"}
        return {"aktiv": True, "wert": wert,
                "einheit": self.rabatt_einheit.currentText() or "%"}


    def _rabatt_sync(self, *_):
        """Rabattzeile pflegen (wie im POS: in % oder EUR). Nur Typen mit
        rabatt_erlaubt (z. B. Rechnung, Anforderung, Auftrag/Bestellung)."""
        if self.typ == "Gutschein" or self.cfg is None:
            return
        synchronisieren(self.items)
        if not self.cfg.get("rabatt_erlaubt") \
                or not self.cb_rabatt.isChecked():
            self._rabatt_items_entfernen()
            return
        try:
            wert = float(self.e_rabatt_wert.text().replace(",", "."))
        except ValueError:
            return                      # unvollständige Eingabe: nichts tun
        einheit = self.rabatt_einheit.currentText()
        # Unveränderte historisch gespeicherte Rabatt-/Steuerzeilen beim
        # Öffnen nicht nachträglich umschreiben. Änderungen an Rabatt oder
        # Steuerbasis nutzen die korrigierte, centgenaue Aufteilung.
        alt = getattr(self,"rec",None) or {}
        alt_items = alt.get("items") or []
        alt_cfg = alt.get("rabatt") or self._rabatt_aus_items(alt_items)
        def nachlass(it):return ist_alt_belegrabatt(it)
        alt_rabatte = [i for i in alt_items if nachlass(i)]
        if alt_rabatte and alt_cfg.get("aktiv") and [i for i in self.items if nachlass(i)] == alt_rabatte:
            try:
                gleich = (float(alt_cfg.get("wert",0)) == wert and
                    (alt_cfg.get("einheit")=="%") == (einheit=="%") and
                    compute_tax_breakdown(belegrabatt_basis(alt_items)) ==
                    compute_tax_breakdown(belegrabatt_basis(self.items)))
            except (ValueError,TypeError):gleich=False
            if gleich:return
        self._rabatt_items_entfernen()
        try:
            basis=belegrabatt_basis(self.items)
            gesamt = brutto_summe(basis)
            betrag = nachlass_betrag(gesamt,wert,einheit)
            name = f"Rabatt ({wert:g}%)" if einheit=="%" else "Rabatt"
            self.items.extend(nachlass_positionen(basis,betrag,name,rabatt_aufgeteilt=True))
        except ValueError:
            # Unvollständige/ungültige Eingabe wird beim Speichern gemeldet.
            pass
        self._render()


    @staticmethod
    def _rabatt_aus_items(items):
        """Rabatt-Konfiguration aus einer vorhandenen Rabatt-Position
        ableiten (ältere Records ohne rabatt-Feld): 'Rabatt (5%)' ->
        Prozent, sonst fester EUR-Wert."""
        for it in items or []:
            name = str(it.get("name", ""))
            if it.get("rabatt_manuell") or not ist_alt_belegrabatt(it):
                continue
            preis = float(it.get("preis", 0) or 0)
            if "(" in name and name.rstrip().endswith("%)"):
                try:
                    wert = float(name.split("(", 1)[1].rstrip("%)").strip()
                                 .replace(",", "."))
                    return {"aktiv": True, "wert": wert, "einheit": "%"}
                except ValueError:
                    pass
            if it.get("rabatt_aufgeteilt"):
                preis = brutto_summe([e for e in items if e.get("rabatt_aufgeteilt")])
            return {"aktiv": True, "wert": round(-preis, 2),
                    "einheit": "EUR"}
        return {"aktiv": False, "wert": 0.0, "einheit": "%"}


    def _rabatt_anwenden(self, name, betrag, mwst, basis_gesamt, prozent):
        """Append, rather than replace, a new independent full-invoice discount."""
        wert=prozent if prozent is not None else betrag
        belegrabatt_anlegen(self.items,wert,"%" if prozent is not None else "EUR")
        self._pos_refresh()


    def _anzahlungen_passend(self):
        return (self.typ == "Rechnung" and not getattr(self, "_import_modus", False)
                and not self._rechnung_ist_eingang() and not (self.cfg or {}).get("bon_only"))

    def _anzahlungen_editierbar(self):
        from core.entwurfsablage import ist_entwurf, hat_signatur
        alt = self.rec or {}
        session = getattr(self.app, "session", None)
        return (self._anzahlungen_passend() and not hat_signatur(alt)
                and (session is None or session.darf("akt_auftraege_status"))
                and not getattr(self.app, "_gesperrt", False)
                and not getattr(self.app, "_logged_out", False)
                and (not alt or (ist_entwurf(alt) and
                     (not alt.get("bezahlter_betrag") or bool(alt.get("anzahlungen"))))))

    def _anzahlungen_ui(self):
        button = getattr(self, "btn_anzahlungen", None)
        if button is None:
            return
        rows = getattr(self, "_anzahlungen", [])
        button.setVisible(self._anzahlungen_passend() or bool(rows))
        button.setEnabled(self._anzahlungen_editierbar())
        button.setToolTip("Anzahlung hinzufügen / ausgewählte Anzahlung bearbeiten" if self._anzahlungen_editierbar()
                          else "Gespeicherte Anzahlungen anzeigen; ausgestellte Rechnungen in der Zahlungsverwaltung bearbeiten")
        liste = getattr(self, "anzahlungen_liste", None)
        if liste is not None:
            liste.setVisible(self._anzahlungen_passend())
            liste.set_rows(rows)

    def _anzahlungen_brutto(self):
        if not getattr(self, "_init_done", False):
            return brutto_summe(self.items)
        return self._brutto_fuer_editor(self.typ, self._items_final())

    def _anzahlungen_uebernehmen(self, rows):
        if not self._anzahlungen_editierbar():
            self._anzahlungen_ui()
            return
        from core.beleg_regeln import anzahlungen_pruefen
        from PySide6.QtWidgets import QMessageBox
        try:
            normal, _ = anzahlungen_pruefen(rows, self._anzahlungen_brutto())
        except ValueError as exc:
            self._anzahlungen_ui()
            return QMessageBox.warning(self, "Anzahlungen", str(exc))
        self._anzahlungen = normal
        self._mark_dirty()
        self._render()

    def _positionsdatum_dialog(self, *_):
        from ui.positions_dates import pick_position_date
        rows = {i.row() for i in self.table.selectedIndexes()}
        if len(rows) != 1:
            return
        row = next(iter(rows))
        if row >= len(self.items):
            index = self._anzahlung_position_index(row)
            if index is not None and self._anzahlungen_editierbar():
                self.anzahlungen_liste.change_date(index, dialog_parent=self)
        else:
            pick_position_date(self, row, self._pos_refresh, allow_common=True)

    def _anzahlung_position_index(self, zeile):
        table = self.table
        start = getattr(table, "_deposit_start", len(self.items))
        index = zeile - start
        if (start != len(self.items) or getattr(table, "_deposit_rows", []) != self._anzahlungen
                or not 0 <= index < len(self._anzahlungen)):
            return None
        return index

    def _anzahlung_position_bearbeiten(self, zeile=None):
        if not self._anzahlungen_editierbar():
            return
        if zeile is None:
            rows = {i.row() for i in self.table.selectedIndexes()}
            zeile = next(iter(rows)) if len(rows) == 1 else -1
        index = self._anzahlung_position_index(zeile)
        if zeile >= len(self.items) and index is None:
            return
        self.anzahlungen_liste._edit(index if index is not None else -1, dialog_parent=self)

    def _anzahlung_position_entfernen(self, zeile):
        if not self._anzahlungen_editierbar():
            return
        index = self._anzahlung_position_index(zeile)
        if index is not None:
            self.anzahlungen_liste.remove_index(index, dialog_parent=self)

    def _anzahlung_doppelklick(self, item):
        if item.row() >= len(self.items):
            self._anzahlung_position_bearbeiten(item.row())

    def _anzahlungen_anwenden(self, record, *, preview=False):
        rows = getattr(self, "_anzahlungen", [])
        if not rows and not (getattr(self, "rec", None) or {}).get("anzahlungen"):
            return
        if not self._anzahlungen_editierbar():
            if rows and (not self.rec or (self.rec.get("entwurf") or self.rec.get("status") == "entwurf")):
                if not preview:
                    raise ValueError("Anzahlungen erfordern eine Ausgangsrechnung und die Berechtigung f\u00fcr Teilzahlungen.")
            elif record.get("typ") == "Rechnung" and self.rec:
                record["anzahlungen"] = deepcopy(rows)
                record["bezahlter_betrag"] = self.rec.get("bezahlter_betrag", 0)
            return
        from core.beleg_regeln import anzahlungen_pruefen
        try:
            normal, paid = anzahlungen_pruefen(rows, record.get("gesamtbetrag", 0))
        except ValueError:
            if preview:
                record["anzahlungen"] = []
                record["bezahlter_betrag"] = 0.0
                return
            raise
        record["anzahlungen"] = normal
        record["bezahlter_betrag"] = paid
        if paid and record.get("status") != "entwurf":
            record["status"] = "bezahlt" if paid >= record["gesamtbetrag"] else "teilweise"

    def _pseudo_record(self):
        """Aktueller Editorzustand als Pseudo-Beleg, damit die Live-
        Vorschau die ECHTE Vorlagen-Weiche nutzt (Auftrag, Abonnement,
        Gutschein, Lieferschein, ... statt Approximation)."""
        # Pro-Beleg Footer-Override (aus Word adoptiert) hat Vorrang
        # vor dem globalen Text aus den Einstellungen.
        footer = (getattr(self, "_word_footer_override", None)
                  or self.app.get_footer_text())
        bem = self.t_bemerkung.toPlainText().strip()
        if bem:
            footer = bem + ("\n" + footer if footer else "")
        art = (self.auftragsart.currentText()
               if self.auftragsart is not None else None)
        vorher = self.rec or {}
        pseudo = {**vorher, "typ": self.typ,
                "formular_werte": self._formular_werte(),
                "formular_datensaetze": self._formular_datensaetze(),
                "anhaenge": self.anhaenge_editor.eintraege() if hasattr(self, "anhaenge_editor") else [],
                "rechnungsnummer": self.e_nummer.text().strip(),
                "betreff": self.e_betreff.text().strip(),
                "datum": vorher.get("datum") or datetime.now().strftime("%d.%m.%Y"),
                "faellig": (self._faelligkeitsdatum(self.cfg, vorher.get("datum"))
                             if vorher.get("entwurf") or vorher.get("status")=="entwurf"
                             else vorher.get("faellig") if self.rec
                             else self._faelligkeitsdatum(self.cfg)),
                "bestellnr": self.bestellnr,
                "rechnung_fuer": self.rechnung_fuer,
                "auftragsart": art,
                "abo": ({"intervall": self.abo_intervall.currentText(),
                         "ende": self.e_abo_ende.text().strip() or None,
                         "abrechnung_tag": (
                             self.e_abo_tag.value()
                             if self.e_abo_tag.value() > 0 else None)}
                        if art and _art_wiederkehrend(art) else None),
                "empfaenger": (self._reisekosten_empfaenger()
                               if self.typ == "Reisekostenabrechnung"
                               else self._empfaenger()),
                "items": self._items_final(),
                "footer_notes": footer,
                "global_footer_override":
                    getattr(self, "_word_footer_override", None) or "",
                "pdf_unterschrift": bool(self.cfg.get(
                    "unterschrift", False)),
                "pdf_preise": bool(self.cfg.get(
                    "preise_anzeigen", True)),
                # In Word geänderter Titel -> auch in der Live-Vorschau
                # zeigen (pdf_service rendert sonst weiterhin den
                # Typ-Titel, z. B. 'Brief' statt 'Onkel Best')
                "pdf_titel_override": (getattr(self, "_word_titel", None)
                                        or vorher.get("pdf_titel_override")),
                "zahlung": self._zahlung(),
                "skonto": self._skonto_config()
                if self.typ == "Rechnung" else None,
                "status": vorher.get("status") or "ausgestellt"}
        if self.typ == "Rechnung":
            pseudo.update(self._rechnungsangaben_daten(pseudo["rechnungsnummer"]))
        if self.typ == "Rechnung" and not getattr(self, '_import_modus', False):
            pseudo['beleg_richtung'] = self.rechnung_richtung.currentData() or 'ausgang'
            pseudo['buchungsart'] = ('betriebsausgabe' if pseudo['beleg_richtung'] == 'eingang'
                                    else 'umsatz')
            if pseudo['beleg_richtung'] == 'eingang':
                angaben=self._kreditor_angaben();pseudo.update(angaben);pseudo["faellig"]=self._kreditor_faellig(angaben)
        # Dieselben Positionswerte wie in der endgültigen Belegausgabe.
        # Der Designer wurde zuvor mit leerer Gesamtsumme gestartet,
        # obwohl die Belegvorschau rechts bereits einen Betrag zeigte.
        try:
            pseudo['gesamtbetrag'] = self._brutto_fuer_editor(self.typ, pseudo['items'])
        except ValueError:
            pseudo['gesamtbetrag'] = vorher.get('gesamtbetrag')
        self._anzahlungen_anwenden(pseudo, preview=True)
        # WICHTIG: Historisches Logo und Firmenanschrift des gespeicherten
        # Belegs haben Vorrang vor dem aktuell ausgewählten Firmenprofil.
        # Die Bilddatei wird erst beim Starten des Editors in den Snapshot
        # übernommen, nicht bei jedem PDF-Vorschau-Refresh eingelesen.
        if isinstance((self.rec or {}).get('firma_snapshot'), dict):
            pseudo['firma_snapshot'] = dict(self.rec['firma_snapshot'])
        for key in ('reportlab_dokument_spec', 'reportlab_dokument_quellvorlage', 'reportlab_original_pdf',
                    'reportlab_original_pdf_vor_firmenwechsel'):
            pseudo.pop(key, None)
        if self._reportlab_dokument_spec is not None:
            pseudo['reportlab_dokument_spec'] = self._reportlab_dokument_spec
        native_pdf = getattr(self, '_reportlab_original_pdf', None)
        if native_pdf and self._reportlab_dokument_spec is None:
            pseudo['reportlab_original_pdf'] = native_pdf
        if self.typ == "Reisekostenabrechnung":
            from core.reisekosten_buchung import reisekosten_betrag
            pseudo["gesamtbetrag"] = reisekosten_betrag(pseudo["formular_werte"])
            pseudo["buchungsart"] = "betriebsausgabe"
            pseudo["faellig"] = None
        # Brief-Ausgabe: Live-Vorschau zeigt das druckoptimierte
        # Layout (mit Adressfeld je Umschlag).
        ausgabe = self._ausgabe_wahl()
        if ausgabe:
            pseudo["ausgabe"] = ausgabe
            if ausgabe.get("art") == "brief":
                pseudo["umschlag"] = ausgabe.get("umschlag", "din-lang")
        session = getattr(self.app, "session", None)
        if session and not vorher:
            from integrations.reportlab_designer.vendor.issuer import session_issuer
            pseudo["ersteller"] = pseudo["bearbeiter"] = session_issuer(session)
        return pseudo


    def _skonto_config(self):
        """Skonto-Einstellung des Editors (nur Rechnung) oder None."""
        if self.typ != "Rechnung" or not self.cb_skonto.isChecked():
            return None
        try:
            prozent = float(self.e_skonto_prozent.text()
                            .replace(",", "."))
        except ValueError:
            prozent = 0.0
        try:
            tage = int(self.e_skonto_tage.text())
        except ValueError:
            tage = 14
        if prozent <= 0:
            return None
        return {"prozent": prozent, "tage": max(tage, 1)}


    def _reisekosten_empfaenger(self):
        """Reisekosten sind eigene Unternehmensausgaben, nicht Kundenumsatz."""
        fir = self.app.get_company_data() or {}
        adr = fir.get("adresse_zeilen") or []
        if not adr:
            adr = [str(fir.get(k, "")) for k in ("strasse", "plz", "ort") if fir.get(k)]
        return {"name": fir.get("name", ""), "quelle": "unternehmen",
                "objekt_id": fir.get("id", ""),
                "adresse_zeilen": adr, "email": fir.get("email", ""),
                "telefon": fir.get("telefon", ""), "kundennr": ""}


    def _empfaenger(self):
        quelle = getattr(self, "_empfaenger_quelle", "kunden")
        result = {"name": self.name_combo.currentText().strip(),
                "quelle": quelle,
                "objekt_id": (getattr(self, "_empfaenger_auswahl_id", "")
                              or (self.e_kundennr.text().strip() if quelle == "unternehmen" else "")),
                "kundennr": ("" if quelle == "unternehmen" else self.e_kundennr.text().strip()),
                "adresse_zeilen": [l for l in
                                   self.t_adresse.toPlainText().splitlines()
                                   if l.strip()],
                "email": self.e_email.text().strip(),
                "telefon": self.e_telefon.text().strip()}
        if quelle=="lieferanten":
            result["lieferantennr"]=result["kundennr"]
            ausgew=getattr(self,"_lieferant_auswahl",None) or {}
            if (ausgew.get("name"),ausgew.get("lieferantennr"))==(result["name"],result["lieferantennr"]) and ausgew.get("objekt_id"):
                for key in ("objekt_id","lieferant_quelle","lieferant_quelle_id","ustid"):
                    if ausgew.get(key):result[key]=ausgew[key]
            else:result["objekt_id"]=""
        return result


    def _kreditor_angaben(self):
        if not self._rechnung_ist_eingang() or getattr(self,"_import_modus",False):return {}
        return {"originalbelegnummer":self.rechnung_originalnr.text().strip(),"originalbelegdatum":self.rechnung_originaldatum.text(),
                "eingangsdatum":self.rechnung_eingangsdatum.text(),"original_faellig":self.rechnung_faelligdatum.text(),
                "kostenkategorie":self.rechnung_kostenkategorie.text().strip(),"zahlungsreferenz":self.rechnung_zahlungsreferenz.text().strip(),"erfassung_fremdrechnung":True}


    def _kreditor_faellig(self,angaben):
        if self.rec and not (self.rec.get("entwurf") or self.rec.get("status")=="entwurf"):
            return self.rec.get("faellig")
        return angaben.get("original_faellig") or (self._faelligkeitsdatum(self.cfg,angaben["originalbelegdatum"]) if angaben.get("originalbelegdatum") else None)


    def _zahlungsdetails_konten_laden(self):
        """Alle Firmenkonten zur Auswahl anbieten (auch Bestandsbelege)."""
        if not hasattr(self, "zahlungs_konto"):
            return
        aktuell = self.zahlungs_konto.currentData()
        vorher = self.rec or {}
        snapshot = vorher.get("firma_snapshot") or {}
        try:
            konten = (snapshot.get("konten") or []) if vorher.get("unternehmen_profil") else self.app._collect_konten()
        except Exception:
            konten = []
        with QSignalBlocker(self.zahlungs_konto):
            self.zahlungs_konto.clear()
            for konto in konten:
                iban = str(konto.get("iban") or "")
                if iban:
                    label = (konto.get("name") or konto.get("bank") or "Bankkonto") + " · " + iban[-8:]
                    self.zahlungs_konto.addItem(label, dict(konto))
            ziel = str((aktuell or {}).get("iban") or (vorher.get("zahlung") or {}).get("primaer_iban") or "")
            if ziel:
                idx = next((i for i in range(self.zahlungs_konto.count())
                            if (self.zahlungs_konto.itemData(i) or {}).get("iban") == ziel), -1)
                if idx >= 0:
                    self.zahlungs_konto.setCurrentIndex(idx)


    def _zahlungsdetails_aktualisieren(self, *_):
        """Zahlungsabhängigkeiten sind pro Dokumenttyp modular konfigurierbar."""
        if not hasattr(self, "zahlungs_details"):
            return
        from core.formular_eingaben import zahlungsregel
        cfg = self._ausgabe_typ_cfg()
        aktiv = [m for m, cb in self.method_checks.items() if cb.isChecked()]
        qr = any(zahlungsregel(cfg, m)["girocode"] for m in aktiv)
        # Girocode benötigt eine IBAN: Kontoauswahl bei QR automatisch anbieten.
        konto = qr or any(zahlungsregel(cfg, m)["konto"] for m in aktiv)
        label = self.zahlungs_details.layout().labelForField(self.zahlungs_konto)
        self.zahlungs_konto.setVisible(konto)
        if label is not None:
            label.setVisible(konto)
        self.zahlungs_girocode.setVisible(qr)
        paypal="PayPal" in aktiv
        for name in ("zahlungs_paypal_email","zahlungs_paypal_link","zahlungs_paypal_qr"):
            field=getattr(self,name,None)
            if field is not None:
                field.setVisible(paypal)
                label=self.zahlungs_details.layout().labelForField(field)
                if label is not None:label.setVisible(paypal)
        self.zahlungs_details.setVisible(konto or qr or paypal)


    def _zahlung(self):
        zahlung_cfg = self._aktive_formular_cfg() if self.typ == "Bestellung" else self.cfg
        if zahlung_cfg.get("zahlung") == "keine":
            return None
        vorher = self.rec or {}
        methoden = [m for m, cb in self.method_checks.items()
                    if cb.isChecked()]
        from core.formular_eingaben import zahlungsregel
        giro_erlaubt = any(zahlungsregel(zahlung_cfg, m)['girocode'] for m in methoden)
        konto_gewaehlt = giro_erlaubt or any(zahlungsregel(zahlung_cfg, m)['konto'] for m in methoden)
        selected = self.zahlungs_konto.currentData() if konto_gewaehlt else None
        konten_beleg = [selected] if selected and selected.get("iban") else []
        return {"methoden": methoden, "andere_text": "",
                "konten": konten_beleg,
                "primaer_iban": selected.get("iban") if selected else None,
                "girocode_anzeigen": bool(giro_erlaubt and self.zahlungs_girocode.isChecked()),
                "qr_auf_bon": bool(giro_erlaubt and self.zahlungs_girocode.isChecked()),
                **({"paypal_email": self.zahlungs_paypal_email.text().strip(),
                    "paypal_link":self.zahlungs_paypal_link.text().strip(),
                    "paypal_qr_anzeigen":self.zahlungs_paypal_qr.isChecked()} if "PayPal" in methoden and hasattr(self,"zahlungs_paypal_email") else {})}


    def _faelligkeitsdatum(self, typ_cfg, ausstellungsdatum=None):
        if typ_cfg.get("faellig_tage") is None:
            return None
        try:
            tage = int(self.e_zahlungsziel.text())
        except ValueError:
            tage = 14
        datum = datetime.now()
        if ausstellungsdatum:
            for fmt in ("%d.%m.%Y","%Y-%m-%d"):
                try:
                    datum=datetime.strptime(str(ausstellungsdatum),fmt)
                    break
                except ValueError:
                    continue
        return (datum + timedelta(days=tage)).strftime("%d.%m.%Y")


    def _build_record(self, typ, nummer, zahlung, status_override=None):
        from app import company_data_to_storage
        items = self._items_final()
        compute_tax_breakdown(items)
        gesamt = self._brutto_fuer_editor(typ, items)
        if typ == "Reisekostenabrechnung":
            from core.reisekosten_buchung import reisekosten_betrag
            gesamt = reisekosten_betrag(self._formular_werte())
        bezahlt_typen = {"Kassenbon", "Quittung"}
        typ_cfg = doktyp(typ)
        vorher = self.rec or {}
        gleicher_typ = vorher.get("typ")==typ
        entwurf = bool(vorher.get("entwurf") or vorher.get("status")=="entwurf")
        unveraenderter_beleg = gleicher_typ and (entwurf or typ=="Rechnung"
                                                 or not self.cfg.get("bearbeiten_storno_pflicht"))
        ausstellungsdatum = (vorher.get("datum") if unveraenderter_beleg else None) or datetime.now().strftime("%d.%m.%Y")
        faellig = (vorher.get("faellig") if unveraenderter_beleg and not entwurf
                   else self._faelligkeitsdatum(typ_cfg,ausstellungsdatum))
        bem = self.t_bemerkung.toPlainText().strip()
        footer = (getattr(self, "_word_footer_override", None)
                  or self.app.get_footer_text())
        if bem:
            footer = bem + ("\n" + footer if footer else "")
        status = status_override or typ_cfg.get("status_neu", "ausgestellt")
        record = {"id": uuid.uuid4().hex, "rechnungsnummer": nummer,
                "betreff": self.e_betreff.text().strip(),
                "formular_werte": self._formular_werte(),
                "formular_datensaetze": self._formular_datensaetze(),
                "anhaenge": list(getattr(self, "_gesicherte_anhaenge", (self.rec or {}).get("anhaenge", []))),
                "typ": typ,
                "beleg_richtung": typ_cfg.get("beleg_richtung", "ausgang"),
                "firma_snapshot": (deepcopy(vorher["firma_snapshot"])
                    if isinstance(vorher.get("firma_snapshot"),dict) and vorher["firma_snapshot"]
                    else company_data_to_storage(self.app.get_company_data())),
                "empfaenger": (self._reisekosten_empfaenger()
                               if typ == "Reisekostenabrechnung"
                               else self._empfaenger()),
                "items": items,
                "footer_notes": footer, "bemerkung": bem,
                "freitext": "",   # Textzeilen sind reguläre Positionen
                "pdf_unterschrift": bool(self.cfg.get(
                    "unterschrift", False)),
                "pdf_preise": bool(self.cfg.get(
                    "preise_anzeigen", True)),
                "datum": ausstellungsdatum,
                "uhrzeit": (vorher.get("uhrzeit") if unveraenderter_beleg else None)
                           or datetime.now().strftime("%H:%M:%S"),
                "faellig": faellig,
                "buchungsart": ("betriebsausgabe" if typ == "Reisekostenabrechnung" or typ_cfg.get("beleg_richtung") == "eingang" else "umsatz"),
                "kostenkategorie": ("Reisekosten" if typ == "Reisekostenabrechnung" else ""),
                "gesamtbetrag": 0.0 if typ == "Lieferschein" else gesamt,
                "bezahlter_betrag": gesamt if typ in bezahlt_typen
                else 0.0,
                "status": status, "mahnstufe": 0, "mahnungen": [],
                "pdf_pfad": None, "zahlung": zahlung,
                "skonto": self._skonto_config() if typ == "Rechnung"
                else None,
                "rabatt": self._rabatt_config(),
                "bestellnr": self.bestellnr,
                "rechnung_fuer": getattr(self, "rechnung_fuer", "") or "",
                "global_footer_override":
                    getattr(self, "_word_footer_override", None) or ""}
        if vorher.get("unternehmen_profil"):
            record["unternehmen_profil"] = vorher["unternehmen_profil"]
        if typ == "Rechnung" and not getattr(self, '_import_modus', False):
            direction = self.rechnung_richtung.currentData() or 'ausgang'
            record['beleg_richtung'] = direction
            record['buchungsart'] = 'betriebsausgabe' if direction == 'eingang' else 'umsatz'
            if direction == 'eingang':
                angaben=self._kreditor_angaben();record.update(angaben);record["faellig"]=self._kreditor_faellig(angaben)
                alt=(vorher.get("empfaenger") or {})
                if alt.get("quelle") not in (None,"lieferanten") and alt.get("kundennr"):
                    record["empfaenger_legacy_referenz"]={k:str(alt.get(k) or "") for k in ("quelle","kundennr","objekt_id")}
                elif vorher.get("empfaenger_legacy_referenz"):
                    record["empfaenger_legacy_referenz"]=deepcopy(vorher["empfaenger_legacy_referenz"])
        # Ausgabe-Art (Digital/Brief+Umschlag) mitführen — steuert das
        # Brief-Layout beim Rendern UND den Nach-Erstellung-Dialog
        # (Druck-Option bei Brief-Optimierung).
        ausgabe = self._ausgabe_wahl()
        if ausgabe:
            record["ausgabe"] = ausgabe
            if ausgabe.get("art") == "brief":
                record["umschlag"] = ausgabe.get("umschlag", "din-lang")
        # Word-Roundtrip: in Word geänderter Titel + eingefügte Bilder
        # mit in den Record geben (nur wenn tatsächlich vorhanden).
        if getattr(self, "_word_titel", None):
            record["pdf_titel_override"] = self._word_titel
        if getattr(self, "_word_bilder", None):
            from services.word_import import _b64 as _wb64
            record["bilder"] = [
                {"name": n,
                 "daten_b64": d if isinstance(d, str) else _wb64(d),
                 "typ": "word"}
                for n, d in self._word_bilder]
        # Per-document layout is a snapshot, never a global template edit.
        if self._reportlab_dokument_spec is not None and not (self.cfg or {}).get('bon_only'):
            record['reportlab_dokument_spec'] = self._reportlab_dokument_spec
            if getattr(self, '_reportlab_dokument_quellvorlage', None):
                record['reportlab_dokument_quellvorlage'] = self._reportlab_dokument_quellvorlage
        native_pdf = getattr(self, '_reportlab_original_pdf', None)
        if native_pdf and not (self.cfg or {}).get('bon_only') and self._reportlab_dokument_spec is None:
            record['reportlab_original_pdf'] = native_pdf
        importdaten = getattr(self, "_import_daten", None)
        if importdaten:
            record["beleg_richtung"] = importdaten["beleg_richtung"]
            record["buchungsart"] = "betriebsausgabe" if importdaten["beleg_richtung"] == "eingang" else "umsatz"
            record["originalbelegnummer"] = importdaten.get("quellnummer", "")
            record["import_quelle"] = getattr(self, "_gesicherte_importquelle", {})
            if importdaten.get("e_rechnung"):
                e_rechnung = importdaten["e_rechnung"]
                record["e_rechnung_import"] = e_rechnung
                if typ != "Rechnung":
                    record["kaeuferreferenz"] = e_rechnung.get("kaeuferreferenz", "")
                bezahlt = e_rechnung.get("vorauszahlung", 0)
                if bezahlt > 0 and record["gesamtbetrag"] > 0:
                    record["bezahlter_betrag"] = bezahlt
                    record["status"] = "bezahlt" if bezahlt >= record["gesamtbetrag"] else "teilweise"
            if importdaten["beleg_richtung"]=="eingang":
                record["erfassung_fremdrechnung"]=True
                record["originalbelegdatum"]=importdaten.get("datum","")
                record["original_faellig"]=importdaten.get("faellig","")
            if importdaten.get("datum"):
                record["datum"] = importdaten["datum"]
                if typ_cfg.get("faellig_tage") is not None:
                    record["faellig"] = self._faelligkeitsdatum(typ_cfg,importdaten["datum"])
            if importdaten.get("faellig"):
                record["faellig"] = importdaten["faellig"]
        if typ == "Rechnung" and self.typ == "Rechnung":
            record.update(self._rechnungsangaben_daten(nummer))
        self._anzahlungen_anwenden(record)
        from core.reisekosten_buchung import normalisiere_finanzbeleg
        session = getattr(self.app, 'session', None)
        if session:
            old = self.rec or {}
            from integrations.reportlab_designer.vendor.issuer import session_issuer
            name = session_issuer(session)
            record['ersteller'] = old.get('ersteller') or (name if not old else '')
            keys = ("betreff", "formular_werte", "formular_datensaetze", "empfaenger",
                    "items", "bemerkung", "zahlung", "rabatt", "ausgabe", "leistungsdatum",
                    "leistungszeitraum_von", "leistungszeitraum_bis", "rechnungsnummer",
                    "typ", "faellig", "skonto", "beleg_richtung", "anhaenge", "anzahlungen",
                    "reportlab_dokument_spec", "pdf_titel_override")
            modified = not old or (getattr(self, "_dirty", True)
                                   and any(record.get(k) != old.get(k) for k in keys))
            record['bearbeiter'] = name if modified else old.get('bearbeiter','')
        vertragsfolge = getattr(self, "_vertrags_folge", None)
        if vertragsfolge is not None and typ == self.typ:
            # Automatische Unterdokumente behalten wie sonst ihre
            # Auftragsnummer, statt einen zweiten direkten Vertragslink.
            from services.vertragsfolgen import folgelink_anwenden
            folgelink_anwenden(vertragsfolge, record, self.app)
        elif (self.rec or {}).get("vertragsbezug"):
            from services.vertragsfolgen import bestehender_folgelink_anwenden
            bestehender_folgelink_anwenden(self.rec, record, self.app)
        return normalisiere_finanzbeleg(record)

    def _render(self):
        if self.cfg and self.cfg.get("rabatt_erlaubt"):
            synchronisieren(self.items)
        # Rabattzeile aktuell halten (Mengen-/Positionsänderungen ändern
        # die Rabattbasis); Guard gegen Rekursion über _rabatt_sync
        if (getattr(self, "cb_rabatt", None) is not None
                and self.typ != "Gutschein"
                and self.cfg is not None
                and self.cfg.get("rabatt_erlaubt")
                and self.cb_rabatt.isChecked()
                and not any(it.get("rabatt_manuell") for it in self.items)
                and not getattr(self, "_in_rabatt_sync", False)):
            self._in_rabatt_sync = True
            try:
                self._rabatt_sync()
            finally:
                self._in_rabatt_sync = False
        belegrabatte_sync(self.items)
        self._pos_render_table()
        try:
            steuergruppen = compute_tax_breakdown(self.items)
        except ValueError as exc:
            self.lbl_netto.clear()
            self.lbl_mwst.clear()
            self.lbl_total.setText(str(exc))
            return
        brutto = sum(g["brutto"] for g in steuergruppen)
        netto = sum(g["netto"] for g in steuergruppen)
        self.lbl_netto.setText(f"Netto: {netto:.2f} EUR")
        self.lbl_mwst.setText(
            "MwSt: " + "  +  ".join(
                f"{g['mwst']:.2f} EUR ({g['rate']:g}%)"
                for g in reversed(steuergruppen))
            if steuergruppen else "MwSt: 0.00 EUR")
        total_text = f"Gesamt: {brutto:.2f} EUR"
        if getattr(self, "_anzahlungen", []) and self._anzahlungen_editierbar():
            from core.beleg_regeln import anzahlungen_pruefen
            try:
                _, bezahlt = anzahlungen_pruefen(self._anzahlungen, self._brutto_fuer_editor(self.typ, self._items_final()))
                from core.beleg_regeln import zahlungssaldo
                label, saldo = zahlungssaldo(brutto, bezahlt)
                total_text += f"  |  {label}: {saldo:.2f} EUR"
            except ValueError:
                total_text += "  |  Anzahlungen pr\u00fcfen"
        self.lbl_total.setText(total_text)
        self._anzahlungen_ui()
        self._update_preview()

