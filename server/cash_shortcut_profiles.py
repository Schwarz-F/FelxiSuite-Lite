"""Versioned company-scoped native POS shortcut configuration."""
from hashlib import sha256
import json,re
from uuid import UUID
from fastapi import APIRouter,Depends,Header,HTTPException,Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,model_validator
from psycopg.types.json import Jsonb
from core.cash_shortcut_profiles import checked_config,standard_config
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,lock_scope

router=APIRouter(prefix="/api/v1/cash-shortcut-profiles",tags=["cash shortcut configuration"])

class Command(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    data:dict
    @model_validator(mode="after")
    def validated(self):
        checked_config(self.data)
        return self

def _auth(conn,ctx,request,write=False):
    if write and ctx.role not in ("owner","admin"):raise HTTPException(403,"Shortcut configuration requires administrator")
    _authorize(conn,ctx,request,write=write,permission_prefix="cash_shortcut_profiles")

def _latest(conn,ctx):
    return conn.execute("SELECT * FROM cash_shortcut_profile_versions WHERE tenant_id=%s AND company_id=%s ORDER BY revision DESC LIMIT 1",_scope(ctx)).fetchone()

def _reply(ctx,row):
    try:
        data=checked_config(row["data"]) if row else standard_config()
        revision=row["revision"] if row else 0
    except (TypeError,ValueError,KeyError):raise HTTPException(409,"Invalid stored shortcut profiles") from None
    return JSONResponse({"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"revision":revision,"data":data},headers={"Cache-Control":"no-store","ETag":f'"{revision}"'})

@router.get("")
def get_config(request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request)
        return _reply(ctx,_latest(conn,ctx))

@router.put("")
def save_config(payload:Command,request:Request,ctx:AuthContext=Depends(require_context),if_match:str|None=Header(None),idempotency_key:str|None=Header(None)):
    if if_match is None:raise HTTPException(428,"If-Match required")
    if not re.fullmatch(r'"(0|[1-9][0-9]{0,18})"',if_match):raise HTTPException(400,"Invalid revision")
    revision=int(if_match[1:-1])
    try:
        operation=UUID(idempotency_key or "")
        if operation.version!=4 or revision>=2**63-1:raise ValueError
    except (ValueError,TypeError):raise HTTPException(400,"Invalid operation/revision") from None
    data=checked_config(payload.data)
    digest=sha256(json.dumps([revision,data],ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request,True);lock_scope(conn,ctx)
        prior=conn.execute("SELECT * FROM cash_shortcut_profile_versions WHERE tenant_id=%s AND company_id=%s AND operation_id=%s",(*_scope(ctx),operation)).fetchone()
        if prior:
            if str(prior["actor_id"])!=str(ctx.user_id) or prior["request_sha256"]!=digest:raise HTTPException(409,"Shortcut operation conflict")
            return _reply(ctx,prior)
        old=_latest(conn,ctx)
        if (old["revision"] if old else 0)!=revision:raise HTTPException(412,"Shortcut revision changed")
        row=conn.execute("INSERT INTO cash_shortcut_profile_versions(tenant_id,company_id,revision,data,actor_id,operation_id,request_sha256) VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING *",(*_scope(ctx),revision+1,Jsonb(data),ctx.user_id,operation,digest)).fetchone()
        return _reply(ctx,row)
