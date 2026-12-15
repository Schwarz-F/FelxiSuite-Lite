"""Simulierte Signierung normaler Dokumente, ohne Eingriff in POS-/TSE-Engines.

Nur für Entwicklung/Test: diese Signaturen sind nicht fiskalisch gültig.
Die Entscheidung für einen Dokumenttyp wird vor dem Speichern getroffen.
"""
from __future__ import annotations

from decimal import Decimal
from core.tse_regeln import tse_pflicht

CLIENT_DOKUMENTE = "SORTWARE-DOKUMENTE"


def signiere_dokument(beleg: dict, *, backend: str | None = None) -> dict:
    """Signiert ein auszustellendes Dokument einmal im ausgewählten Testmodus.

    Änderungen am Eingabe-Beleg erfolgen erst nach einer fertigen Signierung.
    Bei nicht betriebsbereitem nativen Controller wird NICHT auf Legacy gewechselt.
    POS-Belege werden ausschließlich über den vorhandenen POS-Service behandelt.
    """
    if not isinstance(beleg, dict):
        raise TypeError("Dokumentdatensatz fehlt")
    if beleg.get("kasse") or beleg.get("entwurf") or beleg.get("status") == "entwurf":
        return beleg
    if not tse_pflicht(beleg.get("typ", ""), {"tse_erforderlich": beleg.get("tse_erforderlich", False)}):
        return beleg
    if backend is None:
        from settings import load_settings
        backend = load_settings(include_secrets=False).get("tse_backend", "legacy")
    if backend == "se_api_demo":
        # Ältere Einstellungen verwenden nun ebenfalls den neueren Controller.
        backend = "se_api_native"
    if backend == "legacy":
        from pos.kassenbuch import TSESimulation
        result = TSESimulation.sign(
            str(beleg.get("rechnungsnummer", "")),
            float(Decimal(str(beleg.get("gesamtbetrag") or 0))),
            "Dokument (Test)",
        )
        result = {**result, "tse_engine": "sortware-legacy-TEST",
                  "signatur_algorithmus": "SHA-256-Testhash (nicht zertifiziert)"}
    elif backend == "se_api_native":
        from core.tse_dejupo_native import TSEControllerNative
        from core.tse_se_api import TSEFehler, _ausgabe_info
        engine = TSEControllerNative()
        info = engine.getInfo()
        if not info["initialisiert"] or CLIENT_DOKUMENTE not in info["clients"]:
            raise TSEFehler(
                "Native TSE-Simulation für Dokumente nicht eingerichtet. "
                "Unter Einstellungen → TSE 'Initialisieren & Clients registrieren' ausführen.")
        payload = {"dokumenttyp": str(beleg.get("typ", "")),
                   "nummer": str(beleg.get("rechnungsnummer", "")),
                   "betrag": str(Decimal(str(beleg.get("gesamtbetrag") or 0)).quantize(Decimal(".01"))),
                   "positionen": beleg.get("items", [])}
        started = engine.startTransaction(CLIENT_DOKUMENTE,
                                          {"nummer": payload["nummer"]},
                                          process_type="Dokument")
        nr = started["transaktionsnummer"]
        try:
            engine.updateTransaction(CLIENT_DOKUMENTE, nr, payload)
            finished = engine.finishTransaction(CLIENT_DOKUMENTE, nr,
                                                {"nummer": payload["nummer"],
                                                 "status": "ausgestellt"})
        except Exception:
            try:
                engine.finishTransaction(CLIENT_DOKUMENTE, nr,
                                         {"abbruch": "Dokumentsignierung fehlgeschlagen"})
            except Exception:
                pass
            raise
        result = _ausgabe_info(finished, engine.engine_id)
    else:
        raise ValueError("Unbekannter TSE-Simulationsmodus: " + str(backend))
    beleg["tse"] = {**result, "simuliert": True,
                    "kennzeichnung": "SIMULATION – keine zertifizierte TSE"}
    return beleg


def tse_zeilen(beleg: dict) -> list[str]:
    """Einheitliche Textdarstellung der gespeicherten Testsignatur."""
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
