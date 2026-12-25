"""Erzeugt aus der Dokument-Spezifikation ein eigenständiges ReportLab-Skript.

Das Ergebnis braucht weder den Designer noch dessen Pakete – nur
``reportlab``. Zielgruppe sind Entwickler:innen **und** KI-Coding-Bots:
kommentierter, planar lesbarer Code, ein Element je Codeblock, in der
Reihenfolge der Story.

Aufruf: ``generate_code(spec) -> str``.
"""
from __future__ import annotations

import json
import re
from typing import Any

from .registry import ELEMENT_BY_TYPE, DECORATION_BY_TYPE
from .spec import (DocumentSpec, Node, SpecError, as_bool, eval_position,
                   parse_length, parse_length_list, parse_number, table_row_heights)

MM = 2.8346456692913386   # 1 mm in Punkten (reportlab.lib.units.mm)


# --------------------------------------------------------------- Sprachhilfen

def _lit(value: Any) -> str:
    """Python-Literal für Text/Zahlen/Listen erzeugen."""
    return json.dumps(value, ensure_ascii=False)


def _num(value: Any, default: float = 0.0) -> str:
    number = parse_number(value, default)
    if number is None:
        number = default
    if float(number).is_integer():
        return str(int(number))
    return repr(round(float(number), 4))


def _len(value: Any, default: str = "0") -> str:
    """Längenangabe als Python-Ausdruck: 12mm -> 12 * mm."""
    points = parse_length(value, None)
    if points is None:
        points = parse_length(default, 0.0) or 0.0
    if abs(points - round(points)) < 1e-9:
        return f"{int(round(points))}"
    return repr(round(points, 4))


def _unit(value: Any, default: Any = None) -> str:
    """Länge inklusive Einheit als Ausdruck, z. B. ``6 * mm``."""
    points = parse_length(value, None)
    if points is None:
        points = parse_length(default, 0.0) or 0.0
    mm_val = points / MM
    if abs(mm_val - round(mm_val)) < 1e-6 and abs(mm_val) >= 1:
        return f"{int(round(mm_val))} * mm"
    return f"{round(points, 4)}"


def _color(value: Any, default: str | None = None) -> str:
    """Farbe als ``colors.HexColor('#…')``-Ausdruck."""
    from .render import color as _to_color

    resolved = _to_color(value, None)
    if resolved is None and default:
        resolved = _to_color(default, None)
    if resolved is None:
        return "None"
    hex_value = "#%02x%02x%02x" % (int(round(resolved.red * 255)), int(round(resolved.green * 255)), int(round(resolved.blue * 255)))
    return f"colors.HexColor({_lit(hex_value)})"


def _bool(value: Any, default: bool = False) -> str:
    return "True" if as_bool(value, default) else "False"


def _id(raw: str) -> str:
    return re.sub(r"\W", "_", raw or "e") or "e"


def position_source(expr: Any) -> str:
    """Positions-Ausdruck als Python-Quelltext (``{page_h} - 12mm`` -> ``height - 12 * mm``)."""
    if isinstance(expr, (int, float)) and not isinstance(expr, bool):
        return _num(expr)
    if expr is None or expr == "":
        return "0"
    text = str(expr)
    mapping = {
        "page_w": "width", "page_h": "height", "margin_left": "margin_left",
        "margin_right": "margin_right", "margin_top": "margin_top",
        "margin_bottom": "margin_bottom", "page": "page", "pages": "pages",
    }
    for key, name in mapping.items():
        text = text.replace("{" + key + "}", name)
    text = re.sub(r"(\d+(?:\.\d+)?)\s*mm\b", r"(\1 * mm)", text)
    text = re.sub(r"(\d+(?:\.\d+)?)\s*cm\b", r"(\1 * cm)", text)
    text = re.sub(r"(\d+(?:\.\d+)?)\s*in\b", r"(\1 * inch)", text)
    text = re.sub(r"(\d+(?:\.\d+)?)\s*pt\b", r"\1", text)
    return text


# ================================================================ Vorlauf

IMPORTS = '''\
from __future__ import annotations

import copy
import re
import sys

from reportlab.graphics.charts.barcharts import HorizontalBarChart, VerticalBarChart
from reportlab.graphics.charts.legends import Legend
from reportlab.graphics.charts.linecharts import HorizontalLineChart
from reportlab.graphics.charts.piecharts import Pie
from reportlab.graphics.shapes import (Circle, Drawing, Line, Polygon, PolyLine,
                                       Rect, String)
from reportlab.graphics.widgets.markers import makeMarker
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
from reportlab.lib.pdfencrypt import StandardEncryption
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm, inch, mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas as pdfcanvas
from reportlab.platypus import (BaseDocTemplate, CondPageBreak, Flowable, Frame,
                                FrameBreak, HRFlowable, Image, KeepTogether,
                                ListFlowable, NextPageTemplate, PageBreak, PageTemplate,
                                Paragraph, Spacer, Table, TableStyle, XPreformatted)
from reportlab.platypus.tableofcontents import TableOfContents
'''

# Hilfen, die in jedes generierte Skript eingebettet werden. Reine Textteile
# ohne Formatplatzhalter – deshalb sicheres .replace() später.
HELPERS = '''
# =========================================================================
#  Hilfsfunktionen (Werksstandard des ReportLab Document Designers)
# =========================================================================

PAGE_W, PAGE_H = __PAGE_SIZE__
MARGIN_LEFT, MARGIN_RIGHT = __MARGINS_LR__
MARGIN_TOP, MARGIN_BOTTOM = __MARGINS_TB__

PLACEHOLDER_RE = re.compile(r"\\{([a-z_][a-z0-9_]*)\\}", re.I)


def substitution_context(page=1, pages=None):
    """Werte für {page}, {pages}, {title} … in Texten und Koordinaten."""
    import datetime as _dt
    now = _dt.datetime.now()
    return {
        "page": page,
        "pages": pages if pages else "?",
        "title": __TITLE__,
        "author": __AUTHOR__,
        "subject": __SUBJECT__,
        "date": now.strftime("%d.%m.%Y"),
        "time": now.strftime("%H:%M Uhr"),
        "datetime": now.strftime("%d.%m.%Y %H:%M Uhr"),
        "page_w": PAGE_W,
        "page_h": PAGE_H,
        "margin_left": MARGIN_LEFT,
        "margin_right": MARGIN_RIGHT,
        "margin_top": MARGIN_TOP,
        "margin_bottom": MARGIN_BOTTOM,
    }


def substitute(text, ctx):
    """{platzhalter} ersetzen; unbekannte Platzhalter bleiben stehen."""
    if not text or "{" not in text:
        return text

    def _rep(match):
        key = match.group(1).lower()
        if key in ctx:
            value = ctx[key]
            if isinstance(value, float):
                return f"{value:.2f}".rstrip("0").rstrip(".")
            return str(value)
        return match.group(0)

    return PLACEHOLDER_RE.sub(_rep, str(text))


class DynamicText(Flowable):
    """Text mit {page}/{pages}-Platzhaltern, die erst beim Zeichnen bekannt sind."""

    def __init__(self, template, style, align="center"):
        super().__init__()
        self.template = template
        self.style = style
        self.align = align
        self.width = 0
        self.height = 0

    def wrap(self, availWidth, availHeight):
        self.width = availWidth
        self.height = self.style.leading or 12
        return (self.width, self.height)

    def draw(self):
        canv = self.canv
        total = getattr(canv, "_rl_total_pages", None)
        text = substitute(self.template, {"page": canv.getPageNumber(),
                                          "pages": total if total else "?"})
        style = self.style
        canv.saveState()
        canv.setFont(style.fontName, style.fontSize)
        canv.setFillColor(style.textColor or colors.black)
        y = (self.height - style.fontSize) / 2.0
        if self.align == "left":
            canv.drawString(0, y, text)
        elif self.align == "right":
            canv.drawRightString(self.width, y, text)
        else:
            canv.drawCentredString(self.width / 2.0, y, text)
        canv.restoreState()


def build_styles(style_defs):
    """Basis-Stile + eigene Stile (Vererbung über 'parent')."""
    styles = {name: copy.copy(st) for name, st in getSampleStyleSheet().byName.items()}
    for name in style_defs:
        styles.pop(name, None)

    def resolve(name, stack=()):
        if name in styles:
            return styles[name]
        if name not in style_defs or name in stack:
            return styles["Normal"]
        definition = dict(style_defs[name])
        parent_name = str(definition.pop("parent", "") or "Normal")
        style = copy.copy(resolve(parent_name, stack + (name,)))
        style.name = name
        for key, value in definition.items():
            if key == "extras" and isinstance(value, dict):
                for extra_key, extra_value in value.items():
                    setattr(style, extra_key, extra_value)
            elif value is not None and value != "":
                setattr(style, key, value)
        styles[name] = style
        return style

    for name in style_defs:
        resolve(name)
    return styles


def cell_table(rows, cell_style, head_style=None, header_row=True):
    """Zelltexte in Absätze übersetzen – Markup wie <b>fett</b> funktioniert."""
    out = []
    for row_index, row in enumerate(rows):
        if not isinstance(row, (list, tuple)):
            row = [row]
        line = []
        for cell in row:
            if isinstance(cell, str):
                use = head_style if (header_row and row_index == 0 and head_style) else cell_style
                line.append(Paragraph(substitute(cell, substitution_context()), use))
            else:
                line.append(cell)
        out.append(line)
    return out


def bold_variant(style):
    """Passende fette Schrift zum gegebenen Stil ermitteln."""
    font = getattr(style, "fontName", "Helvetica")
    families = {"Helvetica": "Helvetica-Bold", "Times-Roman": "Times-Bold",
                "Times": "Times-Bold", "Courier": "Courier-Bold"}
    if font in families:
        return ParagraphStyle(style.name + "#hdr", parent=style, fontName=families[font])
    if font.endswith("-Bold"):
        return style
    return ParagraphStyle(style.name + "#hdr", parent=style, fontName=font)
'''

