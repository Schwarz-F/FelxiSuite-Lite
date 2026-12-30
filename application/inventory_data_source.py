"""Firmengebundene Lesequelle fuer die vorhandene WWS.

Nur explizit gespeicherte Lagerbestaende. Keine impliziten Nullbestaende,
Bewertungen oder Buchungen aus lokalen Artikeldaten.
"""
from copy import deepcopy
from decimal import Decimal
import re
from uuid import UUID


def _id(value):
    ident = UUID(value)
    if not ident.int:
        raise ValueError("Ungueltige Lageridentitaet.")
    return str(ident)


def _quantity(value):
    if type(value) is not str or not re.fullmatch(r"[0-9]{1,13}(?:\.[0-9]{1,3})?", value):
        raise ValueError("Ungueltige Lagermenge.")
    result = Decimal(value)
    if result > 10**12:
        raise ValueError("Lagermenge ausserhalb der Grenzen.")
    return result


class ServerInventoryDataSource:
    read_only = True

    def __init__(self):
        self._generation = 0
        self.clear()

    def clear(self):
        self._generation += 1
        self._scope = None
        self._sites = []
        self._balances = []
        self._products = []

    def begin(self, session):
        self.clear()
        if not session or not session.company_id or "inventory.read" not in session.permissions:
            raise PermissionError("Lagerpilot nicht freigegeben.")
        scope = (_id(session.tenant_id), _id(session.company_id))
        if sum((m.get("tenant_id"), m.get("company_id")) == scope
               for m in session.memberships) != 1:
            raise ValueError("Unternehmenskontext nicht eindeutig.")
        self._scope = scope
        return self._generation, scope

    def sites(self):
        return deepcopy(self._sites)

    def balances(self):
        return deepcopy(self._balances)

    def products(self):
        return deepcopy(self._products)

    def receive(self, ticket, result):
        if self._scope is None or ticket != (self._generation, self._scope):
            return False
        sites, balances, products_result = result
        products, truncated = products_result
        if truncated is not False or any(type(x) is not list or len(x) > 2000
                                         for x in (sites, balances, products)):
            raise ValueError("Unvollstaendige Lagerdaten.")
        site_index = {}
        for site in sites:
            if type(site) is not dict or set(site) != {"id", "name", "active"}:
                raise ValueError("Ungueltiger Lagerort.")
            sid = _id(site["id"])
            if (sid in site_index or type(site["active"]) is not bool
                    or type(site["name"]) is not str or not site["name"].strip()
                    or len(site["name"]) > 160):
                raise ValueError("Ungueltiger Lagerort.")
            site_index[sid] = {"id": sid, "name": site["name"], "active": site["active"]}
        catalog = {}
        product_rows=[]
        for product in products:
            pid = _id(product["id"])
            data = product["data"]
            rev = product["revision"]
            if (pid in catalog or product.get("deleted") is not False or type(rev) is not int
                    or rev < 1 or type(data) is not dict or type(data.get("name")) is not str
                    or not data["name"].strip() or len(data["name"]) > 500):
                raise ValueError("Ungueltiger Artikelbezug.")
            catalog[pid] = data["name"]
            number=data.get("artikelnr", "")
            if type(number) is not str or len(number)>160:raise ValueError("Ungueltige Artikelnummer.")
            product_rows.append({"id":pid,"revision":rev,"name":data["name"],"number":number})
        rows = []
        seen = set()
        for balance in balances:
            if type(balance) is not dict or set(balance) != {"site_id","product_id","on_hand","reserved","available"}:
                raise ValueError("Ungueltiger Lagerbestand.")
            sid, pid = _id(balance["site_id"]), _id(balance["product_id"])
            if (sid,pid) in seen or sid not in site_index or pid not in catalog:
                raise ValueError("Lagerbezug nicht eindeutig; neu laden.")
            seen.add((sid,pid))
            qty, reserved, available = (_quantity(balance[f]) for f in ("on_hand","reserved","available"))
            if qty - reserved != available:
                raise ValueError("Lagerbestand inkonsistent.")
            rows.append({"site_id": sid, "product_id": pid, "site_name": site_index[sid]["name"],
                         "product_name": catalog[pid], "on_hand": qty, "reserved": reserved,
                         "available": available})
        self._sites = list(site_index.values())
        self._balances = rows
        self._products = product_rows
        return True
