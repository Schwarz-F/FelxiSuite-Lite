"""Validated central ordinary contract draft service; no local/issue fallback."""
from uuid import UUID
from hashlib import sha256
from dataclasses import dataclass
from services.server_client import DraftPreview
from core.contract_draft_fields import CONTRACT_CODES
from core.contract_draft_fields import checked_command,checked_snapshot,command_from_snapshot
from services.server_client import ServerError


def allowed(client,session,write=False):
    if not session or session.expired or not session.company_id or "contract_drafts" not in client.features:return False
    try:scope=(str(UUID(session.tenant_id)),str(UUID(session.company_id)))
    except (ValueError,TypeError,AttributeError):return False
    matches=[m for m in session.memberships if (m.get("tenant_id"),m.get("company_id"))==scope]
    if len(matches)!=1 or write and matches[0].get("role") not in ("owner","admin","editor"):return False
    required={"contract_drafts.write" if write else "contract_drafts.read","order_draft.read","company_profile.read","resource.read"}
    if write:required.add("order_draft.write")
    return "*" in session.permissions or required<=set(session.permissions)


@dataclass(frozen=True)
class ContractDraftPreview(DraftPreview):
    kind: str = "Vertrag"


def preview_allowed(client,session):
    return allowed(client,session) and "contract_draft_preview" in client.features


class ContractDraftsClient:
    def __init__(self,client,session):
        if not allowed(client,session):raise PermissionError("Vertragsentwürfe nicht freigegeben.")
        self.client=client;self.session=session

    def _checked(self,row):
        if type(row) is not dict or set(row)!={"tenant_id","company_id","id","revision","data"} or (row["tenant_id"],row["company_id"])!=(self.session.tenant_id,self.session.company_id) or str(UUID(row["id"]))!=row["id"] or not UUID(row["id"]).int or type(row["revision"]) is not int or row["revision"]<1:raise ValueError("Invalid contract scope or identity")
        checked_snapshot(row["data"]);return row

    def list(self):
        if not allowed(self.client,self.session):raise ServerError("Vertragsentwürfe nicht freigegeben.",403)
        try:
            records=[];last=None
            for _ in range(20):
                params={"limit":500};
                if last is not None:params["after"]=last
                result=self.client._request("GET","/contract-drafts",session=self.session,params=params)
                if type(result) is not dict or set(result)!={"tenant_id","company_id","items","next_cursor"} or (result["tenant_id"],result["company_id"])!=(self.session.tenant_id,self.session.company_id) or type(result["items"]) is not list or len(result["items"])>500:raise ValueError
                rows=[self._checked(r) for r in result["items"]]
                for row in rows:
                    if last is not None and UUID(row["id"])<=UUID(last):raise ValueError
                    last=row["id"];records.append(row)
                if result["next_cursor"] is None:return records
                if not rows or result["next_cursor"]!=last:raise ValueError
            raise ValueError
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Vertragsentwurfsliste unvollständig oder ungültig.") from None

    def read(self,ident):
        if not allowed(self.client,self.session):raise ServerError("Vertragsentwürfe nicht freigegeben.",403)
        ident=str(UUID(ident));result=self.client._request("GET","/contract-drafts/"+ident,session=self.session)
        try:
            row=self._checked(result)
            if row["id"]!=ident:raise ValueError
            return row
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Serverantwort für Vertragsentwurf ungültig.") from None

    def save(self,ident,revision,data,key):
        if not allowed(self.client,self.session,write=True):raise ServerError("Vertragsentwürfe nicht zum Bearbeiten freigegeben.",403)
        ident,key=str(UUID(ident)),str(UUID(key));data=checked_command(data)
        if not UUID(ident).int or not UUID(key).int or type(revision) is not int or not 0<=revision<2**63-1:raise ValueError("Invalid contract revision/operation")
        result=self.client._request("PUT","/contract-drafts/"+ident,session=self.session,payload={"data":data},headers={"If-Match":f'"{revision}"',"Idempotency-Key":key})
        try:
            row=self._checked(result)
            if row["id"]!=ident or row["revision"]!=revision+1 or command_from_snapshot(row["data"])!=data:raise ValueError
            return row
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Zentrale Speicherung des Vertragsentwurfs nicht eindeutig bestätigt.",uncertain=True) from None

    def preview(self,selected):
        """Return verified PDF bytes only, from the exact selected and bound revisions."""
        if not allowed(self.client,self.session) or "contract_draft_preview" not in self.client.features:raise ServerError("Zentrale Vertragsvorschau nicht freigegeben.",403)
        from services.server_document_design import DesignRegistry
        row=self._checked(selected);data=row["data"];code=CONTRACT_CODES[data["typ"]]
        resolved=DesignRegistry(self.client,self.session).resolved(code)
        if resolved is None:raise ServerError("Kein zentraler Ausgabetyp und keine Vertragsvorlage zugeordnet.",409)
        result=self.client._request("GET","/contract-drafts/"+row["id"]+"/preview",session=self.session,headers={"If-Match":f'"{row["revision"]}"'},binary="preview")
        if type(result) is not tuple or len(result)!=2:raise ServerError("Vertragsvorschau nicht eindeutig bestaetigt.")
        content,h=result
        if (type(content) is not bytes or not 10<=len(content)<=4*1024*1024 or not content.startswith(b"%PDF-")
            or type(h) is not dict or h.get("Content-Type","").split(";",1)[0].strip().lower()!="application/pdf"
            or h.get("ETag")!=f'"{row["revision"]}"' or h.get("X-Draft-Id")!=row["id"] or h.get("X-Company-Profile-Revision")!=str(data["company_profile_revision"])
            or h.get("X-Content-SHA256")!=sha256(content).hexdigest() or (h.get("X-Tenant-Id"),h.get("X-Company-Id"))!=(self.session.tenant_id,self.session.company_id)
            or h.get("X-Followup-Kind")!=code or h.get("X-Preview-Render")!="central" or h.get("X-Design-Binding-Revision")!=str(resolved["binding"]["revision"])
            or h.get("X-Template-SHA256")!=resolved["template"]["sha256"] or h.get("X-Output-SHA256")!=resolved["output"]["sha256"]
            or any(h.get(k) for k in ("X-Parent-Id","X-Parent-Revision","X-Parent-Number","X-Archive-Number","X-Internal-Order-Number")) or "no-store" not in h.get("Cache-Control","").lower()):
            raise ServerError("Vertragsvorschau nicht eindeutig bestaetigt.")
        return content


    def preview_selection(self,selected):
        if not preview_allowed(self.client,self.session):raise ServerError("Zentrale Vertragsvorschau nicht freigegeben.",403)
        if selected.get("status")!="contract_draft" or selected.get("typ") not in CONTRACT_CODES:raise ServerError("Ungueltige Vertragsauswahl.")
        row=self.read(selected["id"])
        if row["revision"]!=selected["revision"] or row["data"]["typ"]!=selected["typ"]:raise ServerError("Vertragsentwurf wurde geaendert.",412)
        content=self.preview(row)
        return ContractDraftPreview(row["id"],row["revision"],row["data"]["company_profile_revision"],self.session.tenant_id,self.session.company_id,content,row["data"]["typ"])
