"""ReportLab-Renderer: JSON-Spezifikation -> PDF.

Der Renderer deckt den kompletten ReportLab-Umfang ab:

* Platypus-Flowables (Absatz, Tabelle, Liste, Bild, Umbrüche, Frames)
* Stil-System ``ParagraphStyle`` inkl. Vererbung und eigenen Attributen
* Schriftregistrierung (TTF/OTF), Standard-14-Schriften
* ``reportlab.graphics`` – Zeichnungen und die Diagrammbibliothek
* Inhaltsverzeichnis, Lesezeichen/Gliederung, interne Ziele
* Kopf-/Fußzeilen als absolute Canvas-Zeichnungen inkl. {page}/{pages}
* Seitenraster, Spalten, Seitenvorlagen-Umbrüche
* PDF-Eigenschaften, Kompression, PDF-Version, Verschlüsselung
* zwei Fluchtmechanismen mit vollem Zugriff: ``python``- und ``code``-Elemente

Aufruf: ``render_pdf(spec) -> bytes``.
"""
from __future__ import annotations

import builtins
import copy
import io
import json
import os
import tempfile
import urllib.request
from typing import Any, Optional

from reportlab.graphics.charts.barcharts import HorizontalBarChart, VerticalBarChart
from reportlab.graphics.charts.legends import Legend
from reportlab.graphics.charts.linecharts import HorizontalLineChart
from reportlab.graphics.charts.piecharts import Pie
from reportlab.graphics.shapes import (Circle, Drawing, Line, Polygon, PolyLine,
                                       Rect, String)
from reportlab.graphics.widgets.markers import makeMarker
from reportlab.lib import colors as rl_colors
from reportlab.lib import pagesizes as _pagesize
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
from reportlab.lib.pdfencrypt import StandardEncryption
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm, inch, mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as pdfcanvas
from reportlab.platypus import (BaseDocTemplate, CondPageBreak, Flowable, Frame,
                                FrameBreak, HRFlowable, Image, KeepTogether,
                                ListFlowable, NextPageTemplate, PageBreak, PageTemplate,
                                Paragraph, Spacer, Table, TableStyle, XPreformatted)
from reportlab.platypus.tableofcontents import TableOfContents

from .registry import STYLE_PROPS
from .spec import (DocumentSpec, Node, SpecError, as_bool, eval_position,
                   parse_length, parse_length_list, parse_number, table_row_heights,
                   substitution_context, substitute)

ALIGN_MAP = {"left": TA_LEFT, "center": TA_CENTER, "right": TA_RIGHT, "justify": TA_JUSTIFY}
_STYLE_PROP_TYPES = {p["key"]: p["type"] for p in STYLE_PROPS}

# Eigene Basis-Stile zusätzlich zu reportlabs "getSampleStyleSheet()"
EXTRA_BASE_STYLES: dict[str, dict] = {
    "Bold": {"parent": "Normal", "fontName": "Helvetica-Bold"},
    "Subtitle": {"parent": "Normal", "fontSize": 14, "leading": 18,
                 "textColor": "#8a8a8a", "spaceAfter": 10},
    "Quote": {"parent": "Normal", "fontName": "Helvetica-Oblique", "leftIndent": 18,
              "rightIndent": 18, "textColor": "#8a8a8a", "spaceBefore": 6,
              "spaceAfter": 6},
    "Code": {"parent": "Normal", "fontName": "Courier", "fontSize": 9, "leading": 12,
             "backColor": "#f4f4f4", "borderPadding": 6, "spaceAfter": 8},
    "TableHeader": {"parent": "Normal", "fontName": "Helvetica-Bold", "fontSize": 9,
                    "leading": 12, "textColor": "#ffffff"},
    "TableCell": {"parent": "Normal", "fontSize": 9, "leading": 12, "spaceBefore": 0,
                  "spaceAfter": 0},
}

_BOLD_FAMILIES = {
    "Helvetica": "Helvetica-Bold", "Times-Roman": "Times-Bold", "Times": "Times-Bold",
    "Courier": "Courier-Bold",
}


# ============================================================ Hilfsfunktionen

def color(value: Any, default=None):
    """Farbangabe (Hex, Name, RGB-Tupel) in eine ReportLab-Farbe übersetzen."""
    if value is None:
        return default
    if isinstance(value, str) and value.strip() == "":
        return default
    if isinstance(value, rl_colors.Color):
        return value
    if isinstance(value, (list, tuple)) and len(value) in (3, 4):
        return rl_colors.Color(*[float(v) for v in value])
    try:
        return rl_colors.toColor(str(value).strip())
    except Exception:
        raise SpecError(
            f"Farbe '{value}' nicht verstanden – Möglich: #217346, 'red', "
            f"'#fff' oder [0.13, 0.45, 0.28]."
        ) from None


def register_fonts(spec: DocumentSpec, warnings: Optional[list] = None) -> None:
    """TTF/OTF-Schriften aus der Spezifikation bei ReportLab registrieren."""
    warnings = warnings if warnings is not None else []
    for entry in spec.fonts:
        if not entry.name or not entry.file:
            warnings.append("Schrift mit leerem Namen oder ohne Datei übersprungen.")
            continue
        try:
            path = _font_path(entry.file)
            pdfmetrics.registerFont(TTFont(entry.name, path))
            family = {"normal": entry.name}
            bold = _register_variant(entry.name, entry.bold, path)
            italic = _register_variant(entry.name, entry.italic, path)
            bold_italic = _register_variant(entry.name, entry.bold_italic, path)
            family.update({"bold": bold or entry.name, "italic": italic or entry.name,
                           "boldItalic": bold_italic or bold or italic or entry.name})
            pdfmetrics.registerFontFamily(entry.name, **family)
        except SpecError:
            raise
        except Exception as exc:
            warnings.append(f"Schrift '{entry.name}' konnte nicht geladen werden: {exc}")


def _register_variant(base: str, file_value: str, _path: str) -> Optional[str]:
    if not file_value:
        return None
    name = f"{base}-V{abs(hash(file_value)) % 10000}"
    if name in pdfmetrics.getRegisteredFontNames():
        return name
    pdfmetrics.registerFont(TTFont(name, _font_path(file_value)))
    return name


def _font_path(source: str) -> str:
    """Dateipfad für eine Schriftquelle (Datei, URL oder base64-Daten)."""
    src = str(source).strip()
    if src.startswith("data:"):
        import base64
        header, _, data = src.partition(",")
        if ";base64" not in header:
            raise SpecError("Schrift-Daten müssen base64-kodiert sein.")
        suffix = ".otf" if "opentype" in header else ".ttf"
        handle, path = tempfile.mkstemp(suffix=suffix, prefix="rlschrift_")
        with os.fdopen(handle, "wb") as fh:
            fh.write(base64.b64decode(data))
        return path
    if src.startswith("http://") or src.startswith("https://"):
        with urllib.request.urlopen(src, timeout=15) as resp:  # noqa: S310
            suffix = os.path.splitext(src)[1] or ".ttf"
            handle, path = tempfile.mkstemp(suffix=suffix, prefix="rlschrift_")
            with os.fdopen(handle, "wb") as fh:
                fh.write(resp.read())
        return path
    if not os.path.exists(src):
        raise SpecError(f"Schriftdatei '{src}' nicht gefunden.")
    return src


# ==================================================================== Stile

def build_styles(spec: DocumentSpec, warnings: Optional[list] = None) -> dict:
    """Kompletten Stil-Katalog aufbauen: ReportLab-Basis + eigene Stile."""
    warnings = warnings if warnings is not None else []
    base = getSampleStyleSheet()
    styles = {name: copy.copy(st) for name, st in base.byName.items()}
    defs: dict[str, dict] = dict(EXTRA_BASE_STYLES)
    defs.update(spec.styles or {})

    for name in list(defs):          # eigene Definitionen überschreiben die Basis
        styles.pop(name, None)

    def resolve(name: str, stack: tuple = ()) -> ParagraphStyle:
        if name in styles:
            return styles[name]
        if name in stack:
            raise SpecError(f"Stil-Kreislauf: {' -> '.join(stack + (name,))}")
        if name not in defs:
            warnings.append(f"Stil '{name}' ist nicht definiert – es wird 'Normal' verwendet.")
            return styles.setdefault("Normal", getSampleStyleSheet()["Normal"])
        definition = dict(defs[name])
        parent_name = str(definition.pop("parent", "") or "Normal")
        parent = resolve(parent_name, stack + (name,))
        style = copy.copy(parent)
        style.name = name
        _apply_style(style, definition, name, warnings)
        styles[name] = style
        return style

    for name in defs:
        resolve(name)
    return styles


