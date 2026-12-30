"""Synthetic-only rehearsal of atomic invoice archive lifecycle, never real issuance."""
from datetime import date
from hashlib import sha256
from uuid import UUID
import re
from fastapi import APIRouter,Depends,Header,HTTPException,Request,Query
from fastapi.responses import JSONResponse,Response
from pydantic import BaseModel,ConfigDict,Field
from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,lock_scope
from server.invoice_drafts import _auth as invoice_auth,_row as invoice_row,_dto as invoice_dto
from server.followup_drafts import _auth as followup_auth,_parent,_get_frozen,_dto as followup_dto
from server.confirmation_archive import _hash,_result
from server.company_profiles import _get as company_get,document_company_data
from server.orders import _master,_CUSTOMER_FIELDS
from server.document_designs import resolve_binding_snapshot
from server.followup_details import missing_draft_details
from server.document_issuer import capture
from server.numbering import _format,allocate_number,NumberAllocationConflict
from server.design_render_process import RenderUnavailable,RenderBusy

TABLE="invoice_issuance_rehearsal_archives"
SERIES="TEST_INVOICE_REHEARSAL"
PREFIX="TESTINV"
STATUS="archived_technical_issuance_test"
router=APIRouter(prefix="/api/v1/invoice-issuance-rehearsals",tags=["synthetic invoice issuance rehearsal"])


