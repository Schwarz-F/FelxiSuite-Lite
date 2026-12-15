"""Rastervorschau aus tatsächlich an den Drucker gesendeten ZPL/EPL-Daten.

Koordinaten/Papierbreite, Bitmapgrafiken, Trennlinien und Fontgrößen werden
in Druckerpixeln (203 dpi) ausgewertet. Zebra-Schrift und Hardwarekontraste
sind auf fremden Displays nur angenähert; kein Druckeremulator.
"""
from io import BytesIO
import re
from PIL import Image, ImageDraw, ImageFont

_FONT_PATHS = ("C:/Windows/Fonts/consola.ttf", "C:/Windows/Fonts/lucon.ttf",
               "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
               "/usr/share/fonts/truetype/liberation2/LiberationMono-Regular.ttf")


def _font(hoehe):
    for path in _FONT_PATHS:
        try:
            return ImageFont.truetype(path, max(7, int(hoehe)))
        except (OSError, ValueError):
            continue
    return ImageFont.load_default()


def _text(d, xy, txt, h, char_w=None):
    """Text im echten ZPL/EPL-Zeichenraster zeichnen, ohne Glyphen zu verformen.

    Zebra-Bitmapfonts haben einen definierten Zellvorschub (z.B. 7x11,
    10x18, 13x26 Punkte). Eine Desktop-TTF ist meist breiter: wenn man
    sie ungeprüft mit diesem Vorschub zeichnet, überlagern sich Nachbarn
    und der Bon wirkt kaputt. Stattdessen wird die *Schriftgröße* so
    gewählt, dass jedes Zeichen unverzerrt in seine Druckerzelle passt.
    """
    if not txt:
        return
    h = max(7, int(h))
    if char_w is None:
        d.text(xy, txt, fill='black', font=_font(h), anchor='lt')
        return
    char_w = max(1, int(char_w))
    # Einmal die breiteste Glyphe ermitteln, nicht pro Buchstabe ändern:
    # dadurch bleiben Grundlinie und Schrifthöhe einer Zeile einheitlich.
    sample = 'MW@#0123456789' + str(txt)
    font = None
    for size in range(h, 6, -1):
        candidate = _font(size)
        # getlength ist mit proportionalen Fonts robuster als getbbox.
        widest = max(candidate.getlength(ch) for ch in set(sample))
        bbox = candidate.getbbox('MWgyp')
        if widest <= char_w - 0.5 and (bbox[3] - bbox[1]) <= h:
            font = candidate
            break
    if font is None:
        font = _font(7)
    x, y = xy
    # 'lt' uses each glyph's ink top. This lifted periods, commas and
    # dashes to the top of the line (e.g. 0.00 was rendered as 0'00).
    # Use the SAME typographic baseline for every glyph in the printer row.
    baseline = int(y) + font.getmetrics()[0]
    for ch in txt:
        if ch != ' ':
            width = font.getlength(ch)
            d.text((round(x + max(0, (char_w-width)/2)), baseline), ch,
                   fill='black', font=font, anchor='ls')
        x += char_w


def _barcode128(draw, x, y, inhalt, hoehe=60, modbreite=2):
    """Code128 anhand derselben Barcode-Symbolik wie Zebra drucken."""
    try:
        from reportlab.graphics.barcode.code128 import Code128
        barcode = Code128(inhalt, barWidth=modbreite, barHeight=hoehe, quiet=False)
        barcode.validate()
        barcode.encode()
        barcode.decompose()
        pos = x
        for letter in barcode.decomposed:
            breite = (ord(letter.lower()) - ord("a") + 1) * modbreite
            if letter.isupper():
                draw.rectangle((pos, y, pos + breite - 1, y + hoehe - 1), fill="black")
            pos += breite
    except (ValueError, TypeError, ImportError):
        draw.rectangle((x, y, x+max(40, len(inhalt)*16), y+hoehe), outline="black")


