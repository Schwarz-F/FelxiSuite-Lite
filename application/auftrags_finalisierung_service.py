"""Transaktionale Fertigstellung von Auftragsentwürfen.

Alle Referenzen, eingebetteten Dokumente und Verlaufszeilen werden im
BelegBatch vorbereitet. Der Aufrufer entscheidet über den SQLite-Commit.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from uuid import uuid4
from application.beleg_batch_nummern import freie_stapelnummer
from core.beleg_hierarchie import auftragskinder, firmenindex, gleiche_firma
from core.entwurfsablage import ist_entwurf, finale_entwurfsnummer, hat_signatur


_BEZUGSFELDER = ("bestellnr", "bestellung_fuer", "rechnung_fuer",
                 "quittung_fuer", "storno_fuer", "aenderung_fuer", "bon_fuer",
                 "angebot_fuer")


def nummernbezuege_nachziehen(batch, bezug, nummern, *, index=None):
    """Only exact, same-company top-level links, no historical snapshots/PDFs.

    Free subjects, manual customer references, history text and embedded
    original document snapshots are deliberately not rewritten.
    """
    if index is None:
        index = firmenindex()
    for record in batch.eintraege():
        if not gleiche_firma(bezug, record, index):
            continue
        felder = _BEZUGSFELDER + (("kaeuferreferenz",) if record.get("kaeuferreferenz_automatisch") else ())
        updates = {feld: nummern[record[feld]] for feld in felder
                   if isinstance(record.get(feld), str) and record[feld] in nummern
                   and nummern[record[feld]] != record[feld]}
        if updates:
            batch.bearbeiten(record).update(updates)


def finalisiere_entwurf(batch, bestellung, neue_nummer, *,
                        unterdokumente_uebernehmen, automatische_typen,
                        konfiguration, nummer_erzeugen,
                        lieferschein_nummer, gutschein_nummer, aktualisierte_daten=None,
                        rueckzahlung_bestaetigen=None, anzahlungsquittungen_anlegen=None):
    """Finalisiert Auftrag samt abhängigen Dokumentreferenzen als einen Stapel.

    Gibt die Anzahl ersetzter automatisch generierter Unterdokumente zurück.
    Die Ursprungsobjekte werden vor dem Aufruf von ``batch.commit()`` nicht
    mutiert. Nummernvergabe/Signatur und externe Ausgaben sind nicht Teil des
    SQLite-Rollbacks und müssen gegebenenfalls separat kompensiert werden.
    """
    alt_nr = bestellung.get('rechnungsnummer', '')
    if not ist_entwurf(bestellung) or not alt_nr:
        raise ValueError('Nur Auftragsentwürfe mit Belegnummer finalisieren')
    if hat_signatur(bestellung):
        raise ValueError('Ein signierter Beleg darf nicht umnummeriert werden.')
    # Importierte Altentwürfe können bereits eine finale Nummer ohne
    # -ENTWURF-Suffix besitzen. Ihr Abschluss darf dennoch funktionieren.
    auto = set(automatische_typen)
    ersetzen = []
    stand = batch.eintraege()
    index = firmenindex()
    if not any(r is bestellung for r in stand):
        raise ValueError('Der Auftragsentwurf gehört nicht zum aktuellen Belegbestand.')
    # The old number must identify the exact order; never guess relationships
    # across duplicate legacy numbers in the same company.
    if sum(r.get('rechnungsnummer') == alt_nr and gleiche_firma(bestellung, r, index)
           for r in stand) != 1:
        raise ValueError('Die bisherige Auftragsnummer ist nicht eindeutig.')
    neue_nummer = finale_entwurfsnummer(neue_nummer, stand, bestellung)
    if aktualisierte_daten is not None and not gleiche_firma(bestellung, aktualisierte_daten, index):
        raise ValueError('Die Firma des Auftragsentwurfs darf beim Abschluss nicht wechseln.')
    kinder = auftragskinder(bestellung, stand, index)
    nummern = {alt_nr: neue_nummer}
    reserviert = {neue_nummer}
    # Validate all existing draft numbers before modifying the private batch.
    for original in kinder:
        if not ist_entwurf(original):
            continue
        if hat_signatur(original):
            raise ValueError('Ein signierter Unterbeleg darf nicht als Entwurf umnummeriert werden.')
        vorher = str(original.get('rechnungsnummer') or '')
        if not vorher or sum(r.get('rechnungsnummer') == vorher and gleiche_firma(original, r, index)
                             for r in stand) != 1:
            raise ValueError('Die bisherige Unterbelegnummer ist nicht eindeutig.')
        if not unterdokumente_uebernehmen and original.get('typ') in auto:
            if original.get("anzahlungen"):
                raise ValueError("Rechnungsentwürfe mit Anzahlungen bitte übernehmen, nicht neu erzeugen.")
            ersetzen.append(original)
            continue
        danach = finale_entwurfsnummer(vorher, stand, original)
        if danach in reserviert:
            raise ValueError('Die neue Unterbelegnummer ist bereits vergeben.')
        reserviert.add(danach)
        nummern[vorher] = danach
    for original in kinder:
        if any(original is r for r in ersetzen):
            batch.entfernen(original)
            continue
        record = batch.bearbeiten(original)
        record['bestellnr'] = neue_nummer
        # Already issued/storniert documents keep their number, status, and
        # PDF. Only their internal exact parent link may change.
        if not ist_entwurf(original):
            continue
        record['entwurf'] = False
        record['rechnungsnummer'] = nummern[original['rechnungsnummer']]
        record['pdf_pfad'] = None
        if record.get('status') == 'entwurf':
            record['status'] = 'ausgestellt'
        if record.get("typ") == "Rechnung" and record.get("anzahlungen"):
            from core.beleg_regeln import anzahlungen_pruefen
            normal, paid = anzahlungen_pruefen(record["anzahlungen"], record.get("gesamtbetrag", 0))
            record["anzahlungen"] = normal
            record["bezahlter_betrag"] = paid
            record["status"] = "bezahlt" if paid >= record["gesamtbetrag"] else "teilweise"
    best = batch.bearbeiten(bestellung)
    if aktualisierte_daten is not None:
        # Preserve stable identity and historical draft metadata, while using
        # edited form data for the final order and subsequently generated docs.
        best.update(deepcopy(aktualisierte_daten), id=bestellung['id'])
        best.pop('angebot_fuer', None)
        best.pop('rechnung_fuer', None)
    best.update(rechnungsnummer=neue_nummer, bestellnr=neue_nummer,
                entwurf=False, status='offen', pdf_pfad=None)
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
        nummern[alt['rechnungsnummer']] = nummer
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

    nummernbezuege_nachziehen(batch, best, nummern, index=index)
    if rueckzahlung_bestaetigen is not None or anzahlungsquittungen_anlegen is not None:
        for original in kinder:
            if not ist_entwurf(original) or any(original is r for r in ersetzen):
                continue
            record = batch.bearbeiten(original)
            if rueckzahlung_bestaetigen is not None:
                if folge := rueckzahlung_bestaetigen(record, batch.eintraege()):
                    batch.hinzufuegen(folge)
            if anzahlungsquittungen_anlegen is not None:
                for q in anzahlungsquittungen_anlegen(record, batch.eintraege()):
                    batch.hinzufuegen(q)
    batch.verlauf(neue_nummer, 'Auftrag fertiggestellt', bezug=best)
    if ersetzen:
        batch.verlauf(neue_nummer, 'Dokumente neu generiert (ersetzt)', bezug=best)
    elif unterdokumente_uebernehmen:
        batch.verlauf(neue_nummer, 'Entwurfsdokumente übernommen', bezug=best)
    return len(ersetzen)