BUILD_TEMPLATE = '''
# =========================================================================
#  Dokument aufbauen
# =========================================================================

def build(target=__OUTPUT__, total_pages=None, first_pass=False):
    """PDF erzeugen und den Pfad zurückgeben.

    Bei aktivem Inhaltsverzeichnis oder {pages}-Platzhaltern sind zwei
    Durchläufe nötig: erst Seitenzahl zählen, dann endgültig setzen.
    """
    styles = make_styles()
    story = make_story(styles)

    page_templates = [PageTemplate(id="main", frames=make_frames(),
                                   onPage=_page_decorations(total_pages))]
    encrypt = __ENCRYPT__
    doc = DesignerDoc(
        target, total_pages=total_pages,
        pagesize=(PAGE_W, PAGE_H),
        leftMargin=MARGIN_LEFT, rightMargin=MARGIN_RIGHT,
        topMargin=MARGIN_TOP, bottomMargin=MARGIN_BOTTOM,
        title=__TITLE__, author=__AUTHOR__, subject=__SUBJECT__,
        creator=__CREATOR__, keywords=__KEYWORDS__,
        pageCompression=__COMPRESSION__, showBoundary=__SHOW_BOUNDARY__,
        encrypt=encrypt,
        pageTemplates=page_templates,
    )
    if first_pass:
        doc.build(story, canvasmaker=_canvasmaker())
        return target
    if __NEEDS_TWO_PASS__:
        import io as _io
        probe = _io.BytesIO()
        probe_doc = DesignerDoc(
            probe, spec_output=False, title=__TITLE__, author=__AUTHOR__,
            subject=__SUBJECT__, creator=__CREATOR__, keywords=__KEYWORDS__,
            pagesize=(PAGE_W, PAGE_H),
            leftMargin=MARGIN_LEFT, rightMargin=MARGIN_RIGHT,
            topMargin=MARGIN_TOP, bottomMargin=MARGIN_BOTTOM,
            pageCompression=__COMPRESSION__, showBoundary=__SHOW_BOUNDARY__,
            pageTemplates=[PageTemplate(id="main", frames=make_frames(),
                                        onPage=_page_decorations(None))],
        )
        probe_doc.build(make_story(make_styles()), canvasmaker=_canvasmaker())
        total_pages = probe_doc.page
        doc = DesignerDoc(
            target, total_pages=total_pages, pagesize=(PAGE_W, PAGE_H),
            leftMargin=MARGIN_LEFT, rightMargin=MARGIN_RIGHT,
            topMargin=MARGIN_TOP, bottomMargin=MARGIN_BOTTOM,
            title=__TITLE__, author=__AUTHOR__, subject=__SUBJECT__,
            creator=__CREATOR__, keywords=__KEYWORDS__,
            pageCompression=__COMPRESSION__, showBoundary=__SHOW_BOUNDARY__,
            encrypt=encrypt,
            pageTemplates=[PageTemplate(id="main", frames=make_frames(),
                                        onPage=_page_decorations(total_pages))],
        )
    if __USE_TOC__:
        doc.multiBuild(story, canvasmaker=_canvasmaker())
    else:
        doc.build(story, canvasmaker=_canvasmaker())
    return target


class DesignerDoc(BaseDocTemplate):
    """Erzeugt Lesezeichen, PDF-Gliederung und TOC-Einträge."""

    def __init__(self, filename, spec_output=True, total_pages=None, **kw):
        super().__init__(filename, **kw)
        self.spec_output = spec_output
        self.total_pages = total_pages
        self._outline_counter = 0

    def afterFlowable(self, flowable):
        if not isinstance(flowable, Paragraph):
            return
        style = getattr(flowable, "style", None)
        level = getattr(style, "outline_level", None)
        bookmark = getattr(flowable, "rl_bookmark", None)
        if level is None and not bookmark:
            return
        text = (flowable.getPlainText() or "Abschnitt").strip()
        key = bookmark or f"outline-{self._outline_counter}"
        self._outline_counter += 1
        self.canv.bookmarkPage(key)
        if level is None:
            return
        level = max(0, min(int(level), 4))
        self.canv.addOutlineEntry(text[:110], key, level, 0)
        if __USE_TOC__:
            self.notify("TOCEntry", (level, text, self.page))


def _canvasmaker():
    return lambda *args, **kwargs: pdfcanvas.Canvas(*args, pdfVersion=__PDF_VERSION__, **kwargs)


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else __OUTPUT__
    print("Geschrieben:", build(out))
'''


# ================================================================ Stile

def _style_defs(spec: DocumentSpec) -> str:
    """Style-Definitionen als Python-Literal mit aufgelösten Werten."""
    from .render import EXTRA_BASE_STYLES

    lines = ["STYLE_DEFS = {"]
    for name, definition in {**EXTRA_BASE_STYLES, **(spec.styles or {})}.items():
        entries = []
        for key, value in definition.items():
            if key == "extras" and isinstance(value, dict):
                for extra_key, extra_value in value.items():
                    entries.append(f"{extra_key!r}: {_literal_style_value(extra_key, extra_value)}")
                continue
            entries.append(f"{key!r}: {_literal_style_value(key, value)}")
        body = ", ".join(entries)
        lines.append(f"    {name!r}: {{{body}}},")
    lines.append("}")
    lines.append("")
    return "\n".join(lines)