def _apply_style(style: ParagraphStyle, definition: dict, name: str,
                 warnings: list) -> None:
    for key, value in definition.items():
        try:
            _set_style_attr(style, key, value)
        except SpecError as exc:
            warnings.append(f"Stil '{name}': {exc}")


def _set_style_attr(style: ParagraphStyle, key: str, value: Any) -> None:
    kind = _STYLE_PROP_TYPES.get(key, "")
    if key == "extras":
        if isinstance(value, dict):
            for ek, ev in value.items():
                _set_style_attr(style, ek, ev)
        return
    if kind == "number":
        if value in (None, ""):
            if key in ("underlineWidth", "outline_level"):
                setattr(style, key, None)
            return
        setattr(style, key, parse_number(value))
    elif kind == "color":
        if value in (None, ""):
            if key in ("backColor", "borderColor"):
                setattr(style, key, None)
            return
        setattr(style, key, color(value))
    elif kind == "bool":
        setattr(style, key, as_bool(value))
    elif kind == "font":
        if value not in (None, ""):
            setattr(style, key, str(value))
    elif kind == "select" and key == "alignment":
        if isinstance(value, int) or (isinstance(value, str) and value.isdigit()):
            setattr(style, key, int(value))
        elif value in ALIGN_MAP:
            setattr(style, key, ALIGN_MAP[value])
        elif value == "":
            pass
        else:
            raise SpecError(f"Ausrichtung '{value}' unbekannt.")
    else:
        if value == "" and key not in ("bulletText", "wordWrap"):
            return
        setattr(style, key, value)


# ==================================================== Platzhalter-Kontext

def _scan_for(spec: DocumentSpec, needle: str) -> bool:
    try:
        return needle in json.dumps(spec.model_dump(), ensure_ascii=False)
    except Exception:
        return False


# =============================================================== Flowables

class DynamicText(Flowable):
    """Text mit {page}/{pages}-Platzhaltern, die erst beim Zeichnen bekannt sind."""
    """Text mit {page}/{pages}-Platzhaltern, die erst beim Zeichnen bekannt sind."""

    def __init__(self, template: str, style: ParagraphStyle, align: str = "center"):
        super().__init__()
        self.template = template
        self.style = style
        self.align = align
        self.width = 0
        self.height = 0

    def wrap(self, availWidth, availHeight):
        self.width = availWidth
        self.height = self.style.leading if getattr(self.style, "leading", None) else 12
        return (self.width, self.height)

    def draw(self):
        canv = self.canv
        total = getattr(canv, "_rl_total_pages", None)
        text = substitute(self.template, {"page": canv.getPageNumber(),
                                          "pages": total if total else "?"})
        style = self.style
        canv.saveState()
        canv.setFont(style.fontName, style.fontSize)
        canv.setFillColor(style.textColor or rl_colors.black)
        y = (self.height - (style.fontSize or 10)) / 2.0
        if self.align == "left":
            canv.drawString(0, y, text)
        elif self.align == "right":
            canv.drawRightString(self.width, y, text)
        else:
            canv.drawCentredString(self.width / 2.0, y, text)
        canv.restoreState()


# ============================================================== Story-Bau

class WordTable(Table):
    """Word richtet Tabellen am Text der ersten Zelle aus, nicht am Rahmen."""
    word_indent = 0

    def drawOn(self, canv, x, y, _sW=0):
        return super().drawOn(canv, x + self.word_indent, y, _sW)

    def split(self, availWidth, availHeight):
        parts = super().split(availWidth, availHeight)
        for part in parts:
            part.word_indent = self.word_indent
        return parts


