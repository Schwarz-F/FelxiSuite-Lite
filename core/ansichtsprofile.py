"""Versionierte, benannte Ansichten fuer *alle* Spaltenwahl-Tabellen.

Qt-frei und ohne eigene Persistenz. Die einzige Datenquelle bleibt der bereits
profilbezogene ``ui_state`` (unter ``spalten`` und ``ansichtsprofile``). Alte
Spalteneinstellungen bleiben unberuehrt; erst ein expliziter Nutzerwunsch legt
eine benannte Ansicht an. Stable UUID statt sichtbarem Namen als ID.
"""
from __future__ import annotations

from copy import deepcopy
from uuid import uuid4

_VERSION = 1
_MAX_PRO_TABLE = 32
_MAX_LABELS = 256
_MAX_TABLES = 256
import re
_ID = re.compile(r"^[a-f0-9]{32}$")


def _key(key):
    # Bestehende Layoutseiten koennen frei gewaehlte technische IDs besitzen.
    # Diese Zeichenfolge ist NUR ein JSON-Schluessel, niemals ein Dateipfad.
    if (not isinstance(key, str) or not 1 <= len(key) <= 256 or
            not key.isprintable()):
        raise ValueError("Ungueltige Tabellen-ID")
    return key


def _name(name):
    if not isinstance(name, str):
        raise ValueError("Ansichtsname muss Text sein")
    result = name.strip()
    if not result or len(result) > 60 or not result.isprintable():
        raise ValueError("Ansichtsname muss 1 bis 60 druckbare Zeichen enthalten")
    return result


def _spalten(config):
    if not isinstance(config, dict):
        raise ValueError("Spaltenansicht muss ein Objekt sein")
    sichtbar, reihenfolge = config.get("sichtbar"), config.get("reihenfolge")
    for label, daten in (("sichtbar", sichtbar), ("reihenfolge", reihenfolge)):
        if (not isinstance(daten, list) or len(daten) > _MAX_LABELS or
                not all(isinstance(x, str) and 0 < len(x) <= 120 and x.isprintable()
                        for x in daten) or len(set(daten)) != len(daten)):
            raise ValueError("Ungueltige Liste: " + label)
    if not sichtbar or not reihenfolge or any(x not in reihenfolge for x in sichtbar):
        raise ValueError("Spaltenansicht benoetigt sichtbare und geordnete Spalten")
    return {"sichtbar": list(sichtbar), "reihenfolge": list(reihenfolge)}


def _bereich(state, key):
    _key(key)
    if not isinstance(state, dict):
        raise ValueError("UI-Zustand ist ungueltig")
    alle = state.get("ansichtsprofile") or {}
    if not isinstance(alle, dict):
        raise ValueError("Gespeicherte Ansichtsprofile sind ungueltig")
    eintrag = alle.get(key) or {"version": _VERSION, "ansichten": [], "aktiv": None}
    if not isinstance(eintrag, dict):
        raise ValueError("Defekte Tabellen-Ansichten")
    version = eintrag.get("version", 1)
    if not isinstance(version, int) or isinstance(version, bool) or version < 0:
        raise ValueError("Ungueltiger Versionsstand der Ansichtsprofile")
    if version > _VERSION:
        raise ValueError("Ansichtsprofile wurden mit einer neueren Softwareversion angelegt")
    liste = eintrag.get("ansichten", [])
    if not isinstance(liste, list) or len(liste) > _MAX_PRO_TABLE:
        raise ValueError("Zu viele Ansichten oder defekte Ansichtsliste")
    ids, names = set(), set()
    for p in liste:
        if not isinstance(p, dict) or not _ID.fullmatch(str(p.get("id", ""))):
            raise ValueError("Defekte Ansichts-ID")
        name = _name(p.get("name"))
        if p["id"] in ids or name.casefold() in names:
            raise ValueError("Doppelte Ansichten")
        ids.add(p["id"])
        names.add(name.casefold())
        _spalten(p.get("spalten"))
    return eintrag


def alle(state: dict, key: str) -> list[dict]:
    """Gespeicherte Ansichtsvorlagen, als unabhängige Kopie."""
    return deepcopy(_bereich(state, key).get("ansichten", []))


def aktive_id(state: dict, key: str):
    config = _bereich(state, key)
    return config.get("aktiv") if config.get("aktiv") in {
        v["id"] for v in config.get("ansichten", [])} else None


def _kopie(state):
    return deepcopy(state)


