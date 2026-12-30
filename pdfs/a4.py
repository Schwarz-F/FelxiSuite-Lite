"""DIN-A4-PDF (verwendet DESIGN-Einstellungen) + Design-Verwaltung.

Änderungen gegenüber mpos.py:
- NEU: optionaler Parameter kasse_info in build_a4_pdf – druckt Trinkgeld,
  Gegeben/Rückgeld, TSE-Hinweis und den Kartenzahlungsblock (wie auf dem
  Bon) auch auf A4-Belege aus der Kasse
- NEU: Primärkonto wird im Zahlungsblock als 'Bitte überweisen an'
  hervorgehoben (konsistent zum Bon, siehe bon/layout.py)
"""
import os
import json
from datetime import datetime

try:
    from PIL import Image
except ImportError:
    Image = None
try:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import (SimpleDocTemplate, Table, TableStyle,
                                    Paragraph, Spacer, Image as RLImage)
except ImportError:
    SimpleDocTemplate = None

from core import storage as _S
from core.berechnung import compute_tax_breakdown, primary_konto

# ---------------------------------------------------------------- Design
DEFAULT_DESIGN = {
    "accent": "#1e3d2f",       # Titel- & Tabellenkopffarbe
    "text_color": "#000000",   # Grundtextfarbe
    "font": "Helvetica",       # Helvetica / Times / Courier
    "base_size": 9,
    "title_size": 20,
    "logo_mm": 40,
    "logo_pos": "links",       # links / rechts
    "margin_mm": 20,
    "zebra": True,
    "zebra_color": "#f2f5f3",
    "show_grid": True,
    "grid_color": "#cccccc",
    "kopf_text": "",           # Einleitungstext über der Positionstabelle
    "schluss_text": "",        # Schlusstext unter den Zahlungsinfos
    "show_qr": True,           # Girocode auf A4 anzeigen
    "show_zahlung": True,      # Zahlungsblock anzeigen
    "footer_align": "links",   # links / mitte
}
FONT_MAP = {"Helvetica": ("Helvetica", "Helvetica-Bold"),
            "Times": ("Times-Roman", "Times-Bold"),
            "Courier": ("Courier", "Courier-Bold")}


def load_design():
    d = dict(DEFAULT_DESIGN)
    d.update(_S.load_document(_S.DESIGN_PATH, {}))
    return d


def save_design(d):
    _S.save_document(_S.DESIGN_PATH, d)


DESIGN = load_design()

TITLE_MAP = {"Quittung": "Quittung", "Rechnung": "Rechnung",
             "Anforderung": "Zahlungsanforderung", "Storno": "Stornorechnung"}
NUMMER_LABEL = {"Kassenbon": "Beleg-Nr.", "Quittung": "Quittungs-Nr.",
                "Rechnung": "Rechnungs-Nr.", "Anforderung": "Rechnungs-Nr.",
                "Storno": "Storno-Nr."}


