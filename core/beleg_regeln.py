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


def anzahlungen_pruefen(eintraege, brutto):
    """Received prepayments, separate from taxable item amounts, in exact cents."""
    from decimal import Decimal, InvalidOperation
    if not isinstance(eintraege, list) or len(eintraege) > 100:
        raise ValueError("Maximal 100 Anzahlungen sind erlaubt.")
    def geld(value):
        try:
            d = Decimal(str(value).strip().replace(",", "."))
            if not d.is_finite() or d != d.quantize(Decimal("0.01")):
                raise ValueError
            return d
        except (InvalidOperation, ValueError, TypeError):
            raise ValueError("Bitte einen g\u00fcltigen Betrag mit maximal zwei Nachkommastellen eingeben.") from None
    normal = []
    total = Decimal(0)
    ids = set()
    for row in eintraege:
        if not isinstance(row, dict):
            raise ValueError("Ung\u00fcltige Anzahlung.")
        datum = belegdatum(row.get("datum"))
        betrag = geld(row.get("betrag"))
        text = str(row.get("vermerk") or "").strip()
        methode = str(row.get("methode") or "").strip()
        bezeichnung = str(row.get("bezeichnung") or "").strip()
        if len(bezeichnung) > 80 or any(ord(c) < 32 for c in bezeichnung):
            raise ValueError("Bitte eine kurze einzeilige Zahlungsbezeichnung eingeben.")
        if len(methode) > 40 or any(ord(c) < 32 for c in methode + text):
            raise ValueError("Bitte Zahlungsart und Referenz als kurze einzeilige Angaben erfassen.")
        if datum is None or datum > datetime.now().date() or betrag <= 0 or len(text) > 160:
            raise ValueError("Anzahlungen ben\u00f6tigen ein bereits vergangenes oder heutiges Datum, einen positiven Betrag und einen kurzen Vermerk.")
        ident = row.get("id")
        quittung = row.get("quittung_anlegen", False)
        if not isinstance(quittung, bool):
            raise ValueError("Ungültige Quittungsauswahl.")
        if ident is not None:
            if (not isinstance(ident, str) or len(ident) != 32
                    or any(c not in "0123456789abcdef" for c in ident) or ident in ids):
                raise ValueError("Ungültige oder doppelte Anzahlungs-ID.")
            ids.add(ident)
        if quittung and not ident:
            raise ValueError("Für eine Anzahlungsquittung fehlt die Zahlungs-ID.")
        normal.append({"datum": datum.strftime("%d.%m.%Y"), "betrag": f"{betrag:.2f}", "vermerk": text,
                       **({"methode": methode} if methode else {}),
                       **({"bezeichnung": bezeichnung} if bezeichnung else {}),
                       **({"id": ident} if ident else {}),
                       **({"quittung_anlegen": True} if quittung else {})})
        total += betrag
    # A received payment can exceed the current invoice: this is a credit,
    # not a taxable reduction. Keep exact recorded cents and never refund automatically.
    geld(brutto)
    if total > Decimal("999999999999.99"):
        raise ValueError("Die erfasste Zahlungssumme ist zu gro\u00df.")
    return normal, float(total)


def zahlungssaldo(brutto, bezahlt):
    """Signed balance for bookkeeping; positive display amount for a credit."""
    from decimal import Decimal
    saldo = (Decimal(str(brutto or 0)) - Decimal(str(bezahlt or 0))).quantize(Decimal("0.01"))
    return ("R\u00fcckzahlung f\u00e4llig" if saldo < 0 else "Offen", abs(saldo))


def rueckzahlungsbetrag(rec):
    """Only final outgoing invoices with explicit received deposits."""
    from decimal import Decimal
    from core.entwurfsablage import ist_entwurf, hat_signatur
    if (rec.get("typ") != "Rechnung" or ist_eingang(rec) or ist_entwurf(rec)
            or hat_signatur(rec) or rec.get("status") in ("storniert", "abgebrochen")
            or rec.get("bon_only") or not rec.get("anzahlungen")):
        return Decimal("0.00")
    _, paid = anzahlungen_pruefen(rec["anzahlungen"], rec.get("gesamtbetrag", 0))
    paid = Decimal(str(paid))
    gross = Decimal(str(rec.get("gesamtbetrag", 0)))
    # A legacy aggregate must never be treated as an additional deposit.
    if Decimal(str(rec.get("bezahlter_betrag", 0))) != paid or gross < 0:
        return Decimal("0.00")
    return max(Decimal("0.00"), (paid - gross).quantize(Decimal("0.01")))


