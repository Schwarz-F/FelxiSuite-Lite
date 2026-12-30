"""GitHub releases and source commits; no user data."""
import base64
import hashlib
import json
import os
import re
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import quote
import httpx

ROOT = Path(__file__).resolve().parents[1]
REPO = 'Schwarz-F/FelxiSuite-Lite'
API = 'https://api.github.com/repos/' + REPO
VERSION = '0.3.5'
DIRS = set('application assets bon compatibility core documents domain integrations pdfs pos repositories services tabs ui wws server'.split())
# Fixed entry points and platform artifacts, never arbitrary executable or data files.
RELEASE_TOOLS = frozenset({
    'tools/install_signed_update.py','tools/build_aerion_engine.py','tools/server_pilot_demo.py',
    'tools/build_server_mail_engine.py',
    'tools/server_domain_coverage.py','tools/server_inventory.py','tools/release_preflight.py',
    'tools/start_macos.command','tools/check_macos.py','tools/macos_smoke.py','tools/macos_glass_smoke.py',
    'scripts/migrate-local-to-server.bat','scripts/migrate-local-to-server.ps1',
    'scripts/server-devtest.ps1','scripts/server-devtest-backup.py','scripts/server-pilot-demo.ps1',
    'scripts/server-pilot-client.ps1','server/Dockerfile','server/.dockerignore','server/Dockerfile.dockerignore',
    'integrations/aerion_engine/go.mod','integrations/aerion_engine/go.sum',
    'integrations/aerion_engine/LICENSE','integrations/aerion_engine/sortware-mail.exe',
    'integrations/aerion_engine/sortware-mail-darwin-arm64',
    'integrations/aerion_engine/sortware-mail-darwin-amd64',
    'integrations/aerion_engine/sortware-server-mail.exe',
    'integrations/aerion_engine/sortware-server-mail-linux-amd64',
    'integrations/aerion_engine/sortware-server-mail-linux-arm64',
})

TEXTFORMATE = {'.py', '.md', '.txt', '.json', '.xml', '.svg', '.html', '.css',
               '.js', '.sql', '.qss', '.yml', '.yaml', '.go', '.mod', '.sum', '.ps1', '.bat', '.command', '.dockerignore'}
PATCH_DOKUMENTATION = {
    'README.md': 'core/release_payload/README.md',
    'requirements-browser.txt': 'core/release_payload/requirements-browser.txt',
}
BOOTSTRAP_WERKZEUG = 'tools/install_signed_update.py'
_INHALTSPRUEFUNGEN = (
    ('privater Schlüssel', re.compile(r'(?m)^-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----\s*$')),
    ('GitHub-Zugangsdaten', re.compile(r'\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})\b')),
    ('AWS-Zugangsdaten', re.compile(r'\b(?:AKIA|ASIA)[A-Z0-9]{16}\b')),
    ('Zugangsdaten in URL', re.compile(r'(?i)https?://[^\s/@:"\x27]+:[^\s/@"\x27]+@')),
    ('persönlicher Dateipfad', re.compile(r'(?i)(?:[A-Z]:[\\/]+Users[\\/]+|/Users/|/home/)'
                                        r'[a-z0-9._-]+[\\/]')),
    ('fest hinterlegte Zugangsdaten', re.compile(
        r'(?im)^\s*["\x27]?(?:api[_-]?key|client[_-]?secret|access[_-]?token|'
        r'github[_-]?token|password)["\x27]?\s*[:=]\s*["\x27]'
        r'(?!example|dummy|placeholder|your[_-]|test[_-]|change[_-])'
        r'[A-Za-z0-9_.$+=/@!%~-]{12,}["\x27]')),
)

def pending_notes():
    from PySide6.QtCore import QSettings
    from core.storage import data_dir
    alte = QSettings('FelxiSuite', 'Updates').value('pending_patch_notes', [], type=list)
    prefs = QSettings(str(Path(data_dir()) / 'update_notes.ini'), QSettings.Format.IniFormat)
    entries = dict.fromkeys([*alte, *prefs.value('pending_patch_notes', [], type=list)])
    changelog = ROOT / 'core' / 'release_payload' / f'patchnotes-{VERSION}.md'
    version_notizen = changelog.read_text(encoding='utf-8').strip() if changelog.is_file() else ''
    return '\n\n'.join(dict.fromkeys(x for x in (version_notizen, *entries) if x))

def mark_notes_published():
    from PySide6.QtCore import QSettings
    from core.storage import data_dir
    settings = (
        QSettings(str(Path(data_dir()) / 'update_notes.ini'), QSettings.Format.IniFormat),
        QSettings('FelxiSuite', 'Updates'),
    )
    for prefs in settings:
        prefs.setValue('pending_patch_notes', [])
        prefs.sync()

def version(value):
    m = re.fullmatch(r'v?(\d+)\.(\d+)\.(\d+)(?:-(beta|rc)\.(\d+))?',
                     value if isinstance(value, str) else '')
    if not m:
        raise ValueError('Erwartete Version im Format X.Y.Z, X.Y.Z-beta.N oder X.Y.Z-rc.N')
    a, b, c, typ, nummer = m.groups()
    return int(a), int(b), int(c), {'beta': 0, 'rc': 1, None: 2}[typ], int(nummer or 0)

def client(token):
    return httpx.Client(headers={**({'Authorization': 'Bearer '+token} if token else {}), 'Accept':'application/vnd.github+json', 'X-GitHub-Api-Version':'2022-11-28'}, timeout=60, follow_redirects=True)

def checked(response):
    if response.is_error:
        raise RuntimeError(f'GitHub HTTP {response.status_code}')
    return response

def latest(token, beta=False):
    with client(token) as c:
        releases = checked(c.get(API+'/releases', params={'per_page':100})).json()
    valid = []
    for r in releases:
        if r['draft'] or (r['prerelease'] and not beta): continue
        try: v = version(r['tag_name'])
        except ValueError: continue
        if v > version(VERSION): valid.append((v,r))
    return max(valid,key=lambda x:x[0])[1] if valid else None

def allowed(p):
    if p.as_posix() in RELEASE_TOOLS:
        return True
    if not p.parts or any(x.startswith('.') or x in {'__pycache__','tests'} for x in p.parts):
        return False
    if p.parts[:2]==('integrations','aerion_engine') and p.suffix.lower()=='.go':
        return True
    return (p.as_posix() == BOOTSTRAP_WERKZEUG
            or (len(p.parts)==1 and (p.suffix=='.py' or p.name in {'requirements.txt','README.md','requirements-browser.txt'}))
            or (p.parts[0] in DIRS and p.suffix.lower() in {'.py','.png','.ico','.svg','.jpg','.jpeg','.json','.html','.css','.js','.ttf','.otf','.docx','.md','.txt','.sql','.qss','.xml','.pdf','.woff','.woff2','.gif','.webp','.yaml','.yml'}))

