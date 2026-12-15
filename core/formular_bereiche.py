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


def rechnungsangaben_in_tabs(tabs, cfg, typ_name):
    """Rechnungsformulare ohne gespeicherte Blockauswahl kompatibel ergänzen."""
    if typ_name != "Rechnung" or not cfg.get("formular_rechnungsangaben_aktiv", True):
        return tabs
    if any("rechnungsangaben" in tab["bereiche"] for tab in tabs):
        return tabs
    result = deepcopy(tabs)
    tab = next((t for t in result if t["titel"] == "Weitere Angaben"), None)
    if tab is None:
        result.append({"titel": "Weitere Angaben", "bereiche": ["rechnungsangaben"]})
    else:
        tab["bereiche"].append("rechnungsangaben")
    return result
