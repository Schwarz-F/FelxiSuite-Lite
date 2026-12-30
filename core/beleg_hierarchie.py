"""Fachliche Belegketten, unabhängig von Darstellung und Filtern."""
from collections import defaultdict

from core.firmen_snapshot import beleg_profilname, firmenprofil_index
from core import storage


def firmenindex():
    return firmenprofil_index(storage.load_profiles())


def firmenschluessel(record, index):
    """Eindeutiger Mandant, auch bei historischen Aussteller-Snapshots."""
    resolved = beleg_profilname(record, index)
    if resolved:
        return ("profil", resolved.casefold())
    snapshot = record.get("firma_snapshot") or {}
    # Wenn der stabile historische Aussteller nicht mehr auflösbar ist,
    # darf ein wiederverwendeter Profilname die Kette nicht der neuen
    # Firma zuordnen. Eine bewusst abweichende Zuordnung bleibt separat.
    snapshot_id = snapshot.get("id") or snapshot.get("uuid") or snapshot.get("uid")
    zuordnung = str(record.get("unternehmen_profil") or "").strip().casefold()
    snapshot_name = str(snapshot.get("profil_name") or snapshot.get("name") or "").strip().casefold()
    if snapshot_id and (not zuordnung or zuordnung == snapshot_name):
        return ("id", str(snapshot_id))
    wert = record.get("unternehmen_profil") or snapshot.get("profil_name")
    if wert:
        key = str(wert).strip().casefold()
        if key in index and not index[key]:
            return ("unklar", id(record))
        return ("profil", key)
    wert = snapshot.get("id") or snapshot.get("uuid") or snapshot.get("uid")
    if wert:
        return ("id", str(wert))
    key = str(snapshot.get("name") or "").strip().casefold()
    if key in index and not index[key]:
        return ("unklar", id(record))
    return ("name", key)


def gleiche_firma(a, b, index=None):
    if index is None:
        index = firmenindex()
    return firmenschluessel(a, index) == firmenschluessel(b, index)


def auftragskinder(bestellung, records, index=None):
    """Nur Nummernbezüge zum konkreten Auftrag im jeweils selben Mandanten."""
    nr = bestellung.get("rechnungsnummer")
    if not nr:
        return []
    if index is None:
        index = firmenindex()
    key = firmenschluessel(bestellung, index)
    records = list(records)
    # Historische Dubletten derselben Auftragsnummer können nicht
    # eindeutig als Elternteil ihrer nur nummerngebundenen Kinder gelten.
    eltern = [r for r in records if r.get("typ") == "Bestellung"
              and r.get("rechnungsnummer") == nr and firmenschluessel(r, index) == key]
    if len(eltern) > 1:
        return []
    return [r for r in records if r.get("typ") != "Bestellung"
            and r is not bestellung and r.get("bestellnr") == nr
            and firmenschluessel(r, index) == key]


def eltern_nach_id(records):
    index = firmenindex()
    by_id = {rec["id"]: rec for rec in records if rec.get("id")}
    by_number = defaultdict(list)
    for rec in by_id.values():
        if number := rec.get("rechnungsnummer") or rec.get("belegnummer"):
            by_number[number].append(rec)

    def find(rec, number, allowed=None):
        if not number:
            return None
        matches = [item for item in by_number.get(number, ())
                   if item is not rec and (allowed is None or item.get("typ") in allowed)
                   and gleiche_firma(rec, item, index)]
        return matches[0]["id"] if len(matches) == 1 else None

    parents = {}
    for key, rec in by_id.items():
        if rec.get("typ") == "Bestellung":
            continue
        original = rec.get("rueckzahlung_fuer_id") or rec.get("quittung_fuer_id") or rec.get("aenderung_fuer_id")
        if original in by_id and original != key and gleiche_firma(rec, by_id[original], index):
            parents[key] = original
            continue
        for field, types in (
            ("aenderung_fuer", None), ("storno_fuer", None),
            ("quittung_fuer", None), ("bon_fuer", None), ("rechnung_fuer", None),
            ("bestellung_fuer", ("Bestellung",)), ("bestellnr", ("Bestellung",)),
        ):
            if (parent := find(rec, rec.get(field), types)) is not None:
                parents[key] = parent
                break
    return parents


def belegketten(records, root_ids):
    """Die Auswahl muss aus Wurzeln bestehen; alle Nachkommen mitnehmen."""
    root_ids = set(root_ids)
    parents = eltern_nach_id(records)
    if root_ids & parents.keys():
        raise ValueError("Bitte den obersten Beleg der Kette auswählen.")
    children = defaultdict(list)
    for child, parent in parents.items():
        children[parent].append(child)
    result = set(root_ids)
    stack = list(root_ids)
    while stack:
        for child in children[stack.pop()]:
            if child not in result:
                result.add(child)
                stack.append(child)
    return [rec for rec in records if rec.get("id") in result]
