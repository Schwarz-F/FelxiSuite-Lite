"""Zentrale Workflow-Engine — dynamische Dokumentketten je Auftragstyp.

Der Standardablauf:

    Angebot
      ↓ Annahme
    Bestellung
      ├── Lieferschein           (Warenpositionen)
      └── Leistungsnachweis      (Dienstleistungspositionen)
            ↓
          Rechnung
            ↓
          Quittung (optional)

Die Registry (core/doktypen.py, 'folgetypen') beschreibt, welche Typen
GRUNDSÄTZLICH folgen können; hier steht, was für einen Auftragstyp
AKTIVIERT ist:

- auto_dokumente:        welche Dokumente werden beim Erstellen/Abschließen
                         eines Auftrags AUTOMATISCH erzeugt (Standard: nur
                         die Bestellbestätigung — keine Rechnung mehr).
- rechnung_auf:          zulässige Mutterdokumente für Rechnungen
                         (Workflow-Folgeschritt, kein Auto-Dokument).
- quittung_bei_zahlung:  beim Bezahlen automatisch eine Quittung erzeugen.

Persistenz: workflows.json über core.storage (WORKFLOW_PATH) — damit
berühren Tests mit setze_datenverzeichnis(tempdir) niemals echte
Nutzerdaten. Fehlende Felder werden immer aus '_default' ergänzt;
ungültige/alte Daten lösen keinen KeyError aus.
"""
import os
import json

from core import storage as _storage

_DESIGN_KEY = "workflows"

DEFAULT_WORKFLOWS = {
    "_default": {
        "auto_dokumente": ["Bestellbestätigung"],
        "rechnung_auf": ["Lieferschein", "Leistungsnachweis"],
        "quittung_bei_zahlung": True,
    },
    "Bestellung": {
        "auto_dokumente": ["Bestellbestätigung"],
        "rechnung_auf": ["Lieferschein", "Leistungsnachweis"],
        "quittung_bei_zahlung": True,
    },
}

_WARE_ARTEN = ("Ware", "Dienstleistung")


# ============================================================ Persistenz
def _pfad():
    """Aktive workflows.json (immer über core.storage auflösen —
    respektiert setze_datenverzeichnis)."""
    return _storage.WORKFLOW_PATH


def _roh_laden():
    daten = _storage.load_document(_pfad(), {})
    return daten if isinstance(daten, dict) else {}


def _roh_speichern(daten):
    _storage.save_document(_pfad(), daten)


def _voll(cfg):
    """Workflow-Config um fehlende Default-Felder ergänzen (fehlertolerant:
    None/falsche Typen fallen auf die Defaults zurück)."""
    d = dict(DEFAULT_WORKFLOWS["_default"])
    if isinstance(cfg, dict):
        for key in d:
            wert = cfg.get(key)
            if key == "quittung_bei_zahlung":
                d[key] = bool(wert)
            elif isinstance(wert, list):
                d[key] = [str(t) for t in wert if str(t).strip()]
    return d


# ================================================================ API
def alle_workflows():
    """Gespeicherte Workflows (Roh-Dict, inkl. '_default' falls vorhanden)."""
    return _roh_laden()


def workflow_fuer(auftragsart):
    """Vollständiger Workflow einer Auftragsart (fehlertolerant):
    spezifischer Eintrag sonst der gespeicherte '_default' (falls
    vorhanden) sonst der eingebaute Default; fehlende Felder immer aus
    dem Default ergänzen — 'Bestellung': {} wird vollständig aufgelöst."""
    daten = _roh_laden()
    basis = _voll(daten.get("_default"))
    if not auftragsart:
        return basis
    spez = daten.get(auftragsart)
    if not isinstance(spez, dict):
        return basis
    wf = dict(basis)
    for key, wert in spez.items():
        if key == "quittung_bei_zahlung":
            wf[key] = bool(wert)
        elif isinstance(wert, list):
            wf[key] = [str(t) for t in wert if str(t).strip()]
    return wf


def auto_dokumente(auftragsart):
    """Beim Erstellen/Abschließen automatisch erzeugte Dokumenttypen."""
    return list(workflow_fuer(auftragsart)["auto_dokumente"])


def save_workflow(auftragsart, workflow):
    """Workflow einer Auftragsart ablegen (immer vollständige Felder)."""
    daten = _roh_laden()
    if auftragsart == "_default":
        daten["_default"] = _voll(workflow)
    else:
        daten[auftragsart] = _voll(workflow)
    _roh_speichern(daten)
    return daten[auftragsart]


def workflow_entfernen(auftragsart):
    """Spezifischen Eintrag löschen -> Art fällt auf '_default' zurück."""
    daten = _roh_laden()
    if auftragsart in daten:
        del daten[auftragsart]
        _roh_speichern(daten)


