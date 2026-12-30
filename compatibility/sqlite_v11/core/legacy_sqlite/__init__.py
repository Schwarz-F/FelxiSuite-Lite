"""Exact known SQLite V8/V11 adapter; no target initialization or migration."""
import builtins
import contextlib
import copy
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import threading
from . import relational_store as store_v8, normalized_store
from . import compact_store, domain_store as store_v11
from functools import lru_cache
import re

DB_NAME = 'sortware.sqlite3'
SCHEMA_VERSION = 11
SUPPORTED_SCHEMA_VERSIONS = (8, 11)
_state = threading.local()


class CompatibilityError(RuntimeError):
    pass


def _root():
    from core.storage import data_dir
    return Path(data_dir()).expanduser().resolve()


def active(path=None):
    root = _root()
    if not ((root / DB_NAME).exists() or (root / DB_NAME).is_symlink()):
        return False
    if path is None:
        return True
    target = Path(path).expanduser().resolve()
    try:
        relative = target.relative_to(root)
    except ValueError:
        return False
    return (target.suffix.lower() == '.json' and 'migration_backups' not in tuple(p.casefold() for p in relative.parts)
            and tuple(p.casefold() for p in relative.parts[:2]) != ('vorlagen', 'reportlab_designer'))


def _key(path):
    if not active(path):
        raise CompatibilityError('Kein verwalteter SQLite-Datenpfad: ' + str(path))
    return Path(path).expanduser().resolve().relative_to(_root()).as_posix()[:-5]


def _sql_signature(sql):
    # Normalize only insignificant formatting, never string literals. All
    # tables, indexes, constraints and triggers must match a known layout.
    if sql is None:return None
    tokens=re.findall(r"'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|[A-Za-z_][A-Za-z_0-9$]*|[0-9]+|\S",sql)
    return tuple(t if t.startswith(("'",'"')) else t.casefold() for t in tokens)


def _schema_signature(conn):
    return tuple((typ,name,table,_sql_signature(sql)) for typ,name,table,sql in conn.execute(
        "SELECT type,name,tbl_name,sql FROM sqlite_master WHERE name NOT GLOB 'sqlite_*' ORDER BY type,name"))


@lru_cache(maxsize=2)
def _known_schemas(version):
    # Build specifications in ephemeral in-memory SQLite only. No migration
    # functions, no files, no imports from the current program's database API.
    schemas=[]
    with contextlib.closing(sqlite3.connect(':memory:')) as reference:
        if version==8:
            store_v8.create_schema(reference);normalized_store.create_schema(reference)
            schemas.append(_schema_signature(reference))
        elif version==11:
            store_v11.create_schema(reference);store_v11.enable_invoice_number_guard(reference)
            schemas.append(_schema_signature(reference))
    if version==11:
        # Existing V10-derived V11 installations legitimately retain two old
        # canonical-source guards on the shared data_documents table, in
        # addition to the V11 guards. Accept that exact known shape as well.
        with contextlib.closing(sqlite3.connect(':memory:')) as reference:
            compact_store.create_schema(reference)
            for table in ('business_record_keys','invoice_lines','invoice_payments','business_records','business_sections'):
                reference.execute('DROP TABLE '+table)
            store_v11.create_schema(reference);store_v11.enable_invoice_number_guard(reference)
            schemas.append(_schema_signature(reference))
    return tuple(schemas)


def _backend(conn):
    version=conn.execute("SELECT value FROM meta WHERE name='relational_schema_version'").fetchone()
    if version not in (('8',),('11',)):
        raise CompatibilityError(f'Unterstützt werden nur die bekannten SQLite-Schemata 8 und 11, gefunden: {version}')
    version=int(version[0])
    if _schema_signature(conn) not in _known_schemas(version):
        raise CompatibilityError(f'Unbekanntes oder unvollständiges SQLite-{version}-Schema; keine Änderungen')
    return (store_v8 if version==8 else store_v11),version


def _file_identity(path):
    try:stat=path.stat()
    except OSError as exc:raise CompatibilityError("SQLite-Datei ist nicht erreichbar") from exc
    return (stat.st_dev,stat.st_ino)


