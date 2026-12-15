"""Reine Regeln zur Verteilung des Artikelbestands auf Lagerorte."""
from __future__ import annotations

from math import isfinite


def menge(value, bezeichnung="Bestand"):
    try:
        ergebnis = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{bezeichnung} muss eine Zahl sein") from exc
    if not isfinite(ergebnis) or ergebnis < 0:
        raise ValueError(f"{bezeichnung} muss endlich und nichtnegativ sein")
    return round(ergebnis, 4)


def ort_bestaende(artikel, hauptlager_id):
    """Liefert verteilte Bestände und verweigert inkonsistente Altwerte."""
    if not hauptlager_id:
        raise ValueError("Hauptlager-ID fehlt")
    alt = menge(artikel.get("bestand") or 0)
    gespeichert = artikel.get("bestand_orte")
    if not isinstance(gespeichert, dict):
        return {hauptlager_id: alt}
    bo = {str(k): menge(v, f"Bestand Lagerort {k}") for k, v in gespeichert.items()}
    if abs(sum(bo.values()) - alt) > 0.00011:
        raise ValueError("Bestandsabweichung zwischen Gesamtbestand und Lagerorten – erst klären")
    bo.setdefault(hauptlager_id, 0.0)
    return bo


def gesamtbestand_setzen(artikel, original, ziel, lagerort_id, hauptlager_id):
    """Passe exakt EINEN Lagerort an, ohne Bestand an anderen Orten zu erfinden.

    Gibt die tatsächliche Änderung zurück. Kann diese nicht am gewählten
    Lagerort vorgenommen werden, wird die Änderung abgewiesen.
    """
    if ziel is None:
        artikel["bestand"] = None
        artikel["bestand_orte"] = None
        return 0.0
    neu = menge(ziel)
    alt = menge(original.get("bestand") or 0)
    delta = round(neu - alt, 4)
    bo = ort_bestaende(original, hauptlager_id)
    ort = str(lagerort_id or hauptlager_id)
    nachher = round(bo.get(ort, 0) + delta, 4)
    if nachher < -0.00001:
        raise ValueError("Der gewählte Lagerort besitzt nicht genügend Bestand für die Korrektur")
    bo[ort] = max(0.0, nachher)
    artikel["bestand_orte"] = bo
    artikel["bestand"] = round(sum(bo.values()), 4)
    return delta
