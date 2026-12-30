"""Append-only TESTINV settlement rehearsal. No payment, accounting or stock integration."""
from fastapi import APIRouter,Depends,Header,HTTPException,Request,Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,Field
from server.auth import AuthContext,require_context
from datetime import timezone
from psycopg.pq import TransactionStatus
from core.invoice_settlement_candidate import (
    KINDS,MAX_EVENTS,ZERO,canonical_uuid,digest,archive_cents,checked_command,step,
    request_hash,event_hash,
)
from server.invoice_issuance_rehearsal import _gate,_read_archived,_operation,_revision
from server.resources import _scope,lock_scope

TABLE="invoice_settlement_rehearsal_events"
WATERMARK="TECHNISCHER ARCHIVTEST - NICHT ZUR ZAHLUNG"


def _request(source,ident,archive_revision,snapshot_sha,pdf_sha):
    if source not in KINDS or type(archive_revision) is not int or not 1<=archive_revision<2**63:raise ValueError("Invalid archive source or revision")
    return canonical_uuid(ident),digest(snapshot_sha),digest(pdf_sha)


def _time(value):
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _archive(conn,ctx,source,ident,archive_revision,snapshot_sha,pdf_sha):
    row=conn.execute("SELECT * FROM invoice_issuance_rehearsal_archives WHERE tenant_id=%s AND company_id=%s AND source_kind=%s AND id=%s",(*_scope(ctx),source,ident)).fetchone()
    if not row or row["draft_revision"]!=archive_revision or row["snapshot_sha256"]!=snapshot_sha or row["pdf_sha256"]!=pdf_sha:raise ValueError("Exact technical invoice archive unavailable")
    result=_read_archived(conn,ctx,row,source,archive_revision)
    snapshot=row["snapshot"]
    if snapshot.get("technical_rehearsal") is not True or not row["number"].startswith("TESTINV-"):raise ValueError("Not a technical invoice rehearsal archive")
    total=archive_cents(snapshot["evidence"]["record"]["data"]["totals"]["gross"])
    import pymupdf as fitz
    with fitz.open(stream=result["pdf"],filetype="pdf") as doc:
        if not 1<=doc.page_count<=100 or doc.is_encrypted or doc.embfile_count() or any(WATERMARK not in p.get_text() or p.get_links() for p in doc):raise ValueError("Technical archive watermark missing")
    return total


def _fingerprint(ctx,source,ident,archive_revision,snapshot_sha,pdf_sha,total,expected,actor,operation,command):
    tenant,company=map(str,_scope(ctx))
    return request_hash(tenant,company,source,ident,archive_revision,snapshot_sha,pdf_sha,total,expected,actor,operation,command)


def _event(row):
    return {"technical_rehearsal":True,"financial_effect":False,"external_payment":False,"source_kind":row["source_kind"],"archive_id":str(row["archive_id"]),
            "archive_revision":row["archive_revision"],"snapshot_sha256":row["snapshot_sha256"],"pdf_sha256":row["pdf_sha256"],
            "total_cents":row["total_cents"],"revision":row["revision"],"operation_id":str(row["operation_id"]),
            "evidence_id":str(row["evidence_id"]),"actor_id":str(row["actor_id"]),"kind":row["event_kind"],
            "amount_cents":row["amount_cents"],"reversal_of":str(row["reversal_of"]) if row["reversal_of"] else None,
            "paid_cents":row["paid_after_cents"],"remaining_cents":row["total_cents"]-row["paid_after_cents"],
            "occurred_at":_time(row["occurred_at"]),"prev_sha256":row["prev_sha256"],"request_sha256":row["request_sha256"],"event_sha256":row["event_sha256"]}


