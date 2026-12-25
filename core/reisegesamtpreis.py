"""Consistent price scenarios for the configurable travel document.

No provider verification is implied. Each hotel is an *alternative*, not an
additive expense. Strict user-entered nightly quotes may be multiplied by a
known night count, without guessing person/room multipliers or local taxes.
"""
from __future__ import annotations

import re
from decimal import Decimal

from core.reisevergleich import _parse_money, _format_money, hotelangebote
from core.reisezusatzleistungen import zusatzleistungen

def _price(value, currency='EUR'):
    return _parse_money(value, currency)


def _format_amount(amount, currency):
    return _format_money(amount, currency)


def hotelgesamtpreis(values, offer):
    """Explicit full-stay price or *calculated* nightly × nights.

    No automatic multiplication by number of travellers: the quoted rate may
    already represent a person's share, a room or an entire travel group.
    """
    values = values or {}
    prefix = f"hotel{offer['id']}."
    currency = offer.get('waehrung') or 'EUR'
    kind = str(values.get(prefix + 'preis_typ') or '').strip()
    compact = str(values.get(prefix + 'preis_wert', '')).strip() if values.get(prefix + 'preis_wert') is not None else ''
    raw_total = str(values.get(prefix + 'gesamtpreis', '')).strip() if values.get(prefix + 'gesamtpreis') is not None else ''
    if kind == 'Gesamtpreis' and compact:
        price = _price(compact, currency)
        if not price:
            return {'betrag': None, 'anzeige': 'Preis offen', 'berechnet': False,
                    'hinweis': 'Der angegebene Hotel-Gesamtpreis ist nicht eindeutig.'}
    elif compact and kind not in ('Gesamtpreis', 'Preis pro Nacht'):
        return {'betrag': None, 'anzeige': 'Preis offen', 'berechnet': False,
                'hinweis': 'Die gewählte Preisart ergibt keinen eindeutigen Hotel-Gesamtpreis.'}
    elif raw_total and not compact:
        price = _price(raw_total, currency)
        if not price:
            return {'betrag': None, 'anzeige': 'Preis offen', 'berechnet': False,
                    'hinweis': 'Der angegebene Hotel-Gesamtpreis ist nicht eindeutig.'}
    else:
        # Legacy imported offers may have an expressly labelled total.
        legacy = offer.get('gesamtpreis') if not compact else ''
        price = _price(legacy, currency) if legacy else None
        if price:
            return {'betrag': price, 'anzeige': _format_amount(*price),
                    'berechnet': False, 'hinweis': ''}
        nightly_raw = (compact if kind == 'Preis pro Nacht'
                       else values.get(prefix + 'preis_pro_nacht', ''))
        nightly = _price(nightly_raw, currency)
        nights = offer.get('naechte')
        if not nightly or not isinstance(nights, int) or not 0 < nights < 366:
            return {'betrag': None, 'anzeige': 'Preis offen', 'berechnet': False,
                    'hinweis': 'Hotel-Gesamtpreis oder eindeutiger Nachtpreis und Übernachtungszahl fehlen.'}
        total = (nightly[0] * nights, nightly[1])
        return {'betrag': total,
                'anzeige': f'{_format_amount(*total)} (errechnet)',
                'berechnet': True,
                'hinweis': f'{nights} Nächte × {_format_amount(*nightly)}; keine automatische Multiplikation mit Reisenden/Zimmern.'}
    return {'betrag': price, 'anzeige': _format_amount(*price),
            'berechnet': False, 'hinweis': ''}


def hotelnachtpreis_anzeige(values, offer):
    """Eindeutigen Nachtpreis anzeigen oder einen echten Gesamtpreis teilen."""
    if offer.get('nachtpreis'):
        return offer['nachtpreis']
    quote = hotelgesamtpreis(values, offer)
    nights = offer.get('naechte')
    if not quote['betrag'] or quote['berechnet'] or not isinstance(nights, int) or not 0 < nights < 366:
        return '–'
    amount, currency = quote['betrag']
    return _format_amount(amount / nights, currency) + ' (errechnet)'


