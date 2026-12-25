"""Central draft orders only. Explicit current master revisions; no issue/book/pay API."""
from collections import defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, ROUND_FLOOR
from hashlib import sha256
import json
import re
from uuid import UUID
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Request
from fastapi.responses import Response
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from server.auth import AuthContext, require_context
from server.resources import _authorize, _scope, _etag, _idempotency, _response, lock_scope

router = APIRouter(prefix="/api/v1", tags=["order drafts"])
_CENT = Decimal("0.01")
_QUANTITY = re.compile(r"[0-9]{1,7}(?:\.[0-9]{1,3})?\Z")
_MAX_TOTAL = Decimal("1000000000")
_MAX_UNIT = Decimal("1000000")
_CUSTOMER_FIELDS = ("kundennr","name","name2","strasse","plz","ort","land","adresszusatz")
_PRODUCT_FIELDS = ("artikelnr","name","einheit","beschreibung")


class _StrictDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class OrderLineInput(_StrictDTO):
    product_id: str
    product_revision: int = Field(ge=1, le=9223372036854775807)
    quantity: str = Field(pattern=r"^[0-9]{1,7}(?:\.[0-9]{1,3})?$")
    art: Literal["Ware","Dienstleistung"] | None = None


class OrderDraftInput(_StrictDTO):
    customer_id: str
    customer_revision: int = Field(ge=1, le=9223372036854775807)
    lines: list[OrderLineInput] = Field(min_length=1, max_length=100)
    note: str = Field(default="", max_length=8000)


class OrderDraftCreate(_StrictDTO):
    id: str
    data: OrderDraftInput


class OrderDraftReplace(_StrictDTO):
    data: OrderDraftInput


class CustomerSnapshot(_StrictDTO):
    kundennr: str
    name: str
    name2: str = None
    strasse: str = None
    plz: str = None
    ort: str = None
    land: str = None
    adresszusatz: str = None


class ProductSnapshot(_StrictDTO):
    artikelnr: str
    name: str
    einheit: str = None
    beschreibung: str = None
    unit_gross: str = Field(description="Exact configured GROSS price per unit, EUR decimal string.")
    tax_rate: str = Field(description="Explicit configured tax percentage, decimal string.")


class OrderLineSnapshot(OrderLineInput):
    product_snapshot: ProductSnapshot
    net: str
    vat: str
    gross: str


class TaxGroup(_StrictDTO):
    tax_rate: str
    gross: str
    vat: str
    net: str


class OrderTotals(_StrictDTO):
    currency: Literal["EUR"]
    gross: str
    vat: str
    net: str
    tax_groups: list[TaxGroup]


class OrderDraftData(_StrictDTO):
    customer_id: str
    customer_revision: int
    customer_snapshot: CustomerSnapshot
    lines: list[OrderLineSnapshot]
    note: str
    totals: OrderTotals
    status: Literal["draft"]


class OrderDraftRecord(_StrictDTO):
    id: str
    revision: int
    data: OrderDraftData


class OrderDraftPage(_StrictDTO):
    items: list[OrderDraftRecord]
    next_cursor: str | None


class OrderDraftEvent(_StrictDTO):
    cursor: int
    resource: Literal["order-drafts"]
    id: str
    revision: int
    action: Literal["create", "update", "followup"]
    occurred_at: str


class OrderDraftEventPage(_StrictDTO):
    items: list[OrderDraftEvent]
    next_cursor: int
    has_more: bool


def _bad(message="Invalid order draft payload"):
    return HTTPException(422, message)


def _uuid(value):
    if type(value) is not str:
        raise _bad()
    try:
        return str(UUID(value))
    except ValueError:
        raise _bad() from None


def _revision(value):
    if type(value) is not int or not 1<=value<=9223372036854775807:
        raise _bad("Master-data revision required")
    return value


def _quantity(value):
    if type(value) is not str or not _QUANTITY.fullmatch(value):
        raise _bad("Quantity must be a positive decimal string with at most three fractional digits")
    n=Decimal(value)
    if not 0<n<=1000000:
        raise _bad("Quantity outside pilot limits")
    return format(n.normalize(),"f")


