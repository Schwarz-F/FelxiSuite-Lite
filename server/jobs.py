"""Trusted internal job/outbox kernel (no HTTP endpoint or provider execution).

Construct role-specific scopes only from authorized server service configuration,
not caller-controlled HTTP JSON. All reads and writes carry the exact tenant and
company. The actual provider call must occur only AFTER start_effect commits.
An expired external lease after start is unknown; never replay an uncertain effect.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from uuid import UUID, uuid4
from psycopg.types.json import Jsonb

LOCAL = "local_integrity_check"
EXTERNAL = "simulated_external_effect"
_SAFE_RETRY = {LOCAL}
_KINDS = {LOCAL, EXTERNAL}
_HASH = re.compile(r"[a-f0-9]{64}\Z")

class JobConflict(ValueError):
    pass

@dataclass(frozen=True)
class EnqueueScope:
    tenant_id: UUID
    company_id: UUID
    actor_id: UUID

@dataclass(frozen=True)
class WorkerScope:
    tenant_id: UUID
    company_id: UUID
    worker_id: UUID

@dataclass(frozen=True)
class ReconcileScope:
    tenant_id: UUID
    company_id: UUID
    admin_id: UUID

@dataclass(frozen=True)
class Claim:
    id: UUID
    token: UUID
    kind: str
    payload: dict
    attempts: int
    expires_at: object


def _scope(scope, cls):
    if type(scope) is not cls:
        raise PermissionError("Trusted internal job scope required")
    try:
        return UUID(str(scope.tenant_id)), UUID(str(scope.company_id)), UUID(str(
            scope.actor_id if cls is EnqueueScope else scope.worker_id if cls is WorkerScope else scope.admin_id))
    except (TypeError, ValueError, AttributeError):
        raise ValueError("Invalid internal job scope") from None


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                             allow_nan=False).encode()).hexdigest()


def _payload(kind, payload):
    # Fixed allowlist: record reference and revision only; never raw body,
    # credentials, path, provider action or arbitrary external destination.
    if kind not in _KINDS or type(payload) is not dict or set(payload) != {"record_id", "revision"}:
        raise ValueError("Unknown job kind or invalid payload")
    if type(payload["record_id"]) is not str or type(payload["revision"]) is not int or not 1 <= payload["revision"] <= 2**63-1:
        raise ValueError("Invalid job payload")
    return {"record_id": str(UUID(payload["record_id"])), "revision": payload["revision"]}


def _bounded(value, minimum, maximum, name):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"Invalid {name}")
    return value


def _hash(value):
    if type(value) is not str or not _HASH.fullmatch(value):
        raise ValueError("Expected SHA-256 digest, never raw provider response")
    return value


def enqueue_in_transaction(conn, scope, kind, payload, command_key, *, max_attempts=None):
    """Use the caller's domain transaction so outbox and domain write commit together."""
    tenant, company, actor = _scope(scope, EnqueueScope)
    payload = _payload(kind, payload)
    if type(command_key) is not str or not 1 <= len(command_key) <= 160 or not command_key.strip() or "\x00" in command_key:
        raise ValueError("Invalid idempotency key")
    maximum = max_attempts if max_attempts is not None else (3 if kind in _SAFE_RETRY else 1)
    _bounded(maximum, 1, 5 if kind in _SAFE_RETRY else 1, "attempt limit")
    fingerprint = _digest({"kind":kind,"payload":payload,"max_attempts":maximum})
    ident = uuid4()
    row = conn.execute("""INSERT INTO server_jobs(tenant_id,company_id,id,kind,command_key,request_hash,payload,enqueued_by,max_attempts)
      VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(tenant_id,company_id,kind,command_key) DO NOTHING RETURNING id""",
      (tenant,company,ident,kind,command_key,fingerprint,Jsonb(payload),actor,maximum)).fetchone()
    if row:
        return row["id"]
    old = conn.execute("""SELECT id, request_hash FROM server_jobs WHERE tenant_id=%s AND company_id=%s
      AND kind=%s AND command_key=%s""", (tenant,company,kind,command_key)).fetchone()
    if not old or old["request_hash"] != fingerprint:
        raise JobConflict("Idempotency key reused with different job request")
    return old["id"]


