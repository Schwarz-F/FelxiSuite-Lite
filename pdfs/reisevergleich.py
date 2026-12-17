"""Native ReportLab travel comparison, fed by the same hotel snapshots as Word.

Used only for the built-in Reiseplanung layout. A user-selected custom Word
layout or a configured ReportLab designer document keeps precedence.
"""
from __future__ import annotations

import base64
from html import escape
from xml.sax.saxutils import quoteattr
from io import BytesIO
from pathlib import Path
from urllib.parse import urlparse

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import (
    SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak,
    Image, KeepTogether,
)

from core.reisevergleich import hotelangebote, kurzzeitraum, kurzleistungen, _display_date
from core.reisezusatzleistungen import zusatzleistungen
from core.reisegesamtpreis import gesamtkalkulation, hotelgesamtpreis

GREEN = colors.HexColor('#1B6848')
INK = colors.HexColor('#23342D')
MUTED = colors.HexColor('#697970')
SAGE = colors.HexColor('#E8F1EC')
STRIPE = colors.HexColor('#F5F8F6')


def safe(value):
    return escape(str(value or ''))


def _image(raw):
    if not isinstance(raw, str) or not raw.startswith(('data:image/png;base64,', 'data:image/jpeg;base64,')):
        return None
    if len(raw) > 8_000_000:
        return None
    try:
        from PIL import Image as PILImage
        blob = base64.b64decode(raw.split(',', 1)[1], validate=True)
        pil = PILImage.open(BytesIO(blob))
        if pil.width * pil.height > 25_000_000:
            return None
        width = min(188, 150 * pil.width / max(pil.height, 1))
        height = width * pil.height / max(pil.width, 1)
        return Image(BytesIO(blob), width=width, height=min(height, 150))
    except Exception:
        return None


