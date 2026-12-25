"""Data-only page headers with shared, automatic print geometry."""
from copy import deepcopy
from html import escape, unescape
import re

CONTENT_KEYS = ('company_text', 'recipient_text', 'details_text', 'sender_text')
LEGACY_DETAILS_TEXT = '{{beleg.nummer_label}}: {{beleg.nummer}}<br/>Datum: {{beleg.datum}}'
DEFAULT_DETAILS_TEXT = LEGACY_DETAILS_TEXT + '<br/>Issuer: {{beleg.bearbeiter}}'
DEFAULTS = {
    'company_text': '<b>{{firma.name}}</b><br/>{{firma.adresse}}<br/>{{firma.kontakt}}',
    'recipient_text': '{{kunde.name}}<br/>{{kunde.adresse}}',
    'details_text': DEFAULT_DETAILS_TEXT,
    'sender_text': '{{firma.name}} · {{firma.adresse}}',
    'sortwareImageId': 'firma.logo', 'file': '', 'show_logo': True,
}


_POSTORT = re.compile(r',\s*(?=(?:[A-Z]{1,3}[- ]\s*)?\d{4,5}\s+[^\d,])')


def anschrift_zeilen(record):
    """Use structured postal lines first; split old one-line German-style addresses safely."""
    def split(zeile):
        return [v.strip() for v in _POSTORT.split(zeile) if v.strip()]

    raw = record.get('adresse_zeilen')
    if isinstance(raw, (tuple, list)):
        vorhanden = [abschnitt for line in raw if isinstance(line, str)
                     for line in line.splitlines() for abschnitt in split(line)]
        if vorhanden:
            return vorhanden
    if isinstance(raw, str) and raw.strip():
        return [abschnitt for line in raw.splitlines() for abschnitt in split(line)]
    frei = str(record.get('adresse') or '').strip()
    if frei:
        return [abschnitt for line in frei.splitlines() for abschnitt in split(line)]
    strasse = str(record.get('strasse') or '').strip()
    ort = ' '.join(str(record.get(key) or '').strip() for key in ('plz', 'ort')).strip()
    land = str(record.get('land') or '').strip()
    return [value for value in (strasse, ort, land) if value]


def briefkopf_adresszeilen_binden(spec, context):
    """A standalone address field is postal multiline; inline and static designs stay as written."""
    scopes = {
        'company_text': ('firma',),
        'recipient_text': ('kunde', 'empfaenger'),
    }
    for nodes in spec.get('decorations', {}).values():
        for node in nodes:
            if node.get('type') != 'document_header':
                continue
            props = node.get('props') or {}
            for field, names in scopes.items():
                text = props.get(field)
                if not isinstance(text, str) or '.adresse' not in text:
                    continue
                marker = re.compile(r'\{\{\s*(?:'+'|'.join(names)+r')\.adresse\s*\}\}')
                multiline = '<br/>'.join(escape(zeile).replace('{', '&#123;').replace('}', '&#125;')
                                          for zeile in anschrift_zeilen(context.get(names[0]) or {}))
                teile = re.split(r'(<br\s*/?>|\r?\n)', text, flags=re.I)
                for i in range(0, len(teile), 2):
                    if marker.fullmatch(re.sub(r'<[^>]+>', '', teile[i]).strip()):
                        teile[i] = marker.sub(lambda _m: multiline, teile[i])
                props[field] = ''.join(teile)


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


def stock_bearbeiter_field(spec):
    """Add the editable author line to unedited generated document templates."""
    result = upgrade_header(spec)
    marker = re.compile(r"\{\{\s*(?:beleg\.)?bearbeiter\s*\}\}|\b(?:Bearbeiter|Issuer)\s*:", re.I)
    for section in result.get("decorations", {}).values():
        for node in section:
            if node.get("type") != "document_header":
                continue
            props = node["props"]
            details = str(props.get("details_text") or "")
            if not details or marker.search(details):
                continue
            line = "<br/>Issuer: {{beleg.bearbeiter}}"
            before_reference = re.search(
                r"\{\{\s*#referenz\s*\}\}|<br\s*/?>\s*(?:Referenz|Fällig am):", details, re.I)
            i = before_reference.start() if before_reference else len(details)
            props["details_text"] = details[:i] + line + details[i:]
    return result


