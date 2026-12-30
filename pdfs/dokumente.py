"""Echte PDF-Layouts für Lieferschein, Gutschein und Bestellübersicht.
Behebt: bisher wurden für diese Typen normale Rechnungs-PDFs erzeugt.
NEU: Versand-/Trackingdaten auf Lieferscheinen, Quittung/Spendenquittung."""
import os
from datetime import datetime

try:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import (SimpleDocTemplate, Table, TableStyle,
                                    Paragraph, Spacer, Image as RLImage)
except ImportError:
    SimpleDocTemplate = None

from pdfs.a4 import DESIGN, FONT_MAP
from integrations.reportlab_designer.vendor.issuer import dokument_issuer
from html import escape


def _basis(path, company):
    styles = getSampleStyleSheet()
    fn, fb = FONT_MAP.get(DESIGN.get("font", "Helvetica"),
                          FONT_MAP["Helvetica"])
    accent = colors.HexColor(DESIGN.get("accent", "#1e3d2f"))
    normal = ParagraphStyle("N", parent=styles["Normal"], fontName=fn,
                            fontSize=float(DESIGN.get("base_size", 9)),
                            leading=float(DESIGN.get("base_size", 9)) + 3)
    title = ParagraphStyle("T", parent=styles["Heading1"], fontName=fb,
                           fontSize=float(DESIGN.get("title_size", 20)),
                           textColor=accent, spaceAfter=4)
    margin = float(DESIGN.get("margin_mm", 20)) * mm
    doc = SimpleDocTemplate(path, pagesize=A4, leftMargin=margin,
                            rightMargin=margin, topMargin=margin * 0.9,
                            bottomMargin=margin * 0.9)
    kopf = [f"<b>{company.get('name', '')}</b>"] \
        + company.get("adresse_zeilen", [])
    if company.get("kontakt"):
        kopf.append(company["kontakt"])
    el = []
    logo = company.get("logo_path")
    logo_cell = Paragraph("<br/>".join(kopf), normal)
    if logo and os.path.exists(logo):
        try:
            w = float(DESIGN.get("logo_mm", 40)) * mm
            img = RLImage(logo, width=w, height=w, kind="proportional")
            t = Table([[img, logo_cell]], colWidths=[w + 5 * mm, 110 * mm])
            t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
            el.append(t)
        except Exception:
            el.append(logo_cell)
    else:
        el.append(logo_cell)
    el.append(Spacer(1, 8 * mm))
    return doc, el, normal, title, accent, fn, fb


def _empfaenger_meta(el, normal, recipient, meta_lines):
    r_lines = []
    if recipient.get("name"):
        r_lines.append(f"<b>{recipient['name']}</b>")
        if recipient.get("kundennr"):
            r_lines.append(f"Kundennr: {recipient['kundennr']}")
    r_lines.extend(recipient.get("adresse_zeilen", []))
    t = Table([[Paragraph("<br/>".join(r_lines), normal),
                Paragraph("<br/>".join(meta_lines), normal)]],
              colWidths=[90 * mm, 65 * mm])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    el.append(t)
    el.append(Spacer(1, 8 * mm))


