"""Sortware SQLite schema v10: compact canonical JSON records + relational indexes.

Business records have independent, addressable rows. Scalar search keys,
invoice positions and payment rows are projections updated *atomically* from
those canonical records. Configuration is persisted as one JSON value per
source instead of thousands of recursive SQL nodes. Repeated large strings
are content-addressed to keep receipt logos out of duplicate payloads.

Never imports or writes TSE simulation databases.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import sqlite3
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from datetime import datetime
from pathlib import PurePosixPath

from core.relational_store import COLLECTIONS, _stable_id, _name, _reference

LARGE_VALUE_THRESHOLD = 1024
# Only fields used by indexed lookups are materialized. Indexing every
# free-text or Base64 field is slower and larger than the records themselves.
SEARCHABLE_KEYS = frozenset({
    'id','uid','uuid','name','firma','bezeichnung','titel','vorname',
    'kundennr','kunden_nr','artikelnummer','bestellnr','lieferantennr',
    'rechnungsnummer','belegnummer','nummer','persnr','personalnummer',
    'email','telefon','typ','art','referenz','personal_id','mitarbeiternr',
})
_MARKER = '__sortware_content_sha256_v9__'


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False,
                      separators=(',', ':'))


def _canonical(value):
    return json.loads(_json(value))


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     allow_nan=False, separators=(',', ':')).encode('utf-8')).hexdigest()


def create_schema(conn):
    schema = '''
        CREATE TABLE IF NOT EXISTS data_documents (
            path TEXT PRIMARY KEY,
            updated_utc TEXT NOT NULL,
            config_json TEXT NOT NULL CHECK(json_valid(config_json))
        );
        CREATE TABLE IF NOT EXISTS content_objects (
            sha256 TEXT PRIMARY KEY,
            value TEXT,
            value_blob BLOB,
            encoding TEXT NOT NULL DEFAULT 'text',
            CHECK ((encoding='text' AND value IS NOT NULL AND value_blob IS NULL)
                OR (encoding='base64-image' AND value IS NULL AND value_blob IS NOT NULL))
        );
        CREATE TABLE IF NOT EXISTS business_sections (
            source TEXT NOT NULL REFERENCES data_documents(path) ON DELETE CASCADE,
            section TEXT NOT NULL,
            PRIMARY KEY(source, section)
        );
        CREATE TABLE IF NOT EXISTS business_records (
            id INTEGER PRIMARY KEY,
            source TEXT NOT NULL,
            section TEXT NOT NULL,
            ordinal INTEGER NOT NULL CHECK(ordinal >= 0),
            stable_id TEXT,
            display_name TEXT NOT NULL DEFAULT '',
            display_name_folded TEXT NOT NULL DEFAULT '',
            reference TEXT,
            reference_folded TEXT,
            record_type TEXT,
            invoice_number TEXT,
            document_date TEXT,
            document_date_iso TEXT,
            status TEXT,
            company_ref TEXT,
            customer_ref TEXT,
            content_sha256 TEXT NOT NULL,
            payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
            FOREIGN KEY(source, section) REFERENCES business_sections(source, section) ON DELETE CASCADE,
            UNIQUE(source, section, ordinal)
        );
        CREATE UNIQUE INDEX IF NOT EXISTS ux_compact_record_stable_id
          ON business_records(source, section, stable_id) WHERE stable_id IS NOT NULL;
        CREATE INDEX IF NOT EXISTS ix_compact_record_list
          ON business_records(section,source,ordinal);
        CREATE INDEX IF NOT EXISTS ix_compact_record_reference
          ON business_records(source,section,reference);
        CREATE INDEX IF NOT EXISTS ix_compact_record_name_folded
          ON business_records(section,display_name_folded);
        CREATE INDEX IF NOT EXISTS ix_compact_record_ref_folded
          ON business_records(section,reference_folded);
        CREATE INDEX IF NOT EXISTS ix_compact_record_invoice
          ON business_records(source,section,invoice_number);
        CREATE INDEX IF NOT EXISTS ix_compact_record_date
          ON business_records(section,document_date_iso) WHERE document_date_iso IS NOT NULL;
        CREATE INDEX IF NOT EXISTS ix_compact_record_status
          ON business_records(section,status);
        CREATE TABLE IF NOT EXISTS business_record_keys (
            record_id INTEGER NOT NULL REFERENCES business_records(id) ON DELETE CASCADE,
            field TEXT NOT NULL,
            value TEXT NOT NULL,
            value_folded TEXT NOT NULL,
            PRIMARY KEY(record_id,field)
        ) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS ix_compact_record_keys
          ON business_record_keys(field,value,record_id);
        CREATE INDEX IF NOT EXISTS ix_compact_record_keys_folded
          ON business_record_keys(field,value_folded,record_id);
        CREATE TABLE IF NOT EXISTS invoice_lines (
            record_id INTEGER NOT NULL REFERENCES business_records(id) ON DELETE CASCADE,
            source_field TEXT NOT NULL,
            ordinal INTEGER NOT NULL,
            product_reference TEXT,
            description TEXT,
            quantity TEXT,
            unit_price_cents INTEGER,
            line_total_cents INTEGER,
            PRIMARY KEY(record_id,source_field,ordinal)
        ) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS invoice_payments (
            record_id INTEGER NOT NULL REFERENCES business_records(id) ON DELETE CASCADE,
            source_field TEXT NOT NULL,
            ordinal INTEGER NOT NULL,
            method TEXT,
            amount_cents INTEGER,
            payment_reference TEXT,
            PRIMARY KEY(record_id,source_field,ordinal)
        ) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS ix_compact_lines_product
          ON invoice_lines(product_reference);
        CREATE INDEX IF NOT EXISTS ix_compact_payments_method
          ON invoice_payments(method);
        CREATE TRIGGER IF NOT EXISTS tr_compact_canonical_insert
          BEFORE INSERT ON data_documents WHEN NEW.path GLOB '*.json'
          BEGIN SELECT RAISE(ABORT,'Unzulässiger JSON-Dateipfad'); END;
        CREATE TRIGGER IF NOT EXISTS tr_compact_canonical_update
          BEFORE UPDATE OF path ON data_documents WHEN NEW.path GLOB '*.json'
          BEGIN SELECT RAISE(ABORT,'Unzulässiger JSON-Dateipfad'); END;
        CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value TEXT NOT NULL);
    '''
    # executescript() commits pending transactions. DDL must remain inside
    # the migration's BEGIN IMMEDIATE so rollback restores the old schema.
    statement = ''
    for line in schema.splitlines():
        statement += line + '\n'
        if sqlite3.complete_statement(statement):
            conn.execute(statement.strip())
            statement = ''
    if statement.strip():
        raise RuntimeError('Unvollständige Datenbankschemadefinition')


def _image_bytes(value):
    """Only convert standalone Base64 with a verified image file signature.

    Never reinterpret arbitrary text, embedded data URLs, PDFs or TSE fields.
    Original UTF-8/Base64 value is reproduced exactly when read.
    """
    if not isinstance(value, str) or len(value) < LARGE_VALUE_THRESHOLD:
        return None
    try:
        blob = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error):
        return None
    if blob.startswith((b'\x89PNG\r\n\x1a\n', b'\xff\xd8\xff', b'GIF87a', b'GIF89a')):
        return blob
    if blob.startswith(b'RIFF') and blob[8:12] == b'WEBP':
        return blob
    return None


def _store_content(conn, value):
    sha = hashlib.sha256(value.encode('utf-8')).hexdigest()
    blob = _image_bytes(value)
    if blob is None:
        conn.execute('INSERT OR IGNORE INTO content_objects(sha256,value,encoding) VALUES(?,?,?)',
                     (sha, value, 'text'))
    else:
        conn.execute("""INSERT OR IGNORE INTO content_objects
            (sha256,value_blob,encoding) VALUES(?,?,'base64-image')""", (sha, blob))
    return sha


def enable_invoice_number_guard(conn):
    """Reject *new* duplicate invoice numbers without dropping historical rows.

    Existing duplicated legacy numbers remain readable and editable; an
    unchanged ordinal UPDATE does not revalidate them. Invoice identifiers
    are scoped by document type to avoid mixing orders and invoices.
    """
    conn.execute("""CREATE TRIGGER IF NOT EXISTS tr_v10_invoice_insert
        BEFORE INSERT ON business_records
        WHEN NEW.source='belege' AND NEW.section='belege'
        AND NEW.invoice_number IS NOT NULL AND trim(NEW.invoice_number)<>''
        AND EXISTS (SELECT 1 FROM business_records old
                    WHERE old.source=NEW.source AND old.section=NEW.section
                    AND old.invoice_number=NEW.invoice_number
                    AND COALESCE(old.record_type,'')=COALESCE(NEW.record_type,''))
        BEGIN SELECT RAISE(ABORT, 'Belegnummer bereits vergeben'); END""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS tr_v10_invoice_update
        BEFORE UPDATE OF invoice_number,record_type,source,section ON business_records
        WHEN NEW.source='belege' AND NEW.section='belege'
        AND NEW.invoice_number IS NOT NULL AND trim(NEW.invoice_number)<>''
        AND (NEW.invoice_number IS NOT OLD.invoice_number OR NEW.record_type IS NOT OLD.record_type
             OR NEW.source IS NOT OLD.source OR NEW.section IS NOT OLD.section)
        AND EXISTS (SELECT 1 FROM business_records old WHERE old.id<>OLD.id
                    AND old.source=NEW.source AND old.section=NEW.section
                    AND old.invoice_number=NEW.invoice_number
                    AND COALESCE(old.record_type,'')=COALESCE(NEW.record_type,''))
        BEGIN SELECT RAISE(ABORT, 'Belegnummer bereits vergeben'); END""")


def _pack(conn, value):
    """Deduplicate large strings; store only image-like Base64 as binary."""
    if isinstance(value, str) and len(value) >= LARGE_VALUE_THRESHOLD:
        return {_MARKER: _store_content(conn,value)}
    if isinstance(value, dict):
        return {key: _pack(conn, item) for key, item in value.items()}
    if isinstance(value, list):
        return [_pack(conn, item) for item in value]
    return value


def _unpack(conn, value, cache=None):
    if cache is None:
        cache = {}
    if isinstance(value, dict):
        if len(value) == 1 and _MARKER in value:
            sha = value[_MARKER]
            if sha not in cache:
                row = conn.execute('SELECT value,value_blob,encoding FROM content_objects WHERE sha256=?',
                                   (sha,)).fetchone()
                if row is None:
                    raise ValueError('Fehlender Dateninhalt: '+str(sha))
                data = (base64.b64encode(row[1]).decode('ascii') if row[2] == 'base64-image'
                        else row[0] if row[2] == 'text' else None)
                if data is None or hashlib.sha256(data.encode('utf-8')).hexdigest() != sha:
                    raise ValueError('Beschädigter Dateninhalt: '+str(sha))
                cache[sha] = data
            return cache[sha]
        return {key: _unpack(conn, item, cache) for key,item in value.items()}
    if isinstance(value,list):
        return [_unpack(conn, item, cache) for item in value]
    return value


def _decode(conn, payload):
    return _unpack(conn, json.loads(payload))


def _touch(conn, path, utc):
    conn.execute('UPDATE data_documents SET updated_utc=? WHERE path=?',(utc,path))


def _document_config(conn,path,default=None):
    row = conn.execute('SELECT config_json FROM data_documents WHERE path=?', (path,)).fetchone()
    return _decode(conn,row[0]) if row else default


def _set_config(conn,path,data,utc):
    payload = _json(_pack(conn,data))
    conn.execute('''INSERT INTO data_documents(path,updated_utc,config_json)
        VALUES(?,?,?) ON CONFLICT(path) DO UPDATE SET
        updated_utc=excluded.updated_utc,config_json=excluded.config_json''',
        (path,utc,payload))


def _record_info(value):
    if not isinstance(value,dict):
        return (None, '', None, None, None, None, None, None, None)
    invoice = value.get('rechnungsnummer') or value.get('belegnummer')
    company = value.get('unternehmen_id') or value.get('firma_id')
    customer = value.get('kundennr') or value.get('kunde_id')
    return (_stable_id(value), _name(value), _reference(value),
            str(value.get('typ') or value.get('art') or ''),
            str(invoice) if invoice else None,
            str(value.get('datum') or value.get('belegdatum') or ''),
            str(value.get('status') or ''),
            str(company) if company else None,
            str(customer) if customer else None)


def _date_iso(value):
    """A sortable date projection, never changing the original payload.

    Non-date values remain NULL rather than being guessed. For timestamps,
    the YYYY-MM-DD calendar date is retained without timezone conversion.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    value=value.strip()
    try:
        if len(value) >= 10 and value[4] == '-' and value[7] == '-':
            return datetime.strptime(value[:10], '%Y-%m-%d').strftime('%Y-%m-%d')
        if len(value) >= 10 and value[2] == '.' and value[5] == '.':
            return datetime.strptime(value[:10], '%d.%m.%Y').strftime('%Y-%m-%d')
    except ValueError:
        return None
    return None