def _command(payload, create):
    if type(payload) is not dict or set(payload)!=({"id","data"} if create else {"data"}):
        raise _bad()
    raw=payload["data"]
    if type(raw) is not dict or not {"customer_id","customer_revision","lines"}<=set(raw) or set(raw)-{"customer_id","customer_revision","lines","note"}:
        raise _bad()
    if type(raw["lines"]) is not list or not 1<=len(raw["lines"])<=100:
        raise _bad("One to 100 lines required")
    note=raw.get("note","")
    if type(note) is not str or len(note)>8000 or "\x00" in note:
        raise _bad("Invalid note")
    try:
        note.encode("utf-8")
    except UnicodeError:
        raise _bad("Invalid note") from None
    lines=[]
    for line in raw["lines"]:
        required={"product_id","product_revision","quantity"}
        if type(line) is not dict or not required<=set(line) or set(line)-required-{"art"}:
            raise _bad("Only product, revision, quantity and explicit line kind may be supplied")
        value={"product_id":_uuid(line["product_id"]),
               "product_revision":_revision(line["product_revision"]),
               "quantity":_quantity(line["quantity"])}
        if "art" in line:
            if line["art"] not in ("Ware","Dienstleistung"):raise _bad("Invalid line kind")
            value["art"]=line["art"]
        lines.append(value)
    data={"customer_id":_uuid(raw["customer_id"]),
          "customer_revision":_revision(raw["customer_revision"]),
          "lines":lines,"note":note.strip()}
    return _uuid(payload["id"]) if create else None,data


def _master(conn,ctx,kind,ident,revision):
    row=conn.execute("""SELECT data,revision FROM resource_records
       WHERE tenant_id=%s AND company_id=%s AND kind=%s AND id=%s FOR SHARE""",
       (*_scope(ctx),kind,ident)).fetchone()
    if not row:
        # Same response independent of whether the UUID exists in another company.
        raise HTTPException(404,"Referenced master data unavailable")
    if row["revision"]!=revision:
        raise HTTPException(409,"Referenced master data changed; refresh and review before saving")
    return row["data"]


def _catalog_decimal(data,key,max_value):
    value=data.get(key)
    if type(value) not in (int,float):
        raise _bad("Product requires an explicit configured gross price and tax rate")
    try:
        n=Decimal(str(value))
        if not n.is_finite() or not 0<=n<=max_value or n!=n.quantize(Decimal("0.0001")):
            raise _bad("Product price or tax outside pilot limits")
    except InvalidOperation:
        raise _bad("Invalid product price or tax") from None
    return n


def _cent(n):
    return n.quantize(_CENT,rounding=ROUND_HALF_UP)


def _allocate(raw,total):
    """Allocate nonnegative rounded money across ordered slots, largest remainder first."""
    floors=[n.quantize(_CENT,rounding=ROUND_FLOOR) for n in raw]
    remaining=int((total-sum(floors,Decimal(0)))/_CENT)
    if not 0<=remaining<=len(raw):
        raise RuntimeError("Rounded allocation invariant")
    ordered=sorted(range(len(raw)),key=lambda i:(raw[i]-floors[i],-i),reverse=True)
    for i in ordered[:remaining]:
        floors[i]+=_CENT
    return floors


def _strmoney(n):
    return format(n,".2f")


def _calculate(lines):
    # Local price semantics: vk_preis is GROSS. Group totals are reconciled to
    # once-rounded order gross; VAT is derived and HALF_UP rounded by tax group.
    by_rate=defaultdict(list)
    for i,line in enumerate(lines):
        by_rate[line["tax"]].append(i)
    total_raw=sum((line["raw"] for line in lines),Decimal(0))
    if total_raw>_MAX_TOTAL:
        raise _bad("Draft total outside pilot limit")
    total_gross=_cent(total_raw)
    buckets={rate:sum((lines[i]["raw"] for i in ids),Decimal(0)) for rate,ids in by_rate.items()}
    rounded={rate:_cent(gross) for rate,gross in buckets.items()}
    rest=total_gross-sum(rounded.values(),Decimal(0))
    if rest:
        priority=sorted(buckets,key=lambda rate:(buckets[rate]-rounded[rate],rate),reverse=rest>0)
        for rate in priority[:int(abs(rest)/_CENT)]:
            rounded[rate]+=_CENT.copy_sign(rest)
    total_tax=Decimal("0.00")
    tax_groups=[]
    for rate in sorted(by_rate,reverse=True):
        ids=by_rate[rate]
        gross=rounded[rate]
        tax=_cent(gross*rate/(100+rate))
        gross_parts=_allocate([lines[i]["raw"] for i in ids],gross)
        # Distribute group VAT in proportion to already allocated gross cents,
        # ensuring every line net>=0, including zero-rounded micro-lines.
        tax_parts=_allocate([part*tax/gross for part in gross_parts],tax) if gross else [Decimal("0.00") for _ in ids]
        for i,gg,tt in zip(ids,gross_parts,tax_parts):
            lines[i]["dto"].update(gross=_strmoney(gg),vat=_strmoney(tt),net=_strmoney(gg-tt))
        total_tax+=tax
        tax_groups.append({"tax_rate":format(rate.normalize(),"f"),"gross":_strmoney(gross),
                           "vat":_strmoney(tax),"net":_strmoney(gross-tax)})
    return {"currency":"EUR","gross":_strmoney(total_gross),"vat":_strmoney(total_tax),
            "net":_strmoney(total_gross-total_tax),"tax_groups":tax_groups}


