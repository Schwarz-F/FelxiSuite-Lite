"""Explicit opt-in purchase-linked receipts.

Only fresh typed-v2 confirmations with an authenticated no-prior-receipts
assertion enter this ledger. Generic inventory receipts cannot initialize it.
"""
import json
import unicodedata
from decimal import Decimal
from uuid import UUID,uuid5
from fastapi import APIRouter,Depends,Header,HTTPException,Query,Request
from pydantic import Field,field_validator
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,lock_scope
from server.inventory import apply_inventory,InventoryConflict
from server.inventory_api import Confirmation,_auth,_lock,_uuid,_idempotency
from server.purchase_drafts import _hash,_confirmation,_dto,_receipt_context,structured_requested,ReceiptPreviewLine

router=APIRouter(prefix="/api/v1/inventory/purchase-drafts",tags=["purchase receipts"])
INIT_ASSERTION="confirmed_no_prior_receipts"
MAX_EVENTS=1000


class ReceiptCommand(Confirmation):
    operation_id:str
    purchase_revision:int=Field(ge=1,le=9223372036854775807)
    snapshot_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    ledger_revision:int=Field(ge=0,le=MAX_EVENTS-1)
    ledger_context_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    site_id:str
    delivery_reference:str=Field(min_length=1,max_length=160)
    lines:list[ReceiptPreviewLine]=Field(min_length=1,max_length=200)

    @field_validator("delivery_reference")
    @classmethod
    def clean_reference(cls,value):
        if any(unicodedata.category(c).startswith("C") for c in value):raise ValueError("Invalid delivery reference")
        # Keep visible user-supplied spelling; normalize only the unique
        # evidence identity, not the displayed delivery reference.
        cleaned=value.strip()
        canonical=" ".join(unicodedata.normalize("NFKC",cleaned).split()).casefold()
        if not cleaned or not canonical or len(canonical)>160:raise ValueError("Invalid delivery reference")
        return cleaned


def _check_pilot(request):
    if not request.app.state.db.config.purchase_linked_receipt_pilot or not structured_requested(request):
        raise HTTPException(404,"Purchase receipt pilot unavailable")


def initialize_receipt_ledger(conn,ctx,data,confirmation):
    """Call only immediately after fresh confirmation insert in its transaction."""
    source=data.get("supplier_source")
    if type(source) is not dict or "address" not in data["supplier_snapshot"]:
        raise HTTPException(409,"Typed confirmation with original address required")
    if confirmation["snapshot"]!=data or confirmation["snapshot_sha256"]!=_hash(data):
        raise HTTPException(409,"Invalid initialization snapshot")
    conn.execute("""INSERT INTO purchase_receipt_initializations
        (tenant_id,company_id,draft_id,draft_revision,confirmation_operation_id,snapshot_sha256,source_kind,
         source_id,source_revision,actor_id,no_prior_receipts)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,true)""",
        (*_scope(ctx),confirmation["draft_id"],confirmation["draft_revision"],confirmation["operation_id"],
         confirmation["snapshot_sha256"],source["source_kind"],source["source_id"],source["source_revision"],ctx.user_id))


def _initialized(conn,ctx,ident,purchase_revision,snapshot_hash,request):
    row=conn.execute("SELECT id,revision,data FROM purchase_drafts WHERE tenant_id=%s AND company_id=%s AND id=%s",(*_scope(ctx),ident)).fetchone()
    if not row:raise HTTPException(404,"Purchase unavailable")
    if row["revision"]!=purchase_revision:raise HTTPException(412,"Purchase revision changed")
    confirmation=_confirmation(conn,ctx,ident)
    if not confirmation:raise HTTPException(409,"Internal purchase confirmation required")
    record=_dto(ctx,row,confirmation);source=record["data"].get("supplier_source")
    if not source or "address" not in record["data"]["supplier_snapshot"]:raise HTTPException(409,"Historical purchase is not eligible for receipt ledger")
    if source["source_kind"]=="company-profile":_authorize(conn,ctx,request,permission_prefix="company_profile")
    if record["confirmation"]["snapshot_sha256"]!=snapshot_hash:raise HTTPException(409,"Purchase snapshot changed")
    init=conn.execute("SELECT * FROM purchase_receipt_initializations WHERE tenant_id=%s AND company_id=%s AND draft_id=%s",(*_scope(ctx),ident)).fetchone()
    if not init:raise HTTPException(409,"No explicit fresh no-prior-receipts assertion; historical receipt status unknown")
    if (init["draft_revision"]!=purchase_revision or init["snapshot_sha256"]!=snapshot_hash
        or str(init["confirmation_operation_id"])!=record["confirmation"]["operation_id"]
        or init["source_kind"]!=source["source_kind"] or str(init["source_id"])!=source["source_id"]
        or init["source_revision"]!=source["source_revision"] or init["no_prior_receipts"] is not True
        or str(init["actor_id"])!=str(confirmation["actor_id"])):
        raise HTTPException(409,"Receipt initialization integrity failure")
    return record


