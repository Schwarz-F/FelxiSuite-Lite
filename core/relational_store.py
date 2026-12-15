"""Verlustfreie relationale Ablage sämtlicher Datenfelder (ohne JSON-Blobs).

Eine Struktur erhält pro Objekt/Array/Skalar einen SQLite-Knoten. Das
`entities_index`-Verzeichnis bildet zusätzlich fachliche Stammdaten indiziert
ab; ein ganzer historischer JSON-Snapshot existiert nicht mehr.
"""
from __future__ import annotations

import json
from pathlib import PurePosixPath

COLLECTIONS = {
    "firmen": ("profiles",), "kunden": ("kunden",),
    "artikel": ("artikel",), "lieferanten": ("lieferanten",),
    "belege": ("belege", "gutscheine"),
    "bestellungen": ("bestellungen",),
    "personal": ("mitarbeiter",), "kontakte": ("__root__",),
    "kasse": ("sammelgruppen",),
}
TYPES = {"dokumenttypen": "dokument", "auftragstypen": "auftrag"}


def create_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS data_documents (
        path TEXT PRIMARY KEY, updated_utc TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS data_nodes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        path TEXT NOT NULL REFERENCES data_documents(path) ON DELETE CASCADE,
        parent_id INTEGER REFERENCES data_nodes(id) ON DELETE CASCADE,
        field_name TEXT, array_index INTEGER,
        data_type TEXT NOT NULL CHECK(data_type IN ('object','array','string','integer','number','boolean','null')),
        scalar_value TEXT)""")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_nodes_parent ON data_nodes(path,parent_id,array_index)")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_nodes_field ON data_nodes(path,parent_id,field_name) WHERE field_name IS NOT NULL")
    conn.execute("""CREATE TABLE IF NOT EXISTS entities_index (
        source TEXT NOT NULL REFERENCES data_documents(path) ON DELETE CASCADE,
        section TEXT NOT NULL, ordinal INTEGER NOT NULL,
        stable_id TEXT, display_name TEXT, reference TEXT, record_type TEXT,
        node_id INTEGER NOT NULL REFERENCES data_nodes(id) ON DELETE CASCADE,
        PRIMARY KEY(source,section,ordinal))""")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_entities_id ON entities_index(source,section,stable_id) WHERE stable_id IS NOT NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_entities_ref ON entities_index(section,reference)")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_entities_name ON entities_index(section,display_name)")
    conn.execute("""CREATE TABLE IF NOT EXISTS types_index (
        kind TEXT NOT NULL, name TEXT NOT NULL, engine TEXT,
        template_name TEXT, active INTEGER NOT NULL,
        node_id INTEGER NOT NULL REFERENCES data_nodes(id) ON DELETE CASCADE,
        PRIMARY KEY(kind,name))""")
    conn.execute("CREATE TABLE IF NOT EXISTS meta(name TEXT PRIMARY KEY,value TEXT NOT NULL)")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS tr_canonical_sources_insert
                    BEFORE INSERT ON data_documents WHEN NEW.path GLOB '*.json'
                    BEGIN SELECT RAISE(ABORT,'JSON-Pfad als SQL-Schlüssel nicht erlaubt'); END""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS tr_canonical_sources_update
                    BEFORE UPDATE OF path ON data_documents WHEN NEW.path GLOB '*.json'
                    BEGIN SELECT RAISE(ABORT,'JSON-Pfad als SQL-Schlüssel nicht erlaubt'); END""")


def _name(entry):
    return next((str(entry[k]) for k in ("name","firma","bezeichnung","titel","vorname") if entry.get(k)), "")


def _reference(entry):
    return next((str(entry[k]) for k in ("rechnungsnummer","nummer","persnr","personalnummer","artikelnummer","kundennr") if entry.get(k) is not None and str(entry[k]).strip()), None)


def _stable_id(entry):
    return next((str(entry[k]).strip() for k in ("id","uuid","uid") if entry.get(k) is not None and str(entry[k]).strip()), None)


def _scalar(value):
    if value is None: return "null", None
    if isinstance(value, bool): return "boolean", "1" if value else "0"
    if isinstance(value, int): return "integer", str(value)
    if isinstance(value, float): return "number", repr(value)
    if isinstance(value, str): return "string", value
    if isinstance(value, dict): return "object", None
    if isinstance(value, list): return "array", None
    raise TypeError(f"Nicht serialisierbarer Wert: {type(value).__name__}")


