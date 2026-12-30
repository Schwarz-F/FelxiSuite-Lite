"""Ordinary contract drafts; scoped customer/company and optional order provenance."""
from hashlib import sha256
import json,re
from uuid import UUID
from fastapi import APIRouter,Depends,Header,HTTPException,Query,Request
from fastapi.responses import JSONResponse,Response
from pydantic import BaseModel,ConfigDict,model_validator
from psycopg.types.json import Jsonb
from core.contract_draft_fields import checked_command,checked_snapshot,build_snapshot
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,lock_scope
from server.orders import _master
from server.company_profiles import _get as company_get,CompanyData,document_company_data
from server.document_issuer import capture,validate as validate_issuer
from server.followup_drafts import _parent

router=APIRouter(prefix="/api/v1/contract-drafts",tags=["ordinary contract drafts"])

class Strict(BaseModel):model_config=ConfigDict(extra="forbid",strict=True)
class ContractCommand(Strict):
    data:dict
    @model_validator(mode="after")
    def checked(self):checked_command(self.data);return self


def _auth(conn,ctx,request,*,write=False):
    _authorize(conn,ctx,request,permission_prefix="contract_drafts",write=write)
    for permission in ("order_draft","company_profile","resource"):_authorize(conn,ctx,request,permission_prefix=permission)
    if write:
        _authorize(conn,ctx,request,permission_prefix="order_draft",write=True)


def _source(conn,ctx,request,command):
    ref=command["source_order"]
    if ref is None:return None
    if not request.app.state.db.config.internal_order_pilot:raise HTTPException(422,"Internal order provenance unavailable")
    _authorize(conn,ctx,request,permission_prefix="confirmed_order")
    parent=_parent(conn,ctx,UUID(ref["id"]),ref["revision"])
    snapshot=parent["snapshot"]
    if snapshot.get("customer_id")!=command["customer_id"]:raise HTTPException(409,"Contract and source order customer differ")
    return {**ref,"number":parent["number"]}


