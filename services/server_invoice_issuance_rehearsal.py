"""Strict client for synthetic technical archive only, never real invoice issuance."""
from dataclasses import dataclass
from hashlib import sha256
from uuid import UUID
from decimal import Decimal
import re
from services.server_client import ServerError,DraftPreview

HASH=re.compile(r"[0-9a-f]{64}\Z")
NUMBER=re.compile(r"TESTINV-[0-9]{4}(?:-(?:0[1-9]|1[0-2]))?-[0-9]{2,12}\Z")
STATUS="archived_technical_issuance_test"


def allowed(client,session,*,write=False):
    return bool(session and not session.expired and "invoice_issuance_rehearsal" in client.features and ("*" in session.permissions or ("invoice_issuance_rehearsal."+("write" if write else "read")) in session.permissions) and client.standalone_invoice_allowed(session,write=write))


def _hash(value):return type(value) is str and HASH.fullmatch(value)
def _rev(value):return type(value) is int and 1<=value<2**63
def _id(value):return type(value) is str and str(UUID(value))==value and UUID(value).int>0


def _source(row):
    if row.get("kind")!="Rechnung":raise ValueError("Rechnung auswählen")
    if row.get("status")=="invoice_draft":return "standalone"
    if row.get("status")=="followup_draft" and not row.get("archive_number"):return "followup"
    raise ValueError("Ungültiger Rechnungsentwurf")


def validate_index(item):
    if type(item) is not dict or set(item)!={"id","source_kind","draft_revision","cursor","number"} or not _id(item["id"]) or item["source_kind"] not in ("standalone","followup") or not _rev(item["draft_revision"]) or not _rev(item["cursor"]) or type(item["number"]) is not str or not NUMBER.fullmatch(item["number"]):raise ValueError("Invalid synthetic archive index")
    return item


def _ref(ref):
    return type(ref) is dict and set(ref)=={"id","revision","snapshot_sha256"} and _id(ref["id"]) and _rev(ref["revision"]) and _hash(ref["snapshot_sha256"])


def _parent(value,selected):
    if _source(selected)=="standalone":return value is None
    return type(value) is dict and set(value)=={"id","revision","number","snapshot_sha256"} and (value["id"],value["revision"],value["number"])==(selected["parent_id"],selected["parent_revision"],selected["parent_number"]) and _hash(value["snapshot_sha256"])


@dataclass(frozen=True)
class RehearsalPreview(DraftPreview):
    number:str
    kind:str="Rechnung"