def build_reisevergleich_pdf(path, *, company=None, recipient=None, meta=None, record=None,
                              verbindliches_angebot=None):
    company, recipient, meta, record = company or {}, recipient or {}, meta or {}, record or {}
    values = record.get('formular_werte') or {}
    hotels = hotelangebote(values)
    extras = zusatzleistungen(values)
    reisesumme = gesamtkalkulation(values) if verbindliches_angebot is None else None
    heading = ParagraphStyle('travelHeading', fontName='Helvetica-Bold', fontSize=12, leading=15, textColor=INK, spaceAfter=8)
    subtitle = ParagraphStyle('travelSubtitle', fontName='Helvetica', fontSize=13, leading=16, textColor=GREEN, spaceAfter=8)
    section = ParagraphStyle('travelSection', fontName='Helvetica-Bold', fontSize=13, leading=16, textColor=GREEN, spaceBefore=15, spaceAfter=7)
    body = ParagraphStyle('travelBody', fontName='Helvetica', fontSize=8.5, leading=12, textColor=INK, spaceAfter=5)
    small = ParagraphStyle('travelSmall', parent=body, fontSize=7.3, leading=10, textColor=MUTED)
    cell = ParagraphStyle('travelCell', parent=body, fontSize=7.5, leading=10, spaceAfter=0)
    cell_bold = ParagraphStyle('travelCellBold', parent=cell, fontName='Helvetica-Bold', textColor=INK)
    cell_head = ParagraphStyle('travelTableHead', parent=cell, fontSize=7, fontName='Helvetica-Bold', textColor=GREEN)
    right = ParagraphStyle('travelRight', parent=cell, alignment=TA_RIGHT)
    label = ParagraphStyle('travelLabel', parent=small, fontName='Helvetica-Bold', fontSize=7, textColor=GREEN)
    story = []
    P = lambda v, st=body: Paragraph(safe(v).replace('\n','<br/>'), st)
    short = lambda v, length=175: str(v or '').strip()[:length]
    from integrations.reportlab_designer.vendor.document_header import draw_header, header_layout
    from integrations.reportlab_designer.vendor.sortware_bindings import bild_quelle

    company_name = company.get('name') or company.get('profil_name') or 'Reiseplanung'
    company_address = [v for v in company.get('adresse_zeilen', []) or [] if v]
    recipient_address = [v for v in recipient.get('adresse_zeilen', []) or [] if v]
    header = {
        '_output': record.get('ausgabe') or {},
        'file': bild_quelle('firma.logo', {'firma': company}),
        'company_text': '<br/>'.join(map(safe, [company_name, *company_address, company.get('kontakt')])),
        'recipient_text': '<br/>'.join(map(safe, [recipient.get('name'), *recipient_address])),
        'sender_text': ' · '.join(map(safe, [company_name, *company_address])),
        'details_text': '<br/>'.join(safe(line) for line in (
            f"{meta.get('nummer_label') or 'Planungs-Nr.'}: {meta['nummer']}" if meta.get('nummer') else '',
            f"Datum: {meta['datum']}" if meta.get('datum') else '')),
    }
    _, top = header_layout(header, *A4)
    doc = SimpleDocTemplate(path if hasattr(path, 'write') else str(path), pagesize=A4,
                            leftMargin=42, rightMargin=42, topMargin=top,
                            bottomMargin=45,
                            title=('Verbindliches Reiseangebot' if verbindliches_angebot
                                   else 'Reiseplanung – Hotelvergleich'))
    usable = A4[0] - 84
    story.append(P('VERBINDLICHES REISEANGEBOT' if verbindliches_angebot
                   else 'REISEPLANUNG  /  HOTELVERGLEICH', label))
    story.append(P('Ihre Reise – verbindliches Angebot' if verbindliches_angebot
                   else 'Ihre Reise im Vergleich', heading))
    story.append(P(values.get('reise.ziel', ''), subtitle))

    travel_info = [
        ['REISEZEIT', 'REISENDE'],
        [f'{_display_date(values.get("reise.beginn")) or "–"} – {_display_date(values.get("reise.ende")) or "–"}', values.get('reise.reisende', '') or 'Nicht angegeben'],
        ['REISEZIEL', 'BUDGET / WÜNSCHE'],
        [values.get('reise.ziel', '') or 'Nicht angegeben', short(values.get('reise.budget', ''), 130) or 'Nicht angegeben'],
    ]
    facts = Table([[P(v, label if r%2==0 else cell) for v in row] for r,row in enumerate(travel_info)],
                  colWidths=[usable/2]*2, hAlign='LEFT')
    facts.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,-1),STRIPE),('TOPPADDING',(0,0),(-1,-1),7),
                               ('BOTTOMPADDING',(0,0),(-1,-1),6),('LEFTPADDING',(0,0),(-1,-1),10),
                               ('RIGHTPADDING',(0,0),(-1,-1),10)]))
    story.append(Spacer(1, 11))
    story.append(facts)
    if verbindliches_angebot:
        from core.reisevertrag import geld, zahlungsinfo
        story.append(P('Verbindlicher Gesamtpreis', section))
        story.append(P(geld(verbindliches_angebot['preis'], verbindliches_angebot['waehrung']), heading))
        story.append(P('Verbindlich sind die im Abschnitt „Verbindliche Reiseleistungen und Bedingungen“ '
                       'ausdrücklich beschriebenen Leistungen und der dort vereinbarte Preis. '
                       'Weitere Planungspositionen oder Anbieterpreise sind nur zur Information aufgeführt.', small))
        story.append(P('Gültig bis einschließlich ' + verbindliches_angebot['gueltig_bis'], label))
        story.append(P(zahlungsinfo(verbindliches_angebot), body))
    else:
        # Trip total is separate from the hotel's individual quoted total.
        # It uses one selected hotel plus only unambiguous total-priced services.
        story.append(P('Gesamtpreis der Reise', section))
        story.append(P(reisesumme['gesamtpreis'], heading))
        if reisesumme['grundlage']:
            story.append(P('Berechnungsgrundlage: ' + reisesumme['grundlage'], small))
        if reisesumme['teilbetrag']:
            story.append(P('Bekannter Teilbetrag: ' + reisesumme['teilbetrag'], small))
        story.append(P(reisesumme['hinweis'], small))
        if reisesumme.get('szenarien'):
            scenario_rows = [[P(v, cell_head) for v in ('OPTION', 'HOTELKOSTEN', 'REISEKOSTEN INKL. ZUSATZLEISTUNGEN')]]
            for scenario in reisesumme['szenarien']:
                scenario_rows.append([
                    P(f"{scenario['nummer']} · {scenario['hotel']}", cell),
                    P(scenario['hotelpreis'], cell),
                    P(scenario['gesamtpreis'], cell_bold),
                ])
            scenario_table = Table(scenario_rows, colWidths=[175, 112, usable - 287], repeatRows=1, hAlign='LEFT')
            scenario_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), SAGE),
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('LINEBELOW', (0, 0), (-1, 0), 0.6, GREEN),
                ('LEFTPADDING', (0, 0), (-1, -1), 7),
                ('RIGHTPADDING', (0, 0), (-1, -1), 7),
                ('TOPPADDING', (0, 0), (-1, -1), 7),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 7),
            ]))
            story.append(Spacer(1, 7))
            story.append(scenario_table)
            for scenario in reisesumme['szenarien']:
                if scenario['hinweis']:
                    story.append(P(f"Option {scenario['nummer']}: {scenario['hinweis']}", small))

    story.append(P('Hotelangebote auf einen Blick', section))
    story.append(P(
        'Die nachfolgenden Hotelangaben stammen aus der Reiseplanung. Vertragsinhalt ist nur, '
        'was unter „Verbindliche Reiseleistungen und Bedingungen“ vereinbart wurde.'
        if verbindliches_angebot else
        'Die Preise und Leistungen gelten nur für die jeweils angezeigten Zimmer und Reisedaten. Alle Angebote sind vor der Buchung beim Anbieter zu bestätigen.',
        small))

    rows = [[P(t, cell_head) for t in ('HOTEL / ZIMMER','REISEZEIT','LEISTUNGEN','PRO NACHT','GESAMT HOTEL')]]
    for h in hotels:
        hotel_and_room = h['name']
        if h['zimmer']:
            hotel_and_room += '\n' + h['zimmer']
        if h['tarif']:
            hotel_and_room += '\n' + h['tarif']
        rows.append([P(short(hotel_and_room, 150), cell_bold), P(kurzzeitraum(h), cell),
                     P(short(kurzleistungen(h), 120), cell), P(h['nachtpreis'] or '–', right),
                     P(hotelgesamtpreis(values, h)['anzeige'], cell_bold)])
    if not hotels:
        rows.append([P('Noch keine Hotelangebote eingetragen', cell)]+[P('–',cell)]*4)
    matrix = Table(rows, colWidths=[143,100,120,65,usable-428], repeatRows=1, hAlign='LEFT')
    matrix_style = [('BACKGROUND',(0,0),(-1,0),SAGE),('VALIGN',(0,0),(-1,-1),'TOP'),
                    ('LINEBELOW',(0,0),(-1,0),0.6,GREEN),('LEFTPADDING',(0,0),(-1,-1),7),
                    ('RIGHTPADDING',(0,0),(-1,-1),6),('TOPPADDING',(0,0),(-1,-1),7),
                    ('BOTTOMPADDING',(0,0),(-1,-1),8)]
    for i in range(2,len(rows),2):
        matrix_style.append(('BACKGROUND',(0,i),(-1,i),STRIPE))
    matrix.setStyle(TableStyle(matrix_style))
    story.append(Spacer(1,8))
    story.append(matrix)
    story.append(Spacer(1,9))
    story.append(P('Hinweis: Abweichende Reisedaten, Leistungsumfänge oder Preisgrundlagen machen Angebote nur eingeschränkt vergleichbar.', small))

    if extras:
        story.append(P('Weitere Reiseleistungen', section))
        story.append(P('Flüge, Transfers, Mietwagen und Aktivitäten sind getrennte Angebote. '
                       'Ein Hotelpreis enthält diese Positionen nur, wenn es ausdrücklich angegeben ist.', small))
        heads = ('ART / LEISTUNG', 'ZEIT / ORT', 'ANBIETER', 'PREIS', 'STATUS')
        rows_extra = [[P(h, cell_head) for h in heads]]
        for extra in extras:
            place = ' – '.join(v for v in (extra['von'], extra['nach']) if v)
            time_and_place = extra['zeitraum'] + (('\n' + place) if place else '')
            rows_extra.append([
                P(short(extra['art'] + ' · ' + extra['titel'], 135), cell_bold),
                P(short(time_and_place, 135), cell),
                P(short(extra['anbieter'] or '–', 85), cell),
                P(short(extra['preis_anzeige'], 90), cell_bold),
                P(short(extra['status'], 70), cell),
            ])
        service_table = Table(rows_extra, colWidths=[125, 129, 82, 100, usable - 436],
                              repeatRows=1, hAlign='LEFT')
        service_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), SAGE),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LINEBELOW', (0, 0), (-1, 0), 0.6, GREEN),
            ('LEFTPADDING', (0, 0), (-1, -1), 6),
            ('RIGHTPADDING', (0, 0), (-1, -1), 5),
            ('TOPPADDING', (0, 0), (-1, -1), 7),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 7),
        ]))
        story.append(service_table)
        for extra in extras:
            if not any((extra['details'], extra['bedingungen'], extra['notiz'],
                        extra['flugnummer'], extra['gepaeck'], extra['fahrzeug'],
                        extra['kaution'], extra['treffpunkt'], extra['link'])):
                continue
            story.append(P(extra['art'] + ': ' + extra['titel'], label))
            for key, title in (
                ('flugnummer', 'Flugnummer'), ('gepaeck', 'Gepäck'),
                ('fahrzeug', 'Fahrzeug'), ('kaution', 'Kaution'),
                ('treffpunkt', 'Treffpunkt'), ('details', 'Leistungen'),
                ('bedingungen', 'Bedingungen'), ('notiz', 'Hinweise'),
            ):
                if extra.get(key):
                    story.append(P(title + ': ' + short(extra[key], 450), small))
            if urlparse(extra['link']).scheme in ('https', 'http') and urlparse(extra['link']).hostname:
                story.append(Paragraph('<link href="' + escape(extra['link'], quote=True)
                                       + '" color="#1B6848">Leistung beim Anbieter ansehen</link>', small))
        story.append(P('Preise unterschiedlicher Währungen und Preisgrundlagen werden nicht automatisch addiert.', small))

    if hotels:
        story.append(PageBreak())
        story.append(P('DIE HOTELOPTIONEN IM DETAIL', label))
        for h in hotels:
            elements = []
            elements.append(P(f'{h["number"]}  ·  {h["name"]}', section))
            if h['anbieter']:
                elements.append(P('Anbieter: ' + h['anbieter'], small))
            picture = _image(h['foto'])
            if picture:
                elements.append(picture)
                if h['foto_quelle']:
                    elements.append(P('Bildquelle: ' + short(h['foto_quelle'], 200), small))
                elements.append(Spacer(1,5))
            detail_rows = [
                [P('ZEITRAUM',label), P('PREIS PRO NACHT',label)],
                [P(kurzzeitraum(h),cell), P(h['nachtpreis'] or '–',cell_bold)],
                [P('ZIMMER / TARIF',label), P('GESAMTPREIS',label)],
                [P(short((h['zimmer'] + (' / ' + h['tarif'] if h['tarif'] else '')) or 'Nicht angegeben', 160),cell),
                 P(hotelgesamtpreis(values, h)['anzeige'], cell_bold)],
            ]
            data=Table(detail_rows, colWidths=[usable*.58,usable*.42],hAlign='LEFT')
            data.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,-1),SAGE),
                                      ('LEFTPADDING',(0,0),(-1,-1),10),('RIGHTPADDING',(0,0),(-1,-1),10),
                                      ('TOPPADDING',(0,0),(-1,-1),5),('BOTTOMPADDING',(0,0),(-1,-1),6)]))
            elements.append(data)
            elements.append(Spacer(1,6))
            elements.append(P(kurzleistungen(h), ParagraphStyle('features',parent=body,textColor=GREEN)))
            if h['adresse']:
                elements.append(P(short(h['adresse'],230),small))
            if h['kurzbeschreibung']:
                elements.append(P(short(h['kurzbeschreibung'],350), body))
            elements.append(P('Preisstatus: '+h['preis_status'],small))
            if h['steuern_gebuehren']:
                elements.append(P('Steuern / Gebühren: '+h['steuern_gebuehren'],small))
            if h['legacy_preisinfo']:
                elements.append(P('Ältere Preisangabe (Preisbasis unklar): ' + short(h['legacy_preisinfo'], 150), small))
            if h['personenpreis']:
                elements.append(P('Preis pro Person: '+h['personenpreis'],small))
            if h['referenzpreis']:
                elements.append(P('Referenzpreis (Preisbasis prüfen): '+h['referenzpreis'],small))
            link = h['link']
            if urlparse(link).scheme in ('https','http') and urlparse(link).hostname:
                elements.append(Paragraph(f'<link href="{escape(link,quote=True)}" color="#1B6848">Angebot beim Anbieter öffnen</link>',small))
            story.extend(elements)
            story.append(Spacer(1,7))
    if values.get('reise.ablauf'):
        story.append(P('Reiseablauf',section))
        story.append(P(short(values.get('reise.ablauf'),2500),body))
    if values.get('reise.anreise'):
        story.append(P('Anreise und Transfers',section))
        story.append(P(short(values.get('reise.anreise'),1400),body))
    if values.get('reise.hinweise'):
        hinweise = str(values['reise.hinweise'])
        if verbindliches_angebot:
            # Vorgabetext der unverbindlichen Planung ist im Vertrag sachlich
            # widersprüchlich; alle übrigen eigenen Hinweise bleiben erhalten.
            hinweise = hinweise.replace(
                'Unverbindliche Reiseplanung. Preise und Verfügbarkeit sind für den gewünschten '
                'Reisezeitraum vor Buchung zu bestätigen. Es wurde keine Buchung ausgelöst.', '').strip()
        if hinweise:
            story.append(P(short(hinweise, 800), small))
    story.append(Spacer(1,10))
    if verbindliches_angebot:
        from core.reisevertrag import BETREFF, annahmelink, annahmetext, geld, zahlungsinfo
        angebot = verbindliches_angebot
        story.append(P('Verbindliche Reiseleistungen und Bedingungen', section))
        # Der Vertragstext ist der verbindliche Inhalt. Keine zusätzliche
        # KI-Interpretation und keine stillschweigende Erweiterung offener
        # Leistungen um Reiseleistungen aus dem Vergleich.
        for absatz in str(angebot['leistung']).splitlines():
            if absatz.strip():
                story.append(P(absatz, body))
            else:
                story.append(Spacer(1, 5))
        story.append(P('Preis und Zahlungsbedingungen', section))
        story.append(P('Verbindlicher Gesamtpreis: ' + geld(angebot['preis'], angebot['waehrung']), cell_bold))
        story.append(P(zahlungsinfo(angebot), body))
        story.append(P('Angebot annehmen', section))
        story.append(Paragraph(
            '<link href=' + quoteattr(annahmelink(angebot)) + ' color="#1B6848">'
            '<u><b>Zahlungspflichtige Annahme-Mail öffnen</b></u></link>', body))
        story.append(P('Die vorbereitete Erklärung prüfen und vom angegebenen Empfängerpostfach absenden.', small))
        story.append(P('Empfänger der Antwort: ' + str(angebot['antwortadresse']), small))
        story.append(P('E-Mail-Betreff: ' + BETREFF + ' ' + angebot['code'], small))
        story.append(P(annahmetext(angebot), small))
    else:
        story.append(P('Vor einer Buchung sind Zimmer, Leistungen, Zeitraum und verbindlicher Gesamtpreis vom jeweiligen Anbieter zu bestätigen.',small))

    def footer(canvas, document):
        canvas.saveState()
        canvas.setKeywords('sortware-auto-header')
        draw_header(canvas, header, *A4, document.page)
        canvas.setStrokeColor(SAGE)
        canvas.line(42,34,A4[0]-42,34)
        canvas.setFillColor(MUTED)
        canvas.setFont('Helvetica',7.2)
        canvas.drawString(42,23,short(company_name,75))
        canvas.drawRightString(A4[0]-42,23,f'Seite {document.page}')
        canvas.restoreState()

    if not hasattr(path, 'write'):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return path if hasattr(path, 'write') else str(path)
