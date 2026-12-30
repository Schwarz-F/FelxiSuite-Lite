"""GUI-freie REST-Pilot-API. Kein Serverstart bei Import."""
import logging
import re
from fastapi import FastAPI, Request, Depends, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
import psycopg
from .config import Config
from .db import Database
from . import auth

log=logging.getLogger(__name__)

class BodyLimit:
    """Bounded buffering vor JSON-Parser, inklusive chunked Requests."""
    def __init__(self, app, limit=262144):
        self.app=app
        self.limit=limit

    async def __call__(self, scope, receive, send):
        if scope["type"]!="http":
            return await self.app(scope, receive, send)
        limit=self.limit
        if scope.get("method")=="POST" and re.fullmatch(
                r"/api/v1/order-drafts/[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}/attachments",
                scope.get("path","")):
            limit=5600000
        if scope.get("method")=="POST" and re.fullmatch(
                r"/api/v1/mail-compose-drafts/[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}/[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}/attachments",
                scope.get("path","")):
            limit=3000000
        body=bytearray()
        while True:
            msg=await receive()
            if msg["type"]=="http.disconnect":
                return
            if msg["type"]!="http.request":
                return
            chunk=msg.get("body", b"")
            if len(body)+len(chunk)>limit:
                await JSONResponse(status_code=413,content={"detail":"Anfrage zu groß."},
                                   headers={"Cache-Control":"no-store"})(scope,receive,send)
                return
            body.extend(chunk)
            if not msg.get("more_body",False):
                break
        delivered=False

        async def replay():
            nonlocal delivered
            if not delivered:
                delivered=True
                return {"type":"http.request","body":bytes(body),"more_body":False}
            return await receive()

        await self.app(scope,replay,send)


