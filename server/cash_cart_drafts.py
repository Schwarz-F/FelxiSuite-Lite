"""Private persistent unbooked cart: authoritative cents, scoped immutable revisions."""
from hashlib import sha256
import json,re
from uuid import UUID
from fastapi import APIRouter,Depends,Header,HTTPException,Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,model_validator
from psycopg.types.json import Jsonb
from core.cash_cart_prepare import project
from core.cash_cart_snapshot import command,snapshot,command_from_snapshot
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,lock_scope

router=APIRouter(prefix='/api/v1/cash-cart',tags=['private unbooked cash cart draft'])

class CartCommand(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    data:dict
    @model_validator(mode='after')
    def checked(self):command(self.data);return self


def _authorization(conn,ctx,request,*,write=False):
    _authorize(conn,ctx,request,permission_prefix='cash_cart_draft',write=write)
    _authorize(conn,ctx,request,permission_prefix='cash_cart_prepare')
    _authorize(conn,ctx,request,permission_prefix='resource')
    _authorize(conn,ctx,request,permission_prefix='order_draft',write=True)
    conn.execute("SELECT set_config('sortware.cash_cart_actor',%s,true)",(str(ctx.user_id),))
    return (*_scope(ctx),ctx.user_id)


def _latest(conn,scope):
    return conn.execute('SELECT revision,data FROM cash_cart_draft_versions WHERE tenant_id=%s AND company_id=%s AND actor_id=%s ORDER BY revision DESC LIMIT 1',scope).fetchone()


def _catalog(conn,ctx,ids):
    if not ids:return {}
    rows=conn.execute("SELECT id,revision,data FROM resource_records WHERE tenant_id=%s AND company_id=%s AND kind='products' AND id=ANY(%s)",(*_scope(ctx),[UUID(v) for v in sorted(ids)])).fetchall()
    try:return {str(r['id']):card for r in rows if (card:=project(str(r['id']),r['revision'],r['data'])) is not None}
    except (ValueError,TypeError,KeyError):raise HTTPException(409,'Invalid current product data') from None


def _dto(ctx,row):
    data=row['data'] if row else snapshot({'lines':[],'receipt_discounts':[]},{})
    try:command_from_snapshot(data)
    except (ValueError,TypeError,KeyError):raise HTTPException(409,'Invalid stored cart snapshot') from None
    return {'tenant_id':str(ctx.tenant_id),'company_id':str(ctx.company_id),'actor_id':str(ctx.user_id),'revision':row['revision'] if row else 0,'data':data,'unbooked':True}


def _reply(dto):return JSONResponse(dto,headers={'Cache-Control':'no-store','ETag':f'"{dto["revision"]}"'})


@router.get('/draft')
def read(request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        scope=_authorization(conn,ctx,request)
        # GET never creates a cursor or changes a cart. A concurrent write
        # leaves the returned revision stale, detected by the next PUT.
        dto=_dto(ctx,_latest(conn,scope));lines=dto['data']['lines']
        catalog=_catalog(conn,ctx,{line['product_id'] for line in lines})
        dto['stale_product_ids']=sorted({line['product_id'] for line in lines if catalog.get(line['product_id'])!=line['product']})
        return _reply(dto)


@router.put('/draft')
def write(payload:CartCommand,request:Request,ctx:AuthContext=Depends(require_context),if_match:str|None=Header(None),idempotency_key:str|None=Header(None)):
    if if_match is None:raise HTTPException(428,'If-Match required')
    if not re.fullmatch(r'"(0|[1-9][0-9]{0,18})"',if_match):raise HTTPException(400,'Invalid cart revision')
    revision=int(if_match[1:-1])
    try:
        operation=UUID(idempotency_key or '')
        if str(operation)!=idempotency_key or operation.version!=4 or revision>=2**63-1:raise ValueError
    except (ValueError,TypeError):raise HTTPException(400,'Invalid operation or revision') from None
    data=command(payload.data)
    fingerprint=sha256(json.dumps([revision,data],sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
    with request.app.state.db.connection() as conn:
        scope=_authorization(conn,ctx,request,write=True);lock_scope(conn,ctx)
        prior=conn.execute('SELECT revision,data,request_sha256 FROM cash_cart_draft_versions WHERE tenant_id=%s AND company_id=%s AND actor_id=%s AND operation_id=%s',(*scope,operation)).fetchone()
        if prior:
            if prior['request_sha256']!=fingerprint:raise HTTPException(409,'Cart operation conflict')
            return _reply(_dto(ctx,prior))
        old=_latest(conn,scope)
        if (old['revision'] if old else 0)!=revision:raise HTTPException(412,'Cart revision changed')
        catalog=_catalog(conn,ctx,{line['product_id'] for line in data['lines']})
        if any(catalog.get(line['product_id'],{}).get('revision')!=line['product_revision'] for line in data['lines']):raise HTTPException(409,'Cart product unavailable or revision changed')
        try:calculated=snapshot(data,catalog)
        except (ValueError,TypeError,KeyError):raise HTTPException(422,'Invalid cart calculation') from None
        conn.execute('INSERT INTO cash_cart_draft_versions(tenant_id,company_id,actor_id,revision,operation_id,request_sha256,data) VALUES(%s,%s,%s,%s,%s,%s,%s)',(*scope,revision+1,operation,fingerprint,Jsonb(calculated)))
        return _reply(_dto(ctx,_latest(conn,scope)))
