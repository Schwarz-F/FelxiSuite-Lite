"""Word/DOCX-Export für Belege — ganz ohne externe Abhängigkeiten.

Erzeugt eine minimale, aber gültige OOXML-Datei (.docx, ZIP mit
[Content_Types].xml, _rels/.rels, word/document.xml), die Word,
LibreOffice und Google Docs direkt öffnen und bearbeiten können.

Aufbau folgt dem PDF-Aufbau (documents/templates):
Kopf mit Logo + Firmendaten (Position gemäß Design) → Empfänger + Meta →
Freitext-Absätze → Positionstabelle → Summen → Zahlungsinformation →
Bemerkung/Footer → Unterschrift.
"""
import os
import zipfile
from xml.sax.saxutils import escape

try:
    from PySide6.QtCore import QObject, Signal
except ImportError:          # z. B. reine Parser-Tests ohne Qt
    QObject = object
    Signal = None

from documents.layouts import design_fuer
from services.word_footer import footer_texte

__all__ = ["build_record_docx", "docx_fuer_record"]

# --------------------------------------------------------------- OOXML-Basis
_CT = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>
"""

_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>
"""

# Relationships für word/document.xml: nur die Bild-Rel-Beziehungen
# (rIdLogoN); wird ohne Bilder gar nicht in das Paket geschrieben.
_DOC_RELS_HEAD = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                  '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">')
_DOC_RELS_TAIL = '</Relationships>'

_FONT = "Calibri"
_EMU_CM = 360000          # OOXML-Extension-Units pro cm


# ------------------------------------------------------------- Bilder (Logo)
def _media_datei(p):
    """Sicherer Dateiname + MIME-Type für ein eingebettetes Bild.
    Der ORIGINAL-Dateiname bleibt erhalten (bereinigt) — früher wurde
    JEDES Bild auf 'logo' umgetauft; sobald mehr als ein Bild im
    Dokument war (Logo + Word-Bilder aus dem Roundtrip), erkannte die
    Dedup-Prüfung 'Name schon da' und die Word-Bilder wurden still
    fallengelassen. Kollisionen unterschiedlicher Dateien mit gleichem
    Basename löst hinzufuegen() eindeutig auf."""
    name = os.path.basename(p).replace(" ", "_")
    ext = os.path.splitext(name)[1].lower() or ".png"
    if not name.lower().endswith(ext):
        name += ext
    mime = {".png": "image/png", ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg", ".gif": "image/gif",
            ".bmp": "image/bmp"}.get(ext, "image/png")
    return name, mime


def _bildgroesse(p, max_cm):
    """Pixelgröße eines PNG/JPEG/GIF/BMP aus dem Header lesen und auf
    max_cm Breite skalieren (Höhe proportional). Rückgabe (w, h) in EMU."""
    try:
        with open(p, "rb") as f:
            head = f.read(33)
        w = h = 0
        if head[:8] == b"\x89PNG\r\n\x1a\n":
            w = int.from_bytes(head[16:20], "big")
            h = int.from_bytes(head[20:24], "big")
        elif head[:2] == b"\xff\xd8":                       # JPEG
            with open(p, "rb") as f:
                data = f.read()
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3):
                    h = int.from_bytes(data[i + 5:i + 7], "big")
                    w = int.from_bytes(data[i + 7:i + 9], "big")
                    break
                if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                    i += 2
                    continue
                i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
        elif head[:3] == b"GIF":
            w = int.from_bytes(head[6:8], "little")
            h = int.from_bytes(head[8:10], "little")
        elif head[:2] == b"BM":                              # BMP
            w = int.from_bytes(head[18:22], "little", signed=True)
            h = abs(int.from_bytes(head[22:26], "little", signed=True))
        if w > 0 and h > 0:
            scale = min(max_cm / (w / 96.0 * 2.54), 1.0)
            return (int(w / 96.0 * 2.54 * scale * _EMU_CM),
                    int(h / 96.0 * 2.54 * scale * _EMU_CM))
    except Exception:
        pass
    return (int(max_cm * _EMU_CM), int(max_cm * _EMU_CM))


