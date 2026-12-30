"""Company-scoped native customer field definitions, revisioned administrative API."""
import json
from hashlib import sha256
from uuid import UUID
from fastapi import APIRouter,Depends,Header,HTTPException,Request
from psycopg.types.json import Jsonb
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,lock_scope,_etag
from core.customer_property_fields import normalize,empty,merge,TARGETS

router=APIRouter(prefix="/api/v1",tags=["customer property configuration"])

def config(conn,ctx):
    row=conn.execute("SELECT revision,data FROM customer_property_config WHERE tenant_id=%s AND company_id=%s",_scope(ctx)).fetchone()
    result=(row["revision"],row["data"]) if row else (0,empty())
    try:
        if normalize(result[1])!=result[1]:raise ValueError
    except ValueError:raise HTTPException(409,"Invalid property configuration") from None
    return result

def dto(ctx,revision,data):
    return {"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"revision":revision,"data":data}

@router.get("/customer-property-config")
def read(request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request)
        return dto(ctx,*config(conn,ctx))

@router.put("/customer-property-config")
def write(payload:dict,request:Request,if_match:str|None=Header(None),idempotency_key:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    expected=0 if if_match=='"0"' else _etag(if_match)
    try:
        operation=UUID(idempotency_key or "")
        if not operation.int:raise ValueError
        data=normalize(payload)
    except (ValueError,TypeError):raise HTTPException(422,"Invalid property configuration or operation") from None
    digest=sha256(json.dumps([expected,data],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request,write=True,permission_prefix="administration")
        lock_scope(conn,ctx)
        prior=conn.execute("""SELECT request_hash,response FROM customer_property_commands WHERE tenant_id=%s AND company_id=%s AND actor_id=%s AND operation_id=%s""",(*_scope(ctx),ctx.user_id,operation)).fetchone()
        if prior:
            if prior["request_hash"]!=digest:raise HTTPException(409,"Operation already used")
            return prior["response"]
        revision,_=config(conn,ctx)
        if revision!=expected:raise HTTPException(412,"Property configuration revision changed")
        if revision>=9223372036854775807:raise HTTPException(409,"Property revision exhausted")
        # A retired field key remains semantically reserved forever. The
        # immutable configuration command snapshots are the definition history.
        for target in TARGETS:
            historical=conn.execute("""SELECT DISTINCT f->>'key' AS key,f->>'typ' AS typ
                FROM customer_property_commands c,
                LATERAL jsonb_array_elements(c.response->'data'->%s->'felder') f
                WHERE tenant_id=%s AND company_id=%s""",(target,*_scope(ctx))).fetchall()
            prior_types={}
            for f in historical:prior_types.setdefault(f["key"],set()).add(f["typ"])
            if any(f["key"] in prior_types and prior_types[f["key"]]!= {f["typ"]} for f in data[target]["felder"]):
                raise HTTPException(409,"Property key type cannot change")
        revision+=1
        conn.execute("""INSERT INTO customer_property_config(tenant_id,company_id,revision,data) VALUES(%s,%s,%s,%s)
              ON CONFLICT(tenant_id,company_id) DO UPDATE SET revision=EXCLUDED.revision,data=EXCLUDED.data""",(*_scope(ctx),revision,Jsonb(data)))
        response=dto(ctx,revision,data)
        conn.execute("""INSERT INTO customer_property_commands(tenant_id,company_id,actor_id,operation_id,request_hash,response) VALUES(%s,%s,%s,%s,%s,%s)""",(*_scope(ctx),ctx.user_id,operation,digest,Jsonb(response)))
        return response

def merge_customer(conn,ctx,current,data):
    """Called under resource mutation scope lock; full master save remains atomic."""
    old=current["data"] if current else {}
    revision=data.pop("properties_revision",None)
    fields=set(TARGETS.values())&set(data)
    if not fields:
        if revision is not None:raise HTTPException(422,"Property values missing")
        for field in TARGETS.values():
            if field in old:data[field]=old[field]
        return data
    stored_revision,definitions=config(conn,ctx)
    if revision!=stored_revision:raise HTTPException(412,"Property configuration revision changed")
    for target,field in TARGETS.items():
        if field not in fields:
            if field in old:data[field]=old[field]
            continue
        if target=="firmen" and data.get("kundentyp")!="Geschäft":raise HTTPException(422,"Business customer properties unavailable")
        try:data[field]=merge(definitions,target,old.get(field,{}),data[field])
        except ValueError:raise HTTPException(422,"Invalid customer property values") from None
    return data
