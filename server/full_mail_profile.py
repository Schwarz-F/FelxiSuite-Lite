"""Administrative migration of Aerion's durable, non-keyring metadata.

No live mail services imported. The hashed source scope includes machine-specific
profile path, company ID, owner; retain it unresolved until an administrator
establishes a new authenticated server identity. Never auto-send/replay rows.
"""
from __future__ import annotations
from collections import Counter
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

from server.profile_archive import (ArchiveError, ArchiveEntry, MAX_SNAPSHOT,
    VALUE_SECRET, _canonical, _copy_unchanged, _plain, _sig)

COLUMNS = {
    "accounts": ("scope", "id", "config"),
    "preferences": ("scope", "backend", "account"),
    "receive_preferences": ("scope", "account"),
    "send_journal": ("scope", "operation", "account", "digest", "message_id", "state", "created"),
    "links": ("scope", "account", "folder", "validity", "uid", "record_id"),
}
PK = {
    "accounts": ("scope","id"), "preferences": ("scope",),
    "receive_preferences": ("scope",), "send_journal": ("scope","operation"),
    "links": ("scope","account","folder","validity","uid"),
}
META = frozenset(("name","address","username","imap_host","imap_security","smtp_host",
    "smtp_security","smtp_username","auth","imap_port","smtp_port","oauth_provider",
    "oauth_client_id","id","key","signature","copy_sent"))
LOCAL_CACHE_KINDS = frozenset(("headers","raw","folders","epoch"))
MAIL_NAMES = frozenset("mail/"+table for table in COLUMNS)

def _check_text(value):
    if not isinstance(value, str) or VALUE_SECRET.search(value):
        raise ArchiveError("Nicht klassifizierter Mail-Metadatenwert.")
    return value

def _validate(table, row):
    if not isinstance(row, dict) or set(row) != set(COLUMNS[table]):
        raise ArchiveError("Mail-Tabellenstruktur stimmt nicht.")
    out = dict(row)
    for k,v in out.items():
        if k == "config":
            if not isinstance(v, dict) or not set(v) <= META or v.get("id") != out["id"]:
                raise ArchiveError("Nicht klassifizierte Mail-Kontometadaten.")
            for key, value in v.items():
                if key in {"imap_port","smtp_port"}:
                    if type(value) is not int or not 1<=value<=65535:
                        raise ArchiveError("Ungültiger Mail-Port.")
                elif key=="copy_sent":
                    if type(value) is not bool: raise ArchiveError("Ungültige Mail-Einstellung.")
                else:
                    _check_text(value)
            if v.get("auth") not in {"password","oauth2"}:
                raise ArchiveError("Unbekannte Anmeldeart.")
            # Keep source credential binding hash only; no keyring call/value.
        elif k in {"created","validity","uid"}:
            if type(v) is not int or v < 0: raise ArchiveError("Ungültige Mail-ID.")
        elif v is None and (table,k)==("preferences","account"):
            continue
        else:
            _check_text(v)
    if len(out["scope"]) != 64 or any(c not in "0123456789abcdef" for c in out["scope"]):
        raise ArchiveError("Ungültiger Mail-Quellbereich.")
    return out

def _stable_replica(source, temp, name):
    """Copy closed database and optional WAL, never open the original SQLite."""
    original = source/name
    wal = source/(name+"-wal")
    journal = source/(name+"-journal")
    if journal.exists() or journal.is_symlink(): raise ArchiveError("Mailprofil nicht sauber geschlossen.")
    if not original.exists() and not original.is_symlink():
        if wal.exists() or wal.is_symlink(): raise ArchiveError("Verwaistes Mail-WAL.")
        return None
    files=[original]
    if wal.exists() or wal.is_symlink(): files.append(wal)
    before={p:_sig(_plain(p)) for p in files}
    if sum(s[2] for s in before.values()) > MAX_SNAPSHOT:
        raise ArchiveError("Mail-Metadaten überschreiten Archivgrenze.")
    dest = temp/("mailcopy-"+name)
    for src in files:
        target=dest if src==original else dest.with_name(dest.name+"-wal")
        _copy_unchanged(src,target,MAX_SNAPSHOT)
    if any(_sig(_plain(p))!=sig for p,sig in before.items()) or (wal.exists() != (wal in files)) or journal.exists():
        raise ArchiveError("Mailprofil wurde während der Kopie verändert.")
    return dest

def _table_names(conn):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}

