"""Pure typed document-draft fields shared by the API and native editor.

No local storage, Qt, master-data fallback, or issuance semantics.
"""
from datetime import date
import re
import unicodedata

COMMON={"subject":500,"customer_reference":160,"note":8000,"document_date":10}
TYPED={
    "Bestellbestätigung":{"planned_delivery_date":10},
    "Lieferschein":{"delivery_date":10,"delivery_name":500,"delivery_name2":500,
                   "delivery_address_extra":500,"delivery_street":500,"delivery_postcode":32,
                   "delivery_city":500,"delivery_country":160},
    "Leistungsnachweis":{"service_start":10,"service_end":10,"service_location":500},
    "Rechnung":{"service_start":10,"service_end":10,"payment_due_date":10,"discount_percent":6},
}
DATE_FIELDS={"document_date","planned_delivery_date","delivery_date","service_start","service_end","payment_due_date"}
LABELS={
    "subject":"Betreff","customer_reference":"Kundenreferenz","note":"Bemerkung",
    "document_date":"Dokumentdatum","planned_delivery_date":"Voraussichtlicher Liefertermin",
    "delivery_date":"Lieferdatum (Angabe)","delivery_name":"Empfänger","delivery_name2":"Namenszusatz",
    "delivery_address_extra":"Adresszusatz","delivery_street":"Straße / Hausnummer",
    "delivery_postcode":"PLZ","delivery_city":"Ort","delivery_country":"Land",
    "payment_due_date":"Zahlbar bis (Entwurf)","discount_percent":"Gesamtrabatt (%)",
    "service_start":"Leistungsbeginn","service_end":"Leistungsende","service_location":"Leistungsort",
}


def normalize_details(kind, raw):
    if kind not in TYPED or type(raw) is not dict:
        raise ValueError("Ungültige Folgebelegdaten.")
    allowed={**COMMON,**TYPED[kind]}
    if set(raw)-set(allowed):raise ValueError("Nicht für diesen Dokumenttyp freigegebene Felder.")
    details={}
    for key,value in raw.items():
        limit=allowed[key]
        if type(value) is not str or len(value)>limit:
            raise ValueError("Ungültiges Feld: "+LABELS[key])
        if any(unicodedata.category(c).startswith("C") and not (key=="note" and c in "\n\r\t") for c in value):
            raise ValueError("Ungültige Steuerzeichen: "+LABELS[key])
        value=value.strip()
        if not value:continue
        if key=="discount_percent":
            from decimal import Decimal
            if not re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,2})?",value) or not 0<=Decimal(value)<=100:
                raise ValueError("Rabatt: 0 bis 100 Prozent, maximal zwei Nachkommastellen.")
            value=format(Decimal(value),".2f")
        if key in DATE_FIELDS:
            try:
                if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",value) or date.fromisoformat(value).isoformat()!=value:raise ValueError
            except ValueError:raise ValueError("Ungültiges Datum: "+LABELS[key]) from None
        details[key]=value
    if details.get("service_start") and details.get("service_end") and details["service_end"]<details["service_start"]:
        raise ValueError("Leistungsende liegt vor dem Leistungsbeginn.")
    if kind=="Rechnung" and details.get("payment_due_date") and details.get("document_date") and details["payment_due_date"]<details["document_date"]:
        raise ValueError("Zahlungsfrist liegt vor dem Dokumentdatum.")
    return details


# Technical preparation checks only. They are deliberately separate from draft
# validation and do not establish legal sufficiency or authorize issuance.
_PREPARATION_FIELDS = {
    "Bestellbestätigung": ("document_date",),
    "Lieferschein": ("document_date", "delivery_date"),
    "Leistungsnachweis": ("document_date", "service_start", "service_end"),
    "Rechnung": ("document_date", "service_start", "service_end", "payment_due_date"),
}
_DELIVERY_ADDRESS_REQUIRED = ("delivery_name", "delivery_street", "delivery_postcode",
                              "delivery_city", "delivery_country")
_DELIVERY_ADDRESS_FIELDS = tuple(key for key in TYPED["Lieferschein"] if key != "delivery_date")


def missing_draft_details(kind, raw):
    """Fehlende technische Vorbereitungsdaten; der Entwurf bleibt speicherbar.

    Eine abweichende Lieferadresse wird nur geprüft, wenn sie angegeben wurde.
    Vertrags-, Firmen-, Vorlagen- und weitere Ausgaberegeln sind nicht enthalten.
    """
    details = normalize_details(kind, raw)
    required = _PREPARATION_FIELDS[kind]
    if kind == "Lieferschein" and any(key in details for key in _DELIVERY_ADDRESS_FIELDS):
        required += _DELIVERY_ADDRESS_REQUIRED
    return tuple(key for key in required if key not in details)