@contextlib.contextmanager
def transaction(write=False):
    previous=getattr(_state,'connection',None)
    root=_root();db=root/DB_NAME
    if previous is not None:
        if _state.root!=str(root) or _state.identity!=_file_identity(db):
            raise CompatibilityError('Datenverzeichniswechsel während einer Transaktion')
        if write and not _state.writable:
            raise CompatibilityError('Schreibzugriff innerhalb einer Lesetransaktion')
        if not write:
            yield previous;return
        # An inner failure caught by the legacy caller cannot leave half of
        # a collection changed or publish a false remembered revision.
        depth=getattr(_state,'depth',0);name=f'compat_nested_{depth}'
        pending=dict(_state.pending_reads);_state.depth=depth+1
        previous.execute(f'SAVEPOINT {name}')
        try:
            yield previous
            previous.execute(f'RELEASE SAVEPOINT {name}')
        except BaseException:
            previous.execute(f'ROLLBACK TO SAVEPOINT {name}');previous.execute(f'RELEASE SAVEPOINT {name}')
            _state.pending_reads=pending
            raise
        finally:_state.depth=depth
        return
    if write and os.environ.get('SORTWARE_SQLITE_READONLY')=='1':
        raise CompatibilityError('SQLite-Kompatibilität ist schreibgeschützt')
    if db.is_symlink() or not db.is_file():raise CompatibilityError('SQLite-Datenbank ist keine reguläre Datei')
    identity=_file_identity(db)
    uri=db.as_uri()+('?mode=rw' if write else '?mode=ro')
    conn=sqlite3.connect(uri,uri=True,timeout=15,isolation_level=None)
    try:
        conn.execute('PRAGMA busy_timeout=15000')
        conn.execute('PRAGMA foreign_keys=ON')
        conn.execute('PRAGMA synchronous=FULL')
        # The schema/version fence is inside the same read/write transaction;
        # another process cannot migrate or change its shape mid-operation.
        conn.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        backend,version=_backend(conn)
        if identity!=_file_identity(db):raise CompatibilityError('SQLite-Datei wurde inzwischen ersetzt')
        _state.connection=conn;_state.root=str(root);_state.writable=write
        _state.store=backend;_state.version=version;_state.identity=identity
        _state.pending_reads={};_state.depth=0
        yield conn
        if str(_root())!=_state.root or identity!=_file_identity(db):raise CompatibilityError('Datenverzeichniswechsel während einer Transaktion')
        conn.commit()
        if not hasattr(_state,'reads'):_state.reads={}
        _state.reads.update(_state.pending_reads)
    except sqlite3.DatabaseError as exc:
        conn.rollback()
        raise CompatibilityError('SQLite-Zugriff fehlgeschlagen: '+str(exc)) from exc
    except BaseException:
        conn.rollback();raise
    finally:
        _state.connection=None;_state.pending_reads={}
        conn.close()


def _store():
    return _state.store