# ------------------------------------------------------------ A4-Dokument
def build_a4_pdf(path, doc_subtype, company, recipient, meta, items,
                 footer_notes, title_override=None, intro_text=None,
                 payment_info=None, nummer_label=None, zahlung=None,
                 qr_path=None, kasse_info=None):
    if SimpleDocTemplate is None:
        raise RuntimeError("reportlab fehlt.")

    d = DESIGN
    fn, fb = FONT_MAP.get(d.get("font", "Helvetica"), FONT_MAP["Helvetica"])
    accent = colors.HexColor(d.get("accent", "#1e3d2f"))
    text_color = colors.HexColor(d.get("text_color", "#000000"))
    base = float(d.get("base_size", 9))
    margin = float(d.get("margin_mm", 20)) * mm

    styles = getSampleStyleSheet()
    normal = ParagraphStyle("Norm", parent=styles["Normal"], fontName=fn,
                            fontSize=base, leading=base + 3,
                            textColor=text_color)
    small = ParagraphStyle("Small", parent=normal,
                           fontSize=max(base - 1.5, 6),
                           textColor=colors.HexColor("#555555"),
                           alignment=1 if d.get("footer_align",
                                                "links") == "mitte" else 0)
    title_style = ParagraphStyle("TitleStyle", parent=styles["Heading1"],
                                 fontName=fb,
                                 fontSize=float(d.get("title_size", 20)),
                                 textColor=accent, spaceAfter=4)

    doc = SimpleDocTemplate(path, pagesize=A4, leftMargin=margin,
                            rightMargin=margin, topMargin=margin * 0.9,
                            bottomMargin=margin * 0.9)
    elements = []

    # -------- Kopf: Logo + Firmendaten
    logo_cell = Paragraph("", normal)
    logo_path = company.get("logo_path")
    logo_w = float(d.get("logo_mm", 40)) * mm
    if logo_path and Image and os.path.exists(logo_path):
        try:
            logo_cell = RLImage(logo_path, width=logo_w, height=logo_w,
                                kind="proportional")
        except Exception:
            pass

    company_lines = [f"<b>{company['name']}</b>"] \
        + company.get("adresse_zeilen", [])
    if company.get("kontakt"):
        company_lines.append(company["kontakt"])
    if company.get("ustid"):
        company_lines.append(company["ustid"])
    company_para = Paragraph("<br/>".join(company_lines), normal)

    if d.get("logo_pos", "links") == "rechts":
        header_table = Table([[company_para, logo_cell]],
                             colWidths=[110 * mm, logo_w + 5 * mm])
    else:
        header_table = Table([[logo_cell, company_para]],
                             colWidths=[logo_w + 5 * mm, 110 * mm])
    header_table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    elements.append(header_table)
    elements.append(Spacer(1, 10 * mm))

    elements.append(Paragraph(
        title_override or TITLE_MAP.get(doc_subtype, doc_subtype),
        title_style))
    elements.append(Spacer(1, 4 * mm))

    intro_parts = []
    if intro_text:
        intro_parts.append(intro_text)
    if d.get("kopf_text"):
        intro_parts.append(d["kopf_text"].replace("\n", "<br/>"))
    if intro_parts:
        elements.append(Paragraph("<br/><br/>".join(intro_parts), normal))
        elements.append(Spacer(1, 6 * mm))

    # -------- Meta + Empfänger
    label = nummer_label or "Rechnungs-Nr."
    meta_lines = [f"{label}: {meta['nummer']}", f"Datum: {meta['datum']}"]
    from integrations.reportlab_designer.vendor.issuer import dokument_issuer
    from html import escape
    meta_lines.append("Issuer: " + escape(dokument_issuer(meta)))
    if meta.get("leistungsinfo"):
        meta_lines.append(meta["leistungsinfo"])
    if meta.get("faellig"):
        meta_lines.append(f"Fällig am: {meta['faellig']}")
    if meta.get("bestellnr"):
        meta_lines.append(f"Bestellung: {meta['bestellnr']}")
    # NEU: Bon-Nr. + Zeitpunkt bei Kassenbelegen
    if kasse_info:
        if kasse_info.get("bon_nr"):
            meta_lines.append(f"Bon-Nr.: {kasse_info['bon_nr']}")
        if kasse_info.get("zeitpunkt"):
            meta_lines.append(f"Uhrzeit: {kasse_info['zeitpunkt']}")

    recipient_lines = []
    if recipient.get("name"):
        recipient_lines.append(f"<b>{recipient['name']}</b>")
    recipient_lines.extend(recipient.get("adresse_zeilen", []))
    if recipient.get("email"):
        recipient_lines.append(recipient["email"])

    info_table = Table(
        [[Paragraph("<br/>".join(recipient_lines) if recipient_lines
                    else "", normal),
          Paragraph("<br/>".join(meta_lines), normal)]],
        colWidths=[90 * mm, 65 * mm])
    info_table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    elements.append(info_table)
    elements.append(Spacer(1, 12 * mm))

    # -------- Positionen
    data = [["Pos", "Artikel / Beschreibung", "Menge", "Einzelpreis",
             "MwSt", "Gesamt"]]
    from core.dokument_rabatt import druckpositionen,belastung_text
    for idx, it in enumerate(druckpositionen(items), start=1):
        desc = it["name"]
        if it.get("beschreibung"):
            desc += (f"<br/><font size={max(base - 1, 6):g} "
                     f"color='#666666'>{it['beschreibung']}</font>")
        from core.positionen_bearbeitung import ist_textposition
        textzeile = ist_textposition(it)
        data.append(["" if textzeile else str(idx), Paragraph(desc, normal),
                     "" if textzeile else f"{it['menge']:g}",
                     "" if textzeile else f"{it['preis']:.2f} EUR",
                     "" if textzeile else f"{it['mwst']:.0f}%",
                     "" if textzeile else belastung_text(it,f"{it['menge']*it['preis']:.2f} EUR")])
    # The platypus frame reserves 6 pt padding on each side, independently
    # of page margins. Fixed 170 mm tables exceeded the actual frame width
    # at the normal A4 20 mm margins and shifted on certain renderers.
    safe_width = max(105 * mm, doc.width - 12)
    column_ratios = (10, 73, 18, 25, 15, 24)
    item_table = Table(data, colWidths=[safe_width * r / sum(column_ratios)
                                       for r in column_ratios],
                       repeatRows=1, hAlign='LEFT')
    row_colors = [colors.white,
                  colors.HexColor(d.get("zebra_color", "#f2f5f3"))] \
        if d.get("zebra", True) else [colors.white, colors.white]
    tbl_style = [
        ("BACKGROUND", (0, 0), (-1, 0), accent),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("TEXTCOLOR", (0, 1), (-1, -1), text_color),
        ("FONTNAME", (0, 0), (-1, -1), fn),
        ("FONTNAME", (0, 0), (-1, 0), fb),
        ("FONTSIZE", (0, 0), (-1, -1), base),
        ("ALIGN", (2, 0), (-1, -1), "RIGHT"),
        ("ALIGN", (0, 0), (0, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), row_colors),
    ]
    if d.get("show_grid", True):
        tbl_style.append(("GRID", (0, 0), (-1, -1), 0.4,
                          colors.HexColor(d.get("grid_color", "#cccccc"))))
    else:
        tbl_style.append(("LINEBELOW", (0, 0), (-1, 0), 0.8, accent))
    item_table.setStyle(TableStyle(tbl_style))
    elements.append(item_table)
    elements.append(Spacer(1, 6 * mm))

    # -------- Steuern + Gesamt
    breakdown = compute_tax_breakdown(items)
    gesamt = sum(b["brutto"] for b in breakdown)
    bd_data = [["MwSt-Satz", "Netto", "MwSt", "Brutto"]]
    for b in breakdown:
        bd_data.append([f"{b['rate']:.0f}%", f"{b['netto']:.2f} EUR",
                        f"{b['mwst']:.2f} EUR", f"{b['brutto']:.2f} EUR"])
    bd_data.append(["", "", "Gesamt:", f"{gesamt:.2f} EUR"])
    # NEU: Trinkgeld-Zeilen (freiwillig, nicht umsatzsteuerbar)
    if kasse_info and kasse_info.get("trinkgeld"):
        bd_data.append(["", "", "Trinkgeld:",
                        f"{kasse_info['trinkgeld']:.2f} EUR"])
        bd_data.append(["", "", "Gezahlt gesamt:",
                        f"{kasse_info.get('betrag_mit_tg', gesamt):.2f} EUR"])
    bd_table = Table(bd_data, colWidths=[30 * mm, 35 * mm, 35 * mm, 35 * mm],
                     hAlign="RIGHT")
    bd_style = [
        ("FONTNAME", (0, 0), (-1, -1), fn),
        ("FONTSIZE", (0, 0), (-1, -1), base),
        ("ALIGN", (0, 0), (-1, -1), "RIGHT"),
        ("TEXTCOLOR", (0, 0), (-1, -1), text_color),
        ("LINEABOVE", (0, len(breakdown) + 1), (-1, len(breakdown) + 1),
         0.8, text_color),
        ("FONTNAME", (0, len(breakdown) + 1), (-1, -1), fb),
    ]
    if d.get("show_grid", True):
        bd_style.append(("GRID", (0, 0), (-1, len(breakdown)), 0.3,
                         colors.HexColor(d.get("grid_color", "#cccccc"))))
    bd_table.setStyle(TableStyle(bd_style))
    elements.append(bd_table)
    elements.append(Spacer(1, 8 * mm))

    if payment_info:
        elements.append(Paragraph("<br/>".join([
            f"Rechnungsbetrag: {payment_info['rechnungsbetrag']:.2f} EUR",
            f"Bereits gezahlt: {payment_info['bezahlt']:.2f} EUR",
            f"<b>Noch offen: {payment_info['offen']:.2f} EUR</b>"]), normal))
        elements.append(Spacer(1, 6 * mm))

    # -------- Zahlungsblock (mit hervorgehobenem Primärkonto)
    if d.get("show_zahlung", True) and zahlung and zahlung.get("methoden"):
        methoden = [zahlung.get("andere_text")
                    if m == "Andere" and zahlung.get("andere_text") else m
                    for m in zahlung["methoden"]]
        z_lines = [f"<b>Zahlungsmethoden:</b> {', '.join(methoden)}"]
        if "Überweisung" in zahlung["methoden"]:
            prim = primary_konto(zahlung)
            if prim and prim.get("iban"):
                # NEU: Primärkonto deutlich hervorheben
                bic = f", BIC: {prim['bic']}" if prim.get("bic") else ""
                z_lines.append(
                    f"<b>Bitte überweisen an:</b> "
                    f"{prim.get('bezeichnung', 'Konto')} – "
                    f"<b>IBAN {prim.get('iban', '')}</b>{bic}")
            for k in zahlung.get("konten", []):
                if prim and k.get("iban") == prim.get("iban"):
                    continue
                bic = f", BIC: {k['bic']}" if k.get("bic") else ""
                z_lines.append(f"weiteres Konto – "
                               f"{k.get('bezeichnung', 'Konto')}: "
                               f"IBAN {k.get('iban', '')}{bic}")
        z_para = Paragraph("<br/>".join(z_lines), normal)
        if (qr_path and os.path.exists(qr_path)
                and (d.get("show_qr", True) or zahlung.get("girocode_anzeigen"))):
            qr_img = RLImage(qr_path, width=32 * mm, height=32 * mm)
            qr_table = Table([[qr_img],
                              [Paragraph("Girocode – mit Banking-App scannen",
                                         small)]], colWidths=[40 * mm])
            z_table = Table([[z_para, qr_table]],
                            colWidths=[115 * mm, 45 * mm])
            z_table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1),
                                          "TOP")]))
            elements.append(z_table)
        else:
            elements.append(z_para)
        elements.append(Spacer(1, 6 * mm))

    # -------- NEU: Kassen-/Kartenblock (analog zum Bon)
    if kasse_info:
        k_lines = []
        if kasse_info.get("gegeben") is not None:
            k_lines.append(f"Gegeben: {kasse_info['gegeben']:.2f} EUR – "
                           f"Rückgeld: "
                           f"{kasse_info.get('rueckgeld', 0):.2f} EUR")
        kd = kasse_info.get("kartendaten")
        if kd:
            k_lines.append("<b>Kartenzahlung (Kundenbeleg):</b>")
            k_lines.append(f"{kd.get('kartenart', '')} "
                           f"({kd.get('verfahren', '')}), "
                           f"Nr. {kd.get('pan_maskiert', '')}")
            k_lines.append(f"Genehmigungs-Nr. {kd.get('genehmigung', '')} – "
                           f"Terminal-ID {kd.get('terminal_id', '')} – "
                           f"Trace-Nr. {kd.get('trace_nr', '')}")
            k_lines.append(f"AS-Zeit {kd.get('as_zeit', '')} – "
                           f"Betrag EUR {kd.get('betrag', 0):.2f} – "
                           f"Zahlung erfolgt")
        tse = kasse_info.get("tse") or {}
        if tse:
            k_lines.append(
                f"TSE {tse.get('tse_seriennummer', '')} – "
                f"Sig-Nr. {tse.get('signatur_zaehler', '')} – "
                f"Signatur {str(tse.get('signatur', ''))[:20]}..."
                + (" (SIMULIERT – kein gültiger Beleg i.S.d. KassenSichV)"
                   if tse.get("simuliert") else ""))
        if k_lines:
            elements.append(Paragraph("<br/>".join(k_lines), small))
            elements.append(Spacer(1, 4 * mm))

    if d.get("schluss_text"):
        elements.append(Paragraph(d["schluss_text"].replace("\n", "<br/>"),
                                  normal))
        elements.append(Spacer(1, 4 * mm))

    if footer_notes:
        elements.append(Paragraph(footer_notes.replace("\n", "<br/>"),
                                  small))

    doc.build(elements)


