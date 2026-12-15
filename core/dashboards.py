"""Mehrere Dashboards mit Kachel-Konfig und Nutzer-Freigaben.

Ablage: data_dir()/dashboards.json. Aufbau:
    {
      "dashboards": [
        {"name": "Standard", "kacheln": [...], "freigaben": []},
        {"name": "Kasse", "kacheln": [...], "freigaben": ["anna"]}
      ],
      "standard": "Standard",      # Dashboard für neue Nutzer (ohne Wahl)
      "benutzer": {"admin": "Kasse"}  # zuletzt gewähltes Dashboard je Login
    }

Regeln:
- "kacheln": Liste der sichtbaren Kachel-Keys (Reihenfolge = Katalog).
- "freigaben": Liste von Logins. LEER = für alle Nutzer sichtbar.
- Ein Dashboard, das einen Nutzer nicht sehen darf, taucht bei ihm im
  Wechsler nicht auf (fällt die Auswahl weg, greift der Standard).
"""
import os

from core import storage as _S

STANDARD_NAME = "Standard"

# Kachel-Katalog (Key, Anzeigename) — Reihenfolge = Vorschlagsreihenfolge.
KACHEL_KATALOG = [
    ("schnellaktionen", "Schnellaktionen (Neue Rechnung/Kunde/Kasse)"),
    ("kpis", "Kennzahlen (Umsatz, Forderungen, Kassenstand)"),
    ("letzte_dokumente", "Letzte Dokumente"),
    ("kassenstatus", "Kassenstatus"),
    ("faellig", "Fällig & überfällig"),
    ("warnungen", "Warnungen"),
    ("woche", "Diese Woche"),
    ("umsatz_chart", "Umsatz letzte 7 Tage"),
    ("stempel", "Schnellstempel (Personal)"),
    ("eigene_liste", "Eigene Liste (Tabelle mit eigenen Einträgen/Filtern)"),
]
KACHEL_KEYS = [k for k, _ in KACHEL_KATALOG]

# Standardkonfiguration für neue Dashboards (alles außer dem
# Personal-Schnellstempel, der nur sinnvoll ist, wenn der Nutzer einem
# Mitarbeiter zugeordnet ist).
STANDARD_KACHELN = [k for k in KACHEL_KEYS if k != "stempel"]


# ---------------------------------------------------------- Tile-Daten
# Freie Inhaltsdaten für Kacheln, die eigene Einträge pflegen
# (z. B. 'eigene_liste'). Ablage in dashboards.json unter "tile_daten".
def load_tile_daten(key):
    d = _load().get("tile_daten") or {}
    return d.get(key) or {}


def save_tile_daten(key, daten):
    k = _load()
    alle = k.get("tile_daten") or {}
    alle[key] = daten or {}
    k["tile_daten"] = alle
    _save(k)


def _pfad():
    return os.path.join(_S.data_dir(), "dashboards.json")


def _load():
    d = _S.load_document(_pfad(), {})
    return d if isinstance(d, dict) else {}


def _save(k):
    _S.save_document(_pfad(), k)


def _dashboard_normalisieren(d):
    """Fehlende Felder ergänzen, unbekannte Kachel-Keys verwerfen."""
    d.setdefault("name", STANDARD_NAME)
    kacheln = [k for k in (d.get("kacheln") or STANDARD_KACHELN)
               if k in KACHEL_KEYS]
    d["kacheln"] = kacheln or list(STANDARD_KACHELN)
    freig = d.get("freigaben")
    d["freigaben"] = [str(x) for x in freig] if isinstance(freig, list) else []
    return d


def load_konfig():
    """Gesamtkonfiguration laden (Standard anlegen, falls leer)."""
    k = _load()
    liste = [_dashboard_normalisieren(dict(d))
             for d in (k.get("dashboards") or []) if isinstance(d, dict)]
    if not liste:
        liste = [{"name": STANDARD_NAME, "kacheln": list(STANDARD_KACHELN),
                  "freigaben": []}]
    if not any(d["name"] == STANDARD_NAME for d in liste):
        liste.insert(0, {"name": STANDARD_NAME,
                         "kacheln": list(STANDARD_KACHELN), "freigaben": []})
    std = k.get("standard")
    if std not in {d["name"] for d in liste}:
        std = STANDARD_NAME
    benutzer = k.get("benutzer")
    return {"dashboards": liste, "standard": std,
            "benutzer": benutzer if isinstance(benutzer, dict) else {},
            "benutzer_widgets": (k.get("benutzer_widgets")
                if isinstance(k.get("benutzer_widgets"), dict) else {})}


