"""Actor-owned internal INBOX associations. Never grant mailbox access by target."""
from hashlib import sha256
import json,re
from typing import Literal
from uuid import UUID
from fastapi import APIRouter,Depends,Header,HTTPException,Query,Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,Field,field_validator
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,lock_scope
from server.central_inbox import _provider,_key,_scope_view,UINT

router=APIRouter(prefix='/api/v1',tags=['private internal mail associations'])

class Strict(BaseModel):model_config=ConfigDict(extra='forbid',strict=True)
class Target(Strict):
    kind:Literal['customers','order-drafts','confirmed-orders']
    id:str
    revision:int=Field(ge=1,lt=2**63)
    @field_validator('id')
    @classmethod
    def valid_id(cls,value):
        if str(UUID(value))!=value or not UUID(value).int:raise ValueError('Invalid target UUID')
        return value

class Command(Strict):
    target:Target|None
    folder:Literal['INBOX']
    sender_revision:int=Field(ge=1,lt=2**63)
    validity:int=Field(ge=1,le=UINT)


def _authorization(conn,ctx,request,ident,revision,validity,uid,*,write=False):
    if not ident.int or not 1<=uid<=UINT:raise HTTPException(422,'Invalid message identity')
    _authorize(conn,ctx,request,permission_prefix='mail_association',write=write)
    if write:lock_scope(conn,ctx)
    # Uses read-only IMAP authorization, including whether the mailbox is
    # private to this owner or a company mailbox. No Seen or IMAP RPC.
    provider=_provider(conn,ctx,request,ident,revision)
    cache=request.app.state.inbox_cache;key=_key(ctx,provider)
    headers=cache.get(key);body=cache.get_body(key,validity,uid)
    if (headers['stale'] or headers['validity']!=validity or not any(r['uid']==uid for r in headers['messages'])
            or body is None or body.get('uid')!=uid or body.get('validity')!=validity):
        raise HTTPException(409,'Open message from current INBOX before linking')
    return (*_scope(ctx),ctx.user_id,ident,revision,'INBOX',validity,uid)


def _target(conn,ctx,request,target,*,exact=False):
    if target is None:return
    kind=target['kind'];ident=UUID(target['id']);scope=_scope(ctx)
    if kind=='customers':
        _authorize(conn,ctx,request,permission_prefix='resource')
        current=conn.execute("SELECT revision,data FROM resource_records WHERE tenant_id=%s AND company_id=%s AND kind='customers' AND id=%s",(*scope,ident)).fetchone()
        if exact and current and current['data'].get('archiviert') is True:raise HTTPException(409,'Target unavailable')
    elif kind=='order-drafts':
        _authorize(conn,ctx,request,permission_prefix='order_draft')
        current=conn.execute('SELECT revision,locked_by_confirmation FROM order_drafts WHERE tenant_id=%s AND company_id=%s AND id=%s',(*scope,ident)).fetchone()
        if exact and current and current['locked_by_confirmation']:raise HTTPException(409,'Target no longer a draft')
    elif kind=='confirmed-orders':
        if not request.app.state.db.config.internal_order_pilot:raise HTTPException(403,'Confirmed order association unavailable')
        _authorize(conn,ctx,request,permission_prefix='order_draft')
        _authorize(conn,ctx,request,permission_prefix='confirmed_order')
        current=conn.execute("SELECT draft_revision+1 AS revision FROM confirmed_orders WHERE tenant_id=%s AND company_id=%s AND id=%s AND snapshot->>'central_confirmation'='true'",(*scope,ident)).fetchone()
    else:raise HTTPException(422,'Unsupported association target')
    if not current:raise HTTPException(404,'Target unavailable')
    if exact and current['revision']!=target['revision']:raise HTTPException(412,'Target revision changed')


KEY='tenant_id=%s AND company_id=%s AND actor_id=%s AND sender_id=%s AND sender_revision=%s AND folder=%s AND validity=%s AND uid=%s'
def _row(conn,key):
    return conn.execute('SELECT revision,target_kind,target_id,target_revision FROM mail_association_versions WHERE '+KEY+' ORDER BY revision DESC LIMIT 1',key).fetchone()


def _dto(ctx,key,row):
    target={'kind':row['target_kind'],'id':str(row['target_id']),'revision':row['target_revision']} if row and row['target_kind'] else None
    return {**_scope_view(ctx),'sender_id':str(key[3]),'sender_revision':key[4],'folder':key[5],'validity':key[6],'uid':key[7],
            'revision':row['revision'] if row else 0,'target':target,'private':True}


def _reply(conn,ctx,request,key,row):
    dto=_dto(ctx,key,row)
    _target(conn,ctx,request,dto['target'])
    return JSONResponse(dto,headers={'Cache-Control':'no-store','ETag':f'"{dto["revision"]}"'})


@router.get('/mail-inbox/{ident}/message/{uid}/association')
def read(ident:UUID,uid:int,request:Request,sender_revision:int=Query(ge=1,lt=2**63),validity:int=Query(ge=1,le=UINT),folder:Literal['INBOX']='INBOX',ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        key=_authorization(conn,ctx,request,ident,sender_revision,validity,uid)
        return _reply(conn,ctx,request,key,_row(conn,key))


@router.put('/mail-inbox/{ident}/message/{uid}/association')
def write(ident:UUID,uid:int,payload:Command,request:Request,ctx:AuthContext=Depends(require_context),if_match:str|None=Header(None),idempotency_key:str|None=Header(None)):
    if if_match is None:raise HTTPException(428,'If-Match required')
    if not re.fullmatch(r'"(0|[1-9][0-9]{0,18})"',if_match):raise HTTPException(400,'Invalid association revision')
    revision=int(if_match[1:-1])
    try:
        operation=UUID(idempotency_key or '')
        if not operation.int or revision>=2**63-1:raise ValueError
    except (ValueError,TypeError):raise HTTPException(400,'Invalid operation or revision') from None
    target=payload.target.model_dump() if payload.target else None
    fingerprint=sha256(json.dumps([str(ident),uid,revision,payload.model_dump()],sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
    with request.app.state.db.connection() as conn:
        key=_authorization(conn,ctx,request,ident,payload.sender_revision,payload.validity,uid,write=True)
        prior=conn.execute('SELECT * FROM mail_association_versions WHERE tenant_id=%s AND company_id=%s AND actor_id=%s AND operation_id=%s',(*_scope(ctx),ctx.user_id,operation)).fetchone()
        if prior:
            if prior['request_sha256']!=fingerprint:raise HTTPException(409,'Association operation conflict')
            return _reply(conn,ctx,request,key,prior)
        old=_row(conn,key)
        if (old['revision'] if old else 0)!=revision:raise HTTPException(412,'Association revision changed')
        if target is None and (not old or old['target_id'] is None):raise HTTPException(409,'No association to remove')
        _target(conn,ctx,request,target,exact=True)
        # Recheck the actor-partitioned cache just before inserting, no mailbox changes.
        if _authorization(conn,ctx,request,ident,payload.sender_revision,payload.validity,uid)!=key:raise HTTPException(409,'Mailbox identity changed')
        conn.execute('INSERT INTO mail_association_versions(tenant_id,company_id,actor_id,sender_id,sender_revision,folder,validity,uid,revision,target_kind,target_id,target_revision,operation_id,request_sha256) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',(*key,revision+1,target['kind'] if target else None,UUID(target['id']) if target else None,target['revision'] if target else None,operation,fingerprint))
        return _reply(conn,ctx,request,key,_row(conn,key))
