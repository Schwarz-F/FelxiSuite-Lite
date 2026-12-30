"""Strict client for explicit unissued linked invoice drafts."""
from uuid import UUID
from dataclasses import dataclass
from hashlib import sha256
from core.travel_contract_invoice_fields import checked_command,checked_snapshot,command_from_snapshot
from core.travel_contract_draft_fields import plan_hash
from services.server_client import ServerError,DraftPreview
from services.server_travel_contract_drafts import TravelContractDraftsClient,allowed as link_allowed


def allowed(client,session,write=False):
    return "travel_contract_invoice_drafts" in client.features and link_allowed(client,session,write=write) and client.standalone_invoice_allowed(session,write=write)


def preview_allowed(client,session):
    return allowed(client,session) and "travel_contract_invoice_draft_preview" in client.features


@dataclass(frozen=True)
class LinkedInvoicePreview(DraftPreview):
    kind:str="Rechnung"
    parent_id:str=""
    parent_revision:int=1


class TravelContractInvoicesClient:
    def __init__(self,client,session):
        if not allowed(client,session):raise PermissionError("Verknüpfte Rechnungsentwürfe nicht freigegeben.")
        self.client,self.session=client,session

    def _checked(self,row):
        if type(row) is not dict or set(row)!={"tenant_id","company_id","id","revision","data"} or (row["tenant_id"],row["company_id"])!=(self.session.tenant_id,self.session.company_id) or str(UUID(row["id"]))!=row["id"] or UUID(row["id"]).version!=4 or type(row["revision"]) is not int or row["revision"]<1:raise ValueError("Invalid travel scope or identity")
        checked_snapshot(row["data"]);return row

    def list(self):
        if not allowed(self.client,self.session):raise ServerError("Verknüpfte Rechnungsentwürfe nicht freigegeben.",403)
        try:
            records=[];last=None
            for _ in range(500):
                params={"limit":2};
                if last is not None:params["after"]=last
                result=self.client._request("GET","/travel-contract-invoice-drafts",session=self.session,params=params)
                if type(result) is not dict or set(result)!={"tenant_id","company_id","items","next_cursor"} or (result["tenant_id"],result["company_id"])!=(self.session.tenant_id,self.session.company_id) or type(result["items"]) is not list or len(result["items"])>2:raise ValueError
                rows=[self._checked(r) for r in result["items"]]
                for row in rows:
                    if last is not None and UUID(row["id"])<=UUID(last):raise ValueError
                    last=row["id"];records.append(row)
                if result["next_cursor"] is None:return records
                if not rows or result["next_cursor"]!=last:raise ValueError
            raise ValueError
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Verknüpfte Rechnungsentwurfsliste unvollständig oder ungültig.") from None

    def read(self,ident):
        if not allowed(self.client,self.session):raise ServerError("Verknüpfte Rechnungsentwürfe nicht freigegeben.",403)
        ident=str(UUID(ident));result=self.client._request("GET","/travel-contract-invoice-drafts/"+ident,session=self.session)
        try:
            row=self._checked(result)
            if row["id"]!=ident:raise ValueError
            return row
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Serverantwort für Verknüpfter Rechnungsentwurf ungültig.") from None

    def save(self,ident,revision,raw,operation,expected_contract_sha256=None):
        if not allowed(self.client,self.session,write=True):raise ServerError("Verknüpfter Rechnungsentwurf nicht zum Speichern freigegeben.",403)
        ident,operation=str(UUID(ident)),str(UUID(operation));command=checked_command(raw)
        if UUID(ident).version!=4 or UUID(operation).version!=4 or type(revision) is not int or not 0<=revision<2**63-1:raise ValueError("Invalid linked invoice revision/operation")
        result=self.client._request("PUT","/travel-contract-invoice-drafts/"+ident,session=self.session,payload={"data":command},headers={"If-Match":f'"{revision}"',"Idempotency-Key":operation})
        try:
            row=self._checked(result)
            if row["id"]!=ident or row["revision"]!=revision+1 or command_from_snapshot(row["data"])!=command or (expected_contract_sha256 is not None and row["data"]["source_contract_sha256"]!=expected_contract_sha256):raise ValueError
            return row
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Verknüpfter Rechnungsentwurf nicht eindeutig bestätigt.",uncertain=True) from None

    def source(self,selected):
        if not allowed(self.client,self.session):raise ServerError("Verknüpfte Rechnungsentwürfe nicht freigegeben.",403)
        if selected.get("status")!="travel_contract_draft" or selected.get("kind")!="Vertrag" or selected.get("typ")!="Reisevertrag" or type(selected.get("revision")) is not int:raise ValueError("Gespeicherten Reisevertragsentwurf auswählen.")
        ident=str(UUID(selected["id"]));ref={"id":ident,"revision":selected["revision"]}
        contract=TravelContractDraftsClient(self.client,self.session).read(ident)
        if contract["revision"]!=ref["revision"]:raise ServerError("Reisevertragsentwurf geändert.",412)
        data=contract["data"]
        result=self.client._request("GET","/travel-contract-invoice-drafts/source/"+ident,session=self.session,headers={"If-Match":f'"{ref["revision"]}"'})
        try:
            if type(result) is not dict or set(result)!={"tenant_id","company_id","source_contract","source_contract_sha256","ready","missing","existing_id"} or (result["tenant_id"],result["company_id"],result["source_contract"],result["source_contract_sha256"])!=(self.session.tenant_id,self.session.company_id,ref,plan_hash(data)) or type(result["ready"]) is not bool or type(result["missing"]) is not list:
                raise ValueError
            approved={"Reiseplanung wurde geändert; neuen Reisevertragsentwurf vorbereiten","Kundenstammdaten in der Reiseplanung aktualisieren","Firmenprofil in der Reiseplanung aktualisieren"}
            if any(type(m) is not str or m not in approved for m in result["missing"]) or len(set(result["missing"]))!=len(result["missing"]) or result["ready"]!=(not result["missing"]):raise ValueError
            if result["existing_id"] is not None:
                if type(result["existing_id"]) is not str or UUID(result["existing_id"]).version!=4 or str(UUID(result["existing_id"]))!=result["existing_id"]:raise ValueError
                existing=self.read(result["existing_id"])
                if existing["data"]["source_contract"]!=ref or existing["data"]["source_contract_sha256"]!=plan_hash(data):raise ValueError
            return {**result,"contract":contract}
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Verknüpfte Rechnungsquelle nicht eindeutig verifiziert.") from None


    def preview(self,row):
        if not preview_allowed(self.client,self.session):raise ServerError("Zentrale Reisevertrags-Rechnungsvorschau nicht freigegeben.",403)
        from services.server_document_design import DesignRegistry
        row=self._checked(row);data=row["data"];source=data["source_contract"]
        resolved=DesignRegistry(self.client,self.session).resolved("invoice")
        if resolved is None:raise ServerError("Keine zentrale Rechnungsvorlage und kein Ausgabetyp zugeordnet.",409)
        result=self.client._request("GET","/travel-contract-invoice-drafts/"+row["id"]+"/preview",session=self.session,headers={"If-Match":f'"{row["revision"]}"'},binary="preview")
        if type(result) is not tuple or len(result)!=2:raise ServerError("Verknüpfte Rechnungsvorschau nicht eindeutig bestätigt.")
        content,h=result
        if (type(content) is not bytes or not 10<=len(content)<=4*1024*1024 or not content.startswith(b"%PDF-")
            or type(h) is not dict or h.get("Content-Type","").split(";",1)[0].strip().lower()!="application/pdf"
            or h.get("ETag")!=f'"{row["revision"]}"' or h.get("X-Draft-Id")!=row["id"] or h.get("X-Company-Profile-Revision")!=str(data["company_profile_revision"])
            or h.get("X-Content-SHA256")!=sha256(content).hexdigest() or (h.get("X-Tenant-Id"),h.get("X-Company-Id"))!=(self.session.tenant_id,self.session.company_id)
            or h.get("X-Followup-Kind")!="travel_contract_invoice" or h.get("X-Parent-Id")!=source["id"] or h.get("X-Parent-Revision")!=str(source["revision"])
            or h.get("X-Preview-Render")!="central" or h.get("X-Design-Binding-Revision")!=str(resolved["binding"]["revision"])
            or h.get("X-Template-SHA256")!=resolved["template"]["sha256"] or h.get("X-Output-SHA256")!=resolved["output"]["sha256"]
            or any(h.get(k) for k in ("X-Parent-Number","X-Archive-Number","X-Internal-Order-Number")) or "no-store" not in h.get("Cache-Control","").lower()):raise ServerError("Verknüpfte Rechnungsvorschau nicht eindeutig bestätigt.")
        return content

    def preview_selection(self,selected):
        if selected.get("status")!="travel_contract_invoice_draft" or selected.get("kind")!="Rechnung":raise ServerError("Ungültiger verknüpfter Rechnungsentwurf.")
        row=self.read(selected["id"]);data=row["data"];source=data["source_contract"]
        if (row["revision"],source["id"],source["revision"],data["company_profile_revision"],data["totals"]["gross"])!=(selected["revision"],selected["parent_id"],selected["parent_revision"],selected["company_profile_revision"],selected["gross"]):raise ServerError("Verknüpfter Rechnungsentwurf geändert.",412)
        return LinkedInvoicePreview(row["id"],row["revision"],data["company_profile_revision"],self.session.tenant_id,self.session.company_id,self.preview(row),parent_id=source["id"],parent_revision=source["revision"])
