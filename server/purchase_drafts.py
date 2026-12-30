"""Internal incoming purchase drafts; no stock receipt, issuance or payment."""
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
import json
from typing import Literal
from uuid import uuid4
from server.document_issuer import capture
from fastapi import APIRouter,Depends,Header,HTTPException,Query,Request
from pydantic import Field,field_validator
from psycopg.types.json import Jsonb
from server.inventory_api import StrictDTO,Confirmation,_auth,_lock,_uuid,_idempotency
from server.auth import AuthContext,require_context
from server.resources import _scope,lock_scope,_authorize
from server.supplier_references import resolve_reference
from server.orders import _master

router=APIRouter(prefix="/api/v1/inventory/purchase-drafts",tags=["purchase drafts"])

class Line(StrictDTO):
    product_id:str
    product_revision:int=Field(ge=1)
    quantity:str=Field(pattern=r"^[0-9]{1,7}(?:\.[0-9]{1,3})?$",max_length=11)
    unit_ek:str=Field(pattern=r"^[0-9]{1,8}(?:\.[0-9]{1,2})?$",max_length=11)

class DraftData(StrictDTO):
    supplier_id:str
    supplier_revision:int=Field(ge=1)
    note:str=Field(default="",max_length=1000)
    lines:list[Line]=Field(min_length=1,max_length=200)
    @field_validator("note")
    @classmethod
    def note_check(cls,value):
        if any(ord(c)<32 or ord(c)==127 for c in value):raise ValueError("Invalid draft note")
        value.encode("utf-8");return value.strip()

class SupplierSource(StrictDTO):
    source_kind:Literal["suppliers","customers","company-profile"]
    source_id:str
    source_revision:int=Field(ge=1,le=9223372036854775807)

class TypedDraftData(StrictDTO):
    supplier_source:SupplierSource
    note:str=Field(default="",max_length=1000)
    lines:list[Line]=Field(min_length=1,max_length=200)
    @field_validator("note")
    @classmethod
    def note_check(cls,value):
        return DraftData.note_check(value)

TYPED_HEADER="X-Sortware-Purchase-Sources"
TYPED_VERSION="typed-v1"
STRUCTURED_VERSION="typed-v2"

def typed_requested(request):return request.headers.get(TYPED_HEADER) in (TYPED_VERSION,STRUCTURED_VERSION)
def structured_requested(request):return request.headers.get(TYPED_HEADER)==STRUCTURED_VERSION

def _visible(data,request):
    if "supplier_source" not in data:return True
    if not typed_requested(request):return False
    return structured_requested(request) or "address" not in data["supplier_snapshot"]

class DraftCommand(StrictDTO):
    operation_id:str
    revision:int=Field(ge=0,le=9223372036854775806)
    data:DraftData|TypedDraftData


