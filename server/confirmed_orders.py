"""Internal nonfinancial draft-to-confirmed Bestellung proof.

Default internal only; an explicitly enabled nonfinancial pilot API calls
this with a verified company profile revision and distinct permission. No
contractual delivery, invoice, POS, cash, inventory deduction, reservation,
official PDF/number migration or mail.
"""
from hashlib import sha256
from uuid import UUID

from fastapi import HTTPException
from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb
from server.numbering import allocate_number, NumberAllocationConflict
from server.orders import _command, _snapshot, _event
from server.resources import _authorize, _scope, lock_scope


def _uuid(value):
    try:
        ident=UUID(str(value))
    except (ValueError,TypeError):
        raise HTTPException(422,"Invalid draft or operation identifier") from None
    if not ident.int:
        raise HTTPException(422,"Invalid draft or operation identifier")
    return str(ident)


def _dto(row):
    return {"id":str(row["id"]),"draft_revision":row["draft_revision"],
            "operation_id":str(row["operation_id"]),"number":row["number"],
            "data":row["snapshot"],"confirmed_at":row["confirmed_at"].isoformat()}


def _prior(conn,ctx,ident,operation,revision,company_revision):
    rows=conn.execute("""SELECT id,draft_revision,operation_id,actor_id,number,snapshot,confirmed_at
        FROM confirmed_orders WHERE tenant_id=%s AND company_id=%s AND (id=%s OR operation_id=%s)""",
        (*_scope(ctx),ident,operation)).fetchall()
    if not rows:
        return None
    row=rows[0]
    if (len(rows)!=1 or str(row["id"])!=ident or str(row["operation_id"])!=operation
        or row["draft_revision"]!=revision or str(row["actor_id"])!=str(ctx.user_id)
        or row["snapshot"].get("company_profile_revision")!=company_revision):
        raise HTTPException(409,"Draft or operation already belongs to a different confirmation")
    return _dto(row)


def _checked_snapshot(conn,ctx,stored,ident):
    # Rebuild only command fields; totals, price, recipient and line metadata
    # are regenerated from the still-current authoritative master revisions.
    # Require exact parity to avoid a hidden repricing on confirmation.
    try:
        requested={"customer_id":stored["customer_id"],"customer_revision":stored["customer_revision"],
                   "lines":[{key:line[key] for key in ("product_id","product_revision","quantity","art") if key in line}
                            for line in stored["lines"]],"note":stored["note"]}
        _,command=_command({"data":requested},False)
    except (KeyError,TypeError,AttributeError):
        raise HTTPException(409,"Stored draft failed integrity validation") from None
    from server.document_issuer import preserve
    rebuilt=preserve(stored,_snapshot(conn,ctx,command))
    if rebuilt!=stored:
        raise HTTPException(409,"Stored draft differs from authoritative master data; review before confirming")
    # Verify normalized product reference rows as well as JSON.
    rows=conn.execute("""SELECT line_no,product_id FROM order_draft_products
           WHERE tenant_id=%s AND company_id=%s AND order_id=%s ORDER BY line_no""",
           (*_scope(ctx),ident)).fetchall()
    if [(r["line_no"],str(r["product_id"])) for r in rows]!=[(i,line["product_id"]) for i,line in enumerate(command["lines"],1)]:
        raise HTTPException(409,"Stored draft product references failed integrity validation")
    return rebuilt


def _attachments(conn,ctx,ident):
    rows=conn.execute("""SELECT a.id,a.filename,a.sha256,a.attached_at,b.size,b.content
         FROM draft_attachments a JOIN draft_attachment_blobs b USING(tenant_id,company_id,sha256)
         WHERE a.tenant_id=%s AND a.company_id=%s AND a.order_id=%s ORDER BY a.id""",
         (*_scope(ctx),ident)).fetchall()
    if len(rows)>20 or sum(r["size"] for r in rows)>16*1024*1024:
        raise HTTPException(409,"Stored draft attachments exceed reviewed pilot limits")
    result=[]
    for row in rows:
        content=bytes(row["content"])
        if len(content)!=row["size"] or sha256(content).hexdigest()!=row["sha256"]:
            raise HTTPException(409,"Stored draft attachment integrity verification failed")
        result.append({"id":str(row["id"]),"filename":row["filename"],"sha256":row["sha256"],
                       "size":row["size"],"attached_at":row["attached_at"].isoformat()})
    return result


