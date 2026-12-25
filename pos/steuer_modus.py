"""Kassentarife nach Verzehrort, bei gleichbleibendem Nettobasispreis.

Der hinterlegte VK ist ein Bruttopreis zu dem am Artikel gepflegten MwSt.-Satz.
Bei markierten Speisen wird daraus der Nettobetrag berechnet und für die
gewählte Verzehrart wieder brutto kalkuliert. Nicht markierte Waren bleiben
unverändert. Alle Rechnungen laufen über Decimal/Cent-Rundung.
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

SPEISEN_KATEGORIEN = ("speisen", "essen", "gericht", "pizza", "snacks",
                     "lebensmittel", "food", "mahlzeit", "küche", "kueche")
AUSNAHME_KATEGORIEN = ("getränk", "getraenk", "drink", "alkohol", "bier", "wein", "spirituosen")


def _zahl(wert, standard):
    try:
        return float(str(wert).strip().replace(",", "."))
    except (ValueError, TypeError):
        return float(standard)


def variabel(artikel):
    """Explizite Checkbox aus der Wawi schlägt heuristische Kategorie."""
    if "steuer_umschaltbar" in artikel:
        return bool(artikel["steuer_umschaltbar"])
    if "mwst_ausserhaus" in artikel or "mwst_inhaus" in artikel:
        return True
    kategorie = str(artikel.get("kategorie") or artikel.get("warengruppe") or "").casefold()
    return (any(x in kategorie for x in SPEISEN_KATEGORIEN)
            and not any(x in kategorie for x in AUSNAHME_KATEGORIEN))


def _dezimal(wert, ersatz=0):
    try:
        return Decimal(str(wert).replace(",", "."))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(str(ersatz))


def bruttopreis(basis_brutto, basis_mwst, ziel_mwst):
    """Brutto bei neuem Steuersatz für denselben Nettopreis, kaufmännisch auf Cent."""
    brutto = _dezimal(basis_brutto)
    alt = _dezimal(basis_mwst)
    neu = _dezimal(ziel_mwst)
    if brutto <= 0 or alt <= -100 or neu <= -100:
        return float(brutto)
    return float((brutto * (Decimal(100) + neu) / (Decimal(100) + alt))
                 .quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def steuerfelder(artikel, modus="inhaus"):
    """Dauerhafte Tarif-Metadaten für Warenkorb und gesicherte Gruppen."""
    basis = _zahl(artikel.get("mwst", 19), 19)
    wechsel = variabel(artikel)
    # Explizit deaktivierte Umschaltung bindet auch die Steuer an den Basispreis.
    inhaus = _zahl(artikel.get("mwst_inhaus"), 19) if wechsel else basis
    ausserhaus = _zahl(artikel.get("mwst_ausserhaus"), 7) if wechsel else basis
    ziel = inhaus if modus == "inhaus" else ausserhaus
    return {"steuer_umschaltbar": wechsel,
            "mwst_standard": basis,
            "mwst_inhaus": inhaus,
            "mwst_ausserhaus": ausserhaus,
            "preis_basis_brutto": _zahl(artikel.get("vk_preis", artikel.get("preis", 0)), 0),
            "mwst": ziel}


def artikelpreis(artikel, modus="inhaus"):
    """Produktkachel und neu hinzugefügter Warenkorbposten nutzen dieselbe Formel."""
    basis = _zahl(artikel.get("vk_preis", artikel.get("preis", 0)), 0)
    if not variabel(artikel):
        return basis
    feld = steuerfelder(artikel, modus)
    return bruttopreis(basis, feld["mwst_standard"], feld["mwst"])


def modus_anwenden(items, modus):
    """Tarif erneut aus der stabilen Basis ableiten, nicht aus dem Rundungsergebnis.

    Keine Änderung an Rabatten, Gutscheinen oder nicht freigegebenen Positionen.
    Positionen alter Kassenstände ohne preis_basis_brutto erhalten die
    zuletzt sichtbaren Preise als Basis zu ihrem aktuell gespeicherten Satz.
    """
    if modus not in ("inhaus", "ausserhaus"):
        raise ValueError("Ungültiger Verzehrmodus")
    for item in items:
        if not item.get("steuer_umschaltbar") or _zahl(item.get("preis", 0), 0) <= 0:
            continue
        if "preis_basis_brutto" not in item:
            # Bestandsposition: aktueller Bruttopreis gehört zum aktuellen Satz.
            # Diese Basis ist stabil, auch wenn sie von der Stammliste abweicht.
            item["preis_basis_brutto"] = _zahl(item.get("preis", 0), 0)
            item["mwst_standard"] = _zahl(item.get("mwst", 19), 19)
        basis = _zahl(item.get("preis_basis_brutto"), item.get("preis", 0))
        basis_satz = _zahl(item.get("mwst_standard"), item.get("mwst", 19))
        ziel = _zahl(item.get("mwst_" + modus), basis_satz)
        item["mwst"] = ziel
        item["preis"] = bruttopreis(basis, basis_satz, ziel)
    return items