class _Bilder:
    """Sammelt eingebettete Bilder und erzeugt die nötigen OOXML-Teile
    (media/, document.xml.rels, Content-Types-Overrides, Drawing-XML)."""

    def __init__(self):
        self.dateien = []          # [(disk_pfad, name, mime, w_emu, h_emu)]

    def hinzufuegen(self, pfad, max_cm):
        if not pfad or not os.path.exists(pfad):
            return ""
        name, mime = _media_datei(pfad)
        if any(d[0] == pfad for d in self.dateien):
            return ""                       # dasselbe Bild schon drin
        if any(d[1] == name for d in self.dateien):
            # Gleicher Name, ANDERE Datei: eindeutig machen (sonst
            # würde die zweite Datei still verloren gehen).
            stamm, ext = os.path.splitext(name)
            i = 2
            while any(d[1] == f"{stamm}-{i}{ext}" for d in self.dateien):
                i += 1
            name = f"{stamm}-{i}{ext}"
        w, h = _bildgroesse(pfad, max_cm)
        idx = len(self.dateien) + 1
        rid = f"rIdLogo{idx}"
        self.dateien.append((pfad, name, mime, w, h, rid))
        px_w = max(int(w / _EMU_CM * 96), 1)
        px_h = max(int(h / _EMU_CM * 96), 1)
        return (
            f'<w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0" '
            f'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing">'
            f'<wp:extent cx="{w}" cy="{h}"/><wp:docPr id="{idx}" name="{name}"/>'
            f'<a:graphic xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            f'<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
            f'<pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
            f'<pic:nvPicPr><pic:cNvPr id="{idx}" name="{name}"/><pic:cNvPicPr/></pic:nvPicPr>'
            f'<pic:blipFill><a:blip r:embed="{rid}"/>'
            f'<a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
            f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{w}" cy="{h}"/></a:xfrm>'
            f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'
            f'</pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing>'
        )

    def content_types(self):
        exts = {os.path.splitext(d[1])[1].lstrip(".").lower()
                for d in self.dateien}
        return "".join(
            f'<Default Extension="{e}" ContentType="{ {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "bmp": "image/bmp"}.get(e, "image/png") }"/>'
            for e in sorted(exts))

    def rels_teile(self):
        return "".join(
            f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/{name}"/>'
            for _, name, _, _, _, rid in self.dateien)

    def schreibe(self, zf):
        for pfad, name, _, _, _, _ in self.dateien:
            with open(pfad, "rb") as f:
                zf.writestr(f"word/media/{name}", f.read())


