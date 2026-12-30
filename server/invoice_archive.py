"""Closed technical standalone and follow-up invoice archive candidates (no HTTP/runtime grants).

Only an isolated administrative caller may run this preparation. Numbering is
transactional, but the PDF remains marked not payable. Never use as real issuance.
"""
from uuid import UUID
from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb
from hashlib import sha256
from server.confirmation_archive import _hash,_result
from server.db import lock_membership
from server.resources import _scope,lock_scope
from server.invoice_drafts import _row,_dto
from server.followup_drafts import _get_frozen,_dto as _followup_dto
from server.document_designs import resolve_binding_snapshot
from server.followup_preflight import preflight_report
from server.design_render_process import render_bound_invoice_archive_candidate
from server.numbering import allocate_number,NumberAllocationConflict
from server.document_issuer import capture
from server.company_profiles import _get,document_company_data
import json


def _authorize_closed(conn,ctx):
    lock_membership(conn,ctx.user_id)
    row=conn.execute("""SELECT m.role FROM memberships m JOIN server_users u ON u.id=m.user_id
       WHERE m.tenant_id=%s AND m.company_id=%s AND m.user_id=%s AND u.enabled FOR SHARE OF m,u""",(*_scope(ctx),ctx.user_id)).fetchone()
    scope=conn.execute("SELECT current_setting('sortware.tenant_id',true) AS t,current_setting('sortware.company_id',true) AS c").fetchone()
    if not row or row["role"] not in ("admin","owner") or (scope["t"],scope["c"])!=tuple(map(str,_scope(ctx))):
        raise PermissionError("Active scoped administrator required")


def _table(followup):
    return "followup_invoice_archive_candidates" if followup else "invoice_archive_candidates"


def _validated(conn,ctx,ident,revision,*,followup=False):
    if followup:
        row=_get_frozen(conn,ctx,ident)
        if row["kind"]!="Rechnung":raise ValueError("Follow-up is not an invoice")
        record=_followup_dto(row)
    else:
        row=_row(conn,ctx,ident)
        if not row:raise ValueError("Invoice draft unavailable")
        record=_dto(row)
    if record["revision"]!=revision:raise ValueError("Invoice draft revision changed")
    if record["data"].get("deposit_proposals"):raise ValueError("Unbooked deposit proposals require separate settlement review")
    return record


def _read_row(conn,ctx,row,revision,*,followup=False):
    result=_result(row)
    record=_validated(conn,ctx,row["id"],revision,followup=followup)
    snapshot=row["snapshot"]
    allocation=conn.execute("""SELECT number,series FROM document_number_allocations WHERE tenant_id=%s AND company_id=%s
      AND record_id=%s AND operation_id=%s""",(*_scope(ctx),row["id"],row["operation_id"])).fetchone()
    if (row["draft_revision"]!=revision or snapshot["record"]!=record or snapshot["number"]!=row["number"]
        or snapshot["design"]["binding"]["revision"]!=row["binding_revision"] or snapshot["technical_candidate"] is not True
        or any(snapshot["design"][role]["sha256"]!=row[role+"_sha256"] for role in ("template","output"))
        or not allocation or (allocation["number"],allocation["series"])!=(row["number"],"FOLLOWUP_INVOICE")):
        raise ValueError("Invoice archive snapshot mismatch")
    return result


def read_candidate(conn,ctx,ident,*,revision):
    return _read_candidate(conn,ctx,ident,revision=revision,followup=False)


def read_followup_candidate(conn,ctx,ident,*,revision):
    return _read_candidate(conn,ctx,ident,revision=revision,followup=True)


def _read_candidate(conn,ctx,ident,*,revision,followup):
    ident=UUID(str(ident))
    if not ident.int or type(revision) is not int or revision<1:raise ValueError("Invalid candidate read request")
    _authorize_closed(conn,ctx)
    row=conn.execute("SELECT * FROM "+_table(followup)+" WHERE tenant_id=%s AND company_id=%s AND id=%s",(*_scope(ctx),ident)).fetchone()
    return _read_row(conn,ctx,row,revision,followup=followup) if row else None


def prepare_candidate(conn,ctx,ident,*,revision,binding_revision,template_sha256,output_sha256,operation_id):
    return _prepare_candidate(conn,ctx,ident,revision=revision,binding_revision=binding_revision,template_sha256=template_sha256,output_sha256=output_sha256,operation_id=operation_id,followup=False)


