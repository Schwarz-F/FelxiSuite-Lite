"""Validated client boundary for incoming purchase drafts only."""
from decimal import Decimal, ROUND_HALF_UP
from uuid import UUID
from hashlib import sha256
from datetime import datetime
import json
from services.server_client import ServerError


def allowed(client,session,action="read"):
    return bool(session and not session.expired and "purchase_drafts" in client.features and client.inventory_allowed(session,action) and session.allowed("suppliers","read") and session.allowed("products","read"))


def digest(data):return sha256(json.dumps(data,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()).hexdigest()


TYPED_HEADER={"X-Sortware-Purchase-Sources":"typed-v1"}

def typed_allowed(client):
    return "purchase_supplier_sources" in client.features and "supplier_references" in client.features

def structured_allowed(client):
    return typed_allowed(client) and "purchase_typed_confirmation" in client.features

def version_header(client):
    return {"X-Sortware-Purchase-Sources":"typed-v2"} if structured_allowed(client) else TYPED_HEADER

def checked_supplier_snapshot(data):
    snapshot=data.get("supplier_snapshot")
    if type(snapshot) is not dict or type(snapshot.get("name")) is not str or not snapshot["name"].strip():raise ValueError("Invalid supplier snapshot")
    kind=(data.get("supplier_source") or {}).get("source_kind")
    if "address" not in snapshot:
        if set(snapshot)!={"lieferantennr","name"} or type(snapshot["lieferantennr"]) is not str or not snapshot["lieferantennr"].strip():raise ValueError("Invalid supplier snapshot")
        return
    if not kind or set(snapshot)!=( {"name","address","lieferantennr"} if kind=="suppliers" else {"name","address"}):
        raise ValueError("Invalid structured supplier snapshot")
    if kind=="suppliers" and (type(snapshot["lieferantennr"]) is not str or not snapshot["lieferantennr"].strip()):raise ValueError("Invalid supplier number")
    addr=snapshot["address"]
    if type(addr) is not dict:raise ValueError("Invalid supplier address")
    if kind=="company-profile":
        if set(addr)!={"adresse_zeilen"} or type(addr["adresse_zeilen"]) is not list or len(addr["adresse_zeilen"])>20 or any(type(v) is not str or len(v)>500 for v in addr["adresse_zeilen"]):raise ValueError("Invalid company address")
    elif set(addr)-{"name2","strasse","adresszusatz","plz","ort","land"} or any(type(v) is not str or len(v)>500 for v in addr.values()):raise ValueError("Invalid supplier address")

def checked_source(source):
    if (type(source) is not dict or set(source)!={"source_kind","source_id","source_revision"}
        or source["source_kind"] not in ("suppliers","customers","company-profile")
        or str(UUID(source["source_id"]))!=source["source_id"] or type(source["source_revision"]) is not int or source["source_revision"]<1):
        raise ValueError("Invalid typed supplier identity")
    return source

def _dto(session,result):
    if type(result) is not dict or set(result) not in ({"tenant_id","company_id","id","revision","data"},{"tenant_id","company_id","id","revision","data","confirmation"}) or (result["tenant_id"],result["company_id"])!=(session.tenant_id,session.company_id) or str(UUID(result["id"]))!=result["id"] or type(result["revision"]) is not int or result["revision"]<1:raise ValueError("Invalid purchase draft identity")
    data=result["data"]
    base={"status","supplier_snapshot","note","lines","total"}
    if type(data) is not dict or data.get("status")!="draft":raise ValueError("Invalid purchase draft")
    if set(data)==base|{"supplier_source"}:
        source=checked_source(data["supplier_source"])
        if source["source_kind"]=="company-profile" and source["source_id"]!=session.company_id:raise ValueError("Invalid company supplier")
        if "confirmation" in result and "address" not in data["supplier_snapshot"]:raise ValueError("Legacy typed draft cannot be confirmed")
    elif set(data)!=base|{"supplier_id","supplier_revision"} or str(UUID(data["supplier_id"]))!=data["supplier_id"] or type(data["supplier_revision"]) is not int or data["supplier_revision"]<1:raise ValueError("Invalid purchase draft")
    checked_supplier_snapshot(data)
    total=Decimal(0)
    if type(data["lines"]) is not list or not 1<=len(data["lines"])<=200:raise ValueError("Invalid draft positions")
    for line in data["lines"]:
        if set(line)!={"product_id","product_revision","product_snapshot","quantity","unit_ek","total"} or str(UUID(line["product_id"]))!=line["product_id"] or type(line["product_revision"]) is not int or line["product_revision"]<1:raise ValueError("Invalid draft position")
        q,p=Decimal(line["quantity"]),Decimal(line["unit_ek"]);v=(q*p).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)
        if not 0<q<=1000000 or not 0<=p<=10000000 or line["total"]!=format(v,".2f"):raise ValueError("Invalid purchase calculation")
        total+=v
    if data["total"]!=format(total,".2f"):raise ValueError("Invalid purchase total")
    confirmation=result.get("confirmation")
    if confirmation is not None:
        if (type(confirmation) is not dict or set(confirmation)!={"status","reference","draft_revision","operation_id","issuer","snapshot_sha256","confirmed_at"}
                or confirmation["status"]!="confirmed_internal" or type(confirmation["draft_revision"]) is not int or confirmation["draft_revision"]!=result["revision"]
                or confirmation["snapshot_sha256"]!=digest(data) or str(UUID(confirmation["operation_id"]))!=confirmation["operation_id"]
                or "EK-INT-"+str(UUID(confirmation["reference"].removeprefix("EK-INT-")))!=confirmation["reference"]
                or type(confirmation["issuer"]) is not str or not confirmation["issuer"].strip() or len(confirmation["issuer"])>160
                or datetime.fromisoformat(confirmation["confirmed_at"]).tzinfo is None):raise ValueError("Invalid purchase confirmation")
    elif "confirmation" in result:raise ValueError("Invalid purchase confirmation")
    return result