def workflow_kette(typ):
    """Dynamische Beschreibung der Schrittkette ab 'typ' (für UI-
    Vorschauen; keine fest codierten Listen in Panels/Dialogen)."""
    kette = []
    if typ == "Angebot":
        kette = ["Bestellung", "Lieferschein/Leistungsnachweis",
                 "Rechnung", "Quittung"]
    elif typ == "Bestellung":
        wf = workflow_fuer(typ)
        kette = [f"{'/'.join(wf['auto_dokumente'])} (automatisch)"] \
            if wf["auto_dokumente"] else []
        kette += ["Lieferschein (Waren)", "Leistungsnachweis (Dienstleistung)",
                  "Rechnung", "Quittung"]
    elif typ in ("Lieferschein", "Leistungsnachweis"):
        kette = ["Rechnung", "Quittung"]
    elif typ == "Rechnung":
        kette = ["Zahlung / offene Forderung", "Mahnung bei Verzug", "Quittung"]
    elif typ == "Reisekostenabrechnung":
        kette = ["Betriebsausgabe", "Erstattung / Als bezahlt markieren"]
    return kette


def schritte_fuer_bestellung(rec, workflows=None):
    """Workflow-Schritte eines Auftrags (Bestellung): Auto-Dokumente,
    LS/LN nach Positionarten, Rechnung (nur mit Mutterdokument),
    Quittung (falls konfiguriert). Rückgabe: Liste von Dicts:
    {typ, beschreibung, erstellt: bool, moeglich: bool, aktion}."""
    nr = rec.get("rechnungsnummer", "")
    alle = [r for r in (workflows if workflows is not None else [])
            if r.get("bestellnr") == nr and r.get("status") != "storniert"]
    typen_vorhanden = {r.get("typ") for r in alle}
    wf = workflow_fuer(rec.get("auftragsart") or "Bestellung")

    schritte = []
    # 1) Automatisch erzeugte Dokumente
    for t in wf["auto_dokumente"]:
        schritte.append({"typ": t, "automatisch": True,
                         "erstellt": t in typen_vorhanden, "moeglich": True,
                         "aktion": None})
    # 2) LS/LN je nach Positionen des Auftrags
    teile = aufteilen_nach_art(rec.get("items") or [])
    for t, pos in teile.items():
        schritte.append({"typ": t,
                         "beschreibung": f"{len(pos)} Position(en)",
                         "erstellt": t in typen_vorhanden, "moeglich": True,
                         "aktion": "erstellen"})
    # 3) Rechnung (nur wenn zulässiges Mutterdokument existiert)
    mutter_da = bool(typen_vorhanden & set(wf["rechnung_auf"])) \
        or any(r.get("rechnung_fuer") for r in alle)
    rechnungen = [r for r in alle if r.get("typ") == "Rechnung"]
    schritte.append({"typ": "Rechnung",
                     "erstellt": bool(rechnungen),
                     "moeglich": mutter_da,
                     "aktion": "erstellen"})
    # 4) Quittung (nur wenn konfiguriert)
    if wf["quittung_bei_zahlung"]:
        bezahlt = [r for r in alle if r.get("typ") == "Quittung"]
        schritte.append({"typ": "Quittung", "erstellt": bool(bezahlt),
                         "moeglich": bool(rechnungen), "aktion": "erstellen"})
    return schritte


def workflow_schritte(rec, alle_belege=None):
    """Dynamische Schrittliste für einen beliebigen Beleg (Workflow-
    Fortschritt-Dialog/Button; keine fest codierte Liste in der UI).

    rec = Beleg-Record; alle_belege = Liste aller Belege (für die
    Existenzprüfung der Schritte)."""
    typ = rec.get("typ", "")
    belege = alle_belege if alle_belege is not None else []

    if typ == "Bestellung":
        return schritte_fuer_bestellung(rec, belege)

    from core.beleg_regeln import ist_eingang
    if ist_eingang(rec):
        return [{"typ": "Zahlung an Kreditor erfassen", "erstellt": False,
                 "moeglich": True, "aktion": "bezahlt"}] if rec.get("status") not in (
                     "bezahlt", "storniert", "abgebrochen") else []

    nr = rec.get("rechnungsnummer", "")
    if typ == "Angebot":
        # Abgelehnte Angebote: Workflow beendet (kein Schritt mehr)
        if rec.get("angebots_status") == "abgelehnt" \
                and not rec.get("bestellung_fuer"):
            return [{"typ": "Bestellung", "erstellt": False,
                     "moeglich": False, "aktion": None,
                     "beschreibung": "Angebot abgelehnt"}]
        best = [r for r in belege
                if r.get("rechnungsnummer")
                == rec.get("bestellung_fuer", "")
                and r.get("typ") == "Bestellung"
                and r.get("status") != "storniert"]
        return [{"typ": "Bestellung",
                 "beschreibung": (best[0].get("rechnungsnummer", "")
                                  if best else ""),
                 "erstellt": bool(best), "moeglich": True,
                 "aktion": None if best else "erstellen"}]

    if typ in ("Lieferschein", "Leistungsnachweis"):
        rechnungen = [r for r in belege
                      if r.get("rechnung_fuer") == nr
                      and r.get("typ") == "Rechnung"
                      and r.get("status") != "storniert"]
        return [{"typ": "Rechnung",
                 "beschreibung": (rechnungen[0].get("rechnungsnummer", "")
                                  if rechnungen else ""),
                 "erstellt": bool(rechnungen), "moeglich": True,
                 "aktion": None if rechnungen else "erstellen"}]

    if typ in ("Rechnung", "Reisekostenabrechnung"):
        schritte = []
        if rec.get("status") not in ("bezahlt", "storniert"):
            schritte.append({"typ": "Als bezahlt markieren",
                             "erstellt": False, "moeglich": True,
                             "aktion": "bezahlt"})
        if typ == "Rechnung":
            quittungen = [r for r in belege
                          if r.get("quittung_fuer") == nr
                          and r.get("typ") == "Quittung"]
            zahlung_vorhanden = (rec.get("status") == "bezahlt"
                                or float(rec.get("bezahlter_betrag") or 0) > 0)
            schritte.append({"typ": "Quittung",
                             "erstellt": bool(quittungen),
                             "moeglich": zahlung_vorhanden,
                             "aktion": None if quittungen else "quittung"})
            offene = max(0, float(rec.get("gesamtbetrag") or 0)
                             - float(rec.get("bezahlter_betrag") or 0))
            aktiv = [m for m in rec.get("mahnungen", [])
                     if m.get("status") != "storniert"]
            # Mahnung nur für offene, zahlungsfällige Rechnungen;
            # bereits bestehende Mahnstufen erscheinen als erledigt.
            if offene > 0 and rec.get("status") != "storniert":
                from datetime import datetime, date
                due = None
                try:
                    due = datetime.strptime(rec.get("faellig") or "", "%d.%m.%Y").date()
                except (ValueError, TypeError):
                    pass
                schritte.append({"typ": "Mahnung", "erstellt": False,
                                 "beschreibung": (f"{len(aktiv)} Mahnung(en) versendet"
                                                  if aktiv else "Offene Rechnung"),
                                 "moeglich": due is None or due < date.today(),
                                 "aktion": "mahnung"})
        return schritte

    return []


