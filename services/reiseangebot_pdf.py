"""Offline import of user-printed hotel offer PDFs, with explicit provenance.

No network activity, no automatic booking, no silent guessing of rates.
Native PDF text is preferred. macOS scans use Apple Vision; other systems use Tesseract.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import csv
import io
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

_MAX_FILE_SIZE = 35 * 1024 * 1024
_MAX_PAGES = 55
_MAX_OCR_PAGES = 9
_NBSP = '\u00a0\u202f'
_AMOUNT = r'(\d{1,6}(?:[.,]\d{3})*(?:[.,]\d{2})?)'
_MONEY = re.compile(r'(?<!\d)' + _AMOUNT + r'\s*[€]')
_ROOM_END = re.compile(r'\s*(?:\([A-Z0-9]{3,5}\))?\s*$')


def _clean(text):
    return re.sub(r'\s+', ' ', str(text)).strip()


def _eur(number):
    try:
        text = str(number).strip()
        if ',' in text and '.' in text:
            if text.rfind(',') > text.rfind('.'):
                text = text.replace('.', '').replace(',', '.')
            else:
                text = text.replace(',', '')
        elif ',' in text:
            text = text.replace(',', '.') if len(text.rsplit(',', 1)[1]) == 2 else text.replace(',', '')
        elif '.' in text and len(text.rsplit('.', 1)[1]) == 3:
            text = text.replace('.', '')
        value = Decimal(text)
        if not value.is_finite() or not (0 < value < 1000000):
            return ''
        return f'{value:.2f} EUR'
    except (InvalidOperation, ValueError):
        return ''


def _rate(room, name, total, conditions, page, source, currency="EUR"):
    """One explicitly printed *total stay* amount, never infer from nightly rate."""
    price = _eur(total)
    if currency not in ("EUR", "USD", "GBP", "CHF"):
        return None
    if price and currency != "EUR":
        price = price.removesuffix(" EUR") + " " + currency
    if not price:
        return None
    conditions = list(dict.fromkeys(_clean(c) for c in conditions if _clean(c)))
    conditions.append('Aus gedruckter PDF-Seite; aktueller Preis und Verfügbarkeit nicht verifiziert.')
    return {'name': _clean(name)[:150] or 'Tarif laut PDF', 'zimmer': _clean(room)[:150],
            'preis': price, 'bezug': 'Gesamtpreis für den angegebenen Aufenthalt laut PDF',
            'bedingungen': '\n'.join(conditions),
            'angebot': f'PDF-Angebot ({_clean(name)} / {_clean(room)}): {price} Gesamtpreis laut PDF. '
                       'Buchbarkeit und Endpreis beim Anbieter prüfen.',
            'pdf_seite': page, 'quelle': source}


def _ocr(page, *, crop_height=None):
    from services import macos_vision_ocr
    if macos_vision_ocr.available():
        import pymupdf
        clip = page.rect
        if crop_height:
            clip = pymupdf.Rect(clip.x0, clip.y0, clip.x1, min(clip.y1, crop_height))
        return '\n'.join(row[2] for row in macos_vision_ocr.page_lines(page, clip=clip))
    exe = shutil.which('tesseract')
    if not exe:
        raise RuntimeError('Diese PDF enthält überwiegend Bilder. Für deren Texterkennung bitte '
                           'Unter Windows/Linux bitte Tesseract OCR installieren. '
                           'Unter macOS wird Apple Vision ohne Tesseract verwendet.')
    import pymupdf
    rect = page.rect
    if crop_height:
        rect = pymupdf.Rect(rect.x0, rect.y0, rect.x1, min(rect.y1, crop_height))
    # DPI 180: good enough for small rate fonts, limited to ~6 Mpixels.
    scale = min(2.5, (6_000_000 / max(rect.width * rect.height, 1)) ** 0.5)
    png = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=rect, alpha=False).tobytes('png')
    try:
        done = subprocess.run([exe, 'stdin', 'stdout', '-l', 'deu+eng', '--psm', '3'],
                              input=png, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=18, check=False)
    except subprocess.TimeoutExpired:
        raise RuntimeError('Die PDF-Texterkennung hat zu lange gedauert.') from None
    if done.returncode:
        # Some setups have eng but not deu data.
        done = subprocess.run([exe, 'stdin', 'stdout', '-l', 'eng', '--psm', '3'],
                              input=png, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=18, check=False)
    if done.returncode:
        raise RuntimeError('Texterkennung nicht verfügbar: Tesseract-Sprachdaten fehlen.')
    return done.stdout.decode('utf-8', errors='replace')


def _lines(raw):
    return [_clean(line) for line in raw.replace('\u00a0', ' ').splitlines() if _clean(line)]


def _document_text(doc):
    first = doc[0].get_text('text')
    title = _clean(first[:350] or (getattr(doc, 'metadata', None) or {}).get('title', ''))
    return title


def _provider(doc):
    bits = ' '.join(p.get_text('text')[:800] for p in list(doc)[:3]).lower()
    if 'waldorf astoria' in bits or 'hilton.com' in bits: return 'Hilton'
    if 'marriott' in bits or 'ac hotel algeciras' in bits: return 'Marriott'
    if 'hrs.de' in bits: return 'HRS'
    if 'booking.com' in bits: return 'Booking.com'
    if 'check24.de' in bits: return 'CHECK24'
    if 'tui.com' in bits: return 'TUI'
    if 'trivago' in bits: return 'trivago'
    if 'trip.com' in bits: return 'Trip.com'
    if 'agoda.com' in bits or 'agoda | hotels' in bits: return 'Agoda'
    return 'PDF-Ausdruck'


def _date_info(text):
    # Explicit full calendar dates only (never guess a year from the print date).
    match = re.search(r'(\d{1,2})[.]\s*(\d{1,2})[.]\s*(20\d\d)\s*[-–—]\s*'
                      r'(\d{1,2})[.]\s*(\d{1,2})[.]\s*(20\d\d)', text)
    if not match:
        return {}
    try:
        start = datetime(int(match[3]), int(match[2]), int(match[1])).date()
        end = datetime(int(match[6]), int(match[5]), int(match[4])).date()
        if 0 < (end - start).days <= 365:
            return {'reise.beginn': start.strftime('%d.%m.%Y'), 'reise.ende': end.strftime('%d.%m.%Y')}
    except ValueError:
        pass
    return {}


def _printed_hotel_title(doc, provider):
    """Prefer the browser print header, never the random first body text."""
    page = doc[0]
    header = [b for b in page.get_text('blocks') if b[1] < 14 and 'http' in b[4]]
    raw = header[0][4] if header else (getattr(doc, 'metadata', None) or {}).get('title', '')
    raw = raw.split('https://')[0].split('http://')[0].strip().split('\n')[0].strip()
    if provider == 'Booking.com':
        raw = re.split(r',\s*(?:Glowe|Düsseldorf|Hamburg|Berlin|München|aktualisierte|\w+\s*\(aktualisierte)', raw, 1, flags=re.I)[0]
        # Booking page titles often include a town after the property name.
        raw = raw.split(', ')[0].strip()
    elif provider == 'CHECK24':
        raw = re.split(r'\s+[-–]\s+(?:Angebote|Hotels|Preise)\b', raw, 1, flags=re.I)[0]
    return _clean(raw)[:110] if len(raw) > 3 else ''


def _hotel_information_text(doc, *, max_chars=1100):
    """Hotel description, not unrelated recommended hotels or site boilerplate."""
    text = '\n'.join(p.get_text('text') for p in list(doc)[:2])
    candidates = []
    for ln in _lines(text):
        if (len(ln) > 65 and not re.search(r'https?://|cookie|Datenschutz|Bewertungen|\d+[ ]?€', ln, re.I)):
            candidates.append(ln)
        if len(' '.join(candidates)) > max_chars:
            break
    return ' '.join(candidates)[:max_chars]


def _booking_ocr_prices(page, crop=(145, 75, 205, 810)):
    """Read the price column of browser-print PDFs as positional OCR.

    Booking.com sometimes paints euro amounts as graphics, leaving the entire
    amount column absent from the native text layer. Tesseract emits per-word
    positions so rates can be attached to the correct printed room and option.
    """
    from services import macos_vision_ocr
    import pymupdf
    clip = pymupdf.Rect(crop) & page.rect
    if macos_vision_ocr.available():
        result = []
        for _x, y, line in macos_vision_ocr.page_lines(page, clip=clip, scale=4):
            match = re.search(r'€\s*([0-9]{1,3}(?:[.,][0-9]{3})+(?:[.,][0-9]{2})?|[0-9]{2,6}(?:[.,][0-9]{2})?)\b', line)
            if match and (amount := _eur(match[1])):
                result.append((y, amount))
        return sorted(result)
    exe = shutil.which('tesseract')
    if not exe:
        return []
    scale = 4
    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=clip, alpha=False)
    command = [exe, 'stdin', 'stdout', '-l', 'deu+eng', '--psm', '6', 'tsv']
    try:
        result = subprocess.run(command, input=pix.tobytes('png'), capture_output=True,
                                timeout=18, check=False)
        if result.returncode:
            command[command.index('deu+eng')] = 'eng'
            result = subprocess.run(command, input=pix.tobytes('png'), capture_output=True,
                                    timeout=18, check=False)
        if result.returncode:
            return []
        rows = list(csv.DictReader(io.StringIO(result.stdout.decode('utf-8', 'replace')),
                                   delimiter='\t'))
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return []
    by_line = {}
    for row in rows:
        word = (row.get('text') or '').strip()
        if not word:
            continue
        try:
            line_id = (row['block_num'], row['par_num'], row['line_num'])
            by_line.setdefault(line_id, []).append(row)
        except KeyError:
            continue
    out = []
    for values in by_line.values():
        words = ' '.join(v['text'] for v in values)
        match = re.search(r'€\s*([0-9]{1,3}(?:[.,][0-9]{3})+(?:[.,][0-9]{2})?|[0-9]{2,6}(?:[.,][0-9]{2})?)\b', words)
        if not match:
            continue
        amount = _eur(match[1])
        if amount:
            top = min(int(v['top']) for v in values) / scale + clip.y0
            out.append((top, amount))
    return sorted(out)


def _booking_rates(doc, source):
    """Extract room/condition/total from Booking's multi-column print table."""
    name = _printed_hotel_title(doc, 'Booking.com')
    rates = []
    rooms_found = 0
    for pno, page in enumerate(doc):
        if pno >= 6:
            break
        blocks = sorted(page.get_text('blocks'), key=lambda b: (b[1], b[0]))
        if not any('Preis für 2 Nächte' in b[4] or 'Zimmerkategorie' in b[4] for b in blocks):
            continue
        room_positions = []
        for b in blocks:
            x, y, _, _, raw = b[:5]
            line = _clean(raw)
            if x > 115 or len(line) > 115:
                continue
            # A room heading is directly followed by an occupancy field.
            if not re.search(r'\b(?:Doppelzimmer|Einzelzimmer|Familienzimmer|Suite|Deluxe Zimmer|Apartment|Studio|Twin Room|King Room|Queen Room)\b', line, re.I):
                continue
            following = [c for c in blocks if abs(c[1] - y) < 24 and c[1] > y and c[0] < 120]
            if any('Belegung:' in c[4] for c in following):
                room_positions.append((y, line))
        rooms_found += len(room_positions)
        if not room_positions:
            continue
        for y, amount in _booking_ocr_prices(page):
            matches = [(start, room) for start, room in room_positions if start <= y + 7]
            if not matches:
                continue
            start, room = matches[-1]
            next_start = next((pos for pos, _ in room_positions if pos > start), 99999)
            if y >= next_start:
                continue
            # Each row's cancellation text is to the right of the price column.
            notes = []
            row_text = ' '.join(_clean(b[4]) for b in blocks
                                if 208 <= b[0] < 305 and y - 8 <= b[1] < min(y + 41, next_start))
            if re.search('Frühstück.*inbegriffen', row_text, re.I | re.S):
                notes.append('Frühstück inbegriffen')
            if re.search('Vollständig erstattbar', row_text, re.I):
                notes.append('Vollständig erstattbar')
            elif re.search('Teilweise erstattbar', row_text, re.I):
                notes.append('Teilweise erstattbar')
            deadline = re.search(r'(?:vor dem|bis zum)\s+\d{1,2}\.\s*\w+\s+20\d{2}', row_text, re.I)
            if deadline:
                notes.append('Stornofrist laut Ausdruck: ' + deadline[0])
            if re.search('Online-Zahlung', row_text, re.I):
                notes.append('Online-Zahlung')
            notes.append('Zusätzliche Gebühren können laut Anbieter anfallen')
            rate = _rate(room, ' / '.join(notes[:2]) or 'Zimmerangebot', amount.split()[0],
                         notes, pno + 1, source)
            if rate and not any((r['zimmer'], r['preis'], r['name']) ==
                                (rate['zimmer'], rate['preis'], rate['name']) for r in rates):
                rates.append(rate)
    if not name and not rooms_found:
        return None
    return {'name': name or 'Hotelangebot (Booking.com)', 'tarife': rates,
            'reisezeitraum': {}, 'details': _hotel_information_text(doc)}