def _literal_style_value(key: str, value: Any) -> str:
    """Einzelnen Stilwert in gültigen Python-Quelltext übersetzen."""
    kind = {"fontSize": "number", "leading": "number", "spaceBefore": "number",
            "spaceAfter": "number", "leftIndent": "number", "rightIndent": "number",
            "firstLineIndent": "number", "bulletFontSize": "number",
            "bulletIndent": "number", "borderWidth": "number", "borderPadding": "number",
            "borderRadius": "number", "underlineWidth": "number",
            "outline_level": "number"}.get(key)
    if value in (None, ""):
        return "None" if key in ("underlineWidth", "outline_level", "backColor",
                                 "borderColor") else "None"
    if kind == "number":
        return _num(value)
    if key in ("textColor", "backColor", "borderColor"):
        return _color(value)
    if isinstance(value, bool):
        return _bool(value)
    if key == "alignment":
        if isinstance(value, int) or (isinstance(value, str) and value.isdigit()):
            return str(int(value))
        return {"left": "TA_LEFT", "center": "TA_CENTER", "right": "TA_RIGHT",
                "justify": "TA_JUSTIFY"}.get(str(value), _lit(value))
    if isinstance(value, (int, float)):
        return _num(value)
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    return _lit(str(value))


# ============================================================== Elemente

def _emitters(spec: DocumentSpec) -> dict:
    """Zuordnung Elementtyp -> Code-Emitter."""
    return {
        "paragraph": _emit_paragraph,
        "heading": _emit_paragraph,
        "spacer": _emit_spacer,
        "hr": _emit_hr,
        "list": _emit_list,
        "preformatted": _emit_preformatted,
        "toc": _emit_toc,
        "page_number": _emit_page_number,
        "page_break": lambda s, n, e: [f"{e}story.append(PageBreak())"],
        "cond_page_break": lambda s, n, e: [
            f"{e}story.append(CondPageBreak({_unit(n.props.get('height'), '40mm')}))"],
        "frame_break": lambda s, n, e: [f"{e}story.append(FrameBreak())"],
        "next_page_template": lambda s, n, e: [
            f"{e}story.append(NextPageTemplate({_lit(str(n.props.get('name') or 'main'))}))"],
        "keep_together": _emit_keep_together,
        "signature_block": _emit_signature_block,
        "table": _emit_table,
        "image": _emit_image,
        "drawing": _emit_drawing,
        "chart_line": _emit_chart_line,
        "chart_bar": _emit_chart_bar,
        "chart_pie": _emit_chart_pie,
        "python": _emit_python,
        "raw_flowable": _emit_raw_flowable,
    }


def _comment(node: Node) -> str:
    label = ELEMENT_BY_TYPE.get(node.type, {}).get("label", node.type)
    detail = ""
    for key in ("text", "description", "title", "name"):
        value = node.props.get(key)
        if isinstance(value, str) and value.strip():
            detail = " – " + value.strip().replace("\n", " ")[:70]
            break
    return f"# [{node.type}] {label} ({node.id}){detail}"


def _style_expr(node: Node, ctx: dict) -> str:
    name = str(node.props.get("style") or "Normal")
    return f'styles[{_lit(name)}]'


def _emit_paragraph(spec: DocumentSpec, node: Node, indent: str) -> list:
    lines: list[str] = []
    heading = node.type == "heading"
    if heading:
        level = int(parse_number(node.props.get("level"), 0) or 0)
        level = max(0, min(level, 5))
        style_name = str(node.props.get("style") or f"Heading{min(level + 1, 6)}")
        outline = level if as_bool(node.props.get("toc"), True) else None
    else:
        style_name = str(node.props.get("style") or "Normal")
        raw = node.props.get("outlineLevel", -1)
        outline = None if raw in (None, "", -1, "-1") else int(raw)

    style_ref = f"styles[{_lit(style_name)}]"
    align = node.props.get("align")
    keep = as_bool(node.props.get("keepWithNext"), False) or (heading and node.props.get("keepWithNext") is None)
    overrides = []
    if align:
        overrides.append(f"alignment={ {'left': 'TA_LEFT', 'center': 'TA_CENTER', 'right': 'TA_RIGHT', 'justify': 'TA_JUSTIFY'}[str(align)] }")
    if keep:
        overrides.append("keepWithNext=1")
    if outline is not None:
        overrides.append(f"outline_level={max(0, min(outline, 5))}")
    if overrides:
        var = f"style_{_id(node.id)}"
        lines.append(f"{indent}{var} = ParagraphStyle({_lit(style_name + '#' + node.id)}, "
                     f"parent={style_ref}, {', '.join(overrides)})")
        style_ref = var

    text = str(node.props.get("text") or "")
    link = str(node.props.get("linkURL") or "").strip()
    if link:
        text = f'<link href="{link.replace(chr(34), "&quot;")}">{text}</link>'
    bullet = node.props.get("bulletText") or None
    args = f"substitute({_lit(text)}, CTX), {style_ref}"
    if bullet:
        args += f", bulletText={_lit(str(bullet))}"
    lines.append(f"{indent}{_comment(node)}")
    lines.append(f"{indent}story.append(Paragraph({args}))")
    bookmark = str(node.props.get("bookmarkName") or "").strip()
    if bookmark:
        lines.append(f"{indent}story[-1].rl_bookmark = {_lit(bookmark)}")
    return lines


def _emit_spacer(spec: DocumentSpec, node: Node, indent: str) -> list:
    return [f"{indent}{_comment(node)}",
            f"{indent}story.append(Spacer(1, {_unit(node.props.get('height'), '6mm')}))"]


def _emit_hr(spec: DocumentSpec, node: Node, indent: str) -> list:
    dash = str(node.props.get("dash") or "").strip()
    dash_expr = f"[{', '.join(_num(v) for v in dash.split())}]" if dash else "None"
    h_align = str(node.props.get("hAlign") or "left").upper()
    return [
        f"{indent}{_comment(node)}",
        f"{indent}story.append(HRFlowable(",
        f"{indent}    width={_lit(str(node.props.get('width') or '100%'))}, "
        f"thickness={_num(node.props.get('thickness'), 1)},",
        f"{indent}    color={_color(node.props.get('color'), '#3c3c3c')}, dash={dash_expr},",
        f"{indent}    lineCap={_lit(str(node.props.get('lineCap') or 'round'))}, hAlign={_lit(h_align)},",
        f"{indent}    spaceBefore={_unit(node.props.get('spaceBefore'), '2mm')}, "
        f"spaceAfter={_unit(node.props.get('spaceAfter'), '3mm')}))",
    ]


def _emit_list(spec: DocumentSpec, node: Node, indent: str) -> list:
    items = node.props.get("items") or []
    if isinstance(items, str):
        items = [line for line in items.splitlines() if line.strip()]
    style_name = str(node.props.get("style") or "Normal")
    bullet_type = str(node.props.get("bulletType") or "disc")
    start = node.props.get("start")
    bullet_font = str(node.props.get("bulletFontName") or "Helvetica")
    symbol_map = {"disc": "l", "circle": "o", "square": "n"}
    if bullet_type in symbol_map:
        bullet_type, start = "bullet", symbol_map[bullet_type]
        bullet_font = "ZapfDingbats"
    elif bullet_type == "bullet":
        start = start or "●"

    var = f"items_{_id(node.id)}"
    lines = [f"{indent}{_comment(node)}",
             f"{indent}{var} = ["]
    for item in items:
        if isinstance(item, dict):
            text = str(item.get("text", ""))
        else:
            text = str(item)
        lines.append(f"{indent}    Paragraph(substitute({_lit(text)}, CTX), styles[{_lit(str(style_name))}]),")
    lines.append(f"{indent}]")
    args = [f"{var}", f"bulletType={_lit(bullet_type)}",
            f"leftIndent={_unit(node.props.get('leftIndent'), '6mm')}",
            f"bulletFontName={_lit(bullet_font)}",
            f"bulletFontSize={_num(node.props.get('bulletFontSize'), 10)}",
            f"spaceBefore={_unit(node.props.get('spaceBefore'), '2mm')}",
            f"spaceAfter={_unit(node.props.get('spaceAfter'), '3mm')}"]
    if start not in (None, ""):
        args.append(f"start={_lit(str(start))}")
    fmt = node.props.get("bulletFormat")
    if fmt and bullet_type != "bullet":
        args.append(f"bulletFormat={_lit(str(fmt))}")
    lines.append(f"{indent}story.append(ListFlowable({', '.join(args)}))")
    return lines