def unedited_system_doc(doc):
    meta = doc.get("meta") or {}
    return bool(meta.get("word_counterpart") and doc["spec"].get("system_layout")
                and int(doc.get("revision") or meta.get("revision", 1))
                <= int(meta.get("generated_revision", 1)))


_BELEGINFO_ID = "sortware_beleginformationen"
_INFO_BREAK = re.compile(r"<br\s*/?>|\n", re.I)
_INFO_MARKER = re.compile(r"\{\{\s*([a-z_]\w*(?:\.[a-z_]\w*)*)\s*\}\}", re.I)
_INFO_KEYS = {
    "nummer": "nummer", "nummer_label": "nummer", "datum": "datum",
    "kundennr": "kundennr", "bearbeiter": "bearbeiter", "referenz": "referenz",
    "bestellnr": "referenz", "bestellnr_label": "referenz",
    "faellig": "faellig", "leistungsinfo": "leistung",
    "leistungsdatum": "leistung", "leistungszeitraum": "leistung",
}
_INFO_LABELS = {
    "beleg-nr.": "nummer", "rechnungs-nr.": "nummer", "datum": "datum",
    "kundennummer": "kundennr", "kundennr": "kundennr", "bearbeiter": "bearbeiter", "issuer": "bearbeiter",
    "referenz": "referenz", "fällig am": "faellig", "fällig": "faellig",
    "intervall": "abo.intervall", "laufzeit": "abo.laufzeit", "abrechnung": "abo.abrechnung",
    "leistungsdatum": "leistung",
    "liefer-/leistungsdatum": "leistung", "leistungszeitraum": "leistung",
}


def _info_var(key):
    parts = key.lower().split(".")
    if len(parts) == 1 or (len(parts) == 2 and parts[0] == "beleg"):
        return _INFO_KEYS.get(parts[-1])
    if parts in (["kunde", "kundennr"], ["empfaenger", "kundennr"]):
        return "kundennr"
    if parts[0] in {"abo", "angebot", "auftrag", "lieferung", "kasse", "gutschein",
                    "aenderung", "formular", "custom", "reisekosten", "reise"}:
        return key.lower()
    return None


def _info_lines(value):
    # Word places the separator INSIDE the optional section. Move it out
    # before splitting, so the opening and closing tags stay on one row.
    value = re.sub(r"(\{\{\s*#\s*[\w.]+\s*\}\})(<br\s*/?>|\n)",
                   r"\2\1", str(value or ""), flags=re.I)
    return _INFO_BREAK.split(value)


def _literal_info(line):
    plain = unescape(re.sub(r"<[^>]*>", "", line)).strip()
    label, _, value = plain.partition(":")
    key = _INFO_LABELS.get(label.strip().casefold())
    if not key:
        number = re.match(r"^(?:Beleg|Rechnungs)-Nr\.\s+(.+)$", plain, re.I)
        if number:
            return "nummer", number[1].strip()
    return key, value.strip()


def _beleginfo_position(story):
    """Find the title even in old templates with a leading spacer."""
    pos = 0
    for i, node in enumerate(story[:12]):
        typ = node.get("type")
        if typ not in ("spacer", "paragraph", "heading"):
            break
        text = str((node.get("props") or {}).get("text", ""))
        title = (typ == "heading" or str(node.get("id", "")).startswith("system_compact_title")
                 or re.search(r"\{\{\s*(?:beleg\.)?(?:titel|nummer)\s*\}\}", text))
        if title:
            pos = i + 1
        elif pos and typ == "paragraph" and text.strip():
            break
    return pos