def _snapshot(conn,ctx,data):
    customer=_master(conn,ctx,"customers",data["customer_id"],data["customer_revision"])
    if customer.get("archiviert"):
        raise _bad("Archived customer cannot be used")
    lines=[]
    for raw in data["lines"]:
        product=_master(conn,ctx,"products",raw["product_id"],raw["product_revision"])
        if product.get("aktiv") is False or product.get("steuer_umschaltbar") is True:
            raise _bad("Inactive or variable-tax product is not supported in this pilot")
        unit=_catalog_decimal(product,"vk_preis",_MAX_UNIT)
        tax=_catalog_decimal(product,"mwst",Decimal(100))
        snap={key:product[key] for key in _PRODUCT_FIELDS if key in product}
        snap.update(unit_gross=format(unit.normalize(),"f"),tax_rate=format(tax.normalize(),"f"))
        line={**raw,"product_snapshot":snap}
        lines.append({"dto":line,"tax":tax,"raw":Decimal(raw["quantity"])*unit})
    totals=_calculate(lines)
    return {**data,"customer_snapshot":{key:customer[key] for key in _CUSTOMER_FIELDS if key in customer},
            "lines":[line["dto"] for line in lines],"totals":totals,"status":"draft"}


def _dto(row):
    return {"id":str(row["id"]),"revision":row["revision"],"data":row["data"]}


def _row(conn,ctx,ident):
    return conn.execute("""SELECT id,revision,data,locked_by_confirmation FROM order_drafts
       WHERE tenant_id=%s AND company_id=%s AND id=%s""", (*_scope(ctx),ident)).fetchone()


def _event(conn,ctx,ident,revision,action,*,followup_id=None):
    conn.execute("""INSERT INTO order_draft_cursor(tenant_id,company_id) VALUES(%s,%s)
          ON CONFLICT DO NOTHING""",_scope(ctx))
    cursor=conn.execute("""UPDATE order_draft_cursor SET cursor=cursor+1
          WHERE tenant_id=%s AND company_id=%s RETURNING cursor""",_scope(ctx)).fetchone()["cursor"]
    conn.execute("""INSERT INTO order_draft_events(tenant_id,company_id,cursor,actor_id,record_id,revision,action,followup_id)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s)""",(*_scope(ctx),cursor,ctx.user_id,ident,revision,action,followup_id))


