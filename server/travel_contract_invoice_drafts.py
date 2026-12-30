"""Regular explicit Rechnung calculation; distinct nonbinding linked draft only."""
from hashlib import sha256
import json,re
from uuid import UUID
from fastapi import APIRouter,Depends,Header,HTTPException,Query,Request
from fastapi.responses import JSONResponse,Response
from pydantic import BaseModel,ConfigDict,model_validator
from psycopg.types.json import Jsonb
from core.contract_draft_fields import CUSTOMER_FIELDS
from core.travel_contract_draft_fields import plan_hash
from core.travel_contract_invoice_fields import checked_command,checked_snapshot,build_snapshot
from server.auth import AuthContext,require_context
from server.resources import _scope,lock_scope
from server.travel_contract_drafts import _auth as contract_auth,_get as contract_get,_dto as contract_dto
from server.travel_drafts import _get as travel_get
from server.invoice_drafts import _auth as invoice_auth,_extended_snapshot
from server.company_profiles import _get as company_get,document_company_data
from server.document_issuer import capture
from server.orders import _master

router=APIRouter(prefix="/api/v1/travel-contract-invoice-drafts",tags=["linked travel contract invoice drafts"])


class Command(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    data:dict
    @model_validator(mode="after")
    def checked(self):checked_command(self.data);return self


def _auth(conn,ctx,request,write=False):
    contract_auth(conn,ctx,request,write=write);invoice_auth(conn,ctx,request,write=write)


def _get(conn,ctx,ident,revision=None):
    where=" AND revision=%s" if revision is not None else ""
    args=(*_scope(ctx),ident,revision) if revision is not None else (*_scope(ctx),ident)
    return conn.execute("SELECT id,revision,source_contract_id,source_contract_revision,customer_id,data FROM travel_contract_invoice_draft_versions WHERE tenant_id=%s AND company_id=%s AND id=%s"+where+" ORDER BY revision DESC LIMIT 1",args).fetchone()


def _dto(ctx,row):
    try:
        data=checked_snapshot(row["data"])
        if (str(row["source_contract_id"]),row["source_contract_revision"],str(row["customer_id"]))!=(data["source_contract"]["id"],data["source_contract"]["revision"],data["customer_id"]):raise ValueError
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):raise HTTPException(409,"Stored linked invoice draft invalid") from None
    return {"tenant_id":ctx.tenant_id,"company_id":ctx.company_id,"id":str(row["id"]),"revision":row["revision"],"data":data}


def _reply(ctx,row):
    return JSONResponse(_dto(ctx,row),headers={"Cache-Control":"no-store","ETag":f'"{row["revision"]}"'})


def _source(conn,ctx,command):
    source=command["source_contract"];row=contract_get(conn,ctx,UUID(source["id"]))
    if not row:raise HTTPException(404,"Linked travel contract unavailable")
    if row["revision"]!=source["revision"]:raise HTTPException(412,"Linked travel contract revision changed")
    data=contract_dto(ctx,row)["data"]
    plan=data["source_travel"];current=travel_get(conn,ctx,UUID(plan["id"]))
    if current is None or current["revision"]!=plan["revision"]:raise HTTPException(412,"Linked travel planning changed; prepare a new contract draft")
    if (command["customer_revision"],command["company_revision"])!=(data["customer_revision"],data["company_profile_revision"]):raise HTTPException(412,"Linked customer/company revision changed")
    return data


@router.get("")
def list_drafts(request:Request,after:UUID|None=None,limit:int=Query(2,ge=1,le=2),ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request)
        where=" AND id>%s" if after is not None else "";args=(*_scope(ctx),after,limit+1) if after is not None else (*_scope(ctx),limit+1)
        rows=conn.execute("SELECT DISTINCT ON (id) id,revision,source_contract_id,source_contract_revision,customer_id,data FROM travel_contract_invoice_draft_versions WHERE tenant_id=%s AND company_id=%s"+where+" ORDER BY id,revision DESC LIMIT %s",args).fetchall()
        return JSONResponse({"tenant_id":ctx.tenant_id,"company_id":ctx.company_id,"items":[_dto(ctx,r) for r in rows[:limit]],"next_cursor":str(rows[limit-1]["id"]) if len(rows)>limit else None},headers={"Cache-Control":"no-store"})


