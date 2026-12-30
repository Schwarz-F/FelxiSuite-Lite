"""SEPA-Lastschriftmandat als vorausgefülltes PDF mit Unterschriftsfeld."""
from datetime import datetime

try:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import (SimpleDocTemplate, Table, TableStyle,
                                    Paragraph, Spacer)
except ImportError:
    SimpleDocTemplate = None


def build_sepa_mandat_pdf(path, company, kunde, *, issuer=""):
    if SimpleDocTemplate is None:
        raise RuntimeError("reportlab fehlt.")
    styles = getSampleStyleSheet()
    normal = styles["Normal"]
    title_style = ParagraphStyle("T", parent=styles["Heading1"],
                                 fontSize=16, spaceAfter=6)
    doc = SimpleDocTemplate(path, pagesize=A4, leftMargin=22 * mm,
                            rightMargin=22 * mm, topMargin=20 * mm,
                            bottomMargin=20 * mm)
    ref = (f"MREF-{datetime.now().strftime('%Y%m%d')}-"
           f"{(kunde.get('name', '') or 'KUNDE')[:12].upper().replace(' ', '')}")
    el = [Paragraph("SEPA-Lastschriftmandat", title_style),
          Spacer(1, 4 * mm)]
    glaeubiger = [f"<b>Zahlungsempfänger (Gläubiger):</b> "
                  f"{company.get('name', '')}"]
    glaeubiger.extend(company.get("adresse_zeilen", []))
    glaeubiger.append("Gläubiger-Identifikationsnummer: "
                      "________________________")
    glaeubiger.append(f"Mandatsreferenz: {ref}")
    from integrations.reportlab_designer.vendor.issuer import dokument_issuer
    from html import escape
    glaeubiger.append("Issuer: " + escape(dokument_issuer({"bearbeiter": issuer})))
    el.append(Paragraph("<br/>".join(glaeubiger), normal))
    el.append(Spacer(1, 6 * mm))
    el.append(Paragraph(
        f"Ich ermächtige {company.get('name', '')}, Zahlungen von meinem "
        f"Konto mittels Lastschrift einzuziehen. Zugleich weise ich mein "
        f"Kreditinstitut an, die von {company.get('name', '')} auf mein "
        "Konto gezogenen Lastschriften einzulösen.<br/><br/>"
        "Hinweis: Ich kann innerhalb von acht Wochen, beginnend mit dem "
        "Belastungsdatum, die Erstattung des belasteten Betrages verlangen. "
        "Es gelten dabei die mit meinem Kreditinstitut vereinbarten "
        "Bedingungen.", normal))
    el.append(Spacer(1, 8 * mm))
    adresse = ", ".join(kunde.get("adresse_zeilen", []))
    zahler = [
        f"<b>Zahlungspflichtiger:</b> {kunde.get('name', '')}",
        f"Anschrift: "
        f"{adresse if adresse else '________________________________________'}",
        f"E-Mail: {kunde.get('email', '') or '________________________________'}",
        f"Telefon: {kunde.get('telefon', '') or '________________________________'}",
        "IBAN: DE __ | ____ | ____ | ____ | ____ | __",
        "BIC: ___________________",
        "Kreditinstitut: ________________________________",
    ]
    el.append(Paragraph("<br/><br/>".join(zahler), normal))
    el.append(Spacer(1, 16 * mm))
    sig = Table([["_________________________", "",
                  "_________________________"],
                 ["Ort, Datum", "", "Unterschrift Zahlungspflichtiger"]],
                colWidths=[60 * mm, 20 * mm, 60 * mm])
    sig.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 9),
                             ("TOPPADDING", (0, 1), (-1, 1), 1)]))
    el.append(sig)
    doc.build(el)
    return ref


# --------------------------------------------------------------- DOCX-Weg

