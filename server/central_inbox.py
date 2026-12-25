"""Explicit read-only central INBOX, actor-partitioned bounded RAM cache."""
from base64 import b64decode
from collections import OrderedDict
from copy import deepcopy
from datetime import datetime,timezone
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
import threading,time
from uuid import UUID
from fastapi import APIRouter,Depends,HTTPException,Query,Request
from pydantic import BaseModel,ConfigDict,Field
from server.auth import AuthContext,require_context
from server.resources import _authorize,lock_scope
from server.sender_accounts import authorize,visible,_current
from server import mail_providers

router=APIRouter(prefix="/api/v1",tags=["central inbox read-only"])
UINT=2**32-1
TTL=90
MAX_AGE=900
MAX_RAW=2*1024*1024
MAX_SNAPSHOTS=32
MAX_BODIES=64
REFRESH_COOLDOWN=2


def _provider(conn,ctx,request,ident,revision,*,write=False):
    _authorize(conn,ctx,request,permission_prefix="mail_inbox")
    if write:
        if not request.app.state.central_inbox_seen:raise HTTPException(403,"Seen mutation disabled")
        _authorize(conn,ctx,request,write=True,permission_prefix="mail_inbox")
    authorize(conn,ctx,request)
    if write:lock_scope(conn,ctx)
    row=_current(conn,ctx,ident)
    if not row or row["revision"]!=revision or not row["active"]:raise HTTPException(409,"Inbox identity changed")
    result=request.app.state.imap_providers.find(ctx,row)
    if result is None:raise HTTPException(409,"No explicit IMAP provider for this revision")
    if write and not result.seen_write:raise HTTPException(403,"Seen mutation not configured for this exact account")
    return result


def _key(ctx,provider):return (*provider.key,str(ctx.user_id))


class InboxCache:
    def __init__(self):
        self._lock=threading.Lock()
        self._lists=OrderedDict();self._bodies=OrderedDict();self._busy={};self._writing=set()
        self._last={}
    def begin(self,provider,*,refresh=False,write=False):
        now=time.monotonic()
        with self._lock:
            count=self._busy.get(provider.key,0)
            if provider.key in self._writing or write and count or count>=2 or sum(self._busy.values())>=4 or (refresh and now<self._last.get(provider.key,-1e10)+REFRESH_COOLDOWN):return False
            self._busy[provider.key]=count+1
            if write:self._writing.add(provider.key)
            if refresh:self._last[provider.key]=now
            return True
    def end(self,provider):
        with self._lock:
            self._writing.discard(provider.key)
            count=self._busy.get(provider.key,0)
            if count>1:self._busy[provider.key]=count-1
            else:self._busy.pop(provider.key,None)
    def get(self,key):
        with self._lock:
            entry=self._lists.get(key)
            if entry is None:return {"validity":0,"total":0,"messages":[],"checked_at":None,"stale":True}
            stamp,value=entry
            if time.monotonic()-stamp>MAX_AGE:
                self._lists.pop(key,None)
                for b in list(self._bodies):
                    if b[:-2]==key:self._bodies.pop(b,None)
                return {"validity":0,"total":0,"messages":[],"checked_at":None,"stale":True}
            self._lists.move_to_end(key)
            return {**deepcopy(value),"stale":time.monotonic()-stamp>TTL}
    def store(self,key,value):
        with self._lock:
            self._lists[key]=(time.monotonic(),deepcopy(value));self._lists.move_to_end(key)
            # New UIDVALIDITY or removed UID invalidates cached bodies.
            valid={r["uid"] for r in value["messages"]}
            for b in list(self._bodies):
                if b[:-2]==key and (b[-2]!=value["validity"] or b[-1] not in valid):self._bodies.pop(b,None)
            while len(self._lists)>MAX_SNAPSHOTS:
                old,_=self._lists.popitem(last=False)
                for b in list(self._bodies):
                    if b[:-2]==old:self._bodies.pop(b,None)
    def invalidate(self,key):
        with self._lock:
            self._lists.pop(key,None)
            for b in list(self._bodies):
                if b[:-2]==key:self._bodies.pop(b,None)
    def invalidate_provider(self,provider):
        with self._lock:
            for key in list(self._lists):
                if key[:-1]==provider.key:self._lists.pop(key,None)
            for key in list(self._bodies):
                if key[:-3]==provider.key:self._bodies.pop(key,None)
    def set_seen(self,provider,validity,uid,seen):
        # All actor snapshots retain ownership isolation; only the confirmed
        # Seen bit of this exact mailbox identity is synchronized in place.
        with self._lock:
            for key,(stamp,value) in list(self._lists.items()):
                if key[:-1]!=provider.key:continue
                if value['validity']!=validity:
                    self._lists.pop(key,None)
                    for body in list(self._bodies):
                        if body[:-2]==key:self._bodies.pop(body,None)
                    continue
                for row in value['messages']:
                    if row['uid']==uid:row['seen']=seen
    def get_body(self,key,validity,uid):
        with self._lock:
            b=(*key,validity,uid);entry=self._bodies.get(b)
            if not entry:return None
            if time.monotonic()-entry[0]>TTL:
                self._bodies.pop(b,None);return None
            self._bodies.move_to_end(b);return deepcopy(entry[1])
    def store_body(self,key,validity,uid,body):
        with self._lock:
            entry=self._lists.get(key)
            if not entry or entry[1]["validity"]!=validity or not any(r["uid"]==uid for r in entry[1]["messages"]):return False
            b=(*key,validity,uid);self._bodies[b]=(time.monotonic(),deepcopy(body));self._bodies.move_to_end(b)
            while len(self._bodies)>MAX_BODIES:self._bodies.popitem(last=False)
            return True


