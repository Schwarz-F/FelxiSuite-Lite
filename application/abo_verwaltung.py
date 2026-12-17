# -*- coding: utf-8 -*-
"""Abonnements: Terminplanung, Abrechnung und Versand.

Die Hauptfensterklasse verwendet diese Termin- und Abrechnungslogik über
AboVerwaltungMixin.
"""
from copy import deepcopy
from datetime import date, datetime, timedelta
import logging
import uuid

from application.beleg_batch_service import BelegKonflikt
from core.auftragstypen import wiederkehrend as _art_wiederkehrend
from core.berechnung import brutto_summe
from core.normalized_store import _digest
from core.storage import load_belege, save_belege, transaction


class AboVerwaltungMixin:
    # ------------------------------------------------------- Abonnements
    ABO_MONATE = {"monatlich": 1, "quartalsweise": 3,
                  "halbjährlich": 6, "jährlich": 12}

    @staticmethod
    def _abo_addiere_monate(d, monate):
        """Datum + n Monate, Monatsende gesichert (31.1. + 1 M -> 28./29.2.)."""
        y = d.year + (d.month - 1 + monate) // 12
        m = (d.month - 1 + monate) % 12 + 1
        schalt = (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0))
        tage_im_monat = [31, 29 if schalt else 28, 31, 30, 31, 30,
                         31, 31, 30, 31, 30, 31][m - 1]
        return d.replace(year=y, month=m, day=min(d.day, tage_im_monat))

    @staticmethod
    def _abo_termin_fuer_monat(jahr, monat, tag):
        """Abrechnungstermin im Zielmonat: verankerter Tag des Monats,
        in kürzeren Monaten aufs Monatsende geklemmt (31. -> 28./29.2.)."""
        y = jahr + (monat - 1) // 12
        m = (monat - 1) % 12 + 1
        schalt = (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0))
        dim = [31, 29 if schalt else 28, 31, 30, 31, 30,
               31, 31, 30, 31, 30, 31][m - 1]
        return date(y, m, min(int(tag), dim))

    def _abo_anker_tag(self, best):
        """Verankerter Abrechnungstag = Original-Tag des Auftragsdatums
        (bleibt über alle Abrechnungen erhalten, kein Drift)."""
        abo = best.get("abo") or {}
        try:
            if abo.get("abrechnung_tag"):
                return int(abo["abrechnung_tag"])
        except (ValueError, TypeError):
            pass
        try:
            return datetime.strptime(best.get("datum", ""),
                                     "%d.%m.%Y").day
        except (ValueError, TypeError):
            return None

    def _abo_ist_faellig(self, best, heute):
        """True, wenn beim Abonnement die nächste Abrechnung fällig ist.
        Massgeblich ist der geplante Termin (verankerter Tag des Monats);
        ohne gespeicherten Termin wird er aus letzter Abrechnung/Auftrag
        plus Intervall abgeleitet."""
        if best.get("typ") != "Bestellung" \
                or not _art_wiederkehrend(best.get("auftragsart")):
            return False
        if best.get("entwurf") or best.get("status") in (
                "storniert", "abgebrochen", "entwurf"):
            return False
        abo = best.get("abo") or {}
        if abo.get("ende"):
            try:
                if datetime.strptime(abo["ende"], "%d.%m.%Y").date() < heute:
                    return False            # Laufzeit beendet
            except (ValueError, TypeError):
                pass
        tag = self._abo_anker_tag(best)
        if not tag:
            return False
        if abo.get("naechste_abrechnung"):
            try:
                ziel = datetime.strptime(abo["naechste_abrechnung"],
                                         "%d.%m.%Y").date()
            except (ValueError, TypeError):
                return False
            return ziel <= heute
        monate = self.ABO_MONATE.get(
            (abo.get("intervall") or "monatlich").lower(), 1)
        basis_s = abo.get("letzte_rechnung") or best.get("datum")
        try:
            basis = datetime.strptime(basis_s, "%d.%m.%Y").date()
        except (ValueError, TypeError):
            return False
        ziel = self._abo_termin_fuer_monat(basis.year,
                                           basis.month + monate, tag)
        return ziel <= heute

    def _abo_naechster_termin(self, best, heute):
        """Nächster geplanter Abrechnungstermin eines aktiven Abonnements
        als date (oder None). Massgeblich ist der gespeicherte Termin
        (naechste_abrechnung) bzw. der aus letzter Abrechnung/Auftrag
        abgeleitete Slot – bei überfälligen Abos wird iteriert, bis der
        Termin in der Zukunft liegt."""
        if best.get("typ") != "Bestellung" \
                or not _art_wiederkehrend(best.get("auftragsart")):
            return None
        if best.get("entwurf") or best.get("status") in (
                "storniert", "abgebrochen", "entwurf"):
            return None
        abo = best.get("abo") or {}
        ende = None
        if abo.get("ende"):
            try:
                ende = datetime.strptime(abo["ende"], "%d.%m.%Y").date()
            except (ValueError, TypeError):
                ende = None
        tag = self._abo_anker_tag(best)
        if not tag:
            return None
        monate = self.ABO_MONATE.get(
            (abo.get("intervall") or "monatlich").lower(), 1)
        if abo.get("naechste_abrechnung"):
            try:
                ziel = datetime.strptime(abo["naechste_abrechnung"],
                                         "%d.%m.%Y").date()
            except (ValueError, TypeError):
                return None
            # Überfällig: auf den nächsten zukünftigen Slot schieben
            while ziel < heute:
                ziel = self._abo_termin_fuer_monat(ziel.year,
                                                   ziel.month + monate, tag)
        else:
            basis_s = abo.get("letzte_rechnung") or best.get("datum")
            try:
                basis = datetime.strptime(basis_s, "%d.%m.%Y").date()
            except (ValueError, TypeError):
                return None
            ziel = self._abo_termin_fuer_monat(basis.year,
                                               basis.month + monate, tag)
            while ziel < heute:
                ziel = self._abo_termin_fuer_monat(ziel.year,
                                                   ziel.month + monate, tag)
        if ende and ziel > ende:
            return None            # Termin liegt nach dem Laufzeit-Ende
        return ziel

    def abo_termine_vorschau(self, monate_voraus=6, heute=None):
        """Kommende Abrechnungstermine aller aktiven Abonnements für die
        nächsten monate_voraus Monate. Liefert sortierte Einträge
        (termin, bestellnr, kunde, intervall, betrag, ende_str)."""
        heute = heute or date.today()
        horizont = self._abo_termin_fuer_monat(heute.year,
                                               heute.month + monate_voraus,
                                               heute.day)
        eintraege = []
        for best in list(self.belege_records):
            if best.get("typ") != "Bestellung" \
                    or not _art_wiederkehrend(best.get("auftragsart")):
                continue
            if best.get("entwurf") or best.get("status") in (
                    "storniert", "abgebrochen", "entwurf"):
                continue
            abo = best.get("abo") or {}
            tag = self._abo_anker_tag(best)
            if not tag:
                continue
            monate = self.ABO_MONATE.get(
                (abo.get("intervall") or "monatlich").lower(), 1)
            # Erster Termin ab heute; dann alle Slots bis zum Horizont
            ziel = self._abo_naechster_termin(best, heute)
            ende = None
            if abo.get("ende"):
                try:
                    ende = datetime.strptime(abo["ende"],
                                             "%d.%m.%Y").date()
                except (ValueError, TypeError):
                    ende = None
            items = best.get("items", [])
            betrag = brutto_summe(items)
            intv = (abo.get("intervall") or "monatlich").capitalize()
            guard = 0
            while ziel and ziel <= horizont \
                    and not (ende and ziel > ende) and guard < 60:
                eintraege.append({
                    "termin": ziel,
                    "bestellnr": best.get("bestellnr", ""),
                    "kunde": (best.get("empfaenger") or {}).get("name", ""),
                    "intervall": intv,
                    "betrag": betrag,
                    "ende": ende.strftime("%d.%m.%Y") if ende else "",
                })
                ziel = self._abo_termin_fuer_monat(ziel.year,
                                                   ziel.month + monate, tag)
                guard += 1
        eintraege.sort(key=lambda e: (e["termin"], e["bestellnr"]))
        return eintraege

    def _abrechnung_fuer_abo(self, best, heute):
        """Erzeugt die nächste Rechnung für ein fälliges Abonnement.

        Die Abrechnung bleibt am verankerten Tag des Monats (Original-Tag
        des Auftragsdatums) – in kürzeren Monaten wird zum Monatsende
        abgerechnet. Jede Aborechnung erhält einen Hinweis auf die
        Verankerung und den nächsten Termin."""
        abo = best.get("abo") or {}
        monate = self.ABO_MONATE.get(
            (abo.get("intervall") or "monatlich").lower(), 1)
        tag = self._abo_anker_tag(best) or heute.day
        basis_s = (abo.get("naechste_abrechnung")
                   or abo.get("letzte_rechnung") or best.get("datum"))
        try:
            basis = datetime.strptime(basis_s, "%d.%m.%Y").date()
        except (ValueError, TypeError):
            basis = heute
        # Abgerechneter Slot: geplanter Termin bzw. aus Basis abgeleitet
        if abo.get("naechste_abrechnung"):
            try:
                ziel = datetime.strptime(abo["naechste_abrechnung"],
                                         "%d.%m.%Y").date()
            except (ValueError, TypeError):
                ziel = self._abo_termin_fuer_monat(
                    basis.year, basis.month + monate, tag)
        else:
            ziel = self._abo_termin_fuer_monat(basis.year,
                                               basis.month + monate, tag)
        naechster = self._abo_termin_fuer_monat(ziel.year,
                                                ziel.month + monate, tag)
        items = [dict(it) for it in best.get("items", [])]
        gesamt = brutto_summe(items)
        faellig = (heute + timedelta(days=14)).strftime("%d.%m.%Y")
        nummer = self._make_belegnr("Rechnung")
        notiz = (f"Abonnements-Abrechnung: jeweils zum {tag}. des Monats "
                 f"(in kürzeren Monaten zum Monatsende). Nächste "
                 f"Abrechnung: {naechster.strftime('%d.%m.%Y')}.")
        bestehender_footer = best.get("footer_notes") or ""
        footer_notes = notiz + (("\n" + bestehender_footer)
                                if bestehender_footer else "")
        rec = {
            "id": uuid.uuid4().hex,
            "rechnungsnummer": nummer, "typ": "Rechnung",
            "firma_snapshot": best.get("firma_snapshot", {}),
            "empfaenger": dict(best.get("empfaenger", {})),
            "items": items,
            "footer_notes": footer_notes,
            "datum": heute.strftime("%d.%m.%Y"),
            "uhrzeit": datetime.now().strftime("%H:%M:%S"),
            "faellig": faellig,
            "gesamtbetrag": gesamt, "bezahlter_betrag": 0.0,
            "status": "ausstehend", "mahnstufe": 0, "mahnungen": [],
            "pdf_pfad": None, "zahlung": best.get("zahlung"),
            "bestellnr": best.get("rechnungsnummer", ""),
            "abo_rechnung": True,
        }
        session = getattr(self, "session", None)
        if session:
            rec["ersteller"] = rec["bearbeiter"] = session.name or session.login
        self.belege_records.append(rec)
        best.setdefault("abo", {})
        best["abo"]["abrechnung_tag"] = tag
        best["abo"]["letzte_rechnung"] = heute.strftime("%d.%m.%Y")
        best["abo"]["naechste_abrechnung"] = \
            naechster.strftime("%d.%m.%Y")
        self.bestellung_log(
            best.get("rechnungsnummer", ""),
            f"Aborechnung {nummer} automatisch erstellt "
            f"(Intervall {abo.get('intervall', 'monatlich')}, "
            f"{gesamt:.2f} EUR, nächste Abrechnung "
            f"{naechster.strftime('%d.%m.%Y')})")
        self._deduct_stock(items)
        return rec

    def abonnements_abbuchen(self, still=False):
        """Alle fälligen Abonnements abrechnen (Start-Check + manuell).

        still=True erzeugt keinen Hinweis-Dialog (für Tests)."""
        heute = datetime.now().date()
        faellige = [best for best in self.belege_records if self._abo_ist_faellig(best, heute)]
        if not faellige:
            return []
        alte_liste = self.belege_records[:]
        alte_auftragsstaende = [(best, deepcopy(best)) for best in faellige]
        try:
            with transaction():
                if _digest(load_belege()) != _digest(alte_liste):
                    raise BelegKonflikt("Belegbestand wurde zwischenzeitlich geändert.")
                erstellte = [self._abrechnung_fuer_abo(best, heute) for best in faellige]
                save_belege(self.belege_records)
        except Exception as exc:
            for auftrag, alt in alte_auftragsstaende:
                auftrag.clear()
                auftrag.update(alt)
            self.belege_records[:] = alte_liste
            if still:
                raise
            logging.getLogger(__name__).exception("Abonnementabrechnung fehlgeschlagen")
            self.info("Abonnementabrechnung fehlgeschlagen", str(exc))
            return []
        if erstellte:
            self.refresh_belege_view()
            if not still:
                nrs = "\n".join(
                    f"• {r['rechnungsnummer']} – "
                    f"{(r.get('empfaenger') or {}).get('name', '') or 'ohne Empfänger'} "
                    f"({r.get('gesamtbetrag', 0):.2f} EUR, "
                    f"Auftrag {r.get('bestellnr', '')})"
                    for r in erstellte)
                self.info(
                    "Abonnements abgerechnet",
                    f"Es wurden {len(erstellte)} Rechnung(en) für fällige "
                    f"Abonnements erstellt:\n\n{nrs}")
                # Nachfragen, ob die Rechnungen per E-Mail versendet werden
                self._aborechnungen_versand_anbieten(erstellte)
        return erstellte

    def _aborechnungen_versand_anbieten(self, erstellte):
        """Fragt nach dem Aborechnungs-Lauf, ob die erstellten Rechnungen
        per E-Mail an die Kunden gesendet werden sollen (nur Empfänger
        mit hinterlegter E-Mail; Rechnungen ohne E-Mail werden
        übersprungen)."""
        mit_mail = [r for r in erstellte
                    if (r.get("empfaenger") or {}).get("email")]
        ohne = len(erstellte) - len(mit_mail)
        if not mit_mail:
            if erstellte:
                self.info(
                    "E-Mail-Versand",
                    "Keine der neuen Aborechnungen hat eine "
                    "Empfänger-E-Mail hinterlegt – kein Versand möglich.")
            return
        liste = "\n".join(
            f"• {r['rechnungsnummer']} → "
            f"{r['empfaenger']['email']}"
            for r in mit_mail)
        nachricht = ("Sollen die erstellten Aborechnungen per E-Mail an "
                     f"die Kunden gesendet werden?\n\n{liste}")
        if ohne:
            nachricht += (f"\n\n({ohne} Rechnung(en) ohne Empfänger-E-Mail "
                          "werden übersprungen.)")
        if not self.ask("Aborechnungen senden", nachricht):
            return
        gesendet, fehler = 0, []
        for r in mit_mail:
            try:
                self._email_for_record(r)
                gesendet += 1
            except Exception as exc:
                fehler.append(f"{r.get('rechnungsnummer', '')}: {exc}")
            self.bestellung_log(
                r.get("bestellnr"),
                f"Aborechnung {r.get('rechnungsnummer', '')} per E-Mail "
                "versendet")
        if fehler:
            self.error("E-Mail-Versand",
                       "Fehler beim Versand:\n" + "\n".join(fehler))
        else:
            self.info("E-Mail-Versand",
                      f"{gesendet} Aborechnung(en) im E-Mail-Programm "
                      "vorbereitet.")

    def _abo_abbrechen(self):
        """Abo-Abbruch für gewählte Bestellung(en): 'abo' leeren und
        geplante Wiederholungen stoppen (Bestellung bleibt erhalten)."""
        bests = [r for r in self._get_selected_belege()
                 if r.get("typ") == "Bestellung"]
        if not bests:
            self.info(
                "Abo abbrechen",
                "Bitte wählen Sie zuerst eine Bestellung mit aktivem "
                "Abonnement aus.")
            return
        geaendert = []
        for best in bests:
            if not best.get("abo"):
                continue
            best["abo"] = {}
            self.bestellung_log(
                best.get("rechnungsnummer", ""),
                "Abonnement abgebrochen – keine weiteren Abrechnungen")
            geaendert.append(best.get("rechnungsnummer", ""))
        if not geaendert:
            self.info("Abo abbrechen",
                      "Die gewählten Bestellungen haben kein aktives "
                      "Abonnement.")
            return
        save_belege(self.belege_records)
        self.refresh_belege_view()
        self.info("Abo abgebrochen",
                  "Abonnement(s) beendet für:\n" + "\n".join(
                      f"• {n}" for n in geaendert))

