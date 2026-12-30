"""Scoped, opaque draft attachments. Pilot small-file storage only.

The client supplies bytes, claimed size and hash, not a local path or URL.
Uploads change the parent order revision and append its ordinary update
event. No automatic rendering, file execution, official PDF attachment,
external delivery, or deletion. Large files require a later streamed,
scanned and lifecycle-managed object store.
"""
from __future__ import annotations

import base64
import binascii
from hashlib import sha256
import json
import re
import unicodedata
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from server.auth import AuthContext, require_context
from server.orders import _event
from server.resources import _authorize, _scope, _etag, _idempotency, _response, lock_scope

router = APIRouter(prefix="/api/v1", tags=["draft attachments"])
MAX_FILE = 4 * 1024 * 1024
MAX_B64 = 4 * ((MAX_FILE + 2) // 3)
MAX_DRAFT_BYTES = 16 * 1024 * 1024
MAX_DRAFT_FILES = 20
MAX_COMPANY_BYTES = 256 * 1024 * 1024
_MAX_REV = 9223372036854775807
_WINDOWS_RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])\Z", re.I)


class _StrictDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class DraftAttachmentInput(_StrictDTO):
    id: str
    filename: str = Field(min_length=1, max_length=180)
    size: int = Field(ge=1, le=MAX_FILE)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    content_base64: str = Field(min_length=4, max_length=MAX_B64,
                                description="Canonical RFC4648 base64; decoded bytes <=4MiB")


class DraftAttachmentMetadata(_StrictDTO):
    id: str
    filename: str
    size: int
    sha256: str
    attached_at: str


class DraftAttachmentResult(_StrictDTO):
    id: str
    order_id: str
    revision: int
    attachment: DraftAttachmentMetadata


class DraftAttachmentList(_StrictDTO):
    order_id: str
    revision: int
    items: list[DraftAttachmentMetadata]


def _bad(message="Invalid attachment payload"):
    return HTTPException(422, message)


def _filename(value):
    """NFC, one safe display filename, never a path.

    Restrict Windows device names, ADS, separators, trailing dots/spaces
    and Unicode control/bidi/surrogate characters. Unicode letters and
    spaces remain supported. No normalization into an executable path.
    """
    if type(value) is not str:
        raise _bad("Invalid attachment filename")
    name = unicodedata.normalize("NFC", value)
    if (not name or name != name.strip() or name.startswith(".") or name.endswith(".")
            or len(name) > 180 or any(ch in '<>:"/\\|?*' or
                                      unicodedata.category(ch).startswith("C")
                                      for ch in name)
            or name in {".", ".."} or _WINDOWS_RESERVED.fullmatch(name.split(".", 1)[0].rstrip())):
        raise _bad("Invalid attachment filename")
    try:
        if len(name.encode("utf-8")) > 240:
            raise _bad("Invalid attachment filename")
    except UnicodeError:
        raise _bad("Invalid attachment filename") from None
    return name


