"""Allowlisted diagnostic reports; never attach source lines, logs, or local data."""
from __future__ import annotations

import ast
import base64
import hashlib
from io import BytesIO
import zipfile
from urllib.parse import quote
from collections import deque
from functools import lru_cache
import logging
from pathlib import Path
import platform
import re
import struct
import sys
import threading
import tokenize
from time import monotonic
from uuid import UUID, uuid4

import httpx

from core import token_zugriff

ISSUE_REPO = 'Schwarz-F/FelxiSuite-Lite-Fehler'
_PAT = token_zugriff.ISSUE_PAT
ROOT = Path(__file__).resolve().parents[1]
AREAS = frozenset({
    'Anwendung', 'Anmeldung', 'Dashboard', 'Aufträge', 'Dokumente', 'Kunden',
    'Artikelverwaltung', 'Kasse', 'Kassenverwaltung', 'Warenwirtschaft', 'Reports',
    'Bondruck', 'Personal', 'Dokumente und Vorlagen', 'Einstellungen',
})
ERROR_TYPES = frozenset({
    'Anwendungsfehler', 'AssertionError', 'AttributeError', 'FileNotFoundError',
    'IndexError', 'KeyError', 'OSError', 'PermissionError', 'RuntimeError',
    'TimeoutError', 'TypeError', 'ValueError', 'ZeroDivisionError',
})
_FRAME = re.compile(r'(?:app|main|settings|personal|reports|warenwirtschaft|'
                    r'(?:application|bon|core|documents|domain|integrations|pdfs|pos|'
                    r'repositories|services|tabs|ui|wws)/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+)'
                    r'\.py:[1-9][0-9]{0,6}', re.ASCII)
_FIELDS = {'report_id', 'schema', 'version', 'os', 'python', 'qt', 'area', 'steps', 'error', 'description'}
_FIELDS_V2 = _FIELDS | {'architecture', 'python_bits', 'actions', 'error_area'}
_FIELDS_V4 = _FIELDS_V2 | {"core_fingerprint_v1"}
_FIELDS_FEATURE = {'schema', 'kind', 'report_id', 'version', 'area', 'description'}
_ARCHITECTURES = {
    'amd64': 'x86_64', 'x86_64': 'x86_64', 'x64': 'x86_64',
    'x86': 'x86', 'i386': 'x86', 'i486': 'x86', 'i586': 'x86', 'i686': 'x86',
    'aarch64': 'ARM64', 'arm64': 'ARM64', 'armv7l': 'ARM', 'armv8l': 'ARM', 'arm': 'ARM',
    'riscv64': 'RISC-V64',
}
ACTIONS = frozenset({
    'Firmenprofil gewechselt', 'Oberflächenmodus gewechselt', 'Artikelstamm geöffnet',
    'Dokumentbereich geöffnet', 'Belegstorno aufgerufen', 'Mahnung aufgerufen',
    'Fehlerdialog angezeigt',
})
_ERROR_CATEGORY = {
    'FileNotFoundError': 'Datei oder Ordner fehlt', 'PermissionError': 'Zugriff verweigert',
    'OSError': 'Ein-/Ausgabe', 'TimeoutError': 'Zeitüberschreitung',
    'AssertionError': 'Interne Prüfung', 'RuntimeError': 'Laufzeitstatus',
    'AttributeError': 'Objektzugriff', 'KeyError': 'Datenfeld fehlt', 'IndexError': 'Indexzugriff',
    'ValueError': 'Datenwert', 'TypeError': 'Datentyp', 'ZeroDivisionError': 'Berechnung',
}
_FUNCTION = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,79}', re.ASCII)
_ERROR_TTL = 900
_SEMVER = re.compile(r'\d{1,4}\.\d{1,4}\.\d{1,4}(?:(?:-beta\.|-rc\.|[ab]|rc)\d{1,5})?', re.ASCII)
_OS = re.compile(r'(?:Windows|Darwin|Linux|Unbekannt)(?: [0-9]{1,6}(?:\.[0-9]{1,6}){0,3})?', re.ASCII)
_REDACTIONS = (
    (re.compile(r'(?i)https?://\S+'), '[Link entfernt]'),
    (re.compile(r'[\w.+%-]+@[\w.-]+\.[A-Za-z]{2,}'), '[E-Mail entfernt]'),
    (re.compile(r'(?i)(?:[A-Z]:[\\/]|\\\\|/(?:Users|home|tmp|private|var|etc|mnt)/)[^\r\n,;]*'), '[Pfad entfernt]'),
    (re.compile(r'\b(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{15,}\b'), '[Token entfernt]'),
    (re.compile(r'(?i)\b(?:passwort|password|api[ _-]?key|token|secret)\s*[:=]\s*\S+'),
     '[Zugangsdaten entfernt]'),
    (re.compile(r'(?is)-----BEGIN [^-]+PRIVATE KEY-----.*?(?:-----END [^-]+PRIVATE KEY-----|$)'),
     '[Schlüssel entfernt]'),
    (re.compile(r'\b[A-Z]{2}\s*\d{2}(?:\s*[A-Z0-9]){11,30}\b'), '[Zahlungsdaten entfernt]'),
)

