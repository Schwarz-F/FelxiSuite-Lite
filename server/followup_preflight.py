"""Read-only technical issuance preparation for the existing central follow-up pilot.

No number reservation, no official PDF, no stock/payment/mail side effects.
The report applies only to the exact persisted draft and binding revisions.
"""
from datetime import date
from uuid import UUID
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from server.auth import AuthContext, require_context
from server.resources import _etag, _scope
from server.followup_drafts import _auth, _dto, _get_frozen, KIND_CODES
from server.followup_details import missing_draft_details
from server.document_designs import _binding_rows, _get, _design
from server.company_profiles import CompanyData
from server.numbering import _format

router = APIRouter(prefix="/api/v1", tags=["document issuance preparation"])


@router.get("/followup-drafts/{ident}/preflight")
def preflight(ident: UUID, request: Request, if_match: str | None = Header(None),
              ctx: AuthContext = Depends(require_context)):
    revision = _etag(if_match)
    with request.app.state.db.connection() as conn:
        # One consistent snapshot without creating or changing a company cursor.
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        _auth(conn, ctx, request)
        record = _dto(_get_frozen(conn, ctx, ident))
        return preflight_report(conn,ctx,ident,revision,record)

def preflight_report(conn,ctx,ident,revision,record,*,design_enabled=True):
    if record["revision"] != revision:
        raise HTTPException(412, "Follow-up revision mismatch")
    data = record["data"]
    if data.get("deposit_proposals"):raise HTTPException(409,"Unbooked deposit proposals require separate settlement review")
    kind = data["kind"]
    code = KIND_CODES[kind]
    missing = list(missing_draft_details(kind, data["details"]))
    issues = []
    try:
        company = CompanyData.model_validate(data["company_profile_snapshot"])
    except (ValueError, TypeError, KeyError):
        raise HTTPException(409, "Invalid company snapshot") from None
    if not company.adresse_zeilen:
        issues.append("company_address")
    if kind=="Rechnung" and not (company.ustid.strip() or company.steuernummer.strip()):
        issues.append("company_tax_reference")
    customer = data["customer_snapshot"]
    if any(not isinstance(customer.get(k), str) or not customer[k].strip()
           for k in ("strasse", "plz", "ort")):
        issues.append("recipient_address")
    binding = _binding_rows(conn, ctx).get(code) if design_enabled else None
    binding_revision = 0
    template_sha256 = output_sha256 = None
    numbering = None
    if binding is None:
        issues.append("design_binding")
    else:
        binding_revision = binding["revision"]
        verified = {}
        for role in ("template", "output"):
            design = _get(conn, ctx, binding[role+"_id"], binding[role+"_revision"])
            if not design or design["kind"] != role:
                raise HTTPException(409, "Referenced design unavailable")
            verified[role] = _design(design, ctx, True)["sha256"]
        template_sha256, output_sha256 = verified["template"], verified["output"]
        if data["details"].get("document_date"):
            d = date.fromisoformat(data["details"]["document_date"])
            period = f"{d.year:04d}-{d.month:02d}" if binding["period"] == "month" else f"{d.year:04d}"
            series = "FOLLOWUP_" + code.upper()
            try:
                if binding["period"] not in ("year", "month") or binding["prefix"] == "BEST":
                    raise ValueError
                _format(series, period, binding["prefix"], binding["width"])
            except ValueError:
                issues.append("number_period_invalid")
            else:
                numbering = {"series": series, "period": period, "prefix": binding["prefix"], "width": binding["width"]}
                rows = conn.execute("""SELECT series,prefix,width,last_value FROM document_number_series
                    WHERE tenant_id=%s AND company_id=%s AND period=%s AND (series=%s OR prefix=%s)""",
                    (*_scope(ctx), period, series, binding["prefix"])).fetchall()
                if any((row["series"],row["prefix"],row["width"]) !=
                       (series,binding["prefix"],binding["width"]) for row in rows):
                    issues.append("number_format_conflict")
                elif any(row["last_value"] >= 10**binding["width"]-1 for row in rows):
                    issues.append("number_series_exhausted")
    if conn.execute("""SELECT 1 FROM document_number_allocations WHERE tenant_id=%s AND company_id=%s AND record_id=%s""",
                    (*_scope(ctx), ident)).fetchone():
        issues.append("number_already_allocated")
    result = {"tenant_id":ctx.tenant_id, "company_id":ctx.company_id,
              "id":str(ident), "revision":revision, "kind":kind,
              "missing_fields":missing, "issues":issues,
              "binding_revision":binding_revision, "template_sha256":template_sha256,
              "output_sha256":output_sha256, "numbering":numbering,
              "technical_ready":not (missing or issues), "issuance_enabled":False}
    return JSONResponse(result, headers={"Cache-Control":"no-store"})