def confirm_order_draft(conn,ctx,request,*,draft_id,expected_revision,operation_id,company_revision=None):
    """Run under active caller transaction and exact live authorization.

    A savepoint guarantees full rollback even if a caller catches a failure.
    The immutable snapshot's number comes from the internal allocator and
    never affects local document numbering. Exact retry returns old result.
    """
    if conn.info.transaction_status!=TransactionStatus.INTRANS:
        raise RuntimeError("Confirmation requires an active caller transaction")
    ident,operation=_uuid(draft_id),_uuid(operation_id)
    if type(expected_revision) is not int or not 1<=expected_revision<9223372036854775807:
        raise HTTPException(422,"Invalid draft revision")
    with conn.transaction():
        _authorize(conn,ctx,request,write=True,permission_prefix="order_draft")
        if company_revision is not None:
            if type(company_revision) is not int or not 1<=company_revision<=9223372036854775807:
                raise HTTPException(422,"Invalid company profile revision")
            _authorize(conn,ctx,request,write=True,permission_prefix="confirmed_order")
            _authorize(conn,ctx,request,permission_prefix="company_profile")
            _authorize(conn,ctx,request)
        lock_scope(conn,ctx)
        prior=_prior(conn,ctx,ident,operation,expected_revision,company_revision)
        if prior is not None:
            return prior
        row=conn.execute("""SELECT revision,data,customer_id,locked_by_confirmation FROM order_drafts
             WHERE tenant_id=%s AND company_id=%s AND id=%s FOR UPDATE""",(*_scope(ctx),ident)).fetchone()
        if not row:
            raise HTTPException(404,"Draft not found")
        if row["locked_by_confirmation"]:
            raise HTTPException(409,"Draft already internally confirmed")
        if row["revision"]!=expected_revision:
            raise HTTPException(412,"Draft revision changed")
        if str(row["customer_id"])!=row["data"].get("customer_id"):
            raise HTTPException(409,"Stored draft customer reference failed integrity validation")
        profile=None
        if company_revision is not None:
            from server.company_profiles import _get,document_company_data
            current=_get(conn,ctx)
            if current["revision"]!=company_revision:
                raise HTTPException(412,"Company profile revision changed")
            try:
                profile=document_company_data(current["data"])
                if not profile["adresse_zeilen"]:raise ValueError("Missing address")
            except (ValueError,TypeError):raise HTTPException(409,"Valid company name and address required") from None
        data=_checked_snapshot(conn,ctx,row["data"],ident)
        attachments=_attachments(conn,ctx,ident)
        # Server clock defines internal series period; retry checks prior before
        # reading clock, so a year boundary cannot reissue an existing number.
        year=conn.execute("SELECT extract(year FROM clock_timestamp() AT TIME ZONE 'UTC')::integer AS year").fetchone()["year"]
        try:
            allocation=allocate_number(conn,ctx,series="BESTELLUNG",period=str(year),
                                        prefix="BEST",operation_id=operation,record_id=ident,width=6)
        except NumberAllocationConflict as exc:
            raise HTTPException(409,"Internal number allocation conflicts") from exc
        snapshot={**data,"status":"confirmed_internal","kind":"Bestellung",
                  "number":allocation.number,"attachments":attachments,
                  "external_issuance":False,"stock_effect":False}
        if company_revision is not None:
            # Frozen legal company data, not a local display label or later
            # mutable profile. This is still only an internal order reference.
            snapshot.update(central_confirmation=True,company_profile_revision=company_revision,
                            company_profile_snapshot=profile)
        from server.document_issuer import capture
        if "issuer" in snapshot:
            snapshot["draft_creator"]=snapshot["issuer"]
        snapshot["issuer"]=capture(conn,ctx)
        final=conn.execute("""INSERT INTO confirmed_orders(tenant_id,company_id,id,draft_revision,operation_id,actor_id,number,snapshot)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s)
            RETURNING id,draft_revision,operation_id,number,snapshot,confirmed_at""",
            (*_scope(ctx),ident,expected_revision,operation,ctx.user_id,allocation.number,Jsonb(snapshot))).fetchone()
        for attachment in attachments:
            conn.execute("""INSERT INTO confirmed_order_attachments(tenant_id,company_id,order_id,attachment_id,sha256)
                VALUES(%s,%s,%s,%s,%s)""",(*_scope(ctx),ident,attachment["id"],attachment["sha256"]))
        conn.execute("""UPDATE order_drafts SET locked_by_confirmation=true,revision=revision+1,updated_at=clock_timestamp()
            WHERE tenant_id=%s AND company_id=%s AND id=%s""",(*_scope(ctx),ident))
        _event(conn,ctx,ident,expected_revision+1,"update")
        conn.execute("""INSERT INTO confirmed_order_events(tenant_id,company_id,order_id,operation_id,actor_id,action)
            VALUES(%s,%s,%s,%s,%s,'confirmed_internal')""",(*_scope(ctx),ident,operation,ctx.user_id))
        return _dto(final)
