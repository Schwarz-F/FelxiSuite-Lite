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

# Deliberately separate operational schemas from V11 import projections. A
# table being installed is not evidence that historic data has been migrated
# or a capability is enabled. Unknown additions must be classified explicitly.
OPERATIONAL_SQL = {
    "schema.sql":("core auth/schema", "server_schema server_schema_revisions server_schema_components tenants companies server_users memberships auth_sessions used_refresh_tokens auth_attempts"),
    "resources.sql":("master resources", "resource_records resource_scope_cursor resource_events resource_commands"),
    "orders.sql":("order drafts", "order_drafts order_draft_products order_draft_cursor order_draft_events order_draft_commands"),
    "numbering.sql":("numbering lifecycle", "document_number_series document_number_allocations"),
    "inventory_counts.sql":("explicit counted stock reconciliation, opt-in", "inventory_count_receipts inventory_count_positions"),
    "purchase_receipts.sql":("explicit linked purchase receipt pilot, no legacy inference", "purchase_receipt_initializations purchase_receipt_events purchase_receipt_positions"),
    "inventory.sql":("inventory and purchasing pilots", "inventory_sites inventory_balances inventory_reservations inventory_commands inventory_journal inventory_site_details inventory_site_detail_commands purchase_drafts purchase_draft_commands purchase_internal_confirmations"),
    "jobs.sql":("server jobs", "server_jobs"),
    "attachments.sql":("draft attachments", "draft_attachment_blobs draft_attachments"),
    "confirmed_orders.sql":("internal order pilot", "confirmed_orders confirmed_order_attachments confirmed_order_events"),
    "followup_drafts.sql":("follow-up draft pilot", "followup_drafts followup_draft_details followup_edit_commands"),
    "invoice_drafts.sql":("standalone invoice draft pilot", "invoice_drafts invoice_draft_products invoice_draft_events invoice_draft_commands"),
    "invoice_issuance_rehearsal.sql":("synthetic-only opt-in rehearsal, not formal issuance", "invoice_issuance_rehearsal_archives"),
    "invoice_archive.sql":("closed technical archive only", "invoice_archive_candidates followup_invoice_archive_candidates"),
    "document_designs.sql":("document design registry", "document_design_versions document_type_design_versions document_design_commands"),
    "confirmation_archive.sql":("confirmation archive/mail pilots", "confirmation_archive confirmation_mail_drafts server_sender_accounts confirmation_mail_attempts confirmation_mail_attempt_details confirmation_mail_attempt_results"),
    "oidc.sql":("optional identity foundation", "federated_identities"),
    "company_profiles.sql":("scoped company profile", "company_profiles company_profile_commands"),
    "administration.sql":("scope administration", "administration_settings administration_commands"),
    "payment_terms.sql":("payment definitions only", "payment_terms payment_terms_commands"),
    "cash_float_profiles.sql":("cash configuration only, opt-in", "cash_float_profile_names cash_float_profile_versions cash_float_profile_commands"),
    "cash_cart_drafts.sql":("private unbooked central cash carts, opt-in", "cash_cart_draft_versions"),
    "invoice_settlement_rehearsal.sql":("isolated synthetic TESTINV settlement rehearsal only", "invoice_settlement_rehearsal_events"),
    "invoice_settlement_candidate.sql":("closed technical invoice settlement only", "invoice_settlement_candidate_events"),
    "cash_shortcut_profiles.sql":("cash shortcut profile configuration only, opt-in", "cash_shortcut_profile_versions"),
    "inventory_custom_reports.sql":("company stock report definitions only, opt-in", "inventory_custom_report_versions"),
    "cash_sale_preparation.sql":("closed technical cash sale preparation only", "cash_sale_preparations"),
    "cash_checkout_candidate.sql":("closed technical cash checkout only", "cash_checkout_candidates cash_checkout_candidate_evidence"),
    "cash_lifecycle_rehearsal.sql":("isolated synthetic-only cash lifecycle rehearsal", "cash_lifecycle_rehearsal_events"),
    "cash_lifecycle_candidate.sql":("closed technical cash lifecycle only", "cash_candidate_registers cash_candidate_events"),
    "mail_compose_attachments.sql":("actor-private unsent compose attachments, opt-in", "mail_compose_attachments mail_compose_attachment_ops"),
    "mail_compose_attachment_send_guard.sql":("immutability guard for dispatched private attachments; no additional tables", ""),
    "mail_compose_dispatch.sql":("actor-private explicit SMTP proof/receipt, opt-in", "mail_compose_send_attempts mail_compose_send_results"),
    "mail_compose_drafts.sql":("actor-private unsent mail drafts, explicit opt-in", "mail_compose_drafts mail_compose_commands"),
    "travel_clarifications.sql":("explicit actor-private mail source and separately company-shared clarification status", "travel_clarification_sources travel_clarification_shares travel_clarification_status_events"),
    "mail_inbox_moves.sql":("explicit IMAP UID MOVE durable private receipt and alias-safe guard", "mail_inbox_move_guards mail_inbox_move_attempts mail_inbox_move_results mail_inbox_move_releases"),
    "mail_associations.sql":("private actor-bound internal mail references, opt-in", "mail_association_versions"),
    "creditor_invoice_drafts.sql":("scoped creditor drafts only, opt-in", "creditor_invoice_draft_versions creditor_invoice_draft_commands creditor_invoice_original_proofs"),
    "travel_provider_lists.sql":("scoped travel-only provider names, opt-in", "travel_provider_list_versions"),
    "travel_drafts.sql":("travel planning draft pilot, no booking", "travel_draft_versions travel_draft_commands travel_contract_draft_links travel_contract_invoice_draft_versions travel_contract_invoice_draft_commands"),
    "contract_drafts.sql":("contract draft configuration only, opt-in", "contract_draft_versions contract_draft_commands"),
    "personal_master.sql":("employee basic master data only, opt-in", "personal_master personal_master_commands"),
    "customer_contacts.sql":("customer contacts", "customer_contacts customer_contact_commands"),
    "customer_properties.sql":("customer field configuration", "customer_property_config customer_property_commands"),
    "customer_numbers.sql":("persistent customer number history", "customer_number_reservations customer_number_history_state"),
    "full_profile.sql":("staged V11 provenance, not operational authority", "full_profiles full_meta full_data_documents full_collection_sections full_companies full_customers full_suppliers full_employees full_products full_documents full_vouchers full_purchase_orders full_cash_groups full_contacts full_custom_records full_document_lines full_purchase_order_lines full_document_payments full_config_projection_meta full_cash_ledger_entries full_cash_register_closures full_warehouse_movements full_assets full_asset_chunks full_profile_tenants full_company_scope_map"),
    "full_mail_profile.sql":("staged mail metadata, no credentials/replay", "full_mail_accounts full_mail_preferences full_mail_receive_preferences full_mail_send_journal full_mail_links"),
    "migration_archive.sql":("manual archival migration, not runtime", "profile_archives profile_archive_entries profile_archive_chunks"),
    "rls.sql":("row level policies only", ""),
    "schema_optimizations.sql":("indexes and integrity checks only", ""),
}


