"""In-memory native report export. No file paths, network or local storage."""
from decimal import Decimal
from io import BytesIO,StringIO
from html import escape
import csv
from core.inventory_custom_reports import NUMERIC,number

FORMATS={"csv":("CSV","CSV (*.csv)"),"xlsx":("Excel","Excel (*.xlsx)"),"pdf":("PDF","PDF (*.pdf)")}

def _heading(d):
    return "Gespeicherte Journalmengen | UTC | keine historische Bewertung" if d["quelle"]=="bewegungen" else "Aktueller erfasster Bestand | aktuelle Stammdatenpreise"

def csv_bytes(d,rows,sums,fields):
    stream=StringIO(newline="");writer=csv.writer(stream,delimiter=";")
    cols=d["spalten"];writer.writerow([fields[k] for k in cols])
    for row in rows:
        writer.writerow(["" if row[k] is None else ("'"+row[k] if k not in NUMERIC and row[k].lstrip().startswith(("=","+","-","@")) else row[k]) for k in cols])
    return stream.getvalue().encode("utf-8-sig")

def xlsx_bytes(d,rows,sums,fields):
    from openpyxl import Workbook
    from openpyxl.styles import Font,PatternFill,Alignment
    from openpyxl.utils import get_column_letter
    wb=Workbook();ws=wb.active;ws.title="Report";cols=d["spalten"]
    def text(cell,value):
        cell.value=value;cell.data_type="s"
    def write(cell,k,value):
        if value is None:return
        if k not in NUMERIC:text(cell,value);return
        n=number(value,signed=k=="menge")
        # Excel's 15-digit numerical precision must not silently alter exact source values.
        if len(n.normalize().as_tuple().digits)<=15 and Decimal(str(float(n)))==n:
            scale=max(0,-n.as_tuple().exponent)
            cell.value=n;cell.number_format="0.00" if k in ("lagerwert","verkaufswert") else "0"+("."+"0"*scale if scale else "")
        else:text(cell,value)
    for i,k in enumerate(cols,1):
        cell=ws.cell(1,i);text(cell,fields[k]);cell.font=Font(color="FFFFFF",bold=True);cell.fill=PatternFill("solid",fgColor="24455D")
        ws.column_dimensions[get_column_letter(i)].width=22 if k in NUMERIC else 32
    ws.freeze_panes="A2"
    for r,row in enumerate(rows,2):
        for i,k in enumerate(cols,1):write(ws.cell(r,i),k,row[k])
    ws.auto_filter.ref=f"A1:{get_column_letter(len(cols))}{max(1,len(rows)+1)}"
    note=wb.create_sheet("Hinweise")
    text(note.cell(1,1),"Report");text(note.cell(1,2),d["name"])
    text(note.cell(2,1),"Datenbasis");text(note.cell(2,2),_heading(d))
    text(note.cell(3,1),"Zeitraum");text(note.cell(3,2),d["zeitraum"])
    text(note.cell(4,1),"Leere Zellen");text(note.cell(4,2),"Nicht erfasst; nicht als Nullwert interpretieren.")
    text(note.cell(5,1),"Exakte Zahlen");text(note.cell(5,2),"Werte jenseits der Excel-Praezision bleiben als exakter Text erhalten.")
    for r,(k,v) in enumerate(sums.items(),7):
        text(note.cell(r,1),"Summe "+fields[k])
        if v is None:text(note.cell(r,2),"Nicht vollstaendig")
        else:write(note.cell(r,2),k,v)
    note.column_dimensions["A"].width=32;note.column_dimensions["B"].width=85
    note["B2"].alignment=Alignment(wrap_text=True)
    stream=BytesIO();wb.save(stream);return stream.getvalue()

def pdf_bytes(d,rows,sums,fields):
    import reportlab
    from pathlib import Path
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A3,A4,landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import SimpleDocTemplate,LongTable,TableStyle,Paragraph,Spacer
    # Use the redistributable font supplied with ReportLab, independent of OS.
    directory=Path(reportlab.__file__).resolve().parent/"fonts"
    for name,file in (("SortwareReportVera","Vera.ttf"),("SortwareReportVeraBold","VeraBd.ttf")):
        if name not in pdfmetrics.getRegisteredFontNames():pdfmetrics.registerFont(TTFont(name,str(directory/file)))
    font="SortwareReportVera";bold="SortwareReportVeraBold"
    style=ParagraphStyle("report",fontName=font,fontSize=8,leading=10,splitLongWords=True)
    header=ParagraphStyle("header",parent=style,fontName=bold,textColor=colors.white)
    title=ParagraphStyle("title",parent=style,fontName=bold,fontSize=14,leading=18)
    def paragraph(value,kind=style):
        value="" if value is None else str(value)
        # Missing glyphs or unusual control characters must not silently alter documents.
        glyphs=pdfmetrics.getFont(kind.fontName).face.charWidths
        if any(c not in "\n\r\t" and (ord(c)<32 or ord(c) not in glyphs) for c in value):raise ValueError("Text kann mit der mitgelieferten PDF-Schrift nicht vollstaendig dargestellt werden.")
        value=value.replace("\r\n","\n").replace("\r","\n").replace("\t","    ")
        return Paragraph(escape(value).replace("\n","<br/>"),kind)
    cols=d["spalten"];size=landscape(A3 if len(cols)>7 else A4)
    stream=BytesIO();doc=SimpleDocTemplate(stream,pagesize=size,leftMargin=12*mm,rightMargin=12*mm,topMargin=12*mm,bottomMargin=12*mm,title="Sortware Report")
    weights=[1.0 if k in NUMERIC else 1.65 if k in ("beschreibung","name","artikel","zeit") else 1.2 for k in cols]
    widths=[doc.width*w/sum(weights) for w in weights]
    cells=[[paragraph(fields[k],header) for k in cols]]
    for row in rows:cells.append([paragraph("Nicht erfasst" if row[k] is None else row[k]) for k in cols])
    table=LongTable(cells,colWidths=widths,repeatRows=1,splitByRow=1,splitInRow=1)
    table.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#24455D")),("VALIGN",(0,0),(-1,-1),"TOP"),
        ("LINEBELOW",(0,0),(-1,0),0.7,colors.HexColor("#24455D")),("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,colors.HexColor("#F3F6F8")]),
        ("LINEBELOW",(0,1),(-1,-1),0.2,colors.HexColor("#D1D8DE")),("LEFTPADDING",(0,0),(-1,-1),4),("RIGHTPADDING",(0,0),(-1,-1),4)]))
    story=[paragraph(d["name"],title),paragraph(_heading(d)+" | "+d["zeitraum"]+" | "+str(len(rows))+" Zeilen"),Spacer(1,4*mm),table]
    if sums:
        story.extend([Spacer(1,4*mm),paragraph("Summen",title)])
        for k,v in sums.items():story.append(paragraph(fields[k]+": "+("Nicht vollstaendig" if v is None else v)))
    def page(canvas,document):
        canvas.setFont(font,8);canvas.drawRightString(size[0]-12*mm,6*mm,"Seite "+str(document.page))
    doc.build(story,onFirstPage=page,onLaterPages=page)
    return stream.getvalue()

def export_bytes(fmt,d,rows,sums,fields):
    method={"csv":csv_bytes,"xlsx":xlsx_bytes,"pdf":pdf_bytes}[fmt]
    data=method(d,rows,sums,fields)
    if not data or len(data)>32*1024*1024:raise ValueError("Export zu gross oder leer.")
    return data