class StoryBuilder:
    """Baut aus Knoten die ReportLab-Flowable-Liste (den „Story“)."""

    def __init__(self, spec: DocumentSpec, styles: dict, warnings: list,
                 total_pages: Optional[int] = None, geometry=None):
        self.spec = spec
        self.styles = styles
        self.warnings = warnings
        width, height = spec.page.points()
        self.width, self.height = width, height
        self.ctx = substitution_context(spec, page=1, pages=total_pages,
                                        width=width, height=height)
        self.text_ctx = {k: v for k, v in self.ctx.items() if k != "page"}
        self._counter = 0
        self._geometry = geometry
        self._geometry_stack = []

    # ------------------------------------------------------------- Bausteine

    def build(self) -> list:
        story: list = []
        try:
            from ..document_header import dokumentinfo_anker
        except ImportError:
            from document_header import dokumentinfo_anker
        _, metadata = dokumentinfo_anker(self.spec)
        for node in self.spec.story:
            if node is metadata:
                continue
            if node.type == "paragraph" and node.props.get("beleginfoPlacement") == "address_right":
                # Some specialist formats do not have a document_header.
                # Preserve the data in the flow, aligned to the same side.
                node = node.model_copy(update={"props": {**node.props, "align": "right"}})
            self.add(story, node)
        return story

    def add(self, story: list, node: Node) -> None:
        method = getattr(self, f"_build_{node.type}", None)
        if method is None:
            self.warn(node, f"Elementtyp '{node.type}' wird nicht unterstützt.")
            return
        if self._geometry is None:
            method(story, node)
            return
        start = len(story)
        self._geometry_stack.append((node.id, node.type, node.props))
        try:
            method(story, node)
            chain = tuple(self._geometry_stack)
            for flow in story[start:]:
                self._geometry.install(flow, chain)
        finally:
            self._geometry_stack.pop()

    def warn(self, node: Node, message: str) -> None:
        self.warnings.append(f"[{node.type}] {message}")

    # ------------------------------------------------------------ Zugriffe

    def p(self, node: Node, key: str, default=None):
        return node.props.get(key, default)

    def length(self, node: Node, key: str, default=None):
        return parse_length(self.p(node, key), default)

    def number(self, node: Node, key: str, default=None):
        return parse_number(self.p(node, key), default)

    def boolean(self, node: Node, key: str, default=False):
        return as_bool(self.p(node, key), default)

    def text(self, node: Node, key: str, default="") -> str:
        value = self.p(node, key, default)
        return "" if value is None else str(value)

    def style(self, name: Optional[str], node: Optional[Node] = None) -> ParagraphStyle:
        """Stil aus dem Katalog holen; unbekannte Namen führen zu einem Hinweis."""
        name = str(name or "Normal")
        if name in self.styles:
            return self.styles[name]
        if node is not None:
            self.warn(node, f"Stil '{name}' nicht gefunden – 'Normal' verwendet.")
        return self.styles["Normal"]

    # ---------------------------------------------------------- Elemente

    def _build_paragraph(self, story: list, node: Node) -> None:
        self._paragraph(story, node, heading=False)

    def _build_heading(self, story: list, node: Node) -> None:
        self._paragraph(story, node, heading=True)

    def _paragraph(self, story: list, node: Node, heading: bool) -> None:
        props = node.props
        outline: Optional[int]
        if heading:
            level = int(self.number(node, "level", 0) or 0)
            level = max(0, min(level, 5))
            style_name = self.p(node, "style") or f"Heading{min(level + 1, 6)}"
            outline = level if self.boolean(node, "toc", True) else None
        else:
            style_name = self.p(node, "style") or "Normal"
            raw = self.p(node, "outlineLevel", -1)
            outline = None if raw in (None, "", -1, "-1") else int(raw)

        base = self.style(style_name, node)
        overrides: dict = {}
        align = self.p(node, "align")
        if align:
            if align not in ALIGN_MAP:
                raise SpecError(f"Ausrichtung '{align}' unbekannt.")
            overrides["alignment"] = ALIGN_MAP[align]
        keep = self.boolean(node, "keepWithNext", False)
        if heading and self.p(node, "keepWithNext") is None:
            keep = True
        if keep:
            overrides["keepWithNext"] = 1
        if outline is not None:
            overrides["outline_level"] = max(0, min(outline, 5))

        style = ParagraphStyle(f"{style_name}#{node.id}", parent=base, **overrides) \
            if overrides else base

        text = substitute(self.text(node, "text", ""), self.text_ctx)
        link = str(self.p(node, "linkURL") or "").strip()
        if link:
            link = link.replace('"', "&quot;")
            text = f'<link href="{link}">{text}</link>'

        bullet = self.p(node, "bulletText") or None
        flow = Paragraph(text, style, bulletText=bullet)
        bookmark = str(self.p(node, "bookmarkName") or "").strip()
        if bookmark:
            flow.rl_bookmark = bookmark
        story.append(flow)

    def _build_spacer(self, story: list, node: Node) -> None:
        flow = Spacer(1, self.length(node, "height", 6 * mm) or 0)
        flow.spaceBefore = self.length(node, "spaceBefore", 0) or 0
        flow.spaceAfter = self.length(node, "spaceAfter", 0) or 0
        story.append(flow)

    def _build_hr(self, story: list, node: Node) -> None:
        dash = str(self.p(node, "dash") or "").strip()
        story.append(HRFlowable(
            width=str(self.p(node, "width") or "100%"),
            thickness=self.number(node, "thickness", 1) or 1,
            color=color(self.p(node, "color"), rl_colors.HexColor("#3c3c3c")),
            dash=[float(v) for v in dash.split()] if dash else None,
            lineCap=str(self.p(node, "lineCap") or "round"),
            hAlign=str(self.p(node, "hAlign") or "left").upper(),
            spaceBefore=self.length(node, "spaceBefore", 2 * mm) or 0,
            spaceAfter=self.length(node, "spaceAfter", 3 * mm) or 0,
        ))

    def _build_list(self, story: list, node: Node) -> None:
        style = self.style(self.p(node, "style") or "Normal", node)
        items = self.p(node, "items") or []
        if isinstance(items, str):
            items = [line for line in items.splitlines() if line.strip()]
        bullet_type = str(self.p(node, "bulletType") or "disc")
        start = self.p(node, "start")
        bullet_font = str(self.p(node, "bulletFontName") or "Helvetica")
        bullet_format = self.p(node, "bulletFormat")

        symbol_map = {"disc": "l", "circle": "o", "square": "n"}
        if bullet_type in symbol_map:
            bullet_type, start = "bullet", symbol_map[bullet_type]
            bullet_font = "ZapfDingbats"
        elif bullet_type == "bullet":
            start = start or "●"

        flowables = []
        for i, item in enumerate(items):
            if isinstance(item, dict):
                text = str(item.get("text", ""))
                item_style = self.style(item.get("style"), node) if item.get("style") else style
            else:
                text = str(item)
                item_style = style
            flowables.append(Paragraph(substitute(text, self.text_ctx), item_style))

        kwargs: dict = {
            "bulletType": bullet_type,
            "leftIndent": self.length(node, "leftIndent", 6 * mm) or 0,
            "bulletFontName": bullet_font,
            "bulletFontSize": self.number(node, "bulletFontSize", 10) or 10,
            "spaceBefore": self.length(node, "spaceBefore", 2 * mm) or 0,
            "spaceAfter": self.length(node, "spaceAfter", 3 * mm) or 0,
        }
        if start not in (None, ""):
            kwargs["start"] = str(start)
        if bullet_format and bullet_type != "bullet":
            kwargs["bulletFormat"] = str(bullet_format)
        story.append(ListFlowable(flowables, **kwargs))

    def _build_preformatted(self, story: list, node: Node) -> None:
        text = substitute(self.text(node, "text", ""), self.text_ctx)
        style = self.style(self.p(node, "style") or "Normal", node)
        story.append(XPreformatted(text, style,
                                   dedent=1 if self.boolean(node, "dedent", True) else 0))

    def _build_toc(self, story: list, node: Node) -> None:
        title = str(self.p(node, "title") or "").strip()
        if title:
            story.append(Paragraph(substitute(title, self.text_ctx),
                                   self.style(self.p(node, "titleStyle") or "Heading1", node)))
        indent = self.length(node, "levelStylesIndent", 6 * mm) or 0
        names = self.p(node, "levelStyles") or ["Normal"]
        if isinstance(names, str):
            names = [n.strip() for n in names.split(",") if n.strip()]
        names = [str(n) for n in names] or ["Normal"]
        level_styles = []
        for i in range(6):
            name = names[i] if i < len(names) else names[-1]
            base = self.style(name, node)
            level_styles.append(ParagraphStyle(
                f"toc{node.id}-{i}", parent=base, leftIndent=indent * i,
                firstLineIndent=0, spaceBefore=1, spaceAfter=1))
        toc = TableOfContents(levelStyles=level_styles,
                              dotsMinLevel=int(self.number(node, "dots", 0) or 0))
        toc.spaceBefore = self.length(node, "spaceBefore", 4 * mm) or 0
        toc.spaceAfter = self.length(node, "spaceAfter", 4 * mm) or 0
        story.append(toc)

    def _build_page_number(self, story: list, node: Node) -> None:
        style = self.style(self.p(node, "style") or "Normal", node)
        story.append(DynamicText(str(self.p(node, "text") or "Seite {page} von {pages}"),
                                 style, str(self.p(node, "align") or "center")))

    def _build_page_break(self, story: list, node: Node) -> None:
        story.append(PageBreak())

    def _build_cond_page_break(self, story: list, node: Node) -> None:
        story.append(CondPageBreak(self.length(node, "height", 40 * mm) or 0))

    def _build_frame_break(self, story: list, node: Node) -> None:
        story.append(FrameBreak())

    def _build_next_page_template(self, story: list, node: Node) -> None:
        story.append(NextPageTemplate(str(self.p(node, "name") or "main")))

    def _build_keep_together(self, story: list, node: Node) -> None:
        inner: list = []
        for child in node.children:
            self.add(inner, child)
        if not inner:
            return
        story.append(KeepTogether(inner))
        after = self.length(node, "spaceAfter", 0)
        if after:
            story.append(Spacer(1, after))

    def _build_signature_block(self, story: list, node: Node) -> None:
        from .signature_block import signature_parts

        grouped = node.model_copy(update={"children": signature_parts(node)})
        self._build_keep_together(story, grouped)

    def _build_columns_row(self, story: list, node: Node) -> None:
        """Zwei unabhängig befüllbare Spalten im selben ReportLab-Textfluss.

        Jede Spalte enthält native Flowables (Absatz, Bild, Diagramm, Tabelle).
        Das gemeinsame Tabellen-Layout verhindert horizontales Überlappen.
        """
        available = self.width - self.spec.page.margins.length("left") - self.spec.page.margins.length("right") - 12
        gap = max(0, self.length(node, "gutter", 5 * mm) or 0)
        fraction = max(.15, min(.85, (self.number(node, "leftPercent", 50) or 50) / 100))
        total = max(100, available - gap)
        widths = [total * fraction, gap, total * (1 - fraction)]
        sides = [[], []]
        for child in node.children:
            slot = 1 if str(child.props.get("layoutColumn", "0")) == "1" else 0
            if child.type in ("page_break", "frame_break", "next_page_template", "columns_row"):
                self.warn(child, "Seiten- und Spaltenumbruch ist in einer Layoutzelle nicht zulässig.")
                continue
            self.add(sides[slot], child)
        for column in sides:
            if not column:
                column.append(Spacer(1, 1))
        table = Table([[sides[0], "", sides[1]]], colWidths=widths, hAlign="LEFT",
                      style=TableStyle([
                          ("VALIGN", (0, 0), (-1, -1), "TOP"),
                          ("LEFTPADDING", (0, 0), (-1, -1), 0),
                          ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                          ("TOPPADDING", (0, 0), (-1, -1), 0),
                          ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                      ]))
        table.spaceAfter = max(0, self.length(node, "spaceAfter", 3 * mm) or 0)
        story.append(table)

    # -------------------------------------------------------------- Tabelle

    def _build_table(self, story: list, node: Node) -> None:
        data = self.p(node, "data") or []
        if not isinstance(data, list):
            raise SpecError("Tabellendaten müssen eine Liste von Zeilen sein.")
        cell_style = self.style(self.p(node, "cellStyle") or "Normal", node)
        header_on = self.boolean(node, "headerRow", True) and len(data) > 0
        head_style = self._bold_variant(cell_style, node) if header_on else cell_style
        if header_on:
            head_style = ParagraphStyle(head_style.name+'#color',parent=head_style,
                textColor=color(self.p(node,'headerTextColor'),rl_colors.white))

        rows = []
        for r_i, row in enumerate(data):
            if not isinstance(row, (list, tuple)):
                row = [row]
            row_out = []
            for cell in row:
                if isinstance(cell, dict) and isinstance(cell.get("nodes"), list):
                    children = {child.id: child for child in node.children}
                    content = []
                    for ident in cell["nodes"]:
                        if ident in children:
                            self.add(content, children[ident])
                    row_out.append(content or "")
                elif isinstance(cell, str):
                    row_out.append(Paragraph(substitute(cell, self.text_ctx),
                                             head_style if r_i == 0 and header_on else cell_style))
                elif isinstance(cell, (int, float)) and not isinstance(cell, bool):
                    row_out.append(cell)
                elif cell is None:
                    row_out.append("")
                else:
                    row_out.append(str(cell))
            rows.append(row_out)
        if not rows:
            self.warn(node, "Tabelle ohne Zeilen – sie wurde ausgelassen.")
            return

        table_kwargs: dict = {
            "colWidths": parse_length_list(self.p(node, "colWidths")),
            "rowHeights": table_row_heights(self.p(node, "rowHeights"), len(rows)),
            "repeatRows": int(self.number(node, "repeatRows", 0) or 0),
            "hAlign": str(self.p(node, "hAlign") or "left").upper(),
            "splitInRow": 1 if self.boolean(node, "splitInRow") else 0,
        }
        cmds = self._table_commands(node, header_on, len(rows))
        table = WordTable(rows, style=TableStyle(cmds), **table_kwargs)
        table.word_indent = self.length(node, "wordIndent", 0) or 0
        table.spaceBefore = self.length(node, "spaceBefore", 2 * mm) or 0
        table.spaceAfter = self.length(node, "spaceAfter", 4 * mm) or 0
        story.append(table)

    def _table_commands(self, node: Node, header_on: bool, rows: int) -> list:
        width = self.number(node, "borderWidth", 0.5) or 0.5
        border = color(self.p(node, "borderColor"), rl_colors.HexColor("#c9c9c9"))
        cmds: list = [
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]
        borders = str(self.p(node, "borders") or "all")
        if borders == "all":
            cmds.append(("GRID", (0, 0), (-1, -1), width, border))
        elif borders == "horizontal":
            cmds.append(("LINEABOVE", (0, 0), (-1, 0), width, border))
            cmds.append(("LINEBELOW", (0, 0), (-1, -1), width, border))
        elif borders == "vertical":
            cmds.append(("LINEAFTER", (0, 0), (-1, -1), width, border))
        elif borders == "outer":
            cmds.append(("BOX", (0, 0), (-1, -1), width, border))

        if header_on:
            head = color(self.p(node, "headerColor"), rl_colors.HexColor("#217346"))
            head_text = color(self.p(node, "headerTextColor"), rl_colors.white)
            cmds += [
                ("BACKGROUND", (0, 0), (-1, 0), head),
                ("TEXTCOLOR", (0, 0), (-1, 0), head_text),
                ("VALIGN", (0, 0), (-1, 0), "MIDDLE"),
            ]
        if self.boolean(node, "altRow"):
            alt = color(self.p(node, "altColor"), rl_colors.HexColor("#f2f2f2"))
            start_row = 1 if header_on else 0
            if rows > start_row:
                cmds.append(("ROWBACKGROUNDS", (0, start_row), (-1, -1),
                             [rl_colors.white, alt]))

        for entry in self.p(node, "commands") or []:
            cmds.append(self._table_command(entry, node))
        return cmds

    def _table_command(self, entry: Any, node: Node) -> tuple:
        """Einen benutzerdefinierten TableStyle-Befehl übersetzen.

        Reihenfolge der Bereiche: [zeile, spalte] wie im Editor dokumentiert,
        ReportLab selbst erwartet (spalte, zeile) – also hier umdrehen.
        """
        if isinstance(entry, (list, tuple)) and entry:
            raw = tuple(entry)
            if len(raw) >= 5 and all(isinstance(v, int) for v in raw[1:5]):
                # bereits (befehl, zeile1, spalte1, zeile2, spalte2, werte…)
                _, r1, c1, r2, c2 = raw[:5]
                return (raw[0], (c1, r1), (c2, r2),
                        *[self._command_value(v) for v in raw[5:]])
            return raw
        if not isinstance(entry, dict):
            raise SpecError("Tabellen-Stilbefehle müssen Objekte sein.")
        command = str(entry.get("command") or entry.get("cmd") or "").upper()
        if not command:
            raise SpecError("Tabellen-Stilbefehl ohne 'command'.")
        start = entry.get("start") or [0, 0]
        end = entry.get("end") or start
        values = entry.get("values")
        if values is None:
            values = [v for k, v in entry.items()
                      if k not in ("command", "cmd", "start", "end", "values")]
        values = [self._command_value(v) for v in values]
        r1, c1 = int(start[0]), int(start[1])
        r2, c2 = int(end[0]), int(end[1])
        return (command, (c1, r1), (c2, r2), *values)

    @staticmethod
    def _command_value(value: Any) -> Any:
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("#") and len(text) in (4, 7, 9):
                return rl_colors.HexColor(text)
            if text.lower() in ("true", "false"):
                return text.lower() == "true"
        return value

    @staticmethod
    def _bold_variant(style: ParagraphStyle, node: Node) -> ParagraphStyle:
        font = getattr(style, "fontName", "Helvetica")
        if font in _BOLD_FAMILIES:
            bold = _BOLD_FAMILIES[font]
        elif font in pdfmetrics.getRegisteredFontNames() and font.endswith("-Bold"):
            bold = font
        else:
            candidate = f"{font}-Bold"
            bold = candidate if candidate in pdfmetrics.getRegisteredFontNames() else font
        return ParagraphStyle(f"{style.name}#hdr", parent=style, fontName=bold)

    # ---------------------------------------------------------------- Bild

    @staticmethod
    def _bild_datenquelle(source):
        if isinstance(source, str) and source.startswith(("data:image/png;base64,", "data:image/jpeg;base64,")):
            import base64, io
            raw = base64.b64decode(source.partition(",")[2], validate=True)
            if len(raw) > 5_000_000:
                raise ValueError("Bilddatei größer als 5 MB")
            return io.BytesIO(raw)
        return source

    def _build_image(self, story: list, node: Node) -> None:
        source = str(self.p(node, "file") or "").strip()
        if not source:
            self.warn(node, "Bild ohne Quelle – Element ausgelassen.")
            return
        source = self._bild_datenquelle(source)
        width = self.length(node, "width")
        height = self.length(node, "height")
        preserve = self.boolean(node, "preserveAspectRatio", True)
        mask_raw = str(self.p(node, "mask") or "auto")
        mask = None if mask_raw == "None" else mask_raw

        if width and height and preserve:
            try:
                iw, ih = ImageReader(source).getSize()
                if iw and ih:
                    scale = min(width / iw, height / ih)
                    width, height = iw * scale, ih * scale
            except Exception as exc:
                self.warn(node, f"Bild konnte nicht gelesen werden: {exc}")
                return
        elif not width and not height:
            try:
                iw, ih = ImageReader(source).getSize()
                width, height = float(iw), float(ih)
            except Exception as exc:
                self.warn(node, f"Bild konnte nicht gelesen werden: {exc}")
                return

        try:
            image = Image(source, width=width or None, height=height or None,
                          mask=mask, hAlign=str(self.p(node, "hAlign") or "CENTER").upper(),
                          useDPI=self.boolean(node, "useDPI"))
        except Exception as exc:
            self.warn(node, f"Bild konnte nicht eingebunden werden: {exc}")
            return
        image.spaceBefore = self.length(node, "spaceBefore", 0) or 0
        image.spaceAfter = self.length(node, "spaceAfter", 0) or 0
        story.append(image)

    # ------------------------------------------------------------ Zeichnung

    def _build_drawing(self, story: list, node: Node) -> None:
        width = int(self.number(node, "width", 400) or 400)
        height = int(self.number(node, "height", 200) or 200)
        drawing = Drawing(width, height)
        for shape in self.p(node, "shapes") or []:
            try:
                drawing.add(self._shape(shape))
            except Exception as exc:
                self.warn(node, f"Form nicht lesbar: {exc}")
        story.append(drawing)

    def _shape(self, spec: Any):
        if not isinstance(spec, dict):
            raise SpecError("Jede Form muss ein Objekt sein.")
        kind = str(spec.get("type") or "").lower()
        fill = color(spec.get("fill"), None)
        stroke = color(spec.get("stroke"), None)
        thickness = float(spec.get("thickness", 1) or 1)
        points = spec.get("points")
        if points is not None and points and isinstance(points[0], (list, tuple)):
            points = [c for pt in points for c in pt]
        points = [float(v) for v in (points or [])]

        if kind == "rect":
            return Rect(float(spec.get("x", 0)), float(spec.get("y", 0)),
                        float(spec.get("width", 10)), float(spec.get("height", 10)),
                        rx=float(spec.get("radius", 0) or 0),
                        fillColor=fill, strokeColor=stroke, strokeWidth=thickness)
        if kind == "line":
            return Line(float(spec.get("x1", 0)), float(spec.get("y1", 0)),
                        float(spec.get("x2", 0)), float(spec.get("y2", 0)),
                        strokeColor=stroke or rl_colors.black, strokeWidth=thickness,
                        strokeDashArray=[float(v) for v in
                                         str(spec.get("dash", "")).split()] or None)
        if kind == "circle":
            return Circle(float(spec.get("cx", 0)), float(spec.get("cy", 0)),
                          float(spec.get("r", 10)), fillColor=fill,
                          strokeColor=stroke, strokeWidth=thickness)
        if kind == "polyline":
            return PolyLine(points, strokeColor=stroke or rl_colors.black,
                            strokeWidth=thickness)
        if kind == "polygon":
            return Polygon(points, fillColor=fill, strokeColor=stroke,
                           strokeWidth=thickness)
        if kind == "string":
            return String(float(spec.get("x", 0)), float(spec.get("y", 0)),
                          str(spec.get("text", "")),
                          fontName=str(spec.get("font", "Helvetica")),
                          fontSize=float(spec.get("size", 10)),
                          fillColor=fill or rl_colors.black,
                          textAnchor=str(spec.get("anchor", "start")))
        raise SpecError(f"Unbekannte Form '{kind}'. Möglich: rect, line, circle, "
                        f"polyline, polygon, string.")

    # ------------------------------------------------------------- Diagramme

    def _build_chart_line(self, story: list, node: Node) -> None:
        width = int(self.number(node, "width", 400) or 400)
        height = int(self.number(node, "height", 200) or 200)
        drawing = Drawing(width, height)
        chart = HorizontalLineChart()
        data = self._numeric_data(self.p(node, "data"))
        chart.data = data
        categories = self.p(node, "categories") or []
        chart.categoryAxis.categoryNames = [str(c) for c in categories] or \
            [str(i + 1) for i in range(len(data[0]) if data else 0)]
        self._axis_limits(chart.valueAxis, node)
        self._apply_grid(chart, str(self.p(node, "grid") or "both"))

        palette = self._colors(node, len(data))
        for i, col in enumerate(palette):
            chart.lines[i].strokeColor = col
            chart.lines[i].strokeWidth = self.number(node, "strokeWidth", 1.5) or 1.5
            if self.boolean(node, "showDots", True):
                marker = makeMarker("FilledCircle")
                if hasattr(marker, "size"):
                    marker.size = 4
                marker.fillColor = col
                chart.lines[i].symbol = marker

        legend = self._legend(node, [f"Reihe {i + 1}" for i in range(len(data))], palette) \
            if self.boolean(node, "legend", True) and len(data) else None
        self._layout(drawing, chart, node, legend, legend_height=26)
        story.append(drawing)

    def _build_chart_bar(self, story: list, node: Node) -> None:
        width = int(self.number(node, "width", 400) or 400)
        height = int(self.number(node, "height", 200) or 200)
        drawing = Drawing(width, height)
        cls = HorizontalBarChart if self.boolean(node, "horizontal") else VerticalBarChart
        chart = cls()
        data = self._numeric_data(self.p(node, "data"))
        chart.data = data
        categories = self.p(node, "categories") or []
        chart.categoryAxis.categoryNames = [str(c) for c in categories] or \
            [str(i + 1) for i in range(len(data[0]) if data else 0)]
        if self.boolean(node, "stacked"):
            chart.categoryAxis.style = "stacked"
        if hasattr(chart, "barSpacing"):
            chart.barSpacing = self.number(node, "barSpacing", 8) or 0
        if hasattr(chart, "groupSpacing"):
            chart.groupSpacing = self.number(node, "groupSpacing", 16) or 0
        self._axis_limits(chart.valueAxis, node)
        if not self.boolean(node, "showValueAxis", True):
            chart.valueAxis.visible = 0

        palette = self._colors(node, len(data))
        for i, col in enumerate(palette):
            chart.bars[(i, None)].fillColor = col
            chart.bars[(i, None)].strokeColor = col

        legend = self._legend(node, [f"Reihe {i + 1}" for i in range(len(data))], palette) \
            if self.boolean(node, "legend", True) and len(data) else None
        self._layout(drawing, chart, node, legend, legend_height=26)
        story.append(drawing)

    def _build_chart_pie(self, story: list, node: Node) -> None:
        width = int(self.number(node, "width", 300) or 300)
        height = int(self.number(node, "height", 180) or 180)
        drawing = Drawing(width, height)
        chart = Pie()
        data = [float(v) for v in (self.p(node, "data") or [])]
        chart.data = data
        labels = [str(v) for v in (self.p(node, "labels") or [])]
        labels = (labels + [f"Anteil {i + 1}" for i in range(len(labels), len(data))])[:len(data)]
        if self.boolean(node, "labelsEnabled", True):
            chart.labels = labels
        chart.startAngle = self.number(node, "startAngle", 90) or 90
        chart.direction = str(self.p(node, "direction") or "clockwise")
        palette = self._colors(node, len(data))
        for i, col in enumerate(palette):
            chart.slices[i].fillColor = col
            chart.slices[i].strokeColor = rl_colors.white
            chart.slices[i].strokeWidth = 1

        legend = self._legend(node, labels[:len(data)], palette) \
            if self.boolean(node, "legend", True) else None
        box = max(20.0, (min(width, height) - (50 if legend else 20)) * 0.9)
        chart.width = box
        chart.height = box
        chart.x = (width - box) / 2.0 if not legend else max(10.0, width * 0.12)
        chart.y = (height - box) / 2.0
        if legend:
            drawing.add(legend)
        title = str(self.p(node, "title") or "").strip()
        if title:
            drawing.add(String(width / 2.0, height - 12, title, fontName="Helvetica-Bold",
                               fontSize=11, textAnchor="middle",
                               fillColor=rl_colors.HexColor("#1e1e1e")))
        story.append(drawing)

    # -------------------------------------------------------- Diagramm-Hilfen

    def _numeric_data(self, value: Any) -> list:
        if isinstance(value, str):
            value = json.loads(value)
        if not isinstance(value, list):
            raise SpecError("Diagrammdaten müssen eine Liste von Reihen sein.")
        if value and not isinstance(value[0], (list, tuple)):
            value = [value]
        return [[float(v) for v in row] for row in value]

    def _colors(self, node: Node, count: int) -> list:
        raw = self.p(node, "colors") or []
        if isinstance(raw, str):
            raw = [c.strip() for c in raw.split(",") if c.strip()]
        base = ["#217346", "#6fbf92", "#d9a441", "#6f9fd8", "#e05c5c", "#8a8a8a"]
        out = []
        for i in range(count):
            value = raw[i] if i < len(raw) else base[i % len(base)]
            out.append(color(value, rl_colors.HexColor(base[i % len(base)])))
        return out

    def _axis_limits(self, axis, node: Node) -> None:
        low = self.p(node, "valueMin")
        high = self.p(node, "valueMax")
        if low not in (None, ""):
            axis.valueMin = float(low)
        if high not in (None, ""):
            axis.valueMax = float(high)

    def _apply_grid(self, chart, mode: str) -> None:
        grid = {"both": (1, 1), "horizontal": (1, 0), "vertical": (0, 1),
                "none": (0, 0)}.get(mode, (1, 1))
        chart.valueAxis.visibleGrid = grid[0]
        chart.categoryAxis.visibleGrid = grid[1]
        chart.valueAxis.gridStrokeColor = rl_colors.HexColor("#dcdcdc")
        chart.valueAxis.gridStrokeWidth = 0.5

    def _legend(self, node: Node, labels: list, palette: list):
        legend = Legend()
        legend.colorNamePairs = list(zip(palette, labels))
        legend.fontName = "Helvetica"
        legend.fontSize = 8
        legend.alignment = "left"
        legend.columnMaximum = 6
        legend.x = 6
        legend.y = 4
        return legend

    def _layout(self, drawing: Drawing, chart, node: Node, legend,
                legend_height: int = 26) -> None:
        width, height = drawing.width, drawing.height
        title = str(self.p(node, "title") or "").strip()
        top_pad = 18 if title else 6
        if title:
            drawing.add(String(width / 2.0, height - 8, title, fontName="Helvetica-Bold",
                               fontSize=11, textAnchor="middle",
                               fillColor=rl_colors.HexColor("#1e1e1e")))
        bottom = legend_height if legend else 14
        chart.x = 42
        chart.y = bottom
        chart.width = max(40.0, width - chart.x - 10)
        chart.height = max(30.0, height - bottom - top_pad)
        if legend:
            legend.y = 4
            drawing.add(legend)

    # ------------------------------------------------------- Freier Python-Code

    def namespace(self, story: list) -> dict:
        """Benutzeraum für die Escape-Hatch-Elemente."""
        import reportlab.platypus as platypus
        ns: dict[str, Any] = {
            "__builtins__": vars(builtins),
            "story": story,
            "styles": self.styles,
            "spec": self.spec,
            "mm": mm, "cm": cm, "inch": inch, "pt": 1.0,
            "colors": rl_colors, "color": color,
            "ParagraphStyle": ParagraphStyle, "ImageReader": ImageReader,
            "pdfmetrics": pdfmetrics, "spec_helper": True,
        }
        for module in (platypus,):
            for name in dir(module):
                if not name.startswith("_"):
                    ns.setdefault(name, getattr(module, name))
        return ns

    def _build_python(self, story: list, node: Node) -> None:
        code = self.text(node, "code", "")
        mode = str(self.p(node, "mode") or "flowable")
        ns = self.namespace(story)
        if mode == "statements":
            exec(compile(code, f"<element {node.id}>", "exec"), ns)  # noqa: S102
            return
        try:
            result = eval(compile(code, f"<element {node.id}>", "eval"), ns)  # noqa: S307
        except Exception as exc:
            raise SpecError(f"Python-Element ({node.id}) fehlgeschlagen: {exc}") from None
        if result is None:
            return
        if isinstance(result, list):
            story.extend(result)
        else:
            story.append(result)

    def _build_raw_flowable(self, story: list, node: Node) -> None:
        ns = self.namespace(story)
        import_statement = str(self.p(node, "import") or "").strip()
        if import_statement:
            exec(compile(import_statement, f"<element {node.id}>", "exec"), ns)  # noqa: S102
        expression = str(self.p(node, "expression") or "").strip()
        try:
            result = eval(compile(expression, f"<element {node.id}>", "eval"), ns)  # noqa: S307
        except Exception as exc:
            raise SpecError(f"Eigenes Flowable fehlgeschlagen: {exc}") from None
        if isinstance(result, list):
            story.extend(result)
        else:
            story.append(result)


