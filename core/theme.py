"""Theme-Engine: Farbwelt der Anwendung als speicherbare Themes.

Ein Theme ist ein JSON-Dokument mit Farbtokens (Basisfarben), optionalen
CSS-Verläufen (linear/radial; QSS versteht nur simple Farbstopps, daher
werden CSS 'linear-gradient(...)'-Ausdrücke in QSS-taugliche
'qlineargradient(...)' übersetzt), Akzentfarbe (aktuell Excel-Grün) und
Transparenz-Werten (0-100 % Opazität für Auswahl/Nav-Highlight/Ribbon).

Ablage: THEMES_DIR im aktiven Datenverzeichnis (core.storage), eine
JSON-Datei je Theme. Das aktive Theme steht in settings.json unter
'theme_aktiv'. Theme-Dateien sind eigenständig importier-/exportierbar
(Format-Version 'v1' im Dokument).
"""
import json
import os
import re

from core.storage import data_dir
from core import database as _db

FORMAT_VERSION = 1

# ---------------------------------------------------------------- Tokens
# Reihenfolge = Reihenfolge im Darstellungs-Panel. Jeder Eintrag:
# (key, Label, Standardwert, Hinweis)
TOKENS = [
    ("bg_dark",   "Hintergrund (außen)",  "#1e1e1e",
     "Fenster, Topbar, Statusleiste"),
    ("bg_panel",  "Hintergrund (Panels)", "#252526",
     "Seiten, Gruppenboxen, Ribbon-Körper"),
    ("bg_input",  "Hintergrund (Eingaben/Tabellen)", "#2d2d2d",
     "Eingabefelder, Tabellen, Listen"),
    ("border",    "Rahmen",               "#3c3c3c", ""),
    ("text",      "Text",                 "#d4d4d4", ""),
    ("accent",    "Akzentfarbe",          "#217346",
     "Buttons, aktive Tabs, Auswahlrand"),
    ("accent_hover", "Akzent (Hover)",    "#1a5c38", ""),
    ("accent_pressed", "Akzent (Klick)", "#14472b", ""),
    ("accent_text", "Text auf Akzent",   "#ffffff", ""),
]

# ------------------------------------------------------------ Verläufe
# Verläufe sind CSS-Ausdrücke (linear-gradient / radial-gradient). Sie
# ersetzen die jeweilige Fläche komplett; leer = Flachfarbe aus oben.
GRADIENTS = [
    ("grad_fenster",  "Verlauf Fenster (außen)",
     "Hintergrund des Hauptfensters/Dialoge; leer = Flachfarbe"),
    ("grad_ribbon",   "Verlauf Ribbon-Körper",
     "Bandkörper und Panels des Ribbons; leer = Flachfarbe"),
    ("grad_sidebar",  "Verlauf Sidebar",
     "Navigationsleiste links (Sidebar-Modus); leer = Flachfarbe"),
]

# ---------------------------------------------------------- Transparenz
# Prozentwerte 0-100 (100 = deckend). Sie steuern Overlay-Flächen, die
# mit Alpha über den Verläufen liegen (Auswahl, Hover, Ribbon-Glas).
OPACITIES = [
    ("opacity_auswahl",   "Auswahl-Highlight (%)", 16,
     "Markierte Zeilen/Buttons"),
    ("opacity_ribbon",    "Ribbon-Abdeckung (%)", 100,
     "100 = deckend; niedriger = Hintergrund scheint durch"),
    ("opacity_panels",    "Panels (%)" , 100,
     "Seitenflächen über dem Fenster-Verlauf"),
]

DEFAULT_THEME = {
    "version": FORMAT_VERSION,
    "name": "Standard",
    **{t[0]: t[2] for t in TOKENS},
    **{g[0]: "" for g in GRADIENTS},
    **{o[0]: o[2] for o in OPACITIES},
}


# ------------------------------------------------------------ Validierung
_HEX_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|"
                     r"[0-9a-fA-F]{8})$")
_CSS_FUNC_RE = re.compile(
    r"^(?:linear|radial)-gradient\s*\(", re.IGNORECASE)


def ist_farbe(wert) -> bool:
    """Hex-Farbe (#rgb, #rrggbb, #rrggbbaa) oder '' (leer = aus)."""
    if not isinstance(wert, str):
        return False
    w = wert.strip()
    return w == "" or bool(_HEX_RE.match(w))


