"""Gemeinsame Druckvorbereitung für EPL2 und ZPL.

Drucksprachen-spezifische Befehle bleiben in bon/epl.py und bon/zpl.py.
Diese Helfer verändern weder Einstellungen noch die Bilddateien selbst.
"""


SONDERZEICHEN = {
    "ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe",
    "Ü": "Ue", "ß": "ss", "€": "EUR", "–": "-",
    "\u201c": '\"', "\u201e": '\"',
}


def ersetze_sonderzeichen(text):
    """Gemeinsame Transliteration, vor sprachspezifischem Escaping."""
    for quelle, ziel in SONDERZEICHEN.items():
        text = text.replace(quelle, ziel)
    return text


def bild_schwarzbits(pfad, breite_dots, dither, pil_image):
    """Monochromes Bitmap mit Bit 1 = schwarz, Bit 0 = weiß.

    EPL invertiert die Bits anschließend, ZPL verwendet sie unverändert.
    Die bisherige Resize-/Schwellwertlogik bleibt identisch.
    """
    if not pil_image:
        raise RuntimeError("Pillow fehlt ('pip install pillow').")
    bild = pil_image.open(pfad).convert("L")
    if dither:
        if bild.width != breite_dots:
            faktor = breite_dots / bild.width
            bild = bild.resize(
                (breite_dots, max(1, int(bild.height * faktor))),
                pil_image.LANCZOS)
        bild = bild.convert("1")
    else:
        if bild.width > breite_dots:
            faktor = -(-bild.width // breite_dots)
            bild = bild.resize((bild.width // faktor, bild.height // faktor),
                               pil_image.NEAREST)
        elif breite_dots // bild.width >= 2:
            faktor = breite_dots // bild.width
            bild = bild.resize((bild.width * faktor, bild.height * faktor),
                               pil_image.NEAREST)
        bild = bild.point(lambda pixel: 0 if pixel < 128 else 255).convert(
            "1", dither=pil_image.NONE)
    zeilenbytes = (bild.width + 7) // 8
    daten = bytearray(zeilenbytes * bild.height)
    pixel = bild.load()
    for y in range(bild.height):
        for x in range(bild.width):
            if pixel[x, y] == 0:
                daten[y * zeilenbytes + x // 8] |= 1 << (7 - (x % 8))
    return bild.width, bild.height, zeilenbytes, bytes(daten)


def druckauftrag_vorbereiten(cfg, anweisungen, kopf, positionen, fuss,
                            zahlung, qr_pfad, kasse, logo_pfad, dokumenttyp,
                            metadaten):
    """Gemeinsame Einstellungen und Layout-Anweisungen für EPL und ZPL."""
    from settings import load_settings
    einstellungen = load_settings(include_secrets=False)
    geschwindigkeit = max(1, min(6, int(
        einstellungen.get("bon_geschwindigkeit", 2))))
    kopien = max(1, min(10, int(einstellungen.get("bon_kopien", 1))))
    if anweisungen is None:
        from bon.layout import build_bon_instructions
        try:
            logo_erlaubt = load_settings(include_secrets=False).get(
                "logo_auf_bon", True)
        except ImportError:
            logo_erlaubt = True
        anweisungen = build_bon_instructions(
            kopf, positionen, fuss, zahlung, qr_pfad, kasse,
            logo_pfad if logo_erlaubt else None,
            doc_typ=dokumenttyp, doc_meta=metadaten)
    y = cfg["top"] + max(0, min(150, int(
        einstellungen.get("bon_oben_dots", 8))))
    return einstellungen, geschwindigkeit, kopien, anweisungen, y
