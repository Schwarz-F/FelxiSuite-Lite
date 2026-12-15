"""SQLite-v8 adapter for the supplied legacy storage API. No migrations."""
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
from . import relational_store as store

DB_NAME = 'sortware.sqlite3'
SCHEMA_VERSION = 8
_state = threading.local()


class CompatibilityError(RuntimeError):
    pass


def _root():
    from core.storage import data_dir
    return Path(data_dir()).expanduser().resolve()


def active(path=None):
    root = _root()
    if not (root / DB_NAME).is_file():
        return False
    if path is None:
        return True
    target = Path(path).expanduser().resolve()
    try:
        relative = target.relative_to(root)
    except ValueError:
        return False
    return (target.suffix.lower() == '.json' and 'migration_backups' not in relative.parts
            and relative.parts[:2] != ('vorlagen', 'reportlab_designer'))


def _key(path):
    if not active(path):
        raise CompatibilityError('Kein verwalteter SQLite-Datenpfad: ' + str(path))
    return Path(path).expanduser().resolve().relative_to(_root()).as_posix()[:-5]


@contextlib.contextmanager
def transaction(write=False):
    previous = getattr(_state, 'connection', None)
    if previous is not None:
        if _state.root != str(_root()):
            raise CompatibilityError('Datenverzeichniswechsel während einer Transaktion')
        if write and not _state.writable:
            raise CompatibilityError('Schreibzugriff innerhalb einer Lesetransaktion')
        yield previous
        return
    if write and os.environ.get('SORTWARE_SQLITE_READONLY') == '1':
        raise CompatibilityError('SQLite-Kompatibilität ist schreibgeschützt')
    uri = (_root()/DB_NAME).as_uri() + ('?mode=rw' if write else '?mode=ro')
    conn = sqlite3.connect(uri, uri=True, timeout=15, isolation_level=None)
    try:
        conn.execute('PRAGMA busy_timeout=15000')
        conn.execute('PRAGMA foreign_keys=ON')
        conn.execute('PRAGMA synchronous=FULL')
        version = conn.execute("SELECT value FROM meta WHERE name='relational_schema_version'").fetchone()
        if version != (str(SCHEMA_VERSION),):
            raise CompatibilityError(f'Unterstützt wird SQLite-Schema {SCHEMA_VERSION}, gefunden: {version}')
        required = {'data_documents','data_nodes','business_sections','business_records','business_values','shared_text_values'}
        available = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not required <= available:
            raise CompatibilityError('Unvollständiges SQLite-v8-Schema')
        conn.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        _state.connection=conn;_state.root=str(_root());_state.writable=write
        yield conn
        conn.commit()
    except sqlite3.DatabaseError as exc:
        conn.rollback()
        raise CompatibilityError('SQLite-Zugriff fehlgeschlagen: '+str(exc)) from exc
    except BaseException:
        conn.rollback()
        raise
    finally:
        _state.connection=None
        conn.close()


def _hash(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def _remember(key, section, value):
    if not hasattr(_state,'reads'):_state.reads={}
    _state.reads[(str(_root()),key,section)] = _hash(value)


def _identity(value):
    if not isinstance(value,dict):return None
    for key in ('id','uuid','uid','persnr','personalnummer','kundennr','artikelnr','bestellnr','profil_name','login','name'):
        if value.get(key) is not None and str(value[key]).strip():return (key,str(value[key]))
    return None


def _merge(old,new):
    # Preserve fields that the old editor does not know. Explicit nulls/empty
    # values still clear known values; deleting an entire record is supported.
    if isinstance(old,dict) and isinstance(new,dict):
        return {**copy.deepcopy(old),**{key:_merge(old.get(key),value) for key,value in new.items()}}
    if isinstance(old,list) and isinstance(new,list):
        identities=[_identity(item) for item in old]
        lookup={identity:item for identity,item in zip(identities,old) if identity and identities.count(identity)==1}
        return [_merge(lookup.get(_identity(item)),item) if _identity(item) in lookup else copy.deepcopy(item) for item in new]
    return copy.deepcopy(new)


def _check(key,section,current):
    expected=getattr(_state,'reads',{}).get((str(_root()),key,section))
    if expected is None and current is not None:
        raise CompatibilityError('Vor dem Speichern zuerst neu laden: '+key)
    if expected is not None and expected != _hash(current):
        raise CompatibilityError('Daten wurden inzwischen geändert. Bitte neu laden: '+key)


def load(path,section,default=None):
    key=_key(path)
    with transaction() as conn:
        value=store.read_collection(conn,key,section,None)
        _remember(key,section,value)
        return copy.deepcopy(default if value is None else value)


def save(path,section,data):
    key=_key(path)
    with transaction(write=True) as conn:
        current=store.read_collection(conn,key,section,None)
        _check(key,section,current)
        value=_merge(current,data);utc=datetime.now(timezone.utc).isoformat()
        if section in store.COLLECTIONS.get(Path(key).name,()) and isinstance(value,list):
            store.write_collection(conn,key,section,value,utc)
        else:store.replace_object_field(conn,key,section,value,utc)
        _remember(key,section,value)


def load_document(path,default=None):
    if not active(path):
        try:
            with builtins.open(path,encoding='utf-8') as stream:return json.load(stream)
        except FileNotFoundError:return copy.deepcopy(default)
    key=_key(path)
    with transaction() as conn:
        value=store.read_document(conn,key,None);_remember(key,None,value)
        return copy.deepcopy(default if value is None else value)


def save_document(path,data):
    if not active(path):
        target=Path(path);target.parent.mkdir(parents=True,exist_ok=True)
        with builtins.open(target,'w',encoding='utf-8') as stream:json.dump(data,stream,ensure_ascii=False,indent=2)
        return
    key=_key(path)
    with transaction(write=True) as conn:
        current=store.read_document(conn,key,None);_check(key,None,current)
        value=_merge(current,data)
        # Never downgrade the new program's type-version marker.
        if key in ('dokumenttypen','auftragstypen') and isinstance(current,dict) and '_version' in current:
            value['_version']=current['_version']
        store.update_document_fields(conn,key,value,datetime.now(timezone.utc).isoformat())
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