def _p(text, bold=False, size=None, color=None, align=None,
       space_after=120, italic=False, bild_xml=None):
    """Einen <w:p>-Absatz bauen (text darf \\n enthalten); bild_xml
    bettet ein Bild (z. B. Logo) als eigenen Run ein."""
    props = []
    if bold:
        props.append("<w:b/>")
    if italic:
        props.append("<w:i/>")
    if size:
        props.append(f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>')
    if color:
        props.append(f'<w:color w:val="{color}"/>')
    rpr = f'<w:rPr>{"".join(props)}</w:rPr>' if props else ""
    runs = []
    if bild_xml:
        runs.append(f"<w:r>{bild_xml}</w:r>")
    if text:
        lines = []
        for i, line in enumerate(str(text).split("\n")):
            if i:
                lines.append("<w:br/>")
            lines.append(f"<w:t xml:space=\"preserve\">{escape(line)}</w:t>")
        runs.append(f"<w:r>{rpr}{''.join(lines)}</w:r>")
    if not runs:
        return ""
    jc = f'<w:jc w:val="{align}"/>' if align else ""
    ppr = (f'<w:pPr>{jc}<w:spacing w:after="{space_after}"/></w:pPr>'
           if (jc or space_after) else "")
    return f"<w:p>{ppr}{''.join(runs)}</w:p>"


def _table(rows, widths_pct, header=True, border=True):
    """Einfache Tabelle mit Kopfzeile (Schattierung) und wahlweise Gitter.
    Zellwerte vom Typ _Raw werden unverändert eingesetzt (fertige
    Paragraphen wie das Logo), alles andere als Text escaped."""
    total = sum(widths_pct)
    borders = ('<w:tblBorders>'
               '<w:top w:val="single" w:sz="4" w:color="CCCCCC"/>'
               '<w:left w:val="single" w:sz="4" w:color="CCCCCC"/>'
               '<w:bottom w:val="single" w:sz="4" w:color="CCCCCC"/>'
               '<w:right w:val="single" w:sz="4" w:color="CCCCCC"/>'
               '<w:insideH w:val="single" w:sz="4" w:color="CCCCCC"/>'
               '<w:insideV w:val="single" w:sz="4" w:color="CCCCCC"/>'
               '</w:tblBorders>') if border else ""
    xml = ['<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/>',
           borders, '<w:tblLayout w:type="fixed"/></w:tblPr>']
    for r, row in enumerate(rows):
        cells = []
        for c, val in enumerate(row):
            w = int(5000 * widths_pct[c] / total) if c < len(widths_pct) \
                else 500
            shade = ('<w:shd w:val="clear" w:fill="F2F2F2"/>'
                     if header and r == 0 else "")
            bold = "<w:b/>" if header and r == 0 else ""
            if isinstance(val, _Raw):
                inhalt = str(val)
            else:
                # Leere Zelle: w:tc verlangt mind. einen Absatz —
                # Leerzeichen-Absatz (sonst invalides DOCX, Word
                # verweigert das Öffnen/Konvertieren still).
                inhalt = _p(val if str(val).strip() else " ",
                            bold=bold, size=20, space_after=40)
            cells.append(
                f'<w:tc><w:tcPr><w:tcW w:w="{w}" w:type="pct"/>{shade}'
                f'<w:vAlign w:val="center"/></w:tcPr>'
                f'{inhalt}</w:tc>')
        xml.append("<w:tr>" + "".join(cells) + "</w:tr>")
    xml.append("</w:tbl>")
    return "".join(xml)


class _Raw(str):
    """Marker: Zellinhalt ist bereits fertiges OOXML (nicht escapen)."""


def _money(v):
    try:
        return f"{float(v):.2f} EUR"
    except (TypeError, ValueError):
        return "0.00 EUR"


def _body(rec, company, bilder=None):
    """Dokument-Inhalt als Liste von Body-Elementen."""

    b = []
    if bilder is None:
        bilder = _Bilder()
    empf = rec.get("empfaenger") or {}
    meta = rec.get("meta") or {}
    items = rec.get("items") or []
    # Optionen: Record-Override mit Typ-Fallback (wie pdf_service)
    from core.positionen_bearbeitung import ist_textposition
    from core.doktypen import doktyp
    cfg = doktyp(rec.get("typ", "Rechnung"))
    preise = bool(rec.get("pdf_preise", cfg.get("preise_anzeigen", True)))
    freitext = [it for it in items
                if it.get("text") == "Freitext"
                and str(it.get("beschreibung", "")).strip()]
    pos = [it for it in items if it.get("text") != "Freitext"]

    # ---------------- Kopf: Logo + Firmendaten (wie im PDF) ----------
    # Zeilenfolge wie documents/templates: Name(fett), Adresszeilen, Kontakt,
    # USt-IdNr. — Logo in Design-Größe, Position links/rechts.
    firma = [f"{company.get('name', '')}"]
    firma += company.get("adresse_zeilen", []) or []
    if company.get("kontakt"):
        firma.append(company["kontakt"])
    if company.get("ustid"):
        firma.append(company["ustid"])
    firma_txt = "\n".join(z for z in firma if z).strip()
    d = design_fuer(rec.get("vorlage_scope") or cfg.get("word_layout")
                    or "standard")
    logo_w_cm = float(d.get("logo_mm", 40)) / 10.0
    logo_xml = bilder.hinzufuegen(company.get("logo_path"),
                                  max_cm=logo_w_cm) if bilder else ""
    logo_zelle = _p("", bild_xml=logo_xml) if logo_xml else ""
    kopf = _table([[_Raw(logo_zelle) if logo_zelle else " ",
                    firma_txt or " "]], [45, 55],
                  header=False, border=False) \
        if d.get("logo_pos", "links") != "rechts" \
        else _table([[firma_txt or " ",
                      _Raw(logo_zelle) if logo_zelle else " "]], [55, 45],
                    header=False, border=False)
    b.append(kopf)
    b.append(_p(" ", space_after=200))

    # ---------------- Titel + Meta + Empfänger (wie im PDF) ----------
    # Empfängerblock links, Meta-Block rechts (zweispaltige Tabelle ohne
    # Rahmen), dann Freitext.
    typ = rec.get("typ", "Dokument")
    emp = []
    if empf.get("name"):
        emp.append(empf["name"])
    emp += empf.get("adresse_zeilen", []) or []
    if empf.get("email"):
        emp.append(empf["email"])
    m = []
    if meta.get("nummer"):
        m.append(f"{meta.get('nummer_label', 'Nummer')}: {meta['nummer']}")
    if meta.get("datum"):
        m.append("Datum: " + meta["datum"])
    from integrations.reportlab_designer.vendor.issuer import dokument_issuer
    m.append("Issuer: " + dokument_issuer(rec, meta))
    if meta.get("leistungsinfo"):
        m.append(meta["leistungsinfo"])
    if meta.get("faellig"):
        m.append("Fällig am: " + meta["faellig"])
    if meta.get("bestellnr"):
        m.append(f"{meta.get('bestellnr_label', 'Bestellung')}: "
                 f"{meta['bestellnr']}")
    if empf.get("kundennr"):
        m.append(f"Kundennr: {empf['kundennr']}")
    b.append(_p(meta.get("titel_kurz") or meta.get("titel") or typ, bold=True, size=36))
    info = _table([["\n".join(emp) or " ", "\n".join(m) or " "]],
                  [58, 42], header=False, border=False)
    b.append(info)
    b.append(_p(" ", space_after=140))
    for zeile in meta.get("zahlung_zeilen", []) or []:
        b.append(_p(zeile, size=20))

    # ---------------- Freitext-Absätze (wie im PDF) ----------------
    for it in freitext:
        b.append(_p(it["beschreibung"], space_after=160))

    # ---------------- Bilder aus Word (vom Nutzer eingefügt) --------
    # Werden im Body nach dem Freitext wieder eingesetzt, damit vom
    # Nutzer hinzugefügte Grafiken/Fotos den Roundtrip überleben.
    for _bp, _bn in rec.get("_bild_dateien") or []:
        _bxml = bilder.hinzufuegen(_bp, max_cm=12)
        if _bxml:
            b.append(_p("", bild_xml=_bxml, space_after=160))

    # ---------------- Positionstabelle + Summen ----------------
    if pos:
        if preise:
            rows = [["Pos", "Artikel / Beschreibung", "Menge",
                     "Einzelpreis", "MwSt", "Betrag"]]
            for i, it in enumerate(pos, 1):
                menge = float(it.get("menge", 1) or 0)
                preis = float(it.get("preis", 0) or 0)
                rein_text = ist_textposition(it)
                rows.append([
                    "" if rein_text else str(i),
                    "\n".join(x for x in (it.get("name", ""),
                                          it.get("beschreibung", "")) if x),
                    "" if rein_text else f"{menge:g}",
                    "" if rein_text else _money(preis),
                    "" if rein_text else f"{float(it.get('mwst', 0) or 0):.0f}%",
                    "" if rein_text else _money(menge * preis)])
            from core.berechnung import compute_tax_breakdown
            steuer = compute_tax_breakdown(pos)
            netto = sum(gruppe["netto"] for gruppe in steuer)
            mwst_s = sum(gruppe["mwst"] for gruppe in steuer)
            brutto = sum(gruppe["brutto"] for gruppe in steuer)
            b.append(_table(rows, [5, 40, 9, 16, 10, 20]))
            b.append(_p(" ", space_after=60))
            b.append(_p(f"Netto: {_money(netto)}", size=20, align="right",
                        space_after=20))
            b.append(_p(f"MwSt: {_money(mwst_s)}", size=20, align="right",
                        space_after=20))
            b.append(_p(f"Gesamt: {_money(brutto)}", bold=True, size=22,
                        align="right"))
        else:
            rows = [["Pos", "Artikel / Beschreibung", "Menge"]]
            for i, it in enumerate(pos, 1):
                rows.append([
                    str(i),
                    "\n".join(x for x in (it.get("name", ""),
                                          it.get("beschreibung", "")) if x),
                    "" if ist_textposition(it)
                    else f"{float(it.get('menge', 1) or 0):g}"])
            b.append(_table(rows, [8, 72, 20]))

    # ---------------- Bemerkung / Footer ----------------
    # Zwei unsichtbare Marken: SWFooterStart trennt Freitext von der
    # Bemerkung, SWFooterGlobalStart trennt Bemerkung vom GLOBALEN
    # Footer (Einstellungen). Der Import-Parser kann so Bemerkung und
    # globalen Footer sauber getrennt zurücklesen — ohne Verdopplung
    # beim nächsten Speichern.
    b.append('<w:p><w:pPr><w:spacing w:after="0"/></w:pPr>'
             '<w:bookmarkStart w:id="9001" w:name="SWFooterStart"/>'
             '<w:bookmarkEnd w:id="9001"/></w:p>')
    bem, global_txt = footer_texte(rec)
    if bem:
        b.append(_p(bem, size=20))
    b.append('<w:p><w:pPr><w:spacing w:after="0"/></w:pPr>'
             '<w:bookmarkStart w:id="9002" w:name="SWFooterGlobalStart"/>'
             '<w:bookmarkEnd w:id="9002"/></w:p>')
    if global_txt:
        b.append(_p(global_txt, size=20))

    # ---------------- Unterschrift (Option) ----------------
    if rec.get("pdf_unterschrift", cfg.get("unterschrift", False)):
        b.append(_p(" ", space_after=240))
        b.append(_table([["_____________________", "_____________________"],
                         ["Ort, Datum", "Unterschrift Empfänger"]],
                        [50, 50], header=False))
    return b


def build_record_docx(rec, company, path, body_bauer=None):
    """Beleg als .docx schreiben (rec = bereits aufgebauter Dict wie in
    docx_fuer_record; company = Firmen-Dict mit name/adresse_zeilen
    inkl. logo_path). body_bauer: alternativer Body-Builder (rec,
    company, bilder) -> Liste von Body-Elementen — für die nativen
    Vorlagen-Builder in documents.native (Standard:
    dieser Standard-Body)."""
    bilder = _Bilder()
    bauer = body_bauer or _body
    body = "".join(bauer(rec, company, bilder))
    ns = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
          'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')
    section = rec.get('_sect') or (
        '<w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1418" w:right="1418" w:bottom="1418" w:left="1418" '
        'w:header="708" w:footer="708" w:gutter="0"/>'
        '<w:cols w:space="708"/>')
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document {ns}>'
        '<w:body>' + body + '<w:sectPr>' + section + '</w:sectPr>'
        '</w:body></w:document>'
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        ct = _CT
        if bilder.dateien:
            ct = ct.replace("</Types>",
                            bilder.content_types() + "</Types>")
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", _RELS)
        if bilder.dateien:
            z.writestr("word/_rels/document.xml.rels",
                       _DOC_RELS_HEAD + bilder.rels_teile()
                       + _DOC_RELS_TAIL)
            bilder.schreibe(z)
        z.writestr("word/document.xml", doc)


