"""Atomarer Abbruch eines oder mehrerer Aufträge samt Folgedokumenten.

Diese Schicht baut ausschließlich private Belegkopien im ``BelegBatch`` auf.
Qt-Dialoge, optionale PDFs und Bondruck sind Aufgabe des Aufrufers nach Commit.
"""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from uuid import uuid4

from application.berechtigungen import FachlicheBerechtigung
from application.beleg_batch_service import BelegKonflikt
from core.auftrag_folgeregeln import abbruch_aktion
from core.beleg_hierarchie import firmenschluessel, firmenindex


@dataclass
class AbbruchErgebnis:
    abbrueche: list[dict] = field(default_factory=list)
    stornos: list[tuple[dict, dict]] = field(default_factory=list)
    lager_rueckgaben: list[dict] = field(default_factory=list)
    geloeschte_entwuerfe: list[dict] = field(default_factory=list)


def bereite_auftragsabbruch_vor(
        batch, bestellungen, einzelbelege, *, gruende, unterdokumente_modus,
        stornierbar, storno_erstellen, lager_relevant=lambda _r: False,
        session=None, jetzt=None, neue_id=None):
    """Validiert und bereitet alle Änderungen für **einen** Commit vor.

    ``gruende`` ordnet Auftragsnummern zwingend einen nichtleeren Grund zu.
    ``unterdokumente_modus`` entspricht den bestehenden Dokumenttypregeln.
    Ein späteres ``batch.commit(pruefe_bestand=True, vor_commit=...)`` übernimmt
    die Änderungen und optionalen Lager-Rückbuchungen gemeinsam.
    """
    FachlicheBerechtigung(session).erfordern('akt_storno')
    bestellungen = list(bestellungen)
    einzelbelege = list(einzelbelege)
    result = AbbruchErgebnis()
    zeitpunkt = jetzt or datetime.now()
    id_fn = neue_id or (lambda: uuid4().hex)

    # Nummern nur als Referenz verwenden, ohne vorhandene Objektidentitäten zu
    # verändern. Ein vorhandener Abbruch-/Stornonachweis sperrt neue Duplikate.
    vorhanden = batch.eintraege()
    reserviert = {str(r.get('rechnungsnummer') or '') for r in vorhanden}
    vorhandene_objekte = {id(r) for r in vorhanden}
    index = firmenindex()
    def bezug(r, feld):
        return (firmenschluessel(r, index), str(r.get(feld) or ''))

    vorhandene_stornos = {bezug(r, 'storno_fuer') for r in vorhanden if r.get('storno_fuer')}
    vorhandene_abbrueche = {bezug(r, 'bestellnr') for r in vorhanden
                           if r.get('typ') == 'Abbruch' and r.get('bestellnr')}
    kinder = defaultdict(list)
    for record in vorhanden:
        if record.get('typ') != 'Bestellung' and record.get('bestellnr'):
            kinder[bezug(record, 'bestellnr')].append(record)
    storniert = set()

    def ist_bestand(record):
        return id(record) in vorhandene_objekte

    def nummer_reservieren(nummer):
        if not nummer or nummer in reserviert:
            raise BelegKonflikt(f'Belegnummer {nummer or "(leer)"} ist bereits vorhanden')
        reserviert.add(nummer)

    def dokument_stornieren(original, auftrag_nr=None):
        nr = str(original.get('rechnungsnummer') or '')
        if not nr or bezug(original, 'rechnungsnummer') in storniert or not ist_bestand(original):
            raise BelegKonflikt('Stornobeleg fehlt, ist doppelt oder nicht im Bestand')
        if original.get('status') in ('storniert', 'abgebrochen'):
            raise BelegKonflikt(f'{nr} ist bereits abgeschlossen')
        if bezug(original, 'rechnungsnummer') in vorhandene_stornos:
            raise BelegKonflikt(f'Für {nr} liegt bereits ein Stornonachweis vor')
        if not stornierbar(original.get('typ', '')):
            raise BelegKonflikt(f'{nr} ist nach Dokumenttypregeln nicht stornierbar')
        from core.beleg_regeln import rueckzahlung_storno_gesperrt
        if rueckzahlung_storno_gesperrt(original, vorhanden):
            raise BelegKonflikt("Rückzahlungsfall vor dem Storno klären.")
        nachweis = storno_erstellen(original)
        if (not isinstance(nachweis, dict)
                or str(nachweis.get('storno_fuer') or '') != nr
                or not nachweis.get('id')):
            raise ValueError(f'Ungültiger Stornobeleg für {nr}')
        nummer_reservieren(str(nachweis.get('rechnungsnummer') or ''))
        bearbeitet = batch.bearbeiten(original)
        bearbeitet['status'] = 'storniert'
        batch.hinzufuegen(nachweis)
        result.stornos.append((original, nachweis))
        if lager_relevant(original):
            result.lager_rueckgaben.append(original)
        storniert.add(bezug(original, 'rechnungsnummer'))
        if auftrag_nr:
            batch.verlauf(auftrag_nr, f"{original.get('typ')} {nr} bei Abbruch: stornieren", bezug=original)

    # Die explizit ausgewählten Einzelbelege, deren Elternauftrag gerade
    # abgebrochen wird, nicht zusätzlich doppelt stornieren.
    auftragsnummern = [str(r.get('rechnungsnummer') or '') for r in bestellungen]
    if (len(set(auftragsnummern)) != len(auftragsnummern)
            or any(not n for n in auftragsnummern)):
        raise BelegKonflikt('Doppelte oder fehlende Auftragsnummern')
    if len({id(r) for r in bestellungen}) != len(bestellungen):
        raise BelegKonflikt('Doppelter Auftrag in der Auswahl')
    auftrag_set = {bezug(r, 'rechnungsnummer') for r in bestellungen}

    for bestellung, nr in zip(bestellungen, auftragsnummern):
        if (not ist_bestand(bestellung) or bestellung.get('typ') != 'Bestellung'
                or bestellung.get('status') in ('storniert', 'abgebrochen')):
            raise BelegKonflikt(f'Auftrag {nr} ist nicht (mehr) abbrechbar')
        grund = str(gruende.get(nr) or '').strip()
        if not grund:
            raise ValueError(f'Für Auftrag {nr} ist ein Abbruchgrund erforderlich')
        if bezug(bestellung, 'rechnungsnummer') in vorhandene_abbrueche:
            raise BelegKonflikt(f'Für Auftrag {nr} existiert bereits ein Abbruch')
        nummer_reservieren(f'AB-{nr}')
        bearbeitet = batch.bearbeiten(bestellung)
        bearbeitet['status'] = 'abgebrochen'
        bearbeitet['abbruch_grund'] = grund
        batch.verlauf(nr, f'ABGEBROCHEN: {grund}', bezug=bestellung)
        # Kinder aus dem ursprünglichen Bestand betrachten: neu erzeugte
        # Stornodatensätze/Abbruchberichte sollen kein weiteres Kind auslösen.
        for dokument in kinder.get(bezug(bestellung, 'rechnungsnummer'), ()):
            aktion = abbruch_aktion(dokument, unterdokumente_modus, stornierbar)
            if aktion == 'loeschen':
                batch.entfernen(dokument)
                result.geloeschte_entwuerfe.append(dokument)
                batch.verlauf(nr, f"{dokument.get('typ')} {dokument.get('rechnungsnummer')} bei Abbruch: loeschen", bezug=bestellung)
            elif aktion == 'stornieren':
                dokument_stornieren(dokument, auftrag_nr=nr)
        # Abbruchbericht erbt den endgültigen Verlauf, nicht eine Liste mit
        # gemeinsamen veränderbaren Unterobjekten des ursprünglichen Auftrags.
        bericht = {
            'id': id_fn(), 'rechnungsnummer': f'AB-{nr}', 'typ': 'Abbruch',
            'firma_snapshot': deepcopy(bestellung.get('firma_snapshot', {})),
            'unternehmen_profil': bestellung.get('unternehmen_profil'),
            'empfaenger': deepcopy(bestellung.get('empfaenger', {})),
            'items': [], 'footer_notes': '',
            'datum': zeitpunkt.strftime('%d.%m.%Y'),
            'uhrzeit': zeitpunkt.strftime('%H:%M:%S'),
            'faellig': None, 'gesamtbetrag': 0.0, 'bezahlter_betrag': 0.0,
            'status': 'abgebrochen', 'mahnstufe': 0, 'mahnungen': [],
            'pdf_pfad': None, 'zahlung': None, 'bestellnr': nr,
            'verlauf': deepcopy(bearbeitet.get('verlauf', [])),
            'abbruch_grund': grund,
        }
        batch.hinzufuegen(bericht)
        result.abbrueche.append(bericht)

    for original in einzelbelege:
        if bezug(original, 'bestellnr') in auftrag_set:
            continue
        dokument_stornieren(original)
        if original.get('bestellnr'):
            batch.verlauf(
                original['bestellnr'],
                f"{original.get('typ')} {original.get('rechnungsnummer')} storniert", bezug=original)
    return result
