"""3NF record storage for mutable business collections.

One canonical record, one leaf value; attributes and subobjects reference their
parent instead of copying path, name or customer number into each child. Large
identical strings are stored once by digest. Legacy configuration trees stay in
the generic node store and are not mirrored here.
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict

from core.relational_store import _scalar, _stable_id

# Deduplicating moderately large strings avoids storing receipts' repeated logo
# (base64) on every receipt without changing observable Python field values.
LARGE_TEXT_THRESHOLD = 1024


def create_schema(conn):
    for statement in '''
    CREATE TABLE IF NOT EXISTS business_sections (
        source TEXT NOT NULL REFERENCES data_documents(path) ON DELETE CASCADE,
        section TEXT NOT NULL,
        PRIMARY KEY(source,section)
    );
    CREATE TABLE IF NOT EXISTS business_records (
        id INTEGER PRIMARY KEY,
        source TEXT NOT NULL,
        section TEXT NOT NULL,
        ordinal INTEGER NOT NULL CHECK(ordinal >= 0),
        stable_id TEXT,
        content_sha256 TEXT NOT NULL,
        root_value_id INTEGER UNIQUE REFERENCES business_values(id) ON DELETE SET NULL,
        FOREIGN KEY(source,section) REFERENCES business_sections(source,section) ON DELETE CASCADE,
        UNIQUE(source, section, ordinal)
    );
    CREATE UNIQUE INDEX IF NOT EXISTS ux_business_record_identity
      ON business_records(source, section, stable_id)
      WHERE stable_id IS NOT NULL;
    CREATE INDEX IF NOT EXISTS ix_business_records_section
      ON business_records(section, source, ordinal);
    CREATE TABLE IF NOT EXISTS shared_text_values (
        sha256 TEXT PRIMARY KEY,
        content TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS business_values (
        id INTEGER PRIMARY KEY,
        parent_id INTEGER REFERENCES business_values(id) ON DELETE CASCADE,
        field_name TEXT,
        array_index INTEGER,
        value_type TEXT NOT NULL CHECK (value_type IN
           ('object','array','string','integer','number','boolean','null')),
        scalar_value TEXT,
        shared_hash TEXT REFERENCES shared_text_values(sha256),
        CHECK (shared_hash IS NULL OR (value_type='string' AND scalar_value IS NULL))
    );
    CREATE INDEX IF NOT EXISTS ix_business_values_parent
      ON business_values(parent_id, array_index);
    CREATE INDEX IF NOT EXISTS ix_business_values_lookup
      ON business_values(field_name, scalar_value)
      WHERE scalar_value IS NOT NULL;
    CREATE INDEX IF NOT EXISTS ix_business_values_shared
      ON business_values(shared_hash) WHERE shared_hash IS NOT NULL;
    '''.split(';'):
        if statement.strip():
            conn.execute(statement)
    conn.execute("""CREATE TRIGGER IF NOT EXISTS tr_delete_business_values
      AFTER DELETE ON business_records
      WHEN OLD.root_value_id IS NOT NULL
      BEGIN DELETE FROM business_values WHERE id=OLD.root_value_id; END""")


def _encoded(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def _digest(data):
    return hashlib.sha256(_encoded(data)).hexdigest()


def _insert_value(conn, value, parent=None, field=None, position=None):
    kind, scalar = _scalar(value)
    large_hash = None
    if kind == 'string' and len(scalar) >= LARGE_TEXT_THRESHOLD:
        large_hash = hashlib.sha256(scalar.encode('utf-8')).hexdigest()
        conn.execute('INSERT OR IGNORE INTO shared_text_values(sha256,content) VALUES(?,?)',
                     (large_hash, scalar))
        scalar = None
    nid = conn.execute('''INSERT INTO business_values
      (parent_id,field_name,array_index,value_type,scalar_value,shared_hash)
      VALUES(?,?,?,?,?,?)''', (parent, field, position, kind, scalar, large_hash)).lastrowid
    if isinstance(value, dict):
        for name, child in value.items():
            _insert_value(conn, child, nid, str(name))
    elif isinstance(value, list):
        for i, child in enumerate(value):
            _insert_value(conn, child, nid, position=i)
    return nid


def _put_record(conn, source, section, pos, value):
    stable_id = _stable_id(value) if isinstance(value, dict) else None
    digest = _digest(value)
    rid = conn.execute('''INSERT INTO business_records
       (source,section,ordinal,stable_id,content_sha256) VALUES(?,?,?,?,?)''',
       (source, section, pos, stable_id, digest)).lastrowid
    rootid = _insert_value(conn, value)
    conn.execute('UPDATE business_records SET root_value_id=? WHERE id=?', (rootid, rid))
    return rid


def _delete_records(conn, ids):
    for rid in ids:
        # SQLite ON DELETE CASCADE recursively removes the tree.
        conn.execute('DELETE FROM business_records WHERE id=?', (rid,))


def replace_collection(conn, source, section, records):
    if not isinstance(records, list):
        raise TypeError(f'{source}/{section} muss eine Liste sein')
    records = json.loads(json.dumps(records, ensure_ascii=False, allow_nan=False))
    ids = [_stable_id(x) for x in records if isinstance(x, dict)]
    ids = [x for x in ids if x is not None]
    if len(ids) != len(set(ids)):
        raise ValueError(f'Doppelte Datensatz-ID in {source}/{section}')
    conn.execute('INSERT OR IGNORE INTO business_sections(source,section) VALUES(?,?)',
                 (source,section))
    old = conn.execute('''SELECT id,ordinal,stable_id,content_sha256
        FROM business_records WHERE source=? AND section=? ORDER BY ordinal''',
        (source, section)).fetchall()
    # Old, unchanged rows are left untouched (including large values), even if
    # their position changed. For rows without stable IDs ordinal is the key.
    by_id = {row[2]: row for row in old if row[2] is not None}
    by_ordinal = {row[1]: row for row in old if row[2] is None}
    matched = set()
    updates = []
    additions = []
    for pos, value in enumerate(records):
        stable_id = _stable_id(value) if isinstance(value, dict) else None
        prev = (by_id.get(stable_id) if stable_id is not None else by_ordinal.get(pos))
        digest = _digest(value)
        if prev and prev[0] not in matched and prev[3] == digest:
            matched.add(prev[0])
            if prev[1] != pos:
                updates.append((prev[0], pos))
        else:
            additions.append((pos, value))
    # Remove replaced/deleted records first to avoid stable-ID collisions.
    _delete_records(conn, [r[0] for r in old if r[0] not in matched])
    if updates:
        # Ordinal shifts can collide with UNIQUE(source,section,ordinal), so
        # move retained records outside the currently used range first.
        conn.executemany('UPDATE business_records SET ordinal=? WHERE id=?',
                         [(len(old)+len(records)+i+1, rid) for i,(rid, _pos) in enumerate(updates)])
        conn.executemany('UPDATE business_records SET ordinal=? WHERE id=?',
                         [(pos, rid) for rid, pos in updates])
    for pos, value in additions:
        _put_record(conn, source, section, pos, value)
    changed = bool(additions or updates or len(matched) != len(old))
    if changed:
        vacuum_unused_text(conn)
    return changed


def append_record(conn, source, section, value):
    if not isinstance(value, dict):
        raise TypeError(f'Datensatz in {source}/{section} muss ein Objekt sein')
    stable_id = _stable_id(value)
    if stable_id and conn.execute('''SELECT 1 FROM business_records
      WHERE source=? AND section=? AND stable_id=?''', (source, section, stable_id)).fetchone():
        raise ValueError(f'Doppelte Datensatz-ID in {source}/{section}')
    conn.execute('INSERT OR IGNORE INTO business_sections(source,section) VALUES(?,?)',
                 (source,section))
    pos = conn.execute('''SELECT COALESCE(MAX(ordinal),-1)+1
      FROM business_records WHERE source=? AND section=?''', (source, section)).fetchone()[0]
    _put_record(conn, source, section, pos, value)
    return pos


def _deserialize(rows):
    children = defaultdict(list)
    roots = []
    for row in rows:
        if row[1] is None:
            roots.append(row)
        else:
            children[row[1]].append(row)
    if len(roots) != 1:
        raise ValueError('Datensatz hat keine eindeutige Wurzel')
    def convert(row):
        nid, _parent, field, index, kind, value, _hash = row
        if kind == 'object':
            return {item[2]: convert(item) for item in children[nid]}
        if kind == 'array':
            return [convert(item) for item in sorted(children[nid], key=lambda it: it[3])]
        if kind == 'string': return value
        if kind == 'integer': return int(value)
        if kind == 'number': return float(value)
        if kind == 'boolean': return value == '1'
        if kind == 'null': return None
        raise ValueError(f'Ungültiger Datensatztyp: {kind}')
    return convert(roots[0])


def read_collection(conn, source, section, default=None):
    record_ids = conn.execute('''SELECT id FROM business_records
      WHERE source=? AND section=? ORDER BY ordinal''', (source,section)).fetchall()
    if not record_ids:
        return [] if conn.execute('SELECT 1 FROM business_sections WHERE source=? AND section=?', (source,section)).fetchone() else default
    # Anchor the recursive tree at one root per record. CROSS JOIN forces
    # the parent-driven traversal (SQLite can otherwise choose a costly scan).
    rows = conn.execute('''WITH RECURSIVE branches(rid,id,parent_id,field_name,array_index,value_type,scalar_value,shared_hash) AS (
         SELECT r.id,v.id,v.parent_id,v.field_name,v.array_index,v.value_type,v.scalar_value,v.shared_hash
         FROM business_records r JOIN business_values v ON v.id=r.root_value_id
         WHERE r.source=? AND r.section=?
         UNION ALL
         SELECT branch.rid,v.id,v.parent_id,v.field_name,v.array_index,v.value_type,v.scalar_value,v.shared_hash
         FROM branches AS branch CROSS JOIN business_values AS v ON v.parent_id=branch.id
       ) SELECT b.rid,b.id,b.parent_id,b.field_name,b.array_index,b.value_type,
                COALESCE(b.scalar_value,s.content),b.shared_hash
       FROM branches b LEFT JOIN shared_text_values s ON s.sha256=b.shared_hash
       ORDER BY b.rid,b.id''', (source,section)).fetchall()
    buckets = defaultdict(list)
    for rid, *node in rows:
        buckets[rid].append(tuple(node))
    return [_deserialize(buckets[rid]) for (rid,) in record_ids]


def search(conn, section, query, limit=50):
    """Search named or numbered records; never load unrelated source trees."""
    term = '%' + str(query).casefold() + '%'
    limit = max(1, min(int(limit), 500))
    rows = conn.execute('''SELECT DISTINCT r.id FROM business_records r
      JOIN business_values v ON v.parent_id=r.root_value_id
      LEFT JOIN shared_text_values s ON s.sha256=v.shared_hash
      WHERE r.section=?
      AND v.field_name IN ('name','firma','bezeichnung','titel','vorname',
        'rechnungsnummer','nummer','persnr','personalnummer','artikelnummer','kundennr')
      AND lower(COALESCE(v.scalar_value,s.content,'')) LIKE ?
      ORDER BY r.ordinal LIMIT ?''', (section, term, limit)).fetchall()
    result = []
    for (rid,) in rows:
        values = conn.execute('''WITH RECURSIVE branch(id,parent_id,field_name,array_index,value_type,scalar_value,shared_hash) AS (
            SELECT v.id,v.parent_id,v.field_name,v.array_index,v.value_type,v.scalar_value,v.shared_hash
            FROM business_records r JOIN business_values v ON v.id=r.root_value_id WHERE r.id=?
            UNION ALL
            SELECT v.id,v.parent_id,v.field_name,v.array_index,v.value_type,v.scalar_value,v.shared_hash
            FROM branch CROSS JOIN business_values v ON v.parent_id=branch.id
          ) SELECT b.id,b.parent_id,b.field_name,b.array_index,b.value_type,
            COALESCE(b.scalar_value,s.content),b.shared_hash
            FROM branch b LEFT JOIN shared_text_values s ON s.sha256=b.shared_hash ORDER BY b.id''', (rid,)).fetchall()
        result.append(_deserialize(values))
    return result


def vacuum_unused_text(conn):
    """Collect deduplicated text with no remaining references. Optional maintenance."""
    return conn.execute('''DELETE FROM shared_text_values WHERE NOT EXISTS
        (SELECT 1 FROM business_values WHERE shared_hash=shared_text_values.sha256)''').rowcount
