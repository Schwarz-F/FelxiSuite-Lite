"""Darstellung gespeicherter TSE-TESTdaten auf Word- und PDF-Belegen.

Dieses Modul ändert weder die TSE-Simulation noch die signierten Daten.
Nur vorhandene Felder werden ausgegeben; vom Testbackend nicht gelieferte
Felder der gewünschten Belegansicht werden sichtbar mit "–" markiert.
Keine Zertifizierung: Der Testhinweis muss sichtbar bleiben.
"""
from __future__ import annotations

import os
from pathlib import Path
import tempfile


# Namen aus den bereits gespeicherten Signaturantworten bzw. optionalen
# TSE-Belegmetadaten. Es werden niemals Werte aus Rechnungsnummern,
# Signaturzaehlern oder Steuernummern als Ersatz fuer FN/SQ abgeleitet.
_TSE_FELDNAMEN = (
    ("FN", ("fn", "FN", "fiskalnummer", "fiscal_number", "fiscalNumber")),
    ("StartD", ("start_zeit", "StartD", "start_d", "startTime",
                "start_time", "transactionStartTime")),
    ("FinishD", ("ende_zeit", "FinishD", "finish_d", "finishTime",
                 "finish_time", "transactionEndTime")),
    ("Serial", ("tse_seriennummer", "Serial", "serial", "serialNumber",
                "tseSerialNumber", "serial_number")),
    ("SignCnt", ("signatur_zaehler", "SignCnt", "signatureCounter",
                 "signature_counter", "signatureCount")),
    ("Sign", ("signatur", "Sign", "signature", "signatureValue",
              "signature_value")),
    ("Code", ("code", "Code", "qr_code_data", "qrCodeData", "qr_payload",
              "qrPayload", "tse_code", "tseCode", "verification_code",
              "verificationCode")),
    ("SQ", ("sq", "SQ", "sequenznummer", "sequenceNumber",
             "sequence_number", "sequenceNo")),
    ("TN", ("transaktionsnummer", "TN", "transactionNumber",
             "transaction_number", "transactionNo")),
)

# Ergaenzungsfelder muessen zum selben TSE-Vorgang gehoeren: Keine globale
# Fallback-Quelle und kein Zugriff auf den internen TSE-Simulationszustand.
_DETAIL_CONTAINERS = ("belegdaten", "druckdaten", "receipt_data",
                      "receiptData", "transaction", "transaction_data",
                      "transactionData", "securityModule", "security_module",
                      "raw_response", "rawResponse", "tse_detaildaten")


def _tse_data(rec):
    if not isinstance(rec, dict):
        return None
    value = rec.get("tse")
    return value if isinstance(value, dict) and value.get("simuliert") else None


def _zusatzdaten_fuer_vorgang(rec, data):
    """Nur explizite Belegdetails aus derselben Transaktion einbeziehen.

    Der Zusatzdatensatz darf aus einem Import/einer Ausgabeanbindung stammen,
    nicht jedoch durch Raten aus Belegnummern oder Signaturen entstehen.
    """
    for name in ("tse_belegdaten", "tse_druckdaten", "tse_zusatzdaten"):
        extra = rec.get(name)
        if not isinstance(extra, dict):
            continue
        tn = next((data[key] for key in
                   ("transaktionsnummer", "TN", "transactionNumber", "transaction_number", "transactionNo")
                   if key in data and data[key] is not None), None)
        abgleich = next((extra[key] for key in
                         ("transaktionsnummer", "TN", "transactionNumber", "transaction_number")
                         if key in extra), None)
        # Keine Zuordnung anhand der Rechnungsnummer: Die explizite
        # Transaktionsnummer muss in beiden Quellen vorhanden sein.
        if tn is not None and abgleich is not None and str(tn) == str(abgleich):
            yield extra