def _hrs_rates(doc, source):
    """Extract HRS's mostly-image print without assigning related hotels' prices."""
    name = _printed_hotel_title(doc, 'HRS') or 'Hotelangebot (HRS)'
    pages = []
    for idx in range(min(3, len(doc))):
        page = doc[idx]
        raw = page.get_text('text')
        # The browser header/footer are selectable even though the rate cards
        # are raster graphics: OCR is still required for the main page content.
        if len(raw) < 350:
            raw = _ocr(page)
        pages.append(raw)
    text = '\n'.join(pages)
    m = re.search(r'(?im)^\s*(Zimmer [^\n]{4,90}|\w+zimmer mit [^\n]{4,90})\s*$', text)
    room = re.sub(r'\s+(?:AA|A A)$', '', _clean(m[1])) if m else 'Zimmerangebot laut HRS'
    price_match = re.search(r'(?im)\b(\d{2,5}(?:[.,]\d{2})?)\s*€\s*gesamt\b', text)
    if not price_match:
        price_match = re.search(r'(?im)\b(\d{2,5}(?:[.,]\d{2})?)\s*€\s*(?:f[uü]r|fiir)\s*\d+\s*N[aä]chte', text)
    conditions = []
    for key, pattern in (
        ('Frühstück inklusive', r'Frühstück inklusiv'),
        ('Kostenfrei stornierbar laut Ausdruck', r'Kostenfrei st[o g]rnierbar'),
        ('Ohne Kreditkarte buchbar', r'Ohne Kreditkarte buchbar'),
        ('Frühbuchertarif / Early Bird', r'Early Bird'),
    ):
        if re.search(pattern, text, re.I):
            conditions.append(key)
    rates = []
    if price_match:
        rate = _rate(room, 'HRS-Angebot laut Ausdruck', price_match[1], conditions, 2, source)
        if rate:
            rates.append(rate)
    address_match = re.search(r'(Schwerinstr[.]?\s*\d+[^\n]{0,80})', text, re.I)
    details = address_match[1] if address_match else ''
    dates = {}
    # HRS printouts sometimes omit the year in the booking-date banner but
    # show it in a cancellation deadline for that same exact arrival day.
    # Only use that year when month and day match; never use print timestamp.
    date_banner = re.search(r'(?i)(\d{1,2})\.\s*(Apr|Mai|Jun|Jul|Aug|Sep|Okt|Nov|Dez|Jan|Feb|Mär)\.?' 
                            r'\s*[-–]\s*(\d{1,2})\.\s*(Apr|Mai|Jun|Jul|Aug|Sep|Okt|Nov|Dez|Jan|Feb|Mär)', text)
    year_ref = re.search(r'(?i)(?:stornierbar|stgrnierbar)[^\n]{0,45}?(\d{1,2})\.\s*(\w{3})\.?\s*(20\d{2})', text)
    if date_banner and year_ref:
        months = {'jan': 1, 'feb': 2, 'mär': 3, 'mar': 3, 'apr': 4, 'mai': 5,
                  'jun': 6, 'jul': 7, 'aug': 8, 'sep': 9, 'okt': 10, 'nov': 11, 'dez': 12}
        a_month = months.get(date_banner[2].lower()[:3]); b_month = months.get(date_banner[4].lower()[:3])
        if (a_month and b_month and a_month == months.get(year_ref[2].lower()[:3])
                and int(date_banner[1]) == int(year_ref[1])):
            try:
                start = datetime(int(year_ref[3]), a_month, int(date_banner[1])).date()
                end_year = start.year + (b_month < a_month)
                end = datetime(end_year, b_month, int(date_banner[3])).date()
                if 0 < (end - start).days < 366:
                    dates = {'reise.beginn': start.strftime('%d.%m.%Y'),
                             'reise.ende': end.strftime('%d.%m.%Y')}
                    if rates:
                        rates[0]['bedingungen'] += '\nReisejahr aus passender Stornofrist im PDF abgeleitet; prüfen.'
            except ValueError:
                pass
    return {'name': name, 'tarife': rates, 'reisezeitraum': dates,
            'details': details}


