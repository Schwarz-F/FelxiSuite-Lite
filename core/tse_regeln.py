"""TSE-Pflicht je Dokumenttyp; keine Änderung der geschützten POS-Simulation.

Wichtig: Die Signierungspflicht bezieht sich auf den Kassenvorgang, nicht
allein auf den Namen des gedruckten Dokuments. Der POS-Kanal signiert
weiterhin unverändert unabhängig von benutzerdefinierten Dokumentregeln.
"""
from __future__ import annotations

# Im POS erzeugte Kassenbelege sind nicht über ein Profil abschaltbar.
POS_DOKUMENTTYPEN = frozenset({"Kassenbon", "Kassenbeleg"})


def tse_pflicht(typ: str, konfiguration: dict | None = None) -> bool:
    """Effektive Pflicht für diesen Dokumenttyp, inklusive POS-Minimum."""
    if str(typ).strip() in POS_DOKUMENTTYPEN:
        return True
    if konfiguration is None:
        from core.doktypen import doktyp
        konfiguration = doktyp(typ)
    return bool((konfiguration or {}).get("tse_erforderlich", False))


def dokument_darf_ausgestellt_werden(typ: str, konfiguration: dict | None = None,
                                   tse_daten: dict | None = None,
                                   *, entwurf: bool = False) -> bool:
    """Gilt für Testdokumente: vorhandene Testsignatur oder Entwurf.

    Der Testbetrieb stellt keine steuerliche Fiskalisierung dar. POS-Zwang
    wird unabhängig hiervon ausschließlich im POS-Abschluss durchgesetzt.
    """
    if entwurf or not tse_pflicht(typ, konfiguration):
        return True
    data = tse_daten or {}
    return (isinstance(data, dict) and data.get("simuliert") is True
            and isinstance(data.get("signatur"), str) and bool(data["signatur"])
            and bool(data.get("tse_seriennummer"))
            and isinstance(data.get("transaktionsnummer"), int)
            and isinstance(data.get("signatur_zaehler"), int))