def publish_allowed(p):
    if not allowed(p): return False
    if any(x.lower() in {'secrets','private','backups','userdata','uploads','exports'} for x in p.parts): return False
    if p.suffix == '.py' or p.as_posix() in {'README.md','requirements.txt','requirements-browser.txt','core/release_assets.json'}: return True
    approved=json.loads((ROOT/'core/release_assets.json').read_text(encoding='utf-8'))
    expected=approved.get(p.as_posix())
    return bool(expected and hashlib.sha256((ROOT/p).read_bytes()).hexdigest()==expected)

def _inhalt_pruefen(name, text):
    for grund, muster in _INHALTSPRUEFUNGEN:
        treffer = muster.search(text)
        if treffer:
            zeile = text.count('\n', 0, treffer.start()) + 1
            raise ValueError(f'Veröffentlichungsprüfung: {grund} in {name}, Zeile {zeile}')


def _quelldateien(*, bootstrap=True):
    inhalte = [p for p in ROOT.iterdir() if p.is_file()]
    inhalte.extend(ROOT/name for name in RELEASE_TOOLS if name!=BOOTSTRAP_WERKZEUG or bootstrap)
    for teil in DIRS:
        inhalte.extend((ROOT / teil).rglob('*'))
    return sorted(set(p for p in inhalte if p.is_file() and not p.is_symlink()
                        and p.resolve().is_relative_to(ROOT.resolve())
                        and publish_allowed(p.relative_to(ROOT))))


