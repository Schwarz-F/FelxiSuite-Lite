"""Closed internal confirmation archive preparation, not exposed by the REST API.

Call only inside a verified, authorized company transaction. The current API
runtime has no grants here. A later issuance service must explicitly authorize
and lock the draft, integrate lifecycle/readback, and enforce business rules.
"""
from datetime import date
from hashlib import sha256
import json
from uuid import UUID
from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb
from server.followup_drafts import _get_frozen,_dto
from server.resources import _scope,lock_scope
from server.document_designs import resolve_binding_snapshot
from server.design_render_process import render_bound_confirmation_candidate
from server.numbering import allocate_number,NumberAllocationConflict
from server.document_issuer import capture


def _hash(value):
    return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8")).hexdigest()


def _result(row):
    pdf=bytes(row["pdf"])
    if sha256(pdf).hexdigest()!=row["pdf_sha256"] or _hash(row["snapshot"])!=row["snapshot_sha256"]:
        raise ValueError("Stored confirmation archive integrity error")
    return {"id":str(row["id"]),"number":row["number"],"draft_revision":row["draft_revision"],
            "binding_revision":row["binding_revision"],"pdf_sha256":row["pdf_sha256"],"pdf":pdf}


def read_archive(conn,ctx,ident,*,revision):
    """Internal scoped readback. Caller must authorize before sharing any bytes.

    Compare the frozen business snapshot against the locked, numbered draft;
    reject stale revision, altered payload or inconsistent allocation identity.
    No rendering, numbering or data mutation on readback.
    """
    ident=UUID(str(ident))
    if not ident.int or type(revision) is not int or revision<1:
        raise ValueError("Invalid archive read request")
    row=conn.execute("""SELECT c.*,a.series AS allocated_series,a.number AS allocated_number
        FROM confirmation_archive c JOIN document_number_allocations a
          ON (c.tenant_id,c.company_id,c.id,c.operation_id)=(a.tenant_id,a.company_id,a.record_id,a.operation_id)
        WHERE c.tenant_id=%s AND c.company_id=%s AND c.id=%s""",(*_scope(ctx),ident)).fetchone()
    if not row:return None
    if row["draft_revision"]!=revision or row["allocated_series"]!="FOLLOWUP_CONFIRMATION" or row["allocated_number"]!=row["number"]:
        raise ValueError("Archive revision or number mismatch")
    result=_result(row)
    record=_dto(_get_frozen(conn,ctx,ident))
    snapshot=row["snapshot"]
    if (snapshot.get("record")!=record or record["revision"]!=revision or
        snapshot.get("number")!=row["number"] or
        snapshot.get("template_sha256")!=row["template_sha256"] or
        snapshot.get("output_sha256")!=row["output_sha256"] or
        (snapshot.get("binding") or {}).get("revision")!=row["binding_revision"]):
        raise ValueError("Archive snapshot mismatch")
    return result


def prepare_archive(conn,ctx,ident,*,revision,binding_revision,template_sha256,output_sha256,operation_id):
    """Internal transaction primitive; never returns bytes without archive persistence.

    Caller's outer transaction must commit before sharing the result. A nested
    savepoint rolls back both number and archive if rendering or writing fails.
    Exact retries return archived bytes, never a fresh rendering.
    """
    if conn.info.transaction_status!=TransactionStatus.INTRANS:raise RuntimeError("Active caller transaction required")
    ident,operation=UUID(str(ident)),UUID(str(operation_id))
    if not ident.int or not operation.int or type(revision) is not int or revision<1 or type(binding_revision) is not int or binding_revision<1:raise ValueError("Invalid archive request")
    fingerprint=_hash([str(ident),revision,binding_revision,template_sha256,output_sha256,str(ctx.user_id)])
    with conn.transaction():
        lock_scope(conn,ctx)
        records=conn.execute("""SELECT * FROM confirmation_archive WHERE tenant_id=%s AND company_id=%s
                               AND (operation_id=%s OR id=%s)""",(*_scope(ctx),operation,ident)).fetchall()
        if records:
            if len(records)!=1 or records[0]["id"]!=ident or records[0]["operation_id"]!=operation or records[0]["request_sha256"]!=fingerprint:
                raise NumberAllocationConflict("Archive request already used or confirmation archived")
            return _result(records[0])
        record=_dto(_get_frozen(conn,ctx,ident));data=record["data"]
        if record["revision"]!=revision or data["kind"]!="Bestellbestätigung":raise ValueError("Wrong confirmation revision or type")
        resolved=resolve_binding_snapshot(conn,ctx,"confirmation")
        binding=resolved["binding"]
        if (binding["revision"]!=binding_revision or resolved["template"]["sha256"]!=template_sha256 or resolved["output"]["sha256"]!=output_sha256):
            raise ValueError("Binding revision or hash changed")
        fmt=binding["data"];d=date.fromisoformat(data["details"]["document_date"])
        if fmt["period"] not in ("year","month") or fmt["prefix"]=="BEST":raise ValueError("Invalid confirmation format")
        period=f"{d.year:04d}-{d.month:02d}" if fmt["period"]=="month" else str(d.year)
        # Reject operations used for draft creation/edits before number allocation.
        for table in ("followup_drafts","followup_edit_commands"):
            if conn.execute("SELECT 1 FROM "+table+" WHERE tenant_id=%s AND company_id=%s AND operation_id=%s",(*_scope(ctx),operation)).fetchone():
                raise NumberAllocationConflict("Operation already used")
        if conn.execute("SELECT 1 FROM document_number_allocations WHERE tenant_id=%s AND company_id=%s AND (record_id=%s OR operation_id=%s)",(*_scope(ctx),ident,operation)).fetchone():
            raise NumberAllocationConflict("Existing unarchived allocation")
        # Create a new MVCC version of the already locked scope row without
        # altering the event cursor. A concurrent repeatable-read edit must
        # then serialize-fail instead of examining a pre-archive snapshot.
        conn.execute("UPDATE resource_scope_cursor SET cursor=cursor WHERE tenant_id=%s AND company_id=%s",_scope(ctx))
        allocation=allocate_number(conn,ctx,series="FOLLOWUP_CONFIRMATION",period=period,prefix=fmt["prefix"],width=fmt["width"],operation_id=operation,record_id=ident)
        issuer=capture(conn,ctx)
        pdf=render_bound_confirmation_candidate({**data,"issuer":issuer},resolved,allocation.number)
        snapshot={"record":record,"binding":binding,"template_sha256":template_sha256,"output_sha256":output_sha256,"number":allocation.number,"issuer":issuer}
        row=conn.execute("""INSERT INTO confirmation_archive(tenant_id,company_id,id,operation_id,actor_id,draft_revision,number,binding_revision,
                template_sha256,output_sha256,snapshot,snapshot_sha256,request_sha256,pdf,pdf_sha256)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                (*_scope(ctx),ident,operation,ctx.user_id,revision,allocation.number,binding_revision,template_sha256,output_sha256,Jsonb(snapshot),_hash(snapshot),fingerprint,pdf,sha256(pdf).hexdigest())).fetchone()
        return _result(row)
