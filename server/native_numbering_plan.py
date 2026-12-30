"""Closed, pure compatibility plan for explicitly reviewed native V11 counter series.

No database writes, allocation, or import. The existing active server numbering
helper remains unchanged until a separately verified transaction can consume a plan.
"""
from datetime import date
import re
from collections import defaultdict
from server.document_history_audit import MAX_NUMBER_ROWS

LIMIT=999_999_999_999
_PREFIX=re.compile(r"[A-Z][A-Z0-9_-]{0,19}\Z")
_SERIES=re.compile(r"[A-Z][A-Z0-9_-]{0,39}\Z")
_TYPES=frozenset(("fortlaufend","lieferschein","datumszaehler"))


class NumberHistoryPlanError(ValueError):
    """Safe error, never includes historical record identifiers or values."""


def _text(value,pattern):
    return type(value) is str and bool(pattern.fullmatch(value))


def render_counter(prefix,mode,counter,document_date=None):
    if not _text(prefix,_PREFIX) or type(mode) is not str or mode not in _TYPES or type(counter) is not int or not 1<=counter<=LIMIT:
        raise NumberHistoryPlanError("Unsupported counter format")
    if mode=="fortlaufend":return f"{prefix}-{counter:04d}"
    if type(document_date) is not date or (mode=="lieferschein" and prefix!="LS"):
        raise NumberHistoryPlanError("Explicit valid date and native prefix required")
    return f"{prefix}-{document_date.year:04d}{document_date.month:02d}{document_date.day:02d}-{counter:04d}"


def _parse(value,mode,prefix):
    if type(value) is not str or len(value)>64 or not value.startswith(prefix+"-"):
        raise NumberHistoryPlanError("Historical number does not match explicit native series")
    tail=value[len(prefix)+1:];when=None
    if mode!="fortlaufend":
        if not re.fullmatch(r"[0-9]{8}-[0-9]{4,12}",tail):raise NumberHistoryPlanError("Historical date-counter format mismatch")
        day,tail=tail.split("-",1)
        try:when=date(int(day[:4]),int(day[4:6]),int(day[6:]))
        except ValueError:raise NumberHistoryPlanError("Historical counter date is invalid") from None
    if not re.fullmatch(r"[0-9]{4,12}",tail):raise NumberHistoryPlanError("Historical counter format mismatch")
    counter=int(tail)
    if render_counter(prefix,mode,counter,when)!=value:raise NumberHistoryPlanError("Historical number is not canonical")
    return counter


def plan_native_series(rows,policies,*,allowed_company_ids=None):
    """Map only explicit company+type policies. Native counters remain global
    across dates (including LS), not reset merely because date changed.

    Caller must supply the independently reviewed legacy counter floor. A plan
    covers these input rows, but never authorizes issuance, and cannot adopt
    timestamp/random vouchers through a guessed counter mode.
    """
    if type(policies) is not list or not 1<=len(policies)<=10_000:raise NumberHistoryPlanError("Explicit series mapping required")
    lookup={};series={};prefixes={};counts=defaultdict(int);highest=defaultdict(int)
    for p in policies:
        if type(p) is not dict or set(p)!={"source_company_id","record_type","series","prefix","mode","legacy_last_value"}:raise NumberHistoryPlanError("Incomplete reviewed series policy")
        company,kind,name,prefix,mode,floor=(p[k] for k in ("source_company_id","record_type","series","prefix","mode","legacy_last_value"))
        if type(company) is not int or company<=0 or type(kind) is not str or not kind.strip() or len(kind)>160 or not _text(name,_SERIES) or not _text(prefix,_PREFIX) or type(mode) is not str or mode not in _TYPES or type(floor) is not int or not 0<=floor<=LIMIT or mode=="lieferschein" and prefix!="LS":raise NumberHistoryPlanError("Invalid native series policy")
        if allowed_company_ids is not None and company not in allowed_company_ids:raise NumberHistoryPlanError("Unknown reviewed source company")
        key=(company,kind);skey=(company,name);pkey=(company,prefix)
        shape=(prefix,mode,floor)
        if key in lookup or skey in series and series[skey]!=shape or pkey in prefixes and prefixes[pkey]!=skey:
            raise NumberHistoryPlanError("Conflicting explicit series policies")
        lookup[key]=skey;series[skey]=shape;prefixes[pkey]=skey
    seen_numbers=set();seen_counters=set();numbered=0
    for row in rows:
        if type(row) is not dict:raise NumberHistoryPlanError("Invalid historical row")
        value=row.get("document_number")
        if value is None or value=="":continue
        numbered+=1
        if numbered>MAX_NUMBER_ROWS:raise NumberHistoryPlanError("Number history exceeds closed review limit")
        company=row.get("scope_company_id");kind=row.get("record_type")
        if row.get("scope_kind")!="assigned" or type(company) is not int or type(kind) is not str or (company,kind) not in lookup:
            raise NumberHistoryPlanError("Historical numbered document lacks reviewed company/type policy")
        skey=lookup[company,kind];prefix,mode,floor=series[skey];counter=_parse(value,mode,prefix)
        if (company,value) in seen_numbers or (skey,counter) in seen_counters:raise NumberHistoryPlanError("Historical number or native counter collision")
        seen_numbers.add((company,value));seen_counters.add((skey,counter));counts[skey]+=1;highest[skey]=max(highest[skey],counter)
    out=[]
    for (company,name),(prefix,mode,floor) in sorted(series.items()):
        if highest[company,name]>floor:raise NumberHistoryPlanError("Reviewed legacy counter is below historical maximum")
        if floor==LIMIT:raise NumberHistoryPlanError("Reviewed native series is exhausted")
        out.append({"source_company_id":company,"series":name,"prefix":prefix,"mode":mode,"historical_count":counts[company,name],"historical_highest":highest[company,name],"legacy_last_value":floor,"next_candidate_counter":floor+1})
    return {"status":"technical_review_only","activation_ready":False,"series":out}


def plan_archive(archive,policies):
    """Use only already verified spool and original stable source company IDs."""
    from server.full_profile_projection import _entries,_rows,_projected
    from server.full_profile import build_company_index
    entries=_entries(archive)
    company_index=build_company_index(_rows(entries["table/companies"],"companies"))
    return plan_native_series((_projected("documents",row,company_index) for row in _rows(entries["table/documents"],"documents")),policies,allowed_company_ids=company_index.ids)


def plan_stage(conn,profile_id,policies):
    """Use only inside caller's verified read-only staging transaction."""
    from uuid import uuid4
    ids={row["id"] for row in conn.execute("SELECT id FROM full_companies WHERE profile_id=%s",(profile_id,))}
    with conn.cursor(name="native_number_plan_"+uuid4().hex[:16]) as cursor:
        cursor.execute("SELECT scope_kind,scope_company_id,record_type,document_number FROM full_documents WHERE profile_id=%s ORDER BY id",(profile_id,))
        return plan_native_series(cursor,policies,allowed_company_ids=ids)
