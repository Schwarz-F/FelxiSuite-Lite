"""Transaktions- und Schemaverwaltung ausschließlich auf dem Server."""
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from uuid import UUID
import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from .config import Config
from .full_profile import TABLE_COLUMNS
from .full_mail_profile import COLUMNS as MAIL_COLUMNS

SCOPED_TABLES=("resource_records","resource_scope_cursor","resource_events","resource_commands",
               "order_drafts","order_draft_products","order_draft_cursor","order_draft_events","order_draft_commands",
               "draft_attachment_blobs","draft_attachments","company_profiles","company_profile_commands",
               "administration_settings","administration_commands","payment_terms","payment_terms_commands",
               "customer_contacts","customer_contact_commands","customer_property_config","customer_property_commands",
               "customer_number_reservations","customer_number_history_state")
INVENTORY_TABLES=("inventory_sites","inventory_balances","inventory_reservations","inventory_commands","inventory_journal","inventory_site_details","inventory_site_detail_commands","purchase_drafts","purchase_draft_commands","purchase_internal_confirmations")
INVENTORY_COUNT_TABLES=("inventory_count_receipts","inventory_count_positions")
PURCHASE_RECEIPT_TABLES=("purchase_receipt_initializations","purchase_receipt_events","purchase_receipt_positions")
CONTRACT_DRAFT_TABLES=("contract_draft_versions","contract_draft_commands")
TRAVEL_DRAFT_TABLES=("travel_draft_versions","travel_draft_commands")
TRAVEL_CONTRACT_DRAFT_TABLES=("travel_contract_draft_links",)
TRAVEL_CONTRACT_INVOICE_TABLES=("travel_contract_invoice_draft_versions","travel_contract_invoice_draft_commands")
TRAVEL_PROVIDER_LIST_TABLES=("travel_provider_list_versions",)
INVOICE_REHEARSAL_TABLES=("invoice_issuance_rehearsal_archives",)
INVOICE_SETTLEMENT_REHEARSAL_TABLES=("invoice_settlement_rehearsal_events",)
CASH_LIFECYCLE_REHEARSAL_TABLES=("cash_lifecycle_rehearsal_events",)
CREDITOR_INVOICE_DRAFT_TABLES=("creditor_invoice_draft_versions","creditor_invoice_draft_commands","creditor_invoice_original_proofs")
MAIL_ASSOCIATION_TABLES=("mail_association_versions",)
TRAVEL_CLARIFICATION_TABLES=("travel_clarification_sources","travel_clarification_shares","travel_clarification_status_events")
MAIL_COMPOSE_TABLES=("mail_compose_drafts","mail_compose_commands")
MAIL_COMPOSE_ATTACHMENT_TABLES=("mail_compose_attachments","mail_compose_attachment_ops")
MAIL_COMPOSE_SEND_TABLES=("mail_compose_send_attempts","mail_compose_send_results")
MAIL_INBOX_MOVE_TABLES=("mail_inbox_move_guards","mail_inbox_move_releases","mail_inbox_move_attempts","mail_inbox_move_results")
CASH_CART_DRAFT_TABLES=("cash_cart_draft_versions",)
PERSONAL_MASTER_TABLES=("personal_master","personal_master_commands")
CASH_SHORTCUT_TABLES=("cash_shortcut_profile_versions",)
INVENTORY_CUSTOM_REPORT_TABLES=("inventory_custom_report_versions",)
CASH_FLOAT_TABLES=("cash_float_profile_names","cash_float_profile_versions","cash_float_profile_commands")
CASH_CANDIDATE_TABLES=("cash_candidate_registers","cash_candidate_events")
CASH_CHECKOUT_CANDIDATE_TABLES=("cash_checkout_candidates","cash_checkout_candidate_evidence","cash_sale_preparations")
SETTLEMENT_CANDIDATE_TABLES=("invoice_settlement_candidate_events",)
INVOICE_TABLES=("invoice_drafts","invoice_draft_products","invoice_draft_events","invoice_draft_commands")
INTERNAL_ORDER_TABLES=("confirmed_orders","confirmed_order_attachments","confirmed_order_events","document_number_series","document_number_allocations","followup_drafts","followup_draft_details","followup_edit_commands","confirmation_archive","invoice_archive_candidates","followup_invoice_archive_candidates","confirmation_mail_drafts","server_sender_accounts")
DISPATCH_TABLES=("confirmation_mail_attempts","confirmation_mail_attempt_details","confirmation_mail_attempt_results")
DESIGN_TABLES=("document_design_versions","document_type_design_versions","document_design_commands")
FULL_STORAGE_TABLES=("full_profiles",*("full_"+name for name in TABLE_COLUMNS),"full_assets","full_asset_chunks","full_profile_tenants","full_company_scope_map",*("full_mail_"+name for name in MAIL_COLUMNS))

SCHEMA_FILES=("schema.sql", "resources.sql", "orders.sql", "numbering.sql", "inventory.sql","purchase_receipts.sql","inventory_counts.sql",
              "jobs.sql", "attachments.sql", "confirmed_orders.sql", "followup_drafts.sql", "invoice_drafts.sql", "document_designs.sql", "confirmation_archive.sql", "invoice_archive.sql", "invoice_issuance_rehearsal.sql", "invoice_settlement_rehearsal.sql", "invoice_settlement_candidate.sql", "cash_lifecycle_candidate.sql","cash_lifecycle_rehearsal.sql", "oidc.sql", "company_profiles.sql", "administration.sql", "payment_terms.sql", "cash_float_profiles.sql","cash_shortcut_profiles.sql","inventory_custom_reports.sql", "personal_master.sql", "contract_drafts.sql", "travel_drafts.sql", "travel_provider_lists.sql", "creditor_invoice_drafts.sql", "mail_associations.sql","travel_clarifications.sql", "mail_compose_drafts.sql", "mail_compose_attachments.sql", "mail_compose_dispatch.sql", "mail_compose_attachment_send_guard.sql", "mail_inbox_moves.sql", "cash_cart_drafts.sql", "cash_checkout_candidate.sql", "cash_sale_preparation.sql", "customer_contacts.sql", "customer_properties.sql", "full_profile.sql", "full_mail_profile.sql", "customer_numbers.sql", "rls.sql", "schema_optimizations.sql")


def install_schema(conn):
    """Install the current schema in an explicitly chosen caller transaction.

    The caller must set a trusted search_path first; never accept an HTTP
    value or automatically migrate a live runtime connection.
    """
    directory=Path(__file__).parent
    conn.execute("SELECT pg_advisory_xact_lock(19052245)")
    for name in SCHEMA_FILES:
        raw=(directory/name).read_bytes()
        digest=sha256(raw).hexdigest()
        conn.execute(raw.decode("utf-8"))
        conn.execute("""INSERT INTO server_schema_revisions(component,sha256) VALUES(%s,%s)
                        ON CONFLICT DO NOTHING""",(name,digest))
        conn.execute("""INSERT INTO server_schema_components(component,sha256) VALUES(%s,%s)
                        ON CONFLICT(component) DO UPDATE SET sha256=EXCLUDED.sha256,installed_at=clock_timestamp()
                        WHERE server_schema_components.sha256 IS DISTINCT FROM EXCLUDED.sha256""",(name,digest))


