"""Data-only page headers with shared, automatic print geometry."""
from copy import deepcopy
from html import escape, unescape
import re

CONTENT_KEYS = ('company_text', 'recipient_text', 'details_text', 'sender_text')
LEGACY_DETAILS_TEXT = '{{beleg.nummer_label}}: {{beleg.nummer}}<br/>Datum: {{beleg.datum}}'
DEFAULT_DETAILS_TEXT = LEGACY_DETAILS_TEXT + '<br/>Bearbeiter: {{beleg.bearbeiter}}'
DEFAULTS = {
    'company_text': '<b>{{firma.name}}</b><br/>{{firma.adresse}}<br/>{{firma.kontakt}}',
    'recipient_text': '{{kunde.name}}<br/>{{kunde.adresse}}',
    'details_text': DEFAULT_DETAILS_TEXT,
    'sender_text': '{{firma.name}} · {{firma.adresse}}',
    'sortwareImageId': 'firma.logo', 'file': '', 'show_logo': True,
}


def upgrade_header(spec, *, allow_bound=False):
    """Recognize the two standard Word header tables, retaining their content.

    Custom layouts without these markers stay intact. Bound standard layouts
    are migrated only when explicitly opened for editing (allow_bound).
    """
    result = deepcopy(spec)
    story = result.get('story', [])
    if not story:
        return result
    if story[0].get('type') == 'image':
        return _upgrade_compact_header(result, allow_bound=allow_bound)
    if story[0].get('type') != 'table':
        return result
    first = story[0]
    company = '<br/>'.join(n.get('props', {}).get('text', '') for n in first.get('children', [])
                          if n.get('type') == 'paragraph')
    bound_standard = allow_bound and result.get('word_import') and any(
        n.get('type') == 'image' and n.get('props', {}).get('sortwareImageId') == 'firma.logo'
        for n in first.get('children', []))
    if '{{firma.name}}' not in company and not bound_standard:
        return result
    index = 1
    while index < len(story) and story[index].get('type') == 'spacer':
        index += 1
    if index >= len(story) or story[index].get('type') != 'table':
        return result
    second = story[index]
    children = {n['id']: n for n in second.get('children', [])}
    cells = (second.get('props', {}).get('data') or [[]])[0]
    def cell_text(cell):
        if not isinstance(cell, dict):
            return str(cell)
        return '<br/>'.join(children[i].get('props', {}).get('text', '')
                           for i in cell.get('nodes', []) if i in children
                           and children[i].get('type') == 'paragraph')
    if len(cells) != 2:
        return result
    recipient, details = map(cell_text, cells)
    if '{{empfaenger.' not in recipient and '{{kunde.' not in recipient and not bound_standard:
        return result
    props = {**DEFAULTS, 'company_text': company, 'recipient_text': recipient,
             'details_text': details}
    logo = next((n['props'] for n in first.get('children', []) if n.get('type') == 'image'), {})
    props.update({k: logo[k] for k in ('sortwareImageId', 'file') if k in logo})
    result.setdefault('decorations', {}).setdefault('all', []).insert(0, {
        'id': first['id'], 'type': 'document_header', 'props': props, 'children': []})
    del story[:index + 1]
    return result


def _upgrade_compact_header(spec, *, allow_bound=False):
    """Convert the marker-based compact invoice header, leaving custom bodies intact."""
    story = spec['story']
    if not spec.get('word_import') or len(story) < 6:
        return spec
    logo, company, address, recipient, destination, metadata = story[:6]
    if logo.get('props', {}).get('sortwareImageId') != 'firma.logo':
        return spec
    fields = (company, address, recipient, destination)
    markers = ('{{firma.name}}', '{{firma.adresse}}',
               '{{empfaenger.name}}', '{{empfaenger.adresse}}')
    texts = [node.get('props', {}).get('text', '') for node in fields]
    if not all(node.get('type') == 'paragraph' for node in fields):
        return spec
    unbound = all(marker in text for marker, text in zip(markers, texts))
    if not unbound and not allow_bound:
        return spec
    if metadata.get('type') != 'table':
        return spec
    paragraphs = [node for node in metadata.get('children', [])
                  if node.get('type') == 'paragraph']
    if len(paragraphs) != 2:
        return spec
    title, details = paragraphs
    detail_text = details.get('props', {}).get('text', '')
    title_text = title.get('props', {}).get('text', '')
    if unbound:
        if '{{nummer}}' not in title_text or '{{datum}}' not in detail_text:
            return spec
        detail_text = re.sub(r'(^|<br\s*/?>)Referenz: *\{\{bestellnr\}\}',
                             r'{{#referenz}}\1Referenz: {{referenz}}{{/referenz}}',
                             detail_text, flags=re.I)
    elif not ('Rechnungs-Nr.' in title_text and all(label in detail_text for label in
              ('Datum:', 'Kundennummer:', 'Referenz:', 'Fällig am:'))):
        return spec
    props = {**DEFAULTS, 'company_text': '<br/>'.join(texts[:2]),
             'recipient_text': '<br/>'.join(texts[2:]), 'details_text': detail_text,
             'file': logo['props'].get('file') or ''}
    if not unbound:
        props['sender_text'] = ' · '.join(text for text in texts[:2] if text)
    spec.setdefault('decorations', {}).setdefault('all', []).insert(0, {
        'id': logo['id'], 'type': 'document_header', 'props': props, 'children': []})
    story[:6] = [title]
    return spec


