"""Unabhaengiger Verantwortungsbereich des Dokumenteditors (DokumentWorkflowMixin).
Methoden bleiben an derselben öffentlichen API über Mixins erreichbar.
Die Logik ist bewusst unverändert, um gespeicherte Belege zu schützen."""
import uuid
from datetime import datetime
from PySide6.QtWidgets import QMessageBox
from core.storage import save_belege, next_lieferscheinnr
from core.auftragstypen import wiederkehrend as _art_wiederkehrend


def anzahlungsquittungen_aus_entwurf(app, rec, records):
    from core.beleg_regeln import anzahlungsquittungen_fuer
    from integrations.reportlab_designer.vendor.issuer import session_issuer
    session = getattr(app,"session",None)
    if any(r.get("quittung_anlegen") for r in rec.get("anzahlungen") or []):
        if session is not None and not (session.darf("akt_auftraege_neu") and session.darf("akt_auftraege_status")):
            raise ValueError("Zum Anlegen der Anzahlungsquittungen fehlen die Rechte.")
    return anzahlungsquittungen_fuer(rec,records,app._make_belegnr,session_issuer(session))


def rueckzahlung_abfragen(parent, app, rec, records):
    from core.beleg_regeln import rueckzahlungsbetrag, rueckzahlungsbeleg
    from core.beleg_hierarchie import gleiche_firma, firmenindex
    from core.normalized_store import _digest
    from application.beleg_batch_nummern import freie_stapelnummer
    from types import SimpleNamespace
    amount = rueckzahlungsbetrag(rec)
    if amount <= 0:
        return None
    session = getattr(app, "session", None)
    from core.storage import data_dir, load_last_profile_name
    scope = (data_dir(), load_last_profile_name())
    def erlaubt():
        return (getattr(app, "session", None) is session
                and (data_dir(), load_last_profile_name()) == scope
                and not getattr(app, "_gesperrt", False)
                and not getattr(app, "_logged_out", False)
                and (session is None or (session.darf("akt_auftraege_neu")
                                        and session.darf("akt_auftraege_status"))))
    if not erlaubt():
        return None
    index = firmenindex()
    if any(r.get("rueckzahlung_fuer_id") == rec["id"] and gleiche_firma(rec, r, index)
           for r in records):
        return None
    baseline = _digest(app.belege_records)
    answer = QMessageBox.question(parent, "Rückzahlung fällig",
            f"Zu Rechnung {rec['rechnungsnummer']} sind {amount:.2f} EUR zurückzuzahlen.\n\n"
            "Jetzt einen verknüpften internen Eingangsbeleg (Rückzahlung) anlegen? "
            "Es wird kein Geld ausgezahlt.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
    if not erlaubt() or _digest(app.belege_records) != baseline:
        raise ValueError("Anmeldung oder Belegbestand geändert. Bitte erneut prüfen.")
    if answer != QMessageBox.Yes:
        return None
    nummer = freie_stapelnummer(SimpleNamespace(eintraege=lambda: [*records, rec]),
                                app._make_belegnr("Rechnung"))
    return rueckzahlungsbeleg(rec, nummer)


class DokumentWorkflowMixin:

    def _speichern_geschuetzt(self):
        """Speicherfehler sichtbar machen statt sie im Qt-Slot zu verlieren."""
        if getattr(self, "_speichern_laeuft", False):
            return
        from ui.designer_host_security import validate_editor_write
        if not validate_editor_write(self):
            return
        self._speichern_laeuft = True
        self.btn_ok.setEnabled(False)
        try:
            return self._speichern()
        except Exception as exc:
            try:
                from core.diagnose import dokument_logger
                dokument_logger().exception("Dokumenterstellung fehlgeschlagen: Typ=%s", self.typ)
            except Exception:
                import logging
                logging.exception("Dokumenterstellung fehlgeschlagen: Typ=%s", self.typ)
            QMessageBox.critical(
                self, "Dokument konnte nicht erstellt werden",
                "Der Vorgang wurde durch einen Fehler unterbrochen. "
                "Bitte den Belegbestand vor einem erneuten Versuch prüfen.\n\n"
                f"Details: {type(exc).__name__}: {exc}\n\n"
                "Der technische Fehler wurde im Anwendungsprotokoll erfasst.")
        finally:
            self._speichern_laeuft = False
            from shiboken6 import isValid
            if isValid(self) and isValid(self.btn_ok):
                self.btn_ok.setEnabled(True)


    def _speichern(self):
        if (self.rec or {}).get("rueckzahlung_fuer_id"):
            return QMessageBox.warning(self, "Rückzahlung", "Interne Rückzahlungsbelege bitte in der Zahlungsverwaltung bearbeiten.")
        if getattr(self, "_vertragsmodus", False):
            if self._reisevertragsmodus:
                return self._reisevertrag_oeffnen()
            if self._vertragsentwurf_speichern():
                return self.accept()
            return
        if getattr(self, "_anzahlungen", []) and not self._anzahlungen_passend():
            return QMessageBox.warning(self, "Anzahlungen", "Bitte zuerst die Anzahlungen in der Ausgangsrechnung entfernen.")
        vertragsfolge = getattr(self, "_vertrags_folge", None)
        from ui.positions_dates import invalid_rows
        invalid = invalid_rows(self)
        if invalid:
            message = "Leistungsdatum außerhalb des Zeitraums in Position(en): " + ", ".join(invalid)
            if not self.rec:
                return QMessageBox.warning(self, "Leistungszeitraum", message)
            if QMessageBox.question(self, "Leistungszeitraum", message + "\nTrotzdem speichern?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
        if getattr(self, "_import_modus", False):
            if not getattr(self, "_import_bereit", False):
                return
            if not self.import_richtung.currentData():
                return QMessageBox.information(self, "Buchungsrichtung", "Bitte Kreditor oder Debitor auswählen.")
            self._import_daten.update(beleg_richtung=self.import_richtung.currentData(),
                                     quellnummer=self.import_nummer.text().strip(),
                                     datum=self.import_datum.text(), faellig=self.import_faellig.text())
        if self.typ == "Rechnung":
            from services.e_rechnung import fehlende_leistungsangaben
            self._referenz_kunde_laden()
            fehlend = fehlende_leistungsangaben(
                self._rechnungsangaben_daten(self.e_nummer.text().strip()))
            tab = self.form_tabs.indexOf(self._rechnungsangaben_tab) if self._rechnungsangaben_tab else -1
            if (fehlend and tab >= 0 and self.form_tabs.isTabVisible(tab)
                    and self.form_tabs.isTabEnabled(tab) and not self.rechnungsangaben.isHidden()
                    and self.rechnungsangaben.isEnabled()):
                self.form_tabs.setCurrentIndex(tab)
                return QMessageBox.warning(self, "Lieferung und Leistung",
                                           "Bitte prüfen:\n• " + "\n• ".join(fehlend.values()))
        if self.typ == "Mahnung":
            from core.beleg_regeln import ist_eingang
            refs = {self.bestellnr, getattr(self, "rechnung_fuer", "")}
            if any(r.get("rechnungsnummer") in refs and ist_eingang(r) for r in self.app.belege_records):
                return QMessageBox.warning(self, "Eingangsrechnung", "Bitte empfangene Mahnungen im Rechnungsmenü erfassen.")
        if not self._formular_pflicht_ok():
            return
        if self.typ == "Gutschein":
            # Summenfeld -> einzelne Position (Positionstabelle entfällt)
            self._summe_geaendert()
            try:
                betrag = round(float(self.e_summe.text()
                                     .replace(",", ".")), 2)
            except ValueError:
                betrag = 0.0
            if betrag <= 0:
                return QMessageBox.information(
                    self, "Gutschein",
                    "Bitte einen gültigen Gutscheinwert angeben.")
        elif self.typ != "Bestellung" and not self._items_final():
            # Freie Dokumente (z. B. Briefe) sind ohne Positionen ok,
            # solange ein Text (Bemerkung/Freitext) vorhanden ist.
            inhalt_zusatz = any(v not in ("", None, False, 0, 0.0) for v in
                                self._formular_werte().values())
            # A settlement-only invoice is not empty. Validate positive
            # recorded deposits rather than bypassing all empty-document guards.
            zahlungsinhalt = False
            if getattr(self, "_anzahlungen", []) and self._anzahlungen_editierbar():
                from core.beleg_regeln import anzahlungen_pruefen
                try:
                    _, bezahlt = anzahlungen_pruefen(self._anzahlungen, self._anzahlungen_brutto())
                    zahlungsinhalt = bezahlt > 0
                except ValueError as exc:
                    return QMessageBox.warning(self, "Anzahlungen", str(exc))
            if not self.t_bemerkung.toPlainText().strip() and not inhalt_zusatz and not zahlungsinhalt:
                return QMessageBox.information(
                    self, "Positionen",
                    "Bitte mindestens eine Position hinzufügen ODER einen "
                    "Text (Bemerkung/Freitext) eingeben – sonst ist das "
                    "Dokument leer.")
        if getattr(self,"_rechnung_ist_eingang",lambda:False)() and not getattr(self,"_import_modus",False):
            for label,field in (("Original-Rechnungsdatum",self.rechnung_originaldatum),("Eingangsdatum",self.rechnung_eingangsdatum),("Fällig am",self.rechnung_faelligdatum)):
                if any(c.isdigit() for c in field.auswahl.text()) and not field.text():
                    return QMessageBox.warning(self,"Eingangsrechnung",f"Bitte ein gültiges Datum für {label} eingeben.")
        ist_kreditor = (self.typ == "Rechnung" and
                        ((getattr(self, "_import_modus", False) and
                          self.import_richtung.currentData() == "eingang") or
                         (not getattr(self, "_import_modus", False) and
                          self.rechnung_richtung.currentData() == "eingang")))
        # Incoming invoice captures do not inherit our own card/PayPal/bank
        # payment request. Historical payment metadata is retained on edits.
        zahlung = (self.rec or {}).get("zahlung") if ist_kreditor else self._zahlung()
        from core.paypal_zahlung import validierungsfehler
        paypal_fehler=validierungsfehler(zahlung) if not ist_kreditor else ""
        if paypal_fehler:return QMessageBox.warning(self,"PayPal",paypal_fehler)
        if (zahlung is not None and self.cfg.get("zahlung") == "pflicht"
                and not ist_kreditor and not zahlung["methoden"]):
            return QMessageBox.information(
                self, "Zahlung", "Bitte mindestens eine Zahlungsmethode "
                                 "wählen.")
        if (self.cb_rabatt.isChecked() and (self.cfg or {}).get("rabatt_erlaubt")
                and not any(it.get("rabatt_manuell") for it in self.items)):
            try:
                wert = float(self.e_rabatt_wert.text().replace(",", "."))
            except ValueError:
                return QMessageBox.information(
                    self, "Rabatt",
                    "Bitte einen gültigen Rabattwert angeben.")
            if self.rabatt_einheit.currentText() == "%" \
                    and not 0 < wert <= 100:
                return QMessageBox.information(self, "Rabatt",
                                               "1–100 % erlaubt.")
            from math import isfinite
            if self.rabatt_einheit.currentText() != "%" and (not isfinite(wert) or wert <= 0):
                return QMessageBox.information(
                    self, "Rabatt", "Der Rabattbetrag muss > 0 sein.")
            from core.berechnung import nachlass_betrag, brutto_summe
            try:
                from core.dokument_rabatt import belegrabatt_basis
                nachlass_betrag(brutto_summe(belegrabatt_basis(self.items)),
                                wert,self.rabatt_einheit.currentText())
            except ValueError as exc:
                return QMessageBox.information(self,"Rabatt",str(exc))
            self._rabatt_sync()      # Rabattzeile final einrechnen
        if self.typ == "Bestellung":
            return self._speichern_bestellung()

        try:
            from services.dokument_anhaenge import persistieren
            self._gesicherte_anhaenge = persistieren(
                self.anhaenge_editor.eintraege(), uuid.uuid4().hex)
            importdaten = getattr(self, "_import_daten", None)
            if importdaten:
                from pathlib import Path
                import shutil
                from core.storage import data_dir
                quelle = Path(importdaten["pfad"])
                ziel = Path(data_dir()) / "importe" / (uuid.uuid4().hex + quelle.suffix.lower())
                ziel.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(quelle, ziel)
                self._gesicherte_importquelle = {"datei": str(ziel.relative_to(data_dir())), "name": quelle.name, "erkennung": importdaten.get("quelle", "")}
        except Exception as exc:
            return QMessageBox.warning(self, "Anlagen speichern", str(exc))
        best = self._bestellung_rec()
        ist_entwurf = bool(best and best.get("entwurf"))
        from copy import deepcopy
        from core.beleg_regeln import aenderungsbeleg, ist_eingang
        original = deepcopy(self.rec) if self.rec else None
        if original and (original.get("status") in ("storniert", "abgebrochen") or self.typ in ("Storno", "Abbruch")):
            return QMessageBox.warning(self, "Bearbeiten", "Abgeschlossene Belege können nicht bearbeitet werden.")
        entwurf_bearbeiten = bool(original and (ist_entwurf or original.get("entwurf") or original.get("status") == "entwurf"))
        # A correction to a final invoice is not an automatic cancellation.
        # The original and edited snapshots are retained in the correction
        # document. Reversals remain separate explicit Storno operations.
        ist_rechnung = self.typ == "Rechnung"
        mit_storno = bool(original and not entwurf_bearbeiten and not ist_rechnung
                          and self.cfg.get("bearbeiten_storno_pflicht", False))
        aenderungstyp = "Rechnungskorrektur" if ist_rechnung else self.cfg.get("aenderungsdokument_typ")
        nachweis = bool(original and not entwurf_bearbeiten and
                        (ist_rechnung or self.cfg.get("aenderungsdokument_erstellen")))
        if nachweis:
            from core.doktypen import load_doktypen
            typen = load_doktypen()
            ziel_cfg = typen.get(aenderungstyp)
            if (not ziel_cfg or not ziel_cfg.get("aktiv", True)
                    or ziel_cfg.get("art") == "vertrag"
                    or aenderungstyp in ("Bestellung", "Storno", "Abbruch")):
                return QMessageBox.warning(self, "Änderungsdokument", "Bitte in Dokumente & Vorlagen einen aktiven Änderungsdokumenttyp mit Vorlage wählen.")

        nummer = self.e_nummer.text().strip()
        from core.entwurfsablage import ist_entwurf as ist_belegentwurf, entwurfsnummer, finale_entwurfsnummer
        eigener_entwurf_fertig = bool(
            self.rec and ist_belegentwurf(self.rec) and not ist_entwurf
            and self.cfg.get("status_neu", "ausgestellt") != "entwurf")
        if eigener_entwurf_fertig:
            try:
                nummer = finale_entwurfsnummer(nummer, self.app.belege_records, self.rec)
            except ValueError as exc:
                return QMessageBox.warning(self, "Belegnummer", str(exc))
        if ist_entwurf:
            nummer = entwurfsnummer(nummer)
        try:
            rec = self._build_record(self.typ, nummer, zahlung)
        except ValueError as exc:
            if getattr(self, "_anzahlungen", []):
                return QMessageBox.warning(self, "Anzahlungen", str(exc))
            if not (vertragsfolge or (original or {}).get("vertragsbezug")):
                raise
            return QMessageBox.warning(self, "Vertragsbezug", str(exc))
        if original and not mit_storno:
            # Identität, Zahlungen, Mahnungen und Verknüpfungen bleiben bestehen.
            rec = {**original, **rec}
            for key in ("id", "rechnungsnummer", "datum", "uhrzeit", "faellig", "bezahlter_betrag", "mahnungen", "mahnstufe", "beleg_richtung", "buchungsart"):
                if (key in original and not (eigener_entwurf_fertig and key == "rechnungsnummer")
                        and not (entwurf_bearbeiten and key == "faellig")
                        and not (key == "bezahlter_betrag" and getattr(self, "_anzahlungen_editierbar", lambda: False)())):
                    rec[key] = deepcopy(original[key])
            if eigener_entwurf_fertig:
                rec.pop("entwurf", None)
            # Mahngebühren sind eigenständige Mahnkosten und dürfen nicht
            # erneut in den Betrag der ursprünglichen Rechnung einfließen.
            if original.get("status") in ("bezahlt", "teilweise", "ausstehend", "zu bezahlen"):
                bezahlt = rec.get("bezahlter_betrag", 0)
                from core.beleg_regeln import ist_eingang
                rec["status"] = "bezahlt" if bezahlt >= rec["gesamtbetrag"] else "teilweise" if bezahlt > 0 else "zu bezahlen" if ist_eingang(rec) else "ausstehend"
            rec["geaendert_am"] = datetime.now().isoformat(timespec="seconds")
        if mit_storno:
            rec["ersetzt_beleg"] = original["rechnungsnummer"]
        if self.cfg.get("bon_only"):
            rec["bon_only"] = True
        if ist_entwurf:
            rec["entwurf"] = True
        elif self.typ == "Reiseplanung":
            # Normal speichern = fertiges Reisedokument; Abbrechen bleibt
            # weiterhin ein expliziter Entwurf. Auch einen alten Entwurf
            # beim Bearbeiten abschließen, ohne fremde Belegnummern zu nutzen.
            from core.reise_status import reiseentwurf_fertigstellen
            reiseentwurf_fertigstellen(
                rec, self.app.belege_records, self.cfg.get("status_neu", "ausgestellt"))
        if original and not mit_storno:
            alt = str(original.get("rechnungsnummer") or "").strip()
            neu = str(rec.get("rechnungsnummer") or "").strip()
            if alt != neu and QMessageBox.question(
                    self, "Dokumentnummer ändern",
                    f"Die Dokumentnummer ändert sich von „{alt or 'ohne Nummer'}“ "
                    f"zu „{neu or 'ohne Nummer'}“. Unter der neuen Nummer speichern?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
        # Bestehende Zuordnungen beim Bearbeiten nicht verlieren
        for _k in ("rechnung_fuer", "reise_rueckmeldung"):
            if not rec.get(_k) and (self.rec or {}).get(_k):
                rec[_k] = self.rec[_k]
        aenderung = aenderungsbeleg(original, rec, aenderungstyp, self.app._make_belegnr(aenderungstyp)) if nachweis else None
        if aenderung is not None and ist_rechnung:
            rec['letzte_rechnungskorrektur'] = aenderung['rechnungsnummer']
            rec['rechnungskorrektur_fuer'] = original.get('rechnungsnummer')
            aenderung['korrektur_ausgestellt_von'] = ('Lieferant erforderlich' if ist_eingang(original)
                                                   else 'Eigener Rechnungsaussteller')
            try:
                alt_betrag = round(float(original.get('gesamtbetrag') or 0), 2)
                neu_betrag = round(float(rec.get('gesamtbetrag') or 0), 2)
                aenderung['betrag_delta'] = round(neu_betrag - alt_betrag, 2)
                aenderung['umsatzsteuer_pruefung_erforderlich'] = alt_betrag != neu_betrag
            except (TypeError, ValueError):
                aenderung['umsatzsteuer_pruefung_erforderlich'] = True
            aenderung['pdf_titel_override'] = ('Interner Änderungsnachweis zur Eingangsrechnung'
                                                  if ist_eingang(original) else 'Rechnungskorrektur')
            if ist_eingang(original):
                aenderung['bemerkung'] = ('Interner Prüf-/Änderungsnachweis. Dies ist keine vom Lieferanten '
                                        'ausgestellte Rechnungsberichtigung. Eine berichtigte Eingangsrechnung '
                                        'muss vom Rechnungssteller angefordert werden.\n\n'
                                        + aenderung.get('bemerkung', ''))
                aenderung['footer_notes'] = aenderung['bemerkung']
        # A fresh or genuinely finalized draft may create a linked liability.
        # Both records are saved together, never on a draft or by a payout.
        rueckzahlung = None
        anzahlungsquittungen = []
        if original and not entwurf_bearbeiten:
            from core.beleg_regeln import rueckzahlungsbetrag
            from core.beleg_hierarchie import gleiche_firma, firmenindex
            if (rueckzahlungsbetrag(original) != rueckzahlungsbetrag(rec)
                    and any(r.get("rueckzahlung_fuer_id") == original.get("id")
                            and gleiche_firma(original, r, firmenindex())
                            for r in self.app.belege_records)):
                return QMessageBox.warning(self, "Rückzahlung",
                    "Zu dieser Rechnung existiert bereits ein Rückzahlungsbeleg. "
                    "Bitte den bestehenden Rückzahlungsfall vor einer Betragsänderung klären.")
        if not ist_entwurf and (not original or eigener_entwurf_fertig):
            rueckzahlung = rueckzahlung_abfragen(self, self.app, rec, self.app.belege_records)
            try:
                anzahlungsquittungen = anzahlungsquittungen_aus_entwurf(
                    self.app, rec, [*self.app.belege_records, *([rueckzahlung] if rueckzahlung else [])])
            except ValueError as exc:
                return QMessageBox.warning(self, "Anzahlungsquittung", str(exc))
        # Original, Ersatz und Änderungsnachweis gemeinsam buchen.
        from core.storage import transaction
        if eigener_entwurf_fertig and self.rec and rec['rechnungsnummer'] != original['rechnungsnummer']:
            from application.beleg_batch_service import BelegBatch
            from application.auftrags_finalisierung_service import nummernbezuege_nachziehen
            from core.beleg_hierarchie import gleiche_firma, firmenindex
            index = firmenindex()
            if sum(r.get('rechnungsnummer') == original['rechnungsnummer'] and gleiche_firma(self.rec, r, index)
                   for r in self.app.belege_records) != 1:
                return QMessageBox.warning(self, "Belegnummer", "Die bisherige Nummer ist nicht eindeutig.")
            if any(original.get(k) for k in ('tse', 'tse_signatur', 'signed_at')):
                return QMessageBox.warning(self, "Belegnummer", "Ein signierter Beleg darf nicht umnummeriert werden.")
            batch = BelegBatch(self.app.belege_records)
            staged = batch.bearbeiten(self.rec)
            # The rebuilt record has explicitly removed the Entwurf flag.
            # Updating via dict.update alone would retain stale keys.
            staged.clear()
            staged.update(rec)
            nummernbezuege_nachziehen(batch, self.rec, {original['rechnungsnummer']: rec['rechnungsnummer']}, index=index)
            stock = (lambda: self.app._deduct_stock(rec['items'])) if self.cfg.get('lagerabzug') and not ist_eingang(rec) else None
            if rueckzahlung is not None:
                batch.hinzufuegen(rueckzahlung)
            for q in anzahlungsquittungen:
                batch.hinzufuegen(q)
            batch.commit(vor_commit=stock)
            rec = self.rec
        else:
            vorherige_liste = list(self.app.belege_records)
            try:
                with transaction():
                    if mit_storno:
                        if not self.app._create_storno_record(self.rec, export_dialog=False):
                            return
                    elif self.rec and self.rec in self.app.belege_records:
                        self.app.belege_records.remove(self.rec)
                        if self.cfg.get("lagerabzug") and not entwurf_bearbeiten and not ist_eingang(original):
                            self.app._return_stock(original.get("items", []))
                    self.app.belege_records.append(rec)
                    if rueckzahlung is not None:
                        self.app.belege_records.append(rueckzahlung)
                    self.app.belege_records.extend(anzahlungsquittungen)
                    if aenderung is not None:
                        self.app.belege_records.append(aenderung)
                    save_belege(self.app.belege_records)
                    if self.cfg.get("lagerabzug") and not ist_entwurf and not ist_eingang(rec):
                        self.app._deduct_stock(rec["items"])
            except BaseException:
                self.app.belege_records[:] = vorherige_liste
                if self.rec is not None and original is not None:
                    self.rec.clear()
                    self.rec.update(original)
                raise
        self.app.bestellung_log(
            self.bestellnr,
            f"{self.typ} {nummer} "
            + ("geändert" if self.rec else "angelegt"))
        self.app.refresh_belege_view()
        ueb = getattr(self.app, "uebersicht_tab", None)
        if ueb is not None:
            ueb.neu_erstellten_beleg_auswaehlen(rec)
        self.created_record = rec
        # PDF-Vorschau asynchron vorbauen (Hintergrund, still): Die
        # Auftragsübersicht und spätere Drucke/E-Mails greifen dann auf
        # den warmen PDF-Cache zu — kein Word-Aufruf mehr beim Öffnen.
        if not ist_entwurf and not self.cfg.get("bon_only"):
            try:
                self.app.pdf_service.warme_vorschau(rec)
            except Exception:
                pass
        # Reiner Bon: Die gespeicherten Formularwerte werden beim Bon-Druck
        # mit dem pro Typ gespeicherten Layout verknüpft. Kein A4-/PDF-Pfad.
        if not ist_entwurf and self.cfg.get("bon_only"):
            try:
                self.app.druck_service.print_bon_for_record(rec)
            except Exception as exc:
                QMessageBox.warning(self, "Bon drucken",
                                    "Der Bon wurde gespeichert, aber der Druck "
                                    f"ist fehlgeschlagen: {exc}")
        # Nach-Erstellung-Dialog auch für einfache Dokumente (E-Mail/
        # PDF/Druck/Etikett) — bei Entwürfen nicht.
        if (not getattr(self, "_reiseplanungs_host", None) and not ist_entwurf and not self.cfg.get("bon_only")
                and not (self.typ == 'Rechnung' and ist_eingang(rec))):
            try:
                self._nach_erstellung_dialog([rec])
            except Exception:
                pass
        self._dirty = False
        self.accept()


    def _speichern_bestellung(self):
        """Auftrag speichern. Zahlungsmethode ist Pflicht. Die automa-
        tisch erzeugten Dokumente kommen aus dem Workflow der Auftrags-
        art (Standard: nur die Bestellbestätigung — keine Rechnung mehr;
        Rechnung wird im Workflow auf Lieferschein/Leistungsnachweis
        ausgestellt). Versanddialog dynamisch je erzeugtem Dokument."""
        zahlung = self._zahlung()
        from core.paypal_zahlung import validierungsfehler
        paypal_fehler=validierungsfehler(zahlung)
        if paypal_fehler:return QMessageBox.warning(self,"PayPal",paypal_fehler)
        if self._aktive_formular_cfg().get("zahlung", "pflicht") == "pflicht" \
                and (not zahlung or not zahlung["methoden"]):
            return QMessageBox.information(
                self, "Zahlung",
                "Bitte mindestens eine Zahlungsmethode wählen.")
        nummer = self.e_nummer.text().strip()
        vollstaendig = QMessageBox.question(
            self, "Auftrag vollständig?",
            "Ist dieser Auftrag vollständig?\n\n"
            "Ja  -> die im Workflow konfigurierten Dokumente werden "
            "erstellt\nNein -> Auftrag wird als ENTWURF gespeichert",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes) == QMessageBox.Yes
        from core.entwurfsablage import ist_entwurf, entwurfsnummer, finale_entwurfsnummer
        vorhandener_entwurf = bool(self.rec and ist_entwurf(self.rec))
        abschliessen = vollstaendig and vorhandener_entwurf
        alte_nr = self.rec.get('rechnungsnummer') if vorhandener_entwurf else None
        uebernehmen = True
        if abschliessen:
            from core.beleg_hierarchie import auftragskinder
            try:
                nummer = finale_entwurfsnummer(nummer, self.app.belege_records, self.rec)
            except ValueError as exc:
                return QMessageBox.warning(self, "Belegnummer", str(exc))
            if alte_nr != nummer and QMessageBox.question(
                    self, "Dokumentnummer ändern",
                    f"Die Dokumentnummer ändert sich von {alte_nr} zu {nummer}. Unter der neuen Nummer speichern?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            alte_docs = [r for r in auftragskinder(self.rec, self.app.belege_records) if ist_entwurf(r)]
            ueb = getattr(self.app, 'uebersicht_tab', None)
            if alte_docs and ueb is not None and hasattr(ueb, '_entwurfsdokumente_fragen'):
                uebernehmen = ueb._entwurfsdokumente_fragen(alte_nr, alte_docs)
                if uebernehmen is None:
                    return
        elif not vollstaendig:
            # Keep the draft's identity and assigned provisional number when
            # saving it again, including collision suffixes.
            nummer = alte_nr if vorhandener_entwurf else entwurfsnummer(nummer)
            self.e_nummer.setText(nummer)
        self.bestellnr = nummer

        try:
            from services.dokument_anhaenge import persistieren
            self._gesicherte_anhaenge = persistieren(
                self.anhaenge_editor.eintraege(), uuid.uuid4().hex)
        except Exception as exc:
            return QMessageBox.warning(self, "Anlagen speichern", str(exc))
        from application.beleg_batch_service import BelegBatch
        batch = BelegBatch(self.app.belege_records)
        if self.rec and self.rec in self.app.belege_records and not vorhandener_entwurf:
            batch.entfernen(self.rec)

        try:
            best = self._build_record(
                "Bestellung", nummer, zahlung,
                status_override="offen" if vollstaendig else "entwurf")
        except ValueError as exc:
            if not (getattr(self, "_vertrags_folge", None) or (self.rec or {}).get("vertragsbezug")):
                raise
            return QMessageBox.warning(self, "Vertragsbezug", str(exc))
        best["bestellnr"] = nummer
        best["entwurf"] = not vollstaendig
        best["auftragsart"] = (self.auftragsart.currentText()
                               if self.auftragsart else "Bestellung")
        # Die Bestellung selbst enthält keine Angebots- oder Rechnungsreferenz.
        best.pop("angebot_fuer", None)
        if getattr(self, "leistung_art", None) is not None:
            best["inhalt_art"] = self.leistung_art.currentText()
        best.pop("rechnung_fuer", None)
        if _art_wiederkehrend(best["auftragsart"]):
            from application.abo_verwaltung import abo_plan_beim_speichern
            best["abo"] = abo_plan_beim_speichern(self.rec, {
                "intervall": self.abo_intervall.currentText(),
                "ende": self.e_abo_ende.text().strip() or None,
                "abrechnung_tag": (self.e_abo_tag.value()
                    if self.e_abo_tag.value() > 0 else None),
            }, vollstaendig=vollstaendig, heute=datetime.now().date())
        best["verlauf"] = list((self.rec or {}).get("verlauf", []))
        best["verlauf"].append({
            "zeit": datetime.now().strftime("%d.%m.%Y %H:%M:%S"),
            "text": f"{best['auftragsart']} {nummer} "
                    + ("erstellt (vollständig)" if vollstaendig
                       else "als Entwurf erstellt"),
        })
        if abschliessen:
            from application.auftrags_finalisierung_service import finalisiere_entwurf
            from core.workflow import auto_dokumente
            from core.storage import next_gutscheinnr
            try:
                finalisiere_entwurf(batch, self.rec, nummer,
                    unterdokumente_uebernehmen=uebernehmen,
                    automatische_typen=auto_dokumente(best['auftragsart']),
                    konfiguration=self.cfg_fuer, nummer_erzeugen=self.app._make_belegnr,
                    lieferschein_nummer=next_lieferscheinnr, gutschein_nummer=next_gutscheinnr,
                    aktualisierte_daten=best,
                    rueckzahlung_bestaetigen=lambda rec, stand: rueckzahlung_abfragen(self, self.app, rec, stand),
                    anzahlungsquittungen_anlegen=lambda rec, stand: anzahlungsquittungen_aus_entwurf(self.app, rec, stand))
            except ValueError as exc:
                return QMessageBox.warning(self, "Auftrag nicht fertiggestellt", str(exc))
            best = batch.bearbeiten(self.rec)
        elif vorhandener_entwurf:
            # Same draft, not a new order. Preserve existing links and ID.
            batch.bearbeiten(self.rec).update(best, id=self.rec['id'])
            best = batch.bearbeiten(self.rec)
        else:
            batch.hinzufuegen(best)

        # Eine eventuell bestehende Angebotsverknüpfung wird erst beim
        # erfolgreichen Commit sichtbar, nicht schon während der Signierung.
        angebot_rec = batch.suchen(typ="Angebot", nummer=getattr(self, "_angebot_fuer", ""))
        if angebot_rec is not None:
            angenommen = batch.bearbeiten(angebot_rec)
            angenommen["bestellung_fuer"] = nummer
            angenommen["angebots_status"] = "angenommen"

        erzeugt = []
        if vollstaendig:
            from core.workflow import auto_dokumente as _wf_auto
            from application.beleg_batch_nummern import freie_stapelnummer
            from core.beleg_hierarchie import auftragskinder
            for auto_typ in _wf_auto(best.get("auftragsart", "Bestellung")):
                if abschliessen and any(r.get('typ') == auto_typ and r.get('status') != 'storniert'
                                       for r in auftragskinder(best, batch.eintraege())):
                    continue
                doc = self._build_record(
                    auto_typ, freie_stapelnummer(batch, self.app._make_belegnr(auto_typ)), None,
                    status_override="ausgestellt")
                doc["bestellnr"] = nummer
                if auto_typ == "Rechnung" and doc["beleg_richtung"] == "ausgang":
                    doc.update(kaeuferreferenz=nummer,
                               kaeuferreferenz_automatisch=True)
                if not self.cfg_fuer(auto_typ).get("zaehlt_betrag", True):
                    doc["gesamtbetrag"] = 0.0
                batch.hinzufuegen(doc)
                batch.verlauf(nummer, f"{auto_typ} {doc['rechnungsnummer']} "
                                    "automatisch erstellt", bezug=best)
                erzeugt.append(doc)

            # Auch Lieferschein/Leistungsnachweis werden vor der einen
            # Datenbankbuchung vorbereitet; der spätere Nach-Erstellung-Dialog
            # kann dadurch niemals einen bereits halb gespeicherten Auftrag
            # hinterlassen.
            from application.auftrags_folgedokumente import vorbereiten_aushang_dokumente
            art_wahl = (self.leistung_art.currentText()
                        if getattr(self, "leistung_art", None) is not None
                        else "Automatisch (nach Positionen)")
            for aushang in vorbereiten_aushang_dokumente(
                    best, art_wahl, batch.eintraege(),
                    lambda typ: freie_stapelnummer(batch, next_lieferscheinnr() if typ == "Lieferschein"
                                 else self.app._make_belegnr(typ))):
                batch.hinzufuegen(aushang)
                batch.verlauf(nummer,
                    f"{aushang['typ']} {aushang['rechnungsnummer']} "
                    f"automatisch erstellt (Art: {art_wahl})", bezug=best)

        # Sämtliche Dokumente, der Auftragsverlauf und die Angebotsreferenz
        # werden einmalig als EIN Geschäftsfall gespeichert. Bei SQL-Fehlern
        # bleibt die UI-Liste komplett unverändert.
        batch.commit()
        if vorhandener_entwurf:
            best = self.rec
        if not vollstaendig:
            self.created_record = best
            self.app.refresh_belege_view()
            ueb = getattr(self.app, "uebersicht_tab", None)
            if ueb is not None:
                ueb.neu_erstellten_beleg_auswaehlen(best)
            QMessageBox.information(
                self, "Entwurf gespeichert",
                f"{best.get('auftragsart', 'Bestellung')} {nummer} wurde "
                "als ENTWURF gespeichert.\n\nDie Dokumente des Workflows "
                "werden erst bei Fertigstellung des Auftrags erstellt.")
            self._dirty = False
            return self.accept()
        self.created_record = best
        self.app.refresh_belege_view()
        ueb = getattr(self.app, "uebersicht_tab", None)
        if ueb is not None:
            ueb.neu_erstellten_beleg_auswaehlen(best)
        # PDF-Vorschauen asynchron vorbauen (Hintergrund, still) —
        # Vorschau/Druck der Workflow-Dokumente ohne Word-Wartezeit.
        for doc in erzeugt:
            try:
                self.app.pdf_service.warme_vorschau(doc)
            except Exception:
                pass

        # ---- EIN gemeinsamer Nach-Erstellung-Dialog (dynamisch +
        # konfigurierbar in Einstellungen → Nach-Erstellung): Senden /
        # PDF öffnen / (bei Brief-Ausgabe) drucken. Voreinstellungen
        # aus den Einstellungen, 'nicht mehr fragen' respektiert. ----
        if erzeugt:
            self._nach_erstellung_dialog(erzeugt)

        # Aushänge sind bereits im gemeinsamen Commit enthalten.
        self._dirty = False
        self.accept()


    def _nach_erstellung_dialog(self, erzeugt):
        """Konfigurierbarer Nach-Erstellung-Dialog: Voreinstellungen
        kommen aus der nach_erstellung-Config des Dokumenttyps
        (Dokumente-Tab → Dokumenttypen → Nach-Erstellung); fehlen sie,
        gilt die globale Einstellung (Allgemein-Panel). Je erzeugtem
        Dokument: E-Mail senden / PDF öffnen — bei Brief-Ausgabe
        zusätzlich 'Jetzt drucken', bei 'Brief ohne Fenster' das
        Adressetikett."""
        from ui.nach_erstellung_aktionen import auswahl_nach_erstellung
        wahl = self._ausgabe_wahl() if hasattr(self, '_ausgabe_wahl') else None
        brief = bool(wahl and wahl.get('art') == 'brief')
        ohne_fenster = bool(brief and wahl.get('umschlag') == 'ohne-fenster')
        ausgewaehlt = auswahl_nach_erstellung(
            self, erzeugt, self.cfg, brief=brief,
            ohne_fenster=ohne_fenster)
        if not ausgewaehlt:
            return
        for d, aktionen in ausgewaehlt:
            cb_druck = aktionen.get('druck', False)
            cb_mail = aktionen.get('email', False)
            cb_pdf = aktionen.get('pdf', False)
            cb_etikett = aktionen.get('etikett', False)
            druck_ok = False
            if cb_druck:
                try:
                    druck_ok = self.app.druck_service.print_record(d) is not False
                except Exception as exc:
                    QMessageBox.warning(
                        self, "Drucken",
                        f"Druck von {d.get('rechnungsnummer', '')} "
                        f"fehlgeschlagen: {exc}")
            if druck_ok and cb_etikett:
                try:
                    from documents.fill import baue_adress_etikett_pdf
                    from services.tmp_datei import beleg_temp_datei
                    from settings import load_settings
                    config = load_settings()
                    drucker = str(config.get('etikettendrucker') or
                                  config.get('etikett_drucker') or '').strip()
                    if not drucker:
                        raise ValueError(
                            'Kein Etikettendrucker konfiguriert. Bitte unter '
                            'Einstellungen den Etikettendrucker auswählen. '
                            'Der Brief wurde bereits gedruckt.')
                    etikett = beleg_temp_datei(
                        'Etikett', d.get('rechnungsnummer', ''), '.pdf')
                    if not baue_adress_etikett_pdf(d, etikett,
                                                    direkt_etikett=True):
                        raise ValueError('Für das Etikett fehlt die Empfängeranschrift.')
                    gedruckt = self.app.druck_service.print_adressetikett(
                        etikett, druckername=drucker)
                    if gedruckt is False:
                        QMessageBox.warning(self, 'Adressetikett',
                                            'Etikettendruck wurde abgebrochen.')
                except Exception as exc:
                    QMessageBox.warning(
                        self, 'Adressetikett',
                        f'Etikett für {d.get("rechnungsnummer", "")} '
                        f'fehlgeschlagen: {exc}')
            if cb_mail:
                try:
                    self.app._email_for_record(d, ausloeser="nach_erstellung")
                except Exception as exc:
                    QMessageBox.warning(
                        self, "E-Mail",
                        f"E-Mail für {d.get('rechnungsnummer', '')} "
                        f"fehlgeschlagen: {exc}")
            if cb_pdf:
                try:
                    from services.tmp_datei import beleg_temp_datei
                    pdf = beleg_temp_datei(
                        d.get("typ", "Beleg"),
                        d.get("rechnungsnummer", ""), ".pdf")
                    build_pdf = getattr(self.app, '_build_versand_pdf', self.app._build_record_pdf)
                    build_pdf(d, pdf)
                    self.app._open_file(pdf)
                except Exception as exc:
                    QMessageBox.warning(
                        self, "PDF",
                        f"PDF für {d.get('rechnungsnummer', '')} "
                        f"fehlgeschlagen: {exc}")
            if aktionen.get('speichern'):
                from PySide6.QtWidgets import QFileDialog
                ziel, _ = QFileDialog.getSaveFileName(
                    self, 'PDF speichern unter',
                    f"{d.get('rechnungsnummer') or 'Beleg'}.pdf", 'PDF (*.pdf)')
                if ziel:
                    try:
                        build_pdf = getattr(self.app, '_build_versand_pdf', self.app._build_record_pdf)
                        build_pdf(d, ziel)
                    except Exception as exc:
                        QMessageBox.warning(self, 'PDF speichern',
                            f"Das Dokument konnte nicht gespeichert werden: {exc}")


    def _aushang_nach_art(self, best, art_wahl):
        """Kompatibler Einzelaufruf, falls Aushänge später ergänzt werden.

        Auch dieser Pfad verwendet dieselbe Fachfunktion und genau einen
        Commit für Aushänge und Auftragsverlauf.
        """
        from application.beleg_batch_service import BelegBatch
        from application.auftrags_folgedokumente import vorbereiten_aushang_dokumente
        batch = BelegBatch(self.app.belege_records)
        neu = vorbereiten_aushang_dokumente(
            best, art_wahl, batch.eintraege(),
            lambda typ: (next_lieferscheinnr() if typ == "Lieferschein"
                         else self.app._make_belegnr(typ)))
        for aushang in neu:
            batch.hinzufuegen(aushang)
            batch.verlauf(best.get('bestellnr') or best.get('rechnungsnummer'),
                         f"{aushang['typ']} {aushang['rechnungsnummer']} "
                         f"automatisch erstellt (Art: {art_wahl})", bezug=best)
        if neu:
            batch.commit()
        return neu