def lock_membership(conn,user_id,*,exclusive=False):
    """User-spezifische transaktionsgebundene Sperre vor autorisierten Session-Locks."""
    name="sortware-membership:"+str(UUID(str(user_id)))
    fun="pg_advisory_xact_lock" if exclusive else "pg_advisory_xact_lock_shared"
    conn.execute("SELECT "+fun+"(hashtextextended(%s,0))",(name,))

def set_scope(conn,tenant_id,company_id):
    """Erst nach aktueller serverseitiger Auth-/Membership-Prüfung in derselben UoW."""
    tenant,company=str(UUID(str(tenant_id))),str(UUID(str(company_id)))
    conn.execute("SELECT set_config('sortware.tenant_id',%s,true), set_config('sortware.company_id',%s,true)",
                 (tenant,company))

def _assert_runtime_role(conn, role, *, archive_grants=False,dispatch_grants=False,invoice_grants=False,cash_grants=False,contract_grants=False,personal_grants=False,travel_grants=False,mail_association_grants=False,compose_draft_grants=False,compose_attachment_grants=False,compose_send_grants=False,cart_draft_grants=False,creditor_draft_grants=False,travel_provider_grants=False,shortcut_grants=False,custom_report_grants=False,invoice_rehearsal_grants=False,invoice_settlement_rehearsal_grants=False,purchase_receipt_grants=False,count_commit_grants=False,cash_lifecycle_rehearsal_grants=False,travel_clarification_grants=False,inbox_move_read_grants=False,inbox_move_write_grants=False):
    r=conn.execute("""SELECT oid,rolsuper,rolbypassrls,rolcreaterole,rolcreatedb,rolreplication
                      FROM pg_roles WHERE rolname=%s""",(role,)).fetchone()
    if not r or any(r[k] for k in ("rolsuper","rolbypassrls","rolcreaterole","rolcreatedb","rolreplication")):
        raise ValueError("Laufzeitrolle fehlt oder hat erhöhte Datenbankrechte.")
    elevated=conn.execute("""SELECT 1 FROM pg_roles WHERE (rolsuper OR rolbypassrls OR rolcreaterole)
                           AND pg_has_role(%s,oid,'MEMBER') LIMIT 1""",(r["oid"],)).fetchone()
    if elevated:
        raise ValueError("Laufzeitrolle erbt eine administrativ privilegierte Rolle.")
    for name in (*SCOPED_TABLES,*INVENTORY_TABLES,*PURCHASE_RECEIPT_TABLES,*INVENTORY_COUNT_TABLES,*INTERNAL_ORDER_TABLES,*INVOICE_TABLES,*CASH_FLOAT_TABLES,*CASH_SHORTCUT_TABLES,*INVENTORY_CUSTOM_REPORT_TABLES,*CASH_CANDIDATE_TABLES,*CASH_CHECKOUT_CANDIDATE_TABLES,*SETTLEMENT_CANDIDATE_TABLES,*CONTRACT_DRAFT_TABLES,*TRAVEL_DRAFT_TABLES,*TRAVEL_CONTRACT_DRAFT_TABLES,*TRAVEL_CONTRACT_INVOICE_TABLES,*TRAVEL_PROVIDER_LIST_TABLES,*INVOICE_REHEARSAL_TABLES,*INVOICE_SETTLEMENT_REHEARSAL_TABLES,*CASH_LIFECYCLE_REHEARSAL_TABLES,*CREDITOR_INVOICE_DRAFT_TABLES,*MAIL_ASSOCIATION_TABLES,*TRAVEL_CLARIFICATION_TABLES,*MAIL_COMPOSE_TABLES,*MAIL_COMPOSE_ATTACHMENT_TABLES,*MAIL_COMPOSE_SEND_TABLES,*MAIL_INBOX_MOVE_TABLES,*CASH_CART_DRAFT_TABLES,*PERSONAL_MASTER_TABLES,*DESIGN_TABLES,*DISPATCH_TABLES):
        info=conn.execute("""SELECT c.relrowsecurity,c.relowner,
                EXISTS(SELECT 1 FROM pg_policy p WHERE p.polrelid=c.oid AND p.polname='sortware_scope') AS policy
                FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                WHERE c.oid=to_regclass(%s) AND n.nspname=current_schema()""",(name,)).fetchone()
        if not info or not info["relrowsecurity"] or not info["policy"]:
            raise ValueError("RLS-Schema unvollständig.")
        if conn.execute("SELECT pg_has_role(%s,%s,'MEMBER') AS owns",(r["oid"],info["relowner"])).fetchone()["owns"]:
            raise ValueError("Laufzeitrolle darf keine geschützte Tabelle besitzen oder Eigentümerrolle erben.")
    if conn.execute("SELECT has_schema_privilege(%s,current_schema(),'CREATE') AS allowed",(role,)).fetchone()["allowed"]:
        raise ValueError("Laufzeitrolle darf im Serverschema keine Objekte anlegen.")
    # Full V11 storage is staged for later domain services. Until then no
    # normal API runtime may own or read/write these private records.
    rows=conn.execute("""SELECT name, has_table_privilege(%s,to_regclass(name),
        'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER') AS allowed
        FROM unnest(%s::text[]) AS names(name)""",(role,list(FULL_STORAGE_TABLES))).fetchall()
    if any(row["allowed"] is not False for row in rows):
        raise ValueError("Vollprofil-Speicherung ist für die Pilot-Laufzeitrolle gesperrt.")
    if (conn.execute("SELECT has_table_privilege(%s,'customer_number_reservations','UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER') AS allowed",(role,)).fetchone()["allowed"]
        or conn.execute("SELECT has_any_column_privilege(%s,'customer_number_reservations','UPDATE,REFERENCES') AS allowed",(role,)).fetchone()["allowed"]
        or conn.execute("SELECT has_table_privilege(%s,'customer_number_history_state','INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER') AS allowed",(role,)).fetchone()["allowed"]
        or conn.execute("SELECT has_any_column_privilege(%s,'customer_number_history_state','INSERT,UPDATE,REFERENCES') AS allowed",(role,)).fetchone()["allowed"]
        or conn.execute("SELECT has_function_privilege(%s,'reserve_profile_customer_numbers(uuid)','EXECUTE') AS allowed",(role,)).fetchone()["allowed"]):
        raise ValueError("Kundennummern-Historie darf nicht durch Laufzeitrolle geändert werden.")
    for table in INVOICE_TABLES:
        denied="TRUNCATE,REFERENCES,TRIGGER,UPDATE"+("" if table=="invoice_draft_products" else ",DELETE") if invoice_grants else "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"
        if conn.execute("SELECT has_table_privilege(%s,%s,%s) AS v",(role,table,denied)).fetchone()["v"]:
            raise ValueError("Unzulässige Rechnungsentwurfs-Laufzeitrechte.")
        if table=="invoice_drafts":
            forbidden=("tenant_id","company_id","id","customer_kind") if invoice_grants else ("tenant_id","company_id","id","customer_kind","customer_id","revision","data","updated_at")
            if any(conn.execute("SELECT has_column_privilege(%s,%s,%s,'UPDATE') AS v",(role,table,col)).fetchone()["v"] for col in forbidden):raise ValueError("Unzulässige Rechnungsentwurfs-Spaltenrechte.")
        elif conn.execute("SELECT has_any_column_privilege(%s,%s,'UPDATE') AS v",(role,table)).fetchone()["v"]:
            raise ValueError("Unzulässige Rechnungsentwurfs-Spaltenrechte.")
    for table in ("invoice_archive_candidates","followup_invoice_archive_candidates",*CASH_CANDIDATE_TABLES,*CASH_CHECKOUT_CANDIDATE_TABLES,*SETTLEMENT_CANDIDATE_TABLES):
        if (conn.execute("SELECT has_table_privilege(%s,%s,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER') AS allowed",(role,table)).fetchone()["allowed"]
            or conn.execute("SELECT has_any_column_privilege(%s,%s,'SELECT,INSERT,UPDATE,REFERENCES') AS allowed",(role,table)).fetchone()["allowed"]):
            raise ValueError("Closed invoice or cash preparation has no runtime grants.")
    for table in INVENTORY_CUSTOM_REPORT_TABLES:
        denied="UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER" if custom_report_grants else "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"
        columns="UPDATE,REFERENCES" if custom_report_grants else "SELECT,INSERT,UPDATE,REFERENCES"
        if (conn.execute("SELECT has_table_privilege(%s,%s,%s) AS v",(role,table,denied)).fetchone()["v"] or conn.execute("SELECT has_any_column_privilege(%s,%s,%s) AS v",(role,table,columns)).fetchone()["v"]):raise ValueError("Invalid inventory custom report runtime grants")
    for table in CASH_SHORTCUT_TABLES:
        denied="UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER" if shortcut_grants else "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"
        columns="UPDATE,REFERENCES" if shortcut_grants else "SELECT,INSERT,UPDATE,REFERENCES"
        if (conn.execute("SELECT has_table_privilege(%s,%s,%s) AS v",(role,table,denied)).fetchone()["v"] or conn.execute("SELECT has_any_column_privilege(%s,%s,%s) AS v",(role,table,columns)).fetchone()["v"]):raise ValueError("Invalid cash shortcut runtime grants")
    for table in CASH_FLOAT_TABLES:
        denied="UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER" if cash_grants else "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"
        columns="UPDATE,REFERENCES" if cash_grants else "SELECT,INSERT,UPDATE,REFERENCES"
        if (conn.execute("SELECT has_table_privilege(%s,%s,%s) AS v",(role,table,denied)).fetchone()["v"] or
            conn.execute("SELECT has_any_column_privilege(%s,%s,%s) AS v",(role,table,columns)).fetchone()["v"]):
            raise ValueError("Invalid cash float profile runtime grants")
    for table in PERSONAL_MASTER_TABLES:
        denied="UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER" if personal_grants else "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"
        if conn.execute("SELECT has_table_privilege(%s,%s,%s) AS allowed",(role,table,denied)).fetchone()["allowed"]:
            raise ValueError("Invalid employee master runtime grants")
        if not personal_grants or table=="personal_master_commands":
            columns="UPDATE,REFERENCES" if personal_grants else "SELECT,INSERT,UPDATE,REFERENCES"
            if conn.execute("SELECT has_any_column_privilege(%s,%s,%s) AS allowed",(role,table,columns)).fetchone()["allowed"]:raise ValueError("Invalid employee master column grants")
        elif any(conn.execute("SELECT has_column_privilege(%s,%s,%s,'UPDATE') AS allowed",(role,table,col)).fetchone()["allowed"] for col in ("tenant_id","company_id","id","persnr")):
            raise ValueError("Employee identity is immutable")
    for table in CONTRACT_DRAFT_TABLES:
        denied="UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER" if contract_grants else "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"
        columns="UPDATE,REFERENCES" if contract_grants else "SELECT,INSERT,UPDATE,REFERENCES"
        if (conn.execute("SELECT has_table_privilege(%s,%s,%s) AS v",(role,table,denied)).fetchone()["v"] or
            conn.execute("SELECT has_any_column_privilege(%s,%s,%s) AS v",(role,table,columns)).fetchone()["v"]):
            raise ValueError("Invalid contract draft runtime grants")
    for table in TRAVEL_DRAFT_TABLES:
        denied="UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER" if travel_grants else "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"
        columns="UPDATE,REFERENCES" if travel_grants else "SELECT,INSERT,UPDATE,REFERENCES"
        if (conn.execute("SELECT has_table_privilege(%s,%s,%s) AS v",(role,table,denied)).fetchone()["v"] or
            conn.execute("SELECT has_any_column_privilege(%s,%s,%s) AS v",(role,table,columns)).fetchone()["v"]):
            raise ValueError("Invalid travel draft runtime grants")
    for table in TRAVEL_CONTRACT_DRAFT_TABLES:
        enabled=travel_grants and contract_grants
        denied="UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER" if enabled else "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"
        columns="UPDATE,REFERENCES" if enabled else "SELECT,INSERT,UPDATE,REFERENCES"
        if (conn.execute("SELECT has_table_privilege(%s,%s,%s) AS v",(role,table,denied)).fetchone()["v"] or
            conn.execute("SELECT has_any_column_privilege(%s,%s,%s) AS v",(role,table,columns)).fetchone()["v"]):
            raise ValueError("Invalid linked travel contract runtime grants")
    for table in TRAVEL_CONTRACT_INVOICE_TABLES:
        enabled=travel_grants and contract_grants and invoice_grants
        denied="UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER" if enabled else "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"
        columns="UPDATE,REFERENCES" if enabled else "SELECT,INSERT,UPDATE,REFERENCES"
        if (conn.execute("SELECT has_table_privilege(%s,%s,%s) AS v",(role,table,denied)).fetchone()["v"] or
            conn.execute("SELECT has_any_column_privilege(%s,%s,%s) AS v",(role,table,columns)).fetchone()["v"]):
            raise ValueError("Invalid linked travel contract invoice runtime grants")
    for table in INVENTORY_COUNT_TABLES:
        denied="UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER" if count_commit_grants else "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"
        columns="UPDATE,REFERENCES" if count_commit_grants else "SELECT,INSERT,UPDATE,REFERENCES"
        if (conn.execute("SELECT has_table_privilege(%s,%s,%s) AS v",(role,table,denied)).fetchone()["v"] or conn.execute("SELECT has_any_column_privilege(%s,%s,%s) AS v",(role,table,columns)).fetchone()["v"]):raise ValueError("Invalid count receipt runtime grants")
    for table in PURCHASE_RECEIPT_TABLES:
        denied="UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER" if purchase_receipt_grants else "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"
        columns="UPDATE,REFERENCES" if purchase_receipt_grants else "SELECT,INSERT,UPDATE,REFERENCES"
        if (conn.execute("SELECT has_table_privilege(%s,%s,%s) AS v",(role,table,denied)).fetchone()["v"] or conn.execute("SELECT has_any_column_privilege(%s,%s,%s) AS v",(role,table,columns)).fetchone()["v"]):raise ValueError("Invalid purchase receipt ledger runtime grants")
    for table in CREDITOR_INVOICE_DRAFT_TABLES:
        denied="UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER" if creditor_draft_grants else "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"
        columns="UPDATE,REFERENCES" if creditor_draft_grants else "SELECT,INSERT,UPDATE,REFERENCES"
        if (conn.execute("SELECT has_table_privilege(%s,%s,%s) AS v",(role,table,denied)).fetchone()["v"] or
            conn.execute("SELECT has_any_column_privilege(%s,%s,%s) AS v",(role,table,columns)).fetchone()["v"]):
            raise ValueError("Invalid creditor invoice draft runtime grants")
    for table in TRAVEL_CLARIFICATION_TABLES:
        denied="UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER" if travel_clarification_grants else "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"
        columns="UPDATE,REFERENCES" if travel_clarification_grants else "SELECT,INSERT,UPDATE,REFERENCES"
        if conn.execute("SELECT has_table_privilege(%s,%s,%s) AS v",(role,table,denied)).fetchone()["v"] or conn.execute("SELECT has_any_column_privilege(%s,%s,%s) AS v",(role,table,columns)).fetchone()["v"]:raise ValueError("Invalid travel clarification runtime grants")
    for table in MAIL_ASSOCIATION_TABLES:
        denied="UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER" if mail_association_grants else "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"
        columns="UPDATE,REFERENCES" if mail_association_grants else "SELECT,INSERT,UPDATE,REFERENCES"
        if (conn.execute("SELECT has_table_privilege(%s,%s,%s) AS v",(role,table,denied)).fetchone()["v"] or
            conn.execute("SELECT has_any_column_privilege(%s,%s,%s) AS v",(role,table,columns)).fetchone()["v"]):
            raise ValueError("Invalid mail association runtime grants")
    for table in MAIL_COMPOSE_TABLES:
        denied=("UPDATE,TRUNCATE,REFERENCES,TRIGGER"+("" if table=="mail_compose_drafts" else ",DELETE")) if compose_draft_grants else "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"
        if conn.execute("SELECT has_table_privilege(%s,%s,%s) AS v",(role,table,denied)).fetchone()["v"]:raise ValueError("Invalid private compose draft privileges")
        if not compose_draft_grants or table=="mail_compose_commands":
            columns="UPDATE,REFERENCES" if compose_draft_grants else "SELECT,INSERT,UPDATE,REFERENCES"
            if conn.execute("SELECT has_any_column_privilege(%s,%s,%s) AS v",(role,table,columns)).fetchone()["v"]:raise ValueError("Invalid private compose draft column grants")
        elif any(conn.execute("SELECT has_column_privilege(%s,%s,%s,'UPDATE') AS v",(role,table,col)).fetchone()["v"] for col in ("tenant_id","company_id","actor_id","id","sender_id","sender_revision")) or conn.execute("SELECT has_any_column_privilege(%s,%s,'REFERENCES') AS v",(role,table)).fetchone()["v"]:raise ValueError("Private compose draft identity is immutable")
    for table in MAIL_COMPOSE_ATTACHMENT_TABLES:
        guard_only=compose_draft_grants and not compose_attachment_grants and table=="mail_compose_attachments"
        denied="UPDATE,TRUNCATE,REFERENCES,TRIGGER"+("" if compose_attachment_grants else ",INSERT,SELECT")+("" if compose_attachment_grants and table=="mail_compose_attachments" else ",DELETE")
        columns="UPDATE,REFERENCES"+("" if compose_attachment_grants else ",INSERT")+("" if compose_attachment_grants or guard_only else ",SELECT")
        if conn.execute("SELECT has_table_privilege(%s,%s,%s) AS v",(role,table,denied)).fetchone()["v"] or conn.execute("SELECT has_any_column_privilege(%s,%s,%s) AS v",(role,table,columns)).fetchone()["v"]:raise ValueError("Invalid private compose attachment runtime grants")
        if guard_only and any(conn.execute("SELECT has_column_privilege(%s,%s,%s,'SELECT') AS v",(role,table,col)).fetchone()["v"] for col in ("id","filename","size","sha256","content","attached_at")):
            raise ValueError("Disabled private attachment contents must not be readable")
    for table in MAIL_COMPOSE_SEND_TABLES:
        denied="UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"+("" if compose_send_grants else ",INSERT")+("" if compose_draft_grants else ",SELECT")
        columns="UPDATE,REFERENCES"+("" if compose_send_grants else ",INSERT")+("" if compose_draft_grants else ",SELECT")
        if conn.execute("SELECT has_table_privilege(%s,%s,%s) AS v",(role,table,denied)).fetchone()["v"] or conn.execute("SELECT has_any_column_privilege(%s,%s,%s) AS v",(role,table,columns)).fetchone()["v"]:raise ValueError("Invalid private compose send runtime grants")
    for table in MAIL_INBOX_MOVE_TABLES:
        read=inbox_move_write_grants or inbox_move_read_grants and table in ("mail_inbox_move_attempts","mail_inbox_move_results")
        denied="UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"+("" if inbox_move_write_grants else ",INSERT")+("" if read else ",SELECT")
        columns="UPDATE,REFERENCES"+("" if inbox_move_write_grants else ",INSERT")+("" if read else ",SELECT")
        if conn.execute("SELECT has_table_privilege(%s,%s,%s) AS v",(role,table,denied)).fetchone()["v"] or conn.execute("SELECT has_any_column_privilege(%s,%s,%s) AS v",(role,table,columns)).fetchone()["v"]:raise ValueError("Invalid private inbox move runtime grants")
    for table in CASH_CART_DRAFT_TABLES:
        denied="UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER" if cart_draft_grants else "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"
        columns="UPDATE,REFERENCES" if cart_draft_grants else "SELECT,INSERT,UPDATE,REFERENCES"
        if (conn.execute("SELECT has_table_privilege(%s,%s,%s) AS v",(role,table,denied)).fetchone()["v"] or
            conn.execute("SELECT has_any_column_privilege(%s,%s,%s) AS v",(role,table,columns)).fetchone()["v"]):
            raise ValueError("Invalid private cash cart draft runtime grants")
    for table in TRAVEL_PROVIDER_LIST_TABLES:
        denied="UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER" if travel_provider_grants else "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"
        columns="UPDATE,REFERENCES" if travel_provider_grants else "SELECT,INSERT,UPDATE,REFERENCES"
        if (conn.execute("SELECT has_table_privilege(%s,%s,%s) AS v",(role,table,denied)).fetchone()["v"] or
            conn.execute("SELECT has_any_column_privilege(%s,%s,%s) AS v",(role,table,columns)).fetchone()["v"]):
            raise ValueError("Invalid travel provider list runtime grants")
    for table in CASH_LIFECYCLE_REHEARSAL_TABLES:
        denied="UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER" if cash_lifecycle_rehearsal_grants else "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"
        columns="UPDATE,REFERENCES" if cash_lifecycle_rehearsal_grants else "SELECT,INSERT,UPDATE,REFERENCES"
        if conn.execute("SELECT has_table_privilege(%s,%s,%s) AS v",(role,table,denied)).fetchone()["v"] or conn.execute("SELECT has_any_column_privilege(%s,%s,%s) AS v",(role,table,columns)).fetchone()["v"]:raise ValueError("Invalid cash rehearsal runtime grants")
    for table in INVOICE_REHEARSAL_TABLES:
        denied="UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER" if invoice_rehearsal_grants else "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"
        columns="UPDATE,REFERENCES" if invoice_rehearsal_grants else "SELECT,INSERT,UPDATE,REFERENCES"
        if conn.execute("SELECT has_table_privilege(%s,%s,%s) AS v",(role,table,denied)).fetchone()["v"] or conn.execute("SELECT has_any_column_privilege(%s,%s,%s) AS v",(role,table,columns)).fetchone()["v"]:raise ValueError("Invalid invoice rehearsal runtime grants")
    for table in INVOICE_SETTLEMENT_REHEARSAL_TABLES:
        denied="UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER" if invoice_settlement_rehearsal_grants else "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"
        columns="UPDATE,REFERENCES" if invoice_settlement_rehearsal_grants else "SELECT,INSERT,UPDATE,REFERENCES"
        if conn.execute("SELECT has_table_privilege(%s,%s,%s) AS v",(role,table,denied)).fetchone()["v"] or conn.execute("SELECT has_any_column_privilege(%s,%s,%s) AS v",(role,table,columns)).fetchone()["v"]:raise ValueError("Invalid settlement rehearsal runtime grants")
    # Opt-in archive grants may be SELECT/INSERT only, never a mutable or
    # owner-equivalent grant, including inherited rights. Disabled startup must
    # reject even SELECT/INSERT until the administrator revokes them.
    privilege="UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER" if archive_grants else "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"
    column_privilege="UPDATE,REFERENCES" if archive_grants else "SELECT,INSERT,UPDATE,REFERENCES"
    if (conn.execute("SELECT has_table_privilege(%s,'confirmation_archive',%s) AS allowed",(role,privilege)).fetchone()["allowed"] is not False
        or conn.execute("SELECT has_any_column_privilege(%s,'confirmation_archive',%s) AS allowed",(role,column_privilege)).fetchone()["allowed"] is not False):
        raise ValueError("Archiv-Laufzeitrechte sind unzulässig.")
    if (conn.execute("SELECT has_table_privilege(%s,'server_sender_accounts',%s) AS allowed",(role,privilege)).fetchone()["allowed"]
        or conn.execute("SELECT has_any_column_privilege(%s,'server_sender_accounts',%s) AS allowed",(role,column_privilege)).fetchone()["allowed"]):
        raise ValueError("Absenderkonto-Laufzeitrechte sind unzulässig.")
    dispatch_privilege="UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER" if dispatch_grants else "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"
    dispatch_column="UPDATE,REFERENCES" if dispatch_grants else "SELECT,INSERT,UPDATE,REFERENCES"
    for table in DISPATCH_TABLES:
        if (conn.execute("SELECT has_table_privilege(%s,%s,%s) AS allowed",(role,table,dispatch_privilege)).fetchone()["allowed"]
            or conn.execute("SELECT has_any_column_privilege(%s,%s,%s) AS allowed",(role,table,dispatch_column)).fetchone()["allowed"]):
            raise ValueError("Versandjournal-Laufzeitrechte sind unzulässig.")
    mail_table="confirmation_mail_drafts"
    denied="UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER" if archive_grants else "SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER"
    if conn.execute("SELECT has_table_privilege(%s,%s,%s) AS allowed",(role,mail_table,denied)).fetchone()["allowed"]:
        raise ValueError("Mailentwurf-Laufzeitrechte sind unzulässig.")
    denied_columns="UPDATE,REFERENCES" if archive_grants else "SELECT,INSERT,UPDATE,REFERENCES"
    protected=("tenant_id","company_id","archive_id","actor_id") if archive_grants else ("tenant_id","company_id","archive_id","actor_id","revision","recipient","subject","body","updated_at","sender_id","sender_revision")
    if any(conn.execute("SELECT has_column_privilege(%s,%s,%s,%s) AS allowed",(role,mail_table,col,denied_columns)).fetchone()["allowed"] for col in protected):
        raise ValueError("Geschützte Mailentwurf-Spaltenrechte sind unzulässig.")

