"""Code128-Barcode als PNG — für Gutschein-Druck (Einlösung an der Kasse).

Erzeugt das Barcode-Bild über die getestete Balkenlogik von reportlab
(code128.Code128: 'decomposed'-Laufängen a–z/A–Z × barWidth) und
zeichnet es mit PIL in ein sauberes, weiß gerahmtes PNG. Kein Ab-
hängigkeit zu rlPyCairo/renderPM (steht in dieser Installation nicht
zur Verfügung).
"""
import os

# CODE128-Zeichensatz: a–z = Balkenbreiten-Multiplikator über
# reportlab-Konvention (Kleinbuchstabe n → Lücke, Großbuchstabe →
# Balken; Wert = Ordnungszahl - 96 bzw. - 64). 'decomposed' liefert
# genau diese Zeichenkette je Modulbreite.
_BREITE = {}


def _code128_balken(code):
    """(decomposed, barWidth) für einen Code128-Wert liefern."""
    from reportlab.graphics.barcode import code128
    bc = code128.Code128(code, barHeight=60, humanReadable=False,
                         quiet=True)
    bc._calculate()
    return bc.decomposed, float(bc.barWidth)


def code128_png(code, pfad=None, hoehe_px=90, rand_px=12):
    """Barcode-PNG erzeugen. pfad=None → Temp-Datei. Rückgabe: Pfad."""
    from PIL import Image, ImageDraw

    decomposed, bar_width = _code128_balken(str(code))
    module = len(decomposed)          # Balken+Lücken = n Modulbreiten
    skalierung = 3                    # px je Modul (Scan-Sicherheit)
    b = module * skalierung
    h = hoehe_px
    img = Image.new("1", (b + 2 * rand_px, h + 2 * rand_px), 1)
    draw = ImageDraw.Draw(img)
    x = float(rand_px)
    for zeichen in decomposed:
        w = (ord(zeichen.lower()) - 96) if zeichen.islower() \
            else (ord(zeichen.upper()) - 64)
        if zeichen.isupper():         # Großbuchstabe = Balken
            draw.rectangle([x, rand_px, x + w * skalierung - 1,
                            rand_px + h - 1], fill=0)
        x += w * skalierung
        if x >= rand_px + b:          # Rundungsschutz
            break
    if pfad is None:
        import tempfile
        fd, pfad = tempfile.mkstemp(prefix="barcode_", suffix=".png")
        os.close(fd)
    img.save(pfad, "PNG")
    return pfad
