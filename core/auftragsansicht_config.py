"""Spalten und sichtbare Filter der Auftragsübersicht, profilbezogen."""
from settings import load_ui_state, save_ui_state

SPALTEN = ("Nummer", "Typ", "Empfänger/Info", "Unternehmen", "Datum",
           "Uhrzeit", "Fällig", "Gesamtbetrag", "Bezahlt", "Restbetrag", "Status", "Frist")
FILTER_STANDARD = ("alle", "ausgang", "eingang")


def filter_ids():
    from core.beleg_kategorien import konfiguration
    alle = list(FILTER_STANDARD) + ["kategorie:" + x for x in konfiguration()["kategorien"]
                                         if x not in ("Debitoren", "Kreditoren")]
    daten = load_ui_state().get("auftraege_filter_anzeige")
    if not isinstance(daten, list):
        return alle
    auswahl = [key for key in daten if key in alle]
    return auswahl or ["alle"]


def filter_speichern(ids):
    if not isinstance(ids, list) or not ids:
        raise ValueError("Mindestens ein Filter muss sichtbar bleiben.")
    state = load_ui_state()
    state["auftraege_filter_anzeige"] = list(dict.fromkeys(ids))
    save_ui_state(state)


def spalten_speichern(sichtbar, reihenfolge):
    state = load_ui_state()
    state.setdefault("spalten", {})["auftraege.belege"] = {
        "sichtbar": [x for x in sichtbar if x in SPALTEN] or ["Nummer"],
        "reihenfolge": [x for x in reihenfolge if x in SPALTEN]}
    save_ui_state(state)