def _mutate(request,ctx,ident,data,key,revision):
    create=revision is None
    fingerprint=sha256(json.dumps([str(ident),revision,data],sort_keys=True,ensure_ascii=False,
                                  separators=(",",":")).encode()).hexdigest()
    try:
        with request.app.state.db.connection() as conn:
            _authorize(conn,ctx,request,write=True,permission_prefix="order_draft")
            # Same company mutex as master-data mutations. References and prices
            # are resolved atomically against current master revisions.
            lock_scope(conn,ctx)
            prior=conn.execute("""SELECT request_hash,response,status FROM order_draft_commands
               WHERE tenant_id=%s AND company_id=%s AND actor_id=%s AND command_key=%s""",
               (*_scope(ctx),ctx.user_id,key)).fetchone()
            if prior:
                if prior["request_hash"]!=fingerprint:
                    raise HTTPException(409,"Idempotency-Key already used for a different draft command")
                return _response(prior["response"],prior["status"])
            current=_row(conn,ctx,ident)
            if create and UUID(ident).version!=4:raise HTTPException(422,"New order draft requires UUIDv4")
            if create and current:
                raise HTTPException(409,"Draft already exists")
            if not create:
                if not current:
                    raise HTTPException(404,"Draft not found")
                if current["locked_by_confirmation"]:
                    raise HTTPException(409,"Draft already internally confirmed")
                if current["revision"]!=revision:
                    raise HTTPException(412,"Draft revision changed")
            snapshot=_snapshot(conn,ctx,data)
            if create:
                row=conn.execute("""INSERT INTO order_drafts(tenant_id,company_id,id,customer_id,revision,data)
                   VALUES(%s,%s,%s,%s,1,%s) RETURNING id,revision,data""",
                   (*_scope(ctx),ident,data["customer_id"],Jsonb(snapshot))).fetchone()
            else:
                row=conn.execute("""UPDATE order_drafts SET customer_id=%s,revision=revision+1,data=%s,
                   updated_at=clock_timestamp() WHERE tenant_id=%s AND company_id=%s AND id=%s
                   RETURNING id,revision,data""",(data["customer_id"],Jsonb(snapshot),*_scope(ctx),ident)).fetchone()
                conn.execute("""DELETE FROM order_draft_products WHERE tenant_id=%s AND company_id=%s AND order_id=%s""",
                             (*_scope(ctx),ident))
            for line_no,line in enumerate(data["lines"],start=1):
                conn.execute("""INSERT INTO order_draft_products(tenant_id,company_id,order_id,line_no,product_id)
                    VALUES(%s,%s,%s,%s,%s)""",(*_scope(ctx),ident,line_no,line["product_id"]))
            dto,status=_dto(row),201 if create else 200
            _event(conn,ctx,ident,row["revision"],"create" if create else "update")
            conn.execute("""INSERT INTO order_draft_commands(tenant_id,company_id,actor_id,command_key,request_hash,response,status)
                 VALUES(%s,%s,%s,%s,%s,%s,%s)""",(*_scope(ctx),ctx.user_id,key,fingerprint,Jsonb(dto),status))
            return _response(dto,status)
    except UniqueViolation:
        raise HTTPException(409,"Draft already exists") from None


@router.get("/order-draft-events", response_model=OrderDraftEventPage,
            description="Read the independent company draft-order metadata event cursor.")
def events(request:Request,after:int=Query(0,ge=0,le=9223372036854775807),
           limit:int=Query(100,ge=1,le=250),ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request,permission_prefix="order_draft")
        rows=conn.execute("""SELECT cursor,COALESCE(followup_id,record_id) AS record_id,revision,action,occurred_at FROM order_draft_events
            WHERE tenant_id=%s AND company_id=%s AND cursor>%s AND (%s OR action<>'followup') ORDER BY cursor LIMIT %s""",
            (*_scope(ctx),after,request.app.state.db.config.followup_draft_pilot,limit+1)).fetchall()
        items=[{"cursor":r["cursor"],"resource":"order-drafts","id":str(r["record_id"]),
                "revision":r["revision"],"action":r["action"],"occurred_at":r["occurred_at"].isoformat()} for r in rows[:limit]]
        return {"items":items,"next_cursor":items[-1]["cursor"] if items else after,"has_more":len(rows)>limit}


@router.get("/order-drafts", response_model=OrderDraftPage, response_model_exclude_unset=True,
            description="List draft-only records by UUID keyset; no invoices or payments.")
def list_drafts(request:Request,cursor:UUID|None=Query(None),limit:int=Query(100,ge=1,le=250),
                ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request,permission_prefix="order_draft")
        args=_scope(ctx)
        sql="SELECT id,revision,data FROM order_drafts WHERE tenant_id=%s AND company_id=%s AND NOT locked_by_confirmation"
        if cursor is not None:
            sql+=" AND id>%s"; args+=(cursor,)
        rows=conn.execute(sql+" ORDER BY id LIMIT %s",(*args,limit+1)).fetchall()
        items=[_dto(row) for row in rows[:limit]]
        return {"items":items,"next_cursor":items[-1]["id"] if len(rows)>limit else None}


@router.get("/order-drafts/{ident}", response_model=OrderDraftRecord, response_model_exclude_unset=True,
            description="Read the frozen server-calculated draft snapshot and ETag.")
def get_draft(ident:UUID,request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request,permission_prefix="order_draft")
        row=_row(conn,ctx,ident)
        if not row:
            raise HTTPException(404,"Draft not found")
        return _response(_dto(row))


