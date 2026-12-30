"""Default-off, ephemeral actor/session-owned bounded read-only historical view."""
from collections import OrderedDict
from base64 import b64encode
from copy import deepcopy
from dataclasses import dataclass,field
import threading,time,unicodedata
from uuid import UUID,uuid4
from fastapi import APIRouter,Depends,HTTPException,Request,Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,Field,field_validator
from server.auth import AuthContext,require_context
from server.central_inbox import _provider,_key,_scope_view,_headers,_message,UINT,_rpc
from server.central_folder_messages import _folder_rpc
from server import mail_providers
from server.central_mail_folders import _valid_text

router=APIRouter(prefix="/api/v1",tags=["bounded historical mail read-only"])
WINDOW=2048
MAX_PAGES=8
MAX_SESSIONS=32
TTL=900
MAX_PREVIEW_REFS=16
MAX_DOWNLOAD_RECEIPTS=16
DOWNLOAD_TTL=60

def _query(value):
    if type(value) is not str or value.strip()!=value or len(value.encode("utf-8"))>200 or any(c=="�" or unicodedata.category(c) in ("Cc","Cf","Cs","Zl","Zp") for c in value):raise ValueError("Invalid historical search")
    return value

class Start(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    revision:int=Field(ge=1,lt=2**63)
    folder:str=Field(min_length=1,max_length=512)
    query:str=""
    @field_validator("query")
    @classmethod
    def validate_query(cls,value):return _query(value)

class More(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    revision:int=Field(ge=1,lt=2**63)
    page:int=Field(ge=2,le=MAX_PAGES)

@dataclass
class Browse:
    key:tuple
    folder:str
    directory:dict|None
    query:str
    validity:int
    next_before:int
    pages:dict=field(default_factory=dict)
    refs:dict=field(default_factory=dict)
    created:float=field(default_factory=time.monotonic)
    busy:bool=False
    preview_refs:OrderedDict=field(default_factory=OrderedDict)
    download_receipts:OrderedDict=field(default_factory=OrderedDict)

class BrowseCache:
    def __init__(self):self.lock=threading.Lock();self.items=OrderedDict()
    def _trim(self):
        for ident,b in list(self.items.items()):
            if time.monotonic()-b.created>TTL:self.items.pop(ident,None)
        while len(self.items)>MAX_SESSIONS:self.items.popitem(last=False)
    def create(self,b):
        with self.lock:
            ident=str(uuid4());self.items[ident]=b;self._trim();return ident
    def get(self,ident,key):
        self._trim();b=self.items.get(ident)
        if b is None or b.key!=key:raise HTTPException(409,"Historical view expired or unavailable")
        return b

def _context(request,ctx,ident,revision,folder):
    with request.app.state.db.connection() as conn:provider=_provider(conn,ctx,request,ident,revision)
    if not _valid_text(folder) or not folder.strip() or len(folder.encode("utf-8"))>512 or folder.upper()=="INBOX" and folder!="INBOX":raise HTTPException(422,"Invalid folder")
    epoch=None
    if folder!="INBOX":epoch=request.app.state.folder_directory.reference(_key(ctx,provider),folder)
    return provider,(*_key(ctx,provider),str(ctx.session_id)),epoch

def _page_rpc(provider,folder,query,validity,before):
    if not mail_providers._network_allowed(provider):raise HTTPException(503,"External IMAP disabled in test profile")
    if mail_providers._rpc({"protocol":1,"op":"imap_history_capability"})!={"ok":True,"code":"imap_history_uid_window_v1"}:raise HTTPException(503,"Historical read-only Aerion worker unavailable")
    result=mail_providers._rpc({"protocol":1,"op":"imap_history_page","host":provider.host,"port":provider.port,"security":provider.security,
                               "username":provider.username,"password":provider.password,"folder":folder,"query":query,"validity":validity,"before_uid":before})
    if type(result) is not dict or result.get("ok") is not True:
        if type(result) is dict and result.get("code")=="stale_message":raise HTTPException(409,"Historical UID identity changed")
        raise HTTPException(502,"Historical read not confirmed")
    return _validate(result,validity,before)

def _validate(result,validity,before):
    try:
        if set(result)!={"ok","history"}:raise ValueError
        raw=result["history"]
        if type(raw) is not dict or set(raw)!={"validity","total","low","high","next_before","messages"}:raise ValueError
        lo,hi,nxt=(raw[x] for x in ("low","high","next_before"))
        if any(type(x) is not int or not 0<=x<=UINT for x in (lo,hi,nxt)):raise ValueError
        view=_headers({"ok":True,"inbox":{k:raw[k] for k in ("validity","total","messages")}})
        if validity and view["validity"]!=validity:raise HTTPException(409,"Historical UIDVALIDITY changed")
        uids=[r["uid"] for r in raw["messages"]]
        if before and hi!=before-1:raise ValueError
        if not hi:
            if lo or nxt or uids or view["total"] or before:raise ValueError
        elif lo!=max(1,hi-WINDOW+1) or any(not lo<=uid<=hi for uid in uids) or uids!=sorted(uids,reverse=True):raise ValueError
        elif nxt==0:
            if lo!=1:raise ValueError
        elif not (lo<=nxt<=hi and nxt>=2 and (nxt==lo or len(uids)==50 and nxt==min(uids))) or any(uid<nxt for uid in uids):raise ValueError
        return {**view,"low":lo,"high":hi,"next_before":nxt}
    except (ValueError,TypeError,KeyError,AttributeError):raise HTTPException(502,"Invalid bounded historical page") from None

def _response(ctx,provider,ident,b,page):
    v=b.pages[page];has_more=bool(v["next_before"] and page<MAX_PAGES)
    return JSONResponse({**_scope_view(ctx),"sender_id":provider.sender_id,"revision":provider.revision,
                         "browse_id":ident,"folder":b.folder,"query":b.query,"page":page,"validity":b.validity,
                         "has_more":has_more,"limit_reached":bool(v["next_before"] and page>=MAX_PAGES),
                         "messages":v["messages"]},headers={"Cache-Control":"no-store"})

def _revalidate(request,ctx,ident,revision,folder,provider,key,epoch):
    p,k,e=_context(request,ctx,ident,revision,folder)
    if p is not provider or k!=key or e!=epoch:raise HTTPException(409,"Historical account or folder changed")

@router.post("/mail-inbox/{ident}/historical/start")
def start(ident:UUID,payload:Start,request:Request,ctx:AuthContext=Depends(require_context)):
    p,key,epoch=_context(request,ctx,ident,payload.revision,payload.folder);gate=request.app.state.inbox_cache
    if not gate.begin(p):raise HTTPException(429,"IMAP read busy")
    try:
        v=_page_rpc(p,payload.folder,payload.query,0,0)
        _revalidate(request,ctx,ident,payload.revision,payload.folder,p,key,epoch)
        b=Browse(key,payload.folder,epoch,payload.query,v["validity"],v["next_before"],{1:v},{r["uid"]:r for r in v["messages"]})
        browse_id=request.app.state.mail_history_browse.create(b)
        return _response(ctx,p,browse_id,b,1)
    finally:gate.end(p)

def _existing(request,ctx,ident,browse_id,revision):
    with request.app.state.db.connection() as conn:p=_provider(conn,ctx,request,ident,revision)
    key=(*_key(ctx,p),str(ctx.session_id));cache=request.app.state.mail_history_browse
    with cache.lock:b=cache.get(str(browse_id),key)
    _revalidate(request,ctx,ident,revision,b.folder,p,key,b.directory)
    return p,key,cache,b

@router.post("/mail-inbox/{ident}/historical/{browse_id}/more")
def more(ident:UUID,browse_id:UUID,payload:More,request:Request,ctx:AuthContext=Depends(require_context)):
    p,key,cache,b=_existing(request,ctx,ident,browse_id,payload.revision)
    with cache.lock:
        if cache.get(str(browse_id),key) is not b:raise HTTPException(409,"Historical view changed")
        if payload.page in b.pages:return _response(ctx,p,str(browse_id),b,payload.page)
        if b.busy or payload.page!=len(b.pages)+1 or not b.next_before:raise HTTPException(409,"Historical page not available")
        b.busy=True;before=b.next_before
    gate=request.app.state.inbox_cache;entered=False
    try:
        if not gate.begin(p):raise HTTPException(429,"IMAP read busy")
        entered=True
        v=_page_rpc(p,b.folder,b.query,b.validity,before)
        _revalidate(request,ctx,ident,payload.revision,b.folder,p,key,b.directory)
        with cache.lock:
            if cache.get(str(browse_id),key) is not b or b.next_before!=before or any(r["uid"] in b.refs for r in v["messages"]):raise HTTPException(409,"Historical page changed")
            b.pages[payload.page]=v;b.next_before=v["next_before"];b.refs.update({r["uid"]:r for r in v["messages"]})
            return _response(ctx,p,str(browse_id),b,payload.page)
    except HTTPException as error:
        if error.status_code==409:
            with cache.lock:cache.items.pop(str(browse_id),None)
        raise
    finally:
        if entered:gate.end(p)
        with cache.lock:b.busy=False

@router.get("/mail-inbox/{ident}/historical/{browse_id}/message/{uid}")
def detail(ident:UUID,browse_id:UUID,uid:int,request:Request,revision:int=Query(ge=1,lt=2**63),validity:int=Query(ge=1,le=UINT),include_attachment_refs:bool=False,ctx:AuthContext=Depends(require_context)):
    p,key,cache,b=_existing(request,ctx,ident,browse_id,revision)
    with cache.lock:
        if cache.get(str(browse_id),key) is not b or validity!=b.validity or uid not in b.refs:raise HTTPException(409,"Select an exact historical message")
        reference=deepcopy(b.refs[uid])
    gate=request.app.state.inbox_cache
    if not gate.begin(p):raise HTTPException(429,"IMAP read busy")
    try:
        result=_rpc(p,"imap_read",uid=uid,validity=validity) if b.folder=="INBOX" else _folder_rpc(p,"imap_folder_read",b.folder,uid=uid,validity=validity)
        body=_message(result,reference,validity,attachment_refs=include_attachment_refs)
        _revalidate(request,ctx,ident,revision,b.folder,p,key,b.directory)
        with cache.lock:
            if cache.get(str(browse_id),key) is not b or b.refs.get(uid)!=reference:raise HTTPException(409,"Historical message changed")
            # An updated preview invalidates all older download receipts for
            # this UID, even if its message/attachment hashes are unchanged.
            b.preview_refs.pop(uid,None)
            for receipt,entry in list(b.download_receipts.items()):
                if entry[1]==uid:b.download_receipts.pop(receipt,None)
            if include_attachment_refs:
                b.preview_refs[uid]=(str(uuid4()),deepcopy(body["attachment_refs"]))
                while len(b.preview_refs)>MAX_PREVIEW_REFS:
                    old_uid,_=b.preview_refs.popitem(last=False)
                    for receipt,entry in list(b.download_receipts.items()):
                        if entry[1]==old_uid:b.download_receipts.pop(receipt,None)
        return JSONResponse({**_scope_view(ctx),"sender_id":p.sender_id,"revision":p.revision,"browse_id":str(browse_id),"folder":b.folder,"message":body},headers={"Cache-Control":"no-store"})
    except HTTPException as error:
        if error.status_code==409:
            with cache.lock:cache.items.pop(str(browse_id),None)
        raise
    finally:gate.end(p)


def _selected_attachment(cache,b,browse_id,key,uid,validity,index,digest,message_digest):
    """Called under cache.lock; matches the actual, last authorized preview."""
    if cache.get(str(browse_id),key) is not b or validity!=b.validity or uid not in b.refs:raise HTTPException(409,"Historical attachment selection changed")
    preview=b.preview_refs.get(uid)
    if preview is None or index>=len(preview[1]) or preview[1][index] is None:raise HTTPException(409,"Select attachment from current historical preview")
    expected=preview[1][index]
    if (expected["sha256"],expected["message_sha256"])!=(digest,message_digest):raise HTTPException(409,"Historical attachment hash changed")
    return deepcopy(b.refs[uid]),preview[0],deepcopy(expected)

def _trim_receipts(b):
    for receipt,entry in list(b.download_receipts.items()):
        if time.monotonic()-entry[0]>DOWNLOAD_TTL:b.download_receipts.pop(receipt,None)
    while len(b.download_receipts)>MAX_DOWNLOAD_RECEIPTS:b.download_receipts.popitem(last=False)

def _attachment_view(ctx,p,browse_id,b,uid,validity,attachment,download_id):
    return {**_scope_view(ctx),"sender_id":p.sender_id,"revision":p.revision,"browse_id":str(browse_id),"folder":b.folder,
            "uid":uid,"validity":validity,"attachment":attachment,"download_id":download_id}

@router.get("/mail-inbox/{ident}/historical/{browse_id}/message/{uid}/attachment/{index}")
def attachment(ident:UUID,browse_id:UUID,uid:int,index:int,request:Request,folder:str=Query(min_length=1,max_length=512),revision:int=Query(ge=1,lt=2**63),validity:int=Query(ge=1,le=UINT),digest:str=Query(pattern=r"^[0-9a-f]{64}$"),message_digest:str=Query(pattern=r"^[0-9a-f]{64}$"),ctx:AuthContext=Depends(require_context)):
    if not 0<=index<30 or not 1<=uid<=UINT:raise HTTPException(422,"Invalid historical attachment reference")
    p,key,cache,b=_existing(request,ctx,ident,browse_id,revision)
    if folder!=b.folder:raise HTTPException(409,"Historical attachment folder changed")
    with cache.lock:reference,preview,expected=_selected_attachment(cache,b,browse_id,key,uid,validity,index,digest,message_digest)
    gate=request.app.state.inbox_cache
    if not gate.begin(p):raise HTTPException(429,"IMAP read busy")
    try:
        result=_rpc(p,"imap_read",uid=uid,validity=validity) if b.folder=="INBOX" else _folder_rpc(p,"imap_folder_read",b.folder,uid=uid,validity=validity)
        selected=_message(result,reference,validity,attachment_index=index)
        if not selected or selected[0]!=expected:raise HTTPException(409,"Historical message or attachment changed")
        _revalidate(request,ctx,ident,revision,b.folder,p,key,b.directory)
        with cache.lock:
            if _selected_attachment(cache,b,browse_id,key,uid,validity,index,digest,message_digest)!=(reference,preview,expected):raise HTTPException(409,"Historical preview changed")
            download_id=str(uuid4())
            b.download_receipts[download_id]=(time.monotonic(),uid,validity,preview,deepcopy(expected));_trim_receipts(b)
        return JSONResponse({**_attachment_view(ctx,p,browse_id,b,uid,validity,expected,download_id),"content":b64encode(selected[1]).decode("ascii")},headers={"Cache-Control":"no-store"})
    except HTTPException as error:
        if error.status_code in (409,502):
            with cache.lock:cache.items.pop(str(browse_id),None)
        raise
    finally:gate.end(p)

@router.get("/mail-inbox/{ident}/historical/{browse_id}/message/{uid}/attachment/{index}/authorize")
def authorize_download(ident:UUID,browse_id:UUID,uid:int,index:int,request:Request,folder:str=Query(min_length=1,max_length=512),download_id:UUID=Query(),revision:int=Query(ge=1,lt=2**63),validity:int=Query(ge=1,le=UINT),digest:str=Query(pattern=r"^[0-9a-f]{64}$"),message_digest:str=Query(pattern=r"^[0-9a-f]{64}$"),ctx:AuthContext=Depends(require_context)):
    if not 0<=index<30 or not 1<=uid<=UINT:raise HTTPException(422,"Invalid historical attachment reference")
    # Fresh authorization of the exact actor/session/account/epoch before
    # local commit. No second external read: the receipt is only minted for
    # actual SHA-verified bytes returned by the immediately preceding read.
    p,key,cache,b=_existing(request,ctx,ident,browse_id,revision)
    if folder!=b.folder:raise HTTPException(409,"Historical attachment folder changed")
    with cache.lock:
        _,preview,expected=_selected_attachment(cache,b,browse_id,key,uid,validity,index,digest,message_digest)
        _trim_receipts(b)
        entry=b.download_receipts.get(str(download_id))
        if not entry or entry[1:]!=(uid,validity,preview,expected):raise HTTPException(409,"Historical download receipt unavailable or changed")
        return JSONResponse(_attachment_view(ctx,p,browse_id,b,uid,validity,expected,str(download_id)),headers={"Cache-Control":"no-store"})