def _tse_quellen(rec):
    """Quellen nach Prioritaet, ohne Einfluss auf gespeicherte TSE-Daten."""
    data = _tse_data(rec)
    if data is None:
        return ()
    sources = [data]
    for container in _DETAIL_CONTAINERS:
        value = data.get(container)
        if isinstance(value, dict):
            sources.append(value)
    for extra in _zusatzdaten_fuer_vorgang(rec, data):
        sources.append(extra)
        for container in _DETAIL_CONTAINERS:
            value = extra.get(container)
            if isinstance(value, dict):
                sources.append(value)
    return tuple(sources)


def _tse_felder(rec):
    """Ausgabe aller neun Belegfelder aus gelieferten Originaldaten.

    Fehlende Werte als Strich zeigen. Die Nummer der Rechnung, der
    Signaturzaehler und Testsignaturen sind KEIN Ersatz fuer FN/SQ/Code.
    """
    sources = _tse_quellen(rec)
    if not sources:
        return []
    result = []
    for label, names in _TSE_FELDNAMEN:
        value = "–"
        for source in sources:
            for name in names:
                raw = source.get(name)
                if raw is not None and not isinstance(raw, (dict, list, tuple, bytes)):
                    candidate = str(raw).strip()
                    if candidate:
                        value = candidate
                        break
            if value != "–":
                break
        if label in ("StartD", "FinishD") and value != "–":
            # Nur Darstellung: Kein Zeitwert wird umgerechnet/veraendert.
            value = value.replace("T", " ", 1).replace("+00:00", " UTC")
        result.append((label, value))
    return result


def _tse_hinweis(rec):
    """Ehrlicher Testvermerk; Backend und Algorithmus nur wenn vorhanden."""
    data = _tse_data(rec)
    if not data:
        return ""
    # Keine TSE-Zertifizierung suggerieren, auch bei sehr umfangreichen Daten.
    return "TSE-SIMULATION – keine zertifizierte TSE"


def docx_tse_hinzufuegen(rec, docx_pfad):
    """Schwarzen, zweispaltigen Nachweis ans DOCX anfügen (keine Heading2)."""
    felder = _tse_felder(rec)
    if not felder:
        return docx_pfad

    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Mm, Pt, RGBColor
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    doc = Document(str(docx_pfad))
    # Eine Vorlage kann bereits einen vollständig ausgefüllten TSE-Block
    # enthalten. In diesem Fall wird kein zweiter erzeugt.
    if any("TSE Details:" in p.text for p in doc.paragraphs) or any(
            "TSE Details:" in p.text
            for table in doc.tables for row in table.rows
            for cell in row.cells for p in cell.paragraphs):
        return docx_pfad
    titel = doc.add_paragraph()
    titel.alignment = WD_ALIGN_PARAGRAPH.LEFT
    titel.paragraph_format.space_before = Pt(5)
    titel.paragraph_format.space_after = Pt(1)
    titel.paragraph_format.keep_with_next = True
    title_run = titel.add_run("TSE Details:")
    title_run.bold = True
    title_run.font.name = "Arial"
    title_run.font.size = Pt(8)
    title_run.font.color.rgb = RGBColor(0, 0, 0)

    table = doc.add_table(rows=0, cols=2)
    table.autofit = False
    table.alignment = WD_TABLE_ALIGNMENT.LEFT
    section = doc.sections[-1]
    full_width = section.page_width - section.left_margin - section.right_margin
    label_width = Mm(34)
    value_width = full_width - label_width
    table.columns[0].width = label_width
    table.columns[1].width = value_width

    # Ohne sichtbare Raster, Hintergrundfarben oder Word-Tabellenakzente.
    borders = OxmlElement("w:tblBorders")
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        edge = OxmlElement("w:" + side)
        edge.set(qn("w:val"), "nil")
        borders.append(edge)
    table._tbl.tblPr.append(borders)

    for label, value in felder:
        cells = table.add_row().cells
        cells[0].width = label_width
        cells[1].width = value_width
        for index, content in enumerate((label, value)):
            cell = cells[index]
            # Keine Zellpolsterung, damit Text ohne Einrückung startet.
            tc_mar = OxmlElement("w:tcMar")
            for side in ("top", "left", "bottom", "right"):
                edge = OxmlElement("w:" + side)
                edge.set(qn("w:w"), "0")
                edge.set(qn("w:type"), "dxa")
                tc_mar.append(edge)
            cell._tc.get_or_add_tcPr().append(tc_mar)
            paragraph = cell.paragraphs[0]
            paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
            paragraph.paragraph_format.space_before = Pt(0)
            paragraph.paragraph_format.space_after = Pt(0)
            paragraph.paragraph_format.line_spacing = 1
            run = paragraph.add_run(content)
            run.font.name = "Arial"
            run.font.size = Pt(8)
            run.font.color.rgb = RGBColor(0, 0, 0)

    nachweis = doc.add_paragraph()
    nachweis.alignment = WD_ALIGN_PARAGRAPH.LEFT
    nachweis.paragraph_format.space_before = Pt(3)
    nachweis.paragraph_format.space_after = Pt(0)
    run = nachweis.add_run(_tse_hinweis(rec))
    run.font.name = "Arial"
    run.font.size = Pt(7)
    run.font.color.rgb = RGBColor(0, 0, 0)
    doc.save(str(docx_pfad))
    return docx_pfad


