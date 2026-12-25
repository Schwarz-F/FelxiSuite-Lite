"""Gemeinsame Regeln für Forderungen, Verbindlichkeiten und Änderungen."""
from copy import deepcopy
from datetime import datetime
import uuid

from core.doktypen import doktyp


def ist_eingang(rec):
    if rec.get("typ") in ("Reisekostenabrechnung", "Eingangsrechnung"):
        # Historical supplier invoices keep their original type identity.
        return True
    richtung = rec.get("beleg_richtung") or doktyp(rec.get("typ", "")).get("beleg_richtung")
    return richtung == "eingang" or rec.get("buchungsart") == "betriebsausgabe"


def storno_bucht_lager_zurueck(rec, eingangspruefung=ist_eingang):
    """Nur lagerwirksame Ausgangsbelege im Storno zurückbuchen."""
    return (rec.get("typ") not in ("Bestellung", "Lieferschein", "Rechnungskorrektur",
                                   "Änderungsrechnung")
            and not eingangspruefung(rec))


def ist_finanzbeleg(rec):
    return (not rec.get("aenderung_fuer") and not rec.get("historische_fassung")
            and rec.get("typ") not in ("Bestellung", "Storno", "Abbruch",
                                      "Änderungsrechnung", "Rechnungskorrektur")
            and doktyp(rec.get("typ", "")).get("zaehlt_betrag", True))


def ist_betragswirksam(rec):
    """Aktiver Geschäftsbetrag, nicht bloßer Zahlungsnachweis.

    Zahlungsquittungen zu einer Rechnung bleiben in der Belegübersicht
    Finanzdokumente, zählen aber keinen zweiten Umsatz. Unabhängige
    Kassenquittungen ohne Rechnungsbezug bleiben voll wirksam.
    """
    from core.sammelrechnung import ist_sammelbeleg
    return (ist_finanzbeleg(rec) and not ist_sammelbeleg(rec) and not rec.get("entwurf")
            and rec.get("status") not in ("entwurf", "storniert", "abgebrochen")
            and not (rec.get("typ") == "Quittung" and rec.get("quittung_fuer")))


def ist_aktiver_ausgangsbeleg(rec):
    return ist_betragswirksam(rec) and not ist_eingang(rec)


def belegdatum(wert):
    try:
        return datetime.strptime(wert, "%d.%m.%Y").date()
    except (ValueError, TypeError):
        return None


def forderungsstand(records, heute):
    """Offene Summe, überfällige Summe und Liste bis sieben Tage im Voraus."""
    offen = ueberfaellig = 0.0
    faellige = []
    for rec in records:
        if (rec.get("status") not in ("ausstehend", "teilweise")
                or not ist_aktiver_ausgangsbeleg(rec)):
            continue
        rest = max(0., rec.get("gesamtbetrag", 0) - rec.get("bezahlter_betrag", 0))
        if rest <= 0:continue
        offen += rest
        datum = belegdatum(rec.get("faellig"))
        if datum is not None:
            tage = (datum - heute).days
            if tage < 0:
                ueberfaellig += rest
            if tage <= 7:
                faellige.append((rec, rest, tage))
    faellige.sort(key=lambda eintrag: eintrag[2])
    return offen, ueberfaellig, faellige


def anzeigebetrag(rec, betrag):
    if rec.get("storno_fuer") and ist_eingang(rec):
        return abs(betrag)
    return -abs(betrag) if ist_eingang(rec) else betrag


def aenderungsbeleg(original, neu, typ, nummer):
    """Eigenständiger Änderungsnachweis mit beiden unveränderten Fassungen."""
    cfg = doktyp(typ)
    beleg = deepcopy(neu)
    beleg.update(id=uuid.uuid4().hex, typ=typ, rechnungsnummer=nummer,
                 datum=datetime.now().strftime("%d.%m.%Y"),
                 uhrzeit=datetime.now().strftime("%H:%M:%S"),
                 aenderung_fuer=original["rechnungsnummer"],
                 aenderung_fuer_id=original.get("id"),
                 aenderung_vorher=deepcopy(original), aenderung_nachher=deepcopy(neu),
                 gesamtbetrag=0.0, bezahlter_betrag=0.0, status="ausgestellt",
                 faellig=None, mahnungen=[], mahnstufe=0, zahlung=None,
                 pdf_pfad=None, buchungsart="aenderungsnachweis",
                 pdf_titel_override=cfg.get("pdf_titel") or typ,
                 pdf_unterschrift=cfg.get("unterschrift", False),
                 pdf_preise=cfg.get("preise_anzeigen", True))
    # Keine gespeicherte PDF-/Designer-Fassung des Originaltyps übernehmen.
    for key in list(beleg):
        if key.startswith(("reportlab_", "original_pdf", "native_pdf")):
            beleg.pop(key)
    text = (f"Änderung zu {original['rechnungsnummer']}\n"
            f"Betrag vorher: {original.get('gesamtbetrag', 0):.2f} EUR\n"
            f"Betrag nachher: {neu.get('gesamtbetrag', 0):.2f} EUR")
    def lesbar(wert):
        if isinstance(wert, dict):
            return "; ".join(f"{k}: {lesbar(v)}" for k, v in wert.items()) or "–"
        if isinstance(wert, list):
            return "\n".join(lesbar(v) for v in wert) or "–"
        return str(wert) if wert not in (None, "") else "–"
    details = []
    for key, titel in (("empfaenger", "Empfänger"), ("items", "Positionen"),
                       ("freitext", "Freitext"), ("bemerkung", "Bemerkung"),
                       ("formular_werte", "Formularangaben"), ("zahlung", "Zahlungsangaben")):
        if original.get(key) != neu.get(key):
            details.append(f"{titel}\nVorher: {lesbar(original.get(key))}\nNachher: {lesbar(neu.get(key))}")
    beleg["aenderung_details"] = "\n\n".join(details)
    if details:
        text += "\n\n" + beleg["aenderung_details"]
    beleg["bemerkung"] = text
    beleg["footer_notes"] = text
    return beleg
