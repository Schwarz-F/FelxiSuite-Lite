"""Sortware V11: fachlich getrennte Tabellen und flexible JSON-Zusatzfelder.

Nur Kernfelder werden relational indiziert. Unbekannte/benutzerdefinierte Felder
bleiben verlustfrei im Originaldatensatz. V10-Schnittstellen auf Modulebene sind
bewusst kompatibel zur bestehenden Anwendung, nicht zum alten SQL-Schema.
TSE-Simulationsdaten und unabhängige TSE-Datenbanken werden niemals verändert.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import PurePosixPath
from datetime import datetime
from core import compact_store as codec
from core.relational_store import COLLECTIONS, _stable_id

# One table per business domain; source and section are stored for custom
# profiles and multiple future company contexts.
DOMAIN_TABLES = {
    ('firmen','profiles'): 'companies',
    ('kunden','kunden'): 'customers',
    ('lieferanten','lieferanten'): 'suppliers',
    ('personal','mitarbeiter'): 'employees',
    ('artikel','artikel'): 'products',
    ('belege','belege'): 'documents',
    ('belege','gutscheine'): 'vouchers',
    ('bestellungen','bestellungen'): 'purchase_orders',
    ('kasse','sammelgruppen'): 'cash_groups',
    ('kontakte','__root__'): 'contacts',
}
ALL_TABLES = tuple(dict.fromkeys((*DOMAIN_TABLES.values(), 'custom_records')))

# Helper aliases deliberately don't affect persistence or the TSE modules.
_digest = codec._digest
_pack = codec._pack
_decode = codec._decode
_canonical = codec._canonical
_date_iso = codec._date_iso
_cents = codec._cents
_text_decimal = codec._text_decimal
_first_present = codec._first_present
_record_info = codec._record_info


def table_for(source, section):
    table = DOMAIN_TABLES.get((PurePosixPath(source).stem, section), 'custom_records')
    if table not in ALL_TABLES:  # SQL identifiers are never user-controlled
        raise ValueError('Ungültige Fachtabelle')
    return table


def _execute_script_atomically(conn, sql):
    # executescript() implicitly commits SQLite transactions; never use here.
    pending = ''
    for line in sql.splitlines():
        pending += line + '\n'
        if sqlite3.complete_statement(pending):
            conn.execute(pending.strip())
            pending = ''
    if pending.strip():
        raise RuntimeError('Unvollständige SQL-Anweisung')


def create_schema(conn):
    # These tables are safe to call repeatedly, including for a new profile.
    _execute_script_atomically(conn, '''
        CREATE TABLE IF NOT EXISTS data_documents (
            path TEXT PRIMARY KEY, updated_utc TEXT NOT NULL,
            config_json TEXT NOT NULL CHECK(json_valid(config_json))
        );
        CREATE TABLE IF NOT EXISTS content_objects (
            sha256 TEXT PRIMARY KEY, value TEXT, value_blob BLOB,
            encoding TEXT NOT NULL DEFAULT 'text',
            CHECK ((encoding='text' AND value IS NOT NULL AND value_blob IS NULL)
                OR (encoding='base64-image' AND value IS NULL AND value_blob IS NOT NULL))
        );
        CREATE TABLE IF NOT EXISTS collection_sections (
            source TEXT NOT NULL REFERENCES data_documents(path) ON DELETE CASCADE,
            section TEXT NOT NULL, domain TEXT NOT NULL,
            PRIMARY KEY(source,section)
        );
        CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TRIGGER IF NOT EXISTS tr_v11_source_insert BEFORE INSERT ON data_documents
            WHEN NEW.path GLOB '*.json'
            BEGIN SELECT RAISE(ABORT,'Unzulässiger JSON-Dateipfad'); END;
        CREATE TRIGGER IF NOT EXISTS tr_v11_source_update BEFORE UPDATE OF path ON data_documents
            WHEN NEW.path GLOB '*.json'
            BEGIN SELECT RAISE(ABORT,'Unzulässiger JSON-Dateipfad'); END;
    ''')
    for table in ALL_TABLES:
        # Stable generic base only *within each domain*. The full JSON record
        # is authoritative; individual UI designer fields are never discarded.
        conn.execute(f'''CREATE TABLE IF NOT EXISTS {table} (
            id INTEGER PRIMARY KEY,
            source TEXT NOT NULL,
            section TEXT NOT NULL,
            ordinal INTEGER NOT NULL CHECK(ordinal>=0),
            stable_id TEXT,
            display_name TEXT NOT NULL DEFAULT '',
            display_name_folded TEXT NOT NULL DEFAULT '',
            reference TEXT,
            reference_folded TEXT,
            record_type TEXT,
            document_number TEXT,
            document_date_iso TEXT,
            status TEXT,
            company_ref TEXT,
            customer_ref TEXT,
            content_sha256 TEXT NOT NULL,
            payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
            FOREIGN KEY(source,section) REFERENCES collection_sections(source,section) ON DELETE CASCADE,
            UNIQUE(source,section,ordinal)
        )''')
        conn.execute(f'''CREATE UNIQUE INDEX IF NOT EXISTS ux_{table}_stable
            ON {table}(source,section,stable_id) WHERE stable_id IS NOT NULL''')
        conn.execute(f'CREATE INDEX IF NOT EXISTS ix_{table}_list ON {table}(source,section,ordinal)')
        conn.execute(f'CREATE INDEX IF NOT EXISTS ix_{table}_reference ON {table}(source,section,reference)')
        conn.execute(f'CREATE INDEX IF NOT EXISTS ix_{table}_name ON {table}(source,section,display_name_folded)')
        conn.execute(f'CREATE INDEX IF NOT EXISTS ix_{table}_date ON {table}(source,section,document_date_iso) WHERE document_date_iso IS NOT NULL')
    # This relationship may be null when legacy data uses a free-text party ID;
    # never force a guessed link. Future records can bind real IDs.
    if not _column(conn,'documents','customer_id'):
        conn.execute('ALTER TABLE documents ADD COLUMN customer_id INTEGER REFERENCES customers(id) ON DELETE SET NULL')
    if not _column(conn,'documents','company_id'):
        conn.execute('ALTER TABLE documents ADD COLUMN company_id INTEGER REFERENCES companies(id) ON DELETE SET NULL')
    if not _column(conn,'purchase_orders','supplier_id'):
        conn.execute('ALTER TABLE purchase_orders ADD COLUMN supplier_id INTEGER REFERENCES suppliers(id) ON DELETE SET NULL')
    conn.execute('CREATE INDEX IF NOT EXISTS ix_documents_invoice ON documents(source,record_type,document_number)')
    conn.execute('CREATE INDEX IF NOT EXISTS ix_documents_customer ON documents(customer_id)')
    conn.execute('CREATE INDEX IF NOT EXISTS ix_purchase_orders_supplier ON purchase_orders(supplier_id)')
    conn.execute('CREATE INDEX IF NOT EXISTS ix_custom_records_type ON custom_records(source,section,record_type)')
    # Typed columns for reporting, distinct from flexible JSON extensions.
    columns={
        'companies': {'tax_id':'TEXT'},
        'customers': {'customer_number':'TEXT','email':'TEXT'},
        'suppliers': {'supplier_number':'TEXT','email':'TEXT'},
        'employees': {'employee_number':'TEXT','email':'TEXT'},
        'products': {'sku':'TEXT','sales_price_cents':'INTEGER'},
        'documents': {'total_cents':'INTEGER','paid_cents':'INTEGER','due_date_iso':'TEXT'},
        'vouchers': {'voucher_code':'TEXT','voucher_value_cents':'INTEGER'},
        'purchase_orders': {'order_number':'TEXT','supplier_reference':'TEXT'},
        'cash_groups': {'group_name':'TEXT'},
        'contacts': {'email':'TEXT'},
    }
    for domain, fields in columns.items():
        for name,typ in fields.items():
            if not _column(conn,domain,name):
                conn.execute(f'ALTER TABLE {domain} ADD COLUMN {name} {typ}')
            conn.execute(f'CREATE INDEX IF NOT EXISTS ix_{domain}_{name} ON {domain}({name}) WHERE {name} IS NOT NULL')

    for table, parent in (('document_lines','documents'),('purchase_order_lines','purchase_orders')):
        conn.execute(f'''CREATE TABLE IF NOT EXISTS {table} (
            record_id INTEGER NOT NULL REFERENCES {parent}(id) ON DELETE CASCADE,
            source_field TEXT NOT NULL, ordinal INTEGER NOT NULL,
            product_reference TEXT, description TEXT, quantity TEXT,
            unit_price_cents INTEGER, line_total_cents INTEGER,
            PRIMARY KEY(record_id,source_field,ordinal)
        ) WITHOUT ROWID''')
        conn.execute(f'CREATE INDEX IF NOT EXISTS ix_{table}_product ON {table}(product_reference)')
    conn.execute('''CREATE TABLE IF NOT EXISTS document_payments (
        record_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        source_field TEXT NOT NULL, ordinal INTEGER NOT NULL, method TEXT,
        amount_cents INTEGER, payment_reference TEXT,
        PRIMARY KEY(record_id,source_field,ordinal)
    ) WITHOUT ROWID''')
    conn.execute('CREATE INDEX IF NOT EXISTS ix_document_payments_method ON document_payments(method)')

    # Cash and warehouse ledgers remain configurable in their canonical JSON
    # source, but searchable financial/stock fields are relational projections.
    conn.execute('''CREATE TABLE IF NOT EXISTS config_projection_meta (
        source TEXT NOT NULL REFERENCES data_documents(path) ON DELETE CASCADE,
        section TEXT NOT NULL, digest TEXT NOT NULL, PRIMARY KEY(source,section))''')
    conn.execute('''CREATE TABLE IF NOT EXISTS cash_ledger_entries (
        source TEXT NOT NULL REFERENCES data_documents(path) ON DELETE CASCADE,
        ordinal INTEGER NOT NULL, register_number TEXT,
        timestamp TEXT, movement_type TEXT, amount_cents INTEGER,
        balance_cents INTEGER, receipt_number TEXT,
        PRIMARY KEY(source,ordinal)) WITHOUT ROWID''')
    conn.execute('CREATE INDEX IF NOT EXISTS ix_cash_ledger_receipt ON cash_ledger_entries(receipt_number)')
    conn.execute('''CREATE TABLE IF NOT EXISTS cash_register_closures (
        source TEXT NOT NULL REFERENCES data_documents(path) ON DELETE CASCADE,
        ordinal INTEGER NOT NULL, closure_number TEXT, timestamp TEXT,
        expected_cents INTEGER, actual_cents INTEGER, difference_cents INTEGER,
        PRIMARY KEY(source,ordinal)) WITHOUT ROWID''')
    conn.execute('''CREATE TABLE IF NOT EXISTS warehouse_movements (
        source TEXT NOT NULL REFERENCES data_documents(path) ON DELETE CASCADE,
        ordinal INTEGER NOT NULL, timestamp TEXT, movement_type TEXT,
        product_reference TEXT, quantity TEXT, value_cents INTEGER,
        warehouse TEXT, PRIMARY KEY(source,ordinal)) WITHOUT ROWID''')
    conn.execute('CREATE INDEX IF NOT EXISTS ix_warehouse_movements_product ON warehouse_movements(product_reference)')

    # Existing historical number duplicates are preserved; only new conflicts
    # for the same document type are rejected, matching V10 behavior.


def enable_invoice_number_guard(conn):
    """Preserve historical duplicate numbers; guard newly inserted numbers."""
    conn.execute('''CREATE TRIGGER IF NOT EXISTS tr_v11_invoice_insert
       BEFORE INSERT ON documents WHEN NEW.document_number IS NOT NULL
       AND trim(NEW.document_number)<>'' AND NEW.source='belege'
       AND EXISTS (SELECT 1 FROM documents d WHERE d.source=NEW.source
         AND d.document_number=NEW.document_number
         AND COALESCE(d.record_type,'')=COALESCE(NEW.record_type,''))
       BEGIN SELECT RAISE(ABORT,'Belegnummer bereits vergeben'); END''')
    conn.execute('''CREATE TRIGGER IF NOT EXISTS tr_v11_invoice_update
       BEFORE UPDATE OF document_number,record_type,source ON documents
       WHEN NEW.document_number IS NOT NULL AND trim(NEW.document_number)<>''
       AND (NEW.document_number IS NOT OLD.document_number OR NEW.record_type IS NOT OLD.record_type OR NEW.source IS NOT OLD.source)
       AND EXISTS (SELECT 1 FROM documents d WHERE d.id<>OLD.id AND d.source=NEW.source
         AND d.document_number=NEW.document_number
         AND COALESCE(d.record_type,'')=COALESCE(NEW.record_type,''))
       BEGIN SELECT RAISE(ABORT,'Belegnummer bereits vergeben'); END''')


def _column(conn,table,column):
    return any(row[1] == column for row in conn.execute(f'PRAGMA table_info({table})'))


def _config(conn,path,default=None):
    row=conn.execute('SELECT config_json FROM data_documents WHERE path=?',(path,)).fetchone()
    return _decode(conn,row[0]) if row else default


def _sync_config_projections(conn,path,value):
    if not isinstance(value,dict): return
    projection_specs={
        ('kasse','kassenbuch'):'cash_ledger_entries',
        ('kasse','abschluesse'):'cash_register_closures',
        ('warenwirtschaft','journal'):'warehouse_movements',
    }
    for (source,section),table in projection_specs.items():
        if path!=source: continue
        entries=value.get(section,[])
        if not isinstance(entries,list): continue
        digest=_digest(entries)
        old=conn.execute('SELECT digest FROM config_projection_meta WHERE source=? AND section=?',
                         (source,section)).fetchone()
        if old and old[0]==digest: continue
        conn.execute(f'DELETE FROM {table} WHERE source=?',(source,))
        for ordinal,item in enumerate(entries):
            if not isinstance(item,dict): continue
            if table=='cash_ledger_entries':
                fields=(str(item.get('lfd_nr') or ''),str(item.get('zeit') or ''),
                        str(item.get('typ') or ''),_cents(item.get('betrag')),
                        _cents(item.get('saldo')),str(item.get('bon_nr') or ''))
                conn.execute('''INSERT INTO cash_ledger_entries
                    (source,ordinal,register_number,timestamp,movement_type,amount_cents,balance_cents,receipt_number)
                    VALUES(?,?,?,?,?,?,?,?)''',(source,ordinal,*fields))
            elif table=='cash_register_closures':
                fields=(str(item.get('nr') or ''),str(item.get('zeit') or ''),
                        _cents(item.get('soll')),_cents(item.get('ist')),
                        _cents(item.get('differenz')))
                conn.execute('''INSERT INTO cash_register_closures
                    (source,ordinal,closure_number,timestamp,expected_cents,actual_cents,difference_cents)
                    VALUES(?,?,?,?,?,?,?)''',(source,ordinal,*fields))
            else:
                fields=(str(item.get('zeit') or ''),str(item.get('typ') or ''),
                        str(item.get('artikel') or ''),_text_decimal(item.get('menge')),
                        _cents(item.get('wert')),str(item.get('lagerort') or ''))
                conn.execute('''INSERT INTO warehouse_movements
                    (source,ordinal,timestamp,movement_type,product_reference,quantity,value_cents,warehouse)
                    VALUES(?,?,?,?,?,?,?,?)''',(source,ordinal,*fields))
        conn.execute('''INSERT INTO config_projection_meta(source,section,digest) VALUES(?,?,?)
            ON CONFLICT(source,section) DO UPDATE SET digest=excluded.digest''',(source,section,digest))


def _save_config(conn,path,value,utc):
    conn.execute('''INSERT INTO data_documents(path,updated_utc,config_json) VALUES(?,?,?)
       ON CONFLICT(path) DO UPDATE SET updated_utc=excluded.updated_utc,config_json=excluded.config_json''',
       (path,utc,codec._json(_pack(conn,value))))
    _sync_config_projections(conn,path,value)


def _values(conn,value,table):
    stable,name,ref,kind,number,date,status,company,customer=_record_info(value)
    if isinstance(value,dict):
        reference_fields={
            'products':('artikelnr','artikelnummer','sku'),
            'purchase_orders':('bestellnr','bestellnummer'),
            'vouchers':('code',),
            'suppliers':('lieferantennr',),
            'employees':('persnr','personalnummer'),
        }
        if not ref:
            ref=next((str(value[f]) for f in reference_fields.get(table,())
                      if value.get(f) not in (None,'')),None)
        if not date and table=='purchase_orders':
            date=str(value.get('bestelldatum') or value.get('bestellt_am') or '')
    return (stable,name,name.casefold(),ref,ref.casefold() if ref else None,
            kind,number,_date_iso(date),status,company,customer,_digest(value),
            codec._json(_pack(conn,value)))


def _sync_typed(conn,table,rid,value):
    if not isinstance(value,dict): return
    def label(*names):
        for name in names:
            v=value.get(name)
            if v is not None and str(v).strip(): return str(v)
        return None
    typed={
        'companies': {'tax_id':label('ustid','ust_id')},
        'customers': {'customer_number':label('kundennr','kunden_nr'),'email':label('email')},
        'suppliers': {'supplier_number':label('lieferantennr','nummer'),'email':label('email')},
        'employees': {'employee_number':label('persnr','personalnummer'),'email':label('email')},
        'products': {'sku':label('artikelnr','artikelnummer','sku'),
                     'sales_price_cents':_cents(value.get('vk_preis') if value.get('vk_preis') is not None else value.get('preis'))},
        'documents': {'total_cents':_cents(value.get('gesamtbetrag')),
                      'paid_cents':_cents(value.get('bezahlter_betrag')),
                      'due_date_iso':_date_iso(str(value.get('faellig') or ''))},
        'vouchers': {'voucher_code':label('code'),
                     'voucher_value_cents':_cents(value.get('wert'))},
        'purchase_orders': {'order_number':label('bestellnr','bestellnummer','nummer'),
                            'supplier_reference':label('lieferant_id','lieferantennr')},
        'cash_groups': {'group_name':label('name','bezeichnung')},
        'contacts': {'email':label('email')},
    }.get(table,{})
    if typed:
        assignments=','.join(f'{name}=?' for name in typed)
        conn.execute(f'UPDATE {table} SET {assignments} WHERE id=?',(*typed.values(),rid))


def _sync_links(conn, table, rid, value):
    # Bind only *unambiguous* customer/company identifiers.
    if not isinstance(value,dict): return
    if table=='documents':
        for dest, parent, keys in (
            ('customer_id','customers',('kunde_id','kundennr')),
            ('company_id','companies',('unternehmen_id','firma_id'))):
            refs=[str(value[key]) for key in keys if value.get(key) not in (None,'')]
            if not refs: continue
            candidates=conn.execute(f'''SELECT id FROM {parent}
                WHERE stable_id=? OR reference=?''',(refs[0],refs[0])).fetchall()
            if len(candidates)==1:
                conn.execute(f'UPDATE documents SET {dest}=? WHERE id=?',(candidates[0][0],rid))
    elif table=='purchase_orders':
        ref=value.get('lieferant_id') or value.get('lieferantennr')
        if ref:
            candidates=conn.execute('SELECT id FROM suppliers WHERE stable_id=? OR reference=?',
                                    (str(ref),str(ref))).fetchall()
            if len(candidates)==1:
                conn.execute('UPDATE purchase_orders SET supplier_id=? WHERE id=?',(candidates[0][0],rid))


def refresh_links(conn):
    # After import, partners may be inserted *after* their documents.
    for table in ('documents','purchase_orders'):
        for rid,payload in conn.execute(f'SELECT id,payload_json FROM {table}').fetchall():
            _sync_links(conn,table,rid,_decode(conn,payload))


def _project_lines(conn,table,rid,value):
    if not isinstance(value,dict): return
    line_table=('document_lines' if table=='documents'
                else 'purchase_order_lines' if table=='purchase_orders' else None)
    if line_table:
        for field in ('items','positionen','artikel_positionen','leistungen'):
            items=value.get(field)
            if not isinstance(items,list): continue
            for i,item in enumerate(items):
                if not isinstance(item,dict): continue
                conn.execute(f'''INSERT INTO {line_table}
                    (record_id,source_field,ordinal,product_reference,description,quantity,unit_price_cents,line_total_cents)
                    VALUES(?,?,?,?,?,?,?,?)''',
                    (rid,field,i,str(_first_present(item,'artikelnummer','artikel_id') or ''),
                     str(_first_present(item,'bezeichnung','beschreibung','text','name') or ''),
                     _text_decimal(item.get('menge')),
                     _cents(_first_present(item,'einzelpreis','preis')),
                     _cents(_first_present(item,'gesamt','betrag'))))
    if table=='documents':
        for field in ('zahlungen','zahlungsvorgaenge','zahlung'):
            items=value.get(field)
            if isinstance(items,dict): items=[items]
            if not isinstance(items,list): continue
            for i,item in enumerate(items):
                if not isinstance(item,dict): continue
                conn.execute('''INSERT INTO document_payments
                    (record_id,source_field,ordinal,method,amount_cents,payment_reference)
                    VALUES(?,?,?,?,?,?)''',
                    (rid,field,i,str(_first_present(item,'art','methode','typ') or ''),
                     _cents(_first_present(item,'betrag','amount')),
                     str(_first_present(item,'referenz','id') or '')))


def _insert(conn,table,source,section,pos,value):
    values=_values(conn,value,table)
    rid=conn.execute(f'''INSERT INTO {table}
      (source,section,ordinal,stable_id,display_name,display_name_folded,reference,reference_folded,
       record_type,document_number,document_date_iso,status,company_ref,customer_ref,content_sha256,payload_json)
      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',(source,section,pos,*values)).lastrowid
    _sync_typed(conn,table,rid,value)
    _project_lines(conn,table,rid,value)
    _sync_links(conn,table,rid,value)
    return rid


def _update(conn,table,rid,pos,value):
    values=_values(conn,value,table)
    conn.execute(f'''UPDATE {table} SET ordinal=?,stable_id=?,display_name=?,display_name_folded=?,
        reference=?,reference_folded=?,record_type=?,document_number=?,document_date_iso=?,status=?,
        company_ref=?,customer_ref=?,content_sha256=?,payload_json=? WHERE id=?''',
        (pos,*values,rid))
    if table in ('documents','purchase_orders'):
        conn.execute(f'DELETE FROM {"document_lines" if table=="documents" else "purchase_order_lines"} WHERE record_id=?',(rid,))
    if table=='documents':
        conn.execute('DELETE FROM document_payments WHERE record_id=?',(rid,))
        conn.execute('UPDATE documents SET customer_id=NULL,company_id=NULL WHERE id=?',(rid,))
    elif table=='purchase_orders':
        conn.execute('UPDATE purchase_orders SET supplier_id=NULL WHERE id=?',(rid,))
    _sync_typed(conn,table,rid,value)
    _project_lines(conn,table,rid,value)
    _sync_links(conn,table,rid,value)


def replace_collection(conn,source,section,values):
    if not isinstance(values,list): raise TypeError('Sammlung muss eine Liste sein')
    table=table_for(source,section)
    previous=conn.execute(f'''SELECT id,ordinal,stable_id,content_sha256 FROM {table}
        WHERE source=? AND section=? ORDER BY ordinal''',(source,section)).fetchall()
    by_id={r[2]:r for r in previous if r[2] is not None}
    by_ordinal={r[1]:r for r in previous if r[2] is None}
    stable_ids = set()
    retained = set()
    ops = []
    for pos, value in enumerate(values):
        stable_id = _stable_id(value) if isinstance(value, dict) else None
        prev = by_id.get(stable_id) if stable_id is not None else by_ordinal.get(pos)
        unchanged = False
        if prev is not None:
            # Ein passender Hash beweist, dass die gespeicherte kanonische
            # JSON-Fassung bereits passt. Erneutes Dekodieren ist dann unnötig.
            try:
                unchanged = _digest(value) == prev[3]
            except TypeError:
                # Gemischte JSON-Schlüssel werden erst durch _canonical zu Strings.
                pass
        if not unchanged:
            value = _canonical(value)
            stable_id = _stable_id(value) if isinstance(value, dict) else None
            prev = by_id.get(stable_id) if stable_id is not None else by_ordinal.get(pos)
            unchanged = prev is not None and _digest(value) == prev[3]
        if stable_id is not None:
            if stable_id in stable_ids:
                raise ValueError('Doppelte Datensatz-ID: '+source+'/'+section)
            stable_ids.add(stable_id)
        if prev is not None:
            retained.add(prev[0])
        ops.append((pos, value, prev, unchanged))

    conn.execute('INSERT OR IGNORE INTO collection_sections(source,section,domain) VALUES(?,?,?)',
                 (source,section,table))
    changed=(len(previous)!=len(values) or any(
        not unchanged or prev[1]!=pos for pos, _, prev, unchanged in ops))
    if not changed: return False

    # Normalfall: ein Datensatz geändert oder nur am Listenende ergänzt/
    # entfernt. Alle anderen Ordinals und IDs bleiben unangetastet.
    # Echte Umordnungen verwenden weiter den UNIQUE-sicheren Weg unten.
    common=min(len(previous),len(values))
    same_positions=(all(ops[i][2] is not None
                        and ops[i][2][0]==previous[i][0]
                        and ops[i][2][1]==i for i in range(common))
                    and all(prev is None for _, _, prev, _ in ops[common:]))
    if same_positions:
        if len(previous)>len(values):
            conn.execute(f'DELETE FROM {table} '
                         'WHERE source=? AND section=? AND ordinal>=?',
                         (source,section,len(values)))
        for pos,value,prev,unchanged in ops[:common]:
            if not unchanged:
                _update(conn,table,prev[0],pos,value)
        for pos,value,_prev,_unchanged in ops[common:]:
            _insert(conn,table,source,section,pos,value)
        return True
    # This guarantees UNIQUE(source,section,ordinal) while moving rows.
    offset=len(previous)+len(values)+1
    for i,row in enumerate(previous):
        if row[0] in retained:
            conn.execute(f'UPDATE {table} SET ordinal=? WHERE id=?',(offset+i,row[0]))
        else:
            conn.execute(f'DELETE FROM {table} WHERE id=?',(row[0],))
    for pos,value,prev,unchanged in ops:
        if prev is None: _insert(conn,table,source,section,pos,value)
        elif unchanged:
            conn.execute(f'UPDATE {table} SET ordinal=? WHERE id=?',(pos,prev[0]))
        else:
            _update(conn,table,prev[0],pos,value)
    return True


def append_record(conn,source,section,value):
    if not isinstance(value,dict): raise TypeError('Datensatz muss ein Objekt sein')
    table=table_for(source,section)
    conn.execute('INSERT OR IGNORE INTO collection_sections(source,section,domain) VALUES(?,?,?)',
                 (source,section,table))
    stable=_stable_id(value)
    if stable and conn.execute(f'''SELECT 1 FROM {table}
        WHERE source=? AND section=? AND stable_id=?''',(source,section,stable)).fetchone():
        raise ValueError('Doppelte Datensatz-ID')
    ordinal=conn.execute(f'''SELECT COALESCE(MAX(ordinal),-1)+1 FROM {table}
        WHERE source=? AND section=?''',(source,section)).fetchone()[0]
    _insert(conn,table,source,section,ordinal,_canonical(value))
    return ordinal


def write_collection_delta(conn, source, section, basis, updates, neue, utc):
    """Schreibt Änderungen und Anhänge, wenn die Arbeitsbasis noch exakt passt."""
    table = table_for(source, section)
    rows = conn.execute(f'''SELECT id, ordinal, stable_id, content_sha256 FROM {table}
        WHERE source=? AND section=? ORDER BY ordinal''', (source, section)).fetchall()
    if len(rows) != len(basis):
        return False
    try:
        if any(pos != row[1] or _digest(record) != row[3]
               for pos, (record, row) in enumerate(zip(basis, rows))):
            return False
    except (TypeError, ValueError):
        return False  # Die allgemeine Speicherung behandelt kanonische Altwerte.

    geaendert = []
    for pos, record in updates:
        rid, _, stable_id, vorher = rows[pos]
        value = _canonical(record)
        if _stable_id(value) != stable_id:
            return False
        if _digest(value) != vorher:
            geaendert.append((rid, pos, value))

    if not conn.execute('SELECT 1 FROM collection_sections WHERE source=? AND section=?',
                        (source, section)).fetchone():
        return False
    bekannte_ids = {row[2] for row in rows if row[2] is not None}
    anhaenge = []
    for record in neue:
        value = _canonical(record)
        stable_id = _stable_id(value)
        if stable_id is not None:
            if stable_id in bekannte_ids:
                raise ValueError('Doppelte Datensatz-ID: '+source+'/'+section)
            bekannte_ids.add(stable_id)
        anhaenge.append(value)
    for rid, pos, value in geaendert:
        _update(conn, table, rid, pos, value)
    for pos, value in enumerate(anhaenge, start=len(rows)):
        _insert(conn, table, source, section, pos, value)
    if geaendert or anhaenge:
        conn.execute('UPDATE data_documents SET updated_utc=? WHERE path=?', (utc, source))
    return True


def read_collection(conn,path,section,default=None):
    if section not in COLLECTIONS.get(PurePosixPath(path).stem,()):
        doc=_config(conn,path,None)
        return doc.get(section,default) if isinstance(doc,dict) else default
    if conn.execute('SELECT 1 FROM collection_sections WHERE source=? AND section=?',
                    (path,section)).fetchone() is None: return default
    table=table_for(path,section)
    cache={}
    return [codec._unpack(conn,json.loads(payload),cache)
            for (payload,) in conn.execute(f'''SELECT payload_json FROM {table}
                WHERE source=? AND section=? ORDER BY ordinal''',(path,section))]


def write_document(conn,path,data,utc):
    data=_canonical(data)
    sections=COLLECTIONS.get(PurePosixPath(path).stem,())
    if PurePosixPath(path).stem=='kontakte' and isinstance(data,list):
        _save_config(conn,path,{},utc)
        replace_collection(conn,path,'__root__',data)
        return
    if sections and isinstance(data,dict):
        _save_config(conn,path,{key:v for key,v in data.items() if key not in sections},utc)
        for section in sections:
            if section in data: replace_collection(conn,path,section,data[section])
            else: conn.execute('DELETE FROM collection_sections WHERE source=? AND section=?',(path,section))
        return
    _save_config(conn,path,data,utc)


def read_document(conn,path,default=None):
    obj=_config(conn,path,default)
    if PurePosixPath(path).stem=='kontakte':
        contacts=read_collection(conn,path,'__root__')
        if contacts is not None: return contacts
    if isinstance(obj,dict):
        for section in COLLECTIONS.get(PurePosixPath(path).stem,()):
            values=read_collection(conn,path,section)
            if values is not None: obj[section]=values
    return obj


def write_collection(conn,path,section,values,utc):
    if section not in COLLECTIONS.get(PurePosixPath(path).stem,()):
        raise ValueError('Unbekannte Stammdatensammlung: '+path+'/'+section)
    if not conn.execute('SELECT 1 FROM data_documents WHERE path=?',(path,)).fetchone():
        _save_config(conn,path,{},utc)
    if replace_collection(conn,path,section,values):
        conn.execute('UPDATE data_documents SET updated_utc=? WHERE path=?',(utc,path))


def append_array_item(conn,path,section,entry,utc):
    if section in COLLECTIONS.get(PurePosixPath(path).stem,()):
        if not conn.execute('SELECT 1 FROM data_documents WHERE path=?',(path,)).fetchone():
            _save_config(conn,path,{},utc)
        append_record(conn,path,section,entry)
        conn.execute('UPDATE data_documents SET updated_utc=? WHERE path=?',(utc,path))
        return
    obj=read_document(conn,path,{})
    if not isinstance(obj,dict): raise ValueError('Quelle muss ein Objekt sein')
    arr=obj.setdefault(section,[])
    if not isinstance(arr,list): raise ValueError('Zielwert ist keine Liste')
    arr.append(entry)
    write_document(conn,path,obj,utc)


def replace_object_field(conn,path,field,value,utc):
    if field in COLLECTIONS.get(PurePosixPath(path).stem,()):
        raise ValueError('Fachliche Sammlung nur über write_collection ändern')
    doc=_config(conn,path,{})
    if not isinstance(doc,dict): raise ValueError('Quelle muss ein Objekt sein')
    doc[field]=value
    _save_config(conn,path,doc,utc)


def update_document_fields(conn,path,data,utc):
    if read_document(conn,path,None)!=data: write_document(conn,path,data,utc)


def search(conn,section,query,limit=50,*,prefix_only=False):
    phrase=str(query).casefold(); size=max(1,min(int(limit),500)); result=[]
    # A section normally maps to one table; multiple sources can share it.
    tables=tuple(dict.fromkeys(table_for(source,section) for source, in
        conn.execute('SELECT DISTINCT source FROM collection_sections WHERE section=?',(section,))))
    for table in tables:
        if prefix_only:
            where='((display_name_folded>=? AND display_name_folded<?) OR (reference_folded>=? AND reference_folded<?))'
            params=(section,phrase,phrase+'\U0010ffff',phrase,phrase+'\U0010ffff',size)
        else:
            where='(instr(display_name_folded,?)>0 OR instr(COALESCE(reference_folded,\'\'),?)>0)'
            params=(section,phrase,phrase,size)
        result += [_decode(conn,payload) for (payload,) in conn.execute(f'''SELECT payload_json
            FROM {table} WHERE section=? AND {where} ORDER BY ordinal LIMIT ?''',params)]
    return result[:size]


def read_record_by_key(conn, source, section, *, stable_id=None, ordinal=None,
                       default=None):
    """Einen Datensatz aus einer SQL-Seite gezielt nachladen, keine Voll-Liste.

    Bei stabiler ID ist auch ein zwischenzeitliches Umsortieren unkritisch.
    Fuer historische Eintraege ohne ID kann der Seiten-Ordinal verwendet
    werden; beide Kriterien gleichzeitig sind nicht zulaessig.
    """
    if section not in COLLECTIONS.get(PurePosixPath(source).stem, ()):
        raise ValueError('Keine indizierte Fachdaten-Sammlung: '+source+'/'+section)
    if (stable_id is None) == (ordinal is None):
        raise ValueError('Genau ein Datensatzschluessel erforderlich')
    table = table_for(source, section)
    if stable_id is not None:
        row = conn.execute(f'''SELECT payload_json FROM {table}
            WHERE source=? AND section=? AND stable_id=?''',
            (source, section, str(stable_id))).fetchone()
    else:
        if isinstance(ordinal, bool) or int(ordinal) != ordinal or ordinal < 0:
            raise ValueError('ordinal muss eine nichtnegative Ganzzahl sein')
        row = conn.execute(f'''SELECT payload_json FROM {table}
            WHERE source=? AND section=? AND ordinal=?''',
            (source, section, int(ordinal))).fetchone()
    return _decode(conn, row[0]) if row is not None else default


def list_record_summaries(conn, source, section, *, offset=0, limit=100,
                          order='ordinal', descending=False, query='',
                          record_type=None, status=None):
    """Seitenweise Fachdaten fuer grosse Listen, OHNE JSON/Medien zu laden.

    Alle Sortierspalten sind fest vorgegeben; SQL-Parameter sind ausschliesslich
    Datenwerte. Ordinal ist immer ein stabiler zweiter Sortierschluessel.
    Bestehende read_collection-Aufrufer und Beleg-Hierarchien bleiben
    unveraendert; der Aufrufer kann Details erst bei Bedarf nachladen.
    """
    if section not in COLLECTIONS.get(PurePosixPath(source).stem, ()):
        raise ValueError('Keine indizierte Fachdaten-Sammlung: '+source+'/'+section)
    if isinstance(offset, bool) or int(offset) != offset or offset < 0:
        raise ValueError('offset muss eine nichtnegative Ganzzahl sein')
    if isinstance(limit, bool) or int(limit) != limit or not 1 <= limit <= 500:
        raise ValueError('limit muss zwischen 1 und 500 liegen')
    sort_columns = {
        'ordinal': 'ordinal',
        'name': 'display_name_folded',
        'date': 'document_date_iso',
        'reference': 'reference_folded',
    }
    if order not in sort_columns:
        raise ValueError('Unbekannte Sortierung: '+str(order))
    table = table_for(source, section)
    where = ['source=?', 'section=?']
    args = [source, section]
    if query:
        needle = str(query).strip().casefold()
        if needle:
            where.append("(instr(display_name_folded,?)>0 OR instr(COALESCE(reference_folded,''),?)>0)")
            args.extend([needle, needle])
    if record_type is not None:
        where.append('record_type=?')
        args.append(str(record_type))
    if status is not None:
        where.append('status=?')
        args.append(str(status))
    filter_sql = ' AND '.join(where)
    total = conn.execute(f'SELECT COUNT(*) FROM {table} WHERE {filter_sql}', args).fetchone()[0]
    direction = 'DESC' if descending else 'ASC'
    column = sort_columns[order]
    # Auf NULL-Werten ist der Ergebnisbereich ebenfalls deterministisch.
    order_sql = f'{column} {direction}'
    if column != 'ordinal':
        order_sql += ', ordinal ASC'
    fields = ('ordinal', 'stable_id', 'display_name', 'reference',
              'record_type', 'document_number', 'document_date_iso',
              'status', 'company_ref', 'customer_ref')
    sql = (f'SELECT {", ".join(fields)} FROM {table} WHERE {filter_sql} '
           f'ORDER BY {order_sql} LIMIT ? OFFSET ?')
    rows = conn.execute(sql, (*args, int(limit), int(offset))).fetchall()
    return {'total': total, 'offset': int(offset), 'limit': int(limit),
            'items': [dict(zip(fields, row)) for row in rows]}


def list_by_date(conn,source,section,*,start=None,end=None,descending=False,limit=500,offset=0):
    for name,value in (('start',start),('end',end)):
        if value is not None and _date_iso(value)!=value:
            raise ValueError('Ungültiges ISO-Datum für '+name)
    table=table_for(source,section)
    sql=f'''SELECT payload_json FROM {table} WHERE source=? AND section=? AND document_date_iso IS NOT NULL'''
    params=[source,section]
    if start is not None: sql+=' AND document_date_iso>=?'; params.append(start)
    if end is not None: sql+=' AND document_date_iso<=?'; params.append(end)
    sql+=' ORDER BY document_date_iso '+('DESC' if descending else 'ASC')+',ordinal LIMIT ?'
    if isinstance(offset, bool) or int(offset) != offset or offset < 0:
        raise ValueError('offset muss eine nichtnegative Ganzzahl sein')
    sql += ' OFFSET ?'
    params.extend([max(1,min(int(limit),10000)), int(offset)])
    return [_decode(conn,payload) for (payload,) in conn.execute(sql,params)]


def cleanup_unreferenced_content(conn):
    used=set()
    def walk(value):
        if isinstance(value,dict):
            if len(value)==1 and codec._MARKER in value: used.add(value[codec._MARKER])
            else:
                for v in value.values(): walk(v)
        elif isinstance(value,list):
            for v in value: walk(v)
    for (payload,) in conn.execute('SELECT config_json FROM data_documents'):
        walk(json.loads(payload))
    for table in ALL_TABLES:
        for (payload,) in conn.execute(f'SELECT payload_json FROM {table}'):
            walk(json.loads(payload))
    removed=0
    for (sha,) in conn.execute('SELECT sha256 FROM content_objects'):
        if sha not in used:
            removed+=conn.execute('DELETE FROM content_objects WHERE sha256=?',(sha,)).rowcount
    return removed