def _chain(conn,ctx,source,ident,archive_revision,snapshot_sha,pdf_sha,total):
    rows=conn.execute("SELECT * FROM "+TABLE+" WHERE tenant_id=%s AND company_id=%s AND source_kind=%s AND archive_id=%s ORDER BY revision LIMIT %s",(*_scope(ctx),source,ident,MAX_EVENTS+1)).fetchall()
    if len(rows)>MAX_EVENTS:raise ValueError("Technical settlement chain limit")
    prev=ZERO;paid=0;payments={};events=[];ids=set();evidence=set()
    for rev,row in enumerate(rows,1):
        event=_event(row);operation=canonical_uuid(event["operation_id"],v4=True);actor=canonical_uuid(event["actor_id"])
        command=checked_command({"kind":event["kind"],"amount_cents":event["amount_cents"],"evidence_id":event["evidence_id"],"reversal_of":event["reversal_of"]})
        if (row["technical_rehearsal"] is not True or event["revision"]!=rev or (event["source_kind"],event["archive_id"],event["archive_revision"],event["snapshot_sha256"],event["pdf_sha256"],event["total_cents"])!=(source,ident,archive_revision,snapshot_sha,pdf_sha,total)
            or event["prev_sha256"]!=prev or operation in ids|evidence or command["evidence_id"] in ids|evidence or operation==command["evidence_id"]):
            raise ValueError("Technical settlement chain identity mismatch")
        fingerprint=_fingerprint(ctx,source,ident,archive_revision,snapshot_sha,pdf_sha,total,rev-1,actor,operation,command)
        paid,payments=step(total,paid,payments,operation,command)
        if paid!=event["paid_cents"] or event["request_sha256"]!=fingerprint or event["event_sha256"]!=event_hash(fingerprint,prev,rev,paid,event["occurred_at"]):
            raise ValueError("Technical settlement chain calculation or hash mismatch")
        prev=event["event_sha256"];ids.add(operation);evidence.add(command["evidence_id"]);events.append(event)
    return events,paid,payments,prev


def _transaction(conn):
    if conn.info.transaction_status!=TransactionStatus.INTRANS:raise RuntimeError("Active caller transaction required")


def read_state(conn,ctx,source,ident,*,archive_revision,snapshot_sha256,pdf_sha256):
    _transaction(conn)
    ident,snapshot_sha,pdf_sha=_request(source,ident,archive_revision,snapshot_sha256,pdf_sha256)
    with conn.transaction():
        lock_scope(conn,ctx)
        total=_archive(conn,ctx,source,ident,archive_revision,snapshot_sha,pdf_sha)
        events,paid,_,prev=_chain(conn,ctx,source,ident,archive_revision,snapshot_sha,pdf_sha,total)
        # A purely technical remaining amount, never an accounting/payment status.
        return {"technical_rehearsal":True,"financial_effect":False,"external_payment":False,"source_kind":source,"archive_id":ident,"archive_revision":archive_revision,
                "snapshot_sha256":snapshot_sha,"pdf_sha256":pdf_sha,"total_cents":total,"revision":len(events),
                "paid_cents":paid,"remaining_cents":total-paid,"last_sha256":prev,"events":events}


