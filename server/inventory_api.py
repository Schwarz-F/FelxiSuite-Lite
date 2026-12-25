"""Explicit, company-scoped inventory pilot. No POS, issue, adjustment or finance.

Every request is authorized again in the command transaction; RLS is a
second scope fence. An explicit confirmation and matching UUID idempotency
header are necessary for every mutation. No generic stock write route.
"""
from typing import Literal
from datetime import date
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


@router.get("/journal")
def journal(request: Request, ctx: AuthContext = Depends(require_context),
            action: Literal["receipt","reserve","release","issue","transfer_out","transfer_in"] | None = None,
            article: str | None = Query(None,max_length=160),
            actor: str | None = Query(None,max_length=160),
            site_id: str | None = None,
            date_from: date | None = None, date_until: date | None = None,
            limit: int = Query(500,ge=1,le=500)):
    """Immutable central stock journal. No derived value/legacy reconstruction.

    Search is on currently registered names; operation identity and quantities
    are historical. The bounded result is ordered newest first, explicitly
    labelled truncated rather than silently presenting a complete history.
    """
    if date_from is not None and date_until is not None and date_until < date_from:
        raise HTTPException(422,"Invalid journal date range")
    if date_until == date.max:
        raise HTTPException(422,"Invalid journal end date")
    query = """SELECT j.operation_id,j.entry_no,j.site_id,j.product_id,j.action,j.qty,
          j.on_hand_before,j.on_hand_after,j.reserved_before,j.reserved_after,j.occurred_at,
          to_char(j.occurred_at AT TIME ZONE 'Europe/Berlin','DD.MM.YYYY HH24:MI:SS') AS local_time,
          s.name AS site_name,p.business_number AS product_number,p.data->>'name' AS product_name,
          p.revision AS product_revision,c.actor_id,u.username AS actor_name
        FROM inventory_journal j
        JOIN inventory_sites s ON (s.tenant_id,s.company_id,s.id)=(j.tenant_id,j.company_id,j.site_id)
        JOIN resource_records p ON (p.tenant_id,p.company_id,p.kind,p.id)=(j.tenant_id,j.company_id,'products',j.product_id)
        JOIN inventory_commands c ON (c.tenant_id,c.company_id,c.operation_id)=(j.tenant_id,j.company_id,j.operation_id)
        JOIN server_users u ON u.id=c.actor_id
        WHERE j.tenant_id=%s AND j.company_id=%s"""
    args=list(_scope(ctx))
    if action:
        query += " AND j.action=%s";args.append(action)
    if article:
        query += " AND (strpos(lower(COALESCE(p.data->>'name','')),lower(%s))>0 OR strpos(lower(p.business_number),lower(%s))>0)";args.extend((article,article))
    if actor:
        query += " AND strpos(lower(u.username),lower(%s))>0";args.append(actor)
    if site_id:
        query += " AND j.site_id=%s";args.append(_uuid(site_id))
    if date_from:
        query += " AND j.occurred_at >= %s::date::timestamp AT TIME ZONE 'Europe/Berlin'";args.append(date_from)
    if date_until:
        query += " AND j.occurred_at < (%s::date+1)::timestamp AT TIME ZONE 'Europe/Berlin'";args.append(date_until)
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request)
        rows=conn.execute(query+" ORDER BY j.occurred_at DESC,j.operation_id DESC,j.entry_no DESC LIMIT %s",(*args,limit+1)).fetchall()
        entries=[]
        for row in rows[:limit]:
            record={k:str(row[k]) for k in ('operation_id','site_id','product_id','actor_id')}
            record.update({k:row[k] for k in ('entry_no','action','site_name','product_number','product_name','product_revision','actor_name','local_time')})
            record['occurred_at']=row['occurred_at'].isoformat()
            record.update({k:format(row[k],'.3f') for k in ('qty','on_hand_before','on_hand_after','reserved_before','reserved_after')})
            entries.append(record)
        return {'tenant_id':str(ctx.tenant_id),'company_id':str(ctx.company_id),'items':entries,'truncated':len(rows)>limit,'limit':limit}