def _hash(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def _read_key(key,section):
    return (_state.root,_state.identity,_state.version,key,section)


def _remember(key,section,value,present=True):
    _state.pending_reads[_read_key(key,section)]=(present,_hash(value))

def _stable_aliases(value):
    if not isinstance(value,dict):return ()
    return tuple(dict.fromkeys(str(value[k]).strip() for k in ('id','uuid','uid') if value.get(k) is not None and str(value[k]).strip()))


def _identity(value):
    if not isinstance(value,dict):return None
    aliases=_stable_aliases(value)
    if aliases:return ('stable',aliases[0])
    for key in ('persnr','personalnummer','kundennr','artikelnr','bestellnr','profil_name','login','name'):
        if value.get(key) is not None and str(value[key]).strip():return (key,str(value[key]).strip())
    return None


def _merge(old,new):
    # Preserve fields that the old editor cannot know. Explicit scalar/null
    # updates and full-record deletions remain possible; ambiguous identity
    # changes are refused rather than silently dropping future fields.
    if isinstance(old,dict) and isinstance(new,dict):
        return {**copy.deepcopy(old),**{key:_merge(old.get(key),value) for key,value in new.items()}}
    if isinstance(old,list) and isinstance(new,list):
        if old==new:return copy.deepcopy(old)
        old_ids=[_identity(item) for item in old];new_ids=[_identity(item) for item in new]
        if any(ids.count(ident)>1 for ids in (old_ids,new_ids) for ident in ids if ident is not None):
            raise CompatibilityError('Mehrdeutige Datensatzkennung; Änderungen nicht sicher zuordenbar')
        # Domain storage identifies id/uuid/uid by value, not key spelling.
        # Conflicting cross-record aliases must never hide an actual collision.
        for group in (old,new):
            aliases=[alias for item in group for alias in _stable_aliases(item)]
            if len(aliases)!=len(set(aliases)):raise CompatibilityError('Kollidierende stabile Datensatzkennung')
        old_aliases={alias:_identity(item) for item in old for alias in _stable_aliases(item)}
        for item in new:
            if any(alias in old_aliases and old_aliases[alias]!=_identity(item) for alias in _stable_aliases(item)):
                raise CompatibilityError('Widersprüchliche Änderung der stabilen Datensatzkennung')
        lookup={identity:item for identity,item in zip(old_ids,old) if identity is not None}
        old_unmatched=[item for identity,item in zip(old_ids,old) if isinstance(item,dict) and identity not in new_ids]
        new_unmatched=[item for identity,item in zip(new_ids,new) if isinstance(item,dict) and identity not in old_ids]
        old_unmatched += [item for identity,item in zip(old_ids,old) if isinstance(item,dict) and identity is None and item not in new]
        new_unmatched += [item for identity,item in zip(new_ids,new) if isinstance(item,dict) and identity is None and item not in old]
        def stable(item):return (_identity(item) or ('',))[0] =='stable'
        if old_unmatched and new_unmatched and (not all(stable(i) for i in old_unmatched) or not all(stable(i) for i in new_unmatched)):
            raise CompatibilityError('Datensatz ohne eindeutige stabile Kennung; Änderungen nicht sicher zuordenbar')
        return [_merge(lookup[_identity(item)],item) if _identity(item) in lookup else copy.deepcopy(item) for item in new]
    return copy.deepcopy(new)


def _present(conn,key,section,current):
    if current is not None:return True
    if section is None:return conn.execute('SELECT 1 FROM data_documents WHERE path=?',(key,)).fetchone() is not None
    doc=_store().read_document(conn,key,None)
    return isinstance(doc,dict) and section in doc


def _check(key,section,current,present):
    reference=_read_key(key,section)
    expected=_state.pending_reads.get(reference,getattr(_state,'reads',{}).get(reference))
    if expected is None and present:
        raise CompatibilityError('Vor dem Speichern zuerst neu laden: '+key)
    if expected is not None and expected!=(present,_hash(current)):
        raise CompatibilityError('Daten wurden inzwischen geändert. Bitte neu laden: '+key)

def _guard_signed_documents(key,section,current,value):
    # The old UI cannot safely regenerate signatures or edit a signed record.
    # Keep historical signed documents byte-for-byte as logical JSON records;
    # neither create nor remove signatures, including old simulation evidence.
    if Path(key).name!='belege' or section not in (None,'belege'):return
    old=current.get('belege',[]) if section is None and isinstance(current,dict) else current
    new=value.get('belege',[]) if section is None and isinstance(value,dict) else value
    def signed(items):
        if not isinstance(items,list):return []
        return [r for r in items if isinstance(r,dict) and (bool(r.get('tse')) or any(v for k,v in r.items() if isinstance(k,str) and k.startswith('tse_') and ('signatur' in k or 'transaktion' in k)))]
    if sorted(_hash(r) for r in signed(old))!=sorted(_hash(r) for r in signed(new)):
        raise CompatibilityError('Signierte TSE-Belege können in der Altanwendung nicht verändert werden')

def load(path,section,default=None):
    key=_key(path)
    with transaction() as conn:
        value=_store().read_collection(conn,key,section,None)
        _remember(key,section,value,_present(conn,key,section,value))
        return copy.deepcopy(default if value is None else value)


def save(path,section,data):
    key=_key(path)
    with transaction(write=True) as conn:
        current=_store().read_collection(conn,key,section,None)
        _check(key,section,current,_present(conn,key,section,current))
        value=_merge(current,data);utc=datetime.now(timezone.utc).isoformat()
        if Path(key).name in ("dokumenttypen","auftragstypen") and section=="_version" and current is not None:value=current
        _guard_signed_documents(key,section,current,value)
        if section in _store().COLLECTIONS.get(Path(key).name,()) and isinstance(value,list):
            _store().write_collection(conn,key,section,value,utc)
        else:_store().replace_object_field(conn,key,section,value,utc)
        _remember(key,section,value)


def load_document(path,default=None):
    if not active(path):
        try:
            with builtins.open(path,encoding='utf-8') as stream:return json.load(stream)
        except FileNotFoundError:return copy.deepcopy(default)
    key=_key(path)
    with transaction() as conn:
        value=_store().read_document(conn,key,None);_remember(key,None,value,_present(conn,key,None,value))
        return copy.deepcopy(default if value is None else value)


def save_document(path,data):
    if not active(path):
        target=Path(path);target.parent.mkdir(parents=True,exist_ok=True)
        with builtins.open(target,'w',encoding='utf-8') as stream:json.dump(data,stream,ensure_ascii=False,indent=2)
        return
    key=_key(path)
    with transaction(write=True) as conn:
        current=_store().read_document(conn,key,None);_check(key,None,current,_present(conn,key,None,current))
        value=_merge(current,data)
        # Never downgrade the new program's type-version marker.
        if Path(key).name in ('dokumenttypen','auftragstypen') and isinstance(current,dict) and '_version' in current:
            value['_version']=current['_version']
        _guard_signed_documents(key,None,current,value)
        _store().update_document_fields(conn,key,value,datetime.now(timezone.utc).isoformat())
        _remember(key,None,value)


def exists(path):
    if not active(path):return os.path.exists(path)
    with transaction() as conn:
        return conn.execute('SELECT 1 FROM data_documents WHERE path=?',(_key(path),)).fetchone() is not None


@contextlib.contextmanager
def open_json(path, mode='r', *args, **kwargs):
    if not isinstance(path,(str,os.PathLike)) or not active(path):
        with builtins.open(path,mode,*args,**kwargs) as stream:yield stream
        return
    if mode not in ('r','rt','w','wt'):
        raise CompatibilityError('Nicht unterstützter virtueller JSON-Modus: '+mode)
    # Preserve the snapshot from the actual read. Refreshing it on open('w')
    # would allow a stale editor to overwrite a concurrent update.
    value=load_document(path,None) if mode.startswith('r') else None
    if mode.startswith('r') and value is None:raise FileNotFoundError(path)
    stream=io.StringIO(json.dumps(value,ensure_ascii=False) if mode.startswith('r') else '')
    stream.name=str(path)
    try:
        yield stream
        if mode.startswith('w'):save_document(path,json.loads(stream.getvalue()))
    finally:stream.close()