# =========================================================== Dekorationen

def draw_decoration(canv, node: Node, ctx: dict, spec: DocumentSpec,
                   warnings: list) -> None:
    """Ein absolut positioniertes Kopf-/Fußelement zeichnen."""
    props = node.props

    if node.type == 'document_header':
        try:
            from ..document_header import draw_header, dokumentinfo_anker
        except ImportError:
            from document_header import draw_header, dokumentinfo_anker
        header_id, metadata = dokumentinfo_anker(spec)
        draw_header(canv, props, *spec.page.points(), ctx.get('page', 1),
                    beleginfo=metadata.props if metadata and node.id == header_id else None)
    elif node.type == "word_band":
        styles = build_styles(spec, warnings)
        builder = StoryBuilder(spec, styles, warnings, ctx.get("pages"))
        builder.text_ctx.update(page=canv.getPageNumber(), pages=ctx.get("pages"))
        width = parse_length(props.get("width"), 470)
        y = parse_length(props.get("y"), 20)
        x = parse_length(props.get("x"), 60)
        flows = []
        for child in node.children:
            builder.add(flows, child)
        heights = [flow.wrap(width, 10000)[1] for flow in flows]
        if props.get("footerAnchor") and flows:
            style = getattr(flows[-1], "style", None)
            if style is not None:
                descent = -pdfmetrics.getDescent(style.fontName) * style.fontSize / 1000
                y += (sum(heights) + sum(getattr(f, "spaceAfter", 0) for f in flows)
                      - style.leading + style.fontSize + descent)
        for flow, height in zip(flows, heights):
            y -= height
            flow.drawOn(canv, x, y)
            y -= getattr(flow, "spaceAfter", 0)
    elif node.type == "din_address":
        # Geometry comes from the same DIN-5008 module as the native Word
        # builder; no user-editable x/y offsets that could break the window.
        try:
            from documents.din_brief import zeichne_anschrift_pdf
        except ImportError:  # standalone designer has vendor/ as PYTHONPATH
            from din_brief import zeichne_anschrift_pdf
        raw = str(props.get("recipient_address") or "")
        address_lines = [part.strip() for part in
                         (raw.splitlines() if '\n' in raw else raw.split(','))
                         if part.strip()]
        recipient = {"name": str(props.get("recipient_name") or "").strip(),
                     "adresse_zeilen": address_lines}
        sender = {"name": str(props.get("sender") or "").strip()}
        if not recipient["name"] and not address_lines:
            warnings.append("DIN-Anschriftfeld ohne Empfänger übersprungen.")
            return
        if ctx.get('page') not in (None, 1):
            return
        try:
            zeichne_anschrift_pdf(canv, recipient, sender,
                 form=str(props.get("form") or "B"),
                 umschlag=str(props.get("umschlag") or "din-lang"),
                 debug=as_bool(props.get("showGuide")))
        except ValueError as exc:
            warnings.append("DIN-Anschriftfeld: " + str(exc))
    elif node.type == "text":
        x = eval_position(props.get("x", 0), ctx)
        y = eval_position(props.get("y", 0), ctx)
        text = substitute(str(props.get("text", "")), ctx)
        align = str(props.get("align") or "left")
        font = str(props.get("font") or "Helvetica")
        size = float(parse_number(props.get("size"), 9) or 9)
        rot = float(parse_number(props.get("rotation"), 0) or 0)
        canv.setFont(font, size)
        canv.setFillColor(color(props.get("color"), rl_colors.HexColor("#8a8a8a")))
        if rot:
            canv.translate(x, y)
            canv.rotate(rot)
            x = y = 0.0
            align = "left" if align == "left" else align
        _draw_text(canv, align, x, y, text, ctx)

    elif node.type == "page_number":
        x = eval_position(props.get("x", 0), ctx)
        y = eval_position(props.get("y", 0), ctx)
        text = substitute(str(props.get("text", "Seite {page} von {pages}")), ctx)
        canv.setFont(str(props.get("font") or "Helvetica"),
                     float(parse_number(props.get("size"), 9) or 9))
        canv.setFillColor(color(props.get("color"), rl_colors.HexColor("#8a8a8a")))
        _draw_text(canv, str(props.get("align") or "left"), x, y, text, ctx)

    elif node.type == "line":
        x1 = eval_position(props.get("x1", 0), ctx)
        y1 = eval_position(props.get("y1", 0), ctx)
        x2 = eval_position(props.get("x2", 0), ctx)
        y2 = eval_position(props.get("y2", 0), ctx)
        canv.setStrokeColor(color(props.get("color"), rl_colors.HexColor("#3c3c3c")))
        canv.setLineWidth(float(parse_number(props.get("thickness"), 0.5) or 0.5))
        dash = str(props.get("dash") or "").strip()
        canv.setDash([float(v) for v in dash.split()] if dash else [])
        canv.line(x1, y1, x2, y2)
        canv.setDash([])

    elif node.type == "rect":
        x = eval_position(props.get("x", 0), ctx)
        y = eval_position(props.get("y", 0), ctx)
        w = eval_position(props.get("width", 0), ctx)
        h = eval_position(props.get("height", 0), ctx)
        radius = float(parse_number(props.get("radius"), 0) or 0)
        fill = color(props.get("fill"), None)
        stroke = color(props.get("stroke"), None)
        canv.setLineWidth(float(parse_number(props.get("thickness"), 0.5) or 0.5))
        if fill:
            canv.setFillColor(fill)
        if stroke:
            canv.setStrokeColor(stroke)
        if radius:
            canv.roundRect(x, y, w, h, radius, stroke=1 if stroke else 0,
                           fill=1 if fill else 0)
        else:
            canv.rect(x, y, w, h, stroke=1 if stroke else 0, fill=1 if fill else 0)

    elif node.type == "image":
        source = str(props.get("file") or "").strip()
        if source.startswith(("data:image/png;base64,", "data:image/jpeg;base64,")):
            # Canvas.drawImage braucht einen Pfad oder ImageReader; die
            # bisherige BytesIO-Quelle wurde still als ungültig übersprungen.
            source = ImageReader(StoryBuilder._bild_datenquelle(source))
        if not source:
            warnings.append("Dekoration 'Bild' ohne Quelle übersprungen.")
            return
        x = eval_position(props.get("x", 0), ctx)
        y = eval_position(props.get("y", 0), ctx)
        w = parse_length(props.get("width"), None)
        h = parse_length(props.get("height"), None)
        try:
            if not w or not h:
                iw, ih = ImageReader(source).getSize()
                if not w and not h:
                    w, h = float(iw), float(ih)
                elif not h:
                    h = w * ih / iw
                elif not w:
                    w = h * iw / ih
            canv.drawImage(source, x, y, width=w, height=h, mask="auto")
        except Exception as exc:
            warnings.append(f"Dekoration 'Bild' fehlgeschlagen: {exc}")

    elif node.type == "code":
        code = str(props.get("python") or "")
        ns = {
            "__builtins__": vars(builtins),
            "canvas": canv, "canv": canv, "doc": None,
            "page": ctx.get("page"), "pages": ctx.get("pages"),
            "width": ctx.get("page_w"), "height": ctx.get("page_h"),
            "mm": mm, "cm": cm, "inch": inch, "pt": 1.0,
            "colors": rl_colors, "ctx": ctx, "spec": spec,
        }
        try:
            exec(compile(code, f"<deko {node.id}>", "exec"), ns)  # noqa: S102
        except Exception as exc:
            warnings.append(f"Canvas-Code ({node.id}) fehlgeschlagen: {exc}")
    else:
        warnings.append(f"Dekorationstyp '{node.type}' unbekannt.")


