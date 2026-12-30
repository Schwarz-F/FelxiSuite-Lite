"""Closed technical settlement against fake-watermarked immutable invoice archives.

No HTTP API, normal runtime grants, financial status, real payment or refund.
Caller must provide an active scoped administrative transaction.
"""
from datetime import timezone
from psycopg.pq import TransactionStatus
from core.invoice_settlement_candidate import (
    KINDS,MAX_EVENTS,ZERO,canonical_uuid,digest,archive_cents,checked_command,step,
    request_hash,event_hash,
)
from server.invoice_archive import _authorize_closed,_read_row,_table
from server.resources import _scope,lock_scope

TABLE="invoice_settlement_candidate_events"
WATERMARK="TECHNISCHER ARCHIVTEST - NICHT ZUR ZAHLUNG"


def _request(source,ident,archive_revision,snapshot_sha,pdf_sha):
    if source not in KINDS or type(archive_revision) is not int or not 1<=archive_revision<2**63:raise ValueError("Invalid archive source or revision")
    return canonical_uuid(ident),digest(snapshot_sha),digest(pdf_sha)


def _time(value):
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _archive(conn,ctx,source,ident,archive_revision,snapshot_sha,pdf_sha):
    row=conn.execute("SELECT * FROM "+_table(source=="followup")+" WHERE tenant_id=%s AND company_id=%s AND id=%s",(*_scope(ctx),ident)).fetchone()
    if not row or row["draft_revision"]!=archive_revision or row["snapshot_sha256"]!=snapshot_sha or row["pdf_sha256"]!=pdf_sha:raise ValueError("Exact technical invoice archive unavailable")
    result=_read_row(conn,ctx,row,archive_revision,followup=source=="followup")
    snapshot=row["snapshot"]
    if snapshot.get("technical_candidate") is not True:raise ValueError("Not a technical invoice archive")
    total=archive_cents(snapshot["record"]["data"]["totals"]["gross"])
    # The source must have been the closed technical renderer, rather than a
    # directly inserted real invoice/PDF. No live archive or invoice status.
    import pymupdf as fitz
    with fitz.open(stream=result["pdf"],filetype="pdf") as doc:
        if not 1<=doc.page_count<=100 or doc.is_encrypted or doc.embfile_count() or any(WATERMARK not in p.get_text() or p.get_links() for p in doc):raise ValueError("Technical archive watermark missing")
    return total


def _fingerprint(ctx,source,ident,archive_revision,snapshot_sha,pdf_sha,total,expected,actor,operation,command):
    tenant,company=map(str,_scope(ctx))
    return request_hash(tenant,company,source,ident,archive_revision,snapshot_sha,pdf_sha,total,expected,actor,operation,command)


def _event(row):
    return {"technical_candidate":True,"source_kind":row["source_kind"],"archive_id":str(row["archive_id"]),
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
        if (row["technical_candidate"] is not True or event["revision"]!=rev or (event["source_kind"],event["archive_id"],event["archive_revision"],event["snapshot_sha256"],event["pdf_sha256"],event["total_cents"])!=(source,ident,archive_revision,snapshot_sha,pdf_sha,total)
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
        _authorize_closed(conn,ctx);lock_scope(conn,ctx)
        total=_archive(conn,ctx,source,ident,archive_revision,snapshot_sha,pdf_sha)
        events,paid,_,prev=_chain(conn,ctx,source,ident,archive_revision,snapshot_sha,pdf_sha,total)
        # A purely technical remaining amount, never an accounting/payment status.
        return {"technical_candidate":True,"source_kind":source,"archive_id":ident,"archive_revision":archive_revision,
                "snapshot_sha256":snapshot_sha,"pdf_sha256":pdf_sha,"total_cents":total,"revision":len(events),
                "paid_cents":paid,"remaining_cents":total-paid,"last_sha256":prev,"events":events}


def prepare_event(conn,ctx,source,ident,*,archive_revision,snapshot_sha256,pdf_sha256,expected_revision,operation_id,command):
    _transaction(conn);ident,snapshot_sha,pdf_sha=_request(source,ident,archive_revision,snapshot_sha256,pdf_sha256)
    operation=canonical_uuid(operation_id,v4=True);command=checked_command(command)
    if type(expected_revision) is not int or not 0<=expected_revision<MAX_EVENTS or operation==command["evidence_id"]:raise ValueError("Invalid technical revision or identity")
    with conn.transaction():
        _authorize_closed(conn,ctx);lock_scope(conn,ctx)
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