def create_app(config=None):
    cfg=config if config is not None else Config.from_env()
    app=FastAPI(title="Sortware Server (Pilot)",version="1",docs_url=None,redoc_url=None)
    app.state.db=Database(cfg)
    from .mail_providers import ProviderRegistry
    app.state.mail_providers=ProviderRegistry(cfg.mail_providers_json)
    if cfg.central_inbox_pilot:
        from .central_inbox import InboxCache
        app.state.imap_providers=ProviderRegistry(cfg.imap_providers_json,allow_seen=cfg.central_inbox_seen_pilot,allow_move=True)
        app.state.central_inbox_seen=cfg.central_inbox_seen_pilot
        if cfg.central_inbox_move_pilot:
            from secrets import token_bytes as move_token_bytes
            app.state.inbox_move_secret=move_token_bytes(32)
        app.state.mail_public_pdf_pilot=cfg.mail_public_pdf_pilot
        app.state.inbox_cache=InboxCache()
        from .central_folder_messages import FolderDirectory
        app.state.folder_directory=FolderDirectory()
        if cfg.central_mail_history_browse_pilot:
            from .central_mail_history_browse import BrowseCache
            app.state.mail_history_browse=BrowseCache()
    app.add_middleware(BodyLimit)

    @app.middleware("http")
    async def no_cache(request, call_next):
        try:
            response=await call_next(request)
        except Exception as exc:
            # Fehler vor Response-Start nicht erneut an Uvicorn propagieren.
            # Insbesondere niemals rohe Request-/SQL-/Exception-Werte loggen.
            log.warning("Interner Serverfehler: %s",type(exc).__name__)
            response=JSONResponse(status_code=500,content={"detail":"Interner Serverfehler."})
        response.headers["Cache-Control"]="no-store"
        response.headers["X-Content-Type-Options"]="nosniff"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(request,exc):
        # Pydantic-Fehler enthalten u.U. Passwort/Token als input: kein Echo.
        return JSONResponse(status_code=422,content={"detail":"Ungültige Eingabedaten."})

    @app.exception_handler(psycopg.Error)
    async def db_error(request,exc):
        log.warning("Datenbankoperation fehlgeschlagen: %s",type(exc).__name__)
        return JSONResponse(status_code=503,content={"detail":"Datenbankoperation nicht verfügbar."})

    @app.exception_handler(Exception)
    async def general_error(request,exc):
        log.warning("Interner Serverfehler: %s",type(exc).__name__)
        return JSONResponse(status_code=500,content={"detail":"Interner Serverfehler."},
                            headers={"Cache-Control":"no-store"})

    @app.get("/api/v1/health")
    def health():
        if not app.state.db.health():
            raise HTTPException(503,"Server nicht initialisiert.")
        return {"status":"ok"}

    @app.get("/api/v1/capabilities")
    def capability():
        response={"api_version":1,"auth_modes":["password"],"server_mode":"pilot",
                "features":["companies","scoped_sessions","resource_revision","customer_auto_number","supplier_auto_number","supplier_references","supplier_reference_edit","company_profile_revision","company_users_read","payment_terms_revision","dashboard_summary","dashboard_recent","order_drafts","order_draft_preview","draft_attachments"]+(["inventory_pilot","inventory_bulk_export","inventory_bulk_master","inventory_transfer_context","inventory_count_preview","inventory_journal","inventory_reports","inventory_reports_current_ek","dashboard_stock_warnings","inventory_site_details","purchase_drafts","purchase_supplier_sources","purchase_typed_confirmation","purchase_internal_confirmation","purchase_receipt_preview"] if cfg.inventory_pilot else [])+(["internal_order_confirmation","confirmed_order_preview","confirmed_order_attachments"] if cfg.internal_order_pilot else [])+["order_line_kind","administration"]+(["followup_drafts","followup_draft_preview","followup_draft_edit","invoice_drafts","standalone_invoice_drafts","invoice_free_positions","invoice_draft_deposits","followup_invoice_draft_deposits"] if cfg.followup_draft_pilot else [])+(["document_design_registry"] if cfg.document_design_pilot else [])+(["followup_issuance_preflight","followup_server_render"] if cfg.document_design_pilot and cfg.followup_draft_pilot else [])+(["followup_confirmation_archive","confirmation_archive_mail_draft","central_sender_accounts","central_smtp_probe"] if cfg.confirmation_archive_pilot else [])+(["confirmation_archive_mail_send"] if cfg.confirmation_mail_send_pilot else [])+(["central_mail_inbox"] if cfg.central_inbox_pilot else []),"oidc_enabled":False,"public_internet":False,"private_tls_pilot":True}

        if cfg.inventory_custom_reports_pilot:response["features"].extend(["inventory_custom_stock_reports","inventory_custom_journal_reports"])
        if cfg.central_inbox_pilot:response["features"].extend(["central_mail_inbox_attachments","central_mail_folders"])
        if cfg.central_mail_history_browse_pilot:response["features"].extend(["central_mail_history_browse","central_mail_history_attachments"])
        if cfg.central_inbox_seen_pilot:response["features"].append("central_mail_inbox_seen")
        if cfg.central_inbox_move_pilot:response["features"].append("central_mail_uid_move")
        if cfg.central_inbox_pilot:response["features"].append("central_mail_move_receipts")
        if cfg.mail_associations_pilot:response["features"].append("central_mail_associations")
        if cfg.mail_associations_pilot and cfg.central_inbox_pilot and cfg.travel_drafts_pilot:response["features"].append("travel_mail_response_proposal")
        if cfg.travel_clarification_pilot:response["features"].append("travel_clarifications")
        if cfg.mail_public_pdf_pilot:response["features"].append("central_mail_public_pdf")
        if cfg.mail_compose_drafts_pilot:response["features"].extend(["central_compose_drafts","central_compose_contact_directory"])
        if cfg.mail_compose_drafts_pilot:response["features"].append("central_compose_delivery_status")
        if cfg.mail_compose_attachment_dispatch_pilot:response["features"].append("central_compose_attachment_dispatch")
        if cfg.mail_compose_attachments_pilot:response["features"].append("central_compose_attachments")
        if cfg.membership_role_preflight_pilot:response["features"].append("membership_role_preflight")
        if cfg.membership_role_mutation_rehearsal_pilot:response["features"].append("membership_role_mutation_rehearsal")
        if cfg.mail_compose_send_pilot:response["features"].append("central_compose_send")
        if cfg.mail_compose_send_multi_pilot:response["features"].append("central_compose_send_multi")
        if cfg.cash_float_profiles_pilot:response["features"].append("cash_float_profiles")
        if cfg.cash_shortcut_profiles_pilot:response["features"].append("cash_shortcut_profiles")
        if cfg.cash_cart_prepare_pilot:response["features"].append("cash_cart_prepare")
        if cfg.cash_cart_draft_pilot:response["features"].append("cash_cart_draft")
        if cfg.cash_tender_preview_pilot:response["features"].append("cash_tender_preview")
        if cfg.purchase_linked_receipt_pilot:response["features"].append("purchase_linked_receipt")
        if cfg.inventory_count_commit_pilot:response["features"].extend(["inventory_count_commit","inventory_count_history"])
        if cfg.contract_drafts_pilot:response["features"].append("contract_drafts")
        if cfg.contract_drafts_pilot and cfg.document_design_pilot:response["features"].append("contract_draft_preview")
        if cfg.invoice_settlement_rehearsal_pilot:response["features"].append("invoice_settlement_rehearsal")
        if cfg.invoice_issuance_rehearsal_pilot:response["features"].append("invoice_issuance_rehearsal")
        if cfg.cash_lifecycle_rehearsal_pilot:response["features"].append("cash_lifecycle_rehearsal")
        if cfg.travel_drafts_pilot:response["features"].append("travel_drafts")
        if cfg.travel_drafts_pilot and cfg.contract_drafts_pilot:response["features"].append("travel_contract_drafts")
        if cfg.travel_drafts_pilot and cfg.contract_drafts_pilot and cfg.followup_draft_pilot:response["features"].append("travel_contract_invoice_drafts")
        if cfg.travel_drafts_pilot and cfg.contract_drafts_pilot and cfg.followup_draft_pilot and cfg.document_design_pilot:response["features"].append("travel_contract_invoice_draft_preview")
        if cfg.travel_provider_lists_pilot:response["features"].append("travel_provider_lists")
        if cfg.creditor_invoice_drafts_pilot:response["features"].extend(("creditor_invoice_drafts","creditor_invoice_virtual_sources","creditor_invoice_original_proofs"))
        if cfg.creditor_invoice_drafts_pilot and cfg.document_design_pilot:response["features"].append("creditor_invoice_draft_preview")
        if cfg.travel_drafts_pilot and cfg.document_design_pilot:response["features"].append("travel_draft_preview")
        if cfg.personal_master_pilot:response["features"].append("personal_master")
        response["features"].append("customer_order_history")
        response["features"].append("customer_contacts")
        response["features"].append("customer_properties")
        response["features"].append("customer_number_reservations")
        return response

    @app.get("/api/v1/companies", response_model=list[auth.MembershipView])
    def companies(request:Request,credentials=Depends(auth.bearer)):
        with app.state.db.connection() as conn:
            return auth._memberships(conn,auth._session(conn,auth._credential(credentials))["user_id"])

    app.include_router(auth.router)
    # Spezifische Routen müssen vor der dynamischen Stammdatenroute stehen.
    from .orders import router as orders_router
    app.include_router(orders_router)
    from .customer_history import router as customer_history_router
    app.include_router(customer_history_router)
    from .customer_contacts import router as customer_contacts_router
    app.include_router(customer_contacts_router)
    from .customer_properties import router as customer_properties_router
    app.include_router(customer_properties_router)
    if cfg.internal_order_pilot:
        from .confirmed_orders_api import router as internal_order_router
        app.include_router(internal_order_router)
    if cfg.followup_draft_pilot:
        from .followup_drafts import router as followup_router
        app.include_router(followup_router)
        from .invoice_drafts import router as invoice_router
        app.include_router(invoice_router)
    if cfg.document_design_pilot:
        from .document_designs import router as design_router
        app.include_router(design_router)
    if cfg.document_design_pilot and cfg.followup_draft_pilot:
        from .followup_preflight import router as preflight_router
        app.include_router(preflight_router)
    if cfg.cash_lifecycle_rehearsal_pilot:
        from .cash_lifecycle_rehearsal import router as cash_lifecycle_rehearsal_router
        app.include_router(cash_lifecycle_rehearsal_router)
    if cfg.invoice_settlement_rehearsal_pilot:
        from .invoice_settlement_rehearsal import router as settlement_rehearsal_router
        app.include_router(settlement_rehearsal_router)
    if cfg.invoice_issuance_rehearsal_pilot:
        from .invoice_issuance_rehearsal import router as invoice_rehearsal_router
        app.include_router(invoice_rehearsal_router)
    if cfg.confirmation_archive_pilot:
        from .confirmation_archive_api import router as confirmation_archive_router
        app.include_router(confirmation_archive_router)
        from .confirmation_mail_drafts import router as confirmation_mail_router
        app.include_router(confirmation_mail_router)
        from .sender_accounts import router as sender_accounts_router
        app.include_router(sender_accounts_router)
    if cfg.confirmation_mail_send_pilot:
        from .confirmation_mail_dispatch import router as dispatch_router
        app.include_router(dispatch_router)
    if cfg.central_inbox_pilot:
        from .central_inbox import router as inbox_router
        app.include_router(inbox_router)
        from .central_mail_folders import router as folder_discovery_router
        from .central_folder_messages import router as folder_messages_router
        app.include_router(folder_discovery_router)
        app.include_router(folder_messages_router)
        if cfg.central_mail_history_browse_pilot:
            from .central_mail_history_browse import router as history_browse_router
            app.include_router(history_browse_router)
        from .central_mail_moves import receipt_router as mail_move_receipt_router,router as mail_move_router
        app.include_router(mail_move_receipt_router)
        if cfg.central_inbox_move_pilot:app.include_router(mail_move_router)
        if cfg.mail_public_pdf_pilot:
            from .mail_public_pdf import router as mail_public_pdf_router
            app.include_router(mail_public_pdf_router)
        if cfg.mail_associations_pilot:
            from .mail_associations import router as associations_router
            app.include_router(associations_router)
            if cfg.travel_drafts_pilot:
                from .travel_mail_response import router as travel_response_router
                app.include_router(travel_response_router)
                if cfg.travel_clarification_pilot:
                    from .travel_clarifications import router as travel_clarification_router
                    app.include_router(travel_clarification_router)
    if cfg.mail_compose_drafts_pilot:
        from .mail_compose_drafts import router as compose_drafts_router
        from .mail_contact_directory import router as compose_contacts_router
        app.include_router(compose_contacts_router)
        app.include_router(compose_drafts_router)
    if cfg.mail_compose_attachments_pilot:
        from .mail_compose_attachments import router as compose_attachments_router
        app.include_router(compose_attachments_router)
    if cfg.mail_compose_send_pilot:
        from secrets import token_bytes
        from .mail_compose_dispatch import router as compose_send_router
        app.state.compose_send_secret=token_bytes(32)
        app.include_router(compose_send_router)
    from .attachments import router as attachments_router
    app.include_router(attachments_router)
    if cfg.inventory_pilot:
        from .inventory_api import router as inventory_router
        app.include_router(inventory_router)
        from .inventory_transfer import router as inventory_transfer_router
        app.include_router(inventory_transfer_router)
        from .inventory_count_preview import router as count_preview_router
        app.include_router(count_preview_router)
        from .purchase_drafts import router as purchase_router
        app.include_router(purchase_router)
        if cfg.inventory_custom_reports_pilot:
            from .inventory_custom_reports import router as custom_report_router
            app.include_router(custom_report_router)
        if cfg.inventory_count_commit_pilot:
            from .inventory_count_commit import router as count_commit_router
            app.include_router(count_commit_router)
        if cfg.purchase_linked_receipt_pilot:
            from .purchase_receipts import router as purchase_receipt_router
            app.include_router(purchase_receipt_router)
    from .company_profiles import router as company_profiles_router
    app.include_router(company_profiles_router)
    if cfg.membership_role_mutation_rehearsal_pilot:
        from .role_mutation_rehearsal import router as role_mutation_rehearsal_router
        app.include_router(role_mutation_rehearsal_router)
    if cfg.personal_master_pilot:
        from .personal_master import router as personal_master_router
        app.include_router(personal_master_router)
    if cfg.contract_drafts_pilot:
        from .contract_drafts import router as contract_drafts_router
        app.include_router(contract_drafts_router)
        if cfg.document_design_pilot:
            from .contract_drafts import preview_router as contract_preview_router
            app.include_router(contract_preview_router)
    if cfg.creditor_invoice_drafts_pilot:
        from .creditor_invoice_drafts import router as creditor_invoice_drafts_router
        app.include_router(creditor_invoice_drafts_router)
        from .creditor_original_proofs import router as creditor_original_proofs_router
        app.include_router(creditor_original_proofs_router)
        if cfg.document_design_pilot:
            from .creditor_invoice_drafts import preview_router as creditor_preview_router
            app.include_router(creditor_preview_router)
    if cfg.travel_drafts_pilot:
        from .travel_drafts import router as travel_drafts_router
        app.include_router(travel_drafts_router)
        if cfg.contract_drafts_pilot:
            from .travel_contract_drafts import router as travel_contract_router
            app.include_router(travel_contract_router)
            if cfg.followup_draft_pilot:
                from .travel_contract_invoice_drafts import router as travel_contract_invoice_router
                app.include_router(travel_contract_invoice_router)
                if cfg.document_design_pilot:
                    from .travel_contract_invoice_drafts import preview_router as linked_invoice_preview_router
                    app.include_router(linked_invoice_preview_router)
        if cfg.travel_provider_lists_pilot:
            from .travel_provider_lists import router as travel_provider_router
            app.include_router(travel_provider_router)
        if cfg.document_design_pilot:
            from .travel_drafts import preview_router as travel_preview_router
            app.include_router(travel_preview_router)
    if cfg.cash_cart_prepare_pilot:
        from .cash_cart_prepare import router as cash_cart_router
        app.include_router(cash_cart_router)
        if cfg.cash_cart_draft_pilot:
            from .cash_cart_drafts import router as cart_draft_router
            app.include_router(cart_draft_router)
            if cfg.cash_tender_preview_pilot:
                from .cash_tender_preview import router as tender_preview_router
                app.include_router(tender_preview_router)
    if cfg.cash_shortcut_profiles_pilot:
        from .cash_shortcut_profiles import router as cash_shortcut_router
        app.include_router(cash_shortcut_router)
    if cfg.cash_float_profiles_pilot:
        from .cash_float_profiles import router as cash_float_router
        app.include_router(cash_float_router)
    from .payment_terms import router as payment_terms_router
    app.include_router(payment_terms_router)
    from .dashboard import router as dashboard_router
    app.include_router(dashboard_router)
    from .administration import router as administration_router
    app.include_router(administration_router)
    from .supplier_references import router as supplier_references_router
    app.include_router(supplier_references_router)
    from .resources import router as resources_router
    app.include_router(resources_router)
    return app

