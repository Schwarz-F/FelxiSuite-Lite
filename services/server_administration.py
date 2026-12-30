"""Mandantengebundener Client des Administrationsmoduls (keine lokalen Daten)."""
from copy import deepcopy
from datetime import datetime
from services.server_client import ServerError

INTERVALS=(0,15,30,60,120,300)
COUNTS=frozenset(("customers","products","suppliers","order_drafts","members","active_sessions","attachments"))
FEATURES=frozenset(("inventory","internal_order","followup_draft","document_design","confirmation_archive"))
EXTENDED_FEATURES=frozenset(("central_inbox","central_inbox_seen","confirmation_mail_send","cash_float_profiles"))
OPTIONAL_EXTENDED=frozenset(("contract_drafts","personal_master","travel_drafts","creditor_invoice_drafts"))
OPTIONAL_FEATURE_ONLY=frozenset(("cash_cart_prepare","cash_cart_draft","mail_associations","contract_draft_preview","travel_draft_preview","travel_provider_lists","supplier_references","creditor_invoice_draft_preview","supplier_reference_edit","purchase_supplier_sources","mail_public_pdf","cash_shortcut_profiles","creditor_invoice_original_proofs","inventory_transfer_context","inventory_count_preview","purchase_typed_confirmation","purchase_receipt_preview","central_compose_drafts","central_compose_send","cash_tender_preview","travel_contract_drafts","travel_contract_invoice_drafts","purchase_linked_receipt","central_compose_send_multi","travel_contract_invoice_draft_preview","inventory_custom_journal_reports","inventory_custom_stock_reports","inventory_count_commit","central_compose_attachments","invoice_issuance_rehearsal","inventory_count_history","central_compose_attachment_rehearsal","membership_role_preflight","cash_lifecycle_rehearsal","central_compose_attachment_dispatch","travel_mail_response_proposal","invoice_settlement_rehearsal","travel_clarification","central_inbox_move","membership_role_mutation_rehearsal","central_mail_history_browse"))


def allowed(client,session):
    if not session or session.expired or not session.company_id or not session.tenant_id or "administration" not in client.features or "*" not in session.permissions:return False
    matches=[m for m in session.memberships if (m.get("tenant_id"),m.get("company_id"))==(session.tenant_id,session.company_id)]
    return len(matches)==1 and matches[0].get("role") in ("owner","admin")


def _timestamp(value):
    return type(value) is str and len(value)<=64 and datetime.fromisoformat(value).tzinfo is not None


def _settings(d,session):
    if (type(d) is not dict or set(d)!={"tenant_id","company_id","revision","data","updated_at"} or
        (d["tenant_id"],d["company_id"])!=(session.tenant_id,session.company_id) or type(d["revision"]) is not int or not 0<=d["revision"]<2**63 or
        (d["revision"]==0 and d["updated_at"] is not None) or (d["revision"]>0 and not _timestamp(d["updated_at"]))):raise ValueError
    v=d["data"]
    if type(v) is not dict or set(v)!={"refresh_seconds","notice"} or type(v["refresh_seconds"]) is not int or v["refresh_seconds"] not in INTERVALS or type(v["notice"]) is not str or len(v["notice"])>240 or any(ord(c)<32 or ord(c)==127 for c in v["notice"]):raise ValueError
    return deepcopy(d)


class AdministrationClient:
    def __init__(self,client,session):self.client,self.session=client,session

    def _check(self):
        if not allowed(self.client,self.session):raise ServerError("Administration ist nicht freigegeben.",403)

    def overview(self):
        self._check();d=self.client._request("GET","/administration",session=self.session,params={"extended":True,"extended_modules":True,"operation_features":True,"operation_features_v2":True,"operation_feature_names":"inventory_custom_journal_reports,inventory_custom_stock_reports,inventory_count_commit,central_compose_attachments,invoice_issuance_rehearsal,inventory_count_history,central_compose_attachment_rehearsal,membership_role_preflight,cash_lifecycle_rehearsal,central_compose_attachment_dispatch,travel_mail_response_proposal,invoice_settlement_rehearsal,travel_clarification,central_inbox_move,membership_role_mutation_rehearsal,central_mail_history_browse"})
        try:
            if (type(d) is not dict or set(d)!={"tenant_id","company_id","api_version","schema_version","schema_current","postgres_major","checked_at","features","counts","settings"}
                or (d["tenant_id"],d["company_id"])!=(self.session.tenant_id,self.session.company_id) or type(d["api_version"]) is not int or d["api_version"]!=1
                or type(d["schema_version"]) is not int or d["schema_version"] not in (0,1) or type(d["schema_current"]) is not bool
                or type(d["postgres_major"]) is not int or not 10<=d["postgres_major"]<=100 or not _timestamp(d["checked_at"])):raise ValueError
            flags=d["features"]
            if type(flags) is not dict or (set(flags)!=FEATURES and not FEATURES|EXTENDED_FEATURES<=set(flags)<=FEATURES|EXTENDED_FEATURES|OPTIONAL_EXTENDED|OPTIONAL_FEATURE_ONLY) or any(type(v) is not bool for v in flags.values()):raise ValueError
            optional={"internal_order":"confirmed_orders","followup_draft":"followup_drafts","inventory":"inventory_sites","document_design":"designs","confirmation_archive":"confirmation_archive"}
            expected=COUNTS|{name for feature,name in optional.items() if flags[feature]}
            if EXTENDED_FEATURES<=set(flags):
                expected|={"archived_customers"}
                if flags["cash_float_profiles"]:expected|={"cash_float_profiles"}
                for name in OPTIONAL_EXTENDED:
                    if flags.get(name):expected|={name}
                if flags["followup_draft"]:expected|={"invoice_drafts"}
                if flags["inventory"]:expected|={"purchase_drafts","inventory_site_details","purchase_internal_confirmations"}
            if type(d["counts"]) is not dict or set(d["counts"])!=expected or any(type(v) is not int or not 0<=v<2**63 for v in d["counts"].values()):raise ValueError
            _settings(d["settings"],self.session)
            return deepcopy(d)
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Administrationsantwort nicht eindeutig verifiziert.") from None

    def save(self,revision,data,key):
        self._check()
        d=self.client._request("PUT","/administration/settings",session=self.session,payload={"data":data},headers={"If-Match":f'"{revision}"',"Idempotency-Key":key})
        try:
            result=_settings(d,self.session)
            if result["revision"]!=revision+1 or result["data"]!=data:raise ValueError
            return result
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Speicherung nicht eindeutig bestätigt. Nur identische Wiederholung zulässig.",uncertain=True) from None
