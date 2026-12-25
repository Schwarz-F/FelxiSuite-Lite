"""Fachliche Zahlungs- und Statusänderungen auf einem BelegBatch.

Dieser Dienst mutiert ausschließlich private Arbeitskopien.  Persistierung,
Qt-Dialoge, PDF-Erzeugung und Druck werden vom aufrufenden Workflow gesteuert.
"""
from __future__ import annotations

from core.beleg_regeln import ist_eingang
from core.berechnung import brutto_summe, nachlass_positionen
from math import isfinite
from core.sammelrechnung import ist_sammelbeleg,historische_sammelbindung


def _skonto_eintragen(batch, beleg, abzug, hinweis, kontext):
    if abzug <= 0:
        return
    items = beleg.setdefault('items', [])
    if brutto_summe(items) >= abzug:
        items.extend(nachlass_positionen(items,abzug,'Skonto',hinweis or ''))
    else:
        # Historische importierte Belege ohne vollständige Positionsbasis:
        # keinen Steueranteil erfinden, bisherige Geldbetragsbuchung bewahren.
        items.append({'name':'Skonto','beschreibung':hinweis or '',
                      'menge':1,'preis':-abzug,'mwst':0.0})
    beleg['gesamtbetrag'] = round(beleg['gesamtbetrag'] - abzug, 2)
    beleg['skonto_genutzt'] = True
    beleg['skonto_abzug'] = abzug
    batch.verlauf(beleg.get('bestellnr'),
                  f"Skonto {abzug:.2f} EUR bei {kontext} von "
                  f"{beleg.get('rechnungsnummer', '')} berücksichtigt", bezug=beleg)


def vollzahlung(batch, rechnungen, skonto_berechnen, quittung_anlegen):
    """Vollzahlung + optionale Quittung im selben Commit vorbereiten."""
    infos = []
    for original in rechnungen:
        if ist_sammelbeleg(original) or historische_sammelbindung(original,batch.eintraege()):raise ValueError("Sammelbeleg oder historische Sammelbindung: bitte Originalbelege und alte Zahlungen zuerst prüfen.")
        beleg = batch.bearbeiten(original)
        abzug, hinweis = skonto_berechnen(beleg)
        if abzug > 0:
            _skonto_eintragen(batch, beleg, abzug, hinweis, 'Zahlung')
            infos.append(
                f"• {beleg.get('rechnungsnummer', '')}: −{abzug:.2f} EUR "
                f"({hinweis}) – neu zu zahlen {beleg['gesamtbetrag']:.2f} EUR"
            )
        offen = beleg['gesamtbetrag'] - beleg['bezahlter_betrag']
        beleg['status'] = 'bezahlt'
        beleg['bezahlter_betrag'] = beleg['gesamtbetrag']
        for mahnung in beleg.get('mahnungen', []):
            mahnung['status'] = 'bezahlt'
        if beleg.get('typ') in ('Rechnung', 'Anforderung') and offen > 0:
            quittung_anlegen(beleg, offen, batch)
    return infos


def teilzahlung(batch, original, amount, abzug, hinweis, quittung_anlegen):
    """Gesamtwert der bisher eingegangenen Zahlungen setzen.

    Der mögliche Skonto-Abzug gilt ausschließlich bei vollständigem
    Ausgleich. Eine Nullzahlung ist keine Quittung und kein Skonto.
    """
    if ist_sammelbeleg(original) or historische_sammelbindung(original,batch.eintraege()):raise ValueError("Sammelbeleg oder historische Sammelbindung: bitte Originalbelege und alte Zahlungen zuerst prüfen.")
    if not isfinite(amount) or not 0 <= amount <= max(0, original['gesamtbetrag']):
        raise ValueError("Teilzahlung liegt außerhalb des Rechnungsbetrags.")
    beleg = batch.bearbeiten(original)
    amount = round(amount,2)
    ziel = round(beleg['gesamtbetrag'] - abzug, 2) if abzug > 0 else round(beleg['gesamtbetrag'],2)
    # Voller nominaler Zahlungseingang ist kein Skonto. Anderenfalls würde
    # der Beleg nach Abzug plötzlich überzahlt und die Forderung verfälscht.
    genutzt = bool(abzug > 0 and amount > 0 and amount == ziel)
    if genutzt:
        _skonto_eintragen(batch, beleg, abzug, hinweis, 'Ausgleich')
    delta = round(amount - beleg['bezahlter_betrag'], 2)
    beleg['bezahlter_betrag'] = amount
    beleg['status'] = (
        ('zu bezahlen' if ist_eingang(beleg) else 'ausstehend') if amount <= 0
        else 'bezahlt' if amount >= beleg['gesamtbetrag'] else 'teilweise'
    )
    if beleg['status'] == 'bezahlt':
        for mahnung in beleg.get('mahnungen', []):mahnung['status']='bezahlt'
    if beleg.get('typ') in ('Rechnung', 'Anforderung') and delta > 0:
        quittung_anlegen(beleg, delta, batch)
    return genutzt


def offen_setzen(batch, rechnungen):
    for original in rechnungen:
        if ist_sammelbeleg(original) or historische_sammelbindung(original,batch.eintraege()):raise ValueError("Sammelbeleg oder historische Sammelbindung: bitte Originalbelege und alte Zahlungen zuerst prüfen.")
        beleg = batch.bearbeiten(original)
        beleg['status'] = 'zu bezahlen' if ist_eingang(beleg) else 'ausstehend'
        beleg['bezahlter_betrag'] = 0.0
