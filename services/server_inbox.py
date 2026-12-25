"""Native server INBOX read-only client, strict scope and cache identity."""
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from services.server_client import ServerError
from services.server_sender_accounts import valid_id

UINT=2**32-1


def allowed(client,session):
    return bool(session and not session.expired and session.company_id and session.tenant_id
        and session.allowed("company-profile","read") and "central_mail_inbox" in client.features
        and ("*" in session.permissions or "mail_inbox.read" in session.permissions))


def seen_allowed(client,session,account):
    return bool(allowed(client,session) and "central_mail_inbox_seen" in client.features
                and ("*" in session.permissions or "mail_inbox.write" in session.permissions)
                and type(account) is dict and account.get("seen_write") is True)


def _uint(v,minimum=1):return type(v) is int and minimum<=v<=UINT

def _date(v):return type(v) is str and len(v)<=64 and datetime.fromisoformat(v).tzinfo is not None

def _text(v,maximum):return type(v) is str and len(v)<=maximum


class ServerInbox:
    def __init__(self,client,session):self.client,self.session=client,session

    def _scope(self,raw,keys):
        if (not allowed(self.client,self.session) or type(raw) is not dict or set(raw)!=set(keys)|{"tenant_id","company_id","actor_id"}
            or (raw["tenant_id"],raw["company_id"],raw["actor_id"])!=(self.session.tenant_id,self.session.company_id,self.session.user["id"])):
            raise ServerError("Posteingang gehört nicht eindeutig zum aktiven Kontext.")

    def accounts(self):
        if not allowed(self.client,self.session):raise ServerError("Posteingang nicht freigegeben.",403)
        raw=self.client._request("GET","/mail-inbox/accounts",session=self.session)
        self._scope(raw,{"items"});items=raw["items"]
        if type(items) is not list or len(items)>50:raise ServerError("Ungültige Posteingänge.")
        self._accounts_checked(items)
        return items

    @staticmethod
    def _accounts_checked(items):
        if type(items) is not list or len(items)>50:raise ServerError("Ungültige Posteingänge.")
        seen=set()
        for row in items:
            if (type(row) is not dict or set(row) not in ({"id","revision","label","address","scope"},{"id","revision","label","address","scope","seen_write"}) or type(row.get("seen_write",False)) is not bool or not valid_id(row["id"]) or row["id"] in seen or
                type(row["revision"]) is not int or not 1<=row["revision"]<2**63 or row["scope"] not in ("company","personal")
                or not _text(row["label"],120) or not _text(row["address"],320)):
                raise ServerError("Ungültiger Posteingang.")
            seen.add(row["id"])

    def cached_all(self):
        if not allowed(self.client,self.session):raise ServerError("Posteingang nicht freigegeben.",403)
        raw=self.client._request("GET","/mail-inbox/cached-all",session=self.session)
        self._scope(raw,{"items"});items=raw["items"]
        if type(items) is not list or len(items)>50 or any(type(i) is not dict or set(i)!={"account","view"} for i in items):
            raise ServerError("Ungültige Gesamtansicht.")
        self._accounts_checked([i["account"] for i in items])
        return [{"account":i["account"],"view":self._headers(i["view"],i["account"]),"error":None} for i in items]

    def refresh_all(self,accounts,cancelled):
        self._accounts_checked(accounts)
        def one(account):
            if cancelled():return None
            try:return {"account":account,"view":self.refresh(account),"error":None}
            except ServerError as error:
                if cancelled():return None
                if error.status in (401,403):raise
                try:cached=self.cached(account)
                except ServerError as cache_error:
                    if cache_error.status in (401,403):raise
                    cached=None
                return {"account":account,"view":cached,"error":str(error)}
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=[r for r in pool.map(one,accounts) if r is not None]
        if cancelled():return []
        # Revalidate the live membership and visible account revisions after
        # all network work, rather than displaying a partially stale scope.
        current=self.cached_all()
        requested={(r["id"],r["revision"]) for r in accounts}
        errors={(r["account"]["id"],r["account"]["revision"]):r["error"] for r in results}
        return [{**r,"error":errors.get((r["account"]["id"],r["account"]["revision"]))}
                for r in current if (r["account"]["id"],r["account"]["revision"]) in requested]

    def _path(self,account):
        if not allowed(self.client,self.session) or not valid_id(account.get("id")) or type(account.get("revision")) is not int or not 1<=account["revision"]<2**63:
            raise ServerError("Posteingang nicht freigegeben.",403)
        return "/mail-inbox/"+account["id"]

    def _identity(self,raw,account):
        if (raw.get("sender_id"),raw.get("revision"))!=(account["id"],account["revision"]) or type(raw.get("revision")) is not int:raise ServerError("Posteingang hat abweichende Revision.")

    def _headers(self,raw,account):
        self._scope(raw,{"sender_id","revision","validity","total","messages","checked_at","stale"});self._identity(raw,account)
        try:
            if not _uint(raw["validity"],0) or not _uint(raw["total"],0) or type(raw["stale"]) is not bool:raise ValueError
            if raw["validity"]==0:
                if raw["total"]!=0 or raw["messages"]!=[] or raw["checked_at"] is not None or not raw["stale"]:raise ValueError
            elif not _date(raw["checked_at"]):raise ValueError
            rows=raw["messages"]
            if type(rows) is not list or len(rows)>min(50,raw["total"]):raise ValueError
            seen=set()
            for r in rows:
                if (type(r) is not dict or set(r)!={"uid","from","subject","date","size","seen"} or not _uint(r["uid"]) or r["uid"] in seen
                    or not _text(r["from"],500) or not _text(r["subject"],500) or not _date(r["date"]) or type(r["size"]) is not int
                    or not 0<=r["size"]<2**63 or type(r["seen"]) is not bool):raise ValueError
                seen.add(r["uid"])
        except (ValueError,TypeError,KeyError):raise ServerError("Ungültige Posteingangsübersicht.") from None
        return raw

    def cached(self,account):
        path=self._path(account)
        return self._headers(self.client._request("GET",path+"/cached",session=self.session,params={"revision":account["revision"]}),account)

    def refresh(self,account):
        path=self._path(account)
        return self._headers(self.client._request("POST",path+"/refresh",session=self.session,payload={"revision":account["revision"]},timeout_seconds=45.0),account)

    def message(self,account,validity,uid):
        path=self._path(account)
        if not _uint(validity) or not _uint(uid):raise ServerError("Ungültige Nachrichtenreferenz.")
        raw=self.client._request("GET",path+"/message/"+str(uid),session=self.session,params={"revision":account["revision"],"validity":validity},timeout_seconds=45.0)
        self._scope(raw,{"sender_id","revision","message"});self._identity(raw,account)
        row=raw["message"]
        try:
            if (type(row) is not dict or set(row)!={"uid","validity","subject","from","to","date","body","attachments"}
                or row["uid"]!=uid or row["validity"]!=validity or not _uint(row["uid"]) or not _uint(row["validity"])
                or not _date(row["date"]) or any(not _text(row[k],limit) for k,limit in (("subject",500),("from",500),("to",500),("body",100000)))
                or type(row["attachments"]) is not list or len(row["attachments"])>30 or any(not _text(x,240) for x in row["attachments"])):raise ValueError
        except (ValueError,TypeError,KeyError):raise ServerError("Posteingangs-Nachricht nicht eindeutig verifiziert.") from None
        return row

    def mark_seen(self,account,validity,uid,seen):
        path=self._path(account)
        if not seen_allowed(self.client,self.session,account):raise ServerError("Lesestatus nicht freigegeben.",403)
        if not _uint(validity) or not _uint(uid) or type(seen) is not bool:raise ServerError("Ungültige Nachrichtenreferenz.")
        raw=self.client._request("PUT",path+"/message/"+str(uid)+"/seen",session=self.session,
                                 payload={"revision":account["revision"],"validity":validity,"seen":seen},timeout_seconds=45.0)
        self._scope(raw,{"sender_id","revision","validity","uid","seen"});self._identity(raw,account)
        if not _uint(raw["validity"]) or not _uint(raw["uid"]) or raw["validity"]!=validity or raw["uid"]!=uid or type(raw["seen"]) is not bool or raw["seen"]!=seen:
            raise ServerError("Lesestatus nicht eindeutig bestätigt.",uncertain=True)
        return raw["seen"]
