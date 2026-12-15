"""Frei konfigurierbare Kategorien für Belege, Dokumenttypen und Vorlagen.

Metadaten der Oberfläche, unabhängig von den Fibu-Belegrichtungen.
"""
from settings import load_ui_state, save_ui_state

STANDARD = ("Debitoren", "Kreditoren", "Dokumente", "Briefe")
_KEY = "beleg_kategorien_v1"


def konfiguration():
    daten = load_ui_state().get(_KEY) or {}
    kategorien = [str(x).strip() for x in daten.get("kategorien", STANDARD)
                  if str(x).strip()]
    return {"kategorien": list(dict.fromkeys(kategorien)),
            "zuordnung": dict(daten.get("zuordnung") or {})}


def speichern(daten):
    kategorien = [str(x).strip() for x in daten.get("kategorien", [])
                  if str(x).strip()]
    if not kategorien:
        raise ValueError("Mindestens eine Kategorie wird benötigt.")
    daten = {"kategorien": list(dict.fromkeys(kategorien)),
             "zuordnung": {str(k): str(v) for k,v in (daten.get("zuordnung") or {}).items()
                           if v in kategorien}}
    ui = load_ui_state()
    ui[_KEY] = daten
    save_ui_state(ui)


def kategorie(typ, *, art="dokument", eingang=False):
    conf = konfiguration()
    ident = f"{art}:{typ}"
    if ident in conf["zuordnung"]:
        return conf["zuordnung"][ident]
    if eingang or "eingang" in str(typ).casefold():
        return "Kreditoren"
    if typ in ("Brief", "Mahnung", "Bestellbestätigung"):
        return "Briefe"
    return "Debitoren" if typ in ("Rechnung", "Quittung", "Storno", "Anforderung") else "Dokumente"


def zuordnen(art, typ, kategorie_name):
    conf = konfiguration()
    if kategorie_name not in conf["kategorien"]:
        raise ValueError("Unbekannte Kategorie")
    conf["zuordnung"][f"{art}:{typ}"] = kategorie_name
    speichern(conf)


def anlegen(name):
    name = str(name).strip()
    conf = konfiguration()
    if not name or len(name) > 60 or name in conf["kategorien"]:
        raise ValueError("Bitte einen neuen, eindeutigen Kategorienamen eingeben (max. 60 Zeichen).")
    conf["kategorien"].append(name)
    speichern(conf)


def kategorie_fuer_beleg(beleg):
    """Explizite Auftragszuordnung hat Vorrang vor der Dokumentart."""
    cfg = konfiguration()["zuordnung"]
    auftrag = str(beleg.get("auftragsart") or "")
    if auftrag and ("auftrag:" + auftrag) in cfg:
        return cfg["auftrag:" + auftrag]
    from core.beleg_regeln import ist_eingang
    return kategorie(beleg.get("typ", ""), art="dokument",
                     eingang=ist_eingang(beleg))