# ------------------------------------------------------ Text-Vorschau A4
def build_preview_text_a4(doc_subtype, company, recipient, meta, items,
                          footer_notes, title_override=None, zahlung=None,
                          kasse_info=None):
    from bon.layout import zahlung_text_lines
    lines = [title_override or TITLE_MAP.get(doc_subtype, doc_subtype),
             "=" * 40]
    lines.append(company["name"])
    lines.extend(company.get("adresse_zeilen", []))
    lines.append("")
    label = NUMMER_LABEL.get(doc_subtype, "Rechnungs-Nr.")
    lines.append(f"{label}: {meta['nummer']}   Datum: {meta['datum']}")
    if meta.get("leistungsinfo"):
        lines.append(meta["leistungsinfo"])
    if meta.get("faellig"):
        lines.append(f"Fällig am: {meta['faellig']}")
    if recipient.get("name"):
        lines.extend(["", f"Empfänger: {recipient['name']}"])
        lines.extend(recipient.get("adresse_zeilen", []))
        if recipient.get("email"):
            lines.append(recipient["email"])
    if DESIGN.get("kopf_text"):
        lines.extend(["", DESIGN["kopf_text"]])
    lines.append("-" * 40)
    from core.dokument_rabatt import druckpositionen
    for idx, it in enumerate(druckpositionen(items), start=1):
        lines.append(f"{idx}. {it['name']} ({it['mwst']:.0f}% MwSt)")
        if it.get("beschreibung"):
            lines.append(f"   {it['beschreibung']}")
        lines.append(f"   {it['menge']:g} x {it['preis']:.2f} EUR = "
                     f"{it['gesamt'] if it.get('_rabatt_gebunden') else it['menge'] * it['preis']:.2f} EUR")
    lines.append("-" * 40)
    breakdown = compute_tax_breakdown(items)
    for b in breakdown:
        lines.append(f"MwSt {b['rate']:.0f}%: Netto {b['netto']:.2f} + "
                     f"{b['mwst']:.2f} = {b['brutto']:.2f} EUR")
    lines.append(f"GESAMT: {sum(b['brutto'] for b in breakdown):.2f} EUR")
    if kasse_info and kasse_info.get("trinkgeld"):
        lines.append(f"Trinkgeld: {kasse_info['trinkgeld']:.2f} EUR")
        lines.append(f"Gezahlt gesamt: "
                     f"{kasse_info.get('betrag_mit_tg', 0):.2f} EUR")
    z_lines = zahlung_text_lines(zahlung)
    if z_lines:
        lines.append("-" * 40)
        lines.extend(z_lines)
    if DESIGN.get("schluss_text"):
        lines.extend(["", DESIGN["schluss_text"]])
    if footer_notes:
        lines.extend(["", footer_notes])
    return "\n".join(lines)