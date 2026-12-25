"""Repeat a fully editable hotel block and embed snapshot pictures in DOCX output."""
import re
import base64
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from core.reiseoptionen import hotel_ids


def hotelblock(root, values):
    from documents.fill import _W_NS, _absatz_text
    from core.reisevergleich import hotelangebote
    offers = hotelangebote(values)
    for parent in list(root.iter()):
        children=list(parent)
        start=next((i for i,node in enumerate(children) if node.tag==f'{{{_W_NS}}}p' and _absatz_text(node).strip()=='{{hotels}}'),None)
        if start is None:continue
        end=next((i for i in range(start+1,len(children)) if children[i].tag==f'{{{_W_NS}}}p' and _absatz_text(children[i]).strip()=='{{/hotels}}'),None)
        if end is None:raise ValueError('Der Hotelblock benötigt die Endmarke {{/hotels}}.')
        prototype=children[start+1:end]
        suffixes={match[1] for node in prototype for text in node.iter(f"{{{_W_NS}}}t")
                  for match in re.finditer(r"\{\{[#/]?hotel\.([A-Za-z_][A-Za-z_0-9]*)\}\}",text.text or "")}
        if not offers and start and _absatz_text(children[start-1]).strip().casefold() == 'die hoteloptionen im detail':
            start -= 1
        for node in children[start:end+1]:parent.remove(node)
        offset=start
        for offer in offers:
            number, ident = offer['number'], offer['id']
            values.setdefault(f'hotel{ident}.name', offer['name'])
            if not str(values[f'hotel{ident}.name'] or '').strip():
                values[f'hotel{ident}.name'] = offer['name']
            for suffix in suffixes:values.setdefault(f'hotel{ident}.{suffix}','')
            values[f'hotel{ident}.nummer']=str(number)
            for node in prototype:
                clone=deepcopy(node)
                for text in clone.iter(f'{{{_W_NS}}}t'):
                    if text.text:
                        for marker in ('{{hotel.', '{{#hotel.', '{{/hotel.'):
                            text.text=text.text.replace(marker, marker.replace('hotel.',f'hotel{ident}.'))
                parent.insert(offset,clone);offset+=1


def hotelbilder(root, values, bilder, directory):
    from PIL import Image
    from documents.fill import _bildmarker_ersetzen
    for ident in hotel_ids(values):
        raw=values.get(f'hotel{ident}.foto') or ''
        xml=''
        if raw:
            if not isinstance(raw,str) or not raw.startswith(('data:image/png;base64,','data:image/jpeg;base64,')) or len(raw)>8_000_000:
                raise ValueError(f'Ungültiges Foto für Hoteloption {ident}.')
            data=base64.b64decode(raw.split(',',1)[1],validate=True)
            with Image.open(BytesIO(data)) as image:
                if image.width*image.height>25_000_000:raise ValueError('Hotelfoto zu groß.')
                width=min(16.8, 7.3*image.width/max(1,image.height))
                image.verify()
            path=Path(directory)/f'hotel-{ident}.png'
            with Image.open(BytesIO(data)) as image:image.save(path,format='PNG')
            xml=bilder.hinzufuegen(str(path),max_cm=width)
        _bildmarker_ersetzen(root,f'{{{{hotel{ident}.foto}}}}',xml)


