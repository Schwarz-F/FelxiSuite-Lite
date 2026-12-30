"""Synthetic-only role mutation API; privileged routine is never auto-installed."""
from datetime import datetime
from typing import Literal
from uuid import UUID
from fastapi import APIRouter,Depends,Header,HTTPException,Request
from fastapi.responses import JSONResponse
from pydantic import Field
from psycopg import sql,errors
from server.auth import AuthContext,require_context
from server.company_profiles import Strict
from server.resources import _authorize,_scope
from server.role_mutation_rehearsal_config import validated_role_scope

router=APIRouter(prefix="/api/v1/company-users/role-rehearsal",tags=["synthetic membership role rehearsal"])
SIGNATURE="(text,uuid,uuid,uuid,uuid,uuid,text,text,bigint,uuid,boolean)"

class Change(Strict):
    expected_role:Literal["admin","editor","viewer"]
    desired_role:Literal["admin","editor","viewer"]
    expected_revision:int=Field(ge=1,lt=9223372036854775807)
    operation_id:str
    confirmed:bool
    confirm_all_target_sessions:bool


def ident(value):
    try:
        uid=UUID(value)
        if str(uid)!=value or uid.version!=4:raise ValueError
        return uid
    except (ValueError,TypeError):raise HTTPException(422,"Canonical UUIDv4 required") from None


def boundary(request,ctx,target):
    cfg=request.app.state.db.config
    cfg_scope=validated_role_scope(cfg.membership_role_mutation_rehearsal_pilot,cfg.membership_role_mutation_test_scopes,cfg.dsn)
    if not cfg_scope or _scope(ctx) not in cfg.membership_role_mutation_test_scopes:raise HTTPException(404,"Synthetic rehearsal not enabled for company")
    if ctx.role!="owner" or str(target)==ctx.user_id:raise HTTPException(403,"Owner required, no self change")
    return cfg_scope


def installed(conn,schema,runtime):
    # Fail closed if fixture is not explicitly installed or the restricted
    # connection/definer function boundary differs from the reviewed form.
    row=conn.execute("""SELECT current_database() db,current_schema() schema,current_user AS role,p.prosecdef,p.proconfig,
           NOT (d.rolcanlogin OR d.rolsuper OR d.rolbypassrls OR d.rolcreatedb OR d.rolcreaterole OR d.rolreplication) AS limited_definer,
           NOT (r.rolcanlogin OR r.rolsuper OR r.rolbypassrls OR r.rolcreatedb OR r.rolcreaterole OR r.rolreplication) AS limited_runtime,
           NOT EXISTS(SELECT 1 FROM pg_roles x WHERE (x.rolsuper OR x.rolbypassrls OR x.rolcreaterole OR x.rolcreatedb OR x.rolreplication) AND (pg_has_role(d.oid,x.oid,'MEMBER') OR pg_has_role(r.oid,x.oid,'MEMBER'))) AS no_elevated_membership,
           NOT has_schema_privilege(d.oid,n.oid,'CREATE') AS no_definer_create,
           NOT has_schema_privilege(r.oid,n.oid,'CREATE') AS no_runtime_create,
           n.nspowner<>d.oid AS no_definer_schema_owner,
           NOT has_any_column_privilege(r.oid,%s,'UPDATE') AS runtime_no_membership_update,
           NOT has_table_privilege(r.oid,%s,'INSERT,DELETE') AS runtime_no_membership_insert_delete,
           has_column_privilege(d.oid,%s,'role','UPDATE') AND NOT has_table_privilege(d.oid,%s,'UPDATE') AS role_column_only,
           has_function_privilege(r.oid,p.oid,'EXECUTE') AS runtime_execute,
           NOT EXISTS(SELECT 1 FROM aclexplode(COALESCE(p.proacl,acldefault('f',p.proowner))) e
             WHERE e.grantee NOT IN(p.proowner,r.oid) OR e.privilege_type<>'EXECUTE' OR (e.grantee=r.oid AND e.is_grantable)) AS exact_acl
          FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace JOIN pg_roles d ON d.oid=p.proowner JOIN pg_roles r ON r.rolname=current_user
          WHERE p.oid=to_regprocedure(%s) AND n.nspname=%s""",(schema+".memberships",schema+".memberships",schema+".memberships",schema+".memberships",schema+".rehearse_role_change"+SIGNATURE,schema)).fetchone()
    if (not row or row.pop("db")!="felxisuite_test" or row.pop("schema")!=schema or row.pop("role")!=runtime
            or row.pop("proconfig")!=["search_path=pg_catalog, "+schema+", pg_temp"] or not all(v is True for v in row.values())):
        raise HTTPException(503,"Synthetic role routine not installed or privileges differ")
    # The function owner must not acquire unrelated user or session write
    # privileges, or password/refresh-token reads. No receipt/scope writes
    # from the ordinary runtime. All direct grants are inspected, including
    # column grants and inherited privileges via has_column_privilege.
    checked=conn.execute("""SELECT d.rolname AS owner_name,
         NOT EXISTS (SELECT 1 FROM information_schema.columns c WHERE c.table_schema=%s AND
           ((c.table_name='memberships' AND c.column_name<>'role') OR
            (c.table_name='auth_sessions' AND c.column_name<>'revoked_at') OR c.table_name='server_users')
           AND has_column_privilege(d.oid,format('%%I.%%I',c.table_schema,c.table_name),c.column_name,'UPDATE')) AS definer_narrow_update,
         NOT has_column_privilege(d.oid,%s,'password_hash','SELECT') AND NOT has_column_privilege(d.oid,%s,'refresh_digest','SELECT') AS no_secret_reads,
         NOT has_table_privilege(d.oid,%s,'INSERT,DELETE') AND NOT has_table_privilege(d.oid,%s,'INSERT,DELETE') AND NOT has_table_privilege(d.oid,%s,'INSERT,DELETE') AS no_definer_general_writes,
         NOT has_table_privilege(d.oid,%s,'INSERT,UPDATE,DELETE') AND NOT has_any_column_privilege(d.oid,%s,'UPDATE,INSERT') AS immutable_allowlist,
         NOT has_table_privilege(d.oid,%s,'UPDATE,DELETE') AND NOT has_any_column_privilege(d.oid,%s,'UPDATE') AS immutable_receipts,
         NOT has_table_privilege(current_user,%s,'SELECT,INSERT,UPDATE,DELETE') AND NOT has_any_column_privilege(current_user,%s,'SELECT,INSERT,UPDATE') AND
         NOT has_table_privilege(current_user,%s,'SELECT,INSERT,UPDATE,DELETE') AND NOT has_any_column_privilege(current_user,%s,'SELECT,INSERT,UPDATE') AS no_runtime_private_table_grants
         FROM pg_proc p JOIN pg_roles d ON d.oid=p.proowner WHERE p.oid=to_regprocedure(%s)""",(schema,schema+".server_users",schema+".auth_sessions",schema+".memberships",schema+".server_users",schema+".auth_sessions",schema+".role_rehearsal_scopes",schema+".role_rehearsal_scopes",schema+".role_rehearsal_receipts",schema+".role_rehearsal_receipts",schema+".role_rehearsal_scopes",schema+".role_rehearsal_scopes",schema+".role_rehearsal_receipts",schema+".role_rehearsal_receipts",schema+".rehearse_role_change"+SIGNATURE)).fetchone()
    if not checked or not checked.pop("owner_name").startswith("test_role_definer_") or not all(v is True for v in checked.values()):raise HTTPException(503,"Synthetic role routine privileges differ")