_lock = threading.Lock()
_steps = deque(maxlen=10)
_actions = deque(maxlen=12)
_error = ()
_error_area = ''
_error_at = 0.0
_installed = False


def record_area(titel):
    if titel == 'Dokumente & Vorlagen':
        titel = 'Dokumente und Vorlagen'
    if not isinstance(titel, str) or titel not in AREAS:
        return
    with _lock:
        if not _steps or _steps[-1] != titel:
            _steps.append(titel)


def record_action(action):
    if not isinstance(action, str) or action not in ACTIONS:
        return
    with _lock:
        if not _actions or _actions[-1] != action:
            _actions.append(action)


def reset_diagnostics():
    global _error, _error_area, _error_at
    with _lock:
        _steps.clear()
        _actions.clear()
        _error = ()
        _error_area = ''
        _error_at = 0.0


@lru_cache(maxsize=128)
def _source_functions(filename):
    # Only use identifiers declared in shipped source. Dynamically assembled
    # Python function names and paths outside this source tree are not data.
    try:
        filename = filename.resolve(strict=True)
        if not filename.is_relative_to(ROOT) or filename.stat().st_size > 1_000_000:
            return frozenset()
        with tokenize.open(filename) as source:
            tree = ast.parse(source.read(1_000_001))
    except (OSError, UnicodeError, SyntaxError, ValueError, RecursionError):
        return frozenset()
    return frozenset(node.name for node in ast.walk(tree)
                     if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)))


def _valid_frame(value, *, functions=False):
    if not isinstance(value, str) or len(value) > 220:
        return False
    frame, sep, suffix = value.partition(' (')
    if not _FRAME.fullmatch(frame):
        return False
    if not sep:
        return True
    if not functions or not suffix.endswith(')') or not _FUNCTION.fullmatch(suffix[:-1]):
        return False
    filename = ROOT / frame.rsplit(':', 1)[0]
    return suffix[:-1] in _source_functions(filename)


def record_exception(exc_type, tb):
    """Capture vetted project paths, source function names, and a fixed error type."""
    global _error, _error_area, _error_at
    name = exc_type.__name__
    if name not in ERROR_TYPES:
        name = 'Anwendungsfehler'
    with _lock:
        area = _steps[-1] if _steps else 'Anwendung'
    frames = deque(maxlen=12)
    while tb is not None:
        code = tb.tb_frame.f_code
        filename = Path(code.co_filename)
        if filename.is_absolute() and filename.is_relative_to(ROOT):
            line = f'{filename.relative_to(ROOT).as_posix()}:{tb.tb_lineno}'
            if len(line) <= 220 and _FRAME.fullmatch(line):
                function = code.co_name
                annotated = f'{line} ({function})'
                if _FUNCTION.fullmatch(function) and _valid_frame(annotated, functions=True):
                    line = annotated
                frames.append(line)
        tb = tb.tb_next
    with _lock:
        _error = (name, *frames)
        _error_area = area
        _error_at = monotonic()


