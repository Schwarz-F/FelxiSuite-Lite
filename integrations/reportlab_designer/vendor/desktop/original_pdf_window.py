"""Fachoperationen für den nativen Original-PDF-Editor.

Historischer Modulpfad für bestehende Importe; die frühere separate
Qt-Oberfläche ist entfernt. Nur Text-/Bildoperationen auf echten PDF-Bytes
bleiben erhalten und werden vom nativen Workspace verwendet.
"""
from __future__ import annotations

from pathlib import Path

import pymupdf


def _font(span):
    name = str(span.get('font', '')).lower()
    bold = 'bold' in name or 'black' in name
    italic = 'italic' in name or 'oblique' in name
    return 'hebi' if bold and italic else 'hebo' if bold else 'heit' if italic else 'helv'


def _rgb(value):
    n = int(value or 0)
    return (((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255)


def text_ersetzen(pdf, seite, span, neuer_text):
    """Edit one selected text run without regenerating the page layout.

    Uses redaction restricted to the old text rectangle, retaining existing
    vector borders and embedded images. Reject overlong text, rather than
    silently pushing content into adjacent columns.
    """
    neuer_text = str(neuer_text)
    if not neuer_text.strip():
        raise ValueError('Leerer Text kann hier nicht eingesetzt werden.')
    doc = pymupdf.open(stream=pdf, filetype='pdf')
    page = doc[int(seite)]
    rect = pymupdf.Rect(span['bbox'])
    size = float(span.get('size') or 10)
    font = _font(span)
    # The native output may use a different embedded font. Do not allow the
    # replacement to run over the next table cell: a layout change needs the
    # original ReportLab source model, not a PDF text overlay.
    new_width = pymupdf.get_text_length(neuer_text, fontname=font, fontsize=size)
    available = max(1.0, page.rect.x1 - rect.x0 - 8)
    if new_width > available:
        doc.close()
        raise ValueError('Der Ersatztext ist für die vorhandene Zeile zu lang.')
    point = pymupdf.Point(*span.get('origin', (rect.x0, rect.y1 - 2)))
    redaction_rect = pymupdf.Rect(rect.x0, rect.y0 + 0.3, rect.x1, rect.y1 - 0.3)
    page.add_redact_annot(redaction_rect, fill=(1, 1, 1))
    page.apply_redactions(images=0, graphics=0)
    page.insert_text(point, neuer_text, fontname=font, fontsize=size,
                     color=_rgb(span.get('color')), overlay=True)
    result = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return result


def bild_ersetzen(pdf, seite, rect, ersatzdatei):
    """Replace a visible image at its exact original rectangle."""
    path = Path(ersatzdatei)
    if not path.is_file() or path.stat().st_size > 8_000_000:
        raise ValueError('Bilddatei fehlt oder ist größer als 8 MB.')
    doc = pymupdf.open(stream=pdf, filetype='pdf')
    page = doc[int(seite)]
    bbox = pymupdf.Rect(rect)
    page.draw_rect(bbox, color=None, fill=(1, 1, 1), overlay=True)
    page.insert_image(bbox, filename=str(path), keep_proportion=True, overlay=True)
    result = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return result

