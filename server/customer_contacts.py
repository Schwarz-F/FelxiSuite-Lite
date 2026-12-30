"""Exact customer-bound contact list; no profile/archive/local lookup."""
from hashlib import sha256
import json
from uuid import UUID
from fastapi import APIRouter,Depends,Header,HTTPException,Query,Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict
from psycopg.types.json import Jsonb
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,lock_scope,_etag
from core.customer_contact_fields import normalize

router=APIRouter(prefix="/api/v1",tags=["customer contacts"])
LIMIT=250


class Contact(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    name:str
    funktion:str=""
    email:str=""
    telefon:str=""
    anrede:str=""


def customer(conn,ctx,ident,revision,write=False):
    row=conn.execute("""SELECT revision,data FROM resource_records
         WHERE tenant_id=%s AND company_id=%s AND kind='customers' AND id=%s""",(*_scope(ctx),ident)).fetchone()
    if not row:raise HTTPException(404,"Customer unavailable")
    if row["revision"]!=revision:raise HTTPException(412,"Customer revision changed")
    if write and (row["data"].get("archiviert") or row["data"].get("kundentyp")!="Geschäft"):
        raise HTTPException(409,"Business customer required")
    return row


def identity(ctx,ident,revision):
    return {"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"customer_id":str(ident),"customer_revision":revision}


@router.get("/customers/{ident}/contacts")
def read(ident:UUID,request:Request,revision:int=Query(ge=1,le=9223372036854775807),ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request)
        lock_scope(conn,ctx)
        customer(conn,ctx,ident,revision)
        rows=conn.execute("""SELECT id,revision,data FROM customer_contacts
            WHERE tenant_id=%s AND company_id=%s AND customer_id=%s AND NOT deleted
            ORDER BY lower(data->>'name'),id LIMIT %s""",(*_scope(ctx),ident,LIMIT+1)).fetchall()
        if len(rows)>LIMIT:raise HTTPException(409,"Contact limit exceeded")
        try:
            if any(normalize(r["data"])!=r["data"] for r in rows):raise ValueError
        except ValueError:raise HTTPException(409,"Invalid stored contact") from None
        return {**identity(ctx,ident,revision),"items":[{"id":str(r["id"]),"revision":r["revision"],"data":r["data"]} for r in rows]}


def mutate(ident,contact_id,request,ctx,revision,expected,key,data,delete=False):
    try:
        op=UUID(key or "")
        if not op.int or not contact_id.int:raise ValueError
    except ValueError:raise HTTPException(400,"UUID Idempotency-Key required") from None
    fingerprint=sha256(json.dumps([str(ident),str(contact_id),revision,expected,delete,data],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    create=expected==0 and not delete
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request,write=True)
        lock_scope(conn,ctx)
        prior=conn.execute("""SELECT request_hash,response,status FROM customer_contact_commands
          WHERE tenant_id=%s AND company_id=%s AND actor_id=%s AND operation_id=%s""",(*_scope(ctx),ctx.user_id,op)).fetchone()
        if prior:
            if prior["request_hash"]!=fingerprint:raise HTTPException(409,"Contact operation already used")
            return JSONResponse(prior["response"],status_code=prior["status"])
        customer(conn,ctx,ident,revision,write=True)
        row=conn.execute("""SELECT revision,deleted FROM customer_contacts WHERE tenant_id=%s AND company_id=%s AND customer_id=%s AND id=%s""",(*_scope(ctx),ident,contact_id)).fetchone()
        if create:
            if contact_id.version!=4:raise HTTPException(422,"UUIDv4 required")
            if row:raise HTTPException(409,"Contact already exists")
            count=conn.execute("""SELECT count(*) AS n FROM customer_contacts WHERE tenant_id=%s AND company_id=%s AND customer_id=%s AND NOT deleted""",(*_scope(ctx),ident)).fetchone()["n"]
            if count>=LIMIT:raise HTTPException(409,"Contact limit reached")
            conn.execute("""INSERT INTO customer_contacts(tenant_id,company_id,customer_id,id,revision,data)
              VALUES(%s,%s,%s,%s,1,%s)""",(*_scope(ctx),ident,contact_id,Jsonb(data)))
            new_revision=1
        else:
            if not row or row["deleted"]:raise HTTPException(404,"Contact unavailable")
            if row["revision"]!=expected:raise HTTPException(412,"Contact revision changed")
            if expected>=9223372036854775807:raise HTTPException(409,"Contact revision exhausted")
            new_revision=expected+1
            conn.execute("""UPDATE customer_contacts SET revision=%s,data=%s,deleted=%s,updated_at=clock_timestamp()
                WHERE tenant_id=%s AND company_id=%s AND customer_id=%s AND id=%s""",
                (new_revision,Jsonb({} if delete else data),delete,*_scope(ctx),ident,contact_id))
        response={**identity(ctx,ident,revision),"id":str(contact_id),"revision":new_revision,"deleted":delete}
        status=201 if create else 200
        conn.execute("""INSERT INTO customer_contact_commands(tenant_id,company_id,actor_id,operation_id,request_hash,response,status)
             VALUES(%s,%s,%s,%s,%s,%s,%s)""",(*_scope(ctx),ctx.user_id,op,fingerprint,Jsonb(response),status))
        return JSONResponse(response,status_code=status)


@router.put("/customers/{ident}/contacts/{contact_id}")
def save(ident:UUID,contact_id:UUID,payload:Contact,request:Request,revision:int=Query(ge=1,le=9223372036854775807),
         if_match:str|None=Header(None),idempotency_key:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    try:data=normalize(payload.model_dump())
    except ValueError:raise HTTPException(422,"Invalid contact") from None
    return mutate(ident,contact_id,request,ctx,revision,0 if if_match=='"0"' else _etag(if_match),idempotency_key,data)


@router.delete("/customers/{ident}/contacts/{contact_id}")
def delete(ident:UUID,contact_id:UUID,request:Request,revision:int=Query(ge=1,le=9223372036854775807),
         if_match:str|None=Header(None),idempotency_key:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    return mutate(ident,contact_id,request,ctx,revision,_etag(if_match),idempotency_key,None,True)
