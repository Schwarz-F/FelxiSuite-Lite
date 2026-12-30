"""Explicit one-recipient dispatch from a private saved compose draft.

No network operation on preview. Commit immutable attempt before any SMTP
call; no automatic retry after uncertain provider acceptance. The attempt and
result tables contain hash-only receipt metadata, not message plaintext.
"""
from hashlib import sha256
import re
from typing import Literal
from uuid import UUID
from fastapi import APIRouter,Depends,Header,HTTPException,Query,Request
from pydantic import BaseModel,ConfigDict,Field,field_validator
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,lock_scope
from server.db import set_scope
from server.sender_accounts import _current
from server.mail_compose_drafts import _authorization,_bound,_row,_scope_view,_reply,SCOPE
from core.mail_compose_draft import valid_uuid
from core.mail_compose_send import send_intent,intent_sha,proof,proof_valid,mime,STATES

router=APIRouter(prefix='/api/v1/mail-compose-drafts',tags=['explicit private compose dispatch'])
MAX_ATTEMPTS=1000
MAX_PER_MINUTE=5


class SendCommand(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    intent_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    confirmation_token:str=Field(pattern=r"^[0-9]{1,12}\.[0-9a-f]{32}\.[0-9a-f]{64}$")
    confirmed:Literal[True]
    @field_validator('confirmed',mode='before')
    @classmethod
    def explicit(cls,value):
        if value is not True:raise ValueError('Explicit confirmation required')
        return value


# Caller always authorizes actor scope and sender before these queries.
JOIN=' FROM mail_compose_send_attempts a LEFT JOIN mail_compose_send_results r USING(tenant_id,company_id,actor_id,operation_id) WHERE a.tenant_id=%s AND a.company_id=%s AND a.actor_id=%s'


def blocked(conn,scope,ident):
    row=conn.execute("SELECT COALESCE(r.state,'unknown') AS state"+JOIN+" AND a.draft_id=%s AND COALESCE(r.state,'unknown')<>'not_sent' ORDER BY a.created_at DESC LIMIT 1",(*scope,ident)).fetchone()
    return row['state'] if row else None


def _authorization_send(conn,ctx,request,sender,revision,*,write=False):
    # Draft access (TLS and current sender identity) remains mandatory.
    scope=_authorization(conn,ctx,request,sender,revision,write=write)
    _authorize(conn,ctx,request,permission_prefix='mail_compose_send',write=write)
    return scope


def _current_intent(conn,ctx,scope,sender,sender_revision,ident,revision,*,allow_multi=False):
    row=_bound(_row(conn,scope,ident),sender,sender_revision)
    if row['revision']!=revision:raise HTTPException(412,'Private draft revision changed')
    from server.mail_compose_attachments import has_attachments
    if has_attachments(conn,scope,ident):raise HTTPException(409,'Sending private draft attachments not supported; remove them explicitly first')
    account=_current(conn,ctx,sender)
    if not account or not account['active'] or account['revision']!=sender_revision:raise HTTPException(409,'Sender changed')
    try:intent=send_intent(_scope_view(ctx,sender,sender_revision),str(ident),revision,account['address'],account['label'],row['data'],allow_multi=allow_multi)
    except (ValueError,TypeError,KeyError):raise HTTPException(422,'Explicit recipients and valid subject required' if allow_multi else 'Send pilot requires exactly one To recipient, no Cc/Bcc, and a subject') from None
    return intent,account


def _receipt(conn,scope,ctx,sender,sender_revision,ident,operation,*,revision=None,digest=None,token_hash=None):
    row=conn.execute("SELECT a.draft_id,a.draft_revision,a.sender_id,a.sender_revision,a.intent_sha256,a.confirmation_sha256,a.message_id,COALESCE(r.state,'unknown') AS state"+JOIN+' AND a.operation_id=%s',(*scope,operation)).fetchone()
    if not row:return None
    if (row['draft_id'],row['sender_id'],row['sender_revision'])!=(ident,sender,sender_revision) or revision is not None and row['draft_revision']!=revision or digest is not None and row['intent_sha256']!=digest or token_hash is not None and row['confirmation_sha256']!=token_hash:raise HTTPException(409,'Dispatch operation conflict')
    return {**_scope_view(ctx,sender,sender_revision),'id':str(ident),'revision':row['draft_revision'],'operation_id':str(operation),'intent_sha256':row['intent_sha256'],'message_id':row['message_id'],'state':row['state']}


@router.get('/{sender}/{ident}/send-preflight')
def preflight(sender:UUID,ident:UUID,request:Request,sender_revision:int=Query(ge=1,lt=2**63),revision:int=Query(ge=1,lt=2**63),ctx:AuthContext=Depends(require_context)):
    if ident.version!=4:raise HTTPException(422,'Invalid draft identity')
    with request.app.state.db.connection() as conn:
        # Preview requires explicit send authority as well as read rights; no
        # implicit SMTP probe, credentials, or provider RPC.
        scope=_authorization_send(conn,ctx,request,sender,sender_revision)
        _authorize(conn,ctx,request,permission_prefix='mail_compose_send',write=True)
        _authorize(conn,ctx,request,permission_prefix='mail_compose_drafts',write=True)
        intent,account=_current_intent(conn,ctx,scope,sender,sender_revision,ident,revision,allow_multi=request.app.state.db.config.mail_compose_send_multi_pilot)
        digest=intent_sha(intent);state=blocked(conn,scope,ident)
        status=request.app.state.mail_providers.status(ctx,account)
        ready=state is None and status=='authenticated'
        return _reply({**intent,'intent_sha256':digest,'confirmation_token':proof(request.app.state.compose_send_secret,digest) if ready else None,'send_ready':ready,'blocked':state,'provider_status':status})


def _store_result(db,ctx,scope,sender,sender_revision,ident,revision,operation,state):
    # Persist provider verdict even if initiating session is revoked. This
    # scope belongs to the authenticated committed reservation, not the client.
    with db.connection() as conn:
        set_scope(conn,*_scope(ctx));conn.execute("SELECT set_config('sortware.mail_draft_actor',%s,true)",(str(ctx.user_id),));lock_scope(conn,ctx)
        conn.execute('INSERT INTO mail_compose_send_results(tenant_id,company_id,actor_id,operation_id,state) VALUES(%s,%s,%s,%s,%s)',(*scope,operation,state))
        if state=='accepted':
            # Accepted is not proof of delivery. The committed accepted receipt
            # replaces this exact private unsent draft; it contains no plaintext.
            conn.execute('DELETE FROM mail_compose_drafts WHERE '+SCOPE+' AND id=%s AND sender_id=%s AND sender_revision=%s AND revision=%s',(*scope,ident,sender,sender_revision,revision))


@router.post('/{sender}/{ident}/send')
def dispatch(sender:UUID,ident:UUID,payload:SendCommand,request:Request,sender_revision:int=Query(ge=1,lt=2**63),ctx:AuthContext=Depends(require_context),if_match:str|None=Header(None),idempotency_key:str|None=Header(None)):
    from server.mail_providers import smtp_send,smtp_send_multi
    if ident.version!=4 or not valid_uuid(idempotency_key):raise HTTPException(400,'Invalid send operation')
    if if_match is None:raise HTTPException(428,'If-Match required')
    if not re.fullmatch(r'"[1-9][0-9]{0,18}"',if_match):raise HTTPException(400,'Invalid draft revision')
    revision=int(if_match[1:-1]);operation=UUID(idempotency_key)
    if not 1<=revision<2**63:raise HTTPException(400,'Invalid draft revision')
    token_hash=sha256(payload.confirmation_token.encode()).hexdigest()
    db=request.app.state.db;registry=request.app.state.mail_providers;provider=None;lease=False;committed=False;state='unknown'
    try:
        with db.connection() as conn:
            scope=_authorization_send(conn,ctx,request,sender,sender_revision,write=True)
            # Exact existing committed replay does not require the now-expired
            # preflight token, and cannot call SMTP again.
            existing=_receipt(conn,scope,ctx,sender,sender_revision,ident,operation,revision=revision,digest=payload.intent_sha256,token_hash=token_hash)
            if existing is not None:return _reply(existing)
            if not proof_valid(request.app.state.compose_send_secret,payload.intent_sha256,payload.confirmation_token):raise HTTPException(409,'Send confirmation expired or invalid')
            if blocked(conn,scope,ident):raise HTTPException(409,'Previous delivery accepted or unresolved')
            if conn.execute('SELECT 1 FROM mail_compose_send_attempts WHERE '+SCOPE+' AND confirmation_sha256=%s',(*scope,token_hash)).fetchone():raise HTTPException(409,'Send confirmation already used')
            rate=conn.execute("SELECT count(*) AS total,count(*) FILTER(WHERE created_at>clock_timestamp()-interval '1 minute') AS recent FROM mail_compose_send_attempts WHERE "+SCOPE,scope).fetchone()
            if rate['total']>=MAX_ATTEMPTS or rate['recent']>=MAX_PER_MINUTE:raise HTTPException(429,'Private draft send limit reached')
            intent,account=_current_intent(conn,ctx,scope,sender,sender_revision,ident,revision,allow_multi=request.app.state.db.config.mail_compose_send_multi_pilot)
            if intent_sha(intent)!=payload.intent_sha256:raise HTTPException(412,'Draft or sender changed after confirmation')
            provider=registry.find(ctx,account)
            if provider is None or not registry.begin_send(provider):raise HTTPException(409,'Sender not authenticated or busy')
            lease=True
            try:raw,message_id=mime(intent,str(operation))
            except (ValueError,TypeError,KeyError):raise HTTPException(422,'Mail rendering failed') from None
            conn.execute('INSERT INTO mail_compose_send_attempts(tenant_id,company_id,actor_id,operation_id,draft_id,draft_revision,sender_id,sender_revision,intent_sha256,confirmation_sha256,mime_sha256,message_id) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',(*scope,operation,ident,revision,sender,sender_revision,payload.intent_sha256,token_hash,sha256(raw).hexdigest(),message_id))
        committed=True
        # No DB transaction spans network I/O. Re-authorize exact sender and
        # private draft immediately before leaving the database boundary.
        try:
            with db.connection() as conn:
                current_scope=_authorization_send(conn,ctx,request,sender,sender_revision,write=True)
                current,account=_current_intent(conn,ctx,current_scope,sender,sender_revision,ident,revision,allow_multi=request.app.state.db.config.mail_compose_send_multi_pilot)
                if current_scope!=scope or current!=intent or registry.find(ctx,account) is not provider:raise HTTPException(409,'Sender or draft changed')
        except HTTPException:
            state='not_sent';_store_result(db,ctx,scope,sender,sender_revision,ident,revision,operation,state);raise
        try:
            data=intent['data']
            if len(data['to'])==1 and not data['cc'] and not data['bcc']:
                state=smtp_send(provider,data['to'][0],raw)
            elif request.app.state.db.config.mail_compose_send_multi_pilot:
                state=smtp_send_multi(provider,data['to'],data['cc'],data['bcc'],raw)
            else:state='not_sent'
            if state not in STATES:state='unknown'
        except Exception:state='unknown'
        _store_result(db,ctx,scope,sender,sender_revision,ident,revision,operation,state)
        try:
            with db.connection() as conn:
                scope=_authorization_send(conn,ctx,request,sender,sender_revision)
                result=_receipt(conn,scope,ctx,sender,sender_revision,ident,operation,revision=revision,digest=payload.intent_sha256,token_hash=token_hash)
                if result is None:raise HTTPException(409,'Delivery receipt unavailable')
        except HTTPException:
            # Transport already happened; a now-expired session must not look
            # like a definitely unsent mail to the desktop client.
            raise HTTPException(503,'Delivery receipt unavailable; verify status before retry') from None
        return _reply(result)
    finally:
        if lease:registry.finish_send(provider,state if committed else 'not_sent')


@router.get('/{sender}/{ident}/send/{operation}')
def receipt(sender:UUID,ident:UUID,operation:UUID,request:Request,sender_revision:int=Query(ge=1,lt=2**63),ctx:AuthContext=Depends(require_context)):
    if ident.version!=4 or operation.version!=4:raise HTTPException(422,'Invalid receipt identity')
    with request.app.state.db.connection() as conn:
        scope=_authorization_send(conn,ctx,request,sender,sender_revision)
        result=_receipt(conn,scope,ctx,sender,sender_revision,ident,operation)
        if result is None:raise HTTPException(404,'Private delivery receipt unavailable')
        return _reply(result)
