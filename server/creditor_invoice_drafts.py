"""Incoming invoice drafts; exact direct supplier provenance, no issue, liability or booking."""
from hashlib import sha256
import json,re
from uuid import UUID
from fastapi import APIRouter,Depends,Header,HTTPException,Query,Request
from fastapi.responses import JSONResponse,Response
from pydantic import BaseModel,ConfigDict,model_validator
from psycopg.types.json import Jsonb
from core.creditor_invoice_fields import checked_command,checked_snapshot,build_snapshot
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,lock_scope
from server.orders import _master
from server.supplier_references import resolve_reference
from server.company_profiles import _get as company_get,CompanyData,document_company_data
from server.document_issuer import capture,validate as validate_issuer

router=APIRouter(prefix="/api/v1/creditor-invoice-drafts",tags=["incoming invoice drafts"])

class Strict(BaseModel):model_config=ConfigDict(extra="forbid",strict=True)
class CreditorInvoiceCommand(Strict):
    data:dict
    @model_validator(mode="after")
    def checked(self):checked_command(self.data);return self


def _auth(conn,ctx,request,*,write=False):
    _authorize(conn,ctx,request,permission_prefix="creditor_invoice_drafts",write=write)
    for permission in ("order_draft","company_profile","resource"):_authorize(conn,ctx,request,permission_prefix=permission)
    if write:
        _authorize(conn,ctx,request,permission_prefix="order_draft",write=True)


