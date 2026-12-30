"""Firmengebundene, rein lesende Kennzahlen fuer das Original-Dashboard.

Die Serverantwort enthaelt nur exakte Anzahlwerte freigegebener Bereiche.
Keine Berechnung aus abgeschnittenen Listen, kein lokaler Speicher/Fallback.
"""
from uuid import UUID
from datetime import datetime
from decimal import Decimal, InvalidOperation
import re
from copy import deepcopy
from application.order_draft_data_source import ServerOrderDraftDataSource


class ServerDashboardDataSource:
    read_only = True
    DOMAINS = {"customers": "customers", "products": "products",
               "suppliers": "suppliers", "order_drafts": "order-drafts",
               "customers_created_7d": "customers"}

    def __init__(self):
        self._generation = 0
        self.clear()

    def clear(self):
        self._generation += 1
        self._scope = None
        self._allowed = frozenset()
        self._counts = {}
        self._stock_enabled = False
        self._stock_warnings = None
        self._recent = None
        self._recent_source = None
        self._recent_ticket = None
        self._loaded = False

    @property
    def authorized(self):
        return self._scope is not None

    @property
    def loaded(self):
        return self._loaded

    def begin(self, session):
        self.clear()
        if session is None or not session.allowed("dashboard-summary", "read"):
            raise PermissionError("Kein authentifizierter Unternehmenskontext.")
        scope = (str(UUID(session.tenant_id)), str(UUID(session.company_id)))
        if sum((m.get("tenant_id"), m.get("company_id")) == scope
               for m in session.memberships) != 1:
            raise ValueError("Unternehmenskontext nicht eindeutig.")
        self._allowed = frozenset(key for key, resource in self.DOMAINS.items()
                                  if session.allowed(resource, "read"))
        if not self._allowed:
            raise PermissionError("Keine freigegebenen Dashboard-Kennzahlen.")
        self._scope = scope
        return self._generation, scope

    def enable_recent(self,session,client):
        if self._scope!=(session.tenant_id,session.company_id) or not session.allowed("order-drafts","read") or "dashboard_recent" not in client.features:
            return
        src=ServerOrderDraftDataSource();ticket=src.begin(session)
        if client.internal_order_read_allowed(session):
            src.enable_confirmed_read(session)
            if client.followup_allowed(session):
                src.enable_followup_read(session)
                if "invoice_drafts" in client.features:src.enable_invoice_read(session)
                if "standalone_invoice_drafts" in client.features:src.enable_standalone_invoice_read(session)
                from services.server_confirmation_archive import allowed
                if allowed(client,session):src.enable_archive_read(session)
        self._recent_source,self._recent_ticket=src,ticket

    def enable_stock_warnings(self,session,client):
        if (self._scope==(session.tenant_id,session.company_id)
                and "dashboard_stock_warnings" in client.features
                and client.inventory_allowed(session,"read") and session.allowed("products","read")):
            self._stock_enabled=True

    @property
    def stock_enabled(self):return self._stock_enabled

    def stock_warnings(self):return deepcopy(self._stock_warnings)

    def discard_stock_warnings(self):
        self._stock_warnings=None

    @staticmethod
    def _checked_stock(value):
        if type(value) is not dict or set(value)!={"total","items"}:raise ValueError("Invalid stock warning envelope")
        total,items=value["total"],value["items"]
        if type(total) is not int or not 0<=total<2**63 or type(items) is not list or len(items)!=min(total,8):raise ValueError("Invalid stock warning count")
        previous=-1
        for row in items:
            if type(row) is not dict or set(row)!={"id","name","on_hand","minimum"}:raise ValueError("Invalid stock warning row")
            try:
                ident=UUID(row["id"])
                if str(ident)!=row["id"] or ident.int<=previous:raise ValueError
                previous=ident.int
                if type(row["name"]) is not str or len(row["name"])>4096 or any(ord(c)<32 or ord(c)==127 for c in row["name"]):raise ValueError
                for key in ("on_hand","minimum"):
                    if type(row[key]) is not str or not re.fullmatch(r"[0-9]{1,20}(?:\.[0-9]{1,350})?",row[key]):raise ValueError
                if Decimal(row["on_hand"])>Decimal(row["minimum"]):raise ValueError
            except (ValueError,TypeError,AttributeError,InvalidOperation):raise ValueError("Invalid stock warning row") from None
        return deepcopy(value)

    @property
    def recent_enabled(self):return self._recent_source is not None

    def recent_orders(self):return deepcopy(self._recent)

    def receive(self, ticket, result):
        if self._scope is None or ticket != (self._generation, self._scope):
            return False
        expected={"tenant_id","company_id","counts"}
        if self.recent_enabled:expected.add("recent_orders")
        if self.stock_enabled:expected.add("stock_warnings")
        if (type(result) is not dict or set(result)!=expected
                or (result["tenant_id"], result["company_id"]) != self._scope):
            raise ValueError("Dashboard-Antwort gehoert nicht zum aktuellen Unternehmen.")
        counts = result["counts"]
        if (type(counts) is not dict or not set(counts) <= self._allowed
                or any(type(n) is not int or n < 0 or n > 2**63 - 1 for n in counts.values())):
            raise ValueError("Ungueltige oder nicht freigegebene Kennzahl.")
        stock=self._checked_stock(result["stock_warnings"]) if self.stock_enabled else None
        recent_rows=None
        if "recent_orders" in result:
            recent=result["recent_orders"]
            if not self.recent_enabled or type(recent) is not list or len(recent)>3 or "order_drafts" not in counts:
                raise ValueError("Nicht freigegebene Dashboard-Dokumentanzeige.")
            previous=None;raw=[];changed=[]
            for row in recent:
                if type(row) is not dict or set(row)!={"id","revision","data","changed_at"}:raise ValueError("Ungültiger Dokumentstand.")
                stamp=datetime.fromisoformat(row["changed_at"])
                if stamp.tzinfo is None or stamp.utcoffset() is None:raise ValueError("Zeitkontext fehlt.")
                key=(stamp,UUID(row["id"]).int)
                if previous is not None and key>=previous:raise ValueError("Dokumente nicht eindeutig sortiert.")
                previous=key;changed.append(stamp.isoformat());raw.append({k:row[k] for k in ("id","revision","data")})
            if not self._recent_source.receive(self._recent_ticket,(raw,False)):return False
            recent_rows=[{**entry,"changed_at":stamp} for entry,stamp in zip(self._recent_source.rows(),changed)]
        elif self.recent_enabled:
            raise ValueError("Dashboard-Dokumente fehlen trotz Serverfreigabe.")
        self._stock_warnings=stock
        self._recent=recent_rows
        self._counts = dict(counts)
        self._loaded = True
        return True

    def counts(self):
        return dict(self._counts)
