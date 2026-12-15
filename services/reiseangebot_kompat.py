"""Anbieterunabhängige Auswertung öffentlicher Reiseangebotsseiten.

Keine Partner-APIs, kein Login, kein CAPTCHA-Bypass, keine erfundenen Preise.
Alle Werte sind unverbindliche Metadaten-Schnappschüsse und bleiben editierbar.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from urllib.parse import urlsplit
from services.reiseangebot_urlparameter import bereinigter_link
import json
import re


SHARE_URL = re.compile(r'(?:https?://|www\.)[^\s<>"\']+', re.IGNORECASE)
PRICE_CURRENCIES = {'€': 'EUR', '$': 'USD', '£': 'GBP', 'CHF': 'CHF', 'EUR': 'EUR', 'USD': 'USD', 'GBP': 'GBP'}
LODGING_TYPES = {'Hotel', 'LodgingBusiness', 'Resort', 'Motel', 'Hostel', 'BedAndBreakfast',
                 'VacationRental', 'Accommodation', 'Apartment', 'Campground', 'House',
                 'Suite', 'Room', 'HotelRoom', 'SingleFamilyResidence'}
OFFER_TYPES = {'Offer', 'AggregateOffer'}


def link_aus_eingabe(text):
    """Accept shared URLs including HTML entities and Markdown paste variants."""
    return bereinigter_link(text)


def _types(obj):
    raw = obj.get('@type') or obj.get('type') or []
    if not isinstance(raw, list):
        raw = [raw]
    return {str(t).rstrip('/').split('/')[-1].split(':')[-1] for t in raw if t}


def _nodes(blocks):
    for block in blocks[:40]:
        if len(block) > 750_000:
            continue
        try:
            data = json.loads(block)
        except (ValueError, RecursionError, TypeError):
            continue
        stack = [data]
        visited = 0
        while stack and visited < 850:
            value = stack.pop()
            visited += 1
            if isinstance(value, list):
                stack.extend(value[:100]); continue
            if isinstance(value, dict):
                yield value
                stack.extend(v for v in value.values() if isinstance(v, (dict, list)))


def _string(value):
    if isinstance(value, str):
        return re.sub(r'\s+', ' ', value).strip()[:2000]
    if isinstance(value, dict):
        return _string(value.get('name') or value.get('text') or value.get('value') or '')
    return ''


def _image(value):
    if isinstance(value, str):
        return value.strip()[:4000]
    if isinstance(value, list):
        return next((link for item in value if (link := _image(item))), '')
    if isinstance(value, dict):
        return _image(value.get('url') or value.get('contentUrl') or value.get('thumbnailUrl'))
    return ''


def _price(raw):
    if isinstance(raw, bool) or not isinstance(raw, (str, int, float, Decimal)):
        return None
    if isinstance(raw, str):
        raw = raw.strip().replace('\u00a0', '').replace(' ', '')
        # Decimal and German prices; never parse arbitrary text as an amount.
        if not re.fullmatch(r'\d[\d,.]*', raw):
            return None
        if ',' in raw and '.' in raw:
            raw = raw.replace('.', '').replace(',', '.') if raw.rfind(',') > raw.rfind('.') else raw.replace(',', '')
        elif ',' in raw:
            raw = raw.replace(',', '.')
    try:
        val = Decimal(str(raw))
        if val.is_finite() and val >= 0 and val < 100_000_000:
            return val
    except InvalidOperation:
        pass
    return None


def _money(obj, fallback_currency=None):
    if not isinstance(obj, dict):
        return None
    currency = obj.get('priceCurrency') or obj.get('currency') or fallback_currency
    if not isinstance(currency, str):
        return None
    currency = PRICE_CURRENCIES.get(currency.strip().upper(), currency.strip().upper())
    if not re.fullmatch(r'[A-Z]{3}', currency):
        return None
    val = _price(obj.get('price'))
    if val is None:
        return None
    return val, currency


def _format_price(value):
    return f'{value:.2f}'


def _night_count(travel_dates):
    if not isinstance(travel_dates, dict):
        return None
    def parse(value):
        for fmt in ('%d.%m.%Y', '%Y-%m-%d'):
            try:
                return datetime.strptime(str(value), fmt).date()
            except (ValueError, TypeError):
                continue
        return None
    start, end = parse(travel_dates.get('reise.beginn')), parse(travel_dates.get('reise.ende'))
    if start and end and 0 < (end - start).days <= 365:
        return (end - start).days
    return None


def _period(obj):
    return str(obj.get('unitText') or obj.get('unitCode') or '').strip().lower()[:60]


def _is_nightly(text):
    return text in ('night', 'nights', 'nacht', 'nächte', 'per night', 'pro nacht', 'overnight', 'ni')


def _rate_from_offer(offer):
    """Return explicit price and unit; never infer the unit from trip dates."""
    currency = offer.get('priceCurrency')
    # Prefer parent Offer.price, since a nested priceSpecification can describe taxes.
    direct = _money(offer)
    specs = offer.get('priceSpecification')
    if isinstance(specs, dict): specs = [specs]
    if not isinstance(specs, list): specs = []
    specs = [s for s in specs if isinstance(s, dict)]
    if direct:
        period = _period(offer) or next((_period(s) for s in specs if _period(s)), '')
        return (*direct, period)
    for spec in specs:
        price = _money(spec, currency)
        if price:
            return (*price, _period(spec) or _period(offer))
    return None


def tarifvarianten_aus_metadaten(nodes, travel_dates=None):
    """Distinct *priced* public schema.org offers for explicit user selection.

    Generic hotel/room categories, AggregateOffer ranges and unpriced cards are
    not selectable tariffs. A quoted price is never treated as bookable live.
    """
    items = []
    seen = set()
    for node in nodes:
        if 'Offer' not in _types(node):
            continue
        rated = _rate_from_offer(node)
        if not rated:
            continue
        amount, currency, period = rated
        room = node.get('itemOffered')
        room_name = _string(room) if isinstance(room, str) else ''
        if isinstance(room, dict):
            room_name = _string(room.get('name') or room.get('description'))
        rate_name = (_string(node.get('name')) or _string(node.get('category'))
                     or _string(node.get('description'))[:80])
        if not rate_name:
            rate_name = f'Tarif {len(items) + 1}'
        lines = []
        description = _string(node.get('description'))
        if description and description != rate_name:
            lines.append(description[:320])
        for key, label in (('availability', 'Verfügbarkeit laut Seitenangabe'),
                           ('priceValidUntil', 'Preis gültig bis'),
                           ('validThrough', 'Gültig bis'),
                           ('validFrom', 'Gültig ab'),
                           ('category', 'Tarifkategorie')):
            value = node.get(key)
            if isinstance(value, str) and value.strip():
                if key == 'availability':
                    value = value.rstrip('/').rsplit('/', 1)[-1]
                line = f'{label}: {value[:180]}'
                if line not in lines: lines.append(line)
        for key, label in (('mealPlan', 'Verpflegung'),
                           ('cancellationPolicy', 'Stornierungsbedingungen')):
            value = node.get(key)
            if isinstance(value, (str, dict)):
                line = _string(value)
                if line:
                    lines.append(f'{label}: {line[:240]}')
        basis = 'je Nacht und angegebener Einheit' if _is_nightly(period) else (f'Bezugsgröße: {period}' if period else 'Bezugsgröße nicht angegeben')
        preis = f'{_format_price(amount)} {currency}'
        text = f'Webseitenangabe (ausgewählter Tarif: {rate_name}): {preis} ({basis}).'
        nights = _night_count(travel_dates)
        if _is_nightly(period) and nights:
            text += (f' Unverbindliche Hochrechnung: {nights} Nächte × {preis} = '
                     f'{_format_price(amount * nights)} {currency} je Einheit, ohne Zusatzkosten.')
        text += ' Keine bestätigte Live-Verfügbarkeit; Endpreis und Leistungen beim Anbieter prüfen.'
        source_url = node.get('url')
        if not isinstance(source_url, str) or not source_url.startswith(('https://', 'http://')):
            source_url = ''
        # Do not merge different room types, rate names, periods or conditions.
        key = (rate_name, room_name, amount, currency, period, tuple(lines), source_url)
        if key in seen:
            continue
        seen.add(key)
        items.append({'name': rate_name[:150], 'zimmer': room_name[:150],
                      'preis': preis, 'bezug': basis[:120],
                      'bedingungen': '\n'.join(lines)[:1300],
                      'angebot': text, 'url': source_url})
        if len(items) >= 40:
            break
    return items


def _offer_text(nodes, meta, micro, travel_dates):
    prices = []
    ranges = []
    for node in nodes:
        typ = _types(node)
        if 'AggregateOffer' in typ:
            currency = node.get('priceCurrency')
            low, high = _price(node.get('lowPrice')), _price(node.get('highPrice'))
            if low is not None and high is not None and isinstance(currency, str) and re.fullmatch(r'[A-Z]{3}', currency.upper()):
                ranges.append((low, high, currency.upper()))
            continue
        if 'Offer' in typ:
            found = _rate_from_offer(node)
            if found:
                prices.append(found)
    if prices:
        amount, currency, period = prices[0]
        # No mixing nightly, total, per-person and unknown price basis.
        comparable = {(val, curr, unit) for val, curr, unit in prices if curr == currency and unit == period}
        if len(comparable) > 1:
            low, high = min(x[0] for x in comparable), max(x[0] for x in comparable)
            text = f'Öffentlich ausgewiesene Preise: {_format_price(low)}–{_format_price(high)} {currency}'
            text += f' ({len(comparable)} Varianten, gleiche Bezugsgröße)'
        else:
            text = f'Webseitenangabe: {_format_price(amount)} {currency}'
        if _is_nightly(period):
            text += ' je Nacht und angegebener Einheit'
            nights = _night_count(travel_dates)
            if nights and len(comparable) == 1:
                text += (f'. Unverbindliche Hochrechnung: {nights} Nächte × '
                         f'{_format_price(amount)} {currency} = {_format_price(amount*nights)} {currency}'
                         ' je Einheit, ohne mögliche Zusatzkosten')
        elif period:
            text += f' (Bezugsgröße: {period})'
        text += '. Keine bestätigte Live-Verfügbarkeit; Preis, Zeitraum und Leistungen beim Anbieter prüfen.'
        return text
    if ranges:
        low, high, currency = ranges[0]
        return (f'Öffentlich ausgewiesene Preisspanne: {_format_price(low)}–{_format_price(high)} {currency}. '
                'Keine bestätigte Live-Verfügbarkeit; Bezugszeitraum, Leistungen und Endpreis prüfen.')
    for source in (meta, micro):
        for prefix in ('product:price:', 'og:price:', 'product:price:', 'itemprop:'):
            candidate = _money({'price': source.get(prefix+'amount') or source.get(prefix+'price'),
                                'priceCurrency': source.get(prefix+'currency') or source.get(prefix+'pricecurrency')})
            if candidate:
                amount, currency = candidate
                return (f'Webseitenangabe: {_format_price(amount)} {currency}. '
                        'Bezugszeitraum und Verfügbarkeit laut Anbieter prüfen.')
    return ('Kein öffentlich ausgewiesener strukturierter Preis verfügbar. '
            'Angebot beim Anbieter für die gewünschten Reisedaten prüfen.')


class AngebotsHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta = {}
        self.micro = {}
        self.title = []
        self.headline = []
        self.visible_text = []
        self._hidden_depth = 0
        self._script_depth = 0
        self.json_blocks = []
        self._script = None
        self._active_title = False
        self._active_h1 = False
        self._micro_tag = None
        self._micro_prop = None
        self._micro_buffer = None
        self.canonical = ''

    def handle_starttag(self, tag, attrs):
        tag = tag.lower(); a = {k.lower(): v for k, v in attrs if k}
        if tag == 'script': self._script_depth += 1
        if tag in ('style', 'noscript') or (tag == 'script' and not (a.get('type') or '').lower().startswith('application/ld+json')):
            self._hidden_depth += 1
        if tag == 'title': self._active_title = True
        if tag == 'h1' and not self.headline: self._active_h1 = True
        if tag == 'script' and (a.get('type') or '').lower().startswith('application/ld+json'):
            self._script = []
        if tag == 'meta':
            key = (a.get('property') or a.get('name') or '').lower().strip()
            if key and a.get('content') and len(a.get('content')) < 10_000:
                self.meta[key] = a['content'].strip()
        if tag == 'link' and 'canonical' in (a.get('rel') or '').lower() and a.get('href'):
            self.canonical = a['href']
        prop = (a.get('itemprop') or '').lower().strip()
        if prop in ('name', 'description', 'price', 'pricecurrency', 'image', 'lowprice', 'highprice'):
            val = a.get('content') or a.get('href') or a.get('src')
            if val:
                self.micro['itemprop:'+prop] = val[:4000]
            elif tag not in ('meta', 'img', 'link'):
                self._micro_tag = tag; self._micro_prop = prop; self._micro_buffer = []

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == 'script' and self._script_depth: self._script_depth -= 1
        if tag in ('style', 'noscript', 'script') and self._hidden_depth:
            self._hidden_depth -= 1
        if tag == 'title': self._active_title = False
        if tag == 'h1': self._active_h1 = False
        if tag == 'script' and self._script is not None:
            block = ''.join(self._script)
            if len(block) <= 750_000 and len(self.json_blocks) < 40:
                self.json_blocks.append(block)
            self._script = None
        if tag == self._micro_tag:
            self.micro['itemprop:'+self._micro_prop] = ' '.join(self._micro_buffer or []).strip()[:4000]
            self._micro_tag = self._micro_prop = self._micro_buffer = None

    def handle_data(self, data):
        if self._active_title: self.title.append(data[:1000])
        if self._active_h1: self.headline.append(data[:1000])
        if not self._hidden_depth and not self._script_depth and not self._active_title and len(self.visible_text) < 2500:
            piece = data.strip()
            if piece and len(piece) <= 400:
                self.visible_text.append(piece)
        if self._script is not None and sum(map(len, self._script)) < 750_000:
            self._script.append(data)
        if self._micro_buffer is not None and len(self._micro_buffer) < 10:
            self._micro_buffer.append(data[:1000])


def _visible_price(text):
    """A conservative fallback for clearly labelled, visible public rate text.

    No hidden JavaScript state, no inferred availability, no unlabelled amounts.
    """
    # Rendering adds spacing between HTML nodes. Keep context bounded.
    body = re.sub(r'\s+', ' ', ' '.join(text))[:30_000]
    pattern = re.compile(
        r'(?P<label>\b(?:preis|price|ab|from|gesamtpreis|total|pro nacht|per night|nachtpreis)\b)'
        r'[^€$£\d]{0,45}'
        r'(?:(?P<front>EUR|USD|GBP|CHF|€|\$|£)\s*)?'
        r'(?P<number>\d{1,6}(?:[.,]\d{1,3}){0,2})'
        r'\s*(?P<back>EUR|USD|GBP|CHF|€|\$|£)?', re.I,
    )
    for match in pattern.finditer(body):
        currency = match.group('front') or match.group('back')
        if not currency:
            continue
        iso = PRICE_CURRENCIES.get(currency.upper(), currency.upper())
        amount = _price(match.group('number'))
        if amount is None:
            continue
        context = body[match.start():min(match.end()+35,len(body))].lower()
        period = 'je Nacht' if re.search(r'\b(?:pro nacht|je nacht|per night|/nacht)\b', context) else 'laut Seitentext'
        lower = 'ab ' if match.group('label').lower() in ('ab', 'from') else ''
        return (f'Im sichtbaren Seitentext: {lower}{_format_price(amount)} {iso} ({period}). '
                'Nicht als aktueller Buchungspreis bestätigt; Konditionen, Zeitraum und Endpreis überprüfen.')
    return ''


def _hotel_info(nodes):
    # Favor direct Hotel metadata over HotelRoom/Offer/item/product objects.
    for node in nodes:
        typ = _types(node)
        if typ & (LODGING_TYPES - {'Room', 'HotelRoom'}):
            name = _string(node.get('name'))
            desc = _string(node.get('description'))
            image = _image(node.get('image') or node.get('photo') or node.get('primaryImageOfPage'))
            addr = node.get('address')
            if isinstance(addr, dict):
                street = _string(addr.get('streetAddress'))
                city = _string(addr.get('addressLocality'))
                region = _string(addr.get('addressRegion'))
                country = _string(addr.get('addressCountry'))
                location = ', '.join(t for t in (street, city, region, country) if t)
                if location and location not in desc:
                    desc = (desc + '\nAdresse: ' + location).strip()
            extra = []
            for field, label in (('telephone', 'Telefon'), ('checkinTime', 'Check-in'),
                                 ('checkoutTime', 'Check-out'), ('petsAllowed', 'Haustiere')):
                value = node.get(field)
                if isinstance(value, bool):
                    value = 'erlaubt' if value else 'nicht erlaubt'
                if isinstance(value, (str, int)) and str(value).strip():
                    extra.append(f'{label}: {str(value).strip()[:200]}')
            stars = node.get('starRating')
            if isinstance(stars, dict): stars = stars.get('ratingValue')
            if stars and str(stars).strip():
                extra.append(f'Hotelklassifikation (Seitenangabe): {str(stars)[:12]}')
            amenities = node.get('amenityFeature') or []
            if isinstance(amenities, dict): amenities = [amenities]
            known = []
            if isinstance(amenities, list):
                for amenity in amenities[:30]:
                    if not isinstance(amenity, dict) or amenity.get('value') is False:
                        continue
                    label = _string(amenity.get('name'))
                    if label and label not in known: known.append(label[:80])
            if known: extra.append('Ausstattung: ' + ', '.join(known))
            if extra:
                desc = (desc + '\n' if desc else '') + '\n'.join(extra)
            return {'name': name, 'details': desc[:3000], 'image': image}
    return {}


def _blocked_page(name, description):
    text = (name + ' ' + description).lower()
    return any(x in text for x in ('just a moment...', 'checking your browser', 'access denied',
                                   'captcha verification', 'enable javascript and cookies',
                                   'unusual traffic', 'zugriff verweigert', 'please verify you are human'))


def _offer_conditions(nodes):
    """Extract only explicitly published provider conditions, no hidden JS state."""
    lines = []
    for node in nodes:
        if not (_types(node) & OFFER_TYPES): continue
        for field, label in (('availability', 'Verfügbarkeitshinweis'),
                             ('priceValidUntil', 'Preis gültig bis'),
                             ('validFrom', 'Angebot gültig ab'),
                             ('validThrough', 'Angebot gültig bis'),
                             ('category', 'Tarifkategorie')):
            value = node.get(field)
            if isinstance(value, str) and 0 < len(value) <= 200:
                if field == 'availability': value = value.rsplit('/', 1)[-1]
                entry = f'{label}: {value}'
                if entry not in lines: lines.append(entry)
        desc = _string(node.get('description'))
        if desc:
            entry = 'Tarifbeschreibung: ' + desc[:260]
            if entry not in lines: lines.append(entry)
        if len(lines) >= 20: break
    return '\n'.join(lines)[:1800]


def angebot_aus_html(html, final_url, travel_dates=None):
    """Return an editable snapshot for any public provider; no domain whitelist."""
    parser = AngebotsHTML()
    parser.feed(html[:1_500_000])
    nodes = list(_nodes(parser.json_blocks))
    info = _hotel_info(nodes)
    title = info.get('name') or parser.micro.get('itemprop:name') or parser.meta.get('og:title') or parser.meta.get('twitter:title') or ' '.join(parser.headline) or ' '.join(parser.title)
    details = info.get('details') or parser.meta.get('og:description') or parser.meta.get('twitter:description') or parser.meta.get('description') or parser.micro.get('itemprop:description') or ''
    title = _string(title)[:500]
    details = _string(details)[:3000]
    if _blocked_page(title, details):
        raise ValueError('Diese Seite verlangt eine Browserprüfung oder Anmeldung. Bitte konkreten Angebotslink im Browser öffnen und Preis manuell übernehmen.')
    image = info.get('image') or parser.meta.get('og:image:secure_url') or parser.meta.get('og:image') or parser.meta.get('twitter:image') or parser.micro.get('itemprop:image') or ''
    offer = _offer_text(nodes, parser.meta, parser.micro, travel_dates)
    if offer.startswith('Kein öffentlich'):
        offer = _visible_price(parser.visible_text) or offer
    tarife = tarifvarianten_aus_metadaten(nodes, travel_dates)
    # Some public booking engines publish actual tariff cards in the rendered
    # DOM, but no schema.org Offer nodes. Only explicit, separately priced
    # cards become selectable, never unpriced room categories or generic rates.
    if len(tarife) < 2:
        from services.reiseangebot_sichtbare_tarife import tarife_aus_sichtbarem_html
        sichtbare_tarife = tarife_aus_sichtbarem_html(html)
        if len(sichtbare_tarife) > len(tarife):
            tarife = sichtbare_tarife

    # Search result pages can contain many *different hotels*. Never return
    # competing hotels' room prices as tariffs for one imported hotel.
    distinct_hotels = {t.get('hotel', '').strip().casefold() for t in tarife
                       if t.get('hotel', '').strip()}
    if len(distinct_hotels) > 1:
        tarife = []
        offer = ('Mehrere unterschiedliche Hotels auf dieser Seite. Keine Preise '
                 'automatisch zugeordnet; bitte die einzelne Hotelseite öffnen '
                 'oder eine PDF-Suchergebnisliste mit Hotelauswahl importieren.')

    return {'name': title, 'details': details, 'angebot': offer,
            'bild_url': _image(image), 'bedingungen': _offer_conditions(nodes) if len(tarife) <= 1 else '',
            'tarife': tarife, 'canonical': parser.canonical,
            'quelle': urlsplit(final_url).hostname or '', 'strukturierte_angebote': len([n for n in nodes if _types(n) & OFFER_TYPES])}
