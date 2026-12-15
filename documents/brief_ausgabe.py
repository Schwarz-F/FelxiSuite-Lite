"""Brief-Ausgabe als nichtdestruktive PDF-Druckansicht der ausgewählten Vorlage.

Eine Umschlag-Auswahl darf weder die Belegvorlage noch die vom Benutzer
bearbeitete ReportLab-/Word-Vorlage austauschen. Der bestehende PDF-Inhalt
bleibt deshalb erhalten. Nur auf der ERSTEN Seite wird bei Fensterbriefen
eine physisch passende Anschriftzone freigehalten und der unmittelbar
kollidierende, nachfolgende Inhalt als PDF-Grafik nach unten verschoben.

Diese Funktion wird vor der optionalen TSE-Ausgabe aufgerufen; Bon- und
Kassenbelege sind ausdrücklich ausgeschlossen.
"""
from __future__ import annotations

from pathlib import Path
import os
import tempfile


def _briefwahl(rec):
    rec = rec or {}
    ausgabe = rec.get('ausgabe') or {}
    typ = str(rec.get('typ') or '').casefold()
    if (not isinstance(ausgabe, dict) or ausgabe.get('art') != 'brief'
            or typ.startswith(('kasse', 'tse')) or typ in ('z-bon', 'z-bericht')
            or rec.get('kasse')):
        return None
    return ausgabe


def _erste_kollision(page, geom):
    """Ersten Inhalt bestimmen, der dem linken Fensterfeld im Weg steht.

    Anders als eine feste vertikale Verschiebung bleiben Firmenlogos und
    Firmeninformationen außerhalb der Fensterzone an ihrer Originalposition.
    Textboxen/Bilder werden anhand ihrer PDF-Rechtecke berücksichtigt.
    """
    import pymupdf
    from reportlab.lib.units import mm

    # Ein klein wenig Puffer für Fenster-Toleranzen der Umschläge.
    window = pymupdf.Rect((geom.x_mm - 2)*mm,
                          (geom.top_mm - 2)*mm,
                          (geom.x_mm + geom.field_w_mm + 2)*mm,
                          (geom.top_mm + geom.window_h_mm + 2)*mm)
    positions = []
    for block in page.get_text('dict').get('blocks', []):
        rect = pymupdf.Rect(block['bbox'])
        if not rect.is_empty and rect.intersects(window):
            positions.append(rect.y0)
    for item in page.get_image_info():
        rect = pymupdf.Rect(item['bbox'])
        if not rect.is_empty and rect.intersects(window):
            positions.append(rect.y0)
    # Auch gezeichnete, nicht als Bild eingebettete Logos berücksichtigen.
    # Normale Tabellengitter liegen im nachfolgenden Textblock.
    for graphic in page.get_drawings():
        rect = graphic.get('rect')
        if rect and rect.intersects(window) and rect.width > 8 and rect.height > 8:
            positions.append(rect.y0)
    if not positions:
        # Auch ohne Empfänger soll die Rechnung nicht unnötig umfließen.
        return None
    return max(0.0, min(positions) - 2.0)


def _bereits_im_richtigen_fenster(page, empfaenger, geom):
    """Eine echte DIN-Briefvorlage nicht ein zweites Mal umbrechen."""
    from reportlab.lib.units import mm
    name = str((empfaenger or {}).get('name') or '').strip()
    if not name:
        return False
    for block in page.get_text('dict').get('blocks', []):
        for line in block.get('lines', []):
            for span in line.get('spans', []):
                if str(span.get('text') or '').strip() != name:
                    continue
                x, y = span['bbox'][:2]
                if (abs(x/mm - geom.text_x_mm) < 2.0
                        and geom.address_top_mm-1.5 <= y/mm
                        <= geom.address_top_mm+7):
                    return True
    return False


def _vorhandene_empfaengeradresse_ausblenden(page, empfaenger):
    """Alte Anschrift des Templates beim DRUCK ersetzen, nicht im Template.

    Ein großer Teil der Vorlagen zeichnet die Empfängeradresse bereits an
    einer eigenen Position. Dieser Ausschnitt darf im Fensterbrief nicht
    zusätzlich unterhalb des Fensters erscheinen. Andere Text-/Bildobjekte
    bleiben vollständig erhalten.
    """
    import pymupdf
    from documents.din_brief import adresszeilen
    lines = adresszeilen(empfaenger)
    if not lines:
        return
    kandidaten = {v.casefold().strip() for v in lines if v.strip()}
    original_bloecke = page.get_text('dict').get('blocks', [])
    found = False
    for block in original_bloecke:
        if not block.get('lines') or block['bbox'][1] > page.rect.height * .65:
            continue
        textlines = [str(''.join(s.get('text', '') for s in line.get('spans', []))).strip()
                     for line in block['lines']]
        hits = sum(t.casefold() in kandidaten for t in textlines if t)
        # Nicht die Rechnung/Produktbeschreibungen mit zufällig gleichem
        # Teilwort entfernen. Mindestens der volle Empfängername muss passen.
        name = str((empfaenger or {}).get('name') or '').strip().casefold()
        if (name and any(t.casefold() == name for t in textlines)) or hits >= 2:
            region = pymupdf.Rect(block['bbox']) + (-1, -1, 1, 1)
            page.add_redact_annot(region, fill=False, cross_out=False)
            found = True
    if found:
        page.apply_redactions(images=0, graphics=0, text=0)


