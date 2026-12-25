"""Authoritative, company-scoped payment-term definitions, not payment execution."""
from datetime import datetime
from hashlib import sha256
import json,re
from fastapi import APIRouter,Depends,Header,HTTPException,Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,model_validator
from psycopg.types.json import Jsonb
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,_idempotency,lock_scope
from core.payment_terms import checked_terms

router=APIRouter(prefix='/api/v1',tags=['company payment terms'])

class Strict(BaseModel):model_config=ConfigDict(extra='forbid',strict=True)

class PaymentData(Strict):
    skonto_aktiv:bool
    skonto_prozent:str
    skonto_tage:int
    mahn_frist_tage:int
    mahn_gebuehr:str
    mahn_frist_tage_1:int
    mahn_frist_tage_2:int
    mahn_frist_tage_3:int
    mahn_gebuehr_1:str
    mahn_gebuehr_2:str
    mahn_gebuehr_3:str

    @model_validator(mode='after')
    def checked(self):
        checked_terms(self.model_dump());return self

class PaymentCommand(Strict):data:PaymentData
class PaymentView(Strict):
    tenant_id:str
    company_id:str
    revision:int
    updated_at:str|None
    data:PaymentData|dict


def _get(conn,ctx):
    row=conn.execute('SELECT revision,data,updated_at FROM payment_terms WHERE tenant_id=%s AND company_id=%s',_scope(ctx)).fetchone()
    return dict(tenant_id=str(ctx.tenant_id),company_id=str(ctx.company_id),revision=row['revision'] if row else 0,
                updated_at=row['updated_at'].isoformat() if row else None,data=row['data'] if row else {})


def _reply(view,ctx):
    try:
        checked=PaymentView.model_validate(view).model_dump()
        if (checked['tenant_id'],checked['company_id'])!=(str(ctx.tenant_id),str(ctx.company_id)):raise ValueError
        if checked['revision']==0:
            if checked['data']!={} or checked['updated_at'] is not None:raise ValueError
        else:
            if checked['revision']<1 or checked['updated_at'] is None or datetime.fromisoformat(checked['updated_at']).tzinfo is None:raise ValueError
            checked['data']=checked_terms(checked['data'])
    except (ValueError,TypeError):raise HTTPException(500,'Invalid stored payment terms') from None
    return JSONResponse(checked,headers={'ETag':f'"{checked["revision"]}"','Cache-Control':'no-store'})


@router.get('/payment-terms',response_model=PaymentView)
def payment_terms(request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request,permission_prefix='payment_terms')
        return _reply(_get(conn,ctx),ctx)


@router.put('/payment-terms',response_model=PaymentView)
def update_payment_terms(payload:PaymentCommand,request:Request,ctx:AuthContext=Depends(require_context),
                         if_match:str|None=Header(None),idempotency_key:str|None=Header(None)):
    if if_match is None:raise HTTPException(428,'If-Match required')
    if not re.fullmatch(r'"(0|[1-9][0-9]{0,18})"',if_match):raise HTTPException(400,'Invalid revision')
    rev=int(if_match[1:-1]);key=_idempotency(idempotency_key)
    if rev>=9223372036854775807:raise HTTPException(400,'Invalid revision')
    data=checked_terms(payload.data.model_dump())
    digest=sha256(json.dumps([rev,data],sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
    with request.app.state.db.connection() as conn:
        if ctx.role not in ('owner','admin'):raise HTTPException(403,'Payment terms write not allowed')
        _authorize(conn,ctx,request,write=True,permission_prefix='payment_terms')
        lock_scope(conn,ctx)
        prior=conn.execute('SELECT request_hash,response FROM payment_terms_commands WHERE tenant_id=%s AND company_id=%s AND actor_id=%s AND command_key=%s',(*_scope(ctx),ctx.user_id,key)).fetchone()
        if prior:
            if prior['request_hash']!=digest:raise HTTPException(409,'Idempotency key already used')
            return _reply(prior['response'],ctx)
        if _get(conn,ctx)['revision']!=rev:raise HTTPException(412,'Payment terms revision changed')
        if rev==0:conn.execute('INSERT INTO payment_terms(tenant_id,company_id,revision,data) VALUES(%s,%s,1,%s)',(*_scope(ctx),Jsonb(data)))
        else:conn.execute('UPDATE payment_terms SET revision=revision+1,data=%s,updated_at=clock_timestamp() WHERE tenant_id=%s AND company_id=%s',(Jsonb(data),*_scope(ctx)))
        result=_get(conn,ctx)
        conn.execute('INSERT INTO payment_terms_commands(tenant_id,company_id,actor_id,command_key,request_hash,response) VALUES(%s,%s,%s,%s,%s,%s)',(*_scope(ctx),ctx.user_id,key,digest,Jsonb(result)))
        return _reply(result,ctx)
