"""Transaktionaler Positionsabgleich für Einkaufsbestellungen.

Weder die TSE-Simulation noch die Ausgangsrechnungen werden verändert.
"""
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


def buche_bestellung(bestell_id, mengen, lagerort_id="hl", lagerort_name="Hauptlager"):
    """Bucht höchstens Restmenge; ID + Positionsindex statt Artikelname als Schlüssel.

    Mengen: mapping int->Zahl. Artikel und Bestellstatus werden gemeinsam im
    selben SQLite-Transaktionskontext gespeichert. Bei Fehler alles zurück.
    """
    from core.storage import load_bestellungen, save_bestellungen
    with storage.transaction():
        alle = load_bestellungen()
        best = next((x for x in alle if x.get("id") == bestell_id), None)
        if best is None:
            raise ValueError("Bestellung nicht mehr vorhanden")
        service = LagerbewegungService()
        aktiv = False
        for idx, value in mengen.items():
            idx = int(idx)
            if idx < 0 or idx >= len(best.get("positionen", [])):
                raise ValueError("Ungültiger Positionsindex")
            menge = float(value)
            if not isfinite(menge) or menge < 0:
                raise ValueError("Ungültige Eingangsmenge")
            if menge <= 0:
                continue
            pos = best["positionen"][idx]
            bestellt, geliefert = bestellt_und_geliefert(best, pos)
            if menge > bestellt - geliefert + 0.000001:
                raise ValueError(f"Wareneingang über Bestellmenge: {pos.get('artikel')}")
            service.bewegung(
                pos.get("artikel", ""), menge, lagerort_id,
                typ="Eingang", info=f"Bestellung {best.get('bestellnr','')} · {best.get('lieferant','')}",
                ort_name=lagerort_name,
                ek_preis=float(pos.get("ek") or 0),
                neu_anlegen=True, unbegrenzt_umstellen=True)
            pos["eingegangen"] = round(geliefert + menge, 4)
            aktiv = True
        if not aktiv:
            raise ValueError("Bitte mindestens eine positive Eingangsmenge angeben.")
        offen = [max(0.0, bestellt_und_geliefert(best, pos)[0] -
                    bestellt_und_geliefert(best, pos)[1])
                for pos in best.get("positionen", [])]
        best["status"] = ("geliefert" if all(x < 0.00001 for x in offen)
                          else "teilgeliefert")
        save_bestellungen(alle)
        return best
