"""Nonbinding linked contract draft. No legal issue or payment/booking."""
from hashlib import sha256
import json,re
from uuid import UUID
from fastapi import APIRouter,Depends,Header,HTTPException,Query,Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,model_validator
from psycopg.types.json import Jsonb
from core.travel_contract_draft_fields import checked_command,checked_snapshot,build_snapshot,readiness
from server.auth import AuthContext,require_context
from server.resources import _scope,lock_scope
from server.travel_drafts import _auth as travel_auth,_get as travel_get,_dto as travel_dto
from server.contract_drafts import _auth as contract_auth
from server.document_issuer import capture
from server.orders import _master
from server.company_profiles import _get as company_get

router=APIRouter(prefix="/api/v1",tags=["linked travel contract drafts"])


class Command(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    data:dict
    @model_validator(mode="after")
    def checked(self):checked_command(self.data);return self


def _auth(conn,ctx,request,write=False):
    travel_auth(conn,ctx,request);contract_auth(conn,ctx,request,write=write)


def _get(conn,ctx,ident):
    return conn.execute("SELECT id,revision,source_travel_id,source_travel_revision,data FROM travel_contract_draft_links WHERE tenant_id=%s AND company_id=%s AND id=%s",(*_scope(ctx),ident)).fetchone()


def _dto(ctx,row):
    try:
        data=checked_snapshot(row["data"])
        if row["revision"]!=1 or (str(row["source_travel_id"]),row["source_travel_revision"])!=(data["source_travel"]["id"],data["source_travel"]["revision"]):raise ValueError
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):raise HTTPException(409,"Stored travel contract draft invalid") from None
    return {"tenant_id":ctx.tenant_id,"company_id":ctx.company_id,"id":str(row["id"]),"revision":row["revision"],"data":data}


def _plan(conn,ctx,ident,revision):
    row=travel_get(conn,ctx,ident)
    if not row:raise HTTPException(404,"Travel planning unavailable")
    if row["revision"]!=revision:raise HTTPException(412,"Travel planning revision changed")
    return travel_dto(ctx,row)["data"]


def _state(conn,ctx,plan):
    state=readiness(plan)
    missing=list(state["missing"])
    try:
        customer=_master(conn,ctx,"customers",plan["customer_id"],plan["customer_revision"])
        if customer.get("archiviert") is True:missing.append("Aktiver Kunde erforderlich")
    except HTTPException as e:
        if e.status_code not in (404,409,412,422):raise
        missing.append("Kundenstammdaten in der Reiseplanung aktualisieren")
    if company_get(conn,ctx)["revision"]!=plan["company_profile_revision"]:missing.append("Firmenprofil in der Reiseplanung aktualisieren")
    return {"ready":not missing,"missing":missing,"selection":state["selection"] if not missing else None}


def _revision(if_match):
    if if_match is None:raise HTTPException(428,"If-Match required")
    if not re.fullmatch(r'"[1-9][0-9]{0,18}"',if_match) or int(if_match[1:-1])>=2**63:raise HTTPException(400,"Invalid source revision")
    return int(if_match[1:-1])