class _DiagnosticsHandler(logging.Handler):
    def emit(self, record):
        if record.exc_info and record.exc_info[0] is not None:
            record_exception(record.exc_info[0], record.exc_info[2])


def install_diagnostics():
    global _installed
    if _installed:
        return
    _installed = True
    previous = sys.excepthook
    previous_thread = threading.excepthook

    def unhandled(typ, value, tb):
        try:
            record_exception(typ, tb)
        finally:
            previous(typ, value, tb)

    def thread_unhandled(args):
        try:
            record_exception(args.exc_type, args.exc_traceback)
        finally:
            previous_thread(args)

    sys.excepthook = unhandled
    threading.excepthook = thread_unhandled
    handler = _DiagnosticsHandler(logging.ERROR)
    for name in ('sortware.dokumenterstellung', 'app'):
        logging.getLogger(name).addHandler(handler)


def _redact(description):
    description = ''.join(c for c in description if c in '\n\t' or c.isprintable())
    for pattern, replacement in _REDACTIONS:
        description = pattern.sub(replacement, description)
    return description.strip()[:2000]


def validate_report(payload):
    if not isinstance(payload, dict):
        raise ValueError('Ungültige Berichtsfelder')
    schema = payload.get('schema')
    if type(schema) is not int or schema not in (1, 2, 3, 4):
        raise ValueError('Ungültige Berichts-Version')
    if set(payload) != {1: _FIELDS, 2: _FIELDS_V2, 3: _FIELDS_FEATURE, 4: _FIELDS_V4}[schema]:
        raise ValueError('Ungültige Berichtsfelder')
    ident = payload['report_id']
    if not isinstance(ident, str) or len(ident) != 36:
        raise ValueError('Ungültige Berichts-ID')
    u = UUID(ident)
    if u.version != 4 or str(u) != ident:
        raise ValueError('Ungültige Berichts-ID')
    version, area = payload['version'], payload['area']
    if not isinstance(version, str) or len(version) > 40 or not _SEMVER.fullmatch(version):
        raise ValueError('Ungültige Versions- oder Systemangabe')
    if not isinstance(area, str) or area not in AREAS:
        raise ValueError('Ungültige Programmbereiche')
    description = payload['description']
    if not isinstance(description, str) or len(description) > 2000:
        raise ValueError('Die Beschreibung darf höchstens 2.000 Zeichen enthalten.')
    description = _redact(description)
    if schema == 3:
        if payload['kind'] != 'feature':
            raise ValueError('Ungültige Ticketart')
        return {**payload, 'description': description}
    if schema == 4:
        value = payload["core_fingerprint_v1"]
        if not isinstance(value, str) or (value and not re.fullmatch(r"[0-9a-f]{64}", value, re.ASCII)):
            raise ValueError("Invalid core fingerprint")
    if schema in (2, 4):
        architecture = payload['architecture']
        bits = payload['python_bits']
        actions = payload['actions']
        error_area = payload['error_area']
        if (not isinstance(architecture, str)
                or architecture not in set(_ARCHITECTURES.values()) | {'Unbekannt'}
                or type(bits) is not int or bits not in (32, 64)):
            raise ValueError('Ungültige Rechnerarchitektur')
        if (not isinstance(actions, list) or len(actions) > 12
                or any(not isinstance(action, str) or action not in ACTIONS for action in actions)):
            raise ValueError('Ungültige lokale Diagnoseschritte')
        if not isinstance(error_area, str) or (error_area and error_area not in AREAS):
            raise ValueError('Ungültiger Fehlerbereich')
    for key in ('os', 'python', 'qt'):
        val = payload[key]
        if not isinstance(val, str) or len(val) > 40 or not (_OS if key == 'os' else _SEMVER).fullmatch(val):
            raise ValueError('Ungültige Versions- oder Systemangabe')
    steps = payload['steps']
    if (not isinstance(steps, list)
            or len(steps) > 10 or any(not isinstance(s, str) or s not in AREAS for s in steps)):
        raise ValueError('Ungültige Programmbereiche')
    error = payload['error']
    if (not isinstance(error, list) or len(error) > 13 or (error and
            (not isinstance(error[0], str) or error[0] not in ERROR_TYPES
             or any(not _valid_frame(s, functions=schema in (2, 4)) for s in error[1:])))):
        raise ValueError('Ungültige Fehlerdiagnose')
    if schema in (2, 4) and bool(error) != bool(payload['error_area']):
        raise ValueError('Ungültiger Fehlerbereich')
    return {**payload, 'description': description}


