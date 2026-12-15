"""Fachliche Belegketten, unabhängig von Darstellung und Filtern."""
from collections import defaultdict

from core.firmen_snapshot import beleg_unternehmen


def eltern_nach_id(records):
    by_id = {rec["id"]: rec for rec in records if rec.get("id")}
    by_number = defaultdict(list)
    for rec in by_id.values():
        if number := rec.get("rechnungsnummer") or rec.get("belegnummer"):
            by_number[number].append(rec)

    def find(rec, number, allowed=None):
        matches = [item for item in by_number.get(number, ())
                   if item is not rec and (allowed is None or item.get("typ") in allowed)]
        if len(matches) > 1:
            company = beleg_unternehmen(rec)
            matches = [item for item in matches if beleg_unternehmen(item) == company]
        return matches[0]["id"] if len(matches) == 1 else None

    parents = {}
    for key, rec in by_id.items():
        if rec.get("typ") == "Bestellung":
            continue
        original = rec.get("aenderung_fuer_id")
        if original in by_id and original != key:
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
