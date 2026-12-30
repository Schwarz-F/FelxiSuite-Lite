"""Vorbereitung der Neugenerierung automatischer Auftragsdokumente.

Der Dienst erzeugt ausschließlich private Belegkopien in einem ``BelegBatch``.
Ausgaben, Lagerbewegungen und die Datenbanktransaktion gehören dem Aufrufer.
Damit bleibt ein vorhandener Auftrag bei einem Fehler vor dem Commit erhalten.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from uuid import uuid4

from application.beleg_batch_nummern import freie_stapelnummer
from core.beleg_regeln import ist_eingang as beleg_ist_eingang, storno_bucht_lager_zurueck
from core.beleg_hierarchie import auftragskinder, gleiche_firma, firmenindex


@dataclass
class RegenerierungErgebnis:
    neu: list
    stornos: list  # (original, neuer Stornobeleg)
    lager_rueckgaben: list  # Originalbelege, deren Lagerbewegung rueckzusetzen ist


def relevante_dokumente(belege, bestellung, automatische_typen):
    """Nur aktive automatisch konfigurierte Unterdokumente, keine Workflow-Kinder."""
    nr = str(bestellung.get('rechnungsnummer') or '')
    if not nr:
        return []
    erlaubt = set(automatische_typen)
    return [r for r in auftragskinder(bestellung, belege)
            if r.get('typ') in erlaubt
            and r.get('status') != 'storniert']


def regeneriere_automatische_dokumente(
        batch, bestellung, *, automatische_typen, konfiguration,
        stornierbar, storno_erstellen, nummer_erzeugen,
        lieferschein_nummer, gutschein_nummer, ersetzen=False,
        ist_eingang=None, jetzt=None, neue_id=None):
    """Bereitet neue Dokumente + optionale Stornos ohne Seiteneffekte vor.

    Bei nicht stornierbaren Typen bleibt der alte Beleg unverändert bestehen,
    wie im bisherigen Workflow. Das Resultat enthält nur Daten für Aktionen
    *nach* dem erfolgreichen gemeinsamen Commit.
    """
    nr = str(bestellung.get('rechnungsnummer') or '')
    if not nr:
        raise ValueError('Der Auftrag hat keine Belegnummer')
    # Verhindert versehentliches Arbeiten an einem fremden Datensatz.
    if not any(bestellung is r for r in batch.eintraege()):
        raise ValueError('Der Auftrag ist nicht Teil des Belegbestands')

    dokumente = relevante_dokumente(batch.eintraege(), bestellung,
                                   automatische_typen)
    result = RegenerierungErgebnis([], [], [])
    ist_entwurf = bool(bestellung.get('entwurf'))
    timestamp = jetzt or datetime.now()
    neue_id = neue_id or (lambda: uuid4().hex)
    index = firmenindex()
    for alt in dokumente:
        typ = alt.get('typ')
        if ersetzen or ist_entwurf or alt.get('entwurf'):
            batch.entfernen(alt)
        elif stornierbar(typ):
            # Kein Storno-Service hier: dieser würde mehrfach speichern,
            # PDFs erzeugen und schon vor dem gemeinsamen Commit drucken.
            if any(r.get('storno_fuer') == alt.get('rechnungsnummer')
                   and gleiche_firma(alt, r, index) for r in batch.eintraege()):
                raise ValueError('Für dieses Dokument existiert bereits ein Storno')
            stornodatensatz = storno_erstellen(alt)
            storno_nr = str(stornodatensatz.get('rechnungsnummer') or '')
            if not storno_nr:
                raise ValueError('Dem Stornodatensatz fehlt eine Nummer')
            if any(r.get('rechnungsnummer') == storno_nr
                   for r in batch.eintraege()):
                raise ValueError(f'Stornonummer {storno_nr} ist bereits vergeben')
            batch.bearbeiten(alt)['status'] = 'storniert'
            batch.hinzufuegen(stornodatensatz)
            result.stornos.append((alt, stornodatensatz))
            if storno_bucht_lager_zurueck(alt, ist_eingang or beleg_ist_eingang):
                result.lager_rueckgaben.append(alt)
        # Nicht stornierbarer Typ: bisherigen Beleg erhalten.

        cfg = konfiguration(typ)
        kreis = cfg.get('nummernkreis', 'zeitstempel')
        if kreis == 'lieferschein':
            vorgeschlagen = lieferschein_nummer()
        elif kreis == 'gutschein':
            vorgeschlagen = gutschein_nummer()
        else:
            vorgeschlagen = nummer_erzeugen(typ)
        nummer = freie_stapelnummer(batch, vorgeschlagen)
        if ist_entwurf and not nummer.endswith('-ENTWURF'):
            nummer = freie_stapelnummer(batch, nummer + '-ENTWURF')
        neu = deepcopy(alt)
        neu.update(
            id=neue_id(), rechnungsnummer=nummer,
            items=deepcopy(bestellung.get('items') or []),
            empfaenger=deepcopy(bestellung.get('empfaenger') or {}),
            entwurf=ist_entwurf,
            status=('entwurf' if ist_entwurf else cfg.get('status_neu', 'ausgestellt')),
            datum=timestamp.strftime('%d.%m.%Y'),
            uhrzeit=timestamp.strftime('%H:%M:%S'),
            mahnungen=[], mahnstufe=0,
            pdf_pfad=None, rechnung_fuer='',
        )
        # Eine Neugenerierung ist kein erneutes Ausstellen der alten Signatur.
        # Ein alter Beleg bleibt mit seinen Signaturdaten für Prüfungen erhalten.
        for schluessel in ('tse', 'kasse', 'tse_info', 'tse_daten', 'tse_signatur', 'tse_signature',
                           'signatur', 'signaturdaten', 'signed_at', 'storno_fuer',
                           'quittung_fuer', 'mail_versendet_am'):
            neu.pop(schluessel, None)
        for schluessel in list(neu):
            if schluessel.startswith('tse_'):neu.pop(schluessel)
        gesamt = sum(float(i.get('menge') or 0) * float(i.get('preis') or 0)
                     for i in neu['items'])
        neu['gesamtbetrag'] = gesamt if cfg.get('zaehlt_betrag') else 0.0
        neu['bezahlter_betrag'] = gesamt if cfg.get('gilt_als_bezahlt') else 0.0
        batch.hinzufuegen(neu)
        result.neu.append(neu)
    if dokumente:
        batch.verlauf(nr, 'Dokumente neu generiert' +
                     (' (ersetzt)' if ersetzen else ''), bezug=bestellung)
    return result
