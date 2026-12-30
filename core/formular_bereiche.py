"""Abgleich konfigurierter Standardbereiche mit tatsächlichen Editor-Widgets.

Die Registry kann alte, inzwischen inaktive Standardbereiche enthalten. Diese
werden im echten Erstellungsdialog vom Dokumenttyp (editor_felder, zahlung,
Belegart) ausgeblendet. Damit der Formulardesigner nicht irreführend Häkchen
zeigt, filtert er diese Bereiche beim Anzeigen. Benutzerdefinierte Felder und
Registerkarten werden niemals verändert.
"""
from __future__ import annotations

from copy import deepcopy

from core.formular_schema import BEREICHE


def verfuegbare_bereiche(cfg: dict, typ_name: str = "", ist_auftrag: bool = False) -> set[str]:
    """Standardbereiche, die der entsprechende reale Editor anbieten kann."""
    cfg = cfg or {}
    typ = str(typ_name or "").strip()
    # Individuelle Auftragslayouts bleiben erhalten. Der Rechnungsblock
    # ist ausschließlich in Rechnungsformularen verfügbar.
    if not cfg or ist_auftrag:
        return set(BEREICHE) - ({"text"} if typ == "Rechnung" and not ist_auftrag else {"text", "rechnungsangaben"})
    editor_felder = cfg.get("editor_felder")
    aktive = None
    if isinstance(editor_felder, list) and editor_felder:
        aktive = set(editor_felder)

    def aktiv(key: str) -> bool:
        return aktive is None or key in aktive

    erlaubt = {"kopf", "empfaenger"}
    if typ != "Gutschein" and aktiv("positionen"):
        erlaubt.add("positionen")
    if typ == "Gutschein":
        erlaubt.add("summe")
    if aktiv("bemerkung"):
        erlaubt.add("bemerkung")
    if aktiv("zahlung") and cfg.get("zahlung", "optional") != "keine":
        erlaubt.add("zahlung")
    if typ == "Rechnung":
        erlaubt.update(("skonto", "rechnungsangaben"))
    return erlaubt


def sichtbare_bereiche_in_tabs(tabs: list[dict], cfg: dict, typ_name: str = "",
                              ist_auftrag: bool = False) -> list[dict]:
    """Nicht darstellbare alte Standardbereiche nur aus der Editoransicht entfernen.

    Die Datenquelle selbst bleibt unangetastet, bis der Benutzer explizit
    »Änderungen speichern« wählt. Freie Felder und alle Tabs bleiben bestehen.
    """
    erlaubt = verfuegbare_bereiche(cfg, typ_name, ist_auftrag)
    result = deepcopy(tabs)
    for tab in result:
        tab["bereiche"] = [key for key in tab.get("bereiche", []) if key in erlaubt]
    return result


# Erst die nach dieser Korrektur im Designer gespeicherte Zuordnung ist
# eindeutig eine bewusste Benutzerwahl. Alte Standardregistries konnten
# "Weitere Angaben" durch den bisherigen Fallback automatisch speichern.
RECHNUNGSANGABEN_POSITION_V2 = "formular_rechnungsangaben_position_v2"


def rechnungsangaben_in_tabs(tabs, cfg, typ_name):
    """Einheitliche Rechnungs-Standardansicht auch bei alten Datenprofilen.

    Die aktuelle Ansicht ergänzt den Block direkt hinter der Dokumentgruppe
    in Allgemein. Die frühere automatische Platzierung in Weitere Angaben
    wird korrigiert, ohne andere Registerkarten oder Felder zu verändern.
    Explizit deaktivierte Blöcke und benutzerdefinierte Registerkarten sowie
    nach der Korrektur gespeicherte Benutzerwünsche bleiben erhalten.
    Die Eingabe-Registry wird nicht verändert oder automatisch geschrieben.
    """
    if typ_name != "Rechnung":
        return tabs
    block = "rechnungsangaben"
    cfg = cfg or {}
    zugeordnet = next((tab for tab in tabs if block in tab.get("bereiche", [])), None)
    if not cfg.get("formular_rechnungsangaben_aktiv", True):
        # Auch eine widersprüchliche alte Registry darf die ausdrückliche
        # Deaktivierung nicht durch die Liste wieder rückgängig machen.
        if zugeordnet is None:
            return tabs
        result = deepcopy(tabs)
        for tab in result:
            tab["bereiche"] = [key for key in tab["bereiche"] if key != block]
        return result
    if zugeordnet is not None and (zugeordnet.get("titel") != "Weitere Angaben"
            or cfg.get(RECHNUNGSANGABEN_POSITION_V2) is True):
        return tabs
    result = deepcopy(tabs)
    for tab in result:
        tab["bereiche"] = [key for key in tab.get("bereiche", []) if key != block]
    allgemein = next((tab for tab in result if tab.get("titel") == "Allgemein"), None)
    if allgemein is None:
        allgemein = {"titel": "Allgemein", "bereiche": ["kopf"]}
        result.insert(0, allgemein)
    bereiche = allgemein["bereiche"]
    position = bereiche.index("kopf") + 1 if "kopf" in bereiche else 0
    bereiche.insert(position, block)
    return result