@router.get("/travel-drafts/{ident}/contract-readiness")
def contract_readiness(ident:UUID,request:Request,if_match:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    revision=_revision(if_match)
    with request.app.state.db.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ");_auth(conn,ctx,request)
        data=_plan(conn,ctx,ident,revision);state=_state(conn,ctx,data)
        existing=conn.execute("SELECT id FROM travel_contract_draft_links WHERE tenant_id=%s AND company_id=%s AND source_travel_id=%s AND source_travel_revision=%s",(*_scope(ctx),ident,revision)).fetchone()
        return JSONResponse({"tenant_id":ctx.tenant_id,"company_id":ctx.company_id,"source_travel":{"id":str(ident),"revision":revision},**state,"existing_id":str(existing["id"]) if existing else None},headers={"Cache-Control":"no-store"})


@router.get("/travel-contract-drafts")
def list_drafts(request:Request,after:UUID|None=None,limit:int=Query(4,ge=1,le=4),ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request)
        where=" AND id>%s" if after is not None else "";args=(*_scope(ctx),after,limit+1) if after is not None else (*_scope(ctx),limit+1)
        rows=conn.execute("SELECT id,revision,source_travel_id,source_travel_revision,data FROM travel_contract_draft_links WHERE tenant_id=%s AND company_id=%s"+where+" ORDER BY id LIMIT %s",args).fetchall()
        return JSONResponse({"tenant_id":ctx.tenant_id,"company_id":ctx.company_id,"items":[_dto(ctx,r) for r in rows[:limit]],"next_cursor":str(rows[limit-1]["id"]) if len(rows)>limit else None},headers={"Cache-Control":"no-store"})


@router.get("/travel-contract-drafts/{ident}")
def read_draft(ident:UUID,request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request);row=_get(conn,ctx,ident)
        if not row:raise HTTPException(404,"Travel contract draft unavailable")
        return JSONResponse(_dto(ctx,row),headers={"Cache-Control":"no-store","ETag":'"1"'})


@router.put("/travel-contract-drafts/{ident}")
def create_draft(ident:UUID,payload:Command,request:Request,if_match:str|None=Header(None),idempotency_key:str|None=Header(None),ctx:AuthContext=Depends(require_context)):
    if if_match is None:raise HTTPException(428,"If-Match required")
    if if_match!='"0"':raise HTTPException(412,"Travel contract preparation cannot overwrite an existing frozen draft")
    try:
        operation=UUID(idempotency_key or "")
        if ident.version!=4 or operation.version!=4:raise ValueError
    except (ValueError,TypeError):raise HTTPException(400,"UUIDv4 identifiers required") from None
    command=checked_command(payload.data);source=command["source_travel"]
    digest=sha256(json.dumps([str(ident),command],sort_keys=True,separators=(",",":")).encode()).hexdigest()
    with request.app.state.db.connection() as conn:
        _auth(conn,ctx,request,write=True);lock_scope(conn,ctx)
        prior=conn.execute("SELECT id,actor_id,request_sha256 FROM travel_contract_draft_links WHERE tenant_id=%s AND company_id=%s AND operation_id=%s",(*_scope(ctx),operation)).fetchone()
        if prior:
            if prior["id"]!=ident or str(prior["actor_id"])!=str(ctx.user_id) or str(prior["request_sha256"]).strip()!=digest:raise HTTPException(409,"Travel contract operation conflict")
            return JSONResponse(_dto(ctx,_get(conn,ctx,ident)),headers={"Cache-Control":"no-store","ETag":'"1"'})
        if _get(conn,ctx,ident):raise HTTPException(409,"Travel contract draft already exists")
        plan=_plan(conn,ctx,UUID(source["id"]),source["revision"])
        state=_state(conn,ctx,plan)
        if not state["ready"]:raise HTTPException(422,{"message":"Travel planning incomplete","missing":state["missing"]})
        if conn.execute("SELECT 1 FROM travel_contract_draft_links WHERE tenant_id=%s AND company_id=%s AND source_travel_id=%s AND source_travel_revision=%s",(*_scope(ctx),source["id"],source["revision"])).fetchone():raise HTTPException(409,"Travel planning revision already linked")
        data=build_snapshot(command,plan,capture(conn,ctx))
        conn.execute("""INSERT INTO travel_contract_draft_links(tenant_id,company_id,id,revision,source_travel_id,source_travel_revision,actor_id,operation_id,request_sha256,data) VALUES(%s,%s,%s,1,%s,%s,%s,%s,%s,%s)""",(*_scope(ctx),ident,source["id"],source["revision"],ctx.user_id,operation,digest,Jsonb(data)))
        return JSONResponse(_dto(ctx,_get(conn,ctx,ident)),headers={"Cache-Control":"no-store","ETag":'"1"'})
