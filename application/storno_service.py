"""Atomare Belegstornierung mit optionaler Lager-Rückbuchung."""
from __future__ import annotations

from collections import Counter

from application.berechtigungen import FachlicheBerechtigung
from core import storage
from core.normalized_store import _digest


class StornoKonflikt(ValueError):
    """Der Beleg wurde bereits storniert oder widerspricht dem Datenbestand."""


def _schluessel(beleg, feld):
    return str(beleg.get(feld) or "").strip()


def pos_storno_lagerort(original):
    """Belegbezogener Verkaufsort, ggf. aus eindeutiger historischer Journalspur.

    Bei fehlendem Nachweis kein Rückbuchen lagergeführter Altpositionen an einen
    geratenen (heutigen) Ort. Nicht lagerwirksame Altbons bleiben stornierbar.
    """
    kasse = original.get("kasse") or {}
    if kasse.get("verkaufsort_id"):
        return str(kasse["verkaufsort_id"])
    nummer = original.get("rechnungsnummer") or ""
    orte = {str(e["lagerort_id"]) for e in storage._load(storage.WWS_PATH, "journal", [])
            if e.get("typ") == "Verkauf (Kasse)" and e.get("info") == f"Bon {nummer}"
            and e.get("lagerort_id")}
    if len(orte) == 1:
        return next(iter(orte))
    if len(orte) > 1:
        raise StornoKonflikt("Mehrere ursprüngliche Verkaufsorte: Lager-Rückgabe bitte klären.")
    from core.positionen_bearbeitung import ist_textposition
    stamm = storage.load_artikelstamm()
    for item in original.get("items", []):
        if item.get("text") == "Freitext" or (item.get("leerzeile") and ist_textposition(item)):
            continue
        if float(item.get("preis") or 0) < 0:
            continue
        ident = item.get("artikel_id")
        name = str(item.get("name") or "").strip().casefold()
        kandidat = [a for a in stamm if (str(a.get("id")) == str(ident) if ident
                      else str(a.get("name") or "").strip().casefold() == name)]
        if (ident and not kandidat) or any(a.get("bestand") is not None for a in kandidat):
            raise StornoKonflikt("Ursprünglicher Verkaufsort des Kassenbelegs ist nicht nachweisbar. Lager-Rückgabe bitte klären.")
    return None


class StornoService:
    def __init__(self, session=None):
        self._rechte = FachlicheBerechtigung(session)

    def buchen(self, belege, original, stornodatensatz, bestand_rueckbuchen=None):
        return self.massen_buchen(
            belege, [(original, stornodatensatz)], bestand_rueckbuchen
        )[0]

    def massen_buchen(self, belege, paare, bestand_rueckbuchen=None):
        """Schreibt Belege und Lageränderungen gemeinsam vor der Dokumentausgabe."""
        self._rechte.erfordern("akt_storno")
        paare = list(paare)
        if not paare:
            return []

        original_objekte = {id(beleg) for beleg in belege}
        neue = [storno for _, storno in paare]
        with storage.transaction():
            gespeichert = storage.load_belege()
            if _digest(gespeichert) != _digest(belege):
                raise StornoKonflikt("Belegliste wurde zwischenzeitlich geändert")

            belegnummern = Counter(
                _schluessel(beleg, "rechnungsnummer") for beleg in gespeichert
            )
            beleg_ids = {_schluessel(beleg, "id") for beleg in gespeichert}
            storniert = {_schluessel(beleg, "storno_fuer") for beleg in gespeichert}
            neue_nummern = set()
            neue_ids = set()
            zu_stornieren = set()
            from core.beleg_regeln import rueckzahlung_storno_gesperrt
            for original, storno in paare:
                nummer = _schluessel(original, "rechnungsnummer")
                if rueckzahlung_storno_gesperrt(original, gespeichert):
                    raise StornoKonflikt("Rückzahlungsfall vor dem Storno klären.")
                if (id(original) not in original_objekte or not nummer
                        or belegnummern[nummer] != 1
                        or nummer in zu_stornieren or nummer in storniert
                        or original.get("status") in ("storniert", "abgebrochen")
                        or original.get("typ") == "Storno" or original.get("storno_fuer")):
                    raise StornoKonflikt(f"Beleg {nummer or '(ohne Nummer)'} ist nicht stornierbar")
                if _schluessel(storno, "storno_fuer") != nummer:
                    raise StornoKonflikt(f"Ungültige Stornoreferenz für Beleg {nummer}")
                storno_nr = _schluessel(storno, "rechnungsnummer")
                if not storno_nr or storno_nr in belegnummern or storno_nr in neue_nummern:
                    raise StornoKonflikt("Stornobelegnummer fehlt oder ist bereits vergeben")
                storno_id = _schluessel(storno, "id")
                if not storno_id or storno_id in beleg_ids or storno_id in neue_ids:
                    raise StornoKonflikt("Stornobeleg-ID fehlt oder ist bereits vergeben")
                zu_stornieren.add(nummer)
                neue_nummern.add(storno_nr)
                neue_ids.add(storno_id)

            aktualisiert = [
                {**beleg, "status": "storniert"}
                if _schluessel(beleg, "rechnungsnummer") in zu_stornieren else beleg
                for beleg in belege
            ]
            storage.save_belege(aktualisiert + neue)
            if bestand_rueckbuchen is not None:
                for original, _ in paare:
                    bestand_rueckbuchen(original.get("items", []))

        for original, _ in paare:
            original["status"] = "storniert"
        belege.extend(neue)
        return neue
