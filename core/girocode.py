"""Girocode (EPC-QR) – wird direkt in finaler Druckgröße erzeugt."""
import os
import tempfile

try:
    import qrcode
    from qrcode.constants import ERROR_CORRECT_M
except ImportError:
    qrcode = None

from core.berechnung import primary_konto


def make_girocode(empfaenger, iban, bic, betrag, zweck):
    if qrcode is None or not iban:
        return None
    payload = "\n".join([
        "BCD", "002", "1", "SCT",
        (bic or "").replace(" ", ""),
        (empfaenger or "")[:70],
        iban.replace(" ", "").upper(),
        f"EUR{betrag:.2f}" if betrag and betrag > 0 else "",
        "", "",
        (zweck or "")[:140],
    ])
    try:
        from bon.metrics import druck_config
        cfg = druck_config()
        target = int(cfg["width_dots"] * cfg["qr_scale"])
        # FIX: border=4 (vorgeschriebene Ruhezone) und box_size so wählen,
        # dass der QR OHNE spätere Skalierung exakt in die Zielbreite passt
        qr = qrcode.QRCode(error_correction=ERROR_CORRECT_M, border=4)
        qr.add_data(payload)
        qr.make(fit=True)
        module_gesamt = qr.modules_count + 8          # + 2x border
        qr.box_size = max(2, target // module_gesamt)
        img = qr.make_image(fill_color="black",
                            back_color="white").convert("1")
        fd, path = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        img.save(path)
        return path
    except Exception:
        return None


def girocode_aktiv():
    """Globale Einstellung: Girocode überhaupt auf den Bon?"""
    try:
        from settings import load_settings
        return bool(load_settings(include_secrets=False).get("qr_auf_bon", True))
    except ImportError:
        return True


def girocode_gewuenscht(zahlung):
    """Girocode drucken? Nur wenn global aktiv UND 'Überweisung'
    als Zahlungsmethode gewählt (IBAN-Prüfung passiert beim Rendern)."""
    z = zahlung or {}
    # Explizit je Dokument gespeicherte Entscheidung schlägt die globale
    # Standardvorgabe. Alte/POS-Belege ohne Feld bleiben unverändert.
    if "girocode_anzeigen" in z:
        return bool(z["girocode_anzeigen"]) and bool(z.get("methoden"))
    if not girocode_aktiv():
        return False
    return "Überweisung" in z.get("methoden", [])


def girocode_for_record(rec):
    from core.beleg_regeln import ist_eingang
    if ist_eingang(rec):return None,None
    z = rec.get("zahlung") or {}
    if not girocode_gewuenscht(z):
        return None, None
    prim = primary_konto(z, rec.get("firma_snapshot"))
    if not prim or not prim.get("iban"):
        return None, None
    firma = rec.get("firma_snapshot", {}).get("name", "")
    zweck = f"{rec.get('typ', 'Beleg')} {rec.get('rechnungsnummer', '')}"
    betrag = max(rec.get("gesamtbetrag", 0.0), 0.0)
    if rec.get("typ") == "Rechnung" and rec.get("anzahlungen"):
        betrag = max(0.0, round(betrag - float(rec.get("bezahlter_betrag") or 0), 2))
        if not betrag:
            return None, None
    return make_girocode(firma, prim["iban"], prim.get("bic", ""),
                         betrag, zweck), prim
