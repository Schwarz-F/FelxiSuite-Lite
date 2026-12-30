"""Persistent, fictional local pilot in the dedicated Docker test database.

Not a production importer or deployment. No real local Sortware profile is read.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import secrets

SCHEMA = "sortware_demo"
PORT = 58080
NAME = "FelxiSuite-DevTest"
RUNTIME_ROLE = "sortware_demo_runtime"

def demo_config(runtime=False):
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    from server.config import Config
    dsn=os.environ.get("SORTWARE_SERVER_DSN" if runtime else "SORTWARE_TEST_DSN","")
    parts=conninfo_to_dict(dsn)
    if (parts.get("dbname")!="felxisuite_test" or parts.get("host")!="127.0.0.1"
        or parts.get("port")!="55432" or parts.get("user")!=(RUNTIME_ROLE if runtime else "felxisuite_test")
        or parts.get("hostaddr") not in (None,"127.0.0.1") or parts.get("service")
        or os.environ.get("PGSERVICE") or os.environ.get("PGHOSTADDR") not in (None,"","127.0.0.1")):
        raise RuntimeError("Demo nur im dedizierten lokalen Docker-Testcontainer erlaubt.")
    flag=os.environ.get("SORTWARE_ENABLE_INVENTORY_PILOT","0")
    if flag not in ("0","1"):
        raise RuntimeError("Demo-Inventarpilot muss ausdrücklich 0 oder 1 sein.")
    internal=os.environ.get("SORTWARE_ENABLE_INTERNAL_ORDER_PILOT","0")
    followup=os.environ.get("SORTWARE_ENABLE_FOLLOWUP_DRAFT_PILOT","0")
    design=os.environ.get("SORTWARE_ENABLE_DOCUMENT_DESIGN_PILOT","0")
    if design not in ("0","1"):raise RuntimeError("Demo-Vorlagenpilot muss 0 oder 1 sein.")
    if internal not in ("0","1") or followup not in ("0","1") or (followup=="1" and internal!="1"):
        raise RuntimeError("Demo-Folgebelegentwürfe erfordern den ausdrücklich aktivierten internen Auftragspilot.")
    archive=os.environ.get("SORTWARE_ENABLE_CONFIRMATION_ARCHIVE_PILOT","0")
    if archive not in ("0","1") or (archive=="1" and not (internal==followup==design=="1")):
        raise RuntimeError("Demo-Bestätigungsarchiv erfordert Auftrag, Folgebelege und Design.")
    send=os.environ.get("SORTWARE_ENABLE_CONFIRMATION_MAIL_SEND_PILOT","0")
    if send not in ("0","1") or (send=="1" and archive!="1"):raise RuntimeError("Demo-Mailversand benötigt Archivpilot.")
    inbox=os.environ.get("SORTWARE_ENABLE_CENTRAL_INBOX_PILOT","0")
    if inbox not in ("0","1") or (inbox=="1" and archive!="1"):raise RuntimeError("Demo-Posteingang benötigt Archivpilot.")
    seen=os.environ.get("SORTWARE_ENABLE_CENTRAL_INBOX_SEEN_PILOT","0")
    if seen not in ("0","1") or (seen=="1" and inbox!="1"):raise RuntimeError("Demo-Lesestatus benötigt Posteingangspilot.")
    compose=os.environ.get("SORTWARE_ENABLE_MAIL_COMPOSE_DRAFTS_PILOT","0")
    if compose not in ("0","1") or (compose=="1" and archive!="1"):raise RuntimeError("Demo-Mailentwurf erfordert zentrale Absenderregistry.")
    attachments=os.environ.get("SORTWARE_DEMO_MAIL_COMPOSE_ATTACHMENTS","0")
    if attachments not in ("0","1") or (attachments=="1" and compose!="1"):raise RuntimeError("Private Demo-Mailanlagen erfordern den Entwurfspilot.")
    public_pdf=os.environ.get("SORTWARE_ENABLE_MAIL_PUBLIC_PDF_PILOT","0")
    if public_pdf not in ("0","1") or (public_pdf=="1" and inbox!="1"):raise RuntimeError("Demo-Mail-PDF erfordert Posteingangspilot.")
    cash_shortcuts=os.environ.get("SORTWARE_ENABLE_CASH_SHORTCUT_PROFILES_PILOT","0")
    if cash_shortcuts not in ("0","1"):raise RuntimeError("Demo-Kassen-Shortcuts brauchen explizite Freigabe.")
    cash_profiles=os.environ.get("SORTWARE_ENABLE_CASH_FLOAT_PROFILES_PILOT","0")
    if cash_profiles not in ("0","1"):raise RuntimeError("Demo-Wechselgeldprofile muessen ausdruecklich 0 oder 1 sein.")
    contracts=os.environ.get("SORTWARE_ENABLE_CONTRACT_DRAFTS_PILOT","0")
    personnel=os.environ.get("SORTWARE_ENABLE_PERSONAL_MASTER_PILOT","0")
    travel=os.environ.get("SORTWARE_ENABLE_TRAVEL_DRAFTS_PILOT","0")
    providers=os.environ.get("SORTWARE_ENABLE_TRAVEL_PROVIDER_LISTS_PILOT","0")
    creditor=os.environ.get("SORTWARE_ENABLE_CREDITOR_INVOICE_DRAFTS_PILOT","0")
    if providers not in ("0","1") or (providers=="1" and travel!="1") or creditor not in ("0","1"):raise RuntimeError("Demo-Reiseanbieterlisten brauchen Reiseplanung; Kreditorenentwuerfe ausdruecklich 0 oder 1 setzen.")
    cart=os.environ.get("SORTWARE_ENABLE_CASH_CART_PREPARE_PILOT","0")
    cart_draft=os.environ.get("SORTWARE_ENABLE_CASH_CART_DRAFT_PILOT","0")
    if cart_draft not in ("0","1") or (cart_draft=="1" and cart!="1"):raise RuntimeError("Persistenter Kassenentwurf erfordert ausdruecklichen Warenkorbpilot.")
    tender=os.environ.get("SORTWARE_ENABLE_CASH_TENDER_PREVIEW_PILOT","0")
    if tender not in ("0","1") or (tender=="1" and cart_draft!="1"):raise RuntimeError("Demo-Zahlartenvorschau braucht den privaten gespeicherten Warenkorb.")
    associations=os.environ.get("SORTWARE_ENABLE_MAIL_ASSOCIATIONS_PILOT","0")
    if cart not in ("0","1") or associations not in ("0","1") or (associations=="1" and inbox!="1"):raise RuntimeError("Demo-Warenkorb und interne Mailverknuepfungen erfordern explizite Schalter; Mailverknuepfungen setzen Posteingang voraus.")
    if travel not in ("0","1"):raise RuntimeError("Demo-Reiseplanung muss ausdruecklich 0 oder 1 sein.")
    if contracts not in ("0","1") or personnel not in ("0","1"):raise RuntimeError("Demo-Vertragsentwuerfe und Personalstamm muessen ausdruecklich 0 oder 1 sein.")
    # Demo deliberately ignores every operator provider secret and cannot
    # actually contact any configured SMTP server.
    return Config(make_conninfo(dsn,hostaddr="127.0.0.1",options="-csearch_path="+SCHEMA),
                  inventory_pilot=(flag=="1"),internal_order_pilot=(internal=="1"),followup_draft_pilot=(followup=="1"),document_design_pilot=(design=="1"),confirmation_archive_pilot=(archive=="1"),confirmation_mail_send_pilot=(send=="1"),central_inbox_pilot=(inbox=="1"),central_inbox_seen_pilot=(seen=="1"),cash_float_profiles_pilot=(cash_profiles=="1"),cash_shortcut_profiles_pilot=(cash_shortcuts=="1"),contract_drafts_pilot=(contracts=="1"),personal_master_pilot=(personnel=="1"),travel_drafts_pilot=(travel=="1"),travel_provider_lists_pilot=(providers=="1"),creditor_invoice_drafts_pilot=(creditor=="1"),cash_cart_prepare_pilot=(cart=="1"),cash_cart_draft_pilot=(cart_draft=="1"),cash_tender_preview_pilot=(tender=="1"),mail_associations_pilot=(associations=="1"),mail_public_pdf_pilot=(public_pdf=="1"),mail_compose_drafts_pilot=(compose=="1"),mail_compose_attachments_pilot=(attachments=="1"))

def setup(cfg, access_file):
    import psycopg
    from server.db import Database
    from server.__main__ import bootstrap,add_user,add_company,membership
    if access_file.exists():
        # Existing credentials and records are never reset by repeated setup.
        Database(cfg).initialize()
        with Database(cfg).connection() as conn:
            names={r["username"] for r in conn.execute(
                "SELECT username FROM server_users WHERE username IN ('pilot-admin','pilot-editor','admin')")}
            if names not in ({"pilot-admin","pilot-editor"},{"admin","pilot-editor"}):
                raise RuntimeError("Unvollständige Demo; keine automatische Neuerstellung.")
        return
    with psycopg.connect(cfg.dsn) as conn:
        exists=conn.execute("SELECT 1 FROM pg_namespace WHERE nspname=%s",(SCHEMA,)).fetchone()
        if exists:
            raise RuntimeError("Demo-Schema bereits vorhanden, Zugangsdatei fehlt. Kein Überschreiben.")
        from psycopg import sql
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(SCHEMA)))
    db=Database(cfg)
    db.initialize()
    pw1,pw2=secrets.token_urlsafe(24),secrets.token_urlsafe(24)
    tenant,company,_=bootstrap(db,"Fiktive Pilotumgebung","Demo-Firma Nord",
                                "pilot-admin","Pilot Administrator",pw1)
    add_user(db,tenant,company,"pilot-editor","Pilot Bearbeiter",pw2,"editor")
    _,second=add_company(db,None,"Demo-Firma Süd",tenant)
    membership(db,tenant,second,"pilot-admin","owner")
    path=access_file
    path.parent.mkdir(parents=True,exist_ok=True)
    # This file contains only random, loopback-only demo credentials; no
    # actual application password or PostgreSQL admin secret is exported.
    with path.open("x",encoding="utf-8") as file:
        file.write("Nur fiktiver lokaler Sortware-Serverpilot\n"
                   "Adresse: http://127.0.0.1:58080\n\n"
                   "Benutzer: pilot-admin\nPasswort: "+pw1+
                   "\n\nBenutzer: pilot-editor\nPasswort: "+pw2+"\n")

def prepare_runtime(cfg, secret_file):
    from server.db import Database
    from psycopg import sql
    db=Database(cfg)
    # This function only receives the explicit admin connection to the
    # dedicated Docker demonstration DB, never the API runtime connection.
    with db.connection() as conn:
        exists=bool(conn.execute("SELECT 1 FROM pg_roles WHERE rolname=%s",
                                 (RUNTIME_ROLE,)).fetchone())
        if exists != secret_file.is_file():
            raise RuntimeError("Demo-Laufzeitrolle/Zugang unvollständig; kein automatischer Reset.")
        if not exists:
            password=secrets.token_hex(32)
            conn.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS PASSWORD {}").format(
                sql.Identifier(RUNTIME_ROLE),sql.Literal(password)))
        else:
            password=None
    db.grant_runtime(RUNTIME_ROLE)
    if password is not None:
        with secret_file.open("x",encoding="ascii") as file:
            file.write(password)

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("setup","serve"))
    args=parser.parse_args(argv)
    cfg=demo_config(runtime=args.action=="serve")
    access_file=Path(os.environ["LOCALAPPDATA"])/NAME/"pilot-zugaenge.txt"
    if args.action=="setup":
        setup(cfg,access_file)
        prepare_runtime(cfg,access_file.with_name("pilot-runtime.secret"))
        print("Fiktive Demo eingerichtet. Zugangsdaten ausschließlich in lokaler Demo-Datei.")
    else:
        if not access_file.is_file():
            raise SystemExit("Demo zunächst mit setup einrichten.")
        from server.db import Database
        from server.app import create_app
        import uvicorn
        Database(cfg).assert_runtime_role()
        uvicorn.run(create_app(cfg),host="127.0.0.1",port=PORT,access_log=False,proxy_headers=False)
if __name__=="__main__":
    main()
