"""Explicit, company-scoped inventory pilot. No POS, issue, adjustment or finance.

Every request is authorized again in the command transaction; RLS is a
second scope fence. An explicit confirmation and matching UUID idempotency
header are necessary for every mutation. No generic stock write route.
"""
from typing import Literal
from uuid import UUID
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from psycopg.errors import UniqueViolation
from server.auth import AuthContext, require_context
from server.resources import _authorize, _scope
from server.inventory import InventoryConflict, apply_inventory

router = APIRouter(prefix="/api/v1/inventory", tags=["inventory pilot"])


class StrictDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Confirmation(StrictDTO):
    confirmed: Literal[True]

    @field_validator("confirmed", mode="before")
    @classmethod
    def explicit_confirmation(cls, value):
        if value is not True:
            raise ValueError("Explicit confirmation required")
        return value


class SiteCreate(Confirmation):
    id: str
    name: str = Field(min_length=1, max_length=160)


class SiteView(StrictDTO):
    id: str
    name: str
    active: bool


class SitePage(StrictDTO):
    items: list[SiteView]
    next_cursor: str | None


class BalanceView(StrictDTO):
    site_id: str
    product_id: str
    on_hand: str
    reserved: str
    available: str


class BalanceCursor(StrictDTO):
    site_id: str
    product_id: str


class BalancePage(StrictDTO):
    items: list[BalanceView]
    next_cursor: BalanceCursor | None


class InventoryCommand(Confirmation):
    operation_id: str
    action: Literal["receipt", "transfer", "reserve", "release"]
    site_id: str
    product_id: str
    quantity: str = Field(pattern=r"^[0-9]{1,10}(?:\.[0-9]{1,3})?$", max_length=14)
    reservation_id: str | None = None
    to_site_id: str | None = None


class JournalEntry(StrictDTO):
    site_id: str
    action: Literal["receipt", "transfer_out", "transfer_in", "reserve", "release"]
    quantity: str
    on_hand_before: str
    on_hand_after: str
    reserved_before: str
    reserved_after: str
    available_after: str


class CommandResult(StrictDTO):
    operation_id: str
    product_id: str
    action: Literal["receipt", "transfer", "reserve", "release"]
    reservation_id: str | None
    reservation_remaining: str | None
    entries: list[JournalEntry]


def _uuid(value):
    try:
        ident = UUID(value)
        if ident.int == 0:
            raise ValueError
        return str(ident)
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(422, "Invalid inventory identity") from None


def _idempotency(header, body_id):
    ident = _uuid(body_id)
    if _uuid(header) != ident:
        raise HTTPException(422, "Idempotency-Key must equal request UUID")
    return ident


def _site(row):
    return {"id": str(row["id"]), "name": row["name"], "active": row["active"]}


def _auth(conn, ctx, request, write=False):
    needed = "inventory.write" if write else "inventory.read"
    if ctx.role not in ("owner", "admin") or needed not in ctx.permissions:
        raise HTTPException(403,"Inventory pilot permission denied")
    _authorize(conn, ctx, request, write=write, permission_prefix="inventory")


def _lock(conn, ctx):
    tenant,company = _scope(ctx)
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                 (f"sortware.inventory:{tenant}:{company}",))


@router.get("/sites", response_model=SitePage)
def sites(request: Request, ctx: AuthContext = Depends(require_context), after: str | None = None,
          limit: int = Query(100, ge=1, le=500)):
    cursor = _uuid(after) if after is not None else None
    with request.app.state.db.connection() as conn:
        _auth(conn, ctx, request)
        where = " AND id>%s" if cursor else ""
        args = (*_scope(ctx),cursor,limit+1) if cursor else (*_scope(ctx),limit+1)
        rows = conn.execute("SELECT id,name,active FROM inventory_sites WHERE tenant_id=%s AND company_id=%s" + where + " ORDER BY id LIMIT %s", args).fetchall()
        more = len(rows)>limit
        page = [_site(r) for r in rows[:limit]]
        return {"items":page,"next_cursor":page[-1]["id"] if more else None}


