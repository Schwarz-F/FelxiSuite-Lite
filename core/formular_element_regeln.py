"""Datengetriebene Wenn-Dann-Regeln fuer native Dokumentformular-Elemente.

Ein Regelziel kann ein Standardbereich (z.B. ``empfaenger``), ein festes
Kopffeld (``ausgabe``), eine Word-Aktion oder eine ganze Registerkarte sein.
Die Renderersperre fuer Word-Ausgabetypen bleibt davon UNABHAENGIG erhalten.
Keine Qt-Abhaengigkeiten; Konfiguration ist JSON-serialisierbar.
"""

STANDARDZIELE = {
    "ausgabe": "Ausgabe / Brief-Ausgabetyp",
    "word_bearbeiten": "Word-Vorlage öffnen (Dokumenteneditor)",
    "word_platzhalter": "Word-Platzhalter vorschlagen (Typ-Editor)",
    "ausgabevorwahl": "Ausgabeformat vorbelegen (Typ-Editor)",
    "zahlungsziel": "Zahlungsziel (Tage)",
    "empfaenger": "Empfängerbereich",
    "positionen": "Positionen",
    "text": "Freitext",
    "bemerkung": "Bemerkung",
    "zahlung": "Zahlungsbereich",
    "skonto": "Skonto",
    "rechnungsangaben": "Lieferung und Leistung",
    "summe": "Gutscheinwert",
}
QUELLEN = {
    "pdf_engine": "Vorlagen-Engine",
    "ausgabeart": "Ausgabeart (Dokument / Bon)",
    "zahlung": "Zahlungseinstellung",
}
MODI = {
    "zeigen_wenn": "Nur anzeigen, wenn",
    "verbergen_wenn": "Ausblenden, wenn",
    "aktivieren_wenn": "Nur aktivieren, wenn",
    "deaktivieren_wenn": "Deaktivieren, wenn",
}
VERGLEICHE = {"ist": "ist", "ist_nicht": "ist nicht"}


def validiere_element_regeln(regeln, tabs=None, felder=None):
    """Streng validieren; ungenutzte Konfiguration nie stillschweigend löschen."""
    if not isinstance(regeln, list):
        raise ValueError("Formularregeln müssen als Liste gespeichert sein")
    tabs = {str(tab.get("titel", "")) for tab in (tabs or [])}
    custom = {str(f.get("key", "")): f for f in (felder or [])}
    result = []
    seen = set()
    for rule in regeln:
        if not isinstance(rule, dict):
            raise ValueError("Formularregel muss ein Objekt sein")
        ziel = str(rule.get("ziel") or "")
        quelle = str(rule.get("quelle") or "")
        modus = str(rule.get("modus") or "")
        vergleich = str(rule.get("vergleich") or "ist")
        wert = str(rule.get("wert") or "").strip()
        if ziel.startswith("tab:"):
            if ziel[4:] not in tabs or ziel[4:] == "Allgemein":
                raise ValueError(f"Nicht bearbeitbare Registerkarte: {ziel}")
        elif ziel.startswith("feld:"):
            if ziel[5:] not in custom:
                raise ValueError(f"Feld der Regel existiert nicht: {ziel}")
        elif ziel not in STANDARDZIELE:
            raise ValueError(f"Unbekanntes Regelziel: {ziel}")
        if quelle.startswith("feld:"):
            name = quelle[5:]
            if name not in custom or custom[name].get("typ") not in ("Auswahl", "Ja/Nein"):
                raise ValueError(f"Regelquelle muss ein Auswahl-/Ja-Nein-Feld sein: {quelle}")
        elif quelle not in QUELLEN:
            raise ValueError(f"Unbekannte Regelquelle: {quelle}")
        if modus not in MODI or vergleich not in VERGLEICHE or not wert or len(wert) > 200:
            raise ValueError(f"Ungültige Bedingung für: {ziel}")
        if ziel.startswith("feld:") and ziel == quelle:
            raise ValueError("Ein Feld darf seine eigene Sichtbarkeit nicht steuern")
        if ziel in seen:
            raise ValueError(f"Nur eine Wenn-Dann-Regel pro Element möglich: {ziel}")
        seen.add(ziel)
        result.append({"ziel": ziel, "quelle": quelle, "vergleich": vergleich,
                       "wert": wert, "modus": modus})
    return result


def regelkontext(cfg, feldwerte=None):
    cfg = cfg or {}
    result = {
        "pdf_engine": str(cfg.get("pdf_engine") or "reportlab").lower(),
        "ausgabeart": "bon" if cfg.get("bon_only") else "dokument",
        "zahlung": str(cfg.get("zahlung") or "pflicht").lower(),
    }
    for key, value in (feldwerte or {}).items():
        result["feld:" + str(key)] = "Ja" if value is True else "Nein" if value is False else str(value or "")
    return result


def element_zustand(regeln, ziel, kontext, *, sichtbar=True, aktiv=True):
    """Ausgangszustand mit EINER Regel einschränken, ohne Engine-Sperre zu lockern.

    Ein Regelmatch setzt nur den gewünschten Anzeige-/Aktivzustand. Ein nicht
    passender 'zeigen_wenn'-Fall ist unsichtbar, ein nicht passender
    'verbergen_wenn'-Fall sichtbar. Technische Basissperren bleiben bestehen.
    """
    for rule in regeln or []:
        if not isinstance(rule, dict) or rule.get("ziel") != ziel:
            continue
        wert = str(kontext.get(rule.get("quelle"), "")).strip().casefold()
        erwartet = str(rule.get("wert", "")).strip().casefold()
        match = wert == erwartet
        if rule.get("vergleich") == "ist_nicht":
            match = not match
        modus = rule.get("modus")
        if modus == "zeigen_wenn":
            sichtbar = sichtbar and match
        elif modus == "verbergen_wenn":
            sichtbar = sichtbar and not match
        elif modus == "aktivieren_wenn":
            aktiv = aktiv and match
        elif modus == "deaktivieren_wenn":
            aktiv = aktiv and not match
        break
    return bool(sichtbar), bool(aktiv)


STANDARDREGELN = (
    {"ziel": "word_platzhalter", "quelle": "pdf_engine", "vergleich": "ist",
     "wert": "word", "modus": "zeigen_wenn"},
    {"ziel": "ausgabevorwahl", "quelle": "pdf_engine", "vergleich": "ist",
     "wert": "reportlab", "modus": "aktivieren_wenn"},
)


def startregeln(cfg):
    """Vorbelegung für alte Dokumenttypen; explizite Benutzerwahl respektieren.

    Die vormals fest codierten Standardabhängigkeiten werden damit sichtbar
    und können in der Regelverwaltung des Dokumenttyps angepasst werden.
    """
    if isinstance(cfg, dict) and "formular_element_regeln" in cfg:
        return [dict(rule) for rule in (cfg.get("formular_element_regeln") or [])]
    return [dict(rule) for rule in STANDARDREGELN]