def save_konfig(k):
    """Konfiguration speichern (Dashboards, Standard, Nutzer-Auswahl)."""
    liste = [_dashboard_normalisieren(dict(d))
             for d in (k.get("dashboards") or []) if isinstance(d, dict)]
    std = k.get("standard") or STANDARD_NAME
    if std not in {d["name"] for d in liste}:
        std = liste[0]["name"] if liste else STANDARD_NAME
    benutzer = k.get("benutzer") if isinstance(k.get("benutzer"), dict) else {}
    # Unbekannte/metadatenführende Konfig-Schlüssel und tile_daten nicht
    # verlieren, wenn nur Dashboards oder die Nutzerwahl gespeichert werden.
    aktuell = _load()
    aktuell.update({"dashboards": liste, "standard": std,
                    "benutzer": benutzer,
                    "benutzer_widgets": k.get("benutzer_widgets", {})})
    _save(aktuell)


def dashboards_fuer(konf, login):
    """Für einen Login sichtbare Dashboards (Freigaben beachten):
    freigaben leer = alle; sonst nur wenn Login enthalten."""
    login = str(login or "")
    out = []
    for d in konf.get("dashboards", []):
        if not d.get("freigaben") or login in d["freigaben"]:
            out.append(d)
    # Keine gesperrten Dashboards als vermeintlichen Fallback zurückgeben.
    return out


def aktives_dashboard(konf, login):
    """Zuletzt gewähltes Dashboard des Nutzers — nur wenn weiterhin
    sichtbar; sonst das Nutzer-Standard-Dashboard; sonst das erste."""
    login = str(login or "")
    liste = dashboards_fuer(konf, login)
    gemerkt = konf.get("benutzer", {}).get(login)
    for d in liste:
        if gemerkt and d["name"] == gemerkt:
            return d
    std = konf.get("standard")
    for d in liste:
        if std and d["name"] == std:
            return d
    return liste[0] if liste else None


def dashboard_setzen(login, name):
    """Aktive Dashboard-Wahl eines Nutzers persistieren."""
    konf = load_konfig()
    konf.setdefault("benutzer", {})[str(login or "")] = str(name)
    save_konfig(konf)


def ist_kachel_erlaubt(dashboard, key):
    return key in (dashboard.get("kacheln") or [])


# Nutzerindividuelle Belegung eines (gegebenenfalls freigegebenen) Dashboards.
# Ein Nutzer überschreibt niemals die Anordnung eines anderen Nutzers.
def widget_layout_fuer(konf, login, dashboard):
    layouts = konf.get("benutzer_widgets", {})
    if not isinstance(layouts, dict):
        return {}
    user = layouts.get(str(login or ""), {})
    if not isinstance(user, dict):
        return {}
    layout = user.get(str(dashboard or ""), {})
    return dict(layout) if isinstance(layout, dict) else {}


def widget_layout_speichern(login, dashboard, layout):
    konf = load_konfig()
    user = konf.setdefault("benutzer_widgets", {}).setdefault(str(login or ""), {})
    user[str(dashboard)] = dict(layout)
    save_konfig(konf)


def widget_layout_umbenennen(konf, alt, neu):
    for user in konf.get("benutzer_widgets", {}).values():
        if isinstance(user, dict) and alt in user:
            user[neu] = user.pop(alt)
    for login, name in konf.get("benutzer", {}).items():
        if name == alt:
            konf["benutzer"][login] = neu


def widget_layout_entfernen(konf, name):
    for user in konf.get("benutzer_widgets", {}).values():
        if isinstance(user, dict):
            user.pop(name, None)
    for login, choice in list(konf.get("benutzer", {}).items()):
        if choice == name:
            konf["benutzer"].pop(login, None)