def build_lieferschein_pdf(path, company, recipient, meta, items,
                           footer_notes=""):
    """Lieferschein: Positionen OHNE Preise, mit Empfangsbestätigung.
    NEU: Versanddienstleister, Tracking-Nr. und Versanddatum im Kopf."""
    if SimpleDocTemplate is None:
        raise RuntimeError("reportlab fehlt.")
    doc, el, normal, title, accent, fn, fb = _basis(path, company)
    el.append(Paragraph("Lieferschein", title))
    el.append(Spacer(1, 4 * mm))
    meta_lines = [f"Lieferschein-Nr.: {meta['nummer']}",
                  f"Datum: {meta['datum']}"]
    if meta.get("bestellnr"):
        meta_lines.append(f"Bestellung: {meta['bestellnr']}")
    # NEU: Versand-/Trackingdaten (aus rec["lieferung"] via pdf_service)
    lief = meta.get("lieferung") or {}
    if lief.get("dienstleister"):
        meta_lines.append(f"Versand: {lief['dienstleister']}")
    if lief.get("tracking_nr"):
        meta_lines.append(f"Tracking: {lief['tracking_nr']}")
    if lief.get("versanddatum"):
        meta_lines.append(f"Versanddatum: {lief['versanddatum']}")
    _empfaenger_meta(el, normal, recipient, meta_lines + ["Issuer: " + escape(dokument_issuer(meta))])
    data = [["Pos", "Artikel", "Artikelnr", "Menge"]]
    for i, it in enumerate(items, 1):
        if it.get("preis", 0) < 0:          # Rabatte gehören nicht hierher
            continue
        name = it["name"]
        if it.get("beschreibung"):
            name += f" – {it['beschreibung']}"
        data.append([str(i), Paragraph(name, normal),
                     it.get("artikelnr", "") or "-", f"{it['menge']:g}"])
    t = Table(data, colWidths=[12 * mm, 95 * mm, 28 * mm, 20 * mm],
              repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), accent),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, -1), fn),
        ("FONTNAME", (0, 0), (-1, 0), fb),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cccccc")),
        ("ALIGN", (3, 0), (3, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    el.append(t)
    el.append(Spacer(1, 14 * mm))
    el.append(Paragraph("Die Ware wurde vollständig und unbeschädigt "
                        "erhalten:", normal))
    el.append(Spacer(1, 14 * mm))
    sig = Table([["_________________________", "",
                  "_________________________"],
                 ["Ort, Datum", "", "Unterschrift Empfänger"]],
                colWidths=[60 * mm, 20 * mm, 60 * mm])
    sig.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 8),
                             ("FONTNAME", (0, 0), (-1, -1), fn)]))
    el.append(sig)
    if footer_notes:
        el.append(Spacer(1, 8 * mm))
        el.append(Paragraph(footer_notes.replace("\n", "<br/>"), normal))
    doc.build(el)


def build_gutschein_pdf(path, company, recipient, meta, items,
                        footer_notes=""):
    """Gutschein: Wertdarstellung, Gutschein-Code, Gültigkeit."""
    if SimpleDocTemplate is None:
        raise RuntimeError("reportlab fehlt.")
    doc, el, normal, title, accent, fn, fb = _basis(path, company)
    wert = sum(i["menge"] * i["preis"] for i in items)
    el.append(Paragraph("GUTSCHEIN", title))
    el.append(Spacer(1, 6 * mm))
    big = ParagraphStyle("Big", parent=normal, fontName=fb, fontSize=34,
                         leading=40, alignment=1, textColor=accent)
    mitte = ParagraphStyle("M", parent=normal, alignment=1)
    rahmen_inhalt = [
        [Paragraph(f"{wert:.2f} EUR", big)],
        [Paragraph(f"Gutschein-Nr.: <b>{meta['nummer']}</b>", mitte)],
        [Paragraph(f"Ausgestellt am {meta['datum']}"
                   + (f" für {recipient['name']}"
                      if recipient.get("name") else ""), mitte)],
        [Paragraph("Issuer: " + escape(dokument_issuer(meta)), mitte)],
        [Paragraph("Einlösbar bei "
                   f"{company.get('name', '')}. Keine Barauszahlung. "
                   "Gültig 3 Jahre ab Ausstellungsdatum "
                   "(§ 195 BGB).", mitte)],
    ]
    box = Table(rahmen_inhalt, colWidths=[150 * mm])
    box.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 2, accent),
        ("INNERPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
    el.append(box)
    if items and any(i.get("beschreibung") for i in items):
        el.append(Spacer(1, 6 * mm))
        el.append(Paragraph("Leistung: " + "; ".join(
            f"{i['name']} {i.get('beschreibung', '')}".strip()
            for i in items), normal))
    if footer_notes:
        el.append(Spacer(1, 8 * mm))
        el.append(Paragraph(footer_notes.replace("\n", "<br/>"), normal))
    doc.build(el)


def build_quittung_pdf(path, company, recipient, meta, items,
                       footer_notes="", spendenquittung=False):
    """NEU – Quittung bzw. Spendenquittung (Zuwendungsbestätigung).
    Quittungen sind auch OHNE Bestellbezug ausstellbar."""
    if SimpleDocTemplate is None:
        raise RuntimeError("reportlab fehlt.")
    doc, el, normal, title, accent, fn, fb = _basis(path, company)
    titel = "Spendenbescheinigung" if spendenquittung else "Quittung"
    el.append(Paragraph(titel, title))
    el.append(Spacer(1, 4 * mm))
    meta_lines = [f"Quittungs-Nr.: {meta['nummer']}",
                  f"Datum: {meta['datum']}"]
    if meta.get("bestellnr"):
        meta_lines.append(f"Bestellung: {meta['bestellnr']}")
    _empfaenger_meta(el, normal, recipient, meta_lines + ["Issuer: " + escape(dokument_issuer(meta))])
    if spendenquittung:
        el.append(Paragraph(
            "Bestätigung über Geldzuwendungen/Sachzuwendungen im Sinne des "
            "§ 10b des Einkommensteuergesetzes an eine der in § 5 Abs. 1 "
            "Nr. 9 KStG bezeichneten Körperschaften, Personenvereinigungen "
            "oder Vermögensmassen.", normal))
        el.append(Spacer(1, 4 * mm))
    data = [["Pos", "Bezeichnung", "Menge", "Einzelbetrag", "Betrag"]]
    for i, it in enumerate(items, 1):
        name = it["name"]
        if it.get("beschreibung"):
            name += f" – {it['beschreibung']}"
        data.append([str(i), Paragraph(name, normal), f"{it['menge']:g}",
                     f"{it['preis']:.2f} EUR",
                     f"{it['menge'] * it['preis']:.2f} EUR"])
    gesamt = sum(i["menge"] * i["preis"] for i in items)
    data.append(["", "", "", "Gesamtbetrag:", f"{gesamt:.2f} EUR"])
    t = Table(data, colWidths=[12 * mm, 73 * mm, 16 * mm, 27 * mm, 27 * mm],
              repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), accent),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, -1), fn),
        ("FONTNAME", (-2, -1), (-1, -1), fb),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("GRID", (0, 0), (-1, -2), 0.4, colors.HexColor("#cccccc")),
        ("ALIGN", (2, 0), (-1, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    el.append(t)
    el.append(Spacer(1, 8 * mm))
    if spendenquittung:
        el.append(Paragraph(
            "Es wird bestätigt, dass die Zuwendung nur zur Förderung "
            "begünstigter Zwecke verwendet wird. Es handelt sich nicht um "
            "den Verzicht auf Erstattung von Aufwendungen.", normal))
    else:
        el.append(Paragraph(
            f"Betrag dankend erhalten: <b>{gesamt:.2f} EUR</b>", normal))
    el.append(Spacer(1, 14 * mm))
    sig = Table([["_________________________", "",
                  "_________________________"],
                 ["Ort, Datum", "", "Unterschrift Aussteller"]],
                colWidths=[60 * mm, 20 * mm, 60 * mm])
    sig.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 8),
                             ("FONTNAME", (0, 0), (-1, -1), fn)]))
    el.append(sig)
    if footer_notes:
        el.append(Spacer(1, 8 * mm))
        el.append(Paragraph(footer_notes.replace("\n", "<br/>"), normal))
    doc.build(el)


