"""Internal transactional document-number allocation; NOT a document issuance API.

A later issuance service must authorize the user/scope, validate the entire
financial document, and commit its immutable record plus this allocation in
one transaction. This helper never opens or commits a connection, reserves
a number externally, prints, issues, or mutates any existing local numbers.
Format is explicit (PREFIX-YYYY[-MM]-COUNTER) for this server-only prerequisite;
no retroactive mapping or migration of existing local number series is implied.
"""
from dataclasses import dataclass
import re
from uuid import UUID

from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row

_SERIES = re.compile(r"[A-Z][A-Z0-9_-]{0,39}\Z")
_PREFIX = re.compile(r"[A-Z][A-Z0-9_-]{0,19}\Z")
_PERIOD = re.compile(r"(\d{4})(?:-(0[1-9]|1[0-2]))?\Z",re.ASCII)


class NumberAllocationConflict(ValueError):
    """Existing operation/record or format cannot be changed."""


@dataclass(frozen=True)
class Allocation:
    operation_id: str
    record_id: str
    series: str
    period: str
    counter: int
    number: str


def _uuid(value, field):
    try:
        ident=UUID(str(value))
    except (ValueError,TypeError,AttributeError):
        raise ValueError(f"Invalid {field}") from None
    if ident.int==0:
        raise ValueError(f"Invalid {field}")
    return str(ident)


def _format(series,period,prefix,width):
    if type(series) is not str or not _SERIES.fullmatch(series):
        raise ValueError("Invalid numbering series")
    if type(prefix) is not str or not _PREFIX.fullmatch(prefix):
        raise ValueError("Invalid numbering prefix")
    match=_PERIOD.fullmatch(period) if type(period) is str else None
    if not match or not 1900<=int(match[1])<=9999:
        raise ValueError("Invalid numbering period")
    if type(width) is not int or not 2<=width<=12:
        raise ValueError("Invalid numbering width")


def _dto(row):
    return Allocation(str(row["operation_id"]),str(row["record_id"]),
                      row["series"],row["period"],row["counter"],row["number"])


def allocate_number(conn,ctx,*,series,period,prefix,operation_id,record_id,width=6):
    """Allocate in a live caller transaction using explicit trusted company context.

    Exact retries return the original result, including after process restart.
    Alternate operation IDs for the same record fail closed; an operation ID
    cannot be repurposed for another record. Format is fixed within a period.
    An exception must abort the enclosing issuance transaction; no gap is
    consumed by a rolled-back allocation. The future caller, not this helper,
    establishes live authentication, scope/RLS, and checks/locks the record.
    """
    if conn.info.transaction_status != TransactionStatus.INTRANS:
        raise RuntimeError("Number allocation requires an active caller transaction")
    _format(series,period,prefix,width)
    tenant=_uuid(ctx.tenant_id,"tenant")
    company=_uuid(ctx.company_id,"company")
    actor=_uuid(ctx.user_id,"actor")
    operation=_uuid(operation_id,"operation")
    record=_uuid(record_id,"record")
    with conn.cursor(row_factory=dict_row) as cur:
        # Company mutex protects cross-series operation/record uniqueness. The
        # series row is also explicitly locked before increment; no MAX+1 scan.
        cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                    (f"sortware.document-numbering:{tenant}:{company}",))
        cur.execute("""SELECT a.operation_id,a.record_id,a.series,a.period,a.counter,a.number,
                   s.prefix,s.width FROM document_number_allocations a
                   JOIN document_number_series s USING(tenant_id,company_id,series,period)
                   WHERE a.tenant_id=%s AND a.company_id=%s
                     AND (a.operation_id=%s OR a.record_id=%s)""",(tenant,company,operation,record))
        prior=cur.fetchall()
        if prior:
            row=prior[0]
            if (len(prior)!=1 or str(row["operation_id"])!=operation or str(row["record_id"])!=record
                or (row["series"],row["period"],row["prefix"],row["width"])!=(series,period,prefix,width)):
                raise NumberAllocationConflict("Operation or record already belongs to a different allocation")
            return _dto(row)
        cur.execute("""INSERT INTO document_number_series(tenant_id,company_id,series,period,prefix,width)
                   VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                   (tenant,company,series,period,prefix,width))
        cur.execute("""SELECT prefix,width,last_value FROM document_number_series
                   WHERE tenant_id=%s AND company_id=%s AND series=%s AND period=%s FOR UPDATE""",
                   (tenant,company,series,period))
        existing=cur.fetchone()
        if not existing or (existing["prefix"],existing["width"])!=(prefix,width):
            raise NumberAllocationConflict("Number series format or prefix already assigned")
        # No overflow or implicit rollover. A new period/series is an explicit choice.
        cur.execute("""UPDATE document_number_series SET last_value=last_value+1
                   WHERE tenant_id=%s AND company_id=%s AND series=%s AND period=%s AND last_value<%s
                   RETURNING last_value""",(tenant,company,series,period,10**width-1))
        next_row=cur.fetchone()
        if not next_row:
            raise NumberAllocationConflict("Number series exhausted")
        counter=next_row["last_value"]
        number=f"{prefix}-{period}-{counter:0{width}d}"
        cur.execute("""INSERT INTO document_number_allocations
                   (tenant_id,company_id,operation_id,record_id,actor_id,series,period,counter,number)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   RETURNING operation_id,record_id,series,period,counter,number""",
                   (tenant,company,operation,record,actor,series,period,counter,number))
        return _dto(cur.fetchone())