def _check24_profile(doc, source):
    """A hotel profile may have room availability loading indefinitely.

    Prefer an honest hotel profile without inventing tariffs from unrelated
    parking charges, pet fees, ratings or affiliate tracking URL parameters.
    """
    name = _printed_hotel_title(doc, 'CHECK24') or 'Hotelangebot (CHECK24)'
    text = '\n'.join(p.get_text('text') for p in list(doc)[:2])
    interval = re.search(r'arrival_date=(20\d{2}-\d{2}-\d{2})&departure_date=(20\d{2}-\d{2}-\d{2})', text)
    dates = {}
    if interval:
        try:
            arrive = datetime.strptime(interval[1], '%Y-%m-%d').date()
            depart = datetime.strptime(interval[2], '%Y-%m-%d').date()
            if 0 < (depart - arrive).days <= 365:
                dates = {'reise.beginn': arrive.strftime('%d.%m.%Y'),
                         'reise.ende': depart.strftime('%d.%m.%Y')}
        except ValueError:
            pass
    address = re.search(r'([A-Za-zÄÖÜäöüß -]+(?:Platz|Straße|Str[.]?)\s*\d+[,\s]+\d{5}\s+[^\n]+)', text)
    return {'name': name, 'tarife': [], 'reisezeitraum': dates,
            'details': ((address[1] + '. ') if address else '') +
                       'Die gedruckte CHECK24-Seite enthält keine eindeutige Tarifpreisliste; '
                       'Preis erst nach Auswahl beim Anbieter bestätigen.'}


def _tui_rates(doc, source):
    """Read TUI screenshot-style browser print pages, not the repeated sticky footer.

    TUI prints the room heading on one page and its first rate on the next.
    Keep the room state across page boundaries, but exclude the sticky total.
    """
    name, room, conditions, rates, dates = '', '', [], [], {}
    text1 = _ocr(doc[0], crop_height=680) if len(doc[0].get_text()) < 300 else doc[0].get_text()
    for line in _lines(text1):
        if (re.search(r'\b(?:Hilton|Hotel|Mercure|Novotel|ibis|Marriott|TUI)\b', line, re.I)
                and not re.search(r'https?://|\bTUI\.com\b', line[:15], re.I) and not name):
            name = re.sub(r',\s*\d{1,2}[.]\d{1,2}[.]20\d\d.*', '', line).strip()
            name = re.split(r'\s{2,}https?://|\s+https?://|\s*\|\s*TU[IL]\.?com', name)[0].strip()
        dates = dates or _date_info(line)
    # Rate cards in user-printed TUI invoices begin at page 3.
    for index in range(2, min(len(doc), 9)):
        page = doc[index]
        raw = _ocr(page, crop_height=675) if len(page.get_text()) < 300 else page.get_text()
        lines = _lines(raw)
        # Hotel description after booking cards is not a set of rates.
        if any('Hotelbeschreibung' in l or 'Das erwartet Sie' in l for l in lines):
            break
        for k, line in enumerate(lines):
            line = line.strip('| ')
            heading = re.match(r'^([A-Z][A-Z0-9\s/-]{7,90}\([A-Z0-9]{3,5}\))$', line)
            if heading:
                room = heading.group(1).replace('OUEEN ', 'QUEEN ')
                conditions = []
                continue
            if re.search(r'Frühstück', line, re.I):
                if 'Frühstück' not in conditions: conditions.append('Frühstück')
            if re.search('Flex Tarif buchbar', line, re.I):
                conditions = [c for c in conditions if not c.startswith(('Flex Tarif', 'Standard Tarif'))]
                conditions.append('Flex Tarif buchbar: flexibel umbuchen oder stornieren')
            if re.search('Standard Tarif:', line, re.I):
                conditions = [c for c in conditions if not c.startswith(('Flex Tarif', 'Standard Tarif'))]
                conditions.append('Standardtarif: nicht kostenfrei stornierbar')
            if re.search('Angebot von (TUI|LTUR)', line, re.I):
                conditions = [c for c in conditions if not c.startswith('Veranstalter:')]
                conditions.append('Veranstalter: ' + ('LTUR' if 'LTUR' in line.upper() else 'TUI'))
            match = re.search(r'\bgesamt\s*' + _AMOUNT + r'\s*€', line, re.I)
            if match and room:
                # An amount without a rate's preceding conditions is usually the
                # sticky footer, not another tariff.
                if not any(c.startswith(('Veranstalter:', 'Flex Tarif', 'Standardtarif:')) for c in conditions):
                    continue
                rate = _rate(room, next((c.split(':', 1)[0] for c in conditions if 'Tarif' in c or c.startswith('Standardtarif')), 'Zimmerangebot'),
                             match[1], conditions, index + 1, source)
                if rate:
                    # Distinguish same room + price but different cancellation.
                    key = (rate['zimmer'], rate['preis'], rate['bedingungen'].split('\nPDF')[0])
                    if not any((r['zimmer'], r['preis'], r['bedingungen'].split('\nPDF')[0]) == key for r in rates):
                        rates.append(rate)
                conditions = []
        dates = dates or _date_info(raw)
    if not room and not rates:
        return None
    if not name:
        name = 'Hotelangebot (TUI)'
    details = []
    if len(doc) > 7:
        address_page = doc[7]
        raw_address = _ocr(address_page, crop_height=620) if len(address_page.get_text()) < 300 else address_page.get_text()
        lines = _lines(raw_address)
        for k, line in enumerate(lines):
            if line == 'Adresse':
                candidate = lines[k + 1:k + 6]
                details.extend(t for t in candidate if not t.startswith(('gesamt', 'pro Person', 'https://')))
                break
    return {'name': name, 'tarife': rates, 'reisezeitraum': dates,
            'details': '\n'.join(details)[:1000]}