def _meta_zeichnung(app, rec):
    """Titel/Nummern-Label/Vorlage-Weiche exakt wie pdf_service.build_record_pdf:
    Auftragsarten (Auftrag/Abonnement), eigene Word-Layoutn und die
    System-Builder haben eigene Labels ('Auftrags-Nr.', 'Lieferschein-Nr.'
    usw.). Rückgabe (titel, nummer_label, vorlage_effektiv)."""
    from documents.settings import NUMMER_LABEL
    from core.doktypen import doktyp

    typ = rec.get("typ", "Beleg")
    cfg = doktyp(typ)
    vorlage = cfg.get("word_layout", "standard")
    titel = cfg.get("pdf_titel") or typ
    if vorlage == "lieferschein":
        return (cfg.get("pdf_titel") or "Lieferschein", "Lieferschein-Nr.",
                vorlage)
    if vorlage == "gutschein":
        return ("GUTSCHEIN", "Gutschein-Nr.", vorlage)
    if vorlage == "quittung":
        return (cfg.get("pdf_titel") or "Quittung", "Quittungs-Nr.",
                vorlage)
    if vorlage == "brief":
        return (titel, "Nummer", vorlage)
    if vorlage == "angebot":
        return (cfg.get("pdf_titel") or "Angebot", "Angebots-Nr.",
                vorlage)
    if typ == "Abbruch":
        return ("Bestellung abgebrochen", "Nummer", vorlage)
    if vorlage == "uebersicht":
        art = rec.get("auftragsart") or "Bestellung"
        from core.auftragstypen import auftragsart_cfg
        art_vorlage = auftragsart_cfg(art).get("word_layout", "uebersicht")
        if art_vorlage == "auftrag":
            return (auftragsart_cfg(art).get("pdf_titel") or "Auftrag",
                    "Auftrags-Nr.", art_vorlage)
        if art_vorlage == "abonnement":
            return (auftragsart_cfg(art).get("pdf_titel") or "Abonnement",
                    "Abonnement-Nr.", art_vorlage)
        if art_vorlage == "brief" \
                or art_vorlage not in ("uebersicht", "auftrag",
                                       "abonnement"):
            return (auftragsart_cfg(art).get("pdf_titel") or art,
                    "Nummer", "brief")
        return ("Bestellungsübersicht", "Bestell-Nr.", "uebersicht")
    # Standard-A4 (build_a4_pdf): NUMMER_LABEL über den (ggf. abgeleiteten)
    # Subtyp – Kassenbon→Beleg-Nr., Storno→Storno-Nr. usw.
    subtype = ("Rechnung" if typ == "Kassenbon"
               else typ if typ in NUMMER_LABEL else "Rechnung")
    return (titel, NUMMER_LABEL.get(typ, "Rechnungs-Nr."), subtype
            if subtype in NUMMER_LABEL else "standard")