def feature_draft(version, *, area=None):
    if area is None:
        with _lock:
            area = _steps[-1] if _steps else 'Anwendung'
    return validate_report({'schema': 3, 'kind': 'feature', 'report_id': str(uuid4()),
                            'version': version, 'area': area, 'description': ''})


def draft(version, qt, *, include_build=False):
    name = platform.system()
    if name not in {'Windows', 'Linux', 'Darwin'}:
        name = 'Unbekannt'
    release = re.match(r'\d{1,6}(?:\.\d{1,6}){0,3}', platform.version() if name == 'Windows' else platform.release())
    with _lock:
        steps, actions = list(_steps), list(_actions)
        recent = bool(_error) and monotonic() - _error_at < _ERROR_TTL
        error, error_area = (list(_error), _error_area) if recent else ([], '')
    architecture = _ARCHITECTURES.get(platform.machine().lower(), 'Unbekannt')
    result = {
        'schema': 2, 'report_id': str(uuid4()), 'version': version,
        'architecture': architecture, 'python_bits': struct.calcsize('P') * 8,
        'actions': actions, 'error_area': error_area,
        'qt': qt, 'python': platform.python_version(),
        'os': f'{name} {release[0]}' if release else name,
        'area': steps[-1] if steps else 'Anwendung', 'steps': steps, 'error': error,
        'description': '',
    }
    if include_build:
        from core.build_identity import installed
        result.update(schema=4, core_fingerprint_v1=installed())
    return validate_report(result)


def ticket_token(session):
    return token_zugriff.get_token('github_issue_token', session)


def set_ticket_token(session, value):
    token_zugriff.set_token('github_issue_token', value, session)


def _report_sections(report):
    if report.get('kind') == 'feature':
        return (
            ('Funktionswunsch', [f"Bericht: {report['report_id']}",
                                 f"FelxiSuite: {report['version']}",
                                 f"Bereich: {report['area']}"]),
            ('Beschreibung', [report['description']] if report['description'] else []),
        )
    environment = ["Ticketart: Fehlermeldung",
                   f"Bericht: {report['report_id']}", f"FelxiSuite: {report['version']}",
                   f"Betriebssystem: {report['os']}", f"Python: {report['python']}",
                   f"Qt: {report['qt']}", f"Bereich zum Meldezeitpunkt: {report['area']}"]
    if report['schema'] == 4:
        environment.append("Kern-Fingerprint v1: " + (report['core_fingerprint_v1'] or "Nicht ermittelbar"))
    if report['schema'] in (2, 4):
        environment.append(f"Rechnerarchitektur: {report['architecture']} · Python {report['python_bits']}-Bit")
    diagnosis = []
    error = report['error']
    if error:
        diagnosis.extend([f"Fehlertyp: {error[0]}",
                          f"Kategorie: {_ERROR_CATEGORY.get(error[0], 'Allgemeiner Anwendungsfehler')}"])
        if report.get('error_area'):
            diagnosis.append(f"Bereich beim Fehler: {report['error_area']}")
        if len(error) > 1:
            diagnosis.extend([f"Letzte Stelle im App-Code: {error[-1]}",
                              'Aufrufkette (Projektdateien):', *error[1:]])
    return (
        ('Umgebung', environment),
        ('Letzte Programmwechsel', report['steps']),
        ('Letzte lokale Aktionen (ohne Eingabewerte)', report.get('actions', [])),
        ('Bereinigte Fehlerdiagnose', diagnosis),
        ('Beschreibung', [report['description']] if report['description'] else []),
    )