def hotelvergleich(root, values):
    """Insert an editable five-column comparison table at {{hotelvergleich}}.

    User templates without the marker are left intact. Derived values are
    exposed to ordinary {{hotel.*}} blocks as optional aliases.
    """
    from core.reisevergleich import hotelangebote, kurzzeitraum, kurzleistungen, _display_date
    from core.reisegesamtpreis import hotelgesamtpreis, hotelnachtpreis_anzeige
    from urllib.parse import urlparse
    from documents.fill import _W_NS, _absatz_text
    offers = hotelangebote(values)
    beginn = _display_date(values.get('reise.beginn'))
    ende = _display_date(values.get('reise.ende'))
    values['reise.reisezeit_anzeige'] = f'{beginn} – {ende}' if beginn and ende else (beginn or ende or '–')
    def leistungen(offer):
        text = kurzleistungen(offer)
        return (text + '\nStornierbar bis: ' + offer['stornierbar_bis']
                if offer.get('stornierbar_bis') else text)

    for offer in offers:
        prefix = f'hotel{offer["id"]}.'
        values[prefix+'zeitraum_anzeige'] = kurzzeitraum(offer)
        values[prefix+'leistungen_anzeige'] = leistungen(offer)
        values[prefix+'gesamtpreis_anzeige'] = hotelgesamtpreis(values, offer)['anzeige']
        values[prefix+'nachtpreis_anzeige'] = hotelnachtpreis_anzeige(values, offer)
        values[prefix+'preis_anzeige_status'] = offer['preis_status']
        values[prefix+'anbieter_anzeige'] = offer['anbieter'] or (urlparse(offer['link']).hostname or 'Nicht angegeben')
        values[prefix+'personenpreis_anzeige'] = offer['personenpreis']
        values[prefix+'referenzpreis_anzeige'] = offer['referenzpreis']
        values[prefix+'alt_preistext_anzeige'] = offer['legacy_preisinfo']
    marker = '{{hotelvergleich}}'
    parents = list(root.iter())
    markers = []
    for parent in parents:
        for node in list(parent):
            if node.tag == f'{{{_W_NS}}}p' and _absatz_text(node).strip() == marker:
                markers.append((parent, node))
    if not markers:
        return
    # Generate as standard Word XML; no new OPC relationships or macros.
    from docx import Document
    from docx.shared import Cm, Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    def shade(cell, fill):
        node = OxmlElement('w:shd')
        node.set(qn('w:fill'), fill)
        cell._tc.get_or_add_tcPr().append(node)

    def put(cell, value, *, bold=False, muted=False, size=8):
        cell.text = str(value)
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        for para in cell.paragraphs:
            para.paragraph_format.space_before = Pt(2)
            para.paragraph_format.space_after = Pt(3)
            for run in para.runs:
                run.font.name = 'Aptos'
                run.font.size = Pt(size)
                run.bold = bold
                run.font.color.rgb = RGBColor(102, 119, 112) if muted else RGBColor(30, 43, 38)

    header = ['HOTEL / ZIMMER', 'REISEZEIT', 'LEISTUNGEN', 'PRO NACHT', 'GESAMT HOTEL']
    scratch = Document()
    table = scratch.add_table(rows=1, cols=5)
    table.autofit = False
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    for idx, cm in enumerate((4.0, 3.5, 4.0, 2.4, 3.3)):
        for cell in table.columns[idx].cells:
            cell.width = Cm(cm)
        table.columns[idx].width = Cm(cm)
    for j, text in enumerate(header):
        cell = table.rows[0].cells[j]
        put(cell, text, bold=True, size=7)
        shade(cell, 'E1EEE7')
    table.rows[0]._tr.get_or_add_trPr().append(OxmlElement('w:tblHeader'))
    for row_index, offer in enumerate(offers):
        cells = table.add_row().cells
        detail = offer['name']
        if offer['zimmer']:
            detail += '\n' + offer['zimmer']
        if offer['tarif']:
            detail += '\n' + offer['tarif']
        texts = [detail, kurzzeitraum(offer), leistungen(offer),
                 hotelnachtpreis_anzeige(values, offer), hotelgesamtpreis(values, offer)['anzeige']]
        for j, txt in enumerate(texts):
            put(cells[j], txt, bold=j==4, size=8 if j in (0, 4) else 7.5)
            if row_index % 2 == 1:
                shade(cells[j], 'F3F7F5')
    if not offers:
        cells = table.add_row().cells
        put(cells[0], 'Noch keine Hotelangebote eingetragen', muted=True)
        for cell in cells[1:]:
            put(cell, '–', muted=True)
    # Each row remains on a page as a unit.
    for row in table.rows:
        trpr = row._tr.get_or_add_trPr()
        trpr.append(OxmlElement('w:cantSplit'))
    for parent, node in markers:
        idx = parent.index(node)
        parent.remove(node)
        parent.insert(idx, deepcopy(table._tbl))



