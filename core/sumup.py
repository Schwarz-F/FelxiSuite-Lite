"""SumUp Cloud API – dünner Client für die echte Solo-Terminal-Anbindung.

Die Cloud API steuert SumUp-Solo-Reader aus beliebigen Plattformen heraus
(HTTPS). Ablauf pro Zahlung:

1.  Checkout starten:   POST /v0.1/merchants/{code}/readers/{id}/checkout
    -> der Reader zeigt den Betrag an, der Kunde tippt/steckt.
2.  Ergebnis abwarten:  GET  /v0.1/merchants/{code}/readers/{id}/checkout/{id}
    -> status 'successful' / 'failed' (oder weiter 'pending' -> weiter
       pollen). Alternativ per Webhook (return_url) – für die Desktop-App
       polling wir hier, da kein öffentlich erreichbarer HTTPS-Endpunkt
       existiert.
3.  Abbrechen:          POST /v0.1/merchants/{code}/readers/{id}/terminate

Konfiguration kommt aus settings.json (siehe settings.py):
    sumup_api_key        sup_sk_...   (Dashboard > For developers)
    sumup_merchant_code  M...         (Kurz-ID des Händlers)
    sumup_affiliate_key  ap_...       (Pflicht bei jedem Reader-Checkout)
    sumup_readers        [{name, reader_id, modell}, ...]

Hinweis: Die Cloud API unterstützt ausschließlich den Reader 'Solo'
(und 'virtual-solo' in der Sandbox) – Air/3G/PIN+ sind nicht steuerbar.
"""
import time
from datetime import datetime

API_BASE = "https://api.sumup.com"
API_PREFIX = "/v0.1"

# Reader-Modelle, die die Cloud API steuern kann (Readers-API)
CLOUD_API_MODELLE = ("solo", "virtual-solo")

# Kartentyp-Werte der API -> Anzeigename für Bon/Log
KARTENARTEN = {
    "visa": "Visa",
    "mastercard": "Mastercard",
    "maestro": "Maestro",
    "v_pay": "V PAY",
    "electron": "Visa Electron",
    "american_express": "American Express",
    "amex": "American Express",
    "unionpay": "UnionPay",
    "discover": "Discover",
    "diners": "Diners Club",
    "jcb": "JCB",
    "girocard": "girocard",
    "vpv": "V PAY",
}


class SumUpFehler(Exception):
    """API-/Konfigurationsfehler mit benutzerfreundlicher Meldung."""


# ------------------------------------------------------------- Konfiguration
def load_konfig(*, include_secrets=True):
    """Lädt die Reader-Liste und bei Bedarf die SumUp-Zugangsdaten."""
    from settings import load_settings
    from core import token_zugriff
    s = load_settings(include_secrets=False)
    session = token_zugriff.active_session()

    def token(kind):
        return token_zugriff.get_token(kind, session).strip() if include_secrets else ''

    return {
        "api_key": token("sumup_api_key"),
        "merchant_code": (s.get("sumup_merchant_code") or "").strip(),
        "affiliate_key": token("sumup_affiliate_key"),
        "readers": list(s.get("sumup_readers") or []),
    }


def konfig_fehler(konfig=None):
    """Meldung fehlender Konfiguration oder None, wenn vollständig."""
    k = konfig or load_konfig()
    fehlt = [name for name, key in (
        ("API-Key", "api_key"), ("Merchant-Code", "merchant_code"))
        if not k.get(key)]
    if fehlt:
        return ("SumUp nicht konfiguriert (Einstellungen > Zugangsdaten / SumUp-Terminals): "
                + ", ".join(fehlt))
    return None


# ------------------------------------------------------------------ Beträge
def betrag_zu_minor(betrag):
    """EUR-Betrag (float) -> Minor Units (Cent) für die API.

    round() mit halbem Cent-Epsilon vermeidet Float-Fehler wie
    2.675 -> 267 (banker's rounding wäre hier falsch).
    """
    return int(round(float(betrag) * 100 + 1e-9))


def minor_zu_betrag(minor):
    """Minor Units -> EUR-Betrag (float, 2 Dezimalstellen)."""
    return round(int(minor) / 100.0, 2)


