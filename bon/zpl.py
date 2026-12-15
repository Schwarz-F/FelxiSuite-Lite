"""ZPL-Renderer (Zebra LP 2824 Plus im ZPL-Modus, 203 dpi = 8 Dots/mm).

Rendert dieselbe Instruktionsliste wie bon/epl.py – ein Layout, zwei
Druckersprachen. Enthält zusätzlich die textuelle Bon-Vorschau
(build_preview_text_kassenbon), die von Editor, Vorschau-Dialog und
Boneditor verwendet wird.

- ^ und ~ sind ZPL-Steuerzeichen und werden aus Texten entfernt
- Bild-Rendering: Logos mit Dithering, QR-Codes mit harter Schwelle
- Grafikfehler werden als Textzeile auf den Bon gedruckt
"""
try:
    from PIL import Image
except ImportError:
    Image = None

from bon.metrics import druck_config, FONT_LINE_H, wrap_text
from bon.render_shared import (bild_schwarzbits, druckauftrag_vorbereiten,
                               ersetze_sonderzeichen)

# logische Fontstufe -> ZPL-Bitmapfont (Monospace, damit Spalten stimmen)
# Font B = 11x7 Dots (~ EPL Font 1), D = 18x10 (~ Font 2), F = 26x13 (~ 3)
ZPL_FONT = {1: ("B", 11, 7), 2: ("D", 18, 10), 3: ("F", 26, 13)}


def zpl_escape(text):
    return ersetze_sonderzeichen(text).replace("^", " ").replace("~", " ")

def image_to_zpl_gfa(img_path, max_width_dots, dither=True):
    """Bild -> ZPL GFA (Bit 1 = schwarz)."""
    w, h, wbytes, data = bild_schwarzbits(
        img_path, max_width_dots, dither, Image)
    total = wbytes * h
    return w, h, wbytes, total, data.hex().upper()

def build_zpl_bytes(header_lines, items, footer_lines, logo_path=None,
                    zahlung=None, qr_path=None, kasse_info=None,
                    instructions=None, doc_typ=None, doc_meta=None):
    """Baut den ZPL-Datenstrom. Ohne 'instructions' wird das Layout aus
    dem Boneditor (bon/layout.py) erzeugt; mit 'instructions' werden
    Custom-Bons direkt gerendert."""
    cfg = druck_config()
    bon_settings, speed, copies, instructions, y = druckauftrag_vorbereiten(
        cfg, instructions, header_lines, items, footer_lines, zahlung,
        qr_path, kasse_info, logo_path, doc_typ, doc_meta)
    width, left = cfg["width_dots"], cfg["left"]
    zeile_extra = cfg["extra_zeilenabstand"]
    parts = []

    def add_text_at(text, font, align="links"):
        name, fh, fw = ZPL_FONT.get(font, ZPL_FONT[1])
        text = zpl_escape(text)
        textbreite = len(text) * fw
        x = left
        if align == "mitte":
            x += max(0, (width - 2 * left - textbreite) // 2)
        elif align == "rechts":
            x += max(0, width - 2 * left - textbreite)
        parts.append(f'^FO{x},{y}^A{name}N,{fh},{fw}'
                     f'^FD{text}^FS')

    for ins in instructions:
        if ins[0] == "text":
            font = ins[2]
            for zeile in wrap_text(zpl_escape(str(ins[1])), font, cfg):
                add_text_at(zeile, font,
                            ins[3] if len(ins) > 3 else "links")
                y += FONT_LINE_H.get(font, 22) + zeile_extra
        elif ins[0] == "line":
            parts.append(f'^FO{left},{y}^GB{width - 2 * left},1,1^FS')
        elif ins[0] == "spacer":
            y += ins[1]
        elif ins[0] == "barcode":
            # Code 128 nativ drucken (scharf, scannbar)
            code = ins[1]
            modul, hoehe = 2, 60
            # ca. Breite: 11 Module/Zeichen + Start/Stop/Pruefsumme
            bw = (11 * len(code) + 35) * modul
            x = left + max(0, (width - 2 * left - bw) // 2)
            parts.append(f'^FO{x},{y}^BY{modul}'
                         f'^BCN,{hoehe},N,N,N^FD{zpl_escape(code)}^FS')
            y += hoehe + 16
        elif ins[0] == "image":
            dither = ins[3] if len(ins) > 3 else True
            try:
                target_w = int(width * ins[2])
                w, h, wbytes, total, hexdata = image_to_zpl_gfa(
                    ins[1], target_w, dither)
                x = left + max(0, (width - 2 * left - w) // 2)
                parts.append(f'^FO{x},{y}'
                             f'^GFA,{total},{total},{wbytes},{hexdata}^FS')
                y += h + 12
            except Exception as exc:
                add_text_at(f"[Grafikfehler: {str(exc)[:24]}]", 1)
                y += FONT_LINE_H[1]

    # Überschuss der letzten Zeile abziehen (Font B ~11 Dots hoch)
    form_len = y - (FONT_LINE_H[1] - 11) + cfg["bottom"] + max(
        0, min(120, int(bon_settings.get("bon_vorschub_abriss_dots", 0))))

    out = bytearray()
    out += f"~SD{min(30, cfg['dichte'] * 2):02d}\n".encode()  # Dichte
    out += b"^XA\n"
    out += b"^MNN\n"                                 # Endlosmedium
    out += (b"^MMP\n" if bon_settings.get("bon_abrissmodus") == "peel"
            else b"^MMT\n")
    out += f"^PR{speed},{speed}\n".encode("cp437")
    out += f"^PW{width}\n".encode("cp437")
    out += f"^LL{form_len}\n".encode("cp437")
    out += b"^LH0,0\n"
    for p in parts:
        out += (p + "\n").encode("cp437", errors="replace")
    out += f"^PQ{copies}\n^XZ\n".encode("cp437")
    return bytes(out)


def build_preview_text_kassenbon(header_lines, items, footer_lines,
                                 zahlung=None, kasse_info=None,
                                 doc_typ=None, doc_meta=None):
    """Textuelle Vorschau – nutzt dieselbe Instruktionsliste wie der
    Druck, zeigt also exakt das konfigurierte Layout inkl. Banner."""
    from bon.layout import build_bon_instructions, instructions_to_text
    from core.girocode import girocode_gewuenscht
    qr_marker = "(girocode-vorschau)" if girocode_gewuenscht(zahlung) \
        else None
    instr = build_bon_instructions(header_lines, items, footer_lines,
                               zahlung, qr_marker, kasse_info, None,
                               doc_typ=doc_typ, doc_meta=doc_meta)  # doc_meta ergänzt
    return instructions_to_text(instr)