"""Company-wide revisioned travel provider suggestions, not provider integrations."""
from hashlib import sha256
import json,re
from uuid import UUID
from fastapi import APIRouter,Depends,Header,HTTPException,Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,model_validator
from psycopg.types.json import Jsonb
from core.travel_provider_lists import normalize
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,lock_scope

router=APIRouter(prefix='/api/v1/travel-provider-lists',tags=['travel provider suggestions'])

class Command(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    data:dict
    @model_validator(mode='after')
    def checked(self):normalize(self.data);return self


def _authorization(conn,ctx,request,*,write=False):
    _authorize(conn,ctx,request,permission_prefix='travel_provider_lists',write=write)
    _authorize(conn,ctx,request,permission_prefix='travel_drafts')
    _authorize(conn,ctx,request,permission_prefix='company_profile')
    _authorize(conn,ctx,request,permission_prefix='order_draft')
    if write:_authorize(conn,ctx,request,write=True,permission_prefix='administration')


def _get(conn,ctx):
    return conn.execute('SELECT revision,data FROM travel_provider_list_versions WHERE tenant_id=%s AND company_id=%s ORDER BY revision DESC LIMIT 1',_scope(ctx)).fetchone()


def _reply(ctx,row):
    data=row['data'] if row else {}
    try:
        if normalize(data)!=data:raise ValueError
    except (ValueError,TypeError,KeyError):raise HTTPException(409,'Invalid stored travel provider lists') from None
    revision=row['revision'] if row else 0
    return JSONResponse({'tenant_id':str(ctx.tenant_id),'company_id':str(ctx.company_id),'revision':revision,'data':data},headers={'Cache-Control':'no-store','ETag':f'"{revision}"'})


@router.get('')
def read(request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _authorization(conn,ctx,request)
        return _reply(ctx,_get(conn,ctx))


@router.put('')
def write(payload:Command,request:Request,ctx:AuthContext=Depends(require_context),if_match:str|None=Header(None),idempotency_key:str|None=Header(None)):
    if if_match is None:raise HTTPException(428,'If-Match required')
    if not re.fullmatch(r'"(0|[1-9][0-9]{0,18})"',if_match):raise HTTPException(400,'Invalid list revision')
    revision=int(if_match[1:-1])
    try:
        operation=UUID(idempotency_key or '')
        if str(operation)!=idempotency_key or operation.version!=4 or revision>=2**63-1:raise ValueError
    except (ValueError,TypeError):raise HTTPException(400,'Invalid operation or revision') from None
    data=normalize(payload.data);digest=sha256(json.dumps([revision,data],ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
    with request.app.state.db.connection() as conn:
        _authorization(conn,ctx,request,write=True);lock_scope(conn,ctx)
        prior=conn.execute('SELECT revision,data,request_sha256 FROM travel_provider_list_versions WHERE tenant_id=%s AND company_id=%s AND actor_id=%s AND operation_id=%s',(*_scope(ctx),ctx.user_id,operation)).fetchone()
        if prior:
            if prior['request_sha256']!=digest:raise HTTPException(409,'Provider list operation conflict')
            return _reply(ctx,prior)
        old=_get(conn,ctx)
        if (old['revision'] if old else 0)!=revision:raise HTTPException(412,'Provider list revision changed')
        conn.execute('INSERT INTO travel_provider_list_versions(tenant_id,company_id,revision,actor_id,operation_id,request_sha256,data) VALUES(%s,%s,%s,%s,%s,%s,%s)',(*_scope(ctx),revision+1,ctx.user_id,operation,digest,Jsonb(data)))
        return _reply(ctx,_get(conn,ctx))
