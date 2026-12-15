"""Auslesehilfe für Belegbeträge – Vorschläge, keine Buchung.

PDF-Texte werden zuerst direkt gelesen; nur für Scans/Fotos wird eine
unter macOS Apple Vision und ansonsten lokal Tesseract verwendet. Keine Netzwerkanfragen, keine
automatische Übernahme. Der Nutzer muss den Betrag selbst prüfen.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from pathlib import Path
import re

ERLAUBT = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}
MAX_DATEIGROESSE = 50 * 1024 * 1024
# Deutsche und internationale Schreibweisen; keine Kontonummern/Datumswerte.
_BETRAG = re.compile(r"(?<![\w\d])(?P<wert>(?:\d{1,3}(?:[. ]\d{3})+|\d+)[,.]\d{2})(?!\d)")
_BRUTTO = re.compile(r"(?:gesamt|summe|endbetrag|zu\s+zahlen|total|brutto|betrag\s*eur|kartenzahlung)", re.I)
_UNERWUENSCHT = re.compile(r"(?:mwst|ust|steuer|netto|rückgeld|wechselgeld|rabatt|skonto)", re.I)


def _zahl(text):
    text = str(text).replace(" ", "")
    if "," in text and "." in text:
        text = (text.replace(".", "").replace(",", ".")
                if text.rfind(",") > text.rfind(".") else text.replace(",", ""))
    elif "," in text:
        text = text.replace(".", "").replace(",", ".")
    else:
        # 1.234.567.89 ist keine gültige Dezimalzahl.
        if text.count(".") > 1:
            return None
    try:
        zahl = Decimal(text)
        return zahl if Decimal("0.00") < zahl <= Decimal("1000000.00") else None
    except InvalidOperation:
        return None


def betraege_aus_text(text):
    """Deduplicierte Vorschläge, mit Fundstelle und konservativer Rangfolge."""
    result = {}
    for line in (text or "").splitlines():
        line = line.strip()
        for match in _BETRAG.finditer(line):
            wert = _zahl(match.group("wert"))
            if wert is None:
                continue
            # Auch weiter entferntes 'Gesamt' im Zeilenkopf erfassen.
            near = line[max(0, match.start()-55):min(len(line), match.end()+20)]
            score = (30 if _BRUTTO.search(near) else 0) - (20 if _UNERWUENSCHT.search(near) else 0)
            score += 3 if re.search(r"(?:€|\bEUR\b)", line, re.I) else 0
            schluessel = str(wert.quantize(Decimal("0.01")))
            row = {"betrag": schluessel, "fundstelle": line[:220], "score": score}
            if schluessel not in result or score > result[schluessel]["score"]:
                result[schluessel] = row
    return sorted(result.values(), key=lambda r: (-r["score"], -Decimal(r["betrag"])))[:30]


def belegtext(pfad):
    """OCR lokal mit optionalem Tesseract. Scan-Limit schützt die GUI."""
    p = Path(pfad).resolve(strict=True)
    if p.suffix.lower() not in ERLAUBT or not p.is_file() or p.stat().st_size > MAX_DATEIGROESSE:
        raise ValueError("Nur PDF/Bilder bis 50 MB werden unterstützt")
    if p.suffix.lower() == ".pdf":
        import pymupdf
        with pymupdf.open(p) as doc:
            if doc.page_count > 50:
                raise ValueError("Für OCR sind höchstens 50 PDF-Seiten erlaubt")
            text = "\n".join(page.get_text("text") for page in list(doc)[:10])
            if betraege_aus_text(text):
                return text, "PDF-Text"
            # Eingescannte Belege: höchstens die ersten zwei Seiten OCR.
            bilder = []
            from PIL import Image
            import io
            for page in list(doc)[:2]:
                pix = page.get_pixmap(matrix=pymupdf.Matrix(1.7, 1.7), alpha=False)
                bilder.append(Image.open(io.BytesIO(pix.tobytes("png"))).copy())
    else:
        from PIL import Image, ImageOps
        with Image.open(p) as img:
            if img.width * img.height > 28_000_000:
                raise ValueError("Bild zu groß für die Texterkennung")
            bilder = [ImageOps.exif_transpose(img).convert("RGB")]
    from services import macos_vision_ocr
    if macos_vision_ocr.available():
        return "\n".join(macos_vision_ocr.image_text(bild) for bild in bilder), "Apple Vision OCR"
    try:
        import pytesseract
        text = "\n".join(pytesseract.image_to_string(bild, lang="deu+eng", timeout=18)
                         for bild in bilder)
    except (ImportError, FileNotFoundError) as exc:
        raise RuntimeError("Für Bilder/Scans wird OCR benötigt (macOS: Apple Vision; Windows/Linux: Tesseract)") from exc
    except Exception as exc:
        # Keine stillschweigende Übernahme bei OCR-Fehler.
        raise RuntimeError(f"Lokale Texterkennung fehlgeschlagen: {exc}") from exc
    return text, "Tesseract OCR"



# Explainable, conservative classification. No source is booked automatically.
# The user always confirms the detected category in the verification dialog.
_KOSTEN_SIGNALE = {
    "Fahrt": (
        (r"\b(?:tageskarte|einzelfahrschein|fahrschein|fahrkarte|fahrpreis|ticketinhaber|starthaltestelle|haltestelle|fahrticket)\b", 9),
        (r"\b(?:verkehrs\s*ag|verkehrsbetriebe|verkehrsverbund|öpnv|nahverkehr|vag\s+online\s*shop|vag-freiburg|bahn\s*card|deutsche\s*bahn)\b", 8),
        (r"\b(?:zugticket|bahnticket|busfahrt|zugfahrt|fahrgast|taxi|uber|bolt|mietwagen|flixbus|flugtickets?)\b", 7),
        (r"\b(?:tankstelle|kraftstoff|diesel|benzin|parken|parkhaus|parkgebühr|maut|tram|straßenbahn|bus)\b", 4),
    ),
    "Übernachtung": (
        (r"\b(?:übernachtung|hotelrechnung|zimmerpreis|room\s*charge|check-?in|check-?out)\b", 8),
        (r"\b(?:hotel|pension|hostel|gasthof|unterkunft|booking\.com|airbnb)\b", 3),
    ),
    "Verpflegung": (
        (r"\b(?:verpflegung|verpflegungspauschale|mahlzeit|mittagessen|frühstück|abendessen)\b", 7),
        (r"\b(?:bäckerei|imbiss|lebensmittel|supermarkt|essen|snack|café)\b", 3),
    ),
    "Bewirtung": (
        (r"\b(?:bewirtungsbeleg|bewirtung|geschäftsessen|geschäftspartner|bewirtete\s*personen)\b", 10),
        (r"\b(?:restaurant|gaststätte|gastronomie|trinkgeld)\b", 3),
    ),
    "Sonstige": (
        (r"\b(?:büromaterial|konferenzgebühr|seminargebühr|tagungsgebühr|eintrittsgebühr)\b", 5),
    ),
}


def kostenart_vorschlag(text):
    """Classify travel expenses and return transparent evidence + confidence.

    Text from the first line of a merchant address (e.g. 'Hotel') is not
    sufficient to override stronger ticket/product terms elsewhere.
    """
    haystack = str(text or "")[:20000].casefold()
    punkte = {}
    fundstellen = {}
    for art, signale in _KOSTEN_SIGNALE.items():
        hits = [(weight, match.group(0)) for pattern, weight in signale
                if (match := re.search(pattern, haystack, re.I))]
        punkte[art] = sum(weight for weight, _ in hits)
        fundstellen[art] = [text for _, text in hits]
    highest = max(punkte.values(), default=0)
    if highest < 3:
        return {"kategorie": "", "sicherheit": "unbekannt", "hinweise": [], "punkte": punkte}
    sorted_arts = sorted(punkte, key=lambda art: punkte[art], reverse=True)
    winner = sorted_arts[0]
    delta = highest - punkte[sorted_arts[1]]
    return {"kategorie": winner,
            "sicherheit": "hoch" if highest >= 8 and delta >= 5 else "mittel" if delta >= 3 else "niedrig",
            "hinweise": fundstellen[winner], "punkte": punkte}

def pruefe_beleg(pfad):
    text, quelle = belegtext(pfad)
    return {"quelle": quelle, "text": text[:9000],
            "kandidaten": betraege_aus_text(text),
            "kostenart_vorschlag": kostenart_vorschlag(text)}


def summe_bestaetigter_anhaenge(eintraege, kategorie):
    """Nur bereits vom Nutzer bestätigte Beträge der Kostenart summieren.

    Ungeprüfte OCR-Vorschläge, unvollständige und beschädigte Metadaten
    verändern niemals die Reisekosten. Reine Berechnung, keine Buchung.
    """
    total = Decimal("0.00")
    for eintrag in eintraege or []:
        if eintrag.get("kategorie") != kategorie:
            continue
        value = eintrag.get("ocr_betrag_geprueft")
        if value in (None, ""):
            continue
        try:
            betrag = Decimal(str(value).replace(",", "."))
            if betrag.is_finite() and Decimal("0.00") < betrag <= Decimal("1000000.00"):
                total += betrag
        except (InvalidOperation, TypeError, ValueError):
            continue
    return total.quantize(Decimal("0.01"))