# ============================================== Nächster Schritt (Button)
def workflow_naechster_schritt(rec, alle_belege=None):
    """Nächsten offenen, ausführbaren Workflow-Schritt eines Belegs
    liefern (für den einfachen Workflow-Button mit Bestätigung).

    Rückgabe: Schritt-Dict (wie workflow_schritte) oder None, wenn
    nichts zu tun ist (alles erledigt oder Voraussetzung fehlt)."""
    if not rec:
        return None
    schritte = workflow_schritte(rec, alle_belege if alle_belege is not None
                                else [])
    # Eine überfällige, offene Rechnung benötigt eine Mahnung als nächsten
    # Workflow-Vorschlag. Eine Zahlung darf nicht voreilig als erfolgt
    # verbucht werden; sie bleibt separat über das Ribbon möglich.
    if rec.get("typ") == "Rechnung" and rec.get("status") != "bezahlt":
        from datetime import datetime, date
        try:
            faellig = datetime.strptime(rec.get("faellig") or "", "%d.%m.%Y").date()
        except (ValueError, TypeError):
            faellig = None
        if faellig is not None and faellig < date.today():
            for s in schritte:
                if s.get("aktion") == "mahnung" and s.get("moeglich")                         and not s.get("erstellt"):
                    return s
    for s in schritte:
        if not s.get("erstellt") and s.get("moeglich", True):
            return s
    return None


def aushang_typen_fuer(items, rechnung_auf=None):
    """Welche Aushang-Typen sind für die Positionen relevant? Liefert
    die durch die Positionen nahegelegten Typen, gefiltert auf die im
    Workflow erlaubten Mutterdokumente (rechnung_auf)."""
    erlaubt = set(rechnung_auf) if rechnung_auf else \
        {"Lieferschein", "Leistungsnachweis"}
    teile = aufteilen_nach_art(items or [])
    return [t for t in ("Lieferschein", "Leistungsnachweis")
            if t in teile and t in erlaubt]


# ==================================================== Ware/Dienstleistung
def position_art(pos):
    """Art einer Position ('Ware'|'Dienstleistung'); Freitext-/Rabatt-
    zeilen und alte Positionen ohne Feld gelten als 'Ware'."""
    if str(pos.get("text", "")) == "Freitext":
        return "Ware"
    art = pos.get("art", "Ware")
    return art if art in _WARE_ARTEN else "Ware"


def aufteilen_nach_art(positionen):
    """Positionen nach ihrer Art auf die Aushang-Dokumente verteilen:
    Ware -> Lieferschein, Dienstleistung -> Leistungsnachweis. Nur
    nichtleere Gruppen landen im Ergebnis (nur Ware -> kein LN usw.)."""
    grupp = {"Lieferschein": [], "Leistungsnachweis": []}
    for pos in positionen or []:
        art = position_art(pos)
        if art == "Dienstleistung":
            grupp["Leistungsnachweis"].append(dict(pos))
        else:
            grupp["Lieferschein"].append(dict(pos))
    return {typ: pos for typ, pos in grupp.items() if pos}
