"""Scoped server mail preparation and explicit archive delivery; no local accounts."""
from hashlib import sha256
import json
from datetime import datetime
from uuid import UUID
from services.server_confirmation_archive import ConfirmationArchive,allowed as archive_allowed
from services.server_client import ServerError
from services.server_sender_accounts import checked_binding,checked_items,valid_id


def allowed(client,session):
    return archive_allowed(client,session) and session.allowed("customers","read") and "confirmation_archive_mail_draft" in client.features and (
        "*" in session.permissions or "archive_mail_draft.write" in session.permissions)


class ConfirmationMailDraft:
    def __init__(self,client,session):
        self.client,self.session=client,session
        self.archive=ConfirmationArchive(client,session)

    def _path(self,selected):
        if not allowed(self.client,self.session):raise ServerError("Zentraler Mailentwurf nicht freigegeben.",403)
        ident,revision,path,headers=self.archive._path(selected)
        return path+"/mail-draft",headers

    def _checked(self,raw,selected,meta):
        expected={"tenant_id":self.session.tenant_id,"company_id":self.session.company_id,
                  "actor_id":self.session.user["id"],"archive_id":selected["id"],
                  "archive_revision":selected["revision"],"archive_number":selected["archive_number"],
                  "pdf_sha256":meta["pdf_sha256"]}
        extras={"sender","sender_options"} if "central_sender_accounts" in self.client.features else set()
        pilot="confirmation_archive_mail_send" in self.client.features
        extra_delivery={"draft_sha256","delivery"} if pilot else set()
        if (type(raw) is not dict or set(raw)!=set(expected)|{"mail_revision","data","status","send_enabled"}|extras|extra_delivery
            or any(raw.get(k)!=v for k,v in expected.items()) or type(raw["send_enabled"]) is not bool
            or raw["status"]!=("mail_preparation" if pilot else "draft_only") or (not pilot and raw["send_enabled"])
            or type(raw["archive_revision"]) is not int or type(raw["mail_revision"]) is not int or raw["mail_revision"]<0
            or type(raw["data"]) is not dict or set(raw["data"])!={"recipient","subject","body"}
            or any(type(raw["data"][k]) is not str or len(raw["data"][k])>n for k,n in (("recipient",320),("subject",240),("body",20000)))):
            raise ServerError("Zentraler Mailentwurf nicht eindeutig verifiziert.")
        if extras:
            if not checked_binding(raw["sender"]):raise ServerError("Absenderbindung nicht eindeutig verifiziert.")
            checked_items(raw["sender_options"],active_only=True)
        if pilot:self._checked_delivery(raw)
        return raw

    @staticmethod
    def _checked_delivery(raw):
        intent={k:raw[k] for k in ("archive_id","archive_revision","pdf_sha256","mail_revision","sender","data")}
        digest=sha256(json.dumps(intent,ensure_ascii=False,separators=(",",":"),sort_keys=True,allow_nan=False).encode("utf-8")).hexdigest()
        delivery=raw["delivery"]
        if raw["draft_sha256"]!=digest or type(delivery) is not dict or set(delivery)!={"blocked","attempts"} or delivery["blocked"] not in (None,"accepted","unknown"):
            raise ServerError("Versandstand nicht eindeutig verifiziert.")
        rows=delivery["attempts"]
        if type(rows) is not list or len(rows)>10:raise ServerError("Versandhistorie ungültig.")
        seen=set()
        try:
            for r in rows:
                if (type(r) is not dict or set(r)!={"operation_id","mail_revision","created_at","state","from_address","recipient","subject","message_id"}
                    or not valid_id(r["operation_id"]) or r["operation_id"] in seen or type(r["mail_revision"]) is not int or r["mail_revision"]<1
                    or r["state"] not in ("accepted","not_sent","unknown") or datetime.fromisoformat(r["created_at"]).tzinfo is None
                    or any(type(r[k]) is not str or len(r[k])>n for k,n in (("from_address",320),("recipient",320),("subject",240),("message_id",150)))):
                    raise ValueError
                seen.add(r["operation_id"])
        except (ValueError,TypeError,KeyError):raise ServerError("Versandhistorie ungültig.") from None
        if raw["send_enabled"] and (delivery["blocked"] is not None or raw["mail_revision"]<1 or not raw["data"]["recipient"] or
            not raw["data"]["subject"].strip() or not any(raw["sender"]=={"id":r["id"],"revision":r["revision"]} and r["authorization"]=="authenticated" for r in raw["sender_options"])):
            raise ServerError("Versandfreigabe nicht eindeutig verifiziert.")

    def load(self,selected):
        path,headers=self._path(selected)
        meta=self.archive.metadata(selected)
        return self._checked(self.client._request("GET",path,session=self.session,headers=headers),selected,meta)

    def save(self,selected,prior,data,sender=None):
        path,headers=self._path(selected)
        meta=self.archive.metadata(selected)
        self._checked(prior,selected,meta)
        payload={"mail_revision":prior["mail_revision"],"pdf_sha256":meta["pdf_sha256"],"data":data}
        if "central_sender_accounts" in self.client.features:
            if not checked_binding(sender):raise ServerError("Ungültige Absenderbindung.")
            payload["sender"]=sender
        elif sender is not None:raise ServerError("Server unterstützt keine Absenderbindung.")
        result=self._checked(self.client._request("PUT",path,session=self.session,headers=headers,payload=payload),
            selected,meta)
        if result["mail_revision"]!=prior["mail_revision"]+1 or result["data"]!=data or result.get("sender")!=sender:
            raise ServerError("Speicherung des Mailentwurfs nicht eindeutig bestätigt.",uncertain=True)
        return result

    def send(self,selected,prior,operation):
        path,headers=self._path(selected)
        meta=self.archive.metadata(selected)
        self._checked(prior,selected,meta)
        if "confirmation_archive_mail_send" not in self.client.features or not prior["send_enabled"] or not valid_id(operation):
            raise ServerError("Versand nicht freigegeben.",403)
        if "*" not in self.session.permissions and "archive_mail_send.write" not in self.session.permissions:
            raise ServerError("Versandrecht fehlt.",403)
        headers["Idempotency-Key"]=operation
        raw=self.client._request("POST",path+"/send",session=self.session,headers=headers,timeout_seconds=75.0,
            payload={"mail_revision":prior["mail_revision"],"pdf_sha256":prior["pdf_sha256"],"draft_sha256":prior["draft_sha256"],
                     "sender":prior["sender"],"confirmed":True})
        expected={k:prior[k] for k in ("tenant_id","company_id","actor_id","archive_id","mail_revision","draft_sha256")}
        expected["operation_id"]=operation
        if (type(raw) is not dict or set(raw)!=set(expected)|{"state","message_id"} or any(raw.get(k)!=v for k,v in expected.items())
            or raw["state"] not in ("accepted","not_sent","unknown") or raw["message_id"]!="<sortware."+UUID(operation).hex+"@felxisuite.invalid>"):
            raise ServerError("Versandresultat nicht eindeutig bestätigt. Nicht erneut senden.",uncertain=True)
        return raw
