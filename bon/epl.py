"""EPL2-Renderer (Zebra LP 2824, 203 dpi = 8 Dots/mm, Endlospapier).

Rendert die zentrale Instruktionsliste aus bon/layout.py
(build_bon_instructions) -> EPL und ZPL nutzen exakt dasselbe Layout,
inkl. Boneditor-Konfiguration (Reihenfolge, Sichtbarkeit, eigene Zeilen)
und Dokumenttyp-Banner (doc_typ).

- Bild-Rendering: Logos mit Floyd-Steinberg-Dithering (Graustufen-Optik),
  QR-Codes mit harter Schwelle ohne Skalierungsverlust
- Grafikfehler werden als Textzeile auf den Bon gedruckt statt still
  verschluckt
- Papierbreite/Ränder/Dichte kommen aus bon/metrics.py (settings.json)
"""
try:
    from PIL import Image
except ImportError:
    Image = None

from bon.metrics import druck_config, FONT_LINE_H, wrap_text
from bon.render_shared import (bild_schwarzbits, druckauftrag_vorbereiten,
                               ersetze_sonderzeichen)


def epl_escape(text):
    return ersetze_sonderzeichen(text).replace('"', "'")

def image_to_epl_bitmap(img_path, max_width_dots, dither=True):
    """Bild -> EPL GW (Bit 1 = weiß, 0 = schwarz)."""
    w, h, wbytes, data = bild_schwarzbits(
        img_path, max_width_dots, dither, Image)
    return w, h, wbytes, bytes(bit ^ 0xFF for bit in data)

def build_epl_bytes(header_lines, items, footer_lines, logo_path=None,
                    zahlung=None, qr_path=None, kasse_info=None,
                    instructions=None, doc_typ=None, doc_meta=None):
    """Baut den EPL2-Datenstrom. Ohne 'instructions' wird das Layout aus
    dem Boneditor (bon/layout.py) erzeugt; mit 'instructions' werden
    Custom-Bons direkt gerendert."""
    cfg = druck_config()
    bon_settings, speed, copies, instructions, y = druckauftrag_vorbereiten(
        cfg, instructions, header_lines, items, footer_lines, zahlung,
        qr_path, kasse_info, logo_path, doc_typ, doc_meta)
    width, left = cfg["width_dots"], cfg["left"]
    zeile_extra = cfg["extra_zeilenabstand"]
    parts = []

    for ins in instructions:
        if ins[0] == "text":
            font = ins[2]
            for zeile in wrap_text(epl_escape(str(ins[1])), font, cfg):
                ausrichtung = ins[3] if len(ins) > 3 else "links"
                breite = len(zeile) * {1: 8, 2: 12, 3: 14}.get(font, 8)
                x = left
                if ausrichtung == "mitte":
                    x += max(0, (width - 2 * left - breite) // 2)
                elif ausrichtung == "rechts":
                    x += max(0, width - 2 * left - breite)
                parts.append(f'A{x},{y},0,{font},1,1,N,'
                             f'"{zeile}"')
                y += FONT_LINE_H.get(font, 22) + zeile_extra
        elif ins[0] == "line":
            parts.append(f"X{left},{y},1,{width - left},{y}")
        elif ins[0] == "spacer":
            y += ins[1]
        elif ins[0] == "barcode":
            # Code 128 nativ (EPL2 'B'-Befehl)
            code = ins[1]
            parts.append(f'B{left},{y},0,2,60,0,0,0,'
                         f'"{epl_escape(code)}"')
            y += 76
        elif ins[0] == "image":
            dither = ins[3] if len(ins) > 3 else True
            try:
                target_w = int(width * ins[2])
                w, h, wbytes, data = image_to_epl_bitmap(
                    ins[1], target_w, dither)
                x = left + max(0, (width - 2 * left - w) // 2)
                # Kommando + Binaerdaten in EINEM Part, Komma vor den Daten
                parts.append(("__RAW__",
                              f"GW{x},{y},{wbytes},{h},".encode("cp437")
                              + data))
                y += h + 12
            except Exception as exc:
                # Fehler sichtbar machen statt still überspringen
                parts.append(f'A{left},{y},0,1,1,1,N,'
                             f'"[Grafikfehler: '
                             f'{epl_escape(str(exc)[:24])}]"')
                y += FONT_LINE_H[1]

    # Überschuss der letzten Zeile abziehen (Font 1 ~12 Dots hoch)
    form_len = y - (FONT_LINE_H[1] - 12) + cfg["bottom"] + max(
        0, min(120, int(bon_settings.get("bon_vorschub_abriss_dots", 0))))

    out = bytearray()
    out += b"N\n"
    out += f"D{cfg['dichte']}\n".encode("cp437")     # Druckdichte
    out += f"S{speed}\n".encode("cp437")
    out += f"q{width}\n".encode("cp437")
    out += f"Q{form_len},0\n".encode("cp437")        # Gap 0 = ENDLOS
    for p in parts:
        if isinstance(p, tuple) and p[0] == "__RAW__":
            out += p[1] + b"\n"
        else:
            out += (p + "\n").encode("cp437", errors="replace")
    out += f"P{copies}\n".encode("cp437")
    return bytes(out)