def _emit_preformatted(spec: DocumentSpec, node: Node, indent: str) -> list:
    style_name = str(node.props.get("style") or "Normal")
    dedent = "1" if as_bool(node.props.get("dedent"), True) else "0"
    return [
        f"{indent}{_comment(node)}",
        f"{indent}story.append(XPreformatted(substitute({_lit(str(node.props.get('text') or ''))}, CTX), "
        f"styles[{_lit(style_name)}], dedent={dedent}))",
    ]


def _emit_toc(spec: DocumentSpec, node: Node, indent: str) -> list:
    lines: list[str] = []
    title = str(node.props.get("title") or "").strip()
    if title:
        lines.append(f"{indent}{_comment(node)}")
        lines.append(f"{indent}story.append(Paragraph(substitute({_lit(title)}, CTX), "
                     f"styles[{_lit(str(node.props.get('titleStyle') or 'Heading1'))}]))")
    names = node.props.get("levelStyles") or ["Normal"]
    if isinstance(names, str):
        names = [n.strip() for n in names.split(",") if n.strip()]
    indent_mm = parse_length(node.props.get("levelStylesIndent"), 6 * MM) or 6 * MM
    lines.append(f"{indent}toc_styles = [")
    for i in range(6):
        name = str(names[i] if i < len(names) else names[-1])
        lines.append(f"{indent}    ParagraphStyle({_lit(f'toc{i}')}, parent=styles[{_lit(name)}], "
                     f"leftIndent={round(indent_mm * i / MM, 3)} * mm, firstLineIndent=0, "
                     f"spaceBefore=1, spaceAfter=1),")
    lines.append(f"{indent}]")
    lines.append(f"{indent}story.append(TableOfContents(")
    lines.append(f"{indent}    levelStyles=toc_styles, "
                 f"dotsMinLevel={int(parse_number(node.props.get('dots'), 0) or 0)}))")
    lines.append(f"{indent}story[-1].spaceBefore = {_unit(node.props.get('spaceBefore'), '4mm')}")
    lines.append(f"{indent}story[-1].spaceAfter = {_unit(node.props.get('spaceAfter'), '4mm')}")
    return lines


def _emit_page_number(spec: DocumentSpec, node: Node, indent: str) -> list:
    style_name = str(node.props.get("style") or "Normal")
    align = str(node.props.get("align") or "center")
    return [
        f"{indent}{_comment(node)}",
        f"{indent}story.append(DynamicText({_lit(str(node.props.get('text') or 'Seite {page} von {pages}'))}, "
        f"styles[{_lit(style_name)}], {_lit(align)}))",
    ]


def _emit_signature_block(spec: DocumentSpec, node: Node, indent: str) -> list:
    from .signature_block import signature_parts

    return _emit_keep_together(spec, node.model_copy(update={"children": signature_parts(node)}), indent)


def _emit_keep_together(spec: DocumentSpec, node: Node, indent: str) -> list:
    """Kind-Elemente in einen eigenen Block schreiben und zusammenhalten."""
    var = f"block_{_id(node.id)}"
    lines = [f"{indent}{_comment(node)}", f"{indent}{var} = []"]
    emitters = _emitters(spec)
    inner_indent = indent
    for child in node.children:
        emitter = emitters.get(child.type)
        if emitter is None:
            lines.append(f"{inner_indent}# [!] '{child.type}' wird nicht unterstützt")
            continue
        lines.append(f"{inner_indent}# {child.id}")
        child_lines = emitter(spec, child, inner_indent)
        lines.extend(_retarget(child_lines, var))
    lines.append(f"{indent}story.append(KeepTogether({var}))")
    after = parse_length(node.props.get("spaceAfter"), 0) or 0
    if after:
        lines.append(f"{indent}story.append(Spacer(1, {_unit(node.props.get('spaceAfter'), '0')}))")
    return lines


def _retarget(lines: list, target: str) -> list:
    """Aus ``story.append(...)`` im Kindblock ``<target>.append(...)`` machen."""
    out = []
    for line in lines:
        line = line.replace("story.append(", f"{target}.append(")
        line = line.replace("story[-1]", f"{target}[-1]")
        line = line.replace("story.extend(", f"{target}.extend(")
        out.append(line)
    return out


def _emit_table(spec: DocumentSpec, node: Node, indent: str) -> list:
    data = node.props.get("data") or []
    cell_style = str(node.props.get("cellStyle") or "Normal")
    header_on = as_bool(node.props.get("headerRow"), True) and len(data) > 0
    cols = parse_length_list(node.props.get("colWidths"))
    rows_h = table_row_heights(node.props.get("rowHeights"), len(data))

    lines = [f"{indent}{_comment(node)}", f"{indent}data_{_id(node.id)} = ["]
    for row in data:
        if not isinstance(row, (list, tuple)):
            row = [row]
        lines.append(f"{indent}    [{', '.join(_cell_literal(c) for c in row)}],")
    lines.append(f"{indent}]")
    lines.append(f"{indent}table_{_id(node.id)} = Table(")
    lines.append(f"{indent}    cell_table(data_{_id(node.id)}, styles[{_lit(cell_style)}], "
                 f"head_style=bold_variant(styles[{_lit(cell_style)}]), header_row={_bool(header_on)}),")
    lines.append(f"{indent}    colWidths={[round(c, 4) if c is not None else None for c in cols] if cols else None},")
    if rows_h:
        lines.append(f"{indent}    rowHeights={[round(r, 4) if r is not None else None for r in rows_h]},")
    lines.append(f"{indent}    repeatRows={int(parse_number(node.props.get('repeatRows'), 0) or 0)},")
    lines.append(f"{indent}    hAlign={_lit(str(node.props.get('hAlign') or 'left').upper())},")
    lines.append(f"{indent}    splitInRow={1 if as_bool(node.props.get('splitInRow')) else 0},")
    lines.append(f"{indent})")
    lines.append(f"{indent}table_{_id(node.id)}.setStyle(TableStyle([")
    for cmd in _table_commands(spec, node, header_on):
        lines.append(f"{indent}    {cmd},")
    lines.append(f"{indent}]))")
    lines.append(f"{indent}table_{_id(node.id)}.spaceBefore = {_unit(node.props.get('spaceBefore'), '2mm')}")
    lines.append(f"{indent}table_{_id(node.id)}.spaceAfter = {_unit(node.props.get('spaceAfter'), '4mm')}")
    lines.append(f"{indent}story.append(table_{_id(node.id)})")
    return lines


def _cell_literal(cell: Any) -> str:
    if isinstance(cell, str):
        return _lit(cell)
    if cell is None:
        return "''"
    if isinstance(cell, bool):
        return _lit(cell)
    if isinstance(cell, (int, float)):
        return repr(cell)
    return _lit(str(cell))


def _table_commands(spec: DocumentSpec, node: Node, header_on: bool) -> list:
    """Gleiche Befehlsliste wie der Renderer, aber als Python-Ausdrücke."""
    width = parse_number(node.props.get("borderWidth"), 0.5) or 0.5
    border = _color(node.props.get("borderColor"), "#c9c9c9")
    cmds = [
        "('LEFTPADDING', (0, 0), (-1, -1), 5)",
        "('RIGHTPADDING', (0, 0), (-1, -1), 5)",
        "('TOPPADDING', (0, 0), (-1, -1), 4)",
        "('BOTTOMPADDING', (0, 0), (-1, -1), 4)",
        "('VALIGN', (0, 0), (-1, -1), 'TOP')",
    ]
    borders = str(node.props.get("borders") or "all")
    if borders == "all":
        cmds.append(f"('GRID', (0, 0), (-1, -1), {_num(width)}, {border})")
    elif borders == "horizontal":
        cmds.append(f"('LINEABOVE', (0, 0), (-1, 0), {_num(width)}, {border})")
        cmds.append(f"('LINEBELOW', (0, 0), (-1, -1), {_num(width)}, {border})")
    elif borders == "vertical":
        cmds.append(f"('LINEAFTER', (0, 0), (-1, -1), {_num(width)}, {border})")
    elif borders == "outer":
        cmds.append(f"('BOX', (0, 0), (-1, -1), {_num(width)}, {border})")

    if header_on:
        cmds.append(f"('BACKGROUND', (0, 0), (-1, 0), {_color(node.props.get('headerColor'), '#217346')})")
        cmds.append(f"('TEXTCOLOR', (0, 0), (-1, 0), {_color(node.props.get('headerTextColor'), '#ffffff')})")
        cmds.append("('VALIGN', (0, 0), (-1, 0), 'MIDDLE')")

    if as_bool(node.props.get("altRow")):
        cmds.append(f"('ROWBACKGROUNDS', (0, {1 if header_on else 0}), (-1, -1), "
                    f"[colors.white, {_color(node.props.get('altColor'), '#f2f2f2')}])")

    for entry in node.props.get("commands") or []:
        cmds.append(_table_command_literal(entry))
    return cmds


