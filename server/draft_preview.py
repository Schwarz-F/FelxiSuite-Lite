"""Read-only, memory-only PDF for one verified central draft snapshot.

No local design registry, file path, logo, template, issue number, or output
workflow. Docker ships only server/, so keep this renderer GUI independent.
"""
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from threading import Lock
from xml.sax.saxutils import escape
import unicodedata

MAX_PREVIEW = 4 * 1024 * 1024
MAX_TEXT = 120_000
_FONT_LOCK = Lock()
_FONTS = None


class PreviewUnavailable(ValueError):
    """The complete verified preview cannot be rendered without data loss."""


def _fonts():
    global _FONTS
    with _FONT_LOCK:
        if _FONTS is None:
            import reportlab
            from reportlab.pdfbase import pdfmetrics
            from reportlab.pdfbase.ttfonts import TTFont
            root = Path(reportlab.__file__).parent / "fonts"
            regular = TTFont("SortwareDraftPreview", str(root / "Vera.ttf"))
            bold = TTFont("SortwareDraftPreviewBold", str(root / "VeraBd.ttf"))
            pdfmetrics.registerFont(regular)
            pdfmetrics.registerFont(bold)
            _FONTS = frozenset(regular.face.charToGlyph) & frozenset(bold.face.charToGlyph)
        return _FONTS


def _money(value):
    return f"{Decimal(value):,.2f}".replace(",", " ").replace(".", ",").replace(" ", ".")


def _decimal(value):
    return format(Decimal(value), "f").replace(".", ",")