def ist_verlauf(wert) -> bool:
    """"CSS linear-/radial-gradient(...) oder ''."""
    if not isinstance(wert, str):
        return False
    w = wert.strip().rstrip(";")
    return w == "" or bool(_CSS_FUNC_RE.match(w))


def normalisiere(theme: dict) -> dict:
    """Theme auf bekannte Keys clampsen, Defaults ergänzen."""
    out = dict(DEFAULT_THEME)
    out.update({k: v for k, v in (theme or {}).items()
                if k in DEFAULT_THEME})
    out["name"] = str(out.get("name") or "Unbenannt").strip() or "Unbenannt"
    # Transparenz clampen
    for key, _label, default, _h in OPACITIES:
        try:
            out[key] = max(0, min(100, int(out.get(key, default))))
        except (TypeError, ValueError):
            out[key] = default
    return out


# ------------------------------------------------- CSS -> QSS-Übersetzung
def _farbe_css_qss(w: str) -> str:
    """CSS-Farbe (#rgb/#rrggbb/rgba(...)) -> QSS-String."""
    w = w.strip()
    m = re.match(r"^rgba?\s*\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)"
                 r"(?:\s*,\s*([\d.]+))?\s*\)$", w, re.IGNORECASE)
    if m:
        r, g, b = m.group(1), m.group(2), m.group(3)
        a = float(m.group(4)) if m.group(4) is not None else 1.0
        return f"rgba({r}, {g}, {b}, {int(round(a * 255))})"
    return w


def _stop_dir(w: str) -> str:
    """CSS-Grad-Angabe (to right, 45deg) -> QSS-Richtung."""
    w = w.strip().lower()
    mapping = {
        "to bottom": "y1=0,y2=1", "to top": "y1=1,y2=0",
        "to right": "x1=0,x2=1", "to left": "x1=1,x2=0",
        "to bottom right": "x1=0,y1=0,x2=1,y2=1",
        "to bottom left": "x1=1,y1=0,x2=0,y2=1",
        "to top right": "x1=0,y1=1,x2=1,y2=0",
        "to top left": "x1=1,y1=1,x2=0,y2=0",
    }
    if w in mapping:
        return mapping[w]
    m = re.match(r"^(-?[\d.]+)deg$", w)
    if m:
        grad = float(m.group(1)) % 360
        import math
        rad = math.radians(grad)
        dx, dy = math.sin(rad), -math.cos(rad)
        # QSS-Koordinaten 0..1; negative Anteile → Startpunkt spiegeln
        x1, y1 = 0.5 - dx / 2, 0.5 - dy / 2
        x2, y2 = 0.5 + dx / 2, 0.5 + dy / 2
        return (f"x1={x1:.3f},y1={y1:.3f},x2={x2:.3f},y2={y2:.3f}")
    return "x1=0,x2=0,y1=0,y2=1"


def _parse_stops(rest: str):
    """Farbstopps 'color pos%, color pos%' -> Liste (farbe, pos 0..1)."""
    stops = []
    parts = [p.strip() for p in rest.split(",") if p.strip()]
    for i, teil in enumerate(parts):
        m = re.match(
            r"^(rgba?\([^)]*\)|#[0-9a-fA-F]{3,8})\s*([\d.]+)?%?$",
            teil.strip())
        farbe = m.group(1) if m else teil
        pos = None
        if m and m.group(2) is not None:
            pos = float(m.group(2)) / 100.0
        stops.append((_farbe_css_qss(farbe), pos))
    # Positionen ergänzen (gleichmäßig verteilen)
    n = len(stops)
    for i, (farbe, pos) in enumerate(stops):
        if pos is None:
            pos = i / (n - 1) if n > 1 else 0.0
        stops[i] = (farbe, pos)
    return stops


