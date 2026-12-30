"""Explicit, separately enabled one-message UID MOVE. Actor-private receipt.
No message content/credentials stored and no ambiguous outcome retry.
"""
from contextlib import contextmanager
from hashlib import sha256
import json
from uuid import UUID,uuid4
from fastapi import APIRouter,Depends,Header,HTTPException,Query,Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,Field
from typing import Literal
from psycopg.errors import CheckViolation
from server.auth import AuthContext,require_context
from server.resources import _authorize,lock_scope,_scope
from server.db import set_scope
from server.sender_accounts import authorize,visible
from server.central_inbox import _provider,_key,_public_reference_hash,UINT
from server.central_mail_folders import _valid_text
from server import mail_providers
from core.mail_compose_send import proof,proof_valid
from core.mail_compose_draft import valid_uuid

router=APIRouter(prefix='/api/v1/mail-inbox',tags=['explicit central UID MOVE'])
receipt_router=APIRouter(prefix='/api/v1/mail-inbox',tags=['private central UID MOVE receipt'])
MAX_ACTOR=1000
MAX_COMPANY=10000
MAX_PER_MINUTE=5
SCOPE='tenant_id=%s AND company_id=%s'
PRE_MUTATION_CODES={'invalid_request','connection_or_auth','move_unsupported','destination_unavailable','destination_changed','stale_message','move_not_attempted'}


