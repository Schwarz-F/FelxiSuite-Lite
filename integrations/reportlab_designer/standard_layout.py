"""Kompaktes Erscheinungsbild für mitgelieferte ReportLab-Belege."""
from pathlib import Path
import re

from .vendor.document_header import DEFAULTS

TEMPLATES = Path(__file__).resolve().parents[2] / 'documents' / 'templates'


def ist_systemquelle(source, key):
    if not source:
        return False
    candidate = Path(source).resolve()
    builtin = TEMPLATES / f'{key}.docx'
    if candidate == builtin:
        return True
    # A byte-identical copy in the profile is still a stock layout. No
    # filename-based recognition, which could mistake edited user templates.
    try:
        from hashlib import sha256
        return sha256(candidate.read_bytes()).digest() == sha256(builtin.read_bytes()).digest()
    except OSError:
        return False


def ist_standard_reiseplanung(source):
    """Recognize shipped travel layouts, even when copied into the user profile."""
    if not source:
        return False
    if ist_systemquelle(source, 'reiseplanung'):
        return True
    from hashlib import sha256
    builtin = TEMPLATES / 'reiseplanung.docx'
    try:
        # Only audited stock files; never use filename or visible text alone.
        digest = sha256(Path(source).read_bytes()).hexdigest()
        return digest in {
            '886499bc360cd70eac7d828ecd29774319cb71fecb09fadefa717a4faa9c58c0',
            '33b5b6e1dd133e0a8e3f8b668ee1383463b64cf927bca64cd991b643e3c4371f',
            '1f536d0975ca6c11da79620292a02556b6e394b62217a33def44341e5b6444be',
            sha256(builtin.read_bytes()).hexdigest(),
        }
    except OSError:
        return False


def _document_header(spec):
    decorations = spec.setdefault('decorations', {}).setdefault('all', [])
    header = next((node for node in decorations if node['type'] == 'document_header'), None)
    if header is None:
        header = {'id': 'system_document_header', 'type': 'document_header',
                  'props': dict(DEFAULTS), 'children': []}
        decorations.insert(0, header)
    return header['props']


def kompakter_systemstil(spec, key):
    """Style known stock documents while retaining their body and variable bindings."""
    story = spec['story']
    props = _document_header(spec)
    if key != 'rechnung_kompakt':
        # The original stock letter inserted a manual, envelope-specific
        # header as story rows. The fixed header now handles both formats.
        if key == 'brief' and [n['type'] for n in story[:6]] == [
                'table', 'spacer', 'table', 'table', 'spacer', 'paragraph']:
            del story[:6]
            story.insert(0, _title())
        elif key == 'reisekostenabrechnung':
            while story and '{{empfaenger.' in story[0]['props'].get('text', ''):
                del story[0]
        props['details_text'] = (
            '{{#nummer}}{{nummer_label}}: {{nummer}}{{/nummer}}'
            '{{#datum}}<br/>Datum: {{datum}}{{/datum}}'
            '{{#empfaenger.kundennr}}<br/>Kundennummer: {{empfaenger.kundennr}}{{/empfaenger.kundennr}}'
            '{{#bearbeiter}}<br/>Issuer: {{bearbeiter}}{{/bearbeiter}}'
            '{{#referenz}}<br/>Referenz: {{referenz}}{{/referenz}}'
            '{{#leistungsinfo}}<br/>{{leistungsinfo}}{{/leistungsinfo}}'
            '{{#faellig}}<br/>Fällig am: {{faellig}}{{/faellig}}'
        )
        for node in story:
            data = node['props']
            if node['type'] == 'paragraph' and re.sub(r'<[^>]*>', '', data.get('text', '')).strip() == '{{titel}}':
                data.update(_title()['props'])
            if node['type'] == 'table' and data.get('wordPositionTable'):
                data['commands'] = [
                    command for command in data.get('commands', [])
                    if command[0] not in ('GRID', 'BOX', 'INNERGRID', 'LINEABOVE', 'LINEBELOW',
                                          'LINEBEFORE', 'LINEAFTER', 'BACKGROUND')
                ] + [
                    ['LINEABOVE', [0, 0], [-1, 0], .45, '#9a9a9a'],
                    ['LINEBELOW', [0, 0], [-1, 0], .45, '#9a9a9a'],
                    ['LINEBELOW', [0, -1], [-1, -1], .45, '#9a9a9a'],
                ]
    else:
        story[:] = [node for node in story if not (
            node['type'] == 'paragraph'
            and ('{{footer_notes}}' in node['props'].get('text', '')
                 or re.sub(r'<[^>]*>', '', node['props'].get('text', '')).strip()
                 == 'Vielen Dank für Ihren Auftrag.'))]
        payment_index = next((i for i, node in enumerate(story)
                              if '{{zahlung_zeilen}}' in node['props'].get('text', '')), None)
        if payment_index is not None and not any(
                node['props'].get('sortwareImageId') == 'zahlung.qr' for node in story):
            story.insert(payment_index + 1, {
                'id': 'system_girocode', 'type': 'image', 'children': [],
                'props': {'sortwareImageId': 'zahlung.qr', 'file': '', 'width': 71, 'height': 71},
            })
        props['details_text'] = (
            'Datum: {{datum}}'
            '{{#empfaenger.kundennr}}<br/>Kundennummer: {{empfaenger.kundennr}}{{/empfaenger.kundennr}}'
            '{{#bearbeiter}}<br/>Issuer: {{bearbeiter}}{{/bearbeiter}}'
            '{{#referenz}}<br/>Referenz: {{referenz}}{{/referenz}}'
            '{{#leistungsinfo}}<br/>{{leistungsinfo}}{{/leistungsinfo}}'
            '{{#faellig}}<br/>Fällig am: {{faellig}}{{/faellig}}'
        )
    spec['system_layout'] = key
    spec['styles']['system_compact_title'] = {
        'parent': 'Normal', 'fontName': 'Helvetica-Bold',
        'fontSize': 11, 'leading': 13, 'spaceBefore': 0, 'spaceAfter': 7,
    }
    if key in ('rechnung_kompakt', 'standard'):
        # QR and payment text are independent, editable nodes of the same
        # two-column designer block, not two vertically stacked paragraphs.
        from .document_output import _girocode_im_layout
        spec = _girocode_im_layout(spec, '')
    return spec