def build_bestellung_pdf(path, company, recipient, meta, dokumente,
                         items, footer_notes=""):
    """Bestellübersicht: Kopf + Positionsliste + Tabelle aller Dokumente."""
    if SimpleDocTemplate is None:
        raise RuntimeError("reportlab fehlt.")
    doc, el, normal, title, accent, fn, fb = _basis(path, company)
    el.append(Paragraph("Bestellungsübersicht", title))
    el.append(Spacer(1, 4 * mm))
    meta_lines = [f"Bestell-Nr.: {meta['nummer']}",
                  f"Datum: {meta['datum']}"]
    _empfaenger_meta(el, normal, recipient, meta_lines + ["Issuer: " + escape(dokument_issuer(meta))])
    if items:
        data = [["Pos", "Artikel", "Menge", "Einzelpreis", "Gesamt"]]
        for i, it in enumerate(items, 1):
            data.append([str(i), Paragraph(it["name"], normal),
                         f"{it['menge']:g}", f"{it['preis']:.2f} EUR",
                         f"{it['menge'] * it['preis']:.2f} EUR"])
        gesamt = sum(i["menge"] * i["preis"] for i in items)
        data.append(["", "", "", "Gesamt:", f"{gesamt:.2f} EUR"])
        t = Table(data, colWidths=[12 * mm, 78 * mm, 18 * mm, 28 * mm,
                                   28 * mm], repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), accent),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, -1), fn),
            ("FONTNAME", (-2, -1), (-1, -1), fb),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("GRID", (0, 0), (-1, -2), 0.4, colors.HexColor("#cccccc")),
            ("ALIGN", (2, 0), (-1, -1), "RIGHT")]))
        el.append(t)
        el.append(Spacer(1, 8 * mm))
    el.append(Paragraph("<b>Dokumente zu dieser Bestellung:</b>", normal))
    el.append(Spacer(1, 2 * mm))
    ddata = [["Nummer", "Typ", "Datum", "Betrag", "Status"]]
    for d in dokumente:
        ddata.append([d.get("rechnungsnummer", ""), d.get("typ", ""),
                      d.get("datum", ""),
                      f"{d.get('gesamtbetrag', 0):.2f} EUR",
                      d.get("status", "")])
    dt = Table(ddata, colWidths=[45 * mm, 30 * mm, 25 * mm, 30 * mm,
                                 30 * mm], repeatRows=1)
    dt.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), accent),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, -1), fn),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cccccc"))]))
    el.append(dt)
    if footer_notes:
        el.append(Spacer(1, 8 * mm))
        el.append(Paragraph(footer_notes.replace("\n", "<br/>"), normal))
    doc.build(el)


