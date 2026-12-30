"""Opt-in company employee directory. No payroll or user-account linkage."""
from hashlib import sha256
import json
from uuid import UUID
from typing import Literal
from fastapi import APIRouter,Depends,Header,HTTPException,Query,Request
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from psycopg.types.json import Jsonb
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,lock_scope

router=APIRouter(prefix="/api/v1/personal-master",tags=["employee master"])


class EmployeeData(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    vorname:str=Field(max_length=160)
    nachname:str=Field(max_length=160)
    anrede:Literal["","Herr","Frau","Divers"]=""
    position:str=Field(default="",max_length=160)
    abteilung:str=Field(default="",max_length=160)
    telefon:str=Field(default="",max_length=100)
    email:str=Field(default="",max_length=254)
    aktiv:bool=True
    @field_validator("vorname","nachname","position","abteilung","telefon","email")
    @classmethod
    def clean(cls,value):
        if any(ord(c)<32 or ord(c)==127 for c in value):raise ValueError("Invalid employee text")
        value.encode("utf-8");return value.strip()
    @model_validator(mode="after")
    def named(self):
        if not (self.vorname or self.nachname):raise ValueError("Employee name required")
        return self

class Command(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    operation_id:str
    revision:int=Field(ge=0,le=9223372036854775806)
    data:EmployeeData


def _id(raw):
    try:
        ident=UUID(raw)
        if not ident.int or str(ident)!=raw:raise ValueError
        return str(ident)
    except (ValueError,TypeError,AttributeError):raise HTTPException(422,"Invalid employee identity") from None


def _auth(conn,ctx,request,write=False):
    if ctx.role not in ("owner","admin"):raise HTTPException(403,"Employee master permission denied")
    _authorize(conn,ctx,request,write=write,permission_prefix="personal_master")


def _dto(ctx,row):return {"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"id":str(row["id"]),"persnr":row["persnr"],"revision":row["revision"],"data":row["data"]}

@router.get("")
def list_employees(request:Request,ctx:AuthContext=Depends(require_context),after:str|None=None,limit:int=Query(100,ge=1,le=500)):
    cursor=_id(after) if after is not None else None
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request);where=" AND id>%s" if cursor else "";args=(*_scope(ctx),cursor,limit+1) if cursor else (*_scope(ctx),limit+1)
        rows=conn.execute("SELECT id,persnr,revision,data FROM personal_master WHERE tenant_id=%s AND company_id=%s"+where+" ORDER BY id LIMIT %s",args).fetchall()
        return {"items":[_dto(ctx,row) for row in rows[:limit]],"next_cursor":str(rows[limit-1]["id"]) if len(rows)>limit else None}

@router.get("/{ident}")
def get_employee(ident:str,request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request);row=conn.execute("SELECT id,persnr,revision,data FROM personal_master WHERE tenant_id=%s AND company_id=%s AND id=%s",(*_scope(ctx),_id(ident))).fetchone()
        if row is None:raise HTTPException(404,"Employee unavailable")
        return _dto(ctx,row)

@router.put("/{ident}")
def save_employee(ident:str,payload:Command,request:Request,ctx:AuthContext=Depends(require_context),idempotency_key:str=Header(alias="Idempotency-Key")):
    ident=_id(ident);key=_id(payload.operation_id)
    if _id(idempotency_key)!=key or (payload.revision==0 and UUID(ident).version!=4):raise HTTPException(422,"Employee operation invalid")
    data=payload.data.model_dump();fingerprint=sha256(json.dumps([ident,payload.revision,data],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request,write=True);lock_scope(conn,ctx)
        prior=conn.execute("SELECT actor_id,fingerprint,response FROM personal_master_commands WHERE tenant_id=%s AND company_id=%s AND operation_id=%s",(*_scope(ctx),key)).fetchone()
        if prior:
            if str(prior["actor_id"])!=str(ctx.user_id) or prior["fingerprint"]!=fingerprint:raise HTTPException(409,"Employee operation conflict")
            return prior["response"]
        row=conn.execute("SELECT revision FROM personal_master WHERE tenant_id=%s AND company_id=%s AND id=%s FOR UPDATE",(*_scope(ctx),ident)).fetchone()
        if (row is None and payload.revision!=0) or (row is not None and row["revision"]!=payload.revision):raise HTTPException(412,"Employee revision changed")
        record=conn.execute("""INSERT INTO personal_master(tenant_id,company_id,id,persnr,revision,data) VALUES(%s,%s,%s,%s,%s,%s)
            ON CONFLICT(tenant_id,company_id,id) DO UPDATE SET revision=EXCLUDED.revision,data=EXCLUDED.data RETURNING id,persnr,revision,data""",(*_scope(ctx),ident,"MA-S-"+ident,payload.revision+1,Jsonb(data))).fetchone()
        result=_dto(ctx,record)
        conn.execute("INSERT INTO personal_master_commands(tenant_id,company_id,operation_id,actor_id,employee_id,fingerprint,response) VALUES(%s,%s,%s,%s,%s,%s,%s)",(*_scope(ctx),key,ctx.user_id,ident,fingerprint,Jsonb(result)))
        return result