def _kompakte_rechnung(spec):
    if spec.get("system_layout") in ("rechnung_kompakt", "rechnungskorrektur"):
        return True
    if not spec.get("word_import"):
        return False
    # Older, genuine compact Word counterparts do not carry system_layout.
    for node in (spec.get("story") or [])[:5]:
        text = str((node.get("props") or {}).get("text", ""))
        if re.search(r"\{\{\s*(?:beleg\.)?titel\s*\}\}", text) and re.search(
                r"\{\{\s*(?:beleg\.)?nummer_label\s*\}\}", text):
            return True
    return False


def _anker_beleginfo(spec, block, used, *, gebunden=False):
    props = block["props"]
    if props.get("beleginfoPlacement") is not None:
        return
    props["beleginfoPlacement"] = "address_right"
    if props.get("fontSize", 9) == 9:
        props["fontSize"] = 10
    if gebunden or "leistung" in used or not _kompakte_rechnung(spec):
        return
    lines = _info_lines(props.get("text"))
    i = next((i for i, line in enumerate(lines) if any(
        _info_var(var) == "faellig" for var in _INFO_MARKER.findall(line))), len(lines))
    lines.insert(i, "{{beleg.leistungsinfo}}")
    props["text"] = "<br/>".join(lines)


def dokumentinfo_anker(spec):
    """Return the chosen first-page header ID and separate story paragraph."""
    deco = spec.decorations
    target = next((node for node in [*deco.all, *deco.first]
                   if node.type == "document_header"), None)
    if target is None:
        return None, None
    content = next((node for node in spec.story if node.type == "paragraph"
                    and node.props.get("beleginfoPlacement") == "address_right"), None)
    return (target.id, content) if content is not None else (None, None)


# Keep the persisted German identifier; change only the standard visible caption.
_ISSUER_TOKEN = r"(?:beleg\.|custom\.vertrag\.)?bearbeiter"
_ISSUER_FIELD = re.compile(
    r"(?<!\w)Bearbeiter(?=\s*:\s*(?:<[^>]+>\s*)*(?:\{\{\s*#\s*" + _ISSUER_TOKEN +
    r"\s*\}\}\s*)?\{\{\s*" + _ISSUER_TOKEN + r"\s*\}\})", re.I)
_ISSUER_BOUND = re.compile(r"(^|<br\s*/?>|\n)(\s*(?:<[^>]+>\s*)*)Bearbeiter(?=\s*:)", re.I)


def _issuer_caption(nodes, *, gebunden=False):
    for node in nodes:
        props = node.get('props') or {}
        typ = node.get('type')
        for key in ('text', 'details_text'):
            value = props.get(key)
            if not isinstance(value, str):
                continue
            value = _ISSUER_FIELD.sub('Issuer', value)
            if gebunden and (
                key == 'details_text' and typ == 'document_header'
                or key == 'text' and (props.get('beleginfoPlacement') == 'address_right'
                    or str(node.get('id', '')).startswith(_BELEGINFO_ID))
            ):
                value = _ISSUER_BOUND.sub(r"\1\2Issuer", value)
            props[key] = value
        if typ == 'table' and str(props.get('cellStyle', '')).startswith('VertragDaten'):
            # Earlier standard contract templates put the same field in a cell
            # with a bold caption, on a separate line above the value.
            marker = '<b>Bearbeiter</b></font><br/>'
            variable = '{{custom.vertrag.bearbeiter}}'
            stock_cell = '<font size="8" color="#41566A">' + marker
            for row in props.get('data') or []:
                for i, cell in enumerate(row):
                    if (isinstance(cell, str) and cell.startswith(stock_cell)
                            and (gebunden or cell[len(stock_cell):] == variable)):
                        row[i] = cell.replace(marker, '<b>Issuer</b></font><br/>', 1)
        _issuer_caption(node.get('children') or [], gebunden=gebunden)


