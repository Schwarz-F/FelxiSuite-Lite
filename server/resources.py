"""Company-scoped pilot master data. No inventory/financial or reference deletion API."""
from hashlib import sha256
import json
import math
import re
from uuid import UUID
from typing import Literal
from pydantic import BaseModel, ConfigDict, create_model

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from server.auth import AuthContext, require_context, capabilities
from server.db import set_scope, lock_membership

router = APIRouter(prefix="/api/v1", tags=["master data"])

_NUMBERS = {
    "customers": "kundennr", "products": "artikelnr", "suppliers": "lieferantennr",
}
_TEXT = {
    "customers": "kundennr name name2 kundentyp strasse plz ort land adresszusatz anrede ansprechpartner email telefon ustid notiz",
    "products": "artikelnr name ean warengruppe einheit beschreibung hs_code ursprungsland gefahrenklasse",
    "suppliers": "lieferantennr name ansprechpartner strasse plz ort land telefon email web ust_id lieferkonditionen notizen status",
}
_BOOL = {
    "customers": "archiviert kann_als_lieferant",
    "products": "pos_sichtbar steuer_umschaltbar chargenpflicht aktiv",
    "suppliers": "",
}
_NUMERIC = {
    "customers": "",
    "products": "mwst ek_preis vk_preis min_bestand meldebestand maximalbestand gewicht",
    "suppliers": "zahlungsziel_tage skonto_prozent skonto_tage",
}
class _StrictDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


def _data_model(kind, name):
    """Expose the exact dynamic field whitelist as mobile-readable JSON Schema."""
    fields = {key: (str, ... if key in ("name", _NUMBERS[kind]) else None)
              for key in _TEXT[kind].split()}
    fields.update({key: (bool, None) for key in _BOOL[kind].split()})
    fields.update({key: (int | float, None) for key in _NUMERIC[kind].split()})
    if kind=="customers":
        fields.update(formular_werte=(dict[str,str|int|float|bool],None),firmen_formular_werte=(dict[str,str|int|float|bool],None),properties_revision=(int,None))
    return create_model(name, __base__=_StrictDTO, **fields)


CustomerData = _data_model("customers", "CustomerData")
ProductData = _data_model("products", "ProductData")
SupplierData = _data_model("suppliers", "SupplierData")
ResourceData = CustomerData | ProductData | SupplierData


class ResourceCreate(_StrictDTO):
    """Client-generated UUID and the appropriate German-key data object."""
    id: str
    data: ResourceData


class ResourceReplace(_StrictDTO):
    """Full replacement, not a patch. Business number cannot change."""
    data: ResourceData


class ResourceRecord(_StrictDTO):
    id: str
    revision: int
    data: ResourceData
    deleted: Literal[False]


class ResourcePage(_StrictDTO):
    items: list[ResourceRecord]
    next_cursor: str | None


class ResourceEvent(_StrictDTO):
    cursor: int
    resource: Literal["customers", "products", "suppliers"]
    id: str
    revision: int
    action: Literal["create", "update"]
    occurred_at: str


class ResourceEventPage(_StrictDTO):
    items: list[ResourceEvent]
    next_cursor: int
    has_more: bool


_LONG = {"notiz", "notizen", "beschreibung", "lieferkonditionen"}
_MAX_NUMBER = 1_000_000_000
_COMMAND_RE = re.compile(r"[A-Za-z0-9._:-]{1,160}\Z")
_ETAG_RE = re.compile(r'"([1-9][0-9]{0,18})"\Z')


def number_key(kind: str) -> str:
    if kind not in _NUMBERS:
        raise ValueError("Unsupported resource")
    return _NUMBERS[kind]


