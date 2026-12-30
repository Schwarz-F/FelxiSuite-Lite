"""Belegauswahl, Unternehmenswechsel, Löschen und Auftragsabschluss.

Die Übersicht bindet die Aktionen über einen Mixin ein.
UI-Zustand bleibt Eigentum des Haupttabs; atomare Änderungen erfolgen
über BelegBatch.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QInputDialog

from application.beleg_batch_service import BelegBatch
from core.firmen_snapshot import beleg_firma_aenderbar
from core.doktypen import doktyp
from ui.beleg_auswahl_index import BelegAuswahlIndex


class UebersichtBelegaktionen:

    def _get_selected_belege(self, quiet=False):
        auswahl = self.tree.selectedItems()
        if any(item.data(0, Qt.UserRole + 24) for item in auswahl):
            if not quiet:
                QMessageBox.information(self, "Vertragsauftrag",
                                        "Bitte Vertrags- und Belegaktionen getrennt verwenden.")
            return []
        # Set statt Liste: bei Mehrfachauswahl war der Vergleich jedes
        # Belegs mit allen markierten IDs quadratisch. Die Ergebnisreihenfolge
        # folgt weiterhin der Original-Belegliste.
        ids = {rid for item in auswahl if (rid := item.data(0, Qt.UserRole))}
        recs = []
        if ids:
            records = self.app.belege_records
            index = getattr(self, '_beleg_auswahl_index', None)
            if index is None or not index.aktuell(records, ids):
                index = self._beleg_auswahl_index = BelegAuswahlIndex(records)
            recs = index.auswahl(ids)
        if not recs and not quiet:
            QMessageBox.information(
                self, "Hinweis", "Bitte mindestens einen Beleg auswählen.")
        return recs

    def _wechselziele(self, records, profiles):
        return [name for name in profiles if any(
            self._beleg_profil(record) != name
            or (record.get("unternehmen_profil")
                and (record.get("firma_snapshot") or {}).get("profil_name") != name)
            for record in records)]

    def _verschiebbare_belegkette(self, records):
        from core.beleg_hierarchie import belegketten
        if not records or not getattr(self.app, "_aktion_erlaubt", lambda _key: True)(
                "auftraege.unternehmen_wechseln"):
            return []
        try:
            kette = belegketten(self.app.belege_records, (r["id"] for r in records))
        except ValueError:
            return []
        return kette if all(beleg_firma_aenderbar(r) for r in kette) else []

    def _kann_unternehmen_wechseln(self, records):
        kette = self._verschiebbare_belegkette(records)
        return bool(kette and self._wechselziele(kette, getattr(self.app, "firmenprofile", ())))

    def unternehmen_wechseln(self):
        from core.storage import belege_unternehmen_zuordnen

        from core.normalized_store import _digest
        sitzung = getattr(self.app, "session", None)
        basis = _digest(self.app.belege_records)
        records = self._get_selected_belege(quiet=True)
        kette = self._verschiebbare_belegkette(records)
        ziele = self._wechselziele(kette, self.app.firmenprofile)
        if not ziele:
            return
        ziel, ok = QInputDialog.getItem(
            self, "Beleg verschieben",
            f"Zielunternehmen für die ausgewählten Belegketten ({len(kette)} Belege)",
            ziele, 0, False)
        if not ok:
            return
        if (getattr(self.app, "session", None) is not sitzung
                or getattr(self.app, "_gesperrt", False) or getattr(self.app, "_logged_out", False)
                or not getattr(self.app, "_aktion_erlaubt", lambda _key: True)("auftraege.unternehmen_wechseln")
                or _digest(self.app.belege_records) != basis):
            return QMessageBox.warning(self, "Beleg verschieben", "Belegbestand oder Sitzung hat sich geändert. Bitte erneut auswählen.")
        try:
            aktualisiert = belege_unternehmen_zuordnen((r["id"] for r in records), ziel, erwartet=basis)
        except Exception as exc:
            QMessageBox.warning(self, "Beleg verschieben", str(exc))
            return
        for record in self.app.belege_records:
            if neu := aktualisiert.get(record["id"]):
                record.clear()
                record.update(neu)
        self.app._belegansichten_refresh()
        self.app.statusBar().showMessage(f"{len(aktualisiert)} Beleg(e) nach {ziel} verschoben.", 5000)

    def delete_beleg_entry(self, records=None):
        from core.normalized_store import _digest
        from application.beleg_batch_service import BelegKonflikt
        if not getattr(self.app, "_aktion_erlaubt", lambda _key: True)("auftraege.loeschen"):
            return
        if getattr(self.app, "_gesperrt", False) or getattr(self.app, "_logged_out", False):
            return
        sitzung = getattr(self.app, "session", None)
        basis = _digest(self.app.belege_records)
        recs = (records if isinstance(records, list)
                else self._get_selected_belege())
        if not recs:
            return
        from core.doktypen import storno_pflicht
        fehler = []
        for r in recs:
            tse = r.get("tse")
            if (r.get("kasse") or str(r.get("typ") or "").casefold().startswith(("kasse", "tse", "z-bon", "z-bericht"))
                    or (tse and not (isinstance(tse,dict) and tse.get("simuliert") is True))):
                return QMessageBox.information(self, "Löschen nicht möglich",
                    "Kassen- und echt signierte Belege bleiben als Nachweise erhalten.")
            if r.get("entwurf") or r.get("status") == "entwurf":
                continue
            if r.get("typ") in ("Storno", "Abbruch", "Quittung"):
                continue
            if r.get("typ") == "Bestellung":
                nr = r.get("rechnungsnummer", "")
                # Offene Auftraege brauchen ggf. einen Abbruchbeleg;
                # Unterdokumente werden getrennt nach Workflow verwaltet.
                if (r.get("status") not in ("storniert", "abgebrochen")
                        and doktyp("Bestellung").get("storno_pflicht", True)):
                    fehler.append(f"{nr} (Auftrag zuerst abbrechen)")
            elif r.get("status") not in ("storniert", "abgebrochen") \
                    and storno_pflicht(r.get("typ", "")):
                fehler.append(r.get("rechnungsnummer", ""))
        if fehler:
            return QMessageBox.information(
                self, "Löschen nicht möglich",
                "Zuerst stornieren:\n" + "\n".join(fehler))
        ids = {r["id"] for r in recs}
        from core.auftrag_folgeregeln import beim_loeschen_entfernen
        from core.beleg_hierarchie import auftragskinder, firmenindex
        from core.doktypen import storno_pflicht as _storno_pflicht
        index = firmenindex()
        for r in recs:
            if r.get("typ") == "Bestellung":
                nr = r.get("rechnungsnummer", "")
                modus = doktyp("Bestellung").get(
                    "auftrag_loeschen_unterdokumente", "behalten")
                ids |= {d["id"] for d in auftragskinder(r, self.app.belege_records, index)
                        if beim_loeschen_entfernen(d, modus, _storno_pflicht)
                        and not d.get("kasse") and not d.get("tse")
                        and not str(d.get("typ") or "").casefold().startswith(("kasse", "tse", "z-bon", "z-bericht"))}
        from core.beleg_regeln import hat_rueckzahlungsbeleg, rueckzahlungsstaende
        rueck = rueckzahlungsstaende(self.app.belege_records)
        if any(r.get("id") in ids and (r.get("rueckzahlung_fuer_id")
                or r.get("id") in rueck or hat_rueckzahlungsbeleg(r, self.app.belege_records))
                for r in self.app.belege_records):
            return QMessageBox.information(self, "Löschen nicht möglich",
                "Rückzahlungsbelege und deren Ursprungsrechnungen bleiben als Nachweise erhalten.")
        # Storno-/Abbruch-/Quittungsnachweise niemals stillschweigend
        # kaskadierend entfernen; sie sind eigenstaendige Belege.
        extra = len(ids) - len(recs)
        frage = f"{len(recs)} ausgewaehlte Eintraege loeschen?"
        if extra:
            frage += f"\n\nDazu werden {extra} Unterdokument(e) nach den " \
                     "konfigurierten Folgeregeln entfernt."
        if any(r.get("typ") == "Bestellung" for r in recs):
            frage += "\nNicht geloeschte Unterdokumente und Nachweise bleiben erhalten."
        if QMessageBox.question(self, "Löschen", frage) != QMessageBox.Yes:
            return
        if (getattr(self.app, "session", None) is not sitzung
                or getattr(self.app, "_gesperrt", False) or getattr(self.app, "_logged_out", False)
                or not getattr(self.app, "_aktion_erlaubt", lambda _key: True)("auftraege.loeschen")
                or _digest(self.app.belege_records) != basis):
            return QMessageBox.warning(self, "Löschen", "Belegbestand oder Sitzung hat sich geändert. Bitte erneut auswählen.")
        # Undo: alles, was jetzt fliegt (Kaskade inklusive) sichern
        geloeschte = [d for d in self.app.belege_records if d["id"] in ids]
        batch = BelegBatch(self.app.belege_records)
        batch.entfernen_viele(beleg for beleg in self.app.belege_records
                             if beleg["id"] in ids)
        try:
            batch.commit(pruefe_bestand=True)
        except BelegKonflikt as exc:
            return QMessageBox.warning(self, "Löschen", str(exc))
        mgr = getattr(self.app, "undo_manager", None)
        if mgr is not None and geloeschte:
            from core.undo import snapshot_belege
            mgr.push(*snapshot_belege(geloeschte, self.app))
        self.refresh()
        # Die Undo-Leiste zeigt die Löschung bereits inklusive Schaltfläche.
        # Keine zweite, mit den permanenten Status-Widgets kollidierende
        # QStatusBar.showMessage-Meldung erzeugen.
        if mgr is None or not geloeschte:
            self.app.statusBar().showMessage(
                f"{len(ids)} Eintrag/Einträge gelöscht.", 5000)

    def _sel_bestellung(self):
        best, _docs = self._bestellung_kontext()
        if not best or best.get("typ") != "Bestellung":
            QMessageBox.information(
                self, "Auftrag",
                "Bitte zuerst einen Auftrag (oder eines seiner "
                "Dokumente) auswählen.")
            return None
        return best

    def bestellung_fertig(self):
        best = self._sel_bestellung()
        if best:
            self.bestellung_fertig_for(best)

    def bestellung_abbrechen(self):
        best = self._sel_bestellung()
        if best:
            self.app.storno_beleg(bestellung=best)

    def bestellung_loeschen(self):
        best = self._sel_bestellung()
        if best:
            self.delete_beleg_entry(records=[best])

    def _entwurf_unterdokumente(self, bestellnr):
        """Vorhandene Entwurfs-Unterdokumente eines Auftrags (ohne den
        Auftrag selbst, ohne Stornos/Abbrüche)."""
        from core.entwurfsablage import ist_entwurf
        from core.beleg_hierarchie import auftragskinder
        best = [r for r in self.app.belege_records if r.get('typ') == 'Bestellung'
                and r.get('rechnungsnummer') == bestellnr]
        if len(best) != 1:
            return []
        return [r for r in auftragskinder(best[0], self.app.belege_records) if ist_entwurf(r)
                and r.get('typ') not in ('Storno', 'Abbruch')]

    def _entwurfsdokumente_fragen(self, bestellnr, docs):
        """Fragt, ob vorhandene Entwurfs-Unterdokumente beim Abschluss
        des Auftrags weiterverwendet oder verworfen (neu erstellt)
        werden sollen. True = weiterverwenden, False = verwerfen,
        None = abbrechen."""
        liste = "\n".join(
            f"• {d.get('typ', '?')} {d.get('rechnungsnummer', '')}"
            for d in docs)
        box = QMessageBox(self)
        box.setWindowTitle("Entwurfsdokumente")
        box.setIcon(QMessageBox.Question)
        box.setText(
            f"Der Auftrag {bestellnr} hat bereits "
            f"{len(docs)} Entwurfsdokument(e):\n\n{liste}\n\n"
            "Sollen diese Dokumente übernommen (mit ihren Positionen "
            "und Einstellungen) oder verworfen und mit den aktuellen "
            "Auftragsdaten neu erstellt werden?")
        b_ueber = box.addButton("Übernehmen", QMessageBox.AcceptRole)
        b_neu = box.addButton("Neu erstellen", QMessageBox.DestructiveRole)
        box.addButton(QMessageBox.Cancel)
        box.exec()
        clicked = box.clickedButton()
        if clicked is b_ueber:
            return True
        if clicked is b_neu:
            return False
        return None

    def bestellung_fertig_for(self, best):
        """Entwurf -> Fertig: ENTWURF-Suffix überall entfernen,
        Dokumente ERSETZEN (nicht stornieren), Rechnung sicherstellen."""
        from core.entwurfsablage import ist_entwurf, finale_entwurfsnummer
        if not ist_entwurf(best):
            return QMessageBox.information(
                self, "Auftrag",
                "Dieser Auftrag ist bereits fertig.")
        alt_nr = best.get("rechnungsnummer", "")
        try:
            neu_nr = finale_entwurfsnummer(alt_nr, self.app.belege_records, best)
        except ValueError as exc:
            return QMessageBox.warning(self, "Auftrag nicht fertiggestellt", str(exc))
        # Vorhandene Entwurfs-Unterdokumente: übernehmen oder neu?
        alte_docs = self._entwurf_unterdokumente(alt_nr)
        uebernehmen = True
        if alte_docs:
            entscheidung = self._entwurfsdokumente_fragen(alt_nr, alte_docs)
            if entscheidung is None:
                return          # abgebrochen – Auftrag bleibt Entwurf
            uebernehmen = entscheidung
        # Statt mehrfacher Direktmutation und bestellung_log()-Speicherungen
        # ein vorbereiteter Auftrag mit genau einem SQLite-Commit.
        from application.auftrags_finalisierung_service import finalisiere_entwurf
        from ui.dokument_workflow_mixin import rueckzahlung_abfragen, anzahlungsquittungen_aus_entwurf
        from core.workflow import auto_dokumente
        from core.storage import next_lieferscheinnr, next_gutscheinnr
        batch = BelegBatch(self.app.belege_records)
        try:
            finalisiere_entwurf(
                batch, best, neu_nr,
                unterdokumente_uebernehmen=uebernehmen,
                automatische_typen=auto_dokumente(best.get("auftragsart") or "Bestellung"),
                konfiguration=doktyp,
                nummer_erzeugen=self.app._make_belegnr,
                lieferschein_nummer=next_lieferscheinnr,
                gutschein_nummer=next_gutscheinnr,
                rueckzahlung_bestaetigen=lambda rec, stand: rueckzahlung_abfragen(self, self.app, rec, stand),
                anzahlungsquittungen_anlegen=lambda rec, stand: anzahlungsquittungen_aus_entwurf(self.app, rec, stand),
            )
        except ValueError as exc:
            return QMessageBox.warning(self, "Auftrag nicht fertiggestellt", str(exc))
        batch.commit()
        # Workflow: Keine automatische Rechnung mehr. Rechnungen werden
        # auf Lieferschein/Leistungsnachweis ausgestellt (Workflow-
        # Schritt); falls bereits ein Mutterdokument existiert, wird
        # der Schritt angeboten.
        self.refresh()
        try:
            from core.workflow import workflow_fuer
            wf = workflow_fuer(best.get("auftragsart") or "Bestellung")
            mutter_da = any(
                r.get("bestellnr") == neu_nr
                and r.get("typ") in wf["rechnung_auf"]
                and r.get("status") != "storniert"
                for r in self.app.belege_records)
            if mutter_da:
                self.app.statusBar().showMessage(
                    f"Auftrag {neu_nr} fertiggestellt — nächster Schritt: "
                    "Rechnung auf Lieferschein/Leistungsnachweis ausstellen "
                    "(Workflow-Fortschritt).", 8000)
            else:
                self.app.statusBar().showMessage(
                    f"Auftrag {neu_nr} fertiggestellt — nächster Schritt: "
                    "Lieferschein/Leistungsnachweis anlegen "
                    "(Workflow-Fortschritt).", 8000)
        except Exception:
            pass

    def bestellung_neu_generieren(self):
        best = self._sel_bestellung()
        if not best:
            return
        if self._regeneriere_dokumente(best) is not None:
            self.refresh()
