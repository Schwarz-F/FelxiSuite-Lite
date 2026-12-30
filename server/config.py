"""Explizite Server-Konfiguration; keine impliziten Produktivzugriffe."""
from dataclasses import dataclass, field
import os

@dataclass(frozen=True)
class Config:
    dsn: str = field(repr=False)
    access_seconds: int = 600
    refresh_seconds: int = 86400
    session_seconds: int = 604800
    login_window_seconds: int = 300
    login_attempts: int = 8
    inventory_pilot: bool = False
    purchase_linked_receipt_pilot: bool = False
    inventory_count_commit_pilot: bool = False
    internal_order_pilot: bool = False
    followup_draft_pilot: bool = False
    document_design_pilot: bool = False
    confirmation_archive_pilot: bool = False
    mail_providers_json: str = field(default="",repr=False)
    confirmation_mail_send_pilot: bool = False
    central_inbox_pilot: bool = False
    central_inbox_seen_pilot: bool = False
    central_inbox_move_pilot: bool = False
    mail_associations_pilot: bool = False
    travel_clarification_pilot: bool = False
    mail_public_pdf_pilot: bool = False
    mail_compose_drafts_pilot: bool = False
    mail_compose_attachments_pilot: bool = False
    mail_compose_send_pilot: bool = False
    mail_compose_send_multi_pilot: bool = False
    mail_compose_attachment_rehearsal_pilot: bool = False
    mail_compose_attachment_dispatch_pilot: bool = False
    imap_providers_json: str = field(default="",repr=False)
    cash_float_profiles_pilot: bool = False
    cash_shortcut_profiles_pilot: bool = False
    cash_cart_prepare_pilot: bool = False
    cash_cart_draft_pilot: bool = False
    cash_tender_preview_pilot: bool = False
    contract_drafts_pilot: bool = False
    travel_drafts_pilot: bool = False
    travel_provider_lists_pilot: bool = False
    creditor_invoice_drafts_pilot: bool = False
    personal_master_pilot: bool = False
    membership_role_preflight_pilot: bool = False
    membership_role_mutation_rehearsal_pilot: bool = False
    membership_role_mutation_test_scopes: tuple = field(default=(),repr=False)
    cash_lifecycle_rehearsal_pilot: bool = False
    cash_lifecycle_test_scopes: tuple = field(default=(),repr=False)
    invoice_settlement_rehearsal_pilot: bool = False
    invoice_issuance_rehearsal_pilot: bool = False
    invoice_issuance_test_scopes: tuple = field(default=(),repr=False)
    inventory_custom_reports_pilot: bool = False
    central_mail_history_browse_pilot: bool = False

    def __post_init__(self):
        if type(self.central_mail_history_browse_pilot) is not bool or self.central_mail_history_browse_pilot and not self.central_inbox_pilot:raise ValueError("Mail history requires explicit inbox pilot")
        if type(self.membership_role_preflight_pilot) is not bool:raise ValueError("Invalid role preflight flag")
        from .role_mutation_rehearsal_config import validated_role_scope
        validated_role_scope(self.membership_role_mutation_rehearsal_pilot,self.membership_role_mutation_test_scopes,self.dsn)
        if type(self.invoice_settlement_rehearsal_pilot) is not bool or (self.invoice_settlement_rehearsal_pilot and not self.invoice_issuance_rehearsal_pilot):raise ValueError("Settlement rehearsal requires explicitly enabled isolated issuance rehearsal")
        from .invoice_issuance_rehearsal_config import validated_scopes
        try:validated_scopes(self.cash_lifecycle_rehearsal_pilot,self.cash_lifecycle_test_scopes,self.dsn,prerequisites=self.inventory_pilot)
        except ValueError:raise ValueError("Cash rehearsal requires explicit scopes and isolated loopback test schema") from None
        validated_scopes(self.invoice_issuance_rehearsal_pilot,self.invoice_issuance_test_scopes,self.dsn,prerequisites=self.internal_order_pilot and self.followup_draft_pilot and self.document_design_pilot)
        if type(self.inventory_count_commit_pilot) is not bool or (self.inventory_count_commit_pilot and not self.inventory_pilot):raise ValueError("Count commit requires explicit inventory pilot")
        if type(self.purchase_linked_receipt_pilot) is not bool or (self.purchase_linked_receipt_pilot and not self.inventory_pilot):raise ValueError("Linked purchase receipts require explicit inventory pilot")
        if type(self.cash_tender_preview_pilot) is not bool or (self.cash_tender_preview_pilot and not self.cash_cart_draft_pilot):raise ValueError("Tender preview requires explicit persisted cart pilot")
        if type(self.cash_cart_draft_pilot) is not bool or (self.cash_cart_draft_pilot and not self.cash_cart_prepare_pilot):raise ValueError("Persistent cash cart requires explicit preparation pilot")
        if type(self.cash_cart_prepare_pilot) is not bool:raise ValueError("Invalid cash cart preparation pilot flag")
        if type(self.personal_master_pilot) is not bool:raise ValueError("Invalid employee master pilot flag")
        if type(self.creditor_invoice_drafts_pilot) is not bool:raise ValueError("Invalid creditor invoice draft pilot flag")
        if type(self.travel_provider_lists_pilot) is not bool or (self.travel_provider_lists_pilot and not self.travel_drafts_pilot):raise ValueError("Travel provider lists require explicit travel drafts pilot")
        if type(self.travel_drafts_pilot) is not bool:raise ValueError("Invalid travel draft pilot flag")
        if type(self.contract_drafts_pilot) is not bool:raise ValueError("Invalid contract draft pilot flag")
        if type(self.cash_shortcut_profiles_pilot) is not bool:raise ValueError("Invalid shortcut profile pilot flag")
        if type(self.inventory_custom_reports_pilot) is not bool or (self.inventory_custom_reports_pilot and not self.inventory_pilot):raise ValueError("Invalid inventory custom report pilot flag")
        if type(self.cash_float_profiles_pilot) is not bool:raise ValueError("Invalid cash float profile pilot flag")
        if type(self.inventory_pilot) is not bool:
            raise ValueError("Ungültige Inventarpilot-Freigabe.")
        if type(self.internal_order_pilot) is not bool:
            raise ValueError("Ungültige interne Auftragspilot-Freigabe.")
        if type(self.followup_draft_pilot) is not bool or (self.followup_draft_pilot and not self.internal_order_pilot):
            raise ValueError("Folgebelegentwürfe erfordern den internen Auftragspilot.")
        if type(self.document_design_pilot) is not bool:raise ValueError("Ungültige Dokumentdesign-Freigabe.")
        if type(self.confirmation_archive_pilot) is not bool or (self.confirmation_archive_pilot and not (self.internal_order_pilot and self.followup_draft_pilot and self.document_design_pilot)):
            raise ValueError("Bestätigungsarchiv erfordert Auftrags-, Folgebeleg- und Designpilot.")
        if type(self.confirmation_mail_send_pilot) is not bool or (self.confirmation_mail_send_pilot and not self.confirmation_archive_pilot):raise ValueError("Mailversand erfordert ausdrücklichen Archivpilot.")
        if type(self.mail_providers_json) is not str or (self.mail_providers_json and not self.confirmation_archive_pilot):
            raise ValueError("Mailprovider erfordern ausdrückliche Archivpilot-Freigabe.")
        if type(self.central_inbox_pilot) is not bool or (self.central_inbox_pilot and not self.confirmation_archive_pilot):raise ValueError("Posteingang erfordert ausdrücklichen Archivpilot.")
        if type(self.travel_clarification_pilot) is not bool or (self.travel_clarification_pilot and not (self.mail_associations_pilot and self.central_inbox_pilot and self.travel_drafts_pilot)):raise ValueError("Travel clarification requires explicit travel and inbox associations")
        if type(self.mail_associations_pilot) is not bool or (self.mail_associations_pilot and not self.central_inbox_pilot):raise ValueError("Mail associations require explicit inbox pilot")
        if type(self.mail_compose_attachments_pilot) is not bool or (self.mail_compose_attachments_pilot and not self.mail_compose_drafts_pilot):raise ValueError("Private attachments require compose draft pilot")
        if type(self.mail_compose_attachment_dispatch_pilot) is not bool or (self.mail_compose_attachment_dispatch_pilot and not (self.mail_compose_attachments_pilot and self.mail_compose_send_pilot)):raise ValueError("Attachment dispatch requires private attachment and explicit send pilots")
        if type(self.mail_compose_attachment_rehearsal_pilot) is not bool or (self.mail_compose_attachment_rehearsal_pilot and not (self.mail_compose_attachments_pilot and self.mail_compose_send_pilot)):raise ValueError("Attachment rehearsal requires private attachment and explicit send pilots")
        if type(self.mail_compose_send_multi_pilot) is not bool or (self.mail_compose_send_multi_pilot and not self.mail_compose_send_pilot):raise ValueError("Multi-recipient compose requires explicit send pilot")
        if type(self.mail_compose_send_pilot) is not bool or (self.mail_compose_send_pilot and not self.mail_compose_drafts_pilot):raise ValueError("Explicit compose send requires private compose draft pilot")
        if type(self.mail_compose_drafts_pilot) is not bool or (self.mail_compose_drafts_pilot and not self.confirmation_archive_pilot):raise ValueError("Private compose drafts require central sender registry")
        if type(self.mail_public_pdf_pilot) is not bool or (self.mail_public_pdf_pilot and not self.central_inbox_pilot):raise ValueError("Public mail PDF attachments require explicit inbox pilot")
        if type(self.central_inbox_move_pilot) is not bool or (self.central_inbox_move_pilot and not self.central_inbox_pilot):raise ValueError("Explicit move requires central inbox pilot")
        if type(self.central_inbox_seen_pilot) is not bool or (self.central_inbox_seen_pilot and not self.central_inbox_pilot):raise ValueError("Lesestatus erfordert ausdrücklichen Posteingangspilot.")
        if type(self.imap_providers_json) is not str or (self.imap_providers_json and not self.central_inbox_pilot):raise ValueError("IMAP-Konfiguration erfordert ausdrücklichen Posteingangspilot.")
        if not self.dsn.strip():
            raise ValueError("SORTWARE_SERVER_DSN fehlt.")
        if not (30 <= self.access_seconds <= 900 and self.access_seconds < self.refresh_seconds <= self.session_seconds <= 2592000):
            raise ValueError("Ungültige Sitzungsdauer.")
        if not (1 <= self.login_attempts <= 50 and 60 <= self.login_window_seconds <= 3600):
            raise ValueError("Ungültige Login-Drosselung.")

    @classmethod
    def from_env(cls):
        role_mutation=os.environ.get("SORTWARE_ENABLE_MEMBERSHIP_ROLE_MUTATION_REHEARSAL_PILOT","0")
        if role_mutation not in ("0","1"):raise ValueError("Invalid role mutation rehearsal flag")
        raw_role_scopes=os.environ.get("SORTWARE_MEMBERSHIP_ROLE_MUTATION_TEST_SCOPES","")
        role_scopes=tuple(tuple(value.split("/")) for value in raw_role_scopes.split(";")) if raw_role_scopes else ()
        roles=os.environ.get("SORTWARE_ENABLE_MEMBERSHIP_ROLE_PREFLIGHT_PILOT","0")
        if roles not in ("0","1"):raise ValueError("Invalid role preflight flag")
        flag=os.environ.get("SORTWARE_ENABLE_INVENTORY_PILOT","0")
        if flag not in ("0","1"):
            raise ValueError("SORTWARE_ENABLE_INVENTORY_PILOT muss 0 oder 1 sein.")
        count_commit=os.environ.get("SORTWARE_ENABLE_INVENTORY_COUNT_COMMIT_PILOT","0")
        if count_commit not in ("0","1"):raise ValueError("Invalid count commit pilot flag")
        purchase_receipts=os.environ.get("SORTWARE_ENABLE_PURCHASE_LINKED_RECEIPT_PILOT","0")
        if purchase_receipts not in ("0","1"):raise ValueError("Invalid linked purchase receipt pilot flag")
        orders=os.environ.get("SORTWARE_ENABLE_INTERNAL_ORDER_PILOT","0")
        if orders not in ("0","1"):
            raise ValueError("Ungültige interne Auftragspilot-Freigabe.")
        followup=os.environ.get("SORTWARE_ENABLE_FOLLOWUP_DRAFT_PILOT","0")
        if followup not in ("0","1"):raise ValueError("Ungültige Folgebelegentwurf-Freigabe.")
        design=os.environ.get("SORTWARE_ENABLE_DOCUMENT_DESIGN_PILOT","0")
        if design not in ("0","1"):raise ValueError("Ungültige Dokumentdesign-Freigabe.")
        archive=os.environ.get("SORTWARE_ENABLE_CONFIRMATION_ARCHIVE_PILOT","0")
        if archive not in ("0","1"):raise ValueError("Ungültige Archivpilot-Freigabe.")
        if archive!="1" and (os.environ.get("SORTWARE_MAIL_PROVIDERS_JSON") or os.environ.get("SORTWARE_MAIL_PROVIDERS_FILE")):raise ValueError("Mailprovider erfordern ausdrückliche Archivpilot-Freigabe.")
        send_mail=os.environ.get("SORTWARE_ENABLE_CONFIRMATION_MAIL_SEND_PILOT","0")
        if send_mail not in ("0","1"):raise ValueError("Ungültige Versandpilot-Freigabe.")
        history_browse=os.environ.get("SORTWARE_ENABLE_CENTRAL_MAIL_HISTORY_BROWSE_PILOT","0")
        if history_browse not in ("0","1"):raise ValueError("Invalid mail history pilot flag")
        inbox=os.environ.get("SORTWARE_ENABLE_CENTRAL_INBOX_PILOT","0")
        if inbox not in ("0","1") or (inbox!="1" and (os.environ.get("SORTWARE_IMAP_PROVIDERS_JSON") or os.environ.get("SORTWARE_IMAP_PROVIDERS_FILE"))):
            raise ValueError("Ungültige Posteingangspilot-Freigabe.")
        compose_multi=os.environ.get("SORTWARE_ENABLE_MAIL_COMPOSE_SEND_MULTI_PILOT","0")
        if compose_multi not in ("0","1"):raise ValueError("Invalid compose multi-send flag")
        compose_send=os.environ.get("SORTWARE_ENABLE_MAIL_COMPOSE_SEND_PILOT","0")
        if compose_send not in ("0","1"):raise ValueError("Invalid compose send flag")
        compose_attachments=os.environ.get("SORTWARE_ENABLE_MAIL_COMPOSE_ATTACHMENTS_PILOT","0")
        if compose_attachments not in ("0","1"):raise ValueError("Invalid compose attachment flag")
        attachment_dispatch=os.environ.get("SORTWARE_ENABLE_MAIL_COMPOSE_ATTACHMENT_DISPATCH_PILOT","0")
        if attachment_dispatch not in ("0","1"):raise ValueError("Invalid attachment dispatch flag")
        attachment_rehearsal=os.environ.get("SORTWARE_ENABLE_MAIL_COMPOSE_ATTACHMENT_REHEARSAL_PILOT","0")
        if attachment_rehearsal not in ("0","1"):raise ValueError("Invalid attachment rehearsal flag")
        compose_drafts=os.environ.get("SORTWARE_ENABLE_MAIL_COMPOSE_DRAFTS_PILOT","0")
        if compose_drafts not in ("0","1"):raise ValueError("Invalid compose draft flag")
        public_pdf=os.environ.get("SORTWARE_ENABLE_MAIL_PUBLIC_PDF_PILOT","0")
        if public_pdf not in ("0","1"):raise ValueError("Invalid public mail PDF pilot flag")
        clarifications=os.environ.get("SORTWARE_ENABLE_TRAVEL_CLARIFICATION_PILOT","0")
        if clarifications not in ("0","1"):raise ValueError("Invalid travel clarification flag")
        associations=os.environ.get("SORTWARE_ENABLE_MAIL_ASSOCIATIONS_PILOT","0")
        if associations not in ("0","1"):raise ValueError("Invalid mail association flag")
        inbox_move=os.environ.get("SORTWARE_ENABLE_CENTRAL_INBOX_MOVE_PILOT","0")
        if inbox_move not in ("0","1"):raise ValueError("Invalid central inbox move flag")
        seen=os.environ.get("SORTWARE_ENABLE_CENTRAL_INBOX_SEEN_PILOT","0")
        if seen not in ("0","1"):raise ValueError("Ungültige Lesestatuspilot-Freigabe.")
        tender_preview=os.environ.get("SORTWARE_ENABLE_CASH_TENDER_PREVIEW_PILOT","0")
        if tender_preview not in ("0","1"):raise ValueError("Invalid tender preview pilot flag")
        cart_draft=os.environ.get("SORTWARE_ENABLE_CASH_CART_DRAFT_PILOT","0")
        if cart_draft not in ("0","1"):raise ValueError("Invalid cash cart draft pilot flag")
        cash_cart=os.environ.get("SORTWARE_ENABLE_CASH_CART_PREPARE_PILOT","0")
        if cash_cart not in ("0","1"):raise ValueError("Invalid cash cart preparation pilot flag")
        custom_reports=os.environ.get("SORTWARE_ENABLE_INVENTORY_CUSTOM_REPORTS_PILOT","0")
        if custom_reports not in ("0","1"):raise ValueError("Invalid inventory custom reports flag")
        cash_shortcuts=os.environ.get("SORTWARE_ENABLE_CASH_SHORTCUT_PROFILES_PILOT","0")
        if cash_shortcuts not in ("0","1"):raise ValueError("Invalid shortcut profile pilot flag")
        cash_profiles=os.environ.get("SORTWARE_ENABLE_CASH_FLOAT_PROFILES_PILOT","0")
        if cash_profiles not in ("0","1"):raise ValueError("Invalid cash float profile pilot flag")
        creditor=os.environ.get("SORTWARE_ENABLE_CREDITOR_INVOICE_DRAFTS_PILOT","0")
        if creditor not in ("0","1"):raise ValueError("Invalid creditor invoice draft pilot flag")
        travel_lists=os.environ.get("SORTWARE_ENABLE_TRAVEL_PROVIDER_LISTS_PILOT","0")
        if travel_lists not in ("0","1"):raise ValueError("Invalid travel provider lists pilot flag")
        travel=os.environ.get("SORTWARE_ENABLE_TRAVEL_DRAFTS_PILOT","0")
        if travel not in ("0","1"):raise ValueError("Invalid travel draft pilot flag")
        contracts=os.environ.get("SORTWARE_ENABLE_CONTRACT_DRAFTS_PILOT","0")
        if contracts not in ("0","1"):raise ValueError("Invalid contract draft pilot flag")
        personal_master=os.environ.get("SORTWARE_ENABLE_PERSONAL_MASTER_PILOT","0")
        if personal_master not in ("0","1"):raise ValueError("Invalid employee master pilot flag")
        cash_rehearsal=os.environ.get("SORTWARE_ENABLE_CASH_LIFECYCLE_REHEARSAL_PILOT","0")
        if cash_rehearsal not in ("0","1"):raise ValueError("Invalid cash lifecycle rehearsal flag")
        cash_raw_scopes=os.environ.get("SORTWARE_CASH_LIFECYCLE_TEST_SCOPES","")
        cash_rehearsal_scopes=tuple(tuple(value.split("/")) for value in cash_raw_scopes.split(";")) if cash_raw_scopes else ()
        settlement=os.environ.get("SORTWARE_ENABLE_INVOICE_SETTLEMENT_REHEARSAL_PILOT","0")
        if settlement not in ("0","1"):raise ValueError("Invalid settlement rehearsal flag")
        rehearsal=os.environ.get("SORTWARE_ENABLE_INVOICE_ISSUANCE_REHEARSAL_PILOT","0")
        if rehearsal not in ("0","1"):raise ValueError("Invalid invoice rehearsal flag")
        raw_scopes=os.environ.get("SORTWARE_INVOICE_REHEARSAL_TEST_SCOPES","")
        rehearsal_scopes=tuple(tuple(value.split("/")) for value in raw_scopes.split(";")) if raw_scopes else ()
        from .mail_providers import operator_configuration
        return cls(os.environ.get("SORTWARE_SERVER_DSN", ""), membership_role_preflight_pilot=(roles=="1"), membership_role_mutation_rehearsal_pilot=(role_mutation=="1"), membership_role_mutation_test_scopes=role_scopes, inventory_pilot=(flag=="1"),inventory_count_commit_pilot=(count_commit=="1"),purchase_linked_receipt_pilot=(purchase_receipts=="1"),internal_order_pilot=(orders=="1"),followup_draft_pilot=(followup=="1"),document_design_pilot=(design=="1"),confirmation_archive_pilot=(archive=="1"),mail_providers_json=operator_configuration(),confirmation_mail_send_pilot=(send_mail=="1"),central_inbox_pilot=(inbox=="1"),central_inbox_seen_pilot=(seen=="1"),central_inbox_move_pilot=(inbox_move=="1"),mail_associations_pilot=(associations=="1"),travel_clarification_pilot=(clarifications=="1"),mail_public_pdf_pilot=(public_pdf=="1"),mail_compose_drafts_pilot=(compose_drafts=="1"),mail_compose_attachments_pilot=(compose_attachments=="1"),mail_compose_send_pilot=(compose_send=="1"),mail_compose_send_multi_pilot=(compose_multi=="1"),mail_compose_attachment_rehearsal_pilot=(attachment_rehearsal=="1"),mail_compose_attachment_dispatch_pilot=(attachment_dispatch=="1"),imap_providers_json=operator_configuration("SORTWARE_IMAP_PROVIDERS"),cash_float_profiles_pilot=(cash_profiles=="1"),cash_shortcut_profiles_pilot=(cash_shortcuts=="1"),inventory_custom_reports_pilot=(custom_reports=="1"),central_mail_history_browse_pilot=(history_browse=="1"),cash_cart_prepare_pilot=(cash_cart=="1"),cash_cart_draft_pilot=(cart_draft=="1"),cash_tender_preview_pilot=(tender_preview=="1"),contract_drafts_pilot=(contracts=="1"),travel_drafts_pilot=(travel=="1"),travel_provider_lists_pilot=(travel_lists=="1"),creditor_invoice_drafts_pilot=(creditor=="1"),personal_master_pilot=(personal_master=="1"),cash_lifecycle_rehearsal_pilot=(cash_rehearsal=="1"),cash_lifecycle_test_scopes=cash_rehearsal_scopes,invoice_settlement_rehearsal_pilot=(settlement=="1"),invoice_issuance_rehearsal_pilot=(rehearsal=="1"),invoice_issuance_test_scopes=rehearsal_scopes)

