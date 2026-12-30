"""Word-Layouts als editierbare ReportLab-Struktur, ohne Office-Abhängigkeit.

Die Quelle bleibt erhalten. Unterstützt Absatz-/Zeichenformatierung, Seitenränder,
Tabellenraster/verbundene Zellen, Bilder, Kopf-/Fußzeilen und dynamische Positionen.
Word-spezifische schwebende Objekte/Abschnittswechsel werden ausdrücklich gemeldet.
"""
from pathlib import Path
from html import escape
from uuid import uuid4
import base64
import copy
import hashlib
import re
from zipfile import ZipFile

VERSION = 10


def _path():
    from core.storage import data_dir
    return str(Path(data_dir()) / "reportlab_layouts.json")


def layout_registry():
    from core.storage import load_document
    value = load_document(_path(), {})
    return value if isinstance(value, dict) else {}


def _node(kind, **props):
    return {"id": uuid4().hex, "type": kind, "props": props, "children": []}


def _pt(value, default=0):
    return round(value.pt, 4) if value is not None else default


def _inherited(obj, attribute):
    value = getattr(obj.paragraph_format, attribute)
    style = obj.style
    while value is None and style is not None:
        value = getattr(style.paragraph_format, attribute)
        style = style.base_style
    return value


def docx_als_spec(pfad, name=None):
    """Dieselbe Übersetzung für automatische Gegenstücke und manuellen Import."""
    from docx import Document
    from docx.text.paragraph import Paragraph
    from docx.table import Table
    from docx.oxml.ns import qn
    from integrations.reportlab_designer.vendor.sortware_library import blank_spec, spec_pruefen
    source = Path(pfad).resolve(strict=True)
    if source.stat().st_size > 20 * 1024 * 1024:
        raise ValueError("DOCX-Vorlagen dürfen höchstens 20 MB groß sein.")
    with ZipFile(source) as archive:
        if sum(x.file_size for x in archive.infolist()) > 150 * 1024 * 1024:
            raise ValueError("Entpackte DOCX ist zu groß.")
    doc = Document(source)
    if len(doc.sections) != 1:
        raise ValueError("Mehrere Word-Abschnitte benötigen unterschiedliche Seitenlayouts. Bitte als Word-Vorlage verwenden.")
    if doc.element.xpath(".//wp:anchor") or doc.element.xpath(".//w:txbxContent"):
        raise ValueError("Schwebende Bilder oder Textfelder können nicht layouttreu übernommen werden. Bitte als Word-Vorlage verwenden.")
    sec = doc.sections[0]
    spec = blank_spec(name or source.stem)
    spec["word_import"] = VERSION
    spec["word_source_sha256"] = hashlib.sha256(source.read_bytes()).hexdigest()
    spec["conversion_notes"] = []
    from reportlab.lib.pagesizes import A4, A5, LETTER, LEGAL
    size = (_pt(sec.page_width), _pt(sec.page_height))
    choices = {"A4": A4, "A5": A5, "letter": LETTER, "legal": LEGAL}
    found = next(((key, ori) for key, val in choices.items() for ori, pair in
                  (("portrait", val), ("landscape", tuple(reversed(val))))
                  if max(abs(a-b) for a,b in zip(pair, size)) < 2), None)
    if found is None:
        raise ValueError("Dieses Word-Seitenformat wird noch nicht unterstützt.")
    spec["page"].update(size=found[0], orientation=found[1], margins={
        key: _pt(getattr(sec, key+"_margin")) for key in ("top", "bottom", "left", "right")})
    fonts = {}
    line_factors = {}
    def font_name(name):
        name = name or "Calibri"
        if name in fonts:
            return fonts[name]
        # System-layouts rely on Arial/Calibri. Native availability differs
        # between Windows and macOS and leads to different paragraph/table
        # heights. Map these common UI fonts to a stable PDF-14 family on
        # every OS; user-chosen other fonts still follow the original path.
        if name.casefold() in ('arial', 'calibri', 'segoe ui'):
            fonts[name] = 'Helvetica'
            return 'Helvetica'
        # Native installierte Schriften für andere Vorlagen beibehalten.
        win = Path("C:/Windows/Fonts")
        files = {"calibri": ("calibri.ttf", "calibrib.ttf", "calibrii.ttf", "calibriz.ttf"),
                 "arial": ("arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf"),
                 "segoe ui": ("segoeui.ttf", "segoeuib.ttf", "segoeuii.ttf", "segoeuiz.ttf"),
                 "times new roman": ("times.ttf", "timesbd.ttf", "timesi.ttf", "timesbi.ttf")}.get(name.lower())
        if files and all((win/f).is_file() for f in files):
            ident = "Word_" + re.sub(r"\W", "_", name)
            spec["fonts"].append(dict(name=ident, file=str(win/files[0]), bold=str(win/files[1]),
                                       italic=str(win/files[2]), bold_italic=str(win/files[3])))
            from reportlab.pdfbase.ttfonts import TTFont
            import struct
            face = TTFont(ident, str(win/files[0])).face
            ascent, descent, gap = struct.unpack_from(">hhh", face.get_table("hhea"), 4)
            line_factors[ident] = (ascent - descent + gap) / face.unitsPerEm
        else:
            ident = "Times-Roman" if "times" in name.lower() else "Courier" if "courier" in name.lower() else "Helvetica"
            spec["conversion_notes"].append(f"Schrift {name} durch {ident} ersetzt (nicht installiert).")
        fonts[name] = ident
        return ident

    def style_font_value(p, attribute, default=None):
        style = p.style
        while style is not None:
            value = getattr(style.font, attribute)
            if value is not None:
                return value
            style = style.base_style
        return default

    def paragraph(p):
        # Word teilt selbst einzelne Marker auf Runs auf. Erst vereinigen,
        # danach Zeichenformatierungen übernehmen, statt alle Stile zu verlieren.
        if "{{" in p.text:
            from documents.fill import _marker_zusammenfuehren
            xml = copy.deepcopy(p._p)
            _marker_zusammenfuehren(xml)
            p = Paragraph(xml, p._parent)
        base_size = _pt(style_font_value(p, "size"), 11)
        base_font = font_name(style_font_value(p, "name"))
        pf = p.paragraph_format
        align = _inherited(p, "alignment")
        line = _inherited(p, "line_spacing")
        run_size = max([_pt(r.font.size, base_size) for r in p.runs] or [base_size])
        line_size = base_size if "\n" in p.text else run_size
        leading = (_pt(line) if hasattr(line, "pt") else
                   line_size * line_factors.get(base_font, 1.2) * float(line if line is not None else 1.15))
        sid = "word_" + str(len(spec["styles"]))
        spec["styles"][sid] = dict(parent="Normal", fontName=base_font, fontSize=base_size,
            leading=leading, spaceBefore=_pt(_inherited(p,"space_before")),
            spaceAfter=_pt(_inherited(p,"space_after")), leftIndent=_pt(_inherited(p,"left_indent")),
            rightIndent=_pt(_inherited(p,"right_indent")), firstLineIndent=_pt(_inherited(p,"first_line_indent")),
            alignment={0:0,1:1,2:2,3:4}.get(int(align) if align is not None else 0,0))
        parts, images = [], []
        # Zusammenhängende Marker zuerst zusammenhalten, selbst wenn Word sie auf Runs verteilt.
        marker = False
        field = None
        for run in p.runs:
            instructions = run.element.xpath("./w:instrText")
            if instructions:
                instruction = "".join(x.text or "" for x in instructions).strip()
                field = {"PAGE": "{page}", "NUMPAGES": "{pages}"}.get(instruction)
                if field:
                    parts.append(field)
                continue
            if run.element.xpath('./w:fldChar[@w:fldCharType="end"]'):
                field = None
            if field:
                continue
            text = escape(run.text).replace("\n", "<br/>").replace("\t", "&#160;&#160;&#160;&#160;")
            if not marker:
                if run.bold: text = "<b>"+text+"</b>"
                if run.italic: text = "<i>"+text+"</i>"
                if run.underline: text = "<u>"+text+"</u>"
                attrs = []
                if run.font.size: attrs.append('size="'+str(_pt(run.font.size))+'"')
                if run.font.name: attrs.append('name="'+font_name(run.font.name)+'"')
                if run.font.color.rgb: attrs.append('color="#'+str(run.font.color.rgb)+'"')
                if attrs: text = "<font "+" ".join(attrs)+">"+text+"</font>"
            parts.append(text)
            for drawing in run.element.xpath(".//wp:inline"):
                ext = drawing.find(qn("wp:extent"))
                blips = drawing.xpath(".//a:blip")
                if not blips: continue
                rel = p.part.related_parts.get(blips[0].get(qn("r:embed")))
                if rel is None: continue
                if rel.content_type not in ("image/png", "image/jpeg"):
                    raise ValueError("Bildformat nicht unterstützt: "+str(rel.content_type))
                images.append(_node("image", file="data:"+rel.content_type+";base64,"+base64.b64encode(rel.blob).decode(),
                    width=int(ext.get("cx"))/12700, height=int(ext.get("cy"))/12700,
                    hAlign={1:"center", 2:"right"}.get(int(align) if align is not None else 0,"left")))
        text = "".join(parts)
        if p.text.endswith("\n"):
            # Word behält die letzte leere Zeile. ReportLab entfernt ein
            # abschließendes <br/> ohne nachfolgenden Inhalt.
            text += "&#160;"
        if p.text.strip() in ("{{items}}", "{{/items}}"):
            return []
        if p.text.strip() == "{{firma.logo}}":
            return [_node("image", file="", sortwareImageId="firma.logo", width=113.386, height=62.362,
                          hAlign={1:"center",2:"right"}.get(int(align) if align is not None else 0,"left"),
                          spaceBefore=_pt(_inherited(p,"space_before")),spaceAfter=_pt(_inherited(p,"space_after")))]
        if p.text.strip() in ("{{zahlung.qr}}", "{{gutschein.barcode}}"):
            ident = p.text.strip()[2:-2]
            width, height = (71, 71) if ident == "zahlung.qr" else (170, 50)
            return [_node("image", file="", sortwareImageId=ident, width=width, height=height,
                          hAlign={1: "center", 2: "right"}.get(int(align) if align is not None else 0, "left"))]
        hotel_image = re.fullmatch(r"\{\{(hotel(?:[1-9][0-9]*)?\.foto)\}\}", p.text.strip())
        if hotel_image:
            nodes = [_node("image", file="", sortwareImageId=hotel_image[1], width=476, height=207,
                           hAlign="left", spaceAfter=4)]
            if source == Path(__file__).resolve().parents[1] / 'documents/templates/reiseplanung.docx':
                key = hotel_image[1] + '_quelle'
                nodes.append(_node('paragraph', style=sid,
                                   text='{{#' + key + '}}Bildquelle: {{' + key + '}}{{/' + key + '}}'))
            return nodes
        nodes = []
        if pf.page_break_before: nodes.append(_node("page_break"))
        # Styled empty Word runs render as <font></font>; treating that
        # markup as text loses the fixed paragraph gap in ReportLab.
        if p.text.strip():
            nodes.append(_node("paragraph", text=text, style=sid, keepWithNext=bool(_inherited(p,"keep_with_next"))))
        elif not images:
            nodes.append(_node("spacer", height=max(leading, 1),
                               spaceBefore=_pt(_inherited(p,"space_before")),
                               spaceAfter=_pt(_inherited(p,"space_after"))))
        nodes.extend(images)
        if images:
            images[0]["props"]["spaceBefore"] = _pt(_inherited(p,"space_before"))
            images[-1]["props"]["spaceAfter"] = _pt(_inherited(p,"space_after")) + base_size*.2
        if p._p.xpath('.//w:br[@w:type="page"]'):
            nodes.append(_node("page_break"))
        return nodes

    def table(t):
        node = _node("table", data=[], colWidths=[_pt(c.width) for c in t.columns], headerRow=False,
                     borders="none", spaceBefore=0, spaceAfter=0, hAlign="left", splitInRow=True, commands=[],
                     wordIndent=-5.4, rowHeights=[])
        props = node["props"]
        commands = props["commands"]
        for cmd,val in (("LEFTPADDING",5.4),("RIGHTPADDING",5.4),("TOPPADDING",0),("BOTTOMPADDING",0)):
            commands.append([cmd,[0,0],[-1,-1],val])
        table_props = t._tbl.tblPr
        indent = table_props.find(qn("w:tblInd"))
        if indent is not None and indent.get(qn("w:type"), "dxa") == "dxa":
            props["wordIndent"] += int(indent.get(qn("w:w"), "0"))/20
        borders = table_props.find(qn("w:tblBorders"))
        if borders is None and t.style and t.style.name == "Table Grid":
            commands.append(["GRID", [0,0], [-1,-1], .5, "#000000"])
        if borders is not None:
            for border in borders:
                if border.get(qn("w:val")) in (None,"none","nil"):
                    continue
                edge = border.tag.split('}')[-1]
                cmd = {"top":"LINEABOVE", "bottom":"LINEBELOW", "left":"LINEBEFORE",
                       "right":"LINEAFTER", "insideH":"LINEBELOW", "insideV":"LINEAFTER"}.get(edge)
                if not cmd:
                    continue
                start, end = {"top":([0,0],[0,-1]), "bottom":([-1,0],[-1,-1]),
                              "left":([0,0],[-1,0]), "right":([0,-1],[-1,-1]),
                              "insideH":([0,0],[-2,-1]), "insideV":([0,0],[-1,-2])}[edge]
                col = border.get(qn("w:color"), "000000")
                commands.append([cmd,start,end,int(border.get(qn("w:sz"),"4"))/8,
                                 "#"+(col if col != "auto" else "000000")])
        margins = table_props.find(qn("w:tblCellMar"))
        if margins is not None:
            for margin in margins:
                cmd = {"left":"LEFTPADDING", "start":"LEFTPADDING", "right":"RIGHTPADDING",
                       "end":"RIGHTPADDING", "top":"TOPPADDING", "bottom":"BOTTOMPADDING"}.get(margin.tag.split('}')[-1])
                if cmd:
                    commands.append([cmd,[0,0],[-1,-1],int(margin.get(qn("w:w"),"0"))/20])
        seen, repeat = {}, []
        for ri,row in enumerate(t.rows):
            props["rowHeights"].append(_pt(row.height) if row.height is not None and int(row.height_rule or 0)==2 else None)
            cells = []
            for ci,cell in enumerate(row.cells):
                origin = seen.get(cell._tc)
                if origin is not None:
                    cells.append("")
                    # Ein zusammenhängendes Rechteck für horizontal/vertikal verbundene Zellen.
                    span = next((x for x in commands if x[0]=="SPAN" and x[1]==[origin[1],origin[0]]),None)
                    if span: span[2]=[ri,ci]
                    else: commands.append(["SPAN",[origin[1],origin[0]],[ri,ci]])
                    continue
                seen[cell._tc] = (ci,ri)
                children = blocks(cell)
                # Word zählt den Abstand nach dem letzten Zellabsatz mit.
                # ReportLab lässt ihn am Listenende sonst weg.
                if children and children[-1]["type"] == "paragraph":
                    children.append(_node("spacer", height=.01))
                node["children"].extend(children)
                cells.append({"nodes":[c["id"] for c in children]})
                tcpr = cell._tc.tcPr
                if tcpr is not None:
                    margins = tcpr.find(qn("w:tcMar"))
                    if margins is not None:
                        for margin in margins:
                            cmd = {"left":"LEFTPADDING", "start":"LEFTPADDING", "right":"RIGHTPADDING",
                                   "end":"RIGHTPADDING", "top":"TOPPADDING", "bottom":"BOTTOMPADDING"}.get(margin.tag.split('}')[-1])
                            if cmd:
                                commands.append([cmd,[ri,ci],[ri,ci],int(margin.get(qn("w:w"),"0"))/20])
                    valign = tcpr.find(qn("w:vAlign"))
                    if valign is not None:
                        commands.append(["VALIGN",[ri,ci],[ri,ci],
                                         {"center":"MIDDLE", "bottom":"BOTTOM"}.get(valign.get(qn("w:val")),"TOP")])
                    for shd in tcpr.findall(qn("w:shd")):
                        fill = shd.get(qn("w:fill"))
                        if fill and fill not in ("auto","nil"):
                            commands.append(["BACKGROUND",[ri,ci],[ri,ci],"#"+fill])
                    for edge in tcpr.findall(qn("w:tcBorders")):
                        for b in edge:
                            val=b.get(qn("w:val"))
                            if val in (None,"nil","none"): continue
                            linecmd={"top":"LINEABOVE","bottom":"LINEBELOW","left":"LINEBEFORE","right":"LINEAFTER"}.get(b.tag.split('}')[-1])
                            if linecmd:
                                col=b.get(qn("w:color"),"000000")
                                commands.append([linecmd,[ri,ci],[ri,ci],int(b.get(qn("w:sz"),"4"))/8,"#"+(col if col!="auto" else "000000")])
            props["data"].append(cells)
            if any("{{item." in c.text for c in row.cells): repeat.append(ri)
            if row._tr.xpath("./w:trPr/w:tblHeader"): props["repeatRows"]=ri+1
        if repeat:
            props["wordRepeatRows"] = repeat
            props["wordPositionTable"] = True
            props["repeatRows"] = min(repeat)
        # Listen-Befehle verwenden direkt ReportLab (Spalte, Zeile).
        for command in commands:
            command[1] = list(reversed(command[1]))
            command[2] = list(reversed(command[2]))
        return node

    def blocks(container):
        result=[]
        for obj in container.iter_inner_content():
            if isinstance(obj, Paragraph): result.extend(paragraph(obj))
            elif isinstance(obj, Table): result.append(table(obj))
        return result

    spec["story"] = blocks(doc)
    # Header/Footer als eigene, formatierte Story an ihrer Word-Position.
    for part, top in ((sec.header, _pt(sec.page_height)-_pt(sec.header_distance)),
                      (sec.footer, _pt(sec.footer_distance))):
        if not any(p.text.strip() for p in part.paragraphs) and not part.tables: continue
        children=blocks(part)
        deco=_node("word_band", x=_pt(sec.left_margin), y=top,
                   width=size[0]-_pt(sec.left_margin)-_pt(sec.right_margin), footerAnchor=part is sec.footer)
        deco["children"]=children
        spec["decorations"]["all"].append(deco)
    from integrations.reportlab_designer.vendor.document_header import upgrade_header
    return spec_pruefen(upgrade_header(spec))