def write_document(conn, path, data, utc):
    """Schreibt alle Felder atomar. Neue doppelte IDs werden *abgewiesen*."""
    # JSON-Semantik der alten Datenhaltung (Tuple zu Liste, Schluessel zu str).
    data = json.loads(json.dumps(data, ensure_ascii=False, allow_nan=False))
    # Vor dem Loeschen validieren; selbst im Savepoint keine defekte ID importieren.
    for section in COLLECTIONS.get(PurePosixPath(path).stem, ()):
        values = data.get(section, []) if isinstance(data, dict) else []
        if not isinstance(values, list): continue
        ids = [_stable_id(x) for x in values if isinstance(x, dict)]
        ids = [x for x in ids if x is not None]
        if len(ids) != len(set(ids)):
            raise ValueError(f"Doppelte Datensatz-ID in {path}/{section}: Daten nicht geschrieben")
    conn.execute("INSERT INTO data_documents(path,updated_utc) VALUES(?,?) ON CONFLICT(path) DO UPDATE SET updated_utc=excluded.updated_utc", (path,utc))
    conn.execute("DELETE FROM entities_index WHERE source=?",(path,))
    for kind, in conn.execute("SELECT kind FROM types_index WHERE node_id IN (SELECT id FROM data_nodes WHERE path=?)", (path,)).fetchall():
        conn.execute("DELETE FROM types_index WHERE kind=?",(kind,))
    conn.execute("DELETE FROM data_nodes WHERE path=?",(path,))

    section_nodes = {}
    def insert(value, parent=None, field=None, position=None):
        kind, scalar = _scalar(value)
        cur = conn.execute("INSERT INTO data_nodes(path,parent_id,field_name,array_index,data_type,scalar_value) VALUES(?,?,?,?,?,?)", (path,parent,field,position,kind,scalar))
        nid = cur.lastrowid
        if isinstance(value, dict):
            for key, child in value.items():
                child_id = insert(child, nid, str(key), None)
                if parent is None:
                    section_nodes[str(key)] = child_id
        elif isinstance(value, list):
            for i, child in enumerate(value): insert(child,nid,None,i)
        return nid
    insert(data)
    # Mehrfachindizes als *Referenzen*, nicht als zweite Datenkopie.
    basename = PurePosixPath(path).stem
    for section in COLLECTIONS.get(basename, ()):
        values = data.get(section) if isinstance(data, dict) else None
        sid = section_nodes.get(section)
        if not isinstance(values,list) or sid is None: continue
        children = conn.execute("SELECT id,array_index FROM data_nodes WHERE path=? AND parent_id=? ORDER BY array_index",(path,sid)).fetchall()
        for (nid, pos), value in zip(children,values):
            if not isinstance(value,dict): continue
            conn.execute("INSERT INTO entities_index VALUES(?,?,?,?,?,?,?,?)",(path,section,pos,_stable_id(value),_name(value),_reference(value),str(value.get('typ') or value.get('art') or ''),nid))
    kind = TYPES.get(basename)
    if kind and isinstance(data,dict) and not _normalized(conn):
        conn.execute("DELETE FROM types_index WHERE kind=?",(kind,))
        for name, cfg in data.items():
            if not isinstance(cfg,dict): continue
            conn.execute("INSERT INTO types_index VALUES(?,?,?,?,?,?)",(kind,str(name),str(cfg.get('pdf_engine') or 'reportlab'),str(cfg.get('word_layout') or ''),int(bool(cfg.get('aktiv',True) and not cfg.get('intern',False))),section_nodes[name]))