def _hash(data):return sha256(json.dumps(data,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()).hexdigest()


def _dto(ctx,row,confirmation=None):
    result={"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"id":str(row["id"]),"revision":row["revision"],"data":row["data"]}
    if confirmation is not None:
        if row["revision"]!=confirmation["draft_revision"] or row["data"]!=confirmation["snapshot"] or _hash(row["data"])!=confirmation["snapshot_sha256"]:raise HTTPException(409,"Confirmed purchase draft failed snapshot integrity")
        result["confirmation"]={"status":"confirmed_internal","reference":"EK-INT-"+str(confirmation["internal_reference"]),"draft_revision":confirmation["draft_revision"],"operation_id":str(confirmation["operation_id"]),"issuer":confirmation["issuer"],"snapshot_sha256":confirmation["snapshot_sha256"],"confirmed_at":confirmation["confirmed_at"].isoformat()}
    return result


def _confirmation(conn,ctx,ident):
    return conn.execute("SELECT * FROM purchase_internal_confirmations WHERE tenant_id=%s AND company_id=%s AND draft_id=%s",(*_scope(ctx),ident)).fetchone()


def _snapshot(conn,ctx,data,*,structured=False):
    if isinstance(data,TypedDraftData):
        origin=data.supplier_source
        sid=_uuid(origin.source_id)
        source=resolve_reference(conn,ctx,origin.source_kind,sid,origin.source_revision)
        supplier=source["data"]
        if origin.source_kind=="suppliers" and str(supplier.get("status","Aktiv")).casefold()!="aktiv":raise HTTPException(422,"Supplier inactive")
        identity={"supplier_source":{k:source[k] for k in ("source_kind","source_id","source_revision")}}
        if structured:
            # Raw authoritative source fields, no inferred address or synthetic
            # vendor number. Company address lines are preserved verbatim.
            address_fields=("adresse_zeilen",) if origin.source_kind=="company-profile" else ("name2","strasse","adresszusatz","plz","ort","land")
            supplier_snapshot={"name":supplier["name"],"address":{k:supplier[k] for k in address_fields if k in supplier}}
            if origin.source_kind=="suppliers":supplier_snapshot["lieferantennr"]=supplier["lieferantennr"]
        else:
            # Previous typed development API response; never confirmable
            # until explicitly resaved with the newer negotiated shape.
            label=supplier.get("lieferantennr") if origin.source_kind=="suppliers" else ("Kundenreferenz" if origin.source_kind=="customers" else "Firmenreferenz")
            supplier_snapshot={"lieferantennr":label,"name":supplier["name"]}
    else:
        sid=_uuid(data.supplier_id);supplier=_master(conn,ctx,"suppliers",sid,data.supplier_revision)
        if str(supplier.get("status","Aktiv")).casefold()!="aktiv":raise HTTPException(422,"Supplier inactive")
        identity={"supplier_id":sid,"supplier_revision":data.supplier_revision}
        supplier_snapshot={"lieferantennr":supplier["lieferantennr"],"name":supplier["name"]}
    lines=[];total=Decimal(0)
    for line in data.lines:
        ident=_uuid(line.product_id);product=_master(conn,ctx,"products",ident,line.product_revision)
        if product.get("aktiv",True) is not True:raise HTTPException(422,"Article inactive")
        q=Decimal(line.quantity);ek=Decimal(line.unit_ek)
        if not 0<q<=1000000 or not 0<=ek<=10000000:raise HTTPException(422,"Purchase amount outside pilot limits")
        value=(q*ek).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP);total+=value
        lines.append({"product_id":ident,"product_revision":line.product_revision,"product_snapshot":{"artikelnr":product["artikelnr"],"name":product["name"]},"quantity":format(q,"f"),"unit_ek":format(ek,".2f"),"total":format(value,".2f")})
    return {"status":"draft",**identity,"supplier_snapshot":supplier_snapshot,"note":data.note,"lines":lines,"total":format(total,".2f")}

@router.get("")
def list_drafts(request:Request,ctx:AuthContext=Depends(require_context),after:str|None=None,limit:int=Query(100,ge=1,le=500)):
    cursor=_uuid(after) if after is not None else None
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request)
        where=" AND id>%s" if cursor else "";args=(*_scope(ctx),cursor,limit+1) if cursor else (*_scope(ctx),limit+1)
        visibility="" if structured_requested(request) else (" AND NOT (data ? 'supplier_source' AND (data->'supplier_snapshot') ? 'address')" if typed_requested(request) else " AND NOT (data ? 'supplier_source')")
        rows=conn.execute("SELECT id,revision,data FROM purchase_drafts WHERE tenant_id=%s AND company_id=%s"+visibility+where+" ORDER BY id LIMIT %s",args).fetchall()
        ids=[r["id"] for r in rows[:limit]]
        confirmed={r["draft_id"]:r for r in conn.execute("SELECT * FROM purchase_internal_confirmations WHERE tenant_id=%s AND company_id=%s AND draft_id=ANY(%s::uuid[])",(*_scope(ctx),ids)).fetchall()}
        return {"items":[_dto(ctx,row,confirmed.get(row["id"])) for row in rows[:limit]],"next_cursor":str(rows[limit-1]["id"]) if len(rows)>limit else None}

@router.get("/{ident}")
def get_draft(ident:str,request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request);row=conn.execute("SELECT id,revision,data FROM purchase_drafts WHERE tenant_id=%s AND company_id=%s AND id=%s",(*_scope(ctx),_uuid(ident))).fetchone()
        if row is None or not _visible(row["data"],request):raise HTTPException(404,"Purchase draft unavailable")
        return _dto(ctx,row,_confirmation(conn,ctx,row["id"]))

