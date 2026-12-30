"""Pure integer-cent technical settlement; never a payment/charging integration."""
from hashlib import sha256
from uuid import UUID
from decimal import Decimal
import re

MAX_CENTS=900_000_000_000_000
MAX_EVENTS=10000
ZERO="0"*64
KINDS=("standalone","followup")


def canonical_uuid(value,*,v4=False):
    if type(value) is not str:raise ValueError("Invalid technical identity")
    ident=UUID(value)
    if not ident.int or str(ident)!=value or v4 and ident.version!=4:raise ValueError("Invalid technical identity")
    return value


def digest(value):
    if type(value) is not str or not re.fullmatch(r"[a-f0-9]{64}",value):raise ValueError("Invalid archive digest")
    return value


def archive_cents(value):
    if type(value) is not str or not re.fullmatch(r"[0-9]{1,14}\.[0-9]{2}",value):raise ValueError("Invalid archived EUR total")
    result=int(Decimal(value)*100)
    if not 0<=result<=MAX_CENTS:raise ValueError("Archived total outside technical bounds")
    return result


def checked_command(command):
    if type(command) is not dict or set(command)!={"kind","amount_cents","evidence_id","reversal_of"}:raise ValueError("Invalid settlement command")
    kind=command["kind"];amount=command["amount_cents"];reverse=command["reversal_of"]
    if kind not in ("payment","reversal") or type(amount) is not int or not 1<=amount<=MAX_CENTS:raise ValueError("Invalid technical amount or kind")
    evidence=canonical_uuid(command["evidence_id"],v4=True)
    if kind=="payment" and reverse is not None:raise ValueError("Payment cannot reverse an event")
    if kind=="reversal":reverse=canonical_uuid(reverse,v4=True)
    return {"kind":kind,"amount_cents":amount,"evidence_id":evidence,"reversal_of":reverse}


def step(total,paid,payments,operation,command):
    """Return exact next cumulative paid sum and copy of per-payment reversibility."""
    command=checked_command(command);operation=canonical_uuid(operation,v4=True)
    if type(total) is not int or type(paid) is not int or not 0<=paid<=total<=MAX_CENTS:raise ValueError("Invalid technical settlement state")
    result=dict(payments);amount=command["amount_cents"];reverse=command["reversal_of"]
    if command["kind"]=="payment":
        if operation in result or paid+amount>total:raise ValueError("Technical overpayment or duplicate")
        result[operation]=amount;paid+=amount
    else:
        if reverse not in result or amount>result[reverse] or amount>paid:raise ValueError("Technical reversal exceeds original unreversed payment")
        result[reverse]-=amount;paid-=amount
    return paid,result


def _hash(parts):
    return sha256("|".join(str(v) for v in parts).encode("ascii")).hexdigest()


def request_hash(tenant,company,source,ident,archive_revision,snapshot_sha,pdf_sha,total,expected,actor,operation,command):
    return _hash(("settlement-request-v1",tenant,company,source,ident,archive_revision,snapshot_sha,pdf_sha,total,expected,actor,operation,command["kind"],command["amount_cents"],command["evidence_id"],command["reversal_of"] or "-"))


def event_hash(request,prev,revision,paid,time):
    return _hash(("settlement-event-v1",request,prev,revision,paid,time))
