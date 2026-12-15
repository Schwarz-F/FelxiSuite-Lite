"""Fehlertolerante, lesende Vorschau für individuell konfigurierte Formulare.

Die Vorschau darf nie die gesamte Tab-Liste durch ein Default-Formular
ersetzen, nur weil ein einzelnes (z. B. älteres) Feld ungültig geworden ist.
Speichern bleibt streng validiert. Diese Funktion verändert keine Daten.
"""
from __future__ import annotations

from core.formular_schema import BEREICHE, DEFAULT_TABS, validiere_felder, validiere_tabs


def vorschau_daten(raw_tabs, raw_felder, empfaenger=True):
    """Rückgabe (tabs, felder, warnungen), auch bei kaputten Einzel-Feldern."""
    warnungen = []
    try:
        tabs = validiere_tabs(raw_tabs if raw_tabs is not None else DEFAULT_TABS,
                              empfaenger_anzeigen=empfaenger)
    except (TypeError, ValueError, AttributeError) as exc:
        warnungen.append(f"Registerkarten: {exc}")
        # Fehlende/duplizierte Bereiche nur für die Vorschau auslassen,
        # vorhandene Tab-Titel und ihre Reihenfolge aber bewahren.
        tabs = []
        titel_gesehen, bereiche_gesehen = set(), set()
        for item in raw_tabs if isinstance(raw_tabs, list) else []:
            if not isinstance(item, dict):
                continue
            titel = str(item.get("titel", "")).strip()
            if not titel or titel in titel_gesehen or titel == "Anhänge":
                continue
            titel_gesehen.add(titel)
            bereiche = []
            for b in item.get("bereiche", []):
                if b in BEREICHE and b not in bereiche_gesehen:
                    bereiche.append(b)
                    bereiche_gesehen.add(b)
            tab = {"titel": titel, "bereiche": bereiche}
            if item.get("feldtitel"):
                tab["feldtitel"] = str(item["feldtitel"])
            tabs.append(tab)
        # Immer eine gültige erste Seite anbieten, nichts umsortieren außer Allgemein.
        if not any(t["titel"] == "Allgemein" for t in tabs):
            tabs.insert(0, {"titel": "Allgemein", "bereiche": ["kopf"]})
        else:
            allgemein = next(t for t in tabs if t["titel"] == "Allgemein")
            tabs.remove(allgemein)
            tabs.insert(0, allgemein)
            # Auch im Fehlertoleranzpfad die vom Benutzer gewählte
            # Block-Reihenfolge unverändert lassen. Fehlendes Pflichtfeld
            # nur ergänzen; vorhandene Bereiche keinesfalls verschieben.
            if "kopf" not in allgemein["bereiche"]:
                allgemein["bereiche"].insert(0, "kopf")
            if empfaenger and "empfaenger" not in allgemein["bereiche"]:
                allgemein["bereiche"].insert(
                    allgemein["bereiche"].index("kopf") + 1, "empfaenger")
            for tab in tabs[1:]:
                tab["bereiche"] = [x for x in tab["bereiche"] if x not in ("kopf", "empfaenger")]
        if not empfaenger:
            tabs[0]["bereiche"] = [x for x in tabs[0]["bereiche"] if x != "empfaenger"]

    felder = [dict(f) for f in raw_felder if isinstance(f, dict)] if isinstance(raw_felder, list) else []
    felder, fehler = valide_felder_teilsicher(felder, tabs)
    warnungen.extend("Eingabefelder: " + f for f in fehler)
    return tabs, felder, warnungen


def valide_felder_teilsicher(felder, tabs):
    """Für die Darstellung möglichst viele valide Felder behalten.

    Im Gegensatz zum Speichern ignoriert diese Leseansicht kaputte Einzel-
    felder. Originaldaten werden weder gelöscht noch geändert; die Bearbeitung
    der Konfiguration bleibt im Typen-Editor möglich.
    """
    from core.formular_schema import SCHLUESSEL, TYPEN
    try:
        return validiere_felder(felder, tabs), []
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        fehlertext = str(exc)
    # Zuerst offensichtliche Dopplungen/kaputte Tab-Zuordnungen entfernen.
    names = {t["titel"] for t in tabs}
    seen = set()
    candidates = []
    errors = [fehlertext]
    for f in felder if isinstance(felder, list) else []:
        if not isinstance(f, dict):
            continue
        key = str(f.get("key", ""))
        if (key in seen or not SCHLUESSEL.fullmatch(key)
                or f.get("tab", "Allgemein") not in names
                or f.get("typ", "Text") not in TYPEN):
            errors.append(f"Feld übersprungen: {key}")
            continue
        candidates.append(f)
        seen.add(key)
    try:
        return validiere_felder(candidates, tabs), errors
    except (ValueError, TypeError, KeyError, AttributeError):
        # Eher selten: widersprüchliche Zuordnungen. Dann werden einzelne
        # Felder nur für die Ansicht weggelassen, bis die Liste wieder gültig
        # ist. Die tatsächlichen gespeicherten Originale bleiben unangetastet.
        result = []
        for f in candidates:
            try:
                checked = validiere_felder(result + [f], tabs)
            except (ValueError, TypeError, KeyError, AttributeError):
                errors.append(f"Feld vorübergehend nicht darstellbar: {f.get('key')}")
                continue
            result = checked
        return result, errors
