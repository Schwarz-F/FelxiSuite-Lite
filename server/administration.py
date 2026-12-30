"""Mandantenbezogene Serveradministration, explizit nur Owner/Admin."""
from hashlib import sha256
import json,re
from fastapi import APIRouter,Depends,Header,HTTPException,Query,Request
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
def overview(request:Request,extended:bool=False,extended_modules:bool=False,operation_features:bool=False,operation_features_v2:bool=False,operation_feature_names:str=Query(default="",max_length=512),ctx:AuthContext=Depends(require_context)):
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
        if extended:
            # Old clients keep the exact pre-extension response by default.
            counts["archived_customers"]=conn.execute("SELECT count(*) AS n FROM resource_records WHERE tenant_id=%s AND company_id=%s AND kind='customers' AND data->'archiviert'='true'::jsonb",scope).fetchone()["n"]
            flags.update(central_inbox=cfg.central_inbox_pilot,central_inbox_seen=cfg.central_inbox_seen_pilot,confirmation_mail_send=cfg.confirmation_mail_send_pilot,cash_float_profiles=bool(getattr(cfg,"cash_float_profiles_pilot",False)),contract_drafts=bool(getattr(cfg,"contract_drafts_pilot",False)),personal_master=bool(getattr(cfg,"personal_master_pilot",False)))
            if extended_modules:
                flags["travel_drafts"]=bool(getattr(cfg,"travel_drafts_pilot",False))
                # Capability flags only: no private mailbox association counts,
                # transient carts or technical/fiscal state are ever exposed.
                flags.update(cash_cart_prepare=bool(getattr(cfg,"cash_cart_prepare_pilot",False)),mail_associations=bool(getattr(cfg,"mail_associations_pilot",False)),contract_draft_preview=bool(getattr(cfg,"contract_drafts_pilot",False) and cfg.document_design_pilot),travel_draft_preview=bool(getattr(cfg,"travel_drafts_pilot",False) and cfg.document_design_pilot))
                flags.update(cash_cart_draft=bool(getattr(cfg,"cash_cart_draft_pilot",False)),supplier_references=True,travel_provider_lists=bool(getattr(cfg,"travel_provider_lists_pilot",False)),creditor_invoice_drafts=bool(getattr(cfg,"creditor_invoice_drafts_pilot",False)))
                if operation_features:
                    flags.update(creditor_invoice_draft_preview=bool(cfg.creditor_invoice_drafts_pilot and cfg.document_design_pilot),supplier_reference_edit=True,purchase_supplier_sources=bool(cfg.inventory_pilot),mail_public_pdf=bool(cfg.mail_public_pdf_pilot),cash_shortcut_profiles=bool(cfg.cash_shortcut_profiles_pilot),creditor_invoice_original_proofs=bool(cfg.creditor_invoice_drafts_pilot),inventory_transfer_context=bool(cfg.inventory_pilot),inventory_count_preview=bool(cfg.inventory_pilot),purchase_typed_confirmation=bool(cfg.inventory_pilot),purchase_receipt_preview=bool(cfg.inventory_pilot),central_compose_drafts=bool(cfg.mail_compose_drafts_pilot),central_compose_send=bool(cfg.mail_compose_send_pilot),cash_tender_preview=bool(cfg.cash_tender_preview_pilot),travel_contract_drafts=bool(cfg.travel_drafts_pilot and cfg.contract_drafts_pilot),travel_contract_invoice_drafts=bool(cfg.travel_drafts_pilot and cfg.contract_drafts_pilot and cfg.followup_draft_pilot),purchase_linked_receipt=bool(cfg.purchase_linked_receipt_pilot))
                    if operation_features_v2:
                        flags.update(central_compose_send_multi=bool(cfg.mail_compose_send_multi_pilot),travel_contract_invoice_draft_preview=bool(cfg.travel_drafts_pilot and cfg.contract_drafts_pilot and cfg.followup_draft_pilot and cfg.document_design_pilot))
                    # Only return new named flags explicitly requested by a compatible client.
                    requested=set(operation_feature_names.split(","))
                    additions={"central_mail_history_browse":cfg.central_mail_history_browse_pilot,"inventory_custom_journal_reports":cfg.inventory_custom_reports_pilot,"inventory_custom_stock_reports":cfg.inventory_custom_reports_pilot,"inventory_count_commit":cfg.inventory_count_commit_pilot,"inventory_count_history":cfg.inventory_count_commit_pilot,"travel_mail_response_proposal":bool(cfg.mail_associations_pilot and cfg.central_inbox_pilot and cfg.travel_drafts_pilot),"travel_clarification":cfg.travel_clarification_pilot,"central_inbox_move":cfg.central_inbox_move_pilot,"cash_lifecycle_rehearsal":bool(cfg.cash_lifecycle_rehearsal_pilot and tuple(map(str,scope)) in cfg.cash_lifecycle_test_scopes),"invoice_settlement_rehearsal":bool(cfg.invoice_settlement_rehearsal_pilot and tuple(map(str,scope)) in cfg.invoice_issuance_test_scopes),"central_compose_attachment_dispatch":cfg.mail_compose_attachment_dispatch_pilot,"central_compose_attachment_rehearsal":cfg.mail_compose_attachment_rehearsal_pilot,"membership_role_preflight":bool(cfg.membership_role_preflight_pilot and ctx.role=="owner"),"membership_role_mutation_rehearsal":bool(cfg.membership_role_mutation_rehearsal_pilot and ctx.role=="owner" and tuple(map(str,scope)) in cfg.membership_role_mutation_test_scopes),"central_compose_attachments":cfg.mail_compose_attachments_pilot,"invoice_issuance_rehearsal":bool(cfg.invoice_issuance_rehearsal_pilot and tuple(map(str,scope)) in cfg.invoice_issuance_test_scopes)}
                    flags.update({k:v for k,v in additions.items() if k in requested})
                if flags["creditor_invoice_drafts"]:counts["creditor_invoice_drafts"]=conn.execute("SELECT count(DISTINCT id) AS n FROM creditor_invoice_draft_versions WHERE tenant_id=%s AND company_id=%s",scope).fetchone()["n"]
                if flags["travel_drafts"]:counts["travel_drafts"]=conn.execute("SELECT count(DISTINCT id) AS n FROM travel_draft_versions WHERE tenant_id=%s AND company_id=%s",scope).fetchone()["n"]
            if flags["contract_drafts"]:counts["contract_drafts"]=conn.execute("SELECT count(DISTINCT id) AS n FROM contract_draft_versions WHERE tenant_id=%s AND company_id=%s",scope).fetchone()["n"]
            if flags["personal_master"]:counts["personal_master"]=conn.execute("SELECT count(*) AS n FROM personal_master WHERE tenant_id=%s AND company_id=%s",scope).fetchone()["n"]
            if flags["cash_float_profiles"]:
                counts["cash_float_profiles"]=conn.execute("""SELECT count(*) AS n FROM (SELECT DISTINCT ON (id) id,status FROM cash_float_profile_versions WHERE tenant_id=%s AND company_id=%s ORDER BY id,revision DESC) latest WHERE status='active'""",scope).fetchone()["n"]
            if cfg.followup_draft_pilot:counts["invoice_drafts"]=conn.execute("SELECT count(*) AS n FROM invoice_drafts WHERE tenant_id=%s AND company_id=%s",scope).fetchone()["n"]
            if cfg.inventory_pilot:
                counts["purchase_drafts"]=conn.execute("SELECT count(*) AS n FROM purchase_drafts WHERE tenant_id=%s AND company_id=%s",scope).fetchone()["n"]
                counts["purchase_internal_confirmations"]=conn.execute("SELECT count(*) AS n FROM purchase_internal_confirmations WHERE tenant_id=%s AND company_id=%s",scope).fetchone()["n"]
                counts["inventory_site_details"]=conn.execute("SELECT count(*) AS n FROM inventory_site_details d JOIN inventory_sites s ON (s.tenant_id,s.company_id,s.id)=(d.tenant_id,d.company_id,d.site_id) WHERE d.tenant_id=%s AND d.company_id=%s AND s.active",scope).fetchone()["n"]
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
