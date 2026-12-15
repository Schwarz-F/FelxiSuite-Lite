"""Steuer-, Summen- und Zahlungsberechnungen.

Enthält ausschließlich Berechnungslogik – die zentrale Datenablage
(Pfade, JSON-Helfer, Lade-/Speicherfunktionen) liegt in core/storage.py.
"""
from collections import defaultdict


def compute_tax_breakdown(items):
    buckets = defaultdict(float)
    for it in items:
        rate = it.get("mwst") or 0
        buckets[rate] += it["menge"] * it["preis"]
    result = []
    for rate in sorted(buckets.keys(), reverse=True):
        brutto = buckets[rate]
        mwst_betrag = brutto * (rate / (100 + rate)) if rate > 0 else 0.0
        result.append({"rate": rate, "netto": brutto - mwst_betrag,
                       "mwst": mwst_betrag, "brutto": brutto})
    return result


def primary_konto(zahlung):
    konten = (zahlung or {}).get("konten") or []
    if not konten:
        return None
    prim_iban = (zahlung or {}).get("primaer_iban")
    return next((k for k in konten if k.get("iban") == prim_iban), konten[0])


def gruppen_summe(g):
    return round(sum(i["menge"] * i["preis"] for i in g.get("items", [])), 2)