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
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import (
    SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer,
    Image,
)

from core.reisevergleich import hotelangebote, kurzzeitraum, kurzleistungen, _display_date
from core.reisezusatzleistungen import zusatzleistungen
from core.reisegesamtpreis import gesamtkalkulation, hotelgesamtpreis, hotelnachtpreis_anzeige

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
        image = Image(BytesIO(blob), width=width, height=min(height, 150))
        # ReportLab may release the BytesIO immediately. Retain a small,
        # validated image source for the editable document snapshot.
        pil.thumbnail((640, 640))
        if pil.mode in ('RGBA', 'LA'):
            background = PILImage.new('RGB', pil.size, 'white')
            background.paste(pil.convert('RGB'), mask=pil.convert('RGBA').getchannel('A'))
            pil = background
        else:
            pil = pil.convert('RGB')
        compact = BytesIO()
        pil.save(compact, format='JPEG', quality=88, optimize=True)
        image._sortware_raw = compact.getvalue()
        return image
    except Exception:
        return None


def _reise_story(record, verbindliches_angebot, usable):
    def columns(*weights):
        return [usable * weight / sum(weights) for weight in weights]

    values = record.get('formular_werte') or {}
    hotels = hotelangebote(values)
    extras = zusatzleistungen(values)
    reisesumme = gesamtkalkulation(values) if verbindliches_angebot is None else None
    heading = ParagraphStyle('travelHeading', fontName='Helvetica-Bold', fontSize=12, leading=15, textColor=INK, spaceAfter=8)
    subtitle = ParagraphStyle('travelSubtitle', fontName='Helvetica', fontSize=13, leading=16, textColor=GREEN, spaceAfter=8)
    section = ParagraphStyle('travelSection', fontName='Helvetica-Bold', fontSize=11, leading=14, textColor=GREEN, spaceBefore=11, spaceAfter=5, keepWithNext=True)
    body = ParagraphStyle('travelBody', fontName='Helvetica', fontSize=8.5, leading=12, textColor=INK, spaceAfter=5)
    small = ParagraphStyle('travelSmall', parent=body, fontSize=7.3, leading=10, textColor=MUTED)
    cell = ParagraphStyle('travelCell', parent=body, fontSize=7.5, leading=10, spaceAfter=0)
    cell_bold = ParagraphStyle('travelCellBold', parent=cell, fontName='Helvetica-Bold', textColor=INK)
    cell_head = ParagraphStyle('travelTableHead', parent=cell, fontSize=7, fontName='Helvetica-Bold', textColor=GREEN)
    right = ParagraphStyle('travelRight', parent=cell, alignment=TA_RIGHT)
    label = ParagraphStyle('travelLabel', parent=small, fontName='Helvetica-Bold', fontSize=7, textColor=GREEN)
    story = []
    def P(v, st=body, fields=()):
        p = Paragraph(safe(v).replace('\n','<br/>'), st)
        if isinstance(fields,str):
            fields = (fields,)
        if fields:
            p._sortware_fields = list(fields)
        return p
    short = lambda v, length=175: str(v or '').strip()[:length]
    story.append(P('VERBINDLICHES REISEANGEBOT' if verbindliches_angebot
                   else 'REISEPLANUNG  /  HOTELVERGLEICH', label))
    story.append(P('Ihre Reise – verbindliches Angebot' if verbindliches_angebot
                   else 'Ihre Reise im Vergleich', heading))
    story.append(P(values.get('reise.ziel', ''), subtitle, 'reise.ziel'))

    begin = _display_date(values.get('reise.beginn')) if values.get('reise.beginn') else ''
    end = _display_date(values.get('reise.ende')) if values.get('reise.ende') else ''
    date_range = f'{begin} – {end}' if begin and end else (
        f'Ab {begin}' if begin else (f'Bis {end}' if end else 'Nicht angegeben'))
    travel_info = [
        ['REISEZEIT', 'REISENDE'],
        [f'{_display_date(values.get("reise.beginn")) or "–"} – {_display_date(values.get("reise.ende")) or "–"}', values.get('reise.reisende', '') or 'Nicht angegeben'],
    ]
    if budget := short(values.get('reise.budget'), 130):
        travel_info.extend([['BUDGET / WÜNSCHE', ''], [budget, '']])
    fact_fields = {(1,0):('reise.beginn','reise.ende'), (1,1):'reise.reisende', (3,0):'reise.budget'}
    facts = Table([[P(v, label if r%2==0 else cell, fact_fields.get((r,c), ()))
                    for c,v in enumerate(row)] for r,row in enumerate(travel_info)],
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
        story.append(P(reisesumme['gesamtpreis'], heading, 'reise.gesamtpreis'))
        if reisesumme['grundlage']:
            story.append(P('Berechnungsgrundlage: ' + reisesumme['grundlage'], small, 'reise.gesamtpreis'))
        if reisesumme['teilbetrag']:
            story.append(P('Bekannter Teilbetrag: ' + reisesumme['teilbetrag'], small, 'reise.gesamtpreis'))
        story.append(P(reisesumme['hinweis'], small))
        if reisesumme.get('szenarien'):
            scenario_rows = [[P(v, cell_head) for v in ('OPTION', 'HOTELKOSTEN', 'REISEKOSTEN INKL. ZUSATZLEISTUNGEN')]]
            for scenario in reisesumme['szenarien']:
                scenario_rows.append([
                    P(f"{scenario['nummer']} · {scenario['hotel']}", cell),
                    P(scenario['hotelpreis'], cell),
                    P(scenario['gesamtpreis'], cell_bold, 'reise.gesamtpreis'),
                ])
            scenario_table = Table(scenario_rows, colWidths=columns(175, 112, 224), repeatRows=1, hAlign='LEFT')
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
        prefix = f"hotel{h['id']}."
        startkey = prefix+'anreise' if values.get(prefix+'anreise') else 'reise.beginn'
        endkey = prefix+'abreise' if values.get(prefix+'abreise') else 'reise.ende'
        rows.append([P(short(hotel_and_room, 150), cell_bold, [prefix+k for k in ('name','zimmer','tarif')]),
                     P(kurzzeitraum(h), cell, (startkey,endkey,prefix+'naechte')),
                     P(short(kurzleistungen(h), 120), cell, [prefix+k for k in
                         ('verpflegung','kostenlose_stornierung','stornierbar_bis','umbuchbar','empfehlung')]),
                     P(hotelnachtpreis_anzeige(values, h), right, prefix+'preis_pro_nacht'),
                     P(hotelgesamtpreis(values, h)['anzeige'], cell_bold, prefix+'gesamtpreis')])
    if not hotels:
        rows.append([P('Noch keine Hotelangebote eingetragen', cell)]+[P('–',cell)]*4)
    matrix = Table(rows, colWidths=columns(127, 95, 100, 105, 84), repeatRows=1, hAlign='LEFT')
    matrix_style = [('BACKGROUND',(0,0),(-1,0),SAGE),('VALIGN',(0,0),(-1,-1),'TOP'),
                    ('LINEBELOW',(0,0),(-1,0),0.6,GREEN),('LEFTPADDING',(0,0),(-1,-1),7),
                    ('RIGHTPADDING',(0,0),(-1,-1),6),('TOPPADDING',(0,0),(-1,-1),7),
                    ('BOTTOMPADDING',(0,0),(-1,-1),8)]
    for i in range(2,len(rows),2):
        matrix_style.append(('BACKGROUND',(0,i),(-1,i),STRIPE))
    matrix.setStyle(TableStyle(matrix_style))
    story.append(Spacer(1,8))
    story.append(matrix)
    empfehlung = short(values.get('reise.empfehlung'), 1800)
    if verbindliches_angebot is None and empfehlung:
        story.append(P('Empfehlung und Vergleich', section))
        story.append(P(empfehlung, body, 'reise.empfehlung'))
    if verbindliches_angebot is not None:
        story.append(Spacer(1, 9))
        story.append(P('Hinweis: Abweichende Reisedaten, Leistungsumfänge oder Preisgrundlagen machen Angebote nur eingeschränkt vergleichbar.', small))

    if extras:
        story.append(P('Weitere Reiseleistungen', section))
        story.append(P('Flüge, Transfers, Mietwagen und Aktivitäten sind getrennte Angebote. '
                       'Ein Hotelpreis enthält diese Positionen nur, wenn es ausdrücklich angegeben ist.', small))
        heads = ('ART / LEISTUNG', 'ZEIT / ORT', 'ANBIETER', 'PREIS', 'STATUS')
        rows_extra = [[P(h, cell_head) for h in heads]]
        for extra in extras:
            prefix = f"leistung{extra['id']}."
            place = ' – '.join(v for v in (extra['von'], extra['nach']) if v)
            time_and_place = extra['zeitraum'] + (('\n' + place) if place else '')
            rows_extra.append([
                P(short(extra['art'] + ' · ' + extra['titel'], 135), cell_bold, (prefix+'art',prefix+'titel')),
                P(short(time_and_place, 135), cell, tuple(prefix+k for k in ('beginn','beginn_zeit','ende','ende_zeit','von','nach'))),
                P(short(extra['anbieter'] or '–', 85), cell),
                P(short(extra['preis_anzeige'], 90), cell_bold, (prefix+'preis_wert',prefix+'preis_typ',prefix+'waehrung')),
                P(short(extra['status'], 70), cell, prefix+'status'),
            ])
        service_table = Table(rows_extra, colWidths=columns(125, 129, 82, 100, 75),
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
            prefix = f"leistung{extra['id']}."
            if not any((extra['details'], extra['bedingungen'], extra['notiz'],
                        extra['flugnummer'], extra['gepaeck'], extra['fahrzeug'],
                        extra['kaution'], extra['treffpunkt'], extra['link'])):
                continue
            story.append(P(extra['art'] + ': ' + extra['titel'], label, (prefix+'art',prefix+'titel')))
            for key, title in (
                ('flugnummer', 'Flugnummer'), ('gepaeck', 'Gepäck'),
                ('fahrzeug', 'Fahrzeug'), ('kaution', 'Kaution'),
                ('treffpunkt', 'Treffpunkt'), ('details', 'Leistungen'),
                ('bedingungen', 'Bedingungen'), ('notiz', 'Hinweise'),
            ):
                if extra.get(key):
                    story.append(P(title + ': ' + short(extra[key], 450), small, prefix+key))
            if urlparse(extra['link']).scheme in ('https', 'http') and urlparse(extra['link']).hostname:
                story.append(Paragraph('<link href="' + escape(extra['link'], quote=True)
                                       + '" color="#1B6848">Leistung beim Anbieter ansehen</link>', small))
        story.append(P('Preise unterschiedlicher Währungen und Preisgrundlagen werden nicht automatisch addiert.', small))

    details = [h for h in hotels if verbindliches_angebot is not None or any(
        h.get(key) for key in ('anbieter', 'foto', 'personen', 'zimmeranzahl',
                              'adresse', 'kurzbeschreibung', 'stornierbar_bis', 'steuern_gebuehren',
                              'legacy_preisinfo', 'personenpreis', 'referenzpreis', 'link'))
        or str(h.get('verfuegbarkeit') or '').strip() not in ('', 'Unverbindlich / beim Anbieter prüfen')
        or str(h.get('preis_status') or '').strip() not in ('', 'Offen', 'Unverbindlich', 'Unverifiziert')]
    if details:
        story.append(P('DIE HOTELOPTIONEN IM DETAIL', ParagraphStyle(
            'travelHotelDetails', parent=label, spaceBefore=12, keepWithNext=True)))
        for h in details:
            prefix = f"hotel{h['id']}."
            elements = []
            elements.append(P(f'{h["number"]}  ·  {h["name"]}', section, prefix+'name'))
            if h['anbieter']:
                elements.append(P('Anbieter: ' + h['anbieter'], small, prefix+'anbieter'))
            picture = _image(h['foto'])
            if picture:
                elements.append(picture)
                if h['foto_quelle']:
                    elements.append(P('Bildquelle: ' + short(h['foto_quelle'], 200), small))
                elements.append(Spacer(1,5))
            detail_rows = [
                [P('ZEITRAUM',label), P('PREIS PRO NACHT',label)],
                [P(kurzzeitraum(h),cell), P(hotelnachtpreis_anzeige(values, h),cell_bold)],
                [P('ZIMMER / TARIF',label), P('GESAMTPREIS',label)],
                [P(short((h['zimmer'] + (' / ' + h['tarif'] if h['tarif'] else '')) or 'Nicht angegeben', 160),cell),
                 P(hotelgesamtpreis(values, h)['anzeige'], cell_bold)],
            ]
            data=Table(detail_rows, colWidths=[usable*.58,usable*.42],hAlign='LEFT')
            data.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,-1),SAGE),
                                      ('LEFTPADDING',(0,0),(-1,-1),10),('RIGHTPADDING',(0,0),(-1,-1),10),
                                      ('TOPPADDING',(0,0),(-1,-1),5),('BOTTOMPADDING',(0,0),(-1,-1),6)]))
            # The comparison table already shows dates, room and prices.
            if verbindliches_angebot is not None:
                elements.append(data)
                elements.append(Spacer(1, 6))
                elements.append(P(kurzleistungen(h), ParagraphStyle('features', parent=body, textColor=GREEN)))
            belegung = ' · '.join(
                titel + ': ' + short(h[key], 45)
                for key, titel in (('personen', 'Personen'), ('zimmeranzahl', 'Zimmer'))
                if h.get(key))
            if belegung:
                elements.append(P(belegung, small, (prefix+'personen',prefix+'zimmeranzahl')))
            if h.get('verfuegbarkeit'):
                elements.append(P('Verfügbarkeit: ' + short(h['verfuegbarkeit'], 85), small))
            if h['adresse']:
                elements.append(P(short(h['adresse'],230),small,prefix+'adresse'))
            if h['kurzbeschreibung']:
                elements.append(P(short(h['kurzbeschreibung'],350), body,prefix+'kurzbeschreibung'))
            elements.append(P('Preisstatus: '+h['preis_status'],small,prefix+'preis_status'))
            if h.get('stornierbar_bis'):
                elements.append(P('Stornierbar bis: ' + h['stornierbar_bis'], small,prefix+'stornierbar_bis'))
            if h['steuern_gebuehren']:
                elements.append(P('Steuern / Gebühren: '+h['steuern_gebuehren'],small,prefix+'steuern_gebuehren'))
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
    for key, title, limit in (('reise.ablauf', 'Reiseablauf', 2500),
                              ('reise.anreise', 'Anreise und Transfers', 1400)):
        if text := short(values.get(key), limit):
            story.append(P(title, section))
            story.append(P(text, body, key))
    bemerkung = short(record.get('bemerkung'), 1800)
    if verbindliches_angebot is None and bemerkung:
        story.append(P('Bemerkung', section))
        story.append(P(bemerkung, body, 'beleg.bemerkung'))
    from core.reiseplanung import UNVERBINDLICHER_HINWEIS, angebotsbedingungen
    hinweise = angebotsbedingungen(
        values, verbindlich=True if verbindliches_angebot is not None else None)
    if verbindliches_angebot is not None:
        # In Altständen kann der Standardtext mit eigenen Bemerkungen
        # kombiniert sein. Nur die unverbindliche Standardpassage entfernen.
        hinweise = hinweise.replace(UNVERBINDLICHER_HINWEIS, '').strip()
    if hinweise:
        story.append(P(short(hinweise, 800), small, 'reise.hinweise'))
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
        if angebot.get('pauschalreise'):
            story.append(P('Angaben zur Pauschalreise', section))
            for eintrag in angebot['pauschalreise']:
                story.append(P(eintrag['label'], heading))
                story.append(P(eintrag['text'], body))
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

    return story



