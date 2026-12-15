"""SQLite-V11 Datenspeicher mit sicherer Erststart-Migration.

Nach gesichertem, atomarem V8-Import werden kompakte Fachdaten-Datensaetze,
indizierte Suchschluessel, Positions-/Zahlungsansichten und JSON-Konfigurationen
verwendet. Legacy-Module dienen nur zum einmaligen Einlesen alter Quellen.
Die unabhängigen TSE-Datenbanken werden nicht angetastet.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
from datetime import datetime, timezone
from functools import lru_cache
from zipfile import ZipFile, ZIP_DEFLATED

from core import relational_store as store  # Nur Import/V8-Migration
from core import compact_store as compact  # V9/V10-Migration
from core import domain_store as domain  # Aktiver V11-Fachdatenspeicher

DB_NAME = "sortware.sqlite3"
SCHEMA_VERSION = 11
COMPACT_PREVIOUS_VERSION = 9
LEGACY_SCHEMA_VERSION = 8
_LOCK = threading.RLock()
_LOCAL = threading.local()
_INITIALIZED = set()

class MigrationError(RuntimeError):
    pass

@lru_cache(maxsize=32)
def _root_for_directory(path):
    return Path(path).expanduser().resolve()

def _root():
    from core.storage import data_dir
    return _root_for_directory(data_dir())

def db_path():
    return str(_root() / DB_NAME)

def is_managed_path(path):
    try:
        p = Path(path).expanduser().resolve()
        return (p.is_relative_to(_root()) and p.suffix.lower() == '.json'
                and 'migration_backups' not in p.parts
                and not _designer_sidecar(p, _root()))
    except (ValueError,OSError):
        return False

def _key(path):
    """Kanonischer SQLite-Schlüssel ohne ehemalige JSON-Dateiendung.

    Alte Dateipfade sind ausschließlich Eingabeidentifikatoren und werden
    an dieser Grenze normalisiert, bevor SQL-Sätze gespeichert werden.
    """
    p = Path(path).expanduser().resolve()
    if not is_managed_path(p):
        raise ValueError(f"Kein verwalteter Datensatz: {path}")
    relative = p.relative_to(_root()).as_posix()
    return relative[:-5] if relative.endswith('.json') else relative


def _legacy_to_key(relative):
    """Vorherige gespeicherte Schlüssel der SQLite-Vorversion umwandeln."""
    name = str(relative).replace('\\', '/')
    return name[:-5] if name.endswith('.json') else name


def _connect():
    path = db_path()
    os.makedirs(os.path.dirname(path),exist_ok=True)
    conn = sqlite3.connect(path,timeout=30,isolation_level=None)
    conn.execute('PRAGMA busy_timeout=30000')
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('PRAGMA synchronous=FULL')
    conn.execute('PRAGMA foreign_keys=ON')
    return conn

def _connection():
    path = db_path()
    old = getattr(_LOCAL,'cached_connection',None)
    if old is not None and getattr(_LOCAL,'cached_path',None) != path:
        if getattr(_LOCAL,'connection',None) is not None:
            raise RuntimeError('Datenverzeichniswechsel während einer Transaktion')
        old.close()
        old = None
    if old is None:
        old = _connect()
        _LOCAL.cached_connection = old
        _LOCAL.cached_path = path
    return old

def _close_thread_connection():
    if getattr(_LOCAL,'connection',None) is not None:
        raise RuntimeError('Offene Datenbanktransaktion')
    conn = getattr(_LOCAL,'cached_connection',None)
    if conn: conn.close()
    _LOCAL.cached_connection = None
    _LOCAL.cached_path = None

def _has_table(conn,table):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone() is not None

def _designer_sidecar(path, root):
    """Der separate Designer teilt versionierte Dateien direkt mit dem Host."""
    parts = Path(path).relative_to(root).parts
    return len(parts) >= 2 and tuple(x.casefold() for x in parts[:2]) == ('vorlagen', 'reportlab_designer')


def _legacy_files(root):
    return sorted(p for p in root.rglob('*.json') if p.is_file()
                  and 'migration_backups' not in p.relative_to(root).parts
                  and not _designer_sidecar(p, root))

def _backup_json(root,files):
    if not files: return None
    folder = root / 'migration_backups'
    folder.mkdir(exist_ok=True,parents=True)
    fd,temp = tempfile.mkstemp(suffix='.zip',dir=folder,prefix='.migration-')
    os.close(fd)
    dest = folder / ('altdaten_vor_sqlite_' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f') + '.zip')
    try:
        hashes = {}
        with ZipFile(temp,'w',ZIP_DEFLATED) as archive:
            for file in files:
                rel = file.relative_to(root).as_posix()
                data = file.read_bytes()
                archive.writestr(rel,data)
                hashes[rel] = hashlib.sha256(data).hexdigest()
            archive.writestr('manifest_sha256.json',json.dumps(hashes,ensure_ascii=False))
        with ZipFile(temp) as archive:
            for rel,expected in hashes.items():
                if hashlib.sha256(archive.read(rel)).hexdigest() != expected:
                    raise MigrationError(f'Sicherungsarchiv beschädigt: {rel}')
        os.replace(temp,dest)
        return dest
    finally:
        Path(temp).unlink(missing_ok=True)

def _backup_sqlite(conn):
    if not (_has_table(conn,'documents') or _has_table(conn,'data_documents')):
        return None
    folder = _root() / 'migration_backups'
    folder.mkdir(exist_ok=True,parents=True)
    path = folder / ('sqlite_vor_relational_' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f') + '.sqlite3')
    with contextlib.closing(sqlite3.connect(str(path))) as backup:
        conn.backup(backup)
        if backup.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise MigrationError('Datenbanksicherung beschädigt')
    return path

def _initialize_legacy(progress=None, repair_fixes=None):
    path = db_path()
    if path in _INITIALIZED: return
    with _LOCK:
        if path in _INITIALIZED: return
        root = _root()
        # Bei einer bereits aktuellen SQLite-Datenbank ist ein rekursiver
        # JSON-Dateiscan im Regelfall nutzlos. Auf Windows (OneDrive,
        # Virenscanner, Netzwerkfreigaben) kann er dennoch viel Zeit kosten.
        # Im Migrations-/Recovery-Fall bleibt die sichere, vollstaendige
        # Verifikation und Aufraeumlogik unbedingt erhalten.
        with contextlib.closing(_connect()) as conn:
            version = None
            if _has_table(conn, 'meta'):
                row = conn.execute("SELECT value FROM meta WHERE name='relational_schema_version'").fetchone()
                if row: version = int(row[0])
            if version is not None and version > LEGACY_SCHEMA_VERSION:
                raise MigrationError('Datenbank wurde mit einer neueren Sortware-Version geschrieben')
            if version == LEGACY_SCHEMA_VERSION:
                # Nach einem abgestuerzten JSON-Import kann noch eine
                # Bereinigung ausstehen. Ohne verifiziertes JSON-Backup
                # darf ohnehin nichts entfernt werden: kein Scan noetig.
                row = conn.execute(
                    "SELECT value FROM meta WHERE name='migration_json_backup'").fetchone()
                archiv = Path(row[0]) if row and row[0] else None
                if archiv and archiv.is_file():
                    row = conn.execute(
                        "SELECT value FROM meta WHERE name='legacy_json_cleanup_done'").fetchone()
                    if not row or row[0] != '1':
                        original_files = _legacy_files(root)
                        vollstaendig = True
                        if original_files:
                            with ZipFile(archiv) as z:
                                enthalten = set(z.namelist())
                                for file in original_files:
                                    rel = file.relative_to(root).as_posix()
                                    if rel in enthalten and z.read(rel) == file.read_bytes():
                                        file.unlink()
                                    else:
                                        # Ein nicht zuordenbares JSON bleibt
                                        # unangetastet; beim naechsten Start
                                        # duerfen wir erneut verifizieren.
                                        vollstaendig = False
                        if vollstaendig:
                            conn.execute("INSERT INTO meta(name,value) VALUES(?,?) "
                                         "ON CONFLICT(name) DO UPDATE SET value=excluded.value",
                                         ("legacy_json_cleanup_done", "1"))
                _INITIALIZED.add(path)
                return
            # Wirkliche Migration: alle Legacy-Dateien vollstaendig
            # ermitteln, sichern, verifizieren und atomar uebernehmen.
            original_files = _legacy_files(root)
            backup_json = _backup_json(root, original_files)
            backup_sql = _backup_sqlite(conn)
            # V8: Sammelgruppen aus dem bisherigen Kassen-Konfigurationsbaum
            # einmalig in die vorhandenen 3NF-Business-Records überführen.
            # Vor jeder Änderung wird eine komplette verifizierte SQLite-
            # Sicherung angelegt. Im Fehlerfall erfolgt ein voller Rollback.
            if version == 7:
                if backup_sql is None:
                    raise MigrationError('Sicherung der bisherigen V7-Datenbank fehlt')
                now = datetime.now(timezone.utc).isoformat()
                conn.execute('BEGIN IMMEDIATE')
                try:
                    store.create_schema(conn)
                    from core import normalized_store as normal
                    normal.create_schema(conn)
                    if conn.execute("SELECT 1 FROM data_documents WHERE path='kasse'").fetchone():
                        vorher = store._legacy_read_document(conn, 'kasse', {})
                        if not isinstance(vorher, dict):
                            raise MigrationError('Kassendokument ist kein Objekt')
                        gruppen = vorher.get('sammelgruppen')
                        if gruppen is not None:
                            if not isinstance(gruppen, list) or not all(
                                    isinstance(g, dict) for g in gruppen):
                                raise MigrationError('Sammelgruppenliste enthält ungültige Einträge')
                            # Historische Gruppen ohne ID bleiben verlustfrei
                            # erhalten. Sie bekommen NICHT stillschweigend
                            # eine künstliche ID; die spätere Zuordnung muss
                            # durch eine explizite Reparatur erfolgen.
                            rest = {key: val for key, val in vorher.items()
                                    if key != 'sammelgruppen'}
                            store._legacy_write_document(conn, 'kasse', rest, now)
                            normal.replace_collection(conn, 'kasse', 'sammelgruppen', gruppen)
                            if store.read_document(conn, 'kasse', {}) != vorher:
                                raise MigrationError('Sammelgruppen-Migration nicht verlustfrei')
                    conn.execute("INSERT INTO meta(name,value) VALUES('relational_schema_version',?) "
                                 "ON CONFLICT(name) DO UPDATE SET value=excluded.value",
                                 (str(LEGACY_SCHEMA_VERSION),))
                    conn.execute("INSERT INTO meta(name,value) VALUES('migration_backup_v8',?) "
                                 "ON CONFLICT(name) DO UPDATE SET value=excluded.value",
                                 (str(backup_sql),))
                    if conn.execute('PRAGMA foreign_key_check').fetchall():
                        raise MigrationError('Fremdschlüsselprüfung der V8-Migration fehlgeschlagen')
                    conn.commit()
                except BaseException:
                    conn.rollback()
                    raise
                if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                    raise MigrationError('V8-Migration: SQLite-Integritätsprüfung fehlgeschlagen')
                _INITIALIZED.add(path)
                return
            # v6 already contains canonical, verified SQL data. Do not use
            # read_sources() here: it is an importer for the *older* formats.
            # Preserve every document (and custom attribute) through a single
            # versioned, read-back-verified transaction.
            if version == 6:
                now = datetime.now(timezone.utc).isoformat()
                conn.execute('BEGIN IMMEDIATE')
                try:
                    store.create_schema(conn)
                    from core import normalized_store as normal
                    sources = [(name,store._legacy_read_document(conn,name))
                               for (name,) in conn.execute('SELECT path FROM data_documents ORDER BY path')]
                    if repair_fixes is not None:
                        from core.migration_repair import read_sources, prepare_sources
                        corrected = prepare_sources(read_sources(root,conn,version),repair_fixes)
                        previous = {name for name,_ in sources}
                        for old_name in previous - set(corrected):
                            conn.execute('DELETE FROM data_documents WHERE path=?',(old_name,))
                        sources = sorted(corrected.items())
                    normal.create_schema(conn)
                    for index, (name, original) in enumerate(sources, 1):
                        if repair_fixes is not None or (isinstance(original,dict) and any(k in original for k in store.COLLECTIONS.get(Path(name).stem, ()))) or (Path(name).stem == 'kontakte' and isinstance(original,list)):
                            store.write_document(conn, name, original, now)
                            if store.read_document(conn, name) != original:
                                raise MigrationError(f'3NF-Migration hat Inhalte verändert: {name}')
                        if progress:
                            progress('Normalisiere ' + name, index, len(sources))
                    conn.execute('DELETE FROM entities_index')
                    conn.execute('DELETE FROM types_index')
                    conn.execute("INSERT INTO meta(name,value) VALUES('relational_schema_version',?) "
                                 "ON CONFLICT(name) DO UPDATE SET value=excluded.value",(str(LEGACY_SCHEMA_VERSION),))
                    conn.execute("INSERT INTO meta(name,value) VALUES('migration_backup',?) "
                                 "ON CONFLICT(name) DO UPDATE SET value=excluded.value",(str(backup_sql or backup_json or ''),))
                    if conn.execute('PRAGMA foreign_key_check').fetchall():
                        raise MigrationError('Fremdschlüsselprüfung nach 3NF-Migration fehlgeschlagen')
                    conn.commit()
                except BaseException:
                    conn.rollback()
                    raise
                if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                    raise MigrationError('3NF-Migration: SQLite-Integritätsprüfung fehlgeschlagen')
                # Compaction happens after commit and verification, so an
                # interrupted VACUUM cannot roll back valid migrated records.
                _compact_after_migration(conn)
                _INITIALIZED.add(path)
                return
            if progress: progress('Sicherung für relationale Migration vorbereiten …',0,0)
            conn.execute('BEGIN IMMEDIATE')
            try:
                store.create_schema(conn)
                # Vor dem Schema-Umbau alle Originalquellen lesend übernehmen.
                # Die optionalen Korrekturen ändern ausschließlich den
                # SQL-Importinhalt; weder JSON-Dateien noch die v5/alte
                # Dokumenttabelle werden hier editiert.
                from core.migration_repair import read_sources, prepare_sources
                try:
                    source_rows = read_sources(root, conn, version)
                    sources = prepare_sources(source_rows, repair_fixes)
                except ValueError as exc:
                    raise MigrationError(str(exc)) from exc
                if version == 5 and _has_table(conn, 'data_documents'):
                    # V5-Schema enthält bereits SQL-Datenknoten; der Umbau
                    # geschieht erst NACH dem Lesen/Validieren der Quellen.
                    conn.execute('DELETE FROM types_index')
                    conn.execute('DELETE FROM entities_index')
                    conn.execute('DELETE FROM data_nodes')
                    conn.execute('DELETE FROM data_documents')
                # Übernahme als eigener Fortschrittsschritt; die Anzeige
                # darf nicht bei einer bloßen Sicherungsmeldung stehenbleiben.
                if progress: progress('Übernehme Altdaten in SQL-Strukturen …', 0, len(sources))
                # Verifikation schon vor dem loeschenden Schema-Umbau.
                now = datetime.now(timezone.utc).isoformat()
                for idx,(name,data) in enumerate(sorted(sources.items()),1):
                    store.write_document(conn,name,data,now)
                    if store.read_document(conn,name) != data:
                        raise MigrationError(f'Inhalt nach Migration unterschiedlich: {name}')
                    if progress: progress(f'Migriere {name}',idx,len(sources))
                count = conn.execute('SELECT COUNT(*) FROM data_documents').fetchone()[0]
                if count != len(sources):
                    raise MigrationError('Anzahl der migrierten Dokumente stimmt nicht')
                if progress: progress('Übernommene SQL-Datensätze geprüft', count, len(sources))
                # Import v5/JSON first with the proven legacy tree writer;
                # normalize only after all data sources have been verified.
                from core import normalized_store as normal
                originals = [(name,store._legacy_read_document(conn,name))
                             for (name,) in conn.execute('SELECT path FROM data_documents ORDER BY path')]
                normal.create_schema(conn)
                for name, original in originals:
                    if (isinstance(original,dict) and any(k in original for k in store.COLLECTIONS.get(Path(name).stem,()))) or (Path(name).stem == 'kontakte' and isinstance(original,list)):
                        store.write_document(conn,name,original,now)
                        if store.read_document(conn,name) != original:
                            raise MigrationError(f'Inhalt nach Normalisierung unterschiedlich: {name}')
                conn.execute('DELETE FROM entities_index')
                conn.execute('DELETE FROM types_index')
                for old in ('entity_records','collection_meta','type_definitions',
                            'legacy_duplicate_ids','dirty_documents','documents'):
                    if _has_table(conn,old):
                        conn.execute(f'DROP TABLE {old}')
                for trigger, in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'tr_documents_%'").fetchall():
                    conn.execute('DROP TRIGGER "' + trigger.replace('"','""') + '"')
                conn.execute("INSERT INTO meta(name,value) VALUES('relational_schema_version',?) ON CONFLICT(name) DO UPDATE SET value=excluded.value",(str(LEGACY_SCHEMA_VERSION),))
                conn.execute("INSERT INTO meta(name,value) VALUES('migration_utc',?) ON CONFLICT(name) DO UPDATE SET value=excluded.value",(now,))
                conn.execute("INSERT INTO meta(name,value) VALUES('migration_backup',?) ON CONFLICT(name) DO UPDATE SET value=excluded.value",(str(backup_sql or backup_json or ''),))
                conn.execute("INSERT INTO meta(name,value) VALUES('migration_json_backup',?) ON CONFLICT(name) DO UPDATE SET value=excluded.value",(str(backup_json or ''),))
                conn.execute("INSERT INTO meta(name,value) VALUES('migration_files',?) ON CONFLICT(name) DO UPDATE SET value=excluded.value",(str(len(sources)),))
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise MigrationError('Migration gespeichert, Datenbankintegrität fehlgeschlagen – Sicherung verwenden')
        # Live-JSON erst nach erfolgreicher und validierter Migration entfernen.
        # Ausnahmen werden sichtbar, aber die neue Datenbank ist bereits gültig.
        if original_files and backup_json is not None:
            for file in original_files:
                file.unlink()
        _compact_after_migration(conn=None)  # own connection; no active transaction
        _INITIALIZED.add(path)



def _migrate_compact_v9(conn, progress=None):
    """One-time, fully verified V8→V9 transaction with an offline backup.

    All sources are read using the proven V8 reader BEFORE any legacy
    tables are dropped. SQLite DDL is transactional; a failed verification
    restores the old schema, leaving the backup available as well.
    """
    backup = _backup_sqlite(conn)
    if backup is None:
        raise MigrationError('Vor der Datenbankumstellung konnte keine Sicherung erzeugt werden')
    conn.execute('BEGIN IMMEDIATE')
    try:
        # Block concurrent writes while taking the migration snapshot.
        keys = [key for (key,) in conn.execute('SELECT path FROM data_documents ORDER BY path')]
        old_records = conn.execute('SELECT COUNT(*) FROM business_records').fetchone()[0]
        originals = {}
        for index, key in enumerate(keys, 1):
            originals[key] = store.read_document(conn, key)
            if progress: progress('Lese Bestandsdaten: '+key, index, len(keys))
        # Eliminate all legacy node/EAV structures, indexes and triggers.
        for name in ('tr_delete_business_values','tr_canonical_sources_insert',
                     'tr_canonical_sources_update'):
            conn.execute('DROP TRIGGER IF EXISTS '+name)
        for name in ('entities_index','types_index','business_records',
                     'business_sections','business_values','shared_text_values',
                     'data_nodes','data_documents'):
            conn.execute('DROP TABLE IF EXISTS '+name)
        compact.create_schema(conn)
        now = datetime.now(timezone.utc).isoformat()
        for index, (key, original) in enumerate(originals.items(), 1):
            compact.write_document(conn,key,original,now)
            if compact.read_document(conn,key) != original:
                raise MigrationError('Abweichende Daten nach Migration: '+key)
            if progress: progress('Prüfe neues Schema: '+key,index,len(keys))
        if conn.execute('SELECT COUNT(*) FROM data_documents').fetchone()[0] != len(keys):
            raise MigrationError('Datenquelle fehlt in der neuen Datenbank')
        if conn.execute('SELECT COUNT(*) FROM business_records').fetchone()[0] != old_records:
            raise MigrationError('Fachdatensatz-Anzahl hat sich verändert')
        if conn.execute('PRAGMA foreign_key_check').fetchall():
            raise MigrationError('Fremdschlüsselverletzung nach Migration')
        conn.execute('INSERT INTO meta(name,value) VALUES(?,?) '
                     'ON CONFLICT(name) DO UPDATE SET value=excluded.value',
                     ('relational_schema_version','10'))
        for key, value in (
            ('compact_migration_backup',str(backup)),
            ('compact_migration_utc',now),
            ('compact_migrated_documents',str(len(keys))),
            ('compact_migrated_records',str(old_records)),
        ):
            conn.execute('INSERT INTO meta(name,value) VALUES(?,?) '
                         'ON CONFLICT(name) DO UPDATE SET value=excluded.value',(key,value))
        compact.enable_invoice_number_guard(conn)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
        raise MigrationError('SQLite-Integrität nach Migration ungültig; Sicherung: '+str(backup))
    _compact_after_migration(conn)



def _migrate_compact_v10(conn, progress=None):
    """Verified, transactional V9→V10 conversion with a full SQLite backup."""
    backup=_backup_sqlite(conn)
    if backup is None:
        raise MigrationError('Sicherung vor der Datenbank-V10-Migration fehlgeschlagen')
    conn.execute('BEGIN IMMEDIATE')
    try:
        keys=[path for (path,) in conn.execute('SELECT path FROM data_documents ORDER BY path')]
        # Before DDL: keep a byte-for-byte semantic snapshot to verify each document.
        # V9 uses text-only shared objects; its reader is not compatible with V10.
        legacy_objects=dict(conn.execute('SELECT sha256,value FROM content_objects'))
        def old_unpack(value):
            if isinstance(value,dict):
                if len(value)==1 and compact._MARKER in value:
                    sha=value[compact._MARKER]
                    obj=legacy_objects.get(sha)
                    if obj is None or hashlib.sha256(obj.encode('utf-8')).hexdigest()!=sha:
                        raise MigrationError('Beschädigtes V9-Inhaltsobjekt: '+str(sha))
                    return obj
                return {key:old_unpack(v) for key,v in value.items()}
            if isinstance(value,list): return [old_unpack(v) for v in value]
            return value
        old_hashes={}
        for key,payload in conn.execute('SELECT path,config_json FROM data_documents'):
            old_hashes[key]=[compact._digest(old_unpack(json.loads(payload)))]
        for source,section,payload in conn.execute("""SELECT source,section,payload_json
                                                    FROM business_records ORDER BY source,section,ordinal"""):
            old_hashes[source].append(compact._digest(old_unpack(json.loads(payload))))
        counts=(conn.execute('SELECT count(*) FROM business_records').fetchone()[0],
                conn.execute('SELECT count(*) FROM invoice_lines').fetchone()[0],
                conn.execute('SELECT count(*) FROM invoice_payments').fetchone()[0])
        conn.execute('ALTER TABLE business_records ADD COLUMN document_date_iso TEXT')
        conn.execute("ALTER TABLE business_records ADD COLUMN display_name_folded TEXT NOT NULL DEFAULT ''")
        conn.execute('ALTER TABLE business_records ADD COLUMN reference_folded TEXT')
        conn.execute('DROP INDEX IF EXISTS ix_compact_record_date')
        conn.execute("ALTER TABLE business_record_keys ADD COLUMN value_folded TEXT NOT NULL DEFAULT ''")
        conn.execute('DROP TABLE invoice_lines')
        conn.execute('DROP TABLE invoice_payments')
        conn.execute('ALTER TABLE content_objects RENAME TO content_objects_v9_old')
        conn.execute("""CREATE TABLE content_objects (
            sha256 TEXT PRIMARY KEY, value TEXT, value_blob BLOB,
            encoding TEXT NOT NULL DEFAULT 'text',
            CHECK ((encoding='text' AND value IS NOT NULL AND value_blob IS NULL)
                OR (encoding='base64-image' AND value IS NULL AND value_blob IS NOT NULL)))""")
        for sha,value in legacy_objects.items():
            if compact._store_content(conn,value)!=sha:
                raise MigrationError('Inhaltsobjekt-Prüfsumme stimmt nicht überein')
        conn.execute('DROP TABLE content_objects_v9_old')
        compact.create_schema(conn)
        records=conn.execute('SELECT id,document_date,payload_json FROM business_records').fetchall()
        conn.execute('DELETE FROM business_record_keys')
        for n,(rid,source_date,payload) in enumerate(records,1):
            row=conn.execute('SELECT display_name,reference FROM business_records WHERE id=?',(rid,)).fetchone()
            conn.execute('''UPDATE business_records SET document_date_iso=?,display_name_folded=?,reference_folded=?
                 WHERE id=?''',(compact._date_iso(source_date),row[0].casefold(),
                                row[1].casefold() if row[1] else None,rid))
            compact._index_record(conn,rid,compact._decode(conn,payload))
            if progress and n % 100 == 0:
                progress('V10: Such- und Geldindizes aktualisieren',n,len(records))
        if counts != (conn.execute('SELECT count(*) FROM business_records').fetchone()[0],
                      conn.execute('SELECT count(*) FROM invoice_lines').fetchone()[0],
                      conn.execute('SELECT count(*) FROM invoice_payments').fetchone()[0]):
            raise MigrationError('Positions- oder Zahlungseinträge nach Migration abweichend')
        for key in keys:
            row=conn.execute('SELECT config_json FROM data_documents WHERE path=?',(key,)).fetchone()
            changed=[compact._digest(compact._decode(conn,row[0]))]
            changed.extend(compact._digest(compact._decode(conn,payload)) for (payload,) in conn.execute(
                'SELECT payload_json FROM business_records WHERE source=? ORDER BY section,ordinal',(key,)))
            if changed!=old_hashes[key]:
                raise MigrationError('Datenvergleich nach V10-Migration fehlgeschlagen: '+key)
        if conn.execute('PRAGMA foreign_key_check').fetchall():
            raise MigrationError('Fremdschlüsselverletzung bei V10-Migration')
        compact.enable_invoice_number_guard(conn)
        now=datetime.now(timezone.utc).isoformat()
        for name,value in (
            ('relational_schema_version','10'),
            ('v10_migration_backup',str(backup)),
            ('v10_migration_utc',now),
            ('v10_verified_records',str(counts[0]))):
            conn.execute("""INSERT INTO meta(name,value) VALUES(?,?)
                ON CONFLICT(name) DO UPDATE SET value=excluded.value""",(name,value))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    if conn.execute('PRAGMA integrity_check').fetchone()[0]!='ok':
        raise MigrationError('SQLite-Integrität nach V10-Migration fehlgeschlagen: '+str(backup))
    _compact_after_migration(conn)



def _migrate_domain_v11(conn, progress=None):
    """V10->V11: complete backup + one atomic schema conversion.

    All canonical documents, including unknown user fields, are snapshotted
    and compared *before committing*. An interrupted migration rolls back DDL.
    """
    backup=_backup_sqlite(conn)
    if backup is None:
        raise MigrationError('Sicherung vor V11-Migration nicht möglich')
    conn.execute('BEGIN IMMEDIATE')
    try:
        originals={key:compact.read_document(conn,key) for (key,) in
                   conn.execute('SELECT path FROM data_documents ORDER BY path')}
        original_digests={key:compact._digest(value) for key,value in originals.items()}
        old_records=conn.execute('SELECT count(*) FROM business_records').fetchone()[0]
        old_lines=conn.execute('SELECT count(*) FROM invoice_lines').fetchone()[0]
        old_payments=conn.execute('SELECT count(*) FROM invoice_payments').fetchone()[0]
        # Drop dependent tables first. Config and deduplicated content remain.
        for table in ('business_record_keys','invoice_lines','invoice_payments',
                      'business_records','business_sections'):
            conn.execute('DROP TABLE '+table)
        domain.create_schema(conn)
        now=datetime.now(timezone.utc).isoformat()
        for n,(key,value) in enumerate(originals.items(),1):
            domain.write_document(conn,key,value,now)
            if compact._digest(domain.read_document(conn,key))!=original_digests[key]:
                raise MigrationError('V11: Datenabweichung bei '+key)
            if progress: progress('V11: Fachbereiche übernehmen',n,len(originals))
        domain.refresh_links(conn)
        domain.enable_invoice_number_guard(conn)
        new_records=sum(conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
                        for table in domain.ALL_TABLES)
        new_lines=sum(conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
                      for table in ('document_lines','purchase_order_lines'))
        new_payments=conn.execute('SELECT count(*) FROM document_payments').fetchone()[0]
        if old_records!=new_records:
            raise MigrationError('V11: Datensatzzahl weicht ab')
        # Projection tables are non-authoritative; unknown custom fields
        # remain in the JSON document, and are already hash-verified.
        if conn.execute('PRAGMA foreign_key_check').fetchall():
            raise MigrationError('V11: Fremdschlüsselprüfung fehlgeschlagen')
        for name,value in (
            ('relational_schema_version','11'),('v11_migration_backup',str(backup)),
            ('v11_migration_utc',now),('v11_verified_records',str(new_records)),
            ('v11_preexisting_lines',str(old_lines)),('v11_preexisting_payments',str(old_payments)),
            ('v11_projected_lines',str(new_lines)),('v11_projected_payments',str(new_payments))):
            conn.execute('INSERT INTO meta(name,value) VALUES(?,?) '
                         'ON CONFLICT(name) DO UPDATE SET value=excluded.value',(name,value))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    if conn.execute('PRAGMA integrity_check').fetchone()[0]!='ok':
        raise MigrationError('V11: SQLite-Integrität ungültig, Sicherung: '+str(backup))
    _compact_after_migration(conn)

def initialize(progress=None, repair_fixes=None):
    """Open profile; automatically bring schema up to V11 before any read."""
    path=db_path()
    if path in _INITIALIZED: return
    with _LOCK:
        if path in _INITIALIZED: return
        with contextlib.closing(_connect()) as conn:
            version=None
            if _has_table(conn,'meta'):
                row=conn.execute("SELECT value FROM meta WHERE name='relational_schema_version'").fetchone()
                if row: version=int(row[0])
            if version is not None and version > SCHEMA_VERSION:
                raise MigrationError('Datenbank gehört zu einer neueren Sortware-Version')
            if version==SCHEMA_VERSION:
                required=('data_documents','content_objects','collection_sections',
                          *domain.ALL_TABLES,'document_lines','document_payments','purchase_order_lines')
                if not all(_has_table(conn,table) for table in required):
                    raise MigrationError('V11-Datenbankschema unvollständig')
                _INITIALIZED.add(path)
                return
            if version is None and not _has_table(conn,'data_documents') \
               and not _has_table(conn,'documents') and not _legacy_files(_root()):
                conn.execute('BEGIN IMMEDIATE')
                try:
                    domain.create_schema(conn)
                    domain.enable_invoice_number_guard(conn)
                    conn.execute("INSERT INTO meta(name,value) VALUES('relational_schema_version','11')")
                    conn.commit()
                except BaseException:
                    conn.rollback()
                    raise
                _INITIALIZED.add(path)
                return
        if version not in (8,9,10):
            _initialize_legacy(progress=progress,repair_fixes=repair_fixes)
            _INITIALIZED.discard(path)
            version=8
        if version==8:
            with contextlib.closing(_connect()) as conn:
                _migrate_compact_v9(conn,progress=progress)
            version=10
        if version==9:
            with contextlib.closing(_connect()) as conn:
                _migrate_compact_v10(conn,progress=progress)
            version=10
        if version==10:
            with contextlib.closing(_connect()) as conn:
                _migrate_domain_v11(conn,progress=progress)
        _INITIALIZED.add(path)

def _compact_after_migration(conn=None):
    """Reclaim freed V6 pages once, never on routine startup or each write."""
    owns_connection = conn is None
    conn = conn or _connect()
    try:
        pages = conn.execute('PRAGMA page_count').fetchone()[0]
        free = conn.execute('PRAGMA freelist_count').fetchone()[0]
        # Only once after migration: reclaim pages created by rebuilding the
        # old indexes and text-image table; avoid a VACUUM on routine startup.
        if pages and free * 5 > pages:  # over 20% free pages
            conn.execute('VACUUM')
        conn.execute('PRAGMA optimize')
        conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
    except sqlite3.DatabaseError:
        # The normalized transaction is already committed and verified.
        # A maintenance failure must never invalidate real migrated data.
        pass
    finally:
        if owns_connection:
            conn.close()


def migration_required():
    if db_path() in _INITIALIZED: return False
    path = db_path()
    if os.path.isfile(path):
        try:
            with contextlib.closing(sqlite3.connect(f'file:{Path(path).as_posix()}?mode=ro',uri=True,timeout=2)) as conn:
                if _has_table(conn,'meta') and conn.execute("SELECT value FROM meta WHERE name='relational_schema_version'").fetchone() == (str(SCHEMA_VERSION),):
                    return False
        except sqlite3.DatabaseError: pass
        return True
    return bool(_legacy_files(_root()))

@contextlib.contextmanager
def transaction():
    with _LOCK:
        initialize()
        existing = getattr(_LOCAL,'connection',None)
        if existing is not None:
            sp = f'nested_{getattr(_LOCAL,"depth",0)}'
            existing.execute(f'SAVEPOINT {sp}')
            _LOCAL.depth = getattr(_LOCAL,'depth',0) + 1
            try:
                yield
                existing.execute(f'RELEASE SAVEPOINT {sp}')
            except BaseException:
                existing.execute(f'ROLLBACK TO SAVEPOINT {sp}')
                existing.execute(f'RELEASE SAVEPOINT {sp}')
                raise
            finally:
                _LOCAL.depth -= 1
            return
        conn = _connection()
        conn.execute('BEGIN IMMEDIATE')
        _LOCAL.connection = conn
        _LOCAL.depth = 0
        try:
            yield
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            _LOCAL.connection = None

def _read_managed(path,default):
    initialize()
    return domain.read_document(getattr(_LOCAL,'connection',None) or _connection(),_key(path),default)

def read_json(path,default=None):
    if is_managed_path(path): return _read_managed(path,default)
    try:
        with open(path,encoding='utf-8') as f: return json.load(f)
    except FileNotFoundError: return default

def write_json(path,data):
    if is_managed_path(path):
        with transaction():
            domain.update_document_fields(_LOCAL.connection,_key(path),data,datetime.now(timezone.utc).isoformat())
        return
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder,exist_ok=True)
    fd,temp = tempfile.mkstemp(prefix='.sortware-',suffix='.tmp',dir=folder)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:
            json.dump(data,f,ensure_ascii=False,indent=2)
            f.flush(); os.fsync(f.fileno())
        os.replace(temp,path)
    finally:
        if os.path.exists(temp): os.unlink(temp)

def write_collection(path, section, values):
    """SQL-Aktualisierung einer Stammdatensammlung ohne Neuaufbau anderer Bereiche."""
    if not is_managed_path(path):
        raise ValueError('Verwaltete Stammdaten müssen in SQLite liegen')
    with transaction():
        domain.write_collection(_LOCAL.connection, _key(path), section, values,
                               datetime.now(timezone.utc).isoformat())


def write_collection_delta(path, section, basis, updates, neue):
    with transaction():
        return domain.write_collection_delta(
            _LOCAL.connection, _key(path), section, basis, updates, neue,
            datetime.now(timezone.utc).isoformat())


def write_object_field(path, field, value):
    """Atomar nur ein Wurzelfeld speichern (keine Ganzdokument-Neuschreibung)."""
    if not is_managed_path(path):
        data = read_json(path,{})
        if not isinstance(data,dict): raise ValueError('Datenquelle ist kein Objekt')
        data[field] = value
        return write_json(path,data)
    if not isinstance(field,str) or not field or field.startswith('_'):
        raise ValueError('Ungültiger Feldname')
    with transaction():
        domain.replace_object_field(_LOCAL.connection,_key(path),field,value,
                                   datetime.now(timezone.utc).isoformat())


def append_array_item(path, section, item):
    """Nur einen neuen Datensatz im SQL-Baum speichern (atomar)."""
    if not is_managed_path(path):
        raise ValueError('Array-Datensätze müssen in SQLite liegen')
    with transaction():
        domain.append_array_item(_LOCAL.connection, _key(path), section, item,
                                datetime.now(timezone.utc).isoformat())


def update_scalar_fields(path, changes):
    """Update scalar configuration keys atomically without EAV nodes."""
    if not is_managed_path(path):
        raise ValueError('Einstellungen müssen in SQLite liegen')
    if not isinstance(changes,dict):
        raise TypeError('Änderungen müssen ein Mapping sein')
    if not changes:
        return
    for key,value in changes.items():
        if not isinstance(key,str) or not key or key.startswith('_'):
            raise ValueError('Ungültiger Einstellungsschlüssel')
        if isinstance(value,(dict,list,tuple)):
            raise TypeError('Nur skalare Einstellungen zulässig')
        json.dumps(value,allow_nan=False)
    with transaction():
        conn=_LOCAL.connection
        key=_key(path)
        # Skalare Konfiguration liegt in data_documents.config_json. Hier
        # nicht das gesamte Fachdokument mit allen Datensätzen rekonstruieren.
        from core.relational_store import COLLECTIONS
        if set(changes).intersection(COLLECTIONS.get(key, ())):
            raise ValueError('Eine Datensatzsammlung ist kein Skalarfeld')
        obj=domain._config(conn,key,{})
        if not isinstance(obj,dict):
            raise ValueError('Einstellungsquelle ist kein Objekt: '+key)
        if any(obj.get(k)!=v or k not in obj for k,v in changes.items()):
            obj.update(changes)
            domain._save_config(conn,key,obj,datetime.now(timezone.utc).isoformat())


def read_collection(path,section,default=None):
    if not is_managed_path(path):
        value = read_json(path,{})
        return value.get(section,default) if isinstance(value,dict) else default
    initialize()
    return domain.read_collection(getattr(_LOCAL,'connection',None) or _connection(),_key(path),section,default)

def list_records_by_date(path,section,*,start=None,end=None,descending=False,limit=500,offset=0):
    """Return only valid-dated records in chronological order (ISO indexed)."""
    if not is_managed_path(path):
        raise ValueError('Datumssuche benötigt eine verwaltete Datenquelle')
    initialize()
    return domain.list_by_date(getattr(_LOCAL,'connection',None) or _connection(),
                                _key(path),section,start=start,end=end,
                                descending=descending,limit=limit,offset=offset)


def list_record_summaries(path, section, *, offset=0, limit=100,
                          order='ordinal', descending=False, query='',
                          record_type=None, status=None):
    """Nur SQL-Metadaten einer begrenzten Seite, ohne Payloads zu dekodieren.

    Auch fuer sehr grosse Kunden-, Artikel- und Beleglisten geeignet.
    Komplexe Beleg-Hierarchien behalten vorerst ihren bisherigen Leseweg.
    """
    if not is_managed_path(path):
        raise ValueError('Seitensuche benötigt eine verwaltete Datenquelle')
    initialize()
    return domain.list_record_summaries(
        getattr(_LOCAL,'connection',None) or _connection(),
        _key(path), section, offset=offset, limit=limit, order=order,
        descending=descending, query=query,
        record_type=record_type, status=status)


def read_record_by_key(path, section, *, stable_id=None, ordinal=None,
                       default=None):
    """Details eines Listeneintrags gezielt lesen, auch fuer grosse Bestaende."""
    if not is_managed_path(path):
        raise ValueError('Einzelzugriff benötigt eine verwaltete Datenquelle')
    initialize()
    return domain.read_record_by_key(
        getattr(_LOCAL,'connection',None) or _connection(),
        _key(path), section, stable_id=stable_id, ordinal=ordinal,
        default=default)


def collection_revision(path):
    """Kleiner SQLite-Änderungsmarker für lesende UI-Snapshots.

    Berücksichtigt den Datenprofilpfad, Commits derselben Verbindung und
    Änderungen anderer Verbindungen/Prozesse. Innerhalb einer offenen
    Transaktion werden nur bereits sichtbare Änderungen berücksichtigt.
    Gibt None für nicht verwaltete Dateien zurück (kein Caching).
    """
    if not is_managed_path(path):
        return None
    initialize()
    conn = getattr(_LOCAL, 'connection', None) or _connection()
    row = conn.execute(
        'SELECT updated_utc FROM data_documents WHERE path=?',
        (_key(path),)
    ).fetchone()
    return (db_path(), conn.total_changes,
            conn.execute('PRAGMA data_version').fetchone()[0],
            row[0] if row else None)


def read_integer_field(path, field, default=0):
    if not is_managed_path(path):
        raise ValueError('Nummernkreise müssen in SQLite liegen')
    initialize()
    conn=getattr(_LOCAL,'connection',None) or _connection()
    obj=domain.read_document(conn,_key(path),{})
    if not isinstance(obj,dict):
        raise ValueError('Nummernkreis-Quelle ist kein Objekt')
    if field not in obj:
        return default
    value=obj[field]
    if isinstance(value,bool) or not isinstance(value,int):
        raise ValueError('Nummernkreis ist nicht ganzzahlig: '+field)
    return value


def write_integer_field(path, field, value):
    if not is_managed_path(path):
        raise ValueError('Nummernkreise müssen in SQLite liegen')
    number=int(value)
    with transaction():
        conn=_LOCAL.connection
        name=_key(path)
        obj=domain.read_document(conn,name,{})
        if not isinstance(obj,dict):
            raise ValueError('Nummernkreis-Quelle ist kein Objekt')
        old=obj.get(field)
        if old is not None and (isinstance(old,bool) or not isinstance(old,int)):
            raise ValueError('Nummernkreis ist nicht ganzzahlig: '+field)
        if old != number:
            obj[field]=number
            domain.write_document(conn,name,obj,datetime.now(timezone.utc).isoformat())


def json_exists(path):
    if not is_managed_path(path): return os.path.exists(path)
    initialize()
    return (getattr(_LOCAL,'connection',None) or _connection()).execute('SELECT 1 FROM data_documents WHERE path=?',(_key(path),)).fetchone() is not None

def delete_json(path):
    if not is_managed_path(path):
        try: os.unlink(path); return True
        except FileNotFoundError: return False
    with transaction():
        cur = _LOCAL.connection.execute('DELETE FROM data_documents WHERE path=?',(_key(path),))
        return cur.rowcount > 0

def list_json(directory):
    d = Path(directory).expanduser().resolve()
    if not (d == _root() or d.is_relative_to(_root())):
        return [p for p in os.listdir(d) if p.endswith('.json')] if d.exists() else []
    initialize()
    prefix = d.relative_to(_root()).as_posix().strip('.')
    prefix = prefix + '/' if prefix else ''
    rows = _connection().execute('SELECT path FROM data_documents WHERE path LIKE ?', (prefix+'%',)).fetchall()
    # API für Dateidialoge; SQL selbst verwendet nur kanonische Namen.
    return sorted(name[len(prefix):] + '.json' for (name,) in rows
                  if name.startswith(prefix) and '/' not in name[len(prefix):])

def export_json(directory):
    initialize()
    directory = Path(directory).resolve()
    if directory == _root() or directory.is_relative_to(_root()):
        raise ValueError('JSON-Export muss außerhalb des Datenverzeichnisses liegen')
    conn = _connection()
    names = [r[0] for r in conn.execute('SELECT path FROM data_documents ORDER BY path')]
    for name in names: write_json(directory/(name+'.json'),domain.read_document(conn,name))
    return len(names)

def database_check():
    initialize()
    return _connection().execute('PRAGMA integrity_check').fetchone()[0]

def reset_for_tests():
    with _LOCK:
        _close_thread_connection()
        _INITIALIZED.clear()

def backup_database(ziel):
    initialize()
    ziel = Path(ziel).expanduser().resolve()
    if ziel == Path(db_path()).resolve(): raise ValueError('Backup-Ziel ist die aktive Datenbank')
    ziel.parent.mkdir(exist_ok=True,parents=True)
    with _LOCK,contextlib.closing(_connect()) as source:
        with contextlib.closing(sqlite3.connect(str(ziel))) as output:
            source.backup(output)
            if output.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise sqlite3.DatabaseError('SQLite-Backup nicht konsistent')
    return str(ziel)

# Einheitlicher Datenzugriff für neue Fachmodule (keine Laufzeit-JSON-Dateien).
read_data = read_json
write_data = write_json
remove_data = delete_json
data_exists = json_exists
list_data = list_json


def optimize_database():
    """Explicit, safe maintenance; never touches external TSE journals.

    Removes unused deduplicated content and rebuilds SQLite free pages.
    A full, verified backup is mandatory before any maintenance starts.
    """
    with _LOCK:
        initialize()
        with contextlib.closing(_connect()) as conn:
            backup = _backup_sqlite(conn)
            if backup is None:
                raise MigrationError('Datenbanksicherung vor der Optimierung fehlt')
            conn.execute('BEGIN IMMEDIATE')
            try:
                removed = domain.cleanup_unreferenced_content(conn)
                if conn.execute('PRAGMA foreign_key_check').fetchall():
                    raise MigrationError('Fremdschlüsselverletzung bei der Optimierung')
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
            conn.execute('VACUUM')
            conn.execute('PRAGMA optimize')
            if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise MigrationError('Datenbankprüfung fehlgeschlagen; Sicherung: '+str(backup))
        return {'backup':str(backup),'unbenutzte_inhalte_entfernt':removed}