@router.get("/source/{ident}")
def source_readiness(ident:UUID,request:Request,if_match:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    if if_match is None:raise HTTPException(428,"If-Match required")
    if if_match!='"1"':raise HTTPException(412,"Linked travel contract revision changed")
    with request.app.state.db.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ");_auth(conn,ctx,request)
        row=contract_get(conn,ctx,ident)
        if not row:raise HTTPException(404,"Linked travel contract unavailable")
        contract=contract_dto(ctx,row)["data"];plan=contract["source_travel"];missing=[]
        current=travel_get(conn,ctx,UUID(plan["id"]))
        if current is None or current["revision"]!=plan["revision"]:missing.append("Reiseplanung wurde geändert; neuen Reisevertragsentwurf vorbereiten")
        try:
            customer=_master(conn,ctx,"customers",contract["customer_id"],contract["customer_revision"])
            if customer.get("archiviert") or {k:customer[k] for k in CUSTOMER_FIELDS if k in customer}!=contract["plan_snapshot"]["customer_snapshot"]:missing.append("Kundenstammdaten in der Reiseplanung aktualisieren")
        except HTTPException as e:
            if e.status_code not in (404,409,412,422):raise
            missing.append("Kundenstammdaten in der Reiseplanung aktualisieren")
        profile=company_get(conn,ctx)
        if profile["revision"]!=contract["company_profile_revision"]:missing.append("Firmenprofil in der Reiseplanung aktualisieren")
        else:
            try:valid=document_company_data(profile["data"])==contract["plan_snapshot"]["company_profile_snapshot"]
            except (ValueError,TypeError,KeyError):valid=False
            if not valid:missing.append("Firmenprofil in der Reiseplanung aktualisieren")
        existing=conn.execute("SELECT id FROM travel_contract_invoice_draft_versions WHERE tenant_id=%s AND company_id=%s AND source_contract_id=%s AND revision=1",(*_scope(ctx),ident)).fetchone()
        return JSONResponse({"tenant_id":ctx.tenant_id,"company_id":ctx.company_id,"source_contract":{"id":str(ident),"revision":row["revision"]},"source_contract_sha256":plan_hash(contract),"ready":not missing,"missing":missing,"existing_id":str(existing["id"]) if existing else None},headers={"Cache-Control":"no-store"})


@router.get("/{ident}")
def read_draft(ident:UUID,request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request);row=_get(conn,ctx,ident)
        if not row:raise HTTPException(404,"Linked invoice draft unavailable")
        return _reply(ctx,row)


@router.put("/{ident}")
def save_draft(ident:UUID,payload:Command,request:Request,if_match:str|None=Header(None),idempotency_key:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    if if_match is None:raise HTTPException(428,"If-Match required")
    if not re.fullmatch(r'"(0|[1-9][0-9]{0,18})"',if_match) or int(if_match[1:-1])>=2**63-1:raise HTTPException(400,"Invalid revision")
    revision=int(if_match[1:-1])
    try:
        operation=UUID(idempotency_key or "")
        if ident.version!=4 or operation.version!=4:raise ValueError
    except (ValueError,TypeError):raise HTTPException(400,"UUIDv4 identifiers required") from None
    command=checked_command(payload.data)
    digest=sha256(json.dumps([str(ident),revision,command],ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request,write=True);lock_scope(conn,ctx)
        prior=conn.execute("SELECT * FROM travel_contract_invoice_draft_commands WHERE tenant_id=%s AND company_id=%s AND operation_id=%s",(*_scope(ctx),operation)).fetchone()
        if prior:
            if prior["draft_id"]!=ident or str(prior["actor_id"])!=str(ctx.user_id) or str(prior["request_sha256"]).strip()!=digest:raise HTTPException(409,"Linked invoice draft operation conflict")
            return _reply(ctx,_get(conn,ctx,ident,prior["draft_revision"]))
        old=_get(conn,ctx,ident)
        if (old["revision"] if old else 0)!=revision:raise HTTPException(412,"Linked invoice draft revision changed")
        source=command["source_contract"]
        if old:
            previous=_dto(ctx,old)["data"]
            if previous["source_contract"]!=source:raise HTTPException(409,"Linked invoice source immutable")
        else:
            if conn.execute("SELECT 1 FROM travel_contract_invoice_draft_versions WHERE tenant_id=%s AND company_id=%s AND source_contract_id=%s",(*_scope(ctx),source["id"])).fetchone():raise HTTPException(409,"Linked contract already has a draft invoice")
            # Scope all actual document identities accessible under the same pilot.
            tables=["order_drafts","invoice_drafts","followup_drafts","travel_draft_versions","contract_draft_versions","travel_contract_draft_links"]
            if request.app.state.db.config.creditor_invoice_drafts_pilot:tables.append("creditor_invoice_draft_versions")
            for table in tables:
                if conn.execute("SELECT 1 FROM "+table+" WHERE tenant_id=%s AND company_id=%s AND id=%s",(*_scope(ctx),ident)).fetchone():raise HTTPException(409,"Existing document identity")
            if conn.execute("SELECT 1 FROM document_number_allocations WHERE tenant_id=%s AND company_id=%s AND record_id=%s",(*_scope(ctx),ident)).fetchone():raise HTTPException(409,"Numbered document identity")
        contract=_source(conn,ctx,command)
        profile=company_get(conn,ctx)
        if profile["revision"]!=command["company_revision"]:raise HTTPException(412,"Company profile changed; review linked source")
        company=document_company_data(profile["data"])
        ordinary={"customer_id":contract["customer_id"],"customer_revision":command["customer_revision"],"lines":command["lines"],"note":command["note"],"calculation_version":2}
        actual=_extended_snapshot(conn,ctx,ordinary)
        current_customer=_master(conn,ctx,"customers",contract["customer_id"],command["customer_revision"])
        customer={k:current_customer[k] for k in CUSTOMER_FIELDS if k in current_customer}
        # Validate the current exact master values, not just identifiers.
        try:
            data=build_snapshot(command,contract,customer,company,actual["lines"],previous["issuer"] if old else capture(conn,ctx))
        except (ValueError,TypeError,KeyError,ArithmeticError):raise HTTPException(422,"Explicit linked invoice calculation or source invalid") from None
        conn.execute("""INSERT INTO travel_contract_invoice_draft_versions(tenant_id,company_id,id,revision,source_contract_id,source_contract_revision,customer_id,actor_id,data)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",(*_scope(ctx),ident,revision+1,source["id"],source["revision"],data["customer_id"],ctx.user_id,Jsonb(data)))
        conn.execute("INSERT INTO travel_contract_invoice_draft_commands(tenant_id,company_id,operation_id,actor_id,draft_id,draft_revision,request_sha256) VALUES(%s,%s,%s,%s,%s,%s,%s)",(*_scope(ctx),operation,ctx.user_id,ident,revision+1,digest))
        return _reply(ctx,_get(conn,ctx,ident,revision+1))


preview_router=APIRouter(prefix="/api/v1/travel-contract-invoice-drafts",tags=["linked invoice draft preview"])
@preview_router.get("/{ident}/preview",response_class=Response,responses={200:{"content":{"application/pdf":{}}}})
def preview(ident:UUID,request:Request,if_match:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    if not request.app.state.db.config.document_design_pilot:raise HTTPException(404,"Linked invoice preview unavailable")
    if if_match is None:raise HTTPException(428,"If-Match required")
    if not re.fullmatch(r'"[1-9][0-9]{0,18}"',if_match) or int(if_match[1:-1])>=2**63:raise HTTPException(400,"Invalid revision")
    revision=int(if_match[1:-1])
    from server.document_designs import resolve_binding_snapshot,_binding_rows
    from server.design_render_process import render_bound_linked_invoice_preview,RenderBusy,RenderUnavailable
    def snapshot(conn):
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ");_auth(conn,ctx,request)
        row=_get(conn,ctx,ident)
        if row is None:raise HTTPException(404,"Linked invoice draft unavailable")
        if row["revision"]!=revision:raise HTTPException(412,"Linked invoice revision changed")
        data=_dto(ctx,row)["data"];source=data["source_contract"]
        contract=contract_get(conn,ctx,UUID(source["id"]))
        if contract is None or contract["revision"]!=source["revision"] or plan_hash(contract_dto(ctx,contract)["data"])!=data["source_contract_sha256"]:raise HTTPException(409,"Linked contract snapshot mismatch")
        if conn.execute("SELECT 1 FROM document_number_allocations WHERE tenant_id=%s AND company_id=%s AND record_id=%s",(*_scope(ctx),ident)).fetchone():raise HTTPException(409,"Numbered identity not a linked draft")
        return data
    with request.app.state.db.connection() as conn:
        data=snapshot(conn);resolved=resolve_binding_snapshot(conn,ctx,"invoice")
        if not resolved["binding"]["revision"]:raise HTTPException(409,"Exact central invoice design required")
    try:pdf=render_bound_linked_invoice_preview(data,resolved)
    except RenderBusy:raise HTTPException(503,"Preview renderer busy") from None
    except (RenderUnavailable,ValueError,TypeError,KeyError,ArithmeticError):raise HTTPException(422,"Complete linked invoice preview cannot be rendered") from None
    with request.app.state.db.connection() as conn:
        if snapshot(conn)!=data or (_binding_rows(conn,ctx).get("invoice") or {}).get("revision")!=resolved["binding"]["revision"]:raise HTTPException(412,"Linked invoice or design changed while rendering")
    source=data["source_contract"]
    return Response(pdf,media_type="application/pdf",headers={"Cache-Control":"no-store","ETag":f'"{revision}"',"X-Draft-Id":str(ident),"X-Company-Profile-Revision":str(data["company_profile_revision"]),"X-Content-SHA256":sha256(pdf).hexdigest(),"X-Tenant-Id":ctx.tenant_id,"X-Company-Id":ctx.company_id,"X-Followup-Kind":"travel_contract_invoice","X-Parent-Id":source["id"],"X-Parent-Revision":str(source["revision"]),"Content-Disposition":'inline; filename="Rechnungsentwurf.pdf"',"X-Preview-Render":"central","X-Design-Binding-Revision":str(resolved["binding"]["revision"]),"X-Template-SHA256":resolved["template"]["sha256"],"X-Output-SHA256":resolved["output"]["sha256"]})