def report_text(payload):
    return '\n\n'.join(title + '\n' + ('\n'.join(lines) or '(keine)')
                       for title, lines in _report_sections(validate_report(payload))) + '\n'


def comment_markdown(text):
    """Plain, wrapping GitHub paragraphs without raw HTML or active mentions."""
    paragraphs = []
    current = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            current.append(stripped)
        elif current:
            paragraphs.append(' '.join(current))
            current = []
    if current:
        paragraphs.append(' '.join(current))

    def escape(value):
        value = value.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('@', '＠')
        return ''.join(('\\' + ch) if ch in '\\[]*_`~!#|' else ch for ch in value)

    return '\n\n'.join(escape(paragraph) for paragraph in paragraphs)


def _issue_body(report):
    sections = []
    for title, lines in _report_sections(report):
        if title == 'Beschreibung':
            body = comment_markdown(lines[0]) if lines else '(keine)'
        else:
            body = '\n'.join('- ' + comment_markdown(value) for value in lines) or '(keine)'
        sections.append('### ' + title + '\n\n' + body)
    return '\n\n'.join(sections) + '\n'


# A bounded, single-file bundle prevents partial collections of individual uploads.
# GitHub Contents has no transaction shared with the Issues endpoint. Keep a
# stable report UUID and exact bundle on retry; never overwrite existing bytes.
ATTACHMENT_TOTAL_LIMIT = 25_000_000
ATTACHMENT_SUFFIXES = frozenset({'.png', '.jpg', '.jpeg', '.webp', '.pdf', '.txt',
    '.md', '.csv', '.tsv', '.json', '.zip', '.docx', '.xlsx', '.pptx', '.odt',
    '.ods', '.odp', '.rtf', '.mp4', '.mov', '.webm'})


def attachment_bundle(entries):
    """Produce a deterministic ZIP without local paths or source file metadata."""
    if not isinstance(entries, (tuple, list)) or not 1 <= len(entries) <= 8:
        raise ValueError('Ungültige Anzahl Ticket-Anhänge.')
    total = 0
    out = BytesIO()
    with zipfile.ZipFile(out, 'w', compression=zipfile.ZIP_STORED) as archive:
        for index, (name, data) in enumerate(entries, 1):
            suffix = Path(name).suffix.lower()
            if (not isinstance(name, str) or Path(name).name != name or '/' in name
                    or chr(92) in name or suffix not in ATTACHMENT_SUFFIXES
                    or not isinstance(data, bytes) or not data):
                raise ValueError('Ungültiger Ticket-Anhang.')
            limit = 10_000_000 if suffix in ('.png', '.jpg', '.jpeg', '.webp', '.mp4', '.mov', '.webm') else ATTACHMENT_TOTAL_LIMIT
            total += len(data)
            if len(data) > limit or total > ATTACHMENT_TOTAL_LIMIT:
                raise ValueError('Ticket-Anhänge dürfen zusammen höchstens 25 MB umfassen (Bilder/Videos je 10 MB).')
            # Keep names helpful but remove unsafe punctuation and bound their length.
            safe = re.sub(r'[^A-Za-z0-9._-]', '_', Path(name).stem)[:80] or 'Datei'
            entry = zipfile.ZipInfo(f'{index:02d}-{safe}{suffix}', date_time=(1980, 1, 1, 0, 0, 0))
            archive.writestr(entry, data)
    return out.getvalue()