PREFLIGHT_ISSUE_LABELS = {
    "company_tax_reference": "Steuer-ID/Steuernummer fehlt im eingefrorenen Firmenprofil",
    "company_address": "Firmenanschrift fehlt im eingefrorenen Auftragsstand",
    "recipient_address": "Empfängeranschrift unvollständig (Straße, PLZ, Ort)",
    "design_binding": "Dokumentvorlage und Briefkopf noch nicht zentral zugeordnet",
    "number_period_invalid": "Datumsperiode oder Nummernformat ungültig",
    "number_format_conflict": "Nummernkreis kollidiert mit einem bestehenden Format",
    "number_series_exhausted": "Nummernkreis ausgeschöpft",
    "number_already_allocated": "Für diesen Entwurf existiert bereits eine Nummernzuweisung",
}


def invoice_amounts(data, details):
    """Apply an explicit draft-only percentage to frozen gross cents, never live prices.

    Return a separate projection. Allocation reconciles rounded total and tax groups,
    and preserves every original position and its frozen amounts for audit.
    """
    from copy import deepcopy
    from decimal import Decimal, ROUND_HALF_UP, ROUND_FLOOR
    from collections import defaultdict
    details=normalize_details("Rechnung",details)
    percent=Decimal(details.get("discount_percent","0")); cent=Decimal("0.01")
    def money(value):
        if type(value) is not str or not re.fullmatch(r"[0-9]{1,10}\.[0-9]{2}",value):raise ValueError("Ungültiger eingefrorener Betrag.")
        return Decimal(value)
    def fmt(n):return format(n,".2f")
    def rounded(n):return n.quantize(cent,rounding=ROUND_HALF_UP)
    def allocate(raw,total):
        floors=[n.quantize(cent,rounding=ROUND_FLOOR) for n in raw]
        count=int((total-sum(floors))/cent)
        if not 0<=count<=len(raw):raise ValueError("Ungültige Rabattverteilung.")
        for i in sorted(range(len(raw)),key=lambda i:(raw[i]-floors[i],-i),reverse=True)[:count]:floors[i]+=cent
        return floors
    result=deepcopy(data); lines=result["lines"]; original=data["totals"]
    if not 1<=len(lines)<=100 or original.get("currency")!="EUR":raise ValueError("Ungültiger Rechnungssnapshot.")
    groups=defaultdict(list); bases=[]
    for i,line in enumerate(lines):
        # The projection can be used again by the native editor without compounding discounts.
        base=line.get("original_gross",line["gross"]); bases.append(money(base))
        rate=Decimal(line["product_snapshot"]["tax_rate"])
        if not rate.is_finite() or not 0<=rate<=100:raise ValueError("Ungültiger Steuersatz.")
        groups[rate].append(i)
    base_total=sum(bases); claimed=money(data.get("original_gross",original["gross"]))
    if base_total!=claimed or base_total>Decimal("1000000000"):raise ValueError("Eingefrorene Summe stimmt nicht überein.")
    factor=1-percent/100; raw=[x*factor for x in bases]; gross=rounded(sum(raw)); rates=sorted(groups,reverse=True)
    group_gross=allocate([sum(raw[i] for i in groups[r]) for r in rates],gross); tax_total=Decimal(0); tax_groups=[]
    for rate,gg in zip(rates,group_gross):
        ids=groups[rate]; parts=allocate([raw[i] for i in ids],gg); tax=rounded(gg*rate/(100+rate)); tax_total+=tax
        taxes=allocate([p*tax/gg for p in parts],tax) if gg else [Decimal(0)]*len(ids)
        for i,p,t in zip(ids,parts,taxes):
            lines[i].update(original_gross=fmt(bases[i]),discount_gross=fmt(bases[i]-p),gross=fmt(p),vat=fmt(t),net=fmt(p-t))
        tax_groups.append({"tax_rate":format(rate.normalize(),"f"),"gross":fmt(gg),"net":fmt(gg-tax),"vat":fmt(tax)})
    result.update(original_gross=fmt(base_total),discount_gross=fmt(base_total-gross),discount_percent=fmt(percent),
                  totals={"currency":"EUR","gross":fmt(gross),"net":fmt(gross-tax_total),"vat":fmt(tax_total),"tax_groups":tax_groups})
    return result


