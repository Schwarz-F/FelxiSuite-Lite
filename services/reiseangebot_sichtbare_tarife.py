"""Konservative Tariferkennung aus sichtbaren HTML-Buchungskarten.

Nur separat benannte und mit einer expliziten Währung bepreiste Optionen
werden ausgegeben. Keine JavaScript-Interna, Login- oder Bot-Umgehung.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
import re

# Money is parsed locale-aware: 1.234,56 / 1,234.56 / 189,20 / 189.20.
# Do not mistake a room area, a date or a rating for a monetary amount.
_AMOUNT = re.compile(
    r'(?<![\w.,])(?:(?P<curr1>EUR|USD|GBP|CHF|€|\$|£)\s*'
    r'(?P<num1>\d{1,7}(?:[.,]\d{3})*(?:[.,]\d{2})?)'
    r'|(?P<num2>\d{1,7}(?:[.,]\d{3})*(?:[.,]\d{2})?)\s*'
    r'(?P<curr2>EUR|USD|GBP|CHF|€|\$|£))(?![\w.,])', re.I)
_EXPLICIT_TOTAL = re.compile(
    r'(?:gesamt(?:preis)?|total(?: price)?|für\s*\d+\s*nächte?'
    r'|for\s*\d+\s*nights?|preis\s+für\s+\d+\s+nächte?)', re.I)
_ROOM_HEADING = re.compile(
    r'\b(?:zimmer|room|suite|studio|apartment|doppelbett|twin|double|queen|king|family)\b', re.I)

_RATE_WORDS = re.compile(r'\b(hot\s*deal|flex(?:ibel|ible)?|spar(?:tarif|rate)?|'
                         r'frühstück|breakfast|non.refund|erstatt|tarif|rate|deal|'
                         r'angebot|stornier|inklusive|included)\b', re.I)
_CARD_HINT = re.compile(r'(?:^|[\s_-])(rate|tariff?|offer|deal)(?:[\s_-]|$)', re.I)
_BUTTON = re.compile(r'\b(auswählen|select|choose|buchen|book\s+now)\b', re.I)
_BASIS = re.compile(r'(?:preis\s+für\s+(\d+)\s+nächte?[, ]+\s*(\d+)\s+gäste|'
                    r'price\s+for\s+(\d+)\s+nights?[, ]+\s*(\d+)\s+guests?)', re.I)


def _parse_number(number: str):
    number = number.strip()
    if ',' in number and '.' in number:
        decimal_sep = ',' if number.rfind(',') > number.rfind('.') else '.'
        number = number.replace('.' if decimal_sep == ',' else ',', '')
        if decimal_sep == ',': number = number.replace(',', '.')
    elif ',' in number:
        number = number.replace(',', '.') if len(number.rsplit(',', 1)[1]) == 2 else number.replace(',', '')
    elif '.' in number and len(number.rsplit('.', 1)[1]) == 3:
        number = number.replace('.', '')
    try:
        value = Decimal(number)
        return value if value.is_finite() and 0 < value < 1_000_000 else None
    except InvalidOperation:
        return None


def _money(text: str):
    result = []
    for match in _AMOUNT.finditer(text):
        iso = {'€': 'EUR', '$': 'USD', '£': 'GBP'}
        cur = (match.group('curr1') or match.group('curr2')).upper()
        currency = iso.get(cur, cur)
        value = _parse_number(match.group('num1') or match.group('num2'))
        if value is not None:
            result.append((value, currency, match.start(), match.end()))
    return result


def _chosen_amount(text: str, amounts):
    # Several amounts in one rate are legitimate only if a distinctly labelled
    # TOTAL exists. A strikethrough price, coupon or nightly price is not a total.
    distinct = {(value, currency) for value, currency, _, _ in amounts}
    if len(distinct) == 1:
        return next(iter(distinct))
    explicit = []
    for value, currency, begin, end in amounts:
        left = text[max(0, begin - 48):begin]
        right = text[end:min(len(text), end + 22)]
        if (re.search(r'(?:gesamt(?:preis)?|total(?: price)?|\d+\s*nächte?\s*für|'
                      r'preis\s*für\s*\d+\s*nächte?(?:,?\s*\d+\s*gäste)?)'
                      r'\s*[:=–-]?\s*$', left, re.I)
                or re.match(r'\s*(?:gesamt|total)\b', right, re.I)):
            explicit.append((value, currency))
    return explicit[0] if explicit and len(set(explicit)) == 1 else None


def _card_to_rate(text: str, is_named_card: bool, room_hint: str = '', hotel_hint: str = ''):
    clean = re.sub(r'\s+', ' ', text).strip()
    if not clean or len(clean) > 2200:
        return None
    prices = _money(clean)
    chosen = _chosen_amount(clean, prices)
    if not chosen or not (_BUTTON.search(clean) or is_named_card):
        return None
    amount, currency = chosen
    parts = [re.sub(r'\s+', ' ', x).strip() for x in text.split('\n')]
    titles = [x for x in parts if 4 <= len(x) <= 125 and _RATE_WORDS.search(x)
              and not _AMOUNT.search(x) and not _BUTTON.search(x)]
    if not titles:
        return None
    title = titles[0]
    room = next((x for x in parts if 5 <= len(x) <= 120 and _ROOM_HEADING.search(x)
                 and not _RATE_WORDS.search(x) and not _AMOUNT.search(x)), '')
    if not room and _ROOM_HEADING.search(room_hint):
        room = room_hint
    stay = _BASIS.search(clean)
    if stay:
        nights = stay.group(1) or stay.group(3)
        guests = stay.group(2) or stay.group(4)
        basis = f'Gesamtpreis für {nights} Nächte, {guests} Gäste (Seitenangabe)'
    elif re.search(r'\b(?:gesamt(?:preis)?|total(?: price)?|\d+\s*nächte?\s*für)\b', clean, re.I):
        basis = 'Gesamtpreis laut Angebotskarte (Aufenthalt prüfen)'
    elif re.search(r'\b(?:je nacht|pro nacht|per night)\b', clean, re.I):
        basis = 'je Nacht (Seitenangabe)'
    else:
        basis = 'Bezugsgröße nicht eindeutig ausgewiesen'
    lines = []
    for pattern, label in (
        (r'kostenlose?\s+stornierung|free\s+cancellation', 'Kostenlose Stornierung laut Seite'),
        (r'nicht\s+erstattungsfähig|non.refund', 'Nicht erstattungsfähig'),
        (r'jetzt\s+bezahlen|pay\s+now', 'Jetzt bezahlen laut Seite'),
        (r'jetzt\s+buchen[, ]+später\s+zahlen|pay\s+later', 'Später zahlen laut Seite'),
        (r'frühstück\s+nicht\s+inbegriffen|breakfast\s+not\s+included', 'Frühstück nicht inbegriffen'),
        (r'(?<!nicht )frühstück\s+inbegriffen|(?<!not )breakfast\s+included', 'Frühstück inbegriffen'),
        (r'(?:steuern\s+und\s+gebühren|taxes\s+and\s+fees)\s+(?:inklusive|enthalten|included)', 'Steuern/Gebühren inklusive laut Seite'),
    ):
        if re.search(pattern, clean, re.I):
            lines.append(label)
    if 'Frühstück nicht inbegriffen' in lines and 'Frühstück inbegriffen' in lines:
        lines.remove('Frühstück inbegriffen')
    price = f'{amount:.2f} {currency}'
    return {
        'name': title[:150], 'zimmer': room[:150], 'preis': price, 'bezug': basis,
        'bedingungen': '\n'.join(lines),
        'angebot': (f'Sichtbares Webseitenangebot: {price} ({basis}). '
                    'Unverifizierter Schnappschuss, keine bestätigte Buchbarkeit.'),
        'url': '', 'hotel': hotel_hint[:150],
    }


class _TarifKarten(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.cards = []
        self.hidden = 0
        # Exclude genuine hidden DOM subtrees (not merely script/style).
        # Booking sites commonly ship old/stale rates in hidden templates.
        self._skip_tags = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        void_tags = {'meta', 'link', 'input', 'img', 'hr', 'br', 'source', 'wbr', 'area', 'base', 'embed', 'param'}
        if self._skip_tags:
            if tag not in void_tags:
                self._skip_tags.append(tag)
            return
        style = (attrs.get('style') or '').replace(' ', '').lower()
        classes = set((attrs.get('class') or '').lower().split())
        if (tag == 'template' or 'hidden' in attrs or 'inert' in attrs
                or (attrs.get('aria-hidden') or '').lower() == 'true'
                or 'display:none' in style or 'visibility:hidden' in style
                or 'hidden' in classes):
            if tag not in void_tags:
                self._skip_tags.append(tag)
            return
        if tag in ('script', 'style', 'noscript'):
            self.hidden += 1
        if tag in ('div', 'section', 'article', 'li'):
            hint = ' '.join((attrs.get('class') or '', attrs.get('id') or '',
                             attrs.get('data-testid') or ''))
            self.stack.append([tag, hint, [], False])
        elif tag in ('br', 'p', 'h2', 'h3', 'h4') and self.stack:
            self.stack[-1][2].append('\n')

    def handle_data(self, data):
        if not self.hidden and self.stack and data.strip():
            self.stack[-1][2].append(data[:500])

    def handle_endtag(self, tag):
        if self._skip_tags:
            # Malformed HTML cannot expose stale hidden tariffs by accident.
            for i in range(len(self._skip_tags)-1, -1, -1):
                if self._skip_tags[i] == tag:
                    del self._skip_tags[i:]
                    break
            return
        if tag in ('script', 'style', 'noscript') and self.hidden:
            self.hidden -= 1
        if tag not in ('div', 'section', 'article', 'li') or not self.stack:
            return
        # Ignore malformed nested markup instead of accidentally merging rates.
        if self.stack[-1][0] != tag:
            return
        _, hint, pieces, _ = self.stack.pop()
        text = '\n'.join(pieces)
        room_hint = ''
        if self.stack:
            # The room heading often is a sibling preceding a rate card.
            # Only reuse a clear heading in the same immediate room container.
            prefix = '\n'.join(self.stack[-1][2])
            for candidate in reversed(prefix.splitlines()):
                candidate = candidate.strip()
                if (5 <= len(candidate) <= 120 and _ROOM_HEADING.search(candidate)
                        and not _AMOUNT.search(candidate) and not _RATE_WORDS.search(candidate)):
                    room_hint = candidate
                    break
        hotel_hint = ''
        for ancestor in reversed(self.stack):
            ancestor_hint = ancestor[1]
            if re.search(r'(?:^|[-_\s])hotel(?:$|[-_\s])', ancestor_hint, re.I):
                ancestor_lines = '\n'.join(ancestor[2]).splitlines()
                hotel_hint = next((x.strip() for x in ancestor_lines
                                   if 5 <= len(x.strip()) <= 130
                                   and not _AMOUNT.search(x)), '')
                break
        if len(text) < 2500 and len(self.cards) < 500:
            self.cards.append((text, bool(_CARD_HINT.search(hint)), room_hint, hotel_hint))
        if self.stack:
            self.stack[-1][2].append(text[:2400])


def tarife_aus_sichtbarem_html(html: str) -> list[dict]:
    """Extract explicitly priced *separate* DOM cards, not hotel-wide ranges."""
    if not isinstance(html, str):
        return []
    parser = _TarifKarten()
    parser.feed(html[:1_500_000])
    seen = set()
    rates = []
    # Candidate children close before parents; prefer smallest self-contained card.
    for text, hint, room, hotel in parser.cards:
        rate = _card_to_rate(text, hint, room, hotel)
        if not rate:
            continue
        key = (rate['name'].casefold(), rate.get('hotel', '').casefold(), rate['zimmer'].casefold(), rate['preis'], rate['bezug'], rate['bedingungen'])
        if key in seen:
            continue
        seen.add(key)
        rates.append(rate)
        if len(rates) >= 40:
            break
    return rates
