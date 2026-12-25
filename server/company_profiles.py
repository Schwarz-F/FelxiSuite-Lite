"""Explicit scoped company profile and bounded member metadata API."""
from hashlib import sha256
import json,re
from typing import Literal
from fastapi import APIRouter,Depends,Header,HTTPException,Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,Field,field_validator
from psycopg.types.json import Jsonb
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,_idempotency,lock_scope

router=APIRouter(prefix="/api/v1",tags=["company configuration"])

class Strict(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)

class CompanyData(Strict):
    name:str=Field(min_length=1,max_length=500)
    adresse_zeilen:list[str]=Field(max_length=20)
    kontakt:str=Field(max_length=500)
    email:str=Field(max_length=500)
    telefon:str=Field(max_length=500)
    ustid:str=Field(max_length=160)
    steuernummer:str=Field(max_length=160)
    footer:str=Field(max_length=8000)

    @field_validator("name","kontakt","email","telefon","ustid","steuernummer","footer")
    @classmethod
    def text(cls,value,info):
        value=value.strip()
        if "\x00" in value or (info.field_name=="name" and not value) or any(ord(c)<32 and c not in ("\n","\t") for c in value):raise ValueError("Invalid text")
        if info.field_name!="footer" and any(c in value for c in "\n\t"):raise ValueError("Single line required")
        value.encode("utf-8",errors="strict")
        return value

    @field_validator("adresse_zeilen")
    @classmethod
    def address(cls,values):
        result=[]
        for value in values:
            value=value.strip()
            if not value or len(value)>500 or any(ord(c)<32 for c in value):raise ValueError("Invalid address line")
            value.encode("utf-8",errors="strict");result.append(value)
        return result

class CompanyCommand(Strict):
    data:CompanyData

class CompanyView(Strict):
    tenant_id:str
    company_id:str
    profile_name:str
    revision:int
    data:CompanyData|dict

class UserRow(Strict):
    id:str
    username:str
    display_name:str
    role:Literal["owner","admin","editor","viewer"]
    enabled:bool

class UserPage(Strict):
    tenant_id:str
    company_id:str
    users:list[UserRow]
    truncated:bool

def _get(conn,ctx):
    row=conn.execute("""SELECT c.name AS profile_name,p.revision,p.data FROM companies c
        LEFT JOIN company_profiles p ON p.tenant_id=c.tenant_id AND p.company_id=c.id
        WHERE c.tenant_id=%s AND c.id=%s""",_scope(ctx)).fetchone()
    if not row:raise HTTPException(404,"Company not found")
    return {"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"profile_name":row["profile_name"],
            "revision":row["revision"] or 0,"data":row["data"] or {}}

def _reply(view):
    # The database may contain an old/corrupt record or command receipt.
    # Only the reviewed typed schema may cross the API boundary.
    try:
        checked=CompanyView.model_validate(view).model_dump()
        if checked["revision"]>0:
            checked["data"]=CompanyData.model_validate(checked["data"]).model_dump()
        elif checked["revision"]!=0 or checked["data"]!={}:raise ValueError("Invalid empty profile")
    except (ValueError,TypeError):raise HTTPException(500,"Invalid stored company profile") from None
    return JSONResponse(checked,headers={"ETag":'"'+str(checked["revision"])+'"',"Cache-Control":"no-store"})

@router.get("/company-profile",response_model=CompanyView)
def get_profile(request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request,permission_prefix="company_profile")
        return _reply(_get(conn,ctx))

@router.put("/company-profile",response_model=CompanyView)
def put_profile(payload:CompanyCommand,request:Request,ctx:AuthContext=Depends(require_context),
                if_match:str|None=Header(None),idempotency_key:str|None=Header(None)):
    if if_match is None:raise HTTPException(428,"If-Match required")
    if not re.fullmatch(r'"(0|[1-9][0-9]{0,18})"',if_match):raise HTTPException(400,"Invalid revision")
    rev=int(if_match[1:-1]);key=_idempotency(idempotency_key)
    if rev>=9223372036854775807:raise HTTPException(400,"Invalid revision")
    data=payload.data.model_dump()
    digest=sha256(json.dumps([rev,data],sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()).hexdigest()
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request,write=True,permission_prefix="company_profile")
        lock_scope(conn,ctx)
        prior=conn.execute("SELECT request_hash,response FROM company_profile_commands WHERE tenant_id=%s AND company_id=%s AND actor_id=%s AND command_key=%s",(*_scope(ctx),ctx.user_id,key)).fetchone()
        if prior:
            if prior["request_hash"]!=digest:raise HTTPException(409,"Idempotency key already used")
            return _reply(prior["response"])
        current=_get(conn,ctx)
        if current["revision"]!=rev:raise HTTPException(412,"Company profile revision changed")
        if rev==0:
            conn.execute("INSERT INTO company_profiles(tenant_id,company_id,revision,data) VALUES(%s,%s,1,%s)",(*_scope(ctx),Jsonb(data)))
        else:
            conn.execute("UPDATE company_profiles SET revision=revision+1,data=%s,updated_at=clock_timestamp() WHERE tenant_id=%s AND company_id=%s",(Jsonb(data),*_scope(ctx)))
        result=_get(conn,ctx)
        conn.execute("INSERT INTO company_profile_commands(tenant_id,company_id,actor_id,command_key,request_hash,response) VALUES(%s,%s,%s,%s,%s,%s)",(*_scope(ctx),ctx.user_id,key,digest,Jsonb(result)))
        return _reply(result)

@router.get("/company-users",response_model=UserPage)
def company_users(request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request,permission_prefix="company_users")
        rows=conn.execute("""SELECT u.id,u.username,u.display_name,u.enabled,m.role FROM memberships m
            JOIN server_users u ON u.id=m.user_id WHERE m.tenant_id=%s AND m.company_id=%s
            ORDER BY u.username,u.id LIMIT 2001""",_scope(ctx)).fetchall()
        return {"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"users":[{**r,"id":str(r["id"])} for r in rows[:2000]],"truncated":len(rows)>2000}