def write_collection(conn, path, section, values, utc):
    '''Aktualisiere nur einen Sammlungsteilbaum in einer SQLite-Transaktion.'''
    if section not in COLLECTIONS.get(PurePosixPath(path).stem, ()):
        raise ValueError(f'Unbekannte Stammdatensammlung: {path}/{section}')
    if not isinstance(values, list):
        raise TypeError('Sammlung muss eine Liste sein')
    values = json.loads(json.dumps(values, ensure_ascii=False, allow_nan=False))
    ids = [_stable_id(item) for item in values if isinstance(item, dict)]
    ids = [key for key in ids if key is not None]
    if len(ids) != len(set(ids)):
        raise ValueError(f'Doppelte Datensatz-ID in {path}/{section}')
    existing = conn.execute('SELECT 1 FROM data_documents WHERE path=?', (path,)).fetchone()
    if existing is None:
        write_document(conn, path, {section: values}, utc)
        return
    root = conn.execute('SELECT id FROM data_nodes WHERE path=? AND parent_id IS NULL', (path,)).fetchone()
    if root is None:
        raise ValueError(f'Fehlende Datenbaumwurzel: {path}')
    root_id = root[0]
    root_type = conn.execute('SELECT data_type FROM data_nodes WHERE id=?', (root_id,)).fetchone()[0]
    if root_type != 'object':
        raise ValueError(f'Stammdatenquelle ist kein Objekt: {path}')
    old = conn.execute('SELECT id FROM data_nodes WHERE path=? AND parent_id=? AND field_name=?',
                       (path, root_id, section)).fetchone()
    conn.execute('DELETE FROM entities_index WHERE source=? AND section=?', (path, section))
    if old:
        conn.execute('DELETE FROM data_nodes WHERE id=?', (old[0],))

    def insert(value, parent=None, field=None, position=None):
        kind, scalar = _scalar(value)
        cur = conn.execute('''INSERT INTO data_nodes(path,parent_id,field_name,array_index,data_type,scalar_value)
                              VALUES(?,?,?,?,?,?)''', (path, parent, field, position, kind, scalar))
        nid = cur.lastrowid
        if isinstance(value, dict):
            for key, child in value.items():
                insert(child, nid, str(key), None)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                insert(child, nid, None, index)
        return nid

    section_id = insert(values, root_id, section)
    rows = conn.execute('''SELECT id,array_index FROM data_nodes
                           WHERE path=? AND parent_id=? ORDER BY array_index''',
                        (path, section_id)).fetchall()
    for (node_id, pos), item in zip(rows, values):
        if isinstance(item, dict):
            conn.execute('INSERT INTO entities_index VALUES(?,?,?,?,?,?,?,?)',
                         (path, section, pos, _stable_id(item), _name(item),
                          _reference(item), str(item.get('typ') or item.get('art') or ''), node_id))
    conn.execute('UPDATE data_documents SET updated_utc=? WHERE path=?', (utc, path))



def append_array_item(conn, path, section, entry, utc):
    """Ein Element an einen Array-Teilbaum anhängen, ohne andere Elemente umzuschreiben.

    Insbesondere die großen Beleg- und Kassenbuchsammlungen enthalten teure
    Unterbäume (inkl. Logos). Der alte Ganzlisten-Save löschte alle Knoten
    und erstellte sie für jeden neuen Kassenbon neu.
    Aufruf erfolgt ausschließlich innerhalb einer SQLite-Transaktion.
    """
    entry = json.loads(json.dumps(entry, ensure_ascii=False, allow_nan=False))
    tracked = section in COLLECTIONS.get(PurePosixPath(path).stem, ())
    if tracked and not isinstance(entry, dict):
        raise TypeError(f"Datensatz in {path}/{section} muss ein Objekt sein")
    root = conn.execute(
        "SELECT id,data_type FROM data_nodes WHERE path=? AND parent_id IS NULL",
        (path,)
    ).fetchone()
    if root is None:
        if conn.execute("SELECT 1 FROM data_documents WHERE path=?", (path,)).fetchone():
            raise ValueError(f"Fehlende Datenbaumwurzel: {path}")
        write_document(conn, path, {section: [entry]}, utc)
        return
    if root[1] != 'object':
        raise ValueError(f"Datenquelle ist kein Objekt: {path}")
    section_row = conn.execute(
        "SELECT id,data_type FROM data_nodes WHERE path=? AND parent_id=? AND field_name=?",
        (path, root[0], section)
    ).fetchone()
    if section_row is None:
        sid = conn.execute(
            "INSERT INTO data_nodes(path,parent_id,field_name,array_index,data_type,scalar_value) "
            "VALUES(?,?,?,NULL,'array',NULL)", (path, root[0], section)
        ).lastrowid
    else:
        sid, kind = section_row
        if kind != 'array':
            raise ValueError(f"{path}/{section} ist keine Liste")
    pos = conn.execute(
        "SELECT COALESCE(MAX(array_index),-1)+1 FROM data_nodes WHERE path=? AND parent_id=?",
        (path, sid)
    ).fetchone()[0]
    if tracked:
        stable_id = _stable_id(entry)
        if stable_id is not None and conn.execute(
            "SELECT 1 FROM entities_index WHERE source=? AND section=? AND stable_id=?",
            (path, section, stable_id)
        ).fetchone():
            raise ValueError(f"Doppelte Datensatz-ID in {path}/{section}")

    def insert(value, parent, field=None, position=None):
        kind, scalar = _scalar(value)
        nid = conn.execute(
            "INSERT INTO data_nodes(path,parent_id,field_name,array_index,data_type,scalar_value) "
            "VALUES(?,?,?,?,?,?)", (path, parent, field, position, kind, scalar)
        ).lastrowid
        if isinstance(value, dict):
            for k, child in value.items():
                insert(child, nid, str(k))
        elif isinstance(value, list):
            for index, child in enumerate(value):
                insert(child, nid, position=index)
        return nid

    nid = insert(entry, sid, position=pos)
    if tracked:
        conn.execute(
            'INSERT INTO entities_index VALUES(?,?,?,?,?,?,?,?)',
            (path, section, pos, _stable_id(entry), _name(entry),
             _reference(entry), str(entry.get('typ') or entry.get('art') or ''), nid)
        )
    conn.execute('UPDATE data_documents SET updated_utc=? WHERE path=?', (utc, path))


