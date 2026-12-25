"""PayPal-Zahlungsinformationen, keine Anmeldung, Zahlung oder Netzwerkabfrage."""
import re
from urllib.parse import urlsplit
from decimal import Decimal, InvalidOperation


def email_valid(value):
    value=str(value or "").strip()
    return value if len(value)<=254 and re.fullmatch(r"[^\s@<>]+@[^\s@<>.]+(?:\.[^\s@<>.]+)+",value) else ""


def link_valid(value):
    """Nur manuell erzeugte PayPal.Me-Basislinks, keine Weiterleitungen/Queries."""
    value=str(value or "").strip()
    if not value or len(value)>140:return ""
    try:u=urlsplit(value)
    except ValueError:return ""
    if u.scheme!="https" or u.netloc.lower() not in ("paypal.me","www.paypal.me") or u.query or u.fragment:return ""
    if not re.fullmatch(r"/[A-Za-z0-9]{1,30}/?",u.path):return ""
    return "https://paypal.me/"+u.path.strip("/")


def paypal_zeilen(zahlung):
    z=zahlung or {}
    if "PayPal" not in z.get("methoden",[]):return []
    email=email_valid(z.get("paypal_email"));link=link_valid(z.get("paypal_link"))
    return (["PayPal-E-Mail: "+email] if email else [])+(["PayPal: "+link] if link else [])


def qr_payload(rec):
    z=rec.get("zahlung") or {}
    if "PayPal" not in z.get("methoden",[]) or not z.get("paypal_qr_anzeigen"):return ""
    from core.beleg_regeln import ist_eingang
    if ist_eingang(rec) or rec.get("status") in ("bezahlt","storniert","abgebrochen") or rec.get("typ") not in ("Rechnung","Anforderung"):return ""
    link=link_valid(z.get("paypal_link"))
    if not link:return ""
    try:
        wert=Decimal(str(rec.get("gesamtbetrag",0)))-Decimal(str(rec.get("bezahlter_betrag",0) or 0))
        if not wert.is_finite() or not 0<wert<=Decimal("999999.99"):return ""
        wert=wert.quantize(Decimal("0.01"))
    except (InvalidOperation,ValueError,TypeError):return ""
    return f"{link}/{wert:.2f}EUR" if wert>0 else ""


def qr_png_data(rec):
    payload=qr_payload(rec)
    if not payload:return ""
    import io,base64
    try:import qrcode
    except ImportError:return ""
    img=qrcode.make(payload,box_size=6,border=4)
    buf=io.BytesIO();img.save(buf,format="PNG")
    return "data:image/png;base64,"+base64.b64encode(buf.getvalue()).decode("ascii")


def validierungsfehler(zahlung):
    z=zahlung or {}
    if "PayPal" not in z.get("methoden",[]):return ""
    if z.get("paypal_email") and not email_valid(z["paypal_email"]):return "Bitte eine gültige PayPal-E-Mail eingeben."
    if (z.get("paypal_link") or z.get("paypal_qr_anzeigen")) and not link_valid(z.get("paypal_link")):return "Bitte den in PayPal erstellten HTTPS-PayPal.Me-Basislink ohne Betrag eingeben."
    return ""