def build_abbruch_pdf(path, company, recipient, meta, verlauf, grund,
                      alle_belege=None):
    """Abbruchbericht: Grund + Dokumentliste + kompletter Verlauf.
    Mehrseitig (repeatRows sorgt für Kopfzeilen auf Folgeseiten)."""
    if SimpleDocTemplate is None:
        raise RuntimeError("reportlab fehlt.")
    doc, el, normal, title, accent, fn, fb = _basis(path, company)
    el.append(Paragraph("Bestellung abgebrochen", title))
    el.append(Spacer(1, 4 * mm))
    _empfaenger_meta(el, normal, recipient,
                     [f"Bestellung: {meta.get('bestellnr', '')}",
                      f"Abbruch am: {meta['datum']}",
                      f"Grund: {grund or '-'}", "Issuer: " + escape(dokument_issuer(meta))])
    nr = meta.get("bestellnr", "")
    docs = [r for r in (alle_belege or [])
            if r.get("bestellnr") == nr
            and r.get("typ") not in ("Bestellung", "Abbruch")]
    if docs:
        el.append(Paragraph("<b>Dokumente dieser Bestellung:</b>", normal))
        el.append(Spacer(1, 2 * mm))
        ddata = [["Nummer", "Typ", "Datum", "Betrag", "Status"]]
        for d in docs:
            ddata.append([d.get("rechnungsnummer", ""), d.get("typ", ""),
                          d.get("datum", ""),
                          f"{d.get('gesamtbetrag', 0):.2f} EUR",
                          d.get("status", "")])
        dt = Table(ddata, colWidths=[48 * mm, 28 * mm, 24 * mm,
                                     30 * mm, 30 * mm], repeatRows=1)
        dt.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), accent),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("GRID", (0, 0), (-1, -1), 0.4,
             colors.HexColor("#cccccc"))]))
        el.append(dt)
        el.append(Spacer(1, 6 * mm))
    el.append(Paragraph("<b>Verlauf der Bestellung:</b>", normal))
    el.append(Spacer(1, 2 * mm))
    vdata = [["Zeitpunkt", "Vorgang"]]
    for v in (verlauf or [{"zeit": "-", "text": "(kein Verlauf "
                                               "aufgezeichnet)"}]):
        vdata.append([v.get("zeit", ""),
                      Paragraph(v.get("text", ""), normal)])
    t = Table(vdata, colWidths=[38 * mm, 122 * mm], repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), accent),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cccccc")),
        ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    el.append(t)
    doc.build(el)
