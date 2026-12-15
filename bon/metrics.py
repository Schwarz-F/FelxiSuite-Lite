"""Druckmaße, Schriftmetriken und Zeilenumbruch für den Kassenbon.
Liest die Papier-/Druckereinstellungen aus settings.json."""


def druck_config():
    try:
        from settings import load_settings
        s = load_settings(include_secrets=False)
    except ImportError:
        s = {}
    breite_mm = float(s.get("papier_breite_mm", 48) or 48)
    return {
        "width_dots": int(breite_mm * 8),          # 203 dpi = 8 Dots/mm
        "left": int(s.get("rand_links_dots", 10) or 10),
        "bottom": int(s.get("rand_unten_dots", 16) or 16),
        "top": 20,
        "dichte": max(0, min(15, int(s.get("druck_dichte", 8)))),
        "logo_scale": max(10, min(100, float(s.get("logo_skalierung", 60)))) / 100.0,
        "qr_scale": max(20, min(100, float(s.get("qr_skalierung", 50)))) / 100.0,
        "logo_dither": bool(s.get("logo_dither", True)),
        "extra_zeilenabstand": int(s.get("zeilenabstand", 0) or 0),
    }


# Zeichenbreite in Dots je logischer Fontstufe – konservatives Maximum aus
# EPL (Font 1/2/3 = 10/12/14) und ZPL (B/D/F = 9/12/16), damit auf BEIDEN
# Druckersprachen nie rechts abgeschnitten wird.
FONT_CHAR_W = {1: 10, 2: 12, 3: 16}
FONT_LINE_H = {1: 22, 2: 26, 3: 32}


def usable_dots(cfg=None):
    cfg = cfg or druck_config()
    return cfg["width_dots"] - 2 * cfg["left"]


def max_chars(font, cfg=None):
    return max(8, usable_dots(cfg) // FONT_CHAR_W.get(font, 10))


def wrap_text(text, font, cfg=None):
    """Bricht zu lange Zeilen um (wortweise; ohne Leerzeichen hart).
    Folgezeilen werden 2 Zeichen eingerückt."""
    w = max_chars(font, cfg)
    if len(text) <= w:
        return [text]
    out, rest, first = [], text, True
    while rest:
        budget = w if first else w - 2
        if len(rest) <= budget:
            out.append(rest if first else "  " + rest)
            break
        cut = rest.rfind(" ", 0, budget + 1)
        if cut <= 0:
            cut = budget                      # kein Leerzeichen -> hart trennen
        out.append(rest[:cut] if first else "  " + rest[:cut])
        rest = rest[cut:].lstrip(" ")
        first = False
    return out


def amount_line(label, value, font=1, cfg=None):
    """Label links, Betrag rechtsbündig – exakt auf die Papierbreite
    gerechnet (FIX: abgeschnittene Summen)."""
    w = max_chars(font, cfg)
    label = label[:max(0, w - len(value) - 1)]
    return label + value.rjust(w - len(label))


def fit_header_font(text, cfg=None):
    """Größte Schrift, in die der Text ohne Umbruch passt (FIX: langer
    Firmenname)."""
    for font in (3, 2, 1):
        if len(text) <= max_chars(font, cfg):
            return font
    return 1