def beleginfos_in_dokument(spec, *, gebunden=False):
    """Move dynamic document data to a normal, editable text block.

    Company/recipient/branding and custom static header text remain in place.
    Other body blocks win over header copies, including during format changes.
    """
    result = deepcopy(spec)
    story = result.setdefault("story", [])
    _issuer_caption(story, gebunden=gebunden)
    for nodes in result.get("decorations", {}).values():
        _issuer_caption(nodes, gebunden=gebunden)
    used = set()

    def scan(nodes):
        for node in nodes:
            if node.get("type") == "table":
                continue  # Position columns do not duplicate document details.
            for line in _info_lines((node.get("props") or {}).get("text")):
                used.update(key for m in _INFO_MARKER.findall(line) if (key := _info_var(m)))
                if gebunden or not _INFO_MARKER.search(line):
                    key, value = _literal_info(line)
                    if key and value:
                        used.add(key)
            scan(node.get("children") or [])
    scan(story)

    moved = []
    for section in result.get("decorations", {}).values():
        for node in section:
            if node.get("type") != "document_header":
                continue
            props = node.get("props") or {}
            details = props.get("details_text")
            if not details:
                continue
            rest, changed = [], False
            for line in _info_lines(details):
                variables = _INFO_MARKER.findall(line)
                keys = {_info_var(var) for var in variables}
                if not variables and gebunden:
                    key, _ = _literal_info(line)
                    keys = {key} if key else set()
                if not keys or None in keys:
                    rest.append(line)
                    continue
                changed = True
                if not keys <= used:
                    moved.append(line)
                    used.update(keys)
            if changed:
                props["details_text"] = "<br/>".join(line for line in rest if line.strip())
    # Legacy Word templates did not always define the Bearbeiter at all.
    # Record the layout migration so deliberately removing that field later
    # stays effective after saving/reopening.
    meta = result.get("meta") or {}
    old_word = (result.get("word_import") and not gebunden and
                meta.get("sortwareBeleginfoLayout") != 2 and
                len(used & {"nummer", "datum", "kundennr", "faellig", "referenz"}) >= 2)
    if old_word and "bearbeiter" not in used:
        moved.append("Issuer: {{beleg.bearbeiter}}")
    # Keep manual text and move only an automatically generated block that
    # still sits above the document title from the previous layout.
    block = next((node for node in story if str(node.get("id", "")).startswith(_BELEGINFO_ID)), None)
    if not moved and not (old_word and block):
        if block:
            _anker_beleginfo(result, block, used, gebunden=gebunden)
        return result
    if block:
        props = block["props"]
        props["text"] = "<br/>".join(filter(None, [props.get("text"), *moved]))
        if old_word and block.get("id") == _BELEGINFO_ID:
            at = story.index(block)
            pos = _beleginfo_position(story[:at] + story[at + 1:])
            if pos > at:
                story.pop(at)
                story.insert(pos, block)
            props.setdefault("fontSize", 9)
            props.setdefault("leading", 11)
    else:
        ids = {node.get("id") for node in story}
        ident = _BELEGINFO_ID
        while ident in ids:
            ident += "_"
        block = {"id": ident, "type": "paragraph", "children": [],
                 "props": {"text": "<br/>".join(moved), "fontSize": 9, "leading": 11,
                           "spaceBefore": 3, "spaceAfter": 7}}
        story.insert(_beleginfo_position(story), block)
    _anker_beleginfo(result, block, used, gebunden=gebunden)
    if old_word:
        result["meta"] = {**meta, "sortwareBeleginfoLayout": 2}
    return result