def _pflichtdateien_pruefen(candidates):
    """Fail closed on missing runtime assets instead of silently publishing partial modules."""
    names = {path.relative_to(ROOT).as_posix() for path in candidates}
    required = set()
    if (ROOT / "main.py").is_file() and "update_legacy_payload" in (ROOT / "main.py").read_text(encoding="utf-8"):
        required.add("core/update_legacy_payload.py")
    if (ROOT / "ui" / "ribbon.py").is_file() and "topbar_actions" in (ROOT / "ui" / "ribbon.py").read_text(encoding="utf-8"):
        required.add("ui/topbar_actions.py")
    editor_ui = ROOT / "ui" / "dokument_editor_ui_parts.py"
    if editor_ui.is_file() and "from ui.anzahlungen import" in editor_ui.read_text(encoding="utf-8"):
        required.add("ui/anzahlungen.py")
    diagnostics=ROOT / "core" / "fehlerbericht.py"
    if diagnostics.is_file() and "core_fingerprint_v1" in diagnostics.read_text(encoding="utf-8"):
        required.add("core/build_identity.py")
    compatibility = ROOT / "compatibility" / "sqlite_v11"
    if compatibility.is_dir():
        required.update({"compatibility/sqlite_v11/build_patch.py","compatibility/sqlite_v11/install_patch.py","compatibility/sqlite_v11/verify_upgrade.py","compatibility/sqlite_v11/core/legacy_sqlite/__init__.py","compatibility/sqlite_v11/README.md"})
    server = ROOT / "server"
    if (server / "app.py").is_file():
        required.update({"server/schema.sql", "server/Dockerfile", "server/.dockerignore"})
        if (server / "payment_terms.py").is_file():
            required.update({"server/payment_terms.sql", "core/payment_terms.py", "core/__init__.py"})
        if (server / "customer_contacts.py").is_file():
            required.update({"server/customer_contacts.sql", "core/customer_contact_fields.py", "core/__init__.py"})
        if (server / "customer_properties.py").is_file():
            required.update({"server/customer_properties.sql", "core/customer_property_fields.py", "core/__init__.py"})
        if (server / "invoice_drafts.py").is_file():
            required.add("server/invoice_drafts.sql")
            if "invoice_draft_deposits" in (server / "invoice_drafts.py").read_text(encoding="utf-8"):
                required.add("core/invoice_draft_deposits.py")
        db_module = server / "db.py"
        if db_module.is_file() and "customer_numbers.sql" in db_module.read_text(encoding="utf-8"):
            required.add("server/customer_numbers.sql")
        if db_module.is_file() and "invoice_archive.sql" in db_module.read_text(encoding="utf-8"):
            required.update({"server/invoice_archive.sql", "server/invoice_archive.py"})
        if db_module.is_file() and "cash_float_profiles.sql" in db_module.read_text(encoding="utf-8"):
            required.update({"server/cash_float_profiles.sql", "server/cash_float_profiles.py", "core/cash_float_profiles.py"})
        if db_module.is_file() and "contract_drafts.sql" in db_module.read_text(encoding="utf-8"):
            required.update({"server/contract_drafts.sql", "server/contract_drafts.py", "core/contract_clause_fields.py", "core/contract_draft_fields.py", "core/vertragsangaben.py"})
        if db_module.is_file() and "personal_master.sql" in db_module.read_text(encoding="utf-8"):
            required.update({"server/personal_master.sql", "server/personal_master.py"})
        if db_module.is_file() and "cash_lifecycle_rehearsal.sql" in db_module.read_text(encoding="utf-8"):
            required.update({"server/cash_lifecycle_rehearsal.sql", "server/cash_lifecycle_rehearsal.py","services/server_cash_lifecycle_rehearsal.py","pos/server_cash_lifecycle_rehearsal.py"})
        if db_module.is_file() and "cash_lifecycle_candidate.sql" in db_module.read_text(encoding="utf-8"):
            required.update({"server/cash_lifecycle_candidate.sql", "server/cash_lifecycle_candidate.py", "core/cash_lifecycle_candidate.py"})
        if db_module.is_file() and "travel_drafts.sql" in db_module.read_text(encoding="utf-8"):
            required.update({"server/travel_drafts.sql", "server/travel_drafts.py", "server/travel_contract_drafts.py", "services/server_travel_contract_drafts.py", "ui/server_travel_contract_draft.py", "core/travel_contract_draft_fields.py", "server/travel_contract_invoice_drafts.py", "services/server_travel_contract_invoices.py", "ui/server_travel_contract_invoice.py", "core/travel_contract_invoice_fields.py", "core/travel_draft_fields.py", "core/reiseoptionen.py", "core/reisezusatzleistungen.py", "core/reisegesamtpreis.py", "core/reisevergleich.py", "integrations/reportlab_designer/vendor/word_bindings.py"})
        if db_module.is_file() and "travel_clarifications.sql" in db_module.read_text(encoding="utf-8"):
            required.update({"server/travel_clarifications.sql","server/travel_clarifications.py","services/server_travel_clarifications.py","ui/server_travel_clarification_view.py","ui/server_travel_clarification_bell.py"})
        if db_module.is_file() and "mail_inbox_moves.sql" in db_module.read_text(encoding="utf-8"):
            required.update({"server/mail_inbox_moves.sql","server/central_mail_moves.py","services/server_mail_moves.py","ui/server_mail_move_binding.py"})
        if db_module.is_file() and "mail_associations.sql" in db_module.read_text(encoding="utf-8"):
            required.update({"server/mail_associations.sql", "server/mail_associations.py", "services/server_mail_associations.py", "ui/server_mail_association_binding.py"})
        if db_module.is_file() and "cash_cart_drafts.sql" in db_module.read_text(encoding="utf-8"):
            required.update({"server/cash_cart_drafts.sql", "server/cash_cart_drafts.py", "services/server_cash_cart_drafts.py"})
        if db_module.is_file() and "invoice_settlement_rehearsal.sql" in db_module.read_text(encoding="utf-8"):
            required.update({"server/invoice_settlement_rehearsal.sql","server/invoice_settlement_rehearsal.py","services/server_invoice_settlement_rehearsal.py","ui/server_invoice_settlement_rehearsal.py"})
        if db_module.is_file() and "invoice_settlement_candidate.sql" in db_module.read_text(encoding="utf-8"):
            required.update({"server/invoice_settlement_candidate.sql", "server/invoice_settlement_candidate.py", "core/invoice_settlement_candidate.py"})
        if db_module.is_file() and "purchase_receipts.sql" in db_module.read_text(encoding="utf-8"):
            required.update({"server/purchase_receipts.sql", "server/purchase_receipts.py", "services/server_purchase_drafts.py"})
        if db_module.is_file() and "inventory_counts.sql" in db_module.read_text(encoding="utf-8"):
            required.update({"server/inventory_counts.sql", "server/inventory_count_commit.py", "core/inventory_count_preview.py", "services/server_inventory_count_preview.py", "wws/server_count_preview_binding.py"})
        if db_module.is_file() and "mail_compose_attachments.sql" in db_module.read_text(encoding="utf-8"):
            required.update({"server/mail_compose_attachments.sql", "server/mail_compose_attachments.py", "services/server_compose_attachments.py"})
        if db_module.is_file() and "invoice_issuance_rehearsal.sql" in db_module.read_text(encoding="utf-8"):
            required.update({"server/invoice_issuance_rehearsal.sql", "server/invoice_issuance_rehearsal.py", "server/invoice_issuance_rehearsal_config.py","services/server_invoice_issuance_rehearsal.py","ui/server_invoice_issuance_rehearsal.py"})
        if db_module.is_file() and "mail_compose_attachment_send_guard.sql" in db_module.read_text(encoding="utf-8"):
            required.add("server/mail_compose_attachment_send_guard.sql")
        if db_module.is_file() and "mail_compose_dispatch.sql" in db_module.read_text(encoding="utf-8"):
            required.update({"server/mail_compose_dispatch.sql", "server/mail_compose_dispatch.py", "core/mail_compose_send.py", "services/server_compose_send.py"})
        if db_module.is_file() and "mail_compose_drafts.sql" in db_module.read_text(encoding="utf-8"):
            required.update({"server/mail_compose_drafts.sql", "server/mail_compose_drafts.py", "core/mail_compose_draft.py", "services/server_compose_drafts.py", "ui/server_aerion_composer.py", "ui/server_compose_binding.py"})
        if db_module.is_file() and "cash_shortcut_profiles.sql" in db_module.read_text(encoding="utf-8"):
            required.update({"server/cash_shortcut_profiles.sql", "server/cash_shortcut_profiles.py", "core/cash_shortcut_profiles.py", "services/server_cash_shortcut_profiles.py", "pos/server_cash_shortcut_ui.py", "pos/server_cash_shortcut_dispatch.py"})
        if db_module.is_file() and "cash_sale_preparation.sql" in db_module.read_text(encoding="utf-8"):
            required.update({"server/cash_sale_preparation.sql", "server/cash_sale_preparation.py", "core/cash_sale_preparation.py"})
        if db_module.is_file() and "cash_checkout_candidate.sql" in db_module.read_text(encoding="utf-8"):
            required.update({"server/cash_checkout_candidate.sql", "server/cash_checkout_candidate.py", "core/cash_checkout_candidate.py"})
        if db_module.is_file() and "creditor_invoice_drafts.sql" in db_module.read_text(encoding="utf-8"):
            required.update({"server/creditor_invoice_drafts.sql", "server/creditor_invoice_drafts.py", "services/server_creditor_invoice_drafts.py", "core/creditor_invoice_fields.py", "server/creditor_design.py", "server/creditor_preview_render.py", "server/creditor_original_proofs.py", "server/creditor_original_pdf_worker.py", "services/server_creditor_originals.py", "ui/server_creditor_invoice.py", "server/document_designs.sql"})
        if db_module.is_file() and "travel_provider_lists.sql" in db_module.read_text(encoding="utf-8"):
            required.update({"server/travel_provider_lists.sql", "server/travel_provider_lists.py", "services/server_travel_provider_lists.py", "core/travel_provider_lists.py", "core/reise_anbieter.py", "ui/server_travel_provider_binding.py"})
        company_module=server / "company_profiles.py"
        if company_module.is_file() and "server.permission_catalog" in company_module.read_text(encoding="utf-8"):
            required.add("server/permission_catalog.py")
        if company_module.is_file() and "membership_role_preflight" in company_module.read_text(encoding="utf-8"):
            required.add("services/server_role_preflight.py")
        app_module = server / "app.py"
        if app_module.is_file() and "membership_role_mutation_rehearsal" in app_module.read_text(encoding="utf-8"):
            required.update({"server/role_mutation_rehearsal.py","server/role_mutation_rehearsal_config.py"})
        if app_module.is_file() and "travel_mail_response_proposal" in app_module.read_text(encoding="utf-8"):
            required.update({"core/travel_mail_response.py","server/travel_mail_response.py","services/server_travel_mail_response.py","ui/server_travel_mail_response.py"})
        if app_module.is_file():
            app_source=app_module.read_text(encoding="utf-8")
            if "dashboard_stock_warnings" in app_source:
                required.update({"server/dashboard.py","server/app.py","application/server_dashboard_data_source.py","services/server_client.py","ui/server_workspace.py","tabs/dashboard_tab.py"})
            if "from .supplier_references import router" in app_source:
                required.update({"server/supplier_references.py", "services/server_supplier_references.py"})
            if "from .mail_public_pdf import router" in app_source:
                required.update({"server/mail_public_pdf.py", "server/mail_public_pdf_render.py", "services/server_mail_public_pdf.py", "ui/server_mail_public_pdf.py"})
            if "from .cash_tender_preview import router" in app_source:
                required.update({"core/cash_tender_preview.py", "server/cash_tender_preview.py", "services/server_cash_tender_preview.py", "pos/server_tender_preview_dialog.py"})
            if "from .inventory_api import router" in app_source:
                required.update({"server/inventory_api.py", "server/inventory.sql", "server/db.py", "services/server_inventory_bulk.py", "wws/server_inventory_bulk_binding.py", "warenwirtschaft.py", "ui/server_workspace.py", "server/app.py", "application/inventory_reports_data_source.py", "services/server_inventory_reports.py"})
            if "from .mail_contact_directory import router" in app_source:
                required.update({"server/mail_contact_directory.py","services/server_mail_contacts.py","ui/server_contact_binding.py","ui/server_compose_binding.py","ui/server_aerion_composer.py","ui/aerion_composer.py","ui/aerion_kontaktpicker.py","ui/server_workspace.py","tabs/kunden_tab.py","ww_lieferanten.py"})
            if "from .inventory_custom_reports import router" in app_source:
                required.update({"server/inventory_custom_reports.sql","server/inventory_custom_reports.py","core/inventory_custom_reports.py","services/server_inventory_custom_reports.py","wws/server_custom_reports_binding.py","wws/server_report_export.py","wws/dialoge.py","server/config.py"})
            if "from .inventory_count_preview import router" in app_source:
                required.update({"core/inventory_count_preview.py", "server/inventory_count_preview.py", "services/server_inventory_count_preview.py", "wws/server_count_preview_binding.py"})
            if "from .inventory_transfer import router" in app_source:
                required.update({"server/inventory_transfer.py", "services/server_inventory_transfer.py", "wws/server_transfer_binding.py"})
            if "from .purchase_drafts import router" in app_source:
                required.update({"server/purchase_drafts.py", "server/inventory.sql"})
            if "from .central_mail_history_browse import router" in app_source:
                required.update({"server/central_mail_history_browse.py","server/config.py","server/mail_providers.py","server/administration.py","services/server_mail_history_browse.py","services/server_inbox.py","services/server_client.py","services/server_administration.py","ui/server_mail_history_browse_binding.py","ui/aerion_mail_tab.py","ui/aerion_server_binding.py","services/server_mail_workspace.py","ui/server_mail_move_binding.py","ui/server_mail_association_binding.py","ui/server_mail_public_pdf.py","ui/server_administration_panel.py","integrations/aerion_engine/cmd/sortware-server-mail/history.go","integrations/aerion_engine/cmd/sortware-server-mail/main.go"})
            if "from .central_mail_folders import router" in app_source:
                required.update({"server/central_mail_folders.py", "server/central_folder_messages.py", "services/server_sent_view.py", "services/server_mail_workspace.py", "ui/aerion_mail_tab.py", "ui/aerion_server_binding.py"})
        if (server / "manual_migration.py").is_file() and "document_history_audit" in (server / "manual_migration.py").read_text(encoding="utf-8"):
            required.update({"server/document_history_audit.py", "server/native_numbering_plan.py"})
        if (server / "travel_preview_render.py").is_file():
            required.update({"server/travel_preview_render.py", "server/travel_design.py", "pdfs/__init__.py", "pdfs/reisevergleich.py", "core/reiseplanung.py", "core/reisevertrag_formular.py"})
        if (server / "cash_cart_prepare.py").is_file():
            required.update({"server/cash_cart_prepare.py", "core/cash_cart_prepare.py", "core/cash_cart_snapshot.py", "services/server_cash_cart_prepare.py", "pos/server_kasse_prepare.py"})
        if (server / "contract_preview_render.py").is_file():
            required.update({"server/contract_preview_render.py", "server/document_designs.sql", "services/vertragsklauseln.py", "integrations/reportlab_designer/vendor/vertrags_demo.py"})
        if (server / "design_render_process.py").is_file():
            required.update({"server/Dockerfile.dockerignore", "server/requirements.txt",
                "server/design_render.py", "server/design_render_process.py", "server/design_render_worker.py"})
            required.update({
                'integrations/__init__.py',
                'integrations/reportlab_designer/__init__.py',
                'integrations/reportlab_designer/vendor/__init__.py',
                'integrations/reportlab_designer/vendor/sortware_bindings.py',
                'integrations/reportlab_designer/vendor/issuer.py',
                'integrations/reportlab_designer/vendor/document_header.py',
                'integrations/reportlab_designer/vendor/output_formats.py',
                'integrations/reportlab_designer/vendor/sortware_library.py',
                'integrations/reportlab_designer/vendor/din_brief.py',
                'integrations/reportlab_designer/vendor/app/__init__.py',
                'integrations/reportlab_designer/vendor/app/render.py',
                'integrations/reportlab_designer/vendor/app/spec.py',
                'integrations/reportlab_designer/vendor/app/registry.py',
                'integrations/reportlab_designer/vendor/app/signature_block.py',
                'documents/__init__.py',
                'documents/din_brief.py',
            })
        required.update(p.relative_to(ROOT).as_posix() for p in server.glob("*.sql") if p.is_file())
    aerion = ROOT / "integrations" / "aerion_engine"
    if (aerion / "cmd" / "sortware-mail" / "main.go").is_file():
        required.update({
            "integrations/aerion_engine/go.mod", "integrations/aerion_engine/go.sum",
            "integrations/aerion_engine/LICENSE", "integrations/aerion_engine/sortware-mail.exe",
            "integrations/aerion_engine/sortware-mail-darwin-arm64",
            "integrations/aerion_engine/sortware-mail-darwin-amd64",
            "tools/start_macos.command", "tools/build_aerion_engine.py",
        })
        required.update(p.relative_to(ROOT).as_posix() for p in aerion.rglob("*.go")
                        if p.is_file() and not p.name.endswith("_test.go"))
    if (aerion / "cmd" / "sortware-server-mail" / "main.go").is_file():
        required.update({"tools/build_server_mail_engine.py",
                         "integrations/aerion_engine/sortware-server-mail.exe",
                         "integrations/aerion_engine/sortware-server-mail-linux-amd64",
                         "integrations/aerion_engine/sortware-server-mail-linux-arm64"})
    local_output = ROOT / "integrations/reportlab_designer/document_output.py"
    if local_output.is_file() and "incoming_invoice_layout" in local_output.read_text(encoding="utf-8"):
        required.add("integrations/reportlab_designer/incoming_invoice_layout.py")
    missing = sorted(required - names)
    if missing:
        raise ValueError("Release unvollständig – folgende erforderliche Laufzeitdateien fehlen "
                         "oder haben keine aktuelle Freigabe: " + ", ".join(missing))