class JobQueue:
    def __init__(self, db):
        self.db = db

    def enqueue(self, scope, kind, payload, command_key, *, max_attempts=None):
        with self.db.connection() as conn:
            return enqueue_in_transaction(conn, scope, kind, payload, command_key, max_attempts=max_attempts)

    @staticmethod
    def _expire(conn, tenant, company):
        # Bound and lock cleanup so simultaneous workers do not exhaust the table.
        return conn.execute("""WITH expired AS (
              SELECT id FROM server_jobs WHERE tenant_id=%s AND company_id=%s AND state='running'
                AND lease_expires_at<=clock_timestamp() ORDER BY lease_expires_at,id FOR UPDATE SKIP LOCKED LIMIT 100
             ) UPDATE server_jobs j SET
               state=CASE WHEN effect_started THEN 'unknown'
                          WHEN kind='local_integrity_check' AND attempts<max_attempts THEN 'pending' ELSE 'failed' END,
               error_code=CASE WHEN effect_started THEN 'external_unknown' WHEN attempts>=max_attempts THEN 'attempts_exhausted' ELSE 'lease_expired' END,
               lease_owner=NULL,lease_token=NULL,lease_expires_at=NULL,updated_at=clock_timestamp(),available_at=clock_timestamp()
             FROM expired e WHERE j.tenant_id=%s AND j.company_id=%s AND j.id=e.id""",
             (tenant,company,tenant,company)).rowcount

    def reap_expired(self, scope):
        """Supervisor sweep without claiming a new job or returning payloads."""
        tenant,company,_=_scope(scope,WorkerScope)
        with self.db.connection() as conn:
            return self._expire(conn,tenant,company)

    def claim(self, scope, *, lease_seconds=30):
        tenant, company, worker = _scope(scope, WorkerScope)
        lease_seconds = _bounded(lease_seconds, 1, 300, "lease seconds")
        token = uuid4()
        with self.db.connection() as conn:
            self._expire(conn,tenant,company)
            row = conn.execute("""WITH next_job AS (
              SELECT id FROM server_jobs WHERE tenant_id=%s AND company_id=%s AND state='pending'
                AND attempts<max_attempts AND available_at<=clock_timestamp()
                ORDER BY available_at,created_at,id FOR UPDATE SKIP LOCKED LIMIT 1
             ) UPDATE server_jobs j SET state='running',attempts=attempts+1,
                lease_owner=%s,lease_token=%s,lease_expires_at=clock_timestamp()+make_interval(secs=>%s),
                updated_at=clock_timestamp(),error_code=NULL
             FROM next_job n WHERE j.tenant_id=%s AND j.company_id=%s AND j.id=n.id
             RETURNING j.id,j.kind,j.payload,j.attempts,j.lease_expires_at""",
             (tenant,company,worker,token,lease_seconds,tenant,company)).fetchone()
            return Claim(row["id"],token,row["kind"],row["payload"],row["attempts"],row["lease_expires_at"]) if row else None

    def _active(self, conn, scope, claim):
        tenant, company, worker = _scope(scope, WorkerScope)
        if type(claim) is not Claim:
            raise PermissionError("Trusted lease claim required")
        args=(tenant,company,claim.id,worker,claim.token)
        row=conn.execute("""SELECT kind,effect_started,attempts,max_attempts FROM server_jobs
          WHERE tenant_id=%s AND company_id=%s AND id=%s AND lease_owner=%s AND lease_token=%s
            AND state='running' AND lease_expires_at>clock_timestamp() FOR UPDATE""",args).fetchone()
        if not row:
            raise JobConflict("Lease expired, changed, or out of scope")
        return args,row

    def heartbeat(self, scope, claim, *, lease_seconds=30):
        lease_seconds=_bounded(lease_seconds,1,300,"lease seconds")
        with self.db.connection() as conn:
            args,_=self._active(conn,scope,claim)
            row=conn.execute("""UPDATE server_jobs SET lease_expires_at=clock_timestamp()+make_interval(secs=>%s),updated_at=clock_timestamp()
              WHERE tenant_id=%s AND company_id=%s AND id=%s AND lease_owner=%s AND lease_token=%s
                AND lease_expires_at>clock_timestamp() RETURNING lease_expires_at""",(lease_seconds,*args)).fetchone()
            if not row:raise JobConflict("Lease expired")
            return row["lease_expires_at"]

    def start_effect(self, scope, claim):
        """Commit durable external-start marker. Call actual effect only after return."""
        with self.db.connection() as conn:
            args,row=self._active(conn,scope,claim)
            if row["kind"]!=EXTERNAL or row["effect_started"]:
                raise JobConflict("External effect cannot be started again or for this kind")
            changed=conn.execute("""UPDATE server_jobs SET effect_started=true,updated_at=clock_timestamp()
              WHERE tenant_id=%s AND company_id=%s AND id=%s AND lease_owner=%s AND lease_token=%s
                AND lease_expires_at>clock_timestamp() RETURNING id""",args).fetchone()
            if not changed:raise JobConflict("Lease expired")

    def _finish(self, conn, args, state, *, result_hash=None, error_code=None, delay=0):
        changed=conn.execute("""UPDATE server_jobs SET state=%s,result_hash=%s,error_code=%s,
            lease_owner=NULL,lease_token=NULL,lease_expires_at=NULL,updated_at=clock_timestamp(),
            available_at=clock_timestamp()+make_interval(secs=>%s)
          WHERE tenant_id=%s AND company_id=%s AND id=%s AND lease_owner=%s AND lease_token=%s
            AND lease_expires_at>clock_timestamp() RETURNING state""",
          (state,result_hash,error_code,delay,*args)).fetchone()
        if not changed:raise JobConflict("Lease expired")
        return changed["state"]

    def complete(self, scope, claim, result_hash):
        digest=_hash(result_hash)
        with self.db.connection() as conn:
            args,row=self._active(conn,scope,claim)
            if row["kind"]==EXTERNAL and not row["effect_started"]:
                raise JobConflict("External effect has no committed start marker")
            return self._finish(conn,args,"succeeded",result_hash=digest)

    def fail(self, scope, claim, *, retryable=False, retry_delay_seconds=1):
        if type(retryable) is not bool:raise ValueError("Invalid retry flag")
        delay=_bounded(retry_delay_seconds,0,3600,"retry delay")
        with self.db.connection() as conn:
            args,row=self._active(conn,scope,claim)
            if row["effect_started"]:
                # Even a claimed known failure is ambiguous after external start
                # unless a separate authorized manual reconciliation proves outcome.
                return self._finish(conn,args,"unknown",error_code="external_unknown")
            if retryable and row["kind"] in _SAFE_RETRY and row["attempts"]<row["max_attempts"]:
                return self._finish(conn,args,"pending",error_code="transient",delay=delay)
            code="attempts_exhausted" if retryable and row["attempts"]>=row["max_attempts"] else "permanent"
            return self._finish(conn,args,"failed",error_code=code)

    def reconcile(self, scope, ident, *, succeeded, evidence_hash):
        tenant,company,admin=_scope(scope,ReconcileScope)
        if type(succeeded) is not bool:raise ValueError("Explicit outcome required")
        digest=_hash(evidence_hash)
        with self.db.connection() as conn:
            row=conn.execute("""UPDATE server_jobs SET state=%s,reconciled_by=%s,reconciliation_hash=%s,updated_at=clock_timestamp()
              WHERE tenant_id=%s AND company_id=%s AND id=%s AND state='unknown' RETURNING state""",
              ("succeeded" if succeeded else "failed",admin,digest,tenant,company,UUID(str(ident)))).fetchone()
            if not row:raise JobConflict("Job is not awaiting reconciliation in this scope")
            return row["state"]
