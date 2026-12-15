"""Tabellarische Listen-PDFs (Lagerliste, Kundenliste, Übersichten)."""
from datetime import datetime

try:
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.units import mm
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import (SimpleDocTemplate, Table, TableStyle,
                                    Paragraph, Spacer)
except ImportError:
    SimpleDocTemplate = None

from documents.settings import DESIGN


def build_list_pdf(path, title, header, rows, land=True):
    if SimpleDocTemplate is None:
        raise RuntimeError("reportlab fehlt.")
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "T", parent=styles["Heading1"], fontSize=16,
        textColor=colors.HexColor(DESIGN.get("accent", "#1e3d2f")))
    doc = SimpleDocTemplate(path, pagesize=landscape(A4) if land else A4,
                            leftMargin=14 * mm, rightMargin=14 * mm,
                            topMargin=14 * mm, bottomMargin=14 * mm)
    el = [Paragraph(title, title_style),
          Paragraph(datetime.now().strftime("Stand: %d.%m.%Y %H:%M"),
                    styles["Normal"]),
          Spacer(1, 5 * mm)]
    t = Table([header] + rows, repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0),
         colors.HexColor(DESIGN.get("accent", "#1e3d2f"))),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#bbbbbb")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1),
         [colors.white, colors.HexColor("#f2f5f3")]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    el.append(t)
    doc.build(el)