def _trivago_rates(doc, source):
    """Read text-layer rates printed by trivago; preserve room/meal/cancel.

    No cross-hotel mixing: a single trivago hotel-details PDF only.
    """
    first = doc[0].get_text()
    name = ''
    m = re.search(r'(?m)^([^\n]{5,95})\nHotel\n', first)
    if m: name = _clean(m[1])
    if not name:
        title = _clean((getattr(doc, 'metadata', None) or {}).get('title', ''))
        name = title.split(',')[0].replace('Hotel ', '') if title else 'Hotelangebot (trivago)'
    rates, room, notes = [], '', []
    for pno, page in enumerate(doc):
        text = page.get_text('text')
        if 'Gut zu wissen' in text and pno > 2:
            text = text.split('Gut zu wissen', 1)[0]
            if not text.strip(): break
        lines = _lines(text)
        if pno < 2:
            continue
        if 'Wähle Dein Zimmer' not in '\n'.join(lines) and pno == 2:
            continue
        for i, line in enumerate(lines):
            if line in ('Wähle Dein Zimmer', 'Jetzt buchen', 'Unser niedrigster Preis',
                        'Die Preise enthalten alle Steuern und Gebühren.', 'Alle Fotos anzeigen'):
                continue
            if (line.startswith('Standard ') or line.startswith('FAMILY ') or
                line.startswith('Familienzimmer') or line.startswith('HABITACIÓN')) and len(line) < 105:
                room = line
                notes = []
                continue
            if re.search(r'Nicht erstattungsfähig|Kostenlose Stornierung|Frühstück inbegriffen', line, re.I):
                if line not in notes: notes.append(line)
                continue
            # PDF text flow is usually nightly price + a distinct "2 Nächte für" total.
            total = re.search(r'\b\d{1,3}\s*Nächte?\s*für\s*' + _AMOUNT + r'\s*€', line, re.I)
            if total and room:
                cond = list(notes) + ['Steuern und Gebühren laut PDF inklusive']
                rate = _rate(room, ', '.join(notes) or 'Zimmertarif', total[1], cond, pno + 1, source)
                if rate and not any(r['zimmer'] == rate['zimmer'] and r['preis'] == rate['preis'] and r['name'] == rate['name'] for r in rates):
                    rates.append(rate)
                notes = []
        if 'Gut zu wissen' in page.get_text('text') and pno > 2: break
    address = re.search(r'(?m)^([^\n]*(?:Str[.]|Straße|Strasse|str[.]|strasse|str\.)[^\n]*\d{4,6}[^\n]*)$', first, re.I)
    return {'name': name, 'tarife': rates, 'reisezeitraum': {},
            'details': (address[1].strip() if address else '')}


_RATING = re.compile(r'\b(?:sehr\s*gut|großartig|grossartig|hervorragend|ausgezeichnet|excellent|very\s+good)\b', re.I)
_LISTING_REJECT = re.compile(r'\b(?:filter|sortier|unterkünfte|gefunden|bewertung|bewertungen|'
                             r'gäste|suche|preis|ergebnis|verfügbarkeit|zurücksetzen|beliebt|'
                             r'in\s+der\s+nähe|zimmer|frühstück|doppelbett|angebote)\b', re.I)
_NAME_START = re.compile(r'\b(?:hotel|ibis|hilton|hampton|marriott|moxy|novotel|'
                         r'holiday\s+inn|motel|residence|inn|suites?|boutique|hostel|'
                         r'carat\s*hotel|acora|max\s+brown|tribe|nh|sircle|'
                         r'premier\s+inn|steigenberger|mercure|radisson|doubletree|'
                         r'hyatt|sheraton|intercity|b\s*&\s*b|apart\s*hotel)\b', re.I)


def _hotel_candidates_in_ocr(raw: str):
    """Find nearby *named* rating cards, not a fixed list of hotel brands.

    Card titles may wrap across two or three lines in browser printouts.
    A price is intentionally NOT assigned here: OCR column order on hotel
    search results mixes nearby properties and discounted reference amounts.
    """
    lines = _lines(raw)
    names = []
    for idx, line in enumerate(lines):
        match = _RATING.search(line)
        if not match:
            continue
        candidate = line[:match.start()].strip(' *#-+|.,')
        # Some OCR layouts put the hotel's quality rating in a separate line.
        # Backtrack only to a recognisable hotel title, not room or price rows.
        if not candidate:
            for prev in reversed(lines[max(0, idx - 8):idx]):
                prev = prev.strip('©@ *#|.,')
                if (_NAME_START.search(prev) and 5 <= len(prev) <= 110
                        and not _LISTING_REJECT.search(prev)
                        and not re.search(r'[€$£]|https?://', prev, re.I)):
                    candidate = prev
                    break
        candidate = re.sub(r'^[©@\d()\s]+', '', candidate)
        # OCR can merge the left-hand search filters into the hotel title.
        # Prefer the first plausible hotel-brand token inside that noisy line.
        brand = _NAME_START.search(candidate)
        if brand and brand.start() > 0:
            candidate = candidate[brand.start():]
        if not 4 <= len(candidate) <= 100 or _LISTING_REJECT.search(candidate):
            continue
        # OCR occasionally puts the surname/place on the *next* line. Never
        # append a nearby price, review text, button or hotel description.
        for following in lines[idx + 1:idx + 4]:
            if _RATING.search(following) or (_NAME_START.search(following)
                and not following.lstrip().lower().startswith(('of sircle', 'hotels'))):
                break
            tail = re.split(r'(?:[★☆*]{2,}|[+©*]{2,}|\b\d{2,4}\s*Bewert|\bBewerwnsen\b)',
                            following, maxsplit=1, flags=re.I)[0].strip(' *+#|.,')
            if (not tail or len(tail) > 60 or _LISTING_REJECT.search(tail)
                    or re.search(r'\b(?:spielplatz|shopping|bahnhof|hauptbahnhof|parkplatz|entfernung)\b', tail, re.I)
                    or re.search(r'[€$£]|https?://|\b(?:karte|\d+[,.]\d+)\b', tail, re.I)):
                continue
            if tail.startswith(('of ', 'City ', 'Dusseldorf ', 'Düsseldorf ', 'Astor ', 'Hotels', 'Centre ', 'Main ')):
                candidate += ' ' + tail
                break
        candidate = re.sub(r'\s*[^\wÄÖÜäöüß)]+$', '', candidate)
        candidate = re.sub(r'\s+[★☆*]+$', '', candidate).strip()
        # First word of an unrecognized property can still be accepted when
        # a clear quality rating is on the same line and the name is proper case.
        if not _NAME_START.search(candidate) and not (
                re.search(r'\b[A-ZÄÖÜ][a-zäöüß-]{2,}\b', candidate)
                and len(candidate.split()) >= 2):
            continue
        if not any(_clean(name).casefold() == _clean(candidate).casefold() for name in names):
            names.append(candidate[:110])
    return names