def _positions(props):
    output = props.get('_output') or {}
    overrides = (((output.get('format_spec') or {}).get('output_format') or {}).get('positions')
                 or output.get('format_positions') or {})
    positions = dict(props.get('_positions') or {})
    # Recover the old stock geometry without touching explicit format or instance positions.
    if (positions.get('company_text') == {'x': 131, 'width': 54}
            and positions.get('logo') in (
                {'x': 85}, {'x': 85, 'top': 12, 'width': 40, 'height': 22})):
        positions.pop('logo')
        positions.pop('company_text')
    for layer in (overrides, props.get('_instance_positions') or {}):
        for field, changes in layer.items():
            positions[field] = {**positions.get(field, {}), **changes}
    return positions


def _aligned_x(align, x, width, page_width):
    edge = min(25 * 72 / 25.4, page_width * .12)
    return {'left': edge, 'center': (page_width - width) / 2,
            'right': page_width - edge - width}.get(align, x)


def header_layout(props, page_width, page_height, *, first=True):
    """Return printable rectangles in points measured from the paper top."""
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph
    from reportlab.lib.styles import ParagraphStyle
    try:
        from .app.spec import SpecError
    except ImportError:
        from app.spec import SpecError
    output = props.get('_output') or {}
    positions = _positions(props)
    styles=((output.get('format_spec') or {}).get('output_format') or {}).get('styles') or output.get('format_styles') or {}
    window = first and output.get('art') == 'brief' and output.get('umschlag') != 'ohne-fenster'
    left = min(25 * mm, page_width * .12)
    right = page_width - left
    half = max(80, (right - left - 24) / 2)
    regions = []
    def text(field, x, top, width, align=0, size=10):
        custom=positions.get(field) or {}
        x=custom.get('x',x/mm)*mm
        top=custom.get('top',top/mm)*mm
        width=custom.get('width',width/mm)*mm
        custom_style=styles.get(field) or {}
        size=custom_style.get('fontSize',size)
        x = _aligned_x(custom.get('align'), x, width, page_width)
        align={'left':0,'center':1,'right':2}.get(custom.get('align') or custom_style.get('align'),align)
        value = str(props.get(field) or '')
        lines = re.split(r'<br\s*/?>|\n', value, flags=re.I)
        cleaned = []
        for line in lines:
            plain = unescape(re.sub(r'<[^>]+>', '', line)).strip()
            if plain and not (field == 'details_text' and plain in
                              ('Referenz:', 'Fällig am:', 'Kundennummer:', 'Bearbeiter:')):
                cleaned.append(line)
        if not cleaned:
            return 0
        value = '<br/>'.join(cleaned)
        style = ParagraphStyle('header', fontName=custom_style.get('fontName','Helvetica'), fontSize=size,
                               leading=size * 1.25, alignment=align, textColor=custom_style.get('color','#333333'))
        para = Paragraph(value.replace('\n', '<br/>'), style)
        height = para.wrap(width, page_height)[1]
        regions.append(dict(field=field, x=x, top=top, width=width, height=height,
                            size=size, align=align, paragraph=para))
        return top + height
    gap = 4 * mm
    logo_end = 0
    if props.get('file') and props.get('show_logo', True):
        rect = {'top': 12, 'height': 22, **positions.get('logo', {})}
        logo_end = (rect['top'] + rect['height']) * mm
    company_end = text('company_text', right-half, 12*mm, half, 2)
    address_top = max(12*mm, max(company_end, logo_end) + gap)
    window_end = 0
    if window:
        try:
            from documents.din_brief import geometrie
        except ImportError:
            from din_brief import geometrie
        try:
            g = geometrie(output.get('brief_form') or 'B', umschlag=output.get('umschlag'))
        except TypeError:  # portable designer without the host envelope catalog
            g = geometrie(output.get('brief_form') or 'B')
        # The isolated desktop process has no host envelope catalog. Carry
        # the measured geometry with the document, just like its other data.
        geometry = props.get('_address_geometry') or {
            key: getattr(g, key) for key in ('text_x_mm', 'address_top_mm', 'address_h_mm', 'body_top_mm')}
        left = geometry['text_x_mm'] * mm
        address_top = geometry['address_top_mm'] * mm
        sender_end = text('sender_text', left, address_top-9*mm, 80*mm, size=7)
        recipient_end = text('recipient_text', left, address_top, 77*mm)
        if recipient_end:
            if regions[-1]['height'] > geometry['address_h_mm']*mm:
                raise SpecError('Die Empfängeranschrift passt nicht in das Brief-Fenster.')
            # Keep the document body out of the visible envelope window.
            window_end = (geometry['body_top_mm'] - 10) * mm
        if not (sender_end or recipient_end):
            address_top = max(12*mm, max(company_end, logo_end) + gap)
    elif first:
        text('recipient_text', left, address_top, half)
    text('details_text', right-half, address_top, half, 2)
    end = max(logo_end, window_end, *(r['top']+r['height'] for r in regions))
    bottom = end + gap if end else 0
    if bottom > page_height-45*mm:
        raise SpecError('Die Kopfzeile ist zu hoch. Bitte ihre Daten kürzen.')
    return regions, bottom