def importiere_word_layout(pfad, name):
    from core.storage import save_document, data_dir
    import shutil
    key="rl_"+re.sub(r"[^a-z0-9_]+","_",str(name).casefold().strip()).strip("_")
    if key=="rl_" or len(key)>65: raise ValueError("Ungültiger Vorlagenname")
    registry=layout_registry()
    if key in registry: raise ValueError("ReportLab-Vorlage bereits vorhanden.")
    spec=docx_als_spec(pfad,name)
    target=Path(data_dir())/"reportlab_sources"/(key+".docx")
    target.parent.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(pfad,target)
    registry[key]={"titel":str(name),"spec":spec,"source":str(target),"version":VERSION}
    save_document(_path(),registry)
    return key




def docx_als_pdf(source, target, *, rec=None, company=None, recipient=None):
    from integrations.reportlab_designer.vendor.app.spec import load_spec
    from integrations.reportlab_designer.vendor.app.render import render_pdf
    spec = docx_als_spec(source)
    Path(target).write_bytes(render_pdf(load_spec(spec)))
    return str(target)


def render_pdf(path, key, company, recipient, meta, rec=None):
    from documents.fill import fuelle_docx
    from documents.layouts import word_template_path
    import tempfile
    entry=layout_registry().get(key,{})
    source=entry.get("source") or word_template_path(key)
    if not source: raise ValueError("Word-Quelle dieser ReportLab-Vorlage fehlt. Bitte erneut konvertieren.")
    from integrations.reportlab_designer.standard_layout import ist_systemquelle, kompakter_systemstil
    typ = str((rec or {}).get("typ") or "").casefold()
    if ist_systemquelle(source, key) and not typ.startswith(("kasse", "tse")) and not (rec or {}).get("kasse"):
        from integrations.reportlab_designer.beleg_context import context_fuer_beleg
        from integrations.reportlab_designer.vendor.sortware_bindings import bind_spec
        from integrations.reportlab_designer.vendor.app.spec import load_spec
        from integrations.reportlab_designer.vendor.app.render import render_pdf as render_spec

        record = {**(rec or {}), "empfaenger": recipient}
        from integrations.reportlab_designer.standard_layout import stock_meta_fuer_layout
        context = context_fuer_beleg(None, record,
                                    meta=stock_meta_fuer_layout(meta, record, key),
                                    company=company)
        from integrations.reportlab_designer.standard_layout import stock_context_fuer_layout
        context = stock_context_fuer_layout(context, record, key)
        vorlage = kompakter_systemstil(docx_als_spec(source), key)
        betreff = str(record.get('betreff') or '').strip()
        if betreff and betreff not in str(meta.get('titel') or '') and key in ('standard', 'rechnung_kompakt'):
            from html import escape
            vorlage['story'].insert(0, _node('paragraph', style='system_compact_title',
                                            text=escape(betreff), keepWithNext=True))
        spec = bind_spec(vorlage, context)
        Path(path).write_bytes(render_spec(load_spec(spec)))
        return str(path)
    with tempfile.TemporaryDirectory(prefix="sortware-rl-") as tmp:
        filled=Path(tmp)/"beleg.docx"
        fuelle_docx(source,str(filled),{**(rec or {}),"items":(rec or {}).get("items",[]),"empfaenger":recipient},
                     company,meta,footer_notes=(rec or {}).get("footer_notes",""),
                     global_footer=(rec or {}).get("global_footer",""))
        return docx_als_pdf(filled,path,rec=rec,company=company,recipient=recipient)
