"""Provider-independent, printable travel comparison model.

Only explicit prices are treated as totals/nightly prices; reference or
per-person prices are never silently relabelled. No Qt, DB or web access.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
import re

from integrations.reportlab_designer.vendor.word_bindings import druckbare_hotel_ids

_PRICE = re.compile(
    r"(?P<before>[A-Z]{3}|€|£|\$)?\s*"
    r"(?P<number>(?:[0-9]{1,3}(?:\.[0-9]{3})+(?:,[0-9]{1,2})?"
    r"|[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]{1,2})?"
    r"|[0-9]{1,3}(?: [0-9]{3})+(?:[.,][0-9]{1,2})?"
    r"|[0-9]+(?:[.,][0-9]{1,2})?))"
    r"\s*(?P<after>[A-Z]{3}|€|£|\$)?", re.I)
_CURRENCIES = {'€': 'EUR', '£': 'GBP', '$': 'USD'}


def _date(value):
    value = str(value or '').strip()
    for fmt in ('%Y-%m-%d', '%d.%m.%Y'):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def _display_date(value):
    parsed = _date(value)
    return parsed.strftime('%d.%m.%Y') if parsed else str(value or '').strip()


def _hotel_nights(arrival, departure, manual):
    """A complete invalid or zero-length date range cannot use stale nights."""
    begin, end = _date(arrival), _date(departure)
    if arrival and not begin or departure and not end:
        return None, None
    if begin and end:
        days = (end - begin).days
        return (days, days) if 0 < days < 366 else (None, None)
    raw = str(manual if manual is not None else '').strip()
    return None, int(raw) if re.fullmatch(r'[0-9]{1,3}', raw) and 0 < int(raw) < 366 else None


def _parse_money(value, currency=''):
    """Only a complete nonnegative money amount may supply arithmetic."""
    raw = str(value if value is not None else '').strip().replace('\u00a0', ' ').replace('\u202f', ' ')
    match = _PRICE.fullmatch(raw)
    if not match:
        return None
    before = _CURRENCIES.get(match['before'], (match['before'] or '').upper())
    after = _CURRENCIES.get(match['after'], (match['after'] or '').upper())
    if before and after and before != after:
        return None
    unit = before or after or str(currency or 'EUR').strip().upper()
    number = match['number'].replace(' ', '')
    if ',' in number and '.' in number:
        if number.rfind(',') > number.rfind('.'):
            number = number.replace('.', '').replace(',', '.')
        else:
            number = number.replace(',', '')
    elif ',' in number:
        number = number.replace(',', '') if len(number.split(',')[-1]) == 3 else number.replace(',', '.')
    elif '.' in number and len(number.split('.')[-1]) == 3:
        number = number.replace('.', '')
    try:
        # Keep arithmetic inside the useful numeric range of this form.
        amount = Decimal(number)
        if amount > Decimal('999999999999.99'):
            return None
    except InvalidOperation:
        return None
    return amount, unit


def _format_money(amount, currency):
    return f'{amount:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.') + f' {currency}'


def _money(value, currency=''):
    """Preserve ambiguous source text instead of inventing a numeric amount."""
    parsed = _parse_money(value, currency)
    if parsed is None:
        return str(value if value is not None else '').strip()[:65], None
    amount, unit = parsed
    return _format_money(amount, unit), amount


def _true(value):
    return value is True or (isinstance(value, str) and value.strip().casefold() in ('ja', 'true', '1', 'yes'))


def hotelangebote(values):
    """List of normalized comparable offers, preserving each source and hotel slot."""
    values = values or {}
    result = []
    global_from = values.get('reise.beginn') or ''
    global_to = values.get('reise.ende') or ''
    for number, ident in enumerate(druckbare_hotel_ids(values), 1):
        prefix = f'hotel{ident}.'
        def get(key):
            return values.get(prefix+key, '')
        name = str(get('name') or '').strip()
        link = str(get('link') or '').strip()
        arrival = get('anreise') or global_from
        departure = get('abreise') or global_to
        _, nights = _hotel_nights(arrival, departure, get('naechte'))
        currency = str(get('waehrung') or 'EUR').strip().upper()
        nightly, nightly_number = _money(get('preis_pro_nacht'), currency)
        total, total_number = _money(get('gesamtpreis'), currency)
        person_price, _ = _money(get('preis_pro_person'), currency)
        reference_price, _ = _money(get('referenzpreis'), currency)
        compact_price, _ = _money(get('preis_wert'), currency)
        compact_type = str(get('preis_typ') or '').strip()
        basis = compact_type or str(get('preisbasis') or '').strip()
        if compact_price and compact_type:
            # The compact price is the currently selected basis. Old imported
            # price fields may remain stored, but must not supersede it.
            total = nightly = person_price = reference_price = ''
            total_number = nightly_number = None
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
        if not total and not compact_price and get('angebot'):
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
        if _true(get('empfehlung')):
            badges.append('Empfehlung')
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
            parsed_total = _parse_money(total, currency)
            if parsed_total is not None:
                calculated = _format_money(total_number / nights, parsed_total[1])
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
            'stornierbar_bis': _display_date(get('stornierbar_bis')) if _date(get('stornierbar_bis')) else '',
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