def build_brief_pdf(path, company, recipient, meta, items, titel,
                    intro_text="", footer_notes="", preise=True,
                    unterschrift=False, umschlag='din-lang', brief_form='B'):
    """Generische Vorlage 'brief': Titel + Anschreiben + Positionsliste
    (wahlweise ohne Preise) + optionale Unterschriftszeile.
    Wird für Bestellbestätigungen und selbst angelegte Typen genutzt."""
    if SimpleDocTemplate is None:
        raise RuntimeError("reportlab fehlt.")
    from html import escape as xml_escape
    from documents.din_brief import zeichne_anschrift_pdf, adresszeilen, pruefe_adresse, geometrie
    d = DESIGN
    fn, fb = FONT_MAP.get(d.get('font', 'Helvetica'), FONT_MAP['Helvetica'])
    accent = colors.HexColor(d.get('accent', '#1e3d2f'))
    styles = getSampleStyleSheet()
    normal = ParagraphStyle('BriefDIN-Normal', parent=styles['Normal'],
                            fontName=fn, fontSize=10, leading=14)
    title = ParagraphStyle('BriefDIN-Titel', parent=styles['Heading1'],
                           fontName=fb, fontSize=17, leading=21,
                           textColor=accent, spaceAfter=4*mm)
    fenster = umschlag != 'ohne-fenster'
    g = geometrie(brief_form, umschlag=umschlag)
    doc = SimpleDocTemplate(path, pagesize=A4, leftMargin=25*mm,
                            rightMargin=20*mm,
                            topMargin=(g.body_top_mm if fenster else 55)*mm,
                            bottomMargin=20*mm)
    el = []
    if not fenster:
        pruefe_adresse(adresszeilen(recipient))
        el.append(Paragraph('<br/>'.join(xml_escape(x) for x in adresszeilen(recipient)), normal))
        el.append(Spacer(1, 7*mm))
    el.append(Paragraph(xml_escape(str(meta.get('betreff') or titel or 'Brief')), title))
    el.append(Paragraph("Issuer: " + xml_escape(dokument_issuer(meta)), normal))
    meta_lines = [f"Nummer: {meta.get('nummer','')}", f"Datum: {meta.get('datum','')}"]
    if meta.get('bestellnr'):
        meta_lines.append(f"Auftrag: {meta['bestellnr']}")
    def brief_kopf(canvas, document):
        canvas.saveState()
        # Document header never enters the 85x45-mm postal field.
        canvas.setFont('Helvetica', 8)
        canvas.drawRightString((210-20)*mm, (297-12)*mm,
                               str(company.get('name') or '')[:100])
        if fenster:
            zeichne_anschrift_pdf(canvas, recipient, company, form=brief_form, umschlag=umschlag)
            for j, line in enumerate(meta_lines[:4]):
                canvas.drawString(113*mm, (297-g.address_top_mm-3.5-j*5)*mm, line)
        canvas.restoreState()
    if intro_text:
        anrede = "Sehr geehrte Damen und Herren,"
        el.append(Paragraph(anrede + "<br/>" + intro_text, normal))
        el.append(Spacer(1, 5 * mm))
    if items:
        if preise:
            data = [["Pos", "Bezeichnung", "Menge", "Einzelpreis",
                     "Gesamt"]]
            for i, it in enumerate(items, 1):
                data.append([str(i), Paragraph(it["name"], normal),
                             f"{it['menge']:g}", f"{it['preis']:.2f} EUR",
                             f"{it['menge'] * it['preis']:.2f} EUR"])
            gesamt = sum(i["menge"] * i["preis"] for i in items)
            data.append(["", "", "", "Gesamt:", f"{gesamt:.2f} EUR"])
            widths = [12 * mm, 76 * mm, 16 * mm, 28 * mm, 28 * mm]
        else:
            data = [["Pos", "Bezeichnung", "Menge"]]
            for i, it in enumerate(items, 1):
                data.append([str(i), Paragraph(it["name"], normal),
                             f"{it['menge']:g}"])
            widths = [12 * mm, 122 * mm, 20 * mm]
        t = Table(data, colWidths=widths, repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), accent),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, -1), fn),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cccccc")),
            ("ALIGN", (2, 0), (-1, -1), "RIGHT"),
            ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        el.append(t)
    if unterschrift:
        el.append(Spacer(1, 16 * mm))
        sig = Table([["_________________________", "",
                      "_________________________"],
                     ["Ort, Datum", "", "Unterschrift"]],
                    colWidths=[60 * mm, 20 * mm, 60 * mm])
        sig.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 8),
                                 ("FONTNAME", (0, 0), (-1, -1), fn)]))
        el.append(sig)
    if footer_notes:
        el.append(Spacer(1, 8 * mm))
        el.append(Paragraph(footer_notes.replace("\n", "<br/>"), normal))
    doc.build(el, onFirstPage=brief_kopf)


