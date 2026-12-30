"""Read-only forensic aggregate of V11 document/number evidence; no reservation or activation."""
from collections import Counter,defaultdict
from hashlib import sha256
from unicodedata import normalize,category

MAX_NUMBER_ROWS=500_000


def _key(value):
    if type(value) is not str or not value.strip() or len(value)>256 or any(category(c).startswith("C") for c in value):return None
    # Intentionally conservative case/normalization grouping: review evidence,
    # never treat as an approved assignment or a legal numbering rule.
    return sha256(normalize("NFC",value.strip()).casefold().encode("utf-8")).digest()


def audit_number_history(rows):
    counts=Counter({k:0 for k in ("documents","without_number","numbered","unassigned_numbered","invalid_number","missing_or_invalid_type","same_type_conflict_groups","same_type_conflicting_rows","cross_type_groups")})
    per_type=Counter();types=defaultdict(set)
    for row in rows:
        counts["documents"]+=1
        number=row.get("document_number")
        if number is None or number=="":counts["without_number"]+=1;continue
        counts["numbered"]+=1
        if counts["numbered"]>MAX_NUMBER_ROWS:
            # Known archive verification remains available; never allocate a
            # misleading partial history report or unbounded memory.
            return {"status":"audit_limit_reached","activation_ready":False,"limit":MAX_NUMBER_ROWS}
        company=row.get("scope_company_id");number_key=_key(number);type_key=_key(row.get("record_type"))
        assigned=row.get("scope_kind")=="assigned" and type(company) is int and company>0
        if not assigned:counts["unassigned_numbered"]+=1
        if number_key is None:counts["invalid_number"]+=1
        if type_key is None:counts["missing_or_invalid_type"]+=1
        if not assigned or number_key is None or type_key is None:continue
        per_type[company,number_key,type_key]+=1;types[company,number_key].add(type_key)
    counts["same_type_conflict_groups"]=sum(n>1 for n in per_type.values())
    counts["same_type_conflicting_rows"]=sum(n for n in per_type.values() if n>1)
    counts["cross_type_groups"]=sum(len(v)>1 for v in types.values())
    # Even a clean scan is only a prerequisite; series mapping, archived
    # numbering, explicit approvals and transactional seed are separate.
    return {"status":"review_required","activation_ready":False,"counts":dict(counts)}


def audit_archive(archive):
    from server.full_profile_projection import _entries,_rows,_projected
    from server.full_profile import build_company_index
    entries=_entries(archive)
    company_index=build_company_index(_rows(entries["table/companies"],"companies"))
    # Called after plan_full_profile has independently verified the full
    # spool. A limited audit never substitutes for that verification.
    return audit_number_history(_projected("documents",row,company_index) for row in _rows(entries["table/documents"],"documents"))


def audit_stage(conn,profile_id):
    from uuid import uuid4
    # Only called after verification of the full-profile digest, inside the
    # caller's read-only transaction. No customer name, payload, or PDF read.
    with conn.cursor(name="number_history_audit_"+uuid4().hex[:16]) as cursor:
        cursor.execute("SELECT scope_kind,scope_company_id,record_type,document_number FROM full_documents WHERE profile_id=%s ORDER BY id",(profile_id,))
        return audit_number_history(cursor)
