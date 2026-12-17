"""Provider-independent, printable travel comparison model.

Only explicit prices are treated as totals/nightly prices; reference or
per-person prices are never silently relabelled. No Qt, DB or web access.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
import re

from core.reiseoptionen import hotel_ids

_PRICE = re.compile(r"(?:EUR|USD|GBP|CHF|€|£|\$)?\s*([0-9]+(?:[., ][0-9]{3})*(?:[.,][0-9]{1,2})?)\s*(EUR|USD|GBP|CHF|€|£|\$)?", re.I)
_CURRENCIES = {'€': 'EUR', '£': 'GBP', '$': 'USD'}


def _date(value):
    value = str(value or '').strip()
    for fmt in ('%Y-%m-%d', '%d.%m.%Y'):
        try:
            return datetime.strptime(value[:10], fmt).date()
        except ValueError:
            continue
    return None


def _display_date(value):
    parsed = _date(value)
    return parsed.strftime('%d.%m.%Y') if parsed else str(value or '').strip()


def _money(value, currency=''):
    """Return display text and numeric value for explicit monetary input."""
    raw = str(value or '').strip()
    if not raw:
        return '', None
    matches = list(_PRICE.finditer(raw))
    if not matches:
        return raw[:65], None
    match = next((m for m in matches if m.group(2) or any(symbol in raw[:m.end()] for symbol in ('€','£','$'))), matches[0])
    number = match.group(1).replace(' ', '')
    if ',' in number and '.' in number:
        if number.rfind(',') > number.rfind('.'):
            number = number.replace('.', '').replace(',', '.')
        else:
            number = number.replace(',', '')
    elif ',' in number:
        groups = number.split(',')
        number = number.replace(',', '') if len(groups[-1]) == 3 else number.replace(',', '.')
    elif '.' in number:
        groups = number.split('.')
        if len(groups) > 2 or len(groups[-1]) == 3:
            number = number.replace('.', '')
    try:
        amount = Decimal(number)
    except InvalidOperation:
        return raw[:65], None
    token = (match.group(2) or '').upper() or next((s for s in ('€','£','$') if s in raw), '')
    token = _CURRENCIES.get(token, token) or str(currency or 'EUR').strip().upper()
    return f'{amount:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.') + f' {token}', amount


def _true(value):
    return value is True or (isinstance(value, str) and value.strip().casefold() in ('ja', 'true', '1', 'yes'))


def hotelangebote(values):
    """List of normalized comparable offers, preserving each source and hotel slot."""
    values = values or {}
    result = []
    global_from = values.get('reise.beginn') or ''
    global_to = values.get('reise.ende') or ''
    for number, ident in enumerate(hotel_ids(values, include_empty=True), 1):
        prefix = f'hotel{ident}.'
        def get(key):
            return values.get(prefix+key, '')
        name = str(get('name') or '').strip()
        link = str(get('link') or '').strip()
        if not (name or link or get('angebot') or get('gesamtpreis') or get('preis_pro_nacht') or get('preis_wert')):
            continue
        arrival = get('anreise') or global_from
        departure = get('abreise') or global_to
        begin, end = _date(arrival), _date(departure)
        days = (end-begin).days if begin and end and end > begin else None
        nights = days if days is not None else None
        if nights is None:
            raw_nights = str(get('naechte') or '').strip()
            if raw_nights.isdecimal() and 0 < int(raw_nights) < 366:
                nights = int(raw_nights)
        currency = str(get('waehrung') or 'EUR').strip().upper()
        nightly, nightly_number = _money(get('preis_pro_nacht'), currency)
        total, total_number = _money(get('gesamtpreis'), currency)
        person_price, _ = _money(get('preis_pro_person'), currency)
        reference_price, _ = _money(get('referenzpreis'), currency)
        compact_price, _ = _money(get('preis_wert'), currency)
        compact_type = str(get('preis_typ') or '').strip()
        basis = compact_type or str(get('preisbasis') or '').strip()
        if compact_price and compact_type:
            if compact_type == 'Gesamtpreis':
                total = compact_price
                total_number = _money(get('preis_wert'), currency)[1]
            elif compact_type == 'Preis pro Nacht':
                nightly = compact_price
                nightly_number = _money(get('preis_wert'), currency)[1]
            elif compact_type == 'Preis pro Person':
                person_price = compact_price
            elif compact_type == 'Referenzpreis':
                reference_price = compact_price
        # A legacy per-person/reference estimate is not a full-stay quote.
        if not total and get('angebot'):
            legacy = str(get('angebot'))
            for line in legacy.splitlines():
                if re.search(r'\b(?:gesamtpreis|gesamt\s*:|total\s*:|preis\s+für\s+\d+\s+nächte)\b', line, re.I):
                    if re.search(r'\b(?:unbestätigt|kein\s+bestätigter\s+gesamtpreis|nicht\s+bestätigt)\b', line, re.I):
                        continue
                    total, total_number = _money(line.split(':', 1)[-1], currency)
                    if total_number is not None:
                        break
        if 'person' in basis.lower() or 'referenz' in basis.lower() or 'indikator' in basis.lower():
            if total and not str(get('gesamtpreis') or '').strip():
                total, total_number = '', None
        badges=[]
        meal = str(get('verpflegung') or '').strip()
        if meal and meal != 'Ohne Verpflegung':
            badges.append(meal)
        for key,label in (
            ('fruehstueck', 'Frühstück'),
            ('halbpension', 'Halbpension'),
            ('vollpension', 'Vollpension'),
            ('all_inclusive', 'All Inclusive'),
            ('kostenlose_stornierung', 'Kostenlos stornierbar'),
            ('umbuchbar', 'Umbuchbar'),
            ('nicht_erstattbar', 'Nicht erstattbar'),
            ('jetzt_zahlen', 'Jetzt zahlen'),
            ('spaeter_zahlen', 'Später zahlen'),
        ):
            if _true(get(key)) and label not in badges:
                badges.append(label)
        # This is explicitly a *calculated* amount, not a supplier-provided rate.
        calculated = ''
        if total_number is not None and nights:
            calculated, _ = _money(str((total_number / nights).quantize(Decimal('0.01'))), currency)
        legacy_quote = ''
        raw_old = str(get('angebot') or '').strip()
        if (not total and not nightly and raw_old and len(raw_old) < 180
                and re.search(r'\d[\d., ]*\s*(?:EUR|USD|CHF|GBP|€|£|\$)', raw_old, re.I)
                and not re.search(r'unbestätigt|nicht bestätigt|kein bestätigter|Referenzpreis|Preisindikator', raw_old, re.I)):
            legacy_quote = raw_old
        result.append({
            'id': ident, 'number': number, 'name': name or f'Hoteloption {number}',
            'anbieter': str(get('anbieter') or '').strip(),
            'adresse': str(get('adresse') or '').strip(),
            'zimmer': str(get('zimmer') or '').strip(),
            'tarif': str(get('tarif') or '').strip(),
            'anreise': _display_date(arrival), 'abreise': _display_date(departure),
            'naechte': nights, 'personen': str(get('personen') or '').strip(),
            'zimmeranzahl': str(get('zimmeranzahl') or '').strip(),
            'nachtpreis': nightly, 'gesamtpreis': total,
            'personenpreis': person_price, 'referenzpreis': reference_price,
            'nachtpreis_berechnet': calculated, 'waehrung': currency,
            'preisbasis': basis, 'preis_status': str(get('preis_status') or 'Unverifiziert').strip(),
            'steuern_gebuehren': str(get('steuern_gebuehren') or '').strip(),
            'verfuegbarkeit': str(get('verfuegbarkeit') or '').strip(),
            'kurzbeschreibung': str(get('kurzbeschreibung') or get('details') or '').strip()[:650],
            'notiz': str(get('vergleich_notiz') or '').strip()[:400],
            'badges': badges, 'foto': get('foto') or '', 'foto_quelle': get('foto_quelle') or '',
            'link': link,
            'import_diagnose': str(get('import_diagnose') or '').strip(),
            'legacy_preisinfo': legacy_quote,
            'eigener_zeitraum': bool(get('anreise') or get('abreise')),
        })
    return result


def kurzzeitraum(offer):
    begin, end = offer['anreise'], offer['abreise']
    dates = f'{begin} – {end}' if begin and end else begin or end or 'Nicht angegeben'
    return f'{dates} ({offer["naechte"]} Nächte)' if offer['naechte'] is not None else dates


def kurzleistungen(offer):
    return ', '.join(offer['badges']) if offer['badges'] else 'Leistungen offen'