def reiseoptionspreise(root, values):
    """Optional user-placeable Word table showing per-hotel travel scenarios.

    A single hotel needs no comparison table; the main total stays prominent.
    Existing custom templates are unaffected unless they use the marker.
    """
    from documents.fill import _W_NS, _absatz_text
    from core.reisegesamtpreis import reiseoptionen_kalkulation
    from docx import Document
    from docx.shared import Pt, RGBColor
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    marker = '{{reiseoptionspreise}}'
    targets = [(parent, node) for parent in list(root.iter()) for node in list(parent)
               if node.tag == f'{{{_W_NS}}}p' and _absatz_text(node).strip() == marker]
    if not targets:
        return
    scenarios = reiseoptionen_kalkulation(values)
    if len(scenarios) < 2:
        for parent, node in targets:
            parent.remove(node)
        return
    table = Document().add_table(rows=1, cols=3)
    table.autofit = False
    headers = ('HOTELOPTION', 'HOTELKOSTEN', 'REISEKOSTEN MIT ZUSATZLEISTUNGEN')
    for index, title in enumerate(headers):
        table.rows[0].cells[index].text = title
    for scenario in scenarios:
        cells = table.add_row().cells
        for cell, value in zip(cells, (f"{scenario['nummer']} · {scenario['hotel']}",
                                       scenario['hotelpreis'], scenario['gesamtpreis'])):
            cell.text = value
    for i, row in enumerate(table.rows):
        trpr = row._tr.get_or_add_trPr()
        trpr.append(OxmlElement('w:cantSplit'))
        if i == 0:
            trpr.append(OxmlElement('w:tblHeader'))
        for cell in row.cells:
            for para in cell.paragraphs:
                para.paragraph_format.space_after = Pt(4)
                for run in para.runs:
                    run.font.name = 'Aptos'
                    run.font.size = Pt(7 if i == 0 else 8)
                    run.bold = i == 0
                    run.font.color.rgb = RGBColor(30, 70, 52) if i == 0 else RGBColor(30, 43, 38)
            if i == 0:
                shd = OxmlElement('w:shd')
                shd.set(qn('w:fill'), 'E8F1EC')
                cell._tc.get_or_add_tcPr().append(shd)
    for parent, node in targets:
        pos = parent.index(node)
        parent.remove(node)
        parent.insert(pos, deepcopy(table._tbl))


def zusatzleistungs_werte(values):
    from core.reisezusatzleistungen import zusatzleistungen
    ergebnis = {}
    angebote = zusatzleistungen(values)
    for angebot in angebote:
        prefix = f'leistung{angebot["id"]}.'
        ergebnis.update({
            prefix + 'nummer': str(angebot['nummer']),
            prefix + 'zeitraum_anzeige': angebot['zeitraum'],
            prefix + 'preis_anzeige': angebot['preis_anzeige'],
            prefix + 'status_anzeige': angebot['status'],
        })
    ergebnis['zusatzvergleich'] = "\n".join(
        f"{angebot['titel']} · {angebot['zeitraum']} · {angebot['preis_anzeige']}"
        for angebot in angebote
    ) or 'Keine Zusatzleistungen eingetragen'
    return ergebnis