def _word_bilder_dateien(rec, tmp_dir):
    """Im Record mitgeführte Word-Bilder (base64) als Dateien ablegen;
    Rückgabe: [(pfad, name)]. Wird beim Export in den Body eingefügt,
    damit vom Nutzer eingefügte Bilder im Dokument erhalten bleiben."""
    import base64
    out = []
    for b in (rec.get("bilder") or []):
        try:
            daten = base64.b64decode(b.get("daten_b64", ""))
            if not daten:
                continue
            name = os.path.basename(b.get("name") or "bild.png")
            if not name.lower().startswith("logo"):
                pfad = os.path.join(tmp_dir, f"rec_{len(out)}_{name}")
                with open(pfad, "wb") as f:
                    f.write(daten)
                out.append((pfad, name))
        except Exception:
            continue
    return out


def docx_fuer_record(app, rec, path, firma_override=None):
    """Beleg aus der Beleg-Liste (Storage-Format) als .docx exportieren —
    über den zentralen Dispatcher documents.dispatcher.docx_fuer.
    Word-Export und PDF-Erstellung (pdf_service) nutzen DENSELBEN Weg:
    gleiche Meta-Daten (Nummern-Label je Vorlage, Zahlung nur wenn der
    Typ Zahlung zeigt), gleiche Vorlagen-Auswahl (eigene Word-Vorlage,
    DIN-Brief, nativer Builder) — Word-Dokument und PDF sind damit
    garantiert deckungsgleich.
    firma_override: explizite Firmen-Daten (z. B. Snapshot eines alten
    Lieferscheins) statt der aktuellen App-Firmendaten."""
    from documents.dispatcher import docx_fuer
    return docx_fuer(app, rec, path, firma_override=firma_override)


