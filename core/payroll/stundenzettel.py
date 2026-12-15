"""Monatlicher Stundenzettel nach der Struktur des DATEV-Beispiels.

DATEV-Logos und -Markenzeichen werden bewusst nicht übernommen.
Zeit- und Abwesenheitsdaten stammen ausschließlich aus vorhandenen
Personalbuchungen, unvollständige Stempelungen bleiben gekennzeichnet.
"""
from __future__ import annotations

import calendar
import io
from datetime import date, datetime, timedelta

from core.payroll import daten, zeitregeln

KUERZEL = {'krank': 'K', 'urlaub': 'U', 'unbezahlt': 'UU',
           'feiertag': 'F', 'stundenweise_abwesend': 'SA',
           'ueberstundenabbau': 'SU'}


def _datum(wert):
    try:
        return date.fromisoformat(str(wert)[:10])
    except (ValueError, TypeError):
        return None


def monat_aufbereiten(mitarbeiter, jahr, monat, zeiten=None, antraege=None,
                     feiertage=None):
    """Alle Kalendertage und Monatssumme; mehrere Buchungen werden addiert."""
    jahr, monat = int(jahr), int(monat)
    if not 2000 <= jahr <= 2100 or not 1 <= monat <= 12:
        raise ValueError('Ungültiger Monat für den Stundenzettel.')
    persnr = str(mitarbeiter.get('persnr') or '')
    if not persnr:
        raise ValueError('Mitarbeiter ohne Personalnummer')
    zeiten = daten.load_zeiten() if zeiten is None else zeiten
    antraege = daten.load_antraege() if antraege is None else antraege
    ft = {_datum(f.get('datum') if isinstance(f, dict) else f)
          for f in (feiertage or [])}
    tage = []
    summe = 0.0
    for day in range(1, calendar.monthrange(jahr, monat)[1] + 1):
        tag = date(jahr, monat, day)
        tagiso = tag.isoformat()
        buchungen = [z for z in zeiten if str(z.get('persnr')) == persnr
                     and _datum(z.get('datum')) == tag and
                     (z.get('typ') or 'arbeit') == 'arbeit']
        beginn = ', '.join(str(z.get('von') or '')[:5] for z in buchungen
                          if z.get('von'))
        ende = ', '.join(str(z.get('bis') or '')[:5] for z in buchungen
                        if z.get('bis'))
        pause = sum(max(0, int(float(z.get('pause_min') or 0)))
                    for z in buchungen)
        netto = round(sum(zeitregeln.netto_stunden(z) for z in buchungen
                          if z.get('bis')), 2)
        summe += netto
        codes = set()
        if tag in ft:
            codes.add('F')
        for a in antraege:
            if str(a.get('persnr')) != persnr or a.get('status') != 'genehmigt':
                continue
            von, bis = _datum(a.get('von')), _datum(a.get('bis'))
            if von and bis and von <= tag <= bis:
                code = KUERZEL.get(a.get('typ'))
                if code:
                    codes.add(code)
        bemerkung = '; '.join(str(z.get('notiz') or '').strip() for z in buchungen
                               if z.get('notiz'))
        if any(not z.get('bis') for z in buchungen):
            bemerkung = (bemerkung + '; ' if bemerkung else '') + 'Offene Buchung'
        erfasst = sorted({str(z.get('erstellt') or z.get('aufgezeichnet_am') or '')[:10]
                          for z in buchungen if z.get('erstellt') or z.get('aufgezeichnet_am')})
        tage.append({'tag': day, 'datum': tagiso, 'beginn': beginn,
                     'ende': ende, 'pause': f'{pause} Min.' if buchungen else '',
                     'dauer': netto if buchungen else None,
                     'kuerzel': ', '.join(sorted(codes)),
                     'aufgezeichnet_am': ', '.join(erfasst),
                     'bemerkung': bemerkung})
    return {'mitarbeiter': mitarbeiter, 'jahr': jahr, 'monat': monat,
            'tage': tage, 'summe': round(summe, 2)}


