"""Reisekosten werden als offene Betriebsausgabe geführt, niemals als Kundenforderung."""
from decimal import Decimal, InvalidOperation


def reisekosten_betrag(werte):
    """Gesamtsumme aus dem Formular; bevorzugt berechnetes Summenfeld."""
    werte = werte or {}
    def geld(v):
        try:
            if isinstance(v, str):
                t = v.strip().replace(" ", "").replace("\u00a0", "").replace("€", "").replace("EUR", "")
                if "," in t:
                    t = t.replace(".", "").replace(",", ".")
                value = Decimal(t)
                return value if value.is_finite() else Decimal(0)
            value = Decimal(str(v or 0))
            return value if value.is_finite() else Decimal(0)
        except (InvalidOperation, ValueError):
            return Decimal(0)
    total = werte.get("reise.kosten.gesamt")
    if total is not None and str(total).strip() and geld(total) > 0:
        return float(max(Decimal(0), geld(total)).quantize(Decimal("0.01")))
    value = sum((geld(v) for k, v in werte.items()
                 if k.startswith("reise.kosten.") and k != "reise.kosten.gesamt"),
                Decimal(0))
    return float(max(Decimal(0), value).quantize(Decimal("0.01")))


def normalisiere_finanzbeleg(rec):
    """Alte Nullsummen und offene Eingangsbelege beim Laden vereinheitlichen.

    Nur eindeutig rekonstruierbare Reisekosten korrigieren. Zahlungen,
    Dokumentdateien und bereits vorhandene positive Summen bleiben erhalten.
    """
    if rec.get("typ") == "Reisekostenabrechnung" and not rec.get("gesamtbetrag"):
        betrag = reisekosten_betrag(rec.get("formular_werte"))
        if not betrag:
            positionen = rec.get("items") or []
            summe = Decimal(0)
            try:
                for i in positionen:
                    if not isinstance(i, dict):
                        continue
                    menge = Decimal(str(i.get("menge") or 0))
                    preis = Decimal(str(i.get("preis") or 0))
                    if not menge.is_finite() or not preis.is_finite():
                        raise InvalidOperation
                    summe += menge * preis
                betrag = float(summe.quantize(Decimal("0.01")))
            except (InvalidOperation, ValueError, TypeError):
                # An unparseable legacy position is not zero expenditure.
                # Preserve the old amount, but normalize the document status.
                betrag = 0
        if betrag > 0:
            rec["gesamtbetrag"] = betrag
            values = rec.get("formular_werte") or {}
            if values:
                values = dict(values)
                values["reise.kosten.gesamt"] = betrag
                rec["formular_werte"] = values
    from core.beleg_regeln import ist_eingang, ist_finanzbeleg
    if (rec.get("status") in ("ausstehend", "ausgestellt", "offen") and not rec.get("entwurf")
            and ist_eingang(rec) and ist_finanzbeleg(rec)):
        rec["status"] = "zu bezahlen"
    return rec


def ist_betriebsausgabe(rec):
    return (rec or {}).get("buchungsart") == "betriebsausgabe" or (rec or {}).get("typ") == "Reisekostenabrechnung"
