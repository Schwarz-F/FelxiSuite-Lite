"""Strict central design client; server scopes and revisions, never local profiles."""
from copy import deepcopy
from uuid import UUID,uuid4
import re
from server.portable_design import validate_design,design_hash,TYPE_CODES,type_codes
from services.server_client import ServerError

DESIGN_CAP_HEADERS={"X-Sortware-Design-Registry":"extended-v1"}


def allowed(client,session,write=False):
    return bool(session and not session.expired and "document_design_registry" in client.features
                and session.allowed("company-profile","write" if write else "read")
                and session.allowed("order-drafts","read"))


class DesignRegistry:
    def __init__(self,client,session):
        self.client,self.session=client,session

    def _check(self,write=False):
        if not allowed(self.client,self.session,write):
            raise ServerError("Zentrale Vorlagen nicht freigegeben.",403)

    def _scope(self,d):
        if type(d) is not dict or (d.get("tenant_id"),d.get("company_id"))!=(self.session.tenant_id,self.session.company_id):
            raise ValueError("Abweichende Unternehmensdaten.")

    def _design(self,d,*,spec=False):
        self._scope(d)
        if set(d)!=({"tenant_id","company_id","id","revision","kind","name","sha256"}|({"spec"} if spec else set())):
            raise ValueError("Ungültige Vorlage.")
        if str(UUID(d["id"]))!=d["id"] or type(d["revision"]) is not int or not 1<=d["revision"]<=1000:
            raise ValueError("Ungültige Vorlagenrevision.")
        if d["kind"] not in ("template","output") or type(d["name"]) is not str or not d["name"].strip() or len(d["name"])>160 or not re.fullmatch(r"[a-f0-9]{64}",d["sha256"]):
            raise ValueError("Ungültige Vorlagendaten.")
        if spec:
            clean=validate_design(d["spec"],d["kind"])
            if clean["name"]!=d["name"] or design_hash(clean)!=d["sha256"]:raise ValueError("Vorlagenhash abweichend.")
        return deepcopy(d)

    def _binding(self,d):
        self._scope(d)
        if set(d)!={"tenant_id","company_id","code","revision","data"} or d["code"] not in TYPE_CODES or type(d["revision"]) is not int or not 0<=d["revision"]<=1000:
            raise ValueError("Ungültige Dokumenttypzuordnung.")
        data=d["data"]
        if d["revision"]==0:
            if data is not None:raise ValueError("Ungültige leere Zuordnung.")
        else:
            if type(data) is not dict or set(data)!={"template_id","template_revision","output_id","output_revision","prefix","width","period"}:raise ValueError("Ungültige Zuordnung.")
            for role in ("template","output"):
                if str(UUID(data[role+"_id"]))!=data[role+"_id"] or type(data[role+"_revision"]) is not int or not 1<=data[role+"_revision"]<=1000:raise ValueError("Ungültige referenzierte Revision.")
            if type(data["width"]) is not int or not 3<=data["width"]<=8 or not re.fullmatch(r"[A-Z][A-Z0-9_-]{0,15}",data["prefix"]) or data["prefix"]=="BEST" or data["period"] not in ("year","month"):
                raise ValueError("Ungültige Nummernkonfiguration.")
        return deepcopy(d)

    def catalog(self):
        self._check()
        templates=self.client._request("GET","/document-designs",session=self.session,headers=DESIGN_CAP_HEADERS)
        bindings=self.client._request("GET","/document-type-designs",session=self.session,headers=DESIGN_CAP_HEADERS)
        try:
            for d in (templates,bindings):
                self._scope(d)
                if set(d)!={"tenant_id","company_id","items"} or type(d["items"]) is not list:raise ValueError
            items=[self._design(d) for d in templates["items"]]
            links=[self._binding(d) for d in bindings["items"]]
            if len(items)>100 or len({d["id"] for d in items})!=len(items) or {d["code"] for d in links}!=set(type_codes("contract_draft_preview" in self.client.features,"travel_draft_preview" in self.client.features,"creditor_invoice_draft_preview" in self.client.features)) or len(links)!=len(type_codes("contract_draft_preview" in self.client.features,"travel_draft_preview" in self.client.features,"creditor_invoice_draft_preview" in self.client.features)):raise ValueError
            return items,links
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Zentraler Vorlagenbestand nicht eindeutig verifiziert.") from None

    def get(self,ident,revision=None):
        self._check()
        ident=str(UUID(ident))
        raw=self.client._request("GET","/document-designs/"+ident,session=self.session,params={"revision":revision} if revision else None,headers=DESIGN_CAP_HEADERS)
        try:
            data=self._design(raw,spec=True)
            if data["id"]!=ident or revision is not None and data["revision"]!=revision:raise ValueError
            return data
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Vorlage nicht eindeutig verifiziert.") from None

    def save(self,ident,revision,kind,spec,operation):
        self._check(True)
        ident=str(UUID(ident))
        clean=validate_design(spec,kind)
        data=self.client._request("PUT","/document-designs/"+ident,session=self.session,payload={"kind":kind,"spec":clean},
                                  headers={**DESIGN_CAP_HEADERS,"If-Match":f'"{revision}"',"Idempotency-Key":str(UUID(operation))})
        try:
            data=self._design(data,spec=True)
            if data["id"]!=ident or data["kind"]!=kind or data["spec"]!=clean or data["revision"] not in (revision,revision+1):raise ValueError
            return data
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Vorlagenspeicherung nicht eindeutig bestätigt.",uncertain=True) from None

    def assign(self,code,revision,data,operation):
        self._check(True)
        if code not in type_codes("contract_draft_preview" in self.client.features,"travel_draft_preview" in self.client.features,"creditor_invoice_draft_preview" in self.client.features):raise ValueError("Unbekannter Dokumenttyp.")
        data=deepcopy(data)
        reply=self.client._request("PUT","/document-type-designs/"+code,session=self.session,payload=data,
                                headers={**DESIGN_CAP_HEADERS,"If-Match":f'"{revision}"',"Idempotency-Key":str(UUID(operation))})
        try:
            link=self._binding(reply)
            if link["code"]!=code or link["data"]!=data or link["revision"] not in (revision,revision+1):raise ValueError
            return link
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Zuordnung nicht eindeutig bestätigt.",uncertain=True) from None

    def resolved(self,code):
        self._check()
        if code not in type_codes("contract_draft_preview" in self.client.features,"travel_draft_preview" in self.client.features,"creditor_invoice_draft_preview" in self.client.features):raise ValueError("Unbekannter Dokumenttyp.")
        data=self.client._request("GET","/document-type-designs/"+code+"/resolved",session=self.session,headers=DESIGN_CAP_HEADERS)
        try:
            self._scope(data)
            if set(data)!={"tenant_id","company_id","binding","template","output"}:raise ValueError
            binding=self._binding(data["binding"])
            if binding["code"]!=code:raise ValueError
            if binding["revision"]==0:
                if data["template"] is not None or data["output"] is not None:raise ValueError
                return None
            for role in ("template","output"):
                item=self._design(data[role],spec=True)
                b=binding["data"]
                if item["id"]!=b[role+"_id"] or item["revision"]!=b[role+"_revision"] or item["kind"]!=role:raise ValueError
            return deepcopy(data)
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Zentrale Dokumentvorlage nicht eindeutig verifiziert.") from None
