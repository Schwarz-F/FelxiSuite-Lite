"""Lokale Reise-Rückmeldungsbenachrichtigungen, firmen- und benutzersicher."""
from __future__ import annotations

import base64
import threading
from datetime import datetime
from pathlib import Path

from core import storage, reisevertrag
from services import aerion_mail as mail, reise_kommunikation as fach

_SCAN_MUTEX = threading.Lock()
_SCAN_LOCKS = {}


def _profil(s):
    if not s or Path(storage.data_dir()).resolve()!=Path(s.data_dir).resolve():
        return None
    return next((p for p in storage.load_profiles() if p.get("profil_name")==s.firma
                 and str(p.get("mail_scope_id") or reisevertrag.firmen_id(p))==s.firma_id),None)


def _scope(app):
    if not mail.darf(app,"akt_mail_lesen"):return None
    return mail.scope(app)


def _state_path(s):
    return Path(s.data_dir)/"kommunikation"/("reise-hinweise-"+s.key+".json")


def _state(s):
    data=storage.load_document(_state_path(s),{})
    return data if isinstance(data,dict) else {}


def _pending(s):
    profil=_profil(s)
    if not profil:return []
    seen=set(_state(s).get("seen",[]))
    return sorted((dict(e,unread=True,firma=s.firma,fach_id=e["id"]) for e in fach.sichtbarer_eingang(profil,s).values()
                   if e.get("hinweis") is True and e["id"] not in seen),
                  key=lambda e:(e.get("erfasst_am",""),e.get("zeit","")),reverse=True)


def notifications(app):
    """Nur neue, noch nicht quittierte Meldungen der berechtigten aktiven Firma."""
    s=_scope(app)
    return _pending(s) if s else []


def unread_plan_ids(app):
    return {str(e["beleg_id"]) for e in notifications(app) if e.get("beleg_id")}


def _mark(app, predicate):
    s=_scope(app)
    if not s:return False
    with storage.transaction():
        if _scope(app)!=s:return False
        ids=[e["id"] for e in _pending(s) if predicate(e)]
        if not ids:return False
        data=_state(s);data["seen"]=sorted(set(data.get("seen",[]))|set(ids))
        storage.save_document(_state_path(s),data)
    update=getattr(app,"_reisehinweise_aktualisieren",None)
    if callable(update):update()
    return True


def mark_seen(app, notification_id):
    return _mark(app,lambda e:e["id"]==notification_id)


def mark_plan_seen(app, beleg_id):
    return _mark(app,lambda e:e.get("beleg_id") is not None and str(e["beleg_id"])==str(beleg_id))


def collect_sources(app):
    """Nur im GUI-Thread: aus autorisierten Konten die Postfachidentitäten erfassen."""
    s=_scope(app)
    if not s:return None,[],{}
    accounts=mail.accounts(s)
    shared={}
    for other in mail.company_scopes(app):
        if other==s:continue
        for a in mail.accounts(other):
            shared.setdefault(fach.native_konto(a),set()).add(other.firma)
    return s,accounts,shared


def _cursor(s, account):
    return fach._hash(account["id"],fach.native_konto(account),account.get("address"),account.get("imap_security"))


def _cursor_write(s, key, validity, uid, active):
    with storage.transaction():
        if not active() or not _profil(s):raise mail.MailError("scope")
        data=_state(s);cursors=dict(data.get("cursors",{}))
        old=cursors.get(key,{})
        if old.get("validity")==validity:uid=max(uid,int(old.get("uid") or 0))
        fresh={"validity":validity,"uid":uid}
        if old==fresh:return
        cursors[key]=fresh
        data["cursors"]=cursors
        storage.save_document(_state_path(s),data)