def pdf_bytes(monatsdaten, firma=''):
    """Eine druckbare A4-Seite mit Tagesraster, Legende und Unterschriften."""
    from reportlab.pdfgen import canvas
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.colors import HexColor
    from reportlab.pdfbase.pdfmetrics import stringWidth
    puffer = io.BytesIO()
    c = canvas.Canvas(puffer, pagesize=A4)
    breite, hoehe = A4
    dark = HexColor('#202c30')
    grey = HexColor('#edf0f0')
    c.setTitle('Stundenzettel %02d/%04d' % (monatsdaten['monat'], monatsdaten['jahr']))
    m = monatsdaten['mitarbeiter']
    c.setFont('Helvetica-Bold', 13)
    c.drawString(38, hoehe - 42, 'SORTWARE  |  STUNDENZETTEL')
    c.setFont('Helvetica', 8)
    c.drawString(38, hoehe - 64, 'Firma: %s' % str(firma or '___________________')[:65])
    name = m.get('name') or (str(m.get('vorname') or '') + ' ' + str(m.get('nachname') or '')).strip()
    c.drawString(38, hoehe - 79, 'Mitarbeiter: %s' % name[:68])
    c.drawString(38, hoehe - 94, 'Pers.-Nr.: %s' % str(m.get('persnr') or ''))
    c.drawRightString(breite - 38, hoehe - 94,
                      'Monat/Jahr: %02d/%04d' % (monatsdaten['monat'], monatsdaten['jahr']))
    x0, x1 = 38, breite - 38
    widths = [34, 60, 54, 60, 50, 39, 72, x1-x0-369]
    heads = ['Tag', 'Beginn', 'Pause', 'Ende', 'Dauer', '*', 'Erfasst am', 'Bemerkungen']
    # Check column width consistency exactly to end of page.
    widths[-1] = x1 - x0 - sum(widths[:-1])
    y = hoehe - 118
    h = 17
    c.setFillColor(dark)
    c.rect(x0, y-h, x1-x0, h, fill=1, stroke=0)
    c.setFillColorRGB(1, 1, 1)
    c.setFont('Helvetica-Bold', 8)
    x = x0
    for w, label in zip(widths, heads):
        c.drawString(x+3, y-12, label)
        x += w
    for pos, row in enumerate(monatsdaten['tage']):
        y -= h
        if pos % 2 == 1:
            c.setFillColor(grey)
            c.rect(x0, y-h, x1-x0, h, fill=1, stroke=0)
        c.setStrokeColor(HexColor('#a7adaf'))
        c.line(x0, y-h, x1, y-h)
        c.setFillColor(dark)
        c.setFont('Helvetica', 7)
        values = [str(row['tag']), row['beginn'], row['pause'], row['ende'],
                  ('%.2f' % row['dauer']) if row['dauer'] is not None else '',
                  row['kuerzel'], row['aufgezeichnet_am'], row['bemerkung']]
        x = x0
        for w, value in zip(widths, values):
            text = str(value or '')
            while text and stringWidth(text, 'Helvetica', 7) > w-6:
                text = text[:-1]
            if text != str(value or ''):
                text = text[:-1] + '..' if len(text) > 2 else '..'
            c.drawString(x+3, y-12, text)
            x += w
    x = x0
    c.setStrokeColor(HexColor('#a7adaf'))
    for w in widths:
        c.line(x, hoehe-118, x, y-h)
        x += w
    c.line(x1, hoehe-118, x1, y-h)
    c.setFont('Helvetica-Bold', 9)
    c.drawRightString(x1, y-34, 'Summe: %.2f Stunden' % monatsdaten['summe'])
    c.setFont('Helvetica', 8)
    c.line(55, y-88, 260, y-88)
    c.line(320, y-88, 535, y-88)
    c.drawString(55, y-100, 'Datum / Unterschrift Mitarbeiter')
    c.drawString(320, y-100, 'Datum / Unterschrift Arbeitgeber')
    c.setFont('Helvetica-Bold', 7)
    c.drawString(38, y-127, '* Abwesenheitskuerzel:')
    c.setFont('Helvetica', 7)
    c.drawString(38, y-139, 'K = Krank   U = Urlaub   UU = unbezahlter Urlaub   F = Feiertag')
    c.drawString(38, y-150, 'SA = stundenweise abwesend   SU = stundenweiser Urlaub / Freizeitausgleich')
    c.setFont('Helvetica', 7)
    c.drawRightString(breite-38, 19, 'Sortware - Stundennachweis | %02d/%04d' %
                      (monatsdaten['monat'], monatsdaten['jahr']))
    c.save()
    return puffer.getvalue()
