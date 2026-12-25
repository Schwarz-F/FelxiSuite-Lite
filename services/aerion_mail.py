"""Nativer Sortware-Maildienst über den vendorten Aerion-Go-Transport.

Nur explizit eingerichtete persönliche Firmen-Mailkonten; kein Import aus
Outlook, privatem Aerion-Profil oder vorhandener IMAP-Konfiguration.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import mimetypes
import os
import re
import sqlite3
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from email.utils import getaddresses
from html.parser import HTMLParser
from pathlib import Path

from core import storage, aerion_runtime

MAX_RAW = 32 * 1024 * 1024
MAX_ATTACHMENTS = 10 * 1024 * 1024
ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = aerion_runtime.UPSTREAM
OPS = {"hello", "secret.set", "secret.delete", "test", "folders", "list",
       "read", "flag", "move", "append_draft", "compose", "send",
       "folder_create", "folder_rename","copy","delete_trash","crypto_import","crypto_protect","crypto_open"}
ERRORS = {
    "credential_missing":"Keine Zugangsdaten im Betriebssystem-Schlüsselbund.",
    "invalid_secret":"Zugangsdaten sind leer, ungültig oder zu lang für den Betriebssystem-Schlüsselbund.",
    "vault_unavailable":"Der Betriebssystem-Schlüsselbund ist nicht verfügbar.",
    "connection_or_auth":"Die verschlüsselte IMAP-Verbindung oder Anmeldung ist fehlgeschlagen.",
    "smtp_connection_or_auth":"IMAP erreichbar, SMTP-Verbindung oder Anmeldung fehlgeschlagen.",
    "folder_unavailable":"Der angegebene Ordner ist nicht verfügbar.",
    "stale_message":"Die Nachricht oder ihre UID-Gültigkeit hat sich geändert. Bitte aktualisieren.",
    "move_unsupported":"Dieser Server unterstützt sicheres Verschieben per IMAP MOVE nicht.",
    "message_too_large":"Nachricht oder Anlage überschreitet die lokale Größenbegrenzung.",
    "message_too_large_or_incomplete":"Nachricht ist zu groß oder wurde unvollständig übertragen.",
    "action_unknown":"Ergebnis unbekannt. Bitte aktualisieren; Aktion nicht automatisch wiederholen.",
    "delete_unsupported":"Endgültiges Löschen nur im zugeordneten Papierkorb und mit UIDPLUS möglich.",
    "crypto_failed":"Verschlüsselung oder Signatur nicht möglich. Kein Klartext-Fallback.",
    "crypto_identity":"Schlüssel/Zertifikat ungültig oder E-Mail-Identität stimmt nicht.",
    "crypto_decrypt":"Entschlüsselung fehlgeschlagen.",
    "unsupported_option":"Diese Versandoption wird vom integrierten Backend noch nicht unterstützt.",
}
ADDR = re.compile(r"^[^\s<>@,;]+@[^\s<>@,;]+\.[^\s<>@,;]+$")
HOST = re.compile(r"^[A-Za-z0-9._:-]{1,253}$")


class MailError(RuntimeError):
    def __init__(self, code, message=None):
        self.code = code
        super().__init__(message or ERRORS.get(code, "Die Mailaktion konnte nicht ausgeführt werden."))


def executable():
    return aerion_runtime.executable(ROOT)


def rpc(op, *, account=None, timeout=90, **payload):
    if op not in OPS:
        raise MailError("unknown_operation")
    try:
        path = executable()
        if sys.platform == "darwin":
            path = aerion_runtime.prepare_macos(path)
    except (ValueError, OSError) as exc:
        raise MailError("backend_missing", str(exc)) from None
    if not path.is_file():
        raise MailError("backend_missing", "Aerion-Backend für dieses System noch nicht gebaut.")
    request = {"protocol": 1, "op": op, **payload}
    if account is not None:
        request["account"] = account
    data = json.dumps(request, ensure_ascii=False, separators=(",",":")).encode()
    if len(data) > 48 * 1024 * 1024:
        raise MailError("message_too_large")
    try:
        # Privater programmgeerbter Pipe-Kanal, keine Ports oder Secrets in argv.
        result = subprocess.run([str(path)], input=data, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=timeout, check=False,
            cwd=str(path.parent), creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    except subprocess.TimeoutExpired:
        raise MailError("action_unknown" if op in {"send","flag","move","copy","delete_trash","append_draft","folder_rename","folder_create"} else "timeout")
    except OSError:
        raise MailError("backend_missing", "Aerion-Backend konnte nicht gestartet werden.")
    if result.returncode or len(result.stdout)>48*1024*1024:
        raise MailError("action_unknown" if op in {"send","move","copy","delete_trash","append_draft"} else "backend_failed")
    try:
        answer=json.loads(result.stdout)
        if not isinstance(answer,dict):
            raise ValueError()
    except (ValueError,TypeError):
        raise MailError("action_unknown" if op=="send" else "backend_failed")
    if not answer.get("ok"):
        raise MailError(str(answer.get("code") or "backend_failed"))
    return answer.get("data")


def available():
    try:
        info=rpc("hello",timeout=8)
        return bool(info and info.get("protocol")==1 and info.get("upstream")==UPSTREAM
                    and (sys.platform!="darwin" or
                         (info.get("goos","darwin")=="darwin"
                          and info.get("goarch",aerion_runtime.mac_arch())==aerion_runtime.mac_arch())))
    except MailError:
        return False


@dataclass(frozen=True)
class Scope:
    data_dir: str
    firma: str
    owner: str
    firma_id: str = ""

    @property
    def key(self):
        return hashlib.sha256(json.dumps([os.path.normcase(self.data_dir),self.firma_id or self.firma,self.owner],
                               ensure_ascii=False).encode()).hexdigest()


# Ein kurzlebiger GUI-Darstellungspass liest dieselben Einstellungen nur
# einmal. Kontextlokal, nicht persistent; kein Einfluss auf Worker oder
# spätere tatsächliche Aktionen.
_PRAESENTATION_EINSTELLUNGEN=ContextVar("aerion_praesentation_einstellungen",default=None)

@contextmanager
def presentation_settings():
    from settings import load_settings
    token=_PRAESENTATION_EINSTELLUNGEN.set(load_settings(include_secrets=False))
    try:yield
    finally:_PRAESENTATION_EINSTELLUNGEN.reset(token)

def darf(app, recht):
    from settings import modul_aktiv
    snapshot=_PRAESENTATION_EINSTELLUNGEN.get()
    if not (modul_aktiv("kommunikation") if snapshot is None else modul_aktiv("kommunikation",snapshot)):
        return False
    if getattr(app,"_gesperrt",False) or getattr(app,"_logged_out",False):
        return False
    s=getattr(app,"session",None)
    return s is None or s.darf(recht)


def scope_for_company(app, firma):
    """Erlaubtes Firmenprofil derselben angemeldeten Person, ohne Aktivierung."""
    if not darf(app,"tab_kommunikation"):return None
    return _scope_identity(app,firma)

def _scope_identity(app, firma):
    """Mandantenidentität für die Backend-Präferenz, ohne Mail-Leserecht."""
    if not firma or getattr(app,"_gesperrt",False) or getattr(app,"_logged_out",False):return None
    firma=str(firma).strip()
    available=getattr(app,"firmenprofile",None)
    if available is not None and firma not in available:return None
    profiles=storage.load_profiles()
    profil=next((p for p in profiles if p.get("profil_name")==firma),None)
    if not profil:return None
    from core.reisevertrag import firmen_id
    session=getattr(app,"session",None)
    owner=(str(session.quelle)+":"+str(session.login)) if session is not None else "lokal:einzel"
    # Beim erstmaligen Nachtragen der Firmen-ID bleibt der alte, namensbasierte
    # Mail-Scope erhalten. Normale Profile verwenden weiter die stabile ID.
    identity=str(profil.get("mail_scope_id") or firmen_id(profil))
    # Doppeltes Altprofil darf nie denselben Mail-Schlüssel unter anderem
    # Firmennamen sichtbar machen. Bei widersprüchlicher ID geschlossen bleiben.
    if any(p.get("profil_name") and p["profil_name"]!=firma and
           str(p.get("mail_scope_id") or firmen_id(p))==identity for p in profiles):return None
    return Scope(str(Path(storage.data_dir()).resolve()),firma,owner,identity)

def scope(app):
    tabs=getattr(app,"tabs",None)
    pick=getattr(tabs,"company_pick",None)
    return scope_for_company(app,pick.currentText().strip() if pick else "")

def company_scopes(app):
    """Nur die aktuell verfügbaren Firmenprofile und dieselbe Benutzeridentität."""
    if not darf(app,"tab_kommunikation") or not darf(app,"akt_mail_lesen"):return []
    names=getattr(app,"firmenprofile",None)
    if names is None:names=[p.get("profil_name") for p in storage.load_profiles()]
    return [s for name in dict.fromkeys(names) if (s:=scope_for_company(app,name)) is not None]

def guard_company(app, expected, recht):
    if expected is None or scope_for_company(app,expected.firma)!=expected or not darf(app,recht):
        raise MailError("scope","Mailzugriff ist in dieser Sitzung nicht freigegeben.")

def guard(app, expected, recht):
    if expected is None or scope(app)!=expected or not darf(app,recht):
        raise MailError("scope", "Mailzugriff ist in dieser Sitzung nicht freigegeben.")


def _path(s):
    return Path(s.data_dir)/"aerion_sortware.sqlite3"


@contextmanager
def db(s, *, write=False):
    p=_path(s)
    if not write and not p.is_file():
        yield None; return
    c=sqlite3.connect(p,timeout=10)
    c.row_factory=sqlite3.Row
    try:
        if write:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS accounts (scope TEXT NOT NULL, id TEXT NOT NULL, config TEXT NOT NULL, PRIMARY KEY(scope,id));
            CREATE TABLE IF NOT EXISTS preferences (scope TEXT PRIMARY KEY, backend TEXT NOT NULL, account TEXT);
            CREATE TABLE IF NOT EXISTS receive_preferences (scope TEXT PRIMARY KEY, account TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS send_journal (scope TEXT NOT NULL, operation TEXT NOT NULL, account TEXT NOT NULL, digest TEXT NOT NULL, message_id TEXT NOT NULL, state TEXT NOT NULL, created INTEGER NOT NULL, PRIMARY KEY(scope,operation));
            CREATE TABLE IF NOT EXISTS links (scope TEXT NOT NULL, account TEXT NOT NULL, folder TEXT NOT NULL, validity INTEGER NOT NULL, uid INTEGER NOT NULL, record_id TEXT NOT NULL, PRIMARY KEY(scope,account,folder,validity,uid));
            """)
        yield c
        if write:
            c.commit()
    finally:
        c.close()


