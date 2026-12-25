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
               "administration_settings","administration_commands","payment_terms","payment_terms_commands")
INVENTORY_TABLES=("inventory_sites","inventory_balances","inventory_reservations","inventory_commands","inventory_journal")
INTERNAL_ORDER_TABLES=("confirmed_orders","confirmed_order_attachments","confirmed_order_events","document_number_series","document_number_allocations","followup_drafts","followup_draft_details","followup_edit_commands","confirmation_archive","confirmation_mail_drafts","server_sender_accounts")
DISPATCH_TABLES=("confirmation_mail_attempts","confirmation_mail_attempt_details","confirmation_mail_attempt_results")
DESIGN_TABLES=("document_design_versions","document_type_design_versions","document_design_commands")
FULL_STORAGE_TABLES=("full_profiles",*("full_"+name for name in TABLE_COLUMNS),"full_assets","full_asset_chunks","full_profile_tenants","full_company_scope_map",*("full_mail_"+name for name in MAIL_COLUMNS))

SCHEMA_FILES=("schema.sql", "resources.sql", "orders.sql", "numbering.sql", "inventory.sql",
              "jobs.sql", "attachments.sql", "confirmed_orders.sql", "followup_drafts.sql", "document_designs.sql", "confirmation_archive.sql", "oidc.sql", "company_profiles.sql", "administration.sql", "payment_terms.sql", "full_profile.sql", "full_mail_profile.sql", "rls.sql", "schema_optimizations.sql")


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

def _assert_runtime_role(conn, role, *, archive_grants=False,dispatch_grants=False):
    r=conn.execute("""SELECT oid,rolsuper,rolbypassrls,rolcreaterole,rolcreatedb,rolreplication
                      FROM pg_roles WHERE rolname=%s""",(role,)).fetchone()
    if not r or any(r[k] for k in ("rolsuper","rolbypassrls","rolcreaterole","rolcreatedb","rolreplication")):
        raise ValueError("Laufzeitrolle fehlt oder hat erhöhte Datenbankrechte.")
    elevated=conn.execute("""SELECT 1 FROM pg_roles WHERE (rolsuper OR rolbypassrls OR rolcreaterole)
                           AND pg_has_role(%s,oid,'MEMBER') LIMIT 1""",(r["oid"],)).fetchone()
    if elevated:
        raise ValueError("Laufzeitrolle erbt eine administrativ privilegierte Rolle.")
    for name in (*SCOPED_TABLES,*INVENTORY_TABLES,*INTERNAL_ORDER_TABLES,*DESIGN_TABLES,*DISPATCH_TABLES):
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
                      "inventory_sites","inventory_balances","inventory_reservations","inventory_commands","inventory_journal",
                      "confirmed_orders","confirmed_order_attachments","confirmed_order_events","followup_drafts","followup_draft_details","followup_edit_commands","confirmation_archive","confirmation_mail_drafts","server_sender_accounts",*DESIGN_TABLES,*DISPATCH_TABLES,*SCOPED_TABLES,*FULL_STORAGE_TABLES)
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
            _assert_runtime_role(conn,role,archive_grants=self.config.confirmation_archive_pilot,dispatch_grants=self.config.confirmation_mail_send_pilot)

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
        }
        inventory_permissions={
            "inventory_sites":"SELECT,INSERT,UPDATE(active)",
            "inventory_balances":"SELECT,INSERT,UPDATE(on_hand,reserved)",
            "inventory_reservations":"SELECT,INSERT,UPDATE(remaining)",
            "inventory_commands":"SELECT,INSERT",
            "inventory_journal":"SELECT,INSERT",
        }
        order_permissions={
            "confirmed_orders":"SELECT,INSERT",
            "confirmed_order_attachments":"SELECT,INSERT",
            "confirmed_order_events":"SELECT,INSERT",
            "document_number_series":"SELECT,INSERT,UPDATE(last_value)",
            "document_number_allocations":"SELECT,INSERT",
        }
        with self.connection() as conn:
            _assert_runtime_role(conn,role,archive_grants=True,dispatch_grants=True)
            schema=conn.execute("SELECT current_schema() AS name").fetchone()["name"]
            conn.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(sql.Identifier(schema),sql.Identifier(role)))
            # Explicit opt-in; disabled configuration removes previous
            # direct table/column grants without exposing any generic writer.
            for table in inventory_permissions:
                conn.execute(sql.SQL("REVOKE ALL PRIVILEGES ON TABLE {}.{} FROM {}").format(
                    sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
            for table,columns in (("inventory_sites","active"),("inventory_balances","on_hand,reserved"),
                                  ("inventory_reservations","remaining")):
                conn.execute(sql.SQL("REVOKE UPDATE ("+columns+") ON TABLE {}.{} FROM {}").format(
                    sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))
            if self.config.inventory_pilot:
                permissions.update(inventory_permissions)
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
            _assert_runtime_role(conn,role,archive_grants=self.config.confirmation_archive_pilot,dispatch_grants=self.config.confirmation_mail_send_pilot)

