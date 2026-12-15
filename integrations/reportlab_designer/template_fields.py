"""Gemeinsamer ReportLab-Feldkatalog für Designer, Dokumenttypen und Renderpfad.

Nur Spezifikationsanalyse, keine Datenbank oder Qt-Abhängigkeiten.
"""
import re

_VARIABLE = re.compile(r"\{\{\s*([A-Za-z_]\w*(?:\.[A-Za-z_]\w*){0,7})\s*\}\}")
_ID = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,79}$")
_SYSTEM = frozenset(("firma", "kunde", "beleg", "position"))

def vorlagen_felder(spec):
    """Erkennt explizite benutzerdefinierte Text- und Bild-IDs rekursiv.

    Unterstützt `{{custom.mein_feld}}`, `{{formular.mein_feld}}` und
    `{{beleg.formular_werte.mein_feld}}` sowie Bild-IDs `bild.logo2`.
    """
    daten = {}
    def visit(nodes):
        for node in nodes or []:
            if not isinstance(node, dict):
                continue
            props = node.get("props") or {}
            if node.get("type") == "image":
                ident = str(props.get("sortwareImageId") or "")
                if ident.startswith("bild.") and _ID.fullmatch(ident[5:]):
                    daten.setdefault("bild." + ident[5:], "Bild")
            def scan(text):
                if not isinstance(text, str):
                    return
                for match in _VARIABLE.finditer(text):
                    key = match.group(1)
                    if key.startswith("custom.") or key.startswith("formular."):
                        name = key.split(".", 1)[1]
                    elif key.startswith("beleg.formular_werte."):
                        name = key[len("beleg.formular_werte."):]
                    elif key.split(".", 1)[0] not in _SYSTEM:
                        name = key
                    else:
                        continue
                    if name and all(_ID.fullmatch(x) for x in name.split(".")):
                        daten.setdefault(name, "Text")
            for attr in ("text", "title", "subtitle", "caption"):
                scan(props.get(attr))
            for row in props.get("data") or [] if isinstance(props.get("data"), list) else []:
                if isinstance(row, list):
                    for cell in row:
                        scan(cell)
            visit(node.get("children"))
    visit(spec.get("story"))
    for nodes in (spec.get("decorations") or {}).values():
        if isinstance(nodes, list): visit(nodes)
    return daten

def schluessel_fuer_vorlage(bibliothek, ident):
    if not ident:
        return {}
    return vorlagen_felder(bibliothek.hole(ident)["spec"])