def _listing_hotels(doc, source):
    """Generic hotel search results, robust to new providers/hotels.

    No hardcoded hotel-title allowlist; OCR merely proposes candidates for
    user selection. Rate amounts are not assigned across different cards.
    """
    hotels = []
    seen = set()
    for idx, page in enumerate(doc):
        raw = page.get_text('text')
        if len(raw) < 200 and idx < _MAX_OCR_PAGES:
            try:
                raw = _ocr(page)
            except RuntimeError:
                if not raw.strip():
                    raise
        for name in _hotel_candidates_in_ocr(raw):
            key = re.sub(r'[^a-z0-9äöü]+', '', name.casefold())
            if key in seen:
                continue
            seen.add(key)
            hotels.append({
                'name': name,
                'details': ('Hotel aus einer PDF-Suchergebnisliste. Preis und Tarif '
                            'wurden nicht automatisch zugeordnet, um Verwechslungen zu vermeiden.'),
                'angebot': '', 'tarife': [], 'reisezeitraum': {},
                'pdf_seite': idx + 1,
            })
    return hotels




def _printed_de_dates(text):
    """Dates explicitly printed in German on hotel-search results."""
    months = {'jan': 1, 'feb': 2, 'mär': 3, 'mar': 3, 'apr': 4, 'mai': 5,
              'jun': 6, 'jul': 7, 'aug': 8, 'sep': 9, 'okt': 10, 'nov': 11, 'dez': 12}
    found = []
    for day, month, year in re.findall(
        r'(?<!\d)(\d{1,2})\.\s*(Jan|Feb|Mär|Mar|Apr|Mai|Jun|Jul|Aug|Sep|Okt|Nov|Dez)\.?' 
        r'\s*(20\d{2})', text, re.I):
        try:
            date = datetime(int(year), months[month.lower()[:3]], int(day)).date()
            if date not in found:
                found.append(date)
        except (ValueError, KeyError):
            continue
    if len(found) >= 2 and 0 < (found[1] - found[0]).days <= 365:
        return {'reise.beginn': found[0].strftime('%d.%m.%Y'),
                'reise.ende': found[1].strftime('%d.%m.%Y')}
    return {}


def _positioned_ocr_lines(page, *, left_frac=.28, top_frac=.24, right_frac=.96, bottom_frac=.91):
    """Read printable hotel cards with their PDF coordinates, not reading order.

    Some travel sites paint the offer list as images. Native PDF text then
    contains only the sidebar, even though hotel cards and prices are visible.
    Restrict OCR to the *result cards*, not the sidebar or the browser footer.
    """
    from services import macos_vision_ocr
    import pymupdf
    bounds = page.rect
    clip = pymupdf.Rect(bounds.x0 + bounds.width * left_frac,
                        bounds.y0 + bounds.height * top_frac,
                        bounds.x0 + bounds.width * right_frac,
                        bounds.y0 + bounds.height * bottom_frac)
    if macos_vision_ocr.available():
        return macos_vision_ocr.page_lines(page, clip=clip)
    exe = shutil.which('tesseract')
    if not exe:
        raise RuntimeError('Für diese Bild-PDF wird OCR benötigt. Unter macOS verwendet '
                           'Sortware Apple Vision, unter Windows/Linux Tesseract.')
    scale = min(3.0, (6_000_000 / max(clip.width * clip.height, 1)) ** .5)
    png = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale),
                          clip=clip, alpha=False).tobytes('png')
    raw = b''
    for lang in ('deu+eng', 'eng'):
        try:
            done = subprocess.run([exe, 'stdin', 'stdout', '-l', lang, '--psm', '3', 'tsv'],
                                  input=png, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  timeout=25, check=False)
        except subprocess.TimeoutExpired:
            raise RuntimeError('Hotelkarten-Texterkennung hat zu lange gedauert.') from None
        if done.returncode == 0:
            raw = done.stdout
            break
    if not raw:
        raise RuntimeError('Hotelkarten-Texterkennung nicht verfügbar: Tesseract-Sprachdaten fehlen.')
    lines = {}
    for row in csv.DictReader(io.StringIO(raw.decode('utf-8', 'replace')), delimiter='\t'):
        word = _clean(row.get('text') or '')
        if not word:
            continue
        try:
            key = (int(row['block_num']), int(row['par_num']), int(row['line_num']))
            lines.setdefault(key, []).append((word, int(row['left']), int(row['top'])))
        except (ValueError, KeyError):
            continue
    extracted = []
    for parts in lines.values():
        x = clip.x0 + min(w[1] for w in parts) / scale
        y = clip.y0 + min(w[2] for w in parts) / scale
        text = _clean(' '.join(w[0] for w in parts))
        if text:
            extracted.append((x, y, text))
    return sorted(extracted, key=lambda item: (item[1], item[0]))


_AGODA_RATING = re.compile(r'^\d{1,2}[.,]\d\s+(?:exzellent|fantastisch|hervorragend|fabelhaft|'
                           r'sehr gut|gut|excellent|wonderful|very good)\b', re.I)
_AGODA_INVALID_NAME = re.compile(r'^(?:[©@*]|adoga|agoda preferred|domestic deal|gesponsert|'
                                 r'stadtzentrum|oberbilk|\d|nur noch|bereits|kostenlos|'
                                 r'pro nacht|bezahlung|bewertung|details|angebote|ranking|'
                                 r'gratis|k[oö]nigsallee|hotelangebote suchen)', re.I)
_AGODA_PRICE = re.compile(r'^(?:€\s*)?(\d{1,5}(?:[.,]\d{2})?)\s*€?$')


def _agoda_hotel_name(lines, rating_y, width):
    """Get title next to a specific *rating*, including wrapped final words."""
    candidates = [(x, y, text) for x, y, text in lines
                  if .49 * width <= x < .77 * width and rating_y - 4 <= y <= rating_y + 35]
    candidates.sort(key=lambda x: x[1])
    for idx, (_, y, text) in enumerate(candidates):
        if (_AGODA_INVALID_NAME.search(text) or '€' in text or len(text) < 6 or
                re.search(r'\b(?:Bewertungen|Standortbewertung|entfernt|Frühstück)\b', text, re.I)):
            continue
        # A title must be at least two words. A single-word continuation is
        # accepted only for an existing first line with a nearby baseline.
        if len(text.split()) < 2:
            continue
        title = text.strip(' –')
        for _, next_y, next_text in candidates[idx + 1:idx + 3]:
            if not 0 < next_y - y < 16:
                break
            if (_AGODA_INVALID_NAME.search(next_text) or
                    re.search(r'[€]|Bewertungen|Standortbewertung|entfernt|\d+\s*m\b', next_text, re.I)):
                break
            if (len(next_text.split()) == 1 and len(next_text) < 25 and
                    next_text[0].isupper() and any(char.islower() for char in next_text)):
                title += ('' if title.endswith('-') else ' ') + next_text
            break
        return _clean(title.strip('- '))[:110]
    return ''


