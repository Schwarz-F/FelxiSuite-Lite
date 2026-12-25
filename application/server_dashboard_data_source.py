"""Firmengebundene, rein lesende Kennzahlen fuer das Original-Dashboard.

Die Serverantwort enthaelt nur exakte Anzahlwerte freigegebener Bereiche.
Keine Berechnung aus abgeschnittenen Listen, kein lokaler Speicher/Fallback.
"""
from uuid import UUID


class ServerDashboardDataSource:
    read_only = True
    DOMAINS = {"customers": "customers", "products": "products",
               "suppliers": "suppliers", "order_drafts": "order-drafts"}

    def __init__(self):
        self._generation = 0
        self.clear()

    def clear(self):
        self._generation += 1
        self._scope = None
        self._allowed = frozenset()
        self._counts = {}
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

    def receive(self, ticket, result):
        if self._scope is None or ticket != (self._generation, self._scope):
            return False
        if (type(result) is not dict or set(result) != {"tenant_id", "company_id", "counts"}
                or (result["tenant_id"], result["company_id"]) != self._scope):
            raise ValueError("Dashboard-Antwort gehoert nicht zum aktuellen Unternehmen.")
        counts = result["counts"]
        if (type(counts) is not dict or not set(counts) <= self._allowed
                or any(type(n) is not int or n < 0 or n > 2**63 - 1 for n in counts.values())):
            raise ValueError("Ungueltige oder nicht freigegebene Kennzahl.")
        self._counts = dict(counts)
        self._loaded = True
        return True

    def counts(self):
        return dict(self._counts)
