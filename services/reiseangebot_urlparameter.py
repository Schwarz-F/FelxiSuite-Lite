"""Öffentliche Hotelangebotsangaben aus geteilten URLs auslesen.

Nur explizite Linkwerte, keine Livepreis-/Verfügbarkeitsbehauptungen. Anbieter-
Token werden NICHT als API-Zugang verwendet. Keine Provider-Whitelist für Links.
"""
from __future__ import annotations

import base64
import html
import json
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qs, unquote, urlsplit


def bereinigter_link(text: str) -> str:
    """Auch aus E-Mails, Markdown und HTML kopierte Links entstören."""
    if not isinstance(text, str):
        raise ValueError('Bitte einen Angebotslink eingeben.')
    # html.unescape(text) is NOT safe for URLs: '&currency' would become
    # '¤cy' because HTML5 accepts some named entities without a semicolon.
    # Decode only complete, semicolon-terminated entities.
    value = re.sub(r'&(?:amp|quot|apos|lt|gt);|&#(?:x[0-9a-fA-F]+|[0-9]+);',
                   lambda m: html.unescape(m.group()), text, flags=re.I)
    value = value.replace('\\&', '&').replace('\\.', '.').replace('\\:', ':')
    value = value.replace('\u00a0', ' ').strip()
    # Markdown hyperlink: [Hotel](https://...) (URL can be preceded by prose).
    m = re.search(r'https?://[^\s<>"\']+', value, re.IGNORECASE)
    if not m:
        m = re.search(r'www\.[^\s<>"\']+', value, re.IGNORECASE)
    if not m:
        raise ValueError('Kein HTTP(S)-Link gefunden. Bitte den Angebotslink kopieren.')
    url = m.group().rstrip('.,;)>]}*')
    return 'https://' + url if url.lower().startswith('www.') else url


def _value(args, name):
    values = args.get(name, [])
    return str(values[0]).strip()[:400] if values else ''


def _datum(value, fmt='%Y-%m-%d'):
    try:
        # Full ISO date-time values also occur in shared booking-engine URLs.
        # Accept only unambiguous YYYY-MM-DD plus an optional time component.
        if fmt == '%Y-%m-%d':
            value = str(value).strip()
            if re.fullmatch(r'20\d{2}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:?\d{2})?', value):
                value = value[:10]
            parsed = date.fromisoformat(value)
        else:
            parsed = date(int(value[:4]), int(value[4:6]), int(value[6:8]))
        return parsed
    except (ValueError, TypeError, IndexError):
        return None


def _format(d):
    return d.strftime('%d.%m.%Y') if d else ''


def _safe_money(raw):
    """Currency-safe numeric token, including German / US thousands separators."""
    raw = str(raw or '').strip()
    if not re.fullmatch(r'\d{1,8}(?:[.,]\d{3})*(?:[.,]\d{1,2})?', raw):
        return None
    if ',' in raw and '.' in raw:
        if raw.rfind(',') > raw.rfind('.'):
            raw = raw.replace('.', '').replace(',', '.')
        else:
            raw = raw.replace(',', '')
    elif ',' in raw:
        raw = raw.replace(',', '.') if len(raw.rsplit(',', 1)[1]) <= 2 else raw.replace(',', '')
    elif '.' in raw and len(raw.rsplit('.', 1)[1]) == 3:
        raw = raw.replace('.', '')
    try:
        amount = Decimal(raw)
        return f'{amount:.2f}' if amount.is_finite() and 0 <= amount < 100000000 else None
    except InvalidOperation:
        return None


def _slug_name(value):
    name = unquote(value).replace('-', ' ').replace('_', ' ').strip()
    name = re.sub(r'\s+', ' ', name)
    if not name or len(name) > 140:
        return ''
    return name[:1].upper() + name[1:]


def _pt_data(raw):
    if not raw or len(raw) > 4096:
        return {}
    try:
        data = base64.urlsafe_b64decode(raw + '=' * (-len(raw) % 4))
        if len(data) > 4096:
            return {}
        obj = json.loads(data)
        return obj if isinstance(obj, dict) else {}
    except (ValueError, UnicodeError, TypeError):
        return {}