# --------------------------------------------------- Positionsliste (Basis)
def _positionen(el, normal, fn, fb, accent, items, preise=True,
                gesamt_label="Gesamt"):
    """Gemeinsame Positionsliste der reportlab-Vorlagen: Kopfzeile,
    optionale Einzel-/Gesamtbeträge. Rückgabe = Summe der Positionen."""
    if not items:
        return 0.0
    from core.dokument_rabatt import druckpositionen
    visible_items=druckpositionen(items)
    if preise:
        data = [["Pos", "Bezeichnung", "Menge", "Einzelpreis", "Gesamt"]]
        for i, it in enumerate(visible_items, 1):
            name = it.get("name", "")
            if it.get("beschreibung"):
                name += f" – {it['beschreibung']}"
            rein_text = bool(it.get("leerzeile") and not float(it.get("preis", 0) or 0))
            data.append([str(i), Paragraph(name, normal),
                         "" if rein_text else f"{it['menge']:g}",
                         "" if rein_text else f"{it['preis']:.2f} EUR",
                         "" if rein_text else f"{it.get('gesamt',it['menge']*it['preis']) if it.get('_rabatt_gebunden') else it['menge']*it['preis']:.2f} EUR"])
        summe = sum(i["menge"] * i["preis"] for i in items)
        data.append(["", "", "", f"{gesamt_label}:", f"{summe:.2f} EUR"])
        widths = [12 * mm, 76 * mm, 16 * mm, 28 * mm, 28 * mm]
        breit = True
    else:
        data = [["Pos", "Bezeichnung", "Menge"]]
        for i, it in enumerate(visible_items, 1):
            name = it.get("name", "")
            if it.get("beschreibung"):
                name += f" – {it['beschreibung']}"
            rein_text = bool(it.get("leerzeile") and not float(it.get("preis", 0) or 0))
            data.append([str(i), Paragraph(name, normal),
                         "" if rein_text else f"{it['menge']:g}"])
        summe = 0.0
        widths = [12 * mm, 122 * mm, 20 * mm]
        breit = False
    t = Table(data, colWidths=widths, repeatRows=1)
    stil = [("BACKGROUND", (0, 0), (-1, 0), accent),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, -1), fn),
            ("FONTNAME", (0, 0), (-1, 0), fb),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cccccc")),
            ("ALIGN", (2, 0), (-1, -1), "RIGHT"),
            ("VALIGN", (0, 0), (-1, -1), "TOP")]
    if breit:
        # Summenzeile fett, Trennlinie darüber (Gesamtspalten frei)
        stil += [("FONTNAME", (-2, -1), (-1, -1), fb),
                 ("GRID", (0, -1), (-3, -1), 0, colors.white)]
    t.setStyle(TableStyle(stil))
    el.append(t)
    return summe


def _unterschrift(el, fn, links="Ort, Datum", rechts="Unterschrift"):
    """Unterschriftenzeile (Annahme/Bestätigung) am Dokumentende."""
    el.append(Spacer(1, 16 * mm))
    sig = Table([[links, "", rechts],
                 ["", "", ""]],
                colWidths=[60 * mm, 20 * mm, 60 * mm])
    stil = [("FONTSIZE", (0, 0), (-1, -1), 8),
            ("FONTNAME", (0, 0), (-1, -1), fn),
            ("LINEBELOW", (0, 1), (0, 1), 0.5, colors.HexColor("#666666")),
            ("LINEBELOW", (2, 1), (2, 1), 0.5, colors.HexColor("#666666"))]
    sig.setStyle(TableStyle(stil))
    el.append(sig)


def build_angebot_pdf(path, company, recipient, meta, items,
                      footer_notes=""):
    """Vorlage 'angebot': Positionen mit Preisen, Angebotsnummer,
    Gültigkeitshinweis und Annahmezeile — statt des generischen
    A4-Blocks ohne Angebotsbezug."""
    if SimpleDocTemplate is None:
        raise RuntimeError("reportlab fehlt.")
    doc, el, normal, title, accent, fn, fb = _basis(path, company)
    el.append(Paragraph(meta.get("titel") or "Angebot", title))
    el.append(Spacer(1, 4 * mm))
    meta_lines = [f"Angebots-Nr.: {meta['nummer']}",
                  f"Datum: {meta['datum']}"]
    if meta.get("bestellnr"):
        meta_lines.append(f"Zu Bestellung: {meta['bestellnr']}")
    _empfaenger_meta(el, normal, recipient, meta_lines + ["Issuer: " + escape(dokument_issuer(meta))])
    if meta.get("intro_text"):
        el.append(Paragraph("Sehr geehrte Damen und Herren,<br/>"
                            + meta["intro_text"], normal))
        el.append(Spacer(1, 5 * mm))
    _positionen(el, normal, fn, fb, accent, items, preise=True)
    el.append(Spacer(1, 6 * mm))
    el.append(Paragraph(
        "Dieses Angebot ist 30 Kalendertage ab Ausstellungsdatum "
        "gültig. Preise verstehen sich in Euro zuzüglich der "
        "gesetzlichen Umsatzsteuer, sofern nicht anders ausgewiesen.",
        normal))
    _unterschrift(el, fn, rechts="Auftragserteilung")
    if footer_notes:
        el.append(Spacer(1, 8 * mm))
        el.append(Paragraph(footer_notes.replace("\n", "<br/>"), normal))
    doc.build(el)