def load(client,session):
    if not allowed(client,session):raise ServerError("Einkaufsentwürfe nicht freigegeben.",403)
    catalog={}
    for kind in ("suppliers","products"):
        rows,truncated=client.list(session,kind)
        if truncated:raise ServerError("Stammdatenliste unvollständig; Einkauf nicht verfügbar.")
        index={}
        for row in rows:
            if row.get("deleted") is not False or type(row["revision"]) is not int or row["revision"]<1 or type(row["data"]) is not dict:raise ServerError("Ungültiger Stammdatensatz.")
            ident=str(UUID(row["id"]));data=row["data"]
            if ident in index:raise ServerError("Mehrdeutige Stammdaten.")
            if kind=="suppliers" and str(data.get("status","Aktiv")).casefold()!="aktiv":continue
            if kind=="products" and data.get("aktiv",True) is not True:continue
            index[ident]={**data,"id":ident,"revision":row["revision"]}
        catalog[kind]=index
    typed=typed_allowed(client)
    if typed:
        from services.server_supplier_references import fetch,checked_registry
        refs,truncated=checked_registry(fetch(client,session),(session.tenant_id,session.company_id))
        if truncated:raise ServerError("Lieferantenreferenzen unvollstaendig.")
        # Distinct picker identity only; the command never submits the prefixed ID.
        catalog["supplier_sources"]={**{ident:{**row,"source_kind":"suppliers","source_id":ident,"source_revision":row["revision"]} for ident,row in catalog["suppliers"].items()},
                                    **{row["id"]:{**row,"status":"Aktiv","revision":row["source_revision"]} for row in refs}}
    page=client._request("GET","/inventory/purchase-drafts",session=session,params={"limit":500},headers=version_header(client) if typed else None)
    if page.get("next_cursor") is not None:raise ServerError("Einkaufsentwurfliste begrenzt; bitte zuerst Erweiterung abwarten.")
    drafts=[_dto(session,row) for row in page["items"]]
    if len({row["id"] for row in drafts})!=len(drafts):raise ServerError("Mehrdeutige Einkaufsentwürfe.")
    return catalog,drafts