def _belongs_to(host: str, *domains: str) -> bool:
    """Require a full host name or a dot-delimited subdomain, not a suffix spoof."""
    return any(host == domain or host.endswith('.' + domain) for domain in domains)


def _parameter_price(args, param: str, currency: str, label: str, basis: str) -> str:
    """Preserve published URL amounts without guessing their price unit."""
    amount = _safe_money(_value(args, param))
    if not amount:
        return ''
    return f'{label}: {amount} {currency or "(Währung nicht angegeben)"} ({basis})'


def _booking_dates(args, in_key, out_key):
    return _datum(_value(args, in_key)), _datum(_value(args, out_key))


def _hotel_from_path(parts, prefix, suffix=''):
    path = parts.path.lower()
    if prefix not in path:
        return ''
    part = parts.path.split(prefix, 1)[-1]
    if suffix:
        part = part.split(suffix, 1)[0]
    else:
        part = part.split('/', 1)[0]
    return _slug_name(part)


def linkangebot(url: str, reisedaten=None):
    """Aus einem Angebotslink alle **eindeutig** beschriebenen Werte extrahieren.

    Rückgabe ist auch ohne Netz abrufbar. Alle Angaben sind ungeprüfte Linkdaten.
    """
    parts = urlsplit(url)
    host = (parts.hostname or '').lower()
    args = parse_qs(parts.query, keep_blank_values=False)
    details = []
    conditions = []
    name = ''
    price = ''
    start = end = None
    currency = (_value(args, 'currency') or _value(args, 'top_cur') or _value(args, 'trv_curr') or _value(args, 'curr') or _value(args, 'barcurr')).upper()
    if not re.fullmatch(r'[A-Z]{3}', currency):
        currency = ''
    provider = host.removeprefix('www.')
    if _belongs_to(host, 'hotelspecials.de', 'hotelspecials.nl', 'hotelspecials.at', 'hotelspecials.be'):
        provider = 'HotelSpecials'
        slug = parts.path.strip('/').split('/', 1)[0]
        if slug and not slug.startswith(('hotel-', 'search')):
            name = _slug_name(slug).title().replace('Duesseldorf', 'Düsseldorf')
        package = _value(args, 'package') or _value(args, 'si')
        if package.isdigit():
            details.append(f'HotelSpecials-Paket-/Special-ID: {package}')
        if _value(args, 'pc'):
            conditions.append('Anbieterinterne Auswahlkennung vorhanden; keine Preis- oder Datumsangabe.')
        # HotelSpecials package and pc are identifiers, never price amounts.
    elif _belongs_to(host, 'direct-book.com'):
        provider = 'direct-book.com'
        match = re.search(r'^/([^/?]+)/properties/([^/?]+)', parts.path, re.I)
        if match:
            name = _slug_name(match.group(1)).title().replace('Duesseldorf', 'Düsseldorf')
            details.append(f'Direktbuchungs-Objektkennung: {match.group(2)}')
        start, end = _booking_dates(args, 'checkInDate', 'checkOutDate')
        adults = _value(args, 'items[0][adults]')
        children = _value(args, 'items[0][children]')
        infants = _value(args, 'items[0][infants]')
        if adults.isdigit(): conditions.append(f'Erwachsene (Zimmer 1): {adults}')
        if children.isdigit(): conditions.append(f'Kinder (Zimmer 1): {children}')
        if infants.isdigit(): conditions.append(f'Kleinkinder (Zimmer 1): {infants}')
        room_rate = _value(args, 'items[0][rateId]')
        if room_rate.isdigit(): conditions.append(f'Direktbuchungs-Tarif-ID: {room_rate}')
        # ttt, tttb, groupb and tracking codes have undocumented semantics;
        # never interpret any of them as money, occupancy or availability.
    elif _belongs_to(host, 'agoda.com'):
        provider = 'Agoda'
        start, end = _booking_dates(args, 'checkin', 'checkout')
        ident = _value(args, 'selectedproperty')
        if ident.isdigit():
            name = f'Agoda-Hotel (ID {ident})'
            details.append(f'Agoda-Objekt-ID: {ident}')
        for key, label in (('roomid', 'Zimmer-ID'), ('masterroomid', 'Master-Zimmer-ID'),
                           ('parentroomid', 'Eltern-Zimmer-ID')):
            ident = _value(args, key)
            if ident.isdigit(): details.append(f'{label}: {ident}')
        for key, label in (('adults', 'Erwachsene'), ('numberofchildren', 'Kinder'),
                           ('rooms', 'Zimmer')):
            amount = _value(args, key)
            if amount.isdigit(): conditions.append(f'{label}: {amount}')
        parts_price = []
        for key, label, basis in (
            ('totalprice', 'Agoda-URL-Gesamtpreis', 'als Gesamtpreis bezeichnet, Steuer-/Gebührenbehandlung unbestätigt'),
            ('totaltax', 'Agoda-URL-Steuern', 'Einbeziehung im Gesamtpreis unbestätigt'),
            ('totalfee', 'Agoda-URL-Gebühren', 'Einbeziehung im Gesamtpreis unbestätigt'),
            ('trv_total_price', 'Agoda-Metasuche-Preisindikator', 'Bezugsgröße nicht ausgewiesen'),
            ('trv_taxes_fees', 'Agoda-Metasuche-Steuer-/Gebührenindikator', 'Bezugsgröße nicht ausgewiesen')):
            value = _parameter_price(args, key, currency or _value(args, 'mcur'), label, basis)
            if value: parts_price.append(value)
        price = '; '.join(parts_price)
        # 'mpt' is an opaque token and must not be decoded as a price or secret.
    elif _belongs_to(host, 'trip.com'):
        provider = 'Trip.com'
        ident = _value(args, 'hotelId')
        if ident.isdigit():
            name = f'Trip.com-Hotel (ID {ident})'
            details.append(f'Trip.com-Hotel-ID: {ident}')
        city = _value(args, 'cityEnName')
        if city:
            details.append(f'Zielort laut Buchungslink: {city}')
        city_id = _value(args, 'cityId')
        if city_id.isdigit():
            details.append(f'Trip.com-Stadt-ID: {city_id}')
        start, end = _booking_dates(args, 'checkIn', 'checkOut')
        for key, label in (('adult', 'Erwachsene'), ('children', 'Kinder'),
                           ('crn', 'Zimmer')):
            count = _value(args, key)
            if count.isdigit():
                conditions.append(f'{label}: {count}')
        roomkey = _value(args, 'roomkey')
        if roomkey and re.fullmatch(r'[\w-]{1,150}', roomkey):
            conditions.append(f'Trip.com-Zimmerauswahlkennung: {roomkey}')
        # msr is a JSON list of room/rate *identifiers*, never an actual price.
        # Opaque tokens (hoteluniquekey, roomToken) are intentionally ignored.
        msr = _value(args, 'msr')
        if msr and len(msr) <= 4000:
            try:
                selections = json.loads(msr)
                if isinstance(selections, list) and len(selections) <= 12:
                    for index, entry in enumerate(selections, 1):
                        if not isinstance(entry, dict):
                            continue
                        room_id = entry.get('roomId')
                        rate_id = entry.get('rateID') or entry.get('ratePlanId')
                        if isinstance(room_id, int) and 0 < room_id < 10**16:
                            conditions.append(f'Trip.com-Zimmer-ID {index}: {room_id}')
                        if isinstance(rate_id, (str, int)) and re.fullmatch(r'[A-Za-z0-9_-]{1,80}', str(rate_id)):
                            conditions.append(f'Trip.com-Tarifcode {index}: {rate_id}')
            except (ValueError, TypeError):
                conditions.append('Trip.com-Zimmerauswahl liegt nicht in auswertbarer Form vor.')
        # Hotel IDs may differ between Trip.com links and public profile URLs.
        # Never map such IDs to a different property without verifying it.
        # No explicit total price in this link, hence no price inference.
    elif _belongs_to(host, 'hrs.de', 'hrs.com'):
        provider = 'HRS'
        ident = _value(args, 'hn')
        if ident.isdigit():
            name = f'HRS-Hotel (ID {ident})'
            details.append(f'Hotel-ID: {ident}')
        location = _value(args, 'location')
        if location: details.append(f'HRS-Standortkennung: {location}')
        try:
            start = date(int(_value(args, 'startDateYear')), int(_value(args, 'startDateMonth')), int(_value(args, 'startDateDay')))
            end = date(int(_value(args, 'endDateYear')), int(_value(args, 'endDateMonth')), int(_value(args, 'endDateDay')))
        except (ValueError, TypeError):
            pass
        nr = _value(args, 'rooms')
        if nr.isdigit(): conditions.append(f'Zimmer: {nr}')
        adults = [_value(args, f'numberOfAdults[{i}]') for i in range(10)]
        adults = [x for x in adults if x.isdigit()]
        if adults: conditions.append(f'Erwachsene je Zimmer: {", ".join(adults)}')
        room = _value(args, 'type[0]')
        if room:
            roomlabel = {'SINGLEROOM': 'Einzelzimmer', 'DOUBLEROOM': 'Doppelzimmer'}.get(room.upper(), room)
            conditions.append(f'Zimmerkategorie: {roomlabel}')
        amount = _safe_money(_value(args, 'totalpricelist'))
        if amount:
            price = (f'Im HRS-Link angegebener Gesamtpreis: {amount} ' +
                     (currency if currency else '(Währung nicht angegeben)'))
        tariff = _pt_data(_value(args, 'pt'))
        for key, label, mapping in (
            ('tt','Tarifart',{'HOT_DEAL':'Hot Deal'}),
            ('m','Verpflegungscode',{'BREAKFAST':'Frühstück', 'ROOM_ONLY':'Ohne Verpflegung', 'HALF_BOARD':'Halbpension'}),
            ('rc','Zimmer-/Tarifcodes',{}), ('crs','CRS-Code',{})):
            val = tariff.get(key)
            if val and isinstance(val, (str, list)):
                if isinstance(val, list): val = ', '.join(str(x)[:60] for x in val[:12])
                conditions.append(f'{label}: {mapping.get(val, val)}')
        timestamp = tariff.get('ct')
        if isinstance(timestamp, str) and re.fullmatch(r'\d{4}-\d\d-\d\dT[\d:.]+Z', timestamp):
            conditions.append(f'Tarif-Token-Zeitstempel: {timestamp}')
        if isinstance(tariff.get('li'), int):
            conditions.append(f'Tarif-Token-Index: {tariff["li"]}')
    elif _belongs_to(host, 'expedia.de', 'expedia.com', 'hotels.com'):
        provider = 'Expedia / Hotels.com'
        start, end = _datum(_value(args, 'chkin')), _datum(_value(args, 'chkout'))
        match = re.search(r'/([^/?]*?)\.h\d+\.(?:Hotel-Beschreibung|Hotel-Information)', parts.path, re.I)
        if match:
            name = _slug_name(match.group(1).split('Hotels-')[-1])
        rm = _value(args, 'rm1')
        if rm:
            m = re.fullmatch(r'a(\d+)(?:-c\d+.*)?', rm)
            if m: conditions.append(f'Zimmer 1: {m.group(1)} Erwachsene (laut URL)')
            else: conditions.append(f'Belegungskennung: {rm}')
        amount = _safe_money(_value(args, 'top_dp'))
        cur = (_value(args, 'top_cur') or currency).upper()
        if amount and re.fullmatch(r'[A-Z]{3}', cur):
            price = f'Expedia-Linkpreis: {amount} {cur} (Bezugsgröße nicht eindeutig ausgewiesen)'
        room = _value(args, 'selectedRoomType')
        rate = _value(args, 'selectedRatePlan')
        if room: conditions.append(f'Zimmerart-ID: {room}')
        if rate: conditions.append(f'Tarif-ID: {rate}')
        destination = _value(args, 'destination')
        if destination: details.append(f'Zielort: {destination}')
        region = _value(args, 'regionId')
        if region.isdigit(): details.append(f'Suchregion-ID: {region}')
        coords = _value(args, 'latLong')
        if re.fullmatch(r'-?\d+(?:\.\d+)?,-?\d+(?:\.\d+)?', coords):
            details.append(f'Suchgebiet-Koordinaten (nicht Hoteladresse): {coords}')
    elif _belongs_to(host, 'trivago.de', 'trivago.com', 'trivago.at', 'trivago.ch'):
        provider = 'trivago'
        slug = re.search(r'/(?:oar|bng)/(?:hotel-)?([^/?]+)', parts.path, re.I)
        if slug:
            name = _slug_name(slug.group(1))
            if '/bng/' in parts.path.lower():
                name = name.title()
        search = _value(args, 'search')
        m = re.search(r'(?:^|;)dr-(\d{8})-(\d{8})(?:;|$)', search)
        if m:
            start, end = _datum(m.group(1), 'compact'), _datum(m.group(2), 'compact')
        # rc encodes proprietary occupancy: retain it verbatim, do not assume meaning.
        rc = re.search(r'(?:^|;)rc-([\d-]+)(?:;|$)', search)
        if rc: conditions.append(f'Belegungsparameter (trivago): {rc.group(1)}')
        ident = re.search(r'(?:^|;)100-(\d+)(?:;|$)', search)
        if ident: details.append(f'trivago-Hotel-ID: {ident.group(1)}')
        drs = re.search(r'(?:^|;)drs-([\w-]+)(?:;|$)', search)
        if drs: conditions.append(f'trivago-Suchparameter drs: {drs.group(1)} (Bedeutung nicht bestätigt)')
    elif _belongs_to(host, 'super.com'):
        provider = 'Super.com'
        ident = _value(args, 'provider_hotel_id')
        if ident.isdigit():
            name = f'Super.com-Hotel (ID {ident})'
            details.append(f'Super.com-Hotel-ID: {ident}')
        city = _value(args, 'lv_city')
        if city: details.append(f'Ort laut Suchlink: {city}')
        start, end = _booking_dates(args, 'checkin_at', 'checkout_at')
        guests = _value(args, 'num_adults')
        if guests.isdigit(): conditions.append(f'Erwachsene: {guests}')
        children = _value(args, 'children')
        if children and len(children) < 200:
            try:
                values = json.loads(children)
                if isinstance(values, list) and len(values) <= 20:
                    conditions.append(f'Kinder im Link: {len(values)} (Altersangaben beim Anbieter prüfen)')
            except ValueError:
                conditions.append('Kinder-Belegungsparameter vorhanden (nicht auswertbar)')
        price_bits = []
        for key, label, unit in (
            ('price', 'Basispreis im Super.com-Link', 'Bezugsgröße nicht angegeben'),
            ('total_price', 'Gesamtpreis im Super.com-Link', 'als Gesamtpreis bezeichnet; Buchbarkeit nicht geprüft'),
            ('surcharge', 'Zuschlag im Super.com-Link', 'Zuschlagsart und Einbeziehung im Gesamtpreis nicht bestätigt')):
            part = _parameter_price(args, key, currency, label, unit)
            if part: price_bits.append(part)
        price = '; '.join(price_bits)
        model = _value(args, 'rate_model')
        if model: conditions.append(f'Super.com-Tarifmodell-Code: {model}')
        hotel_provider = _value(args, 'provider')
        if hotel_provider: conditions.append(f'Super.com-Anbietercode: {hotel_provider}')
    elif _belongs_to(host, 'holidaycheck.de', 'holidaycheck.com'):
        provider = 'HolidayCheck'
        match = re.search(r'/ho/angebote-([^/?]+)/', parts.path, re.I)
        if match: name = _slug_name(match.group(1)).title()
        match = re.search(r'/ho/angebote-[^/]+/([a-f\d-]{36})', parts.path, re.I)
        if match: details.append('HolidayCheck-Hotel-ID: ' + match.group(1))
        raw = _value(args, '_offer')
        # HolidayCheck passes a small comma-separated, colon-separated fieldset.
        # Do not decode provider tokens or translate unidentified tariff codes.
        offer_params = {}
        for segment in raw.split(',')[:35]:
            if ':' in segment:
                key, val = segment.split(':', 1)
                if re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,50}', key):
                    offer_params[key] = val[:120]
        start = _datum(offer_params.get('departureDate', ''))
        end = _datum(offer_params.get('returnDate', ''))
        board = offer_params.get('boardType', '')
        if board: conditions.append(f'HolidayCheck-Verpflegungs-/Tarifcode: {board} (Bedeutung nicht bestätigt)')
        rooms = offer_params.get('rooms', '')
        if rooms: conditions.append(f'HolidayCheck-Zimmerparameter: {rooms} (anbieterintern)')
        price = _parameter_price(args, 'trv_dp', currency, 'Preisindikator im HolidayCheck-Link',
                                 'Bezugsgröße nicht ausgewiesen; kein bestätigter Gesamtpreis')
    elif _belongs_to(host, 'tui.com', 'tui.at'):
        provider = 'TUI'
        match = re.search(r'/hotel/suchen/angebote/([^/]+)/([0-9]+)/offer/', parts.path, re.I)
        if match:
            name = _slug_name(match.group(1)).title()
            details.append(f'TUI-Hotel-ID: {match.group(2)}')
        start, end = _booking_dates(args, 'startDate', 'endDate')
        traveller = _value(args, 'travellers')
        if traveller.isdigit(): conditions.append(f'Reisende laut Link: {traveller}')
        board = _value(args, 'boardCode')
        if board: conditions.append(f'TUI-Verpflegungscode: {board} (Bedeutung nicht bestätigt)')
        room = _value(args, 'supplierRoomId')
        if room: conditions.append(f'TUI-Zimmer-/Tarifcode: {room}')
        operator = _value(args, 'techOperators')
        if operator: conditions.append(f'TUI-Veranstaltercode: {operator}')
        duration = _value(args, 'duration')
        if duration.isdigit() and start and end and 0 < (end-start).days <= 365:
            if int(duration) != (end-start).days:
                conditions.append('Achtung: Die Dauer im TUI-Link weicht von den Datumsangaben ab.')
        price = _parameter_price(args, 'ref_price', currency, 'Referenzpreis im TUI-Link',
                                 'Bezugsgröße nicht ausgewiesen; kein bestätigter Gesamtpreis')
        # Printed TUI offers may label ref_price as "pro Person". Do not
        # silently assert this is always the provider's unit, but make a
        # useful, explicitly conditional calculation available for review.
        reference = _safe_money(_value(args, 'ref_price'))
        if reference and traveller.isdigit() and 1 < int(traveller) <= 20:
            guess = Decimal(reference) * int(traveller)
            price += (f'; nur falls Referenzpreis pro Person: rechnerisch '
                      f'{guess:.2f} {currency} für {traveller} Personen '
                      '(keine bestätigte Preisbasis; mit PDF-Angebot abgleichen)')
        if _value(args, 'showTotalPrice') == '1':
            conditions.append('TUI-Darstellungsparameter: Gesamtpreis anzeigen (keine Preisbestätigung)')
    elif host == 'all.accor.com' or host.endswith('.all.accor.com'):
        provider = 'Accor'
        hotel = re.search(r'/booking/(?:[a-z]{2}/)?accor/hotel/([A-Za-z0-9]+)(?:/|$)', parts.path, re.I)
        if not hotel:
            hotel = re.search(r'/hotel/([A-Za-z0-9]+)(?:/|$)', parts.path, re.I)
        if hotel:
            ident = hotel.group(1)
            name = f'Accor-Hotel (ID {ident})'
            details.append(f'Accor-Hotel-ID: {ident}')
        start = _datum(_value(args, 'dateIn'))
        end = _datum(_value(args, 'dateOut'))
        destination = _value(args, 'destination')
        if destination:
            details.append(f'Reiseziel laut Link: {_slug_name(destination)}')
        composition = _value(args, 'compositions')
        if composition:
            # Accor uses proprietary occupancy encoding; do not assume that
            # "2" means two rooms or an independently validated guest count.
            conditions.append(f'Belegungsparameter (Accor): {composition}')
        accessibility = _value(args, 'accessibleRoom').lower()
        if accessibility in ('true', 'false'):
            conditions.append('Barrierefreies Zimmer angefragt: ' +
                              ('Ja' if accessibility == 'true' else 'Nein'))
        nights = _value(args, 'nights')
        if nights.isdigit() and start and end and 0 < (end - start).days <= 365:
            if int(nights) != (end - start).days:
                conditions.append('Achtung: Die Nächteangabe im Link weicht vom An-/Abreisedatum ab.')
        # A booking deep link is NOT a rate quote; prices are not present here.
    elif _belongs_to(host, 'marriott.com'):
        provider = 'Marriott'
        match = re.search(r'/hotels/([\w-]+)/overview', parts.path, re.I)
        if match:
            slug = match.group(1)
            name = _slug_name(slug.split('-', 1)[-1])
            details.append(f'Marriott-Hotelcode: {slug.split("-",1)[0]}')
    # Provider-neutral fallback for public booking links from unknown engines.
    # Only parse explicitly named, semantically unambiguous fields; tracking,
    # discounts, per-person indicators and opaque IDs are never prices.
    arg_lower = {str(key).casefold(): values for key, values in args.items()}
    def generic_value(*keys):
        for key in keys:
            values = arg_lower.get(key.casefold()) or []
            if values:
                value = str(values[0]).strip()[:160]
                if value: return value
        return ''

    if not (start and end):
        for first, last in (
            ('checkin', 'checkout'), ('check_in', 'check_out'),
            ('checkindate', 'checkoutdate'), ('arrivaldate', 'departuredate'),
            ('arrival', 'departure'), ('arrival_date', 'departure_date'),
            ('datein', 'dateout'), ('date_in', 'date_out'),
            ('startdate', 'enddate'), ('start_date', 'end_date'),
            ('fromdate', 'todate'), ('datefrom', 'dateto'),
        ):
            proposed_start = _datum(generic_value(first))
            proposed_end = _datum(generic_value(last))
            if proposed_start and proposed_end and 0 < (proposed_end - proposed_start).days <= 365:
                start, end = proposed_start, proposed_end
                break
    if not price:
        price_raw = generic_value('totalprice', 'total_price', 'grandtotal',
                                  'grand_total', 'bookingtotal', 'booking_total',
                                  'totalamount', 'total_amount', 'amount_total',
                                  'totalstayprice', 'totalpriceincltax')
        clean_total = _safe_money(price_raw)
        iso = currency or generic_value('pricecurrency', 'currencycode', 'curr').upper()
        if clean_total and re.fullmatch(r'[A-Z]{3}', iso):
            price = (f'Explizit als Gesamtpreis benannter URL-Parameter: {clean_total} {iso}; '
                     'Steuern, Bezugszeitraum und Gültigkeit beim Anbieter prüfen')
    if not name:
        # Only an explicitly named hotel field, not generic page/title text.
        hotel_name = generic_value('hotel_name', 'hotelname', 'property_name', 'propertyname')
        if (3 <= len(hotel_name) <= 120 and not re.search(r'\d{4,}|https?://|[<>]', hotel_name, re.I)):
            name = hotel_name
    if not any('Erwachsene:' in line for line in conditions):
        adults = generic_value('adults', 'adultcount', 'numberofadults')
        if adults.isdigit() and 0 < int(adults) <= 40:
            conditions.append(f'Erwachsene laut URL: {adults}')
    if not any('Zimmer:' in line for line in conditions):
        rooms = generic_value('rooms', 'roomcount', 'room_count', 'numberofrooms')
        if rooms.isdigit() and 0 < int(rooms) <= 30:
            conditions.append(f'Zimmer laut URL: {rooms}')

    if start and end:
        if start < end and (end-start).days <= 365:
            conditions.insert(0, f'Anreise: {_format(start)}; Abreise: {_format(end)}; {(end-start).days} Nacht/Nächte')
        else:
            start = end = None
    if price:
        price += '. Unverifizierter URL-Wert, keine bestätigte Live-Verfügbarkeit oder verbindliche Buchung.'
    supplied = reisedaten or {}
    if start and end and supplied.get('reise.beginn') and supplied.get('reise.ende'):
        if (supplied['reise.beginn'] not in (_format(start), start.isoformat()) or
                supplied['reise.ende'] not in (_format(end), end.isoformat())):
            conditions.append('Achtung: Die Reisedaten im Link weichen vom eingestellten Reisezeitraum ab.')
    return {
        'name': name,
        'details': '\n'.join(details),
        'angebot': price,
        'bedingungen': '\n'.join(conditions),
        'anbieter': provider,
        'reisezeitraum': {'reise.beginn': _format(start), 'reise.ende': _format(end)} if start and end else {},
    }
