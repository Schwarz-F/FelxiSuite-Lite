"""Sicherer Etikettendruck: unabhängige Etiketten-Profile für EPL, ZPL und ESC/POS.

Druckbefehle sind geräteabhängig. Niemals ZPL/EPL blind an einen reinen
ESC/POS-Bondrucker senden: Das kann Papier verschwenden und Störungen auslösen.
Ein Label-Job enthält alle Kopien (statt mehrfach angehängter Initialisierungen).
"""
import re

DEFAULT_ETIKETT = {
    "etikett_drucker": "",  # leer => bewusst noch kein Drucker gewählt
    "etikett_sprache": "epl",
    "etikett_medium": "luecke",  # endlos, luecke, marke
    "etikett_breite_mm": 50.0,
    "etikett_hoehe_mm": 30.0,
    "etikett_abstand_mm": 3.0,
    "etikett_offset_mm": 0.0,
    "etikett_oben_mm": 0.0,
    "etikett_dpi": 203,
    "etikett_geschwindigkeit": 3,
    "etikett_dichte": 8,
    "etikett_vorschub_mm": 2.0,
}


def profil(settings):
    p = {**DEFAULT_ETIKETT, **(settings or {})}
    lang = p["etikett_sprache"]
    medium = p["etikett_medium"]
    if lang not in ("epl", "zpl", "escpos"):
        raise ValueError("Etiketten-Druckersprache muss EPL, ZPL oder ESC/POS sein.")
    if medium not in ("endlos", "luecke", "marke"):
        raise ValueError("Unbekannte Medienart.")
    if lang == "escpos" and medium != "endlos":
        raise ValueError("ESC/POS unterstützt keine Etikettenlücken/Marken. "
                         "Endlospapier wählen oder ZPL/EPL-fähigen Drucker nutzen.")
    numeric = {"etikett_breite_mm": (20, 120), "etikett_hoehe_mm": (10, 300),
               "etikett_abstand_mm": (0, 20), "etikett_offset_mm": (-15, 15),
               "etikett_oben_mm": (0, 20),
               "etikett_vorschub_mm": (0, 20), "etikett_dpi": (100, 600),
               "etikett_geschwindigkeit": (1, 8), "etikett_dichte": (0, 15)}
    for key, (minimum, maximum) in numeric.items():
        try:
            v = float(p[key])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{key}: Zahl erwartet") from exc
        if not minimum <= v <= maximum:
            raise ValueError(f"{key} muss zwischen {minimum} und {maximum} liegen.")
        p[key] = v
    return p


def _dots(mm, dpi):
    return max(0, round(float(mm) / 25.4 * dpi))


def _safe(text, max_len=90):
    return re.sub(r'[\r\n"^~\\]', ' ', str(text or ''))[:max_len].strip()


def etiketten_bytes(name, preis, artikelnummer, anzahl=1, settings=None):
    """Fertiger *einziger* Raw-Job. Kein Abreißen, keine Endlos-Papierflut."""
    p = profil(settings)
    count = int(anzahl)
    if not 1 <= count <= 500:
        raise ValueError("Etikettenanzahl muss 1 bis 500 betragen.")
    lang, medium, dpi = p["etikett_sprache"], p["etikett_medium"], p["etikett_dpi"]
    width = _dots(p["etikett_breite_mm"], dpi)
    height = _dots(p["etikett_hoehe_mm"], dpi)
    gap = _dots(p["etikett_abstand_mm"], dpi) if medium != "endlos" else 0
    left = max(0, _dots(p["etikett_offset_mm"], dpi))
    top = _dots(p["etikett_oben_mm"], dpi)
    # Bei Einzeletiketten darf der zusätzliche Leerraum den Barcode
    # nicht über die Etikettenkante verschieben. Bei ESC/POS-Endlosrolle
    # gibt es keine feste Labelhöhe für das Druckbild.
    if lang in ("epl", "zpl") and top:
        barcode_y = max(60 if lang == "epl" else 70, height // 2)
        barcode_h = max(25 if lang == "epl" else 24, height // 4)
        if barcode_y + barcode_h + top > height:
            raise ValueError("Oberer Freiraum zu groß für die Etikettenhöhe; "
                             "bitte Wert reduzieren oder Etikettenhöhe erhöhen.")
    name = _safe(name, 45)
    code = re.sub(r'[^a-zA-Z0-9._/-]', '', str(artikelnummer or ''))[:24] or 'ARTIKEL'
    amount = f"{float(preis):.2f} EUR"
    speed = int(p["etikett_geschwindigkeit"])
    density = int(p["etikett_dichte"])
    if lang == "epl":
        # Q = Medienlänge und Sensorlücke/Schwarzmarke (B). Kein P1 pro Kopie.
        media = f"Q{height},{'B' if medium == 'marke' else ''}{gap}"
        lines = ["N", f"q{width}", media, f"S{speed}", f"D{density}",
                 f' A{10+left},{12+top},0,3,1,1,N,"{name}"'.lstrip(),
                 f'A{10+left},{max(34, height//4)+top},0,3,1,1,N,"{amount}"',
                 f'B{10+left},{max(60, height//2)+top},0,1,2,2,{max(25, height//4)},B,"{code}"',
                 f"P{count}"]
        return ("\n".join(lines) + "\n").encode("cp437", "replace")
    if lang == "zpl":
        sensor = {"endlos": "N", "luecke": "Y", "marke": "M"}[medium]
        lines = ["^XA", f"^PW{width}", f"^LL{height}", f"^MN{sensor}",
                 f"^PR{speed}", f"^MD{density}", f"^LH{left},0",
                 f"^FO12,{12+top}^A0N,25,20^FD{name}^FS",
                 f"^FO12,{max(37,height//4)+top}^A0N,28,23^FD{amount}^FS",
                 f"^FO12,{max(70,height//2)+top}^BY2,2,{max(24,height//4)}^BCN,{max(24,height//4)},Y,N,N^FD{code}^FS",
                 f"^PQ{count},0,1,N", "^XZ"]
        return ("\n".join(lines) + "\n").encode("utf-8", "replace")
    # ESC/POS: absichtlich ohne GS V Cut, ohne FF und ohne viele LF.
    # Sensoren bei ESC/POS nicht verfügbar; nur Endlosrolle.
    line_width = max(16, min(48, width // 12))
    result = bytearray(b"\x1b@")  # einmal initialisieren
    for _ in range(count):
        # ESC J: Abstand vor dem ersten Druckbild; kein FF/Schneidekommando.
        if top:
            for chunk in range(0, top, 255):
                result.extend(bytes((0x1B, 0x4A, min(255, top-chunk))))
        result.extend(b"\x1ba\x01\x1bE\x01")
        result.extend((name[:line_width] + "\n").encode("cp858", "replace"))
        result.extend(b"\x1bE\x00")
        result.extend((amount + "\n" + code + "\n").encode("cp858", "replace"))
        # höchstens 20 mm Vorschub; nicht über Druckertreiber-Footer hinaus.
        feed = min(180, _dots(p["etikett_vorschub_mm"], dpi))
        if feed:
            result.extend(bytes((0x1B, 0x4A, feed)))
    return bytes(result)