def build_auftrag_pdf(path, company, recipient, meta, items,
                      footer_notes=""):
    """Vorlage 'auftrag': Auftragsdokument mit Bezug auf die
    Bestellnummer, Leistungspositionen und Auftragsbestätigung."""
    if SimpleDocTemplate is None:
        raise RuntimeError("reportlab fehlt.")
    doc, el, normal, title, accent, fn, fb = _basis(path, company)
    el.append(Paragraph(meta.get("titel") or "Auftrag", title))
    el.append(Spacer(1, 4 * mm))
    meta_lines = [f"Auftrags-Nr.: {meta['nummer']}",
                  f"Datum: {meta['datum']}"]
    if meta.get("bestellnr"):
        meta_lines.append(f"Bestellung: {meta['bestellnr']}")
    _empfaenger_meta(el, normal, recipient, meta_lines + ["Issuer: " + escape(dokument_issuer(meta))])
    if meta.get("intro_text"):
        el.append(Paragraph("Sehr geehrte Damen und Herren,<br/>"
                            + meta["intro_text"], normal))
        el.append(Spacer(1, 5 * mm))
    _positionen(el, normal, fn, fb, accent, items, preise=True)
    _unterschrift(el, fn, rechts="Auftragsbestätigung")
    if footer_notes:
        el.append(Spacer(1, 8 * mm))
        el.append(Paragraph(footer_notes.replace("\n", "<br/>"), normal))
    doc.build(el)


def build_abonnement_pdf(path, company, recipient, meta, items,
                         footer_notes=""):
    """Vorlage 'abonnement': wiederkehrender Auftrag — Intervall,
    Laufzeit und Abrechnungstag stehen sichtbar im Kopf. Die Angaben
    kommen über meta['abo']; der generische A4-Block hat sie bisher
    verworfen."""
    if SimpleDocTemplate is None:
        raise RuntimeError("reportlab fehlt.")
    doc, el, normal, title, accent, fn, fb = _basis(path, company)
    el.append(Paragraph(meta.get("titel") or "Abonnement", title))
    el.append(Spacer(1, 4 * mm))
    meta_lines = [f"Abonnement-Nr.: {meta['nummer']}",
                  f"Datum: {meta['datum']}"]
    if meta.get("bestellnr"):
        meta_lines.append(f"Auftrag: {meta['bestellnr']}")
    _empfaenger_meta(el, normal, recipient, meta_lines + ["Issuer: " + escape(dokument_issuer(meta))])

    # ---- Laufzeit-Kasten (Intervall / Laufzeit / Abrechnungstag)
    abo = meta.get("abo") or {}
    kasten = Table([["Intervall", abo.get("intervall") or "-"],
                    ["Laufzeit", abo.get("ende") or "unbefristet"],
                    ["Abrechnung", (f"am {abo['abrechnung_tag']}. "
                                    "des Monats"
                                    if abo.get("abrechnung_tag")
                                    else "am Auftragsdatum")]],
                   colWidths=[34 * mm, 116 * mm])
    kasten.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (0, -1), fb),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("TEXTCOLOR", (0, 0), (0, -1), accent),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cccccc")),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    el.append(kasten)
    el.append(Spacer(1, 6 * mm))
    if meta.get("intro_text"):
        el.append(Paragraph(meta["intro_text"], normal))
        el.append(Spacer(1, 5 * mm))
    _positionen(el, normal, fn, fb, accent, items, preise=True,
                gesamt_label="je Abrechnung")
    el.append(Spacer(1, 6 * mm))
    el.append(Paragraph(
        "Die Abrechnung erfolgt zum jeweils genannten Turnus. "
        "Eine Kündigung ist bis zum Ende der Laufzeit möglich.",
        normal))
    if footer_notes:
        el.append(Spacer(1, 8 * mm))
        el.append(Paragraph(footer_notes.replace("\n", "<br/>"), normal))
    doc.build(el)