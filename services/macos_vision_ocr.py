"""Offline OCR using the native macOS Vision framework (no Tesseract/Homebrew).

The PyObjC bridge is installed as a macOS-only Python dependency. The image
never leaves the computer. Return recognized *lines with positions in image
coordinates*, preserving the association between hotel name and price.
"""
from __future__ import annotations

import sys


def available() -> bool:
    if sys.platform != 'darwin':
        return False
    try:
        import Vision  # noqa: F401
        import Foundation  # noqa: F401
        return True
    except ImportError:
        return False


def image_lines(png: bytes, *, width: float, height: float) -> list[tuple[float, float, str]]:
    """(left, top, text), top-left origin. Coordinates are relative to image.

    Vision uses a *bottom-left* normalized rectangle; convert it once here.
    Run from an import worker thread, not the Qt UI thread.
    """
    if sys.platform != 'darwin':
        raise RuntimeError('Apple Vision ist ausschließlich unter macOS verfügbar.')
    try:
        import Vision
        import Foundation
    except ImportError as exc:
        raise RuntimeError('macOS Vision-Python-Anbindung fehlt. Die macOS-Abhängigkeiten '
                           'von Sortware müssen vollständig installiert sein.') from exc
    try:
        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        request.setUsesLanguageCorrection_(True)
        # Vision uses system-provided language models; no language packages.
        request.setRecognitionLanguages_(['de-DE', 'en-US'])
        data = Foundation.NSData.dataWithBytes_length_(png, len(png))
        handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(data, {})
        outcome = handler.performRequests_error_([request], None)
        success = outcome[0] if isinstance(outcome, tuple) else outcome
        if not success:
            raise RuntimeError('Vision konnte das Bild nicht verarbeiten.')
        lines = []
        for observation in (request.results() or []):
            matches = observation.topCandidates_(1)
            if not matches:
                continue
            value = str(matches[0].string()).strip()
            if not value:
                continue
            rect = observation.boundingBox()
            x = max(0.0, float(rect.origin.x) * width)
            y = max(0.0, (1 - float(rect.origin.y) - float(rect.size.height)) * height)
            lines.append((x, y, value))
        return sorted(lines, key=lambda item: (round(item[1] / 4), item[0]))
    except Exception as exc:
        raise RuntimeError(f'Apple-Vision-Texterkennung fehlgeschlagen: {exc}') from exc


def page_lines(page, *, clip=None, scale=None):
    """Render a PDF region and return page-absolute text lines."""
    import pymupdf
    rect = (clip or page.rect) & page.rect
    if rect.is_empty:
        return []
    if scale is None:
        scale = min(3.0, (6_000_000 / max(rect.width * rect.height, 1)) ** .5)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=rect, alpha=False)
    rows = image_lines(pix.tobytes('png'), width=rect.width, height=rect.height)
    return [(rect.x0 + x, rect.y0 + y, text) for x, y, text in rows]


def image_text(image) -> str:
    """Pillow image -> recognized text, for receipt/expense attachment OCR."""
    import io
    out = io.BytesIO()
    image.save(out, format='PNG')
    rows = image_lines(out.getvalue(), width=image.width, height=image.height)
    return '\n'.join(text for _, _, text in rows)