def _table_command_literal(entry: Any) -> str:
    if isinstance(entry, dict):
        command = str(entry.get("command") or entry.get("cmd") or "").upper()
        start = entry.get("start") or [0, 0]
        end = entry.get("end") or start
        values = entry.get("values")
        if values is None:
            values = [v for k, v in entry.items()
                      if k not in ("command", "cmd", "start", "end", "values")]
        args = ", ".join(_command_value_literal(v) for v in values)
        return (f"({command!r}, ({int(start[1])}, {int(start[0])}), "
                f"({int(end[1])}, {int(end[0])})" + (f", {args}" if args else "") + ")")
    if isinstance(entry, (list, tuple)) and len(entry) >= 5:
        return repr(tuple(entry))
    return repr(tuple(entry))


def _command_value_literal(value: Any) -> str:
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("#") and len(text) in (4, 7, 9):
            return _color(text)
    return _lit(value) if isinstance(value, str) else repr(value)


def _emit_image(spec: DocumentSpec, node: Node, indent: str) -> list:
    source = str(node.props.get("file") or "")
    width = node.props.get("width")
    height = node.props.get("height")
    mask_raw = str(node.props.get("mask") or "auto")
    mask = "None" if mask_raw == "None" else _lit(mask_raw)
    width_expr = f"{_unit(width)}" if parse_length(width, None) is not None else "None"
    height_expr = f"{_unit(height)}" if parse_length(height, None) is not None else "None"
    if width_expr == "None" and height_expr == "None":
        width_expr = "None"
    args = [f"{_lit(source)}", f"width={width_expr}", f"height={height_expr}",
            f"mask={mask}", f"hAlign={_lit(str(node.props.get('hAlign') or 'CENTER').upper())}",
            f"useDPI={_bool(node.props.get('useDPI'))}"]
    return [f"{indent}{_comment(node)}",
            f"{indent}story.append(Image({', '.join(args)}))"]


def _emit_drawing(spec: DocumentSpec, node: Node, indent: str) -> list:
    width = int(parse_number(node.props.get("width"), 400) or 400)
    height = int(parse_number(node.props.get("height"), 200) or 200)
    var = f"drawing_{_id(node.id)}"
    lines = [f"{indent}{_comment(node)}", f"{indent}{var} = Drawing({width}, {height})"]
    for shape in node.props.get("shapes") or []:
        lines.append(f"{indent}{var}.add({_shape_literal(shape)})")
    lines.append(f"{indent}story.append({var})")
    return lines


def _shape_literal(spec_shape: Any) -> str:
    if not isinstance(spec_shape, dict):
        raise SpecError("Jede Form muss ein Objekt sein.")
    kind = str(spec_shape.get("type") or "").lower()
    fill = _color(spec_shape.get("fill")) if spec_shape.get("fill") else "None"
    stroke = _color(spec_shape.get("stroke")) if spec_shape.get("stroke") else "None"
    thickness = _num(spec_shape.get("thickness", 1), 1)
    points = spec_shape.get("points") or []
    if points and isinstance(points[0], (list, tuple)):
        points = [c for pt in points for c in pt]
    flat = ", ".join(_num(v) for v in points)
    if kind == "rect":
        return (f"Rect({_num(spec_shape.get('x', 0))}, {_num(spec_shape.get('y', 0))}, "
                f"{_num(spec_shape.get('width', 10))}, {_num(spec_shape.get('height', 10))}, "
                f"rx={_num(spec_shape.get('radius', 0), 0)}, fillColor={fill}, "
                f"strokeColor={stroke}, strokeWidth={thickness})")
    if kind == "line":
        dash = str(spec_shape.get("dash") or "").strip()
        dash_expr = f"[{', '.join(_num(v) for v in dash.split())}]" if dash else "None"
        return (f"Line({_num(spec_shape.get('x1', 0))}, {_num(spec_shape.get('y1', 0))}, "
                f"{_num(spec_shape.get('x2', 0))}, {_num(spec_shape.get('y2', 0))}, "
                f"strokeColor={stroke or 'colors.black'}, strokeWidth={thickness}, "
                f"strokeDashArray={dash_expr})")
    if kind == "circle":
        return (f"Circle({_num(spec_shape.get('cx', 0))}, {_num(spec_shape.get('cy', 0))}, "
                f"{_num(spec_shape.get('r', 10))}, fillColor={fill}, strokeColor={stroke}, "
                f"strokeWidth={thickness})")
    if kind == "polyline":
        return f"PolyLine([{flat}], strokeColor={stroke or 'colors.black'}, strokeWidth={thickness})"
    if kind == "polygon":
        return f"Polygon([{flat}], fillColor={fill}, strokeColor={stroke}, strokeWidth={thickness})"
    if kind == "string":
        return (f"String({_num(spec_shape.get('x', 0))}, {_num(spec_shape.get('y', 0))}, "
                f"{_lit(str(spec_shape.get('text', '')))}, fontName={_lit(str(spec_shape.get('font', 'Helvetica')))}, "
                f"fontSize={_num(spec_shape.get('size', 10))}, fillColor={fill or 'colors.black'}, "
                f"textAnchor={_lit(str(spec_shape.get('anchor', 'start')))})")
    raise SpecError(f"Unbekannte Form '{kind}'.")


def _chart_data(node: Node) -> list:
    value = node.props.get("data")
    if isinstance(value, str):
        value = json.loads(value)
    if value and not isinstance(value[0], (list, tuple)):
        value = [value]
    return [[float(v) for v in row] for row in (value or [])]


def _emit_chart_line(spec: DocumentSpec, node: Node, indent: str) -> list:
    width = int(parse_number(node.props.get("width"), 400) or 400)
    height = int(parse_number(node.props.get("height"), 200) or 200)
    data = _chart_data(node)
    cats = [str(c) for c in (node.props.get("categories") or [])]
    var = f"chart_{_id(node.id)}"
    lines = [f"{indent}{_comment(node)}",
             f"{indent}{var}_drawing = Drawing({width}, {height})",
             f"{indent}{var} = HorizontalLineChart()",
             f"{indent}{var}.data = {data}"]
    if not cats and data:
        cats = [str(i + 1) for i in range(len(data[0]))]
    lines.append(f"{indent}{var}.categoryAxis.categoryNames = {cats}")
    for key in ("valueMin", "valueMax"):
        if node.props.get(key) not in (None, ""):
            lines.append(f"{indent}{var}.valueAxis.{key} = {_num(node.props.get(key))}")
    grid = str(node.props.get("grid") or "both")
    horiz, vert = {"both": (1, 1), "horizontal": (1, 0), "vertical": (0, 1),
                   "none": (0, 0)}.get(grid, (1, 1))
    lines.append(f"{indent}{var}.valueAxis.visibleGrid = {horiz}")
    lines.append(f"{indent}{var}.categoryAxis.visibleGrid = {vert}")
    lines.append(f"{indent}{var}.valueAxis.gridStrokeColor = colors.HexColor('#dcdcdc')")
    lines.append(f"{indent}{var}.valueAxis.gridStrokeWidth = 0.5")
    palette = _palette_literal(node.props.get("colors"), len(data))
    lines.append(f"{indent}for i, series_color in enumerate({palette}):")
    lines.append(f"{indent}    {var}.lines[i].strokeColor = series_color")
    lines.append(f"{indent}    {var}.lines[i].strokeWidth = {_num(node.props.get('strokeWidth'), 1.5)}")
    if as_bool(node.props.get("showDots"), True):
        lines.append(f"{indent}    marker = makeMarker('FilledCircle')")
        lines.append(f"{indent}    marker.size = 4")
        lines.append(f"{indent}    marker.fillColor = series_color")
        lines.append(f"{indent}    {var}.lines[i].symbol = marker")
    lines.append(f"{indent}{var}.x, {var}.y = 42, {26 if as_bool(node.props.get('legend'), True) and len(data) else 14}")
    lines.append(f"{indent}{var}.width, {var}.height = max(40, {width} - 52), max(30, {height} - 44)")
    lines.append(f"{indent}{var}_drawing.add({var})")
    _emit_title_and_legend(lines, indent, node, var, width, palette,
                           [f"Reihe {i + 1}" for i in range(len(data))])
    lines.append(f"{indent}story.append({var}_drawing)")
    return lines