def read_document(conn, path, default=None):
    if conn.execute("SELECT 1 FROM data_documents WHERE path=?",(path,)).fetchone() is None:
        return default
    rows = conn.execute("SELECT id,parent_id,field_name,array_index,data_type,scalar_value FROM data_nodes WHERE path=? ORDER BY id",(path,)).fetchall()
    if not rows:
        raise ValueError(f"Fehlende Datenknoten: {path}")
    children = {}
    for row in rows:
        children.setdefault(row[1], []).append(row)
    roots = children.get(None,[])
    if len(roots) != 1:
        raise ValueError(f"Beschädigte Datenbaumwurzel: {path}")
    def convert(row):
        nid, parent, name, position, typ, value = row
        sub = children.get(nid,[])
        if typ == 'object': return {r[2]:convert(r) for r in sub}
        if typ == 'array': return [convert(r) for r in sorted(sub,key=lambda r:r[3])]
        if typ == 'string': return value
        if typ == 'integer': return int(value)
        if typ == 'number': return float(value)
        if typ == 'boolean': return value == '1'
        if typ == 'null': return None
        raise ValueError(f"Unbekannter Datentyp: {typ}")
    return convert(roots[0])


def read_collection(conn, path, section, default=None):
    """Nur die benötigte SQL-Teilstruktur laden, nicht das ganze Dokument.

    Gerade bei vielen Kunden, Artikeln oder Belegen spart das die
    Rekonstruktion anderer Abschnitte und reduziert den Aufwand pro Klick.
    """
    root = conn.execute("""SELECT d.id,d.data_type FROM data_nodes AS d
        WHERE d.path=? AND d.parent_id IS NULL""", (path,)).fetchone()
    if root is None:
        if conn.execute('SELECT 1 FROM data_documents WHERE path=?', (path,)).fetchone():
            raise ValueError(f'Beschädigte SQL-Datenbaumwurzel: {path}')
        return default
    if root[1] != 'object':
        raise ValueError(f'Stammdatenquelle ist kein Objekt: {path}')
    row = conn.execute("""SELECT c.id,c.data_type,c.scalar_value
        FROM data_nodes AS c WHERE c.path=? AND c.parent_id=?
        AND c.field_name=? LIMIT 1""", (path, root[0], section)).fetchone()
    if row is None:
        return default
    root_id, kind, scalar = row
    if kind not in ("object", "array"):
        if kind == 'null': return None
        if kind == 'string': return scalar
        if kind == 'integer': return int(scalar)
        if kind == 'number': return float(scalar)
        if kind == 'boolean': return scalar == '1'
        raise ValueError(f'Ungültiger SQL-Datentyp: {kind}')
    rows = conn.execute("""WITH RECURSIVE branch(id,parent_id,field_name,array_index,data_type,scalar_value) AS (
        SELECT id,parent_id,field_name,array_index,data_type,scalar_value
        FROM data_nodes WHERE id=?
        UNION ALL
        SELECT child.id,child.parent_id,child.field_name,child.array_index,
               child.data_type,child.scalar_value
        -- V14: CTE-Zweig MUSS die äußere Schleife sein. SQLite 3.50
        -- wählte sonst bei Bestandsdaten den path-Index und durchsuchte
        -- für jeden Knoten alle Knoten erneut (~6 s statt ~35 ms bei
        -- 9.000 Nachfahren). CROSS JOIN fixiert diese Reihenfolge.
        FROM branch CROSS JOIN data_nodes AS child
          ON child.path=? AND child.parent_id=branch.id
    ) SELECT * FROM branch ORDER BY id""", (root_id, path)).fetchall()
    children = {}
    for child in rows[1:]:
        children.setdefault(child[1], []).append(child)
    def value(node):
        nid, _parent, _field, _index, typ, scalar = node
        sub = children.get(nid, ())
        if typ == 'object': return {x[2]:value(x) for x in sub}
        if typ == 'array': return [value(x) for x in sorted(sub,key=lambda x:x[3])]
        if typ == 'string': return scalar
        if typ == 'integer': return int(scalar)
        if typ == 'number': return float(scalar)
        if typ == 'boolean': return scalar == '1'
        if typ == 'null': return None
        raise ValueError(f'Unbekannter SQL-Datentyp: {typ}')
    return value(rows[0])


