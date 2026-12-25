"""Gemeinsame Summen- und Steuerberechnung für Bruttopreise."""

from collections import defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, ROUND_FLOOR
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


def nachlass_betrag(gesamt, wert, einheit):
    """Positiven Warenkorb-Nachlass kaufmännisch in Cent berechnen."""
    gesamt = _cent(_zahl(gesamt, "Gesamtbetrag"))
    wert = _zahl(wert, "Rabattwert")
    if einheit == "%":
        if not 0 < wert <= 100:
            raise ValueError("Der Rabatt muss größer als 0 und höchstens 100 % sein.")
        betrag = _cent(gesamt * wert / 100)
    else:
        betrag = _cent(wert)
    if not 0 < betrag <= gesamt:
        raise ValueError("Der Rabattbetrag muss größer als 0 sein und darf die Warenkorbsumme nicht überschreiten.")
    return float(betrag)


def nachlass_positionen(items, betrag, name="Rabatt", beschreibung="Preisnachlass", **daten):
    """Brutto-Nachlass proportional zu positiven Steuergruppen in exakten Cent.

    Jede Zeile erhält ihren tatsächlichen Satz; keine fiktive Nullsteuer bei
    steuerpflichtigem Nachlass. Größte Reste bestimmen die Cent-Zuordnung.
    Historische Positionen werden nicht verändert.
    """
    betrag = _cent(_zahl(betrag, "Rabattbetrag"))
    basis = {g["rate"]: _cent(_zahl(g["brutto"],"Gruppenbrutto"))
             for g in compute_tax_breakdown(items) if g["brutto"] > 0}
    gesamt = sum(basis.values(), Decimal(0))
    if not 0 < betrag <= gesamt or betrag > _cent(_zahl(brutto_summe(items),"Gesamtbetrag")):
        raise ValueError("Nachlass übersteigt den verfügbaren Rechnungsbetrag.")
    quoten = {rate: betrag * brutto / gesamt for rate, brutto in basis.items()}
    anteile = {rate: q.quantize(_CENT, rounding=ROUND_FLOOR) for rate,q in quoten.items()}
    rest = int((betrag - sum(anteile.values(), Decimal(0))) / _CENT)
    for rate in sorted(quoten, key=lambda r:(quoten[r]-anteile[r],r), reverse=True)[:rest]:
        anteile[rate] += _CENT
    return [{"name":name,"beschreibung":beschreibung,"menge":1,"preis":-float(anteile[rate]),
             "mwst":rate,"aus_lager":False,**daten} for rate in sorted(anteile, reverse=True) if anteile[rate]]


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