@router.put("/{ident}")
def save_draft(ident:str,payload:DraftCommand,request:Request,ctx:AuthContext=Depends(require_context),idempotency_key:str=Header(alias="Idempotency-Key")):
    ident=_uuid(ident);key=_idempotency(idempotency_key,payload.operation_id)
    fingerprint=sha256(json.dumps([ident,payload.revision,payload.data.model_dump()],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request,write=True)
        if isinstance(payload.data,TypedDraftData):
            if not typed_requested(request):raise HTTPException(422,"Typed supplier negotiation required")
            _authorize(conn,ctx,request)
            if payload.data.supplier_source.source_kind=="company-profile":
                _authorize(conn,ctx,request,permission_prefix="company_profile")
        lock_scope(conn,ctx);_lock(conn,ctx)
        prior=conn.execute("SELECT actor_id,fingerprint,response FROM purchase_draft_commands WHERE tenant_id=%s AND company_id=%s AND operation_id=%s",(*_scope(ctx),key)).fetchone()
        if prior:
            if str(prior["actor_id"])!=str(ctx.user_id) or prior["fingerprint"]!=fingerprint:raise HTTPException(409,"Purchase operation conflict")
            if not _visible(prior["response"]["data"],request):raise HTTPException(404,"Purchase draft unavailable")
            return prior["response"]
        old=conn.execute("SELECT revision,data FROM purchase_drafts WHERE tenant_id=%s AND company_id=%s AND id=%s",(*_scope(ctx),ident)).fetchone()
        if old is not None and not _visible(old["data"],request):raise HTTPException(404,"Purchase draft unavailable")
        if _confirmation(conn,ctx,ident):raise HTTPException(409,"Internally confirmed purchase draft is immutable")
        if old is not None and "supplier_source" in old["data"]:
            if not isinstance(payload.data,TypedDraftData):raise HTTPException(409,"Typed draft cannot be downgraded")
        if (old is None and payload.revision!=0) or (old is not None and old["revision"]!=payload.revision):raise HTTPException(412,"Purchase draft revision changed")
        data=_snapshot(conn,ctx,payload.data,structured=structured_requested(request));revision=payload.revision+1
        row=conn.execute("""INSERT INTO purchase_drafts(tenant_id,company_id,id,revision,data) VALUES(%s,%s,%s,%s,%s)
            ON CONFLICT(tenant_id,company_id,id) DO UPDATE SET revision=EXCLUDED.revision,data=EXCLUDED.data,updated_at=clock_timestamp() RETURNING id,revision,data""",(*_scope(ctx),ident,revision,Jsonb(data))).fetchone()
        result=_dto(ctx,row)
        conn.execute("INSERT INTO purchase_draft_commands(tenant_id,company_id,operation_id,actor_id,draft_id,fingerprint,response) VALUES(%s,%s,%s,%s,%s,%s,%s)",(*_scope(ctx),key,ctx.user_id,ident,fingerprint,Jsonb(result)))
        return result


class ConfirmCommand(Confirmation):
    operation_id:str
    revision:int=Field(ge=1)
    snapshot_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    receipt_initialization:Literal["confirmed_no_prior_receipts"]|None=None

@router.post("/{ident}/confirm-internal")
def confirm_internal(ident:str,payload:ConfirmCommand,request:Request,ctx:AuthContext=Depends(require_context),idempotency_key:str=Header(alias="Idempotency-Key")):
    ident=_uuid(ident);key=_idempotency(idempotency_key,payload.operation_id)
    receipt_enabled=request.app.state.db.config.purchase_linked_receipt_pilot
    if payload.receipt_initialization is not None and not receipt_enabled:raise HTTPException(403,"Linked receipt initialization disabled")
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request,write=True);lock_scope(conn,ctx);_lock(conn,ctx)
        row=conn.execute("SELECT id,revision,data FROM purchase_drafts WHERE tenant_id=%s AND company_id=%s AND id=%s FOR UPDATE",(*_scope(ctx),ident)).fetchone()
        if row is None or not _visible(row["data"],request):raise HTTPException(404,"Purchase draft unavailable")
        data=row["data"]
        typed="supplier_source" in data
        if typed:
            if not structured_requested(request) or "address" not in data["supplier_snapshot"]:
                raise HTTPException(409,"Typed draft requires current address snapshot")
            _authorize(conn,ctx,request)
            if data["supplier_source"]["source_kind"]=="company-profile":_authorize(conn,ctx,request,permission_prefix="company_profile")
        if payload.receipt_initialization is not None and not (typed and structured_requested(request) and "address" in data["supplier_snapshot"]):
            raise HTTPException(422,"Fresh typed receipt initialization required")
        prior=conn.execute("SELECT * FROM purchase_internal_confirmations WHERE tenant_id=%s AND company_id=%s AND (draft_id=%s OR operation_id=%s)",(*_scope(ctx),ident,key)).fetchall()
        if prior:
            existing=prior[0]
            if len(prior)!=1 or str(existing["draft_id"])!=ident or str(existing["operation_id"])!=key or str(existing["actor_id"])!=str(ctx.user_id) or existing["draft_revision"]!=payload.revision or existing["snapshot_sha256"]!=payload.snapshot_sha256:raise HTTPException(409,"Purchase internal confirmation already exists or operation conflicts")
            if receipt_enabled:
                marked=conn.execute("SELECT 1 FROM purchase_receipt_initializations WHERE tenant_id=%s AND company_id=%s AND draft_id=%s",(*_scope(ctx),ident)).fetchone()
                if bool(marked)!=(payload.receipt_initialization is not None):raise HTTPException(409,"Cannot change receipt initialization on confirmation replay")
            return _dto(ctx,row,existing)
        if row["revision"]!=payload.revision:raise HTTPException(412,"Purchase draft revision changed")
        if _hash(data)!=payload.snapshot_sha256:raise HTTPException(409,"Purchase draft snapshot changed")
        try:
            identity=("supplier_source","note") if typed else ("supplier_id","supplier_revision","note")
            model=TypedDraftData if typed else DraftData
            source=model.model_validate({**{k:data[k] for k in identity},"lines":[{k:l[k] for k in ("product_id","product_revision","quantity","unit_ek")} for l in data["lines"]]})
            rebuilt=_snapshot(conn,ctx,source,structured=typed);issuer=capture(conn,ctx)
        except (ValueError,TypeError,KeyError):raise HTTPException(409,"Purchase snapshot invalid") from None
        if rebuilt!=data:raise HTTPException(409,"Purchase draft differs from authoritative master data")
        confirmed=conn.execute("""INSERT INTO purchase_internal_confirmations(tenant_id,company_id,draft_id,draft_revision,operation_id,actor_id,issuer,internal_reference,snapshot_sha256,snapshot) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",(*_scope(ctx),ident,payload.revision,key,ctx.user_id,issuer,uuid4(),payload.snapshot_sha256,Jsonb(data))).fetchone()
        if payload.receipt_initialization is not None:
            from server.purchase_receipts import initialize_receipt_ledger
            initialize_receipt_ledger(conn,ctx,data,confirmed)
        return _dto(ctx,row,confirmed)

# ----------------------- Receipt candidate only -----------------------
# Generic inventory receipt has no purchase-line/evidence relation. This
# endpoint deliberately does not call apply_inventory or persist a receipt.
# The displayed ceiling is the confirmed quantity, not an actual open balance.

class ReceiptPreviewLine(StrictDTO):
    position:int=Field(ge=0,le=199)
    product_id:str
    product_revision:int=Field(ge=1,le=9223372036854775807)
    quantity:str=Field(pattern=r"^[0-9]{1,7}(?:\.[0-9]{1,3})?$",max_length=11)

class ReceiptPreview(StrictDTO):
    purchase_revision:int=Field(ge=1,le=9223372036854775807)
    snapshot_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    context_sha256:str=Field(pattern=r"^[0-9a-f]{64}$")
    site_id:str
    lines:list[ReceiptPreviewLine]=Field(min_length=1,max_length=200)


def _receipt_context(conn,ctx,request,ident,revision,snapshot_hash):
    _auth(conn,ctx,request)
    _authorize(conn,ctx,request)
    row=conn.execute("SELECT id,revision,data FROM purchase_drafts WHERE tenant_id=%s AND company_id=%s AND id=%s",(*_scope(ctx),ident)).fetchone()
    if row is None or not _visible(row["data"],request):raise HTTPException(404,"Purchase draft unavailable")
    if row["revision"]!=revision:raise HTTPException(412,"Purchase revision changed")
    confirmation=_confirmation(conn,ctx,ident)
    if confirmation is None:raise HTTPException(409,"Internal purchase confirmation required")
    record=_dto(ctx,row,confirmation);data=record["data"];metadata=record["confirmation"]
    if metadata["snapshot_sha256"]!=snapshot_hash:raise HTTPException(409,"Purchase snapshot changed")
    typed="supplier_source" in data
    if typed and data["supplier_source"]["source_kind"]=="company-profile":
        _authorize(conn,ctx,request,permission_prefix="company_profile")
    # Repeatable-read transaction avoids a mixed snapshot while current
    # source/item revisions and active sites are checked. No ledger locks or
    # mutations are necessary for this advisory candidate.
    try:
        identity=("supplier_source","note") if typed else ("supplier_id","supplier_revision","note")
        model=TypedDraftData if typed else DraftData
        source=model.model_validate({**{k:data[k] for k in identity},
            "lines":[{k:l[k] for k in ("product_id","product_revision","quantity","unit_ek")} for l in data["lines"]]})
        rebuilt=_snapshot(conn,ctx,source,structured=typed and "address" in data["supplier_snapshot"])
    except (ValueError,TypeError,KeyError):raise HTTPException(409,"Invalid confirmed purchase snapshot") from None
    if rebuilt!=data:raise HTTPException(409,"Confirmed master data changed")
    origin=data["supplier_source"] if typed else {"source_kind":"suppliers","source_id":data["supplier_id"],"source_revision":data["supplier_revision"]}
    sites=conn.execute("SELECT id,name FROM inventory_sites WHERE tenant_id=%s AND company_id=%s AND active ORDER BY id LIMIT 501",_scope(ctx)).fetchall()
    if len(sites)>500:raise HTTPException(409,"Warehouse list exceeds preview bound")
    lines=[{"position":index,"product_id":line["product_id"],"product_revision":line["product_revision"],
            "product_snapshot":line["product_snapshot"],"ordered_quantity":format(Decimal(line["quantity"]),".3f"),
            "unit_ek":line["unit_ek"],"actual_received":None} for index,line in enumerate(data["lines"])]
    body={"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"purchase_id":ident,
          "purchase_revision":revision,"snapshot_sha256":snapshot_hash,"confirmation_reference":metadata["reference"],
          "source":origin,"supplier_snapshot":data["supplier_snapshot"],"candidate_only":True,"ledger_effect":False,
          "actual_received_known":False,"sites":[{"id":str(s["id"]),"name":s["name"]} for s in sites],"lines":lines}
    return {**body,"context_sha256":_hash(body)}


@router.get("/{ident}/receipt-context")
def receipt_context(ident:str,request:Request,revision:int=Query(ge=1,le=9223372036854775807),
                    snapshot_sha256:str=Query(pattern=r"^[0-9a-f]{64}$"),ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        return _receipt_context(conn,ctx,request,_uuid(ident),revision,snapshot_sha256)


@router.post("/{ident}/receipt-preview")
def receipt_preview(ident:str,payload:ReceiptPreview,request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        context=_receipt_context(conn,ctx,request,_uuid(ident),payload.purchase_revision,payload.snapshot_sha256)
        if context["context_sha256"]!=payload.context_sha256:raise HTTPException(412,"Receipt preview context changed")
        site=_uuid(payload.site_id)
        if not any(s["id"]==site for s in context["sites"]):raise HTTPException(404,"Warehouse unavailable")
        submitted={}
        for line in payload.lines:
            if line.position in submitted or line.position>=len(context["lines"]):raise HTTPException(422,"Invalid or duplicate purchase position")
            orderline=context["lines"][line.position];qty=Decimal(line.quantity)
            if _uuid(line.product_id)!=orderline["product_id"] or line.product_revision!=orderline["product_revision"]:
                raise HTTPException(412,"Purchase position identity changed")
            if not 0<qty<=Decimal(orderline["ordered_quantity"]):raise HTTPException(422,"Quantity exceeds confirmed purchase position")
            submitted[line.position]=qty
        lines=[]
        for line in context["lines"]:
            proposed=submitted.get(line["position"],Decimal(0));maximum=Decimal(line["ordered_quantity"])
            lines.append({**line,"proposed_quantity":format(proposed,".3f"),
                          "remaining_if_proposed":format(maximum-proposed,".3f")})
        result={**{k:context[k] for k in ("tenant_id","company_id","purchase_id","purchase_revision","snapshot_sha256","context_sha256",
                                        "candidate_only","ledger_effect","actual_received_known")},
                "site_id":site,"lines":lines}
        return {**result,"candidate_sha256":_hash(result)}
