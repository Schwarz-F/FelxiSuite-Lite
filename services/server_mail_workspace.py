"""Scoped, read-only data adapter for the existing native Aerion mail view.

No local account, vault, settings, profile, cache or mail engine is consulted.
The server owns identity checks, cache, MIME sanitization and operation history.
"""
from dataclasses import dataclass
from services.server_inbox import ServerInbox,allowed as inbox_allowed,seen_allowed
from services.server_mail_history import MailHistory,allowed as history_allowed
from services.server_client import ServerError

STATES={"accepted":"SMTP angenommen","not_sent":"Nicht gesendet","unknown":"Unbekannt"}
HISTORY="@server-history"

@dataclass(frozen=True)
class ServerAccount:
    account:dict
    firma:str
    @property
    def real_id(self):return self.account["id"]
    def display(self):return {**self.account,"name":self.account["label"],"firma":self.firma}

class ServerMailProvider:
    def __init__(self,owner):self.owner=owner;self.bound=None
    def bind(self,client,session):self.bound=BoundMail(self.owner,client,session)
    def clear(self):self.bound=None
    def active(self):return bool(self.bound and self.bound.active())

class BoundMail:
    def __init__(self,owner,client,session):
        self.owner,self.client,self.session=owner,client,session
        self.inbox=ServerInbox(client,session) if inbox_allowed(client,session) else None
        self.history=MailHistory(client,session) if history_allowed(client,session) else None
        self.firma=next((x.get("company_name") or "Unternehmen" for x in session.memberships if (x["tenant_id"],x["company_id"])==(session.tenant_id,session.company_id)),"Unternehmen") if session else "Unternehmen"
    def active(self):
        return self.owner.session is self.session and bool((self.inbox and inbox_allowed(self.client,self.session)) or (self.history and history_allowed(self.client,self.session)))
    def require(self):
        if not self.active():raise ServerError("Mailzugriff nicht mehr freigegeben.",403)
    def load(self,ref,network,cancelled):
        self.require()
        entries=[];errors=[];rows=[];complete=True
        if self.inbox:
            entries=self.inbox.cached_all()
            if cancelled():return None
        accounts={i["account"]["id"]:ServerAccount(i["account"],self.firma) for i in entries}
        if ref.get("server_history"):
            if not self.history:raise ServerError("Versandverlauf nicht freigegeben.",403)
            history=self.history.list()
            if cancelled():return None
            status=ref.get("server_state")
            for r in history:
                if status and status!=r["state"]:continue
                rows.append(dict(account=HISTORY,folder="Ausgang",validity=0,uid=r["operation_id"],firma=self.firma,
                                 subject=r["subject"],date=r["created_at"],seen=True,flagged=False,attach=True,
                                 **{"from":r["from_address"],"to":r["recipient"]},_server_history=True,
                                 _server_state=STATES[r["state"]],_server_archive=r["archive_number"]))
            self.require();return accounts,rows,f"{len(rows)} Versandversuche",False
        if not self.inbox:return accounts,[],"Kein zentraler Posteingang freigegeben.",True
        target=ref.get("account")
        if network:
            chosen=[i["account"] for i in entries if not target or i["account"]["id"]==target]
            # Always check the account revision held by the native view before
            # an external refresh; an account changed since selection must not
            # silently redirect that operation to a new provider.
            if target and (not chosen or chosen[0]["revision"]!=ref.get("server_revision")):
                raise ServerError("Mailkonto wurde geändert. Bitte Ansicht aktualisieren.",409)
            if chosen:
                updated=self.inbox.refresh_all(chosen,cancelled)
                if cancelled():return None
                errors=[x["error"] for x in updated if x["error"]]
                # Revalidate all visible accounts and revisions, including the
                # unselected ones, before changing the native sidebar.
                entries=self.inbox.cached_all()
                accounts={i["account"]["id"]:ServerAccount(i["account"],self.firma) for i in entries}
        visible=[i for i in entries if not target or i["account"]["id"]==target and i["account"]["revision"]==ref.get("server_revision")]
        if target and not visible:errors.append("Konto nicht mehr verfügbar.")
        for item in visible:
            account,view=item["account"],item["view"]
            complete=complete and bool(view["validity"]) and not view["stale"] and len(view["messages"])==view["total"]
            for r in view["messages"]:
                rows.append({**r,"account":account["id"],"folder":"INBOX","validity":view["validity"],"firma":self.firma,
                             "to":account["address"],"flagged":False,"attach":False,"_server_revision":account["revision"]})
        self.require()
        status=f"{len(rows)} Nachrichten · zentraler Cache"
        if not complete:status+=" (Teilergebnis oder veraltet)"
        if errors:status+=f" · {len(errors)} Abruffehler"
        if not visible:status="Kein freigegebener zentraler Posteingang." if not target else "Mailkonto geändert. Bitte Ansicht aktualisieren."
        elif not rows and not any(i["view"]["validity"] for i in visible):status="Noch kein zentraler Cache. Aktualisieren ruft das Postfach ab."
        return accounts,rows,status,not complete or bool(errors)
    def message(self,row,account):
        self.require()
        if row.get("_server_history"):
            if not self.history:raise ServerError("Versandverlauf nicht freigegeben.",403)
            result=self.history.detail(row["uid"])
            self.require();return result
        if not self.inbox or not account or account["id"]!=row["account"] or account["revision"]!=row["_server_revision"]:
            raise ServerError("Mailkonto nicht mehr eindeutig verfügbar.",409)
        result=self.inbox.message(account,row["validity"],row["uid"])
        self.require();return result
    def can_seen(self,row,account):
        return bool(self.active() and self.inbox and row and not row.get('_server_history') and row.get('folder')=='INBOX'
                    and account and account['id']==row.get('account') and account['revision']==row.get('_server_revision')
                    and seen_allowed(self.client,self.session,account))
    def mark_seen(self,row,account,seen):
        self.require()
        if not self.can_seen(row,account):raise ServerError('Lesestatus nicht freigegeben.',403)
        result=self.inbox.mark_seen(account,row['validity'],row['uid'],seen)
        self.require();return result
    def preview(self,detail):
        self.require()
        if not self.history:raise ServerError("Versandverlauf nicht freigegeben.",403)
        result=self.history.preview(detail)
        self.require();return result
