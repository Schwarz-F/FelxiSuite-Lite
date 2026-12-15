"""Lesender Vergleich des lokalen TSE-Entwicklungsstubs mit DeJuPo/BSI.

Referenz: https://github.com/DeJuPo/TSE-Simulator (README, BSI TR-03153).
Nur Diagnose; Signieren und die geschützte Simulation bleiben unangetastet.
"""
from __future__ import annotations


def referenzpruefung() -> dict:
    """Gibt dokumentierte SE-API-Fähigkeiten zurück, ohne TSE-State zu ändern."""
    from pos.kassenbuch import TSESimulation
    # Das reine Vorhandensein einer Methode beweist keine BSI-Konformität.
    # Fehlende Methoden machen die Abweichung bereits eindeutig.
    funktionen = (
        "registerClient", "startTransaction", "updateTransaction",
        "finishTransaction", "exportData", "gracefulShutdown",
    )
    from core.tse_se_api import TSEControllerDemo
    dev_funktionen = tuple(funktionen) + (
        "authenticateUser", "initialize", "deregisterClient", "exportCertificates",
        "getInfo", "verifyLog",
    )
    from core.tse_dejupo_native import TSEControllerNative
    native_funktionen = dev_funktionen + (
        "logOut", "changePin", "unblockUser", "updateTime", "getTime",
        "disableSecureElement",
    )
    return {
        "nativer_testcontroller": "Eigenständiger Python-Controller ohne Java/JAR",
        "native_funktionen": {
            name: callable(getattr(TSEControllerNative, name, None))
            for name in native_funktionen
        },
        "native_java_1_zu_1_verifiziert": False,
        "neuer_testcontroller": "Eigenständige SE-API-orientierte Python-Testengine",
        "neuer_testcontroller_funktionen": {
            name: callable(getattr(TSEControllerDemo, name, None)) for name in dev_funktionen
        },
        "java_referenz_identisch": False,
        "amtlich_zertifiziert": False,
        "referenz": "DeJuPo/TSE-Simulator (BSI TR-03153)",
        "lokaler_typ": "Entwicklungs-Simulation, NICHT zertifiziert",
        "signierung_vorhanden": callable(getattr(TSESimulation, "sign", None)),
        "funktionen": {name: callable(getattr(TSESimulation, name, None))
                        for name in funktionen},
        "vollstaendiger_abgleich": False,
        "hinweis": "Kein Nachweis der BSI-/SE-API-Konformität; keine Produktivfreigabe.",
    }