def prepare_followup_candidate(conn,ctx,ident,*,revision,binding_revision,template_sha256,output_sha256,operation_id):
    return _prepare_candidate(conn,ctx,ident,revision=revision,binding_revision=binding_revision,template_sha256=template_sha256,output_sha256=output_sha256,operation_id=operation_id,followup=True)


def _prepare_candidate(conn,ctx,ident,*,revision,binding_revision,template_sha256,output_sha256,operation_id,followup):
    if conn.info.transaction_status!=TransactionStatus.INTRANS:raise RuntimeError("Active caller transaction required")
    ident,operation=UUID(str(ident)),UUID(str(operation_id))
    if not ident.int or not operation.int or type(revision) is not int or revision<1 or type(binding_revision) is not int or binding_revision<1:raise ValueError("Invalid candidate request")
    fingerprint=_hash((["followup"] if followup else [])+[str(ident),revision,binding_revision,template_sha256,output_sha256,str(ctx.user_id)])
    with conn.transaction():
        _authorize_closed(conn,ctx);lock_scope(conn,ctx)
        rows=conn.execute("SELECT * FROM "+_table(followup)+" WHERE tenant_id=%s AND company_id=%s AND (id=%s OR operation_id=%s)",(*_scope(ctx),ident,operation)).fetchall()
        if rows:
            if len(rows)!=1 or rows[0]["id"]!=ident or rows[0]["operation_id"]!=operation or rows[0]["request_sha256"]!=fingerprint:
                raise NumberAllocationConflict("Candidate identity or operation already used")
            return _read_row(conn,ctx,rows[0],revision,followup=followup)
        record=_validated(conn,ctx,ident,revision,followup=followup);data=record["data"]
        report=json.loads(preflight_report(conn,ctx,ident,revision,record).body)
        if not report["technical_ready"]:raise ValueError("Invoice technical preflight incomplete")
        # A follow-up has the confirmed parent's exact frozen company snapshot;
        # never replace it with current master data on a later issued candidate.
        if not followup:
            profile=_get(conn,ctx)
            if profile["revision"]!=data["company_profile_revision"] or document_company_data(profile["data"])!=data["company_profile_snapshot"]:
                raise ValueError("Company profile changed; update draft")
        resolved=resolve_binding_snapshot(conn,ctx,"invoice")
        binding=resolved["binding"]
        if binding["revision"]!=binding_revision or resolved["template"]["sha256"]!=template_sha256 or resolved["output"]["sha256"]!=output_sha256:
            raise ValueError("Design binding changed")
        # Commands in either invoice source, and initial/edit commands of other
        # follow-ups, cannot be reused as candidate operations.
        for table,col in (("invoice_draft_commands","command_key"),("followup_drafts","operation_id"),("followup_edit_commands","operation_id")):
            if conn.execute("SELECT 1 FROM "+table+" WHERE tenant_id=%s AND company_id=%s AND "+col+"=%s",(*_scope(ctx),operation)).fetchone():
                raise NumberAllocationConflict("Draft operation already used")
        if conn.execute("SELECT 1 FROM document_number_allocations WHERE tenant_id=%s AND company_id=%s AND (operation_id=%s OR record_id=%s)",(*_scope(ctx),operation,ident)).fetchone():
            raise NumberAllocationConflict("Unarchived allocation exists")
        conn.execute("UPDATE resource_scope_cursor SET cursor=cursor WHERE tenant_id=%s AND company_id=%s",_scope(ctx))
        fmt=report["numbering"]
        allocation=allocate_number(conn,ctx,**fmt,operation_id=operation,record_id=ident)
        issuer=capture(conn,ctx)
        pdf=render_bound_invoice_archive_candidate({**data,"issuer":issuer},resolved,allocation.number)
        snapshot={"record":record,"design":resolved,"number":allocation.number,"issuer":issuer,"technical_candidate":True}
        row=conn.execute("INSERT INTO "+_table(followup)+"""(tenant_id,company_id,id,operation_id,actor_id,draft_revision,number,binding_revision,
                template_sha256,output_sha256,snapshot,snapshot_sha256,request_sha256,pdf,pdf_sha256)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                (*_scope(ctx),ident,operation,ctx.user_id,revision,allocation.number,binding_revision,template_sha256,output_sha256,Jsonb(snapshot),_hash(snapshot),fingerprint,pdf,sha256(pdf).hexdigest())).fetchone()
        return _read_row(conn,ctx,row,revision,followup=followup)
