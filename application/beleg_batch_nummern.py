"""Kollisionsfreie Belegnummern innerhalb eines noch ungespeicherten Stapels.

Der Nummernkreis wird weiterhin durch die Dokumenttyp-Konfiguration erzeugt.
Die lokale Reservierung verhindert lediglich Mehrfachvergabe vor dem Commit.
SQLite bleibt die letzte Instanz gegen echte Konkurrenz-Schreibzugriffe.
"""
from __future__ import annotations

import re


def freie_stapelnummer(stapel, vorgeschlagen):
    nummer = str(vorgeschlagen or '').strip()
    if not nummer:
        raise ValueError('Eine Belegnummer muss angegeben werden')
    belegt = {str(rec.get('rechnungsnummer') or '') for rec in stapel.eintraege()}
    if nummer not in belegt:
        return nummer
    # Fortlaufender Nummernkreis: Breite und Prefix erhalten. Bei
    # Zeitstempeln keine fingierten Sekundenwerte erzeugen.
    zeitstempel = re.search(r'-\d{8}-\d{6}$', nummer)
    fortlaufend = None if zeitstempel else re.fullmatch(r'(.*?-)(\d+)', nummer)
    if fortlaufend:
        prefix, zaehler = fortlaufend.groups()
        zahl, breite = int(zaehler), len(zaehler)
        while True:
            zahl += 1
            ergebnis = f'{prefix}{zahl:0{breite}d}'
            if ergebnis not in belegt:
                return ergebnis
    nr = 2
    while f'{nummer}-{nr}' in belegt:
        nr += 1
    return f'{nummer}-{nr}'