def audit_operational(root):
    root=Path(root);schema=root/"server";registered=set(_literal((schema/"db.py").read_text(encoding="utf-8"),"SCHEMA_FILES"))
    files={p.name:p for p in schema.glob("*.sql") if p.is_file()};errors=[];classified={}
    for name in sorted(registered|({"migration_archive.sql"}&set(files))):
        if name not in files:errors.append(f"missing registered SQL: {name}");continue
        if name not in OPERATIONAL_SQL:errors.append(f"unknown registered SQL: {name}");continue
        category,names=OPERATIONAL_SQL[name];expected=set(names.split());actual=_tables(files[name].read_text(encoding="utf-8"))
        if actual!=expected:errors.append(f"{name} operational classification: missing {sorted(expected-actual)}; unknown {sorted(actual-expected)}")
        classified[name]={"category":category,"tables":sorted(actual),"registered":name in registered}
    unregistered=sorted(set(files)-registered-{"migration_archive.sql"})
    return {"operational_schema":classified,"unregistered_sql":unregistered,"errors":errors}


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
    if (root/"server/db.py").is_file():
        operational=audit_operational(root)
        rows["operational_schema"]=operational["operational_schema"]
        rows["unregistered_sql"]=operational["unregistered_sql"]
        errors.extend(operational["errors"])
    rows["errors"] = errors
    return rows

if __name__=="__main__":
    report=audit(Path(__file__).resolve().parents[1])
    print(json.dumps(report,ensure_ascii=False,indent=2))
    raise SystemExit(bool(report["errors"]))