def search(conn, section, query, limit=50):
    query = str(query).casefold()
    rows = conn.execute("SELECT source,section,ordinal FROM entities_index WHERE section=? AND (display_name LIKE ? OR reference LIKE ?) ORDER BY display_name LIMIT ?",(section, '%' + query + '%','%' + query + '%', max(1,min(int(limit),500)))).fetchall()
    cache = {}
    result = []
    for source, section, ordinal in rows:
        if source not in cache: cache[source] = read_document(conn,source,{})
        result.append(cache[source][section][ordinal])
    return result

# ---------------------------------------------------------------------------
# V17: normalized, independently addressable records. The old flexible SQL
# tree remains the canonical representation only for configuration values.
# Business collections are never stored twice.
_legacy_write_document = write_document
_legacy_read_document = read_document
_legacy_write_collection = write_collection
_legacy_read_collection = read_collection
_legacy_append_array_item = append_array_item
_legacy_search = search


def _normalized(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='business_records'").fetchone() is not None


def write_document(conn, path, data, utc):
    if not _normalized(conn):
        return _legacy_write_document(conn, path, data, utc)
    from core import normalized_store as normalized
    sections = COLLECTIONS.get(PurePosixPath(path).stem, ())
    if PurePosixPath(path).stem == 'kontakte' and isinstance(data,list):
        _legacy_write_document(conn,path,{},utc)
        return normalized.replace_collection(conn,path,'__root__',data)
    if sections and isinstance(data, dict):
        values = {key: data[key] for key in sections if key in data}
        config = {key: val for key, val in data.items() if key not in sections}
        # The generic tree holds only non-record attributes; document root and
        # its FK parent must exist before records can be inserted.
        _legacy_write_document(conn, path, config, utc)
        for key in sections:
            if key in values:
                normalized.replace_collection(conn, path, key, values[key])
            else:
                conn.execute('DELETE FROM business_sections WHERE source=? AND section=?', (path,key))
        return
    return _legacy_write_document(conn,path,data,utc)


def read_document(conn,path,default=None):
    value = _legacy_read_document(conn,path,default)
    if _normalized(conn) and PurePosixPath(path).stem == 'kontakte':
        from core import normalized_store as normalized
        records = normalized.read_collection(conn,path,'__root__')
        if records is not None:
            return records
    if not _normalized(conn) or not isinstance(value,dict):
        return value
    from core import normalized_store as normalized
    for section in COLLECTIONS.get(PurePosixPath(path).stem, ()):
        item = normalized.read_collection(conn,path,section)
        if item is not None:
            value[section] = item
    return value


def write_collection(conn,path,section,values,utc):
    if not _normalized(conn):
        return _legacy_write_collection(conn,path,section,values,utc)
    from core import normalized_store as normalized
    if section not in COLLECTIONS.get(PurePosixPath(path).stem, ()):
        raise ValueError(f'Unbekannte Stammdatensammlung: {path}/{section}')
    if conn.execute('SELECT 1 FROM data_documents WHERE path=?',(path,)).fetchone() is None:
        _legacy_write_document(conn,path,{},utc)
    changed = normalized.replace_collection(conn,path,section,values)
    if changed:
        conn.execute('UPDATE data_documents SET updated_utc=? WHERE path=?',(utc,path))


def append_array_item(conn,path,section,item,utc):
    if not _normalized(conn) or section not in COLLECTIONS.get(PurePosixPath(path).stem, ()):
        return _legacy_append_array_item(conn,path,section,item,utc)
    from core import normalized_store as normalized
    if conn.execute('SELECT 1 FROM data_documents WHERE path=?',(path,)).fetchone() is None:
        _legacy_write_document(conn,path,{},utc)
    normalized.append_record(conn,path,section,item)
    conn.execute('UPDATE data_documents SET updated_utc=? WHERE path=?',(utc,path))


def read_collection(conn,path,section,default=None):
    if not _normalized(conn) or section not in COLLECTIONS.get(PurePosixPath(path).stem, ()):
        return _legacy_read_collection(conn,path,section,default)
    from core import normalized_store as normalized
    return normalized.read_collection(conn,path,section,default)


def search(conn, section, query, limit=50):
    if not _normalized(conn):
        return _legacy_search(conn,section,query,limit)
    from core import normalized_store as normalized
    return normalized.search(conn,section,query,limit)


def replace_object_field(conn, path, field, value, utc):
    """Replace just one non-collection root field, preserving sibling node IDs."""
    if field in COLLECTIONS.get(PurePosixPath(path).stem, ()):
        raise ValueError('Verwende write_collection für fachliche Sammlungen')
    if PurePosixPath(path).stem in TYPES and not _normalized(conn):
        # Legacy type indexes depend on top-level names; retain writer.
        doc = read_document(conn,path,{})
        if not isinstance(doc,dict): raise ValueError('Ungültige Objektwurzel')
        doc[field] = value
        return write_document(conn,path,doc,utc)
    value = json.loads(json.dumps(value,ensure_ascii=False,allow_nan=False))
    conn.execute('INSERT OR IGNORE INTO data_documents(path,updated_utc) VALUES(?,?)',(path,utc))
    root = conn.execute('SELECT id,data_type FROM data_nodes WHERE path=? AND parent_id IS NULL',(path,)).fetchone()
    if root is None:
        rootid = conn.execute("INSERT INTO data_nodes(path,parent_id,field_name,array_index,data_type,scalar_value) VALUES(?,NULL,NULL,NULL,'object',NULL)",(path,)).lastrowid
    else:
        rootid,typ = root
        if typ!='object': raise ValueError('Quellstruktur ist kein Objekt')
    old = conn.execute('SELECT id FROM data_nodes WHERE path=? AND parent_id=? AND field_name=?',(path,rootid,field)).fetchone()
    if old:
        conn.execute('DELETE FROM data_nodes WHERE id=?',old)
    def insert(v,parent,f=None,i=None):
        kind,scalar = _scalar(v)
        nid = conn.execute('INSERT INTO data_nodes(path,parent_id,field_name,array_index,data_type,scalar_value) VALUES(?,?,?,?,?,?)',
                           (path,parent,f,i,kind,scalar)).lastrowid
        if isinstance(v,dict):
            for k,ch in v.items(): insert(ch,nid,str(k))
        elif isinstance(v,list):
            for pos,ch in enumerate(v): insert(ch,nid,i=pos)
    insert(value,rootid,field)
    conn.execute('UPDATE data_documents SET updated_utc=? WHERE path=?',(utc,path))


def update_document_fields(conn, path, document, utc):
    """Diff an object-shaped configuration instead of rebuilding every sibling.

    Business collections always use their own normalized API. Non-object
    payloads retain the generic writer. No stale cache is involved.
    """
    if not isinstance(document, dict) or not _normalized(conn):
        return write_document(conn,path,document,utc)
    if COLLECTIONS.get(PurePosixPath(path).stem, ()):
        # Full-document replacement must clear omitted collections as well.
        return write_document(conn,path,document,utc)
    before = read_document(conn,path,{})
    if not isinstance(before,dict):
        return write_document(conn,path,document,utc)
    if before == document:
        return
    removed = set(before) - set(document)
    if removed:
        root = conn.execute('SELECT id FROM data_nodes WHERE path=? AND parent_id IS NULL',(path,)).fetchone()
        if root:
            for field in removed:
                conn.execute('DELETE FROM data_nodes WHERE path=? AND parent_id=? AND field_name=?',
                             (path,root[0],field))
        conn.execute('UPDATE data_documents SET updated_utc=? WHERE path=?',(utc,path))
    for field, value in document.items():
        if field not in before or value != before[field]:
            replace_object_field(conn,path,field,value,utc)