def _decimal(value):
    if value is None or value == '' or isinstance(value,bool):
        return None
    try:
        if isinstance(value,str):
            value=value.strip().replace(' ', '').replace('\u00a0','')
            if ',' in value:
                value=value.replace('.','').replace(',','.')
        result=Decimal(str(value))
        return result if result.is_finite() else None
    except (InvalidOperation,ValueError,TypeError):
        return None


def _cents(value):
    amount=_decimal(value)
    if amount is None: return None
    cents=int((amount*100).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
    if not -(2**63) <= cents < 2**63:
        raise OverflowError('Geldbetrag außerhalb des SQLite-Integerbereichs')
    return cents


def _text_decimal(value):
    dec=_decimal(value)
    return format(dec,'f') if dec is not None else None


def _first_present(row,*keys):
    for key in keys:
        value=row.get(key)
        if value is not None and value != '': return value
    return None


def _index_record(conn,rid,value):
    if not isinstance(value,dict): return
    keys = []
    for field, val in value.items():
        if field not in SEARCHABLE_KEYS: continue
        if isinstance(val,str) and len(val) <= 256:
            keys.append((rid,str(field),val,val.casefold()))
        elif isinstance(val,(int,float,bool)) and val is not None:
            as_text=str(val)
            keys.append((rid,str(field),as_text,as_text.casefold()))
    conn.executemany("""INSERT INTO business_record_keys
        (record_id,field,value,value_folded) VALUES(?,?,?,?)""", keys)
    for section in ('items','positionen','artikel_positionen','leistungen'):
        items = value.get(section)
        if not isinstance(items,list): continue
        for i,item in enumerate(items):
            if not isinstance(item,dict): continue
            conn.execute("""INSERT INTO invoice_lines
                (record_id,source_field,ordinal,product_reference,description,quantity,unit_price_cents,line_total_cents)
                VALUES(?,?,?,?,?,?,?,?)""",
                (rid,section,i,str(_first_present(item,'artikelnummer','artikel_id') or ''),
                 str(_first_present(item,'bezeichnung','beschreibung','text','name') or ''),
                 _text_decimal(item.get('menge')),
                 _cents(_first_present(item,'einzelpreis','preis')),
                 _cents(_first_present(item,'gesamt','betrag'))))
    for section in ('zahlungen','zahlungsvorgaenge','zahlung'):
        items=value.get(section)
        if isinstance(items,dict): items=[items]
        if not isinstance(items,list): continue
        for i,item in enumerate(items):
            if not isinstance(item,dict): continue
            conn.execute("""INSERT INTO invoice_payments
                (record_id,source_field,ordinal,method,amount_cents,payment_reference)
                VALUES(?,?,?,?,?,?)""",
                (rid,section,i,str(_first_present(item,'art','methode','typ') or ''),
                 _cents(_first_present(item,'betrag','amount')),
                 str(_first_present(item,'referenz','id') or '')))


def _insert_record(conn,source,section,pos,value):
    stable,name,ref,kind,invoice,date,status,company,customer = _record_info(value)
    rid = conn.execute("""INSERT INTO business_records
        (source,section,ordinal,stable_id,display_name,display_name_folded,
        reference,reference_folded,record_type,invoice_number,document_date,document_date_iso,
        status,company_ref,customer_ref,content_sha256,payload_json)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (source,section,pos,stable,name,name.casefold(),ref,ref.casefold() if ref else None,
         kind,invoice,date,_date_iso(date),status,company,customer,_digest(value),_json(_pack(conn,value)))).lastrowid
    _index_record(conn,rid,value)
    return rid


def _update_record(conn,rid,value,ordinal):
    """Keep the row id, update only changed payload and dependent projections."""
    stable,name,ref,kind,invoice,date,status,company,customer = _record_info(value)
    conn.execute("""UPDATE business_records SET
       ordinal=?,stable_id=?,display_name=?,display_name_folded=?,reference=?,reference_folded=?,
       record_type=?,invoice_number=?,document_date=?,document_date_iso=?,status=?,company_ref=?,customer_ref=?,
       content_sha256=?,payload_json=? WHERE id=?""",
       (ordinal,stable,name,name.casefold(),ref,ref.casefold() if ref else None,
        kind,invoice,date,_date_iso(date),status,company,customer,
        _digest(value),_json(_pack(conn,value)),rid))
    for table in ('business_record_keys','invoice_lines','invoice_payments'):
        conn.execute(f'DELETE FROM {table} WHERE record_id=?',(rid,))
    _index_record(conn,rid,value)


def _prune_objects(conn):
    """Content-addressed garbage collection, only after record modification."""
    # No expensive sweep on every normal write: unused objects cost less than
    # a full scan of all document bodies, and VACUUM is scheduled separately.
    return 0


def replace_collection(conn,source,section,values):
    if not isinstance(values,list): raise TypeError('Sammlung muss eine Liste sein')
    values = _canonical(values)
    identifiers = [_stable_id(x) for x in values if isinstance(x,dict)]
    ids = [x for x in identifiers if x is not None]
    if len(ids) != len(set(ids)):
        raise ValueError(f'Doppelte Datensatz-ID: {source}/{section}')
    conn.execute('INSERT OR IGNORE INTO business_sections(source,section) VALUES(?,?)',
                 (source,section))
    old=conn.execute("""SELECT id,ordinal,stable_id,content_sha256 FROM business_records
        WHERE source=? AND section=? ORDER BY ordinal""",(source,section)).fetchall()
    old_by_id={row[2]:row for row in old if row[2] is not None}
    old_by_position={row[1]:row for row in old if row[2] is None}
    retained=set()
    operations=[]
    for pos,value in enumerate(values):
        stable=_stable_id(value) if isinstance(value,dict) else None
        prev=old_by_id.get(stable) if stable is not None else old_by_position.get(pos)
        if prev and prev[0] in retained: prev=None
        if prev: retained.add(prev[0])
        operations.append((pos,value,prev))
    changed=(len(old)!=len(values) or any(
        prev is None or prev[1]!=pos or prev[3]!=_digest(value)
        for pos,value,prev in operations))
    if not changed: return False
    # Reserve temporary ordinals before any inserts / swaps; unchanged ids
    # remain stable, so external read views can reference them safely.
    offset=len(old)+len(values)+1
    for i, oldrow in enumerate(old):
        if oldrow[0] in retained:
            conn.execute('UPDATE business_records SET ordinal=? WHERE id=?',
                         (offset+i,oldrow[0]))
        else:
            conn.execute('DELETE FROM business_records WHERE id=?',(oldrow[0],))
    for pos,value,prev in operations:
        if prev is None: _insert_record(conn,source,section,pos,value)
        elif prev[3] == _digest(value):
            conn.execute('UPDATE business_records SET ordinal=? WHERE id=?',(pos,prev[0]))
        else:
            _update_record(conn,prev[0],value,pos)
    return True


def append_record(conn,source,section,value):
    if not isinstance(value,dict):
        raise TypeError('Neuer Datensatz muss ein Objekt sein')
    stable = _stable_id(value)
    if stable and conn.execute('SELECT 1 FROM business_records WHERE source=? AND section=? AND stable_id=?',
                               (source,section,stable)).fetchone():
        raise ValueError('Doppelte Datensatz-ID')
    conn.execute('INSERT OR IGNORE INTO business_sections(source,section) VALUES(?,?)',(source,section))
    ordinal = conn.execute('SELECT COALESCE(MAX(ordinal),-1)+1 FROM business_records WHERE source=? AND section=?',
                           (source,section)).fetchone()[0]
    _insert_record(conn,source,section,ordinal,_canonical(value))
    return ordinal


def read_collection(conn,path,section,default=None):
    if section not in COLLECTIONS.get(PurePosixPath(path).stem,()):
        obj = _document_config(conn,path,None)
        if isinstance(obj,dict): return obj.get(section,default)
        return default
    if not conn.execute('SELECT 1 FROM business_sections WHERE source=? AND section=?',
                        (path,section)).fetchone():
        return default
    rows = conn.execute('SELECT payload_json FROM business_records WHERE source=? AND section=? ORDER BY ordinal',
                        (path,section)).fetchall()
    cache={}
    return [_unpack(conn,json.loads(row[0]),cache) for row in rows]


def write_document(conn,path,data,utc):
    data = _canonical(data)
    sections = COLLECTIONS.get(PurePosixPath(path).stem,())
    if PurePosixPath(path).stem == 'kontakte' and isinstance(data,list):
        _set_config(conn,path,{},utc)
        replace_collection(conn,path,'__root__',data)
        return
    if sections and isinstance(data,dict):
        config = {name:val for name,val in data.items() if name not in sections}
        _set_config(conn,path,config,utc)
        for section in sections:
            if section in data:
                replace_collection(conn,path,section,data[section])
            else:
                conn.execute('DELETE FROM business_sections WHERE source=? AND section=?',(path,section))
        return
    _set_config(conn,path,data,utc)


def read_document(conn,path,default=None):
    obj = _document_config(conn,path,default)
    if PurePosixPath(path).stem=='kontakte':
        contacts = read_collection(conn,path,'__root__')
        if contacts is not None:
            return contacts
    if isinstance(obj,dict):
        for section in COLLECTIONS.get(PurePosixPath(path).stem,()):
            values = read_collection(conn,path,section)
            if values is not None:
                obj[section] = values
    return obj


def write_collection(conn,path,section,values,utc):
    if section not in COLLECTIONS.get(PurePosixPath(path).stem,()):
        raise ValueError(f'Unbekannte Stammdatensammlung: {path}/{section}')
    if conn.execute('SELECT 1 FROM data_documents WHERE path=?',(path,)).fetchone() is None:
        _set_config(conn,path,{},utc)
    if replace_collection(conn,path,section,values): _touch(conn,path,utc)


def append_array_item(conn,path,section,entry,utc):
    if section in COLLECTIONS.get(PurePosixPath(path).stem,()):
        if conn.execute('SELECT 1 FROM data_documents WHERE path=?',(path,)).fetchone() is None:
            _set_config(conn,path,{},utc)
        append_record(conn,path,section,entry)
        _touch(conn,path,utc)
        return
    obj = read_document(conn,path,{})
    if not isinstance(obj,dict): raise ValueError('Quellstruktur ist kein Objekt')
    arr = obj.setdefault(section,[])
    if not isinstance(arr,list): raise ValueError('Zielwert ist keine Liste')
    arr.append(entry)
    write_document(conn,path,obj,utc)


def replace_object_field(conn,path,field,value,utc):
    if field in COLLECTIONS.get(PurePosixPath(path).stem,()):
        raise ValueError('Fachliche Sammlung nur über write_collection ändern')
    obj = _document_config(conn,path,{})
    if not isinstance(obj,dict): raise ValueError('Quellstruktur ist kein Objekt')
    obj[field]=value
    _set_config(conn,path,obj,utc)


def update_document_fields(conn,path,document,utc):
    old = read_document(conn,path,None)
    if old != document:
        write_document(conn,path,document,utc)


def search(conn,section,query,limit=50,*,prefix_only=False):
    """Case-folded lookup; optional indexed prefix search for large collections.

    Default substring mode retains existing user-facing search semantics.
    """
    phrase=str(query).casefold()
    size=max(1,min(int(limit),500))
    if prefix_only:
        rows=conn.execute("""SELECT payload_json FROM business_records
            WHERE section=? AND ((display_name_folded>=? AND display_name_folded<?)
                 OR (reference_folded>=? AND reference_folded<?))
            ORDER BY ordinal LIMIT ?""",
            (section,phrase,phrase+'\U0010ffff',phrase,phrase+'\U0010ffff',size)).fetchall()
    else:
        rows=conn.execute("""SELECT payload_json FROM business_records
            WHERE section=? AND (instr(display_name_folded,?)>0
                 OR instr(COALESCE(reference_folded,''),?)>0)
            ORDER BY ordinal LIMIT ?""",(section,phrase,phrase,size)).fetchall()
    return [_decode(conn,row[0]) for row in rows]


def list_by_date(conn,source,section,*,start=None,end=None,descending=False,limit=500):
    """Chronological list using the ISO date index; raw date strings stay intact."""
    for name,value in (('start',start),('end',end)):
        if value is not None and _date_iso(value)!=value:
            raise ValueError('Ungültiges ISO-Datum für '+name)
    sql=('SELECT payload_json FROM business_records WHERE source=? AND section=? '
         'AND document_date_iso IS NOT NULL')
    params=[source,section]
    if start is not None:
        sql+=' AND document_date_iso>=?'
        params.append(start)
    if end is not None:
        sql+=' AND document_date_iso<=?'
        params.append(end)
    sql+=' ORDER BY document_date_iso '+('DESC' if descending else 'ASC')+',ordinal LIMIT ?'
    params.append(max(1,min(int(limit),10000)))
    return [_decode(conn,row[0]) for row in conn.execute(sql,params)]


def cleanup_unreferenced_content(conn):
    """Optional maintenance. A hash is deleted only if no live JSON references it.

    This is deliberately *not* performed on startup or after each receipt
    write. All scans are read-only until the reference set is complete.
    """
    used = set()
    def collect(value):
        if isinstance(value,dict):
            if len(value)==1 and _MARKER in value:
                used.add(value[_MARKER])
            else:
                for child in value.values(): collect(child)
        elif isinstance(value,list):
            for child in value: collect(child)
    for (payload,) in conn.execute('SELECT config_json FROM data_documents'):
        collect(json.loads(payload))
    for (payload,) in conn.execute('SELECT payload_json FROM business_records'):
        collect(json.loads(payload))
    removed = 0
    for (sha,) in conn.execute('SELECT sha256 FROM content_objects'):
        if sha not in used:
            removed += conn.execute('DELETE FROM content_objects WHERE sha256=?',(sha,)).rowcount
    return removed
