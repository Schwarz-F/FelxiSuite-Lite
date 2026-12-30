"""Scoped read-only non-INBOX mail browsing using provider-discovered names."""
from collections import OrderedDict
from base64 import b64encode
from copy import deepcopy
from datetime import datetime,timezone
import threading,time
from uuid import UUID
from fastapi import APIRouter,Depends,HTTPException,Query,Request
from pydantic import Field
from server.auth import AuthContext,require_context
from server.resources import _authorize
from server.sender_accounts import authorize,visible
from server.central_inbox import InboxCache,RefreshCommand,_provider,_key,_scope_view,_headers,_message,UINT
from server.central_mail_folders import _valid_text
from server import mail_providers

router=APIRouter(prefix="/api/v1",tags=["central folder read-only"])
DIRECTORY_TTL=900
MAX_DIRECTORIES=32

class FolderDirectory:
    def __init__(self):
        self.lock=threading.Lock();self.items=OrderedDict();self.last_refresh=OrderedDict();self.messages=InboxCache()
    def allow_refresh(self,provider_key):
        now=time.monotonic()
        with self.lock:
            if now<self.last_refresh.get(provider_key,-1e10)+2:return False
            self.last_refresh[provider_key]=now;self.last_refresh.move_to_end(provider_key)
            while len(self.last_refresh)>64:self.last_refresh.popitem(last=False)
            return True
    def store(self,key,rows,checked_at):
        with self.lock:
            self.items[key]=(time.monotonic(),deepcopy(rows),checked_at);self.items.move_to_end(key)
            while len(self.items)>MAX_DIRECTORIES:self.items.popitem(last=False)
    def get(self,key):
        with self.lock:
            record=self.items.get(key)
            if record and time.monotonic()-record[0]<=DIRECTORY_TTL:
                self.items.move_to_end(key);return {"items":deepcopy(record[1]),"checked_at":record[2]}
            self.items.pop(key,None)
            return {"items":[],"checked_at":None}
    def reference(self,key,name):
        if not _valid_text(name) or not name.strip() or len(name.encode('utf-8'))>512 or name.upper()=="INBOX":
            raise HTTPException(422,"Invalid non-INBOX folder")
        snapshot=self.get(key);found=next((x for x in snapshot["items"] if x["name"]==name and x["selectable"]),None)
        if not found:raise HTTPException(409,"Refresh folder directory and select a current folder")
        return {"checked_at":snapshot["checked_at"],"folder":found}

class FolderCommand(RefreshCommand):
    folder:str=Field(min_length=1,max_length=512)


def _view(ctx,provider,folder,snapshot):
    return {**_scope_view(ctx),"sender_id":provider.sender_id,"revision":provider.revision,"folder":folder,**snapshot}


def _folder_rpc(provider,op,folder,**kwargs):
    if not mail_providers._network_allowed(provider):raise HTTPException(503,"External IMAP disabled in test profile")
    if mail_providers._rpc({"protocol":1,"op":"imap_folder_browse_capability"})!={"ok":True,"code":"imap_folder_readonly"}:
        raise HTTPException(503,"Read-only Aerion folder browsing unavailable")
    result=mail_providers._rpc({"protocol":1,"op":op,"host":provider.host,"port":provider.port,"security":provider.security,"username":provider.username,"password":provider.password,"folder":folder,**kwargs})
    if type(result) is not dict or result.get("ok") is not True:
        if type(result) is dict and result.get("code")=="stale_message":raise HTTPException(409,"Folder changed; refresh")
        if type(result) is dict and result.get("code")=="message_too_large":raise HTTPException(413,"Folder message too large")
        raise HTTPException(502,"Folder read not confirmed")
    return result


def _context(request,ctx,ident,revision,folder):
    with request.app.state.db.connection() as conn:provider=_provider(conn,ctx,request,ident,revision)
    directory=request.app.state.folder_directory;key=_key(ctx,provider);identity=directory.reference(key,folder)
    return provider,directory,key,identity

@router.get("/mail-inbox/folders/cached-all")
def directories(request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request,permission_prefix="mail_inbox");authorize(conn,ctx,request)
        providers=[p for r in visible(conn,ctx,active_only=True) if (p:=request.app.state.imap_providers.find(ctx,r)) is not None]
    return {**_scope_view(ctx),"items":[{"sender_id":p.sender_id,"revision":p.revision,**request.app.state.folder_directory.get(_key(ctx,p))} for p in providers]}

@router.get("/mail-inbox/{ident}/folder/cached")
def cached_folder(ident:UUID,request:Request,folder:str=Query(min_length=1,max_length=512),revision:int=Query(ge=1,lt=2**63),ctx:AuthContext=Depends(require_context)):
    provider,directory,key,identity=_context(request,ctx,ident,revision,folder)
    return _view(ctx,provider,folder,directory.messages.get((*key,identity["checked_at"],folder)))

