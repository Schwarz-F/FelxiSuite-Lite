"""Lokale Dokumenterkennung für den prüfbaren Import von PDF und DOCX."""
from pathlib import Path
import re
import math

from services.beleg_ocr import belegtext, betraege_aus_text, _zahl, MAX_DATEIGROESSE


def zahl(text, default=0.0):
    text = re.sub(r"[^0-9,.-]", "", str(text or ""))
    if not text:
        return default
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    try:
        wert = float(text)
        return wert if math.isfinite(wert) else default
    except ValueError:
        return default


def _tabellenpositionen(tabellen):
    ergebnis = []
    for zeilen in tabellen:
        kopf = None
        for zellen in zeilen:
            if not kopf:
                mapping = {}
                for i, zelle in enumerate(zellen):
                    name = str(zelle or "").casefold()
                    for key, muster in (("name", r"bezeichnung|beschreibung|artikel|leistung"),
                                        ("menge", r"menge|anzahl|quantity"),
                                        ("preis", r"einzelpreis|stückpreis|unit.price|e\.?.?preis"),
                                        ("gesamt", r"gesamt|betrag|total"),
                                        ("mwst", r"mwst|ust|vat|steuer")):
                        if re.search(muster, name):
                            mapping.setdefault(key, i)
                if "name" in mapping and ("preis" in mapping or "gesamt" in mapping):
                    kopf = mapping
                continue
            def wert(key):
                idx = kopf.get(key)
                return str(zellen[idx] or "") if idx is not None and idx < len(zellen) else ""
            name = wert("name").strip()
            if not name or re.search(r"^(summe|gesamt|netto|brutto|mwst|ust)\b", name, re.I):
                continue
            menge = zahl(wert("menge"), 1)
            if menge <= 0:
                continue
            preis = zahl(wert("preis")) if "preis" in kopf else zahl(wert("gesamt")) / menge
            ergebnis.append({"name": name, "menge": menge, "preis": preis, "mwst": zahl(wert("mwst"))})
    return ergebnis


def positionen_aus_text(text):
    ergebnis = []
    geld = re.compile(r"(?<!\w)-?(?:\d{1,3}(?:\.\d{3})+|\d+)[,.]\d{2}(?!\d)")
    for zeile in text.splitlines():
        if re.search(r"\b(gesamt(?:betrag|summe)?|endbetrag|summe|total|netto|brutto|mwst|umsatzsteuer|iban|bic|rabatt|skonto|zu zahlen)\b", zeile, re.I):
            continue
        funde = list(geld.finditer(zeile))
        if not funde:
            continue
        einzel_fund = funde[-2] if len(funde) >= 2 else funde[0]
        prefix = zeile[:einzel_fund.start()].strip()
        prefix = re.sub(r"^\d+[.)]?\s+", "", prefix)
        menge_fund = re.search(r"\s+(\d+(?:[,.]\d+)?)\s*(?:Stk\.?|Stück|Std\.?|h|x)?\s*$", prefix, re.I)
        menge = zahl(menge_fund.group(1), 1) if menge_fund else 1
        name = prefix[:menge_fund.start()].strip() if menge_fund else prefix
        if not name or not re.search(r"[A-Za-zÄÖÜäöü]", name) or menge <= 0:
            continue
        einzel = zahl(einzel_fund.group())
        if len(funde) >= 2:
            gesamt = zahl(funde[-1].group())
            if abs(einzel * menge - gesamt) > 0.05:
                continue
        steuer = re.search(r"\b(0|7|19)\s*%", zeile)
        ergebnis.append({"name": name, "menge": menge, "preis": einzel,
                         "mwst": float(steuer.group(1)) if steuer else 0.0})
    return ergebnis


def erkennen(pfad, typen=None):
    p = Path(pfad).resolve(strict=True)
    if not p.is_file() or p.stat().st_size > MAX_DATEIGROESSE:
        raise ValueError("Dokumente bis 50 MB auswählen.")
    from services.e_rechnung import aus_datei
    if strukturiert := aus_datei(p):
        return {**strukturiert, "pfad": str(p)}
    tabellen = []
    if p.suffix.lower() == ".docx":
        from zipfile import ZipFile
        with ZipFile(p) as archiv:
            if sum(z.file_size for z in archiv.infolist()) > 150 * 1024 * 1024:
                raise ValueError("Entpacktes Word-Dokument ist zu groß.")
        from docx import Document
        doc = Document(str(p))
        tabellen = [[[c.text for c in row.cells] for row in t.rows] for t in doc.tables]
        text = "\n".join([p.text for p in doc.paragraphs] + ["\t".join(r) for t in tabellen for r in t])
        quelle = "Word-Text und Tabellen"
    else:
        text, quelle = belegtext(str(p))
        if p.suffix.lower() == ".pdf" and quelle == "PDF-Text":
            import pymupdf
            with pymupdf.open(p) as pdf:
                for seite in list(pdf)[:10]:
                    try:
                        tabellen.extend(t.extract() for t in seite.find_tables().tables)
                    except (AttributeError, ValueError):
                        pass
    if not text.strip():
        raise ValueError("Kein lesbarer Text erkannt. Bei Scans bitte Tesseract OCR prüfen.")
    if typen is None:
        from core.doktypen import load_doktypen
        typen = load_doktypen()
    kandidaten = [typ for typ in typen if re.search(r"\b" + re.escape(typ) + r"\b", text, re.I)]
    typ = max(kandidaten, key=len) if kandidaten else "Rechnung"
    positionen = _tabellenpositionen(tabellen) or positionen_aus_text(text)
    betraege = betraege_aus_text(text)
    summe = float(betraege[0]["betrag"]) if betraege else None
    hinweise = ["Erkannte Daten prüfen. Die Buchungsrichtung muss bestätigt werden."]
    if not positionen:
        hinweise.append("Keine einzelnen Positionen sicher erkannt; bitte im Editor ergänzen.")
        if summe is not None:
            positionen = [{"name": "Importierter Gesamtbetrag (Positionen prüfen)", "menge": 1, "preis": summe, "mwst": 0.0}]
    if positionen and summe is not None and abs(sum(r["menge"] * r["preis"] for r in positionen) - summe) > 0.05:
        hinweise.append("Positionssumme weicht vom erkannten Gesamtbetrag ab. Netto-/Bruttopreise und Steuer prüfen.")
    nummer = re.search(r"(?:rechnungs?(?:nummer|[ -]?nr\.?)|beleg(?:nummer|[ -]?nr\.?))\s*[:#]?\s*([\w/-]+)", text, re.I)
    datum = re.search(r"\b([0-3]\d\.[01]\d\.20\d{2})\b", text)
    faellig = re.search(r"(?:fällig(?:keit)?|zahlbar\s+bis|zahlen\s+bis)\s*[:]?\s*([0-3]\d\.[01]\d\.20\d{2})", text, re.I)
    return {"text": text, "quelle": quelle, "pfad": str(p), "typ": typ,
            "positionen": positionen, "gesamtbetrag": summe, "hinweise": hinweise,
            "quellnummer": nummer.group(1) if nummer else "", "datum": datum.group(1) if datum else "",
            "faellig": faellig.group(1) if faellig else ""}
