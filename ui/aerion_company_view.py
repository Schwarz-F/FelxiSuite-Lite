"""Firmenübergreifende Mailansicht mit expliziter Konto-/Scope-Zuordnung."""
from __future__ import annotations
from dataclasses import dataclass
from services import aerion_mail as mail
from services import aerion_local as local

@dataclass(frozen=True)
class ViewAccount:
    """UI-ID darf mehrere Firmenkennungen nicht zusammenführen."""
    ui_id: str
    scope: mail.Scope
    account: dict
    @property
    def real_id(self):return self.account["id"]
    def display(self):
        return {**self.account,"id":self.ui_id,"firma":self.scope.firma,"real_id":self.real_id}

def build(app,active,all_companies=False):
    if active is None:return {}
    mail.guard(app,active,"tab_kommunikation")
    scopes=mail.company_scopes(app) if all_companies else [active]
    result={}
    for s in scopes:
        mail.guard_company(app,s,"tab_kommunikation")
        for a in mail.accounts(s):
            i=(s.key+":"+a["id"]) if all_companies else a["id"]
            if i in result:raise mail.MailError("scope","Mehrdeutige Kontoidentität.")
            result[i]=ViewAccount(i,s,a)
    return result

def resolve(entries,ident):
    entry=entries.get(ident)
    if entry is None:raise mail.MailError("scope","Mailkonto ist in dieser Ansicht nicht verfügbar.")
    from pathlib import Path
    from core import storage
    from core.reisevertrag import firmen_id
    if str(Path(storage.data_dir()).resolve())!=entry.scope.data_dir:raise mail.MailError("scope")
    p=next((x for x in storage.load_profiles() if x.get("profil_name")==entry.scope.firma),None)
    if not p or str(p.get("mail_scope_id") or firmen_id(p))!=entry.scope.firma_id:raise mail.MailError("scope","Firmenprofil wurde geändert oder gelöscht.")
    current=mail.get_account(entry.scope,entry.real_id)
    if current is None or current["key"]!=entry.account["key"]:raise mail.MailError("scope","Mailkonto wurde zwischenzeitlich geändert.")
    return entry

def folders(entries,ident,*,call=mail.call):
    e=resolve(entries,ident)
    return local.folders(e.scope,e.real_id,call=call,expected_key=e.account["key"])
def list_page(entries,ident,folder,query="",before=0,*,call=mail.call,active=lambda:True):
    e=resolve(entries,ident)
    return local.list_page(e.scope,e.real_id,folder,query,before,call=call,active=active,expected_key=e.account["key"])
def read(entries,ident,folder,validity,uid,*,call=mail.call,active=lambda:True):
    e=resolve(entries,ident)
    return local.read(e.scope,e.real_id,folder,validity,uid,call=call,active=active,expected_key=e.account["key"])
def operate(entries,ident,op,*,call=mail.call,**payload):
    e=resolve(entries,ident)
    return call(e.scope,e.real_id,op,expected_key=e.account["key"],**payload)
