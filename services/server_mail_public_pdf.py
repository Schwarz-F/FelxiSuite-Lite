"""Scoped public Mail-as-PDF command client; no automatic upload or mail access."""
from base64 import b64decode,b64encode
from hashlib import sha256
import re
from services.server_client import ServerError
from services.server_inbox import allowed as inbox_allowed
from services.server_mail_associations import valid_id
from server.mail_public_pdf_render import validate_snapshot,snapshot_sha256,MAX_BYTES

_DIGEST=re.compile(r"[0-9a-f]{64}\Z")


def allowed(client,session,*,write=False):
    return bool(inbox_allowed(client,session) and "central_mail_public_pdf" in client.features and client.attachments_allowed(session,"write")
                and ("*" in session.permissions or ("mail_public_pdf.write" if write else "mail_public_pdf.read") in session.permissions))


class MailPublicPDF:
    def __init__(self,client,session,row,account):
        if not allowed(client,session):raise ServerError("Öffentliche Mail-PDF-Anlagen nicht freigegeben.",403)
        if (type(row) is not dict or type(account) is not dict or row.get("folder")!="INBOX" or not valid_id(row.get("account")) or row["account"]!=account.get("id")
                or type(row.get("_server_revision")) is not int or row["_server_revision"]!=account.get("revision") or not 1<=row["_server_revision"]<2**63
                or any(type(row.get(k)) is not int or not 1<=row[k]<2**32 for k in ("validity","uid"))):raise ValueError("Ungültiger Nachrichtenbezug.")
        self.client,self.session=client,session
        self.params={"sender_revision":row["_server_revision"],"validity":row["validity"],"folder":"INBOX"}
        self.path=f"/mail-inbox/{row['account']}/message/{row['uid']}/public-pdf"
        self.expected={"tenant_id":session.tenant_id,"company_id":session.company_id,"actor_id":session.user["id"],"sender_id":row["account"],**self.params,"uid":row["uid"]}

    def _checked(self,result):
        if (type(result) is not dict or set(result)!=set(self.expected)|{"source_sha256","snapshot_sha256","snapshot","filename","pdf_sha256","pdf_size","content_base64"}
                or any(result[k]!=v or type(result[k]) is not type(v) for k,v in self.expected.items())):raise ValueError("Invalid mail PDF scope")
        if any(type(result[k]) is not str or not _DIGEST.fullmatch(result[k]) for k in ("source_sha256","snapshot_sha256","pdf_sha256")):raise ValueError("Invalid mail PDF digest")
        snapshot=validate_snapshot(result["snapshot"])
        if snapshot_sha256(snapshot)!=result["snapshot_sha256"] or result["filename"]!="E-Mail-Anlage-"+result["pdf_sha256"][:16]+".pdf":raise ValueError("Invalid mail PDF metadata")
        size=result["pdf_size"];encoded=result["content_base64"]
        if type(size) is not int or not 1<=size<=MAX_BYTES or type(encoded) is not str or len(encoded)!=4*((size+2)//3):raise ValueError("Invalid mail PDF size")
        content=b64decode(encoded,validate=True)
        if len(content)!=size or sha256(content).hexdigest()!=result["pdf_sha256"] or not content.startswith(b"%PDF-") or b64encode(content).decode("ascii")!=encoded:raise ValueError("Invalid mail PDF bytes")
        return content

    def preview(self):
        if not allowed(self.client,self.session):raise ServerError("Öffentliche Mail-PDF-Anlagen nicht freigegeben.",403)
        result=self.client._request("GET",self.path,session=self.session,params=self.params)
        try:self._checked(result);return result
        except (ValueError,TypeError,KeyError,AttributeError):raise ServerError("Mail-PDF-Vorschau konnte nicht eindeutig bestätigt werden.") from None

    def preview_bytes(self,preview):return self._checked(preview)

    def attach(self,preview,order_id,revision,attachment_id,operation,*,confirmed_public=False):
        if not allowed(self.client,self.session,write=True):raise ServerError("Öffentliche Mail-PDF-Anlagen nicht zum Bearbeiten freigegeben.",403)
        if confirmed_public is not True:raise ValueError("Öffentliche Anlage ausdrücklich bestätigen.")
        if not all(valid_id(x) for x in (order_id,attachment_id,operation)) or type(revision) is not int or not 1<=revision<2**63-1:raise ValueError("Ungültiger Auftragsentwurf oder Vorgang.")
        self._checked(preview)
        payload={**self.params,"public_intent":True,"order_id":order_id,"attachment_id":attachment_id,**{k:preview[k] for k in ("source_sha256","snapshot_sha256","pdf_sha256","pdf_size")}}
        result=self.client._request("POST",self.path+"/attachment",session=self.session,payload=payload,headers={"If-Match":f'"{revision}"',"Idempotency-Key":operation})
        try:
            if type(result) is not dict or set(result)!={"id","order_id","revision","attachment"} or result["id"]!=attachment_id or result["order_id"]!=order_id or type(result["revision"]) is not int or result["revision"]!=revision+1:raise ValueError
            meta=self.client._attachment_meta(result["attachment"])
            if (meta["id"],meta["filename"],meta["size"],meta["sha256"])!=(attachment_id,preview["filename"],preview["pdf_size"],preview["pdf_sha256"]):raise ValueError
            return result
        except (ValueError,TypeError,KeyError,AttributeError,ServerError):raise ServerError("Mail-PDF-Anlage nicht eindeutig bestätigt. Erneut abrufen.",uncertain=True) from None