def _mandat_body(rec, company, bilder):
    """Body-Builder für das SEPA-Mandat als DOCX (gleiche Struktur wie
    das ReportLab-PDF: Gläubiger, Ermächtigung, Zahlungspflichtiger,
    Unterschriftszeile). Läuft über build_record_docx — damit greifen
    Firma/Kopf aus den Firmeneinstellungen."""
    from services.word_export import _p, _table
    empf = rec.get("empfaenger") or {}
    firma = rec.get("firma_name", "")
    adresse = "\n".join(company.get("adresse_zeilen") or [])
    b = [_p("SEPA-Lastschriftmandat", bold=True, size=36, space_after=120)]
    gl = [f"Zahlungsempfänger (Gläubiger): {firma}"]
    gl.extend(company.get("adresse_zeilen") or [])
    gl.append("Gläubiger-Identifikationsnummer: ________________________")
    gl.append(f"Mandatsreferenz: {rec.get('mandatsreferenz', '')}")
    from integrations.reportlab_designer.vendor.issuer import dokument_issuer
    gl.append("Issuer: " + dokument_issuer(rec))
    b.append(_p("\n".join(gl), size=20, space_after=160))
    b.append(_p(
        f"Ich ermächtige {firma}, Zahlungen von meinem Konto mittels "
        "Lastschrift einzuziehen. Zugleich weise ich mein Kreditinstitut "
        f"an, die von {firma} auf mein Konto gezogenen Lastschriften "
        "einzulösen.\n\n"
        "Hinweis: Ich kann innerhalb von acht Wochen, beginnend mit dem "
        "Belastungsdatum, die Erstattung des belasteten Betrages "
        "verlangen. Es gelten dabei die mit meinem Kreditinstitut "
        "vereinbarten Bedingungen.", size=20, space_after=200))
    zp = [f"Zahlungspflichtiger: {empf.get('name', '')}"]
    zp.append("Anschrift: " + (adresse if adresse
                               else ""))
    zp.append(f"E-Mail: {empf.get('email', '') or '_____________'}")
    zp.append(f"Telefon: {empf.get('telefon', '') or '_____________'}")
    zp.append("IBAN: DE __ | ____ | ____ | ____ | ____ | __")
    zp.append("BIC: ___________________")
    zp.append("Kreditinstitut: ________________________________")
    b.append(_p("\n".join(zp), size=20, space_after=300))
    b.append(_table([["_________________________", "",
                      "_________________________"],
                     ["Ort, Datum", "",
                      "Unterschrift Zahlungspflichtiger"]],
                    [40, 20, 40], header=False))
    b.append('<w:p><w:pPr><w:spacing w:after="0"/></w:pPr>'
             '<w:bookmarkStart w:id="9001" w:name="SWFooterStart"/>'
             '<w:bookmarkEnd w:id="9001"/></w:p>'
             '<w:p><w:pPr><w:spacing w:after="0"/></w:pPr>'
             '<w:bookmarkStart w:id="9002" w:name="SWFooterGlobalStart"/>'
             '<w:bookmarkEnd w:id="9002"/></w:p>')
    return b


def build_sepa_mandat_docx(path, company, kunde, *, issuer=""):
    """SEPA-Mandat als DOCX über den Record-Docx-Builder (Kopf/Firma
    aus den Firmeneinstellungen, Design wirkt mit). Rückgabe:
    Mandatsreferenz."""
    import datetime as _dt
    import os as _os
    from app import storage_to_company_data
    from services.word_export import build_record_docx
    name_teil = ((kunde.get("name", "") or "KUNDE")[:12].upper()
                 .replace(" ", ""))
    ref = f"MREF-{_dt.datetime.now().strftime('%Y%m%d')}-{name_teil}"
    rec = {"typ": "Brief", "pdf_titel_override": "SEPA-Lastschriftmandat",
           "empfaenger": dict(kunde or {}), "items": [],
           "footer_notes": "", "bemerkung": "",
           "mandatsreferenz": ref,
           "bearbeiter": issuer, "ersteller": issuer,
           "firma_name": company.get("name", "")}
    if isinstance(company, dict) and company.get("logo_b64"):
        rec["firma_snapshot"] = company
        firma = storage_to_company_data(company)
    else:
        firma = dict(company or {})
    build_record_docx(rec, firma, path, body_bauer=_mandat_body)
    return ref