def _ledger_quantities(conn,ctx,ident,record):
    events=conn.execute("""SELECT operation_id,receipt_revision,site_id,actor_id,response,response_sha256
        FROM purchase_receipt_events WHERE tenant_id=%s AND company_id=%s AND draft_id=%s
        ORDER BY receipt_revision LIMIT %s""",(*_scope(ctx),ident,MAX_EVENTS+1)).fetchall()
    if len(events)>MAX_EVENTS:raise HTTPException(409,"Receipt ledger bound exceeded")
    positions=conn.execute("""SELECT p.*,e.receipt_revision,e.site_id AS receipt_site,j.site_id AS ledger_site,
        j.product_id AS ledger_product,j.qty AS ledger_quantity,j.action AS ledger_action
        FROM purchase_receipt_positions p JOIN purchase_receipt_events e
          ON (e.tenant_id,e.company_id,e.operation_id)=(p.tenant_id,p.company_id,p.operation_id)
        JOIN inventory_journal j ON (j.tenant_id,j.company_id,j.operation_id,j.entry_no)=
          (p.tenant_id,p.company_id,p.inventory_operation_id,p.inventory_entry_no)
        WHERE e.tenant_id=%s AND e.company_id=%s AND e.draft_id=%s
        ORDER BY e.receipt_revision,p.position""",(*_scope(ctx),ident)).fetchall()
    by_revision={};totals=[Decimal(0)]*len(record["data"]["lines"])
    for row in positions:
        pos=row["position"]
        if not 0<=pos<len(totals):raise HTTPException(409,"Invalid recorded receipt position")
        line=record["data"]["lines"][pos]
        if (str(row["product_id"])!=line["product_id"] or row["product_revision"]!=line["product_revision"]
            or row["quantity"]<=0 or row["quantity"]!=row["ledger_quantity"] or row["ledger_action"]!="receipt"
            or row["receipt_site"]!=row["ledger_site"] or row["product_id"]!=row["ledger_product"]):
            raise HTTPException(409,"Purchase-linked inventory journal mismatch")
        totals[pos]+=row["quantity"]
        if totals[pos]>Decimal(line["quantity"]):raise HTTPException(409,"Existing linked receipts exceed confirmed quantity")
        by_revision.setdefault(row["receipt_revision"],[]).append({"position":pos,"product_id":str(row["product_id"]),
              "product_revision":row["product_revision"],"quantity":format(row["quantity"],".3f"),
              "inventory_operation_id":str(row["inventory_operation_id"])})
    for revision,event in enumerate(events,1):
        response=event["response"]
        if (event["receipt_revision"]!=revision or _hash(response)!=event["response_sha256"]
            or response.get("operation_id")!=str(event["operation_id"]) or response.get("ledger_revision")!=revision
            or response.get("site_id")!=str(event["site_id"]) or response.get("actor_id")!=str(event["actor_id"])
            or response.get("booked_lines")!=by_revision.get(revision) or not by_revision.get(revision)):
            raise HTTPException(409,"Purchase receipt history integrity failure")
    return len(events),totals


