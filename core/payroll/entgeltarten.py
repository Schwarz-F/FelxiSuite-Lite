"""Entgeltarten: konfigurierbare Entgelt- und Abzugsarten mit Eigenschaften.

Standard-Entgeltarten (kann unter Personal→Einstellungen erweitert werden):
Jede Art: key, bezeichnung, richtung (entgelt|abzug), steuerpflichtig,
sv_pflichtig, laufend (True) oder einmalzahlung, berechnungsart
(stunden|gehalt|betrag|prozent), basis (bei Prozent: 'brutto').
"""
DEFAULT_ENTGELTARTEN = [
    {"key": "grundgehalt", "bezeichnung": "Grundgehalt / Monatslohn",
     "richtung": "entgelt", "steuerpflichtig": True, "sv_pflichtig": True,
     "laufend": True, "berechnungsart": "gehalt"},
    {"key": "stundenlohn", "bezeichnung": "Stundenlohn (Ist-Stunden)",
     "richtung": "entgelt", "steuerpflichtig": True, "sv_pflichtig": True,
     "laufend": True, "berechnungsart": "stunden"},
    {"key": "ueberstunden", "bezeichnung": "Überstunden",
     "richtung": "entgelt", "steuerpflichtig": True, "sv_pflichtig": True,
     "laufend": True, "berechnungsart": "stunden"},
    {"key": "zuschlaege", "bezeichnung": "Zuschläge (Sam/So/Feiertag/Nacht)",
     "richtung": "entgelt", "steuerpflichtig": True, "sv_pflichtig": True,
     "laufend": True, "berechnungsart": "betrag"},
    {"key": "urlaubskrank", "bezeichnung": "Urlaubs-/Krankheitsentgelt",
     "richtung": "entgelt", "steuerpflichtig": True, "sv_pflichtig": True,
     "laufend": True, "berechnungsart": "betrag"},
    {"key": "zulage", "bezeichnung": "Schicht-/Leistungszulage",
     "richtung": "entgelt", "steuerpflichtig": True, "sv_pflichtig": True,
     "laufend": True, "berechnungsart": "betrag"},
    {"key": "bonus", "bezeichnung": "Bonus / Prämie",
     "richtung": "entgelt", "steuerpflichtig": True, "sv_pflichtig": True,
     "laufend": False, "berechnungsart": "betrag"},
    {"key": "weihnachtsgeld", "bezeichnung": "Weihnachtsgeld (sonstiger Bezug)",
     "richtung": "entgelt", "steuerpflichtig": True, "sv_pflichtig": True,
     "laufend": False, "berechnungsart": "betrag"},
    {"key": "sachbezug", "bezeichnung": "Sachbezug / geldwerter Vorteil",
     "richtung": "entgelt", "steuerpflichtig": True, "sv_pflichtig": True,
     "laufend": True, "berechnungsart": "betrag"},
    {"key": "steuerfrei", "bezeichnung": "Steuerfreie Bezüge",
     "richtung": "entgelt", "steuerpflichtig": False, "sv_pflichtig": False,
     "laufend": True, "berechnungsart": "betrag"},
    {"key": "vl", "bezeichnung": "Vermögenswirksame Leistungen",
     "richtung": "abzug", "steuerpflichtig": True, "sv_pflichtig": True,
     "laufend": True, "berechnungsart": "betrag"},
    {"key": "bav", "bezeichnung": "Betriebliche Altersvorsorge (bAV)",
     "richtung": "abzug", "steuerpflichtig": False, "sv_pflichtig": True,
     "laufend": True, "berechnungsart": "betrag"},
    {"key": "abzug_sonst", "bezeichnung": "Sonstiger Abzug (Vorschuss, Anzahlung)",
     "richtung": "abzug", "steuerpflichtig": False, "sv_pflichtig": False,
     "laufend": True, "berechnungsart": "betrag"},
]


def zusammenfuehren(eigene):
    """Nutzerdefinierte Entgeltarten mit den Defaults mischen
    (eigene überschreiben/ergänzen, Defaults mit gleichem Key bleiben)."""
    basis = {e["key"]: dict(e) for e in DEFAULT_ENTGELTARTEN}
    for e in eigene or ():
        k = e.get("key")
        if not k:
            continue
        if k in basis:
            basis[k].update(e)
        else:
            basis[k] = dict(e)
    return list(basis.values())


def entgeltarten_nach_richtung(arten):
    out = {"entgelt": [], "abzug": []}
    for a in arten:
        out.setdefault(a.get("richtung", "entgelt"), []).append(a)
    return out