@router.post("/mail-inbox/{ident}/folder/refresh")
def refresh_folder(ident:UUID,payload:FolderCommand,request:Request,ctx:AuthContext=Depends(require_context)):
    folder=payload.folder;provider,directory,key,identity=_context(request,ctx,ident,payload.revision,folder)
    gate=request.app.state.inbox_cache
    if not gate.begin(provider,refresh=True):raise HTTPException(429,"IMAP read busy")
    try:
        rows=_headers(_folder_rpc(provider,"imap_folder_list",folder))
        with request.app.state.db.connection() as conn:
            if _provider(conn,ctx,request,ident,payload.revision) is not provider:raise HTTPException(409,"Folder account changed")
        if directory.reference(key,folder)!=identity:raise HTTPException(409,"Folder directory changed")
        fk=(*key,identity["checked_at"],folder);directory.messages.store(fk,rows)
        return _view(ctx,provider,folder,directory.messages.get(fk))
    finally:gate.end(provider)

@router.get("/mail-inbox/{ident}/folder/message/{uid}")
def folder_message(ident:UUID,uid:int,request:Request,folder:str=Query(min_length=1,max_length=512),revision:int=Query(ge=1,lt=2**63),validity:int=Query(ge=1,le=UINT),include_attachment_refs:bool=False,ctx:AuthContext=Depends(require_context)):
    provider,directory,key,identity=_context(request,ctx,ident,revision,folder)
    cache=directory.messages;fk=(*key,identity["checked_at"],folder);snapshot=cache.get(fk)
    reference=next((r for r in snapshot["messages"] if r["uid"]==uid),None)
    if snapshot["validity"]!=validity or not reference:raise HTTPException(409,"Select message from current folder headers")
    def view(body):
        if not include_attachment_refs:body={k:v for k,v in body.items() if k!="attachment_refs"}
        return {**_scope_view(ctx),"sender_id":provider.sender_id,"revision":provider.revision,"folder":folder,"message":body}
    previous=cache.get_body(fk,validity,uid)
    if previous is not None and (not include_attachment_refs or "attachment_refs" in previous):return view(previous)
    gate=request.app.state.inbox_cache
    if not gate.begin(provider):raise HTTPException(429,"IMAP read busy")
    try:
        try:body=_message(_folder_rpc(provider,"imap_folder_read",folder,uid=uid,validity=validity),reference,validity,attachment_refs=True)
        except HTTPException as error:
            if error.status_code==409:cache.invalidate(fk)
            raise
        with request.app.state.db.connection() as conn:
            if _provider(conn,ctx,request,ident,revision) is not provider:raise HTTPException(409,"Folder account changed")
        if directory.reference(key,folder)!=identity or not cache.store_body(fk,validity,uid,body):raise HTTPException(409,"Folder headers changed")
        return view(body)
    finally:gate.end(provider)


@router.get("/mail-inbox/{ident}/folder/message/{uid}/attachment/{index}")
def folder_attachment(ident:UUID,uid:int,index:int,request:Request,folder:str=Query(min_length=1,max_length=512),revision:int=Query(ge=1,lt=2**63),validity:int=Query(ge=1,le=UINT),digest:str=Query(pattern=r"^[0-9a-f]{64}$"),message_digest:str=Query(pattern=r"^[0-9a-f]{64}$"),ctx:AuthContext=Depends(require_context)):
    if not 0<=index<30 or not 1<=uid<=UINT:raise HTTPException(422,"Invalid attachment reference")
    provider,directory,key,identity=_context(request,ctx,ident,revision,folder)
    cache=directory.messages;fk=(*key,identity["checked_at"],folder);snapshot=cache.get(fk)
    reference=next((r for r in snapshot["messages"] if r["uid"]==uid),None)
    current=cache.get_body(fk,validity,uid);refs=current.get("attachment_refs",[]) if current else []
    if snapshot["validity"]!=validity or not reference or index>=len(refs) or not refs[index] or (refs[index]["sha256"],refs[index]["message_sha256"])!=(digest,message_digest):
        raise HTTPException(409,"Select attachment from current folder preview")
    expected=refs[index];gate=request.app.state.inbox_cache
    if not gate.begin(provider):raise HTTPException(429,"IMAP read busy")
    try:
        try:result=_message(_folder_rpc(provider,"imap_folder_read",folder,uid=uid,validity=validity),reference,validity,attachment_index=index)
        except HTTPException as error:
            if error.status_code==409:cache.invalidate(fk)
            raise
        if not result or result[0]!=expected:
            cache.invalidate(fk);raise HTTPException(409,"Folder attachment changed; refresh preview")
        with request.app.state.db.connection() as conn:
            if _provider(conn,ctx,request,ident,revision) is not provider:raise HTTPException(409,"Folder account changed")
        last=cache.get_body(fk,validity,uid)
        if directory.reference(key,folder)!=identity or not last or last.get("attachment_refs",[])!=refs or cache.get(fk)["validity"]!=validity:
            raise HTTPException(409,"Folder attachment selection changed")
        return {**_scope_view(ctx),"sender_id":provider.sender_id,"revision":provider.revision,"folder":folder,"uid":uid,"validity":validity,"attachment":expected,"content":b64encode(result[1]).decode("ascii")}
    finally:gate.end(provider)
