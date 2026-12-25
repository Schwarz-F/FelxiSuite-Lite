"""Private outgoing history from the same central context; no mailbox fallback."""
from datetime import datetime
import re
from services.server_client import ServerError
from services.server_confirmation_archive import ConfirmationArchive,allowed as archive_allowed
from services.server_sender_accounts import valid_id

BASE={"operation_id","archive_id","archive_revision","archive_number","created_at","state","from_address","recipient","subject","message_id"}


def allowed(client,session):
    return bool(archive_allowed(client,session) and "confirmation_archive_mail_send" in client.features
                and ("*" in session.permissions or "archive_mail_send.read" in session.permissions))


class MailHistory:
    def __init__(self,client,session):self.client,self.session=client,session

    def _checked(self,raw,*,detail=False):
        if not allowed(self.client,self.session):raise ServerError("Mailhistorie nicht freigegeben.",403)
        if (type(raw) is not dict or set(raw)!={"tenant_id","company_id","actor_id","items"}
            or (raw["tenant_id"],raw["company_id"],raw["actor_id"])!=(self.session.tenant_id,self.session.company_id,self.session.user["id"])
            or type(raw["items"]) is not list or len(raw["items"])>(1 if detail else 100)):
            raise ServerError("Mailhistorie nicht eindeutig verifiziert.")
        seen=set()
        try:
            for row in raw["items"]:
                if (type(row) is not dict or set(row)!=BASE|({"body","pdf_sha256","company_profile_revision","parent_number"} if detail else set())
                    or not valid_id(row["operation_id"]) or not valid_id(row["archive_id"]) or row["operation_id"] in seen
                    or type(row["archive_revision"]) is not int or row["archive_revision"]<1 or row["state"] not in ("accepted","unknown","not_sent")
                    or datetime.fromisoformat(row["created_at"]).tzinfo is None
                    or any(type(row[k]) is not str or len(row[k])>n for k,n in (("archive_number",100),("from_address",320),("recipient",320),("subject",240),("message_id",150)))):
                    raise ValueError
                if detail and (type(row["body"]) is not str or len(row["body"])>20000 or type(row["company_profile_revision"]) is not int
                    or row["company_profile_revision"]<1 or type(row["parent_number"]) is not str or not re.fullmatch(r"[a-f0-9]{64}",row["pdf_sha256"])):
                    raise ValueError
                seen.add(row["operation_id"])
        except (ValueError,TypeError,KeyError):raise ServerError("Mailhistorie ungültig.") from None
        return raw["items"]

    def list(self):
        if not allowed(self.client,self.session):raise ServerError("Mailhistorie nicht freigegeben.",403)
        return self._checked(self.client._request("GET","/mail-dispatches",session=self.session))

    def detail(self,operation):
        if not allowed(self.client,self.session) or not valid_id(operation):raise ServerError("Mailhistorie nicht freigegeben.",403)
        rows=self._checked(self.client._request("GET","/mail-dispatches/"+operation,session=self.session),detail=True)
        if len(rows)!=1 or rows[0]["operation_id"]!=operation:raise ServerError("Mailhistorie nicht verfügbar.")
        return rows[0]

    def preview(self,detail):
        selected={"id":detail["archive_id"],"revision":detail["archive_revision"],"kind":"Bestellbestätigung",
                  "archive_number":detail["archive_number"],"company_profile_revision":detail["company_profile_revision"],"parent_number":detail["parent_number"]}
        result=ConfirmationArchive(self.client,self.session).preview(selected)
        from hashlib import sha256
        if sha256(result.content).hexdigest()!=detail["pdf_sha256"]:raise ServerError("Archiv-PDF gehört nicht zur Mailhistorie.")
        return result