def cfg_titel_ohne_override(typ):
    """Dokumenttyp-Titel aus der Typ-Konfiguration (pdf_titel) — ohne
    pro-Dokument Override. Für die Titel-Adoptions-Marke im Import."""
    try:
        from core.doktypen import doktyp
        return doktyp(typ).get("pdf_titel") or typ
    except Exception:
        return typ


def word_oeffnen(app, rec, bei_aenderung=None):
    """Beleg als .docx exportieren (Temp) und in Word/Standard-App öffnen.

    Die Datei wird überwacht (Datei-Watcher + Zeitpoller): Speichert der
    Nutzer in Word, werden die Änderungen zurückgelesen. Ohne Callback
    in den gespeicherten Beleg (Positionen, Freitext, Empfänger, Footer,
    Datum/Fälligkeit) + Speichern; MIT Callback (z. B. offener Dokument-
    Editor, dessen Pseudo-Record noch keine id hat) bekommt der Callback
    die geparsten Inhalte und aktualisiert die Felder. Rückgabe: Pfad."""
    from services.tmp_datei import beleg_temp_datei
    typ = rec.get("typ", "Beleg")
    nummer = rec.get("rechnungsnummer", "")
    path = beleg_temp_datei(typ, nummer, ".docx")
    docx_fuer_record(app, rec, path)
    # Erwartete Meta-Daten für die Plausibilitätsprüfung nach dem
    # Word-Speichern (Nummer/Label/Titel müssen erhalten bleiben) —
    # aus derselben Quelle wie der Export selbst (Dispatcher).
    from documents.dispatcher import meta_fuer
    meta, _v = meta_fuer(app, rec)
    # Basis-Titel OHNE etwaigen Override: Der Import braucht ihn als
    # Marke, um eine Rücksetzung des Titels in Word (Override abbauen)
    # von einer unveränderten Datei (Override bleibt) unterscheiden zu
    # können — 'titel' enthält bei aktivem Override bereits den
    # Override-Titel.
    basis = rec.get("pdf_titel_override") \
        or cfg_titel_ohne_override(typ)
    # Geparster globaler Footer wird mit diesen Texten verglichen:
    # 'global_footer_erwartet' = der GEDRUCKTE Text (Override, falls
    # aktiv, sonst Einstellungen) und 'global_footer_basis' = der
    # Einstellungs-Text ohne Override — erst die Differenz beider
    # lässt 'neue Änderung' von 'Override bleibt aktiv' unterscheiden
    # (wie beim Titel).
    g_einst = str(app.get_footer_text() or "").strip() \
        if hasattr(app, "get_footer_text") else ""
    g_druck = str(rec.get("global_footer_override", "") or "").strip() \
        or g_einst
    erwartet = {"typ": typ, "titel": meta.get("titel", ""),
                "titel_override_basis": basis,
                "global_footer_erwartet": g_druck,
                "global_footer_basis": g_einst,
                "nummer": nummer,
                "nummer_label": meta.get("nummer_label", ""),
                "empfaenger_name": (rec.get("empfaenger") or {})
                .get("name", "")}
    _ueberwache(app, rec, path, bei_aenderung, erwartet)
    app._open_file(path)
    return path


# --------------------------------------------------- Roundtrip-Überwachung
_ueberwachungen = []   # [(watcher|None, pfad, rec_id, callback, timer, stempel)]

_MAX_TICKS = 7200      # ~3 h Polling, dann stoppen (Verbindung beendet)

_DATEINAME_VORLAGE = "word_geprueft_{typ}_{nr}.pdf"   # Konvertier-Ziel


# ---------------------------------------------------- Hintergrund-Konvertierung
if Signal is not None:
    class _KonvertArbeit(QObject):
        """Worker: konvertiert die geprüfte DOCX in einem QThread nach PDF
        (Word-COM/PowerShell/LibreOffice — alles potenzell langsam)."""

        fertig = Signal(str)

        def __init__(self, docx_pfad, ziel_pdf):
            super().__init__()
            self.docx_pfad = docx_pfad
            self.ziel_pdf = ziel_pdf

        def run(self):
            try:
                from services.docx2pdf import konvertiere
                pdf = konvertiere(self.docx_pfad, self.ziel_pdf) or ""
            except Exception:
                pdf = ""
            self.fertig.emit(pdf)
else:
    _KonvertArbeit = None


_konvert_laeufe = []   # Referenzen halten (GC/QThread-Zerstörung)


