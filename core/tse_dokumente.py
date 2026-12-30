"""Historische Dokument-Testsignaturen nur lesend; neue TSE nur im POS.

Die Kompatibilitäts-API für alte Aufrufer erzeugt keine Transaktion und
verändert keine bisherigen Signaturdaten. Der POS-Abschluss bleibt separat.
"""
from __future__ import annotations

CLIENT_DOKUMENTE = "SORTWARE-DOKUMENTE"  # historische Client-ID, nicht neu registrieren


def signiere_dokument(beleg: dict, *, backend: str | None = None) -> dict:
    """Kompatibilitäts-No-op: auch alte Typregeln dürfen nicht mehr signieren."""
    if not isinstance(beleg,dict):raise TypeError("Dokumentdatensatz fehlt")
    return beleg


def tse_zeilen(beleg: dict) -> list[str]:
    """Historischer Nachweis intern, niemals Teil einer neuen Dokumentausgabe."""
    data = beleg.get("tse") or {}
    if not data or not data.get("simuliert"):
        return []
    return [
        "TSE-SIMULATION – keine zertifizierte TSE",
        f"Transaktionsnummer: {data.get('transaktionsnummer', '')}",
        f"Signaturzähler: {data.get('signatur_zaehler', '')}",
        f"Beginn: {data.get('start_zeit', '')}",
        f"Ende: {data.get('ende_zeit', '')}",
        f"Seriennummer: {data.get('tse_seriennummer', '')}",
        f"Algorithmus: {data.get('signatur_algorithmus', 'Testalgorithmus')}",
        f"Signatur: {data.get('signatur', '')}",
    ]