def _zpl(rohdaten):
    src = rohdaten.decode("cp437", "replace")
    width = int((re.search(r"\^PW(\d+)", src) or (None, "400"))[1])
    height = int((re.search(r"\^LL(\d+)", src) or (None, "600"))[1])
    img = Image.new("RGB", (max(80, width), min(12000, max(60, height))), "white")
    draw = ImageDraw.Draw(img)
    for m in re.finditer(r"\^FO(\d+),(\d+)(.*?)(?=\^FO|\^PQ|\^XZ|$)", src, re.S):
        x, y = int(m[1]), int(m[2]); segment = m[3]
        if f := re.search(r"\^A([BDF])N,(\d+),(\d+)\^FD(.*?)\^FS", segment, re.S):
            _text(draw, (x, y), f[4], int(f[2]), int(f[3]))
        elif f := re.search(r"\^GB(\d+),(\d+),(\d+)\^FS", segment):
            draw.rectangle((x, y, x+int(f[1]), y+max(1,int(f[2]))), fill="black")
        elif f := re.search(r"\^GFA,(\d+),(\d+),(\d+),([0-9A-F]+)\^FS", segment):
            total, rowbytes, hexdata = int(f[1]), int(f[3]), f[4]
            try:
                packed = bytes.fromhex(hexdata)[:total]
                h = len(packed) // rowbytes
                for yy in range(h):
                    for bidx, b in enumerate(packed[yy * rowbytes:(yy+1)*rowbytes]):
                        if b:
                            for bit in range(8):
                                if b & (128 >> bit):
                                    draw.point((x + bidx * 8 + bit, y + yy), fill="black")
            except (ValueError, ZeroDivisionError):
                pass
        elif f := re.search(r"\^BCN,(\d+).*?\^FD(.*?)\^FS", segment, re.S):
            _barcode128(draw, x, y, f[2], int(f[1]), 2)
    return img


def _epl(rohdaten):
    from bon.metrics import druck_config
    cfg = druck_config()
    breite = int(cfg.get("width_dots", 400))
    img = Image.new("RGB", (max(80, breite), 12000), "white")
    draw = ImageDraw.Draw(img)
    maximal = 0
    i = 0
    while i < len(rohdaten):
        if rohdaten[i:i+2] == b"GW":
            m = re.match(rb"GW(\d+),(\d+),(\d+),(\d+),", rohdaten[i:])
            if m:
                x,y,wbytes,h = [int(v) for v in m.groups()]
                pos = i + m.end()
                packed = rohdaten[pos:pos + wbytes*h]
                for yy in range(h):
                    for bidx,b in enumerate(packed[yy*wbytes:(yy+1)*wbytes]):
                        for bit in range(8):
                            if not b & (128 >> bit):
                                draw.point((x+bidx*8+bit,y+yy), fill="black")
                maximal=max(maximal,y+h)
                i = pos + wbytes*h
                continue
        ende = rohdaten.find(b"\n", i)
        if ende < 0:
            ende=len(rohdaten)
        line = rohdaten[i:ende].decode("cp437", "replace").rstrip("\r")
        a = re.match(r'A(\d+),(\d+),\d+,(\d+),\d+,\d+,N,"(.*?)"', line)
        x = re.match(r'X(\d+),(\d+),\d+,(\d+),(\d+)', line)
        b = re.match(r'B(\d+),(\d+),.*?"(.*?)"', line)
        if a:
            xx, yy, face, content = a.groups()
            h = {"1":11,"2":18,"3":26}.get(face,11)
            _text(draw,(int(xx),int(yy)),content,h,
                  {"1": 8, "2": 12, "3": 14}.get(face, 8))
            maximal=max(maximal,int(yy)+h)
        elif x:
            xx,yy,xe,ye=map(int,x.groups())
            draw.line((xx,yy,xe,ye),fill="black")
            maximal=max(maximal,ye)
        elif b:
            xx,yy,text=b.groups();xx=int(xx);yy=int(yy)
            _barcode128(draw, xx, yy, text, 60, 2)
            maximal=max(maximal,yy+60)
        i = ende + 1
    return img.crop((0,0,breite,min(12000,max(120,maximal+int(cfg.get("bottom",30))))))


def druckbild_png(rohdaten, sprache):
    if str(sprache).lower() == "zpl":
        img = _zpl(rohdaten)
    else:
        img = _epl(rohdaten)
    out = BytesIO()
    img.save(out,format="PNG")
    return out.getvalue()