def package(target, tag, progress=lambda *a: None, notes='', *, altinstaller_patch=False,
            signierschluessel=None):
    version(tag)
    from core.release_readme import render
    from core import update_retirement as retirement
    tag = tag.lstrip('v')
    _inhalt_pruefen('Patch Notes', notes)
    candidates = _quelldateien(bootstrap=not altinstaller_patch)
    _pflichtdateien_pruefen(candidates)
    from core import update_legacy_payload as legacy
    names = {p.relative_to(ROOT).as_posix():p for p in candidates}
    compatibility = None
    compatibility_catalog = None
    # The original 0.3.2 updater cannot allow these five server-only paths.
    # Move them into a signed continuation for stable cumulative releases;
    # the complete source archive retains each regular asset unchanged.
    if altinstaller_patch and '-' not in tag and set(names) & legacy.PATHS:
        if set(names) & legacy.PATHS != legacy.PATHS or legacy.CATALOG not in names or legacy.BUNDLE in names:
            raise ValueError('Unvollstaendige 0.3.2-Kompatibilitaetsgruppe')
        original_catalog = names[legacy.CATALOG].read_bytes()
        contents = {n:names[n].read_bytes() for n in legacy.PATHS}
        for name,data in contents.items():
            if Path(name).suffix.lower() in TEXTFORMATE or name.endswith('Dockerfile.dockerignore'):
                _inhalt_pruefen(name,data.decode('utf-8-sig'))
        compatibility = legacy.make_bundle(tag,contents,original_catalog,signierschluessel)
        catalog = json.loads(original_catalog)
        catalog[legacy.BUNDLE] = hashlib.sha256(compatibility).hexdigest()
        compatibility_catalog = json.dumps(catalog,ensure_ascii=False,sort_keys=True).encode('utf-8')
    target = Path(target)
    files = {}
    with tempfile.TemporaryDirectory(prefix='.felxi-package-', dir=target.parent) as temp:
        paket = Path(temp) / 'release.zip'
        with zipfile.ZipFile(paket, 'w', zipfile.ZIP_DEFLATED) as archiv:
            for i, p in enumerate(candidates, 1):
                rel = p.relative_to(ROOT).as_posix()
                progress('Paket erstellen', i, len(candidates), rel)
                if compatibility is not None and rel in legacy.PATHS:
                    continue
                daten = compatibility_catalog if compatibility_catalog is not None and rel == legacy.CATALOG else p.read_bytes()
                if p.suffix.lower() in TEXTFORMATE or p.name in {'Dockerfile','LICENSE','.dockerignore','Dockerfile.dockerignore'}:
                    inhalt = daten.decode('utf-8-sig')
                    if rel == 'README.md':
                        inhalt = render(inhalt, tag)
                        daten = inhalt.encode('utf-8')
                    elif rel == 'core/github_updates.py':
                        inhalt = inhalt.replace(f"VERSION = '{VERSION}'", f"VERSION = '{tag}'", 1)
                        daten = inhalt.encode('utf-8')
                    _inhalt_pruefen(rel, inhalt)
                pfad = PATCH_DOKUMENTATION.get(rel, rel) if altinstaller_patch else rel
                if pfad in files:
                    raise ValueError(f'Doppelter Paketpfad: {pfad}')
                files[pfad] = hashlib.sha256(daten).hexdigest()
                info = zipfile.ZipInfo(pfad)
                info.create_system = 3  # portable Unix mode, also in Windows-built archives
                info.external_attr = (0o100755 if pfad in retirement.EXECUTABLES else 0o100644) << 16
                archiv.writestr(info, daten, compress_type=zipfile.ZIP_DEFLATED)
            if compatibility is not None:
                files[legacy.BUNDLE] = hashlib.sha256(compatibility).hexdigest()
                info = zipfile.ZipInfo(legacy.BUNDLE)
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                archiv.writestr(info, compatibility, compress_type=zipfile.ZIP_DEFLATED)
            manifest = dict(
                product='FelxiSuite-Lite', version=tag, minimum_version='0.2.9',
                files=files, notes=notes)
            retired = retirement.catalog(ROOT, files, allowed=allowed)
            if retired:
                if retirement.CATALOG not in files:
                    raise ValueError("Altdatei-Katalog fehlt in der geprüften Paketdateiliste.")
                if signierschluessel is None:
                    raise ValueError("Datei-Löschliste erfordert eine Herausgebersignatur.")
                manifest["retired"] = retired
            if signierschluessel is not None:
                from core.update_signatur import manifest_signieren
                manifest = manifest_signieren(manifest, signierschluessel)
            archiv.writestr('felxisuite-update.json', json.dumps(manifest))
        with zipfile.ZipFile(paket) as archiv:
            if archiv.testzip() is not None:
                raise ValueError('Das erzeugte Releasepaket ist beschädigt')
            # Publisher policy stays narrow; additionally guarantee that the
            # already-produced package satisfies the stable consumer boundary.
            from core import update_paths
            update_paths.validate(manifest, archiv.read)
        with paket.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        os.replace(paket, target)
    return digest

