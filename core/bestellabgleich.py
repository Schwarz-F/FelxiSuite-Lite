"""Transaktionaler Positionsabgleich für Einkaufsbestellungen.

Weder die TSE-Simulation noch die Ausgangsrechnungen werden verändert.
"""
from decimal import Decimal
from math import isfinite
from core import storage
from application.lagerbewegung_service import LagerbewegungService


def bestellt_und_geliefert(bestellung, position):
    bestellt = float(position.get("menge") or 0)
    if "eingegangen" in position:
        geliefert = float(position.get("eingegangen") or 0)
    else:
        geliefert = bestellt if bestellung.get("status") == "geliefert" else 0.0
    return bestellt, geliefert


def buche_bestellung(bestell_id, mengen, lagerort_id=None, lagerort_name="", *, erwartet=None):
    """Bucht höchstens Restmenge; ID + Positionsindex statt Artikelname als Schlüssel.

    Mengen: mapping int->Zahl. Artikel und Bestellstatus werden gemeinsam im
    selben SQLite-Transaktionskontext gespeichert. Bei Fehler alles zurück.
    """
    from core.storage import load_bestellungen, save_bestellungen
    with storage.transaction():
        alle = load_bestellungen()
        treffer=[x for x in alle if x.get("id")==bestell_id]
        best=treffer[0] if len(treffer)==1 else None
        if best is None:
            raise ValueError("Bestellung nicht mehr vorhanden")
        if best.get("status")=="geliefert":raise ValueError("Wareneingang über Bestellmenge: Bestellung bereits geliefert")
        if best.get("status") in ("storniert","abgebrochen"):
            raise ValueError("Stornierte oder abgebrochene Bestellung kann nicht beliefert werden")
        if erwartet is not None and best != erwartet:
            raise ValueError("Bestellung wurde inzwischen geändert. Wareneingang erneut öffnen.")
        service = LagerbewegungService()
        if lagerort_id is None:
            lagerort_id = next(iter(service._orte()))
        aktiv = False
        gesehen=set()
        for idx, value in mengen.items():
            original=idx
            idx=int(idx)
            if isinstance(original,bool) or (not isinstance(original,(str,int)) or isinstance(original,str) and not original.strip().isdigit()) or idx in gesehen:
                raise ValueError("Ungültiger oder doppelter Positionsindex")
            gesehen.add(idx)
            if idx < 0 or idx >= len(best.get("positionen", [])):
                raise ValueError("Ungültiger Positionsindex")
            menge = float(value)
            if not isfinite(menge) or menge < 0:
                raise ValueError("Ungültige Eingangsmenge")
            if menge <= 0:
                continue
            pos = best["positionen"][idx]
            bestellt, geliefert = bestellt_und_geliefert(best, pos)
            rest = Decimal(str(bestellt)) - Decimal(str(geliefert))
            menge_exakt = Decimal(str(menge))
            if menge_exakt > rest:
                raise ValueError(f"Wareneingang über Bestellmenge: {pos.get('artikel')}")
            service.bewegung(
                pos.get("artikel", ""), menge, lagerort_id,
                typ="Eingang", info=f"Bestellung {best.get('bestellnr','')} · {best.get('lieferant','')}",
                ort_name=lagerort_name,
                ek_preis=float(pos.get("ek") or 0),
                neu_anlegen=True, unbegrenzt_umstellen=True,artikel_id=pos.get("artikel_id"))
            pos["eingegangen"] = float(Decimal(str(geliefert)) + menge_exakt)
            aktiv = True
        if not aktiv:
            raise ValueError("Bitte mindestens eine positive Eingangsmenge angeben.")
        offen = [Decimal(str(soll)) - Decimal(str(ist))
                 for soll, ist in (bestellt_und_geliefert(best, pos)
                                   for pos in best.get("positionen", []))]
        best["status"] = ("geliefert" if all(x <= 0 for x in offen)
                          else "teilgeliefert")
        save_bestellungen(alle)
        return best