def _rpc(provider,op,**params):
    if not mail_providers._network_allowed(provider):raise HTTPException(503,"External IMAP disabled in test profile")
    capability={"ok":True,"code":"imap_seen"} if op=="imap_seen" else {"ok":True,"code":"imap_readonly"}
    operation="imap_seen_capability" if op=="imap_seen" else "imap_capability"
    if mail_providers._rpc({"protocol":1,"op":operation})!=capability:
        raise HTTPException(503,"Read-only Aerion IMAP adapter unavailable")
    result=mail_providers._rpc({"protocol":1,"op":op,"host":provider.host,"port":provider.port,
        "security":provider.security,"username":provider.username,"password":provider.password,**params})
    if type(result) is not dict or result.get("ok") is not True:
        if type(result) is dict and result.get("code")=="stale_message":raise HTTPException(409,"Inbox changed; refresh")
        if type(result) is dict and result.get("code")=="message_too_large":raise HTTPException(413,"Inbox message too large")
        raise HTTPException(502,"IMAP read not confirmed")
    return result


def _date(value):
    return type(value) is str and len(value)<=64 and datetime.fromisoformat(value).tzinfo is not None


def _plain(value,limit):
    return "".join(c if ord(c)>=32 and ord(c)!=127 or c in "\n\t" else " " for c in str(value))[:limit]


def _headers(result):
    try:
        if set(result)!={"ok","inbox"}:raise ValueError
        data=result["inbox"]
        if type(data) is not dict or set(data)!={"validity","total","messages"} or type(data["validity"]) is not int or not 1<=data["validity"]<=UINT or type(data["total"]) is not int or not 0<=data["total"]<=UINT:raise ValueError
        rows=data["messages"]
        if type(rows) is not list or len(rows)>min(data["total"],50):raise ValueError
        uids=set()
        for row in rows:
            if (type(row) is not dict or set(row)!={"uid","from","subject","date","size","seen"} or type(row["uid"]) is not int or not 1<=row["uid"]<=UINT
                or row["uid"] in uids or type(row["size"]) is not int or not 0<=row["size"]<2**63 or type(row["seen"]) is not bool or not _date(row["date"])
                or any(type(row[k]) is not str or len(row[k])>500 or any(ord(c)<32 or ord(c)==127 for c in row[k]) for k in ("from","subject"))):raise ValueError
            uids.add(row["uid"])
        # Real server internal timestamp rather than user-supplied Date.
        return {"validity":data["validity"],"total":data["total"],"messages":sorted(rows,key=lambda x:(datetime.fromisoformat(x["date"]),x["uid"]),reverse=True),"checked_at":datetime.now(timezone.utc).isoformat()}
    except (ValueError,TypeError,KeyError,AttributeError):raise HTTPException(502,"Invalid IMAP header response") from None