@router.get("/reports")
def reports(request: Request, ctx: AuthContext = Depends(require_context),
            period: Literal['all','today','last7','month','year']='all'):
    """One read statement, exact central movement count and explicit stock.

    Financial values, delivery notes and custom report definitions are not
    available in this quantity-ledger pilot and are never reconstructed.
    """
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request)
        result=conn.execute("""
          WITH scope AS (SELECT %s::uuid AS tenant,%s::uuid AS company),
          params AS (SELECT %s::text AS period, now() AS stamp, (now() AT TIME ZONE 'Europe/Berlin')::date AS today),
          products AS (SELECT p.id,p.business_number,p.revision,p.data->>'name' AS name,
            CASE WHEN jsonb_typeof(p.data->'min_bestand')='number' THEN (p.data->>'min_bestand')::numeric END AS minimum
            FROM resource_records p,scope x WHERE p.tenant_id=x.tenant AND p.company_id=x.company AND p.kind='products'),
          totals AS (SELECT b.product_id,sum(b.on_hand) AS on_hand FROM inventory_balances b,scope x
            WHERE b.tenant_id=x.tenant AND b.company_id=x.company GROUP BY b.product_id),
          low AS (SELECT p.id AS product_id,p.business_number,p.revision,p.name, t.on_hand,p.minimum
            FROM totals t JOIN products p ON p.id=t.product_id WHERE t.on_hand<=0 OR (p.minimum IS NOT NULL AND t.on_hand<p.minimum)),
          movements AS (SELECT j.operation_id,j.entry_no,j.product_id,j.action,j.qty,j.occurred_at,p.name,p.revision
            FROM inventory_journal j JOIN products p ON p.id=j.product_id CROSS JOIN scope x CROSS JOIN params q
            WHERE j.tenant_id=x.tenant AND j.company_id=x.company AND j.occurred_at<=q.stamp
            AND (q.period='all' OR j.occurred_at >= (CASE q.period WHEN 'today' THEN q.today::timestamp
                 WHEN 'last7' THEN (q.today-6)::timestamp WHEN 'month' THEN date_trunc('month',q.today::timestamp)
                 WHEN 'year' THEN date_trunc('year',q.today::timestamp) END AT TIME ZONE 'Europe/Berlin'))),
          latest AS (SELECT operation_id,entry_no,product_id,action,qty::text AS quantity,name,revision,
              to_char(occurred_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS occurred_at,
              to_char(occurred_at AT TIME ZONE 'Europe/Berlin','DD.MM.YYYY HH24:MI:SS') AS local_time
              FROM movements ORDER BY occurred_at DESC,operation_id DESC,entry_no DESC LIMIT 15),
          low_page AS (SELECT product_id,business_number,revision,name,on_hand::text AS on_hand,minimum::text AS minimum
              FROM low ORDER BY lower(name),product_id LIMIT 500),
          sites AS (SELECT s.id,s.name FROM inventory_sites s,scope x WHERE s.tenant_id=x.tenant AND s.company_id=x.company),
          site_page AS (SELECT id,name FROM sites ORDER BY lower(name),id LIMIT 500)
          SELECT (SELECT count(*) FROM products) AS product_count,(SELECT count(*) FROM totals) AS tracked_count,
                 (SELECT count(*) FROM low) AS low_count,(SELECT count(*) FROM movements) AS movement_count,
                 (SELECT count(*) FROM sites) AS site_count,
                 COALESCE((SELECT jsonb_agg(to_jsonb(l) ORDER BY l.occurred_at DESC,l.operation_id DESC,l.entry_no DESC) FROM latest l),'[]') AS latest,
                 COALESCE((SELECT jsonb_agg(to_jsonb(l) ORDER BY lower(l.name),l.product_id) FROM low_page l),'[]') AS low,
                 COALESCE((SELECT jsonb_agg(to_jsonb(s) ORDER BY lower(s.name),s.id) FROM site_page s),'[]') AS sites
        """,(*_scope(ctx),period)).fetchone()
        return {'tenant_id':str(ctx.tenant_id),'company_id':str(ctx.company_id),'period':period,**dict(result)}