def _unterer_zeicheninhalt(page, ab, ende):
    """Unterstes relevantes Text-/Bild-/Grafik-Element im Textkörper."""
    import pymupdf
    result = ab
    for block in page.get_text('dict').get('blocks', []):
        rect = pymupdf.Rect(block['bbox'])
        if rect.y1 > ab and rect.y0 < ende:
            result = max(result, min(rect.y1, ende))
    for item in page.get_image_info():
        rect = pymupdf.Rect(item['bbox'])
        if rect.y1 > ab and rect.y0 < ende:
            result = max(result, min(rect.y1, ende))
    for item in page.get_drawings():
        rect = item.get('rect')
        if rect and rect.y1 > ab and rect.y0 < ende:
            result = max(result, min(rect.y1, ende))
    return result


def _ausschnitt(target, source, src_rect, y_delta, *, page_number=0):
    import pymupdf
    src_rect = pymupdf.Rect(src_rect)
    if src_rect.is_empty or src_rect.height < .5:
        return
    dst_rect = pymupdf.Rect(src_rect.x0, src_rect.y0 + y_delta,
                            src_rect.x1, src_rect.y1 + y_delta)
    target.show_pdf_page(dst_rect, source, page_number,
                         clip=src_rect, overlay=True, keep_proportion=False)


def _zeichne_adresse(page, empfaenger, firma, ausgabe):
    """Adresszone direkt auf der A4-Seite: millimetergenau am Papierrand."""
    from io import BytesIO
    import pymupdf
    from reportlab.pdfgen import canvas
    from documents.din_brief import zeichne_anschrift_pdf, adresszeilen

    if not adresszeilen(empfaenger):
        return
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=(page.rect.width, page.rect.height))
    zeichne_anschrift_pdf(c, empfaenger, firma,
                          form=ausgabe.get('brief_form') or 'B',
                          umschlag=ausgabe.get('umschlag') or 'din-lang')
    c.save()
    with pymupdf.open(stream=buf.getvalue(), filetype='pdf') as overlay:
        page.show_pdf_page(page.rect, overlay, 0, overlay=True)


def _zeichne_betreff(page, text, y_mm):
    """Zusätzlicher, dynamischer Betreff nur bei expliziter Eingabe.

    Der vorhandene Rechnungs-/Dokumenttitel in der Originalvorlage wird
    bewusst nicht ersetzt oder ein zweites Mal als Betreff ausgegeben.
    """
    if not str(text or '').strip():
        return
    from reportlab.lib.units import mm
    from reportlab.lib.utils import simpleSplit
    from io import BytesIO
    import pymupdf
    from reportlab.pdfgen import canvas
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=(page.rect.width, page.rect.height))
    lines = simpleSplit(str(text).replace('\n', ' '), 'Helvetica-Bold', 11, 155*mm)
    y = page.rect.height - (y_mm + 4)*mm
    for line in lines[:5]:
        c.setFont('Helvetica-Bold', 11)
        c.drawString(25*mm, y, line)
        y -= 5.3*mm
    c.save()
    with pymupdf.open(stream=buf.getvalue(), filetype='pdf') as overlay:
        page.show_pdf_page(page.rect, overlay, 0, overlay=True)