def save(client,session,ident,revision,data,key):
    if not allowed(client,session,"write"):raise ServerError("Einkaufsentwürfe nicht freigegeben.",403)
    ident=str(UUID(ident));key=str(UUID(key))
    typed="supplier_source" in data
    if typed and not typed_allowed(client):raise ServerError("Typisierte Lieferantenquelle nicht freigegeben.")
    if typed:checked_source(data["supplier_source"])
    headers={"Idempotency-Key":key}
    if typed_allowed(client):headers.update(version_header(client))
    result=client._request("PUT",f"/inventory/purchase-drafts/{ident}",session=session,payload={"operation_id":key,"revision":revision,"data":data},headers=headers)
    try:
        result=_dto(session,result);stored=result["data"]
        if typed and structured_allowed(client) and "address" not in stored["supplier_snapshot"]:raise ValueError("Unconfirmed address snapshot")
        identity=("supplier_source",) if typed else ("supplier_id","supplier_revision")
        if "confirmation" in result or result["id"]!=ident or result["revision"]!=revision+1 or any(stored[k]!=data[k] for k in (*identity,"note")) or len(stored["lines"])!=len(data["lines"]):raise ValueError
        for actual,requested in zip(stored["lines"],data["lines"]):
            if any(actual[k]!=requested[k] for k in ("product_id","product_revision")) or Decimal(actual["quantity"])!=Decimal(requested["quantity"]) or Decimal(actual["unit_ek"])!=Decimal(requested["unit_ek"]):raise ValueError
    except (ValueError,TypeError,KeyError,ArithmeticError):raise ServerError("Einkaufsentwurf nicht eindeutig bestätigt.",uncertain=True) from None
    return result


def can_confirm(client,session,record=None):
    if not (allowed(client,session,"write") and "purchase_internal_confirmation" in client.features):return False
    if record and "supplier_source" in record["data"]:
        return structured_allowed(client) and "address" in record["data"]["supplier_snapshot"]
    return True


def confirm(client,session,record,key,*,initialize_receipt=False):
    if not can_confirm(client,session,record):raise ServerError("Interne Einkaufsbestätigung nicht freigegeben.",403)
    record=_dto(session,record)
    if "confirmation" in record:raise ServerError("Entwurf bereits intern bestätigt.")
    ident=record["id"];key=str(UUID(key));fingerprint=digest(record["data"])
    payload={"operation_id":key,"revision":record["revision"],"snapshot_sha256":fingerprint,"confirmed":True}
    if initialize_receipt:
        if initialize_receipt is not True or not receipt_initialization_allowed(client,session,record):raise ServerError("Ledger-Eröffnung nicht freigegeben.",403)
        payload["receipt_initialization"]="confirmed_no_prior_receipts"
    result=client._request("POST",f"/inventory/purchase-drafts/{ident}/confirm-internal",session=session,payload=payload,headers={"Idempotency-Key":key,**(version_header(client) if typed_allowed(client) else {})})
    try:
        result=_dto(session,result);confirmation=result["confirmation"]
        if {k:v for k,v in result.items() if k!="confirmation"}!=record or confirmation["operation_id"]!=key:raise ValueError
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):raise ServerError("Interne Einkaufsbestätigung nicht eindeutig bestätigt.",uncertain=True) from None
    return result