class Command(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    evidence_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    confirmed_rehearsal:bool


def _require_test_database(conn):
    guard=conn.execute("SELECT current_database() AS db,current_schema() AS schema").fetchone()
    if guard["db"]!="felxisuite_test" or not re.fullmatch(r"pilot_smoke_[0-9a-f]{32}",guard["schema"]):raise HTTPException(404,"Synthetic invoice rehearsal unavailable")


def _gate(conn,ctx,request,source,*,write=False):
    cfg=request.app.state.db.config
    if source not in ("standalone","followup") or not cfg.invoice_issuance_rehearsal_pilot or tuple(map(str,_scope(ctx))) not in cfg.invoice_issuance_test_scopes:raise HTTPException(404,"Synthetic invoice rehearsal unavailable")
    _require_test_database(conn)
    (followup_auth if source=="followup" else invoice_auth)(conn,ctx,request,write=write)
    _authorize(conn,ctx,request,write=write,permission_prefix="invoice_issuance_rehearsal")


def _revision(value):
    if value is None:raise HTTPException(428,"If-Match required")
    if not re.fullmatch(r'"[1-9][0-9]{0,18}"',value) or int(value[1:-1])>=2**63:raise HTTPException(400,"Invalid revision")
    return int(value[1:-1])


def _operation(value):
    try:
        ident=UUID(value or "")
        if ident.version!=4 or str(ident)!=value:raise ValueError
        return ident
    except (ValueError,TypeError):raise HTTPException(400,"Canonical UUIDv4 Idempotency-Key required") from None


def _record(conn,ctx,source,ident,revision):
    if source=="followup":
        row=_get_frozen(conn,ctx,ident)
        if row["kind"]!="Rechnung":raise HTTPException(422,"Invoice only")
        record=followup_dto(row)
    else:
        row=invoice_row(conn,ctx,ident)
        if not row:raise HTTPException(404,"Invoice draft unavailable")
        record=invoice_dto(row)
    if record["revision"]!=revision:raise HTTPException(412,"Invoice draft revision changed")
    data=record["data"]
    if source=="followup":
        p=_parent(conn,ctx,UUID(data["parent_id"]),data["parent_revision"])
        parent={"id":str(p["id"]),"revision":data["parent_revision"],"number":p["number"],"snapshot_sha256":_hash(p["snapshot"])}
        reference=p["snapshot"]
    else:parent=None;reference=data
    recipient={"id":reference["customer_id"],"revision":reference["customer_revision"],"snapshot_sha256":_hash(data["customer_snapshot"])}
    if data["customer_snapshot"]!=reference["customer_snapshot"] or data["company_profile_snapshot"]!=reference["company_profile_snapshot"] or data["company_profile_revision"]!=reference["company_profile_revision"]:raise ValueError("Source snapshot mismatch")
    return record,parent,recipient


def _evidence(conn,ctx,source,ident,revision):
    record,parent,recipient=_record(conn,ctx,source,ident,revision);data=record["data"]
    if data.get("deposit_proposals"):raise HTTPException(409,"Unbooked deposit proposals require separate settlement review")
    if conn.execute("SELECT 1 FROM document_number_allocations WHERE tenant_id=%s AND company_id=%s AND record_id=%s",(*_scope(ctx),ident)).fetchone():raise HTTPException(409,"Numbered identity unavailable for rehearsal")
    missing=missing_draft_details("Rechnung",data["details"])
    if missing:raise HTTPException(422,"Invoice draft details incomplete")
    customer=_master(conn,ctx,"customers",recipient["id"],recipient["revision"])
    if customer.get("archiviert") or {k:customer[k] for k in _CUSTOMER_FIELDS if k in customer}!=data["customer_snapshot"] or any(not str(customer.get(k,"")).strip() for k in ("name","strasse","plz","ort")):raise HTTPException(409,"Recipient revision or details changed")
    profile=company_get(conn,ctx);company=document_company_data(profile["data"])
    if profile["revision"]!=data["company_profile_revision"] or company!=data["company_profile_snapshot"] or not company.get("adresse_zeilen") or not (company.get("ustid") or company.get("steuernummer")):raise HTTPException(409,"Company profile revision or details changed")
    resolved=resolve_binding_snapshot(conn,ctx,"invoice");binding=resolved["binding"]
    if not binding["revision"] or binding["data"]["prefix"]!=PREFIX:raise HTTPException(409,"Synthetic TESTINV design binding required")
    fmt=binding["data"];d=date.fromisoformat(data["details"]["document_date"])
    period=f"{d.year:04d}-{d.month:02d}" if fmt["period"]=="month" else str(d.year)
    if fmt["period"] not in ("month","year"):raise ValueError("Invalid period")
    numbering={"series":SERIES,"prefix":PREFIX,"period":period,"width":fmt["width"]};_format(**numbering)
    rows=conn.execute("SELECT series,prefix,width,last_value FROM document_number_series WHERE tenant_id=%s AND company_id=%s AND period=%s AND (series=%s OR prefix=%s)",(*_scope(ctx),period,SERIES,PREFIX)).fetchall()
    if any((r["series"],r["prefix"],r["width"])!=(SERIES,PREFIX,fmt["width"]) or r["last_value"]>=10**fmt["width"]-1 for r in rows):raise HTTPException(409,"Synthetic number series conflict or exhaustion")
    return {"scope":[str(x) for x in _scope(ctx)],"source_kind":source,"record":record,"parent":parent,"recipient":recipient,"company_profile_revision":profile["revision"],"design":resolved,"numbering":numbering,"actor_id":str(ctx.user_id),"issuer":capture(conn,ctx),"technical_rehearsal":True}


def _read_archived(conn,ctx,row,source,revision):
    result=_result(row);snapshot=row["snapshot"];evidence=snapshot["evidence"];record,parent,recipient=_record(conn,ctx,source,row["id"],revision)
    alloc=conn.execute("SELECT number,series,actor_id FROM document_number_allocations WHERE tenant_id=%s AND company_id=%s AND record_id=%s AND operation_id=%s",(*_scope(ctx),row["id"],row["operation_id"])).fetchone()
    if (row["draft_revision"]!=revision or row["source_kind"]!=source or evidence["source_kind"]!=source or evidence["record"]!=record or evidence["parent"]!=parent or evidence["recipient"]!=recipient or evidence["scope"]!=list(map(str,_scope(ctx))) or evidence["actor_id"]!=str(row["actor_id"]) or evidence["technical_rehearsal"] is not True or _hash(evidence)!=row["evidence_sha256"] or snapshot["technical_rehearsal"] is not True or snapshot["number"]!=row["number"] or evidence["design"]["binding"]["revision"]!=row["binding_revision"] or any(evidence["design"][r]["sha256"]!=row[r+"_sha256"] for r in ("template","output")) or not alloc or (alloc["number"],alloc["series"],str(alloc["actor_id"]))!=(row["number"],SERIES,str(row["actor_id"]))):raise ValueError("Synthetic archive integrity mismatch")
    return {**result,"source_kind":source,"cursor":row["cursor"],"evidence_sha256":str(row["evidence_sha256"]),"issuer":evidence["issuer"],"actor_id":str(row["actor_id"]),"company_profile_revision":evidence["company_profile_revision"],"recipient":recipient,"parent":parent,"tenant_id":ctx.tenant_id,"company_id":ctx.company_id,"status":STATUS,"external_issuance":False,"financial_effect":False,"stock_effect":False,"technical_rehearsal":True}


def _prepare(conn,ctx,source,ident,revision,operation,evidence_sha256):
    if conn.info.transaction_status!=TransactionStatus.INTRANS:raise ValueError("Active rehearsal transaction required")
    _require_test_database(conn)
    fingerprint=_hash([str(ident),source,revision,evidence_sha256,str(ctx.user_id)])
    with conn.transaction():
        lock_scope(conn,ctx)
        rows=conn.execute("SELECT * FROM "+TABLE+" WHERE tenant_id=%s AND company_id=%s AND (id=%s OR operation_id=%s)",(*_scope(ctx),ident,operation)).fetchall()
        if rows:
            if len(rows)!=1 or rows[0]["id"]!=ident or rows[0]["operation_id"]!=operation or rows[0]["request_sha256"]!=fingerprint:raise NumberAllocationConflict("Rehearsal operation or identity already used")
            return _read_archived(conn,ctx,rows[0],source,revision)
        evidence=_evidence(conn,ctx,source,ident,revision)
        if _hash(evidence)!=evidence_sha256:raise HTTPException(412,"Rehearsal evidence changed")
        for table,col in (("invoice_draft_commands","command_key"),("followup_drafts","operation_id"),("followup_edit_commands","operation_id")):
            if conn.execute("SELECT 1 FROM "+table+" WHERE tenant_id=%s AND company_id=%s AND "+col+"=%s",(*_scope(ctx),operation)).fetchone():raise NumberAllocationConflict("Draft operation already used")
        # Distinct synthetic sequence. Reuse transactional allocator and existing
        # immutable-draft DB trigger; never advance the normal invoice sequence.
        conn.execute("UPDATE resource_scope_cursor SET cursor=cursor WHERE tenant_id=%s AND company_id=%s",_scope(ctx))
        allocation=allocate_number(conn,ctx,**evidence["numbering"],operation_id=operation,record_id=ident)
        from server.design_render_process import render_bound_invoice_archive_candidate
        pdf=render_bound_invoice_archive_candidate({**evidence["record"]["data"],"issuer":evidence["issuer"]},evidence["design"],allocation.number)
        snapshot={"evidence":evidence,"number":allocation.number,"technical_rehearsal":True};resolved=evidence["design"]
        cursor=conn.execute("SELECT COALESCE(max(cursor),0)+1 AS next FROM "+TABLE+" WHERE tenant_id=%s AND company_id=%s",_scope(ctx)).fetchone()["next"]
        row=conn.execute("INSERT INTO "+TABLE+"""(tenant_id,company_id,id,source_kind,standalone_id,followup_id,operation_id,actor_id,draft_revision,cursor,number,binding_revision,snapshot,snapshot_sha256,request_sha256,evidence_sha256,template_sha256,output_sha256,pdf,pdf_sha256)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",(*_scope(ctx),ident,source,ident if source=="standalone" else None,ident if source=="followup" else None,operation,ctx.user_id,revision,cursor,allocation.number,resolved["binding"]["revision"],Jsonb(snapshot),_hash(snapshot),fingerprint,evidence_sha256,resolved["template"]["sha256"],resolved["output"]["sha256"],pdf,sha256(pdf).hexdigest())).fetchone()
        return _read_archived(conn,ctx,row,source,revision)


def _metadata(result):return {k:v for k,v in result.items() if k!="pdf"}


def _error(exc):
    if isinstance(exc,RenderBusy):raise HTTPException(503,"Renderer busy") from None
    if isinstance(exc,RenderUnavailable):raise HTTPException(422,"Exact technical PDF cannot be rendered") from None
    raise HTTPException(409,"Synthetic draft, archive, revision or design mismatch") from None


@router.get("/{source}/{ident}/readiness")
def readiness(source:str,ident:UUID,request:Request,if_match:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    revision=_revision(if_match)
    with request.app.state.db.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ");_gate(conn,ctx,request,source,write=True)
        try:evidence=_evidence(conn,ctx,source,ident,revision)
        except (ValueError,TypeError,KeyError,ArithmeticError) as e:_error(e)
        data=evidence["record"]["data"];resolved=evidence["design"]
        body={"tenant_id":ctx.tenant_id,"company_id":ctx.company_id,"id":str(ident),"source_kind":source,"revision":revision,"evidence_sha256":_hash(evidence),"recipient":evidence["recipient"],"recipient_name":data["customer_snapshot"]["name"],"company_name":data["company_profile_snapshot"]["name"],"company_profile_revision":evidence["company_profile_revision"],"issuer":evidence["issuer"],"parent":evidence["parent"],"totals":data["totals"],"numbering":evidence["numbering"],"binding_revision":resolved["binding"]["revision"],"template_sha256":resolved["template"]["sha256"],"output_sha256":resolved["output"]["sha256"],"technical_rehearsal":True,"external_issuance":False,"financial_effect":False}
    return JSONResponse(body,headers={"Cache-Control":"no-store"})


@router.post("/{source}/{ident}/archive",status_code=201)
def archive(source:str,ident:UUID,payload:Command,request:Request,if_match:str|None=Header(None),idempotency_key:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    revision=_revision(if_match);operation=_operation(idempotency_key)
    if not ident.int or (source=="standalone" and ident.version!=4) or (source=="followup" and ident.version!=5) or payload.confirmed_rehearsal is not True:raise HTTPException(422,"Explicit technical rehearsal confirmation required")
    with request.app.state.db.connection() as conn:
        _gate(conn,ctx,request,source,write=True)
        try:result=_prepare(conn,ctx,source,ident,revision,operation,payload.evidence_sha256)
        except (RenderBusy,RenderUnavailable,ValueError,TypeError,KeyError,ArithmeticError) as e:_error(e)
        _gate(conn,ctx,request,source,write=True)  # expiry/scope recheck before commit
    return JSONResponse(_metadata(result),status_code=201,headers={"Cache-Control":"no-store"})


def _read(source,ident,request,if_match,ctx):
    revision=_revision(if_match)
    with request.app.state.db.connection() as conn:
        _gate(conn,ctx,request,source)
        row=conn.execute("SELECT * FROM "+TABLE+" WHERE tenant_id=%s AND company_id=%s AND id=%s AND source_kind=%s",(*_scope(ctx),ident,source)).fetchone()
        if not row:raise HTTPException(404,"Synthetic archive unavailable")
        try:return _read_archived(conn,ctx,row,source,revision)
        except (ValueError,TypeError,KeyError,ArithmeticError) as e:_error(e)


@router.get("/{source}/{ident}/archive")
def read(source:str,ident:UUID,request:Request,if_match:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    return JSONResponse(_metadata(_read(source,ident,request,if_match,ctx)),headers={"Cache-Control":"no-store"})


@router.get("/{source}/{ident}/pdf",response_class=Response,responses={200:{"content":{"application/pdf":{}}}})
def pdf(source:str,ident:UUID,request:Request,if_match:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    result=_read(source,ident,request,if_match,ctx)
    return Response(result["pdf"],media_type="application/pdf",headers={"Cache-Control":"no-store","ETag":f'"{result["draft_revision"]}"',"X-Content-SHA256":result["pdf_sha256"],"X-Tenant-Id":ctx.tenant_id,"X-Company-Id":ctx.company_id,"X-Draft-Id":str(ident),"X-Archive-Number":result["number"],"X-Design-Binding-Revision":str(result["binding_revision"]),"Content-Disposition":'inline; filename="Rechnung-Ausstellungstest-Nicht-zur-Zahlung.pdf"'})


@router.get("/archive-list")
def list_archives(request:Request,after:int=Query(0,ge=0),ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _gate(conn,ctx,request,"standalone")
        rows=conn.execute("SELECT id,source_kind,draft_revision,cursor,number FROM "+TABLE+" WHERE tenant_id=%s AND company_id=%s AND cursor>%s ORDER BY cursor LIMIT 501",(*_scope(ctx),after)).fetchall()
        body={"tenant_id":ctx.tenant_id,"company_id":ctx.company_id,"items":[{"id":str(r["id"]),"source_kind":r["source_kind"],"draft_revision":r["draft_revision"],"cursor":r["cursor"],"number":r["number"]} for r in rows[:500]],"next_cursor":rows[499]["cursor"] if len(rows)>500 else None}
    return JSONResponse(body,headers={"Cache-Control":"no-store"})