def prepare_headers(spec):
    """Reserve space before pagination; preserve the user's lower page margin."""
    try:
        from .app.spec import load_spec, parse_length
    except ImportError:
        from app.spec import load_spec, parse_length
    result = deepcopy(spec)
    page = load_spec(result).page
    width, height = page.points()
    headers = [(group, node['props'])
               for group, nodes in result.get('decorations', {}).items()
               for node in nodes if node.get('type') == 'document_header']
    if not headers:
        return result
    margins = result['page'].setdefault('margins', {})
    base = next((props['_base_top'] for _, props in headers if '_base_top' in props),
                parse_length(margins.get('top'), 0))
    first_top = base
    for group, props in headers:
        output = props.get('_output') or {}
        if output.get('art') == 'brief':
            try:
                from documents.din_brief import geometrie
                g = geometrie(output.get('brief_form') or 'B', umschlag=output.get('umschlag'))
                props['_address_geometry'] = {key: getattr(g, key) for key in
                    ('text_x_mm', 'address_top_mm', 'address_h_mm', 'body_top_mm')}
            except ImportError:
                pass
        else:
            props.pop('_address_geometry', None)
        regions, bottom = header_layout(props, width, height)
        _, later_bottom = header_layout(props, width, height, first=False)
        props['_regions'] = [{k: v for k, v in r.items() if k != 'paragraph'} for r in regions]
        props['_bottom'] = bottom
        props['_later_bottom'] = later_bottom
        props['_base_top'] = base
        if group in ('all', 'first'):
            first_top = max(first_top, bottom)
    margins['top'] = first_top
    return result


def prepare_instance(spec, output, *, referenz=None):
    """Refresh output geometry without rebinding manually edited fields."""
    story = spec.get('story') or []
    result = (upgrade_header(spec, allow_bound=True) if story and story[0].get('type') == 'image'
              else deepcopy(spec))
    for nodes in result.get('decorations', {}).values():
        for node in nodes:
            if node.get('type') == 'document_header':
                props = node['props']
                props['_output'] = deepcopy(output or {})
                if referenz and props.get('details_text'):
                    # Old saved instances may contain a label with no value.
                    props['details_text'] = re.sub(
                        r'(^|<br\s*/?>|\n)Referenz:[ \t]*(?=<br\s*/?>|\n|$)',
                        lambda match: f"{match[1]}Referenz: {escape(referenz)}",
                        props['details_text'], flags=re.I)
    return prepare_headers(result)


def draw_header(canvas, props, width, height, page):
    from reportlab.lib.utils import ImageReader
    try:
        from .app.render import StoryBuilder
    except ImportError:
        from app.render import StoryBuilder
    regions, _ = header_layout(props, width, height, first=page == 1)
    for region in regions:
        region['paragraph'].drawOn(canvas, region['x'], height-region['top']-region['height'])
    source = props.get('file')
    if source and props.get('show_logo', True):
        source = StoryBuilder._bild_datenquelle(source)
        from reportlab.lib.units import mm
        rect={'x':25,'top':12,'width':40,'height':22,**_positions(props).get('logo',{})}
        logo_width = rect['width'] * mm
        align = rect.get('align')
        x = _aligned_x(align, rect['x'] * mm, logo_width, width)
        anchor = {'center': 'c', 'right': 'e'}.get(align, 'w')
        canvas.drawImage(ImageReader(source), x, height-(rect['top']+rect['height'])*mm,
                         width=logo_width, height=rect['height']*mm, preserveAspectRatio=True,
                         anchor=anchor, mask='auto')