def capture_mail_entries(source, temp, omitted):
    """Called only by manual archive capture, with administrative profile lock."""
    source,temp=Path(source),Path(temp)
    # Copy durable metadata only. Local encrypted drafts/contacts/templates
    # are an explicit omission; never read keyring/decrypted content.
    replica = _stable_replica(source,temp,"aerion_sortware.sqlite3")
    result=[]
    with closing(sqlite3.connect(replica)) if replica else closing(sqlite3.connect(":memory:")) as conn:
        conn.execute("PRAGMA query_only=ON")
        if replica and conn.execute("PRAGMA integrity_check").fetchall()!=[("ok",)]:
            raise ArchiveError("Mailprofil-Integritätsprüfung fehlgeschlagen.")
        actual=_table_names(conn)
        if replica and actual != set(COLUMNS):
            raise ArchiveError("Unbekannte oder fehlende Mail-Metadatentabelle.")
        for table,cols in COLUMNS.items():
            dest=temp/("mail-"+table+".jsonl")
            digest=hashlib.sha256(); size=count=0
            with dest.open("wb") as stream:
                if table in actual:
                    if tuple(r[1] for r in conn.execute(f"PRAGMA table_info({table})"))!=cols:
                        raise ArchiveError("Unbekannte Mail-Metadatenspalte.")
                    rows=conn.execute(f"SELECT {','.join(cols)} FROM {table} ORDER BY {','.join(PK[table])}")
                    for values in rows:
                        row=dict(zip(cols,values))
                        if table=="accounts":
                            try: row["config"]=json.loads(row["config"])
                            except (TypeError, ValueError): raise ArchiveError("Ungültige Mail-Kontometadaten.") from None
                        data=_canonical(_validate(table,row))+b"\n"
                        stream.write(data); digest.update(data); size+=len(data); count+=1
                if table=="accounts" and count: omitted["mail_reauthorization_required"]+=count
            result.append(ArchiveEntry("mail/"+table,dest,size,digest.hexdigest(),count))
    # Do NOT copy the offline database: its entire payload is private encrypted
    # mail. Record presence as explicit omission; no source DB opened.
    local = source/"aerion_local.sqlite3"
    if local.exists() or local.is_symlink():
        _plain(local)
        omitted["mail_encrypted_private_store_not_migrated"]+=1
    return result

def _rows(entry, table):
    digest=hashlib.sha256(); size=count=0
    with entry.path.open("rb") as stream:
        for line in stream:
            digest.update(line); size+=len(line); count+=1
            try: row=_validate(table,json.loads(line))
            except (TypeError,ValueError): raise ArchiveError("Ungültige Mail-Archivzeile.") from None
            if _canonical(row)+b"\n"!=line: raise ArchiveError("Nichtkanonische Mail-Archivzeile.")
            yield row
    if (size,count,digest.hexdigest())!=(entry.size,entry.count,entry.sha256):
        raise ArchiveError("Mail-Archivhash stimmt nicht.")

def plan_mail_entries(entries):
    actual={n for n in entries if n.startswith("mail/")}
    if not actual: return {}
    if actual!=MAIL_NAMES: raise ArchiveError("Mail-Archiveinträge fehlen oder sind unbekannt.")
    for t in COLUMNS:
        for _ in _rows(entries["mail/"+t],t): pass
    return {t:{"count":entries["mail/"+t].count,"sha256":entries["mail/"+t].sha256} for t in COLUMNS}

def _fetch(row,k):
    return row[k] if isinstance(row,dict) else row[0]

def project_mail_entries(conn,profile_id,entries,expected):
    if plan_mail_entries(entries)!=expected: raise ArchiveError("Mail-Importplan stimmt nicht.")
    if not expected:return {}
    from psycopg.types.json import Jsonb
    conn.execute((Path(__file__).parent/"full_mail_profile.sql").read_text(encoding="utf-8"))
    row = conn.execute("""SELECT count(*) AS n FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
       WHERE n.nspname=current_schema() AND c.relname LIKE 'full_mail_%'
       AND (c.relowner<> (SELECT oid FROM pg_roles WHERE rolname=current_user)
       OR EXISTS(SELECT 1 FROM aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a WHERE a.grantee<>c.relowner))""").fetchone()
    if _fetch(row,"n"): raise ArchiveError("Mailtabellen besitzen unerwartete Datenbankrechte.")
    for table,cols in COLUMNS.items():
        for row in _rows(entries["mail/"+table],table):
            values=[Jsonb(row[k]) if k=="config" else row[k] for k in cols]
            sql=f"INSERT INTO full_mail_{table}(profile_id,{','.join(cols)}) VALUES ({','.join(['%s']*(len(cols)+1))})"
            conn.execute(sql,(profile_id,*values))
    return verify_mail_profile(conn,profile_id,expected)

def verify_mail_profile(conn,profile_id,expected):
    if not expected:return {}
    actual={}
    for table,cols in COLUMNS.items():
        order = ",".join(k if k in {"uid","validity"} else k+' COLLATE "C"' for k in PK[table])
        flags={"accounts":("reauthorization_required",True),"send_journal":("replay_allowed",False)}
        check_columns=(*cols,"scope_kind",*((flags[table][0],) if table in flags else ()))
        rows=conn.execute(f"SELECT {','.join(check_columns)} FROM full_mail_{table} WHERE profile_id=%s ORDER BY {order}",(profile_id,))
        digest=hashlib.sha256();count=0
        for row in rows:
            values=dict(row) if isinstance(row,dict) else dict(zip(check_columns,row))
            if values.pop("scope_kind")!="unresolved":
                raise ArchiveError("Mailbereich darf nicht automatisch zugewiesen sein.")
            if table in flags:
                key,required=flags[table]
                if values.pop(key) is not required: raise ArchiveError("Unsichere Mail-Importfreigabe.")
            digest.update(_canonical(_validate(table,values))+b"\n");count+=1
        actual[table]={"count":count,"sha256":digest.hexdigest()}
    if actual!=expected: raise ArchiveError("Mail-Serverprojektion stimmt nicht mit Quelle überein.")
    return actual