def validate_data(kind: str, data: dict, *, auto_customer_number=False, auto_supplier_number=False, allow_customer_properties=False) -> dict:
    """Strict shared validator; no arbitrary metadata, financial totals, tokens or local paths."""
    number = number_key(kind)
    if type(data) is not dict:
        raise ValueError("data must be an object")
    allowed_text, allowed_bool, allowed_numeric = (
        set(table[kind].split()) for table in (_TEXT, _BOOL, _NUMERIC)
    )
    property_fields={"formular_werte","firmen_formular_werte","properties_revision"} if kind=="customers" and allow_customer_properties else set()
    if set(data) - (allowed_text | allowed_bool | allowed_numeric | property_fields):
        raise ValueError("Unsupported master-data field")
    clean = {}
    for key, value in data.items():
        if key in property_fields:
            from core.customer_property_fields import value_map
            if key=="properties_revision":
                if type(value) is not int or not 0<=value<=9223372036854775807:raise ValueError("Invalid property revision")
                clean[key]=value
            else:clean[key]=value_map(value)
        elif key in allowed_text:
            max_len = 8000 if key in _LONG else 160 if key == number else 500
            if type(value) is not str or len(value) > max_len or "\x00" in value:
                raise ValueError(f"Invalid text field: {key}")
            try:
                value.encode("utf-8", errors="strict")
            except UnicodeError as exc:
                raise ValueError(f"Invalid text field: {key}") from exc
            clean[key] = value.strip()
        elif key in allowed_bool:
            if type(value) is not bool:
                raise ValueError(f"Invalid boolean field: {key}")
            clean[key] = value
        else:
            if type(value) not in (int, float) or not 0 <= value <= _MAX_NUMBER or not math.isfinite(value):
                raise ValueError(f"Invalid numeric field: {key}")
            if key in {"mwst", "skonto_prozent"} and value > 100:
                raise ValueError(f"Invalid percentage: {key}")
            if key in {"zahlungsziel_tage", "skonto_tage"} and (value != int(value) or value > 3650):
                raise ValueError(f"Invalid day count: {key}")
            clean[key] = value
    auto_number=(kind=="customers" and auto_customer_number) or (kind=="suppliers" and auto_supplier_number)
    if not clean.get("name") or (not clean.get(number) and not (auto_number and number in clean)):
        raise ValueError("Business number and name are required")
    if any(ord(c) < 32 or ord(c) == 127 for c in clean[number]):
        raise ValueError("Invalid business number")
    return clean


def _kind(kind):
    if kind not in _NUMBERS:
        raise HTTPException(404, "Unsupported resource")
    return kind


def _scope(ctx):
    return ctx.tenant_id, ctx.company_id


def _authorize(conn, ctx, request, write=False, permission_prefix="resource"):
    needed = permission_prefix + (".write" if write else ".read")
    if needed not in ctx.permissions and "*" not in ctx.permissions:
        raise HTTPException(403, "Permission denied")
    # Serialize against administrative grant/revoke before taking session lock.
    lock_membership(conn, ctx.user_id)
    # Lock the exact access grant. The administrative membership API revokes
    # sessions in the same transaction, so commands and revoked scopes serialize.
    # User/membership tables stay genuinely SELECT-only for the runtime role.
    token = request.headers.get("authorization", "").partition(" ")[2]
    session = conn.execute(
        """SELECT id FROM auth_sessions WHERE id=%s AND user_id=%s
           AND tenant_id=%s AND company_id=%s AND access_digest=%s
           AND revoked_at IS NULL AND expires_at>clock_timestamp()
           AND access_expires_at>clock_timestamp() FOR SHARE""",
        (ctx.session_id, ctx.user_id, *_scope(ctx), sha256(token.encode()).digest())
    ).fetchone()
    if not session:
        raise HTTPException(401, "Session or company context changed")
    row = conn.execute(
        """SELECT m.role FROM memberships m JOIN server_users u ON u.id=m.user_id
           WHERE m.tenant_id=%s AND m.company_id=%s AND m.user_id=%s AND u.enabled""",
        (*_scope(ctx), ctx.user_id)
    ).fetchone()
    role_permissions = capabilities(row["role"]) if row else frozenset()
    if not row or (needed not in role_permissions and "*" not in role_permissions):
        raise HTTPException(403, "Permission denied")
    set_scope(conn, ctx.tenant_id, ctx.company_id)


def _dto(row):
    return {"id": str(row["id"]), "revision": row["revision"], "data": row["data"], "deleted": False}


