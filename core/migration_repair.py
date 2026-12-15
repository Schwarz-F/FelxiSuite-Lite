"""Prüf- und Reparaturmodell für die einmalige Übernahme von Altdaten.

Alle Korrekturen sind zunächst ausschließlich im Arbeitsspeicher. Erst der
reguläre, transaktionale SQLite-Import übernimmt die angepassten Werte. Die
alten Dateien/SQLite-Tabellen werden vorher gesichert und niemals editiert.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from collections import Counter
from hashlib import sha256
from copy import deepcopy
import json
import sqlite3
import uuid

from core import relational_store as store


def _strict_json(text):
    def invalid_constant(value):
        raise ValueError(f'Ungültiger JSON-Zahlenwert: {value}')
    return json.loads(text, parse_constant=invalid_constant)


def _fingerprint(text):
    return sha256(text.encode('utf-8')).hexdigest()


def _serialize(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False)


@dataclass
class MigrationSource:
    origin: str                   # eindeutige Kennung der unveränderten Altquelle
    key: str                      # kanonischer neuer SQL-Schlüssel
    text: str                     # JSON-Darstellung auch bei beschädigtem JSON
    original_hash: str            # Fingerabdruck zur Prüfung vor dem Import
    data: object = None
    parse_error: str = ''
    edited: bool = False


@dataclass(frozen=True)
class MigrationIssue:
    code: str
    origin: str
    key: str
    section: str
    index: int
    message: str
    stable_id: str = ''
    previous_index: int = -1


@dataclass
class MigrationFixes:
    """Vom Anwender bestätigte, noch nicht persistierte Anpassungen."""
    fingerprints: dict[str, str]
    edits: dict[str, object]
    renames: dict[str, str]


@dataclass
class MigrationReport:
    sources: list[MigrationSource]
    errors: list[MigrationIssue] = field(default_factory=list)

    def __post_init__(self):
        self.refresh()

    def source(self, origin):
        return next(s for s in self.sources if s.origin == origin)

    def refresh(self):
        issues = []
        names = {}
        for source in self.sources:
            if source.key in names:
                issues.append(MigrationIssue('source', source.origin, source.key, '', -1,
                           f'Doppelte Datenquelle „{source.key}“ (bereits in {names[source.key]})'))
            else:
                names[source.key] = source.origin
            if source.parse_error:
                issues.append(MigrationIssue('json', source.origin, source.key, '', -1,
                                             'Ungültiges JSON: ' + source.parse_error))
                continue
            try:
                _serialize(source.data)
            except (TypeError, ValueError) as exc:
                issues.append(MigrationIssue('value', source.origin, source.key, '', -1,
                                             f'Nicht speicherbarer Inhalt: {exc}'))
                continue
            if not isinstance(source.data, dict):
                continue
            for section in store.COLLECTIONS.get(Path(source.key).name, ()):
                records = source.data.get(section)
                if not isinstance(records, list):
                    continue
                seen = {}
                for i, record in enumerate(records):
                    if not isinstance(record, dict):
                        continue
                    key = store._stable_id(record)
                    if key is not None:
                        if key in seen:
                            display = store._name(record) or store._reference(record) or 'ohne Bezeichnung'
                            issues.append(MigrationIssue('id', source.origin, source.key,
                              section, i, f'Doppelte ID „{key}“ in Datensatz {i+1} ({display}), '
                              f'bereits in Datensatz {seen[key]+1}', key, seen[key]))
                        else:
                            seen[key] = i
        self.errors = issues
        return issues

    def set_id(self, origin, section, index, new_id):
        source = self.source(origin)
        if not isinstance(source.data, dict) or not isinstance(source.data.get(section), list):
            raise ValueError('Sammlung nicht gefunden')
        record = source.data[section][index]
        if not isinstance(record, dict):
            raise ValueError('Datensatz ist kein Objekt')
        if not isinstance(new_id, str) or not new_id.strip():
            raise ValueError('Die neue ID darf nicht leer sein')
        new_id = new_id.strip()
        # Der erste gefüllte Alias wird für die Indexierung verwendet.
        key = next((key for key in ('id', 'uuid', 'uid')
                    if key in record and record[key] is not None and str(record[key]).strip()), 'id')
        for position, other in enumerate(source.data[section]):
            if position != index and isinstance(other, dict) and store._stable_id(other) == new_id:
                raise ValueError('Diese ID wird in dieser Sammlung bereits verwendet')
        record[key] = new_id
        source.edited = True
        self.refresh()

    def auto_fix_ids(self):
        changed = 0
        for issue in list(self.errors):
            if issue.code != 'id':
                continue
            source = self.source(issue.origin)
            values = source.data[issue.section]
            used = {store._stable_id(item) for item in values if isinstance(item, dict)}
            while True:
                candidate = f'{issue.stable_id}-fix-{uuid.uuid4().hex[:12]}'
                if candidate not in used:
                    break
            self.set_id(issue.origin, issue.section, issue.index, candidate)
            changed += 1
        return changed

    def edit_json(self, origin, raw):
        value = _strict_json(raw)
        _serialize(value)  # verbietet z.B. NaN und nicht speicherbare Inhalte
        source = self.source(origin)
        source.data = value
        source.text = raw
        source.parse_error = ''
        source.edited = True
        self.refresh()

    def rename(self, origin, new_key):
        key = new_key.strip().replace('\\', '/')
        parts = key.split('/')
        if not key or key.endswith('.json') or any(part in ('', '.', '..') for part in parts):
            raise ValueError('Ungültiger SQL-Quellname (ohne .json, keine leeren/relativen Pfadteile)')
        source = self.source(origin)
        source.key = key
        source.edited = True
        self.refresh()

    def fixes(self):
        if self.refresh():
            raise ValueError('Es bestehen noch Migrationskonflikte')
        return MigrationFixes(
            fingerprints={s.origin: s.original_hash for s in self.sources},
            edits={s.origin: deepcopy(s.data) for s in self.sources if s.edited},
            renames={s.origin: s.key for s in self.sources},
        )


def read_sources(root, conn, version):
    """Liest nur den tatsächlich verwendeten Altbestand – ohne SQL-Schreibzugriff."""
    from core import database as db
    sources = []

    def add(origin, name, raw=None, data=None, parse_error='', fingerprint=None):
        key = db._legacy_to_key(name)
        if raw is None:
            raw = _serialize(data)
        fingerprint = fingerprint or _fingerprint(raw)
        if not parse_error and data is None:
            try:
                data = _strict_json(raw)
            except (UnicodeError, ValueError, json.JSONDecodeError) as exc:
                parse_error = str(exc)
        sources.append(MigrationSource(origin, key, raw, fingerprint, data, parse_error))

    if version in (5, 6, 7, 8) and db._has_table(conn, 'data_documents'):
        for (name,) in conn.execute('SELECT path FROM data_documents ORDER BY path'):
            try:
                data = store.read_document(conn, name)
                add('relational:' + name, name, data=data)
            except Exception as exc:
                # Eine defekte v5 Datenstruktur lässt sich nicht blind reparieren.
                add('relational:' + name, name, raw='', parse_error=f'SQL-Datenbaum unlesbar: {exc}')
    elif db._has_table(conn, 'documents'):
        for name, payload in conn.execute('SELECT path,payload FROM documents ORDER BY path'):
            add('documents:' + name, name, raw=payload)
    else:
        for path in db._legacy_files(root):
            rel = path.relative_to(root).as_posix()
            blob = path.read_bytes()
            # Fingerabdruck über Originalbytes inklusive BOM/defekter Zeichen.
            # Dadurch werden auch Änderungen beschädigter Dateien erkannt.
            fingerprint = sha256(blob).hexdigest()
            try:
                raw = blob.decode('utf-8-sig')
                add('json:' + rel, rel, raw=raw, fingerprint=fingerprint)
            except UnicodeError as exc:
                add('json:' + rel, rel, raw=blob.decode('utf-8', errors='replace'),
                    parse_error=f'Kodierungsfehler: {exc}', fingerprint=fingerprint)
    return sources


def inspect_migration():
    """Für den Dialog: prüft die Originalquellen lesend, ohne Migration."""
    from core import database as db
    root = db._root()
    path = Path(db.db_path())
    if path.exists():
        with sqlite3.connect(f'{path.as_uri()}?mode=ro', uri=True, timeout=10) as conn:
            version = None
            if db._has_table(conn, 'meta'):
                row = conn.execute("SELECT value FROM meta WHERE name='relational_schema_version'").fetchone()
                if row:
                    version = int(row[0])
            return MigrationReport(read_sources(root, conn, version))
    # Leere In-memory-DB für die anfänglichen JSON-Quellen.
    with sqlite3.connect(':memory:') as conn:
        return MigrationReport(read_sources(root, conn, None))


def prepare_sources(sources, fixes=None):
    """Verifiziert den Original-Fingerabdruck und liefert neue Importwerte."""
    originals = {source.origin: source for source in sources}
    if fixes is not None:
        if set(fixes.fingerprints) != set(originals):
            raise ValueError('Altdatenquellen haben sich seit der Reparatur geändert; erneut prüfen')
        for source in sources:
            if source.original_hash != fixes.fingerprints[source.origin]:
                raise ValueError(f'Quelle wurde zwischenzeitlich geändert: {source.origin}; erneut prüfen')
            if source.origin in fixes.edits:
                source.data = deepcopy(fixes.edits[source.origin])
                source.parse_error = ''
            if source.origin in fixes.renames:
                source.key = fixes.renames[source.origin]
    report = MigrationReport(sources)
    for issue in report.errors:
        if issue.code == 'json':
            raise ValueError(f'Altdaten ungültig ({issue.origin.removeprefix("json:") if issue.origin.startswith("json:") else issue.key}), Migration abgebrochen: {issue.message}')
        if issue.code == 'source':
            raise ValueError(f'Doppelte Datenquelle: {issue.key}')
        if issue.code == 'value':
            raise ValueError(issue.message)
        if issue.code == 'id' and fixes is not None:
            raise ValueError(f'Migrationskonflikt noch nicht gelöst: {issue.message}')
    return {source.key: source.data for source in sources}