def _emit_chart_bar(spec: DocumentSpec, node: Node, indent: str) -> list:
    width = int(parse_number(node.props.get("width"), 400) or 400)
    height = int(parse_number(node.props.get("height"), 200) or 200)
    data = _chart_data(node)
    cats = [str(c) for c in (node.props.get("categories") or [])]
    if not cats and data:
        cats = [str(i + 1) for i in range(len(data[0]))]
    cls = "HorizontalBarChart" if as_bool(node.props.get("horizontal")) else "VerticalBarChart"
    var = f"chart_{_id(node.id)}"
    lines = [f"{indent}{_comment(node)}",
             f"{indent}{var}_drawing = Drawing({width}, {height})",
             f"{indent}{var} = {cls}()",
             f"{indent}{var}.data = {data}",
             f"{indent}{var}.categoryAxis.categoryNames = {cats}"]
    if as_bool(node.props.get("stacked")):
        lines.append(f"{indent}{var}.categoryAxis.style = 'stacked'")
    lines.append(f"{indent}{var}.barSpacing = {_num(node.props.get('barSpacing'), 8)}")
    lines.append(f"{indent}{var}.groupSpacing = {_num(node.props.get('groupSpacing'), 16)}")
    for key in ("valueMin", "valueMax"):
        if node.props.get(key) not in (None, ""):
            lines.append(f"{indent}{var}.valueAxis.{key} = {_num(node.props.get(key))}")
    if not as_bool(node.props.get("showValueAxis"), True):
        lines.append(f"{indent}{var}.valueAxis.visible = 0")
    palette = _palette_literal(node.props.get("colors"), len(data))
    lines.append(f"{indent}for i, series_color in enumerate({palette}):")
    lines.append(f"{indent}    {var}.bars[(i, None)].fillColor = series_color")
    lines.append(f"{indent}    {var}.bars[(i, None)].strokeColor = series_color")
    lines.append(f"{indent}{var}.x, {var}.y = 42, {26 if as_bool(node.props.get('legend'), True) and len(data) else 14}")
    lines.append(f"{indent}{var}.width, {var}.height = max(40, {width} - 52), max(30, {height} - 44)")
    lines.append(f"{indent}{var}_drawing.add({var})")
    _emit_title_and_legend(lines, indent, node, var, width, palette,
                           [f"Reihe {i + 1}" for i in range(len(data))])
    lines.append(f"{indent}story.append({var}_drawing)")
    return lines


def _emit_chart_pie(spec: DocumentSpec, node: Node, indent: str) -> list:
    width = int(parse_number(node.props.get("width"), 300) or 300)
    height = int(parse_number(node.props.get("height"), 180) or 180)
    values = [float(v) for v in (node.props.get("data") or [])]
    labels = [str(v) for v in (node.props.get("labels") or [])]
    labels = (labels + [f"Anteil {i + 1}" for i in range(len(labels), len(values))])[:len(values)]
    var = f"chart_{_id(node.id)}"
    lines = [f"{indent}{_comment(node)}",
             f"{indent}{var}_drawing = Drawing({width}, {height})",
             f"{indent}{var} = Pie()",
             f"{indent}{var}.data = {values}"]
    if as_bool(node.props.get("labelsEnabled"), True):
        lines.append(f"{indent}{var}.labels = {labels}")
    lines.append(f"{indent}{var}.startAngle = {_num(node.props.get('startAngle'), 90)}")
    lines.append(f"{indent}{var}.direction = {_lit(str(node.props.get('direction') or 'clockwise'))}")
    palette = _palette_literal(node.props.get("colors"), len(values))
    lines.append(f"{indent}for i, series_color in enumerate({palette}):")
    lines.append(f"{indent}    {var}.slices[i].fillColor = series_color")
    lines.append(f"{indent}    {var}.slices[i].strokeColor = colors.white")
    lines.append(f"{indent}    {var}.slices[i].strokeWidth = 1")
    legend_on = as_bool(node.props.get("legend"), True)
    lines.append(f"{indent}box_{_id(node.id)} = max(20.0, (min({width}, {height}) - "
                 f"{50 if legend_on else 20}) * 0.9)")
    lines.append(f"{indent}{var}.width = box_{_id(node.id)}")
    lines.append(f"{indent}{var}.height = box_{_id(node.id)}")
    lines.append(f"{indent}{var}.x = ({width} - box_{_id(node.id)}) / 2.0"
                 f" if not {legend_on} else max(10.0, {width} * 0.12)")
    lines.append(f"{indent}{var}.y = ({height} - box_{_id(node.id)}) / 2.0")
    lines.append(f"{indent}{var}_drawing.add({var})")
    _emit_title_and_legend(lines, indent, node, var, width, palette, labels, pie=True)
    lines.append(f"{indent}story.append({var}_drawing)")
    return lines


def _emit_title_and_legend(lines: list, indent: str, node: Node, var: str,
                           width: int, palette_expr: str, label_list: list,
                           pie: bool = False) -> None:
    """Titel und Legende an das Chart-Drawing hängen."""
    title = str(node.props.get("title") or "").strip()
    height = int(parse_number(node.props.get("height"), 200) or 200)
    if title:
        lines.append(f"{indent}{var}_drawing.add(String({width} / 2.0, {height - (12 if pie else 8)}, "
                     f"{_lit(title)}, fontName='Helvetica-Bold', fontSize=11, "
                     f"textAnchor='middle', fillColor=colors.HexColor('#1e1e1e')))")
    if as_bool(node.props.get("legend"), True) and label_list:
        legend = f"legend_{_id(var)}"
        lines.append(f"{indent}{legend} = Legend()")
        lines.append(f"{indent}{legend}.colorNamePairs = list(zip({palette_expr}, {label_list}))")
        lines.append(f"{indent}{legend}.fontName = 'Helvetica'")
        lines.append(f"{indent}{legend}.fontSize = 8")
        lines.append(f"{indent}{legend}.alignment = 'left'")
        lines.append(f"{indent}{legend}.columnMaximum = 6")
        lines.append(f"{indent}{legend}.x, {legend}.y = 6, 4")
        lines.append(f"{indent}{var}_drawing.add({legend})")


def _palette_literal(raw: Any, count: int) -> str:
    """Ausdruck für die Reihenfarben inklusive Namen für die Legendenspannungen."""
    base = ["#217346", "#6fbf92", "#d9a441", "#6f9fd8", "#e05c5c", "#8a8a8a"]
    if isinstance(raw, str):
        raw = [c.strip() for c in raw.split(",") if c.strip()]
    raw = list(raw or [])
    values = []
    for i in range(count):
        value = raw[i] if i < len(raw) else base[i % len(base)]
        values.append(_color(value, base[i % len(base)]))
    return "[" + ", ".join(values) + "]"