MASTER_FIELDS_HEADER="X-Sortware-Master-Fields"
MASTER_FIELDS_VERSION="supplier-references-v1"

def supplier_fields_requested(request):
    return request.headers.get(MASTER_FIELDS_HEADER)==MASTER_FIELDS_VERSION

def master_view(body, request):
    """Legacy desktop clients reject any unfamiliar master-data field."""
    if supplier_fields_requested(request) or "kann_als_lieferant" not in body["data"]:
        return body
    return {**body,"data":{k:v for k,v in body["data"].items() if k!="kann_als_lieferant"}}

def _response(body, status=200):
    return JSONResponse(body, status_code=status, headers={
        "ETag": f'"{body["revision"]}"', "Cache-Control": "no-store",
    })


def _record(conn, ctx, kind, ident, lock=False):
    return conn.execute(
        """SELECT id,revision,data FROM resource_records
           WHERE tenant_id=%s AND company_id=%s AND kind=%s AND id=%s""" +
        (" FOR UPDATE" if lock else ""), (*_scope(ctx), kind, ident)
    ).fetchone()


def _etag(value):
    if value is None:
        raise HTTPException(428, "If-Match required")
    match = _ETAG_RE.fullmatch(value)
    if not match or int(match[1]) > 9223372036854775807:
        raise HTTPException(400, "Invalid If-Match")
    return int(match[1])


def _idempotency(value):
    if not value or not _COMMAND_RE.fullmatch(value):
        raise HTTPException(400, "Valid Idempotency-Key required")
    return value


def _payload(kind, payload, create):
    expected = {"id", "data"} if create else {"data"}
    if type(payload) is not dict or set(payload) != expected:
        raise HTTPException(422, "Unexpected command fields")
    try:
        cleaned = validate_data(kind, payload["data"], auto_customer_number=create and kind=="customers",auto_supplier_number=create and kind=="suppliers",allow_customer_properties=kind=="customers")
        ident = str(UUID(payload["id"])) if create else None
    except (ValueError, TypeError, AttributeError) as exc:
        # Never echo supplied sensitive/unsupported values.
        raise HTTPException(422, "Invalid master-data payload") from exc
    return ident, cleaned


def lock_scope(conn, ctx):
    """Serialize company-scoped command/event allocation; avoids commit-order cursor gaps."""
    conn.execute(
        """INSERT INTO resource_scope_cursor(tenant_id,company_id) VALUES(%s,%s)
           ON CONFLICT DO NOTHING""", _scope(ctx)
    )
    conn.execute(
        """SELECT cursor FROM resource_scope_cursor
           WHERE tenant_id=%s AND company_id=%s FOR UPDATE""", _scope(ctx)
    ).fetchone()


def append_event(conn, ctx, kind, ident, revision, action):
    """Call in same transaction as record mutation after company scope lock."""
    cursor = conn.execute(
        """UPDATE resource_scope_cursor SET cursor=cursor+1
        WHERE tenant_id=%s AND company_id=%s RETURNING cursor""", _scope(ctx)
    ).fetchone()["cursor"]
    conn.execute(
        """INSERT INTO resource_events(tenant_id,company_id,cursor,actor_id,kind,record_id,revision,action)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s)""",
        (*_scope(ctx), cursor, ctx.user_id, kind, ident, revision, action)
    )
    return cursor


# Static path must be registered before dynamic /{kind}.
@router.get("/events", response_model=ResourceEventPage,
            description="Company-scoped metadata event cursor; fetch the current record separately.")