def rueckzahlungsstaende(records):
    """Read-only live settlement projection; never alter issued records/PDFs.

    Value: (status, outstanding cents as Decimal, linked active child ID, due).
    An absent, cancelled or inconsistent refund never counts as a payout.
    """
    from decimal import Decimal, InvalidOperation
    from core.beleg_hierarchie import gleiche_firma, firmenindex
    from core.entwurfsablage import ist_entwurf
    records = tuple(records)
    children = {}
    for rec in records:
        if ref := rec.get("rueckzahlung_fuer_id"):
            children.setdefault(ref, []).append(rec)
    result = {}
    index = None
    for rec in records:
        ident = rec.get("id")
        if (not ident or rec.get("typ") != "Rechnung" or not rec.get("anzahlungen")
                or rec.get("status") in ("storniert", "abgebrochen") or ist_entwurf(rec)
                or ist_eingang(rec)):
            continue
        try:
            gross = Decimal(str(rec.get("gesamtbetrag", 0)))
            paid = Decimal(str(rec.get("bezahlter_betrag", 0)))
            if not gross.is_finite() or not paid.is_finite():
                continue
            amount = (paid - gross).quantize(Decimal("0.01"))
            if amount <= 0:
                continue
        except (InvalidOperation, ValueError, TypeError):
            continue
        try:
            valid = rueckzahlungsbetrag(rec) == amount
        except (ValueError, InvalidOperation, TypeError):
            valid = False
        linked = []
        if children.get(ident):
            if index is None:
                index = firmenindex()
            linked = [r for r in children[ident] if gleiche_firma(rec, r, index)]
        active = [r for r in linked if r.get("status") not in ("storniert", "abgebrochen")
                  and not ist_entwurf(r)]
        # A cancelled child with an earlier payout is not evidence that the
        # payout was reversed. Require a manual review instead of guessing.
        cancelled_paid = any(r.get("bezahlter_betrag") and r not in active for r in linked)
        if not valid or cancelled_paid or len(active) > 1:
            result[ident] = ("rueckzahlung_pruefen", amount, None, None)
            continue
        if not active:
            result[ident] = ("rueckzahlung_offen", amount, None, None)
            continue
        child = active[0]
        child_id = child.get("id")
        try:
            total = Decimal(str(child.get("gesamtbetrag")))
            settled = Decimal(str(child.get("bezahlter_betrag", 0)))
            matches = (child_id and child.get("typ") == "Rechnung" and ist_eingang(child)
                       and child.get("buchungsart") == "rueckzahlung"
                       and total == amount and settled.is_finite()
                       and 0 <= settled <= amount and settled == settled.quantize(Decimal("0.01")))
            if not matches or (child.get("status") == "bezahlt") != (settled == amount):
                raise ValueError
        except (InvalidOperation, ValueError, TypeError):
            result[ident] = ("rueckzahlung_pruefen", amount, None, None)
            continue
        remaining = amount - settled
        result[ident] = ("rueckgezahlt" if not remaining else
                         "rueckzahlung_teilweise" if settled else "rueckzahlung_offen",
                         remaining, child_id, child.get("faellig"))
    return result


def zahlungsziele(rechnungen, records):
    """Route payment-only actions from a refund source to its exact liability."""
    sources = tuple(rechnungen)
    if not any(r.get("anzahlungen") or r.get("rueckzahlung_fuer_id") for r in sources):
        return list(sources), False
    records = tuple(records)
    staende = rueckzahlungsstaende(records)
    by_id = {}
    for r in records:
        if ident := r.get("id"):
            by_id[ident] = r if ident not in by_id else None
    targets, seen = [], set()
    for r in sources:
        ident = r.get("id")
        stand = staende.get(ident)
        if stand is not None:
            target = by_id.get(stand[2])
            if target is None or stand[0] == "rueckzahlung_pruefen":
                return [], True
        elif r.get("rueckzahlung_fuer_id"):
            target = by_id.get(ident)
            link = staende.get(r["rueckzahlung_fuer_id"])
            if target is not r or not link or link[2] != ident:
                return [], True
        else:
            target = r
        key = target.get("id") or id(target)
        if key not in seen:
            seen.add(key)
            targets.append(target)
    return targets, False


