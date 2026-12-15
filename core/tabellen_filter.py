# -*- coding: utf-8 -*-
"""Vorbereitete, Qt-unabhaengige Filter fuer Designer-Tabellen.

Ein eingegebener numerischer Bereich oder ein Datum wird einmal je
Filteraenderung zerlegt, nicht fuer jede einzelne Tabellenzeile.
Die Regeln entsprechen der bisherigen TabellenSeite-Implementierung.
"""
from __future__ import annotations

from functools import lru_cache

from core.tabellen_formeln import normalisiere_datum, zahl


@lru_cache(maxsize=256)
def zahlenfilter(roh: str):
    r = str(roh).replace(" ", "")
    for op in (">=", "<=", ">", "<", "="):
        if r.startswith(op):
            grenze = zahl(r[len(op):])
            if grenze is None:
                return lambda wert: wert is not None
            if op == ">=":
                return lambda wert: wert is not None and wert >= grenze
            if op == "<=":
                return lambda wert: wert is not None and wert <= grenze
            if op == ">":
                return lambda wert: wert is not None and wert > grenze
            if op == "<":
                return lambda wert: wert is not None and wert < grenze
            return lambda wert: wert is not None and abs(wert - grenze) < 1e-9
    if "-" in r:
        von, bis = (r.split("-", 1) + [""])[:2]
        von_w = zahl(von) if von else None
        bis_w = zahl(bis) if bis else None
        return lambda wert: (wert is not None
                             and (von_w is None or wert >= von_w)
                             and (bis_w is None or wert <= bis_w))
    soll = zahl(r)
    if soll is None:
        return lambda wert: wert is not None
    return lambda wert: wert is not None and abs(wert - soll) < 1e-9


@lru_cache(maxsize=256)
def datumsfilter(roh: str):
    r = str(roh).replace(" ", "")
    if "-" in r:
        von, bis = (r.split("-", 1) + [""])[:2]
        von_t, bis_t = normalisiere_datum(von), normalisiere_datum(bis)

        def pruefen(wert):
            if not str(wert if wert is not None else "").strip():
                return False
            vorhanden = normalisiere_datum(str(wert).strip())
            return (not vorhanden or
                    ((not von_t or vorhanden >= von_t)
                     and (not bis_t or vorhanden <= bis_t)))
        return pruefen
    n = normalisiere_datum(r)
    if not n:
        def suchen(wert):
            text = str(wert if wert is not None else "").strip()
            return bool(text) and r.lower() in text.lower()
        return suchen

    def gleich(wert):
        text = str(wert if wert is not None else "").strip()
        if not text:
            return False
        vorhanden = normalisiere_datum(text)
        return not vorhanden or vorhanden == n
    return gleich


def tabellenbedingungen(filter_felder):
    """Einmal pro UI-Aktualisierung die aktiven Feldfilter vorbereiten.

    ``filter_felder``: Mapping ``key -> (typ, Qt-Widget)``; nur hier wird
    Qt-Widget-Zustand gelesen, die erzeugten Praedikate sind Qt-frei.
    """
    bedingungen = []
    for key, (typ, feld) in filter_felder.items():
        if typ == "liste":
            soll = feld.currentData()
            if soll:
                bedingungen.append((key, lambda wert, soll=str(soll):
                    str(wert if wert is not None else "") == soll))
            continue
        roh = feld.text().strip()
        if not roh:
            continue
        if typ == "zahl":
            pruefen = zahlenfilter(roh)
            bedingungen.append((key, lambda wert, pruefen=pruefen:
                                pruefen(zahl(wert))))
        elif typ == "datum":
            bedingungen.append((key, datumsfilter(roh)))
        else:
            suchwort = roh.lower()
            bedingungen.append((key, lambda wert, suchwort=suchwort:
                suchwort in str(wert if wert is not None else "").lower()))
    return tuple(bedingungen)
