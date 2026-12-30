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
from core.beleg_hierarchie import auftragskinder, firmenindex, gleiche_firma
from math import isfinite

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
                if isinstance(wert, bool):d[key] = wert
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
            if isinstance(wert,bool):wf[key] = wert
        elif isinstance(wert, list):
            wf[key] = [str(t) for t in wert if str(t).strip()]
    return wf


def auto_dokumente(auftragsart):
    """Beim Erstellen/Abschließen automatisch erzeugte Dokumenttypen."""
    from core.doktypen import load_doktypen
    typen = load_doktypen()
    return [name for name in workflow_fuer(auftragsart)["auto_dokumente"]
            if typen.get(name, {}).get("art") != "vertrag"]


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


def _aktiv(rec):
    return not (rec.get("entwurf") or rec.get("historische_fassung")
                or rec.get("status") in ("entwurf", "storniert", "abgebrochen"))


def aktive_auftragskinder(bestellung, records, index=None):
    return [r for r in auftragskinder(bestellung, records, index) if _aktiv(r)]


def _nummernfolge(rec, records, referenzfeld, typ, index=None):
    nummer = rec.get("rechnungsnummer")
    if not nummer:
        return []
    if index is None:
        index = firmenindex()
    return [r for r in records if r.get("typ") == typ and _aktiv(r)
            and r.get(referenzfeld) == nummer and gleiche_firma(rec, r, index)]


def freie_rechnungsgrundlagen(bestellung, records, workflow):
    index = firmenindex()
    mutter = [r for r in aktive_auftragskinder(bestellung, records, index)
              if r.get("typ") in workflow["rechnung_auf"]]
    return [r for r in mutter
            if not _nummernfolge(r, records, "rechnung_fuer", "Rechnung", index)]


def _betrag(wert):
    try:
        zahl = float(wert or 0)
    except (TypeError, ValueError):
        return 0.0
    return zahl if isfinite(zahl) else 0.0


def quittungs_restbetrag(rechnung, records, index=None):
    """Nur verbuchte, noch nicht quittierte Zahlungen; niemals Restschuld."""
    from core.beleg_regeln import ist_eingang
    from core.sammelrechnung import ist_sammelbeleg,historische_sammelbindung
    if (ist_sammelbeleg(rechnung) or historische_sammelbindung(rechnung,records,index) or rechnung.get("typ") not in ("Rechnung","Anforderung") or not _aktiv(rechnung)
            or (ist_eingang(rechnung) and not rechnung.get("rueckzahlung_fuer_id")) or not rechnung.get("rechnungsnummer")):
        return 0.0
    if rechnung.get("rueckzahlung_fuer_id"):
        from core.beleg_regeln import rueckzahlungsstaende
        stand = rueckzahlungsstaende(records).get(rechnung["rueckzahlung_fuer_id"])
        if not stand or stand[2] != rechnung.get("id"):
            return 0.0
    quittungen = [q for q in _nummernfolge(rechnung, records, "quittung_fuer", "Quittung", index)
                  if not q.get("quittung_fuer_id") or q["quittung_fuer_id"] == rechnung.get("id")]
    bezahlt = max(0.0, _betrag(rechnung.get("bezahlter_betrag")))
    quittiert = sum(max(0.0, _betrag(r.get("gesamtbetrag"))) for r in quittungen)
    return max(0.0, round(bezahlt - quittiert, 2))


def schritte_fuer_bestellung(rec, workflows=None):
    """Nur mögliche, noch fehlende Schritte der mandantengleichen Belegkette."""
    if not _aktiv(rec):
        return []
    records = list(workflows or [])
    index = firmenindex()
    alle = aktive_auftragskinder(rec, records, index)
    typen_vorhanden = {r.get("typ") for r in alle}
    wf = workflow_fuer(rec.get("auftragsart") or "Bestellung")

    schritte = []
    for t in auto_dokumente(rec.get("auftragsart") or "Bestellung"):
        schritte.append({"typ": t, "automatisch": True,
                         "erstellt": t in typen_vorhanden, "moeglich": True,
                         "aktion": None})
    teile = aufteilen_nach_art(rec.get("items") or [])
    for t, pos in teile.items():
        if t not in wf["rechnung_auf"]:
            continue
        schritte.append({"typ": t,
                         "beschreibung": f"{len(pos)} Position(en)",
                         "erstellt": t in typen_vorhanden, "moeglich": True,
                         "aktion": "erstellen"})
    rechnungen = [r for r in alle if r.get("typ") == "Rechnung"]
    frei = freie_rechnungsgrundlagen(rec, records, wf)
    schritte.append({"typ": "Rechnung",
                     "erstellt": bool(rechnungen) and not frei,
                     "moeglich": bool(frei),
                     "aktion": "erstellen"})
    if wf["quittung_bei_zahlung"]:
        offen = any(quittungs_restbetrag(r, records, index)>0 for r in rechnungen)
        schritte.append({"typ": "Quittung",
                         "erstellt": "Quittung" in typen_vorhanden and not offen,
                         "moeglich": offen, "aktion": "erstellen"})
    return schritte