class Selection(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    revision:int=Field(ge=1,lt=2**63)
    folder:str=Field(min_length=1,max_length=512)
    uid:int=Field(ge=1,le=UINT)
    validity:int=Field(ge=1,le=UINT)
    destination:str=Field(min_length=1,max_length=512)
    mode:Literal['move','trash']


class Command(Selection):
    destination_validity:int=Field(ge=1,le=UINT)
    reference_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    source_checked_at:str=Field(min_length=1,max_length=64)
    directory_checked_at:str=Field(min_length=1,max_length=64)
    intent_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    confirmation_token:str=Field(pattern=r'^[0-9]{1,12}\.[0-9a-f]{32}\.[0-9a-f]{64}$')
    confirmed:bool


def _hash(value):return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def _source_key(provider,selection):return _hash(['imap-move-source-v1',mail_providers.mailbox_key(provider),selection.folder,selection.validity,selection.uid])


def _reply(view):return JSONResponse(view,headers={'Cache-Control':'no-store'})


def _view(ctx,ident,revision):return {'tenant_id':str(ctx.tenant_id),'company_id':str(ctx.company_id),'actor_id':str(ctx.user_id),'sender_id':str(ident),'revision':revision}


def _move_access(conn,ctx,request,ident,revision):
    if not request.app.state.db.config.central_inbox_move_pilot:raise HTTPException(404,'Explicit move disabled')
    if request.url.scheme!='https':
        import ipaddress
        try:local=ipaddress.ip_address(request.client.host).is_loopback
        except (ValueError,TypeError,AttributeError):local=False
        if not local:raise HTTPException(403,'Explicit move requires TLS')
    # Separate permission, not an implicit use of read or Seen authority.
    _authorize(conn,ctx,request,permission_prefix='mail_inbox_move')
    _authorize(conn,ctx,request,permission_prefix='mail_inbox_move',write=True)
    provider=_provider(conn,ctx,request,ident,revision)
    if not provider.move_write or provider.security!='tls':raise HTTPException(403,'Move unavailable for exact account')
    return provider


def _validate_folders(selection):
    for name in (selection.folder,selection.destination):
        if not _valid_text(name) or not name.strip() or len(name.encode('utf-8'))>512 or name.isascii() and name.lower()=='inbox' and name!='INBOX':raise HTTPException(422,'Invalid exact folder')
    if selection.folder==selection.destination:raise HTTPException(422,'Source and destination must differ')


def _reference(request,ctx,provider,selection):
    _validate_folders(selection)
    key=_key(ctx,provider);directory=request.app.state.folder_directory;snap=directory.get(key)
    folders={row['name']:row for row in snap['items'] if row['selectable']}
    if not snap['checked_at'] or selection.folder not in folders or selection.destination not in folders:raise HTTPException(409,'Refresh exact folder list')
    if selection.mode=='trash' and r'\Trash' not in folders[selection.destination]['attributes']:raise HTTPException(422,'Select server designated Trash folder')
    if selection.folder=='INBOX':source=request.app.state.inbox_cache.get(key)
    else:source=directory.messages.get((*key,snap['checked_at'],selection.folder))
    row=next((x for x in source['messages'] if x['uid']==selection.uid),None)
    if source['stale'] or source['validity']!=selection.validity or not row or not source['checked_at']:raise HTTPException(409,'Select message from fresh exact folder headers')
    return {'reference_sha256':_public_reference_hash(row),'source_checked_at':source['checked_at'],'directory_checked_at':snap['checked_at']},row


def _intent(ctx,ident,provider,selection,reference,dest_validity):
    return _hash({'purpose':'imap-uid-move-v1',**_view(ctx,ident,selection.revision),'mailbox':mail_providers.mailbox_key(provider),'folder':selection.folder,'uid':selection.uid,'validity':selection.validity,'destination':selection.destination,'mode':selection.mode,'destination_validity':dest_validity,**reference})


def _blocked(conn,ctx,key):
    return conn.execute('SELECT 1 FROM mail_inbox_move_guards g LEFT JOIN mail_inbox_move_releases r USING(tenant_id,company_id,lock_id) WHERE g.tenant_id=%s AND g.company_id=%s AND g.source_sha256=%s AND r.lock_id IS NULL LIMIT 1',(*_scope(ctx),key)).fetchone() is not None


@contextmanager
def _exclusive(request,provider):
    cache=request.app.state.inbox_cache;aliases=request.app.state.imap_providers.mailbox_aliases(provider);active=[]
    try:
        if not aliases:raise HTTPException(409,'Mailbox identity unavailable')
        for p in aliases:
            if not cache.begin(p,write=True):raise HTTPException(429,'Mailbox operation busy; refresh explicitly')
            active.append(p)
        yield aliases
    finally:
        for p in reversed(active):cache.end(p)


def _invalidate(request,aliases,selection):
    folders={selection.folder,selection.destination};cache=request.app.state.inbox_cache;directory=request.app.state.folder_directory
    for p in aliases:
        if 'INBOX' in folders:cache.invalidate_provider(p)
        directory.messages.invalidate_folders(p,folders)


def _worker(provider,selection,*,commit=False,dest_validity=0):
    """Strict worker contract; after invoking a move any malformed response is unknown."""
    if not mail_providers._network_allowed(provider):return 'not_moved',0,0,'external_disabled'
    try:cap=mail_providers._rpc({'protocol':1,'op':'imap_move_capability'})
    except Exception:cap=None
    if cap!={'ok':True,'code':'imap_uid_move_tls_v1'}:return 'not_moved',0,0,'capability_unavailable'
    packet={'protocol':1,'op':'imap_move' if commit else 'imap_move_preflight','host':provider.host,'port':provider.port,'security':provider.security,'username':provider.username,'password':provider.password,'folder':selection.folder,'uid':selection.uid,'validity':selection.validity,'destination':selection.destination,'move_mode':selection.mode}
    if commit:packet['destination_validity']=dest_validity
    try:result=mail_providers._rpc(packet)
    except Exception:result=None
    if type(result) is dict and set(result)=={'ok','code'} and result['ok'] is False and type(result['code']) is str and result['code'] in PRE_MUTATION_CODES:
        return 'not_moved',0,0,result['code']
    try:
        if type(result) is not dict or set(result)!={'ok','move_result'} or result['ok'] is not True:raise ValueError
        row=result['move_result']
        if type(row) is not dict or set(row)!={'state','folder','uid','validity','destination','destination_validity','destination_uid','move_mode'}:raise ValueError
        if (row['folder'],row['uid'],row['validity'],row['destination'],row['move_mode'])!=(selection.folder,selection.uid,selection.validity,selection.destination,selection.mode):raise ValueError
        if any(type(row[k]) is not int for k in ('uid','validity','destination_validity','destination_uid')) or not 1<=row['destination_validity']<=UINT:raise ValueError
        state=row['state'];target=row['destination_uid'];dv=row['destination_validity']
        if not commit and state=='ready' and target==0:return state,dv,0,None
        if commit and dv==dest_validity and state=='moved' and 1<=target<=UINT:return state,dv,target,None
        if commit and dv==dest_validity and state=='unknown' and target==0:return state,dv,0,None
        raise ValueError
    except (ValueError,TypeError,KeyError):return 'unknown' if commit else 'not_moved',0,0,'unconfirmed_worker'


def _pre_error(code):
    if code in ('stale_message','destination_changed','destination_unavailable'):raise HTTPException(409,'Mailbox reference changed; refresh explicitly')
    if code in ('capability_unavailable','move_unsupported','external_disabled'):raise HTTPException(503,'Exact UID MOVE capability unavailable')
    raise HTTPException(502,'Read-only MOVE preflight not confirmed')


@router.get('/moves/accounts')
def move_accounts(request:Request,ctx:AuthContext=Depends(require_context)):
    # Separate discovery DTO: old clients keep their strict inbox account shape.
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request,permission_prefix='mail_inbox');authorize(conn,ctx,request)
        _authorize(conn,ctx,request,permission_prefix='mail_inbox_move')
        _authorize(conn,ctx,request,permission_prefix='mail_inbox_move',write=True)
        items=[]
        for row in visible(conn,ctx,active_only=True):
            provider=request.app.state.imap_providers.find(ctx,row)
            if provider is not None and provider.move_write and provider.security=='tls':
                items.append({'id':str(row['id']),'revision':row['revision']})
    return _reply({'tenant_id':str(ctx.tenant_id),'company_id':str(ctx.company_id),'actor_id':str(ctx.user_id),'items':items})


