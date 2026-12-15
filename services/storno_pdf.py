"""Optionale dauerhafte PDF-Ausgabe für Stornobelege.

Wird nur aufgerufen, wenn der ORIGINAL-Dokumenttyp die Option
``storno_pdf_automatisch`` ausdrücklich aktiviert hat. Es werden weder
Word noch ein PDF-Konverter aktiviert, wenn sie deaktiviert ist.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import uuid


def pdf_erstellen(pdf_service, beleg, datenordner, speichern=None):
    """Stornobeleg als PDF persistieren; bei Fehlern Zustand erhalten.

    Erst in eine eindeutige Zieldatei schreiben, dann finalen Namen und
    `pdf_pfad` übernehmen.  Die Belegdatei bleibt nach dem Neustart
    verfügbar. Vorhandene Dokument-PDFs werden niemals überschrieben.
    """
    alt = beleg.get("pdf_pfad")
    if alt and os.path.isfile(alt):
        return str(alt)
    folder = Path(datenordner) / "storno_pdfs"
    folder.mkdir(parents=True, exist_ok=True)
    nummer = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(beleg.get("rechnungsnummer") or "Storno"))[:70]
    name = f"{nummer}_{uuid.uuid4().hex}.pdf"
    ziel = folder / name
    tmp = folder / (name + ".part.pdf")
    try:
        pdf_service.build_record_pdf(beleg, str(tmp))
        if not tmp.is_file() or tmp.stat().st_size == 0:
            raise RuntimeError("PDF-Erzeugung lieferte keine Datei")
        os.replace(tmp, ziel)
        beleg["pdf_pfad"] = str(ziel)
        if speichern is not None:
            speichern()
        return str(ziel)
    except Exception:
        beleg["pdf_pfad"] = alt
        ziel.unlink(missing_ok=True)
        raise
    finally:
        tmp.unlink(missing_ok=True)
