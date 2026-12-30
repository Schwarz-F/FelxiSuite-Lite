"""Closed POS tender proposal persistence; no route or normal runtime rights.

Only synthetic isolated administrative caller transactions. References frozen
private cart and technical cash lifecycle revisions; records synthetic evidence
identities once. No money, cart, stock, till state, document or TSE effect.
"""
from uuid import UUID
from psycopg.pq import TransactionStatus
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from core.cash_cart_prepare import project
from core.cash_cart_snapshot import command_from_snapshot
from core.cash_checkout_candidate import (prepare_checkout,verify_checkout,digest,_keys,_id,_scope as _scope_strings,_int,_COMMAND_KEYS,MAX_REVISION,MAX_TENDERS,MAX_REGISTER_EVENTS)
from server.cash_lifecycle_candidate import _auth as _register_auth,_chain as _register_chain
from server.resources import _scope,lock_scope


_APPROVAL_KEYS={"tenant_id","company_id","id","revision","technical_candidate"}


def _scoped_cart(conn,ctx,revision=None):
    query="SELECT revision,data FROM cash_cart_draft_versions WHERE tenant_id=%s AND company_id=%s AND actor_id=%s"
    args=(*_scope(ctx),ctx.user_id)
    if revision is not None:query+=" AND revision=%s";args+= (revision,)
    row=conn.execute(query+" ORDER BY revision DESC LIMIT 1",args).fetchone()
    if not row:raise ValueError("Technical checkout cart unavailable")
    return {"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"actor_id":str(ctx.user_id),"revision":row["revision"],"data":row["data"],"unbooked":True}


def _catalog(conn,ctx,cart,*,historical=False):
    command=command_from_snapshot(cart["data"])
    if historical:return {row["product_id"]:row["product"] for row in cart["data"]["lines"]}
    ids=sorted({UUID(row["product_id"]) for row in command["lines"]})
    if not ids:return {}
    rows=conn.execute("SELECT id,revision,data FROM resource_records WHERE tenant_id=%s AND company_id=%s AND kind='products' AND id=ANY(%s)",(*_scope(ctx),ids)).fetchall()
    try:return {str(row["id"]):card for row in rows if (card:=project(str(row["id"]),row["revision"],row["data"])) is not None}
    except (ValueError,TypeError,KeyError):raise ValueError("Invalid technical checkout catalog") from None


def _customer(conn,ctx,request,approval,*,historical=False):
    on_account=[t for t in request["tenders"] if type(t) is dict and t.get("kind")=="on_account"]
    if not on_account:
        if approval is not None:raise ValueError("Unexpected technical customer approval")
        return None
    if len(on_account)!=1:raise ValueError("Invalid on-account tender plan")
    _keys(approval,_APPROVAL_KEYS);scope=tuple(map(str,_scope(ctx)))
    ident,revision=_id(approval["id"]),_int(approval["revision"],MAX_REVISION,1)
    if _scope_strings(approval)!=scope or approval["technical_candidate"] is not True or on_account[0].get("customer_id")!=ident or type(on_account[0].get("customer_revision")) is not int or on_account[0]["customer_revision"]!=revision:raise ValueError("Explicit scoped technical customer approval required")
    if not historical:
        row=conn.execute("SELECT revision,data FROM resource_records WHERE tenant_id=%s AND company_id=%s AND kind='customers' AND id=%s",(*_scope(ctx),UUID(ident))).fetchone()
        if not row or row["revision"]!=revision or row["data"].get("archiviert",False) is not False:raise ValueError("Current active customer revision unavailable")
    # The caller's explicitly marked synthetic approval is not a real credit
    # limit or authorization. We do not infer it from any customer data field.
    return {"tenant_id":scope[0],"company_id":scope[1],"id":ident,"revision":revision,"active":True,"on_account_authorized":True}


def _evidence_ids(evidence):
    if type(evidence) is not list or len(evidence)>MAX_TENDERS:raise ValueError("Invalid synthetic evidence list")
    ids=[]
    for entry in evidence:
        if type(entry) is not dict:raise ValueError("Invalid synthetic evidence")
        ids.append(UUID(_id(entry.get("id"),v4=True)))
    if len(set(ids))!=len(ids):raise ValueError("Duplicate synthetic evidence")
    return ids


def _used_evidence(conn,ctx,ids,operation):
    if not ids:return []
    rows=conn.execute("SELECT evidence_id FROM cash_checkout_candidate_evidence WHERE tenant_id=%s AND company_id=%s AND evidence_id=ANY(%s) AND operation_id<>%s",(*_scope(ctx),ids,operation)).fetchall()
    return [str(row["evidence_id"]) for row in rows]


def _check_evidence(conn,ctx,proposal):
    rows=conn.execute("SELECT actor_id,evidence_id,charged_cents FROM cash_checkout_candidate_evidence WHERE tenant_id=%s AND company_id=%s AND operation_id=%s ORDER BY evidence_id",(*_scope(ctx),UUID(proposal["operation_id"]))).fetchall()
    expected=sorted((proposal["actor_id"],t["evidence_id"],t["charged_cents"]) for t in proposal["tenders"] if t["kind"]=="card")
    if sorted((str(row["actor_id"]),str(row["evidence_id"]),row["charged_cents"]) for row in rows)!=expected:raise ValueError("Stored technical evidence differs")


def _register(ctx,ident,site,rows):
    return {"tenant_id":str(ctx.tenant_id),"company_id":str(ctx.company_id),"register_id":str(ident),"site_id":site,"events":[{**row["payload"],"event_sha256":row["event_sha256"]} for row in rows]}


def prepare_candidate(conn,ctx,*,request,card_evidence=None,customer_approval=None):
    """Store one unbooked proposal for the exact current two source heads.

    Cross-transaction duplicate cart revision, register head, operation and
    card evidence conflicts fail closed. Exact retry verifies the frozen
    historical source references; it never re-prices or counts new cash.
    """
    if conn.info.transaction_status!=TransactionStatus.INTRANS:raise RuntimeError("Active caller transaction required")
    _keys(request,_COMMAND_KEYS);scope=tuple(map(str,_scope(ctx)))
    if _scope_strings(request)!=scope or _id(request["actor_id"])!=str(ctx.user_id):raise PermissionError("Scoped technical checkout actor required")
    ident=UUID(_id(request["register_id"]));operation=UUID(_id(request["operation_id"],v4=True));cart_revision=_int(request["cart_revision"],MAX_REVISION,1);register_revision=_int(request["register_revision"],MAX_REGISTER_EVENTS,1)
    if type(request["tenders"]) is not list or len(request["tenders"])>MAX_TENDERS:raise ValueError("Invalid tender plan")
    evidence=[] if card_evidence is None else card_evidence;ids=_evidence_ids(evidence)
    fingerprint=digest({"request":request,"card_evidence":evidence,"customer_approval":customer_approval})
    site=_register_auth(conn,ctx,ident)
    conn.execute("SELECT set_config('sortware.cash_cart_actor',%s,true),set_config('sortware.cash_checkout_actor',%s,true)",(str(ctx.user_id),str(ctx.user_id)))
    try:
        with conn.transaction():
            lock_scope(conn,ctx)
            rows,state,_=_register_chain(conn,ctx,ident,site)
            prior=conn.execute("SELECT * FROM cash_checkout_candidates WHERE tenant_id=%s AND company_id=%s AND operation_id=%s",(*_scope(ctx),operation)).fetchone()
            if prior:
                if str(prior["actor_id"])!=str(ctx.user_id) or str(prior["register_id"])!=str(ident) or prior["cart_revision"]!=cart_revision or prior["register_revision"]!=register_revision or prior["request_sha256"]!=fingerprint or len(rows)<register_revision:raise ValueError("Technical checkout operation reused")
                cart=_scoped_cart(conn,ctx,cart_revision);proposal=prior["payload"]
                if (prior["cart_sha256"],prior["register_event_sha256"],prior["proposal_sha256"])!=(proposal.get("cart_sha256"),proposal.get("register_event_sha256"),proposal.get("proposal_sha256")):raise ValueError("Stored technical checkout bindings changed")
                result=verify_checkout(proposal,cart=cart,catalog=_catalog(conn,ctx,cart,historical=True),register=_register(ctx,ident,site,rows[:register_revision]),request=request,customer=_customer(conn,ctx,request,customer_approval,historical=True),card_evidence=evidence,consumed_card_evidence=_used_evidence(conn,ctx,ids,operation))
                _check_evidence(conn,ctx,result);return result
            cart=_scoped_cart(conn,ctx)
            if len(rows)!=register_revision or cart["revision"]!=cart_revision:raise ValueError("Technical checkout source revision changed")
            if conn.execute("SELECT 1 FROM cash_checkout_candidates WHERE tenant_id=%s AND company_id=%s AND ((actor_id=%s AND cart_revision=%s) OR (register_id=%s AND register_revision=%s))",(*_scope(ctx),ctx.user_id,cart_revision,ident,register_revision)).fetchone():raise ValueError("Technical checkout source already prepared")
            proposal=prepare_checkout(cart=cart,catalog=_catalog(conn,ctx,cart),register=_register(ctx,ident,site,rows),request=request,customer=_customer(conn,ctx,request,customer_approval),card_evidence=evidence,consumed_card_evidence=_used_evidence(conn,ctx,ids,operation))
            conn.execute("INSERT INTO cash_checkout_candidates(tenant_id,company_id,actor_id,operation_id,cart_revision,cart_sha256,register_id,register_revision,register_event_sha256,request_sha256,proposal_sha256,payload) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",(*_scope(ctx),ctx.user_id,operation,cart_revision,proposal["cart_sha256"],ident,register_revision,proposal["register_event_sha256"],fingerprint,proposal["proposal_sha256"],Jsonb(proposal)))
            for tender in proposal["tenders"]:
                if tender["kind"]=="card":conn.execute("INSERT INTO cash_checkout_candidate_evidence(tenant_id,company_id,actor_id,operation_id,evidence_id,charged_cents) VALUES(%s,%s,%s,%s,%s,%s)",(*_scope(ctx),ctx.user_id,operation,UUID(tender["evidence_id"]),tender["charged_cents"]))
            _check_evidence(conn,ctx,proposal);return proposal
    except UniqueViolation:raise ValueError("Technical checkout or evidence conflict") from None