def render_draft_preview(company, data, draft_revision, company_revision, *, confirmed=None, followup=None):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, LongTable, TableStyle
    glyphs = _fonts()
    count = 0
    normal = ParagraphStyle("normal", fontName="SortwareDraftPreview", fontSize=9.5, leading=13,
                            textColor=colors.HexColor("#18212b"), splitLongWords=True)
    bold = ParagraphStyle("bold", parent=normal, fontName="SortwareDraftPreviewBold")
    small = ParagraphStyle("small", parent=normal, fontSize=8, leading=11)
    right = ParagraphStyle("right", parent=normal, alignment=TA_RIGHT)
    title = ParagraphStyle("title", parent=bold, fontSize=16, leading=21, spaceAfter=8)
    def paragraph(raw, style=normal):
        nonlocal count
        if raw is None: raw = ""
        if type(raw) is not str: raise PreviewUnavailable("Ungültiger Vorschautext")
        count += len(raw)
        if count > MAX_TEXT:
            raise PreviewUnavailable("Vorschau überschreitet das vollständige Textlimit")
        # Bidi-/Steuerzeichen und fehlende Glyphen dürfen die sichtbaren
        # autoritativen Daten nicht stillschweigend umlabeln oder verfälschen.
        if any((unicodedata.category(c).startswith("C") and c not in "\n\t\r")
               or (ord(c) not in glyphs and c not in "\n\t\r") for c in raw):
            raise PreviewUnavailable("Nicht darstellbare Zeichen in Vorschau")
        raw = raw.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
        return Paragraph(escape(raw).replace("\n", "<br/>"), style)
    if confirmed and followup:raise PreviewUnavailable("Ambiguous preview")
    nonfinancial=bool(followup and followup["kind"] not in ("Bestellbestätigung","Rechnung"))
    heading = followup["kind"]+" (Entwurf)" if followup else "Interner Auftragsstand" if confirmed else "Auftragsentwurf"
    subtitle = "Intern bestätigt - keine externe Ausgabe" if confirmed else "Nur gespeicherter, unverbindlicher Prüfstand"
    document_title = "Interner Auftragsstand - Lesevorschau" if confirmed else "Unverbindliche Auftragsentwurf-Vorschau"
    page_warning = "INTERN BESTÄTIGT - NICHT ZUR ZAHLUNG" if confirmed else "UNVERBINDLICHER ENTWURF - NICHT ZUR ZAHLUNG"
    if followup:document_title=heading+" - unverbindliche Vorschau"
    story = [paragraph(heading, title), paragraph(subtitle, bold)]
    from integrations.reportlab_designer.vendor.issuer import dokument_issuer
    story.append(paragraph("Issuer: " + dokument_issuer({"bearbeiter": data.get("issuer")}), small))
    if followup:
        from server.followup_details import normalize_details,LABELS,DATE_FIELDS
        from datetime import date
        document_details=normalize_details(followup["kind"],data.get("details",{}))
        if followup.get("parent_number"):story.append(paragraph("Interner Bezugsauftrag: "+followup["parent_number"],bold))
        for key in ("subject","document_date","customer_reference","planned_delivery_date","delivery_date","service_start","service_end","service_location","payment_due_date"):
            if key in document_details:
                value=date.fromisoformat(document_details[key]).strftime("%d.%m.%Y") if key in DATE_FIELDS else document_details[key]
                story.append(paragraph(LABELS[key]+": "+value,small))
        address_keys=("delivery_name","delivery_name2","delivery_address_extra","delivery_street","delivery_postcode","delivery_city","delivery_country")
        if any(key in document_details for key in address_keys):
            story.append(paragraph("Abweichende Lieferadresse (Entwurf)",bold))
            for key in address_keys[:4]:
                if document_details.get(key):story.append(paragraph(document_details[key]))
            locality=" ".join(document_details[key] for key in ("delivery_postcode","delivery_city") if document_details.get(key))
            if locality:story.append(paragraph(locality))
            if document_details.get("delivery_country"):story.append(paragraph(document_details["delivery_country"]))
    if confirmed:
        story.extend([paragraph("Interne Nummer: " + confirmed["number"], bold),
                      paragraph("Bestätigt (UTC): " + confirmed["confirmed_at"], small)])
    story.extend([paragraph(f"Entwurfsrevision {draft_revision} | Firmenprofilrevision {company_revision}", small),
                  Spacer(1, 5*mm), paragraph("Unternehmen", bold), paragraph(company["name"])])
    story.extend(paragraph(line) for line in company["adresse_zeilen"])
    story.extend([Spacer(1, 5*mm), paragraph("Empfänger", bold)])
    customer = data["customer_snapshot"]
    story.append(paragraph(customer["name"]))
    if customer.get("name2"): story.append(paragraph(customer["name2"]))
    address = [customer.get("strasse"), customer.get("adresszusatz"),
               " ".join(filter(None, (customer.get("plz"), customer.get("ort")))), customer.get("land")]
    story.extend(paragraph(line) for line in address if line)
    if not any(address): story.append(paragraph("Adresse nicht hinterlegt", small))
    story.extend([paragraph("Kundennummer: "+customer["kundennr"],small), Spacer(1,5*mm), paragraph("Positionen", bold)])
    labels=("Artikel","Menge") if nonfinancial else ("Artikel", "Menge", "Einzel brutto", "MwSt.", "Brutto EUR")
    rows = [[paragraph(v, bold) for v in labels]]
    for line in data["lines"]:
        product = line["product_snapshot"]
        article=(product["artikelnr"]+" | " if product.get("artikelnr") else "")+product["name"]
        details = "\n".join(filter(None,(article,product.get("beschreibung"))))
        if data.get("calculation_version")==2 and followup and followup["kind"]=="Rechnung":
            details += "\n"+" | ".join(("Basis: "+_money(line["original_gross"])+" EUR","Pos.-Rabatt: -"+_money(line["line_discount_gross"])+" EUR","Rest: "+_money(Decimal(line["original_gross"])-Decimal(line["line_discount_gross"]))+" EUR","Gesamtrabatt-Anteil: -"+_money(line["invoice_discount_gross"])+" EUR"))
        qty = _decimal(line["quantity"])+( " "+product["einheit"] if product.get("einheit") else "")
        row=[paragraph(details+("\nRabatt: -"+_money(line["discount_gross"])+" EUR" if followup and followup["kind"]=="Rechnung" and data.get("calculation_version")!=2 and Decimal(line["discount_gross"]) else "")),paragraph(qty,right)]
        if not nonfinancial:row.extend([paragraph(_decimal(product["unit_gross"]),right),
                     paragraph(_decimal(product["tax_rate"])+" %",right),paragraph(_money(line["gross"]),right)])
        rows.append(row)
    table = LongTable(rows,colWidths=[130*mm,39*mm] if nonfinancial else [75*mm,24*mm,26*mm,19*mm,25*mm],repeatRows=1,splitByRow=1,splitInRow=1)
    table.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#e9edf1")),
        ("VALIGN",(0,0),(-1,-1),"TOP"),("LEFTPADDING",(0,0),(-1,-1),5),
        ("RIGHTPADDING",(0,0),(-1,-1),5),("TOPPADDING",(0,0),(-1,-1),5),
        ("BOTTOMPADDING",(0,0),(-1,-1),5),("LINEBELOW",(0,0),(-1,-1),0.4,colors.HexColor("#c7cdd5"))]))
    story.extend([table,Spacer(1,5*mm)])
    if not nonfinancial:
        story.append(paragraph("Gespeicherte Serverberechnung",bold))
        if followup and followup["kind"]=="Rechnung":
            story.append(paragraph("Brutto vor Rabatt: "+_money(data["original_gross"])+" EUR",right))
            if data.get("calculation_version")==2:
                story.extend([paragraph("Positionsrabatte: -"+_money(data["line_discount_gross"])+" EUR",right),
                              paragraph("Brutto nach Positionsrabatten: "+_money(data["subtotal_after_line_discounts"])+" EUR",right),
                              paragraph("Gesamtrabatt "+_decimal(data["discount_percent"])+" %: -"+_money(data["invoice_discount_gross"])+" EUR",right)])
            else:story.append(paragraph("Rabatt "+_decimal(data["discount_percent"])+" %: -"+_money(data["discount_gross"])+" EUR",right))
        totals = data["totals"]
        story.extend(paragraph(label+": "+_money(totals[key])+" EUR",right) for label,key in
                     (("Netto","net"),("MwSt.","vat"),("Gesamt brutto","gross")))
        for group in totals["tax_groups"]:
            story.append(paragraph("MwSt. "+_decimal(group["tax_rate"])+" %: "+_money(group["vat"])+" EUR",small))
    if data.get("note"):
        story.extend([Spacer(1,5*mm),paragraph("Interne Auftragsnotiz" if confirmed else "Interne Entwurfsnotiz",bold),paragraph(data["note"])])
    if followup:
        if document_details.get("note"):story.extend([paragraph("Bemerkung",bold),paragraph(document_details["note"])])
        story.append(paragraph("Keine Bestätigung einer tatsächlichen Lieferung oder Leistung. Keine Ausgabe oder Zahlung.",small))
    if confirmed:
        story.extend([Spacer(1, 4*mm),
                      paragraph("Anlagen sind nicht Bestandteil dieser Lesevorschau.", small)])
    def page(canvas, doc):
        width,height = A4
        canvas.saveState()
        canvas.setTitle(document_title)
        canvas.setAuthor("Sortware")
        canvas.setFillColor(colors.HexColor("#8b2424"))
        canvas.setFont("SortwareDraftPreviewBold",12)
        canvas.drawCentredString(width/2,height-14*mm,page_warning)
        canvas.setStrokeColor(colors.HexColor("#b9b9b9"))
        canvas.line(18*mm,height-18*mm,width-18*mm,height-18*mm)
        canvas.line(18*mm,17*mm,width-18*mm,17*mm)
        canvas.setFont("SortwareDraftPreview",8)
        canvas.drawString(18*mm,12*mm,"Keine ausgestellte Rechnung, keine rechtsverbindliche Auftragserteilung.")
        canvas.drawRightString(width-18*mm,12*mm,f"Seite {doc.page}")
        canvas.restoreState()
    output = BytesIO()
    doc = SimpleDocTemplate(output,pagesize=A4,leftMargin=18*mm,rightMargin=18*mm,
                            topMargin=23*mm,bottomMargin=23*mm,title=document_title)
    try:
        doc.build(story,onFirstPage=page,onLaterPages=page)
    except Exception:
        raise PreviewUnavailable("Vollständige Vorschau konnte nicht gerendert werden") from None
    pdf = output.getvalue()
    if not pdf.startswith(b"%PDF-") or len(pdf)>MAX_PREVIEW:
        raise PreviewUnavailable("Vorschau außerhalb der PDF-Grenzen")
    return pdf
