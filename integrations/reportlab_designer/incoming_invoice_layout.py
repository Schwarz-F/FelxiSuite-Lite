"""Creditor variant of the exact native compact invoice, not a second style."""
from copy import deepcopy
import re

_LAYOUT_VERSION=2


def _previous_default(entry):
    s=entry.get("spec",{});meta=entry.get("meta",entry)
    return (meta.get("builtin_key")=="native_eingangsrechnung" and int(meta.get("revision",0))==1 and s.get("_sortware_eingangsrechnung") is True
            and not s.get("_sortware_eingangsrechnung_layout_version")
            and {n.get("id") for n in s.get("story",[])}=={"creditor_title","creditor_notice","creditor_supplier","creditor_details","creditor_positions_label","creditor_positions","creditor_total","creditor_note"}
            and set(s.get("styles",{}))=={"creditorTitle","creditorBody","creditorLabel"})


def eingangsrechnung_spec(base=None):
    # Route through the same actual compact invoice design as normal debtor
    # invoices. Preserve positions, taxes, fonts, margins, line weights and header.
    if base is None:
        from .system_templates import systemvorlage
        base=systemvorlage("Rechnung")
    spec=deepcopy(base)
    spec["name"]="Eingangsrechnung";spec.setdefault("meta",{})["title"]="Eingangsrechnung"
    spec["_sortware_eingangsrechnung"]=True;spec["_sortware_eingangsrechnung_layout_version"]=_LAYOUT_VERSION
    def text(node):return str(node.get("props",{}).get("text",""))
    def visit(nodes):
        for node in nodes:
            props=node.get("props",{})
            if node.get("type")=="document_header":
                original=props.get("details_text","")
                props["details_text"]=re.sub(r"\{\{#empfaenger.kundennr\}\}.*?\{\{/empfaenger.kundennr\}\}","",original)
            if "text" in props and "Offener Saldo" in props["text"]:
                props["text"]=props["text"].replace("Offener Saldo","Offene Verbindlichkeit")
            visit(node.get("children") or [])
    story=spec.get("story") or []
    # Do not keep sales payment block / card / TSE slots in a creditor layout.
    def payment(node):return any(marker in text(node) for marker in ("{{#zahlung_zeilen}}","{{#kasse.karte}}","{{#kasse.tse}}")) or any(payment(ch) for ch in node.get("children",[]))
    story[:]=[node for node in story if not payment(node)]
    title_idx=next((i for i,n in enumerate(story) if "{{titel}}" in text(n) and "{{nummer}}" in text(n)),None)
    if title_idx is None:raise ValueError("Standard-Rechnungstitel nicht gefunden")
    # Reuse the stock intro paragraph instead of a new table or extra block.
    # Compact paired fields appear only when populated, with the original
    # invoice's font and paragraph spacing.
    def optional(key,label,separator=" &nbsp; &nbsp; "):
        return "{{#"+key+"}}"+label+": {{"+key+"}}"+separator+"{{/"+key+"}}"
    lines=(optional("beleg.originalbelegnummer","Original-Rechnungsnr.")+optional("beleg.originalbelegdatum","Original-Rechnungsdatum","<br/>")+
           optional("kunde.lieferantennr","Lieferantennr.")+optional("beleg.eingangsdatum","Eingangsdatum","<br/>")+
           optional("beleg.kostenkategorie","Kostenkategorie")+optional("beleg.zahlungsreferenz","Zahlungsreferenz","<br/>"))
    for node in story:
        if "{{#intro_text}}" in text(node):
            node["props"]["text"]='<font size="8.0" name="Helvetica">'+lines+'Interne Erfassung</font>'
            break
    else:raise ValueError("Standard-Rechnungseinleitung nicht gefunden")
    visit(story)
    for nodes in spec.get("decorations",{}).values():
        visit(nodes)
        for node in nodes:
            if node.get("type")=="word_band":
                node["children"]=[ch for ch in node.get("children",[]) if not any(marker in text(ch) for marker in ("{{#firma.iban}}",))]
    return spec


def standard_eingangsrechnung_sichern(bibliothek):
    key="native_eingangsrechnung"
    item=next((m for m in bibliothek.liste() if m.get("builtin_key")==key),None)
    if item is None:
        spec=eingangsrechnung_spec()
        item=bibliothek.anlegen(spec["name"],dokumenttyp="Eingangsrechnung",spec=spec,builtin_key=key)
    elif _previous_default(bibliothek.hole(item["id"])):
        # Upgrade only the earlier generated revision; retain individually edited variants.
        spec=eingangsrechnung_spec()
        item=bibliothek.speichern(item["id"],spec,erwartet=item["revision"])
    return item
