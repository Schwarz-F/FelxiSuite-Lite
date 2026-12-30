"""Incoming variant of the existing compact portable invoice, no second style."""
from copy import deepcopy
import re

CODE="creditor_invoice"
MARKER="_sortware_creditor_invoice_template"
META_TEXT="Original-Rechnungsnr.: {{beleg.originalbelegnummer}}<br/>Original-Rechnungsdatum: {{beleg.originalbelegdatum}}<br/>Erfasst von: {{beleg.bearbeiter}}"
REQUIRED={"beleg.titel","beleg.originalbelegnummer","beleg.originalbelegdatum","beleg.bearbeiter","beleg.gesamt","beleg.intro_text","beleg.bemerkung"}
COLUMNS={"name","menge","preis_fmt","gesamt_fmt"}
OUTGOING_MARKER=re.compile(r"(?:zahlung|payment|qr|iban|bank|kasse|tse|paypal|gutschein|offen|forderung|signature)",re.I)
OUTGOING_LITERAL=re.compile(r"(?:bitte\s+(?:ueberweisen|überweisen|zahlen)|zahlungsaufforderung|offener saldo|offene forderung|pay\s+now|girocode|paypal\.me|qr[- ]?code|zahlbar bis|(?:\biban\b|\bbic\b))",re.I)


def _nodes(spec):
    return [*spec.get("story",[]),*(n for group in spec.get("decorations",{}).values() for n in group)]


def _strings(value):
    if type(value) is str:yield value
    elif type(value) is list:
        for i in value:yield from _strings(i)
    elif type(value) is dict:
        for item in value.values():yield from _strings(item)


def no_outgoing_content(spec,*,template=False):
    for node in _nodes(spec):
        if node["type"]=="image":raise ValueError("Creditor draft template may not contain independent payment or QR images")
        for value in _strings({k:v for k,v in node.get("props",{}).items() if k not in ("file",)}):
            markers=re.findall(r"\{\{\s*([\w.]+)\s*\}\}",value)
            for marker in markers:
                if marker in ("beleg.zahlungsreferenz",):continue
                if OUTGOING_MARKER.search(marker) or marker in ("beleg.nummer","beleg.nummer_label","beleg.bestellnr","kunde.kundennr"):raise ValueError("Outgoing payment or customer-number field forbidden in creditor preview")
            if OUTGOING_LITERAL.search(value):raise ValueError("Outgoing payment demand forbidden in creditor preview")


def creditor_variant(base):
    """Reuse the actual selected portable invoice layout; replace just content."""
    from server.portable_design import validate_design
    clean=validate_design(base,"template");spec=deepcopy(clean)
    title=[n for n in spec["story"] if n["type"] in ("paragraph","heading") and "{{beleg.titel}}" in n["props"].get("text","")]
    details=[n for n in spec["story"] if n["type"] in ("paragraph","heading") and "{{beleg.nummer}}" in n["props"].get("text","")]
    if len(title)!=1 or len(details)!=1 or title[0] is details[0]:raise ValueError("Exact compact invoice title and detail block required")
    # Keep existing fonts, position table, spacing, page and styles intact.
    details[0]["props"]["text"]=META_TEXT
    spec[MARKER]=1
    return validate_creditor_design(spec)


def validate_creditor_design(spec):
    from server.portable_design import validate_design
    if type(spec) is not dict or type(spec.get(MARKER)) is not int or spec[MARKER]!=1:
        raise ValueError("Exact creditor-layout marker required")
    ordinary=deepcopy(spec);ordinary.pop(MARKER)
    clean=validate_design(ordinary,"template")
    no_outgoing_content(clean,template=True)
    visible_markers=set()
    for n in clean["story"]:
        if n["type"] in ("paragraph","heading"):
            visible_markers.update(re.findall(r"\{\{\s*([\w.]+)\s*\}\}",n["props"].get("text","")))
    if not REQUIRED<=visible_markers:raise ValueError("Required incoming invoice metadata or totals layout missing")
    tables=[n for n in clean["story"] if n["type"]=="table" and n["props"].get("sortwareRows")=="positionen"]
    if len(tables)!=1:raise ValueError("Exactly one original invoice position table required")
    columns={v.split(":",1)[0].strip() for v in tables[0]["props"].get("sortwareColumns","").split(";")}
    if not COLUMNS<=columns:raise ValueError("Incoming invoice must display original quantity, price and total")
    clean[MARKER]=1
    return clean