def _payload(payload):
    try:
        ident = str(UUID(payload.id))
    except (ValueError, AttributeError, TypeError):
        raise _bad() from None
    name = _filename(payload.filename)
    expected_len = 4 * ((payload.size + 2) // 3)
    if len(payload.content_base64) != expected_len:
        raise _bad("Encoded length does not match attachment size")
    try:
        content = base64.b64decode(payload.content_base64, validate=True)
    except (binascii.Error, ValueError):
        raise _bad("Invalid base64 attachment") from None
    if not 1 <= len(content) <= MAX_FILE or len(content) != payload.size:
        raise _bad("Attachment size does not match decoded bytes")
    if base64.b64encode(content).decode("ascii") != payload.content_base64:
        raise _bad("Non-canonical attachment base64")
    if sha256(content).hexdigest() != payload.sha256:
        raise _bad("Attachment SHA-256 does not match decoded bytes")
    return ident, name, content, payload.sha256


def _parent(conn, ctx, order_id, *, write=False):
    row = conn.execute("""SELECT id,revision,locked_by_confirmation FROM order_drafts
        WHERE tenant_id=%s AND company_id=%s AND id=%s
        AND data->>'status'='draft'""" + (" FOR UPDATE" if write else " FOR SHARE"),
        (*_scope(ctx), order_id)).fetchone()
    if not row:
        raise HTTPException(404, "Draft not found")
    return row


def _metadata(row):
    return {"id": str(row["id"]), "filename": row["filename"],
            "size": row["size"], "sha256": row["sha256"],
            "attached_at": row["attached_at"].isoformat()}


def _disposition(filename):
    # RFC6266 ASCII fallback plus RFC5987 UTF-8 encoded filename. Always
    # attachment, even for HTML/text, no inline MIME detection/rendering.
    fallback = unicodedata.normalize("NFKD", filename).encode("ascii", "ignore").decode("ascii")
    fallback = re.sub(r"[^a-zA-Z0-9 ._-]", "_", fallback).strip(" .")
    if not fallback or _WINDOWS_RESERVED.fullmatch(fallback.split(".", 1)[0].rstrip()):
        fallback = "attachment.bin"
    return f'attachment; filename="{fallback}"; filename*=UTF-8\'\'{quote(filename, safe="")}'


def _prior_attachment(conn, ctx, key, fingerprint):
    """Existing scoped order-command replay; source permission is caller-owned."""
    prior = conn.execute("""SELECT request_hash,response,status FROM order_draft_commands
        WHERE tenant_id=%s AND company_id=%s AND actor_id=%s AND command_key=%s""",
        (*_scope(ctx),ctx.user_id,key)).fetchone()
    if prior:
        if prior["request_hash"] != fingerprint:
            raise HTTPException(409, "Idempotency-Key already used for a different draft command")
        return _response(prior["response"], prior["status"])
    return None


def _store_locked_attachment(conn, ctx, order_id, current, ident, filename, content, digest, key, revision, fingerprint):
    """Store through the ordinary attachment path after authorization and scope lock.

    Callers must acquire the order row lock and check prior operation replay
    before invocation. No external I/O or authorization inside this primitive.
    """
    size=len(content)
    if not 1<=size<=MAX_FILE or sha256(content).hexdigest()!=digest:
        raise _bad("Attachment content failed integrity verification")
    if _filename(filename)!=filename:raise _bad("Invalid attachment filename")
    if current["locked_by_confirmation"]:
        raise HTTPException(409, "Draft already internally confirmed")
    if current["revision"] != revision:
        raise HTTPException(412, "Draft revision changed")
    if revision >= _MAX_REV:
        raise HTTPException(409, "Draft revision exhausted")
    if conn.execute("""SELECT 1 FROM draft_attachments
              WHERE tenant_id=%s AND company_id=%s AND id=%s""",
              (*_scope(ctx),ident)).fetchone():
        raise HTTPException(409, "Attachment already exists")
    draft_usage = conn.execute("""SELECT count(*) AS files,coalesce(sum(b.size),0) AS bytes
        FROM draft_attachments a JOIN draft_attachment_blobs b
        USING(tenant_id,company_id,sha256)
        WHERE a.tenant_id=%s AND a.company_id=%s AND a.order_id=%s""",
        (*_scope(ctx),order_id)).fetchone()
    if (draft_usage["files"] >= MAX_DRAFT_FILES or
            draft_usage["bytes"] + size > MAX_DRAFT_BYTES):
        raise HTTPException(409, "Draft attachment quota reached")
    blob = conn.execute("""SELECT size,content FROM draft_attachment_blobs
        WHERE tenant_id=%s AND company_id=%s AND sha256=%s""",
        (*_scope(ctx),digest)).fetchone()
    if blob:
        # Dedup only within this scope; verify actual existing bytes.
        if blob["size"] != size or bytes(blob["content"]) != content:
            raise HTTPException(503, "Stored attachment failed integrity verification")
    else:
        company_usage = conn.execute("""SELECT coalesce(sum(size),0) AS bytes
            FROM draft_attachment_blobs WHERE tenant_id=%s AND company_id=%s""",
            _scope(ctx)).fetchone()["bytes"]
        if company_usage + size > MAX_COMPANY_BYTES:
            raise HTTPException(409, "Company attachment quota reached")
        conn.execute("""INSERT INTO draft_attachment_blobs(tenant_id,company_id,sha256,size,content)
            VALUES(%s,%s,%s,%s,%s)""", (*_scope(ctx),digest,size,content))
    row = conn.execute("""INSERT INTO draft_attachments
        (tenant_id,company_id,order_id,id,filename,sha256,actor_id)
        VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING id,filename,sha256,attached_at""",
        (*_scope(ctx),order_id,ident,filename,digest,ctx.user_id)).fetchone()
    parent = conn.execute("""UPDATE order_drafts SET revision=revision+1,updated_at=clock_timestamp()
        WHERE tenant_id=%s AND company_id=%s AND id=%s AND revision=%s
        AND data->>'status'='draft' RETURNING revision""",
        (*_scope(ctx),order_id,revision)).fetchone()
    if not parent:
        raise HTTPException(412, "Draft revision changed")
    newrev = parent["revision"]
    _event(conn,ctx,order_id,newrev,"update")
    dto = {"id": str(ident), "order_id": str(order_id), "revision": newrev,
           "attachment": _metadata({**row,"size":size})}
    conn.execute("""INSERT INTO order_draft_commands
        (tenant_id,company_id,actor_id,command_key,request_hash,response,status)
        VALUES(%s,%s,%s,%s,%s,%s,201)""",
        (*_scope(ctx),ctx.user_id,key,fingerprint,Jsonb(dto)))
    return _response(dto,201)


def _mutate(request, ctx, order_id, ident, filename, content, digest, key, revision):
    size = len(content)
    fingerprint = sha256(json.dumps(
        ["attachment", str(order_id), ident, revision, filename, size, digest],
        sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")).hexdigest()
    try:
        with request.app.state.db.connection() as conn:
            _authorize(conn, ctx, request, write=True, permission_prefix="order_draft")
            # Same company mutex as all order and master-data commands.
            lock_scope(conn, ctx)
            current=_parent(conn, ctx, order_id, write=True)
            prior=_prior_attachment(conn,ctx,key,fingerprint)
            if prior is not None:return prior
            return _store_locked_attachment(conn,ctx,order_id,current,ident,filename,content,digest,key,revision,fingerprint)
    except UniqueViolation:
        raise HTTPException(409, "Attachment or draft command already exists") from None


@router.post("/order-drafts/{order_id}/attachments", status_code=201,
             response_model=DraftAttachmentResult,
             description="Attach opaque <=4 MiB bytes to an existing draft. Exact parent If-Match, SHA-256, size and Idempotency-Key required.")
def attach(order_id: UUID, request: Request,
           payload: DraftAttachmentInput = Body(...),
           if_match: str | None = Header(None),
           idempotency_key: str | None = Header(None),
           ctx: AuthContext = Depends(require_context)):
    revision, key = _etag(if_match), _idempotency(idempotency_key)
    ident, filename, content, digest = _payload(payload)
    return _mutate(request,ctx,order_id,ident,filename,content,digest,key,revision)


@router.get("/order-drafts/{order_id}/attachments", response_model=DraftAttachmentList,
            description="List attachment metadata with current parent revision, no blob contents.")
def list_attachments(order_id: UUID, request: Request,
                     ctx: AuthContext = Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request,permission_prefix="order_draft")
        # A read-only row-share lock gives a coherent metadata/revision view.
        parent = _parent(conn,ctx,order_id)
        if parent["locked_by_confirmation"]:raise HTTPException(409,"Use confirmed order attachment view")
        rows = conn.execute("""SELECT a.id,a.filename,a.sha256,a.attached_at,b.size
            FROM draft_attachments a JOIN draft_attachment_blobs b
            USING(tenant_id,company_id,sha256)
            WHERE a.tenant_id=%s AND a.company_id=%s AND a.order_id=%s
            ORDER BY a.attached_at,a.id LIMIT %s""",
            (*_scope(ctx),order_id,MAX_DRAFT_FILES+1)).fetchall()
        if len(rows) > MAX_DRAFT_FILES:
            raise HTTPException(503, "Stored attachment quota inconsistent")
        return _response({"order_id":str(order_id),"revision":parent["revision"],
                          "items":[_metadata(row) for row in rows]})


@router.get("/order-drafts/{order_id}/attachments/{attachment_id}",
            response_class=Response,
            responses={200:{"content":{"application/octet-stream":{"schema":{"type":"string","format":"binary"}}}}},
            description="Authorized download only; no inline rendering, path lookup or redirect.")
def download(order_id: UUID, attachment_id: UUID, request: Request,
             ctx: AuthContext = Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request,permission_prefix="order_draft")
        parent=_parent(conn,ctx,order_id)
        if parent["locked_by_confirmation"]:raise HTTPException(409,"Use confirmed order attachment view")
        row = conn.execute("""SELECT a.filename,a.sha256,b.size,b.content
            FROM draft_attachments a JOIN draft_attachment_blobs b
            USING(tenant_id,company_id,sha256)
            WHERE a.tenant_id=%s AND a.company_id=%s AND a.order_id=%s AND a.id=%s""",
            (*_scope(ctx),order_id,attachment_id)).fetchone()
        if not row:
            raise HTTPException(404, "Attachment not found")
        content = bytes(row["content"])
        if (len(content) != row["size"] or not 1<=len(content)<=MAX_FILE or
                sha256(content).hexdigest() != row["sha256"]):
            raise HTTPException(503, "Stored attachment failed integrity verification")
        try:
            filename = _filename(row["filename"])
        except HTTPException:
            raise HTTPException(503, "Stored attachment metadata invalid") from None
        return Response(content,media_type="application/octet-stream",headers={
            "Content-Disposition": _disposition(filename),
            "X-Content-Type-Options": "nosniff", "Cache-Control":"no-store",
            "Content-Security-Policy":"default-src 'none'; sandbox",
            "X-Attachment-SHA256": row["sha256"],
        })