def hat_rueckzahlungsbeleg(original, records):
    from core.beleg_hierarchie import gleiche_firma, firmenindex
    ident = original.get("id")
    if not ident:
        return False
    kandidaten = [r for r in records if r.get("rueckzahlung_fuer_id") == ident]
    if not kandidaten:
        return False
    index = firmenindex()
    return any(gleiche_firma(original, r, index) for r in kandidaten)


def rueckzahlung_storno_gesperrt(original, records):
    if original.get("rueckzahlung_fuer_id"):
        return True
    return (hat_rueckzahlungsbeleg(original, records) or
            (bool(original.get("anzahlungen")) and bool(rueckzahlungsstaende(records).get(original.get("id")))))


def zahlungsquittung(rechnung, betrag, nummer, *, issuer="", eintraege=(), auszahlung=False):
    """Receipt for an already recorded payment, not a second sale or payout."""
    from decimal import Decimal
    amount = Decimal(str(betrag)).quantize(Decimal("0.01"))
    if not amount.is_finite() or amount <= 0:
        raise ValueError("Quittung erfordert einen positiven Zahlungsbetrag.")
    source = rechnung.get("rechnungsnummer") or ""
    if not source:
        raise ValueError("Quittung erfordert eine Bezugsrechnung.")
    if auszahlung and not rechnung.get("rueckzahlung_fuer_id"):
        raise ValueError("Auszahlungsquittung erfordert eine Rückzahlung.")
    now = datetime.now()
    rows = tuple(eintraege)
    if rows and sum(Decimal(str(r["betrag"])) for r in rows) > amount:
        raise ValueError("Quittierte Anzahlungen übersteigen den Nachweis.")
    details = []
    items = []
    for row in rows:
        label = row.get("bezeichnung") or "Anzahlung"
        beschreibung = " | ".join(x for x in (
            "Erhalten am " + row["datum"],
            row.get("methode") or "",
            ("Referenz: " + row["vermerk"]) if row.get("vermerk") else "") if x)
        details.append(f"{label}: {row['betrag']} EUR ({beschreibung})")
        items.append({"name": label, "beschreibung": beschreibung,
                      "menge": 1, "preis": float(row["betrag"]), "mwst": 0.0})
    rest = amount - sum(Decimal(str(r["betrag"])) for r in rows)
    if rest:
        label = ("Auszahlung zu Rückzahlung " if auszahlung else "Zahlung zu Rechnung ") + source
        if auszahlung and rechnung.get("rechnung_fuer"):
            label += " (Rechnung " + rechnung["rechnung_fuer"] + ")"
        details.append(f"{label}: {rest:.2f} EUR")
        items.append({"name": label, "beschreibung": "", "menge": 1,
                      "preis": float(rest), "mwst": 0.0})
    text = ("Erfasste Auszahlung; keine Empfangsbestätigung des Empfängers. " if auszahlung
            else "Erhaltene Zahlung. ") + "; ".join(details)
    record = {
        "id": uuid.uuid4().hex, "rechnungsnummer": nummer, "typ": "Quittung",
        "pdf_titel_override": ("Auszahlungsquittung" if auszahlung else "Anzahlungsquittung" if rows else "Quittung"),
        "quittung_zahlungsnachweis": "auszahlung" if auszahlung else "anzahlung" if rows else "zahlung",
        "quittung_zahlungsdetails": text, "quittung_anzahlung_ids":[r["id"] for r in rows if r.get("id")],
        "quittung_fuer": source, "quittung_fuer_id": rechnung.get("id"),
        "firma_snapshot": deepcopy(rechnung.get("firma_snapshot") or {}),
        "empfaenger": deepcopy(rechnung.get("empfaenger") or {}),
        "bestellnr": rechnung.get("bestellnr"), "items": items,
        "datum": now.strftime("%d.%m.%Y"), "uhrzeit": now.strftime("%H:%M:%S"),
        "faellig": None, "gesamtbetrag": float(amount), "bezahlter_betrag": float(amount),
        "status": "ausgestellt", "mahnstufe": 0, "mahnungen": [], "pdf_pfad": None,
        "zahlung": None, "footer_notes": "", "pdf_preise": True,
        "beleg_richtung": "eingang" if auszahlung else "ausgang",
    }
    if rechnung.get("unternehmen_profil"):
        record["unternehmen_profil"] = rechnung["unternehmen_profil"]
    if issuer:
        record["ersteller"] = record["bearbeiter"] = issuer
    return record