def snapshot_address_text(data):
    """Display only the stored source address, never current master defaults."""
    snapshot=data.get("supplier_snapshot") or {};address=snapshot.get("address")
    if type(address) is not dict:return ""
    if "adresse_zeilen" in address:return "\n".join(address["adresse_zeilen"])
    return "\n".join(v for v in (address.get("name2",""),address.get("strasse",""),address.get("adresszusatz",""),
                      " ".join(v for v in (address.get("plz",""),address.get("ort","")) if v),address.get("land","")) if v)

def receipt_allowed(client,session,record=None):
    return bool(allowed(client,session) and "purchase_receipt_preview" in client.features
                and (record is None or record.get("confirmation",{}).get("status")=="confirmed_internal"))

_RECEIPT_FLAGS={"candidate_only":True,"ledger_effect":False,"actual_received_known":False}
_CONTEXT_ID=("tenant_id","company_id","purchase_id","purchase_revision","snapshot_sha256")
_PREVIEW_ID=(*_CONTEXT_ID,"context_sha256")
_CONTEXT_FIELDS={*_CONTEXT_ID,*_RECEIPT_FLAGS,"confirmation_reference","source","supplier_snapshot","lines","sites","context_sha256"}


def _context_for_record(session,record,result):
    record=_dto(session,record);data=record["data"];confirmation=record["confirmation"]
    source=data.get("supplier_source") or {"source_kind":"suppliers","source_id":data["supplier_id"],"source_revision":data["supplier_revision"]}
    expected={"tenant_id":session.tenant_id,"company_id":session.company_id,"purchase_id":record["id"],
              "purchase_revision":record["revision"],"snapshot_sha256":confirmation["snapshot_sha256"],
              "confirmation_reference":confirmation["reference"],"source":source,"supplier_snapshot":data["supplier_snapshot"]}
    if type(result) is not dict or set(result)!=_CONTEXT_FIELDS or any(result[k]!=v for k,v in expected.items()) or any(result[k] is not v for k,v in _RECEIPT_FLAGS.items()):raise ValueError("Invalid receipt context")
    if result["context_sha256"]!=digest({k:v for k,v in result.items() if k!="context_sha256"}):raise ValueError("Invalid receipt context hash")
    if type(result["sites"]) is not list or len(result["sites"])>500:raise ValueError("Invalid receipt sites")
    seen=set()
    for site in result["sites"]:
        if type(site) is not dict or set(site)!={"id","name"} or str(UUID(site["id"]))!=site["id"] or site["id"] in seen or type(site["name"]) is not str or not site["name"].strip() or len(site["name"])>160:raise ValueError("Invalid receipt site")
        seen.add(site["id"])
    if type(result["lines"]) is not list or len(result["lines"])!=len(data["lines"]):raise ValueError("Invalid receipt lines")
    for pos,(line,original) in enumerate(zip(result["lines"],data["lines"])):
        expected_line={"position":pos,"product_id":original["product_id"],"product_revision":original["product_revision"],
                       "product_snapshot":original["product_snapshot"],"ordered_quantity":format(Decimal(original["quantity"]),".3f"),
                       "unit_ek":original["unit_ek"],"actual_received":None}
        if line!=expected_line or type(line["position"]) is not int or type(line["product_revision"]) is not int:raise ValueError("Invalid receipt line")
    return result


def receipt_context(client,session,record):
    if not receipt_allowed(client,session,record):raise ServerError("Lieferabgleich nicht freigegeben.",403)
    record=_dto(session,record)
    result=client._request("GET",f"/inventory/purchase-drafts/{record['id']}/receipt-context",session=session,
                           params={"revision":record["revision"],"snapshot_sha256":record["confirmation"]["snapshot_sha256"]},
                           headers=version_header(client) if typed_allowed(client) else None)
    try:return _context_for_record(session,record,result)
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):raise ServerError("Lieferabgleich-Kontext ist ungueltig.") from None