def brief_pdf_anpassen(path, rec, *, firma=None):
    """PDF mit gleicher Vorlage, DIN-Fensterfeld und optionalem Betreff.

    Die Ursprungsdatei wird atomar ersetzt. Bei ungültigen Adressen scheitert
    die Ausgabe sichtbar und die bestehende PDF-Datei bleibt unberührt.
    """
    ausgabe = _briefwahl(rec)
    if ausgabe is None:
        return str(path)
    umschlag = ausgabe.get('umschlag') or 'din-lang'
    if umschlag == 'ohne-fenster':
        # Kein Fenster: originale Vorlagengestaltung unverändert lassen;
        # das Etikett wird gesondert über den Etikettendrucker ausgegeben.
        return str(path)

    from reportlab.lib.units import mm
    import pymupdf
    from documents.din_brief import geometrie, adresszeilen, pruefe_adresse

    geom = geometrie(ausgabe.get('brief_form') or 'B', umschlag=umschlag)
    empfaenger = (rec or {}).get('empfaenger') or {}
    if adresszeilen(empfaenger):
        pruefe_adresse(adresszeilen(empfaenger))
    betreff = (rec or {}).get('betreff') or ''
    # Für einen zusätzlichen Betreff wird entsprechend mehr Platz benötigt.
    from reportlab.lib.utils import simpleSplit
    lines = simpleSplit(str(betreff).replace('\n', ' '), 'Helvetica-Bold', 11,
                        155*mm) if betreff else []
    subject_mm = 6 + len(lines[:5])*5.3 if lines else 0
    after_window = max(geom.body_top_mm + subject_mm + 3,
                       geom.top_mm + geom.window_h_mm + 11)*mm

    original = Path(path)
    # PyMuPDF hält eine per Dateiname geöffnete PDF unter Windows
    # bis zum Schließen fest. Für die Druckkopie aus Bytes lesen.
    with pymupdf.open(stream=original.read_bytes(), filetype='pdf') as source, pymupdf.open() as doc:
        if 'sortware-auto-header' in (source.metadata.get('keywords') or ''):
            # The dedicated header already placed the address and reserved
            # its page area; a second PDF transformation would duplicate it.
            return str(path)
        # Eine in die PDF-Druckkopie gebettete Originalanschrift wird
        # entfernt und im echten DIN-Fenster neu positioniert.
        if not source.page_count:
            return str(path)
        first = source[0]
        if _bereits_im_richtigen_fenster(first, empfaenger, geom):
            # Die Vorlage selbst ist schon korrekt (z.B. DIN-Brief-Builder).
            return str(path)
        _vorhandene_empfaengeradresse_ausblenden(first, empfaenger)
        if abs(first.rect.width - 210*mm) > 4 or abs(first.rect.height - 297*mm) > 4:
            # Keine unkontrollierte Layoutkonvertierung bei anderen Seitengrößen.
            raise ValueError('Für Fensterbriefe muss die Vorlage DIN A4 verwenden.')
        page = doc.new_page(width=first.rect.width, height=first.rect.height)
        cutoff = _erste_kollision(first, geom)
        if cutoff is None:
            _ausschnitt(page, source, first.rect, 0)
        else:
            # Nie einen bereits vollständig oberhalb liegenden Kopf anfassen.
            # Linke, blockierende Bereiche werden mit sämtlichen folgenden
            # Elementen verschoben: Tabellen/Schriftarten bleiben identisch.
            cutoff = min(cutoff, after_window)
            if cutoff > 0.5:
                _ausschnitt(page, source, (0, 0, first.rect.width, cutoff), 0)
            shift = max(0.0, after_window - cutoff)
            # Fixe Seitenfußzeilen bleiben an Ort und Stelle, statt als
            # scheinbar abgeschnittener Inhalt über die Seite zu rutschen.
            footer_start = first.rect.height - 22*mm
            body_end = footer_start
            # Quellenabschnitt, der auf Seite 1 sichtbar bleibt.
            max_src = min(body_end, first.rect.height - 12*mm - shift)
            if max_src > cutoff:
                _ausschnitt(page, source, (0, cutoff, first.rect.width, max_src), shift)
            if footer_start < first.rect.height:
                _ausschnitt(page, source,
                             (0, footer_start, first.rect.width, first.rect.height), 0)
            occupied_end = _unterer_zeicheninhalt(first, cutoff, body_end)
            if max_src < occupied_end - 0.5:
                # Bei sehr langen Dokumenten wird nichts verkleinert oder
                # abgeschnitten. Der verschobene Überlauf erhält eine Seite.
                remaining = max_src
                while remaining < occupied_end - 0.5:
                    nextpage = doc.new_page(width=first.rect.width,
                                            height=first.rect.height)
                    capacity = first.rect.height - 40*mm
                    end = min(occupied_end, remaining + capacity)
                    _ausschnitt(nextpage, source,
                                 (0, remaining, first.rect.width, end),
                                 22*mm - remaining)
                    remaining = end
        # Die Seitenobjekte werden beim Anfügen einer Folgeseite ungültig.
        # Erst nach Abschluss des Umbruchs die Adress-/Betreffzone füllen.
        page = doc[0]
        _zeichne_adresse(page, empfaenger, firma, ausgabe)
        if lines:
            _zeichne_betreff(page, betreff, geom.body_top_mm)
        for index in range(1, source.page_count):
            page_rest = source[index]
            out = doc.new_page(width=page_rest.rect.width, height=page_rest.rect.height)
            _ausschnitt(out, source, page_rest.rect, 0, page_number=index)
        fd, temp = tempfile.mkstemp(prefix='.brief-layout-', suffix='.pdf',
                                    dir=original.parent)
        os.close(fd)
        try:
            doc.save(temp, garbage=3, deflate=True)
            os.replace(temp, original)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
    return str(path)
