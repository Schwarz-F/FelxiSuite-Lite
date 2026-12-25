"""Scoped, revisioned sender identities. Metadata only, never provider credentials."""
from email.headerregistry import Address
from email.errors import HeaderParseError
from typing import Literal
from uuid import UUID
from fastapi import APIRouter,Depends,HTTPException,Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,Field,field_validator
from psycopg.errors import UniqueViolation
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,lock_scope

router=APIRouter(prefix="/api/v1",tags=["central sender identities"])
MAX_ACCOUNTS=50


class SenderData(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    label:str=Field(min_length=1,max_length=120)
    address:str=Field(min_length=3,max_length=320)
    scope:Literal["personal","company"]
    active:bool

    @field_validator("label","address")
    @classmethod
    def clean(cls,value,info):
        if any(ord(c)<32 or ord(c)==127 for c in value):raise ValueError("Invalid text")
        value=value.strip()
        value.encode("utf-8",errors="strict")
        if not value:raise ValueError("Required")
        if info.field_name=="address":
            try:
                addr=Address(addr_spec=value)
                if any(c.isspace() for c in value) or not addr.username or not addr.domain or addr.addr_spec!=value:raise ValueError
            except (ValueError, HeaderParseError):raise ValueError("Exactly one plain sender address required") from None
        return value


class SenderCommand(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    revision:int=Field(ge=0,lt=9223372036854775807)
    data:SenderData


class SenderBinding(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    id:str=Field(min_length=36,max_length=36)
    revision:int=Field(ge=1,lt=9223372036854775807)

    @field_validator("id")
    @classmethod
    def canonical(cls,value):
        ident=UUID(value)
        if not ident.int or str(ident)!=value:raise ValueError("Invalid sender identity")
        return value


def authorize(conn,ctx,request,*,write=False):
    _authorize(conn,ctx,request,permission_prefix="company_profile")
    _authorize(conn,ctx,request,write=write,permission_prefix="sender_accounts")
    conn.execute("SELECT set_config('sortware.mail_draft_actor',%s,true)",(str(ctx.user_id),))


def _dto(row,ctx=None,providers=None):
    try:
        data=SenderData.model_validate({k:row[k] for k in ("label","address","scope","active")}).model_dump()
        return {"id":str(row["id"]),"revision":row["revision"],**data,"authorization":providers.status(ctx,row) if providers is not None else "not_connected"}
    except (ValueError,TypeError,KeyError):raise HTTPException(409,"Invalid sender identity") from None


def visible(conn,ctx,*,active_only=False,providers=None):
    # The explicit predicate also protects test/maintenance connections whose
    # table ownership would otherwise bypass RLS.
    rows=conn.execute("""SELECT DISTINCT ON(id) id,revision,scope,label,address,active,owner_id
        FROM server_sender_accounts WHERE tenant_id=%s AND company_id=%s AND (scope='company' OR owner_id=%s)
        ORDER BY id,revision DESC LIMIT %s""",(*_scope(ctx),ctx.user_id,MAX_ACCOUNTS+1)).fetchall()
    if len(rows)>MAX_ACCOUNTS:raise HTTPException(409,"Sender identity limit exceeded")
    return sorted((_dto(r,ctx,providers) for r in rows if r["active"] or not active_only),key=lambda d:(d["label"].casefold(),d["id"]))


def _current(conn,ctx,ident):
    return conn.execute("""SELECT id,revision,scope,label,address,active,owner_id
        FROM server_sender_accounts WHERE tenant_id=%s AND company_id=%s AND id=%s
        AND (scope='company' OR owner_id=%s) ORDER BY revision DESC LIMIT 1""",(*_scope(ctx),ident,ctx.user_id)).fetchone()


def check_binding(conn,ctx,binding):
    if binding is None:return None
    row=_current(conn,ctx,UUID(binding.id))
    if not row or not row["active"] or row["revision"]!=binding.revision:
        raise HTTPException(409,"Sender no longer available at the selected revision")
    return binding.model_dump()


def _page(ctx,items):
    return {"tenant_id":ctx.tenant_id,"company_id":ctx.company_id,"actor_id":ctx.user_id,"items":items}


@router.get("/mail-sender-accounts")
def list_identities(request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        authorize(conn,ctx,request)
        data=_page(ctx,visible(conn,ctx,providers=request.app.state.mail_providers))
    return JSONResponse(data,headers={"Cache-Control":"no-store"})


@router.put("/mail-sender-accounts/{ident}")
def put_identity(ident:UUID,payload:SenderCommand,request:Request,ctx:AuthContext=Depends(require_context)):
    if not ident.int:raise HTTPException(422,"Invalid identity")
    data=payload.data.model_dump()
    with request.app.state.db.connection() as conn:
        authorize(conn,ctx,request,write=True)
        lock_scope(conn,ctx)
        current=_current(conn,ctx,ident)
        previous=current["revision"] if current else 0
        if previous!=payload.revision:
            if current and previous==payload.revision+1 and all(current[k]==v for k,v in data.items()):
                return JSONResponse(_page(ctx,[_dto(current,ctx,request.app.state.mail_providers)]),headers={"Cache-Control":"no-store"})
            raise HTTPException(412,"Sender identity revision changed")
        if current and current["scope"]!=data["scope"]:
            raise HTTPException(409,"Sender scope immutable; create a separate identity")
        rows=visible(conn,ctx)
        # Shared and personally visible identities cannot grow without bound.
        # Reserve separate capacity per scope, so another user's private usage
        # can never push the shared list beyond the read bound.
        if not current and sum(r["scope"]==data["scope"] for r in rows)>=MAX_ACCOUNTS//2:
            raise HTTPException(409,"Sender identity limit exceeded")
        if data["active"] and any(r["id"]!=str(ident) and r["scope"]==data["scope"] and r["active"] and r["address"].casefold()==data["address"].casefold() for r in rows):
            raise HTTPException(409,"Active sender identity already exists")
        try:
            row=conn.execute("""INSERT INTO server_sender_accounts(tenant_id,company_id,id,revision,owner_id,scope,label,address,active)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id,revision,scope,label,address,active""",
                (*_scope(ctx),ident,payload.revision+1,current["owner_id"] if current else ctx.user_id,
                 data["scope"],data["label"],data["address"],data["active"])).fetchone()
        except UniqueViolation:raise HTTPException(409,"Sender identity conflict") from None
        result=_page(ctx,[_dto(row,ctx,request.app.state.mail_providers)])
    return JSONResponse(result,headers={"Cache-Control":"no-store"})

class ProbeCommand(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    revision:int=Field(ge=1,lt=9223372036854775807)


@router.post("/mail-sender-accounts/{ident}/probe")
def probe_identity(ident:UUID,payload:ProbeCommand,request:Request,ctx:AuthContext=Depends(require_context)):
    from server.mail_providers import smtp_probe
    registry=request.app.state.mail_providers
    with request.app.state.db.connection() as conn:
        authorize(conn,ctx,request,write=True)
        row=_current(conn,ctx,ident)
        if not row or not row["active"] or row["revision"]!=payload.revision:raise HTTPException(409,"Sender identity changed")
        provider=registry.find(ctx,row)
        if provider is None:raise HTTPException(409,"No operator provisioned SMTP provider for this revision")
    if not registry.begin(provider):raise HTTPException(429,"Probe already running or rate limited")
    authenticated=False
    try:
        success=smtp_probe(provider)
        # Never keep a database transaction or company lock open during TLS.
        # Reauthorize and recheck the exact revision after the operation.
        with request.app.state.db.connection() as conn:
            authorize(conn,ctx,request,write=True)
            row=_current(conn,ctx,ident)
            if registry.find(ctx,row) is not provider:raise HTTPException(409,"Sender identity changed")
            if not success:raise HTTPException(422,"SMTP authentication not confirmed")
        authenticated=True
        registry.finish(provider,True)
        return JSONResponse(_page(ctx,[_dto(row,ctx,registry)]),headers={"Cache-Control":"no-store"})
    finally:
        if not authenticated:registry.finish(provider,False)