class Database:
    def __init__(self, config: Config):
        self.config = config
        directory=Path(__file__).parent
        self._expected_components={name:sha256((directory/name).read_bytes()).hexdigest()
                                   for name in SCHEMA_FILES}

    @contextmanager
    def connection(self):
        # Kein globaler Nutzer-/Mandantenkontext und kein persistent geteilter Cursor.
        with psycopg.connect(self.config.dsn, row_factory=dict_row, connect_timeout=5) as conn:
            conn.execute("SET LOCAL statement_timeout = '15s'")
            conn.execute("SET LOCAL lock_timeout = '5s'")
            yield conn

    def initialize(self):
        # Nur expliziter administrativer Aufruf; niemals bei HTTP-Start migrieren.
        with self.connection() as conn:
            install_schema(conn)

    def health(self):
        with self.connection() as conn:
            required=("server_schema","server_schema_components","server_schema_revisions",
                      "tenants","companies","server_users","memberships","auth_sessions",
                      "used_refresh_tokens","auth_attempts","server_jobs","federated_identities","document_number_series","document_number_allocations",
                      "inventory_sites","inventory_balances","inventory_reservations","inventory_commands","inventory_journal","inventory_site_details","inventory_site_detail_commands","purchase_drafts","purchase_draft_commands","purchase_internal_confirmations",*PURCHASE_RECEIPT_TABLES,*INVENTORY_COUNT_TABLES,
                      "confirmed_orders","confirmed_order_attachments","confirmed_order_events","followup_drafts","followup_draft_details","followup_edit_commands","confirmation_archive","invoice_archive_candidates","followup_invoice_archive_candidates","confirmation_mail_drafts","server_sender_accounts",*DESIGN_TABLES,*DISPATCH_TABLES,*SCOPED_TABLES,*INVOICE_TABLES,*CASH_FLOAT_TABLES,*CASH_SHORTCUT_TABLES,*INVENTORY_CUSTOM_REPORT_TABLES,*CASH_CANDIDATE_TABLES,*CASH_CHECKOUT_CANDIDATE_TABLES,*SETTLEMENT_CANDIDATE_TABLES,*CONTRACT_DRAFT_TABLES,*TRAVEL_DRAFT_TABLES,*TRAVEL_CONTRACT_DRAFT_TABLES,*TRAVEL_CONTRACT_INVOICE_TABLES,*TRAVEL_PROVIDER_LIST_TABLES,*INVOICE_REHEARSAL_TABLES,*INVOICE_SETTLEMENT_REHEARSAL_TABLES,*CASH_LIFECYCLE_REHEARSAL_TABLES,*CREDITOR_INVOICE_DRAFT_TABLES,*MAIL_ASSOCIATION_TABLES,*TRAVEL_CLARIFICATION_TABLES,*MAIL_COMPOSE_TABLES,*MAIL_COMPOSE_ATTACHMENT_TABLES,*MAIL_COMPOSE_SEND_TABLES,*MAIL_INBOX_MOVE_TABLES,*CASH_CART_DRAFT_TABLES,*PERSONAL_MASTER_TABLES,*FULL_STORAGE_TABLES)
            # One batched catalog round-trip instead of one query per table.
            if not conn.execute("""SELECT COALESCE(bool_and(to_regclass(name) IS NOT NULL),false) AS present
                                    FROM unnest(%s::text[]) AS names(name)""",(list(required),)).fetchone()["present"]:
                return False
            row=conn.execute("SELECT version FROM server_schema WHERE singleton = true").fetchone()
            components={r["component"]:str(r["sha256"]).strip()
                        for r in conn.execute("SELECT component,sha256 FROM server_schema_components").fetchall()}
            return bool(row and row["version"] == 1 and components==self._expected_components)

    def assert_runtime_role(self):
        with self.connection() as conn:
            role=conn.execute("SELECT current_user AS role").fetchone()["role"]
            _assert_runtime_role(conn,role,archive_grants=self.config.confirmation_archive_pilot,dispatch_grants=self.config.confirmation_mail_send_pilot,invoice_grants=self.config.followup_draft_pilot,cash_grants=self.config.cash_float_profiles_pilot,shortcut_grants=self.config.cash_shortcut_profiles_pilot,custom_report_grants=self.config.inventory_custom_reports_pilot,contract_grants=self.config.contract_drafts_pilot,personal_grants=self.config.personal_master_pilot,travel_grants=self.config.travel_drafts_pilot,travel_provider_grants=self.config.travel_provider_lists_pilot,mail_association_grants=self.config.mail_associations_pilot,compose_draft_grants=self.config.mail_compose_drafts_pilot,compose_attachment_grants=self.config.mail_compose_attachments_pilot,compose_send_grants=self.config.mail_compose_send_pilot,cart_draft_grants=self.config.cash_cart_draft_pilot,creditor_draft_grants=self.config.creditor_invoice_drafts_pilot,invoice_rehearsal_grants=self.config.invoice_issuance_rehearsal_pilot,invoice_settlement_rehearsal_grants=self.config.invoice_settlement_rehearsal_pilot,purchase_receipt_grants=self.config.purchase_linked_receipt_pilot,count_commit_grants=self.config.inventory_count_commit_pilot,cash_lifecycle_rehearsal_grants=self.config.cash_lifecycle_rehearsal_pilot,travel_clarification_grants=self.config.travel_clarification_pilot,inbox_move_read_grants=self.config.central_inbox_pilot,inbox_move_write_grants=self.config.central_inbox_move_pilot)

    def grant_runtime(self, role):
        """Expliziter Admin-Schritt; bestehende Rolle prüfen, kein Passwort/CREATE ROLE."""
        permissions = {
            "server_schema":"SELECT","server_schema_components":"SELECT", "tenants":"SELECT","companies":"SELECT","server_users":"SELECT",
            "memberships":"SELECT","auth_sessions":"SELECT,INSERT,UPDATE","used_refresh_tokens":"SELECT,INSERT",
            "auth_attempts":"SELECT,INSERT,UPDATE,DELETE","resource_records":"SELECT,INSERT,UPDATE",
            "resource_scope_cursor":"SELECT,INSERT,UPDATE","resource_events":"SELECT,INSERT",
            "resource_commands":"SELECT,INSERT","order_drafts":"SELECT,INSERT,UPDATE",
            "order_draft_products":"SELECT,INSERT,DELETE","order_draft_cursor":"SELECT,INSERT,UPDATE",
            "order_draft_events":"SELECT,INSERT","order_draft_commands":"SELECT,INSERT",
            "draft_attachment_blobs":"SELECT,INSERT","draft_attachments":"SELECT,INSERT",
            "company_profiles":"SELECT,INSERT,UPDATE(revision,data,updated_at)","company_profile_commands":"SELECT,INSERT",
            "administration_settings":"SELECT,INSERT,UPDATE(revision,data,updated_at)","administration_commands":"SELECT,INSERT",
            "payment_terms":"SELECT,INSERT,UPDATE(revision,data,updated_at)","payment_terms_commands":"SELECT,INSERT",
            "customer_contacts":"SELECT,INSERT,UPDATE(revision,data,deleted,updated_at)","customer_contact_commands":"SELECT,INSERT",
            "customer_property_config":"SELECT,INSERT,UPDATE(revision,data)","customer_property_commands":"SELECT,INSERT",
            "customer_number_reservations":"SELECT,INSERT",
            "customer_number_history_state":"SELECT",
        }
        inventory_permissions={
            "inventory_sites":"SELECT,INSERT,UPDATE(active)",
            "inventory_balances":"SELECT,INSERT,UPDATE(on_hand,reserved)",
            "inventory_reservations":"SELECT,INSERT,UPDATE(remaining)",
            "inventory_commands":"SELECT,INSERT",
            "inventory_journal":"SELECT,INSERT",
            "inventory_site_details":"SELECT,INSERT,UPDATE(revision,data)",
            "inventory_site_detail_commands":"SELECT,INSERT",
            "purchase_drafts":"SELECT,INSERT,UPDATE(revision,data,updated_at)",
            "purchase_draft_commands":"SELECT,INSERT",
            "purchase_internal_confirmations":"SELECT,INSERT",
        }
        order_permissions={
            "confirmed_orders":"SELECT,INSERT",
            "confirmed_order_attachments":"SELECT,INSERT",
            "confirmed_order_events":"SELECT,INSERT",
            "document_number_series":"SELECT,INSERT,UPDATE(last_value)",
            "document_number_allocations":"SELECT,INSERT",
        }
        with self.connection() as conn:
            _assert_runtime_role(conn,role,archive_grants=True,dispatch_grants=True,invoice_grants=True,cash_grants=True,shortcut_grants=True,custom_report_grants=True,contract_grants=True,personal_grants=True,travel_grants=True,travel_provider_grants=True,mail_association_grants=True,compose_draft_grants=True,compose_attachment_grants=True,compose_send_grants=True,cart_draft_grants=True,creditor_draft_grants=True,invoice_rehearsal_grants=True,invoice_settlement_rehearsal_grants=True,purchase_receipt_grants=True,count_commit_grants=True,cash_lifecycle_rehearsal_grants=True,travel_clarification_grants=True,inbox_move_read_grants=True,inbox_move_write_grants=True)
            schema=conn.execute("SELECT current_schema() AS name").fetchone()["name"]
            conn.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(sql.Identifier(schema),sql.Identifier(role)))
            # Explicit opt-in; disabled configuration removes previous
            # direct table/column grants without exposing any generic writer.
            for table in inventory_permissions:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(
                    sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
            for table,columns in (("inventory_sites","active"),("inventory_balances","on_hand,reserved"),
                                  ("inventory_reservations","remaining"),("inventory_site_details","revision,data"),("purchase_drafts","revision,data,updated_at")):
                conn.execute(sql.SQL("REVOKE UPDATE ("+columns+") ON TABLE {}.{} FROM {}").format(
                    sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
            if self.config.inventory_pilot:
                permissions.update(inventory_permissions)
            for table in INVENTORY_COUNT_TABLES:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                columns=conn.execute("SELECT column_name FROM information_schema.columns WHERE table_schema=%s AND table_name=%s",(schema,table)).fetchall()
                for column in columns:
                    conn.execute(sql.SQL("REVOKE SELECT ({}),INSERT ({}),UPDATE ({}),REFERENCES ({}) ON TABLE {}.{} FROM {}").format(*(sql.Identifier(column["column_name"]) for _ in range(4)),sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                if self.config.inventory_count_commit_pilot:permissions[table]="SELECT,INSERT"
            for table in PURCHASE_RECEIPT_TABLES:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                if self.config.purchase_linked_receipt_pilot:permissions[table]="SELECT,INSERT"
            # Internal order pilot remains opt-in, also when a role previously
            # had the feature. Immutable snapshot/allocation tables are append-only.
            for table in order_permissions:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(
                    sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
            conn.execute(sql.SQL("REVOKE UPDATE (last_value) ON TABLE {}.{} FROM {}").format(
                sql.Identifier(schema),sql.Identifier("document_number_series"),sql.Identifier(role)))
            if self.config.internal_order_pilot:
                permissions.update(order_permissions)
            for table in ("followup_drafts","followup_draft_details","followup_edit_commands"):
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(
                    sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
            conn.execute(sql.SQL("REVOKE UPDATE (revision,details,actor_id,updated_at) ON TABLE {}.{} FROM {}").format(
                sql.Identifier(schema),sql.Identifier("followup_draft_details"),sql.Identifier(role)))
            if self.config.followup_draft_pilot:
                permissions.update({"followup_drafts":"SELECT,INSERT",
                    "followup_draft_details":"SELECT,INSERT,UPDATE(revision,details,actor_id,updated_at)",
                    "followup_edit_commands":"SELECT,INSERT"})
            for table in INVOICE_TABLES:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
            conn.execute(sql.SQL("REVOKE UPDATE (customer_id,revision,data,updated_at) ON TABLE {}.invoice_drafts FROM {}").format(sql.Identifier(schema),sql.Identifier(role)))
            if self.config.followup_draft_pilot:
                permissions.update({"invoice_drafts":"SELECT,INSERT,UPDATE(customer_id,revision,data,updated_at)","invoice_draft_products":"SELECT,INSERT,DELETE","invoice_draft_events":"SELECT,INSERT","invoice_draft_commands":"SELECT,INSERT"})
            for table in PERSONAL_MASTER_TABLES:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
            conn.execute(sql.SQL("REVOKE UPDATE (revision,data) ON TABLE {}.personal_master FROM {}").format(sql.Identifier(schema),sql.Identifier(role)))
            if self.config.personal_master_pilot:permissions.update({"personal_master":"SELECT,INSERT,UPDATE(revision,data)","personal_master_commands":"SELECT,INSERT"})
            for table in CONTRACT_DRAFT_TABLES:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                if self.config.contract_drafts_pilot:permissions[table]="SELECT,INSERT"
            for table in CASH_CART_DRAFT_TABLES:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                if self.config.cash_cart_draft_pilot:permissions[table]="SELECT,INSERT"
            for table in MAIL_COMPOSE_ATTACHMENT_TABLES:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                cols=("tenant_id","company_id","actor_id","draft_id","id","filename","size","sha256","content","attached_at") if table=="mail_compose_attachments" else ("tenant_id","company_id","actor_id","operation_id","draft_id","attachment_id","action")
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ({}) ON TABLE {}.{} FROM {}").format(sql.SQL(",").join(sql.Identifier(c) for c in cols),sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                # Only identity columns are readable for the legacy delete /
                # text-only send fence when attachment operations are disabled.
                if self.config.mail_compose_attachments_pilot:
                    permissions[table]="SELECT,INSERT,DELETE" if table=="mail_compose_attachments" else "SELECT,INSERT"
                elif self.config.mail_compose_drafts_pilot and table=="mail_compose_attachments":
                    permissions[table]="SELECT(tenant_id,company_id,actor_id,draft_id)"
            for table in MAIL_COMPOSE_SEND_TABLES:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                # Actor-private hash-only SELECT is needed for the durable
                # unresolved-send fence even while new sends are disabled.
                if self.config.mail_compose_drafts_pilot:permissions[table]="SELECT,INSERT" if self.config.mail_compose_send_pilot else "SELECT"
            for table in MAIL_INBOX_MOVE_TABLES:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                for column in conn.execute("SELECT column_name FROM information_schema.columns WHERE table_schema=%s AND table_name=%s",(schema,table)).fetchall():
                    conn.execute(sql.SQL("REVOKE SELECT ({}),INSERT ({}),UPDATE ({}),REFERENCES ({}) ON TABLE {}.{} FROM {}").format(*(sql.Identifier(column["column_name"]) for _ in range(4)),sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                if self.config.central_inbox_move_pilot:permissions[table]="SELECT,INSERT"
                elif self.config.central_inbox_pilot and table in ("mail_inbox_move_attempts","mail_inbox_move_results"):permissions[table]="SELECT"
            for table in MAIL_COMPOSE_TABLES:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                if table=="mail_compose_drafts":conn.execute(sql.SQL("REVOKE UPDATE (revision,data,updated_at) ON TABLE {}.{} FROM {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                if self.config.mail_compose_drafts_pilot:permissions[table]="SELECT,INSERT,DELETE,UPDATE(revision,data,updated_at)" if table=="mail_compose_drafts" else "SELECT,INSERT"
            for table in TRAVEL_CLARIFICATION_TABLES:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                for column in conn.execute("SELECT column_name FROM information_schema.columns WHERE table_schema=%s AND table_name=%s",(schema,table)).fetchall():
                    conn.execute(sql.SQL("REVOKE SELECT ({}),INSERT ({}),UPDATE ({}),REFERENCES ({}) ON TABLE {}.{} FROM {}").format(*(sql.Identifier(column["column_name"]) for _ in range(4)),sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                if self.config.travel_clarification_pilot:permissions[table]="SELECT,INSERT"
            for table in MAIL_ASSOCIATION_TABLES:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                if self.config.mail_associations_pilot:permissions[table]="SELECT,INSERT"
            for table in CASH_LIFECYCLE_REHEARSAL_TABLES:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                for column in conn.execute("SELECT column_name FROM information_schema.columns WHERE table_schema=%s AND table_name=%s",(schema,table)).fetchall():
                    conn.execute(sql.SQL("REVOKE SELECT ({}),INSERT ({}),UPDATE ({}),REFERENCES ({}) ON TABLE {}.{} FROM {}").format(*(sql.Identifier(column["column_name"]) for _ in range(4)),sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                if self.config.cash_lifecycle_rehearsal_pilot:permissions[table]="SELECT,INSERT"
            for table in INVOICE_SETTLEMENT_REHEARSAL_TABLES:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                for column in conn.execute("SELECT column_name FROM information_schema.columns WHERE table_schema=%s AND table_name=%s",(schema,table)).fetchall():
                    conn.execute(sql.SQL("REVOKE SELECT ({}),INSERT ({}),UPDATE ({}),REFERENCES ({}) ON TABLE {}.{} FROM {}").format(*(sql.Identifier(column["column_name"]) for _ in range(4)),sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                if self.config.invoice_settlement_rehearsal_pilot:permissions[table]="SELECT,INSERT"
            for table in INVOICE_REHEARSAL_TABLES:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                if self.config.invoice_issuance_rehearsal_pilot:permissions[table]="SELECT,INSERT"
            for table in TRAVEL_PROVIDER_LIST_TABLES:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                if self.config.travel_provider_lists_pilot:permissions[table]="SELECT,INSERT"
            for table in TRAVEL_DRAFT_TABLES:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                if self.config.travel_drafts_pilot:permissions[table]="SELECT,INSERT"
            for table in TRAVEL_CONTRACT_DRAFT_TABLES:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                if self.config.travel_drafts_pilot and self.config.contract_drafts_pilot:permissions[table]="SELECT,INSERT"
            for table in TRAVEL_CONTRACT_INVOICE_TABLES:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                if self.config.travel_drafts_pilot and self.config.contract_drafts_pilot and self.config.followup_draft_pilot:permissions[table]="SELECT,INSERT"
            for table in CREDITOR_INVOICE_DRAFT_TABLES:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                if self.config.creditor_invoice_drafts_pilot:permissions[table]="SELECT,INSERT"
            for table in INVENTORY_CUSTOM_REPORT_TABLES:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                if self.config.inventory_custom_reports_pilot:permissions[table]="SELECT,INSERT"
            for table in CASH_SHORTCUT_TABLES:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                if self.config.cash_shortcut_profiles_pilot:permissions[table]="SELECT,INSERT"
            for table in CASH_FLOAT_TABLES:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                if self.config.cash_float_profiles_pilot:permissions[table]="SELECT,INSERT"
            for table in DESIGN_TABLES:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(
                    sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                if self.config.document_design_pilot:permissions[table]="SELECT,INSERT"
            # Independent explicit opt-in; archive is append-only.
            conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.confirmation_archive FROM {}").format(sql.Identifier(schema),sql.Identifier(role)))
            conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.confirmation_mail_drafts FROM {}").format(sql.Identifier(schema),sql.Identifier(role)))
            conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.server_sender_accounts FROM {}").format(sql.Identifier(schema),sql.Identifier(role)))
            conn.execute(sql.SQL("REVOKE UPDATE (revision,recipient,subject,body,updated_at,sender_id,sender_revision) ON TABLE {}.confirmation_mail_drafts FROM {}").format(sql.Identifier(schema),sql.Identifier(role)))
            if self.config.confirmation_archive_pilot:
                permissions["confirmation_archive"]="SELECT,INSERT"
                permissions["confirmation_mail_drafts"]="SELECT,INSERT,UPDATE(revision,recipient,subject,body,updated_at,sender_id,sender_revision)"
                permissions["server_sender_accounts"]="SELECT,INSERT"
            for table in DISPATCH_TABLES:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
                if self.config.confirmation_mail_send_pilot:permissions[table]="SELECT,INSERT"
            for table,grant in permissions.items():
                conn.execute(sql.SQL("GRANT "+grant+" ON TABLE {}.{} TO {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
            _assert_runtime_role(conn,role,archive_grants=self.config.confirmation_archive_pilot,dispatch_grants=self.config.confirmation_mail_send_pilot,invoice_grants=self.config.followup_draft_pilot,cash_grants=self.config.cash_float_profiles_pilot,shortcut_grants=self.config.cash_shortcut_profiles_pilot,custom_report_grants=self.config.inventory_custom_reports_pilot,contract_grants=self.config.contract_drafts_pilot,personal_grants=self.config.personal_master_pilot,travel_grants=self.config.travel_drafts_pilot,travel_provider_grants=self.config.travel_provider_lists_pilot,mail_association_grants=self.config.mail_associations_pilot,compose_draft_grants=self.config.mail_compose_drafts_pilot,compose_attachment_grants=self.config.mail_compose_attachments_pilot,compose_send_grants=self.config.mail_compose_send_pilot,cart_draft_grants=self.config.cash_cart_draft_pilot,creditor_draft_grants=self.config.creditor_invoice_drafts_pilot,invoice_rehearsal_grants=self.config.invoice_issuance_rehearsal_pilot,invoice_settlement_rehearsal_grants=self.config.invoice_settlement_rehearsal_pilot,purchase_receipt_grants=self.config.purchase_linked_receipt_pilot,count_commit_grants=self.config.inventory_count_commit_pilot,cash_lifecycle_rehearsal_grants=self.config.cash_lifecycle_rehearsal_pilot,travel_clarification_grants=self.config.travel_clarification_pilot,inbox_move_read_grants=self.config.central_inbox_pilot,inbox_move_write_grants=self.config.central_inbox_move_pilot)