def _draw_text(canv, align: str, x: float, y: float, text: str, ctx: dict) -> None:
    page_w = ctx.get("page_w") or 0
    if align == "right":
        canv.drawRightString(page_w - x, y, text)
    elif align == "center":
        canv.drawCentredString(page_w / 2.0 + x, y, text)
    else:
        canv.drawString(x, y, text)


def make_onpage(spec: DocumentSpec, total_pages: Optional[int],
                warnings: list, *, foreground: bool = False):
    """onPage-Callback: alle + erste/folgenseiten-spezifische Dekorationen."""
    page_w, page_h = spec.page.points()
    base_ctx = substitution_context(spec, page=1, pages=total_pages,
                                    width=page_w, height=page_h)
    all_items = list(spec.decorations.all)
    first_items = list(spec.decorations.first)
    later_items = list(spec.decorations.later)

    def onpage(canv, doc):
        canv._rl_total_pages = total_pages
        page = canv.getPageNumber()
        items = all_items + (first_items if page == 1 else later_items)
        # Frei platzierte Girocodes liegen absichtlich IM VORDERGRUND, damit
        # sie wie im Designer auch Text/Tabellen überlagern können.
        items = [item for item in items
                 if bool(item.props.get('sortwareFloating')) == foreground]
        if not items:
            return
        ctx = dict(base_ctx)
        ctx["page"] = page
        canv.saveState()
        for item in items:
            try:
                draw_decoration(canv, item, ctx, spec, warnings)
            except Exception as exc:      # Dekorationen nie den ganzen Lauf killen
                warnings.append(f"Dekoration '{item.type}' ({item.id}): {exc}")
        canv.restoreState()

    return onpage