class InvoiceRehearsal:
    def __init__(self,client,session):self.client,self.session=client,session

    def _path(self,selected,*,write=False):
        if not allowed(self.client,self.session,write=write):raise ServerError("Rechnungsausstellungstest nicht freigegeben.",403)
        ident=selected["id"];rev=selected["revision"];source=_source(selected)
        if not _id(ident) or not _rev(rev):raise ValueError("Invalid draft identity")
        return "/invoice-issuance-rehearsals/"+source+"/"+ident,{"If-Match":f'"{rev}"'}

    def index(self):
        if not allowed(self.client,self.session):return None
        rows=[];cursor=0
        for _ in range(5):
            try:r=self.client._request("GET","/invoice-issuance-rehearsals/archive-list",session=self.session,params={"after":cursor})
            except ServerError as e:
                if e.status==404 and cursor==0:return None
                raise
            try:
                if type(r) is not dict or set(r)!={"tenant_id","company_id","items","next_cursor"} or (r["tenant_id"],r["company_id"])!=(self.session.tenant_id,self.session.company_id) or type(r["items"]) is not list or len(r["items"])>500:raise ValueError
                for item in r["items"]:
                    validate_index(item)
                    if item["cursor"]<=cursor or any(x["id"]==item["id"] for x in rows):raise ValueError
                    cursor=item["cursor"];rows.append(item)
                if r["next_cursor"] is None:return rows
                if not r["items"] or r["next_cursor"]!=cursor:raise ValueError
            except (ValueError,TypeError,KeyError):raise ServerError("Ausstellungstest-Archivliste ungültig.") from None
        raise ServerError("Ausstellungstest-Archivliste unvollständig.")

    def _check_readiness(self,r,selected):
        fields={"tenant_id","company_id","id","source_kind","revision","evidence_sha256","recipient","recipient_name","company_name","company_profile_revision","issuer","parent","totals","numbering","binding_revision","template_sha256","output_sha256","technical_rehearsal","external_issuance","financial_effect"}
        if type(r) is not dict or set(r)!=fields or (r["tenant_id"],r["company_id"],r["id"],r["source_kind"],r["revision"],r["company_profile_revision"])!=(self.session.tenant_id,self.session.company_id,selected["id"],_source(selected),selected["revision"],selected["company_profile_revision"]) or not _ref(r["recipient"]) or not _parent(r["parent"],selected) or not all(_hash(r[k]) for k in ("evidence_sha256","template_sha256","output_sha256")) or not _rev(r["binding_revision"]) or r["technical_rehearsal"] is not True or r["external_issuance"] is not False or r["financial_effect"] is not False:raise ValueError
        if any(type(r[k]) is not str or not r[k].strip() or len(r[k])>500 or any(ord(c)<32 for c in r[k]) for k in ("recipient_name","company_name","issuer")) or r["recipient_name"]!=selected["name"]:raise ValueError
        number=r["numbering"];totals=r["totals"]
        if type(number) is not dict or set(number)!={"series","period","prefix","width"} or number["series"]!="TEST_INVOICE_REHEARSAL" or number["prefix"]!="TESTINV" or type(number["width"]) is not int or not 2<=number["width"]<=12 or not re.fullmatch(r"[0-9]{4}(?:-(?:0[1-9]|1[0-2]))?",number["period"]):raise ValueError
        if type(totals) is not dict or totals.get("currency")!="EUR" or totals.get("gross")!=selected["gross"] or not all(type(totals.get(k)) is str and re.fullmatch(r"[0-9]{1,10}\.[0-9]{2}",totals[k]) for k in ("gross","net","vat")) or Decimal(totals["net"])+Decimal(totals["vat"])!=Decimal(totals["gross"]):raise ValueError
        return r

    def readiness(self,selected):
        path,h=self._path(selected,write=True);r=self.client._request("GET",path+"/readiness",session=self.session,headers=h)
        try:return self._check_readiness(r,selected)
        except (ValueError,KeyError,TypeError,ArithmeticError):raise ServerError("Ausstellungstest-Vorprüfung nicht eindeutig bestätigt.") from None

    def _metadata(self,r,selected,evidence=None):
        fields={"id","number","draft_revision","binding_revision","pdf_sha256","source_kind","cursor","evidence_sha256","issuer","actor_id","company_profile_revision","recipient","parent","tenant_id","company_id","status","external_issuance","financial_effect","stock_effect","technical_rehearsal"}
        if type(r) is not dict or set(r)!=fields or (r["tenant_id"],r["company_id"],r["id"],r["source_kind"],r["draft_revision"],r["company_profile_revision"])!=(self.session.tenant_id,self.session.company_id,selected["id"],_source(selected),selected["revision"],selected["company_profile_revision"]) or r["status"]!=STATUS or r["technical_rehearsal"] is not True or any(r[k] is not False for k in ("external_issuance","financial_effect","stock_effect")) or not _ref(r["recipient"]) or not _parent(r["parent"],selected) or not _hash(r["pdf_sha256"]) or not _hash(r["evidence_sha256"]) or not _rev(r["binding_revision"]) or not _id(r["actor_id"]) or type(r["issuer"]) is not str or not r["issuer"].strip():raise ValueError
        validate_index({k:r[k] for k in ("id","source_kind","draft_revision","cursor","number")})
        if evidence is not None and (r["actor_id"]!=self.session.user.get("id") or (r["evidence_sha256"],r["binding_revision"],r["recipient"],r["parent"],r["issuer"])!=(evidence["evidence_sha256"],evidence["binding_revision"],evidence["recipient"],evidence["parent"],evidence["issuer"])):raise ValueError
        if selected.get("rehearsal_number") and r["number"]!=selected["rehearsal_number"]:raise ValueError
        return r

    def create(self,selected,evidence,operation):
        path,h=self._path(selected,write=True)
        try:self._check_readiness(evidence,selected);op=UUID(operation);assert op.version==4 and str(op)==operation
        except (ValueError,TypeError,KeyError,AssertionError):raise ServerError("Ausstellungstest oder Vorgangs-ID ungültig.") from None
        h["Idempotency-Key"]=operation;r=self.client._request("POST",path+"/archive",session=self.session,payload={"evidence_sha256":evidence["evidence_sha256"],"confirmed_rehearsal":True},headers=h)
        try:return self._metadata(r,selected,evidence)
        except (ValueError,TypeError,KeyError):raise ServerError("Ausstellungstest nicht eindeutig bestätigt. Dieselbe Vorgangs-ID erneut prüfen.",uncertain=True) from None

    def metadata(self,selected):
        path,h=self._path(selected);r=self.client._request("GET",path+"/archive",session=self.session,headers=h)
        try:return self._metadata(r,selected)
        except (ValueError,TypeError,KeyError):raise ServerError("Ausstellungstestarchiv ungültig.") from None

    def preview(self,selected):
        path,h=self._path(selected);m=self.metadata(selected);pdf,headers=self.client._request("GET",path+"/pdf",session=self.session,headers=h,binary="preview")
        if type(pdf) is not bytes or not 10<=len(pdf)<=4*1024*1024 or not pdf.startswith(b"%PDF-") or type(headers) is not dict or headers.get("X-Content-SHA256")!=m["pdf_sha256"] or sha256(pdf).hexdigest()!=m["pdf_sha256"] or headers.get("X-Archive-Number")!=m["number"] or headers.get("ETag")!=h["If-Match"] or headers.get("X-Draft-Id")!=selected["id"] or (headers.get("X-Tenant-Id"),headers.get("X-Company-Id"))!=(self.session.tenant_id,self.session.company_id) or headers.get("X-Design-Binding-Revision")!=str(m["binding_revision"]) or "no-store" not in headers.get("Cache-Control","").lower() or headers.get("Content-Type","").split(";",1)[0].strip().lower()!="application/pdf":raise ServerError("Ausstellungstest-PDF nicht eindeutig verifiziert.")
        return RehearsalPreview(m["id"],m["draft_revision"],m["company_profile_revision"],self.session.tenant_id,self.session.company_id,pdf,m["number"])
