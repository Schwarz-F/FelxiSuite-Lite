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
    internal_order_pilot: bool = False
    followup_draft_pilot: bool = False
    document_design_pilot: bool = False
    confirmation_archive_pilot: bool = False
    mail_providers_json: str = field(default="",repr=False)
    confirmation_mail_send_pilot: bool = False
    central_inbox_pilot: bool = False
    central_inbox_seen_pilot: bool = False
    imap_providers_json: str = field(default="",repr=False)

    def __post_init__(self):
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
        flag=os.environ.get("SORTWARE_ENABLE_INVENTORY_PILOT","0")
        if flag not in ("0","1"):
            raise ValueError("SORTWARE_ENABLE_INVENTORY_PILOT muss 0 oder 1 sein.")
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
        inbox=os.environ.get("SORTWARE_ENABLE_CENTRAL_INBOX_PILOT","0")
        if inbox not in ("0","1") or (inbox!="1" and (os.environ.get("SORTWARE_IMAP_PROVIDERS_JSON") or os.environ.get("SORTWARE_IMAP_PROVIDERS_FILE"))):
            raise ValueError("Ungültige Posteingangspilot-Freigabe.")
        seen=os.environ.get("SORTWARE_ENABLE_CENTRAL_INBOX_SEEN_PILOT","0")
        if seen not in ("0","1"):raise ValueError("Ungültige Lesestatuspilot-Freigabe.")
        from .mail_providers import operator_configuration
        return cls(os.environ.get("SORTWARE_SERVER_DSN", ""), inventory_pilot=(flag=="1"),internal_order_pilot=(orders=="1"),followup_draft_pilot=(followup=="1"),document_design_pilot=(design=="1"),confirmation_archive_pilot=(archive=="1"),mail_providers_json=operator_configuration(),confirmation_mail_send_pilot=(send_mail=="1"),central_inbox_pilot=(inbox=="1"),central_inbox_seen_pilot=(seen=="1"),imap_providers_json=operator_configuration("SORTWARE_IMAP_PROVIDERS"))