def prepare_event(conn,ctx,source,ident,*,archive_revision,snapshot_sha256,pdf_sha256,expected_revision,operation_id,command):
    _transaction(conn);ident,snapshot_sha,pdf_sha=_request(source,ident,archive_revision,snapshot_sha256,pdf_sha256)
    operation=canonical_uuid(operation_id,v4=True);command=checked_command(command)
    if type(expected_revision) is not int or not 0<=expected_revision<MAX_EVENTS or operation==command["evidence_id"]:raise ValueError("Invalid technical revision or identity")
    with conn.transaction():
        lock_scope(conn,ctx)
        total=_archive(conn,ctx,source,ident,archive_revision,snapshot_sha,pdf_sha)
        events,paid,payments,prev=_chain(conn,ctx,source,ident,archive_revision,snapshot_sha,pdf_sha,total)
        actor=canonical_uuid(str(ctx.user_id))
        fingerprint=_fingerprint(ctx,source,ident,archive_revision,snapshot_sha,pdf_sha,total,expected_revision,actor,operation,command)
        prior=conn.execute("SELECT * FROM "+TABLE+" WHERE tenant_id=%s AND company_id=%s AND operation_id=%s",(*_scope(ctx),operation)).fetchone()
        if prior:
            event=next((e for e in events if e["operation_id"]==operation),None)
            if not event or event["request_sha256"]!=fingerprint or event["actor_id"]!=actor or event!=_event(prior):raise ValueError("Technical settlement operation reused")
            return event
        if len(events)!=expected_revision:raise ValueError("Technical settlement revision changed")
        if conn.execute("SELECT 1 FROM "+TABLE+" WHERE tenant_id=%s AND company_id=%s AND (evidence_id IN (%s,%s) OR operation_id=%s)",(*_scope(ctx),command["evidence_id"],operation,command["evidence_id"])).fetchone():raise ValueError("Technical settlement evidence or identity reused")
        if conn.execute("SELECT 1 FROM document_number_allocations WHERE tenant_id=%s AND company_id=%s AND operation_id=%s",(*_scope(ctx),operation)).fetchone():
            raise ValueError("Technical settlement cannot reuse archive/numbering operation")
        paid,_=step(total,paid,payments,operation,command)
        when=conn.execute("SELECT clock_timestamp() AS t").fetchone()["t"];rev=expected_revision+1;event_digest=event_hash(fingerprint,prev,rev,paid,_time(when))
        row=conn.execute("INSERT INTO "+TABLE+"""(tenant_id,company_id,source_kind,archive_id,archive_revision,snapshot_sha256,pdf_sha256,total_cents,revision,
            operation_id,evidence_id,actor_id,event_kind,amount_cents,reversal_of,paid_after_cents,occurred_at,prev_sha256,request_sha256,event_sha256)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
            (*_scope(ctx),source,ident,archive_revision,snapshot_sha,pdf_sha,total,rev,operation,command["evidence_id"],actor,command["kind"],command["amount_cents"],command["reversal_of"],paid,when,prev,fingerprint,event_digest)).fetchone()
        return _event(row)


router=APIRouter(prefix="/api/v1/invoice-settlement-rehearsals",tags=["synthetic settlement rehearsal"])


class Command(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    evidence_sha256:str=Field(pattern=r"^[a-f0-9]{64}$")
    pdf_sha256:str=Field(pattern=r"^[a-f0-9]{64}$")
    expected_revision:int=Field(ge=0,lt=MAX_EVENTS)
    kind:str
    amount_cents:int
    evidence_id:str
    reversal_of:str|None
    confirmed_rehearsal:bool


def _exact(conn,ctx,request,source,ident,revision,evidence_sha,pdf_sha,*,write=False):
    if not request.app.state.db.config.invoice_settlement_rehearsal_pilot:
        raise HTTPException(404,"Settlement rehearsal unavailable")
    _gate(conn,ctx,request,source,write=write)
    # The public archive metadata supplies evidence + exact PDF digest; the
    # immutable snapshot hash is resolved server-side and chained internally.
    row=conn.execute("SELECT snapshot_sha256 FROM invoice_issuance_rehearsal_archives WHERE tenant_id=%s AND company_id=%s AND source_kind=%s AND id=%s AND draft_revision=%s AND evidence_sha256=%s AND pdf_sha256=%s",(*_scope(ctx),source,ident,revision,evidence_sha,pdf_sha)).fetchone()
    if not row:raise HTTPException(409,"Exact synthetic archive unavailable")
    return row["snapshot_sha256"]


@router.get("/{source}/{ident}")
def state(source:str,ident:str,request:Request,evidence_sha256:str=Query(pattern=r"^[a-f0-9]{64}$"),pdf_sha256:str=Query(pattern=r"^[a-f0-9]{64}$"),if_match:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    revision=_revision(if_match)
    with request.app.state.db.connection() as conn:
        try:
            canonical_uuid(ident)
            snapshot=_exact(conn,ctx,request,source,ident,revision,evidence_sha256,pdf_sha256)
            result=read_state(conn,ctx,source,ident,archive_revision=revision,snapshot_sha256=snapshot,pdf_sha256=pdf_sha256)
        except (ValueError,TypeError,KeyError,ArithmeticError):raise HTTPException(409,"Synthetic settlement state mismatch") from None
    return JSONResponse({**result,"tenant_id":ctx.tenant_id,"company_id":ctx.company_id,"evidence_sha256":evidence_sha256},headers={"Cache-Control":"no-store"})


@router.post("/{source}/{ident}",status_code=201)
def append_event(source:str,ident:str,payload:Command,request:Request,if_match:str|None=Header(None),idempotency_key:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    revision=_revision(if_match);operation=str(_operation(idempotency_key))
    if payload.confirmed_rehearsal is not True:raise HTTPException(422,"Explicit technical rehearsal confirmation required")
    with request.app.state.db.connection() as conn:
        try:
            canonical_uuid(ident)
            snapshot=_exact(conn,ctx,request,source,ident,revision,payload.evidence_sha256,payload.pdf_sha256,write=True)
            result=prepare_event(conn,ctx,source,ident,archive_revision=revision,snapshot_sha256=snapshot,pdf_sha256=payload.pdf_sha256,expected_revision=payload.expected_revision,operation_id=operation,command={k:getattr(payload,k) for k in ("kind","amount_cents","evidence_id","reversal_of")})
        except (ValueError,TypeError,KeyError,ArithmeticError):raise HTTPException(409,"Synthetic settlement state or command mismatch") from None
        _gate(conn,ctx,request,source,write=True)
    return JSONResponse({**result,"tenant_id":ctx.tenant_id,"company_id":ctx.company_id,"evidence_sha256":payload.evidence_sha256},status_code=201,headers={"Cache-Control":"no-store"})