def receipt_preview(client,session,record,context,site_id,quantities):
    if not receipt_allowed(client,session,record):raise ServerError("Lieferabgleich nicht freigegeben.",403)
    context=_context_for_record(session,record,context)
    if type(quantities) is not dict or not quantities or type(site_id) is not str or not any(s["id"]==site_id for s in context["sites"]):
        raise ServerError("Lagerort und Pruefmenge erforderlich.")
    submitted=[]
    for position,value in sorted(quantities.items()):
        if type(position) is not int or not 0<=position<len(context["lines"]) or type(value) is not str:raise ValueError("Invalid position")
        line=context["lines"][position];qty=Decimal(value)
        if not qty.is_finite() or not 0<qty<=Decimal(line["ordered_quantity"]) or qty!=qty.quantize(Decimal(".001")):raise ValueError("Invalid proposed quantity")
        submitted.append({k:line[k] for k in ("position","product_id","product_revision")} | {"quantity":format(qty,".3f")})
    payload={k:context[k] for k in ("purchase_revision","snapshot_sha256","context_sha256")}
    result=client._request("POST",f"/inventory/purchase-drafts/{record['id']}/receipt-preview",session=session,
                           payload={**payload,"site_id":site_id,"lines":submitted},
                           headers=version_header(client) if typed_allowed(client) else None)
    try:
        by_position={line["position"]:Decimal(line["quantity"]) for line in submitted}
        expected={k:context[k] for k in (*_PREVIEW_ID,*_RECEIPT_FLAGS)}
        expected["site_id"]=site_id
        expected["lines"]=[{**line,"proposed_quantity":format(by_position.get(line["position"],Decimal(0)),".3f"),
                            "remaining_if_proposed":format(Decimal(line["ordered_quantity"])-by_position.get(line["position"],Decimal(0)),".3f")}
                           for line in context["lines"]]
        expected["candidate_sha256"]=digest(expected)
        if result!=expected or any(result[k] is not v for k,v in _RECEIPT_FLAGS.items()):raise ValueError
        return result
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):raise ServerError("Lieferabgleich-Vorschau ist ungueltig.") from None

def linked_receipt_available(client,session,action="read"):
    return bool(allowed(client,session,action) and structured_allowed(client) and "purchase_linked_receipt" in client.features)

def receipt_initialization_allowed(client,session,record):
    return bool(linked_receipt_available(client,session,"write") and record and not record.get("confirmation")
                and "supplier_source" in record["data"] and "address" in record["data"]["supplier_snapshot"])

_LEDGER_FIELDS=(_CONTEXT_FIELDS-{"candidate_only","ledger_effect","context_sha256"})|{"receipt_initialized","linked_receipts_only","ledger_revision","ledger_context_sha256"}

def _ledger_for_record(session,record,result):
    if (type(result) is not dict or set(result)!=_LEDGER_FIELDS or result["receipt_initialized"] is not True
            or result["linked_receipts_only"] is not True or result["actual_received_known"] is not True
            or type(result["ledger_revision"]) is not int or not 0<=result["ledger_revision"]<=1000):
        raise ValueError("Invalid linked receipt context")
    if result["ledger_context_sha256"]!=digest({k:v for k,v in result.items() if k!="ledger_context_sha256"}):raise ValueError("Invalid linked receipt hash")
    # Reuse the exact original confirmation/context identity validator; only
    # the explicit, authenticated ledger may supply known received quantities.
    preview={k:v for k,v in result.items() if k in _CONTEXT_FIELDS}
    preview.update(_RECEIPT_FLAGS)
    lines=[]
    for line in result["lines"]:
        if type(line) is not dict or set(line)!={"position","product_id","product_revision","product_snapshot","ordered_quantity","unit_ek","actual_received","remaining_quantity"}:raise ValueError
        received=Decimal(line["actual_received"]);remaining=Decimal(line["remaining_quantity"]);ordered=Decimal(line["ordered_quantity"])
        if any(not q.is_finite() or q<0 or format(q,".3f")!=text for q,text in ((received,line["actual_received"]),(remaining,line["remaining_quantity"]))) or received+remaining!=ordered:
            raise ValueError("Invalid ledger quantities")
        lines.append({**{k:v for k,v in line.items() if k!="remaining_quantity"},"actual_received":None})
    preview["lines"]=lines;preview["context_sha256"]=digest(preview)
    _context_for_record(session,record,preview)
    return result