def _pdf_zeilen(text, breite, groesse, pymupdf):
    """Umbruch anhand der tatsächlichen Schriftbreite statt Zeichenanzahl.

    Lange Base64-Signaturen und Codes bleiben vollständig erhalten.
    """
    text = str(text).replace("–", "-")
    if not text:
        return [""]
    result = []
    for original in text.splitlines():
        rest = original
        if not rest:
            result.append("")
            continue
        while rest:
            if pymupdf.get_text_length(rest, fontname="helv", fontsize=groesse) <= breite:
                result.append(rest)
                break
            lo, hi = 1, len(rest)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if pymupdf.get_text_length(rest[:mid], fontname="helv", fontsize=groesse) <= breite:
                    lo = mid
                else:
                    hi = mid - 1
            position = max(1, lo)
            # Wenn möglich an einer Wortgrenze trennen, sonst lange Codes
            # ohne Datenverlust nach der verfügbaren Breite umbrechen.
            wortende = rest.rfind(" ", 0, position + 1)
            if wortende >= position // 2:
                position = wortende + 1
            result.append(rest[:position].rstrip())
            rest = rest[position:].lstrip()
    return result


def _freie_tse_position(page, block_height, *, oben=45.0, unten=35.0):
    """Freie Fläche finden, auch wenn Text der Fußzeile ganz unten steht.

    Text, Bilder und Vektorelemente bleiben unverändert. Große freie Bereiche
    zwischen Inhalt und Footer dürfen genutzt werden; keine TSE-Kennung ändert
    sich. Zeilen mit langer Signatur bleiben gemeinsam, falls genug Platz ist.
    """
    limit = page.rect.height - unten
    occupied = []
    for b in page.get_text('dict').get('blocks', []):
        try:
            r = b['bbox']
            if float(r[3]) > oben and float(r[1]) < limit:
                occupied.append((max(oben, float(r[1]) - 6), min(limit, float(r[3]) + 6)))
        except (KeyError, IndexError, ValueError, TypeError):
            pass
    try:
        for drawing in page.get_drawings():
            r = drawing['rect']
            # Thin horizontal separator strokes should not disqualify a whole
            # page; they still delimit a safe region in the page margins.
            if (r.height > 2 and r.y1 > oben and r.y0 < limit
                    and r.width * r.height < page.rect.width * page.rect.height * .65):
                occupied.append((max(oben, r.y0 - 4), min(limit, r.y1 + 4)))
    except (ValueError, RuntimeError, KeyError):
        pass
    occupied.sort()
    merged = []
    for top,bottom in occupied:
        if merged and top <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(bottom,merged[-1][1]))
        else:
            merged.append((top,bottom))
    gaps = []
    prev = oben
    for top,bottom in merged:
        if top > prev:
            gaps.append((prev,top))
        prev = max(prev,bottom)
    if prev < limit:
        gaps.append((prev,limit))
    # Prefer a region after the main document heading rather than an empty
    # strip above the letterhead, if both fit.
    fits = [(a,b) for a,b in gaps if b-a >= block_height + 7]
    if not fits:
        return None
    a,b = max(fits, key=lambda gap:(gap[1]-gap[0], gap[0]))
    return a + 7