@router.get("/sites/{ident}", response_model=SiteView)
def site(ident: str, request: Request, ctx: AuthContext = Depends(require_context)):
    ident = _uuid(ident)
    with request.app.state.db.connection() as conn:
        _auth(conn, ctx, request)
        row = conn.execute("SELECT id,name,active FROM inventory_sites WHERE tenant_id=%s AND company_id=%s AND id=%s",
                           (*_scope(ctx),ident)).fetchone()
        if not row:
            raise HTTPException(404,"Warehouse not available in company")
        return _site(row)


@router.post("/sites", response_model=SiteView, status_code=201)
def create_site(payload: SiteCreate, request: Request, ctx: AuthContext = Depends(require_context),
                idempotency_key: str = Header(alias="Idempotency-Key")):
    ident = _idempotency(idempotency_key,payload.id)
    name = payload.name.strip()
    if not name or any(ord(c)<32 or ord(c)==127 for c in name):
        raise HTTPException(422,"Invalid warehouse name")
    try:
        name.encode("utf-8")
    except UnicodeError:
        raise HTTPException(422,"Invalid warehouse name") from None
    with request.app.state.db.connection() as conn:
        _auth(conn, ctx, request, write=True)
        _lock(conn,ctx)
        row=conn.execute("SELECT id,name,active FROM inventory_sites WHERE tenant_id=%s AND company_id=%s AND id=%s",
                         (*_scope(ctx),ident)).fetchone()
        if row:
            if row["name"]!=name:
                raise HTTPException(409,"Warehouse idempotency conflict")
            return _site(row)
        try:
            row=conn.execute("""INSERT INTO inventory_sites(tenant_id,company_id,id,name)
                VALUES(%s,%s,%s,%s) RETURNING id,name,active""",(*_scope(ctx),ident,name)).fetchone()
        except UniqueViolation:
            raise HTTPException(409,"Warehouse name or identity conflict") from None
        return _site(row)


@router.get("/balances", response_model=BalancePage)
def balances(request: Request, ctx: AuthContext = Depends(require_context),
             site_id: str | None = None, product_id: str | None = None,
             after_site_id: str | None = None, after_product_id: str | None = None,
             limit: int = Query(100, ge=1, le=500)):
    if (after_site_id is None)!=(after_product_id is None):
        raise HTTPException(422,"Both inventory cursor fields required")
    query = """SELECT site_id, product_id, on_hand, reserved FROM inventory_balances
                 WHERE tenant_id=%s AND company_id=%s"""
    args = list(_scope(ctx))
    for key,value in (("site_id",site_id),("product_id",product_id)):
        if value is not None:
            query += " AND " + key + "=%s"
            args.append(_uuid(value))
    if after_site_id is not None:
        query += " AND (site_id,product_id)>(%s::uuid,%s::uuid)"
        args.extend((_uuid(after_site_id),_uuid(after_product_id)))
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request)
        rows=conn.execute(query+" ORDER BY site_id,product_id LIMIT %s",(*args,limit+1)).fetchall()
        page=[{"site_id":str(r["site_id"]),"product_id":str(r["product_id"]),"on_hand":format(r["on_hand"],".3f"),
               "reserved":format(r["reserved"],".3f"),"available":format(r["on_hand"]-r["reserved"],".3f")} for r in rows[:limit]]
        cursor={key:page[-1][key] for key in ("site_id","product_id")} if len(rows)>limit else None
        return {"items":page,"next_cursor":cursor}


@router.post("/commands", response_model=CommandResult)
def command(payload: InventoryCommand, request: Request, ctx: AuthContext = Depends(require_context),
            idempotency_key: str = Header(alias="Idempotency-Key")):
    ident = _idempotency(idempotency_key,payload.operation_id)
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request,write=True)
        try:
            return apply_inventory(conn,ctx,action=payload.action,operation_id=ident,
                                   site_id=payload.site_id,product_id=payload.product_id,quantity=payload.quantity,
                                   to_site_id=payload.to_site_id,reservation_id=payload.reservation_id)
        except InventoryConflict as exc:
            raise HTTPException(409,str(exc)) from None