# ========================================================== Dokument-Template

class DesignerDoc(BaseDocTemplate):
    """BaseDocTemplate mit Lesezeichen, Gliederung und TOC-Meldungen."""

    def __init__(self, filename, spec: DocumentSpec, total_pages: Optional[int] = None,
                 **kw):
        super().__init__(filename, **kw)
        self.spec = spec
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
        try:
            text = flowable.getPlainText()
        except Exception:
            return
        text = text.strip() or "Abschnitt"
        key = bookmark or f"outline-{self._outline_counter}"
        self._outline_counter += 1
        self.canv.bookmarkPage(key)
        if level is None:
            return
        level = max(0, min(int(level), 4))
        self.canv.addOutlineEntry(text[:110], key, level, 0)
        if self.spec.build.toc:
            self.notify("TOCEntry", (level, text, self.page))


# ============================================================ PDF erzeugen

def _canvasmaker(spec: DocumentSpec):
    """Canvas-Fabrik mit fester PDF-Version."""
    version = str(spec.build.pdf_version or "1.7")
    try:
        major, minor = (int(v) for v in version.split(".")[:2])
        version_tuple = (major, minor)
    except Exception:
        version_tuple = (1, 7)
    return lambda *a, **kw: pdfcanvas.Canvas(*a, pdfVersion=version_tuple, **kw)


