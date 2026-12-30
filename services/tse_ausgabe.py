"""Historische TSE-TESTdaten lesend auswerten, nicht neu auf Dokumente drucken.

Dieses Modul ändert weder die TSE-Simulation noch die signierten Daten.
Nur vorhandene Felder werden ausgegeben; vom Testbackend nicht gelieferte
Felder der gewünschten Belegansicht werden sichtbar mit "–" markiert.
Keine Zertifizierung: Der Testhinweis muss sichtbar bleiben.
"""
from __future__ import annotations



# Namen aus den bereits gespeicherten Signaturantworten bzw. optionalen
# TSE-Belegmetadaten. Es werden niemals Werte aus Rechnungsnummern,
# Signaturzaehlern oder Steuernummern als Ersatz fuer FN/SQ abgeleitet.
_TSE_FELDNAMEN = (
    ("FN", ("fn", "FN", "fiskalnummer", "fiscal_number", "fiscalNumber")),
    ("StartD", ("start_zeit", "StartD", "start_d", "startTime",
                "start_time", "transactionStartTime")),
    ("FinishD", ("ende_zeit", "FinishD", "finish_d", "finishTime",
                 "finish_time", "transactionEndTime")),
    ("Serial", ("tse_seriennummer", "Serial", "serial", "serialNumber",
                "tseSerialNumber", "serial_number")),
    ("SignCnt", ("signatur_zaehler", "SignCnt", "signatureCounter",
                 "signature_counter", "signatureCount")),
    ("Sign", ("signatur", "Sign", "signature", "signatureValue",
              "signature_value")),
    ("Code", ("code", "Code", "qr_code_data", "qrCodeData", "qr_payload",
              "qrPayload", "tse_code", "tseCode", "verification_code",
              "verificationCode")),
    ("SQ", ("sq", "SQ", "sequenznummer", "sequenceNumber",
             "sequence_number", "sequenceNo")),
    ("TN", ("transaktionsnummer", "TN", "transactionNumber",
             "transaction_number", "transactionNo")),
)

# Ergaenzungsfelder muessen zum selben TSE-Vorgang gehoeren: Keine globale
# Fallback-Quelle und kein Zugriff auf den internen TSE-Simulationszustand.
_DETAIL_CONTAINERS = ("belegdaten", "druckdaten", "receipt_data",
                      "receiptData", "transaction", "transaction_data",
                      "transactionData", "securityModule", "security_module",
                      "raw_response", "rawResponse", "tse_detaildaten")


def _tse_data(rec):
    if not isinstance(rec, dict):
        return None
    value = rec.get("tse")
    return value if isinstance(value, dict) and value.get("simuliert") else None


def _zusatzdaten_fuer_vorgang(rec, data):
    """Nur explizite Belegdetails aus derselben Transaktion einbeziehen.

    Der Zusatzdatensatz darf aus einem Import/einer Ausgabeanbindung stammen,
    nicht jedoch durch Raten aus Belegnummern oder Signaturen entstehen.
    """
    for name in ("tse_belegdaten", "tse_druckdaten", "tse_zusatzdaten"):
        extra = rec.get(name)
        if not isinstance(extra, dict):
            continue
        tn = next((data[key] for key in
                   ("transaktionsnummer", "TN", "transactionNumber", "transaction_number", "transactionNo")
                   if key in data and data[key] is not None), None)
        abgleich = next((extra[key] for key in
                         ("transaktionsnummer", "TN", "transactionNumber", "transaction_number")
                         if key in extra), None)
        # Keine Zuordnung anhand der Rechnungsnummer: Die explizite
        # Transaktionsnummer muss in beiden Quellen vorhanden sein.
        if tn is not None and abgleich is not None and str(tn) == str(abgleich):
            yield extra


def _tse_quellen(rec):
    """Quellen nach Prioritaet, ohne Einfluss auf gespeicherte TSE-Daten."""
    data = _tse_data(rec)
    if data is None:
        return ()
    sources = [data]
    for container in _DETAIL_CONTAINERS:
        value = data.get(container)
        if isinstance(value, dict):
            sources.append(value)
    for extra in _zusatzdaten_fuer_vorgang(rec, data):
        sources.append(extra)
        for container in _DETAIL_CONTAINERS:
            value = extra.get(container)
            if isinstance(value, dict):
                sources.append(value)
    return tuple(sources)


