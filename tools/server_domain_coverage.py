"""Source-only drift check for the administrative full-profile migration.

Never imports desktop modules or opens user data. This inventory is not an API,
authorization, data migration, or a completeness claim about unknown plug-ins.
"""
from __future__ import annotations
import ast
import json
from pathlib import Path
import re

TABLES = {
    "meta":"full_meta", "data_documents":"full_data_documents",
    "collection_sections":"full_collection_sections", "companies":"full_companies",
    "customers":"full_customers", "suppliers":"full_suppliers",
    "employees":"full_employees", "products":"full_products",
    "documents":"full_documents", "vouchers":"full_vouchers",
    "purchase_orders":"full_purchase_orders", "cash_groups":"full_cash_groups",
    "contacts":"full_contacts", "custom_records":"full_custom_records",
    "document_lines":"full_document_lines", "purchase_order_lines":"full_purchase_order_lines",
    "document_payments":"full_document_payments", "config_projection_meta":"full_config_projection_meta",
    "cash_ledger_entries":"full_cash_ledger_entries", "cash_register_closures":"full_cash_register_closures",
    "warehouse_movements":"full_warehouse_movements",
    "content_objects":"decoded-inline-only",
}
ROOTS = {
    "firmen.json":"company", "kunden.json":"customer", "belege.json":"documents/transactions",
    "artikel.json":"inventory", "design.json":"design", "mail_vorlagen.json":"mail templates",
    "kasse.json":"POS", "warenwirtschaft.json":"inventory", "settings.json":"profile config",
    "dokumenttypen.json":"document definitions", "mandate":"SEPA artifacts",
    "personal.json":"private personnel/access config", "workflows.json":"workflow",
    "lieferanten.json":"suppliers", "bestellungen.json":"purchase orders", "ui_layout.json":"UI",
    "kunden_nummern_reserviert.json":"number reservations",
}
ADDITIONAL_MANAGED = {
    "auftragstypen":"order definitions","dashboards":"dashboard",
    "kontakte":"contact","kontakte_migration_v1":"migration marker",
    "reisevertraege/*":"company-scoped travel contract and IMAP metadata",
    "eigene_stammdaten_bereiche":"custom record domains",
    "stammdaten_records_*":"custom record content",
    "stammdaten_eigenschaften":"custom schema",
    "themes/*":"themes","payroll/*":"year payroll parameter overrides",
    "ticket_notifications/*":"private notifications",
    "kommunikation/reise-*":"travel feedback/private read state",
    "vertraege/*":"contract records and historical versions",
    "interne_mailanlagen":"internal attachments",
    "reportlab_layouts":"document templates and revisions",
    "word_layouts":"Word layout registry","bon_layout":"receipt layouts",
}
MAIL = {"accounts","preferences","receive_preferences","send_journal","links"}
ASSETS = {"anhaenge","artikelbilder","vorlagen","word_templates","reportlab_sources",
          "themes","vertraege","mandate","output","pdfs","kommunikation","fotos","lohn",
          "payroll","importe","kunden_dateien","docx_vorlagen"}
EXCLUSIONS = {"aerion_local.sqlite3":"encrypted local/private records and provider cache, explicit reauthorization/export",
 "TSE":"independent fiscal store: preserve locally; separate certified process",
 "keyring":"no credential export",
 "QSettings":"device-specific state, reconfigure local",
 "migration_backups":"archival backups not active business data",
 "logs":"diagnostics excluded",
 "unknown/external assets":"require classification; not assumed covered"}

def _literal(source, name):
    for node in ast.parse(source).body:
        if isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id==name for t in node.targets):
            return ast.literal_eval(node.value)
    raise ValueError(f"Unknown source constant: {name}")

def _tables(source):
    return set(re.findall(r"CREATE TABLE IF NOT EXISTS\s+([a-z][a-z0-9_]*)",source,re.I))

def audit(root):
    root=Path(root)
    read=lambda p:(root/p).read_text(encoding="utf-8")
    domain=read("core/domain_store.py")
    observed=_tables(domain)|set(_literal(domain,"DOMAIN_TABLES").values())|{"custom_records"}
    # Both line tables are generated using a literal (table,parent) loop.
    for node in ast.walk(ast.parse(domain)):
        if isinstance(node,ast.For) and isinstance(node.target,ast.Tuple):
            try: pair=ast.literal_eval(node.iter)
            except (TypeError,ValueError): continue
            if isinstance(pair,tuple) and pair and all(isinstance(item,tuple) and len(item)==2 for item in pair):
                if all(isinstance(x[0],str) and x[0].endswith("_lines") for x in pair):
                    observed.update(x[0] for x in pair)
    archive_source=read("server/profile_archive.py")
    archive=_literal(archive_source,"TABLES")
    archive_roots=_literal(archive_source,"ASSET_ROOTS")
    sql=_tables(read("server/full_profile.sql"))
    storage=read("core/storage.py")
    paths=set(re.findall(r'_daten_pfad\(["\']([^"\']+)["\']\)',storage))
    mail=_tables(read("services/aerion_mail.py"))
    mail_sql=_tables(read("server/full_mail_profile.sql"))
    rows = {
        "sqlite_tables":sorted(observed),"archive_tables":sorted(archive),
        "server_full_tables":sorted(sql),"managed_storage_paths":sorted(paths),
        "mail_sidecar_tables":sorted(mail),"additional_managed_domains":ADDITIONAL_MANAGED,
        "asset_roots":sorted(ASSETS),"explicit_exclusions":EXCLUSIONS,
    }
    errors=[]
    for label,actual,expected in [
        ("V11 table inventory",observed,set(TABLES)),
        ("archive V11 inventory",archive,set(TABLES)),
        ("managed paths",paths,set(ROOTS)),
        ("mail sidecar",mail,MAIL),
        ("managed asset roots",archive_roots,ASSETS),
    ]:
        if actual!=expected: errors.append(f"{label}: missing {sorted(expected-actual)}; unknown {sorted(actual-expected)}")
    expected=set(TABLES.values())-{"decoded-inline-only"}
    if not expected<=sql: errors.append("missing server projections: "+", ".join(sorted(expected-sql)))
    expected={"full_mail_"+t for t in MAIL}
    if not expected<=mail_sql: errors.append("missing mail server projections: "+", ".join(sorted(expected-mail_sql)))
    rows["errors"] = errors
    return rows

if __name__=="__main__":
    report=audit(Path(__file__).resolve().parents[1])
    print(json.dumps(report,ensure_ascii=False,indent=2))
    raise SystemExit(bool(report["errors"]))