def reply(receipt,ctx,target,data):
    expected={"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"actor_id":str(ctx.user_id),"target_id":str(target),"operation_id":data.operation_id,
              "expected_role":data.expected_role,"desired_role":data.desired_role,"expected_revision":data.expected_revision,"applied_revision":data.expected_revision+1}
    if type(receipt) is not dict or set(receipt)!=set(expected)|{"revoked_sessions","applied_at"} or any(type(receipt[k]) is not type(v) or receipt[k]!=v for k,v in expected.items()):raise HTTPException(503,"Invalid synthetic role receipt")
    if type(receipt["revoked_sessions"]) is not int or receipt["revoked_sessions"]<0:raise HTTPException(503,"Invalid synthetic role receipt")
    try:
        if type(receipt["applied_at"]) is not str or datetime.fromisoformat(receipt["applied_at"]).tzinfo is None:raise ValueError
    except (ValueError,TypeError):raise HTTPException(503,"Invalid synthetic role receipt") from None
    return JSONResponse({**receipt,"test_only":True},headers={"Cache-Control":"no-store"})


@router.get("/{target_id}")
def snapshot(target_id:str,request:Request,ctx:AuthContext=Depends(require_context)):
    target=ident(target_id);schema,runtime=boundary(request,ctx,target)
    with request.app.state.db.connection() as conn:
        _authorize(conn,ctx,request,permission_prefix="company_users")
        installed(conn,schema,runtime)
        actor=conn.execute("SELECT role FROM memberships WHERE user_id=%s AND tenant_id=%s AND company_id=%s",(ctx.user_id,*_scope(ctx))).fetchone()
        if not actor or actor["role"]!="owner":raise HTTPException(403,"Owner required")
        row=conn.execute("""SELECT m.role,m.rehearsal_revision,u.enabled FROM memberships m JOIN server_users u ON u.id=m.user_id
            WHERE m.user_id=%s AND m.tenant_id=%s AND m.company_id=%s""",(target,*_scope(ctx))).fetchone()
        if not row or row["role"]=="owner" or not row["enabled"]:raise HTTPException(403,"Target denied")
        return JSONResponse({"test_only":True,"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"actor_id":str(ctx.user_id),"target_id":str(target),"expected_role":row["role"],"expected_revision":row["rehearsal_revision"],"all_target_sessions_will_be_revoked":True},headers={"Cache-Control":"no-store"})


@router.post("/{target_id}")
def change(target_id:str,data:Change,request:Request,ctx:AuthContext=Depends(require_context),idempotency_key:str|None=Header(None)):
    target=ident(target_id);operation=ident(data.operation_id);schema,runtime=boundary(request,ctx,target)
    if idempotency_key is None:raise HTTPException(428,"Idempotency-Key required")
    if idempotency_key!=data.operation_id or data.expected_role==data.desired_role or not data.confirmed or not data.confirm_all_target_sessions:raise HTTPException(422,"Exact confirmed synthetic role request required")
    token=request.headers.get("authorization","").partition(" ")[2]
    try:
        with request.app.state.db.connection() as conn:
            # No _authorize here: it acquires actor membership and session locks
            # before target lock. The SECURITY DEFINER routine rechecks scope,
            # session digest, owner role and target after globally ordered locks.
            installed(conn,schema,runtime)
            row=conn.execute(sql.SQL("SELECT {}.rehearse_role_change(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) receipt").format(sql.Identifier(schema)),
                (token,ctx.session_id,*_scope(ctx),ctx.user_id,target,data.expected_role,data.desired_role,data.expected_revision,operation,True)).fetchone()
            return reply(row["receipt"],ctx,target,data)
    except errors.InsufficientPrivilege:raise HTTPException(403,"Synthetic scope, owner or target denied") from None
    except errors.SerializationFailure:raise HTTPException(412,"Membership changed") from None
    except errors.InvalidParameterValue:raise HTTPException(409,"Operation differs from recorded request") from None