# -------------------------------------------------------------- HTTP-Client
class SumUpClient:
    """Kleiner Sync-Client für die SumUp Cloud API (in QThread nutzen)."""

    def __init__(self, api_key, timeout=20.0):
        if not api_key:
            raise SumUpFehler("Kein SumUp API-Key konfiguriert.")
        self._headers = {"Authorization": f"Bearer {api_key}",
                         "Content-Type": "application/json"}
        self._timeout = timeout

    def _request(self, methode, pfad, json_body=None):
        # HTTP-Abhängigkeiten erst laden, wenn tatsächlich ein Reader
        # kontaktiert wird; Status und Kasse bleiben sofort verfügbar.
        import httpx
        url = f"{API_BASE}{API_PREFIX}{pfad}"
        try:
            with httpx.Client(timeout=self._timeout) as client:
                resp = client.request(methode, url, headers=self._headers,
                                      json=json_body)
        except httpx.HTTPError as exc:
            raise SumUpFehler(
                f"SumUp nicht erreichbar: {exc.__class__.__name__}") from exc
        if resp.status_code >= 400:
            detail = ""
            try:
                body = resp.json()
                detail = body.get("detail") or body.get("title") or ""
            except Exception:
                pass
            raise SumUpFehler(
                f"SumUp-Fehler {resp.status_code}: {detail or resp.text[:200]}")
        if resp.status_code == 204 or not resp.content:
            return {}
        try:
            return resp.json()
        except Exception:
            return {}

    # ------------------------------------------------------------- Reader
    def list_readers(self, merchant_code):
        data = self._request("GET",
                             f"/merchants/{merchant_code}/readers")
        return [r for r in (data.get("items") or [])
                if r.get("device", {}).get("model") in CLOUD_API_MODELLE]

    def create_reader(self, merchant_code, pairing_code, name):
        """Reader anhand des Pairing-Codes (vom Solo-Display) koppeln."""
        return self._request("POST",
                             f"/merchants/{merchant_code}/readers",
                             {"pairing_code": pairing_code, "name": name})

    def reader_status(self, merchant_code, reader_id):
        return self._request("GET",
                             f"/merchants/{merchant_code}/readers/{reader_id}")

    # ----------------------------------------------------------- Checkout
    def create_checkout(self, merchant_code, reader_id, betrag_eur,
                        affiliate_key=None, referenz=None,
                        beschreibung=None):
        """Checkout auf dem Reader starten (asynchron; Ergebnis per Poll)."""
        body = {
            "total_amount": {
                "currency": "EUR",
                "minor_unit": 2,
                "value": betrag_zu_minor(betrag_eur),
            },
        }
        if affiliate_key:
            body["affiliate"] = {"affiliate_key": affiliate_key}
        if referenz:
            body["description"] = referenz
        if beschreibung:
            body["description"] = beschreibung
        return self._request(
            "POST",
            f"/merchants/{merchant_code}/readers/{reader_id}/checkout",
            body)

    def get_checkout(self, merchant_code, reader_id, checkout_id):
        return self._request(
            "GET",
            f"/merchants/{merchant_code}/readers/{reader_id}"
            f"/checkout/{checkout_id}")

    def terminate_checkout(self, merchant_code, reader_id):
        return self._request(
            "POST",
            f"/merchants/{merchant_code}/readers/{reader_id}/terminate", {})


# ------------------------------------------------------------ Kartendaten
def checkout_zu_kartendaten(checkout, betrag=None):
    """Checkout-/Transaktionsobjekt der API -> kartendaten-Dict, wie es
    bon/layout.py (karten_block_lines) und der Kassenbon erwarten.

    Das API-Objekt ist je Endpunkt unterschiedlich gefüllt; alle Felder
    sind daher defensiv mit Fallbacks belegt.
    """
    if not isinstance(checkout, dict):
        checkout = {}
    tx = checkout.get("transaction") or checkout.get("transaction_info") or {}
    karte = checkout.get("card") or tx.get("card") or {}

    kartentyp_raw = (tx.get("card_type") or karte.get("card_type")
                     or checkout.get("card_type") or "")
    kartenart = KARTENARTEN.get(str(kartentyp_raw).lower(),
                                str(kartentyp_raw) or "Kartenzahlung")

    pan = (karte.get("last_4_digits") or karte.get("masked_pan")
           or tx.get("masked_pan") or "")
    if pan and not str(pan).startswith("*"):
        pan = f"**** **** **** {pan}" if len(str(pan)) <= 4 else str(pan)

    transaktions_id = (tx.get("transaction_id") or tx.get("id")
                       or checkout.get("id")
                       or checkout.get("client_transaction_id") or "")
    genehmigung = (tx.get("authorization_code")
                   or tx.get("auth_code")
                   or checkout.get("authorization_code") or "")

    reader_id = checkout.get("reader_id") or ""
    return {
        "kartenart": kartenart,
        "verfahren": (tx.get("entry_mode") or karte.get("entry_mode")
                      or "SumUp Solo"),
        "pan_maskiert": pan or "nicht übermittelt",
        "genehmigung": str(genehmigung or transaktions_id),
        "terminal_id": str(reader_id or checkout.get("reader_name")
                           or "SumUp"),
        "trace_nr": str(transaktions_id or ""),
        "as_zeit": datetime.now().strftime("%d.%m. %H:%M"),
        "betrag": round(float(betrag if betrag is not None
                              else minor_zu_betrag(
                                  checkout.get("amount", {}).get("value", 0)
                                  if isinstance(checkout.get("amount"), dict)
                                  else checkout.get("amount", 0))), 2),
        "sumup_status": checkout.get("status", ""),
    }


def warte_auf_abschluss(client, merchant_code, reader_id, checkout_id,
                        timeout_s=90, intervall_s=2.0, schlafen=time.sleep):
    """Pollt den Checkout bis 'successful'/'failed' oder Timeout.

    Liefert (status, checkout_dict); status ist 'successful', 'failed'
    oder 'timeout'.
    """
    ende = time.monotonic() + timeout_s
    while True:
        checkout = client.get_checkout(merchant_code, reader_id, checkout_id)
        status = (checkout.get("status")
                  or checkout.get("transaction", {}).get("status") or "")
        if status in ("successful", "failed"):
            return status, checkout
        if time.monotonic() >= ende:
            return "timeout", checkout
        schlafen(intervall_s)