def events(request: Request, after: int = Query(0, ge=0, le=9223372036854775807),
           limit: int = Query(100, ge=1, le=250), ctx: AuthContext = Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _authorize(conn, ctx, request)
        rows = conn.execute(
            """SELECT cursor,kind,record_id,revision,action,occurred_at
               FROM resource_events WHERE tenant_id=%s AND company_id=%s AND cursor>%s
               ORDER BY cursor LIMIT %s""", (*_scope(ctx), after, limit+1)
        ).fetchall()
        items = [{"cursor": r["cursor"], "resource": r["kind"], "id": str(r["record_id"]),
                  "revision": r["revision"], "action": r["action"],
                  "occurred_at": r["occurred_at"].isoformat()} for r in rows[:limit]]
        return {"items": items, "next_cursor": items[-1]["cursor"] if items else after,
                "has_more": len(rows)>limit}


@router.get("/{kind}", response_model=ResourcePage, response_model_exclude_unset=True,
            description="List customers, products or suppliers by UUID keyset (cursor omitted for first page).")
def list_records(kind: str, request: Request,
                 cursor: UUID | None = Query(None), limit: int = Query(100, ge=1, le=250),
                 ctx: AuthContext = Depends(require_context)):
    _kind(kind)
    with request.app.state.db.connection() as conn:
        _authorize(conn, ctx, request)
        args = (*_scope(ctx), kind)
        sql = "SELECT id,revision,data FROM resource_records WHERE tenant_id=%s AND company_id=%s AND kind=%s"
        if cursor is not None:
            sql += " AND id>%s"
            args += (cursor,)
        rows = conn.execute(sql+" ORDER BY id LIMIT %s", (*args, limit+1)).fetchall()
        items = [master_view(_dto(r),request) for r in rows[:limit]]
        return {"items": items, "next_cursor": items[-1]["id"] if len(rows)>limit else None}


@router.get("/{kind}/{ident}", response_model=ResourceRecord, response_model_exclude_unset=True,
            description="Read a scoped master-data record and its revision ETag.")
def get_record(kind: str, ident: UUID, request: Request,
               ctx: AuthContext = Depends(require_context)):
    _kind(kind)
    with request.app.state.db.connection() as conn:
        _authorize(conn, ctx, request)
        row = _record(conn, ctx, kind, ident)
        if not row:
            raise HTTPException(404, "Record not found")
        return _response(master_view(_dto(row),request))


def _mutate(request, ctx, kind, ident, data, key, revision):
    create = revision is None
    digest = sha256(json.dumps(
        [kind, str(ident), revision, data], sort_keys=True, ensure_ascii=False,
        separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()
    try:
        with request.app.state.db.connection() as conn:
            _authorize(conn, ctx, request, write=True)
            lock_scope(conn, ctx)
            prior = conn.execute(
                """SELECT request_hash,response,status FROM resource_commands
                   WHERE tenant_id=%s AND company_id=%s AND actor_id=%s AND command_key=%s""",
                (*_scope(ctx), ctx.user_id, key)
            ).fetchone()
            if prior:
                if prior["request_hash"] != digest:
                    raise HTTPException(409, "Idempotency-Key already used for a different command")
                return _response(master_view(prior["response"],request), prior["status"])
            current = _record(conn, ctx, kind, ident, lock=True)
            if kind=="customers":
                from server.customer_properties import merge_customer
                data=merge_customer(conn,ctx,current,dict(data))
                if current and "kann_als_lieferant" in current["data"] and "kann_als_lieferant" not in data:
                    data["kann_als_lieferant"]=current["data"]["kann_als_lieferant"]
            if create:
                if current:
                    raise HTTPException(409, "Record already exists")
                if kind=="customers":
                    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                                 (f"sortware.customer-number:{ctx.tenant_id}:{ctx.company_id}",))
                    if conn.execute("SELECT 1 FROM customer_number_history_state WHERE tenant_id=%s AND company_id=%s AND NOT completed",_scope(ctx)).fetchone():
                        raise HTTPException(409,"Historical customer numbers must be reserved by administrator first")
                if kind=="customers" and not data[number_key(kind)]:
                    # The normal explicit Neuanlage path uses an empty number.
                    # Same-name records in an imported/explicit-ID fixture
                    # remain separate; never silently match or update one.
                    customer_id=UUID(str(ident))
                    if customer_id.version!=4:raise HTTPException(422,"UUIDv4 required for new customer")
                    for candidate in conn.execute("""SELECT data->>'name' AS name FROM resource_records
                        WHERE tenant_id=%s AND company_id=%s AND kind='customers'""",_scope(ctx)):
                        if str(candidate["name"] or "").strip().casefold()==data["name"].casefold():
                            raise HTTPException(409,"Customer name already exists; choose the existing customer explicitly")
                    maxrow=conn.execute("""SELECT COALESCE(max(substring(number from 3)::numeric),0) AS highest
                        FROM customer_number_reservations WHERE tenant_id=%s AND company_id=%s
                        AND number ~* '^K-[0-9]+$'""",_scope(ctx)).fetchone()
                    next_number=int(maxrow["highest"])+1
                    if next_number>=10**15:raise HTTPException(409,"Customer number range exhausted")
                    data={**data,"kundennr":f"K-{next_number:04d}"}
                if kind=="suppliers" and not data[number_key(kind)]:
                    # Same serialized company transaction and unique index for
                    # explicitly assigned and automatically assigned numbers.
                    prefix="L"
                    maxrow=conn.execute("""SELECT COALESCE(max(substring(business_number from 3)::numeric),0) AS highest
                        FROM resource_records WHERE tenant_id=%s AND company_id=%s AND kind=%s
                        AND business_number ~* %s""",(*_scope(ctx),kind,f"^{prefix}-[0-9]{{1,15}}$")).fetchone()
                    next_number=int(maxrow["highest"])+1
                    if next_number>=10**15:raise HTTPException(409,"Business number range exhausted")
                    data={**data,number_key(kind):f"{prefix}-{next_number:04d}"}
                row = conn.execute(
                    """INSERT INTO resource_records(tenant_id,company_id,kind,id,business_number,data,revision)
                       VALUES(%s,%s,%s,%s,%s,%s,1) RETURNING id,revision,data""",
                    (*_scope(ctx), kind, ident, data[number_key(kind)], Jsonb(data))
                ).fetchone()
            else:
                if not current:
                    raise HTTPException(404, "Record not found")
                if current["revision"] != revision:
                    raise HTTPException(412, "Record revision changed")
                # Stable business identity until reference migration is available.
                if data[number_key(kind)] != current["data"][number_key(kind)]:
                    raise HTTPException(409, "Business number cannot be changed in the pilot")
                row = conn.execute(
                    """UPDATE resource_records SET data=%s,revision=revision+1,updated_at=clock_timestamp()
                       WHERE tenant_id=%s AND company_id=%s AND kind=%s AND id=%s
                       RETURNING id,revision,data""", (Jsonb(data), *_scope(ctx), kind, ident)
                ).fetchone()
            dto, status = _dto(row), 201 if create else 200
            append_event(conn, ctx, kind, ident, row["revision"], "create" if create else "update")
            conn.execute(
                """INSERT INTO resource_commands(tenant_id,company_id,actor_id,command_key,request_hash,response,status)
                   VALUES(%s,%s,%s,%s,%s,%s,%s)""",
                (*_scope(ctx), ctx.user_id, key, digest, Jsonb(dto), status)
            )
            return _response(master_view(dto,request), status)
    except UniqueViolation:
        raise HTTPException(409, "Business number or record already exists") from None


@router.post("/{kind}", status_code=201, response_model=ResourceRecord, response_model_exclude_unset=True,
             description="Create a scoped master-data record. Required Idempotency-Key; stable client UUID.")
def create_record(kind: str, request: Request, payload: ResourceCreate = Body(...),
                  idempotency_key: str | None = Header(None),
                  ctx: AuthContext = Depends(require_context)):
    _kind(kind)
    ident, data = _payload(kind, payload.model_dump(exclude_unset=True), create=True)
    return _mutate(request, ctx, kind, ident, data, _idempotency(idempotency_key), None)


@router.put("/{kind}/{ident}", response_model=ResourceRecord, response_model_exclude_unset=True,
            description="Full scoped replacement; mandatory exact If-Match and Idempotency-Key. No deletion, no renumbering.")
def replace_record(kind: str, ident: UUID, request: Request, payload: ResourceReplace = Body(...),
                   if_match: str | None = Header(None), idempotency_key: str | None = Header(None),
                   ctx: AuthContext = Depends(require_context)):
    _kind(kind)
    _, data = _payload(kind, payload.model_dump(exclude_unset=True), create=False)
    return _mutate(request, ctx, kind, ident, data, _idempotency(idempotency_key), _etag(if_match))