def _build_once(spec: DocumentSpec, styles: dict, warnings: list,
                total_pages: Optional[int], *, native_story=None, geometry=None, ensure_page=False) -> tuple:
    """Einmal rendern -> (bytes, Seitenzahl)."""
    width, height = spec.page.points()
    margins = spec.page.margins
    collector = None
    if geometry is not None:
        from .geometry import GeometryMap
        collector = GeometryMap(geometry, height)
    builder = StoryBuilder(spec, styles, warnings, total_pages, geometry=collector)
    story = builder.build()

    columns = max(1, int(parse_number(spec.page.columns, 1) or 1))
    gutter = parse_length(spec.page.gutter, 6 * mm) or 6 * mm
    left = margins.length("left")
    right = margins.length("right")
    bottom = margins.length("bottom")
    top = margins.length("top")
    content_w = width - left - right
    frame_w = (content_w - gutter * (columns - 1)) / columns
    if native_story is not None:
        story.extend(native_story(frame_w))
    if ensure_page and not story:
        # A design containing only page decorations still needs one paper
        # sheet. This preview-only fallback is not persisted as a user node.
        story.append(Spacer(1, 1))

    def frames(top_margin):
        return [Frame(left + i * (frame_w + gutter), bottom, frame_w,
                      height - top_margin - bottom, id=f"frame{i}",
                      leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0,
                      showBoundary=spec.build.show_boundaries)
                for i in range(columns)]

    on_page = make_onpage(spec, total_pages, warnings)
    on_page_end = make_onpage(spec, total_pages, warnings, foreground=True)
    headers = [n for _, group in spec.decorations.groups() for n in group
               if n.type == 'document_header']
    later_top = top
    if headers:
        base = headers[0].props.get('_base_top', top)
        later_top = max([base] + [n.props['_later_bottom']
                                  for n in spec.decorations.all + spec.decorations.later
                                  if n.type == 'document_header'])
    templates = [PageTemplate(id="main", frames=frames(later_top),
                              onPage=on_page, onPageEnd=on_page_end)]
    if top != later_top:
        templates.insert(0, PageTemplate(id="first-header", frames=frames(top),
                                         onPage=on_page, onPageEnd=on_page_end,
                                         autoNextPageTemplate="main"))

    encrypt = None
    if spec.build.user_password or spec.build.owner_password:
        encrypt = StandardEncryption(
            spec.build.user_password or "",
            ownerPassword=spec.build.owner_password or spec.build.user_password or "",
            canPrint=1 if spec.build.can_print else 0,
            canModify=1 if spec.build.can_modify else 0,
            canCopy=1 if spec.build.can_copy else 0,
            canAnnotate=1 if spec.build.can_annotate else 0,
        )

    doc = DesignerDoc(
        io.BytesIO(), spec=spec, total_pages=total_pages,
        pagesize=(width, height),
        leftMargin=left, rightMargin=right, topMargin=top, bottomMargin=bottom,
        title=spec.meta.title or spec.name or "Dokument",
        author=spec.meta.author, subject=spec.meta.subject,
        creator=spec.meta.creator, keywords=spec.meta.keywords,
        pageCompression=1 if spec.build.compression else 0,
        invariant=1 if spec.build.invariant else 0,
        showBoundary=1 if spec.build.show_boundaries else 0,
        encrypt=encrypt,
        pageTemplates=templates,
    )

    canvasmaker = _canvasmaker(spec)
    if collector is not None:
        base_maker = canvasmaker
        def canvasmaker(*a, **kw):
            # multiBuild makes a new Canvas for each TOC convergence pass.
            collector.reset()
            return base_maker(*a, **kw)
    if spec.build.toc:
        doc.multiBuild(story, canvasmaker=canvasmaker)
    else:
        doc.build(story, canvasmaker=canvasmaker)
    return doc.filename.getvalue(), doc.page


