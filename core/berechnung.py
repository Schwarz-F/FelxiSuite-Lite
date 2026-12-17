"""Gemeinsame Summen- und Steuerberechnung für Bruttopreise."""

from collections import defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from core.positionen_bearbeitung import ist_textposition

_CENT = Decimal("0.01")


def _zahl(wert, feld, standard=0):
    if wert is None or wert == "":
        wert = standard
    try:
        zahl = Decimal(str(wert).strip().replace(",", "."))
    except InvalidOperation:
        raise ValueError(f"{feld} ist keine gültige Zahl") from None
    if not zahl.is_finite() or abs(zahl) > Decimal("1e14"):
        raise ValueError(f"{feld} liegt außerhalb des gültigen Zahlenbereichs")
    return zahl


def _cent(wert):
    if abs(wert) >= Decimal("1e14"):
        raise ValueError("Geldbetrag liegt außerhalb des gültigen Zahlenbereichs")
    return wert.quantize(_CENT, rounding=ROUND_HALF_UP)


def _positionsbrutto(item):
    if item.get("text") == "Freitext" or (item.get("leerzeile") and ist_textposition(item)):
        return Decimal(0)
    return _zahl(item.get("menge"), "Menge", standard=1) * _zahl(item.get("preis"), "Preis")


def brutto_summe(items):
    return float(_cent(sum((_positionsbrutto(it) for it in items), Decimal(0))))


def compute_tax_breakdown(items):
    """Ermittelt Steuersummen in Cent und gleicht ihre Summe mit dem Brutto ab."""
    buckets = defaultdict(Decimal)
    for it in items:
        if it.get("text") == "Freitext" or (it.get("leerzeile") and ist_textposition(it)):
            continue
        rate = _zahl(it.get("mwst"), "Steuersatz")
        if rate < 0:
            raise ValueError("Steuersatz darf nicht negativ sein")
        buckets[rate] += _positionsbrutto(it)

    gruppenbrutto = {rate: _cent(wert) for rate, wert in buckets.items()}
    rest = _cent(sum(buckets.values(), Decimal(0))) - sum(gruppenbrutto.values())
    if rest:
        # Verteile die Rundungsdifferenz zuerst an die Gruppen, deren
        # Rundung in Gegenrichtung den größten Abstand zum Rohwert hat.
        schritt = _CENT.copy_sign(rest)
        prioritaet = sorted(
            buckets, key=lambda rate: (buckets[rate] - gruppenbrutto[rate], rate),
            reverse=rest > 0,
        )
        for rate in prioritaet[:int(abs(rest) / _CENT)]:
            gruppenbrutto[rate] += schritt

    result = []
    for rate in sorted(buckets, reverse=True):
        brutto = gruppenbrutto[rate]
        steuer = _cent(brutto * rate / (100 + rate))
        result.append({"rate": float(rate), "netto": float(brutto - steuer),
                       "mwst": float(steuer), "brutto": float(brutto)})
    return result


def primary_konto(zahlung, firma=None):
    zahlung = zahlung or {}
    firma = firma or {}
    konten = zahlung.get("konten") or firma.get("konten") or []
    if not konten:
        return firma if firma.get("iban") else None
    prim_iban = "".join(str(zahlung.get("primaer_iban") or "").upper().split())
    return next((konto for konto in konten if prim_iban and
                 "".join(str(konto.get("iban") or "").upper().split()) == prim_iban), konten[0])


def gruppen_summe(g):
    return brutto_summe(g.get("items", []))
