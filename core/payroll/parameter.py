"""Zentrale Parameter-Verwaltung: versionierte Jahresdateien mit offiziellen Werten.

Alle gesetzlichen Werte (BBG, Beitragssätze, PAP-Konstanten, Umlagen,
Minijob/Übergangsbereich) liegen in `core/payroll/parameter/JJJJ.json`.
Jede Datei trägt Quellen- und Gültigkeitsangaben (_meta.quellen). Neue
Jahre = neue Datei, kein Codeeingriff. Nutzer-Override: eine Datei im
Datenverzeichnis (`data_dir()/payroll/JJJJ.json`) überschreibt die
mitgelieferte. Auf die Werte wird über punkt-Notation zugegriffen:

    p = parameter_fuer(2026)
    p["bbg.kv_pv_monat"]        -> 5812.50
    p.meta("bbg.kv_pv_monat")   -> Quelle als String (best effort)
"""
import json
import os

from core import storage as _S

_PARAM_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "parameter")

_CACHE = {}


def _lade_datei(pfad):
    from core.database import read_json
    d = read_json(pfad)
    return d if isinstance(d, dict) else None


def verfuegbare_jahre():
    """Alle Jahre mit Parameterdatei (mitgeliefert + Datenverzeichnis)."""
    jahre = set()
    from core.database import list_json
    for name in os.listdir(_PARAM_DIR):
        if name.endswith(".json") and name[:4].isdigit():
            jahre.add(int(name[:4]))
    for name in list_json(_payroll_dir()):
        if name.endswith(".json") and name[:4].isdigit():
            jahre.add(int(name[:4]))
    return sorted(jahre)


def _payroll_dir():
    return os.path.join(_S.data_dir(), "payroll")


def parameter_fuer(jahr):
    """Parameter-Dict für ein Jahr (gecacht). Nutzer-Override gewinnt."""
    jahr = int(jahr)
    cache_key = (_S.data_dir(), jahr)
    if cache_key in _CACHE:
        return _CACHE[cache_key]
    daten = None
    override = _lade_datei(os.path.join(_payroll_dir(), f"{jahr}.json"))
    if override is not None:
        daten = override
        daten.setdefault("_meta", {})["override"] = True
    else:
        daten = _lade_datei(os.path.join(_PARAM_DIR, f"{jahr}.json"))
    if daten is None:
        raise ValueError(
            f"Keine geprüften Lohn-/Steuerparameter für {jahr} vorhanden. "
            "Bitte zuerst eine offizielle Jahresdatei hinterlegen; "
            "die Vorjahreswerte dürfen nicht automatisch benutzt werden.")
    _CACHE[cache_key] = daten
    return daten


def standard_jahr():
    """Parameterjahr für die laufende Abrechnung (aktuelles Kalenderjahr,
    sonst das höchste verfügbare)."""
    from datetime import date
    jahre = verfuegbare_jahre()
    if not jahre:
        return date.today().year
    heutig = date.today().year
    return heutig if heutig in jahre else max(jahre)


def _get(d, schluessel):
    for teil in schluessel.split("."):
        if not isinstance(d, dict) or teil not in d:
            return None
        d = d[teil]
    return d


def wert(p, schluessel, default=None):
    """Punkt-Notation-Zugriff: p["bbg.kv_pv_monat"]."""
    v = _get(p, schluessel)
    return default if v is None else v


def quelle(p, schluessel):
    """Best-effort-Quelle für einen Schlüssel: eigene 'quelle'-Angabe
    daneben, sonst die des umgebenden Blocks, sonst _meta."""
    teile = schluessel.split(".")
    for ende in range(len(teile), 0, -1):
        block = _get(p, ".".join(teile[:ende]))
        if isinstance(block, dict) and block.get("quelle"):
            return block["quelle"]
    return "; ".join(p.get("_meta", {}).get("quellen", []))


def cache_leeren():
    _CACHE.clear()