def pdf_tse_hinzufuegen(rec, pdf_pfad, *, raender=None):
    """Denselben schlichten Zwei-Spalten-Block auf eine PDF-Freifläche setzen."""
    felder = _tse_felder(rec)
    if not felder or rec.get("kasse"):
        return pdf_pfad  # POS besitzt eine unabhängige Ausgabe

    import pymupdf

    document = pymupdf.open(str(pdf_pfad))
    try:
        if not len(document):
            return pdf_pfad

        last = document[-1]
        # Bereits eingebaute Nachweise (z.B. aus selbst gestalteten
        # ReportLab-Vorlagen) nicht noch einmal unter das PDF hängen.
        if any("TSE Details:" in page.get_text("text")
               for page in document):
            return pdf_pfad
        page_width, page_height = last.rect.width, last.rect.height
        left, right = raender or (35, 35)
        if page_width - left - right < 120:
            left = right = min(35, page_width * .1)
        label_width = min(94, (page_width - left - right) * .35)
        line_height = 10.4
        font_size = 8
        val_x = left + label_width
        val_width = page_width - right - val_x
        rows = [(label, _pdf_zeilen(value, val_width, font_size, pymupdf))
                for label, value in felder]
        # Titel, Felder und Simulationskennzeichnung ohne abgeschnittene
        # Signatur. Ab einer vollständigen Zeile reicht der Platz nicht.
        block_height = 18 + sum(len(lines) * line_height for _, lines in rows) + 17
        # The last text block is often the page footer. Searching only below
        # that block forced a new page although most of the first page was free.
        start_y = _freie_tse_position(last, block_height)
        if start_y is None:
            page = document.new_page(width=page_width, height=page_height)
            y = 53.0
        else:
            page = last
            y = start_y

        def neue_seite():
            nonlocal page, y
            page = document.new_page(width=page_width, height=page_height)
            y = 53.0
            page.insert_text((left, y), "TSE Details (Fortsetzung):",
                             fontsize=font_size, fontname="hebo", color=(0, 0, 0))
            y += 17

        page.insert_text((left, y), "TSE Details:", fontsize=font_size,
                         fontname="hebo", color=(0, 0, 0))
        y += 17
        for label, lines in rows:
            # Kurze Zeilenblöcke zusammenhalten; besonders lange Codes
            # bei Bedarf auch über mehrere Seiten vollständig ausgeben.
            max_lines = int((page.rect.height - 70) // line_height)
            if (len(lines) <= max_lines and
                    y + line_height * len(lines) > page.rect.height - 35):
                neue_seite()
            for index, line in enumerate(lines):
                if y + line_height > page.rect.height - 35:
                    neue_seite()
                if index == 0:
                    page.insert_text((left, y), label, fontname="helv",
                                     fontsize=font_size, color=(0, 0, 0))
                page.insert_text((val_x, y), line, fontname="helv",
                                 fontsize=font_size, color=(0, 0, 0))
                y += line_height

        if y + 13 > page.rect.height - 35:
            neue_seite()
        page.insert_text((left, y + 4), _tse_hinweis(rec).replace("–", "-"),
                         fontsize=7, fontname="helv", color=(0, 0, 0))

        dest = Path(pdf_pfad)
        fd, tmp = tempfile.mkstemp(prefix=".tse-ausgabe-", suffix=".pdf",
                                    dir=dest.parent)
        os.close(fd)
        try:
            document.save(tmp, garbage=3, deflate=True)
            document.close()
            os.replace(tmp, dest)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        return pdf_pfad
    finally:
        if not document.is_closed:
            document.close()
