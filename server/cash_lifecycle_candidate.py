"""Closed technical cash candidate, no route or normal runtime rights.

Only synthetic isolated administrative caller transactions. Separate register
identity and ledger, never a real operating balance, fiscal log or Z report.
"""
from hashlib import sha256
from datetime import datetime
from uuid import UUID,uuid4
import json
from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb
from core.cash_lifecycle_candidate import checked_command,step
from server.db import lock_membership
from server.resources import _scope,lock_scope

ZERO="0"*64
MAX_EVENTS=10000


def _hash(value):
    return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()


def _auth(conn,ctx,ident):
    lock_membership(conn,ctx.user_id)
    role=conn.execute("""SELECT m.role FROM memberships m JOIN server_users u ON u.id=m.user_id WHERE m.tenant_id=%s AND m.company_id=%s AND m.user_id=%s AND u.enabled FOR SHARE OF m,u""",(*_scope(ctx),ctx.user_id)).fetchone()
    current=conn.execute("SELECT current_setting('sortware.tenant_id',true) AS t,current_setting('sortware.company_id',true) AS c").fetchone()
    if not role or role["role"] not in ("owner","admin") or (current["t"],current["c"])!=tuple(map(str,_scope(ctx))):raise PermissionError("Scoped active administrator required")
    register=conn.execute("""SELECT r.site_id FROM cash_candidate_registers r JOIN inventory_sites s ON (r.tenant_id,r.company_id,r.site_id)=(s.tenant_id,s.company_id,s.id) WHERE r.tenant_id=%s AND r.company_id=%s AND r.id=%s AND s.active FOR SHARE OF r,s""",(*_scope(ctx),ident)).fetchone()
    if not register:raise ValueError("Technical register unavailable")
    return str(register["site_id"])


def _chain(conn,ctx,ident,site):
    rows=conn.execute("SELECT * FROM cash_candidate_events WHERE tenant_id=%s AND company_id=%s AND register_id=%s ORDER BY revision LIMIT %s",(*_scope(ctx),ident,MAX_EVENTS+1)).fetchall()
    if len(rows)>MAX_EVENTS:raise ValueError("Technical candidate chain limit")
    prev=ZERO;state=None
    for rev,row in enumerate(rows,1):
        data=row["payload"]
        if set(data)!={"technical_candidate","register_id","site_id","revision","actor_id","operation_id","shift_id","kind","command","state","result","occurred_at","prev_sha256"} or data["technical_candidate"] is not True or data["register_id"]!=str(ident) or data["site_id"]!=site or data["actor_id"]!=str(row["actor_id"]) or data["operation_id"]!=str(row["operation_id"]) or data["revision"]!=rev or row["revision"]!=rev or data["kind"]!=data["command"]["kind"] or row["prev_sha256"]!=prev or data["prev_sha256"]!=prev or row["event_sha256"]!=_hash(data) or row["request_sha256"]!=_hash([str(ident),rev-1,data["command"],data["actor_id"]]):raise ValueError("Invalid candidate chain")
        if type(data["occurred_at"]) is not str or datetime.fromisoformat(data["occurred_at"]).tzinfo is None:raise ValueError("Invalid candidate event time")
        state,result=step(state,data["command"],data["shift_id"])
        if (state,result)!=(data["state"],data["result"]):raise ValueError("Invalid candidate cash calculation")
        prev=row["event_sha256"]
    return rows,state,prev


def prepare_event(conn,ctx,ident,*,expected_revision,operation_id,command):
    if conn.info.transaction_status!=TransactionStatus.INTRANS:raise RuntimeError("Active caller transaction required")
    ident,op=UUID(str(ident)),UUID(str(operation_id));command=checked_command(command)
    if type(expected_revision) is not int or not 0<=expected_revision<MAX_EVENTS or not ident.int or not op.int:raise ValueError("Invalid technical command identity")
    site=_auth(conn,ctx,ident);fingerprint=_hash([str(ident),expected_revision,command,str(ctx.user_id)])
    with conn.transaction():
        lock_scope(conn,ctx)
        rows,state,prev=_chain(conn,ctx,ident,site)
        replay=conn.execute("SELECT register_id,actor_id,request_sha256,payload,event_sha256 FROM cash_candidate_events WHERE tenant_id=%s AND company_id=%s AND operation_id=%s",(*_scope(ctx),op)).fetchone()
        if replay:
            if str(replay["register_id"])!=str(ident) or str(replay["actor_id"])!=str(ctx.user_id) or replay["request_sha256"]!=fingerprint:raise ValueError("Operation reused")
            return {**replay["payload"],"event_sha256":replay["event_sha256"]}
        if len(rows)!=expected_revision:raise ValueError("Technical cash revision changed")
        shift=str(uuid4()) if command["kind"]=="opening" else state["shift_id"] if state else None
        state,result=step(state,command,shift)
        when=conn.execute("SELECT clock_timestamp() AS t").fetchone()["t"].isoformat()
        payload={"technical_candidate":True,"register_id":str(ident),"site_id":site,"revision":expected_revision+1,"actor_id":str(ctx.user_id),"operation_id":str(op),"shift_id":shift,"kind":command["kind"],"command":command,"state":state,"result":result,"occurred_at":when,"prev_sha256":prev}
        digest=_hash(payload)
        conn.execute("""INSERT INTO cash_candidate_events(tenant_id,company_id,register_id,revision,operation_id,actor_id,prev_sha256,event_sha256,request_sha256,payload) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",(*_scope(ctx),ident,expected_revision+1,op,ctx.user_id,prev,digest,fingerprint,Jsonb(payload)))
        return {**payload,"event_sha256":digest}
