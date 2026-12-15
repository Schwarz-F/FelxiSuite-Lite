"""Fetch public hotel page metadata without inventing prices or booking availability."""
import json
import re
import ipaddress
import socket
import urllib.request
from decimal import Decimal, InvalidOperation
from services.https_zertifikate import verifizierter_opener, tls_fehlertext
from urllib.parse import urlsplit, urljoin
from urllib.error import HTTPError
from services.reiseangebot_kompat import angebot_aus_html, link_aus_eingabe
from services.reiseangebot_urlparameter import linkangebot
from html.parser import HTMLParser
from datetime import datetime


def sichere_url(url):
    parts = urlsplit(url)
    if parts.scheme not in ('https', 'http') or not parts.hostname or parts.username or parts.password:
        raise ValueError('Bitte einen öffentlichen Hotel-Link mit https:// angeben.')
    if parts.port not in (None, 80, 443):
        raise ValueError('Dieser Port ist für Hotel-Links nicht erlaubt.')
    addresses = socket.getaddrinfo(parts.hostname, parts.port or (443 if parts.scheme == 'https' else 80), type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError('Lokale und interne Adressen sind keine öffentlichen Hotel-Links.')
    return url


class _Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        sichere_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class HotelMeta(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta = {}; self.title = []; self.in_title = False
        self.json_blocks = []; self._json = None
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag.lower() == 'title': self.in_title = True
        if tag.lower() == 'script' and a.get('type','').lower() == 'application/ld+json': self._json = []
        if tag.lower() == 'meta':
            key = (a.get('property') or a.get('name') or '').lower()
            if key in ('og:title', 'og:description', 'description', 'og:image', 'og:image:secure_url', 'twitter:image', 'product:price:amount', 'product:price:currency',
                       'og:price:amount', 'og:price:currency'):
                self.meta[key] = a.get('content', '')[:4000]
    def handle_endtag(self, tag):
        if tag.lower() == 'title': self.in_title = False
        if tag.lower() == 'script' and self._json is not None:
            self.json_blocks.append(''.join(self._json)); self._json = None
    def handle_data(self, data):
        if self.in_title: self.title.append(data)
        if self._json is not None: self._json.append(data)


def _angebot_aus_quellen(linkdaten, webdaten, original, final_url, fetch_fehler=None):
    """Keep URL evidence even if HTML is blocked, unavailable or date-agnostic."""
    from urllib.parse import urlsplit
    daten = dict(webdaten or {})
    result = {}
    web_name = (daten.get('name') or '').strip()
    url_name = (linkdaten.get('name') or '').strip()
    # Generic booking/transition pages often call themselves "TUI", "Super.com"
    # or "Hotels". Never discard a specific hotel name from the URL for that.
    generic_names = {
        'tui', 'tui.com', 'www.tui.com', 'holidaycheck', 'super.com',
        'trivago', 'angebote', 'hotel', 'hotels', 'hotelangebote',
        'reiseangebote', 'booking', 'hotelsuche', 'hotels buchen',
        'agoda', 'agoda.com', 'www.agoda.com', 'hotelspecials',
        'hotelspecials.de', 'direct-book', 'direct-book.com',
    }
    if url_name and web_name.lower().strip(' -|') in generic_names:
        web_name = ''
    result['name'] = web_name or url_name or f'Hotelangebot ({linkdaten.get("anbieter") or urlsplit(original).hostname})'
    desc = [daten.get('details', ''), linkdaten.get('details', '')]
    result['details'] = '\n'.join(dict.fromkeys(x.strip() for x in desc if x and x.strip()))[:4000]
    url_preis = linkdaten.get('angebot', '')
    web_preis = daten.get('angebot', '')
    tariffs = list(daten.get('tarife') or [])
    if len(tariffs) > 1:
        # No ambiguous first tariff or combined price range may be saved. The
        # editor asks which tariff the user wants before changing offer fields.
        result['tarife'] = tariffs
        result['angebot'] = ''
    elif url_preis:
        result['angebot'] = url_preis
        if web_preis and not web_preis.startswith('Kein öffentlich') and web_preis != url_preis:
            result['angebot'] += '\nWeitere allgemeine Webseitenangabe (nicht zwingend gleicher Tarif/Zeitraum): ' + web_preis
    else:
        result['angebot'] = web_preis or ('Kein bestätigter Preis im Link vorhanden. '
                                           'Preis und Verfügbarkeit beim Anbieter prüfen.')
    cond = [linkdaten.get('bedingungen', ''), daten.get('bedingungen', ''),
            'Anbieter: ' + (linkdaten.get('anbieter') or urlsplit(final_url).hostname or ''),
            'Quelle: ' + final_url]
    if original != final_url: cond.append('Geteilter Original-Link: ' + original)
    if fetch_fehler:
        cond.append('Webseite nicht automatisch lesbar: ' + fetch_fehler)
        cond.append('Linkangaben wurden trotzdem übernommen; im Browser auf Richtigkeit prüfen.')
    else:
        cond.append(f'Öffentliche Webseitendaten abgerufen: {datetime.now():%d.%m.%Y %H:%M}.')
    cond.append('Unverbindliche Angebotsinformationen; keine Live-Preis- oder Verfügbarkeitsbestätigung. '
                'Gesamtpreis, Steuern, Storno und Reisedaten beim Anbieter prüfen.')
    result['bedingungen'] = '\n'.join(x for x in cond if x).strip()
    result['reisezeitraum'] = linkdaten.get('reisezeitraum', {})
    if fetch_fehler:
        result['abruf_hinweis'] = 'Webseite nicht direkt auswertbar; verfügbare Linkdaten übernommen.'
    if webdaten:
        result['bild_url'] = webdaten.get('bild_url', '')
    return result


def _offizielle_hotelinfoseite(url):
    """Known public *hotel profile* pages, never booking/rate API endpoints.

    The booking details from a shared link always remain authoritative for the
    selected dates. The fallback only contributes hotel name/address/photo.
    """
    parts = urlsplit(url)
    host = (parts.hostname or '').lower()
    if host == 'all.accor.com':
        match = re.search(r'/booking/(?:[a-z]{2}/)?accor/hotel/([A-Za-z0-9]{3,6})(?:/|$)', parts.path, re.I)
        if match:
            return f'https://all.accor.com/hotel/{match.group(1)}/index.en.shtml'
    if host in ('www.tui.com', 'tui.com'):
        match = re.search(r'/hotel/suchen/angebote/([A-Za-z0-9-]{3,100})/(\d{2,10})/offer/', parts.path, re.I)
        if match:
            slug = match.group(1).lower()
            hotel_id = match.group(2)
            return f'https://www.tui.com/hotels/{slug}-{hotel_id}/hotelinformation/'
    return ''


def _accor_hotelinfoseite(url):
    """Compatibility alias for the previous public-profile URL helper."""
    target = _offizielle_hotelinfoseite(url)
    return target if (urlsplit(url).hostname or '').lower() == 'all.accor.com' else ''


def _hotelinfo_erganzen(original, parsed, reisedaten):
    """Read official public hotel profiles, never tariff/API endpoints."""
    target = _offizielle_hotelinfoseite(original)
    if not target:
        return parsed
    # Do not request a second page if the booking page already identifies the hotel.
    if parsed and parsed.get('name') and parsed['name'].strip().lower() not in (
        'all - accor live limitless', 'all - accor live limitless | accor', 'accor',
        'tui', 'tui.com', 'www.tui.com', 'tui.com | hotels',
    ):
        return parsed
    try:
        sichere_url(target)
        request = urllib.request.Request(target, headers={
            'User-Agent': 'Mozilla/5.0 (compatible; SortwareReiseplanung/1.0)',
            'Accept': 'text/html,application/xhtml+xml;q=0.9',
            'Accept-Language': 'en,en-US;q=0.8',
        })
        with verifizierter_opener(_Redirect()).open(request, timeout=6) as response:
            sichere_url(response.geturl())
            if 'html' not in response.headers.get('Content-Type', '').lower():
                return parsed
            raw = response.read(1_500_001)
            if len(raw) > 1_500_000:
                return parsed
            html = raw.decode(response.headers.get_content_charset() or 'utf-8', errors='replace')
        info = angebot_aus_html(html, target, reisedaten)
        # A profile page contains generic hotel details, not selected stay rates.
        # Keep prices/tariffs from the booking URL/page if present.
        data = dict(parsed or {})
        for key in ('name', 'details', 'bild_url'):
            if info.get(key) and (not data.get(key) or (key == 'name' and data[key].lower().strip() in
                    ('all - accor live limitless', 'all - accor live limitless | accor', 'accor',
                     'tui', 'tui.com', 'www.tui.com', 'tui.com | hotels'))):
                data[key] = info[key]
        return data
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, HTTPError):
        return parsed


def _browser_zusaetzlich_noetig(parsed, fetch_fehler):
    """Run headless Chromium only if ordinary HTTPS did not yield usable rates.

    A generic profile, cookie page or hotel name alone is insufficient for
    selecting a concrete rate. Never replace stronger URL evidence with a
    page's marketing price or unconfirmed period.
    """
    if fetch_fehler or not parsed:
        return True
    tariffs = parsed.get('tarife') or []
    # A single card may hide other room/cancellation variants loaded by JS.
    if len(tariffs) < 2:
        return True
    if not (parsed.get('name') or '').strip():
        return True
    return False


def hotel_option(url, foto_url=None, reisedaten=None, *, browser_pruefung=False):
    """Import explicit URL offer values first; enrich with available public HTML.

    Failed TLS, rate limits, 403 or JS-only pages do not discard URL-supplied
    prices/dates. We never disable certificate checks or bypass access controls.
    """
    original = link_aus_eingabe(url)
    # Security validation happens before every network request. An unsafe URL
    # must never be used as a fallback or to access localhost/internal services.
    sichere_url(original)
    linkdaten = linkangebot(original, reisedaten)
    # URL booking dates are more specific than a hotel's date-agnostic profile.
    # Use them for a stated nightly rate only when the form has not supplied
    # another date range. Mismatches remain prominently flagged in the result.
    effektive_reisedaten = dict(linkdaten.get('reisezeitraum') or {})
    effektive_reisedaten.update({k: v for k, v in (reisedaten or {}).items() if v})
    final_url = original
    parsed = None
    fetch_fehler = None
    try:
        opener = verifizierter_opener(_Redirect())
        req = urllib.request.Request(original, headers={
            'User-Agent': 'Mozilla/5.0 (compatible; SortwareReiseplanung/1.0)',
            'Accept': 'text/html,application/xhtml+xml;q=0.9',
            'Accept-Language': 'de-DE,de;q=0.9,en;q=0.7',
        })
        with opener.open(req, timeout=10) as response:
            final_url = response.geturl()
            sichere_url(final_url)
            if 'html' not in response.headers.get('Content-Type', '').lower():
                raise ValueError('Die Webseite liefert keine öffentliche HTML-Angebotsseite.')
            data = response.read(1_500_001)
            if len(data) > 1_500_000:
                raise ValueError('Die Angebotsseite ist für die Metadatenauswertung zu groß.')
            html = data.decode(response.headers.get_content_charset() or 'utf-8', errors='replace')
        parsed = angebot_aus_html(html, final_url, effektive_reisedaten)
    except HTTPError as exc:
        final_url = exc.geturl() or original
        if exc.code in (401, 403, 429):
            fetch_fehler = f'HTTP {exc.code}: Anbieter verlangt Browser, Anmeldung oder begrenzt automatisierte Abrufe.'
        else:
            fetch_fehler = f'HTTP {exc.code}: Anbieter antwortet mit einem Fehler.'
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        fetch_fehler = tls_fehlertext(exc)
    if browser_pruefung and _browser_zusaetzlich_noetig(parsed, fetch_fehler):
        # Default-on UI preference: only insufficient direct pages trigger JS.
        # Explicit user opt-in: JS rendering can expose public, dynamically
        # inserted rate metadata, but is not a bot-protection bypass.
        try:
            from services.reiseangebot_browser import js_seite_laden
            rendered_html, browser_url = js_seite_laden(original)
            rendered = angebot_aus_html(rendered_html, browser_url, effektive_reisedaten)
            current_tariffs = (parsed or {}).get('tarife') or []
            if (len(rendered.get('tarife') or []) > len(current_tariffs)
                    or not parsed):
                if parsed:
                    rendered = {**parsed, **{key: value for key, value in rendered.items()
                                              if value and (key == 'tarife' or not parsed.get(key))}}
                parsed = rendered
            else:
                for field in ('name', 'details', 'bild_url'):
                    if not (parsed or {}).get(field) and rendered.get(field):
                        parsed[field] = rendered[field]
            final_url = browser_url
            fetch_fehler = None
        except Exception as exc:
            from services.reiseangebot_browser import BrowserNichtVerfuegbar
            if isinstance(exc, BrowserNichtVerfuegbar):
                extra = str(exc)
            else:
                extra = 'Browserprüfung nicht verfügbar; Angebotslink im normalen Browser kontrollieren.'
            fetch_fehler = '\n'.join(filter(None, (fetch_fehler, extra)))
    parsed = _hotelinfo_erganzen(original, parsed, reisedaten)
    if final_url != original:
        # Especially trivago share links: destination URL contains the actual
        # property name/date range. Never dereference unsafe final destinations.
        sichere_url(final_url)
        destination = linkangebot(final_url, reisedaten)
        if destination.get('name'):
            linkdaten['name'] = destination['name']
        for field in ('details', 'bedingungen', 'angebot'):
            if destination.get(field) and destination[field] not in linkdaten.get(field, ''):
                linkdaten[field] = '\n'.join(x for x in (linkdaten.get(field, ''), destination[field]) if x)
        if destination.get('reisezeitraum'):
            linkdaten['reisezeitraum'] = destination['reisezeitraum']
        linkdaten['anbieter'] = destination.get('anbieter', linkdaten.get('anbieter'))
    result = _angebot_aus_quellen(linkdaten, parsed, original, final_url, fetch_fehler)
    source = foto_url or (parsed or {}).get('bild_url', '')
    if source:
        source = urljoin(final_url, source)
        try:
            result['foto'] = hotelfoto(source)
            result['foto_quelle'] = source
        except Exception as exc:
            result['foto_fehler'] = f'Foto konnte nicht geladen werden: {tls_fehlertext(exc)}'
    return result


def hotel_optionen(links, fotos=None, reisedaten=None, *, browser_pruefung=False):
    result = {}
    for i, url in links.items():
        try:
            result[i] = hotel_option(url, (fotos or {}).get(i), reisedaten=reisedaten, browser_pruefung=browser_pruefung)
        except Exception as exc:
            result[i] = {'fehler': f'Option {i}: {tls_fehlertext(exc)}'}
            if (fotos or {}).get(i):
                try:
                    result[i].update(foto=hotelfoto(fotos[i]), foto_quelle=fotos[i])
                except Exception as photo_exc:
                    result[i]['foto_fehler'] = str(photo_exc)
    return result


def angebot_aus_preismetadaten(meta):
    """Alternative explicit OpenGraph/product price meta tags when JSON-LD is absent."""
    for prefix in ('product:price:', 'og:price:'):
        amount = meta.get(prefix + 'amount')
        currency = meta.get(prefix + 'currency')
        if not amount or not currency:
            continue
        parsed = _preis({'price': amount, 'priceCurrency': currency})
        if parsed:
            price, iso, _ = parsed
            return (f'Webseitenangabe: {price:g} {iso}. Bezugszeitraum laut Webseite; '
                    'Preis und Verfügbarkeit für die Reisedaten vor Buchung prüfen.')
    return ''


def _angebote(blocks):
    """Collect declared schema.org Offers; no page scraping or price guesses."""
    found = []
    for block in blocks:
        try:
            data = json.loads(block)
        except (ValueError, RecursionError):
            continue
        stack = [data]
        inspected = 0
        while stack and inspected < 500:
            obj = stack.pop(); inspected += 1
            if isinstance(obj, list):
                stack.extend(obj[:100]); continue
            if not isinstance(obj, dict):
                continue
            typ = obj.get('@type', '')
            types = typ if isinstance(typ, list) else [typ]
            if any(str(value).split('/')[-1] == 'Offer' for value in types):
                found.append(obj)
            stack.extend(v for v in obj.values() if isinstance(v, (dict, list)))
    return found


def _preis(obj):
    """Extract only a declared, positive monetary amount/currency pair."""
    candidates = []
    spec = obj.get('priceSpecification')
    if isinstance(spec, dict): candidates.append(spec)
    elif isinstance(spec, list): candidates.extend(s for s in spec if isinstance(s, dict))
    candidates.append(obj)
    for candidate in candidates:
        raw = candidate.get('price')
        currency = candidate.get('priceCurrency') or obj.get('priceCurrency')
        if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
            continue
        if not isinstance(currency, str) or not re.fullmatch(r'[A-Z]{3}', currency):
            continue
        try:
            amount = Decimal(str(raw).replace(',', '.'))
        except InvalidOperation:
            continue
        if amount.is_finite() and amount >= 0:
            return amount, currency, candidate
    return None


def _naechte(reisedaten):
    if not isinstance(reisedaten, dict): return None
    start, end = reisedaten.get('reise.beginn'), reisedaten.get('reise.ende')
    for fmt in ('%d.%m.%Y', '%Y-%m-%d'):
        try:
            start_date = datetime.strptime(str(start), fmt).date()
            end_date = datetime.strptime(str(end), fmt).date()
        except (TypeError, ValueError):
            continue
        nights = (end_date - start_date).days
        return nights if 0 < nights <= 365 else None
    return None


def angebot_aus_metadaten(blocks, reisedaten=None):
    """Visible source prices, optionally a clearly marked *estimate*.

    Only multiply when metadata explicitly labels the price per night.
    A displayed rate is not a live quote or a confirmation of availability.
    """
    for offer in _angebote(blocks):
        parsed = _preis(offer)
        if not parsed:
            continue
        amount, currency, spec = parsed
        display = f'{amount:g} {currency}'
        details = [f'Webseitenangabe: {display}']
        unit = str(spec.get('unitText') or offer.get('unitText') or '').strip().lower()
        nightly = unit in ('night', 'nights', 'nacht', 'nächte', 'per night', 'pro nacht', 'overnight')
        if nightly:
            details.append('je Nacht und angegebener Einheit')
            nights = _naechte(reisedaten)
            if nights:
                total = amount * nights
                details.append(f'Unverbindliche Hochrechnung: {nights} Nächte × {display} = {total:.2f} {currency} (je Einheit, ohne mögliche Zusatzgebühren)')
        elif unit:
            details.append(f'Bezugsgröße laut Webseite: {unit[:70]}')
        valid = offer.get('priceValidUntil') or offer.get('validThrough')
        if isinstance(valid, str):
            details.append(f'Preisgültigkeit laut Quelle: {valid[:40]}')
        details.append('Preisstand beim Abruf; keine bestätigte Live-Verfügbarkeit. Endpreis, Steuern und Leistungen beim Anbieter prüfen.')
        return '. '.join(details)
    return 'Kein öffentlich ausgewiesener strukturierter Preis verfügbar. Angebot beim Anbieter für die Reisedaten prüfen.'


def reiseentwurf(werte):
    """Create an editable itinerary proposal, using only supplied facts."""
    from datetime import timedelta
    def date(value):
        for fmt in ('%d.%m.%Y','%Y-%m-%d'):
            try:
                return datetime.strptime(str(value), fmt).date()
            except ValueError:
                pass
        return None
    start, end = date(werte.get('reise.beginn')), date(werte.get('reise.ende'))
    options = []
    from core.reiseoptionen import hotel_ids
    for number, i in enumerate(hotel_ids(werte), 1):
        name = werte.get(f'hotel{i}.name') or f'Hoteloption {number}'
        total = werte.get(f'hotel{i}.gesamtpreis') or ''
        night = werte.get(f'hotel{i}.preis_pro_nacht') or ''
        compact_price = werte.get(f'hotel{i}.preis_wert') or ''
        compact_type = werte.get(f'hotel{i}.preis_typ') or ''
        room = werte.get(f'hotel{i}.zimmer') or ''
        tarif = werte.get(f'hotel{i}.tarif') or ''
        link = werte.get(f'hotel{i}.link') or 'Hotel-Link noch offen'
        badges = []
        meal = werte.get(f'hotel{i}.verpflegung') or ''
        if meal and meal != 'Ohne Verpflegung': badges.append(meal)
        elif werte.get(f'hotel{i}.fruehstueck'): badges.append('Frühstück')
        if werte.get(f'hotel{i}.kostenlose_stornierung'): badges.append('kostenlose Stornierung')
        if werte.get(f'hotel{i}.spaeter_zahlen'): badges.append('später zahlen')
        if werte.get(f'hotel{i}.jetzt_zahlen'): badges.append('jetzt zahlen')
        offer_lines = []
        if room: offer_lines.append('Zimmer: ' + room)
        if tarif: offer_lines.append('Tarif: ' + tarif)
        if compact_price and compact_type:
            offer_lines.append(f'{compact_type}: {compact_price}')
        else:
            if total: offer_lines.append('Gesamtpreis: ' + total)
            if night: offer_lines.append('Preis pro Nacht: ' + night)
        if badges: offer_lines.append('Leistungen: ' + ', '.join(badges))
        if not offer_lines:
            offer_lines.append('Preis und Leistungen noch prüfen')
        options.append(f'Option {number}: {name}\n' + '\n'.join(offer_lines) + f'\nQuelle: {link}')
    if not options:
        return {}
    if start and end and 0 <= (end-start).days <= 30:
        days = (end-start).days+1
        lines = []
        for n in range(days):
            day = start + timedelta(days=n)
            activity = ('Anreise, Ankunft am Hotel und Check-in nach Hotelbedingungen.' if n == 0 else
                        'Check-out und Heimreise.' if n == days-1 else
                        'Frühstück nach gebuchtem Angebot. Zeit für Besichtigungen, Ausflüge oder Erholung nach Ihren Wünschen.')
            if days == 1:
                activity = 'Anreise und Tagesprogramm; anschließend Heimreise. Hotelbedarf bitte prüfen.'
            lines.append(f'Tag {n+1} · {day:%d.%m.%Y}: {activity}')
        itinerary = 'Vorschlag für Ihren Aufenthalt\n' + '\n'.join(lines)
    else:
        itinerary = ('Vorschlag für Ihren Aufenthalt (Reisedaten noch offen)\n'
                     'Anreisetag: Anreise und Check-in nach Hotelbedingungen.\n'
                     'Aufenthalt: Zeit für Ausflüge, Besichtigungen oder Erholung nach Ihren Wünschen.\n'
                     'Abreisetag: Check-out und Heimreise.\n'
                     'Die Anzahl der Aufenthaltstage wird nach Festlegung des Reisezeitraums ergänzt.')
    return {
        'reise.ablauf': itinerary,
        'reise.anreise': 'An- und Abreise in Eigenregie vorgesehen. Verkehrsmittel, Zeiten und Transfers nach Ihren Wünschen abstimmen; in den Hotelangeboten nicht enthalten, sofern nicht ausdrücklich genannt.',
        'reise.empfehlung': 'Ihre Auswahlmöglichkeiten\n\n' + '\n\n'.join(options) + '\n\nBitte wählen Sie Ihre bevorzugte Hoteloption. Für einen fairen Vergleich möglichst nur Angebote mit identischem Reisezeitraum und Leistungsumfang gegenüberstellen.'
    }


def hotelbild_aus_metadaten(blocks):
    for block in blocks:
        try: data = json.loads(block)
        except (ValueError, RecursionError): continue
        stack = [data]
        for _ in range(500):
            if not stack: break
            obj = stack.pop()
            if isinstance(obj,list): stack.extend(obj[:100]); continue
            if not isinstance(obj,dict): continue
            typ = obj.get('@type','')
            types = typ if isinstance(typ,list) else [typ]
            if any(t in ('Hotel','LodgingBusiness','Resort','VacationRental') for t in types):
                img = obj.get('image')
                if isinstance(img,list): img = next(iter(img),None)
                if isinstance(img,dict): img = img.get('url') or img.get('contentUrl')
                if isinstance(img,str): return img
            stack.extend(v for v in obj.values() if isinstance(v,(dict,list)))
    return ''


def hotelfoto(url):
    """Fetch once into the record snapshot; rendering never accesses the internet."""
    import base64
    from io import BytesIO
    from PIL import Image, ImageOps
    sichere_url(url)
    request = urllib.request.Request(url,headers={'User-Agent':'Sortware-Reiseplanung/1.0','Accept':'image/*'})
    with verifizierter_opener(_Redirect()).open(request,timeout=6) as response:
        if not response.headers.get('Content-Type','').lower().startswith('image/'):
            raise ValueError('Die Foto-URL liefert kein Bild.')
        raw = response.read(5_000_001)
        if len(raw)>5_000_000: raise ValueError('Das Hotelfoto ist größer als 5 MB.')
    with Image.open(BytesIO(raw)) as source:
        if source.width*source.height>25_000_000: raise ValueError('Das Hotelfoto besitzt zu viele Pixel.')
        image = ImageOps.exif_transpose(source).convert('RGB')
        image.thumbnail((1400,1400),Image.Resampling.LANCZOS)
        output = BytesIO();image.save(output,format='JPEG',quality=88)
    return 'data:image/jpeg;base64,'+base64.b64encode(output.getvalue()).decode('ascii')
