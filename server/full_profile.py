"""Full V11 server persistence contract, independent of the four-resource API.

Canonical JSON extensions are intentional: local V11 is hybrid relational/JSON.
Scope is a classification of legacy evidence, not an authorization grant. An
unresolved row is never assigned merely because only one company exists.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from types import MappingProxyType
import re

BASE = tuple("id source section ordinal stable_id display_name display_name_folded reference reference_folded record_type document_number document_date_iso status company_ref customer_ref content_sha256 payload_json".split())
DOMAIN_EXTRA = {
    "companies": ("tax_id",),
    "customers": ("customer_number", "email"),
    "suppliers": ("supplier_number", "email"),
    "employees": ("employee_number", "email"),
    "products": ("sku", "sales_price_cents"),
    "documents": ("customer_id", "company_id", "total_cents", "paid_cents", "due_date_iso"),
    "vouchers": ("voucher_code", "voucher_value_cents"),
    "purchase_orders": ("supplier_id", "order_number", "supplier_reference"),
    "cash_groups": ("group_name",),
    "contacts": ("email",),
    "custom_records": (),
}
LINE = tuple("record_id source_field ordinal product_reference description quantity unit_price_cents line_total_cents".split())
TABLE_COLUMNS = {
    "meta": ("name", "value"),
    "data_documents": ("path", "updated_utc", "config_json"),
    "collection_sections": ("source", "section", "domain"),
    **{table: BASE + fields for table, fields in DOMAIN_EXTRA.items()},
    "document_lines": LINE,
    "purchase_order_lines": LINE,
    "document_payments": tuple("record_id source_field ordinal method amount_cents payment_reference".split()),
    # The original digest may cover omitted credentials; only the marker is retained.
    "config_projection_meta": ("source", "section"),
    "cash_ledger_entries": tuple("source ordinal register_number timestamp movement_type amount_cents balance_cents receipt_number".split()),
    "cash_register_closures": tuple("source ordinal closure_number timestamp expected_cents actual_cents difference_cents".split()),
    "warehouse_movements": tuple("source ordinal timestamp movement_type product_reference quantity value_cents warehouse".split()),
}
TABLE_ORDER = tuple(TABLE_COLUMNS)
TABLE_PK = {
    "meta": ("name",), "data_documents": ("path",), "collection_sections": ("source", "section"),
    **{t: ("id",) for t in DOMAIN_EXTRA},
    **{t: ("record_id", "source_field", "ordinal") for t in ("document_lines", "purchase_order_lines", "document_payments")},
    "config_projection_meta": ("source", "section"),
    **{t: ("source", "ordinal") for t in ("cash_ledger_entries", "cash_register_closures", "warehouse_movements")},
}
SCOPE_TABLES = frozenset(("data_documents", *DOMAIN_EXTRA))
JSON_FIELDS = frozenset(("config_json", "payload_json"))
INTEGER_FIELDS = frozenset({"id", "ordinal", "record_id", "customer_id", "company_id", "supplier_id"} | {
    key for fields in TABLE_COLUMNS.values() for key in fields if key.endswith("_cents")})
REQUIRED = {
    "meta": {"name", "value"}, "data_documents": {"path", "updated_utc", "config_json"},
    "collection_sections": {"source", "section", "domain"},
    **{t: set(TABLE_PK[t]) for t in TABLE_COLUMNS if t not in {"meta", "data_documents", "collection_sections"}},
}
for _table in DOMAIN_EXTRA:
    REQUIRED[_table].update(("source", "section", "ordinal", "display_name", "display_name_folded", "content_sha256", "payload_json"))

class FullProfileError(ValueError):
    """No source data or record identifiers in exceptions."""


def validate_row(table, row):
    if table not in TABLE_COLUMNS or not isinstance(row, dict) or set(row) != set(TABLE_COLUMNS[table]):
        raise FullProfileError("Unbekannte oder fehlende V11-Fachspalten.")
    for key, value in row.items():
        if key in JSON_FIELDS:
            # json.loads produced JSON-compatible values. Null is valid JSON.
            continue
        if value is None and key not in REQUIRED[table]:
            continue
        if key in INTEGER_FIELDS:
            if type(value) is not int or not -(2**63) <= value < 2**63 or (key == "ordinal" and value < 0):
                raise FullProfileError("Ungültiger ganzzahliger V11-Fachwert.")
        elif not isinstance(value, str) or "\0" in value:
            raise FullProfileError("Ungültiger textueller V11-Fachwert.")
    if table == "collection_sections" and row["domain"] not in DOMAIN_EXTRA:
        raise FullProfileError("Unbekannte V11-Sammlungsdomäne.")
    if table in DOMAIN_EXTRA and not re.fullmatch(r"[a-f0-9]{64}", row["content_sha256"]):
        raise FullProfileError("Ungültiger V11-Inhaltsfingerabdruck.")
    return {key: row[key] for key in TABLE_COLUMNS[table]}


def _reference(value):
    return value.strip().casefold() if isinstance(value, str) and value.strip() else None


@dataclass(frozen=True)
class CompanyIndex:
    by_id: object
    by_name: object
    ids: frozenset


def build_company_index(companies):
    """One immutable lookup per import/verify pass (linear, not per row)."""
    by_id, by_name, ids = defaultdict(set), defaultdict(set), set()
    for company in companies:
        cid = company["id"]
        ids.add(cid)
        payload = company.get("payload_json")
        if not isinstance(payload, dict):
            continue
        for key in ("id", "uuid", "uid"):
            if (ref := _reference(payload.get(key))): by_id[ref].add(cid)
        if (ref := _reference(company.get("stable_id"))): by_id[ref].add(cid)
        for key in ("profil_name", "name", "profilname"):
            if (ref := _reference(payload.get(key))): by_name[ref].add(cid)
    return CompanyIndex(MappingProxyType({k:frozenset(v) for k,v in by_id.items()}),
                        MappingProxyType({k:frozenset(v) for k,v in by_name.items()}), frozenset(ids))


def scope_for(table, row, companies):
    """Return (scope_kind, local company PK), never infer from mere proximity.

    Shared scope requires an explicit true flag and no contradictory reference.
    Unknown/ambiguous/mixed scopes remain unresolved; the full payload is kept.
    """
    if table not in SCOPE_TABLES:
        raise FullProfileError("Untergeordnete V11-Tabelle erbt ihren Geltungsbereich.")
    if table == "companies":
        return "assigned", row["id"]
    lookup = companies if isinstance(companies, CompanyIndex) else build_company_index(companies)
    by_id, by_name, ids = lookup.by_id, lookup.by_name, lookup.ids
    payload = row.get("config_json" if table == "data_documents" else "payload_json")
    if not isinstance(payload, dict):
        return "unresolved", None
    # Source-level config may contain globally scoped and company-specific
    # nested records. Do not assign an entire mixed container on a top-level hint.
    if table == "data_documents":
        return "unresolved", None
    evidence = []
    for key, index in (("unternehmen_id", by_id), ("firma_id", by_id), ("unternehmen_profil", by_name)):
        value = payload.get(key)
        if value not in (None, ""):
            evidence.append(index.get(_reference(value), set()))
    if row.get("company_ref") not in (None, ""):
        evidence.append(by_id.get(_reference(row["company_ref"]), set()))
    # Local FK is explicit too, but conflicting payload must stay unresolved.
    if table == "documents" and row.get("company_id") is not None:
        local_id = row["company_id"]
        evidence.append({local_id} if local_id in ids else set())
    shared = payload.get("unternehmensuebergreifend")
    if shared is True:
        return ("shared", None) if not evidence else ("unresolved", None)
    if shared not in (None, False) or not evidence or any(len(m) != 1 for m in evidence):
        return "unresolved", None
    matches = set().union(*evidence)
    return ("assigned", next(iter(matches))) if len(matches) == 1 else ("unresolved", None)