class AttachmentAccessDenied(RuntimeError):
    """GitHub explicitly denied attachment access, without a new issue POST."""


class AttachmentStatusUnknown(RuntimeError):
    """An archive may have been stored; allow only an exact retransmission."""


def _store_attachment_bundle(client, path, report, meta, bundle):
    branch = meta.get('default_branch')
    if not isinstance(branch, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,199}', branch) or '..' in branch or branch.endswith('/'):
        raise RuntimeError('GitHub hat keinen unterstützten Zielbranch bestätigt. Es wurde kein Ticket angelegt.')
    if not isinstance(bundle, bytes) or not 1 <= len(bundle) <= ATTACHMENT_TOTAL_LIMIT + 10_000:
        raise ValueError('Ungültiges Ticket-Anhangspaket.')
    relative = 'ticket-anhaenge/' + report['report_id'] + '/Anhaenge.zip'
    endpoint = path + '/contents/' + relative
    # Git blob identity, not a weakening of the authenticated transport.
    sha = hashlib.sha1(f'blob {len(bundle)}'.encode() + bytes([0]) + bundle, usedforsecurity=False).hexdigest()
    integrity = hashlib.sha256(bundle).hexdigest()
    unknown = ('GitHub hat die Speicherung des Anhangspakets nicht bestätigt. Kein Ticket wurde angelegt. '
               'Nur dieselbe Auswahl erneut senden; bereits gespeicherte Dateien werden nicht überschrieben.')
    def confirmed(data):
        return (isinstance(data, dict) and data.get('type') == 'file'
                and data.get('path') == relative and data.get('sha') == sha
                and data.get('size') == len(bundle))
    try:
        existing = client.get(endpoint, params={'ref': branch})
    except httpx.RequestError:
        raise AttachmentStatusUnknown(unknown) from None
    if existing.status_code == 200:
        try:
            ok = confirmed(existing.json())
        except ValueError:
            ok = False
        if not ok:
            raise AttachmentStatusUnknown('Ein anderes Anhangspaket existiert bereits zu dieser Berichts-ID. Kein Ticket angelegt; nichts überschrieben.')
    elif existing.status_code == 404:
        try:
            written = client.put(endpoint, json={'message': 'Support-Anhänge ' + report['report_id'],
                'branch': branch, 'content': base64.b64encode(bundle).decode('ascii')})
        except httpx.RequestError:
            raise AttachmentStatusUnknown(unknown) from None
        if written.status_code in (401, 403, 404):
            raise AttachmentAccessDenied('Anhang nicht übertragen. Für automatischen Versand benötigt der Fehler-Token zusätzlich Contents: Read and write nur im privaten Fehler-Repo. Kein Ticket angelegt.')
        if written.status_code != 201:
            raise AttachmentStatusUnknown(unknown)
        try:
            ok = confirmed(written.json().get('content'))
        except (ValueError, AttributeError):
            ok = False
        if not ok:
            raise AttachmentStatusUnknown(unknown)
        # Read back from the target branch, rather than trusting a transient PUT receipt.
        try:
            check = client.get(endpoint, params={'ref': branch})
            ok = check.status_code == 200 and confirmed(check.json())
        except (httpx.RequestError, ValueError):
            ok = False
        if not ok:
            raise AttachmentStatusUnknown(unknown)
    elif existing.status_code in (401, 403):
        raise AttachmentAccessDenied('Kein Zugriff auf private Anhänge. Der Fehler-Token benötigt Contents: Read and write. Kein Ticket angelegt.')
    else:
        raise AttachmentStatusUnknown(unknown)
    link = f'https://github.com/{ISSUE_REPO}/blob/{quote(branch, safe="")}/{relative}'
    return ('\n### Anhänge\n\n- [Anhangspaket öffnen (privates Repository, ZIP)](' + link + ')\n'
            '- SHA-256: ' + integrity + '\n')


