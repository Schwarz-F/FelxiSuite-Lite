"""Reihenfolge fester und benutzerdefinierter Dokument-Registerkarten.

Headless testbar, dieselbe Regel gilt im Designer und im Erstellungsdialog.
"""
SYSTEM_ANHAENGE = "Anhänge"


def anhaenge_position(cfg, anzahl_form_tabs):
    """Einfügeposition des System-Tabs, mindestens hinter 'Allgemein'."""
    wert = (cfg or {}).get("formular_anhaenge_position", anzahl_form_tabs)
    try:
        index = int(wert)
    except (TypeError, ValueError):
        index = anzahl_form_tabs
    return max(1, min(index, max(1, anzahl_form_tabs)))


def tab_reihenfolge(tabs, cfg):
    """Namen der Tabs inklusive einmaligem Systemtab 'Anhänge'."""
    namen = [str(t["titel"]) for t in tabs if t.get("titel") != SYSTEM_ANHAENGE]
    if not namen or namen[0] != "Allgemein":
        raise ValueError("Der erste Formular-Tab muss Allgemein sein")
    if (cfg or {}).get("formular_anhaenge_aktiv", True):
        namen.insert(anhaenge_position(cfg, len(namen)), SYSTEM_ANHAENGE)
    return namen