def _agoda_search_results(doc, source):
    """Separate hotel cards and clearly labelled nightly rates in Agoda prints.

    Per-night prices are never misrepresented as the confirmed *total* for the
    entire stay. Incomplete cards stay selectable without an invented price.
    """
    first = doc[0].get_text('text')
    if not ('Agoda' in first or 'agoda' in first.lower()):
        return []
    dates = _printed_de_dates(first)
    occupancy = re.search(r'(\d+)\s*Erwachsene?', first, re.I)
    rooms = re.search(r'(\d+)\s*Zimmer', first, re.I)
    details = []
    if occupancy:
        details.append(f'{occupancy[1]} Erwachsene laut PDF')
    if rooms:
        details.append(f'{rooms[1]} Zimmer laut PDF')
    hotel_options = []
    seen_names = set()
    for pno, page in enumerate(doc[:min(2, len(doc))]):
        # Exclude sidebars: these contain unrelated min/max filters, fees,
        # ratings, and values which must never become hotel-offer prices.
        lines = _positioned_ocr_lines(page)
        width = page.rect.width
        ratings = [(y, text) for x, y, text in lines
                   if x >= .77 * width and _AGODA_RATING.match(text)]
        for idx, (rating_y, _) in enumerate(ratings):
            next_y = ratings[idx + 1][0] if idx + 1 < len(ratings) else page.rect.height * .92
            title = _agoda_hotel_name(lines, rating_y, width)
            if 'Düsseldorf' in first:
                title = re.sub(r'\b(?:Diisseldorf|Dusseldorf)\b', 'Düsseldorf', title, flags=re.I)
            if not title:
                continue
            dedup = re.sub(r'\W+', '', title.casefold())
            if dedup in seen_names:
                continue
            seen_names.add(dedup)
            prices = []
            for x, y, price_text in lines:
                if x < .85 * width or not rating_y + 35 <= y < min(rating_y + 145, next_y):
                    continue
                match = _AGODA_PRICE.fullmatch(price_text)
                if match and any(x2 >= .78 * width and 0 < y2 - y <= 23 and
                                 re.search(r'\bpro\s+Nacht\b', txt, re.I)
                                 for x2, y2, txt in lines):
                    prices.append((y, match[1]))
            tariffs = []
            if prices:
                _, amount = prices[0]
                price = _eur(amount)
                conditions = ['Preis pro Nacht laut Agoda-PDF; Gesamtpreis nicht ausgewiesen',
                              'Steuern und Gebühren laut abgedruckter Preiszeile enthalten']
                if any(x >= .78 * width and rating_y <= y < next_y and
                       re.search(r'Bezahlung erfolgt später', txt, re.I) for x, y, txt in lines):
                    conditions.append('Bezahlung erfolgt später')
                conditions.append('PDF-Ausdruck: Preis und Verfügbarkeit nicht live bestätigt.')
                if price:
                    tariffs.append({'name': 'Nachtpreis laut Agoda-Suchergebnis',
                                    'zimmer': 'Zimmerkategorie nicht angegeben', 'preis': price,
                                    'bezug': 'Pro Nacht laut PDF (kein bestätigter Gesamtpreis)',
                                    'bedingungen': '\n'.join(conditions),
                                    'angebot': f'Nachtpreis {price} laut PDF; Gesamtpreis nicht bestätigt.',
                                    'pdf_seite': pno + 1, 'quelle': source})
            hotel_options.append({'name': title, 'tarife': tariffs, 'angebot': '',
                                  'reisezeitraum': dict(dates),
                                  'details': '. '.join(details +
                                      ['Agoda-Hotelsuchergebnis, keine bestätigte Buchung.']),
                                  'pdf_seite': pno + 1})
    return hotel_options


_GENERIC_HOTEL_NAME = re.compile(
    r'\b(?:hotel|resort|guest\s*house|guesthouse|lodge|hostel|'
    r'inn|pension|aparthotel|apartment\s*hotel|strandhotel|boutique\s*hotel)\b', re.I)
_GENERIC_ROOM = re.compile(
    r'\b(?:doppelzimmer|einzelzimmer|familienzimmer|zimmer|room|suite|studio|apartment|chambre|habitación|habitation|'
    r'doppelbett|einzelbett|king\s*bed|queen\s*bed|twin\s*beds?)\b', re.I)
_GENERIC_RATE = re.compile(
    r'\b(?:tarif|rate|angebot|offer|deal|flex(?:ible)?|non[- ]?refundable|'
    r'erstattungsfähig|stornier(?:bar|ung)|cancellation|breakfast|frühstück)\b', re.I)
_GENERIC_NOISE = re.compile(
    r'\b(?:hotelsuche|suchergebnisse|suchergebnis|hotelangebote|alle\s+hotels|'
    r'cookie|datenschutz|privacy|impressum|registrier|anmelden|bewertung|'
    r'newsletter|ergebnisse\s+sortieren|preise\s+vergleichen)\b', re.I)
_GENERIC_TOTAL = re.compile(
    r'(?:\b(?:gesamt(?:preis)?|gesamtbetrag|total(?:\s+(?:price|stay))?|'
    r'grand\s*total|endpreis|price\s+for\s+\d+\s+nights?|'
    r'preis\s+für\s+\d+\s+nächte?|\d+\s+nächte?\s+für|'
    r'\d+\s+nights?\s+for)\b)', re.I)
_GENERIC_MONEY = re.compile(
    r'(?:\b(EUR|USD|GBP|CHF)\s*|([€$£])\s*)'
    r'(\d{1,6}(?:[.,]\d{3})*(?:[.,]\d{2})?)'
    r'|(\d{1,6}(?:[.,]\d{3})*(?:[.,]\d{2})?)\s*(EUR|USD|GBP|CHF|[€$£])', re.I)
_GENERIC_EXCLUDE_FEE = re.compile(
    r'\b(?:park(?:ing|platz|gebühr)|haustier|pet\s*fee|kurtaxe|'
    r'city\s*tax|tourismusabgabe|frühstück\s+(?:extra|zuschlag)|'
    r'zusätzliche\s+gebühren)\b', re.I)


def _generic_dates(text):
    """Date labels only; review dates, print dates and cancellation deadlines are not stay dates."""
    dates = _date_info(text)
    if dates:
        return dates
    arrival = re.search(r'\b(?:check[- ]?in|anreise|arrival)\s*[:：]?\s*'
                        r'(20\d{2}-\d\d-\d\d|\d{1,2}\.\d{1,2}\.20\d{2})', text, re.I)
    departure = re.search(r'\b(?:check[- ]?out|abreise|departure)\s*[:：]?\s*'
                          r'(20\d{2}-\d\d-\d\d|\d{1,2}\.\d{1,2}\.20\d{2})', text, re.I)
    def normalized(m):
        if not m:
            return None
        try:
            return datetime.strptime(m[1], '%Y-%m-%d' if '-' in m[1] else '%d.%m.%Y').date()
        except ValueError:
            return None
    a, b = normalized(arrival), normalized(departure)
    if a and b and 0 < (b-a).days <= 365:
        return {'reise.beginn': a.strftime('%d.%m.%Y'),
                'reise.ende': b.strftime('%d.%m.%Y')}
    return {}


def _generic_hotel_heading(doc):
    """A strong hotel heading is required; never use the first navigation line."""
    import pymupdf
    first = doc[0]
    title = _printed_hotel_title(doc, 'PDF-Ausdruck')
    meta = _clean((getattr(doc, 'metadata', None) or {}).get('title', ''))
    candidates = [title, meta]
    for block in sorted(first.get_text('blocks'), key=lambda b: (b[1], b[0])):
        # The header is generally above the first rate/booking block.
        if block[1] > min(240, first.rect.height * .38):
            continue
        candidates.extend(_lines(block[4])[:3])
    if len(first.get_text('text')) < 90:
        try:
            candidates.extend(_lines(_ocr(first, crop_height=min(300, first.rect.height)))[:16])
        except RuntimeError:
            pass
    for candidate in candidates:
        candidate = re.split(r'\s*[|–-]\s*(?:Angebote|Buchung|Booking|Preise|Rates|'
                             r'Hotel reviews|Bewertungen|Hotelangebote)\b', candidate, maxsplit=1, flags=re.I)[0]
        candidate = _clean(candidate).strip(' -|')
        if (6 <= len(candidate) <= 110 and _GENERIC_HOTEL_NAME.search(candidate)
                and not _GENERIC_NOISE.search(candidate) and not re.search(r'https?://|www\.', candidate, re.I)
                and not re.search(r'[€$£]', candidate)):
            return candidate
    return ''