def _git_blob_sha(daten):
    # Git includes a type/length header in its blob object ID.
    h = hashlib.sha1(f'blob {len(daten)}\0'.encode('ascii'), usedforsecurity=False)
    h.update(daten)
    return h.hexdigest()


_GIT_RETIREMENT_CATALOG = "core/retired_program_files.json"


def _git_retirement_catalog(data):
    """Only explicit, literal, previously distributed program file paths."""
    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Doppelter Pfad im Löschkatalog")
            result[key] = value
        return result

    from core import update_retirement as retirement
    catalog = json.loads(data, object_pairs_hook=unique_pairs)
    try:
        # Share the stricter updater path and file-type rules; never turn
        # an editable asset or a protected directory into a Git tombstone.
        retirement.validate(catalog, {}, allowed=allowed)
    except ValueError as exc:
        raise ValueError(f"Unzulässiger GitHub-Löschpfad oder Hash: {exc}") from exc
    return catalog


def _git_retirement_entries(c, remote, outgoing, catalog, progress, *, keep_local=False):
    """Construct Git Data API tombstones, only for exact unchanged old blobs.

    Absence from the new source is necessary but never sufficient. Fetch and
    verify only the catalog's known candidate blobs, preserving remote-only,
    edited, hidden, protected, symlink, submodule and directory entries.
    """
    live_names = {name.casefold() for name in outgoing}
    entries = []
    for name, hashes in sorted(catalog.items()):
        if name.casefold() in live_names:
            continue
        if keep_local and os.path.lexists(ROOT / name):
            continue
        entry = remote.get(name, {})
        sha = entry.get("sha")
        if (entry.get("type") != "blob" or entry.get("mode") not in {"100644", "100755"}
                or not isinstance(sha, str) or not re.fullmatch(r"[a-f0-9]{40}", sha)):
            continue
        # A conflicting remote parent is never considered a regular file.
        from pathlib import PurePosixPath
        if any(remote.get(parent.as_posix(), {}).get("type", "tree") != "tree"
               for parent in PurePosixPath(name).parents if parent.parts):
            continue
        progress("Ehemalige Quelldatei prüfen", 0, 0, name)
        blob = checked(c.get(API + "/git/blobs/" + sha)).json()
        if blob.get("sha") != sha or blob.get("encoding") != "base64":
            raise ValueError("GitHub-Blob-Prüfsumme stimmt nicht")
        try:
            content = base64.b64decode("".join(blob["content"].split()), validate=True)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise ValueError("Ungültiger GitHub-Blob") from exc
        if _git_blob_sha(content) != sha or blob.get("size", len(content)) != len(content):
            raise ValueError("GitHub-Blob-Prüfsumme stimmt nicht")
        if hashlib.sha256(content).hexdigest() not in hashes:
            progress("Geänderte ehemalige Quelldatei bleibt erhalten", 0, 0, name)
            continue
        entries.append(dict(path=name, mode=entry["mode"], type="blob", sha=None))
    return entries


