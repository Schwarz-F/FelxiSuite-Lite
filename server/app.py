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
        app.state.imap_providers=ProviderRegistry(cfg.imap_providers_json,allow_seen=cfg.central_inbox_seen_pilot)
        app.state.central_inbox_seen=cfg.central_inbox_seen_pilot
        app.state.inbox_cache=InboxCache()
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
                "features":["companies","scoped_sessions","resource_revision","customer_auto_number","supplier_auto_number","company_profile_revision","company_users_read","payment_terms_revision","dashboard_summary","dashboard_recent","order_drafts","order_draft_preview","draft_attachments"]+(["inventory_pilot","inventory_journal","inventory_reports"] if cfg.inventory_pilot else [])+(["internal_order_confirmation","confirmed_order_preview","confirmed_order_attachments"] if cfg.internal_order_pilot else [])+["order_line_kind","administration"]+(["followup_drafts","followup_draft_preview","followup_draft_edit"] if cfg.followup_draft_pilot else [])+(["document_design_registry"] if cfg.document_design_pilot else [])+(["followup_issuance_preflight","followup_server_render"] if cfg.document_design_pilot and cfg.followup_draft_pilot else [])+(["followup_confirmation_archive","confirmation_archive_mail_draft","central_sender_accounts","central_smtp_probe"] if cfg.confirmation_archive_pilot else [])+(["confirmation_archive_mail_send"] if cfg.confirmation_mail_send_pilot else [])+(["central_mail_inbox"] if cfg.central_inbox_pilot else []),"oidc_enabled":False,"public_internet":False,"private_tls_pilot":True}

        if cfg.central_inbox_seen_pilot:response["features"].append("central_mail_inbox_seen")
        return response

    @app.get("/api/v1/companies", response_model=list[auth.MembershipView])
    def companies(request:Request,credentials=Depends(auth.bearer)):
        with app.state.db.connection() as conn:
            return auth._memberships(conn,auth._session(conn,auth._credential(credentials))["user_id"])

    app.include_router(auth.router)
    # Spezifische Routen müssen vor der dynamischen Stammdatenroute stehen.
    from .orders import router as orders_router
    app.include_router(orders_router)
    if cfg.internal_order_pilot:
        from .confirmed_orders_api import router as internal_order_router
        app.include_router(internal_order_router)
    if cfg.followup_draft_pilot:
        from .followup_drafts import router as followup_router
        app.include_router(followup_router)
    if cfg.document_design_pilot:
        from .document_designs import router as design_router
        app.include_router(design_router)
    if cfg.document_design_pilot and cfg.followup_draft_pilot:
        from .followup_preflight import router as preflight_router
        app.include_router(preflight_router)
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
    from .attachments import router as attachments_router
    app.include_router(attachments_router)
    if cfg.inventory_pilot:
        from .inventory_api import router as inventory_router
        app.include_router(inventory_router)
    from .company_profiles import router as company_profiles_router
    app.include_router(company_profiles_router)
    from .payment_terms import router as payment_terms_router
    app.include_router(payment_terms_router)
    from .dashboard import router as dashboard_router
    app.include_router(dashboard_router)
    from .administration import router as administration_router
    app.include_router(administration_router)
    from .resources import router as resources_router
    app.include_router(resources_router)
    return app