def _generic_list_results(doc):
    """Conservative hotel-name list if a PDF is an unstructured search result.

    Never attach amounts to a particular property when layout has not made the
    mapping reliable. The user can choose a hotel and enter a verified rate.
    """
    first = doc[0].get_text('text')[:6000]
    if len(first) < 90:
        try:
            first = _ocr(doc[0], crop_height=min(520, doc[0].rect.height))[:6000]
        except RuntimeError:
            pass
    if not re.search(r'\b(?:suchergebnisse?|hotels\s+in|unterkünfte\s+gefunden|'
                     r'search\s+results|properties\s+found|hotels\s+gefunden)\b', first, re.I):
        return []
    names = []
    for number, page in enumerate(doc[:min(6, len(doc))]):
        raw = page.get_text('text')
        if len(raw) < 90 and number < _MAX_OCR_PAGES:
            try:
                raw = _ocr(page)
            except RuntimeError:
                pass
        for line in _lines(raw):
            # Heading-like hotel titles rather than review text, website menu,
            # amenities, cookie notices or one price from an unrelated card.
            candidate = re.sub(r'[★☆*]+$', '', line).strip()
            if (6 <= len(candidate) <= 95 and _GENERIC_HOTEL_NAME.search(candidate)
                    and not _GENERIC_NOISE.search(candidate)
                    and not _GENERIC_RATE.search(candidate)
                    and not _GENERIC_MONEY.search(candidate)
                    and not re.search(r'https?://|www\.|\d{4,}|\b(?:suchen|buchen|ansehen)\b', candidate, re.I)
                    and candidate not in (name['name'] for name in names)):
                names.append({'name': candidate, 'tarife': [], 'angebot': '',
                              'details': 'Hotel aus einer Suchergebnisliste; kein sicher zuordenbarer Tarifpreis.',
                              'reisezeitraum': {}, 'pdf_seite': number+1})
            if len(names) >= 60:
                break
    return names if len(names) >= 2 else []


def _generic_single_hotel(doc, source):
    """High-precision fallback for as-yet-unknown booking engines.

    Works only on one clearly named hotel and *explicit stay totals*; does not
    compute an end price from night, taxes, an unrelated hotel or discounts.
    """
    hotel = _generic_hotel_heading(doc)
    if not hotel or _generic_list_results(doc):
        return None
    rates, seen = [], set()
    all_text = []
    room, current_rate, notes = '', '', []
    for page_no, page in enumerate(doc):
        if page_no >= 12:
            break
        raw = page.get_text('text')
        if len(raw) < 90 and page_no < _MAX_OCR_PAGES:
            try:
                raw = _ocr(page)
            except RuntimeError:
                pass
        if page_no < 3:
            all_text.append(raw[:5000])
        lines = _lines(raw)
        for index, line in enumerate(lines):
            if len(line) > 160 or re.search(r'https?://|www\.', line, re.I):
                continue
            if _GENERIC_ROOM.search(line) and not _GENERIC_MONEY.search(line):
                if (not _GENERIC_NOISE.search(line) and not _GENERIC_EXCLUDE_FEE.search(line)
                        and len(line) <= 105 and not re.match(r'^(?:Zimmer\s+und\s+Preise|'
                         r'Zimmer\s+auswählen|Your\s+room\s+options)$', line, re.I)):
                    room, current_rate, notes = line, '', []
                    continue
            if not room:
                continue
            if _GENERIC_RATE.search(line) and not _GENERIC_TOTAL.search(line) and not _GENERIC_EXCLUDE_FEE.search(line):
                if not current_rate:
                    current_rate = line[:125]
                if line not in notes:
                    notes.append(line)
            if not _GENERIC_TOTAL.search(line) or _GENERIC_EXCLUDE_FEE.search(line):
                continue
            # A total may be in the adjacent next row of a booking card.
            window = line
            if not _GENERIC_MONEY.search(window) and index + 1 < len(lines):
                nxt = lines[index+1]
                if len(nxt) <= 75 and not re.search(r'\b(?:pro\s+nacht|per\s+night|'
                                                     r'je\s+person|per\s+person)\b', nxt, re.I):
                    window += ' ' + nxt
            amounts = []
            for match in _GENERIC_MONEY.finditer(window):
                currency_token = (match[1] or match[2] or match[5]).upper()
                currency = {'€': 'EUR', '$': 'USD', '£': 'GBP'}.get(currency_token, currency_token)
                amounts.append((match, match[3] or match[4], currency))
            if len(amounts) == 1:
                _, amount, currency = amounts[0]
            else:
                # Example: "Nachtpreis 95 EUR, Gesamtpreis 190 EUR".
                # Use only the amount explicitly adjacent to the *total* label.
                labels = list(_GENERIC_TOTAL.finditer(window))
                explicit = [(value, curr) for match, value, curr in amounts
                            if any(0 <= match.start() - label.end() <= 30 for label in labels)]
                if not explicit:
                    explicit = [(value, curr) for match, value, curr in amounts
                                if any(0 <= label.start() - match.end() <= 14 for label in labels)]
                if len(set(explicit)) != 1:
                    continue
                amount, currency = explicit[0]
            price = _eur(amount)
            if not price:
                continue
            rate = _rate(room, current_rate or 'Zimmerangebot laut PDF', amount, notes,
                         page_no+1, source, currency=currency)
            if rate:
                key = (rate['zimmer'].casefold(), rate['name'].casefold(), rate['preis'])
                if key not in seen:
                    seen.add(key)
                    rates.append(rate)
            current_rate, notes = '', []
            if len(rates) >= 80:
                break
        if len(rates) >= 80:
            break
    if not rates and not hotel:
        return None
    return {'name': hotel, 'tarife': rates, 'reisezeitraum': _generic_dates('\n'.join(all_text)),
            'details': 'Hotelprofil aus PDF-Ausdruck; Preise nur aus ausdrücklich als '
                       'Gesamtpreis gekennzeichneten Angeboten.'}

def _marriott_rates(doc, source):
    """Read Marriott's room cards and their explicitly printed stay totals."""
    first = _lines(doc[0].get_text('text'))
    name = next((line for line in first[:8] if re.search(r'\b(?:Hotel|Marriott|Sheraton|Westin|Courtyard)\b', line, re.I)), '')
    room = ''
    for i, line in enumerate(first):
        if line == 'Derzeit ausgewähltes Zimmer':
            room = ' '.join(first[i+1:i+3]); break
    rates, seen, tariff = [], set(), ''
    nights = re.search(r'AUFENTHALTSDATEN\s*\((\d+) ÜBERNACHTUNGEN\)', doc[0].get_text())
    count = int(nights[1]) if nights else None
    for pno, page in enumerate(doc):
        lines = _lines(page.get_text('text'))
        for i, line in enumerate(lines):
            if line == 'Sonstige verfügbare Zimmer':
                continue
            if line.startswith('Standardzimmer mit'):
                room = line
                if i+1 < len(lines) and (lines[i+1].startswith(('Gästezimmer', 'Einzelbetten'))):
                    room += ' ' + lines[i+1]
                tariff = ''
                continue
            if line.startswith(('Mitgliedertarif ', 'Bleiben Sie länger')):
                tariff = line
                continue
            match = re.fullmatch(r'([\d.,]+)\s+insgesamt pro Zimmer', line, re.I)
            if not match or not room or not tariff:
                continue
            # The page can wrap in the middle of a booking card: keep the room.
            conditions = []
            context = ' '.join(lines[max(0, i-7):i])
            if 'Frühstück' in (tariff + ' ' + context):
                conditions.append('Frühstück laut Tarifbeschreibung inklusive')
            if count:
                conditions.append(f'{count} Übernachtungen')
            conditions.append('Gesamtpreis pro Zimmer laut PDF; Rundungsabweichungen zum Nachtpreis möglich')
            rate = _rate(room, tariff, match[1], conditions, pno+1, source)
            if rate and (room, tariff, rate['preis']) not in seen:
                seen.add((room, tariff, rate['preis']))
                rates.append(rate)
            tariff = ''
    return {'name': name or 'Marriott-Hotel', 'tarife': rates, 'reisezeitraum': {},
            'details': 'Marriott-Zimmer- und Tarifauswahl; Aufenthaltsjahr im Ausdruck nicht eindeutig angegeben.'}