def push_source_changes(token, progress=lambda *a: None):
    """Update approved files on the default branch without a release or tag."""
    if not token:
        raise ValueError('Persönlicher GitHub-Schreibtoken fehlt')
    from core import update_retirement as retirement
    progress('GitHub-Quellstand abfragen', 0, 0, '')
    with client(token) as c:
        branch = checked(c.get(API)).json()['default_branch']
        branch_path = quote(branch, safe='/')
        head_response = c.get(API + '/git/ref/heads/' + branch_path)
        if head_response.status_code in (404, 409):
            raise RuntimeError('Der Standardbranch fehlt oder ist nicht zugänglich. '
                               'Bitte Repository und Schreibtoken prüfen.')
        head = checked(head_response).json()['object']['sha']
        parent = checked(c.get(API + '/git/commits/' + head)).json()
        base_tree = parent['tree']['sha']
        tree = checked(c.get(API + '/git/trees/' + base_tree,
                             params={'recursive': '1'})).json()
        if tree.get('truncated'):
            raise RuntimeError('GitHub hat nur einen Teil des Dateibaums geliefert. '
                               'Der Quellcode wurde nicht übertragen.')
        remote = {e['path']: e for e in tree['tree']}
        candidates = _quelldateien()
        _pflichtdateien_pruefen(candidates)
        changes = []
        # Validate all outgoing files before writing any GitHub objects.
        for i, p in enumerate(candidates, 1):
            rel = p.relative_to(ROOT)
            name = rel.as_posix()
            progress('Lokale Quelldateien prüfen', i, len(candidates), name)
            existing = remote.get(name, {})
            mode = existing.get('mode', '100644')
            if (mode not in {'100644', '100755'} or existing.get('type', 'blob') != 'blob'
                    or any(remote.get(parent.as_posix(), {}).get('type', 'tree') != 'tree'
                           for parent in rel.parents if parent.parts)):
                raise ValueError(f'Kein regulärer Dateipfad auf GitHub: {name}')
            daten = p.read_bytes()
            existing_blob = _git_blob_sha(daten) == existing.get('sha')
            target_mode = '100755' if name in retirement.EXECUTABLES else mode
            if existing_blob and target_mode == mode:
                continue
            if p.suffix.lower() in TEXTFORMATE:
                _inhalt_pruefen(name, daten.decode('utf-8-sig'))
            changes.append((name, target_mode, daten, existing_blob))
        catalog_path = ROOT / _GIT_RETIREMENT_CATALOG
        catalog = _git_retirement_catalog(catalog_path.read_bytes()) if catalog_path.is_file() else {}
        removals = _git_retirement_entries(c, remote,
                                           {p.relative_to(ROOT).as_posix() for p in candidates},
                                           catalog, progress, keep_local=True)
        result = {'branch': branch, 'commit': head, 'files': len(changes) + len(removals)}
        if removals:
            result['deleted'] = len(removals)
        if not changes and not removals:
            return result
        entries = []
        for i, (name, mode, daten, existing_blob) in enumerate(changes, 1):
            sha = _git_blob_sha(daten)
            if existing_blob:
                progress('Dateimodus aktualisieren', i, len(changes), name)
            else:
                progress('Geänderte Quelldateien hochladen', i, len(changes), name)
                blob = checked(c.post(API + '/git/blobs', json={
                    'content': base64.b64encode(daten).decode('ascii'), 'encoding': 'base64',
                })).json()
                if blob['sha'] != sha:
                    raise ValueError("GitHub-Blob-Prüfsumme stimmt nicht")
            entries.append(dict(path=name, mode=mode, type='blob', sha=sha))
        entries.extend(removals)
        progress('Git-Commit erstellen', 0, 0, branch)
        tree_sha = checked(c.post(API + '/git/trees', json={
            'base_tree': base_tree, 'tree': entries,
        })).json()['sha']
        commit = checked(c.post(API + '/git/commits', json={
            'message': f'FelxiSuite Lite {VERSION}: Quellcode aktualisieren',
            'tree': tree_sha, 'parents': [head],
        })).json()['sha']
        progress('Standardbranch aktualisieren', 0, 0, branch)
        response = c.patch(API + '/git/refs/heads/' + branch_path,
                           json={'sha': commit, 'force': False})
        if response.status_code in (409, 422):
            raise RuntimeError('GitHub hat die Branch-Aktualisierung abgelehnt. '
                               'Bitte auf neue Commits oder Branch-Schutz prüfen. '
                               'Es wurde kein bestehender Commit überschrieben.')
        result['commit'] = checked(response).json()['object']['sha']
        if result['commit'] != commit:
            raise RuntimeError('GitHub hat den neuen Branch-Stand nicht bestätigt.')
        return result


def publish(token, tag, notes, target, draft=False, progress=lambda *a: None, *,
            signierschluessel=None):
    with tempfile.TemporaryDirectory(prefix='felxi-release-') as ordner:
        patch = Path(ordner) / 'FelxiSuite-source.zip'
        return _publish(token, tag, notes, target, patch, draft, progress,
                        signierschluessel=signierschluessel)


def _publish(token, tag, notes, target, patch, draft, progress, *, signierschluessel=None):
    if not token: raise ValueError('Persönlicher GitHub-Schreibtoken fehlt')
    if signierschluessel is None:
        from core.update_signatur import signierschluessel_laden
        signierschluessel = signierschluessel_laden()
    package(target, tag, progress, notes, signierschluessel=signierschluessel)
    digest = package(patch, tag, progress, notes, altinstaller_patch=True,
                     signierschluessel=signierschluessel)
    progress("GitHub verbinden",0,0,"")
    with client(token) as c:
        repo=checked(c.get(API)).json()
        if str(repo.get('full_name','')).casefold()!=REPO.casefold():raise RuntimeError('Release-Repository stimmt nicht')
        branch=repo['default_branch']
        tag_name = 'v' + tag.lstrip('v')
        release = _release_mit_tag(c, tag_name)
        if release is None:
            release = _release_entwurf(c, branch, tag_name, tag, notes, target, progress)
        elif release.get('body') != notes:
            raise RuntimeError(f"Release {release['id']} hat andere Patch Notes.")
        else:
            # Patch Notes alone cannot identify a previous draft's source.
            # Even without assets, never append packages to the wrong commit.
            _release_resume_snapshot_verifizieren(c, release, target, progress)
        return _release_fertigstellen(c, release, branch, target, patch, digest, draft, progress)