def _dto(ctx,row):
    data=row["data"]
    try:
        checked_snapshot(data)
        CompanyData.model_validate(data["company_profile_snapshot"])
        validate_issuer(data["issuer"])
        source=data["source_order"]
        if str(row["customer_id"])!=data["customer_id"] or (str(row["source_order_id"]) if row["source_order_id"] else None)!=(source["id"] if source else None):raise ValueError
    except (ValueError,TypeError,KeyError,AttributeError):raise HTTPException(409,"Invalid stored contract draft") from None
    return {"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"id":str(row["id"]),"revision":row["revision"],"data":data}


def _get(conn,ctx,ident,revision=None):
    where="AND revision=%s" if revision is not None else ""
    args=(*_scope(ctx),ident,revision) if revision is not None else (*_scope(ctx),ident)
    return conn.execute("SELECT id,revision,customer_id,source_order_id,data FROM contract_draft_versions WHERE tenant_id=%s AND company_id=%s AND id=%s "+where+" ORDER BY revision DESC LIMIT 1",args).fetchone()


def _reply(ctx,row):return JSONResponse(_dto(ctx,row),headers={"Cache-Control":"no-store","ETag":f'"{row["revision"]}"'})


@router.get("")
def list_drafts(request:Request,after:UUID|None=None,limit:int=Query(100,ge=1,le=500),ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request)
        where=" AND id>%s" if after is not None else "";args=(*_scope(ctx),after,limit+1) if after is not None else (*_scope(ctx),limit+1)
        rows=conn.execute("SELECT DISTINCT ON (id) id,revision,customer_id,source_order_id,data FROM contract_draft_versions WHERE tenant_id=%s AND company_id=%s"+where+" ORDER BY id,revision DESC LIMIT %s",args).fetchall()
        return JSONResponse({"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"items":[_dto(ctx,r) for r in rows[:limit]],"next_cursor":str(rows[limit-1]["id"]) if len(rows)>limit else None},headers={"Cache-Control":"no-store"})


@router.get("/{ident}")
def read_draft(ident:UUID,request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request);row=_get(conn,ctx,ident)
        if not row:raise HTTPException(404,"Contract draft unavailable")
        return _reply(ctx,row)


@router.put("/{ident}")
def save_draft(ident:UUID,payload:ContractCommand,request:Request,ctx:AuthContext=Depends(require_context),if_match:str|None=Header(None),idempotency_key:str|None=Header(None)):
    if if_match is None:raise HTTPException(428,"If-Match required")
    if not re.fullmatch(r'"(0|[1-9][0-9]{0,18})"',if_match):raise HTTPException(400,"Invalid revision")
    revision=int(if_match[1:-1])
    try:
        operation=UUID(idempotency_key or "")
        if not ident.int or not operation.int or revision>=2**63-1:raise ValueError
    except (ValueError,TypeError):raise HTTPException(400,"Invalid contract/operation/revision") from None
    command=checked_command(payload.data)
    fingerprint=sha256(json.dumps([str(ident),revision,command],ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request,write=True);lock_scope(conn,ctx)
        prior=conn.execute("SELECT * FROM contract_draft_commands WHERE tenant_id=%s AND company_id=%s AND operation_id=%s",(*_scope(ctx),operation)).fetchone()
        if prior:
            if str(prior["actor_id"])!=str(ctx.user_id) or prior["request_sha256"]!=fingerprint or prior["draft_id"]!=ident:raise HTTPException(409,"Contract draft operation conflict")
            return _reply(ctx,_get(conn,ctx,ident,prior["draft_revision"]))
        old=_get(conn,ctx,ident)
        if (old["revision"] if old else 0)!=revision:raise HTTPException(412,"Contract draft revision changed")
        if old is None and ident.version!=4:raise HTTPException(422,"New contract draft UUIDv4 required")
        customer=_master(conn,ctx,"customers",command["customer_id"],command["customer_revision"])
        if customer.get("archiviert") is True:raise HTTPException(422,"Archived customer unavailable")
        profile=company_get(conn,ctx)
        if profile["revision"]!=command["company_revision"]:raise HTTPException(412,"Company profile revision changed")
        try:company=document_company_data(profile["data"])
        except (ValueError,KeyError,TypeError):raise HTTPException(422,"Valid company profile required") from None
        source=_source(conn,ctx,request,command)
        if old:
            previous=_dto(ctx,old)["data"]
            if previous["typ"]!=command["typ"] or previous["source_order"]!=source:raise HTTPException(409,"Contract kind or source reference cannot change")
            issuer=previous["issuer"]
        else:issuer=capture(conn,ctx)
        data=build_snapshot(command,customer,company,issuer,source)
        conn.execute("INSERT INTO contract_draft_versions(tenant_id,company_id,id,revision,customer_id,source_order_id,actor_id,data) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",(*_scope(ctx),ident,revision+1,command["customer_id"],source["id"] if source else None,ctx.user_id,Jsonb(data)))
        conn.execute("INSERT INTO contract_draft_commands(tenant_id,company_id,operation_id,actor_id,draft_id,draft_revision,request_sha256) VALUES(%s,%s,%s,%s,%s,%s,%s)",(*_scope(ctx),operation,ctx.user_id,ident,revision+1,fingerprint))
        return _reply(ctx,_get(conn,ctx,ident,revision+1))

preview_router=APIRouter(prefix="/api/v1/contract-drafts",tags=["contract draft preview"])
@preview_router.get("/{ident}/preview",response_class=Response,responses={200:{"content":{"application/pdf":{}}}})
def preview(ident:UUID,request:Request,if_match:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    if not request.app.state.db.config.document_design_pilot:raise HTTPException(404,"Contract design preview unavailable")
    if if_match is None:raise HTTPException(428,"If-Match required")
    if not re.fullmatch(r'"[1-9][0-9]{0,18}"',if_match) or int(if_match[1:-1])>=2**63:raise HTTPException(400,"Invalid revision")
    revision=int(if_match[1:-1])
    from server.document_designs import resolve_binding_snapshot,_binding_rows
    from core.contract_draft_fields import CONTRACT_CODES as CODES
    from server.design_render_process import render_bound_contract_preview,RenderBusy,RenderUnavailable
    with request.app.state.db.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ");_auth(conn,ctx,request)
        row=_get(conn,ctx,ident)
        if row is None:raise HTTPException(404,"Contract draft unavailable")
        if row["revision"]!=revision:raise HTTPException(412,"Contract draft revision changed")
        record=_dto(ctx,row);data=record["data"];code=CODES[data["typ"]]
        resolved=resolve_binding_snapshot(conn,ctx,code)
        if not resolved["binding"]["revision"]:raise HTTPException(409,"Exact central contract design binding required")
    try:pdf=render_bound_contract_preview(data,resolved)
    except RenderBusy:raise HTTPException(503,"Preview renderer busy") from None
    except (RenderUnavailable,ValueError,TypeError,KeyError,ArithmeticError):raise HTTPException(422,"Complete contract draft preview cannot be rendered") from None
    except ImportError:raise HTTPException(503,"Preview renderer unavailable") from None
    with request.app.state.db.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ");_auth(conn,ctx,request)
        row=_get(conn,ctx,ident)
        binding=_binding_rows(conn,ctx).get(code)
        if row is None or row["revision"]!=revision or (binding["revision"] if binding else 0)!=resolved["binding"]["revision"]:raise HTTPException(412,"Contract draft or design changed while rendering")
    return Response(pdf,media_type="application/pdf",headers={"Cache-Control":"no-store","ETag":f'"{revision}"',"X-Draft-Id":str(ident),"X-Company-Profile-Revision":str(data["company_profile_revision"]),"X-Content-SHA256":sha256(pdf).hexdigest(),"X-Tenant-Id":ctx.tenant_id,"X-Company-Id":ctx.company_id,"X-Followup-Kind":code,"Content-Disposition":'inline; filename="Vertragsentwurf.pdf"',"X-Preview-Render":"central","X-Design-Binding-Revision":str(resolved["binding"]["revision"]),"X-Template-SHA256":resolved["template"]["sha256"],"X-Output-SHA256":resolved["output"]["sha256"]})
