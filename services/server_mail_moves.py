"""Strict client for explicit central UID MOVE; no provider fallback."""
import re
from uuid import uuid4
from services.server_inbox import allowed, ServerInbox, _uint, _folder_text, _date
from services.server_client import ServerError
from services.server_sender_accounts import valid_id


def permitted(client,session):
    return bool(allowed(client,session) and "central_mail_uid_move" in client.features and ("*" in session.permissions or {"mail_inbox_move.read","mail_inbox_move.write"}<=set(session.permissions)))


def _digest(value):return type(value) is str and re.fullmatch(r"[0-9a-f]{64}",value) is not None


class ServerMailMoves:
    def __init__(self,client,session):self.client,self.session=client,session;self.inbox=ServerInbox(client,session)
    def accounts(self):
        if not permitted(self.client,self.session):return set()
        raw=self.client._request("GET","/mail-inbox/moves/accounts",session=self.session)
        self.inbox._scope(raw,{"items"});rows=raw["items"]
        if type(rows) is not list or len(rows)>50 or any(type(r) is not dict or set(r)!={"id","revision"} or not valid_id(r["id"]) or type(r["revision"]) is not int or not 1<=r["revision"]<2**63 for r in rows):raise ServerError("Ungültige MOVE-Kontofreigabe.")
        result={(r["id"],r["revision"]) for r in rows}
        if len(result)!=len(rows) or len({r[0] for r in result})!=len(rows):raise ServerError("Mehrdeutige MOVE-Kontofreigabe.")
        return result
    def _selection(self,account,row,destination,mode):
        if not permitted(self.client,self.session) or not account or account.get("move_write") is not True or row.get("account")!=account.get("id") or row.get("_server_revision")!=account.get("revision") or row.get("_server_stale") is not False or row.get("_server_history") or row.get("_server_compose"):raise ServerError("MOVE nicht für diese Auswahl freigegeben.",403)
        for f in (row.get("folder"),destination):
            if not _folder_text(f) or not f.strip() or len(f.encode("utf-8"))>512 or f.lower()=="inbox" and f!="INBOX":raise ServerError("Ungültige Ordnerauswahl.")
        if row["folder"]==destination or not _uint(row.get("uid")) or not _uint(row.get("validity")) or mode not in ("move","trash"):raise ServerError("Ungültige Nachrichtenreferenz.")
        return {"revision":account["revision"],"folder":row["folder"],"uid":row["uid"],"validity":row["validity"],"destination":destination,"mode":mode}
    def preflight(self,account,row,destination,mode):
        selection=self._selection(account,row,destination,mode)
        raw=self.client._request("POST",self.inbox._path(account)+"/moves/preflight",session=self.session,payload=selection,timeout_seconds=45.0)
        self.inbox._scope(raw,set(selection)|{"sender_id","destination_validity","reference_sha256","source_checked_at","directory_checked_at","message","intent_sha256","confirmation_token","state"});self.inbox._identity(raw,account)
        try:
            if any(raw[k]!=v or type(raw[k]) is not type(v) for k,v in selection.items()) or raw["state"]!="ready" or not _uint(raw["destination_validity"]):raise ValueError
            if not all(_digest(raw[k]) for k in ("reference_sha256","intent_sha256")) or not all(_date(raw[k]) for k in ("source_checked_at","directory_checked_at")):raise ValueError
            if type(raw["confirmation_token"]) is not str or not re.fullmatch(r"[0-9]{1,12}\.[0-9a-f]{32}\.[0-9a-f]{64}",raw["confirmation_token"]):raise ValueError
            msg=raw["message"]
            if type(msg) is not dict or msg!={k:row[k] for k in ("from","subject","date","size")}:raise ValueError
        except (ValueError,TypeError,KeyError):raise ServerError("MOVE-Vorschau nicht eindeutig verifiziert.") from None
        return {k:raw[k] for k in set(selection)|{"destination_validity","reference_sha256","source_checked_at","directory_checked_at","intent_sha256","confirmation_token"}}
    def _receipt(self,raw,account,preview,operation):
        fields={"folder","uid","validity","destination","destination_validity","mode","intent_sha256","revision"}
        self.inbox._scope(raw,fields|{"sender_id","operation_id","state","destination_uid"});self.inbox._identity(raw,account)
        if any(raw[k]!=preview[k] or type(raw[k]) is not type(preview[k]) for k in fields) or raw["operation_id"]!=operation or raw["state"] not in ("moved","not_moved","unknown") or not _uint(raw["destination_uid"],0) or (raw["destination_uid"]>0)!=(raw["state"]=="moved"):
            raise ServerError("MOVE-Beleg nicht eindeutig verifiziert.",uncertain=True)
        return raw
    def commit(self,account,row,preview,operation):
        selection=self._selection(account,row,preview["destination"],preview["mode"])
        if any(preview[k]!=v for k,v in selection.items()) or not valid_id(operation):raise ServerError("MOVE-Auswahl wurde geändert.")
        path=self.inbox._path(account)+"/moves"
        try:
            raw=self.client._request("POST",path,session=self.session,payload={**preview,"confirmed":True},headers={"Idempotency-Key":operation},timeout_seconds=50.0)
            return self._receipt(raw,account,preview,operation)
        except Exception:
            # Never repeat POST, even on transport loss or malformed receipt.
            # One actor-private GET can establish the exact persisted outcome.
            try:return self._receipt(self.client._request("GET",path+"/"+operation,session=self.session,params={"revision":account["revision"]}),account,preview,operation)
            except Exception:raise ServerError("MOVE-Ausgang ungeklärt; nicht erneut verschieben.",uncertain=True) from None