def _state(conn,ctx,request,ident,revision,snapshot_hash,record):
    context=_receipt_context(conn,ctx,request,ident,revision,snapshot_hash)
    ledger_revision,totals=_ledger_quantities(conn,ctx,ident,record)
    lines=[]
    for line,received in zip(context["lines"],totals):
        remaining=Decimal(line["ordered_quantity"])-received
        lines.append({**line,"actual_received":format(received,".3f"),"remaining_quantity":format(remaining,".3f")})
    body={**{k:v for k,v in context.items() if k not in ("context_sha256","lines","candidate_only","actual_received_known","ledger_effect")},
          "receipt_initialized":True,"linked_receipts_only":True,"actual_received_known":True,"ledger_revision":ledger_revision,"lines":lines}
    return {**body,"ledger_context_sha256":_hash(body)}


@router.get("/{ident}/receipt-ledger")
def receipt_ledger(ident:str,request:Request,revision:int=Query(ge=1,le=9223372036854775807),
                   snapshot_sha256:str=Query(pattern=r"^[0-9a-f]{64}$"),ctx:AuthContext=Depends(require_context)):
    _check_pilot(request)
    with request.app.state.db.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        _auth(conn,ctx,request);_authorize(conn,ctx,request)
        identity=_uuid(ident);record=_initialized(conn,ctx,identity,revision,snapshot_sha256,request)
        return _state(conn,ctx,request,identity,revision,snapshot_sha256,record)


def _command_lines(payload):
    rows={}
    for line in payload.lines:
        if line.position in rows:raise HTTPException(422,"Duplicate receipt position")
        qty=Decimal(line.quantity)
        if not 0<qty<=1000000:raise HTTPException(422,"Invalid receipt quantity")
        rows[line.position]={"position":line.position,"product_id":_uuid(line.product_id),
                             "product_revision":line.product_revision,"quantity":format(qty,".3f")}
    return [rows[k] for k in sorted(rows)]