def _tse_felder(rec):
    """Ausgabe aller neun Belegfelder aus gelieferten Originaldaten.

    Fehlende Werte als Strich zeigen. Die Nummer der Rechnung, der
    Signaturzaehler und Testsignaturen sind KEIN Ersatz fuer FN/SQ/Code.
    """
    sources = _tse_quellen(rec)
    if not sources:
        return []
    result = []
    for label, names in _TSE_FELDNAMEN:
        value = "–"
        for source in sources:
            for name in names:
                raw = source.get(name)
                if raw is not None and not isinstance(raw, (dict, list, tuple, bytes)):
                    candidate = str(raw).strip()
                    if candidate:
                        value = candidate
                        break
            if value != "–":
                break
        if label in ("StartD", "FinishD") and value != "–":
            # Nur Darstellung: Kein Zeitwert wird umgerechnet/veraendert.
            value = value.replace("T", " ", 1).replace("+00:00", " UTC")
        result.append((label, value))
    return result


def _tse_hinweis(rec):
    """Ehrlicher Testvermerk; Backend und Algorithmus nur wenn vorhanden."""
    data = _tse_data(rec)
    if not data:
        return ""
    # Keine TSE-Zertifizierung suggerieren, auch bei sehr umfangreichen Daten.
    return "TSE-SIMULATION – keine zertifizierte TSE"


def docx_tse_hinzufuegen(rec, docx_pfad):
    """Kompatibilitäts-No-op: neue DOCX nie mit historischen Top-Level-Daten versehen.

    Kassendokumente nutzen ihre eigenen Renderer aus kasse.tse.
    Kein vorhandenes Archiv oder Dokument wird geöffnet/umgeschrieben.
    """
    return docx_pfad


def _pdf_zeilen(text, breite, groesse, pymupdf):
    """Umbruch anhand der tatsächlichen Schriftbreite statt Zeichenanzahl.

    Lange Base64-Signaturen und Codes bleiben vollständig erhalten.
    """
    text = str(text).replace("–", "-")
    if not text:
        return [""]
    result = []
    for original in text.splitlines():
        rest = original
        if not rest:
            result.append("")
            continue
        while rest:
            if pymupdf.get_text_length(rest, fontname="helv", fontsize=groesse) <= breite:
                result.append(rest)
                break
            lo, hi = 1, len(rest)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if pymupdf.get_text_length(rest[:mid], fontname="helv", fontsize=groesse) <= breite:
                    lo = mid
                else:
                    hi = mid - 1
            position = max(1, lo)
            # Wenn möglich an einer Wortgrenze trennen, sonst lange Codes
            # ohne Datenverlust nach der verfügbaren Breite umbrechen.
            wortende = rest.rfind(" ", 0, position + 1)
            if wortende >= position // 2:
                position = wortende + 1
            result.append(rest[:position].rstrip())
            rest = rest[position:].lstrip()
    return result


def _freie_tse_position(page, block_height, *, oben=45.0, unten=35.0):
    """Freie Fläche finden, auch wenn Text der Fußzeile ganz unten steht.

    Text, Bilder und Vektorelemente bleiben unverändert. Große freie Bereiche
    zwischen Inhalt und Footer dürfen genutzt werden; keine TSE-Kennung ändert
    sich. Zeilen mit langer Signatur bleiben gemeinsam, falls genug Platz ist.
    """
    limit = page.rect.height - unten
    occupied = []
    for b in page.get_text('dict').get('blocks', []):
        try:
            r = b['bbox']
            if float(r[3]) > oben and float(r[1]) < limit:
                occupied.append((max(oben, float(r[1]) - 6), min(limit, float(r[3]) + 6)))
        except (KeyError, IndexError, ValueError, TypeError):
            pass
    try:
        for drawing in page.get_drawings():
            r = drawing['rect']
            # Thin horizontal separator strokes should not disqualify a whole
            # page; they still delimit a safe region in the page margins.
            if (r.height > 2 and r.y1 > oben and r.y0 < limit
                    and r.width * r.height < page.rect.width * page.rect.height * .65):
                occupied.append((max(oben, r.y0 - 4), min(limit, r.y1 + 4)))
    except (ValueError, RuntimeError, KeyError):
        pass
    occupied.sort()
    merged = []
    for top,bottom in occupied:
        if merged and top <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(bottom,merged[-1][1]))
        else:
            merged.append((top,bottom))
    gaps = []
    prev = oben
    for top,bottom in merged:
        if top > prev:
            gaps.append((prev,top))
        prev = max(prev,bottom)
    if prev < limit:
        gaps.append((prev,limit))
    # Prefer a region after the main document heading rather than an empty
    # strip above the letterhead, if both fit.
    fits = [(a,b) for a,b in gaps if b-a >= block_height + 7]
    if not fits:
        return None
    a,b = max(fits, key=lambda gap:(gap[1]-gap[0], gap[0]))
    return a + 7


def pdf_tse_hinzufuegen(rec, pdf_pfad, *, raender=None):
    """Kompatibilitäts-No-op, auch für alte Vorlagen/Preview-Aufrufer."""
    return pdf_pfad
