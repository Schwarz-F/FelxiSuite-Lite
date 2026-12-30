"""Validated central creditor invoice draft service; no local/issue fallback."""
from uuid import UUID
from hashlib import sha256
from dataclasses import dataclass
from services.server_client import DraftPreview
from core.creditor_invoice_fields import checked_command,checked_snapshot,command_from_snapshot
from services.server_client import ServerError


def allowed(client,session,write=False):
    if not session or session.expired or not session.company_id or "creditor_invoice_drafts" not in client.features:return False
    try:scope=(str(UUID(session.tenant_id)),str(UUID(session.company_id)))
    except (ValueError,TypeError,AttributeError):return False
    matches=[m for m in session.memberships if (m.get("tenant_id"),m.get("company_id"))==scope]
    if len(matches)!=1 or write and matches[0].get("role") not in ("owner","admin","editor"):return False
    required={"creditor_invoice_drafts.write" if write else "creditor_invoice_drafts.read","order_draft.read","company_profile.read","resource.read"}
    if write:required.add("order_draft.write")
    return "*" in session.permissions or required<=set(session.permissions)


@dataclass(frozen=True)
class CreditorDraftPreview(DraftPreview):
    kind: str = "Eingangsrechnung"


def preview_allowed(client,session):
    return allowed(client,session) and "creditor_invoice_draft_preview" in client.features


