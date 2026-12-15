"""Gemeinsamer Zugriff auf die in der Firmendatei gespeicherten Profile.

Die Namen-Reihenfolge bleibt erhalten. Die Snapshot-Funktionen lesen
bei jedem Aufruf frisch, damit ein Firmenwechsel sofort sichtbar ist.
"""
from core import storage as _storage


def profile_laden():
    """Die aktuellen Profil-Datensätze (keine Caches)."""
    return _storage._load(_storage.FIRMEN_PATH, "profiles", []) or []


def profilnamen():
    """Eindeutige Profilnamen in gespeicherter Reihenfolge."""
    namen = []
    gesehen = set()
    for eintrag in profile_laden():
        name = str((eintrag or {}).get("profil_name") or
                   (eintrag or {}).get("name") or "").strip()
        if name and name not in gesehen:
            gesehen.add(name)
            namen.append(name)
    return namen


def profile_nach_name():
    """Namen auf Profile abbilden; bei Duplikaten gilt der letzte Eintrag."""
    ergebnis = {}
    for eintrag in profile_laden():
        profil = dict(eintrag or {})
        name = str(profil.get("profil_name") or profil.get("name") or "").strip()
        if name:
            ergebnis[name] = profil
    return ergebnis
