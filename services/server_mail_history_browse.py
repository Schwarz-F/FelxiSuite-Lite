"""Strict client for explicit, limited, read-only historical IMAP browsing."""
from dataclasses import dataclass,field
from services.server_client import ServerError
from services.server_inbox import ServerInbox,folders_allowed,attachment_allowed,_attachment_ref,_folder_text,_uint,_date,_text
from services.server_sender_accounts import valid_id

MAX_PAGES=8

def allowed(client,session):
    return bool(client and folders_allowed(client,session) and "central_mail_history_browse" in client.features)

def historical_attachments_allowed(client,session):
    return bool(allowed(client,session) and attachment_allowed(client,session) and "central_mail_history_attachments" in client.features)

@dataclass(frozen=True)
class HistoricalDownload:
    id:str
    content:bytes=field(repr=False)

def query_valid(value):
    return type(value) is str and value.strip()==value and _folder_text(value) and len(value.encode("utf-8"))<=200

class HistoryBrowse:
    def __init__(self,client,session,account,folder):
        if not allowed(client,session) or not _folder_text(folder) or not folder.strip() or len(folder.encode("utf-8"))>512 or folder.upper()=="INBOX" and folder!="INBOX":raise ServerError("Mailhistorie nicht freigegeben.",403)
        self.client,self.session,self.account,self.folder=client,session,dict(account),folder
        self.inbox=ServerInbox(client,session);self.path=self.inbox._path(account)+"/historical"
    def _checked(self,raw,query,page,browse=None,validity=None):
        self.inbox._scope(raw,{"sender_id","revision","browse_id","folder","query","page","validity","has_more","limit_reached","messages"})
        self.inbox._identity(raw,self.account)
        try:
            if (not valid_id(raw["browse_id"]) or browse is not None and raw["browse_id"]!=browse or raw["folder"]!=self.folder or raw["query"]!=query
                or type(raw["page"]) is not int or raw["page"]!=page or not 1<=page<=MAX_PAGES or not _uint(raw["validity"]) or validity is not None and raw["validity"]!=validity
                or type(raw["has_more"]) is not bool or type(raw["limit_reached"]) is not bool or raw["has_more"] and page>=MAX_PAGES or raw["limit_reached"] and page!=MAX_PAGES):raise ValueError
            rows=raw["messages"]
            if type(rows) is not list or len(rows)>50:raise ValueError
            seen=set()
            for row in rows:
                if type(row) is not dict or set(row)!={"uid","from","subject","date","size","seen"} or not _uint(row["uid"]) or row["uid"] in seen or not _date(row["date"]) or not _text(row["from"],500) or not _text(row["subject"],500) or type(row["size"]) is not int or not 0<=row["size"]<2**63 or any(ord(c)<32 or ord(c)==127 for k in ("from","subject") for c in row[k]) or type(row["seen"]) is not bool:raise ValueError
                seen.add(row["uid"])
            return raw
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Historische Mailseite nicht eindeutig verifiziert.") from None
    def start(self,query=""):
        if not query_valid(query):raise ValueError("Suchtext maximal 200 UTF-8-Bytes, keine Steuerzeichen.")
        raw=self.client._request("POST",self.path+"/start",session=self.session,payload={"revision":self.account["revision"],"folder":self.folder,"query":query},timeout_seconds=45.0)
        return self._checked(raw,query,1)
    def more(self,previous):
        page=previous["page"]+1
        if not previous["has_more"] or page>MAX_PAGES or not valid_id(previous["browse_id"]):raise ValueError("Keine weitere freigegebene Seite")
        raw=self.client._request("POST",self.path+"/"+previous["browse_id"]+"/more",session=self.session,payload={"revision":self.account["revision"],"page":page},timeout_seconds=45.0)
        return self._checked(raw,previous["query"],page,previous["browse_id"],previous["validity"])
    def detail(self,browse,validity,uid):
        if not valid_id(browse) or not _uint(validity) or not _uint(uid):raise ValueError("Invalid history reference")
        want_refs=historical_attachments_allowed(self.client,self.session)
        params={"revision":self.account["revision"],"validity":validity}
        if want_refs:params["include_attachment_refs"]=True
        raw=self.client._request("GET",self.path+"/"+browse+"/message/"+str(uid),session=self.session,params=params,timeout_seconds=45.0)
        self.inbox._scope(raw,{"sender_id","revision","browse_id","folder","message"});self.inbox._identity(raw,self.account)
        if raw["browse_id"]!=browse or raw["folder"]!=self.folder:raise ServerError("Historische Vorschau gehört nicht zur Auswahl.")
        return self.inbox._checked_message({k:v for k,v in raw.items() if k not in ("browse_id","folder")},self.account,validity,uid,want_refs)


    def _attachment_request(self,browse,validity,uid,ref):
        if not historical_attachments_allowed(self.client,self.session):raise ServerError("Historischer Anhang nicht freigegeben.",403)
        if not valid_id(browse) or not _uint(validity) or not _uint(uid) or type(ref) is not dict or not _attachment_ref(ref,ref.get("index",-1)):
            raise ServerError("Historische Anhangreferenz nicht eindeutig.")
        path=self.path+"/"+browse+"/message/"+str(uid)+"/attachment/"+str(ref["index"])
        params={"revision":self.account["revision"],"folder":self.folder,"validity":validity,"digest":ref["sha256"],"message_digest":ref["message_sha256"]}
        return path,params

    def _attachment_envelope(self,raw,browse,download_id,validity,uid,ref,*,content=False):
        keys={"sender_id","revision","browse_id","folder","uid","validity","attachment","download_id"}
        if content:keys.add("content")
        self.inbox._scope(raw,keys);self.inbox._identity(raw,self.account)
        if (raw["browse_id"]!=browse or raw["folder"]!=self.folder or not valid_id(raw["download_id"])
            or download_id is not None and raw["download_id"]!=download_id or not _uint(raw["validity"]) or not _uint(raw["uid"])
            or (raw["validity"],raw["uid"])!=(validity,uid) or not _attachment_ref(raw["attachment"],ref["index"]) or raw["attachment"]!=ref):
            raise ServerError("Historischer Anhangbeleg nicht eindeutig verifiziert.")

    def attachment(self,browse,validity,uid,ref):
        path,params=self._attachment_request(browse,validity,uid,ref)
        raw=self.client._request("GET",path,session=self.session,params=params,timeout_seconds=45.0)
        self._attachment_envelope(raw,browse,None,validity,uid,ref,content=True)
        data=self.inbox._attachment_response({k:v for k,v in raw.items() if k not in ("browse_id","folder","download_id")},self.account,validity,uid,ref)
        return HistoricalDownload(raw["download_id"],data)

    def authorize_attachment(self,browse,validity,uid,ref,download):
        if not isinstance(download,HistoricalDownload) or not valid_id(download.id):raise ServerError("Historischer Anhangbeleg fehlt.")
        from hashlib import sha256
        if type(download.content) is not bytes or len(download.content)!=ref.get("size") or sha256(download.content).hexdigest()!=ref.get("sha256"):
            raise ServerError("Historischer Anhanginhalt nicht eindeutig verifiziert.")
        path,params=self._attachment_request(browse,validity,uid,ref)
        raw=self.client._request("GET",path+"/authorize",session=self.session,params={**params,"download_id":download.id})
        self._attachment_envelope(raw,browse,download.id,validity,uid,ref)
        return True