def _editierbar(state, key):
    result = _kopie(state)
    if not isinstance(result.get("ansichtsprofile"), dict):
        result["ansichtsprofile"] = {}
    if key not in result["ansichtsprofile"]:
        if len(result["ansichtsprofile"]) >= _MAX_TABLES:
            raise ValueError("Zu viele Tabellen mit eigenen Ansichten")
        result["ansichtsprofile"][key] = {
            "version": _VERSION, "ansichten": [], "aktiv": None}
    result["ansichtsprofile"][key]["version"] = _VERSION
    return result, result["ansichtsprofile"][key]


def speichern(state: dict, key: str, name: str, spalten: dict, *, ident=None):
    """Neue Ansicht anlegen oder vorhandene explizit aktualisieren.

    Rueckgabe: (neuer UI-Zustand, stabile ID). Benannte Ansichten werden
    durch manuelle Spalten-Drag-Aktionen NICHT heimlich ueberschrieben.
    """
    _bereich(state, key)
    label, config = _name(name), _spalten(spalten)
    result, bereich = _editierbar(state, key)
    if ident is not None and not any(p["id"] == ident for p in bereich["ansichten"]):
        raise KeyError(ident)
    for p in bereich["ansichten"]:
        if p["name"].casefold() == label.casefold() and p["id"] != ident:
            raise ValueError("Ansichtsname ist bereits vergeben")
    if ident is None:
        if len(bereich["ansichten"]) >= _MAX_PRO_TABLE:
            raise ValueError("Maximal 32 Ansichten je Tabelle")
        ident = uuid4().hex
        bereich["ansichten"].append({"id": ident, "name": label, "spalten": config})
    else:
        for p in bereich["ansichten"]:
            if p["id"] == ident:
                p.update(name=label, spalten=config)
                break
    return result, ident


def aktivieren(state: dict, key: str, ident: str):
    _bereich(state, key)
    result, bereich = _editierbar(state, key)
    eintrag = next((p for p in bereich["ansichten"] if p["id"] == ident), None)
    if eintrag is None:
        raise KeyError(ident)
    # Einzige wirksame Quelle bleibt der bisherige kompatible Spaltenzustand.
    result.setdefault("spalten", {})[key] = deepcopy(eintrag["spalten"])
    bereich["aktiv"] = ident
    return result


def umbenennen(state: dict, key: str, ident: str, name: str):
    _bereich(state, key)
    label = _name(name)
    result, bereich = _editierbar(state, key)
    if any(p["name"].casefold() == label.casefold() and p["id"] != ident
           for p in bereich["ansichten"]):
        raise ValueError("Ansichtsname ist bereits vergeben")
    eintrag = next((p for p in bereich["ansichten"] if p["id"] == ident), None)
    if eintrag is None:
        raise KeyError(ident)
    eintrag["name"] = label
    return result


def loeschen(state: dict, key: str, ident: str):
    _bereich(state, key)
    result, bereich = _editierbar(state, key)
    if not any(p["id"] == ident for p in bereich["ansichten"]):
        raise KeyError(ident)
    bereich["ansichten"] = [p for p in bereich["ansichten"] if p["id"] != ident]
    if bereich.get("aktiv") == ident:
        bereich["aktiv"] = None
    # Absichtlich KEIN Zuruecksetzen der momentan sichtbaren Spalten!
    return result


def manuell_geaendert(state: dict, key: str, spalten: dict):
    """Manuelle Änderungen des aktuellen Tabellenzustands synchronisieren.

    Die benannten Vorlagen bleiben unverändert, und nur bei einer wirklichen
    Abweichung wird der Name als aktive Vorlage aufgehoben.
    """
    _bereich(state, key)
    config = _spalten(spalten)
    result = _kopie(state)
    result.setdefault("spalten", {})[key] = config
    ansicht = (result.get("ansichtsprofile") or {}).get(key)
    if isinstance(ansicht, dict) and ansicht.get("aktiv"):
        aktive = next((p for p in ansicht.get("ansichten", [])
                       if p.get("id") == ansicht["aktiv"]), None)
        if aktive is None or aktive.get("spalten") != config:
            ansicht["aktiv"] = None
    return result


def tabellen_mit_profilen(state: dict):
    if not isinstance(state, dict):
        return ()
    daten = state.get("ansichtsprofile") or {}
    return tuple(sorted(key for key, eintrag in daten.items()
                        if isinstance(eintrag, dict) and eintrag.get("ansichten")
                        and isinstance(key, str))) if isinstance(daten, dict) else ()