class CreditorInvoiceDraftsClient:
    def __init__(self,client,session):
        if not allowed(client,session):raise PermissionError("Eingangsrechnungsentwürfe nicht freigegeben.")
        self.client=client;self.session=session

    def _checked(self,row):
        if type(row) is not dict or set(row)!={"tenant_id","company_id","id","revision","data"} or (row["tenant_id"],row["company_id"])!=(self.session.tenant_id,self.session.company_id) or str(UUID(row["id"]))!=row["id"] or not UUID(row["id"]).int or type(row["revision"]) is not int or row["revision"]<1:raise ValueError("Invalid creditor invoice scope or identity")
        checked_snapshot(row["data"])
        source=row["data"]["supplier_source"]
        if source["source_kind"]=="company-profile" and source["source_id"]!=self.session.company_id:raise ValueError("Invalid supplier company scope")
        if source["source_kind"]!="suppliers" and "creditor_invoice_virtual_sources" not in self.client.features:raise ValueError("Virtual supplier source not enabled")
        return row

    def list(self):
        if not allowed(self.client,self.session):raise ServerError("Eingangsrechnungsentwürfe nicht freigegeben.",403)
        try:
            records=[];last=None
            for _ in range(20):
                params={"limit":500};
                if last is not None:params["after"]=last
                result=self.client._request("GET","/creditor-invoice-drafts",session=self.session,params=params)
                if type(result) is not dict or set(result)!={"tenant_id","company_id","items","next_cursor"} or (result["tenant_id"],result["company_id"])!=(self.session.tenant_id,self.session.company_id) or type(result["items"]) is not list or len(result["items"])>500:raise ValueError
                rows=[self._checked(r) for r in result["items"]]
                for row in rows:
                    if last is not None and UUID(row["id"])<=UUID(last):raise ValueError
                    last=row["id"];records.append(row)
                if result["next_cursor"] is None:return records
                if not rows or result["next_cursor"]!=last:raise ValueError
            raise ValueError
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Eingangsrechnungsentwurfsliste unvollständig oder ungültig.") from None

    def read(self,ident):
        if not allowed(self.client,self.session):raise ServerError("Eingangsrechnungsentwürfe nicht freigegeben.",403)
        ident=str(UUID(ident));result=self.client._request("GET","/creditor-invoice-drafts/"+ident,session=self.session)
        try:
            row=self._checked(result)
            if row["id"]!=ident:raise ValueError
            return row
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Serverantwort für Eingangsrechnungsentwurf ungültig.") from None

    def save(self,ident,revision,data,key):
        if not allowed(self.client,self.session,write=True):raise ServerError("Eingangsrechnungsentwürfe nicht zum Bearbeiten freigegeben.",403)
        ident,key=str(UUID(ident)),str(UUID(key));data=checked_command(data)
        if data["supplier_source"]["source_kind"]!="suppliers" and "creditor_invoice_virtual_sources" not in self.client.features:raise ServerError("Virtuelle Lieferantenquelle nicht freigegeben.",403)
        if not UUID(ident).int or not UUID(key).int or type(revision) is not int or not 0<=revision<2**63-1:raise ValueError("Invalid creditor invoice revision/operation")
        result=self.client._request("PUT","/creditor-invoice-drafts/"+ident,session=self.session,payload={"data":data},headers={"If-Match":f'"{revision}"',"Idempotency-Key":key})
        try:
            row=self._checked(result)
            if row["id"]!=ident or row["revision"]!=revision+1 or command_from_snapshot(row["data"])!=data:raise ValueError
            return row
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Zentrale Speicherung des Eingangsrechnungsentwurfs nicht eindeutig bestätigt.",uncertain=True) from None


    def preview(self,selected):
        """Return verified PDF bytes only, from the exact selected and bound revisions."""
        if not allowed(self.client,self.session) or "creditor_invoice_draft_preview" not in self.client.features:raise ServerError("Zentrale Eingangsrechnungsvorschau nicht freigegeben.",403)
        from services.server_document_design import DesignRegistry
        row=self._checked(selected);data=row["data"];code="creditor_invoice"
        resolved=DesignRegistry(self.client,self.session).resolved(code)
        if resolved is None:raise ServerError("Kein zentraler Ausgabetyp und keine Eingangsrechnungsvorlage zugeordnet.",409)
        result=self.client._request("GET","/creditor-invoice-drafts/"+row["id"]+"/preview",session=self.session,headers={"If-Match":f'"{row["revision"]}"'},binary="preview")
        if type(result) is not tuple or len(result)!=2:raise ServerError("Eingangsrechnungsvorschau nicht eindeutig bestaetigt.")
        content,h=result
        if (type(content) is not bytes or not 10<=len(content)<=4*1024*1024 or not content.startswith(b"%PDF-")
            or type(h) is not dict or h.get("Content-Type","").split(";",1)[0].strip().lower()!="application/pdf"
            or h.get("ETag")!=f'"{row["revision"]}"' or h.get("X-Draft-Id")!=row["id"] or h.get("X-Company-Profile-Revision")!=str(data["company_profile_revision"])
            or h.get("X-Content-SHA256")!=sha256(content).hexdigest() or (h.get("X-Tenant-Id"),h.get("X-Company-Id"))!=(self.session.tenant_id,self.session.company_id)
            or h.get("X-Followup-Kind")!=code or h.get("X-Preview-Render")!="central" or h.get("X-Design-Binding-Revision")!=str(resolved["binding"]["revision"])
            or h.get("X-Template-SHA256")!=resolved["template"]["sha256"] or h.get("X-Output-SHA256")!=resolved["output"]["sha256"]
            or any(h.get(k) for k in ("X-Parent-Id","X-Parent-Revision","X-Parent-Number","X-Archive-Number","X-Internal-Order-Number")) or "no-store" not in h.get("Cache-Control","").lower()):
            raise ServerError("Eingangsrechnungsvorschau nicht eindeutig bestaetigt.")
        return content


    def preview_selection(self,selected):
        if not preview_allowed(self.client,self.session):raise ServerError("Zentrale Eingangsrechnungsvorschau nicht freigegeben.",403)
        if selected.get("status")!="creditor_invoice_draft" or selected.get("kind")!="Rechnung":raise ServerError("Ungültige Eingangsrechnungsauswahl.")
        row=self.read(selected["id"])
        if row["revision"]!=selected["revision"] or row["data"]["beleg_richtung"]!="eingang" or selected.get("beleg_richtung")!="eingang" or any(selected.get(k)!=row["data"]["supplier_source"][k] for k in ("source_kind","source_id")):raise ServerError("Eingangsrechnungsentwurf wurde geändert.",412)
        content=self.preview(row)
        return CreditorDraftPreview(row["id"],row["revision"],row["data"]["company_profile_revision"],self.session.tenant_id,self.session.company_id,content,"Eingangsrechnung")