def _konvertiere_hintergrund(app, docx_pfad, ziel_pdf):
    """Konvertierung starten; das Ergebnis wird im GUI-Thread verarbeitet
    (Statusbar + app.letztes_word_pdf). Läuft bereits eine Konvertierung
    für die Datei, wird sie übersprungen (Word speichert teils mehrfach)."""
    try:
        from PySide6.QtCore import QThread, Signal
    except ImportError:
        # Kein Qt verfügbar (Tests): synchron, aber ohne GUI-Blockade-Risiko
        try:
            from services.docx2pdf import konvertiere
            pdf = konvertiere(docx_pfad, ziel_pdf)
            if pdf and hasattr(app, "letztes_word_pdf"):
                app.letztes_word_pdf = pdf
        except Exception:
            pass
        return
    for lauf in _konvert_laeufe:
        if lauf["docx"] == docx_pfad and lauf["thread"].isRunning():
            return
    thread = QThread()
    worker = _KonvertArbeit(docx_pfad, ziel_pdf)
    worker.moveToThread(thread)
    thread.started.connect(worker.run)

    def _fertig(pdf_pfad):
        if pdf_pfad and hasattr(app, "letztes_word_pdf"):
            app.letztes_word_pdf = pdf_pfad
        sb = app.statusBar() if hasattr(app, "statusBar") else None
        if sb is not None:
            sb.showMessage(
                "Word-Änderungen übernommen und als geprüftes PDF "
                "gesichert." if pdf_pfad else
                "Word-Änderungen übernommen (keine PDF-Konvertierung "
                "verfügbar — Word/LibreOffice nicht gefunden).", 8000)
        thread.quit()

    worker.fertig.connect(_fertig)
    thread.finished.connect(lambda t=thread, d=docx_pfad:
                            _konvert_laeufe.remove(next(
                                (l for l in _konvert_laeufe if l["thread"] is t),
                                {"thread": t, "docx": d})))
    _konvert_laeufe.append({"thread": thread, "docx": docx_pfad})
    try:
        thread.start(QThread.Priority.LowPriority)
    except TypeError:
        thread.start()


def _datei_stempel(pfad):
    """(mtime, size) oder None, wenn die Datei gerade nicht lesbar ist."""
    try:
        return (os.path.getmtime(pfad), os.path.getsize(pfad))
    except OSError:
        return None


def _ueberwache(app, rec, pfad, bei_aenderung=None, erwartet=None):
    """Datei doppelt überwachen: QFileSystemWatcher (schnell) + Zeit-
    poller (robust, weil Word die Datei beim Speichern teils ersetzt und
    der Watcher die Anmeldung verliert)."""
    from PySide6.QtCore import QTimer
    stempel = {"wert": _datei_stempel(pfad), "ticks": 0}
    timer = QTimer()

    def _tick():
        neu = _datei_stempel(pfad)
        if neu is None:
            return                      # Datei wird gerade ersetzt
        stempel["ticks"] += 1
        if stempel["ticks"] > _MAX_TICKS:
            timer.stop()
            return
        if neu != stempel["wert"]:
            stempel["wert"] = neu
            _geaendert(app, rec, pfad, None, bei_aenderung, erwartet)

    timer.timeout.connect(_tick)
    timer.start(1500)
    watcher = None
    try:
        from PySide6.QtCore import QFileSystemWatcher
        watcher = QFileSystemWatcher()
        watcher.addPath(pfad)
        watcher.fileChanged.connect(
            lambda p, a=app, r=rec, e=erwartet:
            _geaendert(a, r, p, watcher, bei_aenderung, e))
    except ImportError:
        pass
    _ueberwachungen.append((watcher, pfad, rec.get("id"), bei_aenderung,
                            timer, stempel))