@router.post("/{ident}/receipt-ledger")
def book_receipt(ident:str,payload:ReceiptCommand,request:Request,ctx:AuthContext=Depends(require_context),
                 idempotency_key:str=Header(alias="Idempotency-Key")):
    _check_pilot(request)
    ident=_uuid(ident);operation=_idempotency(idempotency_key,payload.operation_id)
    site=_uuid(payload.site_id);lines=_command_lines(payload)
    evidence=_hash(" ".join(unicodedata.normalize("NFKC",payload.delivery_reference).split()).casefold())
    fingerprint=_hash({"purchase_id":ident,"purchase_revision":payload.purchase_revision,
                       "snapshot_sha256":payload.snapshot_sha256,"ledger_revision":payload.ledger_revision,
                       "ledger_context_sha256":payload.ledger_context_sha256,"site_id":site,
                       "delivery_reference":payload.delivery_reference,"lines":lines})
    try:
        with request.app.state.db.connection() as conn:
            _auth(conn,ctx,request,write=True);_authorize(conn,ctx,request)
            lock_scope(conn,ctx);_lock(conn,ctx)
            record=_initialized(conn,ctx,ident,payload.purchase_revision,payload.snapshot_sha256,request)
            origin=record["data"]["supplier_source"]
            prior=conn.execute("SELECT * FROM purchase_receipt_events WHERE tenant_id=%s AND company_id=%s AND operation_id=%s",(*_scope(ctx),operation)).fetchone()
            if prior:
                if (str(prior["actor_id"])!=str(ctx.user_id) or str(prior["draft_id"])!=ident or prior["request_sha256"]!=fingerprint
                    or _hash(prior["response"])!=prior["response_sha256"]):
                    raise HTTPException(409,"Receipt operation conflict")
                return prior["response"]
            state=_state(conn,ctx,request,ident,payload.purchase_revision,payload.snapshot_sha256,record)
            if state["ledger_revision"]!=payload.ledger_revision or state["ledger_context_sha256"]!=payload.ledger_context_sha256:
                raise HTTPException(412,"Receipt ledger or context changed")
            if not any(row["id"]==site for row in state["sites"]):raise HTTPException(404,"Warehouse unavailable")
            if conn.execute("""SELECT 1 FROM purchase_receipt_events WHERE tenant_id=%s AND company_id=%s
                AND source_kind=%s AND source_id=%s AND evidence_sha256=%s""",
                (*_scope(ctx),origin["source_kind"],origin["source_id"],evidence)).fetchone():
                raise HTTPException(409,"Delivery evidence already booked")
            booked=[]
            for line in lines:
                pos=line["position"]
                if pos>=len(state["lines"]):raise HTTPException(422,"Unknown purchase position")
                current=state["lines"][pos]
                if (current["product_id"],current["product_revision"])!=(line["product_id"],line["product_revision"]):
                    raise HTTPException(412,"Purchase position changed")
                if Decimal(line["quantity"])>Decimal(current["remaining_quantity"]):
                    raise HTTPException(422,"Receipt exceeds confirmed remaining quantity")
                child=str(uuid5(UUID(operation),f"sortware.purchase-receipt:{ident}:{pos}"))
                booked.append({**line,"inventory_operation_id":child})
            # Never mistake a pre-existing generic inventory command (even
            # with exactly the same payload) for a newly linked receipt.
            operations=[operation]+[line["inventory_operation_id"] for line in booked]
            if len(set(operations))!=len(operations) or conn.execute("""SELECT 1 FROM inventory_commands
                 WHERE tenant_id=%s AND company_id=%s AND operation_id=ANY(%s::uuid[]) LIMIT 1""",(*_scope(ctx),operations)).fetchone():
                raise HTTPException(409,"Inventory operation identity already used")
            for line in booked:
                try:
                    result=apply_inventory(conn,ctx,action="receipt",operation_id=line["inventory_operation_id"],
                         site_id=site,product_id=line["product_id"],quantity=line["quantity"])
                except InventoryConflict:raise HTTPException(409,"Inventory receipt conflict") from None
                entries=result.get("entries")
                if (result.get("operation_id")!=line["inventory_operation_id"] or result.get("product_id")!=line["product_id"]
                    or result.get("action")!="receipt" or type(entries) is not list or len(entries)!=1
                    or entries[0].get("site_id")!=site or entries[0].get("quantity")!=line["quantity"]):
                    raise HTTPException(409,"Inventory receipt result mismatch")
            amounts={line["position"]:Decimal(line["quantity"]) for line in booked}
            remaining=[{"position":line["position"],"actual_received":format(Decimal(line["actual_received"])+amounts.get(line["position"],0),".3f"),
                        "remaining_quantity":format(Decimal(line["remaining_quantity"])-amounts.get(line["position"],0),".3f")}
                       for line in state["lines"]]
            revision=payload.ledger_revision+1
            response={"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"purchase_id":ident,
                      "purchase_revision":payload.purchase_revision,"snapshot_sha256":payload.snapshot_sha256,
                      "operation_id":operation,"actor_id":str(ctx.user_id),"ledger_revision":revision,
                      "site_id":site,"delivery_reference":payload.delivery_reference,"booked_lines":booked,
                      "remaining":remaining,"inventory_booked":True}
            conn.execute("""INSERT INTO purchase_receipt_events
                (tenant_id,company_id,draft_id,receipt_revision,operation_id,actor_id,source_kind,source_id,site_id,
                 delivery_reference,evidence_sha256,request_sha256,response_sha256,response)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (*_scope(ctx),ident,revision,operation,ctx.user_id,origin["source_kind"],origin["source_id"],site,
                 payload.delivery_reference,evidence,fingerprint,_hash(response),Jsonb(response)))
            for line in booked:
                conn.execute("""INSERT INTO purchase_receipt_positions
                    (tenant_id,company_id,operation_id,position,product_id,product_revision,quantity,inventory_operation_id)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (*_scope(ctx),operation,line["position"],line["product_id"],line["product_revision"],
                     line["quantity"],line["inventory_operation_id"]))
            # All inventory commands and receipt rows share this outer transaction.
            return response
    except UniqueViolation:
        raise HTTPException(409,"Duplicate receipt operation or evidence") from None
