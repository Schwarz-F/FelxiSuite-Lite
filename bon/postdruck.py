"""Purchased postal labels: render original artwork at 203 dpi, rotated along roll."""
from pathlib import Path


def post_bild(path, seite=1, drehen=True, zuschneiden=True):
    from PIL import Image, ImageOps
    path = Path(path)
    if path.suffix.lower() == '.pdf':
        import pymupdf
        with pymupdf.open(path) as doc:
            if not 1 <= seite <= len(doc):
                raise ValueError(f'Die PDF hat {len(doc)} Seite(n).')
            pix = doc[seite - 1].get_pixmap(matrix=pymupdf.Matrix(203 / 72, 203 / 72), alpha=False)
            img = Image.frombytes('RGB', [pix.width, pix.height], pix.samples)
    else:
        with Image.open(path) as source:
            source.load()
            img = ImageOps.exif_transpose(source).convert('RGBA')
            dpi = source.info.get('dpi', (203, 203))
            white = Image.new('RGBA', img.size, 'white')
            white.alpha_composite(img)
            img = white.convert('RGB')
            dx, dy = dpi if isinstance(dpi, tuple) else (dpi, dpi)
            img = img.resize((max(1, round(img.width * 203 / (dx or 203))),
                              max(1, round(img.height * 203 / (dy or 203)))))
    if zuschneiden:
        ink = img.convert('L').point(lambda p: 255 if p < 220 else 0)
        bbox = ink.getbbox()
        if not bbox:
            raise ValueError('Die gewählte Seite ist leer.')
        img = ImageOps.expand(img.crop(bbox), border=16, fill='white')
    if drehen and img.width > img.height:
        img = img.transpose(Image.Transpose.ROTATE_90)
    return img


def post_druckdaten(img, sprache, breite, rand=0, skalieren=False):
    from PIL import Image
    nutzbar = int(breite) - 2 * int(rand)
    if nutzbar < 8:
        raise ValueError('Ungültige Papierbreite/Ränder.')
    if img.width > nutzbar:
        if not skalieren:
            raise ValueError(f'Das Motiv ist {img.width / 8:.1f} mm breit; verfügbar sind '
                             f'{nutzbar / 8:.1f} mm. Breiteres Papier verwenden oder Skalierung wählen.')
        img = img.resize((nutzbar, max(1, round(img.height * nutzbar / img.width))), Image.Resampling.NEAREST)
    img = img.convert('L').point(lambda p: 0 if p < 160 else 255).convert('1', dither=Image.Dither.NONE)
    padded = Image.new('1', (((img.width + 7) // 8) * 8, img.height), 255)
    padded.paste(img, (0, 0))
    img = padded
    # Pillow packs black=0, white=1. ZPL needs inverted bits; EPL keeps them.
    bits = bytes(value ^ 255 for value in img.tobytes())
    rowbytes = (img.width + 7) // 8
    if sprache == 'zpl':
        return (f'^XA^MNN^MMT^LH0,0^PW{int(breite)}^LL{img.height + 32}^FO{int(rand)},16'
                f'^GFA,{len(bits)},{len(bits)},{rowbytes},{bits.hex().upper()}^FS^PQ1^XZ').encode('ascii')
    return (f'N\nq{int(breite)}\nQ{img.height + 32},0\nGW{int(rand)},16,{rowbytes},{img.height},'.encode('ascii')
            + img.tobytes() + b'\nP1\n')