def _title():
    return {'id': 'system_compact_title', 'type': 'paragraph', 'children': [],
            'props': {'text': '{{titel}}', 'style': 'system_compact_title', 'keepWithNext': True}}


def korrektur_layout(spec):
    """A correction shows the corrected positions and the change, without a payment demand."""
    story = spec['story']
    spec['system_layout'] = 'rechnungskorrektur'
    props = _document_header(spec)
    props['details_text'] = re.sub(r'\{\{#faellig\}\}.*?\{\{/faellig\}\}', '',
                                   props['details_text'])
    story[:] = [node for node in story
                if node['props'].get('sortwareImageId') != 'zahlung.qr'
                and '{{zahlung_zeilen}}' not in node['props'].get('text', '')
                and '{{intro_text}}' not in node['props'].get('text', '')]
    for node in story:
        if node['type'] == 'paragraph' and '{{bemerkung}}' in node['props'].get('text', ''):
            node['props']['text'] = ('{{#aenderung.hinweis}}{{aenderung.hinweis}}<br/>{{/aenderung.hinweis}}'
                                     '{{aenderung.details}}')
    for index, node in enumerate(story):
        props = node['props']
        if node['type'] == 'table' and props.get('wordPositionTable'):
            # Retain the header and repeated position row from the invoice;
            # replace the invoice's payment and balance rows.
            props['data'] = [row[:3] for row in props['data'][:2]]
            props['rowHeights'] = props['rowHeights'][:2]
            props['colWidths'][1] += props['colWidths'].pop()
            props['commands'] = [
                cmd for cmd in props['commands'] if all(
                    -1 <= endpoint[0] < 3 and -1 <= endpoint[1] < 2 for endpoint in cmd[1:3])
            ]
            referenced = {ident for row in props['data'] for cell in row
                          if isinstance(cell, dict) for ident in cell.get('nodes', [])}
            node['children'] = [child for child in node['children'] if child['id'] in referenced]
            next_summary = {
                'id': 'system_korrektursummen', 'type': 'paragraph', 'children': [],
                'props': {'style': 'Normal', 'spaceBefore': 8, 'spaceAfter': 8,
                          'text': '<b>Bezug: {{aenderung.fuer}}</b><br/>'
                                  'Betrag vorher: {{aenderung.betrag_vorher}}<br/>'
                                  'Betrag nachher: {{aenderung.betrag_nachher}}<br/>'
                                  '<b>Differenz: {{aenderung.differenz}}</b>'}}
            story.insert(index + 1, next_summary)
            break
    return spec