def css_zu_qss_verlauf(css: str) -> str:
    """CSS linear-/radial-gradient -> QSS qlineargradient/qradialgradient.

    Unterstützt: linear-gradient mit Richtung (to …, Ndeg) und
    Farbstopps; radial-gradient wird zu einem kreisförmigen Verlauf
    (center) vereinfacht. Ungültige Eingaben -> ''.
    """
    css = (css or "").strip().rstrip(";")
    if not css:
        return ""
    m = re.match(r"^(linear|radial)-gradient\s*\((.*)\)$",
                 css, re.IGNORECASE | re.DOTALL)
    if not m:
        return ""
    art, rest = m.group(1).lower(), m.group(2)
    if art == "radial":
        # Erstes Argument (shape/position) überspringen, wenn keine Farbe
        teile = [t.strip() for t in rest.split(",")]
        if teile and not re.match(
                r"^(rgba?\(|#)", teile[0], re.IGNORECASE):
            rest = ",".join(teile[1:])
        stops = _parse_stops(rest)
        s = ", ".join(
            f"stop:{pos:.3f} {farbe}" for farbe, pos in stops)
        return f"qradialgradient(cx:0.5, cy:0.5, radius:0.9, {s})"
    # Linear: erstes Argument ist Richtung, falls es keine Farbe ist
    teile = [t.strip() for t in rest.split(",")]
    richtung = "to bottom"
    if teile and not re.match(r"^(rgba?\(|#)", teile[0], re.IGNORECASE):
        richtung = teile[0]
        rest = ",".join(teile[1:])
    stops = _parse_stops(rest)
    s = ", ".join(f"stop:{pos:.3f} {farbe}" for farbe, pos in stops)
    return f"qlineargradient({_stop_dir(richtung)}, {s})"


# ----------------------------------------------------------- Ablage/Pfade
def themes_verzeichnis() -> str:
    p = os.path.join(data_dir(), "themes")
    os.makedirs(p, exist_ok=True)
    return p


def theme_pfad(name: str) -> str:
    sicher = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip() \
        or "Unbenannt"
    return os.path.join(themes_verzeichnis(), sicher + ".json")


def liste_themes() -> list:
    """Alle gespeicherten Themes als (name, dict), sortiert."""
    out = []
    dateien = _db.list_json(themes_verzeichnis())
    for d in sorted(dateien):
        if not d.lower().endswith(".json"):
            continue
        t = _db.read_json(os.path.join(themes_verzeichnis(), d), {})
        if isinstance(t, dict):
            out.append((t.get("name", d[:-5]), normalisiere(t)))
    return out


def theme_speichern(theme: dict) -> str:
    """Theme als <name>.json schreiben, liefert den Namen."""
    t = normalisiere(theme)
    pfad = theme_pfad(t["name"])
    _db.write_json(pfad, t)
    return t["name"]


def theme_laden(name: str):
    theme = None
    for n, t in liste_themes():
        if n == name:
            theme = t
            break
    return theme


def theme_loeschen(name: str) -> bool:
    pfad = theme_pfad(name)
    return _db.delete_json(pfad)


# ------------------------------------------------------ Import / Export
def theme_exportieren(theme: dict, ziel_pfad: str) -> str:
    """Theme als eigenständige JSON-Datei exportieren (z. B. auf
    Desktop/USB). Liefert den tatsächlich geschriebenen Pfad."""
    t = normalisiere(theme)
    if os.path.isdir(ziel_pfad):
        ziel_pfad = os.path.join(ziel_pfad,
                                 f"theme_{t['name']}.json")
    with open(ziel_pfad, "w", encoding="utf-8") as f:
        json.dump(t, f, ensure_ascii=False, indent=2)
    return ziel_pfad


def theme_importieren(quelle_pfad: str):
    """JSON-Datei einlesen, validieren und als Theme speichern.
    Liefert (name, theme) oder wirft ValueError bei ungültigem Format."""
    with open(quelle_pfad, encoding="utf-8") as f:
        daten = json.load(f)
    if not isinstance(daten, dict) or "name" not in daten:
        raise ValueError("Keine gültige Theme-Datei (Name fehlt).")
    # Tokens/Verläufe grob validieren, damit kaputte Dateien nicht
    # die ganze Darstellung zerschießen
    for key, _l, default, _h in TOKENS:
        if key in daten and not ist_farbe(daten[key]):
            raise ValueError(f"Ungültige Farbe in '{key}': "
                             f"{daten[key]!r}")
    for key, _l, _d in GRADIENTS:
        if key in daten and not ist_verlauf(daten[key]):
            raise ValueError(f"Ungültiger Verlauf in '{key}' – "
                             "erwartet linear-/radial-gradient(...)")
    name = str(daten["name"]).strip() or "Importiert"
    daten["name"] = name
    theme_speichern(daten)
    return name, normalisiere(daten)