def _dto(ctx,row):
    data=row["data"]
    try:
        checked_snapshot(data)
        CompanyData.model_validate(data["company_profile_snapshot"])
        validate_issuer(data["recorded_by"])
        if (row["source_kind"],str(row["source_id"]))!=(data["supplier_source"]["source_kind"],data["supplier_source"]["source_id"]):raise ValueError
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):raise HTTPException(409,"Invalid stored creditor invoice draft") from None
    return {"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"id":str(row["id"]),"revision":row["revision"],"data":data}


def _get(conn,ctx,ident,revision=None):
    where="AND revision=%s" if revision is not None else ""
    args=(*_scope(ctx),ident,revision) if revision is not None else (*_scope(ctx),ident)
    return conn.execute("SELECT id,revision,source_kind,source_id,data FROM creditor_invoice_draft_versions WHERE tenant_id=%s AND company_id=%s AND id=%s "+where+" ORDER BY revision DESC LIMIT 1",args).fetchone()


def _reply(ctx,row):return JSONResponse(_dto(ctx,row),headers={"Cache-Control":"no-store","ETag":f'"{row["revision"]}"'})


@router.get("")
def list_drafts(request:Request,after:UUID|None=None,limit:int=Query(100,ge=1,le=500),ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request)
        where=" AND id>%s" if after is not None else "";args=(*_scope(ctx),after,limit+1) if after is not None else (*_scope(ctx),limit+1)
        rows=conn.execute("SELECT DISTINCT ON (id) id,revision,source_kind,source_id,data FROM creditor_invoice_draft_versions WHERE tenant_id=%s AND company_id=%s"+where+" ORDER BY id,revision DESC LIMIT %s",args).fetchall()
        return JSONResponse({"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"items":[_dto(ctx,r) for r in rows[:limit]],"next_cursor":str(rows[limit-1]["id"]) if len(rows)>limit else None},headers={"Cache-Control":"no-store"})


@router.get("/{ident}")
def read_draft(ident:UUID,request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request);row=_get(conn,ctx,ident)
        if not row:raise HTTPException(404,"Creditor invoice draft unavailable")
        return _reply(ctx,row)


@router.put("/{ident}")
def save_draft(ident:UUID,payload:CreditorInvoiceCommand,request:Request,ctx:AuthContext=Depends(require_context),if_match:str|None=Header(None),idempotency_key:str|None=Header(None)):
    if if_match is None:raise HTTPException(428,"If-Match required")
    if not re.fullmatch(r'"(0|[1-9][0-9]{0,18})"',if_match):raise HTTPException(400,"Invalid revision")
    revision=int(if_match[1:-1])
    try:
        operation=UUID(idempotency_key or "")
        if not ident.int or not operation.int or revision>=2**63-1:raise ValueError
    except (ValueError,TypeError):raise HTTPException(400,"Invalid creditor invoice/operation/revision") from None
    command=checked_command(payload.data)
    fingerprint=sha256(json.dumps([str(ident),revision,command],ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request,write=True);lock_scope(conn,ctx)
        prior=conn.execute("SELECT * FROM creditor_invoice_draft_commands WHERE tenant_id=%s AND company_id=%s AND operation_id=%s",(*_scope(ctx),operation)).fetchone()
        if prior:
            if str(prior["actor_id"])!=str(ctx.user_id) or prior["request_sha256"]!=fingerprint or prior["draft_id"]!=ident:raise HTTPException(409,"Creditor invoice draft operation conflict")
            return _reply(ctx,_get(conn,ctx,ident,prior["draft_revision"]))
        old=_get(conn,ctx,ident)
        if (old["revision"] if old else 0)!=revision:raise HTTPException(412,"Creditor invoice draft revision changed")
        if old is None and ident.version!=4:raise HTTPException(422,"New creditor invoice draft UUIDv4 required")
        source=command["supplier_source"]
        if source["source_kind"]=="suppliers":
            supplier=_master(conn,ctx,"suppliers",source["source_id"],source["source_revision"])
            if str(supplier.get("status","Aktiv")).casefold()!="aktiv":raise HTTPException(422,"Supplier inactive")
        else:
            reference=resolve_reference(conn,ctx,source["source_kind"],source["source_id"],source["source_revision"])
            if any(reference[k]!=source[k] for k in ("source_kind","source_id","source_revision")):raise HTTPException(409,"Typed supplier source mismatch")
            supplier=reference["data"]
        original=command["details"]["originalbelegnummer"]
        if original and conn.execute("""SELECT 1 FROM creditor_invoice_draft_versions c WHERE c.tenant_id=%s AND c.company_id=%s AND c.source_kind=%s AND c.source_id=%s
               AND c.original_number=%s AND c.id<>%s AND NOT EXISTS (SELECT 1 FROM creditor_invoice_draft_versions latest
               WHERE (latest.tenant_id,latest.company_id,latest.id)=(c.tenant_id,c.company_id,c.id) AND latest.revision>c.revision) LIMIT 1""",
               (*_scope(ctx),source["source_kind"],source["source_id"],original,ident)).fetchone():raise HTTPException(409,"Original supplier invoice already in current draft")
        profile=company_get(conn,ctx)
        if profile["revision"]!=command["company_revision"]:raise HTTPException(412,"Company profile revision changed")
        try:company=document_company_data(profile["data"])
        except (ValueError,KeyError,TypeError):raise HTTPException(422,"Valid company profile required") from None
        if old:
            previous=_dto(ctx,old)["data"]
            recorder=previous["recorded_by"]
        else:recorder=capture(conn,ctx)
        data=build_snapshot(command,supplier,company,recorder)
        conn.execute("INSERT INTO creditor_invoice_draft_versions(tenant_id,company_id,id,revision,supplier_id,actor_id,data) VALUES(%s,%s,%s,%s,%s,%s,%s)",(*_scope(ctx),ident,revision+1,source["source_id"] if source["source_kind"]=="suppliers" else None,ctx.user_id,Jsonb(data)))
        conn.execute("INSERT INTO creditor_invoice_draft_commands(tenant_id,company_id,operation_id,actor_id,draft_id,draft_revision,request_sha256) VALUES(%s,%s,%s,%s,%s,%s,%s)",(*_scope(ctx),operation,ctx.user_id,ident,revision+1,fingerprint))
        return _reply(ctx,_get(conn,ctx,ident,revision+1))


preview_router=APIRouter(prefix="/api/v1/creditor-invoice-drafts",tags=["creditor draft preview"])
@preview_router.get("/{ident}/preview",response_class=Response,responses={200:{"content":{"application/pdf":{}}}})
def preview(ident:UUID,request:Request,if_match:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    if not request.app.state.db.config.document_design_pilot:raise HTTPException(404,"Creditor design preview unavailable")
    if if_match is None:raise HTTPException(428,"If-Match required")
    if not re.fullmatch(r'"[1-9][0-9]{0,18}"',if_match) or int(if_match[1:-1])>=2**63:raise HTTPException(400,"Invalid revision")
    revision=int(if_match[1:-1])
    from server.document_designs import resolve_binding_snapshot,_binding_rows
    from server.design_render_process import render_bound_creditor_preview,RenderBusy,RenderUnavailable
    with request.app.state.db.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ");_auth(conn,ctx,request)
        row=_get(conn,ctx,ident)
        if row is None:raise HTTPException(404,"Creditor draft unavailable")
        if row["revision"]!=revision:raise HTTPException(412,"Creditor draft revision changed")
        record=_dto(ctx,row);data=record["data"];code="creditor_invoice"
        resolved=resolve_binding_snapshot(conn,ctx,code)
        if not resolved["binding"]["revision"]:raise HTTPException(409,"Exact central creditor design binding required")
    try:pdf=render_bound_creditor_preview(data,resolved)
    except RenderBusy:raise HTTPException(503,"Preview renderer busy") from None
    except (RenderUnavailable,ValueError,TypeError,KeyError,ArithmeticError):raise HTTPException(422,"Complete creditor draft preview cannot be rendered") from None
    except ImportError:raise HTTPException(503,"Preview renderer unavailable") from None
    with request.app.state.db.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ");_auth(conn,ctx,request)
        row=_get(conn,ctx,ident)
        binding=_binding_rows(conn,ctx).get(code)
        if row is None or row["revision"]!=revision or (binding["revision"] if binding else 0)!=resolved["binding"]["revision"]:raise HTTPException(412,"Creditor draft or design changed while rendering")
    return Response(pdf,media_type="application/pdf",headers={"Cache-Control":"no-store","ETag":f'"{revision}"',"X-Draft-Id":str(ident),"X-Company-Profile-Revision":str(data["company_profile_revision"]),"X-Content-SHA256":sha256(pdf).hexdigest(),"X-Tenant-Id":ctx.tenant_id,"X-Company-Id":ctx.company_id,"X-Followup-Kind":code,"Content-Disposition":'inline; filename="Eingangsrechnungsentwurf.pdf"',"X-Preview-Render":"central","X-Design-Binding-Revision":str(resolved["binding"]["revision"]),"X-Template-SHA256":resolved["template"]["sha256"],"X-Output-SHA256":resolved["output"]["sha256"]})
