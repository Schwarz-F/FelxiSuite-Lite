"""Client adapter for the explicit development-only confirmation archive pilot."""
from hashlib import sha256
from dataclasses import dataclass
from uuid import UUID
import re
from services.server_client import ServerError,MAX_ATTACHMENT,DraftPreview


_HASH=re.compile(r"[0-9a-f]{64}\Z")
_NUMBER=re.compile(r"[A-Z][A-Z0-9_-]{0,19}-[0-9]{4}(?:-(?:0[1-9]|1[0-2]))?-[0-9]{2,12}\Z")
_FIELDS={"id","number","draft_revision","binding_revision","pdf_sha256","tenant_id","company_id","status","external_issuance","stock_effect","financial_effect"}


def allowed(client,session,*,write=False):
    return bool(session and not session.expired and "followup_confirmation_archive" in client.features
                and session.allowed("confirmed-orders","read") and session.allowed("order-drafts","read")
                and session.allowed("company-profile","read")
                and (not write or ("*" in session.permissions or "confirmation_archive.write" in session.permissions)
                     and session.allowed("confirmed-orders","write")))


def _selected(selected):
    try:
        ident=str(UUID(selected["id"]));revision=selected["revision"]
        if type(revision) is not int or revision<1 or selected["kind"]!="Bestellbestätigung":raise ValueError
        return ident,revision
    except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Ungültiger Bestätigungsstand.") from None


def _metadata(raw,session,ident,revision,*,binding=None):
    if (type(raw) is not dict or set(raw)!=_FIELDS or raw["id"]!=ident or raw["draft_revision"]!=revision
        or type(raw["draft_revision"]) is not int or raw["tenant_id"]!=session.tenant_id or raw["company_id"]!=session.company_id
        or type(raw["binding_revision"]) is not int or raw["binding_revision"]<1
        or (binding is not None and raw["binding_revision"]!=binding)
        or not isinstance(raw["number"],str) or not _NUMBER.fullmatch(raw["number"])
        or not isinstance(raw["pdf_sha256"],str) or not _HASH.fullmatch(raw["pdf_sha256"])
        or raw["status"]!="archived_internal" or any(raw[k] is not False for k in ("external_issuance","stock_effect","financial_effect"))):
        raise ServerError("Archivstand nicht eindeutig verifiziert.")
    return raw


@dataclass(frozen=True)
class ArchivedConfirmationPreview(DraftPreview):
    number:str
    parent_number:str


class ConfirmationArchive:
    def __init__(self,client,session):self.client=client;self.session=session

    def _path(self,selected,*,write=False):
        if not allowed(self.client,self.session,write=write):raise ServerError("Bestätigungsarchiv nicht freigegeben.",403)
        ident,revision=_selected(selected)
        return ident,revision,"/followup-drafts/"+ident+"/confirmation-archive",{"If-Match":f'"{revision}"'}

    def create(self,selected,preflight,operation_id):
        ident,revision,path,headers=self._path(selected,write=True)
        try:
            op=UUID(str(operation_id))
            if not op.int or preflight["technical_ready"] is not True or preflight["kind"]!="Bestellbestätigung" or preflight["tenant_id"]!=self.session.tenant_id or preflight["company_id"]!=self.session.company_id or preflight["id"]!=ident or preflight["revision"]!=revision:raise ValueError
            data={k:preflight[k] for k in ("binding_revision","template_sha256","output_sha256")}
            if type(data["binding_revision"]) is not int or data["binding_revision"]<1 or any(not isinstance(data[k],str) or not _HASH.fullmatch(data[k]) for k in ("template_sha256","output_sha256")):raise ValueError
            headers["Idempotency-Key"]=str(op)
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Ausgabeprüfung oder Vorgangs-ID ungültig.") from None
        raw=self.client._request("POST",path,session=self.session,payload=data,headers=headers)
        try:return _metadata(raw,self.session,ident,revision,binding=data["binding_revision"])
        except ServerError:raise ServerError("Archivierung nicht eindeutig bestätigt. Dieselbe Vorgangs-ID erneut prüfen.",uncertain=True) from None

    def metadata(self,selected):
        ident,revision,path,headers=self._path(selected)
        return _metadata(self.client._request("GET",path,session=self.session,headers=headers),self.session,ident,revision)

    def pdf(self,selected,metadata):
        ident,revision,path,headers=self._path(selected)
        m=_metadata(metadata,self.session,ident,revision)
        content,h=self.client._request("GET",path+"/pdf",session=self.session,headers=headers,binary="preview")
        if (type(content) is not bytes or not 10<=len(content)<=MAX_ATTACHMENT or not content.startswith(b"%PDF-")
            or sha256(content).hexdigest()!=m["pdf_sha256"] or h.get("X-Content-SHA256")!=m["pdf_sha256"]
            or h.get("Content-Type","").split(";",1)[0].strip().lower()!="application/pdf" or "no-store" not in h.get("Cache-Control","").lower()
            or h.get("ETag")!=f'"{revision}"' or h.get("X-Draft-Id")!=ident or h.get("X-Tenant-Id")!=self.session.tenant_id
            or h.get("X-Company-Id")!=self.session.company_id or h.get("X-Archive-Number")!=m["number"]
            or h.get("X-Design-Binding-Revision")!=str(m["binding_revision"])):
            raise ServerError("Archiv-PDF nicht eindeutig verifiziert.")
        return content

    def preview(self,selected):
        ident,revision=_selected(selected);m=self.metadata(selected)
        if m["number"]!=selected.get("archive_number"):
            raise ServerError("Bestätigungsarchiv wurde zwischenzeitlich geändert.")
        return ArchivedConfirmationPreview(ident,revision,selected["company_profile_revision"],self.session.tenant_id,self.session.company_id,self.pdf(selected,m),m["number"],selected["parent_number"])
