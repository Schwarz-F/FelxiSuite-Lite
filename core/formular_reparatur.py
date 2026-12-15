"""Vorsichtige Reparaturen historischer Dokument-Formularkonfigurationen.

Nur eindeutig erkennbare Altzustände werden angepasst. Konfigurierbare
Benutzerfelder und individuelle Registerkarten bleiben ansonsten unberührt.
Die Reparatur arbeitet ausschließlich auf Kopien der übergebenen Daten.
"""
from __future__ import annotations

from copy import deepcopy

from core.formular_schema import DEFAULT_TABS, beispiel_reisekosten


def _titel(tabs):
    if not isinstance(tabs, list):
        return []
    return [str(t.get("titel", "")) for t in tabs if isinstance(t, dict)]


def repariere_reisekosten_layout(cfg):
    """Altes generisches Reisekostenformular in native Registerkarten wandeln.

    Nur der alte generische *unbelegte* Standardaufbau und eindeutig kaputte
    Referenzen auf die nativen Tabs werden einmalig korrigiert. Individuelle
    Formularänderungen dürfen nicht bei jedem Start wiederhergestellt werden.

    Returns:
        (konfiguration_als_kopie, wurde_repariert)
    """
    neu = deepcopy(cfg)
    if neu.get("_reise_layout_repariert_v3"):
        return neu, False

    tabs = neu.get("formular_tabs")
    felder = neu.get("formular_felder")
    if not isinstance(felder, list):
        felder = []
    native_tabs, native_felder = beispiel_reisekosten()
    native_names = {t["titel"] for t in native_tabs}
    alte_namen = [t["titel"] for t in DEFAULT_TABS]
    titel = _titel(tabs)
    generisch = not titel or titel == alte_namen

    if generisch and not felder:
        # Frühe Versionen hatten einen Word-Dokumenttyp mit generischem
        # Erstellungsdialog. Dessen leere Positionsseite war funktionslos.
        neu["formular_tabs"] = native_tabs
        neu["formular_felder"] = native_felder
        neu["formular_empfaenger"] = False
        neu["_reise_layout_repariert_v3"] = True
        return neu, True

    # Manche Altversionen haben bereits Reise-Felder, aber noch die
    # allgemeinen Standard-Tabs gespeichert. Nur fehlende *native*
    # Registerkarten reparieren; unbekannte Benutzer-Tabs nicht erfinden.
    feld_titel = {str(f.get("tab") or "") for f in felder if isinstance(f, dict)}
    fehlende = feld_titel - set(titel)
    if generisch and fehlende and fehlende <= native_names and feld_titel & native_names:
        native_reihenfolge = [deepcopy(t) for t in native_tabs]
        if titel == alte_namen:
            # Auch benutzerdefinierte Felder auf den früheren Standard-Tabs
            # nicht verlieren: entsprechende Tabs bleiben nach den nativen.
            belegte_alt_tabs = {f.get("tab") for f in felder if isinstance(f, dict)}
            native_reihenfolge.extend(deepcopy(t) for t in tabs
                                      if t.get("titel") in belegte_alt_tabs and
                                      t.get("titel") != "Allgemein")
        neu["formular_tabs"] = native_reihenfolge
        neu["_reise_layout_repariert_v3"] = True
        return neu, True

    return neu, False
