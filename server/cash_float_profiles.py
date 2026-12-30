"""Named native Wechselgeld profiles; not actual cash, no session or finance effects."""
from hashlib import sha256
import json,re
from uuid import UUID
from fastapi import APIRouter,Depends,Header,HTTPException,Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,Field,model_validator
from psycopg.types.json import Jsonb
from core.cash_float_profiles import checked_profile,name_key,total_cents
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,lock_scope

router=APIRouter(prefix="/api/v1/cash-float-profiles",tags=["cash float profile templates"])
LIMIT=250

class Strict(BaseModel):model_config=ConfigDict(extra="forbid",strict=True)
class ProfileData(Strict):
    name:str=Field(max_length=120)
    currency:str
    status:str
    counts:dict[str,int]
    @model_validator(mode="after")
    def validated(self):
        checked_profile(self.model_dump());return self
class ProfileCommand(Strict):data:ProfileData


def _authorize_profile(conn,ctx,request,*,write=False):
    if write and ctx.role not in ("owner","admin"):raise HTTPException(403,"Cash float profiles require administrator")
    _authorize(conn,ctx,request,write=write,permission_prefix="cash_float_profiles")


def _dto(ctx,row):
    try:
        data=checked_profile({k:row[k] for k in ("name","currency","status","counts")})
        if row["name_key"]!=name_key(data["name"]) or type(row["revision"]) is not int or row["revision"]<1 or row["total_cents"]!=total_cents(data):raise ValueError
    except (ValueError,TypeError,KeyError):raise HTTPException(409,"Invalid stored cash float profile") from None
    return {"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"id":str(row["id"]),"revision":row["revision"],"data":data,"total_cents":row["total_cents"]}


def _get(conn,ctx,ident,revision=None):
    where="AND v.revision=%s" if revision is not None else ""
    args=(*_scope(ctx),ident,revision) if revision is not None else (*_scope(ctx),ident)
    return conn.execute("""SELECT n.id,n.name,n.name_key,n.currency,v.revision,v.status,v.counts,v.total_cents
        FROM cash_float_profile_names n JOIN cash_float_profile_versions v USING(tenant_id,company_id,id)
        WHERE n.tenant_id=%s AND n.company_id=%s AND n.id=%s """+where+" ORDER BY v.revision DESC LIMIT 1",args).fetchone()


def _reply(ctx,row):
    return JSONResponse(_dto(ctx,row),headers={"Cache-Control":"no-store","ETag":f'"{row["revision"]}"'})


@router.get("")
def list_profiles(request:Request,include_archived:bool=False,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _authorize_profile(conn,ctx,request)
        if conn.execute("""SELECT 1 FROM cash_float_profile_names n WHERE n.tenant_id=%s AND n.company_id=%s
             AND NOT EXISTS(SELECT 1 FROM cash_float_profile_versions v WHERE (v.tenant_id,v.company_id,v.id)=(n.tenant_id,n.company_id,n.id)) LIMIT 1""",_scope(ctx)).fetchone():
            raise HTTPException(409,"Cash float profile history incomplete")
        where="" if include_archived else " AND v.status='active'"
        rows=conn.execute("""SELECT n.id,n.name,n.name_key,n.currency,v.revision,v.status,v.counts,v.total_cents
          FROM cash_float_profile_names n JOIN LATERAL(SELECT revision,status,counts,total_cents FROM cash_float_profile_versions
           WHERE tenant_id=n.tenant_id AND company_id=n.company_id AND id=n.id ORDER BY revision DESC LIMIT 1) v ON true
          WHERE n.tenant_id=%s AND n.company_id=%s"""+where+" ORDER BY n.name_key,n.id LIMIT %s",(*_scope(ctx),LIMIT+1)).fetchall()
        return JSONResponse({"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"items":[_dto(ctx,r) for r in rows[:LIMIT]],"truncated":len(rows)>LIMIT},headers={"Cache-Control":"no-store"})


@router.get("/{ident}")
def get_profile(ident:UUID,request:Request,ctx:AuthContext=Depends(require_context)):
    with request.app.state.db.connection() as conn:
        _authorize_profile(conn,ctx,request);row=_get(conn,ctx,ident)
        if not row:raise HTTPException(404,"Cash float profile unavailable")
        return _reply(ctx,row)


@router.put("/{ident}")
def save_profile(ident:UUID,payload:ProfileCommand,request:Request,ctx:AuthContext=Depends(require_context),if_match:str|None=Header(None),idempotency_key:str|None=Header(None)):
    if if_match is None:raise HTTPException(428,"If-Match required")
    if not re.fullmatch(r'"(0|[1-9][0-9]{0,18})"',if_match):raise HTTPException(400,"Invalid revision")
    revision=int(if_match[1:-1])
    try:
        operation=UUID(idempotency_key or "")
        if not ident.int or not operation.int or revision>=2**63-1:raise ValueError
    except (ValueError,TypeError):raise HTTPException(400,"Invalid profile/operation/revision") from None
    data=checked_profile(payload.data.model_dump());key=name_key(data["name"])
    fingerprint=sha256(json.dumps([str(ident),revision,data],ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
    with request.app.state.db.connection() as conn:
        _authorize_profile(conn,ctx,request,write=True);lock_scope(conn,ctx)
        prior=conn.execute("SELECT * FROM cash_float_profile_commands WHERE tenant_id=%s AND company_id=%s AND operation_id=%s",(*_scope(ctx),operation)).fetchone()
        if prior:
            if str(prior["actor_id"])!=str(ctx.user_id) or prior["request_sha256"]!=fingerprint or prior["profile_id"]!=ident:raise HTTPException(409,"Profile operation conflict")
            return _reply(ctx,_get(conn,ctx,ident,prior["profile_revision"]))
        old=_get(conn,ctx,ident)
        if (old["revision"] if old else 0)!=revision:raise HTTPException(412,"Cash float profile revision changed")
        if not old:
            if ident.version!=4 or data["status"]!="active":raise HTTPException(422,"New active profile UUIDv4 required")
            if conn.execute("SELECT 1 FROM cash_float_profile_names WHERE tenant_id=%s AND company_id=%s AND name_key=%s",(*_scope(ctx),key)).fetchone():raise HTTPException(409,"Cash float profile name already reserved")
            conn.execute("INSERT INTO cash_float_profile_names(tenant_id,company_id,id,name,name_key,currency) VALUES(%s,%s,%s,%s,%s,%s)",(*_scope(ctx),ident,data["name"],key,data["currency"]))
        else:
            previous=_dto(ctx,old)["data"]
            if previous["status"]!="active" or data["name"]!=previous["name"] or data["currency"]!=previous["currency"]:raise HTTPException(409,"Archived or immutable profile identity")
            if data["status"]=="archived" and data["counts"]!=previous["counts"]:raise HTTPException(409,"Archive must retain exact saved profile")
        conn.execute("INSERT INTO cash_float_profile_versions(tenant_id,company_id,id,revision,status,counts,actor_id) VALUES(%s,%s,%s,%s,%s,%s,%s)",(*_scope(ctx),ident,revision+1,data["status"],Jsonb(data["counts"]),ctx.user_id))
        conn.execute("INSERT INTO cash_float_profile_commands(tenant_id,company_id,operation_id,actor_id,profile_id,profile_revision,request_sha256) VALUES(%s,%s,%s,%s,%s,%s,%s)",(*_scope(ctx),operation,ctx.user_id,ident,revision+1,fingerprint))
        return _reply(ctx,_get(conn,ctx,ident,revision+1))