def leistungsblock(root, values):
    """Repeat editable {{leistungen}} ... {{/leistungen}} DOCX blocks.

    Existing custom templates without this marker are left unchanged.
    Custom {{leistung.my_field}} fields also work for every added item.
    """
    from documents.fill import _W_NS, _absatz_text
    from core.reisezusatzleistungen import zusatzleistungen
    offers = zusatzleistungen(values)
    for offer in offers:
        prefix = f'leistung{offer["id"]}.'
        values[prefix + 'nummer'] = str(offer['nummer'])
        values[prefix + 'zeitraum_anzeige'] = offer['zeitraum']
        values[prefix + 'preis_anzeige'] = offer['preis_anzeige']
        values[prefix + 'status_anzeige'] = offer['status']
    for parent in list(root.iter()):
        children = list(parent)
        opening = next((i for i, node in enumerate(children)
                        if node.tag == f'{{{_W_NS}}}p' and _absatz_text(node).strip() == '{{leistungen}}'), None)
        if opening is None:
            continue
        closing = next((i for i in range(opening + 1, len(children))
                        if children[i].tag == f'{{{_W_NS}}}p'
                        and _absatz_text(children[i]).strip() == '{{/leistungen}}'), None)
        if closing is None:
            raise ValueError('Der Zusatzleistungsblock benötigt {{/leistungen}}.')
        prototype = children[opening + 1:closing]
        suffixes = {found.group(1)
                    for node in prototype
                    for piece in node.iter(f'{{{_W_NS}}}t')
                    for found in re.finditer(r'\{\{[#/]?leistung\.([A-Za-z_][A-Za-z_0-9]*)\}\}', piece.text or '')}
        for node in children[opening:closing + 1]:
            parent.remove(node)
        offset = opening
        for offer in offers:
            ident = offer['id']
            for suffix in suffixes:
                values.setdefault(f'leistung{ident}.{suffix}', '')
            for node in prototype:
                clone = deepcopy(node)
                for piece in clone.iter(f'{{{_W_NS}}}t'):
                    if piece.text:
                        for marker in ('{{leistung.', '{{#leistung.', '{{/leistung.'):
                            piece.text = piece.text.replace(marker, marker.replace('leistung.', f'leistung{ident}.'))
                parent.insert(offset, clone)
                offset += 1


def zusatzvergleich(root, values):
    """Generate a true editable Word table at {{zusatzvergleich}}."""
    from documents.fill import _W_NS, _absatz_text
    from core.reisezusatzleistungen import zusatzleistungen
    from docx import Document
    from docx.shared import Pt, RGBColor
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    targets = [(parent, node) for parent in list(root.iter()) for node in list(parent)
               if node.tag == f'{{{_W_NS}}}p' and _absatz_text(node).strip() == '{{zusatzvergleich}}']
    if not targets:
        return
    entries = zusatzleistungen(values)
    scratch = Document()
    table = scratch.add_table(rows=1, cols=5)
    table.autofit = False
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    headers = ('ART / LEISTUNG', 'ZEITRAUM', 'ANBIETER', 'PREISGRUNDLAGE', 'STATUS')

    def put(cell, text, *, header=False):
        cell.text = str(text or '–')
        for paragraph in cell.paragraphs:
            paragraph.paragraph_format.space_after = Pt(3)
            for run in paragraph.runs:
                run.font.name = 'Aptos'
                run.font.size = Pt(7 if header else 8)
                run.bold = header
                run.font.color.rgb = RGBColor(30, 70, 52) if header else RGBColor(30, 43, 38)
        if header:
            shd = OxmlElement('w:shd')
            shd.set(qn('w:fill'), 'E8F1EC')
            cell._tc.get_or_add_tcPr().append(shd)

    for j, column in enumerate(headers):
        put(table.rows[0].cells[j], column, header=True)
    table.rows[0]._tr.get_or_add_trPr().append(OxmlElement('w:tblHeader'))
    for offer in entries:
        row = table.add_row().cells
        texts = (f'{offer["art"]}\n{offer["titel"]}', offer['zeitraum'],
                 offer['anbieter'], offer['preis_anzeige'], offer['status'])
        for j, value in enumerate(texts):
            put(row[j], value)
    if not entries:
        row = table.add_row().cells
        put(row[0], 'Keine Zusatzleistungen eingetragen')
    for row in table.rows:
        row._tr.get_or_add_trPr().append(OxmlElement('w:cantSplit'))
    for parent, node in targets:
        index = parent.index(node)
        parent.remove(node)
        parent.insert(index, deepcopy(table._tbl))