# One structured source for the live designer and standard print output. It
# comes from the current travel-calculation builder, never a Word imitation.
def reiseplanung_spec(record=None):
    from collections import Counter
    from hashlib import sha256
    from integrations.reportlab_designer.vendor.sortware_library import blank_spec
    from integrations.reportlab_designer.vendor.document_header import DEFAULTS
    from integrations.reportlab_designer.vendor.app.spec import load_spec

    record = record or {}
    spec = blank_spec('Reiseplanung – Hotelvergleich')
    spec['_sortware_reiseplanung'] = 1
    spec['decorations']['all'] = [{
        'id': 'reise_standardkopf', 'type': 'document_header', 'props': dict(DEFAULTS), 'children': [],
    }]
    spec['meta']['keywords'] = 'sortware-auto-header'
    page = load_spec((record.get('ausgabe') or {}).get('format_spec') or spec).page
    width = page.points()[0] - page.margins.length('left') - page.margins.length('right')
    aligns = {0: 'left', 1: 'center', 2: 'right', 4: 'justify'}

    def style_for(style):
        name = style.name
        spec['styles'][name] = {key: getattr(style, key) for key in (
            'fontName', 'fontSize', 'leading', 'spaceBefore', 'spaceAfter',
            'leftIndent', 'rightIndent', 'firstLineIndent',
        )}
        spec['styles'][name].update(textColor='#'+style.textColor.hexval()[2:],
                                   alignment=aligns.get(style.alignment, 'left'))
        return name

    def literal_markup(text):
        # These are already HTML-escaped values from _reise_story. Braces
        # entered by the user must stay literal, never a second field lookup.
        return str(text or '').replace('{', '&#123;').replace('}', '&#125;')

    binding_map = spec.setdefault('_sortwareDocumentBindings', {})
    def paragraph(flow, ident):
        if getattr(flow,'_sortware_fields',None):
            binding_map[ident] = {'text': flow._sortware_fields}
        return {'id': ident, 'type': 'paragraph', 'children': [], 'props': {
            'text': literal_markup(flow.text), 'style': style_for(flow.style),
            'keepWithNext': bool(getattr(flow.style,"keepWithNext",False)),
        }}

    def colour_value(value):
        return '#'+value.hexval()[2:] if isinstance(value, colors.Color) else value

    def table(flow, ident):
        cells, children = [], []
        for r, row in enumerate(flow._cellvalues):
            values = []
            for c, cell in enumerate(row):
                if isinstance(cell, Paragraph):
                    if getattr(cell,'_sortware_fields',None):
                        binding_map.setdefault(ident,{})[f'data:{r}:{c}'] = cell._sortware_fields
                    # Text remains directly editable in the table dialog;
                    # formatting is preserved with ordinary ReportLab markup.
                    st = cell.style
                    text = literal_markup(cell.text)
                    values.append(f'<font name="{st.fontName}" size="{st.fontSize}" color="{colour_value(st.textColor)}">{text}</font>')
                    # Register the original style for users to select, too.
                    style_for(st)
                else:
                    values.append(literal_markup(cell))
            cells.append(values)
        commands = []
        for cmd in flow._bkgrndcmds + flow._linecmds:
            op, (c1,r1), (c2,r2), *values = cmd
            if op in ('BACKGROUND','LINEBELOW'):
                args = values[:1] if op=='BACKGROUND' else values[:2]
                commands.append([op,r1,c1,r2,c2,*map(colour_value,args)])
        # Travel tables have one consistent padding style per table.
        cell = flow._cellStyles[0][0]
        for key in ('leftPadding','rightPadding','topPadding','bottomPadding'):
            commands.append([key.upper(),0,0,-1,-1,getattr(cell,key)])
        return {'id':ident,'type':'table','children':children,'props':{
            'data':cells,'cellStyle':'travelCell','headerRow':False, 'borders':'none',
            'repeatRows':int(flow.repeatRows or 0),'colWidths':list(flow._argW),
            'spaceBefore':0,'spaceAfter':0,'commands':commands,
        }}

    counters=Counter()
    section='intro'
    for flow in _reise_story(record,None,width):
        if isinstance(flow, Paragraph) and flow.style.name in ('travelSection','travelHotelDetails'):
            text=flow.getPlainText()
            # Static section names give stable semantic IDs when a preceding
            # optional section is added or omitted; dynamic hotel headings use
            # their stable displayed option number, not the current hotel name.
            if text[:1].isdigit() and '  ' in text:
                text='hotel-'+text.split()[0]
            section=sha256(text.encode('utf-8')).hexdigest()[:12]
        kind=flow.style.name if isinstance(flow,Paragraph) else type(flow).__name__
        counters[(section,kind)]+=1
        ident=f'reise-{section}-{kind}-{counters[(section,kind)]}'
        if isinstance(flow,Paragraph):
            node=paragraph(flow,ident)
        elif isinstance(flow,Spacer):
            node={'id':ident,'type':'spacer','props':{'height':flow.height},'children':[]}
        elif isinstance(flow,Table):
            node=table(flow,ident)
        elif isinstance(flow,Image):
            blob=flow._sortware_raw
            mime='png' if blob.startswith(b'\x89PNG') else 'jpeg'
            node={'id':ident,'type':'image','children':[],'props':{
                'file':f'data:image/{mime};base64,'+base64.b64encode(blob).decode('ascii'),
                'width':flow.drawWidth,'height':flow.drawHeight,'preserveAspectRatio':False,
            }}
        else:
            raise TypeError('Nicht unterstuetztes Reiseelement: '+type(flow).__name__)
        spec['story'].append(node)
    return spec