def calculate_order_amounts(lines):
    # Local price semantics: vk_preis is GROSS. Group totals are reconciled to
    # once-rounded order gross; VAT is derived and HALF_UP rounded by tax group.
    from collections import defaultdict
    from decimal import Decimal, ROUND_HALF_UP, ROUND_FLOOR
    _CENT=Decimal("0.01");_MAX_TOTAL=Decimal("1000000000")
    def _cent(n):return n.quantize(_CENT,rounding=ROUND_HALF_UP)
    def _strmoney(n):return format(n,".2f")
    def _allocate(raw,total):
        floors=[n.quantize(_CENT,rounding=ROUND_FLOOR) for n in raw]
        count=int((total-sum(floors,Decimal(0)))/_CENT)
        if not 0<=count<=len(raw):raise ValueError("Rounded allocation invariant")
        for i in sorted(range(len(raw)),key=lambda i:(raw[i]-floors[i],-i),reverse=True)[:count]:floors[i]+=_CENT
        return floors
    by_rate=defaultdict(list)
    for i,line in enumerate(lines):
        by_rate[line["tax"]].append(i)
    total_raw=sum((line["raw"] for line in lines),Decimal(0))
    if total_raw>_MAX_TOTAL:
        raise ValueError("Draft total outside pilot limit")
    total_gross=_cent(total_raw)
    buckets={rate:sum((lines[i]["raw"] for i in ids),Decimal(0)) for rate,ids in by_rate.items()}
    rounded={rate:_cent(gross) for rate,gross in buckets.items()}
    rest=total_gross-sum(rounded.values(),Decimal(0))
    if rest:
        priority=sorted(buckets,key=lambda rate:(buckets[rate]-rounded[rate],rate),reverse=rest>0)
        for rate in priority[:int(abs(rest)/_CENT)]:
            rounded[rate]+=_CENT.copy_sign(rest)
    total_tax=Decimal("0.00")
    tax_groups=[]
    for rate in sorted(by_rate,reverse=True):
        ids=by_rate[rate]
        gross=rounded[rate]
        tax=_cent(gross*rate/(100+rate))
        gross_parts=_allocate([lines[i]["raw"] for i in ids],gross)
        # Distribute group VAT in proportion to already allocated gross cents,
        # ensuring every line net>=0, including zero-rounded micro-lines.
        tax_parts=_allocate([part*tax/gross for part in gross_parts],tax) if gross else [Decimal("0.00") for _ in ids]
        for i,gg,tt in zip(ids,gross_parts,tax_parts):
            lines[i]["dto"].update(gross=_strmoney(gg),vat=_strmoney(tt),net=_strmoney(gg-tt))
        total_tax+=tax
        tax_groups.append({"tax_rate":format(rate.normalize(),"f"),"gross":_strmoney(gross),
                           "vat":_strmoney(tax),"net":_strmoney(gross-tax)})
    return {"currency":"EUR","gross":_strmoney(total_gross),"vat":_strmoney(total_tax),
            "net":_strmoney(total_gross-total_tax),"tax_groups":tax_groups}



# Extended standalone invoice positions. The older frozen-order calculation and
# immutable legacy standalone snapshots remain deliberately untouched.
def _invoice_decimal(value,maximum,places):
    from decimal import Decimal
    if type(value) is not str or not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,"+str(places)+r"})?",value):raise ValueError("Ungültiger Dezimalwert.")
    n=Decimal(value)
    if n>Decimal(maximum):raise ValueError("Dezimalwert außerhalb des Entwurfsbereichs.")
    return format(n.normalize(),"f")


def _position_text(value,limit,*,multiline=False,required=False):
    if type(value) is not str or len(value)>limit or any(unicodedata.category(c).startswith("C") and not (multiline and c in "\n\r\t") for c in value):raise ValueError("Ungültiger Positionstext.")
    value=value.strip()
    if required and not value:raise ValueError("Positionsbezeichnung fehlt.")
    return value


def normalize_invoice_lines(lines):
    """Strict command-only fields; never accept caller snapshots or calculated totals."""
    from uuid import UUID
    from decimal import Decimal
    if type(lines) is not list or not 1<=len(lines)<=100:raise ValueError("Eine bis 100 Rechnungspositionen erforderlich.")
    common={"position_type","quantity","art","unit_gross","tax_rate","discount_percent","discount_amount"};result=[]
    for line in lines:
        if type(line) is not dict:raise ValueError("Ungültige Rechnungsposition.")
        kind=line.get("position_type","catalog")
        if kind not in ("catalog","free") or line.get("art") not in ("Ware","Dienstleistung"):raise ValueError("Positionsart fehlt.")
        extra={"product_id","product_revision"} if kind=="catalog" else {"name","description","unit"}
        if set(line)-common-extra:raise ValueError("Nicht freigegebene Positionsfelder.")
        quantity=_invoice_decimal(line.get("quantity"),"1000000",3)
        if Decimal(quantity)<=0:raise ValueError("Positive Menge erforderlich.")
        out={"position_type":kind,"quantity":quantity,"art":line["art"]}
        if kind=="catalog":
            ident=line.get("product_id");revision=line.get("product_revision")
            if type(ident) is not str or type(revision) is not int or not 1<=revision<2**63:raise ValueError("Artikelrevision fehlt.")
            out.update(product_id=str(UUID(ident)),product_revision=revision)
        else:
            out.update(name=_position_text(line.get("name"),500,required=True),description=_position_text(line.get("description",""),8000,multiline=True),unit=_position_text(line.get("unit",""),80))
        for field,maximum,places in (("unit_gross","1000000",4),("tax_rate","100",4),("discount_percent","100",2),("discount_amount","1000000000",2)):
            if field in line:out[field]=_invoice_decimal(line[field],maximum,places)
            elif kind=="free" and field in ("unit_gross","tax_rate"):raise ValueError("Preis und Steuersatz der freien Position fehlen.")
        if "discount_percent" in out and "discount_amount" in out:raise ValueError("Prozent- oder EUR-Rabatt auswählen, nicht beides.")
        result.append(out)
    return result


