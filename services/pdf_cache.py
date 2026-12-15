"""Begrenzter, atomarer DOCX->PDF-Konvertierungscache.

Schluessel bleiben unveraendert: SHA-256(DOCX-Bytes + Konvertername).
Vorschaudateien und Originaldokumente ausserhalb dieses Caches werden nie
bereinigt. Parallele Konverter duerfen denselben Schluessel schreiben: Erst
nach vollstaendigem Kopieren wird eine neue Cache-Datei sichtbar.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
import time

_CACHE_TAGE = 14
_CACHE_MAX_BYTES = 256 * 1024 * 1024
_CACHE_MAX_FILES = 2000
_CACHE_DATEI = re.compile(r'^[a-f0-9]{64}\.pdf$')
_TEMP_DATEI = re.compile(r'^\.[a-f0-9]{64}-.*\.tmp$')


def _cache_dir():
    try:
        import core.storage as _S
        basis = _S.DATA_DIR
    except Exception:
        basis = os.path.join(os.path.expanduser('~'), '.beleg_generator')
    pfad = os.path.join(basis, 'pdf_cache')
    os.makedirs(pfad, exist_ok=True)
    return pfad


def cache_schluessel(docx_pfad, konverter=''):
    """SHA-256 der DOCX-Bytes mit Trennung nach Konverter."""
    h = hashlib.sha256()
    with open(docx_pfad, 'rb') as datei:
        for chunk in iter(lambda: datei.read(65536), b''):
            h.update(chunk)
    h.update(str(konverter).encode('utf-8'))
    return h.hexdigest()


def _cache_atom_schreiben(quelle, ziel):
    """Keine halb gefuellten PDFs fuer parallele Lesevorgaenge freigeben."""
    fd, temp = tempfile.mkstemp(prefix='.' + os.path.basename(ziel)[:-4] + '-',
                                suffix='.tmp', dir=os.path.dirname(ziel))
    try:
        with os.fdopen(fd, 'wb') as ausgabe, open(quelle, 'rb') as eingabe:
            shutil.copyfileobj(eingabe, ausgabe, 1024 * 1024)
        if os.path.getsize(temp) == 0:
            return
        os.replace(temp, ziel)
    finally:
        try:
            os.unlink(temp)
        except FileNotFoundError:
            pass


def cached_konvertiere(konvertiere_fn, docx_pfad, ziel_pdf, konverter=''):
    """Cache-Hit kopieren, sonst konvertieren und Ergebnis atomar cachen.

    Der Rueckgabevertrag der alten API bleibt bestehen: Rueckgabe ist der
    Rueckgabewert des Konverters oder bei Cachetreffer ``ziel_pdf``.
    """
    cached = None
    try:
        cached = os.path.join(_cache_dir(), cache_schluessel(docx_pfad, konverter) + '.pdf')
        if os.path.isfile(cached) and os.path.getsize(cached) > 0:
            if os.path.abspath(cached) != os.path.abspath(ziel_pdf):
                shutil.copyfile(cached, ziel_pdf)
            return ziel_pdf
    except (OSError, ValueError):
        cached = None

    pdf = konvertiere_fn(docx_pfad, ziel_pdf)
    if pdf and cached is not None:
        try:
            if os.path.isfile(ziel_pdf) and os.path.getsize(ziel_pdf) > 0:
                if os.path.abspath(cached) != os.path.abspath(ziel_pdf):
                    _cache_atom_schreiben(ziel_pdf, cached)
        except OSError:
            # Der Export muss funktionieren, auch wenn der Cache nicht
            # beschreibbar ist (OneDrive, Virenscanner, Rechteprobleme).
            pass
    return pdf


def cache_aufraeumen(max_tage=_CACHE_TAGE, *, maximal_bytes=_CACHE_MAX_BYTES,
                     maximal_dateien=_CACHE_MAX_FILES):
    """TTL und Speicherbudget fuer ausschliesslich eigene Cache-PDFs.

    Der Cache wird beim Programmstart bereinigt. Alte, abgebrochene Tempfiles
    koennen nach 24 Stunden entfernt werden; laufende Jobs bleiben sicher.
    Andere Dateien im Verzeichnis (auch fremde PDFs) sind tabu.
    """
    try:
        jetzt = time.time()
        verzeichnis = _cache_dir()
        dateien = []
        gesamt = 0
        with os.scandir(verzeichnis) as eintraege:
            for eintrag in eintraege:
                try:
                    if not eintrag.is_file(follow_symlinks=False):
                        continue
                    info = eintrag.stat(follow_symlinks=False)
                    alter = jetzt - info.st_mtime
                    if _TEMP_DATEI.fullmatch(eintrag.name):
                        if alter > 86400:
                            os.remove(eintrag.path)
                        continue
                    if not _CACHE_DATEI.fullmatch(eintrag.name):
                        continue
                    if (info.st_size == 0 or
                            alter > max(0, float(max_tage)) * 86400):
                        os.remove(eintrag.path)
                        continue
                    gesamt += info.st_size
                    dateien.append((info.st_mtime_ns, eintrag.name, eintrag.path, info.st_size))
                except OSError:
                    continue
        dateien.sort(reverse=True)  # neueste Dateien zuerst
        max_bytes = max(0, int(maximal_bytes))
        max_files = max(0, int(maximal_dateien))
        behalten_bytes = 0
        behalten_dateien = 0
        for _, _, pfad, groesse in dateien:
            if (behalten_dateien < max_files and
                    behalten_bytes + groesse <= max_bytes):
                behalten_bytes += groesse
                behalten_dateien += 1
                continue
            try:
                os.remove(pfad)
            except OSError:
                continue
    except (OSError, ValueError, TypeError):
        pass
