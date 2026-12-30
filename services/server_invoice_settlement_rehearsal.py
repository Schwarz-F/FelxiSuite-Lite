"""Verified client for synthetic-only TESTINV settlement."""
from services.server_invoice_issuance_rehearsal import InvoiceRehearsal,allowed as archive_allowed,NUMBER,_source
from services.server_client import ServerError
from core.invoice_settlement_candidate import MAX_EVENTS,ZERO,canonical_uuid,digest,archive_cents,checked_command,step,request_hash,event_hash
from datetime import datetime
import re


def allowed(client,session,selected):
    return bool(archive_allowed(client,session,write=True) and "invoice_settlement_rehearsal" in client.features and selected and selected.get("kind")=="Rechnung" and selected.get("status") in ("invoice_draft","followup_draft") and type(selected.get("rehearsal_number")) is str and NUMBER.fullmatch(selected["rehearsal_number"]))


class SettlementRehearsal:
    def __init__(self,client,session):self.client,self.session=client,session

    def _base(self,selected):
        if not allowed(self.client,self.session,selected):raise ServerError("Testausgleich nicht freigegeben.",403)
        canonical_uuid(selected["id"])
        rev=selected["revision"]
        if type(rev) is not int or not 1<=rev<2**63:raise ValueError("Invalid archive revision")
        return "/invoice-settlement-rehearsals/"+_source(selected)+"/"+selected["id"],{"If-Match":f'"{rev}"'}

    def _identity(self,selected,meta,state):
        if (state["technical_rehearsal"] is not True or state["financial_effect"] is not False or state["external_payment"] is not False
            or (state["source_kind"],state["archive_id"],state["archive_revision"],state["pdf_sha256"],state["total_cents"])!=(_source(selected),selected["id"],selected["revision"],meta["pdf_sha256"],archive_cents(selected["gross"]))):raise ValueError("Technical settlement identity mismatch")
        digest(state["snapshot_sha256"])

    def _scope(self,r,meta):
        if (r["tenant_id"],r["company_id"],r["evidence_sha256"])!=(self.session.tenant_id,self.session.company_id,meta["evidence_sha256"]):raise ValueError("Technical settlement scope mismatch")

    def _check_event(self,e,selected,meta,snapshot,rev,prev,paid,payments):
        fields={"technical_rehearsal","financial_effect","external_payment","source_kind","archive_id","archive_revision","snapshot_sha256","pdf_sha256","total_cents","revision","operation_id","evidence_id","actor_id","kind","amount_cents","reversal_of","paid_cents","remaining_cents","occurred_at","prev_sha256","request_sha256","event_sha256"}
        if type(e) is not dict or set(e)!=fields:raise ValueError("Invalid settlement event")
        self._identity(selected,meta,e)
        if e["revision"]!=rev or type(e["revision"]) is not int or e["prev_sha256"]!=prev or e["snapshot_sha256"]!=snapshot:raise ValueError("Technical settlement chain mismatch")
        operation=canonical_uuid(e["operation_id"],v4=True);actor=canonical_uuid(e["actor_id"])
        command=checked_command({k:e[k] for k in ("kind","amount_cents","evidence_id","reversal_of")})
        when=e["occurred_at"]
        if type(when) is not str or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z",when):raise ValueError("Invalid event time")
        datetime.strptime(when,"%Y-%m-%dT%H:%M:%S.%fZ")
        fingerprint=request_hash(self.session.tenant_id,self.session.company_id,e["source_kind"],e["archive_id"],e["archive_revision"],snapshot,e["pdf_sha256"],e["total_cents"],rev-1,actor,operation,command)
        paid,payments=step(e["total_cents"],paid,payments,operation,command)
        if type(e["paid_cents"]) is not int or type(e["remaining_cents"]) is not int or (e["paid_cents"],e["remaining_cents"],e["request_sha256"],e["event_sha256"])!=(paid,e["total_cents"]-paid,fingerprint,event_hash(fingerprint,prev,rev,paid,when)):raise ValueError("Invalid settlement receipt")
        return paid,payments

    def _validate_state(self,state,selected,meta):
        fields={"technical_rehearsal","financial_effect","external_payment","source_kind","archive_id","archive_revision","snapshot_sha256","pdf_sha256","total_cents","revision","paid_cents","remaining_cents","last_sha256","events","tenant_id","company_id","evidence_sha256"}
        if type(state) is not dict or set(state)!=fields:raise ValueError("Invalid settlement state")
        self._identity(selected,meta,state);self._scope(state,meta)
        if type(state["revision"]) is not int or not 0<=state["revision"]<=MAX_EVENTS or type(state["events"]) is not list or len(state["events"])!=state["revision"]:raise ValueError("Invalid settlement revision")
        paid=0;payments={};prev=ZERO;used=set()
        for rev,e in enumerate(state["events"],1):
            paid,payments=self._check_event(e,selected,meta,state["snapshot_sha256"],rev,prev,paid,payments)
            if e["operation_id"] in used or e["evidence_id"] in used or e["operation_id"]==e["evidence_id"]:raise ValueError("Technical identity collision")
            used.update((e["operation_id"],e["evidence_id"]));prev=e["event_sha256"]
        if type(state["paid_cents"]) is not int or type(state["remaining_cents"]) is not int or (state["paid_cents"],state["remaining_cents"],state["last_sha256"])!=(paid,state["total_cents"]-paid,prev):raise ValueError("Invalid settlement totals")
        return payments

    def load(self,selected):
        path,h=self._base(selected);meta=InvoiceRehearsal(self.client,self.session).metadata(selected)
        state=self.client._request("GET",path,session=self.session,headers=h,params={k:meta[k] for k in ("pdf_sha256","evidence_sha256")})
        try:self._validate_state(state,selected,meta)
        except (ValueError,TypeError,KeyError,ArithmeticError):raise ServerError("Testausgleichsdaten nicht eindeutig verifiziert.") from None
        return {"metadata":meta,"state":state}

    def reversals(self,selected,proof):
        payments=self._validate_state(proof["state"],selected,proof["metadata"])
        return [(e["operation_id"],payments[e["operation_id"]]) for e in proof["state"]["events"] if e["kind"]=="payment" and payments[e["operation_id"]]>0]

    def append(self,selected,proof,command,key):
        path,h=self._base(selected);meta,state=proof["metadata"],proof["state"]
        try:
            canonical_uuid(key,v4=True);cmd=checked_command(command);payments=self._validate_state(state,selected,meta)
            paid,_=step(state["total_cents"],state["paid_cents"],payments,key,cmd)
        except (ValueError,TypeError,KeyError,ArithmeticError):raise ServerError("Testausgleich unzulässig.") from None
        h["Idempotency-Key"]=key
        r=self.client._request("POST",path,session=self.session,headers=h,payload={**cmd,"expected_revision":state["revision"],"confirmed_rehearsal":True,**{k:meta[k] for k in ("pdf_sha256","evidence_sha256")}})
        try:
            self._scope(r,meta);e={k:v for k,v in r.items() if k not in ("tenant_id","company_id","evidence_sha256")}
            self._check_event(e,selected,meta,state["snapshot_sha256"],state["revision"]+1,state["last_sha256"],state["paid_cents"],payments)
            if e["operation_id"]!=key or e["actor_id"]!=self.session.user["id"] or any(e[k]!=v for k,v in cmd.items()) or e["paid_cents"]!=paid:raise ValueError("Receipt mismatch")
            return r
        except (ValueError,TypeError,KeyError,ArithmeticError):raise ServerError("Testausgleich nicht eindeutig bestätigt. Dieselbe Vorgangs-ID erneut prüfen.",uncertain=True) from None