def accounts(s):
    if s is None:return []
    with db(s) as c:
        if c is None:return []
        return [json.loads(row[0]) for row in c.execute("SELECT config FROM accounts WHERE scope=? ORDER BY id",(s.key,))]


def get_account(s, ident):
    return next((a for a in accounts(s) if a["id"]==ident),None)


def valid_address(value):
    return bool(ADDR.fullmatch(value or "") and len(value)<=320 and not any(ord(ch)<32 for ch in value))


def addresses(text):
    if not text.strip():return []
    if "\r" in text or "\n" in text:raise MailError("invalid_address","Ungültige E-Mail-Adresse.")
    result=[]
    for name,address in getaddresses([text.replace(";",",")]):
        if not valid_address(address):raise MailError("invalid_address","Ungültige E-Mail-Adresse.")
        result.append({"name":name,"address":address})
    if not result or len(result)>100:raise MailError("invalid_address","Ungültige Empfängerliste.")
    return result


def normalized_account(s, values, ident=None):
    a={k:str(values.get(k) or "").strip() for k in (
       "name","address","username","imap_host","imap_security","smtp_host",
       "smtp_security","smtp_username","auth")}
    a["address"]=a["address"].lower()
    a["username"]=a["username"] or a["address"]
    a["smtp_username"]=a["smtp_username"] or a["username"]
    a["auth"]=a["auth"] or "password"
    if a["auth"] not in {"password","oauth2"} or not valid_address(a["address"]):
        raise MailError("invalid_account","Gültige Absenderadresse und Anmeldeart angeben.")
    for key in ["imap_host","smtp_host"]:
        if not HOST.fullmatch(a[key]):raise MailError("invalid_account","Ungültiger Mailserver.")
    for key in ["username","smtp_username","name"]:
        if len(a[key])>250 or any(ord(ch)<32 for ch in a[key]):raise MailError("invalid_account")
    for direction in ("imap","smtp"):
        sec=a[direction+"_security"]
        if sec not in ("tls","starttls"):raise MailError("invalid_account","TLS oder STARTTLS wählen.")
        try:a[direction+"_port"]=int(values.get(direction+"_port"))
        except (ValueError,TypeError):raise MailError("invalid_account","Ungültiger Port.")
        if not 1<=a[direction+"_port"]<=65535:raise MailError("invalid_account","Ungültiger Port.")
    if a["auth"]=="oauth2" and values.get("oauth_provider"):
        a["oauth_provider"]=str(values["oauth_provider"])
        a["oauth_client_id"]=str(values.get("oauth_client_id") or "").strip()
    a["id"]=ident or uuid.uuid4().hex
    # Bindung des Passworts an Firma, Benutzer und genaue Endpunkte.
    a["key"]=hashlib.sha256(json.dumps([s.key,a],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    a["signature"]=str(values.get("signature") or "")[:4000]
    a["copy_sent"]=bool(values.get("copy_sent",False))
    return a


def engine_account(a):
    # Keine zusätzlichen UI-/DB-Felder an Go weiterreichen.
    return {k:a[k] for k in ("id","key","address","name","username","imap_host","imap_port",
        "imap_security","smtp_host","smtp_port","smtp_security","smtp_username","auth")}


def mailbox_identity(a):
    """Identität des Empfangspostfachs, nicht Anzeigename oder SMTP-Optionen."""
    return tuple(a.get(k) for k in ("address","username","imap_host","imap_port","imap_security","auth","oauth_provider","oauth_client_id"))


def protect_fachkonto(s, old, new=None):
    """Keep the reply identity of open travel offers available, before touching secrets."""
    if not old or Path(storage.data_dir()).resolve()!=Path(s.data_dir):return
    from core import reisevertrag
    from datetime import datetime,timezone
    profil=next((x for x in storage.load_profiles() if x.get("profil_name")==s.firma),None)
    if not profil:return
    cfg=reisevertrag.postfach(profil)
    if not cfg:return
    def identity(a):return tuple(str(a.get(k,"")).casefold() for k in ("address","imap_host","imap_port","username","imap_security"))
    bound=(str(cfg.get("adresse","")).casefold(),str(cfg.get("host","")).casefold(),str(cfg.get("port",993)),str(cfg.get("benutzer","")).casefold(),"tls")
    if identity(old)!=bound or (new is not None and identity(new)==bound):return
    if any(not v.get("annahme") and datetime.fromisoformat(v["endet_utc"])>datetime.now(timezone.utc) for v in reisevertrag.angebote(profil)):
        raise MailError("mailbox_mismatch","Dieses Antwortkonto wird für offene Reiseangebote benötigt und kann noch nicht entfernt oder geändert werden.")


def save_account(s, values, password, ident=None, *, transport=rpc):
    prev=get_account(s,ident) if ident else None
    if ident and prev is None:raise MailError("scope")
    a=normalized_account(s,values,ident)
    protect_fachkonto(s,prev,a)
    if a.get("oauth_provider"):raise MailError("oauth_reauth","Browser-Anmeldung erforderlich.")
    if not password and (prev is None or a["key"]!=prev["key"]):
        raise MailError("credential_missing","Bei neuen Zugangsdaten oder Serveränderungen das Passwort/Token erneut eingeben.")
    if password:transport("secret.set",account=engine_account(a),password=password)
    try:
        with db(s,write=True) as c:
            c.execute("INSERT INTO accounts VALUES (?,?,?) ON CONFLICT(scope,id) DO UPDATE SET config=excluded.config",
                      (s.key,a["id"],json.dumps(a,ensure_ascii=False)))
            if prev and mailbox_identity(prev)!=mailbox_identity(a):
                c.execute("DELETE FROM links WHERE scope=? AND account=?",(s.key,a["id"]))
    except Exception:
        if password and (prev is None or a["key"]!=prev["key"]):
            try:transport("secret.delete",account=engine_account(a))
            except MailError:pass
        raise
    if prev and prev["key"]!=a["key"]:
        if prev.get("oauth_provider"):
            from services import aerion_local as local
            local.delete(s,"oauth",prev["key"]);local.clear(s,prev["key"])
        else:
            try:transport("secret.delete",account=engine_account(prev))
            except MailError:pass
    return a


def remove_account(s,ident, *, transport=rpc):
    a=get_account(s,ident)
    if a is None:raise MailError("scope")
    protect_fachkonto(s,a)
    if a.get("oauth_provider"):
        from services import aerion_local as local
        local.delete(s,"oauth",a["key"])
    else:transport("secret.delete",account=engine_account(a))
    with db(s,write=True) as c:
        c.execute("DELETE FROM accounts WHERE scope=? AND id=?",(s.key,ident))
        c.execute("DELETE FROM links WHERE scope=? AND account=?",(s.key,ident))
        c.execute("DELETE FROM preferences WHERE scope=? AND account=?",(s.key,ident))
        c.execute("DELETE FROM receive_preferences WHERE scope=? AND account=?",(s.key,ident))


def preference(s):
    if s is None:return "outlook",None
    with db(s) as c:
        r=c.execute("SELECT backend,account FROM preferences WHERE scope=?",(s.key,)).fetchone() if c else None
        return (r[0],r[1]) if r else ("outlook",None)


def set_preference(s,backend,account_id=None):
    if backend not in ("outlook","aerion","outlook_aerion"):
        raise MailError("invalid_backend")
    if backend!="outlook" and not get_account(s,account_id):
        raise MailError("invalid_account")
    with db(s,write=True) as c:
        c.execute("INSERT INTO preferences VALUES (?,?,?) ON CONFLICT(scope) DO UPDATE SET backend=excluded.backend,account=excluded.account",(s.key,backend,account_id))


def call(s,ident,op, *, transport=rpc, expected_key=None, **payload):
    a=get_account(s,ident)
    if a is None or (expected_key is not None and a["key"]!=expected_key):raise MailError("scope")
    if a.get("oauth_provider"):
        from services import aerion_oauth as oauth
        payload["access_token"]=oauth.token(s,a)
    return transport(op,account=engine_account(a),**payload)


def attachment(path):
    p=Path(path)
    if not p.is_file() or p.stat().st_size>MAX_ATTACHMENTS:
        raise MailError("message_too_large","Anhang fehlt oder überschreitet 10 MB.")
    with p.open("rb") as f:raw=f.read(MAX_ATTACHMENTS+1)
    if len(raw)>MAX_ATTACHMENTS:raise MailError("message_too_large")
    return {"filename":p.name,"content_type":mimetypes.guess_type(p.name)[0] or "application/octet-stream",
            "content_base64":base64.b64encode(raw).decode()}

def prepare_attachments(paths, existing=()):
    """Prüft die gesamte Dateiauswahl vor dem Einlesen; bleibt auch bei Wachstum begrenzt."""
    paths=list(paths)
    max_encoded=MAX_ATTACHMENTS*4//3+1024
    existing_size=sum(len(x.get("content_base64","")) for x in existing)
    estimated=existing_size
    for value in paths:
        path=Path(value)
        if not path.is_file():raise MailError("invalid_attachment","Anhang fehlt.")
        n=path.stat().st_size
        estimated+=4*((n+2)//3)
        if n>MAX_ATTACHMENTS or estimated>max_encoded:
            raise MailError("message_too_large","Anhänge dürfen zusammen höchstens 10 MB groß sein.")
    prepared=[];actual=existing_size
    for path in paths:
        item=attachment(path)
        actual+=len(item["content_base64"])
        if actual>max_encoded:raise MailError("message_too_large","Anhänge dürfen zusammen höchstens 10 MB groß sein.")
        prepared.append(item)
    return prepared



def build_message(s,ident,to,subject,body, *, cc="",bcc="",reply_to="",html_body="",
                  attachments=(), in_reply_to="", references=(), transport=rpc):
    a=get_account(s,ident)
    if a is None:raise MailError("scope")
    if any(ord(ch)<32 for ch in subject) or len(subject)>998:raise MailError("invalid_message","Ungültiger Betreff.")
    if sum(len(x.get("content_base64","")) for x in attachments)>MAX_ATTACHMENTS*4//3+1024:
        raise MailError("message_too_large","Gesamtgröße der Anhänge überschreitet 10 MB.")
    message={"from":{"name":a["name"],"address":a["address"]},"to":addresses(to),"cc":addresses(cc),
           "bcc":addresses(bcc),"subject":subject,"text_body":body,"html_body":html_body,
           "attachments":list(attachments),"in_reply_to":in_reply_to,"references":list(references)}
    if reply_to:
        rt=addresses(reply_to)
        if len(rt)!=1:raise MailError("invalid_address")
        message["reply_to"]=rt[0]
    if not (message["to"] or message["cc"] or message["bcc"]):
        raise MailError("invalid_address","Mindestens einen Empfänger angeben.")
    prepared=transport("compose",account=engine_account(a),message=message)
    expected={r["address"].casefold() for kind in ("to","cc","bcc") for r in message[kind]}
    recipients=prepared.get("recipients")
    if (not isinstance(recipients,list) or not all(isinstance(r,str) and valid_address(r) for r in recipients)
            or {r.casefold() for r in recipients}!=expected):
        raise MailError("modified_draft","Die vorbereiteten Empfänger stimmen nicht mit dem Entwurf überein.")
    binding=[s.key,ident,a["key"]]
    prepared["binding"]=binding
    raw=_prepared_raw(prepared)
    prepared["digest"]=_intent_digest(raw,recipients,binding)
    return prepared


def _prepared_raw(prepared):
    encoded=prepared["raw"]
    if len(encoded)>4*((MAX_RAW+2)//3):raise MailError("message_too_large")
    raw=base64.b64decode(encoded,validate=True)
    if not raw or len(raw)>MAX_RAW:raise MailError("message_too_large")
    return raw


def _intent_digest(raw, recipients, binding):
    return hashlib.sha256(raw+b"\x00"+json.dumps([list(recipients),list(binding)],ensure_ascii=False,separators=(",",":")).encode()).hexdigest()


def verify_prepared(s,ident,prepared):
    """Prüft unveränderten MIME-Inhalt und exakt dafür gewähltes Mailkonto."""
    a=get_account(s,ident)
    if a is None or prepared.get("binding")!=[s.key,ident,a["key"]]:
        raise MailError("scope","Der vorbereitete Entwurf gehört nicht zu diesem Mailkonto oder das Konto wurde geändert.")
    raw=_prepared_raw(prepared)
    digest=_intent_digest(raw,prepared["recipients"],prepared["binding"])
    if digest!=prepared.get("digest"):raise MailError("modified_draft")
    return a,raw,digest


def send_prepared(s,ident,prepared,operation, *, sent_folder="",transport=rpc,active=lambda:True):
    if not active():return {"state":"not_sent","sent_copy":False,"cancelled":True}
    a,raw,digest=verify_prepared(s,ident,prepared)
    # OAuth-Erneuerung vor SMTP-Intent; ein Auth-Fehler ist kein begonnener Versand.
    auth={}
    if a.get("oauth_provider"):
        from services import aerion_oauth as oauth
        try:auth["access_token"]=oauth.token(s,a)
        except MailError:return {"state":"not_sent","sent_copy":False}
    # Operation atomar reservieren, bevor irgendein Netzaufruf erfolgt.
    if not active():return {"state":"not_sent","sent_copy":False,"cancelled":True}
    try:
        with db(s,write=True) as c:
            c.execute("INSERT INTO send_journal VALUES (?,?,?,?,?,?,?)",
                (s.key,operation,ident,digest,prepared["message_id"],"unknown",int(time.time())))
    except sqlite3.IntegrityError:
        raise MailError("already_attempted","Dieser Versand wurde bereits begonnen. Keine automatische Wiederholung.")
    if not active():
        with db(s,write=True) as c:
            c.execute("UPDATE send_journal SET state=? WHERE scope=? AND operation=?",("not_sent",s.key,operation))
        return {"state":"not_sent","sent_copy":False,"cancelled":True}
    try:
        result=transport("send",account=engine_account(a),raw=prepared["raw"],
                         recipients=prepared["recipients"],sent_folder=sent_folder,**auth)
        state=result.get("state","unknown")
        if state not in {"accepted","not_sent","unknown"}:state="unknown"
        result["state"]=state
    except Exception:
        # Auch eine unterbrochene RPC nach SMTP-DATA kann angenommen worden sein.
        result={"state":"unknown","sent_copy":False}
    with db(s,write=True) as c:
        c.execute("UPDATE send_journal SET state=? WHERE scope=? AND operation=?",
                  (result["state"],s.key,operation))
    return result


class _PlainHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts=[];self.hidden=0
    def handle_starttag(self,tag,attrs):
        if tag in {"script","style","iframe","object","head"}:self.hidden+=1
        elif not self.hidden and tag in {"br","p","div","li","tr","h1","h2","h3","blockquote"}:self.parts.append("\n")
    def handle_endtag(self,tag):
        if tag in {"script","style","iframe","object","head"} and self.hidden:self.hidden-=1
        elif not self.hidden and tag in {"p","div","li","tr","blockquote"}:self.parts.append("\n")
    def handle_data(self,data):
        if not self.hidden:self.parts.append(data)


class _SafeHTML(HTMLParser):
    """Passives, begrenztes HTML ohne Stilressourcen, Skripte oder Fernbilder."""
    allowed={"p","div","span","br","b","strong","i","em","u","s","blockquote","pre","code","ul","ol","li","table","thead","tbody","tr","td","th","h1","h2","h3","h4","hr","a","center","font","caption"}
    blocked={"script","style","iframe","object","head","svg","form","video","audio"}
    def __init__(self,cids=None):
        super().__init__(convert_charrefs=True);self.parts=[];self.hidden=0
        self.cids=cids or {};self.blocked_images=0
    @staticmethod
    def _style(value):
        parts=[]
        for decl in value.split(";"):
            prop,sep,val=decl.partition(":");prop=prop.strip().lower();val=val.strip()
            if not sep or len(val)>100:continue
            if prop in {"color","background-color","border-color"} and re.fullmatch(r"#[a-fA-F0-9]{3,8}|[a-zA-Z]{3,20}|rgba?\([0-9., %]+\)",val):
                parts.append(prop+":"+val)
            elif prop=="font-family" and re.fullmatch(r"[a-zA-Z0-9 ,-]+",val):
                parts.append(prop+":"+val)
            elif prop=="font-size":
                m=re.fullmatch(r"((?:[0-9]|[1-3][0-9])(?:\.[0-9]+)?)(px|pt)?",val)
                if m:
                    # Viele Newsletter verwenden Null-Pixel-Spacer. Qt
                    # konvertiert diese (auch Unterpixel) in QFont(0) und
                    # meldet Warnungen; kleinste positive Größe erhält den
                    # Spacer weitgehend, ohne ungültigen QFont zu erzeugen.
                    parts.append(prop+":"+("1px" if float(m[1])<1 else m[1]+(m[2] or "px")))
            elif prop in {"line-height","padding","padding-left","padding-right","padding-top","padding-bottom","margin","margin-top","margin-bottom","border-width"}:
                vals=val.split()
                if vals and len(vals)<=4 and all(re.fullmatch(r"(?:[0-9]|[1-3][0-9])(?:\.[0-9]+)?(?:px|pt)?",v) for v in vals):
                    parts.append(prop+":"+val)
            elif prop in {"font-weight","font-style","text-decoration","text-align","vertical-align","border-style","border-collapse"} and re.fullmatch(r"[a-zA-Z0-9 -]+",val):
                parts.append(prop+":"+val)
        return ";".join(parts)
    def handle_starttag(self,tag,attrs):
        from urllib.parse import urlsplit,unquote
        if tag in self.blocked:self.hidden+=1;return
        if self.hidden:return
        attrs=dict(attrs);safe=""
        if tag=="img":
            src=attrs.get("src") or ""
            cid=unquote(src[4:]).strip("<>") if src.lower().startswith("cid:") else ""
            if cid not in self.cids:
                self.blocked_images+=1
                alt=(attrs.get("alt") or "").strip()
                if alt and len(alt)<160:self.parts.append(html.escape(alt))
                return
            safe=' src="'+self.cids[cid]+'"'
        elif tag not in self.allowed:return
        if tag=="a":
            href=dict(attrs).get("href") or ""
            try:
                url=urlsplit(href)
                if url.scheme in ("https","http") and url.hostname and not url.username and not url.password:safe=' href="'+html.escape(href,quote=True)+'"'
            except ValueError:pass
        style=self._style(attrs.get("style") or "")
        if style:safe+=' style="'+html.escape(style,quote=True)+'"'
        if tag in {"table","td","th","tr","div","p","center","font","img"}:
            for prop in ("align","valign"):
                if attrs.get(prop) in {"left","right","center","top","middle","bottom","justify"}:safe+=' '+prop+'="'+attrs[prop]+'"'
            for prop in ("bgcolor","color"):
                if re.fullmatch(r"#[a-fA-F0-9]{3,8}|[a-zA-Z]{3,20}",attrs.get(prop) or ""):safe+=' '+prop+'="'+attrs[prop]+'"'
        if tag in {"table","td","th"}:
            for prop in ("colspan","rowspan","border","cellpadding","cellspacing"):
                value=attrs.get(prop) or ""
                if value.isascii() and value.isdigit() and len(value)<=2 and int(value)<=30:safe+=' '+prop+'="'+value+'"'
            width=attrs.get("width") or ""
            if re.fullmatch(r"[0-9]{1,3}%",width) and int(width[:-1])<=100:safe+=' width="'+width+'"'
            elif tag=="table" and re.fullmatch(r"[0-9]{3,4}",width) and int(width)>=400:safe+=' width="100%"'
        self.parts.append("<"+tag+safe+">")
    def handle_endtag(self,tag):
        if tag in self.blocked:
            self.hidden=max(0,self.hidden-1);return
        if not self.hidden and tag in self.allowed and tag not in ("br","hr"):self.parts.append("</"+tag+">")
    def handle_data(self,data):
        if not self.hidden:self.parts.append(html.escape(data))
    def sanitized(self):return "".join(self.parts)[:500000]


def parse_message(raw_b64):
    if len(raw_b64)>4*((MAX_RAW+2)//3):raise MailError("message_too_large")
    raw=base64.b64decode(raw_b64,validate=True)
    if len(raw)>MAX_RAW:raise MailError("message_too_large")
    msg=BytesParser(policy=policy.default).parsebytes(raw)
    plain=[];rich=[];html_parts=[];safe_html=[];files=[];images={};cids={}
    # walk() would descend into attached message/rfc822 and mix its contents
    # into the primary message; stop at explicit attachments.
    def walk(part,depth=0):
        if depth>20:return
        disp=part.get_content_disposition();name=part.get_filename()
        cid=str(part.get("Content-ID") or "").strip().strip("<>")
        if (cid and disp!="attachment" and part.get_content_type() in ("image/png","image/jpeg","image/gif","image/webp")
                and len(images)<20 and cid not in cids):
            data=part.get_payload(decode=True) or b""
            if 0<len(data)<=2_000_000 and sum(len(x["data"]) for x in images.values())+len(data)<=6_000_000:
                key="mail-image:"+str(len(images))
                cids[cid]=key
                images[key]={"data":data,"content_type":part.get_content_type()}
                if not name:return
        if disp=="attachment" or name:
            data=part.get_payload(decode=True)
            if data is None and part.get_content_type()=="message/rfc822":
                children=part.get_payload();data=children[0].as_bytes() if isinstance(children,list) and children else b""
            if data is not None:
                files.append({"name":Path(str(name or "Anhang").replace("\\","/")).name[:250],
                              "data":data,"content_type":part.get_content_type()})
            return
        if part.is_multipart():
            for child in part.iter_parts():walk(child,depth+1)
        elif part.get_content_type() in ("text/plain","text/html"):
            try:value=part.get_content()
            except Exception:value=(part.get_payload(decode=True) or b"").decode("utf-8","replace")
            if isinstance(value,str):
                if part.get_content_type()=="text/plain":plain.append(value)
                else:
                    parser=_PlainHTML();parser.feed(value);rich.append("".join(parser.parts));html_parts.append(value[:500000])
    walk(msg)
    blocked_images=0
    for value in html_parts:
        safe=_SafeHTML(cids);safe.feed(value);safe_html.append(safe.sanitized());blocked_images+=safe.blocked_images
    content_type=msg.get_content_type()
    smime_type=str(msg.get_param("smime-type") or "").lower()
    encrypted=content_type=="multipart/encrypted" or (content_type in ("application/pkcs7-mime","application/x-pkcs7-mime") and smime_type!="signed-data") or any("-----BEGIN PGP MESSAGE-----" in r for r in plain)
    signed=content_type=="multipart/signed" or smime_type=="signed-data" or any("-----BEGIN PGP SIGNED MESSAGE-----" in r for r in plain)
    notice="Verschlüsselte E-Mail: Entschlüsselung noch nicht verfügbar." if encrypted else "Signierte E-Mail: Signatur nicht verifiziert." if signed else ""
    if encrypted:plain=[notice];rich=[];safe_html=[];images={};blocked_images=0
    return {"encrypted":encrypted,"security_notice":notice,"from":str(msg.get("From","")),"to":str(msg.get("To","")),"cc":str(msg.get("Cc","")),
            "bcc":str(msg.get("Bcc","")),"reply_to":str(msg.get("Reply-To","")),"subject":str(msg.get("Subject","")),
            "date":str(msg.get("Date","")),"message_id":str(msg.get("Message-ID","")),
            "references":str(msg.get("References","")).split()[:50],
            "body":"\n\n".join(plain or rich)[:500000],"html":"<hr>".join(safe_html)[:500000],"attachments":files,"inline_images":images,"blocked_images":blocked_images}


_LINK_UNCHECKED=object()

def link_record(s,ident,folder,validity,uid,record_id, *, expected_key=None, expected_record=_LINK_UNCHECKED):
    with db(s,write=True) as c:
        c.execute("BEGIN IMMEDIATE")
        stored=c.execute("SELECT config FROM accounts WHERE scope=? AND id=?",(s.key,ident)).fetchone()
        if not stored or (expected_key is not None and json.loads(stored[0])["key"]!=expected_key):
            raise MailError("scope","Das Mailkonto wurde inzwischen geändert.")
        ref=(s.key,ident,folder,int(validity),int(uid))
        if expected_record is not _LINK_UNCHECKED:
            old=c.execute("SELECT record_id FROM links WHERE scope=? AND account=? AND folder=? AND validity=? AND uid=?",ref).fetchone()
            if (old[0] if old else None)!=expected_record:
                raise MailError("scope","Die Mailzuordnung wurde inzwischen geändert. Bitte erneut auswählen.")
        if record_id:
            c.execute("INSERT INTO links VALUES (?,?,?,?,?,?) ON CONFLICT(scope,account,folder,validity,uid) DO UPDATE SET record_id=excluded.record_id",
                (*ref,str(record_id)))
        else:
            c.execute("DELETE FROM links WHERE scope=? AND account=? AND folder=? AND validity=? AND uid=?",ref)


def outlook_preflight_missing():
    """Nur nachweisbar fehlende klassische Outlook-Anbindung vor Übergabe."""
    if sys.platform=="win32":
        try:
            import winreg
            import importlib.util
            if importlib.util.find_spec("win32com") is None:return True
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT,r"Outlook.Application\CLSID"):
                return False
        except FileNotFoundError:return True
        except (ImportError,ValueError,OSError):return False
    if sys.platform=="darwin":
        return not any(p.exists() for p in (Path("/Applications/Microsoft Outlook.app"),Path.home()/"Applications/Microsoft Outlook.app"))
    return True


def route_draft(app,legacy,*args,**kwargs):
    """Eröffnet den konfigurierten Entwurf; keine automatische SMTP-Fallback-Kette."""
    expected=kwargs.pop("scope_firma",None)
    if app is not None and (getattr(app,"_gesperrt",False) or getattr(app,"_logged_out",False)):
        return False,"Mailzugriff gesperrt."
    s=scope(app) if app is not None else None
    if app is not None:
        pick=getattr(getattr(app,"tabs",None),"company_pick",None)
        current=pick.currentText().strip() if pick else ""
        if expected is not None and (expected!=current or _scope_identity(app,current) is None):
            return False,"Der Vorgang gehört nicht zum gewählten Firmen-Mandanten."
        session=getattr(app,"session",None)
        if session is not None and not session.darf("akt_mail_senden"):
            return False,"Keine Berechtigung zum Mailversand."
        # Auch bei deaktiviertem Kommunikationsmodul gilt die gespeicherte Route.
        backend,ident=preference(s or _scope_identity(app,current))
    else:
        backend,ident=preference(None)
    if backend=="outlook" or backend=="outlook_aerion" and not outlook_preflight_missing():
        return legacy(*args,**kwargs)
    if s is None:
        return False,"Der integrierte Mailclient ist für diese Sitzung nicht verfügbar."
    # Public legacy signature, independent of monkeypatch/GUI callback shape.
    def fields(to,subject,body,attachment=None,attachments=None,*,html_body=None,
               anhang_erforderlich=False,absender="",reply_to="",mailto_erlaubt=True):
        return locals()
    try:
        v=fields(*args,**kwargs)
        guard(app,s,"akt_mail_senden")
        if expected is not None and expected!=s.firma:
            raise MailError("scope","Der Vorgang gehört nicht zum gewählten Firmen-Mandanten.")
        account=get_account(s,ident)
        if not account:raise MailError("credential_missing","Kein Aerion-Absender für diese Firma eingerichtet.")
        if v["absender"] and v["absender"].casefold()!=account["address"].casefold():
            raise MailError("sender_mismatch","Vorgeschriebener Absender stimmt nicht mit Aerion-Konto überein.")
        paths=[p for p in ([v["attachment"]] if v["attachment"] else [])+list(v["attachments"] or []) if p]
        if v["anhang_erforderlich"] and not paths:raise MailError("invalid_attachment","Pflichtanhang fehlt.")
        files=prepare_attachments(paths)
        tab=getattr(getattr(app,"kommunikation_tab",None),"mail",None)
        if tab is None:return False,"Integrierter Mailclient nicht verfügbar."
        tab.refresh()
        if not tab.open_workflow_composer(ident,to=str(v["to"] or ""),subject=str(v["subject"] or ""),body=str(v["body"] or ""),
                    html_body=v["html_body"] or "",reply_to=v["reply_to"],attachments=files,required=v["anhang_erforderlich"]):
            return False,"Aerion-Entwurf konnte nicht geöffnet werden."
        return True,"Aerion-Entwurf in Sortware geöffnet."
    except (MailError,OSError,TypeError) as exc:
        return False,str(exc)

def receive_preference(s):
    if s is None:return None
    with db(s) as c:
        if c is None:return None
        try:r=c.execute("SELECT account FROM receive_preferences WHERE scope=?",(s.key,)).fetchone()
        except sqlite3.OperationalError:return None
        return r[0] if r else None


def set_receive_preference(s,account_id=None):
    if account_id and not get_account(s,account_id):raise MailError("invalid_account")
    with db(s,write=True) as c:
        if account_id:c.execute("INSERT INTO receive_preferences VALUES (?,?) ON CONFLICT(scope) DO UPDATE SET account=excluded.account",(s.key,account_id))
        else:c.execute("DELETE FROM receive_preferences WHERE scope=?",(s.key,))


def bind_receive_preference(app,s,ident=None):
    """Authorised company routing selection, no legacy credential migration."""
    guard_company(app,s,"akt_mail_konten")
    if ident:
        from core import reisevertrag
        account=get_account(s,ident)
        profile=next((x for x in storage.load_profiles() if x.get("profil_name")==s.firma),None)
        if not profile or not account:raise MailError("invalid_account")
        try:reisevertrag.aerion_postfach_binden(profile,account)
        except (ValueError,TypeError,KeyError) as exc:raise MailError("mailbox_mismatch",str(exc)) from exc
    if not ident:
        old=get_account(s,receive_preference(s))
        protect_fachkonto(s,old)
    set_receive_preference(s,ident)


def require_reiseantwortkonto(app,record):
    """Vor einer neuen verbindlichen Ausgabe die konfigurierte Empfangsidentität prüfen.

    Prüft ausschließlich lokal gespeicherte Metadaten; kein Mailabruf/Versand.
    """
    from core import reisevertrag
    firma=beleg_firma(record)
    s=_scope_identity(app,firma)
    profil=next((x for x in storage.load_profiles() if x.get("profil_name")==firma),None)
    if not s or not profil or not reisevertrag.postfach(profil).get("aerion"):
        raise MailError("invalid_account","Bitte zuerst in Firmenprofil > Mailkonten ein Aerion-Reise-Antwortkonto einrichten.")
    ident=receive_preference(s)
    if not ident:
        raise MailError("invalid_account","Bitte zuerst in Firmenprofil > Mailkonten ein Aerion-Reise-Antwortkonto einrichten.")
    _fachtransport_for(s,ident,profil)


def fachtransport(app,profil):
    """Erlaubter Aerion-Abruf nur für das zentral zugeordnete Antwortkonto."""
    s=scope(app) if app else None
    ident=receive_preference(s)
    if not ident:raise MailError("invalid_account","Bitte in Firmenprofil > Mailkonten ein Aerion-Antwortkonto auswählen.")
    guard(app,s,"akt_mail_lesen")
    generation=getattr(app,"_mail_scope_generation",0)
    return _fachtransport_for(s,ident,profil,active=lambda: not getattr(app,"_gesperrt",False) and not getattr(app,"_logged_out",False) and generation==getattr(app,"_mail_scope_generation",0))


def _fachtransport_for(s,ident,profil,active=lambda:True):
    from core import reisevertrag
    a=get_account(s,ident)
    k=reisevertrag.postfach(profil)
    if (not a or not k or s.firma!=profil.get("profil_name")
        or str(k.get("host","")).lower().rstrip(".")!=a["imap_host"].lower().rstrip(".")
        or int(k.get("port",993))!=a["imap_port"]
        or str(k.get("benutzer","")).casefold()!=a["username"].casefold()
        or str(k.get("adresse","")).casefold()!=a["address"].casefold()
        or a["imap_security"]!="tls"):
        raise MailError("mailbox_mismatch","Aerion und das hinterlegte Fachpostfach müssen dieselbe IMAP-Adresse, Benutzerkennung und Absenderadresse verwenden.")
    from datetime import datetime
    def transport(profil_,suche,klassifizieren,*,suchfeld="SUBJECT",uidvalidity_noetig=False,**ignored):
        from services.reiseplanung_postfach import _vorschau
        if not active() or Path(storage.data_dir()).resolve()!=Path(s.data_dir) or reisevertrag.postfach(profil_)!=k:
            raise MailError("scope")
        result=call(s,ident,"list",folder="INBOX",query=suche.strip('"'),search_field=suchfeld,limit=100)
        validity=result["validity"]; rows=[]
        for m in result["messages"]:
            if not active() or Path(storage.data_dir()).resolve()!=Path(s.data_dir) or get_account(s,ident)!=a:raise MailError("scope")
            if m["size"]>reisevertrag.MAX_MAIL_BYTES:continue
            raw=base64.b64decode(call(s,ident,"read",folder="INBOX",uid=m["uid"],validity=validity)["raw"])
            match=klassifizieren(raw)
            if match:
                try:date=datetime.fromisoformat(m["internal_date"])
                except (ValueError,TypeError,KeyError):date=None
                rows.append((m["uid"],match,date,_vorschau(raw)))
        if not active():raise MailError("scope")
        return rows,bool(result.get("more")),validity,k
    return transport


def fachvertragsabruf(app,profil):
    s=scope(app) if app else None
    ident=receive_preference(s)
    if not ident:raise MailError("invalid_account","Bitte in Firmenprofil > Mailkonten ein Aerion-Antwortkonto auswählen.")
    guard(app,s,"akt_mail_lesen")
    generation=getattr(app,"_mail_scope_generation",0)
    return _fachvertragsabruf_for(s,ident,profil,active=lambda:not getattr(app,"_gesperrt",False) and not getattr(app,"_logged_out",False) and generation==getattr(app,"_mail_scope_generation",0))


def _fachvertragsabruf_for(s,ident,profil,active=lambda:True):
    # Reuse the exact mailbox identity validation from the read-only adapter.
    _fachtransport_for(s,ident,profil)
    from core import reisevertrag
    from datetime import datetime
    config=reisevertrag.postfach(profil)
    a=get_account(s,ident)
    def fetch(stand):
        if not active() or Path(storage.data_dir()).resolve()!=Path(s.data_dir) or get_account(s,ident)!=a:
            raise MailError("scope")
        result=call(s,ident,"list",folder="INBOX",query=reisevertrag.BETREFF,
                    search_field="SUBJECT",after=int(stand.get("uid",0)),
                    validity=int(stand.get("uidvalidity",0) or 0),oldest=True,limit=40)
        validity=result["validity"]; rows=[]
        for m in result["messages"]:
            if not active() or Path(storage.data_dir()).resolve()!=Path(s.data_dir) or get_account(s,ident)!=a:
                raise MailError("scope")
            try:arrival=datetime.fromisoformat(m["internal_date"])
            except (ValueError,TypeError,KeyError):arrival=None
            raw=b""
            if arrival and m["size"]<=reisevertrag.MAX_MAIL_BYTES:
                raw=base64.b64decode(call(s,ident,"read",folder="INBOX",uid=m["uid"],validity=validity)["raw"])
                if len(raw)>reisevertrag.MAX_MAIL_BYTES:raw=b""
            rows.append((m["uid"],arrival,raw))
        if not active() or reisevertrag.postfach(profil)!=config:raise MailError("scope")
        return str(validity),rows,bool(result.get("more"))
    return fetch

def linked_record(s,ident,folder,validity,uid):
    if s is None:return None
    with db(s) as c:
        r=c.execute("SELECT record_id FROM links WHERE scope=? AND account=? AND folder=? AND validity=? AND uid=?",
                    (s.key,ident,folder,int(validity),int(uid))).fetchone() if c else None
        return r[0] if r else None


def links_for_record(s, record_id):
    """Nur ausdrückliche Zuordnungen dieses Benutzer-/Firmenpostfachs."""
    if s is None or not record_id:return []
    with db(s) as c:
        if c is None:return []
        return [dict(r) for r in c.execute(
            "SELECT l.account,l.folder,l.validity,l.uid FROM links l JOIN accounts a ON a.scope=l.scope AND a.id=l.account WHERE l.scope=? AND l.record_id=? ORDER BY l.uid DESC LIMIT 101",
            (s.key,str(record_id)))]


def journal(s):
    if s is None:return []
    with db(s) as c:
        return [dict(r) for r in c.execute("SELECT operation, account, message_id, state, created FROM send_journal WHERE scope=? ORDER BY created DESC LIMIT 200",(s.key,))] if c else []


def beleg_firma(record):
    from core.firmen_snapshot import beleg_profilname,firmenprofil_index
    return beleg_profilname(record,firmenprofil_index(storage.load_profiles())) or ""