def _emit_python(spec: DocumentSpec, node: Node, indent: str) -> list:
    mode = str(node.props.get("mode") or "flowable")
    code = str(node.props.get("code") or "")
    description = str(node.props.get("description") or "").strip()
    lines = [f"{indent}{_comment(node)}"]
    if description:
        lines.append(f"{indent}# {description}")
    body = code.splitlines() or [""]
    if mode == "statements":
        for line in body:
            stripped = line.strip()
            if stripped.startswith("import ") or stripped.startswith("from "):
                lines.append(f"{indent}# Import (Modulkopf): {stripped}")
                continue
            lines.append(f"{indent}{line}")
    else:
        var = f"result_{_id(node.id)}"
        lines.append(f"{indent}{var} = (")
        lines.extend(f"{indent}    {line}" if line.strip() else f"{indent}    " for line in body)
        lines.append(f"{indent})")
        lines.append(f"{indent}if isinstance({var}, list):")
        lines.append(f"{indent}    story.extend({var})")
        lines.append(f"{indent}elif {var} is not None:")
        lines.append(f"{indent}    story.append({var})")
    return lines


def _emit_raw_flowable(spec: DocumentSpec, node: Node, indent: str) -> list:
    import_stmt = str(node.props.get("import") or "").strip()
    expression = str(node.props.get("expression") or "").strip()
    lines = [f"{indent}{_comment(node)}"]
    if import_stmt:
        lines.append(f"{indent}# Import (Modulkopf): {import_stmt}")
    var = f"flowable_{_id(node.id)}"
    lines.append(f"{indent}{var} = {expression or 'None'}")
    lines.append(f"{indent}if isinstance({var}, list):")
    lines.append(f"{indent}    story.extend({var})")
    lines.append(f"{indent}elif {var} is not None:")
    lines.append(f"{indent}    story.append({var})")
    return lines


# ============================================================ Dekorationen

def _deko_lines(spec: DocumentSpec, node: Node, indent: str) -> list:
    props = node.props
    label = DECORATION_BY_TYPE.get(node.type, {}).get("label", node.type)
    lines = [f"{indent}# [{node.type}] {label} ({node.id})"]

    if node.type in ("text", "page_number"):
        x = position_source(props.get("x", 0))
        y = position_source(props.get("y", 0))
        align = str(props.get("align") or "left")
        font = str(props.get("font") or "Helvetica")
        size = _num(props.get("size"), 9)
        text = str(props.get("text") or ("Seite {page} von {pages}" if node.type == "page_number" else ""))
        lines.append(f"{indent}canvas.setFont({_lit(font)}, {size})")
        lines.append(f"{indent}canvas.setFillColor({_color(props.get('color'), '#8a8a8a')})")
        rotation = parse_number(props.get("rotation"), 0) or 0
        if rotation:
            lines.append(f"{indent}canvas.saveState()")
            lines.append(f"{indent}canvas.translate({x}, {y})")
            lines.append(f"{indent}canvas.rotate({_num(rotation)})")
            x = y = "0"
            lines.append(f"{indent}canvas.setFillColor({_color(props.get('color'), '#8a8a8a')})")
        lines.append(f"{indent}text_value = substitute({_lit(text)}, ctx)")
        if align == "right":
            lines.append(f"{indent}canvas.drawRightString(width - ({x}), {y}, text_value)")
        elif align == "center":
            lines.append(f"{indent}canvas.drawCentredString(width / 2.0 + ({x}), {y}, text_value)")
        else:
            lines.append(f"{indent}canvas.drawString({x}, {y}, text_value)")
        if rotation:
            lines.append(f"{indent}canvas.restoreState()")

    elif node.type == "line":
        lines.append(f"{indent}canvas.setStrokeColor({_color(props.get('color'), '#3c3c3c')})")
        lines.append(f"{indent}canvas.setLineWidth({_num(props.get('thickness'), 0.5)})")
        dash = str(props.get("dash") or "").strip()
        if dash:
            lines.append(f"{indent}canvas.setDash([{', '.join(_num(v) for v in dash.split())}])")
        lines.append(f"{indent}canvas.line({position_source(props.get('x1', 0))}, "
                     f"{position_source(props.get('y1', 0))}, "
                     f"{position_source(props.get('x2', 0))}, "
                     f"{position_source(props.get('y2', 0))})")
        if dash:
            lines.append(f"{indent}canvas.setDash([])")

    elif node.type == "rect":
        has_fill = bool(props.get("fill"))
        has_stroke = bool(props.get("stroke"))
        fill = _color(props.get("fill")) if has_fill else "None"
        stroke = _color(props.get("stroke")) if has_stroke else "None"
        lines.append(f"{indent}canvas.setLineWidth({_num(props.get('thickness'), 0.5)})")
        radius = parse_number(props.get("radius"), 0) or 0
        call = "canvas.roundRect" if radius else "canvas.rect"
        radius_arg = f"{_num(radius)}, " if radius else ""
        lines.append(f"{indent}{call}({position_source(props.get('x', 0))}, "
                     f"{position_source(props.get('y', 0))}, "
                     f"{position_source(props.get('width', 0))}, "
                     f"{position_source(props.get('height', 0))}, "
                     f"{radius_arg}"
                     f"stroke={1 if has_stroke else 0}, fill={1 if has_fill else 0})")
        if has_fill:
            lines.append(f"{indent}canvas.setFillColor({fill})")
        if has_stroke:
            lines.append(f"{indent}canvas.setStrokeColor({stroke})")

    elif node.type == "image":
        width_expr = (position_source(props.get("width"))
                      if props.get("width") not in (None, "") else "None")
        height_expr = (position_source(props.get("height"))
                       if props.get("height") not in (None, "") else "None")
        lines.append(f"{indent}image_kwargs = {{'width': {width_expr}, 'height': {height_expr}}}")
        lines.append(f"{indent}image_kwargs = {{k: v for k, v in image_kwargs.items() if v is not None}}")
        lines.append(f"{indent}canvas.drawImage({_lit(str(props.get('file') or ''))}, "
                     f"{position_source(props.get('x', 0))}, {position_source(props.get('y', 0))}, "
                     f"mask='auto', **image_kwargs)")

    elif node.type == "code":
        body = str(props.get("python") or "").splitlines() or [""]
        lines.extend(f"{indent}{line}" for line in body)

    return lines


def _deko_function(spec: DocumentSpec) -> str:
    groups = {"all": list(spec.decorations.all), "first": list(spec.decorations.first),
              "later": list(spec.decorations.later)}
    out = ["", "# =========================================================================",
           "#  Kopf-/Fußzeilen und Seitenmarken",
           "# =========================================================================", "",
           "def _page_decorations(total_pages=None):",
           "    \"\"\"onPage-Callback: alle Seiten + erste/folgende Seiten.\"\"\"",
           "",
           "    def draw(canvas, doc):",
           "        canvas._rl_total_pages = total_pages",
           "        page = canvas.getPageNumber()",
           "        ctx = substitution_context(page=page, pages=total_pages)",
           "        width, height = PAGE_W, PAGE_H",
           "        margin_left, margin_right = MARGIN_LEFT, MARGIN_RIGHT",
           "        margin_top, margin_bottom = MARGIN_TOP, MARGIN_BOTTOM",
           "        pages = total_pages if total_pages else '?'",
           "        canvas.saveState()"]

    def block(nodes, condition=None):
        lines = []
        if not nodes:
            return lines
        prefix = "        "
        if condition:
            lines.append(f"        if {condition}:")
            prefix = "            "
        for node in nodes:
            lines.extend(_deko_lines(spec, node, prefix))
        return lines

    out.extend(block(groups["all"]))
    out.extend(block(groups["first"], "page == 1"))
    out.extend(block(groups["later"], "page != 1"))
    out.append("        canvas.restoreState()")
    out.append("")
    out.append("    return draw")
    out.append("")
    return "\n".join(out)