class _TextHTML(HTMLParser):
    def __init__(self):super().__init__(convert_charrefs=True);self.parts=[];self.skip=0;self.size=0
    def handle_starttag(self,tag,attrs):
        if tag in ("script","style","head"):self.skip+=1
        elif not self.skip and tag in ("p","br","div","li","tr","h1","h2","h3"):self.handle_data("\n")
    def handle_endtag(self,tag):
        if tag in ("script","style","head") and self.skip:self.skip-=1
        elif not self.skip and tag in ("p","div","li","tr"):self.handle_data("\n")
    def handle_data(self,data):
        if not self.skip and self.size<100000:
            data=data[:100000-self.size];self.parts.append(data);self.size+=len(data)


def _message(result,reference,validity):
    try:
        if set(result)!={"ok","message"}:raise ValueError
        data=result["message"]
        if type(data) is not dict or set(data)!={"uid","validity","raw"} or data["uid"]!=reference["uid"] or data["validity"]!=validity or type(data["raw"]) is not str or len(data["raw"])>4*((MAX_RAW+2)//3):raise ValueError
        raw=b64decode(data["raw"],validate=True)
        if not 1<=len(raw)<=MAX_RAW or len(raw)!=reference["size"]:raise ValueError
        parsed=BytesParser(policy=policy.default).parsebytes(raw)
        texts=[];html=[];attachments=[];pending=[parsed];n=0
        while pending:
            part=pending.pop();n+=1
            if n>100:raise ValueError
            name=part.get_filename()
            if part.get_content_disposition()=="attachment" or name:
                if len(attachments)<30:attachments.append(_plain(name or "Anlage",240).replace("\n"," ").replace("\t"," "))
                continue
            if part.is_multipart():
                pending.extend(reversed(list(part.iter_parts())));continue
            if part.get_content_type() in ("text/plain","text/html"):
                try:content=part.get_content()
                except (ValueError,UnicodeError,LookupError):continue
                if type(content) is not str:continue
                if part.get_content_type()=="text/plain":texts.append(content[:100000])
                else:html.append(content[:100000])
        if texts:body="\n\n".join(texts)[:100000]
        else:
            parser=_TextHTML();parser.feed("\n".join(html)[:MAX_RAW]);body="".join(parser.parts)
        return {"uid":reference["uid"],"validity":validity,"subject":reference["subject"],"from":reference["from"],
                "to":_plain(parsed["To"] or "",500),"date":reference["date"],"body":_plain(body,100000),"attachments":attachments}
    except (ValueError,TypeError,KeyError,UnicodeError,AttributeError,RecursionError):raise HTTPException(502,"Invalid IMAP message response") from None


class RefreshCommand(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    revision:int=Field(ge=1,lt=2**63)


class SeenCommand(RefreshCommand):
    validity:int=Field(ge=1,le=UINT)
    seen:bool


def _scope_view(ctx):
    return {"tenant_id":ctx.tenant_id,"company_id":ctx.company_id,"actor_id":ctx.user_id}


def _view(ctx,provider,cache):
    return {**_scope_view(ctx),"sender_id":provider.sender_id,"revision":provider.revision,**cache}


def _account_view(row,provider,ctx,request):
    result={k:row[k] for k in ("id","revision","label","address","scope")}
    if request.app.state.central_inbox_seen:
        result['seen_write']=bool(provider.seen_write and ('*' in ctx.permissions or 'mail_inbox.write' in ctx.permissions))
    return result


@router.get("/mail-inbox/accounts")
def accounts(request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request,permission_prefix="mail_inbox");authorize(conn,ctx,request)
        rows=[_account_view(r,p,ctx,request) for r in visible(conn,ctx,active_only=True)
              if (p:=request.app.state.imap_providers.find(ctx,r)) is not None]
    return {**_scope_view(ctx),"items":rows}


@router.get("/mail-inbox/cached-all")
def cached_all(request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request,permission_prefix="mail_inbox");authorize(conn,ctx,request)
        pairs=[]
        for row in visible(conn,ctx,active_only=True):
            provider=request.app.state.imap_providers.find(ctx,row)
            if provider is not None:pairs.append((_account_view(row,provider,ctx,request),provider))
    cache=request.app.state.inbox_cache
    return {**_scope_view(ctx),"items":[{"account":account,"view":_view(ctx,provider,cache.get(_key(ctx,provider)))} for account,provider in pairs]}


@router.get("/mail-inbox/{ident}/cached")
def cached(ident:UUID,request:Request,revision:int=Query(ge=1,lt=2**63),ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:provider=_provider(conn,ctx,request,ident,revision)
    return _view(ctx,provider,request.app.state.inbox_cache.get(_key(ctx,provider)))


@router.post("/mail-inbox/{ident}/refresh")
def refresh(ident:UUID,payload:RefreshCommand,request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:provider=_provider(conn,ctx,request,ident,payload.revision)
    cache=request.app.state.inbox_cache;key=_key(ctx,provider)
    if not cache.begin(provider,refresh=True):raise HTTPException(429,"IMAP read busy")
    try:
        rows=_headers(_rpc(provider,"imap_list"))
        with request.app.state.db.connection() as conn:
            if _provider(conn,ctx,request,ident,payload.revision) is not provider:raise HTTPException(409,"Inbox identity changed")
        cache.store(key,rows)
        return _view(ctx,provider,cache.get(key))
    finally:cache.end(provider)


@router.get("/mail-inbox/{ident}/message/{uid}")
def message(ident:UUID,uid:int,request:Request,revision:int=Query(ge=1,lt=2**63),validity:int=Query(ge=1,le=UINT),ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:provider=_provider(conn,ctx,request,ident,revision)
    cache=request.app.state.inbox_cache;key=_key(ctx,provider);snapshot=cache.get(key)
    reference=next((r for r in snapshot["messages"] if r["uid"]==uid),None)
    if snapshot["validity"]!=validity or not reference:raise HTTPException(409,"Select message from current inbox headers")
    existing=cache.get_body(key,validity,uid)
    if existing is not None:return {**_scope_view(ctx),"sender_id":provider.sender_id,"revision":provider.revision,"message":existing}
    if not cache.begin(provider):raise HTTPException(429,"IMAP read busy")
    try:
        try:body=_message(_rpc(provider,"imap_read",uid=uid,validity=validity),reference,validity)
        except HTTPException as error:
            if error.status_code==409:cache.invalidate(key)
            raise
        with request.app.state.db.connection() as conn:
            if _provider(conn,ctx,request,ident,revision) is not provider:raise HTTPException(409,"Inbox identity changed")
        if not cache.store_body(key,validity,uid,body):raise HTTPException(409,"Inbox headers changed")
        return {**_scope_view(ctx),"sender_id":provider.sender_id,"revision":provider.revision,"message":body}
    finally:cache.end(provider)


@router.put("/mail-inbox/{ident}/message/{uid}/seen")
def mark_seen(ident:UUID,uid:int,payload:SeenCommand,request:Request,ctx:AuthContext=Depends(require_context)):
    if not 1<=uid<=UINT:raise HTTPException(422,"Invalid UID")
    cache=request.app.state.inbox_cache
    # Hold the exact membership/session and company revision locks during the
    # bounded mutation, unlike read-only fetches. Revocation/account changes
    # cannot race ahead of this operation. No automatic retry on lost reply.
    with request.app.state.db.connection() as conn:
        provider=_provider(conn,ctx,request,ident,payload.revision,write=True)
        if not cache.begin(provider,write=True):raise HTTPException(429,"IMAP operation busy")
        try:
            snapshot=cache.get(_key(ctx,provider))
            if snapshot['validity']!=payload.validity or not any(r['uid']==uid for r in snapshot['messages']):
                raise HTTPException(409,"Select message from current inbox headers")
            try:
                result=_rpc(provider,'imap_seen',uid=uid,validity=payload.validity,seen=payload.seen)
                reply=result.get('seen_result')
                if (set(result)!={'ok','seen_result'} or type(reply) is not dict or set(reply)!={'uid','validity','seen'}
                    or type(reply['uid']) is not int or type(reply['validity']) is not int or type(reply['seen']) is not bool
                    or reply!={'uid':uid,'validity':payload.validity,'seen':payload.seen}):
                    raise HTTPException(502,"Seen mutation not confirmed")
                cache.set_seen(provider,payload.validity,uid,payload.seen)
            except HTTPException:
                cache.invalidate_provider(provider)
                raise
            return {**_scope_view(ctx),'sender_id':provider.sender_id,'revision':provider.revision,
                    'validity':payload.validity,'uid':uid,'seen':payload.seen}
        finally:cache.end(provider)
