"""Scoped, read-only data adapter for the existing native Aerion mail view.

No local account, vault, settings, profile, cache or mail engine is consulted.
The server owns identity checks, cache, MIME sanitization and operation history.
"""
from dataclasses import dataclass
from concurrent.futures import ThreadPoolExecutor
from services.server_inbox import ServerInbox,allowed as inbox_allowed,seen_allowed,attachment_allowed,folders_allowed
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
        from services.server_compose_drafts import allowed as compose_allowed
        self.compose=compose_allowed(client,session)
        self.firma=next((x.get("company_name") or "Unternehmen" for x in session.memberships if (x["tenant_id"],x["company_id"])==(session.tenant_id,session.company_id)),"Unternehmen") if session else "Unternehmen"
    def active(self):
        from services.server_compose_drafts import allowed as compose_allowed
        return self.owner.session is self.session and bool((self.inbox and inbox_allowed(self.client,self.session)) or (self.history and history_allowed(self.client,self.session)) or (self.compose and compose_allowed(self.client,self.session)))
    def require(self):
        if not self.active():raise ServerError("Mailzugriff nicht mehr freigegeben.",403)
    def _move_accounts(self,accounts):
        from services.server_mail_moves import ServerMailMoves,permitted
        if not permitted(self.client,self.session):return accounts
        try:enabled=ServerMailMoves(self.client,self.session).accounts()
        except ServerError:return accounts  # browsing is independent of write discovery
        return {aid:ServerAccount({**entry.account,"move_write":(aid,entry.account["revision"]) in enabled},entry.firma) for aid,entry in accounts.items()}

    def _folder_map(self,accounts,directories=None):
        folders={aid:[{"name":"INBOX","type":"inbox"}] for aid in accounts}
        if not self.inbox or not folders_allowed(self.client,self.session):return folders
        kinds={r"\Sent":"sent",r"\Drafts":"drafts",r"\Trash":"trash",r"\Junk":"spam",r"\Archive":"archive",r"\All":"all",r"\Flagged":"starred"}
        for directory in (self.inbox.directories() if directories is None else directories):
            aid=directory["sender_id"]
            if aid not in accounts or directory["revision"]!=accounts[aid].account["revision"]:continue
            for row in directory["items"]:
                if not row["selectable"]:continue
                if row["name"]=="INBOX":folders[aid][0]={**row,"type":"inbox"};continue
                matched=[value for flag,value in kinds.items() if flag in row["attributes"]]
                # Special-use labels are trusted only if unambiguous. Folder
                # reference always remains the exact server-discovered name.
                folders[aid].append({**row,"type":matched[0] if len(matched)==1 else "folder"})
        return folders

    def _folder_rows(self,account,folder,view,*,sent=False):
        # The current worker's header contract does not include recipients.
        # Never substitute the mailbox owner's address for a real To header.
        return [{**r,"account":account["id"],"folder":folder,"validity":view["validity"],"firma":self.firma,
                 "to":"","flagged":False,"attach":False,"_server_revision":account["revision"],"_server_stale":view["stale"],
                 "_server_sent":sent} for r in view["messages"]]

    def load(self,ref,network,cancelled,*,discover=False):
        self.require()
        entries=[];errors=[];rows=[];complete=True
        if ref.get("server_sent"):
            if not self.inbox or not folders_allowed(self.client,self.session):raise ServerError("Gesendet-Ordner nicht freigegeben.",403)
            # Only account metadata, never unrelated INBOX headers.
            accounts={a["id"]:ServerAccount(a,self.firma) for a in self.inbox.accounts()}
            if cancelled():return None
            from services.server_sent_view import load
            return load(self,accounts,network,cancelled,discover=discover)
        if self.inbox:
            entries=self.inbox.cached_all()
            if cancelled():return None
        accounts={i["account"]["id"]:ServerAccount(i["account"],self.firma) for i in entries}
        if ref.get("server_compose"):
            from ui.server_compose_binding import list_rows
            if not self.compose:raise ServerError("Private Serverentwürfe nicht freigegeben.",403)
            rows=list_rows(self,cancelled)
            if rows is None or cancelled():return None
            self.require();return accounts,rows,f"{len(rows)} private Serverentwürfe - nicht gesendet",False,self._folder_map(accounts)
        if discover and self.inbox and folders_allowed(self.client,self.session):
            chosen=[a.account for a in accounts.values() if not ref.get("account") or a.real_id==ref["account"] and a.account["revision"]==ref.get("server_revision")]
            def refresh_directory(account):
                if cancelled():return None
                try:self.inbox.refresh_directory(account);return None
                except ServerError as error:
                    if error.status in (401,403):raise
                    return str(error)
            with ThreadPoolExecutor(max_workers=2) as pool:
                errors.extend(e for e in pool.map(refresh_directory,chosen) if e)
            if cancelled():return None
        folder_map=self._folder_map(accounts)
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
            self.require();return accounts,rows,f"{len(rows)} Versandversuche",False,folder_map
        if not self.inbox:return accounts,[],"Kein zentraler Posteingang freigegeben.",True,folder_map
        target=ref.get("account");folder=ref.get("folder","INBOX")
        if target and folder!="INBOX":
            entry=accounts.get(target)
            if entry is None or entry.account["revision"]!=ref.get("server_revision") or not any(f["name"]==folder and f.get("selectable") for f in folder_map.get(target,[])):
                raise ServerError("Ordner nicht mehr verfügbar. Bitte Ordnerliste aktualisieren.",409)
            account=entry.account
            view=self.inbox.folder_headers(account,folder,refresh=network)
            if not network and not view["validity"] and not cancelled():view=self.inbox.folder_headers(account,folder,refresh=True)
            if cancelled():return None
            self.require()
            sent=any(f["name"]==folder and f["type"]=="sent" for f in folder_map[target])
            rows=self._folder_rows(account,folder,view,sent=sent)
            complete=bool(view["validity"]) and not view["stale"] and len(rows)==view["total"]
            return self._move_accounts(accounts),rows,f"{len(rows)} Nachrichten im zentralen Ordner"+(" (Teilergebnis oder veraltet)" if not complete else ""),not complete,folder_map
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
                errors.extend(x["error"] for x in updated if x["error"])
                # Revalidate all visible accounts and revisions, including the
                # unselected ones, before changing the native sidebar.
                entries=self.inbox.cached_all()
                accounts={i["account"]["id"]:ServerAccount(i["account"],self.firma) for i in entries}
                folder_map=self._folder_map(accounts)
        visible=[i for i in entries if not target or i["account"]["id"]==target and i["account"]["revision"]==ref.get("server_revision")]
        if target and not visible:errors.append("Konto nicht mehr verfügbar.")
        for item in visible:
            account,view=item["account"],item["view"]
            complete=complete and bool(view["validity"]) and not view["stale"] and len(view["messages"])==view["total"]
            for r in view["messages"]:
                rows.append({**r,"account":account["id"],"folder":"INBOX","validity":view["validity"],"firma":self.firma,
                             "to":account["address"],"flagged":False,"attach":False,"_server_revision":account["revision"],"_server_stale":view["stale"]})
        self.require()
        status=f"{len(rows)} Nachrichten · zentraler Cache"
        if not complete:status+=" (Teilergebnis oder veraltet)"
        if errors:status+=f" · {len(errors)} Abruffehler"
        if not visible:status="Kein freigegebener zentraler Posteingang." if not target else "Mailkonto geändert. Bitte Ansicht aktualisieren."
        elif not rows and not any(i["view"]["validity"] for i in visible):status="Noch kein zentraler Cache. Aktualisieren ruft das Postfach ab."
        return self._move_accounts(accounts),rows,status,not complete or bool(errors),folder_map
    def message(self,row,account):
        self.require()
        if row.get("_server_compose"):
            from ui.server_compose_binding import detail
            if not self.compose:raise ServerError("Private Serverentwürfe nicht freigegeben.",403)
            result=detail(self,row);self.require();return result
        if row.get("_server_history"):
            if not self.history:raise ServerError("Versandverlauf nicht freigegeben.",403)
            result=self.history.detail(row["uid"])
            self.require();return result
        if not self.inbox or not account or account["id"]!=row["account"] or account["revision"]!=row["_server_revision"]:
            raise ServerError("Mailkonto nicht mehr eindeutig verfügbar.",409)
        if row.get("_server_history_page"):
            from services.server_mail_history_browse import HistoryBrowse
            result=HistoryBrowse(self.client,self.session,account,row["folder"]).detail(row["_server_browse_id"],row["validity"],row["uid"])
        else:result=self.inbox.message(account,row["validity"],row["uid"]) if row.get("folder")=="INBOX" else self.inbox.folder_message(account,row["folder"],row["validity"],row["uid"])
        self.require();return result
    def can_download(self,row,account):
        base=bool(self.active() and self.inbox and row and not row.get("_server_history") and (row.get("folder")=="INBOX" or folders_allowed(self.client,self.session))
                    and account and account["id"]==row.get("account") and account["revision"]==row.get("_server_revision")
                    and attachment_allowed(self.client,self.session))
        if base and row.get("_server_history_page"):
            from services.server_mail_history_browse import historical_attachments_allowed
            from services.server_sender_accounts import valid_id
            return historical_attachments_allowed(self.client,self.session) and valid_id(row.get("_server_browse_id"))
        return base
    def download(self,row,account,ref):
        self.require()
        if not self.can_download(row,account):raise ServerError("Anhangabruf nicht freigegeben.",403)
        if row.get("_server_history_page"):
            from services.server_mail_history_browse import HistoryBrowse
            data=HistoryBrowse(self.client,self.session,account,row["folder"]).attachment(row["_server_browse_id"],row["validity"],row["uid"],ref)
        else:data=self.inbox.attachment(account,row["validity"],row["uid"],ref) if row.get("folder")=="INBOX" else self.inbox.folder_attachment(account,row["folder"],row["validity"],row["uid"],ref)
        self.require();return data
    def authorize_history_download(self,row,account,ref,download):
        self.require()
        if not self.can_download(row,account) or not row.get("_server_history_page"):raise ServerError("Historischer Anhang nicht mehr freigegeben.",403)
        from services.server_mail_history_browse import HistoryBrowse
        result=HistoryBrowse(self.client,self.session,account,row["folder"]).authorize_attachment(row["_server_browse_id"],row["validity"],row["uid"],ref,download)
        self.require();return result
    def can_seen(self,row,account):
        return bool(self.active() and self.inbox and row and not row.get('_server_history') and not row.get('_server_history_page') and row.get('folder')=='INBOX'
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
