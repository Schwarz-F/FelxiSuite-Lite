"""TSE gehört zum tatsächlich durchgeführten Kassenvorgang, nicht zum Typnamen."""
from __future__ import annotations

POS_DOKUMENTTYPEN = frozenset({"Kassenbon", "Kassenbeleg"})  # historische Typnamen, keine Policy


def tse_pflicht(typ: str, konfiguration: dict | None = None, *, kasse=False) -> bool:
    """Kompatible Regel: Typ und alte Konfiguration allein sind nie Herkunft.

    Der POS-Abschluss selbst signiert unabhängig von dieser Abfrage.
    """
    return kasse is True or (isinstance(kasse,dict) and bool(kasse))


def dokument_darf_ausgestellt_werden(typ: str, konfiguration: dict | None = None,
                                   tse_daten: dict | None = None, *, entwurf: bool = False,
                                   kasse=False) -> bool:
    if entwurf or not tse_pflicht(typ,konfiguration,kasse=kasse):return True
    data=tse_daten or {}
    return (isinstance(data,dict) and data.get("simuliert") is True
            and isinstance(data.get("signatur"),str) and bool(data["signatur"])
            and bool(data.get("tse_seriennummer")) and isinstance(data.get("transaktionsnummer"),int)
            and isinstance(data.get("signatur_zaehler"),int))
