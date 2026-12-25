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

    def __post_init__(self):
        if type(self.inventory_pilot) is not bool:
            raise ValueError("Ungültige Inventarpilot-Freigabe.")
        if type(self.internal_order_pilot) is not bool:
            raise ValueError("Ungültige interne Auftragspilot-Freigabe.")
        if type(self.followup_draft_pilot) is not bool or (self.followup_draft_pilot and not self.internal_order_pilot):
            raise ValueError("Folgebelegentwürfe erfordern den internen Auftragspilot.")
        if type(self.document_design_pilot) is not bool:raise ValueError("Ungültige Dokumentdesign-Freigabe.")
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
        return cls(os.environ.get("SORTWARE_SERVER_DSN", ""), inventory_pilot=(flag=="1"),internal_order_pilot=(orders=="1"),followup_draft_pilot=(followup=="1"),document_design_pilot=(design=="1"))