def _release_mit_tag(client, tag):
    seite = 1
    while True:
        releases = checked(client.get(API + '/releases',
                                      params={'per_page': 100, 'page': seite})).json()
        treffer = next((release for release in releases if release['tag_name'] == tag), None)
        if treffer is not None or len(releases) < 100:
            return treffer
        seite += 1


def _git_release_retirements(archive, names):
    """Use only the exact archived, filtered manifest's retirement rules."""
    from core import update_retirement as retirement
    catalog = _git_retirement_catalog(archive.read(_GIT_RETIREMENT_CATALOG)) if _GIT_RETIREMENT_CATALOG in names else {}
    manifest = json.loads(archive.read("felxisuite-update.json")) if "felxisuite-update.json" in names else {}
    retired = retirement.validate(manifest.get("retired", {}), names, allowed=allowed)
    if any(catalog.get(name) != hashes for name, hashes in retired.items()):
        raise ValueError("Release-Löschliste stimmt nicht mit dem archivierten Katalog überein")
    return retired


def _release_resume_snapshot_verifizieren(c, release, target, progress):
    """Require the existing release's immutable Git snapshot before uploading."""
    from core import update_retirement as retirement
    commit = release.get("target_commitish")
    if not isinstance(commit, str) or not re.fullmatch(r"[a-f0-9]{40}", commit):
        raise RuntimeError("Das vorhandene Release verweist nicht auf einen eindeutigen Commit.")
    progress("Vorhandenen Release-Quellstand prüfen", 0, 0, "")
    obj = checked(c.get(API + "/git/commits/" + commit)).json()
    tree_sha = obj.get("tree", {}).get("sha")
    if obj.get("sha") != commit or not isinstance(tree_sha, str) or not re.fullmatch(r"[a-f0-9]{40}", tree_sha):
        raise RuntimeError("GitHub hat den Zielcommit nicht eindeutig bestätigt.")
    tree = checked(c.get(API + "/git/trees/" + tree_sha, params={"recursive": "1"})).json()
    if tree.get("truncated") or tree.get("sha") != tree_sha:
        raise RuntimeError("GitHub hat den Release-Dateibaum nicht vollständig bestätigt.")
    remote = {entry["path"]: entry for entry in tree["tree"]}
    if len(remote) != len(tree["tree"]):
        raise RuntimeError("GitHub hat doppelte Release-Dateipfade geliefert.")
    with zipfile.ZipFile(target) as archive:
        names = archive.namelist()
        if len(set(name.casefold() for name in names)) != len(names):
            raise ValueError("Doppelte Quelldateien im Release")
        for name in names:
            blob = remote.get(name, {})
            valid_modes = {"100755"} if name in retirement.EXECUTABLES else {"100644", "100755"}
            if (blob.get("type") != "blob" or blob.get("mode") not in valid_modes
                    or blob.get("sha") != _git_blob_sha(archive.read(name))):
                raise RuntimeError(f"Vorhandener Release-Commit passt nicht zum Quellpaket: {name}. "
                                   "Bitte dieselben ursprünglichen Pakete verwenden.")
        retired = _git_release_retirements(archive, names)
        if _git_retirement_entries(c, remote, names, retired, progress):
            raise RuntimeError("Vorhandener Release-Commit enthält zu löschende historische Programmdateien. "
                               "Bitte einen passenden Quellstand verwenden.")


def _release_entwurf(c, branch, tag_name, tag, notes, target, progress):
    head=c.get(API+'/branches/'+branch)
    if head.status_code in (404,409):
        checked(c.put(API+'/contents/README.md',json={'message':'Initialize release repository','content':'IyBGZWx4aVN1aXRlLUxpdGUK'}))
    else: checked(head)
    # Commit the validated source snapshot via GitHub Git Data API.
    head=checked(c.get(API+'/git/ref/heads/'+branch)).json()['object']['sha']
    parent=checked(c.get(API+'/git/commits/'+head)).json()
    tree=[]
    remote_tree=checked(c.get(API+'/git/trees/'+parent['tree']['sha'],params={'recursive':'1'})).json()
    if remote_tree.get('truncated'):raise RuntimeError('Unvollständiger GitHub-Dateibaum')
    existing={entry['path']:entry for entry in remote_tree['tree']}
    with zipfile.ZipFile(target) as archive:
        from pathlib import PurePosixPath
        names=archive.namelist()
        if len(set(name.casefold() for name in names)) != len(names):
            raise ValueError("Doppelte Quelldateien im Release")
        # Validate remote destination paths before writing any blob.
        for name in names:
            rel=PurePosixPath(name)
            old=existing.get(name,{})
            if (not rel.parts or rel.is_absolute() or rel.as_posix()!=name or ".." in rel.parts
                    or (name!="felxisuite-update.json" and not allowed(rel))
                    or old.get('mode','100644') not in {'100644','100755'}
                    or old.get('type','blob')!='blob'
                    or any(existing.get(p.as_posix(),{}).get('type','tree')!='tree'
                           for p in rel.parents if p.parts)):
                raise ValueError(f'Kein regulärer Dateipfad auf GitHub: {name}')
        # The exact release ZIP contains its own signed, filtered retirement
        # snapshot. Never use newer or unfiltered working-tree rules to delete.
        from core import update_retirement as retirement
        retired = _git_release_retirements(archive, names)
        removals = _git_retirement_entries(c, existing, names, retired, progress)
        for i,name in enumerate(names,1):
            data=archive.read(name);expected=_git_blob_sha(data)
            if existing.get(name,{}).get('sha')==expected:
                sha=expected
            else:
                progress("Quelldateien hochladen",i-1,len(names),name)
                blob=checked(c.post(API+'/git/blobs',json={'content':base64.b64encode(data).decode(),'encoding':'base64'})).json()
                sha=blob['sha']
                if sha!=expected:raise RuntimeError('GitHub-Blob-Prüfsumme stimmt nicht')
            mode='100755' if name in retirement.EXECUTABLES else existing.get(name,{}).get('mode','100644')
            tree.append(dict(path=name,mode=mode,type='blob',sha=sha))
        tree.extend(removals)
    progress('Git-Commit erstellen',0,0,'')
    tree_sha=checked(c.post(API+'/git/trees',json={'base_tree':parent['tree']['sha'],'tree':tree})).json()['sha']
    commit=checked(c.post(API+'/git/commits',json={'message':'FelxiSuite '+tag,'tree':tree_sha,'parents':[head]})).json()['sha']
    progress('Release erstellen',0,0,'')
    return checked(c.post(API+'/releases', json={
        'tag_name': tag_name, 'name': tag, 'target_commitish': commit,
        'body': notes, 'draft': True, 'prerelease': '-' in tag,
    })).json()


