"""DIN 5008:2020 A4 address geometry shared by Word, PDF, and designer.

Coordinates always reference the **paper edge**, never a flow layout margin.
The address rectangle is 85 x 45 mm. The delivery address starts 17.7 mm
below the field top and has 27.3 mm for at most six lines.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AnschriftGeometrie:
    form: str = 'B'
    page_w_mm: float = 210.0
    page_h_mm: float = 297.0
    x_mm: float = 20.0
    field_w_mm: float = 85.0
    field_h_mm: float = 45.0
    text_x_mm: float = 25.0
    sender_h_mm: float = 17.7
    address_h_mm: float = 27.3
    window_top_mm: float | None = None
    window_h_mm: float = 45.0

    @property
    def top_mm(self):
        return self.window_top_mm if self.window_top_mm is not None else (27.0 if self.form == 'A' else 45.0)

    @property
    def address_top_mm(self):
        return self.top_mm + self.sender_h_mm

    @property
    def body_top_mm(self):
        return self.top_mm + max(self.field_h_mm, self.window_h_mm) + 10.0


def geometrie(form='B', umschlag=None):
    """Form A/B oder aus der gewählten Umschlagvorlage gemessene Fensterlage.

    DIN lang ist die Standard-DIN-5008-Geometrie. Herstellerfenster können
    abweichen; deshalb liegen diese Maße zentral in UMSCHLAGE.
    """
    basis = 'A' if str(form).upper() == 'A' else 'B'
    if not umschlag or basis == 'A':
        return AnschriftGeometrie(basis)
    from documents.layouts import UMSCHLAGE
    u = UMSCHLAGE.get(str(umschlag)) or {}
    if not u.get('fenster', True):
        return AnschriftGeometrie(basis)
    top = float(u.get('top', 45))
    h = float(u.get('h', 45))
    sender_h = max(8.0, h - 27.3)
    return AnschriftGeometrie(basis, sender_h_mm=sender_h,
                               window_top_mm=top, window_h_mm=h)



def adresszeilen(empfaenger):
    """Only postal address lines, never customer IDs or accounting metadata."""
    obj = empfaenger if isinstance(empfaenger, dict) else {}
    raw = obj.get('adresse_zeilen') or []
    if isinstance(raw, str):
        raw = raw.splitlines() if '\n' in raw else [raw]
    name = str(obj.get('name') or '').strip()
    lines = [name] if name else []
    for chunk in raw:
        for sub in str(chunk).splitlines():
            text = ' '.join(sub.split())
            if text and (not lines or text.casefold() != lines[-1].casefold()):
                lines.append(text)
    if not raw and obj.get('adresse'):
        for sub in str(obj['adresse']).replace(', ', '\n').splitlines():
            text = ' '.join(sub.split())
            if text and (not lines or text.casefold() != lines[-1].casefold()):
                lines.append(text)
    country = str(obj.get('land') or '').strip()
    if country and country.upper() not in ('DE', 'DEUTSCHLAND', 'GERMANY'):
        if not lines or country.casefold() != lines[-1].casefold():
            lines.append(country.upper())
    return lines


def pruefe_adresse(lines):
    if not lines:
        raise ValueError('Für den Brief fehlt die Empfängeranschrift.')
    if len(lines) > 6:
        raise ValueError('Die Empfängeranschrift hat mehr als sechs Zeilen und passt nicht in die DIN-5008-Anschriftzone. Bitte Adresse kürzen oder Brief ohne Fenster verwenden.')
    if any(len(line) > 65 for line in lines):
        raise ValueError('Eine Empfängeradresszeile ist zu lang für das 85-mm-Anschriftfeld. Bitte Zeilenumbruch setzen.')
    return lines


def absenderzeile(company):
    firma = company if isinstance(company, dict) else {}
    parts = [str(firma.get('name') or '').strip()]
    parts.extend(str(p).strip() for p in (firma.get('adresse_zeilen') or []) if str(p).strip())
    return ' · '.join(p for p in parts if p)


def zeichne_anschrift_pdf(canvas, empfaenger, company=None, *, form='B', umschlag=None, debug=False):
    """Render the same physical DIN address window in ReportLab/PDF designer."""
    from reportlab.lib.units import mm
    g = geometrie(form, umschlag=umschlag)
    lines = pruefe_adresse(adresszeilen(empfaenger))
    height = g.page_h_mm * mm
    canvas.saveState()
    if debug:
        canvas.setStrokeColorRGB(.7, .7, .7)
        canvas.rect(g.x_mm*mm, (g.page_h_mm-g.top_mm-g.window_h_mm)*mm,
                    g.field_w_mm*mm, g.window_h_mm*mm, stroke=1, fill=0)
    sender = absenderzeile(company)
    if sender:
        # Subline starts just above the delivery zone, one line only.
        canvas.setFont('Helvetica', 7)
        canvas.drawString(g.text_x_mm*mm, height-(g.address_top_mm-1.5)*mm,
                          sender[:95])
    canvas.setFont('Helvetica', 10)
    # First baseline 3.6 mm below start; 4.2mm line spacing for six lines.
    for i, line in enumerate(lines):
        width = canvas.stringWidth(line, 'Helvetica', 10)
        if width > (g.field_w_mm - 8)*mm:
            raise ValueError(f'Die Anschriftzeile passt nicht in das Brief-Fenster: {line!r}')
        canvas.drawString(g.text_x_mm*mm,
                          height-(g.address_top_mm + 3.6 + i*4.0)*mm, line)
    canvas.restoreState()
