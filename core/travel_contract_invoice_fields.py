"""Explicit normal Rechnung draft from a frozen nonbinding travel contract."""
import json
from core.contract_draft_fields import _ident,_revision,_text
from core.travel_contract_draft_fields import checked_snapshot as checked_contract,plan_hash
from server.followup_details import normalize_details,normalize_invoice_lines,extended_invoice_amounts

LINE_FIELDS={"position_type","quantity","art","unit_gross","tax_rate","discount_percent","discount_amount","name","description","unit","product_id","product_revision"}


def checked_command(raw):
    if type(raw) is not dict or set(raw)!={"source_contract","customer_revision","company_revision","details","lines","note"}:raise ValueError("Exact linked invoice command required")
    ref=raw["source_contract"]
    if type(ref) is not dict or set(ref)!={"id","revision"} or _revision(ref["revision"])!=1:raise ValueError("Exact linked contract revision required")
    return {"source_contract":{"id":_ident(ref["id"]),"revision":ref["revision"]},"customer_revision":_revision(raw["customer_revision"]),"company_revision":_revision(raw["company_revision"]),
            "details":normalize_details("Rechnung",raw["details"]),"lines":normalize_invoice_lines(raw["lines"]),"note":_text(raw["note"],8000,multiline=True)}


def command_from_snapshot(data):
    return checked_command({"source_contract":data["source_contract"],"customer_revision":data["customer_revision"],"company_revision":data["company_profile_revision"],"details":data["details"],"lines":[{k:v for k,v in line.items() if k in LINE_FIELDS} for line in data["lines"]],"note":data["note"]})


def build_snapshot(command,contract,customer,company,lines,issuer):
    command=checked_command(command);checked_contract(contract)
    plan=contract["plan_snapshot"]
    if (command["customer_revision"],command["company_revision"])!=(plan["customer_revision"],plan["company_profile_revision"]) or customer!=plan["customer_snapshot"] or company!=plan["company_profile_snapshot"]:raise ValueError("Source customer/company revision changed")
    if not _text(issuer,160) or issuer.strip()!=issuer:raise ValueError("Invalid issuer")
    base={"status":"travel_contract_invoice_draft","kind":"Rechnung","beleg_richtung":"ausgang","source_contract":command["source_contract"],
          "source_contract_snapshot":contract,"source_contract_sha256":plan_hash(contract),"customer_id":plan["customer_id"],"customer_revision":command["customer_revision"],"company_profile_revision":command["company_revision"],
          "customer_snapshot":customer,"company_profile_snapshot":company,"details":command["details"],"note":command["note"],"issuer":issuer,
          "lines":lines,"external_issuance":False,"financial_effect":False,"stock_effect":False,"binding_effect":False,"booking_effect":False}
    data=extended_invoice_amounts(base,command["details"])
    if command_from_snapshot(data)!=command:raise ValueError("Invoice positions do not match explicit input")
    if len(json.dumps(data,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode())>1500000:raise ValueError("Linked invoice snapshot too large")
    return data


def checked_snapshot(data):
    if type(data) is not dict:raise ValueError("Invalid linked invoice draft")
    expected=build_snapshot(command_from_snapshot(data),data["source_contract_snapshot"],data["customer_snapshot"],data["company_profile_snapshot"],data["lines"],data["issuer"])
    if data!=expected:raise ValueError("Linked invoice snapshot mismatch")
    return data