def invoice_position_snapshot(command,catalog=None):
    """Freeze provenance and effective price/tax. Catalog is resolved by backend or validated picker."""
    from copy import deepcopy
    line=deepcopy(command)
    if line["position_type"]=="catalog":
        if type(catalog) is not dict or not all(type(catalog.get(k)) is str and catalog[k] for k in ("artikelnr","name","unit_gross","tax_rate")):raise ValueError("Artikelstand fehlt.")
        original=deepcopy(catalog)
        original["unit_gross"]=_invoice_decimal(original["unit_gross"],"1000000",4)
        original["tax_rate"]=_invoice_decimal(original["tax_rate"],"100",4)
        line["catalog_snapshot"]=original
        effective=deepcopy(original)
        for key in ("unit_gross","tax_rate"):
            if key in line:effective[key]=line[key]
    else:
        if catalog is not None:raise ValueError("Freie Position darf keinen Artikelstand enthalten.")
        effective={"artikelnr":"","name":line["name"],"beschreibung":line["description"],"einheit":line["unit"],"unit_gross":line["unit_gross"],"tax_rate":line["tax_rate"]}
    line["product_snapshot"]=effective
    return line


def extended_invoice_amounts(data,details):
    """Exact two-stage discounts: position-specific first, then invoice percent.

    Rebuild from quantities/effective prices and explicit discount fields on every
    invocation. Never apply a percentage twice or trust caller calculated fields.
    """
    from copy import deepcopy
    from decimal import Decimal, ROUND_HALF_UP
    result=deepcopy(data);lines=result["lines"]
    if not 1<=len(lines)<=100:raise ValueError("Ungültiger Rechnungsstand.")
    fields={"position_type","quantity","art","unit_gross","tax_rate","discount_percent","discount_amount","product_id","product_revision","name","description","unit"}
    commands=normalize_invoice_lines([{k:v for k,v in line.items() if k in fields} for line in lines]);built=[]
    for line,cmd in zip(lines,commands):
        snap=invoice_position_snapshot(cmd,line.get("catalog_snapshot"))
        if snap["product_snapshot"]!=line["product_snapshot"]:raise ValueError("Abweichender Positionssnapshot.")
        product=snap["product_snapshot"]
        built.append({"dto":snap,"tax":Decimal(product["tax_rate"]),"raw":Decimal(cmd["quantity"])*Decimal(product["unit_gross"])})
    original=calculate_order_amounts(built);original_gross=Decimal(original["gross"]);base=[Decimal(x["dto"]["gross"]) for x in built]
    cents=Decimal("0.01");line_discounts=[];discounted=[]
    for item,gross in zip(built,base):
        line=deepcopy(item["dto"])
        discount=Decimal(line.get("discount_amount","0")) if "discount_amount" in line else (gross*Decimal(line.get("discount_percent","0"))/100).quantize(cents,rounding=ROUND_HALF_UP)
        if discount>gross:raise ValueError("Positionsrabatt übersteigt den Bruttobetrag der Position.")
        line_discounts.append(discount);line["gross"]=format(gross-discount,".2f");discounted.append(line)
    subtotal=original_gross-sum(line_discounts,Decimal(0))
    # The existing exact group/line gross/VAT allocator consumes post-line-discount cents.
    projected=invoice_amounts({"lines":discounted,"totals":{"currency":"EUR","gross":format(subtotal,".2f")}},details)
    for line,gross,ld in zip(projected["lines"],base,line_discounts):
        inv=Decimal(line["discount_gross"])
        line.update(original_gross=format(gross,".2f"),line_discount_gross=format(ld,".2f"),invoice_discount_gross=format(inv,".2f"),discount_gross=format(ld+inv,".2f"))
    result.update(calculation_version=2,lines=projected["lines"],original_gross=format(original_gross,".2f"),subtotal_after_line_discounts=format(subtotal,".2f"),line_discount_gross=format(sum(line_discounts,Decimal(0)),".2f"),invoice_discount_gross=projected["discount_gross"],discount_gross=format(original_gross-Decimal(projected["totals"]["gross"]),".2f"),discount_percent=projected["discount_percent"],totals=projected["totals"])
    return result
