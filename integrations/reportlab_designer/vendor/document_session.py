"""Document instance editing: independent, revisioned ReportLab snapshot.

Unlike a template, a document session contains an already bound, authorized
record snapshot. It must not modify a system template, query business data, or
run arbitrary Python from the specification.
"""
from __future__ import annotations

from pathlib import Path
from datetime import datetime, timezone
import copy
import json
import os
import tempfile
import uuid

try:
    from .sortware_library import spec_pruefen, VorlagenFehler, Versionskonflikt, _lock
except ImportError:  # isolated desktop with vendor root on PYTHONPATH
    from sortware_library import spec_pruefen, VorlagenFehler, Versionskonflikt, _lock

MAX_BYTES = 5_000_000


def _validate_path(path):
    p = Path(path).expanduser().resolve()
    if p.suffix.lower() != '.json' or not p.name.startswith('beleg-'):
        raise ValueError('Ungültiger Dokument-Editor-Dateiname.')
    return p


def _write(path, data):
    raw = json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    if len(raw) > MAX_BYTES:
        raise ValueError('Dokumentsnapshot zu groß.')
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.editor-', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def neu(datenordner, spec, name='Dokument'):
    """Create a session in Sortware's data directory for a new/edited record."""
    valid = spec_pruefen(copy.deepcopy(spec))
    p = Path(datenordner).expanduser().resolve() / 'vorlagen' / 'reportlab_dokument_editor' / ('beleg-' + uuid.uuid4().hex + '.json')
    _write(p, {'revision': 1, 'name': str(name or 'Dokument')[:160],
               'spec': valid, 'updated': datetime.now(timezone.utc).isoformat()})
    return str(p)


def laden(path):
    p = _validate_path(path)
    if not p.is_file() or p.stat().st_size > MAX_BYTES:
        raise FileNotFoundError('Dokument-Editor-Snapshot fehlt oder ist zu groß.')
    obj = json.loads(p.read_text(encoding='utf-8'))
    if not isinstance(obj, dict) or not isinstance(obj.get('spec'), dict):
        raise ValueError('Ungültiger Dokument-Editor-Snapshot.')
    return obj


def _struktur(spec):
    items = []
    def visit(nodes):
        for node in nodes:
            items.append((str(node.get('id', '')),str(node.get('type', ''))))
            visit(node.get('children') or [])
    visit(spec.get('story') or [])
    for group in ('all','first','later'):
        visit((spec.get('decorations') or {}).get(group) or [])
    return sorted(items)


def speichern(path, spec, erwartet):
    p = _validate_path(path)
    valid = spec_pruefen(copy.deepcopy(spec))
    with _lock(p.parent):
        old = laden(p)
        if int(old['revision']) != int(erwartet):
            raise Versionskonflikt('Das Dokument wurde inzwischen geändert. Bitte erneut laden.')
        obj = {'revision': int(erwartet) + 1, 'name': old.get('name', 'Dokument'),
               'spec': valid, 'updated': datetime.now(timezone.utc).isoformat()}
        _write(p, obj)
        return obj


def host_info(path):
    p=_validate_path(path).with_suffix('.host.json')
    return json.loads(p.read_text(encoding='utf-8')) if p.is_file() else None


def host_configure(path, number, tabs, embedded=False, *, contract_clauses=False,
                   contract_fields=None, contract_bindings=None,
                   document_fields=None, document_bindings=None):
    laden(path)
    info = {"number": str(number), "tabs": list(tabs), "embedded": bool(embedded)}
    if contract_clauses:
        info["contractClauses"] = True
        if contract_fields is not None:
            info["contractFields"] = contract_fields
        if contract_bindings is not None:
            info["contractBindings"] = contract_bindings
    if document_fields is not None:
        info["documentFields"] = document_fields
    if document_bindings is not None:
        info["documentBindings"] = document_bindings
    _write(_validate_path(path).with_suffix(".host.json"), info)


def _host_action_allowed(info, action):
    if not info or not isinstance(action, str):
        return False
    if action.startswith("document-field:"):
        key = action.split(":", 1)[1]
        return bool(any(field.get("key") == key for field in info.get("documentFields") or []))
    if action.startswith("contract-field:"):
        key = action.split(":", 1)[1]
        return bool(info.get("contractClauses") and
                    any(field.get("key") == key for field in info.get("contractFields") or []))
    return action in ["create", "sync", "cancel", "output-formats"] + [
        "tab:" + tab for tab in info.get("tabs", [])]


def host_request(path, action, *, fields=None, revision=None):
    info = host_info(path) or {}
    if fields is not None or revision is not None or not _host_action_allowed(info, action):
        raise ValueError("Diese Sortware-Aktion ist nicht verfügbar.")
    target = _validate_path(path).with_suffix(".action.json")
    with _lock(target.parent):
        if target.is_file():
            raise ValueError("Eine andere Aktion ist noch offen. Bitte versuche es gleich erneut.")
        _write(target, {"action": action})


def host_consume(path):
    p = _validate_path(path).with_suffix(".action.json")
    if not p.is_file():
        return None
    with _lock(p.parent):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        p.unlink(missing_ok=True)
    action = data.get("action")
    if isinstance(action, str) and _host_action_allowed(host_info(path) or {}, action):
        return action
    return None


def host_update(path, spec, expected):
    """Only the trusted Sortware host may add/remove generated hotel blocks."""
    p=_validate_path(path)
    valid=spec_pruefen(copy.deepcopy(spec))
    with _lock(p.parent):
        old=laden(p)
        if old['revision']!=expected:raise Versionskonflikt('Dokument wurde inzwischen geändert.')
        old.update(spec=valid,revision=expected+1)
        _write(p,old)


def host_completed(path, number):
    info=host_info(path)
    if info:
        info['created']=str(number)
        _write(_validate_path(path).with_suffix('.host.json'),info)
