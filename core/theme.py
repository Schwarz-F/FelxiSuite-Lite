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


# Mitgelieferte Farbwelten bleiben getrennt von Dateien im Benutzerprofil.
VORLAGEN = {
    "standard": ("Sortware Standard", {}),
    "nachtblau": ("Nachtblau", {
        "bg_dark": "#181e28", "bg_panel": "#202938", "bg_input": "#293548",
        "border": "#40516a", "text": "#e1e9f4", "accent": "#365eab",
        "accent_hover": "#2b4d90", "accent_pressed": "#213d75",
    }),
    "graphit": ("Graphit", {
        "bg_dark": "#181819", "bg_panel": "#232326", "bg_input": "#2b2b30",
        "border": "#42424b", "text": "#e3e3e9", "accent": "#655195",
        "accent_hover": "#564381", "accent_pressed": "#47366b",
    }),
    "kupfer": ("Kupfer", {
        "bg_dark": "#221d1a", "bg_panel": "#2b2420", "bg_input": "#362d27",
        "border": "#504239", "text": "#eee5df", "accent": "#8f4e32",
        "accent_hover": "#783e27", "accent_pressed": "#61311f",
    }),
}


def theme_vorlage(kennung: str) -> dict:
    name, farben = VORLAGEN.get(kennung, VORLAGEN["standard"])
    return {**DEFAULT_THEME, **farben, "name": name}


def theme_aus_einstellungen(einstellungen: dict):
    """Aktives Benutzer- oder Vorlagen-Theme; None steht für Sortware Standard."""
    name = einstellungen.get("theme_aktiv") or ""
    if name:
        return theme_laden(name)
    kennung = einstellungen.get("theme_vorlage") or "standard"
    if kennung in VORLAGEN and kennung != "standard":
        return theme_vorlage(kennung)
    return None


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
    for key, _label, default, _h in TOKENS:
        wert = out.get(key)
        out[key] = wert.strip() if ist_farbe(wert) and wert.strip() else default
    for key, _label, _hinweis in GRADIENTS:
        wert = out.get(key)
        out[key] = wert.strip() if ist_verlauf(wert) else ""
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


_FARBSTOPP = re.compile(
    r"^(rgba?\(\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}"
    r"(?:\s*,\s*(?:\d+(?:\.\d*)?|\.\d+))?\s*\)"
    r"|#[0-9a-f]{6}(?:[0-9a-f]{2})?|#[0-9a-f]{3}|[a-z]{3,24})"
    r"(?:\s+((?:\d+(?:\.\d*)?|\.\d+))%)?$", re.IGNORECASE)


def _parse_stops(teile: list[str]):
    """Nur Farben und optionale Stopp-Prozentwerte aus dem Eingabefeld übernehmen."""
    if len(teile) < 2:
        return None
    stops = []
    for i, teil in enumerate(teile):
        m = _FARBSTOPP.fullmatch(teil)
        if not m:
            return None
        farbe, position = m.groups()
        if farbe.lower().startswith(("rgb(", "rgba(")):
            zahlen = farbe[farbe.index("(") + 1:-1].split(",")
            if len(zahlen) != (4 if farbe.lower().startswith("rgba") else 3):
                return None
            if any(not 0 <= int(v) <= 255 for v in zahlen[:3]):
                return None
            if len(zahlen) == 4 and not 0 <= float(zahlen[3]) <= 1:
                return None
        pos = float(position) / 100 if position is not None else i / (len(teile) - 1)
        if not 0 <= pos <= 1:
            return None
        stops.append((_farbe_css_qss(farbe), pos))
    return stops


def css_zu_qss_verlauf(css: str) -> str:
    """CSS-Verlauf mit Hex-/RGB-Farben in eine Qt-Farbfläche übersetzen."""
    if not isinstance(css, str):
        return ""
    m = re.fullmatch(r"(linear|radial)-gradient\s*\((.*)\)",
                     css.strip().rstrip(";"), re.IGNORECASE)
    if not m:
        return ""
    art, rest = m.group(1).lower(), m.group(2)
    teile = [t.strip() for t in re.split(r",\s*(?![^()]*\))", rest)]
    richtung = "to bottom"
    if art == "linear" and re.fullmatch(
            r"(?:to\s+(?:top|bottom|right|left)(?:\s+(?:top|bottom|right|left))?"
            r"|-?(?:\d+(?:\.\d*)?|\.\d+)deg)", teile[0], re.IGNORECASE):
        richtung = teile.pop(0)
    elif art == "radial" and re.fullmatch(
            r"(?:circle|ellipse)(?:\s+at\s+center)?", teile[0], re.IGNORECASE):
        teile.pop(0)
    stops = _parse_stops(teile)
    if stops is None:
        return ""
    s = ", ".join(f"stop:{pos:.3f} {farbe}" for farbe, pos in stops)
    if art == "radial":
        return f"qradialgradient(cx:0.5, cy:0.5, radius:0.9, {s})"
    return f"qlineargradient({_stop_dir(richtung)}, {s})"


# ----------------------------------------------------------- Ablage/Pfade
def themes_verzeichnis() -> str:
    from core.storage import data_dir
    p = os.path.join(data_dir(), "themes")
    os.makedirs(p, exist_ok=True)
    return p


def theme_pfad(name: str) -> str:
    sicher = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip() \
        or "Unbenannt"
    return os.path.join(themes_verzeichnis(), sicher + ".json")


def liste_themes() -> list:
    """Alle gespeicherten Themes als (name, dict), sortiert."""
    from core import database as _db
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
    from core import database as _db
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
    from core import database as _db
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


def theme_importieren(quelle_pfad: str, *, ueberschreiben=True):
    """JSON-Datei einlesen, validieren und als Theme speichern.
    Liefert (name, theme) oder wirft ValueError bei ungültigem Format."""
    from core import database as _db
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
        if key in daten and (not ist_verlauf(daten[key])
                             or (daten[key].strip() and not css_zu_qss_verlauf(daten[key]))):
            raise ValueError(f"Ungültiger Verlauf in '{key}' – "
                             "erwartet linear-/radial-gradient(...)")
    name = str(daten["name"]).strip() or "Importiert"
    if not ueberschreiben and _db.json_exists(theme_pfad(name)):
        raise FileExistsError(name)
    daten["name"] = name
    theme_speichern(daten)
    return name, normalisiere(daten)