@router.post('/{ident}/moves/preflight')
def preflight(ident:UUID,payload:Selection,request:Request,ctx:AuthContext=Depends(require_context)):
    db=request.app.state.db
    with db.connection() as conn:
        provider=_move_access(conn,ctx,request,ident,payload.revision);reference,row=_reference(request,ctx,provider,payload)
        if _blocked(conn,ctx,_source_key(provider,payload)):raise HTTPException(409,'Source already moved or unresolved')
    with _exclusive(request,provider):
        state,dv,_,code=_worker(provider,payload)
        if state!='ready':_pre_error(code)
        with db.connection() as conn:
            if _move_access(conn,ctx,request,ident,payload.revision) is not provider or _reference(request,ctx,provider,payload)[0]!=reference or _blocked(conn,ctx,_source_key(provider,payload)):raise HTTPException(409,'Mailbox selection changed')
        digest=_intent(ctx,ident,provider,payload,reference,dv)
        return _reply({**_view(ctx,ident,payload.revision),**payload.model_dump(),'destination_validity':dv,**reference,'message':{k:row[k] for k in ('from','subject','date','size')},'intent_sha256':digest,'confirmation_token':proof(request.app.state.inbox_move_secret,digest),'state':'ready'})


JOIN=' FROM mail_inbox_move_attempts a LEFT JOIN mail_inbox_move_results r USING(tenant_id,company_id,actor_id,operation_id) WHERE a.tenant_id=%s AND a.company_id=%s AND a.actor_id=%s'


