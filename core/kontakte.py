"""Globale und kunden-/firmenspezifische Kontakte pro SQLite-Profil.

Firmenbezug verwendet die stabile Kundennummer statt des Namens. Kein
Datenbankschema-Update nötig; gespeicherte Kontakte leben in data_documents.
"""
import os
import uuid
from core import storage

_GEPRUEFTE_PROFILE = set()


def cache_leeren():
    """Bei Profilwechsel/dynamischer Datenwiederherstellung invalidieren."""
    _GEPRUEFTE_PROFILE.clear()


def _path():
    return os.path.join(storage.data_dir(), "kontakte.json")


def laden():
    value = storage.load_document(_path(), [])
    return [dict(x) for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def speichern(kontakte):
    if not isinstance(kontakte, list):
        raise ValueError("Kontaktliste muss eine Liste sein")
    seen = set()
    result = []
    for raw in kontakte:
        if not isinstance(raw, dict):
            raise ValueError("Ungültiger Kontakt")
        item = dict(raw)
        item["id"] = str(item.get("id") or uuid.uuid4())
        if item["id"] in seen:
            raise ValueError("Doppelte Kontakt-ID")
        seen.add(item["id"])
        for key in ("name", "anrede", "email", "telefon", "funktion", "firma_kundennr"):
            item[key] = str(item.get(key) or "").strip()
        if not item["name"]:
            raise ValueError("Ein Kontakt braucht einen Namen")
        result.append(item)
    storage.save_document(_path(), result)
    return result


def sichtbar(kontakte, kundennr="", modus="einfach", filter_art="alle"):
    """Einfach: global + Auswahlfirma, erweitert zusätzlich filterbar.

    Ohne ausgewählte Firma dürfen keine fremden, spezifischen Kontakte
    sichtbar werden. Globale Kontakte sind immer verfügbar.
    """
    nummer = str(kundennr or "").strip()
    result = []
    for item in kontakte:
        firma = str(item.get("firma_kundennr") or "").strip()
        if firma and (not nummer or firma != nummer):
            continue
        if modus == "erweitert" and filter_art == "global" and firma:
            continue
        if modus == "erweitert" and filter_art == "firma" and not firma:
            continue
        result.append(item)
    return result


def neu(name, firma_kundennr="", **andere):
    item = {"id": str(uuid.uuid4()), "name": name,
            "firma_kundennr": str(firma_kundennr or "").strip()}
    item.update(andere)
    return item


def bestandskontakte_uebernehmen():
    """Einmalig bisherige Ansprechpartner als zugeordnete Kontakte übernehmen.

    Kundendaten werden dabei nicht verändert. Die Migrationsmarke ist
    profilabhängig und verhindert doppelte Einträge beim nächsten Start.
    """
    profil = os.path.realpath(storage.data_dir())
    if profil in _GEPRUEFTE_PROFILE:
        return 0
    marker = os.path.join(storage.data_dir(), "kontakte_migration_v1.json")
    if storage.load_document(marker, {}).get("erledigt"):
        _GEPRUEFTE_PROFILE.add(profil)
        return 0
    kontakte = laden()
    importierte = 0
    for kunde in storage.load_kunden():
        kunde_nr = str(kunde.get("kundennr") or "").strip()
        name = str(kunde.get("ansprechpartner") or "").strip()
        if not name or not kunde_nr:
            continue
        # Bei Wiederherstellung einer Datensicherung können bereits
        # passende Einträge existieren, auch ohne die Migrationsmarke.
        if any(str(item.get("firma_kundennr") or "") == kunde_nr
               and item.get("name") == name for item in kontakte):
            continue
        kontakte.append(neu(name, kunde_nr,
                            anrede=kunde.get("anrede", ""),
                            email=kunde.get("email", ""),
                            telefon=kunde.get("telefon", ""),
                            aus_altbestand=True))
        importierte += 1
    if importierte:
        speichern(kontakte)
    storage.save_document(marker, {"erledigt": True})
    _GEPRUEFTE_PROFILE.add(profil)
    return importierte