# GitHub shows the label to people, but existing updaters still match name.
_UPDATE_ZIP = 'FelxiSuite-source.zip'
_UPDATE_SHA256 = 'FelxiSuite-source.sha256'
_SOURCE_ZIP = 'FelxiSuite-Quellcode.zip'
_RELEASE_ASSET_LABEL = {
    _UPDATE_ZIP: 'FelxiSuite-Update.zip',
    _UPDATE_SHA256: 'FelxiSuite-Update.sha256',
    _SOURCE_ZIP: _SOURCE_ZIP,
}


def _release_fertigstellen(c, release, branch, target, patch, digest, draft, progress):
    release_api = API + '/releases/' + str(int(release['id']))
    url = release['upload_url'].split('{', 1)[0]
    if not url.startswith('https://uploads.github.com/'):
        raise ValueError('Ungültige Uploadadresse')
    with Path(target).open('rb') as stream:
        quell_hash = hashlib.file_digest(stream, 'sha256').hexdigest()
    checksum = digest.encode('ascii')
    soll = {
        _UPDATE_ZIP: (patch, digest),
        _SOURCE_ZIP: (Path(target), quell_hash),
        _UPDATE_SHA256: (None, hashlib.sha256(checksum).hexdigest()),
    }
    try:
        vorhandene = {asset['name']: asset for asset in release.get('assets', [])}
        for name, (datei, hashwert) in soll.items():
            label = _RELEASE_ASSET_LABEL[name]
            asset = vorhandene.get(name)
            if asset is not None:
                if release['draft'] and asset.get('state') == 'starter':
                    checked(c.delete(API + '/releases/assets/' + str(int(asset['id']))))
                elif asset.get('digest') == 'sha256:' + hashwert:
                    # At a retry, only adjust a draft's display name, never its link.
                    if (release['draft'] and asset.get('id') is not None
                            and (asset.get('label') or name) != label):
                        endpoint = API + '/releases/assets/' + str(int(asset['id']))
                        checked(c.patch(endpoint, json={'label': label}))
                    continue
                else:
                    raise ValueError(f"{name} im vorhandenen Release weicht vom lokalen Paket ab.")
            if not release['draft']:
                raise ValueError(f"{name} fehlt im veröffentlichten Release.")
            if datei is None:
                checked(c.post(url, params={'name': name, 'label': label}, content=checksum,
                               headers={'Content-Type': 'text/plain'}))
            else:
                _zip_hochladen(c, url, name, datei, progress, label=label)
        if draft:
            return release

        # Do not publish until GitHub confirms the exact uploaded bytes.
        # A partial upload or changed draft must stay a draft for safe recovery.
        confirmed = checked(c.get(release_api)).json()
        if (confirmed.get('id') != release.get('id')
                or confirmed.get('tag_name') != release.get('tag_name')
                or confirmed.get('target_commitish') != release.get('target_commitish')):
            raise ValueError("Release wurde während des Uploads verändert.")
        remote_assets = {a['name']: a for a in confirmed.get('assets', [])}
        if (set(remote_assets) != set(soll)
                or any(remote_assets[name].get('state') != 'uploaded'
                       or remote_assets[name].get('digest') != 'sha256:' + hashwert
                       for name, (_, hashwert) in soll.items())):
            raise ValueError("GitHub hat nicht alle drei Release-Dateien mit den erwarteten Prüfsummen bestätigt.")
        release = confirmed
        progress('Veröffentlichung abschließen', 0, 0, '')
        commit = release['target_commitish']
        if not re.fullmatch(r'[0-9a-f]{40}', commit):
            raise ValueError("Der Release-Entwurf verweist nicht auf einen eindeutigen Commit.")
        if release['draft']:
            release = checked(c.patch(release_api, json={'draft': False})).json()
        # Ein Fehlschlag des Branch-Abgleichs lässt das signierte Release
        # über seinen Tag verwendbar. Bei Wiederholung wird es wiedergefunden.
        ref = '/git/refs/heads/' + branch
        aktueller_commit = checked(c.get(API + '/git/ref/heads/' + branch)).json()['object']['sha']
        if aktueller_commit != commit:
            status = checked(c.get(API + f'/compare/{commit}...{aktueller_commit}')).json()['status']
            if status != 'ahead':
                checked(c.patch(API + ref, json={'sha': commit, 'force': False}))
        return release
    except Exception as exc:
        raise RuntimeError(f"Release {release['id']} bleibt für die Wiederaufnahme erhalten. "
                           f"Bitte mit derselben Version und denselben Paketinhalten erneut ausführen. {exc}") from exc


def _zip_hochladen(client, url, name, datei, progress, *, label):
    size = datei.stat().st_size
    with datei.open('rb') as stream:
        def chunks():
            sent = 0
            for chunk in iter(lambda: stream.read(65536), b''):
                yield chunk
                sent += len(chunk)
                progress('Release-Datei übertragen', sent, size, label)
        checked(client.post(url, params={'name': name, 'label': label}, content=chunks(),
                            headers={'Content-Type': 'application/zip',
                                     'Content-Length': str(size)}))

def download(token, release, target, progress=lambda *a: None):
    from core.local_updates import MAX_PAKET, inspect
    assets={a['name']:a for a in release['assets']}
    target=Path(target)
    with client(token) as c:
        a=assets[_UPDATE_SHA256]
        digest=checked(c.get(API+'/releases/assets/'+str(int(a['id'])),headers={'Accept':'application/octet-stream'})).text.strip()
        if not re.fullmatch(r'[0-9a-fA-F]{64}',digest): raise ValueError('Ungültige SHA-256')
        a=assets[_UPDATE_ZIP]; h=hashlib.sha256(); size=0
        fd,tmp=tempfile.mkstemp(dir=target.parent,prefix='.felxi-download-')
        try:
            with os.fdopen(fd,'wb') as out, c.stream('GET',API+'/releases/assets/'+str(int(a['id'])),headers={'Accept':'application/octet-stream'}) as response:
                checked(response)
                for chunk in response.iter_bytes():
                    size+=len(chunk)
                    if size>MAX_PAKET: raise ValueError('Update zu groß')
                    h.update(chunk); out.write(chunk); progress('Update herunterladen',size,a.get('size',0),_RELEASE_ASSET_LABEL[_UPDATE_ZIP])
            if h.hexdigest()!=digest.lower(): raise ValueError('SHA-256 stimmt nicht überein')
            manifest = inspect(tmp)
            if version(manifest['version']) != version(release['tag_name']):
                raise ValueError('Paketversion stimmt nicht mit dem GitHub-Release überein')
            os.replace(tmp,target)
        finally:
            Path(tmp).unlink(missing_ok=True)
