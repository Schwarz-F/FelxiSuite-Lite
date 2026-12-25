"""Verschlüsselter, ausdrücklich aktivierter Offline-Cache und lokale Maildaten."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import sqlite3
import time
from pathlib import Path
from contextlib import contextmanager
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import keyring

from services import aerion_mail as mail

SERVICE="Sortware.Aerion.Local.v1"
MAX_CACHE=128*1024*1024

def _path(s):
    return Path(s.data_dir)/"aerion_local.sqlite3"

def _key(s, create=False):
    try:
        value=keyring.get_password(SERVICE,s.key)
        if value is None and create:
            value=base64.b64encode(os.urandom(32)).decode()
            keyring.set_password(SERVICE,s.key,value)
            if keyring.get_password(SERVICE,s.key)!=value:raise ValueError()
        if value is None:raise ValueError()
        raw=base64.b64decode(value,validate=True)
        if len(raw)!=32:raise ValueError()
        return raw
    except Exception as e:
        raise mail.MailError("vault_unavailable","Lokaler Mail-Schlüsselbund nicht verfügbar.") from e

@contextmanager
def _db(s,write=False):
    p=_path(s)
    if not write and not p.exists():
        yield None;return
    c=sqlite3.connect(p,timeout=10)
    try:
        if write:
            c.execute("PRAGMA secure_delete=ON")
            c.executescript("""
            CREATE TABLE IF NOT EXISTS prefs(scope TEXT PRIMARY KEY, cache INTEGER NOT NULL, minutes INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS cache_fence(scope TEXT NOT NULL, account TEXT NOT NULL, since INTEGER NOT NULL, PRIMARY KEY(scope,account));
            CREATE TABLE IF NOT EXISTS blobs(scope TEXT NOT NULL, kind TEXT NOT NULL, ident TEXT NOT NULL, account TEXT NOT NULL, data BLOB NOT NULL, updated INTEGER NOT NULL, PRIMARY KEY(scope,kind,ident));
            """)
        yield c
        if write:c.commit()
    finally:c.close()

def _fence(c,s,account=""):
    """Blockiert Beobachtungen, die vor einer Cache-Invalidierung starteten."""
    c.execute("INSERT INTO cache_fence VALUES (?,?,?) ON CONFLICT(scope,account) DO UPDATE SET since=max(since,excluded.since)",
              (s.key,account,time.time_ns()))

def _fresh(c,s,account,started):
    row=c.execute("SELECT coalesce(max(since),0) FROM cache_fence WHERE scope=? AND account IN ('',?)",
                  (s.key,account)).fetchone()
    return started>row[0]

def prefs(s):
    if s is None:return False,0
    with _db(s) as c:
        r=c.execute("SELECT cache,minutes FROM prefs WHERE scope=?",(s.key,)).fetchone() if c else None
        return (bool(r[0]),r[1]) if r else (False,0)

def configure(s,enabled,minutes):
    if minutes not in (0,1,5,10,15,30,60):raise ValueError()
    if enabled:_key(s,True)
    with _db(s,True) as c:
        c.execute("INSERT INTO prefs VALUES (?,?,?) ON CONFLICT(scope) DO UPDATE SET cache=excluded.cache,minutes=excluded.minutes",(s.key,int(enabled),minutes))
        if not enabled:
            _fence(c,s)
            c.execute("DELETE FROM blobs WHERE scope=? AND kind IN ('headers','raw','folders','epoch')",(s.key,))

def _ident(*parts):
    return hashlib.sha256(json.dumps(parts,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()

def _aad(s,kind,ident,account):
    return json.dumps([s.key,kind,ident,account],separators=(",",":")).encode()

def put(s,kind,ident,value,account="",*,cache=False,started=None):
    if cache and not prefs(s)[0]:return
    key=_key(s,not cache)
    nonce=os.urandom(12)
    data=nonce+AESGCM(key).encrypt(nonce,json.dumps(value,ensure_ascii=False).encode(),_aad(s,kind,ident,account))
    with _db(s,True) as c:
        if cache:
            c.execute("BEGIN IMMEDIATE")
            enabled=c.execute("SELECT cache FROM prefs WHERE scope=?",(s.key,)).fetchone()
            if not enabled or not enabled[0] or (started is not None and not _fresh(c,s,account,started)):return
        c.execute("INSERT INTO blobs VALUES (?,?,?,?,?,?) ON CONFLICT(scope,kind,ident) DO UPDATE SET data=excluded.data,updated=excluded.updated,account=excluded.account",(s.key,kind,ident,account,data,time.time_ns()))
        if cache:
            size=c.execute("SELECT coalesce(sum(length(data)),0) FROM blobs WHERE scope=? AND kind IN ('raw','headers','folders','epoch')",(s.key,)).fetchone()[0]
            while size>MAX_CACHE:
                old=c.execute("SELECT kind,ident,length(data) FROM blobs WHERE scope=? AND kind IN ('raw','headers','folders','epoch') ORDER BY CASE WHEN kind='epoch' THEN 1 ELSE 0 END,updated LIMIT 1",(s.key,)).fetchone()
                if not old:break
                c.execute("DELETE FROM blobs WHERE scope=? AND kind=? AND ident=?",(s.key,old[0],old[1]));size-=old[2]

def get(s,kind,ident,account="",*,cache=False):
    if cache and not prefs(s)[0]:return None
    with _db(s) as c:
        record=c.execute("SELECT data FROM blobs WHERE scope=? AND kind=? AND ident=? AND account=?",(s.key,kind,ident,account)).fetchone() if c else None
    if not record:return None
    try:
        raw=bytes(record[0]);return json.loads(AESGCM(_key(s)).decrypt(raw[:12],raw[12:],_aad(s,kind,ident,account)))
    except Exception as e:raise mail.MailError("cache_unavailable","Lokale Maildaten konnten nicht entschlüsselt werden.") from e

def _account(s,ident,expected_key=None):
    a=mail.get_account(s,ident)
    if a is None or (expected_key is not None and a["key"]!=expected_key):raise mail.MailError("scope")
    return a["key"]

def _account_call(call,s,ident,op,key,**payload):
    return call(s,ident,op,expected_key=key,**payload)

def folders(s,ident,*,call=mail.call,expected_key=None,active=lambda:True):
    key=_account(s,ident,expected_key)
    if not active():raise mail.MailError("scope")
    started=time.time_ns()
    try:result=_account_call(call,s,ident,"folders",key)
    except mail.MailError as exc:
        if not active():raise mail.MailError("scope")
        if exc.code not in ("connection_or_auth","timeout","backend_missing","backend_failed","credential_missing"):raise
        _account(s,ident,key)
        cached=get(s,"folders",key,key,cache=True)
        if cached is None:raise
        return cached,True
    if not active() or _account(s,ident,key)!=key:raise mail.MailError("scope")
    try:
        put(s,"folders",key,result,key,cache=True,started=started)
    except mail.MailError:pass
    return result,False

def _cached_pages(s,key,folder,query,before):
    if not prefs(s)[0]:return None
    epoch=get(s,"epoch",_ident(key,folder),key,cache=True)
    if not epoch:return None
    validity=epoch["validity"]
    with _db(s) as c:
        ids=[r[0] for r in c.execute("SELECT ident FROM blobs WHERE scope=? AND kind='headers' AND account=? ORDER BY updated",(s.key,key))] if c else []
    latest={}
    for i in ids:
        page=get(s,"headers",i,key,cache=True)
        if not page or page.get("folder")!=folder or not isinstance(page.get("result"),dict):continue
        result=page["result"]
        if result["validity"]!=validity:continue
        for row in result["messages"]:latest[row["uid"]]=row
    if not latest:return None
    matched=[];needle=query.casefold()
    for uid,row in latest.items():
        if before and uid>=before:continue
        hay=" ".join(str(row.get(k,"")) for k in ("subject","from","to")).casefold()
        if needle and needle not in hay:
            raw=get(s,"raw",_ident(key,folder,validity,uid),key,cache=True)
            if raw:
                try:hay+=" "+mail.parse_message(raw["raw"])["body"].casefold()
                except Exception:pass
            if needle not in hay:continue
        matched.append(row)
    # A different epoch became authoritative during the read; do not
    # return an ambiguous offline search snapshot.
    current=get(s,"epoch",_ident(key,folder),key,cache=True)
    if not current or current.get("validity")!=validity:return None
    matched.sort(key=lambda r:r["uid"],reverse=True)
    return {"validity":validity,"messages":matched[:100],"total":len(matched),"more":len(matched)>100}

def cached_folders(s,ident,*,expected_key=None):
    key=_account(s,ident,expected_key)
    return get(s,"folders",key,key,cache=True)

def _decode_cache(s,cipher,kind,ident,key,blob):
    raw=bytes(blob)
    try:return json.loads(cipher.decrypt(raw[:12],raw[12:],_aad(s,kind,ident,key)))
    except Exception as exc:
        raise mail.MailError("cache_unavailable","Lokale Maildaten konnten nicht entschlüsselt werden.") from exc

def _cached_exact(s,key,folder,kind,cacheid,validity=None):
    if not prefs(s)[0]:return None
    with _db(s) as c:
        if c is None:return None
        c.execute("BEGIN")
        enabled=c.execute("SELECT cache FROM prefs WHERE scope=?",(s.key,)).fetchone()
        if not enabled or not enabled[0]:return None
        eid=_ident(key,folder)
        epoch=c.execute("SELECT data FROM blobs WHERE scope=? AND kind='epoch' AND ident=? AND account=?",(s.key,eid,key)).fetchone()
        record=c.execute("SELECT data FROM blobs WHERE scope=? AND kind=? AND ident=? AND account=?",(s.key,kind,cacheid,key)).fetchone()
        if not epoch or not record:return None
        cipher=AESGCM(_key(s))
        e=_decode_cache(s,cipher,"epoch",eid,key,epoch[0])
        value=_decode_cache(s,cipher,kind,cacheid,key,record[0])
        if kind=="headers":
            value=value.get("result",value);validity=value.get("validity")
        return value if validity is not None and e.get("validity")==validity else None

def cached_page(s,ident,folder,query="",before=0,*,expected_key=None):
    """Sofortiger, explizit aktivierter und exakt kontogebundener Cache."""
    key=_account(s,ident,expected_key)
    return _cached_exact(s,key,folder,"headers",_ident(key,folder,query,before))

def cached_read(s,ident,folder,validity,uid,*,expected_key=None):
    key=_account(s,ident,expected_key)
    return _cached_exact(s,key,folder,"raw",_ident(key,folder,validity,uid),validity)

def _store_observation(s,ident,key,folder,validity,kind,cacheid,value,started,active):
    """Epoch und Daten atomar veröffentlichen; ältere Requests dürfen nie zurücksetzen."""
    if not active() or not prefs(s)[0] or _account(s,ident)!=key:return
    cipher=AESGCM(_key(s))
    def write(c,k,i,v):
        nonce=os.urandom(12)
        blob=nonce+cipher.encrypt(nonce,json.dumps(v,ensure_ascii=False).encode(),_aad(s,k,i,key))
        c.execute("INSERT INTO blobs VALUES (?,?,?,?,?,?) ON CONFLICT(scope,kind,ident) DO UPDATE SET data=excluded.data,updated=excluded.updated,account=excluded.account",
                  (s.key,k,i,key,blob,time.time_ns()))
    with _db(s,True) as c:
        c.execute("BEGIN IMMEDIATE")
        enabled=c.execute("SELECT cache FROM prefs WHERE scope=?",(s.key,)).fetchone()
        if not enabled or not enabled[0] or not active() or not _fresh(c,s,key,started):return
        eid=_ident(key,folder)
        previous=c.execute("SELECT data FROM blobs WHERE scope=? AND kind='epoch' AND ident=? AND account=?",(s.key,eid,key)).fetchone()
        epoch=_decode_cache(s,cipher,"epoch",eid,key,previous[0]) if previous else None
        old_started=int(epoch.get("request_started",0)) if epoch else 0
        if epoch and epoch.get("validity")!=validity:
            # A successful direct read proves its requested UID only. It
            # cannot override an already known, different folder epoch.
            if kind=="raw" or started<old_started:return
        if kind=="headers":
            previous_page=c.execute("SELECT data FROM blobs WHERE scope=? AND kind='headers' AND ident=? AND account=?",(s.key,cacheid,key)).fetchone()
            if previous_page:
                old=_decode_cache(s,cipher,"headers",cacheid,key,previous_page[0])
                if started<int(old.get("request_started",0)):return
            value={**value,"request_started":started}
        if not epoch or started>=old_started:
            write(c,"epoch",eid,{"validity":validity,"request_started":started})
        write(c,kind,cacheid,value)
        size=c.execute("SELECT coalesce(sum(length(data)),0) FROM blobs WHERE scope=? AND kind IN ('raw','headers','folders','epoch')",(s.key,)).fetchone()[0]
        while size>MAX_CACHE:
            old=c.execute("SELECT kind,ident,length(data) FROM blobs WHERE scope=? AND kind IN ('raw','headers','folders','epoch') ORDER BY CASE WHEN kind='epoch' THEN 1 ELSE 0 END,updated LIMIT 1",(s.key,)).fetchone()
            if not old:break
            c.execute("DELETE FROM blobs WHERE scope=? AND kind=? AND ident=?",(s.key,old[0],old[1]));size-=old[2]


def cache_seen(s,ident,folder,validity,uid,seen=True,*,expected_key=None):
    """Bestätigten Server-Flag atomar in passende verschlüsselte Header übernehmen."""
    if not prefs(s)[0]:return
    key=_account(s,ident,expected_key)
    # Ein Schlüsselbundzugriff und eine DB-Transaktion statt pro Seite
    # immer wieder Schlüsselbund/SQLite aufzurufen. AEAD-Bindung bleibt gleich.
    cipher=AESGCM(_key(s))
    def decode(kind,cacheid,blob):
        raw=bytes(blob)
        try:return json.loads(cipher.decrypt(raw[:12],raw[12:],_aad(s,kind,cacheid,key)))
        except Exception as exc:
            raise mail.MailError("cache_unavailable","Lokale Maildaten konnten nicht entschlüsselt werden.") from exc
    with _db(s,True) as c:
        c.execute("BEGIN IMMEDIATE")
        enabled=c.execute("SELECT cache FROM prefs WHERE scope=?",(s.key,)).fetchone()
        if not enabled or not enabled[0]:return
        _fence(c,s,key)
        epoch_id=_ident(key,folder)
        epoch=c.execute("SELECT data FROM blobs WHERE scope=? AND kind='epoch' AND ident=? AND account=?",(s.key,epoch_id,key)).fetchone()
        if not epoch or decode("epoch",epoch_id,epoch[0]).get("validity")!=validity:return
        pages=c.execute("SELECT ident,data FROM blobs WHERE scope=? AND kind='headers' AND account=?",(s.key,key))
        grown=False
        for cacheid,blob in pages:
            page=decode("headers",cacheid,blob)
            if not page or page.get("folder")!=folder:continue
            result=page.get("result") or {}
            if result.get("validity")!=validity:continue
            changed=False
            for row in result.get("messages",[]):
                if row["uid"]==uid and row.get("seen")!=seen:row["seen"]=seen;changed=True
            if not changed:continue
            nonce=os.urandom(12)
            data=nonce+cipher.encrypt(nonce,json.dumps(page,ensure_ascii=False).encode(),_aad(s,"headers",cacheid,key))
            grown=grown or len(data)>len(blob)
            c.execute("UPDATE blobs SET data=?,updated=? WHERE scope=? AND kind='headers' AND ident=? AND account=?",
                      (data,time.time_ns(),s.key,cacheid,key))
        if grown:
            size=c.execute("SELECT coalesce(sum(length(data)),0) FROM blobs WHERE scope=? AND kind IN ('raw','headers','folders','epoch')",(s.key,)).fetchone()[0]
            while size>MAX_CACHE:
                old=c.execute("SELECT kind,ident,length(data) FROM blobs WHERE scope=? AND kind IN ('raw','headers','folders','epoch') ORDER BY CASE WHEN kind='epoch' THEN 1 ELSE 0 END,updated LIMIT 1",(s.key,)).fetchone()
                if not old:break
                c.execute("DELETE FROM blobs WHERE scope=? AND kind=? AND ident=?",(s.key,old[0],old[1]));size-=old[2]


def list_page(s,ident,folder,query="",before=0,*,call=mail.call,active=lambda:True,expected_key=None):
    key=_account(s,ident,expected_key);cacheid=_ident(key,folder,query,before)
    if not active():raise mail.MailError("scope")
    started=time.time_ns()
    try:result=_account_call(call,s,ident,"list",key,folder=folder,query=query,before=before)
    except mail.MailError as e:
        if not active():raise mail.MailError("scope")
        if e.code not in ("connection_or_auth","timeout","backend_missing","backend_failed","credential_missing"):raise
        cached=cached_page(s,ident,folder,query,before,expected_key=key)
        if cached is not None:return cached,True
        cached=_cached_pages(s,key,folder,query,before)
        if cached is None:raise
        return cached,True
    if not active() or _account(s,ident,key)!=key:raise mail.MailError("scope")
    try:
        _store_observation(s,ident,key,folder,result["validity"],"headers",cacheid,{"folder":folder,"query":query,"result":result},started,active)
    except mail.MailError:pass
    return result,False

def read(s,ident,folder,validity,uid,*,call=mail.call,active=lambda:True,expected_key=None):
    key=_account(s,ident,expected_key);cacheid=_ident(key,folder,validity,uid)
    if not active():raise mail.MailError("scope")
    started=time.time_ns()
    try:result=_account_call(call,s,ident,"read",key,folder=folder,validity=validity,uid=uid)
    except mail.MailError as e:
        if not active():raise mail.MailError("scope")
        if e.code not in ("connection_or_auth","timeout","backend_missing","backend_failed","credential_missing"):raise
        cached=cached_read(s,ident,folder,validity,uid,expected_key=key)
        if cached is None:raise
        return cached,True
    if not active() or _account(s,ident,key)!=key:raise mail.MailError("scope")
    try:
        _store_observation(s,ident,key,folder,validity,"raw",cacheid,result,started,active)
    except mail.MailError:pass
    return result,False

def clear(s,account_key=None):
    if not _path(s).exists():return
    with _db(s,True) as c:
        _fence(c,s,account_key or "")
        if account_key:
            c.execute("DELETE FROM blobs WHERE scope=? AND account=? AND kind IN ('headers','raw','folders','epoch')",(s.key,account_key))
        else:c.execute("DELETE FROM blobs WHERE scope=? AND kind IN ('headers','raw','folders','epoch')",(s.key,))

def sync(s,ident,active,*,call=mail.call,per_folder=50):
    if not prefs(s)[0]:raise mail.MailError("cache_disabled","Offline-Speicherung zuerst aktivieren.")
    key=_account(s,ident)
    fs,offline=folders(s,ident,call=call,expected_key=key,active=active)
    if offline:raise mail.MailError("offline","Keine Online-Synchronisation möglich.")
    count=0;skips=0;total_bytes=0
    for f in fs:
        if not active():break
        if "\\Noselect" in (f.get("attributes") or []):continue
        try:data,offline=list_page(s,ident,f["name"],call=call,expected_key=key,active=active)
        except mail.MailError:skips+=1;continue
        if offline:skips+=1;continue
        for row in data["messages"][:per_folder]:
            if not active() or total_bytes>=64*1024*1024 or count>=500:return count,skips,True
            if row.get("size",0)>mail.MAX_RAW:skips+=1;continue
            try:
                raw,offline=read(s,ident,f["name"],data["validity"],row["uid"],call=call,expected_key=key,active=active)
                if offline or get(s,"raw",_ident(key,f["name"],data["validity"],row["uid"]),key,cache=True) is None:skips+=1;continue
                total_bytes+=len(raw["raw"])*3//4;count+=1
            except mail.MailError:skips+=1
    return count,skips,not active()

def records(s,kind):
    return get(s,kind,"all") or []

def save_records(s,kind,rows):
    if kind not in ("contacts","templates"):raise ValueError()
    put(s,kind,"all",rows)

def delete(s,kind,ident):
    if not _path(s).exists():return
    with _db(s,True) as c:c.execute("DELETE FROM blobs WHERE scope=? AND kind=? AND ident=?",(s.key,kind,ident))