def leere_beleginfos_entfernen(spec):
    """Drop empty generated rows, e.g. 'Bearbeiter:' on a historical record."""
    for node in spec.get("story", []):
        if not str(node.get("id", "")).startswith(_BELEGINFO_ID):
            continue
        props = node.get("props") or {}
        lines = []
        for line in _info_lines(props.get("text")):
            key, value = _literal_info(line)
            if line.strip() and (not key or value):
                lines.append(line)
        props["text"] = "<br/>".join(lines)
    story = spec.get("story", [])
    moved = any(str(node.get("id", "")).startswith(_BELEGINFO_ID) for node in story)
    story[:] = [
        node for node in story
        if not (str(node.get("id", "")).startswith(_BELEGINFO_ID)
                and not (node.get("props") or {}).get("text"))
    ]
    if moved and spec.get("word_import"):
        # The legacy compact Word example has the same automatic closing
        # sentence in two adjacent paragraphs. Leave the final styled one.
        last_closing = None
        duplicate_closings = set()
        for i, node in enumerate(story):
            if node.get("type") == "spacer":
                continue
            if node.get("type") != "paragraph":
                last_closing = None
                continue
            text = str((node.get("props") or {}).get("text") or "")
            plain = unescape(re.sub(r"<[^>]*>", "", text)).strip()
            if plain == "Vielen Dank für Ihren Auftrag.":
                if last_closing is not None:
                    duplicate_closings.add(last_closing)
                last_closing = i
            elif plain or re.search(r"<\s*img\b", text, re.I):
                last_closing = None
        if duplicate_closings:
            story[:] = [node for i, node in enumerate(story) if i not in duplicate_closings]

        # A Word field with no value often leaves an empty formatted
        # paragraph. Do not let a trailing invisible row create a last page.
        while story and story[-1].get("type") == "paragraph":
            text = str((story[-1].get("props") or {}).get("text") or "")
            if re.search(r"<\s*img\b", text, re.I) or unescape(re.sub(r"<[^>]*>", "", text)).strip():
                break
            story.pop()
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


def header_layout(props, page_width, page_height, *, first=True, beleginfo=None):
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
        if field == 'document_info' and beleginfo:
            custom_style = {k: beleginfo[k] for k in ('fontName', 'fontSize', 'textColor') if beleginfo.get(k)}
        size=custom_style.get('fontSize',size)
        x = _aligned_x(custom.get('align'), x, width, page_width)
        align={'left':0,'center':1,'right':2}.get(custom.get('align') or custom_style.get('align'),align)
        value = str((beleginfo or {}).get('text') if field == 'document_info' else props.get(field) or '')
        lines = re.split(r'<br\s*/?>|\n', value, flags=re.I)
        cleaned = []
        for line in lines:
            plain = unescape(re.sub(r'<[^>]+>', '', line)).strip()
            if plain and not (field == 'details_text' and plain in
                              ('Referenz:', 'Fällig am:', 'Kundennummer:', 'Bearbeiter:', 'Issuer:')):
                cleaned.append(line)
        if not cleaned:
            return 0
        value = '<br/>'.join(cleaned)
        style = ParagraphStyle('header', fontName=custom_style.get('fontName','Helvetica'), fontSize=size,
                               leading=size * 1.25, alignment=align,
                               textColor=custom_style.get('color', custom_style.get('textColor', '#333333')))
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
    details_end = text('details_text', right-half, address_top, half, 2)
    if first and beleginfo:
        text('document_info', right-half, max(address_top, details_end + gap if details_end else 0),
             half, 2, 10)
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
    model = load_spec(result)
    width, height = model.page.points()
    anchor_id, anchor = dokumentinfo_anker(model)
    headers = [(group, node.get('id'), node['props'])
               for group, nodes in result.get('decorations', {}).items()
               for node in nodes if node.get('type') == 'document_header']
    if not headers:
        return result
    margins = result['page'].setdefault('margins', {})
    base = next((props['_base_top'] for _, _, props in headers if '_base_top' in props),
                parse_length(margins.get('top'), 0))
    first_top = base
    for group, node_id, props in headers:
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
        regions, bottom = header_layout(props, width, height,
            beleginfo=anchor.props if anchor and node_id == anchor_id else None)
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


def draw_header(canvas, props, width, height, page, *, beleginfo=None):
    from reportlab.lib.utils import ImageReader
    try:
        from .app.render import StoryBuilder
    except ImportError:
        from app.render import StoryBuilder
    regions, _ = header_layout(props, width, height, first=page == 1, beleginfo=beleginfo)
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
