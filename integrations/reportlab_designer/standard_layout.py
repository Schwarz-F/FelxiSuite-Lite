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


# Distinct from the Word importer version: a style revision may change
# while the approved stock DOCX bytes remain exactly identical.
SYSTEM_STYLE_REVISION = 4


def _plain(node):
    return re.sub(r'<[^>]*>', '', str(node.get('props', {}).get('text', ''))).strip()


def _has_marker(node, marker):
    return (marker in str(node.get('props', {}).get('text', '')) or
            any(_has_marker(child, marker) for child in node.get('children', [])))


def _document_header(spec):
    groups = spec.setdefault('decorations', {})
    all_nodes = groups.setdefault('all', [])
    headers = [node for nodes in groups.values() for node in nodes
               if node.get('type') == 'document_header']
    header = next((node for node in all_nodes if node.get('type') == 'document_header'), None)
    if header is None:
        header = headers[0] if headers else {
            'id': 'system_document_header', 'type': 'document_header',
            'props': dict(DEFAULTS), 'children': []}
    # This function is called exclusively for proven stock sources, never an
    # individually authored design. The single editable automatic header owns
    # the company/recipient graphics; imported footer bands remain untouched.
    for nodes in groups.values():
        nodes[:] = [node for node in nodes if node.get('type') != 'document_header'
                    and not (node.get('type') == 'word_band'
                             and not node.get('props', {}).get('footerAnchor')
                             and (_has_marker(node, '{{firma.name}}')
                                  or _has_marker(node, '{{empfaenger.name}}')))]
    all_nodes.insert(0, header)
    return header['props']


def _brief_body(story):
    # The stock Word letter embeds the old envelope header as six body nodes.
    # Require the markers as well as the shape; do not strip arbitrary tables.
    if ([n['type'] for n in story[:6]] ==
            ['table', 'spacer', 'table', 'table', 'spacer', 'paragraph']
            and _has_marker(story[0], '{{firma.name}}')
            and _has_marker(story[2], '{{umschlag_spacer}}')
            and _has_marker(story[3], '{{empfaenger.name}}')
            and _has_marker(story[5], '{{nummer}}')):
        del story[:6]
    # The previous style inserted a second title ahead of the original title.
    # Keep the original editable block/identity and move it before the greeting.
    titles = [node for node in story if node.get('type') == 'paragraph'
              and _plain(node) == '{{titel}}']
    title = next((n for n in titles if n.get('id') != 'system_compact_title'),
                 titles[0] if titles else _title())
    story[:] = [n for n in story if n not in titles]
    story.insert(0, title)


def stock_meta_fuer_layout(meta, record, key):
    """Keep the explicit letter subject in the single editable title."""
    if key != 'brief':
        return meta
    titel = str(meta.get('titel') or '').strip()
    betreff = str(record.get('betreff') or meta.get('betreff') or '').strip()
    if not betreff or betreff.casefold() in titel.casefold():
        return meta
    return {**meta, 'titel': f'{titel} - {betreff}' if titel else betreff}


def stock_context_fuer_layout(context, record, key):
    """Suppress only the known default sales farewell on stock reminders.

    Explicit record-level footer overrides and individual texts remain intact.
    """
    if key != 'brief' or record.get('typ') != 'Mahnung' or record.get('global_footer_override'):
        return context
    values = context.get('word_values') or {}
    footer = str(values.get('global_footer') or '').strip()
    if footer.casefold().rstrip('.!') in {
            'danke für ihren einkauf', 'vielen dank für ihren einkauf',
            'vielen dank für ihren auftrag'}:
        return {**context, 'word_values': {**values, 'global_footer': ''}}
    return context


def _modern_positions(data):
    data['borders'] = 'none'
    data['headerRow'] = False
    data['commands'] = [
        command for command in data.get('commands', [])
        if command[0] not in ('GRID', 'BOX', 'INNERGRID', 'OUTLINE', 'LINEABOVE',
                              'LINEBELOW', 'LINEBEFORE', 'LINEAFTER', 'BACKGROUND',
                              'ROWBACKGROUNDS', 'COLBACKGROUNDS')
    ] + [
        ['LINEABOVE', [0, 0], [-1, 0], .45, '#9a9a9a'],
        ['LINEBELOW', [0, 0], [-1, 0], .45, '#9a9a9a'],
        ['LINEBELOW', [0, -1], [-1, -1], .45, '#9a9a9a'],
    ]


def gesicherte_systemvorlage_aktualisieren(entry):
    """Adapt only the current, genuinely unedited generated stock revision.

    A source hash from the library catalog must match the shipped file.
    This is also safe for the native editor and previews before the catalog
    migration runs; no user profile or DOCX override is consulted here.
    """
    from copy import deepcopy
    from hashlib import sha256
    spec = deepcopy(entry['spec'])
    meta = entry.get('meta') or {}
    key = meta.get('word_counterpart')
    if (not key or key == 'reiseplanung' or key not in {
            'abbruch','abonnement','angebot','auftrag','brief','gutschein',
            'lieferschein','quittung','rechnung_kompakt','reisekostenabrechnung',
            'standard','uebersicht'} or 'generated_revision' not in meta
            or int(entry.get('revision', meta.get('revision', 1))) != int(meta['generated_revision'])
            or int(spec.get('system_style_revision', 0)) >= SYSTEM_STYLE_REVISION):
        return spec
    try:
        fingerprint = sha256((TEMPLATES / (key + '.docx')).read_bytes()).hexdigest()
    except OSError:
        return spec
    if meta.get('word_hash') != fingerprint or not spec.get('word_import'):
        return spec
    return kompakter_systemstil(spec, key)


def kompakter_systemstil(spec, key):
    """Style known stock documents while retaining their body and variable bindings."""
    story = spec['story']
    props = _document_header(spec)
    if key != 'rechnung_kompakt':
        # The original stock letter inserted a manual, envelope-specific
        # header as story rows. The fixed header now handles both formats.
        if key == 'brief':
            _brief_body(story)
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
                _modern_positions(data)
    else:
        from .vendor.word_bindings import zahlungszeile_vorbereiten
        zahlungszeile_vorbereiten(spec)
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
    spec['system_style_revision'] = SYSTEM_STYLE_REVISION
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
