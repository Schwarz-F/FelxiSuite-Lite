# -*- coding: utf-8 -*-
"""Abonnements: Terminplanung, Abrechnung und Versand.

Die Hauptfensterklasse verwendet diese Termin- und Abrechnungslogik über
AboVerwaltungMixin.
"""
from copy import deepcopy
from datetime import date, datetime, timedelta
import logging
import uuid

from application.beleg_batch_service import BelegBatch, BelegKonflikt
from application.beleg_batch_nummern import freie_stapelnummer
from types import SimpleNamespace
from core.berechnung import compute_tax_breakdown
from core.auftragstypen import wiederkehrend as _art_wiederkehrend
from core.berechnung import brutto_summe
from core.normalized_store import _digest
from core.storage import load_belege, save_belege, transaction


def abo_plan_beim_speichern(vorher, neuer_plan, *, vollstaendig, heute):
    """Erhalt bestehender Abrechnungsslots bei normalen Auftragsänderungen."""
    alt = (vorher or {}).get("abo")
    neuer_plan = dict(neuer_plan)
    if (vorher or {}).get("typ") == "Bestellung" and _art_wiederkehrend((vorher or {}).get("auftragsart")):
        if alt == {}:
            # Abbruch darf durch bloßes Öffnen/Speichern nicht rückgängig werden.
            return {}
        if isinstance(alt, dict) and alt:
            if alt.get("letzte_rechnung"):
                neuer_plan["letzte_rechnung"] = alt["letzte_rechnung"]
            elif vollstaendig and (vorher or {}).get("entwurf"):
                neuer_plan["letzte_rechnung"] = heute.strftime("%d.%m.%Y")
            else:
                neuer_plan["letzte_rechnung"] = None
            if (str(alt.get("intervall") or "monatlich").lower()
                    == str(neuer_plan.get("intervall") or "monatlich").lower()
                    and (alt.get("abrechnung_tag") or 0) == (neuer_plan.get("abrechnung_tag") or 0)
                    and alt.get("naechste_abrechnung")):
                neuer_plan["naechste_abrechnung"] = alt["naechste_abrechnung"]
            return neuer_plan
    neuer_plan["letzte_rechnung"] = heute.strftime("%d.%m.%Y") if vollstaendig else None
    return neuer_plan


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
                tag = int(abo["abrechnung_tag"])
                return tag if 1 <= tag <= 31 else None
        except (ValueError, TypeError, OverflowError):
            return None
        try:
            return datetime.strptime(best.get("datum", ""),
                                     "%d.%m.%Y").day
        except (ValueError, TypeError):
            return None

    def _abo_aktiv(self, best):
        abo = best.get("abo")
        if (best.get("typ") != "Bestellung"
                or not _art_wiederkehrend(best.get("auftragsart"))
                or best.get("entwurf")
                or best.get("status") in ("storniert", "abgebrochen", "entwurf")
                or not isinstance(abo, dict) or not abo):
            return False
        return str(abo.get("intervall") or "monatlich").lower() in self.ABO_MONATE

    def _abo_darf(self, aktion="auftraege.abo_abbuchen"):
        session = getattr(self, "session", None)
        try:
            return bool(session and not getattr(self, "_gesperrt", False)
                        and not getattr(self, "_logged_out", False)
                        and session.darf_aktion(aktion))
        except (AttributeError, RuntimeError):
            return False

    def _abo_ist_faellig(self, best, heute):
        """True, wenn beim Abonnement die nächste Abrechnung fällig ist.
        Massgeblich ist der geplante Termin (verankerter Tag des Monats);
        ohne gespeicherten Termin wird er aus letzter Abrechnung/Auftrag
        plus Intervall abgeleitet."""
        if not self._abo_aktiv(best):
            return False
        abo = best.get("abo") or {}
        if abo.get("ende"):
            try:
                if datetime.strptime(abo["ende"], "%d.%m.%Y").date() < heute:
                    return False            # Laufzeit beendet
            except (ValueError, TypeError):
                return False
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
        if not self._abo_aktiv(best):
            return None
        abo = best.get("abo") or {}
        ende = None
        if abo.get("ende"):
            try:
                ende = datetime.strptime(abo["ende"], "%d.%m.%Y").date()
            except (ValueError, TypeError):
                return None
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
            if not self._abo_aktiv(best):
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
                    "bestellnr": best.get("bestellnr") or best.get("rechnungsnummer", ""),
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
        # Eindeutiger Abrechnungsslot. Ein zurückgesetzter Termin darf
        # keine zweite Forderung für denselben Zeitraum erzeugen.
        from core.beleg_hierarchie import gleiche_firma, firmenindex
        index = firmenindex()
        slot = ziel.strftime("%d.%m.%Y")
        if any(r.get("abo_rechnung") and r.get("bestellnr") == best.get("rechnungsnummer")
               and r.get("abo_abrechnungstermin") == slot and gleiche_firma(r, best, index)
               for r in self.belege_records):
            raise BelegKonflikt(f"Der Abrechnungstermin {slot} wurde bereits abgerechnet.")
        from core.doktypen import doktyp
        cfg = doktyp("Rechnung")
        items = deepcopy(best.get("items", []))
        compute_tax_breakdown(items)
        gesamt = brutto_summe(items)
        tage = cfg.get("faellig_tage")
        faellig = (heute + timedelta(days=int(tage))).strftime("%d.%m.%Y") if tage is not None else None
        nummer = freie_stapelnummer(SimpleNamespace(eintraege=lambda: self.belege_records),
                                    self._make_belegnr("Rechnung"))
        notiz = (f"Abonnements-Abrechnung: jeweils zum {tag}. des Monats "
                 f"(in kürzeren Monaten zum Monatsende). Nächste "
                 f"Abrechnung: {naechster.strftime('%d.%m.%Y')}.")
        bestehender_footer = best.get("footer_notes") or ""
        footer_notes = notiz + (("\n" + bestehender_footer)
                                if bestehender_footer else "")
        rec = {
            "id": uuid.uuid4().hex,
            "rechnungsnummer": nummer, "typ": "Rechnung",
            "firma_snapshot": deepcopy(best.get("firma_snapshot") or {}),
            "beleg_richtung": "ausgang", "buchungsart": "umsatz",
            "empfaenger": dict(best.get("empfaenger", {})),
            "items": items,
            "footer_notes": footer_notes,
            "datum": heute.strftime("%d.%m.%Y"),
            "uhrzeit": datetime.now().strftime("%H:%M:%S"),
            "faellig": faellig,
            "gesamtbetrag": gesamt, "bezahlter_betrag": 0.0,
            "status": "ausstehend", "mahnstufe": 0, "mahnungen": [],
            "pdf_pfad": None, "zahlung": deepcopy(best.get("zahlung")),
            "rabatt": deepcopy(best.get("rabatt")),
            "bestellnr": best.get("rechnungsnummer", ""),
            "abo_rechnung": True,
            "abo_abrechnungstermin": ziel.strftime("%d.%m.%Y"),
        }
        if best.get("unternehmen_profil"):
            rec["unternehmen_profil"] = best["unternehmen_profil"]
        session = getattr(self, "session", None)
        if session:
            rec["ersteller"] = rec["bearbeiter"] = session.name or session.login
        self.belege_records.append(rec)
        best.setdefault("abo", {})
        best["abo"]["abrechnung_tag"] = tag
        best["abo"]["letzte_rechnung"] = heute.strftime("%d.%m.%Y")
        best["abo"]["naechste_abrechnung"] = \
            naechster.strftime("%d.%m.%Y")
        # Direkt die konkrete Bestellung protokollieren: gleiche Nummern
        # historischer Firmen dürfen nicht den falschen Verlauf ändern.
        best.setdefault("verlauf", []).append({
            "zeit": datetime.now().strftime("%d.%m.%Y %H:%M:%S"),
            "text": (f"Aborechnung {nummer} automatisch erstellt "
                     f"(Intervall {abo.get('intervall', 'monatlich')}, "
                     f"{gesamt:.2f} EUR, nächste Abrechnung "
                     f"{naechster.strftime('%d.%m.%Y')})"),
        })
        if cfg.get("lagerabzug", True):
            self._deduct_stock(items)
        return rec

    def abonnements_abbuchen(self, still=False):
        """Alle fälligen Abonnements abrechnen (Start-Check + manuell).

        still=True erzeugt keinen Hinweis-Dialog (für Tests)."""
        if not self._abo_darf():
            return []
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
        if not self._abo_darf("auftraege.email"):
            return
        session = self.session
        stand = [_digest(r) for r in mit_mail]
        if not self.ask("Aborechnungen senden", nachricht):
            return
        aufgerufen, fehler = 0, []
        for r, digest in zip(mit_mail, stand):
            if (self.session is not session or not self._abo_darf("auftraege.email")
                    or _digest(r) != digest):
                fehler.append("Sitzung oder Belegdaten wurden geändert.")
                break
            try:
                self._email_for_record(r)
                aufgerufen += 1
            except Exception as exc:
                fehler.append(f"{r.get('rechnungsnummer', '')}: {exc}")
            # Ein Entwurfsdialog oder externer Mailclient bestätigt keinen
            # Versand. Deshalb keinen fiktiven Versand im Auftragsverlauf.
        if fehler:
            self.error("E-Mail-Versand",
                       "Fehler beim Versand:\n" + "\n".join(fehler))
        else:
            self.info("E-Mail-Versand",
                      f"Mail-Erstellung für {aufgerufen} Aborechnung(en) "
                      "aufgerufen. Ein tatsächlicher Versand ist damit nicht bestätigt.")

    def _abo_abbrechen(self):
        """Abo-Abbruch für gewählte Bestellung(en): 'abo' leeren und
        geplante Wiederholungen stoppen (Bestellung bleibt erhalten)."""
        if not self._abo_darf("auftraege.abo_abbrechen"):
            return
        bests = [r for r in self._get_selected_belege()
                 if self._abo_aktiv(r)]
        if not bests:
            self.info("Abo abbrechen",
                      "Bitte wählen Sie zuerst eine Bestellung mit aktivem Abonnement aus.")
            return
        batch = BelegBatch(self.belege_records)
        geaendert = []
        for best in bests:
            staged = batch.bearbeiten(best)
            staged["abo"] = {}
            staged.setdefault("verlauf", []).append({
                "zeit": datetime.now().strftime("%d.%m.%Y %H:%M:%S"),
                "text": "Abonnement abgebrochen - keine weiteren Abrechnungen",
            })
            geaendert.append(best.get("rechnungsnummer", ""))
        try:
            batch.commit(pruefe_bestand=True)
        except Exception as exc:
            self.error("Abo abbrechen", str(exc))
            return
        self.refresh_belege_view()
        self.info("Abo abgebrochen",
                  "Abonnement(s) beendet für:\n" + "\n".join(geaendert))