def _geaendert(app, rec, pfad, watcher, bei_aenderung=None, erwartet=None):
    """Word hat gespeichert: Datei lesen, prüfen und übernehmen —
    entweder per Callback (Editor) oder direkt in den gespeicherten
    Beleg (Beleg-Liste + Ansicht auffrischen). Danach wird die geprüfte
    DOCX nach PDF konvertiert und als geprüfter Ausdruck abgelegt."""
    import time
    # Word schreibt oft mehrfach kurz hintereinander — kurz warten und
    # die Datei komplett ankommen lassen.
    time.sleep(0.4)
    try:
        from services.word_import import docx_inhalt
        # Logo-Pfad mitgeben: Der Import filtert das vom Export
        # eingebettete Firmen-Logo am INHALT (Word benennt Medien beim
        # Speichern in 'image1.png' um — ein Namensfilter greift nicht).
        try:
            logo_pfad = (app.get_company_data() or {}).get("logo_path")
        except Exception:
            logo_pfad = None
        # Girocode-Bytes: Der vom Export erzeugte QR würde sonst je
        # Zyklus als Nutzer-Bild wieder eingebettet (Dubletten).
        qr_bytes = b""
        try:
            from core.girocode import girocode_for_record
            qr_pfad, _konto = girocode_for_record(rec)
            if qr_pfad and os.path.exists(qr_pfad):
                with open(qr_pfad, "rb") as fh:
                    qr_bytes = fh.read()
                try:
                    os.remove(qr_pfad)
                except OSError:
                    pass
        except Exception:
            qr_bytes = b""
        inhalt = docx_inhalt(pfad, logo_pfad=logo_pfad, qr_bytes=qr_bytes)
    except Exception:
        # Datei evtl. gerade gesperrt/neu angelegt: Watcher auffrischen
        try:
            if watcher is not None and pfad not in watcher.files():
                watcher.addPath(pfad)
        except Exception:
            pass
        return
    # Erwarteten Titel mitgeben: Ohne ihn kann uebernehme_in_record
    # einen in Word geänderten Dokumenttitel nicht als Override
    # übernehmen (der Vergleich braucht die Basis 'titel_erwartet') —
    # der Titel würde dann still im alten Stand bleiben und das
    # Rück-PDF würde nicht mehr exakt dem Word-Dokument entsprechen.
    if erwartet:
        inhalt["titel_erwartet"] = (erwartet.get("titel") or "").strip()
        if erwartet.get("titel_override_basis"):
            inhalt["titel_override_basis"] = \
                (erwartet.get("titel_override_basis") or "").strip()
        if erwartet.get("global_footer_erwartet"):
            inhalt["global_footer_erwartet"] = \
                (erwartet.get("global_footer_erwartet") or "").strip()
        if erwartet.get("global_footer_basis") is not None:
            inhalt["global_footer_basis"] = \
                (erwartet.get("global_footer_basis") or "").strip()
    # ---------------- Plausibilitätsprüfung (Meta-Integrität) --------
    fehler = []
    if erwartet:
        from services.word_import import pruefe_inhalt
        fehler = pruefe_inhalt(erwartet, inhalt)
    if bei_aenderung is not None:
        try:
            bei_aenderung(inhalt, fehler)
        except TypeError:
            bei_aenderung(inhalt)
        except Exception:
            pass
    elif rec.get("id"):
        try:
            from services.word_import import uebernehme_in_record, \
                word_version_speichern
            aktuell = next((r for r in app.belege_records
                            if r.get("id") == rec.get("id")), None)
            if aktuell is not None:
                geaendert = uebernehme_in_record(aktuell, inhalt)
                # Layout-Version sichern: Die Word-Datei wird (mit
                # wiederhergestellten Platzhaltern) als Vorlage des
                # Belegs abgelegt — künftige PDFs/Vorschauen nutzen
                # SIE statt des System-Skeletts, damit Layout-Änderungen
                # aus Word dauerhaft wirksam sind.
                version = word_version_speichern(pfad, aktuell)
                if version:
                    aktuell["word_layout_pfad"] = version
                    geaendert = True
                if geaendert:
                    from core.storage import save_belege
                    save_belege(app.belege_records)
                    if hasattr(app, "refresh_belege_view"):
                        app.refresh_belege_view()
        except Exception:
            pass
    # ---------------- PDF-Rückwandlung der geprüften Datei -----------
    # IM HINTERGRUND-THREAD: Die Word-COM-Konvertierung kann mehrere
    # Sekunden dauern — im GUI-Thread würde die App einfrieren (nichts
    # klickbar, Word-Fenster blockiert). Ergebnis kommt per Signal
    # zurück in den GUI-Thread.
    if fehler:
        sb = app.statusBar() if hasattr(app, "statusBar") else None
        if sb is not None:
            sb.showMessage("Word-Import: " + " ".join(fehler), 12000)
    else:
        safe = f"{erwartet.get('typ', 'Beleg')}" \
            f"_{erwartet.get('nummer', '')}" \
            .replace("/", "-").replace(" ", "_") or "Beleg"
        ziel_dir = getattr(app, "word_geprueft_dir", None)
        ziel = os.path.join(
            ziel_dir or os.path.dirname(pfad),
            _DATEINAME_VORLAGE.format(typ=safe, nr=int(time.time())))
        sb = app.statusBar() if hasattr(app, "statusBar") else None
        if sb is not None:
            sb.showMessage("Word-Änderungen übernommen – PDF wird im "
                           "Hintergrund erstellt …", 8000)
        # Defekte Word-Verbindung: MIT NACHFRAGE reparieren, sonst
        # schlägt die Hintergrund-Konvertierung still fehl.
        try:
            from services.docx2pdf import stellt_word_verbindung_her
            stellt_word_verbindung_her(app, "Word-Rückwandlung")
        except Exception:
            pass
        _konvertiere_hintergrund(app, pfad, ziel)
    # Fehlerfall: Nutzer informieren (Dialog mit Korrektur-Angebot)
    if fehler and hasattr(app, "_word_fehler_melden"):
        try:
            app._word_fehler_melden(rec, pfad, fehler)
        except Exception:
            pass
    try:
        if (watcher is not None and os.path.exists(pfad)
                and pfad not in watcher.files()):
            watcher.addPath(pfad)
    except Exception:
        pass