def _scenario(values, hotel, extras):
    parts = []
    reasons = []
    hotel_label = ''
    incomplete = hotel is None
    if hotel is not None:
        quote = hotelgesamtpreis(values, hotel)
        hotel_label = quote['anzeige']
        if quote['betrag']:
            parts.append(quote['betrag'])
        else:
            reasons.append('Hotelpreis noch nicht vollständig ermittelbar.')
            incomplete = True
        if quote['berechnet']:
            reasons.append('Hotelpreis aus Nachtpreis × Übernachtungen errechnet.')
        taxes = str(hotel.get('steuern_gebuehren') or '').strip()
        # A word such as 'enthalten' is not a confirmation when negated;
        # mixed/ambiguous charges remain open.
        if taxes and (re.search(r'\b(?:nicht|zzgl|zusätzlich|exklusive|extra|separat|not|excluded)\b', taxes, re.I)
                      or not re.search(r'\b(?:inklusive|inbegriffen|enthalten|inkl\.)', taxes, re.I)):
            reasons.append('Hotel-Steuern/Gebühren zusätzlich prüfen: ' + taxes[:100])
            incomplete = True
    else:
        reasons.append('Noch keine Hoteloption angegeben.')

    for extra in extras:
        if extra.get('status') == 'Storniert':
            reasons.append(f"{extra['titel']}: storniert; mögliche Stornokosten prüfen.")
            incomplete = True
            continue
        if extra['inklusive']:
            continue
        label = extra['titel']
        if str(extra.get('preis_typ') or '').strip() != 'Gesamtpreis':
            reasons.append(f'{label}: keine eindeutige Gesamtpreisgrundlage.')
            incomplete = True
            continue
        raw = values.get(f"leistung{extra['id']}.preis_wert", '')
        price = _price(raw, extra.get('waehrung'))
        if price is None:
            reasons.append(f'{label}: Preis offen oder nicht eindeutig.')
            incomplete = True
        else:
            parts.append(price)
    currency_set = {unit for _, unit in parts}
    if len(currency_set) > 1:
        reasons.append('Verschiedene Währungen können nicht ohne Umrechnung addiert werden.')
        incomplete = True
    known = (_format_amount(sum((amount for amount, _ in parts), Decimal(0)),
                            next(iter(currency_set)))
             if parts and len(currency_set) == 1 else '')
    if incomplete:
        price_display = f'{known} (zzgl. offener Kosten)' if known else 'Gesamtpreis offen'
    else:
        price_display = known if known else 'Gesamtpreis offen'
    return {
        'nummer': hotel['number'] if hotel else None,
        'hotel': hotel['name'] if hotel else '',
        'hotelpreis': hotel_label,
        'gesamtpreis': price_display,
        'bekannt': known,
        'vollstaendig': bool(known) and not incomplete,
        'hinweis': ' '.join(dict.fromkeys(reasons)),
    }


def reiseoptionen_kalkulation(values):
    """One separate total for every hotel alternative, including shared extras."""
    values = values or {}
    hotels = hotelangebote(values)
    extras = zusatzleistungen(values)
    return [_scenario(values, h, extras) for h in hotels]


def gesamtkalkulation(values):
    """User-facing trip total; multi-hotel scenarios never require selection."""
    values = values or {}
    hotels = hotelangebote(values)
    scenarios = reiseoptionen_kalkulation(values)
    raw_manual = str(values.get('reise.gesamtpreis', '')).strip() if values.get('reise.gesamtpreis') is not None else ''
    manual = _price(raw_manual, values.get('reise.waehrung') or 'EUR')
    if raw_manual:
        if manual:
            return {
                'gesamtpreis': _format_amount(*manual),
                'hinweis': 'Gesamtpreis manuell eingegeben; Umfang, Preis und Verfügbarkeit beim Anbieter prüfen.',
                'vollstaendig': True, 'grundlage': 'Manuelle Angabe', 'teilbetrag': '',
                'szenarien': scenarios if len(hotels) > 1 else [],
            }
        return {
            'gesamtpreis': 'Preisangabe prüfen',
            'hinweis': 'Die manuelle Gesamtpreisangabe ist kein eindeutiger Geldbetrag.',
            'vollstaendig': False, 'grundlage': '', 'teilbetrag': '',
            'szenarien': scenarios if len(hotels) > 1 else [],
        }
    if len(scenarios) > 1:
        selection = str(values.get('reise.gesamt_hotel_nr') or '').strip()
        selected = next((s for s in scenarios if str(s['nummer']) == selection), None) if selection else None
        return {
            'gesamtpreis': (selected['gesamtpreis'] if selected else 'Gesamtpreis je Hoteloption'),
            'hinweis': ('Die angegebenen Preise sind Berechnungen je Alternative; '
                        'offene Zusatzleistungen und ggf. lokale Steuern kommen hinzu.'),
            'vollstaendig': bool(selected and selected['vollstaendig']),
            'grundlage': (f"Hoteloption {selected['nummer']} + Zusatzleistungen" if selected
                         else 'Hotelalternativen einzeln + gemeinsame Zusatzleistungen'),
            'teilbetrag': '', 'szenarien': scenarios,
        }
    if not scenarios:
        s = _scenario(values, None, zusatzleistungen(values))
    else:
        s = scenarios[0]
    return {
        'gesamtpreis': s['gesamtpreis'],
        'hinweis': ((s['hinweis'] if not s['vollstaendig'] else 'Rechnerische Summe der erfassten Leistungen; nicht erfasste Reisekosten können hinzukommen.') +
                    (' Keine Buchungs- oder Preisbestätigung.' if s['bekannt'] else '')).strip(),
        'vollstaendig': s['vollstaendig'],
        'grundlage': (f"Hoteloption {s['nummer']} + Zusatzleistungen" if scenarios else 'Zusatzleistungen'),
        'teilbetrag': '',
        'szenarien': [],
    }


def ausgabevariablen(values):
    result = gesamtkalkulation(values)
    variables = {f'reise.{key}_anzeige': str(value or '')
                 for key, value in result.items() if key not in ('vollstaendig', 'szenarien')}
    variables['reise.optionenpreise_anzeige'] = '\n'.join(
        f"Option {s['nummer']} – {s['hotel']}: {s['gesamtpreis']}"
        for s in result['szenarien'])
    return variables