class IssueStatusUnknown(RuntimeError):
    """The POST might have succeeded; do not retry automatically."""


def _github_problem(status):
    if status == 401:
        return 'GitHub hat den Fehler-Token abgelehnt. Bitte unter Einstellungen → Zugangsdaten prüfen.'
    if status == 404:
        return 'Das private Fehler-Repo ist mit diesem Token nicht erreichbar. Bitte Repo-Freigabe prüfen.'
    if status == 429:
        return 'GitHub begrenzt gerade die Anfragen. Bitte später erneut versuchen.'
    if status == 403:
        return 'GitHub verweigert den Zugriff. Bitte Tokenrechte prüfen oder bei einem Anfragelimit später erneut versuchen.'
    return f'GitHub hat die Anfrage abgelehnt (HTTP {status}).'


def send(payload, token, *, attachments=None):
    report = validate_report(payload)
    feature = report.get('kind') == 'feature'
    if feature and not report['description']:
        raise ValueError('Bitte beschreibe den gewünschten Funktionswunsch.')
    art = 'Funktionswunsch' if feature else 'Fehlermeldung'
    if not isinstance(token, str) or not _PAT.fullmatch(token):
        raise ValueError('Unter Einstellungen → Zugangsdaten fehlt ein gültiger persönlicher Fehler-Token.')
    # The target is fixed, not a configurable URL. Never follow redirects or
    # include credentials or GitHub error bodies in UI errors.
    headers = {'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json',
               'X-GitHub-Api-Version': '2022-11-28'}
    uncertain = ('GitHub hat die Ticketnummer nicht bestätigt. Bitte vor einem neuen Versuch '
                 'im privaten Repo nach der Berichts-ID suchen.')
    with httpx.Client(base_url='https://api.github.com', headers=headers, timeout=16,
                      follow_redirects=False, trust_env=False) as client:
        path = '/repos/' + ISSUE_REPO
        try:
            repo = client.get(path)
        except httpx.RequestError:
            raise RuntimeError('GitHub ist nicht erreichbar. Es wurde kein Bericht übertragen.') from None
        if repo.status_code != 200:
            raise RuntimeError(_github_problem(repo.status_code))
        try:
            meta = repo.json()
        except ValueError:
            raise RuntimeError('GitHub hat die Repository-Eigenschaften nicht bestätigt.') from None
        if (not isinstance(meta, dict) or meta.get('private') is not True
                or meta.get('visibility') != 'private' or meta.get('has_issues') is not True
                or str(meta.get('full_name', '')).casefold() != ISSUE_REPO.casefold()):
            raise RuntimeError('Das Ziel ist kein bestätigtes privates Repo mit aktiven Issues. '
                               'Es wurde kein Bericht übertragen.')
        appendix = ''
        if attachments is not None:
            appendix = _store_attachment_bundle(client, path, report, meta, attachments)
        try:
            response = client.post(path + '/issues', json={
                'title': f"{art}: FelxiSuite Lite {report['version']} · {report['area']}",
                'body': _issue_body(report) + appendix,
            })
        except httpx.RequestError:
            raise IssueStatusUnknown(uncertain) from None
        if response.status_code >= 500:
            raise IssueStatusUnknown(uncertain)
        if response.status_code != 201:
            raise RuntimeError(_github_problem(response.status_code) + (
                " Das Anhangspaket wurde bereits privat gespeichert, aber kein Ticket angelegt. "
                "Bei erneutem Senden bleibt dieselbe Berichts-ID erhalten." if appendix else ""))
        try:
            number = response.json()['number']
        except (ValueError, KeyError, TypeError):
            raise IssueStatusUnknown(uncertain) from None
        if type(number) is not int or number < 1:
            raise IssueStatusUnknown(uncertain)
        return number
