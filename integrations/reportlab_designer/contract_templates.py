"""Native, zentrale Vertragsvorlagen ohne Abhängigkeit von Word-Ableitungen."""
from pathlib import Path

from core import storage
from .vendor.sortware_library import Bibliothek, VorlagenFehler
from .vendor import vertrags_demo

DIENST = vertrags_demo.TYP
REISE = "vertrag.reise"
VERTRAGSTYPEN = {DIENST: "Dienstleistungsvertrag", REISE: "Reisevertrag"}


def zentrale_bibliothek():
    return Bibliothek(Path(storage.data_dir()) / "vorlagen" / "reportlab_designer")


def standardvertraege_sichern(bibliothek):
    from pdfs import reisevertrag

    factories = {DIENST: lambda: vertrags_demo.startvorlage(prototyp=False),
                 REISE: reisevertrag.startvorlage}
    vorhandene = {item.get("builtin_key"): item for item in bibliothek.liste()}
    result = []
    for typ, name in VERTRAGSTYPEN.items():
        key = "native_" + typ
        item = vorhandene.get(key)
        if item is None:
            spec = factories[typ]()
            item = bibliothek.anlegen(name, dokumenttyp=typ, spec=spec, builtin_key=key)
        elif typ == REISE and item.get("revision") == 1:
            # Upgrade only the exact old generated layout, not any contract
            # which has deliberately moved or removed its fields.
            from copy import deepcopy
            new = factories[typ]()
            old = deepcopy(new)
            old["story"] = [node for node in old["story"] if node.get("id") != "reisevertrag-issuer"]
            if bibliothek.hole(item["id"])["spec"] == old:
                item = bibliothek.speichern(item["id"], new, erwartet=1)
        result.append(item)
    return result


def zentrale_vertragsvorlage(typ, bibliothek=None):
    if typ not in VERTRAGSTYPEN:
        raise VorlagenFehler("Unbekannter Vertragstyp.")
    bibliothek = bibliothek or zentrale_bibliothek()
    standard = next(item for item in standardvertraege_sichern(bibliothek) if item["dokumenttyp"] == typ)
    # Nur eine ausdrückliche globale Zuordnung kann die native Standardvorlage
    # ersetzen; niemals passende Altzuordnungen anderer Firmen erraten.
    ident = bibliothek.zuordnungen().get(typ + "\n")
    if ident:
        fremd = next((m for m in bibliothek.liste() if m["id"] == ident), None)
        if fremd and not fremd.get("unternehmen") and fremd.get("dokumenttyp") == typ:
            return bibliothek.hole(ident)
    return bibliothek.hole(standard["id"])

 
def dienst_prototyp_in_firmenvorlage(prototyp):
    from copy import deepcopy

    spec = deepcopy(prototyp)
    for node in spec["story"]:
        props = node.get("props", {})
        if isinstance(props.get("text"), str) and props["text"].startswith("Prototyp mit fiktiven Daten · "):
            props["text"] = props["text"].replace(
                "Prototyp mit fiktiven Daten · ", "Vertragsnummer: ", 1)
    for feld in (spec, spec.get("meta") or {}):
        for key in ("name", "title"):
            if feld.get(key) == vertrags_demo.TITEL:
                feld[key] = VERTRAGSTYPEN[DIENST]
    return spec


def ist_unbearbeiteter_altstandard(doc):
    """Erkennt ausschließlich vollständige bekannte Altstände der Revision 1."""
    if doc.get("revision") != 1 or doc.get("meta", {}).get("dokumenttyp") != DIENST:
        return False
    original = vertrags_demo.startvorlage()
    umbenannt = dienst_prototyp_in_firmenvorlage(original)
    return doc.get("spec") in (original, umbenannt)
