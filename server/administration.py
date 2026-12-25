"""Mandantenbezogene Serveradministration, explizit nur Owner/Admin."""
from hashlib import sha256
import json,re
from fastapi import APIRouter,Depends,Header,HTTPException,Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,Field,field_validator
from psycopg.types.json import Jsonb
from server.auth import AuthContext,require_context
from server.resources import _authorize,_scope,_idempotency,lock_scope

router=APIRouter(prefix="/api/v1/administration",tags=["administration"])

class AdminSettings(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    refresh_seconds:int=Field(ge=0,le=300)
    notice:str=Field(max_length=240)

    @field_validator("refresh_seconds")
    @classmethod
    def refresh(cls,value):
        if value not in (0,15,30,60,120,300):raise ValueError("Invalid refresh interval")
        return value

    @field_validator("notice")
    @classmethod
    def text(cls,value):
        if any(ord(c)<32 or ord(c)==127 for c in value):raise ValueError("Invalid notice")
        value.encode("utf-8",errors="strict")
        return value.strip()


class SettingsCommand(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    data:AdminSettings


def _admin(conn,ctx,request,*,write=False):
    _authorize(conn,ctx,request,write=write,permission_prefix="administration")
    role=conn.execute("SELECT role FROM memberships WHERE tenant_id=%s AND company_id=%s AND user_id=%s",(*_scope(ctx),ctx.user_id)).fetchone()
    if not role or role["role"] not in ("owner","admin"):raise HTTPException(403,"Administrator required")


def _view(conn,ctx):
    row=conn.execute("SELECT revision,data,updated_at FROM administration_settings WHERE tenant_id=%s AND company_id=%s",_scope(ctx)).fetchone()
    result={"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"revision":row["revision"] if row else 0,
            "data":row["data"] if row else {"refresh_seconds":30,"notice":""},"updated_at":row["updated_at"].isoformat() if row else None}
    return _checked(result,ctx)


def _checked(view,ctx):
    try:
        if set(view)!={"tenant_id","company_id","revision","data","updated_at"} or (view["tenant_id"],view["company_id"])!=tuple(map(str,_scope(ctx))) or type(view["revision"]) is not int or view["revision"]<0:raise ValueError
        view={**view,"data":AdminSettings.model_validate(view["data"]).model_dump()}
        if view["updated_at"] is not None and not isinstance(view["updated_at"],str):raise ValueError
        return view
    except (ValueError,TypeError,KeyError):raise HTTPException(500,"Invalid stored administration settings") from None


def _reply(view):
    return JSONResponse(view,headers={"Cache-Control":"no-store","ETag":f'"{view["revision"]}"'})


@router.get("")
def overview(request:Request,ctx:AuthContext=Depends(require_context)):
    db=request.app.state.db
    with db.connection() as conn:
        # Same scope/auth check for every statistic. No user identity, session
        # token, password, DSN, SQL text or cluster-wide database information.
        _admin(conn,ctx,request)
        scope=_scope(ctx)
        counts={k:0 for k in ("customers","products","suppliers")}
        for row in conn.execute("SELECT kind,count(*) AS n FROM resource_records WHERE tenant_id=%s AND company_id=%s AND kind IN ('customers','products','suppliers') GROUP BY kind",scope).fetchall():counts[row["kind"]]=row["n"]
        counts["order_drafts"]=conn.execute("SELECT count(*) AS n FROM order_drafts WHERE tenant_id=%s AND company_id=%s AND NOT locked_by_confirmation",scope).fetchone()["n"]
        counts["members"]=conn.execute("SELECT count(*) AS n FROM memberships WHERE tenant_id=%s AND company_id=%s",scope).fetchone()["n"]
        counts["active_sessions"]=conn.execute("""SELECT count(*) AS n FROM auth_sessions s JOIN memberships m ON m.tenant_id=s.tenant_id AND m.company_id=s.company_id AND m.user_id=s.user_id JOIN server_users u ON u.id=s.user_id
            WHERE s.tenant_id=%s AND s.company_id=%s AND u.enabled AND s.revoked_at IS NULL AND s.expires_at>clock_timestamp() AND s.refresh_expires_at>clock_timestamp()""",scope).fetchone()["n"]
        counts["attachments"]=conn.execute("SELECT count(*) AS n FROM draft_attachments WHERE tenant_id=%s AND company_id=%s",scope).fetchone()["n"]
        cfg=db.config
        flags={"inventory":cfg.inventory_pilot,"internal_order":cfg.internal_order_pilot,"followup_draft":cfg.followup_draft_pilot,"document_design":cfg.document_design_pilot,"confirmation_archive":cfg.confirmation_archive_pilot}
        if cfg.internal_order_pilot:counts["confirmed_orders"]=conn.execute("SELECT count(*) AS n FROM confirmed_orders WHERE tenant_id=%s AND company_id=%s",scope).fetchone()["n"]
        if cfg.followup_draft_pilot:counts["followup_drafts"]=conn.execute("SELECT count(*) AS n FROM followup_drafts WHERE tenant_id=%s AND company_id=%s",scope).fetchone()["n"]
        if cfg.inventory_pilot:counts["inventory_sites"]=conn.execute("SELECT count(*) AS n FROM inventory_sites WHERE tenant_id=%s AND company_id=%s AND active",scope).fetchone()["n"]
        if cfg.document_design_pilot:counts["designs"]=conn.execute("SELECT count(DISTINCT id) AS n FROM document_design_versions WHERE tenant_id=%s AND company_id=%s",scope).fetchone()["n"]
        if cfg.confirmation_archive_pilot:counts["confirmation_archive"]=conn.execute("SELECT count(*) AS n FROM confirmation_archive WHERE tenant_id=%s AND company_id=%s",scope).fetchone()["n"]
        # Read the required schemas on the same connection. Never expose the actual fingerprints.
        schema=conn.execute("SELECT version FROM server_schema WHERE singleton=true").fetchone()
        components={r["component"]:str(r["sha256"]).strip() for r in conn.execute("SELECT component,sha256 FROM server_schema_components").fetchall()}
        info=conn.execute("SELECT current_setting('server_version_num')::integer / 10000 AS postgres_major,clock_timestamp() AS checked_at").fetchone()
        status={"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"api_version":1,
                "schema_version":schema["version"] if schema else 0,"schema_current":bool(schema and schema["version"]==1 and components==db._expected_components),
                "postgres_major":info["postgres_major"],"checked_at":info["checked_at"].isoformat(),"features":flags,"counts":counts,"settings":_view(conn,ctx)}
        return JSONResponse(status,headers={"Cache-Control":"no-store"})


@router.put("/settings")
def update_settings(payload:SettingsCommand,request:Request,ctx:AuthContext=Depends(require_context),
                    if_match:str|None=Header(None),idempotency_key:str|None=Header(None)):
    if if_match is None:raise HTTPException(428,"If-Match required")
    if not re.fullmatch(r'"(0|[1-9][0-9]{0,18})"',if_match):raise HTTPException(400,"Invalid revision")
    rev=int(if_match[1:-1]);key=_idempotency(idempotency_key)
    if rev>=9223372036854775807:raise HTTPException(400,"Invalid revision")
    data=payload.data.model_dump()
    digest=sha256(json.dumps([rev,data],sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()).hexdigest()
    with request.app.state.db.connection() as conn:
        _admin(conn,ctx,request,write=True)
        lock_scope(conn,ctx)
        prior=conn.execute("SELECT request_hash,response FROM administration_commands WHERE tenant_id=%s AND company_id=%s AND actor_id=%s AND command_key=%s",(*_scope(ctx),ctx.user_id,key)).fetchone()
        if prior:
            if prior["request_hash"]!=digest:raise HTTPException(409,"Idempotency key already used")
            return _reply(_checked(prior["response"],ctx))
        if _view(conn,ctx)["revision"]!=rev:raise HTTPException(412,"Settings revision changed")
        if rev==0:conn.execute("INSERT INTO administration_settings(tenant_id,company_id,revision,data) VALUES(%s,%s,1,%s)",(*_scope(ctx),Jsonb(data)))
        else:conn.execute("UPDATE administration_settings SET revision=revision+1,data=%s,updated_at=clock_timestamp() WHERE tenant_id=%s AND company_id=%s",(Jsonb(data),*_scope(ctx)))
        result=_view(conn,ctx)
        conn.execute("INSERT INTO administration_commands(tenant_id,company_id,actor_id,command_key,request_hash,response) VALUES(%s,%s,%s,%s,%s,%s)",(*_scope(ctx),ctx.user_id,key,digest,Jsonb(result)))
        return _reply(result)
