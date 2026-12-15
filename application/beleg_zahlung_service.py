"""Fachliche Zahlungs- und Statusänderungen auf einem BelegBatch.

Dieser Dienst mutiert ausschließlich private Arbeitskopien.  Persistierung,
Qt-Dialoge, PDF-Erzeugung und Druck werden vom aufrufenden Workflow gesteuert.
"""
from __future__ import annotations

from core.beleg_regeln import ist_eingang


def _skonto_eintragen(batch, beleg, abzug, hinweis, kontext):
    if abzug <= 0:
        return
    beleg.setdefault('items', []).append({
        'name': 'Skonto', 'beschreibung': hinweis or '',
        'menge': 1, 'preis': -abzug, 'mwst': 0.0,
    })
    beleg['gesamtbetrag'] = round(beleg['gesamtbetrag'] - abzug, 2)
    beleg['skonto_genutzt'] = True
    beleg['skonto_abzug'] = abzug
    batch.verlauf(beleg.get('bestellnr'),
                  f"Skonto {abzug:.2f} EUR bei {kontext} von "
                  f"{beleg.get('rechnungsnummer', '')} berücksichtigt")


def vollzahlung(batch, rechnungen, skonto_berechnen, quittung_anlegen):
    """Vollzahlung + optionale Quittung im selben Commit vorbereiten."""
    infos = []
    for original in rechnungen:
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
    beleg = batch.bearbeiten(original)
    ziel = round(beleg['gesamtbetrag'] - abzug, 2) if abzug > 0 else beleg['gesamtbetrag']
    genutzt = bool(abzug > 0 and amount >= ziel)
    if genutzt:
        _skonto_eintragen(batch, beleg, abzug, hinweis, 'Ausgleich')
    delta = round(amount - beleg['bezahlter_betrag'], 2)
    beleg['bezahlter_betrag'] = amount
    beleg['status'] = (
        ('zu bezahlen' if ist_eingang(beleg) else 'ausstehend') if amount <= 0
        else 'bezahlt' if amount >= beleg['gesamtbetrag'] else 'teilweise'
    )
    if beleg.get('typ') in ('Rechnung', 'Anforderung') and delta > 0:
        quittung_anlegen(beleg, delta, batch)
    return genutzt


def offen_setzen(batch, rechnungen):
    for original in rechnungen:
        beleg = batch.bearbeiten(original)
        beleg['status'] = 'zu bezahlen' if ist_eingang(beleg) else 'ausstehend'
        beleg['bezahlter_betrag'] = 0.0
