"""Sicherer Ausgabetyp-Fallback für Fach-PDFs ohne importierbare DOCX-Vorlage.

Die Fachinhalte werden als PDF-Vektoren vollständig übernommen. Die neu
konfigurierte Kopfzeile entsteht aus denselben Daten/Positionen wie im
ReportLab-Designer. Der Fallback wird nur gebraucht, wenn kein nativer
Designer- oder DOCX-Import verfügbar ist; keine Kassen- oder TSE-Pfade.
"""
from __future__ import annotations

from pathlib import Path
import os
import tempfile


def wende_ausgabetyp_an(path, record, firma, empfaenger, beleg, positionen):
    """Gestalte bestehenden ReportLab-Beleg mit Ausgabetyp, ohne Inhalt zu verlieren.

    Rückgabe True, wenn ein konfigurierter Ausgabetyp verwendet wurde.
    Bei fehlendem Ausgabetyp bleibt die Quelldatei unangetastet.
    """
    record = record or {}
    output = record.get('ausgabe') or {}
    typ = str(record.get('typ') or '').casefold()
    if (not isinstance(output, dict) or not output.get('format_spec')
            or typ.startswith(('tse', 'kasse')) or typ in ('z-bon', 'z-bericht')
            or record.get('kasse')):
        return False

    import pymupdf
    from integrations.reportlab_designer.vendor.sortware_library import blank_spec
    from integrations.reportlab_designer.vendor.sortware_bindings import bind_spec, sortware_context
    from integrations.reportlab_designer.vendor.app.spec import load_spec
    from integrations.reportlab_designer.vendor.app.render import render_pdf
    from integrations.reportlab_designer.vendor.output_formats import validate_format

    validate_format(output['format_spec'])
    source_path = Path(path)
    # Kein blindes Überschreiben fremder/ungültiger Dateien.
    if not source_path.is_file():
        raise FileNotFoundError(str(source_path))
    body = blank_spec('Beleg mit Ausgabetyp')
    body['story'] = [{'id': 'native_fallback', 'type': 'paragraph',
                      'props': {'text': ' '}, 'children': []}]
    ctx = sortware_context(firma, empfaenger, {**beleg, '_word_record': record}, positionen)
    composed = bind_spec(body, ctx)
    decorations = composed.get('decorations', {}).get('all', [])
    header = next((n.get('props') or {} for n in decorations
                   if n.get('type') == 'document_header'), {})
    header_end = float(header.get('_bottom') or 0)
    background = render_pdf(load_spec(composed))
    tmp_path = None
    with pymupdf.open(source_path) as original, pymupdf.open(stream=background, filetype='pdf') as letterhead:
        if not original.page_count or not letterhead.page_count:
            raise ValueError('PDF ohne Seiten kann nicht mit Briefkopf versehen werden.')
        new_pdf = pymupdf.open()
        for number, old_page in enumerate(original):
            header_page = letterhead[0]
            width, height = header_page.rect.width, header_page.rect.height
            page = new_pdf.new_page(width=width, height=height)
            # Das komplette ursprüngliche Dokument ist weiterhin vorhanden.
            # Damit keine Daten verdeckt oder abgeschnitten werden, wird es
            # als Vektorfläche in den unter dem Briefkopf freien Satzspiegel
            # eingepasst – ausdrücklich nur im Notfall ohne editierbare Vorlage.
            page.show_pdf_page(header_page.rect, letterhead, 0)
            left = min(width * .08, 14 * 72 / 25.4)
            right = left
            top = min(height - 70, max(header_end + 12, 35))
            bottom = 15 * 72 / 25.4
            target = pymupdf.Rect(left, top, width - right, height - bottom)
            if target.is_empty or target.width < 50 or target.height < 50:
                raise ValueError('Ausgabetyp lässt keinen Platz für den Dokumentinhalt.')
            page.show_pdf_page(target, original, number, keep_proportion=True,
                               overlay=True)
        metadata = dict(original.metadata)
        keywords = str(metadata.get('keywords') or '').strip()
        metadata['keywords'] = (keywords + ' sortware-auto-header').strip()
        new_pdf.set_metadata({k: v for k, v in metadata.items() if k in (
            'title', 'author', 'subject', 'keywords', 'creator', 'producer') and isinstance(v, str)})
        fd, tmp_path = tempfile.mkstemp(prefix='.sortware-letterhead-', suffix='.pdf',
                                       dir=source_path.parent)
        os.close(fd)
        try:
            new_pdf.save(tmp_path, garbage=3, deflate=True)
        finally:
            new_pdf.close()
    try:
        os.replace(tmp_path, source_path)
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)
    return True