def scan_native(s, accounts, shared, active, *, call=None):
    """Verhindert doppelte gleichzeitige manuelle und zeitgesteuerte Abrufe."""
    if not s or not active():return False
    with _SCAN_MUTEX:
        lock=_SCAN_LOCKS.setdefault(s.key,threading.Lock())
    if not lock.acquire(blocking=False):return False
    try:return _scan_native(s,accounts,shared,active,call=call)
    finally:
        lock.release()


def _scan_native(s, accounts, shared, active, *, call=None):
    """Begrenzter lesender IMAP-SUBJECT-Inkrementalabruf, keine Serverflags setzen.

    Erster Lauf: neueste 100 passende Nachrichten; schon gelesene Historie
    kategorisieren, ohne alte Hinweise zu erzeugen. Danach UIDVALIDITY/UID-Cursor
    für sämtliche neu eingetroffene Treffer, älteste zuerst.
    """
    call=call or mail.call
    geaendert=False
    for account in accounts:
        if not active() or not _profil(s):return
        if mail.get_account(s,account["id"])!=account:continue
        key=_cursor(s,account)
        cursor=_state(s).get("cursors",{}).get(key,{})
        validity=int(cursor.get("validity") or 0);uid=int(cursor.get("uid") or 0)
        base=not bool(validity)
        aid=account["id"]
        try:
            def read_list(after=0,epoch=0,oldest=False):
                return call(s,aid,"list",folder="INBOX",query="Reiseplanung",
                            search_field="SUBJECT",after=after,validity=epoch,
                            oldest=oldest,limit=100)
            result=read_list(uid,validity,not base)
            new_validity=int(result["validity"])
            if not new_validity:continue
            if validity and validity!=new_validity:
                # Anderer UID-Epoch: keine Verwechslung und keine Historienflut.
                base=True;uid=0;result=read_list()
                new_validity=int(result["validity"])
            last=uid
            for m in sorted(result["messages"],key=lambda header:header["uid"]):
                if not active() or not _profil(s) or mail.get_account(s,aid)!=account:
                    return
                ident=int(m["uid"])
                if ident<=last:continue
                if int(m.get("size") or 0)>reisevertrag.MAX_MAIL_BYTES:
                    last=ident;continue
                raw=base64.b64decode(call(s,aid,"read",folder="INBOX",uid=ident,validity=new_validity)["raw"],validate=True)
                try:zeit=datetime.fromisoformat(m.get("internal_date") or m.get("date") or "")
                except (ValueError,TypeError):zeit=None
                row=fach.native_verbuchen(s,account,new_validity,ident,raw,zeit,active=active,
                                      shared_firms=shared.get(fach.native_konto(account),()),
                                      benachrichtigen=not base or not bool(m.get("seen")),header=m)
                geaendert=geaendert or row is not None
                last=ident
            if active():_cursor_write(s,key,new_validity,last,active)
        except (mail.MailError,ValueError,RuntimeError,OSError,KeyError,TypeError):
            # Keine Cursorfortschreibung bei einem unvollständigen oder unklaren Abruf.
            # Bereits klassifizierte Treffer sind über ihre Fachkennung dedupliziert.
            if not active():return
            continue
    return geaendert


def scan_legacy(s, active):
    """Separat konfigurierte Fachpost nur bei aktivierter Automatik und ohne Aerion-Konto."""
    profil=_profil(s)
    if not profil or not active():return
    cfg=reisevertrag.postfach(profil)
    if not cfg or not cfg.get("automatisch"):return
    # Erster Lauf an einem alten Fachpostfach erzeugt keine historischen Hinweise.
    # Ab Folgelauf deduplizierte neue Rückmeldungen anzeigen.
    key="legacy-"+fach._hash(fach._konto(cfg),cfg.get("adresse"))
    prior=bool(_state(s).get("cursors",{}).get(key))
    try:
        vorher=fach.eingang(profil)
        fach.abrufen(profil,active=active,benachrichtigen=prior)
        if active():
            _cursor_write(s,key,1,0,active)
            return vorher!=fach.eingang(profil)
    except (ValueError,RuntimeError,OSError):
        pass
