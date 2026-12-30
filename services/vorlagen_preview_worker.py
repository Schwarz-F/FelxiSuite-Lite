"""Isolierter ReportLab-Vorlagen- und PDF-Rasterworker (nur Beispieldaten).

Keine GUI und kein Auftrag, keine Mail, kein Druck. Ein nativer Renderer-Absturz
oder eine hängende Vorlage kann den GUI-Prozess nicht blockieren. Der Aufrufer
begrenzte Laufzeit und Bildanzahl; Original-PDF bleibt erhalten.
"""
from pathlib import Path
import json
import sys

MAX_PAGES = 20
MAX_WIDTH = 900
MAX_HEIGHT = 1400


def render_job(job_path, pdf_path):
    job = Path(job_path)
    pdf = Path(pdf_path)
    request = json.loads(job.read_text(encoding="utf-8"))
    if request.get("engine") != "designer":
        raise ValueError("Nur ReportLab-Bibliotheksvorschauen.")
    from services.vorlagen_preview import _designer_vorlage_pdf_erzeugen
    _designer_vorlage_pdf_erzeugen(request, pdf)
    import pymupdf
    raster = pdf.parent / (pdf.name + ".pages")
    raster.mkdir(exist_ok=False)
    with pymupdf.open(str(pdf)) as doc:
        if doc.is_encrypted or not doc.page_count:
            raise ValueError("PDF enthält keine darstellbaren Seiten.")
        count = min(doc.page_count, MAX_PAGES)
        for i in range(count):
            page = doc[i]
            w, h = page.rect.width, page.rect.height
            if w <= 0 or h <= 0:
                raise ValueError("Ungültige Seitengröße.")
            scale = min(MAX_WIDTH / w, MAX_HEIGHT / h, 2.5)
            page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).save(
                raster / f"{i:03d}.png")
        manifest = {"pages": count, "total": doc.page_count}
    (raster / "manifest.json").write_text(json.dumps(manifest),encoding="utf-8")


def main():
    if len(sys.argv) != 3:
        return 2
    try:
        render_job(sys.argv[1], sys.argv[2])
    except Exception as exc:
        # Keep renderer errors local and bounded. Do not write document payloads
        # into the application log or external services.
        try:
            Path(sys.argv[1] + ".error").write_text(
                (type(exc).__name__ + ": " + str(exc))[:500], encoding="utf-8")
        except OSError:
            pass
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
