"""Fachbezogene SQLite-V11-Datensatzoperationen (atomar, verlustfrei).

Auch individuelle Felder sind suchbar, selbst wenn sie kein SQL-Kernfeld sind.
Die gespeicherte Nutzlast bleibt für alle frei konfigurierten Formulare erhalten.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from core import database, domain_store, relational_store


class DatensatzKonflikt(RuntimeError):
    """Der Datensatz wurde seit dem Laden geändert."""


def _connexion():
    database.initialize()
    return getattr(database._LOCAL,'connection',None) or database._connection()


def _quelle(path,section):
    source=database._key(path)
    if section not in relational_store.COLLECTIONS.get(source,()):
        raise ValueError('Ungültige Stammdatensammlung: '+source+'/'+section)
    return source


# Indexed, domain-specific keys. All other user-defined fields use JSON1.
INDEXED_FIELDS={
    ('belege','belege','rechnungsnummer'):'document_number',
    ('kunden','kunden','kundennr'):'customer_number',
    ('personal','mitarbeiter','persnr'):'employee_number',
    ('artikel','artikel','artikelnr'):'sku',
    ('lieferanten','lieferanten','lieferantennr'):'supplier_number',
    ('bestellungen','bestellungen','bestellnr'):'order_number',
    ('belege','gutscheine','code'):'voucher_code',
}


def _indexed_field(source,section,field):
    return INDEXED_FIELDS.get((source,section,field))


def _field_path(field):
    if not isinstance(field,str) or not field or '\x00' in field:
        raise ValueError('Ungültiger Feldname')
    return '$.' + json.dumps(field,ensure_ascii=False)


def _field_rows(conn, source, section, field):
    table=domain_store.table_for(source,section)
    # SQL JSON extraction avoids repeatedly decoding every document merely to
    # read one custom attribute; exact matching keeps its original semantics.
    path=_field_path(field)
    return [(rid,ordinal,sha,value) for rid,ordinal,sha,value in conn.execute(f'''
        SELECT id,ordinal,content_sha256,json_extract(payload_json,?)
        FROM {table} WHERE source=? AND section=?''',(path,source,section))]


def _treffer(conn, source, section, field, value):
    if not isinstance(value,str) or not value or not isinstance(field,str) or not field:
        raise ValueError('Datensatzsuche benötigt ein nichtleeres Textfeld')
    table=domain_store.table_for(source,section)
    column=_indexed_field(source,section,field)
    if column:
        rows=conn.execute(f'''SELECT id,ordinal,content_sha256 FROM {table}
            WHERE source=? AND section=? AND {column}=? LIMIT 2''',(source,section,value)).fetchall()
    else:
        path=_field_path(field)
        rows=conn.execute(f'''SELECT id,ordinal,content_sha256 FROM {table}
            WHERE source=? AND section=? AND json_extract(payload_json,?)=? LIMIT 2''',
            (source,section,path,value)).fetchall()
    if not rows:
        # Fallback for arbitrary custom fields containing large shared values
        # and for numeric legacy identifiers (JSON1 preserves numeric types).
        rows=[]
        for rid,ordinal,sha,payload in conn.execute(f'''SELECT id,ordinal,content_sha256,payload_json
            FROM {table} WHERE source=? AND section=?''',(source,section)):
            record=domain_store._decode(conn,payload)
            item=record.get(field) if isinstance(record,dict) else None
            if item is not None and str(item)==value:
                rows.append((rid,ordinal,sha))
                if len(rows)>1: break
    if len(rows)>1:
        raise ValueError(f'Mehrdeutiger Datensatzschlüssel: {field}={value}')
    return rows[0] if rows else None


def _record(conn,table,rid):
    row=conn.execute(f'SELECT payload_json FROM {table} WHERE id=?',(rid,)).fetchone()
    if row is None: raise DatensatzKonflikt('Datensatz wurde gelöscht')
    return domain_store._decode(conn,row[0])


def hole(path,section,feld,wert):
    source=_quelle(path,section)
    conn=_connexion()
    found=_treffer(conn,source,section,feld,str(wert))
    table=domain_store.table_for(source,section)
    return (_record(conn,table,found[0]),found[2]) if found else (None,None)


def sammlungsseite(path, section, nach_ordinal=-1, limit=64):
    """Liest die nächste Seite in Listenreihenfolge ohne erneuten OFFSET-Scan."""
    if not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ValueError('limit muss zwischen 1 und 500 liegen')
    source = _quelle(path, section)
    conn = _connexion()
    table = domain_store.table_for(source, section)
    rows = conn.execute(f'''SELECT ordinal, payload_json FROM {table}
        WHERE source=? AND section=? AND ordinal>? ORDER BY ordinal LIMIT ?''',
        (source, section, nach_ordinal, limit)).fetchall()
    cache = {}
    return [(position, domain_store.codec._unpack(conn, json.loads(payload), cache))
            for position, payload in rows]


def finde_gleich_ohne_datensatzliste(path,section,feld,wert,*,strip=False):
    source=_quelle(path,section)
    conn=_connexion()
    table=domain_store.table_for(source,section)
    path_sql=_field_path(feld)
    target=str(wert or '').strip().casefold() if strip else str(wert or '').casefold()
    # Der bereits gespeicherte Unicode-casefold-Suchschlüssel ist für
    # kanonische Namen und Rechnungsnummern verlustfrei. So liest die Suche
    # nicht mehr alle payload_json-Werte und führt keine N+1-Abfragen aus.
    # Für Sonderfelder (und strip=True) bleibt der allgemeine Vergleich,
    # damit die Semantik alter/individueller Datensätze identisch bleibt.
    folded_column=(
        'display_name_folded' if feld=='name' else
        'reference_folded' if (source,section,feld)==('belege','belege','rechnungsnummer')
        else None)
    if folded_column and not strip and target.strip():
        rows=conn.execute(f'''SELECT payload_json FROM {table}
            WHERE source=? AND section=? AND {folded_column}=?
            ORDER BY ordinal''',(source,section,target))
        return [domain_store._decode(conn,payload) for (payload,) in rows]
    # SQLite's built-in LOWER is ASCII-only. Für frei konfigurierbare Felder
    # muss Python-casefold verwendet werden (z. B. Straße == STRASSE).
    return [_record(conn,table,rid) for rid,value in conn.execute(f'''
      SELECT id,json_extract(payload_json,?) FROM {table}
      WHERE source=? AND section=? ORDER BY ordinal''',(path_sql,source,section))
      if isinstance(value,str) and
      (value.strip().casefold() if strip else value.casefold())==target]


def naechste_prefix_nummer(path,section,feld,prefix,*,nur_ziffern=False):
    source=_quelle(path,section)
    conn=_connexion()
    # Nur passende Werte streamen statt alle IDs, Hashes und Ordinals
    # zunächst als große Python-Liste zu materialisieren. Die letzte
    # Prüfung nutzt weiterhin int()/isdigit() in Python (auch Unicode).
    table=domain_store.table_for(source,section)
    pfad=_field_path(feld)
    values=conn.execute(f'''SELECT json_extract(payload_json,?) FROM {table}
        WHERE source=? AND section=? AND json_type(payload_json,?)='text'
        AND substr(json_extract(payload_json,?),1,?)=?''',
        (pfad,source,section,pfad,pfad,len(prefix),prefix))
    maximum=0
    for (value,) in values:
        rest=value[len(prefix):]
        if nur_ziffern and not rest.isdigit(): continue
        try: maximum=max(maximum,int(rest))
        except (TypeError,ValueError): pass
    return f'{prefix}{maximum+1:04d}'


def _touch(conn,source):
    conn.execute('UPDATE data_documents SET updated_utc=? WHERE path=?',
                 (datetime.now(timezone.utc).isoformat(),source))


def ersetze(path,section,feld,alter_wert,neuer_datensatz,erwartet=None):
    source=_quelle(path,section)
    table=domain_store.table_for(source,section)
    with database.transaction():
        conn=database._LOCAL.connection
        found=_treffer(conn,source,section,feld,str(alter_wert))
        if found is None: raise DatensatzKonflikt('Der Datensatz existiert nicht mehr.')
        rid,pos,fingerprint=found
        if erwartet is not None and erwartet!=fingerprint:
            raise DatensatzKonflikt('Der Datensatz wurde zwischenzeitlich verändert.')
        if not isinstance(neuer_datensatz,dict):
            raise TypeError('Der Stammdatensatz muss ein Objekt sein')
        neuer_wert=str(neuer_datensatz.get(feld) or '')
        anderer=_treffer(conn,source,section,feld,neuer_wert) if neuer_wert else None
        if anderer and anderer[0]!=rid:
            raise ValueError(f'{feld} ist bereits vergeben: {neuer_wert}')
        domain_store._update(conn,table,rid,pos,domain_store._canonical(neuer_datensatz))
        _touch(conn,source)
        return domain_store._digest(neuer_datensatz)


def entferne(path,section,feld,wert,erwartet=None):
    source=_quelle(path,section)
    table=domain_store.table_for(source,section)
    with database.transaction():
        conn=database._LOCAL.connection
        found=_treffer(conn,source,section,feld,str(wert))
        if found is None: raise DatensatzKonflikt('Der Datensatz existiert nicht mehr.')
        if erwartet is not None and erwartet!=found[2]:
            raise DatensatzKonflikt('Der Datensatz wurde zwischenzeitlich verändert.')
        old=_record(conn,table,found[0])
        conn.execute(f'DELETE FROM {table} WHERE id=?',(found[0],))
        _touch(conn,source)
        return old


def sammlung_braucht_stammdaten_reparatur(path,section,*,nummernfeld,standardfelder=()):
    """Existenzprüfung per SQLite JSON1 statt den vollständigen Bestand
    und alle ausgelagerten Medien zu dekodieren (wichtig beim Start).
    """
    source=_quelle(path,section)
    conn=_connexion()
    table=domain_store.table_for(source,section)
    nummer=_field_path(nummernfeld)
    # Python-Falsy wie bisher: fehlend, None, '', 0, False, [], {}.
    checks=["json_extract(payload_json,?) IS NULL",
            "json_extract(payload_json,?) IN ('',0)",
            "(json_type(payload_json,?)='array' AND json_array_length(payload_json,?)=0)",
            "(json_type(payload_json,?)='object' AND json_extract(payload_json,?)='{}')"]
    params=[nummer,nummer,nummer,nummer,nummer,nummer]
    for name in standardfelder:
        checks.append('json_type(payload_json,?) IS NULL')
        params.append(_field_path(name))
    row=conn.execute(f'''SELECT 1 FROM {table}
        WHERE source=? AND section=? AND json_type(payload_json)='object'
        AND ({' OR '.join(checks)}) LIMIT 1''',
        (source,section,*params)).fetchone()
    return row is not None


def belegnummer_vergeben(nummer):
    conn=_connexion()
    return conn.execute('''SELECT 1 FROM documents
        WHERE source='belege' AND section='belege' AND document_number=? LIMIT 1''',
        (str(nummer),)).fetchone() is not None


def alle_belegnummern_ohne_belegdaten():
    conn=_connexion()
    return {value for (value,) in conn.execute('''SELECT document_number FROM documents
        WHERE source='belege' AND section='belege' AND document_number IS NOT NULL''')}

def kunden_nummern_ohne_nutzlast():
    conn = _connexion()
    return {str(n) for (n,) in conn.execute(
        "SELECT customer_number FROM customers WHERE source='kunden' AND section='kunden' AND customer_number IS NOT NULL") if n}


def beleg_kundenreferenzen_ohne_nutzlast():
    """Geschützte historische Nummern ohne Belegkörper/Bildmaterial zu laden."""
    conn = _connexion()
    result = set()
    for vals in conn.execute("""SELECT customer_ref,
        json_extract(payload_json,'$.empfaenger.kundennr'),
        json_extract(payload_json,'$.kundennr')
        FROM documents WHERE source='belege' AND section='belege'"""):
        result.update(str(n).strip() for n in vals if n)
    return result