def anzahlungsquittungen_fuer(rechnung, records, nummer_erzeugen, issuer=""):
    """Build requested per-deposit receipts only for a finalized invoice."""
    from decimal import Decimal
    from core.entwurfsablage import ist_entwurf
    from core.beleg_hierarchie import gleiche_firma, firmenindex
    from application.beleg_batch_nummern import freie_stapelnummer
    from types import SimpleNamespace
    if (rechnung.get("typ") != "Rechnung" or ist_eingang(rechnung) or ist_entwurf(rechnung)
            or rechnung.get("status") in ("storniert", "abgebrochen") or not rechnung.get("anzahlungen")):
        return []
    normal, paid = anzahlungen_pruefen(rechnung["anzahlungen"], rechnung.get("gesamtbetrag",0))
    requested = [r for r in normal if r.get("quittung_anlegen")]
    if not requested:
        return []
    if Decimal(str(paid)) != Decimal(str(rechnung.get("bezahlter_betrag",0))):
        raise ValueError("Anzahlungen stimmen nicht mit dem Zahlungsstand überein.")
    index = firmenindex()
    occupied = [r for r in records if r.get("typ") == "Quittung"
                and r.get("quittung_fuer") == rechnung.get("rechnungsnummer")
                and gleiche_firma(rechnung,r,index)]
    done = {ident for q in occupied for ident in q.get("quittung_anzahlung_ids") or []}
    needed = [row for row in requested if row["id"] not in done]
    if needed and any(not q.get("quittung_anzahlung_ids") for q in occupied):
        raise ValueError("Es existieren bereits nicht einzeln zugeordnete Zahlungsquittungen. Bitte zuerst klären.")
    # All receipts remain part of the same invoice transaction.
    result = []
    for row in needed:
        nr = freie_stapelnummer(SimpleNamespace(eintraege=lambda: [*records,rechnung,*result]),
                                nummer_erzeugen("Quittung"))
        result.append(zahlungsquittung(rechnung,row["betrag"],nr,issuer=issuer,eintraege=[row]))
    return result


def rueckzahlungsbeleg(original, nummer):
    """Internal, payable creditor-side settlement; not a supplier tax invoice."""
    amount = rueckzahlungsbetrag(original)
    if amount <= 0 or not original.get("id") or not original.get("rechnungsnummer"):
        raise ValueError("Keine zulässige Rückzahlung.")
    source = original["rechnungsnummer"]
    today = datetime.now()
    note = ("Interner Rückzahlungsbeleg zu Rechnung " + source +
            ". Keine vom Zahlungsempfänger ausgestellte Rechnung; keine Vorsteuer. "
            "Dieser Beleg ist keine Auszahlungsbestätigung.")
    record = {
        "id": uuid.uuid4().hex, "typ": "Rechnung", "rechnungsnummer": nummer,
        "beleg_richtung": "eingang", "buchungsart": "rueckzahlung",
        "rueckzahlung_fuer_id": original["id"], "rechnung_fuer": source,
        "firma_snapshot": deepcopy(original.get("firma_snapshot") or {}),
        "empfaenger": deepcopy(original.get("empfaenger") or {}),
        "items": [{"name": "Rückzahlung zu Rechnung " + source, "beschreibung": "",
                   "menge": 1, "preis": float(amount), "mwst": 0.0}],
        "gesamtbetrag": float(amount), "bezahlter_betrag": 0.0,
        "status": "zu bezahlen", "datum": today.strftime("%d.%m.%Y"),
        "uhrzeit": today.strftime("%H:%M:%S"), "faellig": today.strftime("%d.%m.%Y"),
        "kostenkategorie": "Rückzahlung", "zahlung": None, "skonto": None,
        "bemerkung": note, "footer_notes": note, "pdf_pfad": None,
        "mahnungen": [], "mahnstufe": 0, "pdf_preise": True,
    }
    for key in ("unternehmen_profil", "ersteller", "bearbeiter"):
        if key in original:
            record[key] = deepcopy(original[key])
    return record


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
    return (ist_finanzbeleg(rec) and not rec.get("rueckzahlung_fuer_id")
            and not ist_sammelbeleg(rec) and not rec.get("entwurf")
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
    return (-abs(betrag) if betrag else 0.0) if ist_eingang(rec) else betrag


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
        if key in ("tse","kasse") or key.startswith(("reportlab_", "original_pdf", "native_pdf", "tse_")):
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