def workflow_schritte(rec, alle_belege=None):
    """Dynamische Schrittliste für einen beliebigen Beleg (Workflow-
    Fortschritt-Dialog/Button; keine fest codierte Liste in der UI).

    rec = Beleg-Record; alle_belege = Liste aller Belege (für die
    Existenzprüfung der Schritte)."""
    typ = rec.get("typ", "")
    belege = alle_belege if alle_belege is not None else []

    if not _aktiv(rec):
        return []
    if typ == "Bestellung":
        return schritte_fuer_bestellung(rec, belege)

    from core.beleg_regeln import ist_eingang
    if rec.get("rueckzahlung_fuer_id"):
        from core.beleg_regeln import rueckzahlungsstaende
        stand = rueckzahlungsstaende(belege).get(rec["rueckzahlung_fuer_id"])
        if not stand or stand[2] != rec.get("id"):
            return []
        steps = []
        if stand[1] > 0:
            steps.append({"typ":"Als bezahlt markieren","beschreibung":"Auszahlung erfassen",
                          "erstellt":False,"moeglich":True,"aktion":"bezahlt"})
        if quittungs_restbetrag(rec,belege) > 0:
            steps.append({"typ":"Quittung","beschreibung":"Auszahlungsquittung",
                          "zahlung_fuer_id":rec.get("id"),"erstellt":False,"moeglich":True,"aktion":"quittung"})
        return steps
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
        index = firmenindex()
        bestnr = rec.get("bestellung_fuer")
        best = [r for r in belege
                if bestnr and r.get("rechnungsnummer") == bestnr
                and r.get("typ") == "Bestellung" and _aktiv(r)
                and gleiche_firma(rec, r, index)]
        return [{"typ": "Bestellung",
                 "beschreibung": (best[0].get("rechnungsnummer", "")
                                  if best else ""),
                 "erstellt": bool(best), "moeglich": True,
                 "aktion": None if best else "erstellen"}]

    if typ in ("Lieferschein", "Leistungsnachweis"):
        rechnungen = _nummernfolge(rec, belege, "rechnung_fuer", "Rechnung")
        return [{"typ": "Rechnung",
                 "beschreibung": (rechnungen[0].get("rechnungsnummer", "")
                                  if rechnungen else ""),
                 "erstellt": bool(rechnungen), "moeglich": True,
                 "aktion": None if rechnungen else "erstellen"}]

    if typ in ("Rechnung", "Reisekostenabrechnung"):
        schritte = []
        from core.beleg_regeln import rueckzahlungsstaende
        stand = rueckzahlungsstaende(belege).get(rec.get("id")) if rec.get("anzahlungen") else None
        if (rec.get("status") not in ("bezahlt", "storniert")
                or (stand and stand[1] > 0 and stand[2])):
            schritte.append({"typ": "Als bezahlt markieren",
                             "beschreibung": "Auszahlung erfassen" if (stand or rec.get("rueckzahlung_fuer_id")) else "",
                             "erstellt": False, "moeglich": True,
                             "aktion": "bezahlt"})
        if typ == "Rechnung":
            if stand and stand[2]:
                from core.beleg_regeln import zahlungsziele
                targets, unklar = zahlungsziele([rec],belege)
                if not unklar and targets and quittungs_restbetrag(targets[0],belege)>0:
                    schritte.append({"typ":"Quittung","beschreibung":"Auszahlungsquittung",
                                     "zahlung_fuer_id":targets[0]["id"],"erstellt":False,
                                     "moeglich":True,"aktion":"quittung"})
            quittungen = _nummernfolge(rec, belege, "quittung_fuer", "Quittung")
            quittungsbetrag = quittungs_restbetrag(rec, belege)
            schritte.append({"typ": "Quittung",
                             "beschreibung": "Anzahlungsquittung" if rec.get("anzahlungen") else "",
                             "erstellt": bool(quittungen) and not quittungsbetrag,
                             "moeglich": quittungsbetrag > 0,
                             "aktion": "quittung" if quittungsbetrag else None})
            offene = max(0, _betrag(rec.get("gesamtbetrag"))
                             - _betrag(rec.get("bezahlter_betrag")))
            aktiv = [m for m in rec.get("mahnungen", [])
                     if m.get("status") != "storniert"]
            # Mahnung nur für offene, zahlungsfällige Rechnungen;
            # bereits bestehende Mahnstufen erscheinen als erledigt.
            if offene > 0 and not rec.get("rueckzahlung_fuer_id") and rec.get("status") not in ("storniert", "bezahlt"):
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
    erlaubt = set(rechnung_auf) if rechnung_auf is not None else \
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