# ================================================================ Gesamt

def generate_code(spec: DocumentSpec, output_name: str | None = None) -> str:
    """Vollständiges, eigenständiges ReportLab-Python-Skript erzeugen."""
    width, height = spec.page.points()
    margins = spec.page.margins
    left = parse_length(margins.left, 0) or 0
    right = parse_length(margins.right, 0) or 0
    top = parse_length(margins.top, 0) or 0
    bottom = parse_length(margins.bottom, 0) or 0

    columns = max(1, int(parse_number(spec.page.columns, 1) or 1))
    gutter = parse_length(spec.page.gutter, 6 * MM) or 6 * MM
    content_w = width - left - right
    content_h = height - top - bottom
    frame_w = (content_w - gutter * (columns - 1)) / columns
    frames_src = ", ".join(
        f"Frame({round(left + i * (frame_w + gutter), 4)}, {round(bottom, 4)}, "
        f"{round(frame_w, 4)}, {round(content_h, 4)}, id='frame{i}', leftPadding=0, "
        f"rightPadding=0, topPadding=0, bottomPadding=0)"
        for i in range(columns))

    encrypt_src = "None"
    if spec.build.user_password or spec.build.owner_password:
        encrypt_src = (
            "StandardEncryption(" + _lit(spec.build.user_password or "") +
            ", ownerPassword=" + _lit(spec.build.owner_password or spec.build.user_password or "") +
            f", canPrint={1 if spec.build.can_print else 0}"
            f", canModify={1 if spec.build.can_modify else 0}"
            f", canCopy={1 if spec.build.can_copy else 0}"
            f", canAnnotate={1 if spec.build.can_annotate else 0})")

    title = spec.meta.title or spec.name or "Dokument"
    output = output_name or f"{_slug(spec.name)}.pdf"

    head = IMPORTS + HELPERS
    head = (head
            .replace("__PAGE_SIZE__", f"({round(width, 4)}, {round(height, 4)})")
            .replace("__MARGINS_LR__", f"({round(left, 4)}, {round(right, 4)})")
            .replace("__MARGINS_TB__", f"({round(top, 4)}, {round(bottom, 4)})")
            .replace("__TITLE__", _lit(title))
            .replace("__AUTHOR__", _lit(spec.meta.author))
            .replace("__SUBJECT__", _lit(spec.meta.subject)))

    docstring = _docstring(spec)

    style_code = ("# =========================================================================\n"
                  "#  Stile\n"
                  "# =========================================================================\n\n"
                  + _style_defs(spec)
                  + "\n\n\ndef make_styles():\n"
                  + "    \"\"\"Alle Absatz-Stile des Dokuments.\"\"\"\n"
                  + "    return build_styles(STYLE_DEFS)\n")

    story_code = _story_function(spec)

    frames_code = (
        "# =========================================================================\n"
        "#  Satzspiegel (ein Rahmen je Spalte)\n"
        "# =========================================================================\n\n"
        "def make_frames():\n"
        '    """Rahmen des Satzspiegels – pro Spalte einer."""\n'
        f"    return [{frames_src}]\n"
    )

    build_code = (BUILD_TEMPLATE
                  .replace("__OUTPUT__", _lit(output))
                  .replace("__FRAMES__", "make_frames()")
                  .replace("__ENCRYPT__", encrypt_src)
                  .replace("__TITLE__", _lit(title))
                  .replace("__AUTHOR__", _lit(spec.meta.author))
                  .replace("__SUBJECT__", _lit(spec.meta.subject))
                  .replace("__CREATOR__", _lit(spec.meta.creator))
                  .replace("__KEYWORDS__", _lit(spec.meta.keywords))
                  .replace("__COMPRESSION__", "1" if spec.build.compression else "0")
                  .replace("__SHOW_BOUNDARY__", "1" if spec.build.show_boundaries else "0")
                  .replace("__USE_TOC__", "True" if spec.build.toc else "False")
                  .replace("__PDF_VERSION__", _pdf_version_tuple(spec))
                  .replace("__NEEDS_TWO_PASS__",
                           "True" if (spec.build.toc or _needs_two_pass(spec)) else "False"))

    return "\n".join([docstring, head, style_code, story_code,
                      _deko_function(spec), frames_code, build_code])


def _hoisted_imports(spec: DocumentSpec) -> list:
    """Import-Anweisungen eigener Elemente in den Modulkopf holen.

    Ein ``import`` innerhalb von ``def make_story()`` würde den Namen zur
    lokalen Variablen machen und andere Bausteine brechen – deshalb hier
    gesammelt und einmalig auf Modulebene ausführen.
    """
    found: list = []
    seen: set = set()

    def walk(nodes: list) -> None:
        for node in nodes:
            if node.type == "raw_flowable":
                statement = str(node.props.get("import") or "").strip()
                if statement and statement not in seen:
                    seen.add(statement)
                    found.append(statement)
            elif node.type == "python" and str(node.props.get("mode") or "") == "statements":
                for line in str(node.props.get("code") or "").splitlines():
                    stripped = line.strip()
                    if (stripped.startswith("import ") or stripped.startswith("from ")) \
                            and stripped not in seen:
                        seen.add(stripped)
                        found.append(stripped)
            walk(node.children)

    walk(spec.story)
    return found


def _story_function(spec: DocumentSpec) -> str:
    lines = ["",
             "# =========================================================================",
             "#  Story – die Elemente in Reihenfolge",
             "# =========================================================================",
             "",
             "CTX = substitution_context()"]
    hoisted = _hoisted_imports(spec)
    if hoisted:
        lines.append("")
        lines.append("# Importe eigener Elemente (Modulebene, damit sie in")
        lines.append("# make_story() über den globalen Namensraum erreichbar sind)")
        lines.extend(hoisted)
    lines += ["",
              "",
              "def make_story(styles):",
              "    \"\"\"Flowable-Liste des Dokuments aufbauen.\"\"\"",
              "    story = []",
              ""]
    emitters = _emitters(spec)

    def walk(nodes: list, indent: str) -> None:
        for node in nodes:
            emitter = emitters.get(node.type)
            if emitter is None:
                lines.append(f"{indent}# [!] Elementtyp '{node.type}' wird hier nicht unterstützt")
                continue
            lines.extend(emitter(spec, node, indent))
            lines.append("")

    walk(spec.story, "    ")
    lines.append("    return story")
    lines.append("")
    return "\n".join(lines)


def _needs_two_pass(spec: DocumentSpec) -> bool:
    try:
        return "{pages}" in json.dumps(spec.model_dump(), ensure_ascii=False)
    except Exception:
        return False


def _pdf_version_tuple(spec: DocumentSpec) -> str:
    try:
        major, minor = (int(v) for v in str(spec.build.pdf_version or "1.7").split(".")[:2])
        return f"({major}, {minor})"
    except Exception:
        return "(1, 7)"


def _slug(name: str) -> str:
    slug = re.sub(r"[^\w\-]+", "_", name or "dokument", flags=re.UNICODE).strip("_")
    return slug or "dokument"


def _docstring(spec: DocumentSpec) -> str:
    lines = [f'"""{spec.meta.title or spec.name or "Dokument"} – PDF-Erzeugung mit ReportLab.',
             "",
             "Automatisch erzeugt vom ReportLab Document Designer. Das Skript ist",
             "eigenständig: es braucht nur das Paket ``reportlab``.",
             ""]
    if spec.meta.author:
        lines.append(f"Autor:in: {spec.meta.author}")
    if spec.meta.subject:
        lines.append(f"Thema: {spec.meta.subject}")
    lines += ["",
              "Ausführung::",
              "",
              "    python " + _slug(spec.name) + ".py [Zieldatei.pdf]",
              "",
              "Der Code ist so kommentiert, dass er auch von KI-Coding-Bots",
              "übernommen und weiterentwickelt werden kann: jeder Block",
              "entspricht einem Element der Designer-Spezifikation.",
              '"""']
    return "\n".join(lines)
