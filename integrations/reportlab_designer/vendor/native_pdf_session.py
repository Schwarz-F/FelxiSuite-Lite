"""Document-specific editing of an existing *native* ReportLab PDF.

Unlike JSON designer templates, a Python-generated PDF has no corresponding
editable ReportLab specification. Keep the original PDF bytes, allowing the
independent desktop editor to modify a copy without silently changing the
invoice layout. The path never points to the application installation tree.

No Qt and no native invoice, cash-register or TSE builder imports here.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import base64
import hashlib
import json
import os
from pathlib import Path
import tempfile
import uuid

MAX_PDF_BYTES = 12_000_000
_SESSION_NAME = 'beleg-'


def _utc():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _pdf_valid(pdf):
    pdf = bytes(pdf)
    if not pdf.startswith(b'%PDF-') or len(pdf) > MAX_PDF_BYTES:
        raise ValueError('Das Dokument ist kein unterstütztes PDF (maximal 12 MB).')
    return pdf


def _path(path):
    p = Path(path).expanduser().resolve()
    if (p.suffix.lower() != '.json' or not p.name.startswith(_SESSION_NAME)
            or p.parent.name != 'reportlab_original_dokumente'):
        raise ValueError('Ungültiger Dokument-Editor-Sitzungspfad.')
    return p


def _atomic(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix='.original-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'wb') as dest:
            dest.write(raw)
            dest.flush()
            os.fsync(dest.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


@contextmanager
def _lock(directory):
    """Lock short independent-application save operations on both platforms."""
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / '.original.lock').open('a+b') as handle:
        handle.seek(0)
        if not handle.read(1):
            handle.seek(0)
            handle.write(b'0')
            handle.flush()
        handle.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == 'nt':
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def neu(datenordner, original_pdf, name='Dokument'):
    """Freeze actual, already-rendered Sortware PDF; no re-layout occurs."""
    raw = _pdf_valid(original_pdf)
    dir_ = (Path(datenordner).expanduser().resolve() / 'vorlagen'
            / 'reportlab_original_dokumente')
    p = dir_ / (_SESSION_NAME + uuid.uuid4().hex + '.json')
    info = {'version': 1, 'revision': 1, 'name': str(name or 'Dokument')[:160],
            'original_sha256': hashlib.sha256(raw).hexdigest(),
            'updated': _utc()}
    with _lock(dir_):
        _atomic(p.with_suffix('.pdf'), raw)
        _atomic(p, json.dumps(info, ensure_ascii=False).encode('utf-8'))
    return str(p)


def laden(path):
    p = _path(path)
    info = json.loads(p.read_text(encoding='utf-8'))
    if info.get('version') != 1 or not isinstance(info.get('revision'), int):
        raise ValueError('Ungültiger Originaldokument-Snapshot.')
    _pdf_valid(p.with_suffix('.pdf').read_bytes())
    return info


def pdf_bytes(path):
    p = _path(path)
    laden(p)
    return _pdf_valid(p.with_suffix('.pdf').read_bytes())


def speichern(path, pdf, erwartet):
    p = _path(path)
    raw = _pdf_valid(pdf)
    with _lock(p.parent):
        info = laden(p)
        if int(info['revision']) != int(erwartet):
            raise ValueError('Das Dokument wurde inzwischen geändert. Bitte neu öffnen.')
        # The document is never converted into a different designer template.
        info['revision'] += 1
        info['updated'] = _utc()
        _atomic(p.with_suffix('.pdf'), raw)
        _atomic(p, json.dumps(info, ensure_ascii=False).encode('utf-8'))
        return info


def record_pdf(record):
    """Read an embedded PDF for normal non-cash invoices. Returns None if absent."""
    raw = (record or {}).get('reportlab_original_pdf')
    if not raw:
        return None
    if isinstance(raw, str):
        try:
            raw = base64.b64decode(raw, validate=True)
        except (ValueError, base64.binascii.Error) as e:
            raise ValueError('Gespeicherte Original-PDF-Daten sind beschädigt.') from e
    return _pdf_valid(raw)