def _receipt(conn,ctx,ident,revision,operation,*,digest=None,token_hash=None):
    a=conn.execute('SELECT a.sender_id,a.sender_revision,a.folder,a.uid,a.validity,a.destination,a.destination_validity,a.mode,a.intent_sha256,a.confirmation_sha256,a.lock_id,COALESCE(r.state,\'unknown\') AS state,COALESCE(r.destination_uid,0) AS destination_uid'+JOIN+' AND a.operation_id=%s',(*_scope(ctx),ctx.user_id,operation)).fetchone()
    if a is None:return None
    if (a['sender_id'],a['sender_revision'])!=(ident,revision) or digest is not None and a['intent_sha256']!=digest or token_hash is not None and a['confirmation_sha256']!=token_hash:raise HTTPException(409,'Move operation conflict')
    return {**_view(ctx,ident,revision),'operation_id':str(operation),**{k:a[k] for k in ('folder','uid','validity','destination','destination_validity','mode','intent_sha256','state','destination_uid')}}


def _store_result(db,ctx,operation,lock_id,state,dest_uid):
    # Persist exact result after transport independently of session lifetime.
    with db.connection() as conn:
        set_scope(conn,*_scope(ctx));conn.execute("SELECT set_config('sortware.mail_draft_actor',%s,true)",(str(ctx.user_id),));lock_scope(conn,ctx)
        conn.execute('INSERT INTO mail_inbox_move_results(tenant_id,company_id,actor_id,operation_id,state,destination_uid) VALUES(%s,%s,%s,%s,%s,%s)',(*_scope(ctx),ctx.user_id,operation,state,dest_uid))
        if state=='not_moved':conn.execute('INSERT INTO mail_inbox_move_releases(tenant_id,company_id,lock_id) VALUES(%s,%s,%s)',(*_scope(ctx),lock_id))