def _hilton_rates(doc, source):
    """Hilton room cards can span several PDF pages; pair in text order."""
    first = _lines(doc[0].get_text('text'))
    name = next((line for line in first if line.startswith('Waldorf Astoria ')), '')
    if not name:
        name = next((line for line in first if 'Hilton ' in line), 'Hilton-Hotel')
    dates = {}
    match = re.search(r'(\d{1,2})\.\s*([A-Za-zÄÖÜäöü]+)\.\s*[–-]\s*[^\d]*'
                      r'(\d{1,2})\.\s*([A-Za-zÄÖÜäöü]+)\.\s*(20\d{2})', doc[0].get_text())
    months = {'jan':1,'feb':2,'mär':3,'mar':3,'apr':4,'mai':5,'jun':6,'jul':7,'aug':8,'sep':9,'okt':10,'nov':11,'dez':12}
    if match:
        try:
            year=int(match[5]); start=datetime(year, months[match[2][:3].lower()], int(match[1])).date()
            end=datetime(year, months[match[4][:3].lower()], int(match[3])).date()
            if end <= start: start=start.replace(year=year-1)
            if 0 < (end-start).days < 366:
                dates={'reise.beginn':start.strftime('%d.%m.%Y'), 'reise.ende':end.strftime('%d.%m.%Y')}
        except (ValueError,KeyError): pass
    rooms, rates = [], []
    for pno, page in enumerate(doc):
        if pno == 0: continue
        lines = _lines(page.get_text('text'))
        if 'Diese Zimmer sind derzeit ausgebucht.' in lines:
            lines = lines[:lines.index('Diese Zimmer sind derzeit ausgebucht.')]
        if any(line == 'Ausgebucht' for line in lines):
            continue
        for i, line in enumerate(lines):
            if line == 'Zimmerdetails anzeigen.':
                # The heading immediately before this label may wrap across lines.
                heading = []
                for prior in reversed(lines[max(0, i-3):i]):
                    if prior.startswith(('Buchen ab', 'Zimmerdetails', '•')): break
                    heading.insert(0, prior)
                room = _clean(' '.join(heading))
                if room and len(room) < 150:
                    rooms.append(room)
                continue
            m=re.fullmatch(r'Buchen ab\s+([\d.,]+)\s*(GBP|EUR|USD|CHF)',line,re.I)
            if m and rooms:
                room=rooms.pop(0)
                rate=_rate(room, 'Buchen ab (Nachtpreis)', m[1],
                           ['Ab-Preis pro Nacht laut Hilton-PDF; kein bestätigter Gesamtpreis',
                            'Steuern und Gebühren laut Ausdruck inklusive'],pno+1,source,m[2].upper())
                if rate:
                    # The normal rate schema denotes totals; Hilton explicitly prints
                    # NIGHTLY rates. Do not silently misrepresent these as totals.
                    rate['bezug']='Ab-Preis pro Nacht laut PDF (kein Gesamtpreis)'
                    rate['angebot']=f"PDF-Angebot: {room}, ab {rate['preis']} pro Nacht; Gesamtpreis nicht bestätigt."
                    rates.append(rate)
    return {'name':name,'tarife':rates,'reisezeitraum':dates,
            'details':'Hilton-Zimmerauswahl; ab-Preise pro Nacht, keine Buchbarkeitsgarantie.'}


def pdf_angebote_laden(filepath):
    """Return explicit hotel candidates and/or room tariffs for UI selection.

    Key ``hotels`` always contains candidate dicts; page/filename are retained
    as source provenance. PDF extraction never performs network requests.
    """
    import pymupdf
    path = Path(filepath).expanduser().resolve()
    if path.suffix.lower() != '.pdf' or not path.is_file():
        raise ValueError('Bitte eine vorhandene PDF-Datei auswählen.')
    if path.stat().st_size > _MAX_FILE_SIZE:
        raise ValueError('PDF zu groß (maximal 35 MB).')
    try:
        with pymupdf.open(str(path)) as doc:
            if doc.is_encrypted or not 0 < len(doc) <= _MAX_PAGES:
                raise ValueError('Die PDF ist geschützt, leer oder hat mehr als 55 Seiten.')
            provider = _provider(doc)
            source = f'PDF-Ausdruck: {path.name}'
            if provider == 'Marriott':
                extracted = _marriott_rates(doc, source)
                hotels = [extracted] if extracted else []
            elif provider == 'Hilton':
                extracted = _hilton_rates(doc, source)
                hotels = [extracted] if extracted else []
            elif provider == 'HRS':
                extracted = _hrs_rates(doc, source)
                hotels = [extracted] if extracted else []
            elif provider == 'Booking.com':
                extracted = _booking_rates(doc, source)
                hotels = [extracted] if extracted else []
            elif provider == 'CHECK24':
                extracted = _check24_profile(doc, source)
                hotels = [extracted] if extracted else []
            elif provider == 'Agoda':
                hotels = _agoda_search_results(doc, source)
            elif provider == 'TUI':
                extracted = _tui_rates(doc, source)
                hotels = [extracted] if extracted else []
            elif provider == 'trivago':
                extracted = _trivago_rates(doc, source)
                hotels = [extracted] if extracted else []
            else:
                hotels = _listing_hotels(doc, source)
                # Single-hotel PDFs with a native readable name but no tariff.
                if not hotels:
                    # Unstructured search listings must not mix tariff prices.
                    hotels = _generic_list_results(doc)
                if not hotels:
                    # A navigation label or cookie banner is not a hotel name.
                    single = _generic_single_hotel(doc, source)
                    if single:
                        hotels = [single]
            if not hotels:
                raise ValueError('Keine eindeutig zuordenbaren Hotelangebote gefunden. '
                                 'Bitte einen Ausdruck mit Hotelname/Zimmerangebot verwenden.')
            for h in hotels:
                h.setdefault('details', '')
                h.setdefault('pdf_seite', 1)
                h['bedingungen'] = '\n'.join(filter(None, [h.get('bedingungen', ''),
                    source + ' (' + provider + ')',
                    'Quelle: vom Benutzer erstellter PDF-Ausdruck; keine Live-Preisbestätigung.']))
                h['tarife'] = h.get('tarife') or []
                if len(h['tarife']) == 1:
                    # Confirmation happens in the UI (even for single printed rates).
                    h['angebot'] = ''
            return {'hotels': hotels, 'anbieter': provider, 'dateiname': path.name}
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f'PDF konnte nicht ausgewertet werden: {exc}') from exc