def build_reisevergleich_pdf(path, *, company=None, recipient=None, meta=None, record=None,
                            verbindliches_angebot=None, mit_briefkopf=True):
    company, recipient, meta, record = company or {}, recipient or {}, meta or {}, record or {}
    output = record.get('ausgabe') or {}
    if mit_briefkopf and output.get('format_spec') and verbindliches_angebot is None:
        from integrations.reportlab_designer.vendor.app.render import render_pdf
        from integrations.reportlab_designer.vendor.app.spec import load_spec
        from integrations.reportlab_designer.vendor.sortware_bindings import bind_spec, sortware_context

        spec = reiseplanung_spec(record)
        ctx = sortware_context(company, recipient, {**meta, '_word_record': record}, [])
        bound = bind_spec(spec, ctx)
        pdf = render_pdf(load_spec(bound))
        if hasattr(path, 'write'):
            path.write(pdf)
            return path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(pdf)
        return str(path)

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
    top = header_layout(header, *A4)[1] if mit_briefkopf else 18
    doc = SimpleDocTemplate(path if hasattr(path, 'write') else str(path), pagesize=A4,
                            leftMargin=42, rightMargin=42, topMargin=top,
                            bottomMargin=45,
                            title=('Verbindliches Reiseangebot' if verbindliches_angebot
                                   else 'Reiseplanung – Hotelvergleich'))
    story = _reise_story(record, verbindliches_angebot, A4[0] - 96)
    from integrations.reportlab_designer.vendor.issuer import dokument_issuer
    story.insert(0, Paragraph(safe("Issuer: " + dokument_issuer(record, meta)),
                              ParagraphStyle('travelIssuer', fontSize=8)))
    if not mit_briefkopf:
        info = ' · '.join(filter(None, (
            f"{meta.get('nummer_label') or 'Planungs-Nr.'}: {meta['nummer']}" if meta.get('nummer') else '',
            f"Datum: {meta['datum']}" if meta.get('datum') else '',
        )))
        if info:
            story.insert(0, Paragraph(safe(info), ParagraphStyle('travelReference', fontSize=8)))

    def footer(canvas, document):
        canvas.saveState()
        canvas.setKeywords('sortware-auto-header')
        if mit_briefkopf:
            draw_header(canvas, header, *A4, document.page)
        canvas.setStrokeColor(SAGE)
        canvas.line(42,34,A4[0]-42,34)
        canvas.setFillColor(MUTED)
        canvas.setFont('Helvetica',7.2)
        canvas.drawString(42,23,str(company_name).strip()[:75])
        canvas.drawRightString(A4[0]-42,23,f'Seite {document.page}')
        canvas.restoreState()

    if not hasattr(path, 'write'):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return path if hasattr(path, 'write') else str(path)
