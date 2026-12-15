"""Transaktionale Fertigstellung von Auftragsentwürfen.

Alle Referenzen, eingebetteten Dokumente und Verlaufszeilen werden im
BelegBatch vorbereitet. Der Aufrufer entscheidet über den SQLite-Commit.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from uuid import uuid4
from application.beleg_batch_nummern import freie_stapelnummer


def finalisiere_entwurf(batch, bestellung, neue_nummer, *,
                        unterdokumente_uebernehmen, automatische_typen,
                        konfiguration, nummer_erzeugen,
                        lieferschein_nummer, gutschein_nummer):
    """Finalisiert Auftrag samt abhängigen Dokumentreferenzen als einen Stapel.

    Gibt die Anzahl ersetzter automatisch generierter Unterdokumente zurück.
    Die Ursprungsobjekte werden vor dem Aufruf von ``batch.commit()`` nicht
    mutiert. Nummernvergabe/Signatur und externe Ausgaben sind nicht Teil des
    SQLite-Rollbacks und müssen gegebenenfalls separat kompensiert werden.
    """
    alt_nr = bestellung.get('rechnungsnummer', '')
    if not bestellung.get('entwurf') or not alt_nr:
        raise ValueError('Nur Auftragsentwürfe mit Belegnummer finalisieren')
    # Importierte Altentwürfe können bereits eine finale Nummer ohne
    # -ENTWURF-Suffix besitzen. Ihr Abschluss darf dennoch funktionieren.
    auto = set(automatische_typen)
    ersetzen = []
    for original in list(batch.eintraege()):
        ist_bestellung = original is bestellung
        ist_kind = original.get('bestellnr') == alt_nr and not ist_bestellung
        if not (ist_bestellung or ist_kind):
            continue
        if (ist_kind and not unterdokumente_uebernehmen
                and original.get('typ') in auto
                and original.get('status') != 'storniert'):
            ersetzen.append(original)
            batch.entfernen(original)
            continue
        record = batch.bearbeiten(original)
        if ist_kind:
            record['bestellnr'] = neue_nummer
        record['entwurf'] = False
        if record.get('rechnungsnummer'):
            record['rechnungsnummer'] = str(record['rechnungsnummer']).replace(
                '-ENTWURF', '')
        if record.get('status') == 'entwurf':
            record['status'] = 'ausgestellt'

    # Das Bestellobjekt wurde bereits oben als Kopie bearbeitet; die UI-Liste
    # hält bis zum Commit weiter den ursprünglichen Entwurf.
    best = batch.bearbeiten(bestellung)
    best.update(rechnungsnummer=neue_nummer, bestellnr=neue_nummer,
                entwurf=False, status='offen')
    jetzt = datetime.now()
    for alt in ersetzen:
        typ = alt.get('typ')
        cfg = konfiguration(typ)
        kreis = cfg.get('nummernkreis', 'zeitstempel')
        if kreis == 'lieferschein':
            nummer = lieferschein_nummer()
        elif kreis == 'gutschein':
            nummer = gutschein_nummer()
        else:
            nummer = nummer_erzeugen(typ)
        nummer = freie_stapelnummer(batch, nummer)
        neu = deepcopy(alt)
        neu.update(
            id=uuid4().hex,
            rechnungsnummer=nummer,
            bestellnr=neue_nummer,
            items=deepcopy(best.get('items', [])),
            empfaenger=deepcopy(best.get('empfaenger') or {}),
            entwurf=False,
            status=cfg.get('status_neu', 'ausgestellt'),
            datum=jetzt.strftime('%d.%m.%Y'),
            uhrzeit=jetzt.strftime('%H:%M:%S'),
            mahnungen=[], mahnstufe=0, pdf_pfad=None,
            rechnung_fuer='',
        )
        gesamt = sum(float(item.get('menge') or 0) *
                     float(item.get('preis') or 0)
                     for item in neu['items'])
        neu['gesamtbetrag'] = gesamt if cfg.get('zaehlt_betrag') else 0.0
        neu['bezahlter_betrag'] = gesamt if cfg.get('gilt_als_bezahlt') else 0.0
        batch.hinzufuegen(neu)

    batch.verlauf(neue_nummer, 'Auftrag fertiggestellt')
    if ersetzen:
        batch.verlauf(neue_nummer, 'Dokumente neu generiert (ersetzt)')
    elif unterdokumente_uebernehmen:
        batch.verlauf(neue_nummer, 'Entwurfsdokumente übernommen')
    return len(ersetzen)
