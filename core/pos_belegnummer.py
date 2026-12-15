"""Nummerierung am POS: TSE-/Kassenzähler und sichtbare Dokumentnummer getrennt.

Die technische Bonnummer bleibt unverändert für TSE, Kassenbuch, Kartenabgleich.
Das Beleg-Label folgt ausschließlich den Einstellungen des Dokumenttyps.
"""
from datetime import datetime


def neue_pos_belegnummer(typ, bon_nr=None):
    from core.doktypen import doktyp
    from core.storage import (next_fortlaufend, next_lieferscheinnr,
                              next_gutscheinnr)
    cfg = doktyp(typ)
    prefix = str(cfg.get("prefix") or "X").strip()
    kreis = cfg.get("nummernkreis", "zeitstempel")
    if kreis == "fortlaufend":
        return next_fortlaufend(prefix, typ)
    if kreis == "lieferschein":
        return next_lieferscheinnr()
    if kreis == "gutschein":
        return next_gutscheinnr()
    # Zeitstempel mit Mikrosekunden: eindeutige Nummer bei parallelen Kassen.
    return f"{prefix}-{datetime.now():%Y%m%d-%H%M%S-%f}"


def pos_belegstatus(typ, zahlart):
    """Rechnungskauf ist keine bereits eingegangene Zahlung."""
    if typ == "Rechnung":
        return "ausstehend"
    if str(zahlart or "").strip().casefold() in (
            "rechnung", "überweisung (rechnung)", "auf rechnung"):
        return "ausgestellt"
    return "bezahlt"