@router.post('/{ident}/moves')
def move(ident:UUID,payload:Command,request:Request,ctx:AuthContext=Depends(require_context),idempotency_key:str|None=Header(None)):
    if payload.confirmed is not True:raise HTTPException(422,'Explicit move confirmation required')
    if not valid_uuid(idempotency_key):raise HTTPException(400,'Invalid move operation identity')
    _validate_folders(payload)
    from datetime import datetime
    try:
        for value in (payload.source_checked_at,payload.directory_checked_at):
            if datetime.fromisoformat(value).tzinfo is None:raise ValueError
    except (ValueError,TypeError):raise HTTPException(422,'Invalid selection check timestamp') from None
    operation=UUID(idempotency_key);db=request.app.state.db
    # Hash the complete exact confirmation body, not just the token: an
    # altered retry is rejected even after source caches have been invalidated.
    token_hash=_hash(['imap-move-confirmation-v1',payload.model_dump()]);lock_id=uuid4()
    with db.connection() as conn:
        provider=_move_access(conn,ctx,request,ident,payload.revision)
        existing=_receipt(conn,ctx,ident,payload.revision,operation,digest=payload.intent_sha256,token_hash=token_hash)
        if existing is not None:return _reply(existing)
        if _blocked(conn,ctx,_source_key(provider,payload)):raise HTTPException(409,'Source already moved or unresolved')
    with _exclusive(request,provider) as aliases:
        with db.connection() as conn:
            if _move_access(conn,ctx,request,ident,payload.revision) is not provider:raise HTTPException(409,'Mailbox identity changed')
            lock_scope(conn,ctx)
            existing=_receipt(conn,ctx,ident,payload.revision,operation,digest=payload.intent_sha256,token_hash=token_hash)
            if existing is not None:return _reply(existing)
            if not proof_valid(request.app.state.inbox_move_secret,payload.intent_sha256,payload.confirmation_token):raise HTTPException(409,'Move confirmation expired or invalid')
            key=_source_key(provider,payload)
            if _blocked(conn,ctx,key):raise HTTPException(409,'Source already moved or unresolved')
            reference,_=_reference(request,ctx,provider,payload)
            if any(getattr(payload,k)!=v for k,v in reference.items()) or _intent(ctx,ident,provider,payload,reference,payload.destination_validity)!=payload.intent_sha256:raise HTTPException(412,'Move selection changed')
            if conn.execute('SELECT 1 FROM mail_inbox_move_attempts WHERE '+SCOPE+' AND actor_id=%s AND confirmation_sha256=%s',(*_scope(ctx),ctx.user_id,token_hash)).fetchone():raise HTTPException(409,'Confirmation already used')
            rate=conn.execute("SELECT count(*) AS total,count(*) FILTER(WHERE created_at>clock_timestamp()-interval '1 minute') AS recent FROM mail_inbox_move_attempts WHERE "+SCOPE+' AND actor_id=%s',(*_scope(ctx),ctx.user_id)).fetchone()
            if rate['total']>=MAX_ACTOR or rate['recent']>=MAX_PER_MINUTE or conn.execute('SELECT count(*) AS n FROM mail_inbox_move_guards WHERE '+SCOPE,_scope(ctx)).fetchone()['n']>=MAX_COMPANY:raise HTTPException(429,'Mailbox move limit reached')
            try:conn.execute('INSERT INTO mail_inbox_move_guards(tenant_id,company_id,lock_id,source_sha256) VALUES(%s,%s,%s,%s)',(*_scope(ctx),lock_id,key))
            except CheckViolation:raise HTTPException(409,'Source already reserved or unresolved') from None
            conn.execute('INSERT INTO mail_inbox_move_attempts(tenant_id,company_id,actor_id,operation_id,lock_id,sender_id,sender_revision,folder,uid,validity,destination,destination_validity,mode,intent_sha256,confirmation_sha256) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',(*_scope(ctx),ctx.user_id,operation,lock_id,ident,payload.revision,payload.folder,payload.uid,payload.validity,payload.destination,payload.destination_validity,payload.mode,payload.intent_sha256,token_hash))
        # Durable reservation committed first. Recheck access and current source
        # immediately before transport; never hold DB lock across external I/O.
        try:
            with db.connection() as conn:
                current=_move_access(conn,ctx,request,ident,payload.revision)
                if current is not provider or _reference(request,ctx,provider,payload)[0]!=reference:raise HTTPException(409,'Mailbox selection changed')
        except HTTPException:
            _store_result(db,ctx,operation,lock_id,'not_moved',0);raise
        state,_,target,code=_worker(provider,payload,commit=True,dest_validity=payload.destination_validity)
        # Invalidate affected cached source/destination even if the durable
        # result write fails; no fabricated destination header or automatic retry.
        if state in ('moved','unknown') or code in ('stale_message','destination_changed','destination_unavailable'):_invalidate(request,aliases,payload)
        _store_result(db,ctx,operation,lock_id,state,target)
        try:
            with db.connection() as conn:
                _authorize(conn,ctx,request,permission_prefix='mail_inbox_move');authorize(conn,ctx,request)
                result=_receipt(conn,ctx,ident,payload.revision,operation,digest=payload.intent_sha256,token_hash=token_hash)
                if result is None:raise HTTPException(409,'Move receipt unavailable')
        except HTTPException:raise HTTPException(503,'Move outcome not confirmed; verify receipt, do not retry') from None
        return _reply(result)


@receipt_router.get('/{ident}/moves/{operation}')
def receipt(ident:UUID,operation:UUID,request:Request,revision:int=Query(ge=1,lt=2**63),ctx:AuthContext=Depends(require_context)):
    if operation.version!=4:raise HTTPException(422,'Invalid move operation identity')
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request,permission_prefix='mail_inbox');_authorize(conn,ctx,request,permission_prefix='mail_inbox_move');authorize(conn,ctx,request)
        result=_receipt(conn,ctx,ident,revision,operation)
        if result is None:raise HTTPException(404,'Private move receipt unavailable')
        return _reply(result)