def receipt_ledger(client,session,record):
    if not linked_receipt_available(client,session) or not record.get("confirmation") or "supplier_source" not in record["data"]:
        raise ServerError("Verknüpfter Wareneingang nicht freigegeben.",403)
    result=client._request("GET",f"/inventory/purchase-drafts/{record['id']}/receipt-ledger",session=session,
                           params={"revision":record["revision"],"snapshot_sha256":record["confirmation"]["snapshot_sha256"]},
                           headers=version_header(client))
    try:return _ledger_for_record(session,record,result)
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):raise ServerError("Wareneingangsledger nicht eindeutig bestätigt.") from None


def book_linked_receipt(client,session,record,context,site_id,quantities,delivery_reference,operation):
    from uuid import uuid5
    if not linked_receipt_available(client,session,"write"):raise ServerError("Wareneingang nicht freigegeben.",403)
    context=_ledger_for_record(session,record,context)
    if type(delivery_reference) is not str or not delivery_reference.strip() or len(delivery_reference)>160 or type(quantities) is not dict or not quantities or not any(s["id"]==site_id for s in context["sites"]):
        raise ServerError("Lagerort, Lieferbeleg und Teilmenge sind erforderlich.")
    operation=str(UUID(operation));submitted=[]
    for position,value in sorted(quantities.items()):
        if type(position) is not int or not 0<=position<len(context["lines"]) or type(value) is not str:raise ValueError("Invalid position")
        line=context["lines"][position];qty=Decimal(value)
        if not qty.is_finite() or not 0<qty<=Decimal(line["remaining_quantity"]) or qty!=qty.quantize(Decimal(".001")):raise ValueError("Invalid linked receipt quantity")
        submitted.append({k:line[k] for k in ("position","product_id","product_revision")} | {"quantity":format(qty,".3f")})
    payload={k:context[k] for k in ("purchase_revision","snapshot_sha256","ledger_revision","ledger_context_sha256")}
    result=client._request("POST",f"/inventory/purchase-drafts/{record['id']}/receipt-ledger",session=session,
                           payload={**payload,"operation_id":operation,"site_id":site_id,"lines":submitted,
                                    "delivery_reference":delivery_reference.strip(),"confirmed":True},
                           headers={**version_header(client),"Idempotency-Key":operation})
    try:
        by_position={line["position"]:Decimal(line["quantity"]) for line in submitted}
        booked=[{**line,"inventory_operation_id":str(uuid5(UUID(operation),f"sortware.purchase-receipt:{record['id']}:{line['position']}"))} for line in submitted]
        remaining=[{"position":line["position"],"actual_received":format(Decimal(line["actual_received"])+by_position.get(line["position"],0),".3f"),
                    "remaining_quantity":format(Decimal(line["remaining_quantity"])-by_position.get(line["position"],0),".3f")} for line in context["lines"]]
        expected={"tenant_id":session.tenant_id,"company_id":session.company_id,"purchase_id":record["id"],
                  "purchase_revision":record["revision"],"snapshot_sha256":context["snapshot_sha256"],
                  "operation_id":operation,"actor_id":session.user["id"],"ledger_revision":context["ledger_revision"]+1,
                  "site_id":site_id,"delivery_reference":delivery_reference.strip(),"booked_lines":booked,
                  "remaining":remaining,"inventory_booked":True}
        if result!=expected or result["inventory_booked"] is not True:raise ValueError
        return result
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):raise ServerError("Wareneingang nicht eindeutig bestätigt.",uncertain=True) from None
