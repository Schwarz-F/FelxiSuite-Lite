"""Deterministische, editierbare Bon-Layout-Vorschläge ohne Qt.

Die Funktion schreibt keine Daten: Der Benutzer kann den Vorschlag im
Bon-Designer vor dem Speichern vollständig ändern.
"""
from __future__ import annotations
import re

_VARIABLE = re.compile(r"\{\{\s*([a-zA-Z_][\w.]*)\s*\}\}")


def bon_text(text, rec):
    """Ersetzt nur benannte Formular-Platzhalter; fehlende Werte bleiben leer."""
    werte = (rec or {}).get("formular_werte") or {}
    def value(m):
        raw = werte.get(m.group(1), "")
        if isinstance(raw, bool):
            return "Ja" if raw else "Nein"
        if isinstance(raw, float):
            return f"{raw:.2f}".replace(".", ",")
        return str(raw) if raw is not None else ""
    return _VARIABLE.sub(value, str(text or ""))


def automatische_elemente(typ, cfg=None, *, auftrag=False):
    """Auto-Vorschlag nach Typ und Formular-Registry.

    Kein automatisches Überschreiben gespeicherter manueller Designs.
    Festes Layout für Reisekostenabrechnung, generisches Layout für
    weitere eigene Dokument-/Auftragstypen.
    """
    cfg = cfg or {}
    erg = [
        {"typ": "firma"},
        {"typ": "titel", "text": "{typ}", "size": 3, "align": "mitte"},
        {"typ": "belegdaten"},
        {"typ": "line"},
    ]
    if typ == "Reisekostenabrechnung":
        vorlagen_felder = [
            ("Mitarbeiter", "mitarbeiter.name"),
            ("Personalnummer", "mitarbeiter.personalnummer"),
            ("Abteilung", "mitarbeiter.abteilung"),
            ("Beginn", "reise.beginn_datum"),
            ("Beginn Uhrzeit", "reise.beginn_uhrzeit"),
            ("Ende", "reise.ende_datum"),
            ("Ende Uhrzeit", "reise.ende_uhrzeit"),
            ("Reiseziel", "reise.ziel"),
            ("Reisezweck", "reise.zweck"),
            ("Fahrtkosten", "reise.kosten.fahrt"),
            ("Übernachtung", "reise.kosten.uebernachtung"),
            ("Verpflegung", "reise.kosten.verpflegung"),
            ("Bewirtung", "reise.kosten.bewirtung"),
            ("Sonstiges", "reise.kosten.sonstige"),
            ("GESAMTKOSTEN", "reise.kosten.gesamt"),
            ("Zu erstatten via", "reise.erstattung_via"),
        ]
        for label, key in vorlagen_felder:
            erg.append({"typ": "text", "text": f"{label}: {{{{{key}}}}}",
                        "size": 2 if key.endswith(".gesamt") else 1})
        erg.extend([{"typ": "line"},
                    {"typ": "text", "text": "Belege siehe Anlagen", "align": "mitte"}])
    else:
        # Eine Systemsuche kann mehrere Zielwerte liefern, ohne eigene
        # Eingabe pro Datum/Name/Nummer. Doppelte Platzhalter vermeiden.
        keys = set()
        for feld in cfg.get("formular_felder") or []:
            if not isinstance(feld, dict):
                continue
            if feld.get("typ") == "Datensatz-Auswahl":
                for source, key in (feld.get("zuordnungen") or {}).items():
                    if key and key not in keys:
                        keys.add(key)
                        erg.append({"typ": "text", "text": f"{source.title()}: {{{{{key}}}}}"})
            elif feld.get("typ") != "Summe":
                key = str(feld.get("key") or "")
                if key and key not in keys:
                    keys.add(key)
                    erg.append({"typ": "text", "text": f"{feld.get('label') or key}: {{{{{key}}}}}"})
        if cfg.get("formular_felder"):
            erg.append({"typ": "line"})
        if cfg.get("editor_felder") is None or "positionen" in cfg.get("editor_felder", []):
            erg.append({"typ": "positionen"})
            erg.append({"typ": "steuern"})
        elif auftrag:
            erg.append({"typ": "text", "text": "Auftrag erfasst", "align": "mitte"})
    erg.append({"typ": "datum"})
    return erg
