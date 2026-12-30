"""Explicit non-issued follow-up draft preparation for frozen server orders."""
from copy import deepcopy
from uuid import UUID,uuid5,NAMESPACE_URL
from typing import Literal
from fastapi import APIRouter,Depends,Header,HTTPException,Request
from fastapi.responses import JSONResponse,Response
from hashlib import sha256
from pydantic import BaseModel,ConfigDict,Field
import json
from server.followup_details import normalize_details,invoice_amounts
from psycopg.types.json import Jsonb
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,_etag,lock_scope
from server.orders import _event
from server.document_issuer import capture,preserve
from core import invoice_draft_deposits as deposits

router=APIRouter(prefix="/api/v1",tags=["follow-up drafts"])
KINDS=("Bestellbestätigung","Lieferschein","Leistungsnachweis","Rechnung")
KIND_CODES=dict(zip(KINDS,("confirmation","delivery","service","invoice")))


class FollowupCommand(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    kind:Literal["Bestellbestätigung","Lieferschein","Leistungsnachweis","Rechnung"]
    details:dict=Field(default_factory=dict)
    deposit_proposals:list|None=None


class EditCommand(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    details:dict
    deposit_proposals:list|None=None


def _details(kind,value):
    try:return normalize_details(kind,value)
    except ValueError as exc:raise HTTPException(422,str(exc)) from None


def _proposal_command(kind,payload):
    if deposits.FIELD not in payload.model_fields_set:return None
    if kind!="Rechnung":raise HTTPException(422,"Invoice only")
    try:return deposits.normalize(payload.deposit_proposals)
    except ValueError as exc:raise HTTPException(422,str(exc)) from None


def _split_details(kind,stored):
    """Separate mutable draft metadata from the historical typed detail DTO."""
    typed={k:v for k,v in stored.items() if k!=deposits.FIELD}
    rows={deposits.FIELD:stored[deposits.FIELD]} if deposits.FIELD in stored else {}
    if rows and kind!="Rechnung":raise ValueError("Invoice only")
    deposits.validate_snapshot(rows)
    if normalize_details(kind,typed)!=typed:raise ValueError("Invalid stored details")
    return typed,rows


def _auth(conn,ctx,request,*,write=False):
    for permission in ("confirmed_order","order_draft","company_profile"):
        _authorize(conn,ctx,request,permission_prefix=permission)
    if write:_authorize(conn,ctx,request,write=True,permission_prefix="confirmed_order")


def _parent(conn,ctx,ident,revision):
    row=conn.execute("""SELECT id,draft_revision,number,snapshot FROM confirmed_orders
         WHERE tenant_id=%s AND company_id=%s AND id=%s AND snapshot->>'central_confirmation'='true'""",
         (*_scope(ctx),ident)).fetchone()
    if not row:raise HTTPException(404,"Confirmed parent unavailable")
    if row["draft_revision"]+1!=revision:raise HTTPException(412,"Parent revision changed")
    data=row["snapshot"]
    if (data.get("status")!="confirmed_internal" or data.get("kind")!="Bestellung"
        or data.get("number")!=row["number"] or data.get("external_issuance") is not False
        or data.get("stock_effect") is not False or type(data.get("lines")) is not list
        or not 1<=len(data["lines"])<=100):
        raise HTTPException(409,"Invalid confirmed parent")
    return row


def _groups(data):
    lines=data["lines"]
    result={KINDS[0]:list(range(1,len(lines)+1))}
    unknown=sum(line.get("art") not in ("Ware","Dienstleistung") for line in lines)
    if not unknown:
        result[KINDS[3]]=list(range(1,len(lines)+1))
        for kind,art in ((KINDS[1],"Ware"),(KINDS[2],"Dienstleistung")):
            indices=[i for i,line in enumerate(lines,1) if line["art"]==art]
            if indices:result[kind]=indices
    return result,unknown


def _snapshot(parent,kind,revision):
    data=parent["snapshot"];groups,_=_groups(data)
    if kind not in groups:raise HTTPException(409,"Explicit compatible position kinds required")
    indices=groups[kind]
    snapshot={key:deepcopy(data[key]) for key in ("customer_snapshot","company_profile_snapshot","company_profile_revision")}
    snapshot.update(status="followup_draft",kind=kind,parent_id=str(parent["id"]),parent_revision=revision,
                    parent_number=parent["number"],line_indices=indices,
                    lines=[deepcopy(data["lines"][i-1]) for i in indices],external_issuance=False,stock_effect=False,
                    note="",totals=deepcopy(data["totals"]) if kind in (KINDS[0],KINDS[3]) else None)
    return snapshot


def _dto(row):
    details=row.get("details") if row.get("details") is not None else row.get("initial_details",{})
    try:details,rows=_split_details(row["snapshot"]["kind"],details)
    except (ValueError,TypeError,AttributeError):raise HTTPException(409,"Invalid stored document details") from None
    data={**row["snapshot"],"details":details,**rows}
    if data["kind"]=="Rechnung":
        try:data=invoice_amounts(data,details)
        except (ValueError,TypeError,KeyError,ArithmeticError):raise HTTPException(409,"Invalid frozen invoice amounts") from None
    return {"id":str(row["id"]),"revision":row.get("revision") or 1,"data":data}


def _get_frozen(conn,ctx,ident):
    row=conn.execute("""SELECT f.id,f.parent_id,f.parent_revision,f.kind,f.snapshot,f.initial_details,
                    COALESCE(d.revision,1) AS revision,d.details FROM followup_drafts f
                    LEFT JOIN followup_draft_details d USING(tenant_id,company_id,id)
                    WHERE f.tenant_id=%s AND f.company_id=%s AND f.id=%s""",(*_scope(ctx),ident)).fetchone()
    if not row:raise HTTPException(404,"Follow-up unavailable")
    parent=_parent(conn,ctx,row["parent_id"],row["parent_revision"])
    if row["snapshot"]!=preserve(row["snapshot"],_snapshot(parent,row["kind"],row["parent_revision"])):
        raise HTTPException(409,"Invalid frozen follow-up snapshot")
    try:
        for details in (row["initial_details"],row["details"]):
            if details is not None:_split_details(row["kind"],details)
    except ValueError:raise HTTPException(409,"Invalid stored document details") from None
    return row


def _require_unallocated(conn,ctx,ident):
    # The archive itself remains inaccessible to the runtime. Its immutable
    # number allocation acts as a fail-closed barrier even for an orphaned number.
    if conn.execute("""SELECT 1 FROM document_number_allocations
        WHERE tenant_id=%s AND company_id=%s AND record_id=%s""",(*_scope(ctx),ident)).fetchone():
        raise HTTPException(409,"Numbered follow-up is immutable")


def _existing(conn,ctx,ident):
    return conn.execute("""SELECT kind,id FROM followup_drafts
        WHERE tenant_id=%s AND company_id=%s AND parent_id=%s ORDER BY kind""",(*_scope(ctx),ident)).fetchall()


@router.get("/confirmed-orders/{ident}/followup-options")
def options(ident:UUID,request:Request,if_match:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    revision=_etag(if_match)
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request)
        parent=_parent(conn,ctx,ident,revision)
        groups,unknown=_groups(parent["snapshot"])
        present={r["kind"]:str(r["id"]) for r in _existing(conn,ctx,ident)}
        return {"parent_id":str(ident),"parent_revision":revision,"parent_number":parent["number"],
                "options":[{"kind":kind,"line_indices":indices} for kind,indices in groups.items() if kind not in present],
                "unknown_line_kinds":unknown,"existing":present}


@router.post("/confirmed-orders/{ident}/followups",status_code=201)
def create_followup(ident:UUID,payload:FollowupCommand,request:Request,if_match:str|None=Header(None),
                    idempotency_key:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    revision=_etag(if_match)
    details=_details(payload.kind,payload.details)
    rows=_proposal_command(payload.kind,payload)
    if rows:details[deposits.FIELD]=rows
    try:
        operation=UUID(idempotency_key or "")
        if not operation.int:raise ValueError
    except (ValueError,TypeError):raise HTTPException(400,"UUID Idempotency-Key required") from None
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request,write=True)
        lock_scope(conn,ctx)
        parent=_parent(conn,ctx,ident,revision)
        if conn.execute("SELECT 1 FROM followup_edit_commands WHERE tenant_id=%s AND company_id=%s AND operation_id=%s",(*_scope(ctx),operation)).fetchone():
            raise HTTPException(409,"Operation already used for a follow-up edit")
        prior=conn.execute("""SELECT id,parent_id,parent_revision,kind,actor_id,snapshot,initial_details FROM followup_drafts
              WHERE tenant_id=%s AND company_id=%s AND operation_id=%s""",(*_scope(ctx),operation)).fetchone()
        if prior:
            if (prior["parent_id"]!=ident or prior["parent_revision"]!=revision or prior["kind"]!=payload.kind
                or str(prior["actor_id"])!=ctx.user_id or prior["initial_details"]!=details):
                raise HTTPException(409,"Operation already used for a different follow-up")
            if prior["snapshot"]!=preserve(prior["snapshot"],_snapshot(parent,payload.kind,revision)):raise HTTPException(409,"Invalid frozen follow-up snapshot")
            return JSONResponse(_dto(prior),status_code=201,headers={"Cache-Control":"no-store"})
        groups,unknown=_groups(parent["snapshot"])
        if payload.kind not in groups:raise HTTPException(409,"Explicit compatible position kinds required")
        if any(r["kind"]==payload.kind for r in _existing(conn,ctx,ident)):
            raise HTTPException(409,"Follow-up draft already exists")
        snapshot=_snapshot(parent,payload.kind,revision)
        snapshot["issuer"]=capture(conn,ctx)
        child=uuid5(NAMESPACE_URL,f"sortware:followup:{ctx.tenant_id}:{ctx.company_id}:{ident}:{payload.kind}")
        if conn.execute("SELECT 1 FROM order_drafts WHERE tenant_id=%s AND company_id=%s AND id=%s",(*_scope(ctx),child)).fetchone():
            raise HTTPException(409,"Legacy order identity conflicts with follow-up")
        row=conn.execute("""INSERT INTO followup_drafts(tenant_id,company_id,id,parent_id,parent_revision,kind,operation_id,actor_id,snapshot,initial_details)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id,snapshot,initial_details""",
               (*_scope(ctx),child,ident,revision,payload.kind,operation,ctx.user_id,Jsonb(snapshot),Jsonb(details))).fetchone()
        _event(conn,ctx,ident,1,"followup",followup_id=child)
        return JSONResponse(_dto(row),status_code=201,headers={"Cache-Control":"no-store"})


@router.get("/followup-drafts/{ident}")
def get_followup(ident:UUID,request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request)
        return _dto(_get_frozen(conn,ctx,ident))


@router.put("/followup-drafts/{ident}",description="Replace only typed draft details, keeping parent, positions and totals frozen.")
def edit_followup(ident:UUID,payload:EditCommand,request:Request,if_match:str|None=Header(None),
                  idempotency_key:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    expected=_etag(if_match)
    try:
        operation=UUID(idempotency_key or "")
        if not operation.int:raise ValueError
    except (ValueError,TypeError):raise HTTPException(400,"UUID Idempotency-Key required") from None
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request,write=True);lock_scope(conn,ctx)
        _require_unallocated(conn,ctx,ident)
        row=_get_frozen(conn,ctx,ident)
        details=_details(row["kind"],payload.details)
        rows=_proposal_command(row["kind"],payload)
        # Omitted fields keep the historical request fingerprint. Explicit empty
        # and omission differ, because omission preserves existing proposals.
        request_details={**details,**({deposits.FIELD:rows} if rows is not None else {})}
        fingerprint=sha256(json.dumps([str(ident),expected,request_details],sort_keys=True,ensure_ascii=False,separators=(",",":")).encode("utf-8")).hexdigest()
        if conn.execute("SELECT 1 FROM followup_drafts WHERE tenant_id=%s AND company_id=%s AND operation_id=%s",(*_scope(ctx),operation)).fetchone():
            raise HTTPException(409,"Operation already used to create a follow-up")
        prior=conn.execute("""SELECT id,actor_id,request_hash,response FROM followup_edit_commands
            WHERE tenant_id=%s AND company_id=%s AND operation_id=%s""",(*_scope(ctx),operation)).fetchone()
        if prior:
            if prior["id"]!=ident or str(prior["actor_id"])!=ctx.user_id or prior["request_hash"]!=fingerprint:
                raise HTTPException(409,"Operation already used for a different edit")
            saved=prior["response"]
            if (type(saved) is not dict or set(saved)!={"revision","details"} or type(saved["revision"]) is not int
                or saved["revision"] not in (expected,expected+1)):
                raise HTTPException(409,"Stored edit response inconsistent")
            try:saved_typed,saved_rows=_split_details(row["kind"],saved["details"])
            except (ValueError,TypeError,AttributeError):raise HTTPException(409,"Stored edit response inconsistent") from None
            if saved_typed!=details or (rows is not None and saved_rows.get(deposits.FIELD,[])!=rows):
                raise HTTPException(409,"Stored edit response inconsistent")
            return JSONResponse(_dto({**row,"revision":saved["revision"],"details":saved["details"]}),headers={"Cache-Control":"no-store"})
        if row["revision"]!=expected:raise HTTPException(412,"Follow-up revision changed")
        before=_dto(row)
        wanted=before["data"].get(deposits.FIELD,[]) if rows is None else rows
        if wanted:details[deposits.FIELD]=wanted
        previous=row.get("details") if row.get("details") is not None else row["initial_details"]
        if details==previous:
            result=before
        else:
            if expected>=9223372036854775807:raise HTTPException(409,"Revision exhausted")
            if expected==1:
                conn.execute("""INSERT INTO followup_draft_details(tenant_id,company_id,id,revision,details,actor_id)
                    VALUES(%s,%s,%s,%s,%s,%s)""",(*_scope(ctx),ident,2,Jsonb(details),ctx.user_id))
            else:
                changed=conn.execute("""UPDATE followup_draft_details SET revision=revision+1,details=%s,
                    actor_id=%s,updated_at=clock_timestamp() WHERE tenant_id=%s AND company_id=%s AND id=%s AND revision=%s
                    RETURNING revision""",(Jsonb(details),ctx.user_id,*_scope(ctx),ident,expected)).fetchone()
                if not changed:raise HTTPException(412,"Follow-up revision changed")
            row["revision"]=expected+1;row["details"]=details
            result=_dto(row)
            _event(conn,ctx,row["parent_id"],expected+1,"followup",followup_id=ident)
        conn.execute("""INSERT INTO followup_edit_commands(tenant_id,company_id,id,operation_id,actor_id,request_hash,response)
            VALUES(%s,%s,%s,%s,%s,%s,%s)""",(*_scope(ctx),ident,operation,ctx.user_id,fingerprint,Jsonb({"revision":result["revision"],"details":details})))
        return JSONResponse(result,headers={"Cache-Control":"no-store"})


@router.get("/followup-drafts/{ident}/preview",response_class=Response,
            responses={200:{"content":{"application/pdf":{}}}})
def preview(ident:UUID,request:Request,if_match:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    from server.draft_preview import render_draft_preview,PreviewUnavailable
    from server.company_profiles import document_company_data
    revision=_etag(if_match)
    resolved=None
    central=request.app.state.db.config.document_design_pilot
    with request.app.state.db.connection() as conn:
        if central:conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        _auth(conn,ctx,request)
        _require_unallocated(conn,ctx,ident)
        record=_dto(_get_frozen(conn,ctx,ident));data=record["data"]
        if revision!=record["revision"]:raise HTTPException(412,"Follow-up revision mismatch")
        try:
            company=document_company_data(data["company_profile_snapshot"])
            cr=data["company_profile_revision"]
            if not company["adresse_zeilen"] or type(cr) is not int or cr<1:raise ValueError
        except (ValueError,TypeError,KeyError):raise HTTPException(409,"Invalid company snapshot") from None
        if central:
            from server.document_designs import resolve_binding_snapshot
            resolved=resolve_binding_snapshot(conn,ctx,KIND_CODES[data["kind"]])
    render_headers={}
    try:
        if resolved and resolved["binding"]["revision"]:
            from server.design_render_process import render_bound_preview,RenderBusy
            try:pdf=render_bound_preview(data,resolved)
            except RenderBusy:raise HTTPException(503,"Preview renderer busy") from None
            render_headers={"X-Preview-Render":"central", "X-Design-Binding-Revision":str(resolved["binding"]["revision"]),
                            "X-Template-SHA256":resolved["template"]["sha256"],"X-Output-SHA256":resolved["output"]["sha256"]}
        else:
            pdf=render_draft_preview(company,data,revision,cr,followup={"kind":data["kind"],"parent_number":data["parent_number"]})
            if central:render_headers={"X-Preview-Render":"standard", "X-Design-Binding-Revision":"0"}
    except (PreviewUnavailable,ValueError,TypeError,KeyError,ArithmeticError):raise HTTPException(422,"Complete follow-up draft preview cannot be rendered") from None
    except ImportError:raise HTTPException(503,"Preview renderer unavailable") from None
    if central or data["kind"]=="Rechnung":
        # Rendering happens outside the DB transaction. Recheck the live grant,
        # draft revision and selected binding before releasing the bytes.
        from server.document_designs import _binding_rows
        with request.app.state.db.connection() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            _auth(conn,ctx,request)
            _require_unallocated(conn,ctx,ident)
            if _get_frozen(conn,ctx,ident)["revision"]!=revision:
                raise HTTPException(412,"Follow-up revision changed while rendering")
            if central:
                binding=_binding_rows(conn,ctx).get(KIND_CODES[data["kind"]])
                if (binding["revision"] if binding else 0)!=resolved["binding"]["revision"]:
                    raise HTTPException(412,"Design binding changed while rendering")
    return Response(pdf,media_type="application/pdf",headers={
        "Cache-Control":"no-store","ETag":f'"{revision}"',"X-Draft-Id":str(ident),"X-Company-Profile-Revision":str(cr),
        "X-Content-SHA256":sha256(pdf).hexdigest(),"X-Tenant-Id":ctx.tenant_id,"X-Company-Id":ctx.company_id,
        "X-Parent-Id":data["parent_id"],"X-Parent-Revision":str(data["parent_revision"]),"X-Parent-Number":data["parent_number"],
        "X-Followup-Kind":KIND_CODES[data["kind"]],"Content-Disposition":'inline; filename="Folgebelegentwurf.pdf"',**render_headers})
