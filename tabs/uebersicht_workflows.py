"""Auftrags-Workflow-Aktionen der Beleguebersicht.

Die Klasse enthaelt weder eigenen QWidget-Zustand noch einen Datenbankcache.
Sie verwendet die bestehenden Methoden der UebersichtTab sowie die
konfigurierbaren Workflow-Regeln aus core.workflow.
"""
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QMessageBox, QInputDialog, QDialog,
                               QDialogButtonBox, QVBoxLayout, QLabel,
                               QTableWidget, QTableWidgetItem, QAbstractItemView)

from core.storage import save_belege, next_lieferscheinnr
from ui.sizing import editable_columns


class UebersichtWorkflows:
    def _sel_beleg(self):
        """Aktuell markierten Beleg (auch aus der Angebots-/LS/LN-Logik)."""
        recs = self._get_selected_belege(quiet=True)
        return recs[0] if recs else None

    def reisevertrag_aus_planung(self):
        from ui.reisevertrag_workflow import reisevertrag_aus_planung

        auswahl = self._get_selected_belege(quiet=True)
        return reisevertrag_aus_planung(self.app, auswahl[0] if len(auswahl) == 1 else None, self)

    def workflow_fortschritt(self):
        """EINFACHER Workflow-Button: leitet nach Bestätigung den
        nächsten offenen Schritt ein (dynamisch aus core.workflow):

        - Angebot:          Bestellung anlegen (Annahme)
        - Bestellung:       Bestellbestätigung (falls fehlend), dann
                            Lieferschein/Leistungsnachweis (bei beiden
                            Arten: Auswahldialog), dann Rechnung
                            (nur mit Mutterdokument), dann Quittung
        - LS/LN:            Rechnung ausstellen
        - Rechnung:         Quittung / Mahnung

        Rückfragen (LS vs. LN, Mutterdokumentwahl) kommen aus dem
        Workflow bzw. den Positionen — keine fest codierte Liste."""
        if getattr(self, "_vertragszeile_auswahl", lambda: None)():
            session = getattr(self.app, "session", None)
            if session is None or session.darf_aktion("auftraege.workflow"):
                return self.vertragsakte_oeffnen()
            return
        from core.workflow import (workflow_fuer, workflow_naechster_schritt,
                                   auto_dokumente, aktive_auftragskinder,
                                   quittungs_restbetrag)
        rec = self._sel_beleg()
        if not rec:
            return QMessageBox.information(
                self, "Workflow", "Bitte einen Beleg auswählen.")

        if rec.get("typ") == "Reiseplanung":
            # Der normale Auftragseditor übernimmt die ausgewählte Planung
            # als Reisevertragsquelle, auch wenn Angaben noch fehlen.
            if len(self._get_selected_belege(quiet=True)) == 1 and self._vertraege_erlaubt(erstellen=True):
                return self.neue_bestellung()
            return self.reisevertrag_aus_planung()

        def _schritt_fragen(s):
            """Bestätigung des nächsten Schritts (mit Beschreibung)."""
            beschreibung = s.get("beschreibung") \
                or f"{len(rec.get('items') or [])} Position(en)" \
                if s["typ"] in ("Lieferschein", "Leistungsnachweis") \
                else (s.get("beschreibung") or "")
            text = (f"Nächster Workflow-Schritt für "
                    f"{rec.get('typ', '')} "
                    f"{rec.get('rechnungsnummer', '')}:\n\n"
                    f"→ {s['typ']}"
                    + (f" ({beschreibung})" if beschreibung else ""))
            return QMessageBox.question(
                self, "Workflow", text,
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes) == QMessageBox.Yes


        schritt = workflow_naechster_schritt(
            rec, self.app.belege_records)
        if not schritt:
            return QMessageBox.information(
                self, "Workflow",
                f"Kein offener Workflow-Schritt für "
                f"{rec.get('typ', '')} "
                f"{rec.get('rechnungsnummer', '')} — alle Schritte sind "
                "erledigt oder nicht möglich.")

        typ = rec.get("typ", "")
        s_typ = schritt["typ"]
        if not _schritt_fragen(schritt):
            return
        aktuell = self._sel_beleg()
        if (aktuell is not rec or not any(r is rec for r in self.app.belege_records)
                or workflow_naechster_schritt(rec, self.app.belege_records) != schritt):
            return QMessageBox.information(self, "Workflow",
                "Der ausgewählte Vorgang wurde inzwischen geändert. Bitte erneut auswählen.")

        ergebnis = None
        if typ == "Bestellung":
            wf = workflow_fuer(rec.get("auftragsart") or "Bestellung")
            if s_typ in auto_dokumente(rec.get("auftragsart") or "Bestellung"):
                # Fehlendes Auto-Dokument nachziehen (z. B. BB manuell
                # gelöscht)
                import uuid as _uuid
                nummer = self.app._make_belegnr(s_typ)
                doc = {"id": _uuid.uuid4().hex,
                       "rechnungsnummer": nummer, "typ": s_typ,
                       "firma_snapshot": rec.get("firma_snapshot", {}),
                       "unternehmen_profil": rec.get("unternehmen_profil"),
                       "empfaenger": dict(rec.get("empfaenger") or {}),
                       "items": [dict(it) for it in rec.get("items")],
                       "footer_notes": "", "bemerkung": "",
                       "datum": datetime.now().strftime("%d.%m.%Y"),
                       "uhrzeit": datetime.now().strftime("%H:%M:%S"),
                       "faellig": None,
                       "gesamtbetrag": 0.0, "bezahlter_betrag": 0.0,
                       "status": "ausgestellt", "mahnstufe": 0,
                       "mahnungen": [], "pdf_pfad": None, "zahlung": None,
                       "bestellnr": rec.get("rechnungsnummer", "")}
                self.app.belege_records.append(doc)
                save_belege(self.app.belege_records)
                self.app.bestellung_log(
                    doc["bestellnr"], f"{s_typ} {nummer} aus Workflow "
                                      "erstellt")
                ergebnis = doc
            elif s_typ in ("Lieferschein", "Leistungsnachweis"):
                ergebnis = self._workflow_aushang_auswahl(rec)
            elif s_typ == "Rechnung":
                ergebnis = self._workflow_rechnung_auswahl(rec, wf)
            elif s_typ == "Quittung":
                rechnungen = [r for r in aktive_auftragskinder(rec, self.app.belege_records)
                              if quittungs_restbetrag(r, self.app.belege_records)>0]
                r0 = rechnungen[0] if len(rechnungen)==1 else None
                if len(rechnungen)>1:
                    labels = [str(r["rechnungsnummer"]) for r in rechnungen]
                    name,ok=QInputDialog.getItem(self,"Workflow — Quittung",
                        "Für welche Zahlung soll eine Quittung erstellt werden?",
                        labels,0,False)
                    if ok and name in labels:r0=rechnungen[labels.index(name)]
                if r0 is not None:
                    betrag=quittungs_restbetrag(r0,self.app.belege_records)
                    if betrag>0:
                        ergebnis=self._erzeuge_quittung(r0,betrag)
                        if ergebnis is not None and not ergebnis.get("quittung_zahlungsnachweis"):
                            ergebnis["unternehmen_profil"]=r0.get("unternehmen_profil")
        elif typ == "Angebot" and s_typ == "Bestellung":
            ergebnis = self.bestellung_aus_angebot_for(rec)
        elif typ in ("Lieferschein", "Leistungsnachweis") \
                and s_typ == "Rechnung":
            ergebnis = self.rechnung_ausstellen_fuer(rec)
        elif typ == "Reisekostenabrechnung" and s_typ == "Als bezahlt markieren":
            # Reisekosten-Erstattung abschließen, ohne Kundenquittung und
            # ohne Mahnstufe. Die gemeinsame Buchungsfunktion erkennt
            # Reisekosten als Betriebsausgabe.
            self.mark_paid()
        elif typ == "Rechnung":
            if s_typ == "Quittung":
                ziel = rec
                if zahlung_id := schritt.get("zahlung_fuer_id"):
                    from core.beleg_regeln import zahlungsziele
                    targets, unklar = zahlungsziele([rec],self.app.belege_records)
                    if unklar or not targets or targets[0].get("id") != zahlung_id:
                        return QMessageBox.warning(self, "Quittung", "Rückzahlungsbeleg inzwischen geändert.")
                    ziel = targets[0]
                betrag=quittungs_restbetrag(ziel,self.app.belege_records)
                if betrag>0:
                    ergebnis=self._erzeuge_quittung(ziel,betrag)
                    if ergebnis is not None and not ergebnis.get("quittung_zahlungsnachweis") and ziel.get("unternehmen_profil"):
                        ergebnis["unternehmen_profil"]=ziel.get("unternehmen_profil")
            elif s_typ == "Mahnung":
                self.app.create_mahnung_for(rec)
                ergebnis = None
            elif schritt.get("aktion") == "bezahlt":
                self.mark_paid()
                ergebnis = None
        if ergebnis is not None and not (isinstance(ergebnis,dict) and ergebnis.get("quittung_zahlungsnachweis")):
            save_belege(self.app.belege_records)
        self.refresh()

    def _workflow_aushang_auswahl(self, best):
        """LS/LN-Erstellung aus dem Workflow: Bei beiden Position-Arten
        fragt ein Auswahldialog (Lieferschein ODER Leistungsnachweis),
        sonst wird der einzig sinnvolle Typ automatisch erstellt."""
        from core.workflow import workflow_fuer, aufteilen_nach_art, aktive_auftragskinder
        teile = aufteilen_nach_art(best.get("items") or [])
        erlaubt = workflow_fuer(
            best.get("auftragsart") or "Bestellung")["rechnung_auf"]
        vorhanden = {r.get("typ") for r in aktive_auftragskinder(best, self.app.belege_records)}
        verfuegbar = [t for t in teile if t in erlaubt and t not in vorhanden]
        wunsch = None
        if len(verfuegbar) > 1:
            wunsch, ok = QInputDialog.getItem(
                self, "Workflow — Aushang",
                "Der Auftrag enthält Waren UND Dienstleistungen. "
                "Welches Dokument soll erstellt werden?",
                verfuegbar, 0, False)
            if not ok:
                return None
        return self._workflow_aushang(best, wunsch)

    def _workflow_aushang(self, best, wunsch_typ=None):
        """Einen Aushang (LS oder LN) aus dem Auftrag erstellen."""
        from core.workflow import workflow_fuer, aufteilen_nach_art, aktive_auftragskinder
        teile = aufteilen_nach_art(best.get("items") or [])
        if not teile:
            QMessageBox.information(
                self, "Workflow",
                "Der Auftrag hat keine Positionen zum Aushängen.")
            return None
        erlaubt = workflow_fuer(
            best.get("auftragsart") or "Bestellung")["rechnung_auf"]
        vorhanden = {r.get("typ") for r in aktive_auftragskinder(best, self.app.belege_records)}
        verfuegbar = [t for t in teile if t in erlaubt and t not in vorhanden]
        if not verfuegbar:
            return None
        typ = wunsch_typ if wunsch_typ in verfuegbar else \
            (verfuegbar[0] if len(verfuegbar) == 1 else None)
        if not typ:
            typ, ok = QInputDialog.getItem(
                self, "Workflow — Aushang",
                "Welches Dokument soll erstellt werden?",
                verfuegbar, 0, False)
            if not ok:
                return None
        pos = teile[typ]
        nummer = (next_lieferscheinnr() if typ == "Lieferschein"
                  else self.app._make_belegnr(typ))
        import uuid as _uuid
        neu = {"id": _uuid.uuid4().hex, "rechnungsnummer": nummer,
               "typ": typ,
               "firma_snapshot": best.get("firma_snapshot", {}),
               "unternehmen_profil": best.get("unternehmen_profil"),
               "empfaenger": dict(best.get("empfaenger") or {}),
               "items": [dict(it) for it in pos],
               "footer_notes": "", "bemerkung": "", "freitext": "",
               "datum": datetime.now().strftime("%d.%m.%Y"),
               "uhrzeit": datetime.now().strftime("%H:%M:%S"),
               "faellig": None, "gesamtbetrag": 0.0,
               "bezahlter_betrag": 0.0, "status": "ausgestellt",
               "mahnstufe": 0, "mahnungen": [], "pdf_pfad": None,
               "zahlung": None,
               "bestellnr": best.get("bestellnr")
               or best.get("rechnungsnummer", "")}
        self.app.belege_records.append(neu)
        save_belege(self.app.belege_records)
        self.app.bestellung_log(
            neu["bestellnr"],
            f"{typ} {nummer} aus Workflow erstellt "
            f"({len(pos)} Position(en))")
        return neu

    def _workflow_rechnung_auswahl(self, best, wf):
        """Rechnung aus dem Workflow: Fragt bei mehreren Mutterdokumenten
        (LS und LN vorhanden), auf welchem ausgestellt wird; existiert
        schon eine Rechnung darauf, wird das nächste freie gesucht."""
        from core.workflow import freie_rechnungsgrundlagen
        frei = freie_rechnungsgrundlagen(best, self.app.belege_records, wf)
        if not frei:
            QMessageBox.information(
                self, "Workflow",
                "Kein freies aktives Lieferschein-/Leistungsnachweis-Dokument vorhanden.")
            return None
        mutter = frei[0]
        if len(frei) > 1:
            auswahl, ok = QInputDialog.getItem(
                self, "Workflow — Rechnung",
                "Auf welchem Dokument soll die Rechnung ausgestellt "
                "werden?",
                [f"{m.get('typ')} {m.get('rechnungsnummer')}"
                 for m in frei], 0, False)
            if not ok:
                return None
            mutter = next(m for m in frei
                          if f"{m.get('typ')} {m.get('rechnungsnummer')}"
                          == auswahl)
        return self.rechnung_ausstellen_fuer(mutter)

    def _regeneriere_dokumente(self, best, ersetzen=False):
        """Automatische Dokumente in *einem* SQLite-Vorgang regenerieren.

        Ein Abbruch oder Speicherfehler lässt Originalbelege, Lager und
        Verlaufsdaten unverändert. Ausgaben folgen ausschließlich NACH dem
        Commit; die normalen LS/LN/Rechnungs-Workflows bleiben unberührt.
        """
        from application.beleg_batch_service import BelegBatch
        from application.auftrags_regenerierung_service import (
            relevante_dokumente, regeneriere_automatische_dokumente)
        from core.workflow import auto_dokumente
        from core.doktypen import doktyp, stornierbar
        from core.storage import next_lieferscheinnr, next_gutscheinnr

        nr = best.get('rechnungsnummer', '')
        typen = auto_dokumente(best.get('auftragsart') or 'Bestellung')
        docs = relevante_dokumente(self.app.belege_records, best, typen)
        if not docs:
            return None
        if not ersetzen:
            if QMessageBox.question(
                    self, 'Dokumente neu generieren',
                    f'{len(docs)} Dokument(e) des Auftrags {nr} werden '
                    'storniert und mit den aktuellen Daten neu erstellt.\n'
                    'Fortfahren?',
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No) != QMessageBox.Yes:
                return None

        batch = BelegBatch(self.app.belege_records)
        try:
            ergebnis = regeneriere_automatische_dokumente(
                batch, best, automatische_typen=typen,
                konfiguration=doktyp, stornierbar=stornierbar,
                storno_erstellen=self.app._storno_datensatz,
                nummer_erzeugen=self.app._make_belegnr,
                lieferschein_nummer=next_lieferscheinnr,
                gutschein_nummer=next_gutscheinnr,
                ersetzen=ersetzen)

            def _lager_zurueckbuchen():
                for alt in ergebnis.lager_rueckgaben:
                    self.app._return_stock(alt.get('items', []), refresh=False)

            batch.commit(
                vor_commit=(_lager_zurueckbuchen
                            if ergebnis.lager_rueckgaben else None),
                pruefe_bestand=True)
        except (ValueError, TypeError, OSError, RuntimeError) as exc:
            QMessageBox.warning(self, 'Neugenerierung fehlgeschlagen',
                                'Die bisherigen Dokumente bleiben bestehen.\n\n'
                                + str(exc))
            return None
        if ergebnis.lager_rueckgaben:
            aktualisieren = getattr(self.app, 'refresh_artikelverwaltung', None)
            if callable(aktualisieren):
                aktualisieren()
        for orig, storno in ergebnis.stornos:
            # Externe Ausgabe- und Druckaktionen duerfen eine bereits
            # erfolgreich gebuchte Transaktion nicht rueckwirkend ausloesen.
            try:
                self.app._storno_ausgaben_nach_commit(orig, storno)
            except Exception as exc:
                QMessageBox.warning(
                    self, 'Storno-Ausgabe fehlgeschlagen',
                    'Das Dokument wurde gespeichert; nur die automatische '
                    'Ausgabe ist fehlgeschlagen.\n\n' + str(exc))
        self.app.statusBar().showMessage(
            f'{len(ergebnis.neu)} Dokument(e) neu generiert.', 5000)
        return ergebnis

    def abor_termine_anzeigen(self):
        """Dialog: kommende Abrechnungstermine aller aktiven Abonnements
        (Vorschau für die nächsten 6 Monate), sortiert nach Datum."""
        eintraege = self.app.abo_termine_vorschau(monate_voraus=6)
        dlg = QDialog(self)
        dlg.setWindowTitle("Kommende Aborechnungen (6 Monate)")
        dlg.resize(620, 420)
        lay = QVBoxLayout(dlg)
        if eintraege:
            summe = sum(e["betrag"] for e in eintraege)
            lay.addWidget(QLabel(
                f"{len(eintraege)} Abrechnung(en) in den nächsten 6 Monaten "
                f"– Gesamtsumme {summe:,.2f} €".replace(".", ",")))
        else:
            lay.addWidget(QLabel(
                "Keine kommenden Aborechnungen in den nächsten 6 Monaten."))
        table = QTableWidget(0, 5, dlg)
        table.setHorizontalHeaderLabels(
            ["Termin", "Auftrag", "Kunde", "Intervall", "Betrag (EUR)"])
        editable_columns(table)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setAlternatingRowColors(True)
        from datetime import date as _date
        heute = _date.today()
        for e in eintraege:
            row = table.rowCount()
            table.insertRow(row)
            vals = [e["termin"].strftime("%d.%m.%Y"), e["bestellnr"],
                    e["kunde"], e["intervall"],
                    f"{e['betrag']:,.2f}".replace(",", "X").replace(".", ",")
                    .replace("X", ".")]
            for col, v in enumerate(vals):
                item = QTableWidgetItem(v)
                if col == 4:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if e["termin"] <= heute:
                    item.setForeground(QColor("#e5a23c"))   # heute/fällig
                table.setItem(row, col, item)
        table.sortItems(0)
        lay.addWidget(table)
        bb = QDialogButtonBox(QDialogButtonBox.Close, dlg)
        bb.rejected.connect(dlg.reject)
        bb.clicked.connect(dlg.accept)
        lay.addWidget(bb)
        dlg.exec()