@router.get("/order-drafts/{ident}/preview",response_class=Response,
            responses={200:{"content":{"application/pdf":{"schema":{"type":"string","format":"binary"}}}}},
            description="Read-only nonbinding preview of exact current draft and configured company revisions. Never issues a document.")
def preview_draft(ident:UUID,request:Request,company_revision:int=Query(...,ge=1,le=9223372036854775807),
                  if_match:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    from server.company_profiles import CompanyData
    from server.draft_preview import render_draft_preview,PreviewUnavailable
    revision = _etag(if_match)
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request,permission_prefix="order_draft")
        _authorize(conn,ctx,request,permission_prefix="company_profile")
        _authorize(conn,ctx,request)
        # One MVCC statement captures an unambiguous draft/profile pair. No
        # command/event/cursor mutation in this GET, even for an empty profile.
        row=conn.execute("""SELECT d.id,d.revision,d.data,d.locked_by_confirmation,
                   p.revision AS company_revision,p.data AS profile_data
           FROM order_drafts d LEFT JOIN company_profiles p ON p.tenant_id=d.tenant_id AND p.company_id=d.company_id
           WHERE d.tenant_id=%s AND d.company_id=%s AND d.id=%s""",(*_scope(ctx),ident)).fetchone()
        if not row:raise HTTPException(404,"Draft not found")
        if row["locked_by_confirmation"]:raise HTTPException(409,"Draft is no longer an editable draft")
        if row["revision"]!=revision:raise HTTPException(412,"Draft revision changed")
        if not row["company_revision"]:raise HTTPException(409,"Company profile not configured")
        if row["company_revision"]!=company_revision:raise HTTPException(412,"Company profile revision changed")
        try:
            profile=CompanyData.model_validate(row["profile_data"]).model_dump()
            if not profile["adresse_zeilen"]:raise ValueError("Missing address")
        except (ValueError,TypeError):raise HTTPException(409,"Valid company name and address required") from None
        try:
            saved=row["data"]
            OrderDraftData.model_validate(saved)
            raw={"customer_id":saved["customer_id"],"customer_revision":saved["customer_revision"],
                 "lines":[{k:line[k] for k in ("product_id","product_revision","quantity","art") if k in line} for line in saved["lines"]],
                 "note":saved["note"]}
            # Never render an old price/customer address as current; verify
            # every master revision through the same authoritative calculator.
            _,raw=_command({"data":raw},False)
            if _snapshot(conn,ctx,raw)!=saved:raise HTTPException(409,"Saved draft no longer matches master data")
        except (KeyError,TypeError,ValueError):raise HTTPException(409,"Invalid stored draft snapshot") from None
    # Release the DB transaction before expensive, bounded ReportLab rendering.
    try:pdf=render_draft_preview(profile,saved,revision,company_revision)
    except PreviewUnavailable:raise HTTPException(422,"Complete draft preview cannot be rendered") from None
    except ImportError:raise HTTPException(503,"Preview renderer unavailable") from None
    return Response(pdf,media_type="application/pdf",headers={"Cache-Control":"no-store","ETag":f'"{revision}"',
        "X-Draft-Id":str(ident),"X-Company-Profile-Revision":str(company_revision),
        "X-Content-SHA256":sha256(pdf).hexdigest(),"Content-Disposition":'inline; filename="Auftragsentwurf-Vorschau.pdf"'})


@router.post("/order-drafts", status_code=201, response_model=OrderDraftRecord, response_model_exclude_unset=True,
             description="Create draft only. Required current customer/product revisions and Idempotency-Key. No client totals.")
def create_draft(request:Request,payload:OrderDraftCreate=Body(...),idempotency_key:str|None=Header(None),
                 ctx:AuthContext=Depends(require_context)):
    ident,data=_command(payload.model_dump(exclude_unset=True),True)
    return _mutate(request,ctx,ident,data,_idempotency(idempotency_key),None)


@router.put("/order-drafts/{ident}", response_model=OrderDraftRecord, response_model_exclude_unset=True,
            description="Replace draft with exact If-Match, current master revisions and Idempotency-Key; no issue/book/pay.")
def replace_draft(ident:UUID,request:Request,payload:OrderDraftReplace=Body(...),idempotency_key:str|None=Header(None),
                  if_match:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    _,data=_command(payload.model_dump(exclude_unset=True),False)
    return _mutate(request,ctx,ident,data,_idempotency(idempotency_key),_etag(if_match))
