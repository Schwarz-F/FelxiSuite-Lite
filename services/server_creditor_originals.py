"""Exact, validated PDF proof adapter for the existing native attachment dialog."""
from datetime import datetime
from hashlib import sha256
from uuid import UUID
import base64
from services.server_client import ServerError,PreparedAttachment,MAX_ATTACHMENT,attachment_basename
from services.server_creditor_invoice_drafts import allowed as creditor_allowed


def allowed(client,session,write=False):
    return creditor_allowed(client,session,write=write) and "creditor_invoice_original_proofs" in client.features


class CreditorOriginalsClient:
    def __init__(self,client,session,selection):
        if not allowed(client,session) or selection.get("status")!="creditor_invoice_draft" or selection.get("beleg_richtung")!="eingang" or type(selection.get("revision")) is not int or selection["revision"]<1:raise PermissionError("Originalbelege nicht freigegeben.")
        self.client,self.session=client,session
        self.ident=str(UUID(selection["id"]));self.revision=selection["revision"]

    def attachments_allowed(self,session,action):
        return session is self.session and allowed(self.client,session,write=action=="write")

    def _route(self,session,order_id,action):
        if not self.attachments_allowed(session,action) or str(UUID(order_id))!=self.ident:raise ServerError("Originalbelege nicht freigegeben.",403)
        return "/creditor-invoice-drafts/"+self.ident+"/originals",{"If-Match":f'"{self.revision}"'}

    def _scope(self,result):
        if type(result) is not dict or (result.get("tenant_id"),result.get("company_id"),result.get("draft_id"),result.get("revision"))!=(self.session.tenant_id,self.session.company_id,self.ident,self.revision) or type(result["revision"]) is not int:raise ValueError

    def _metadata(self,item):
        if type(item) is not dict or set(item)!={"id","draft_revision","filename","size","sha256","attached_at"}:raise ValueError
        meta=self.client._attachment_meta(item)
        if UUID(meta["id"]).version!=4 or not meta["filename"].lower().endswith(".pdf") or type(item["draft_revision"]) is not int or not 1<=item["draft_revision"]<=self.revision:raise ValueError
        if datetime.fromisoformat(meta["attached_at"]).tzinfo is None:raise ValueError
        return {**meta,"draft_revision":item["draft_revision"]}

    def list_attachments(self,session,order_id):
        path,headers=self._route(session,order_id,"read")
        result=self.client._request("GET",path,session=session,headers=headers)
        try:
            self._scope(result)
            if set(result)!={"tenant_id","company_id","draft_id","revision","items"} or type(result["items"]) is not list or len(result["items"])>20:raise ValueError
            items=[self._metadata(x) for x in result["items"]]
            if len({x["id"] for x in items})!=len(items):raise ValueError
            return self.revision,items
        except (ValueError,TypeError,KeyError,AttributeError,ServerError):raise ServerError("Originalbelege nicht eindeutig verifiziert.") from None

    def upload_attachment(self,session,order_id,revision,prepared):
        path,headers=self._route(session,order_id,"write")
        if type(revision) is not int or revision!=self.revision or not isinstance(prepared,PreparedAttachment):raise ServerError("Ungültige Originalbelegrevision.")
        if prepared.size!=len(prepared.content) or not 1<=prepared.size<=MAX_ATTACHMENT or prepared.digest!=sha256(prepared.content).hexdigest() or not prepared.filename.lower().endswith(".pdf") or not prepared.content.startswith(b"%PDF-"):raise ServerError("Nur ausdrücklich ausgewählte PDF-Originale sind zulässig.")
        payload={"id":str(UUID(prepared.id)),"filename":attachment_basename(prepared.filename),"size":prepared.size,"sha256":prepared.digest,"content_base64":base64.b64encode(prepared.content).decode("ascii")}
        result=self.client._request("POST",path,session=session,payload=payload,headers={**headers,"Idempotency-Key":str(UUID(prepared.key))},timeout_seconds=15)
        try:
            self._scope(result)
            if set(result)!={"tenant_id","company_id","draft_id","revision","id","attachment"} or result["id"]!=prepared.id:raise ValueError
            m=self._metadata(result["attachment"])
            if (m["id"],m["filename"],m["size"],m["sha256"],m["draft_revision"])!=(prepared.id,prepared.filename,prepared.size,prepared.digest,self.revision):raise ValueError
            return self.revision,m
        except (ValueError,TypeError,KeyError,AttributeError,ServerError):raise ServerError("Originalbeleg nicht eindeutig bestätigt.",uncertain=True) from None

    def download_attachment(self,session,order_id,metadata):
        path,headers=self._route(session,order_id,"read")
        try:m=self._metadata(metadata)
        except (ValueError,TypeError,KeyError,AttributeError,ServerError):raise ServerError("Originalbeleg-Metadaten ungültig.") from None
        result=self.client._request("GET",path+"/"+m["id"],session=session,headers=headers,binary="attachment-proof")
        if type(result) is not tuple or len(result)!=2:raise ServerError("Originalbelegantwort ungültig.")
        data,h=result
        if (type(data) is not bytes or type(h) is not dict or len(data)!=m["size"] or not data.startswith(b"%PDF-") or sha256(data).hexdigest()!=m["sha256"]
            or h.get("X-Attachment-SHA256")!=m["sha256"] or h.get("Content-Type","").split(";",1)[0].strip().lower()!="application/octet-stream" or "no-store" not in h.get("Cache-Control","").lower()
            or (h.get("X-Tenant-Id"),h.get("X-Company-Id"),h.get("X-Draft-Id"),h.get("X-Proof-Id"),h.get("X-Proof-Revision"),h.get("ETag"))!=(self.session.tenant_id,self.session.company_id,self.ident,m["id"],str(m["draft_revision"]),headers["If-Match"])):raise ServerError("Originalbeleg-Prüfung fehlgeschlagen. Nichts gespeichert.")
        return data
