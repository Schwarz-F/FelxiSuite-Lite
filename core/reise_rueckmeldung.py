"""Unverbindliche Kunden-Rückmeldungen zu Reiseplanungen per E-Mail.

Die Links erzeugen nur vorbereitete E-Mails (mailto:). Das ist bewusst
keine Buchung, Vertragsannahme oder Bestätigung des Reiseanbieters. Für
verbindliche Reiseverträge gilt ausschließlich core.reisevertrag.
"""
from __future__ import annotations

from email.utils import parseaddr
from html import escape
from urllib.parse import quote

from core.reiseoptionen import hotel_ids

RUECKMELDUNGEN = {
    'zusage': 'Zusage',
    'absage': 'Absage',
    'aenderung': 'Änderungswunsch',
}

STANDARD_LABELS = {
    'zusage': 'Zusage / Reiseplanung gefällt mir',
    'absage': 'Absage',
    'aenderung': 'Änderungswunsch',
}


def _mailadresse(adresse):
    """Nur eine syntaktisch einfache einzelne Reply-Adresse verwenden."""
    adresse = str(adresse or '').strip()
    _, parsed = parseaddr(adresse)
    if (not adresse or adresse != parsed or adresse.count('@') != 1
            or any(c.isspace() or ord(c) < 32 for c in adresse)
            or '?' in adresse or '#' in adresse or '&' in adresse):
        return ''
    local, domain = adresse.rsplit('@', 1)
    return adresse if local and '.' in domain and not domain.startswith('.') else ''


def antwortadresse(record, cfg=None):
    """Konfigurationsvorgabe vor dem ausstellenden Unternehmens-Snapshot."""
    cfg = cfg or {}
    firma = record.get('firma_snapshot') or {}
    for adresse in (cfg.get('email_rueckmeldung_antwortadresse'),
                    firma.get('email'), firma.get('e_mail'), firma.get('mail'),
                    firma.get('kontakt_email')):
        if adresse and (geprueft := _mailadresse(adresse)):
            return geprueft
    return ''


def _mailto(adresse, nummer, aktion, hotel=None):
    betreff = f'Reiseplanung {nummer} – {aktion}'
    zeilen = [f'Reiseplanung: {nummer}', f'Rückmeldung: {aktion}']
    if hotel:
        zeilen.append(f'Gewählte Hoteloption: {hotel}')
    zeilen.extend(['', 'Meine Nachricht / Änderungswünsche:', '', '',
                   'Hinweis: Dies ist eine unverbindliche Rückmeldung zur Planung, '
                   'keine kostenpflichtige Buchung.'])
    body = '\r\n'.join(zeilen)
    return (f'mailto:{quote(adresse, safe="@")}'
            f'?subject={quote(betreff, safe="")}'
            f'&body={quote(body, safe="")}')


def antwort_links(record, cfg=None):
    """Antwortoptionen, auch bei beliebig vielen Hotelalternativen."""
    cfg = cfg or {}
    adresse = antwortadresse(record, cfg)
    if not adresse:
        return []
    nummer = str(record.get('rechnungsnummer') or '').strip()
    if not nummer:
        return []
    values = record.get('formular_werte') or {}
    hotels = hotel_ids(values)
    labels = cfg.get('email_rueckmeldung_labels') or {}
    def label(code):
        text = str(labels.get(code) or STANDARD_LABELS[code]).strip()
        return text[:120] or STANDARD_LABELS[code]
    links = []
    if len(hotels) > 1:
        for nr in hotels:
            name = str(values.get(f'hotel{nr}.name') or '').strip()
            titel = f'Option {nr}' + (f' – {name}' if name else '')
            links.append((f'{label("zusage")}: {titel}',
                          _mailto(adresse, nummer, 'Zusage', titel)))
    else:
        links.append((label('zusage'), _mailto(adresse, nummer, 'Zusage')))
    links.extend([
        (label('absage'), _mailto(adresse, nummer, 'Absage')),
        (label('aenderung'), _mailto(adresse, nummer, 'Änderungswunsch')),
    ])
    return links


def rueckmeldung_fuer_mail(record, cfg, body):
    """Text- und HTML-Fassung mit identischen Antwortmöglichkeiten.

    Kein externer Tracking-Dienst, keine erfundene Buchungsbestätigung.
    """
    body = str(body or '')
    if (record.get('typ') != 'Reiseplanung'
            or not (cfg or {}).get('email_rueckmeldung_aktiv', True)):
        return body, None
    links = antwort_links(record, cfg)
    if links:
        hinweis = ('Bitte wählen Sie eine der Antwortmöglichkeiten. Ihr E-Mail-Programm '
                   'öffnet eine vorbereitete Nachricht, die Sie noch absenden müssen. '
                   'Ihre Rückmeldung ist unverbindlich und löst keine Buchung aus.')
        plain = body + '\n\n' + hinweis + '\n\n' + '\n'.join(
            f'{titel}: {link}' for titel, link in links)
        html = (f'<div>{escape(body).replace(chr(10), "<br>")}</div>'
                f'<p>{escape(hinweis)}</p>'
                + ''.join(f'<p><a href="{escape(link, quote=True)}" '
                          f'style="display:inline-block;padding:9px 13px;'
                          f'border:1px solid #256d58;text-decoration:none;'
                          f'color:#14513c;font-weight:bold">{escape(titel)}</a></p>'
                          for titel, link in links))
        return plain, html
    # Kein bekanntes Reply-Postfach: normales Antworten bleibt zuverlässig.
    hinweis = ('Bitte antworten Sie direkt auf diese E-Mail und schreiben Sie '
               '„Zusage“, „Absage“ oder „Änderungswunsch“ sowie ggf. '
               'die gewünschte Hoteloption dazu. Eine Zusage zur Planung '
               'ist keine verbindliche Buchung.')
    plain = body + '\n\n' + hinweis
    return plain, f'<div>{escape(body).replace(chr(10), "<br>")}</div><p>{escape(hinweis)}</p>'