def render_pdf(spec: DocumentSpec, warnings: Optional[list] = None, *, native_story=None, geometry=None, ensure_page=False) -> bytes:
    """PDF aus der Spezifikation erzeugen (bis zu zwei Durchläufe)."""
    warnings = warnings if warnings is not None else []
    if any(n.type == 'document_header' for _, group in spec.decorations.groups() for n in group):
        try:
            from ..document_header import prepare_headers
        except ImportError:
            from document_header import prepare_headers
        from .spec import load_spec
        spec = load_spec(prepare_headers(spec.model_dump()))
        spec.meta.keywords += ' sortware-auto-header'
    register_fonts(spec, warnings)
    styles = build_styles(spec, warnings)

    needs_second_pass = spec.build.toc or _scan_for(spec, "{pages}")
    if needs_second_pass:
        _, page_count = _build_once(spec, styles, [], None, native_story=native_story, ensure_page=ensure_page)
        raw, _ = _build_once(spec, styles, warnings, page_count, native_story=native_story, geometry=geometry, ensure_page=ensure_page)
        return raw
    raw, _ = _build_once(spec, styles, warnings, None, native_story=native_story, geometry=geometry, ensure_page=ensure_page)
    return raw


def validate(spec: DocumentSpec) -> list:
    """Prüfliste für die Oberfläche: Hinweise statt harter Abbrüche."""
    warnings: list[str] = []
    if not spec.story:
        warnings.append("Das Dokument enthält noch keine Elemente.")
    register_fonts(spec, warnings)
    build_styles(spec, warnings)

    json_text = json.dumps(_text_dump(spec), ensure_ascii=False)
    if "{page}" in json_text:
        warnings.append(
            "{page} in Textelementen zeigt immer die Seite 1 – dynamische "
            "Seitenzahlen bitte mit dem Element „Seitenzahl (im Fluss)“ oder "
            "über die Seiten-Dekorationen setzen."
        )
    if spec.build.toc and not _contains_type(spec.story, "toc"):
        warnings.append(
            "Inhaltsverzeichnis ist aktiv, aber es wurde kein "
            "„Inhaltsverzeichnis“-Element eingefügt."
        )
    if _contains_type(spec.story, "toc") and not spec.build.toc:
        warnings.append(
            "Ein Inhaltsverzeichnis-Element ist vorhanden, aber die Option "
            "„Inhaltsverzeichnis“ unter Seite ist deaktiviert – der Einträge "
            "wegen bleibt es leer."
        )
    warnings.extend(_check_nodes(spec.story))
    warnings.extend(_check_style_references(spec))
    return warnings


def _check_style_references(spec: DocumentSpec) -> list:
    """Verweise auf Stile, die es (noch) nicht gibt."""
    from .registry import BUILTIN_STYLES

    known = set(BUILTIN_STYLES) | set(spec.styles)
    unknown: set = set()

    def walk(nodes: list) -> None:
        for node in nodes:
            if node.style and node.style not in known:
                unknown.add(node.style)
            for key in ("style", "cellStyle", "titleStyle"):
                value = node.props.get(key)
                if isinstance(value, str) and value and value not in known:
                    unknown.add(value)
            for level in node.props.get("levelStyles") or []:
                if isinstance(level, str) and level and level not in known:
                    unknown.add(level)
            walk(node.children)

    walk(spec.story)
    for group in spec.decorations.groups():
        walk(group[1])

    if not unknown:
        return []
    listed = ", ".join(f"„{name}“" for name in sorted(unknown))
    return [f"Unbekannter Stil {listed} – im Reiter „Stile“ anlegen oder einen "
            f"vorhandenen wählen (Standard: Normal)."]


def _text_dump(spec: DocumentSpec) -> dict:
    """Alle Textwerte der Story sammeln (für die Platzhalter-Prüfung).

    Elemente, die {page} zur Laufzeit auflösen (Seitenzahl, Dekorationen,
    freier Code), bleiben außen vor.
    """
    safe_types = {"page_number", "python", "raw_flowable"}
    found: list[str] = []

    def collect(value: Any) -> None:
        if isinstance(value, str):
            found.append(value)
        elif isinstance(value, dict):
            for inner in value.values():
                collect(inner)
        elif isinstance(value, (list, tuple)):
            for inner in value:
                collect(inner)

    def walk(nodes: list) -> None:
        for node in nodes:
            if node.type not in safe_types:
                collect(node.props)
            walk(node.children)

    walk(spec.story)
    return {"texts": found}


def _contains_type(nodes: list, wanted: str) -> bool:
    for node in nodes:
        if node.type == wanted or _contains_type(node.children, wanted):
            return True
    return False


def _check_nodes(nodes: list) -> list:
    warnings: list[str] = []
    for node in nodes:
        if node.type == "image" and not (str(node.props.get("file") or "").strip()
                                          or str(node.props.get("sortwareImageId") or "").strip()):
            warnings.append(f"Bild-Element '{node.id}' hat keine Quelle.")
        if node.type == "paragraph" and not str(node.props.get("text") or "").strip():
            warnings.append(f"Absatz-Element '{node.id}' ist leer.")
        if node.type == "python" and not str(node.props.get("code") or "").strip():
            warnings.append(f"Python-Element '{node.id}' enthält keinen Code.")
        if node.children:
            warnings.extend(_check_nodes(node.children))
    return warnings
