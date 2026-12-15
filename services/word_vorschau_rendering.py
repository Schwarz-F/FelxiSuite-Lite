"""Qt-freie, inkrementelle DOCX-Vorbereitung fuer die Live-PDF-Vorschau.

PDF-Konvertierung selbst bleibt im bestehenden Hintergrund-Worker, damit
Word/LibreOffice nie aus diesem Vorbereitungsschritt im GUI-Thread gestartet
wird. Jede Signatur nutzt einen eigenen Dateinamen.
"""
from __future__ import annotations

import atexit
import hashlib
import json
import os
import shutil
import tempfile
from dataclasses import dataclass

from services.vorschau_rendering import datei_stamp


@dataclass(frozen=True)
class WordVorschauErgebnis:
    verzeichnis: str
    docx_pfad: str
    signatur: str


def word_vorschau_vorbereiten(app, record, cfg, *, vorlagenpfad=None,
                              verzeichnis=None, behalten=(),
                              dokument_builder=None):
    """Reused DOCX fuer unveraenderte Belege / Vorlagen.

    Anhaenge werden erst dem finalen PDF hinzugefuegt und beeinflussen die
    Word-Konvertierung nicht. Die DOCX-Snapshots laufender Worker werden
    bei der periodischen Cache-Bereinigung nicht geloescht.
    """
    from documents.layouts import word_template_path
    from services.preview_temporaries import docx_vorschauen_begrenzen

    if vorlagenpfad is None:
        vorlagenpfad = word_template_path((cfg or {}).get('word_layout') or 'standard')
    quelle = dict(record)
    quelle.pop('anhaenge', None)
    quelle.pop('formular_datensaetze', None)
    # Nicht nur die Layout-ID, sondern Datei-Stempel vorhalten: ein
    # Speichern in Word muss die Vorschau auch ohne Formularaenderung erneuern.
    signatur = hashlib.sha256(json.dumps(
        [quelle, datei_stamp(vorlagenpfad), (cfg or {}).get('word_layout')],
        sort_keys=True, ensure_ascii=False, default=str
    ).encode('utf-8')).hexdigest()

    if not verzeichnis:
        verzeichnis = tempfile.mkdtemp(prefix='sortware_word_preview_')
        # Aktive Worker koennen nach dem Dialogende weiterrechnen; erst am
        # Prozessende die bisherige Konvertierungs-Quelle entfernen.
        atexit.register(shutil.rmtree, verzeichnis, ignore_errors=True)
    docx = os.path.join(verzeichnis, signatur + '.docx')
    if not os.path.isfile(docx) or os.path.getsize(docx) < 100:
        if dokument_builder is None:
            from services.word_export import docx_fuer_record
            dokument_builder = docx_fuer_record
        try:
            dokument_builder(app, record, docx)
        except BaseException:
            # Eine kaputte Teil-DOCX darf keine künftige Cache-Quelle sein.
            try:
                os.unlink(docx)
            except OSError:
                pass
            raise
    docx_vorschauen_begrenzen(
        verzeichnis, behalten=(docx, *behalten), maximal=12)
    return WordVorschauErgebnis(verzeichnis, docx, signatur)
