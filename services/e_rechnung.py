
"""Structured invoice import and export (UBL 2.1 and UN/CEFACT CII)."""
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
import re

from lxml import etree
from core.berechnung import primary_konto

UBL = "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
UBL_CREDIT = UBL.replace("Invoice", "CreditNote")
CBC = "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"
CAC = CBC.replace("Basic", "Aggregate")
RSM = "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"
RAM = "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"
UDT = "urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100"
XRECHNUNG = "urn:cen.eu:en16931:2017#compliant#urn:xeinkauf.de:kosit:xrechnung_3.0"
PROCESS = "urn:fdc:peppol.eu:2017:poacc:billing:01:1.0"
EN16931 = "urn:cen.eu:en16931:2017"
CENT = Decimal(".01")
MAX_XML = 10 * 1024 * 1024
UNITS = {"Stück": "C62", "Stk": "C62", "Stk.": "C62", "Std.": "HUR",
         "Stunden": "HUR", "kg": "KGM", "g": "GRM", "m": "MTR", "l": "LTR",
         "Tag": "DAY", "Pauschal": "LS"}


def _decimal(value):
    try:
        value = Decimal(str(value if value not in ("", None) else 0))
    except InvalidOperation as exc:
        raise ValueError("Ungültiger Rechnungsbetrag.") from exc
    if not value.is_finite() or abs(value) > Decimal("1e14"):
        raise ValueError("Ungültiger Rechnungsbetrag.")
    return value


def _money(value):
    return _decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def _date(value):
    for pattern in ("%d.%m.%Y", "%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(str(value), pattern).date().isoformat()
        except ValueError:
            pass
    raise ValueError(f"Ungültiges Rechnungsdatum: {value or 'fehlt'}")


def _country(value):
    code = str(value or "DE").strip().upper()
    return {"DEUTSCHLAND": "DE", "GERMANY": "DE", "ÖSTERREICH": "AT",
            "SCHWEIZ": "CH", "NIEDERLANDE": "NL", "FRANKREICH": "FR"}.get(code, code)


def parteidaten(data, *, standardland="DE"):
    street = str(data.get("strasse") or data.get("street") or "").strip()
    postal = str(data.get("plz") or "").strip()
    city = str(data.get("ort") or "").strip()
    country = data.get("land") or data.get("country_code")
    address = data.get("adresse_zeilen") or data.get("adresse") or []
    if isinstance(address, str):
        address = [address]
    address = [line.strip() for entry in address for line in str(entry or "").splitlines()
               if line.strip()]
    if not street and address:
        street = address[0]
    for index, line in enumerate(address[1:], 1):
        match = re.fullmatch(r"(?:(?P<country>[A-Z]{2})-)?(?P<postal>\d{3,10})\s+(?P<city>.+)", line)
        if match:
            postal = postal or match["postal"]
            city = city or match["city"]
            country = country or match["country"]
            if not country and index + 1 < len(address):
                country = address[-1]
            break
    return dict(name=str(data.get("name") or "").strip(), street=street, postal=postal, city=city,
                country=_country(country) if country else standardland, email=str(data.get("email") or "").strip(),
                phone=str(data.get("telefon") or "").strip(), contact=str(data.get("kontakt") or "").strip(),
                vat=str(data.get("ustid") or data.get("ust_id") or "").strip().removeprefix("USt-IdNr. "),
                tax=str(data.get("steuernummer") or "").strip())


_ADDRESS_FIELDS = ("street", "postal", "city", "country")
_EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_VAT_RE = re.compile(r"[A-Z]{2}[A-Z0-9]{5,14}")


def _vat(value):
    normalized = re.sub(r"^\s*USt[\s-]*Id(?:Nr)?\s*[.:]*\s*", "", value, flags=re.I)
    normalized = re.sub(r"\s+", "", normalized).upper()
    if normalized.startswith("DE"):
        return normalized if re.fullmatch(r"DE[0-9]{9}", normalized) else ""
    return normalized if _VAT_RE.fullmatch(normalized) and re.search(r"[0-9]", normalized[2:]) else ""


def _profilwert(data, *keys):
    custom = data.get("formular_werte")
    for source in (data, custom if isinstance(custom, dict) else {}):
        for key in keys:
            if value := str(source.get(key) or "").strip():
                return value
    return ""


def _partei_mit_profil(snapshot, profile):
    saved = parteidaten(snapshot, standardland="")
    current = parteidaten(profile, standardland="")
    current["tax"] = _profilwert(profile, "steuernummer")
    if not all(saved[k] for k in _ADDRESS_FIELDS[:3]) and all(current[k] for k in _ADDRESS_FIELDS[:3]):
        # Keep the address together when an incomplete snapshot needs a replacement.
        saved.update({key: current[key] for key in _ADDRESS_FIELDS})
    result = {key: saved[key] or current[key] for key in saved}
    if not _EMAIL_RE.fullmatch(saved["email"]) and _EMAIL_RE.fullmatch(current["email"]):
        result["email"] = current["email"]
    if not _vat(saved["vat"]) and _vat(current["vat"]):
        result["vat"] = current["vat"]
    result["country"] = result["country"] or "DE"
    return result


def export_vorbelegung(record, profiles, customers):
    """Use the invoice snapshot first and fill gaps from its linked profiles."""
    from core.firmen_snapshot import beleg_profilname, firmenprofil_index

    snapshot = record.get("firma_snapshot") or {}
    profile_name = beleg_profilname(record, firmenprofil_index(profiles))
    profile = next((p for p in profiles if profile_name and p.get("profil_name") == profile_name), {})
    recipient = record.get("empfaenger") or {}
    number = str(recipient.get("kundennr") or recipient.get("objekt_id") or "").strip()
    matches = [customer for customer in customers
               if number and recipient.get("quelle", "kunden") == "kunden"
               and str(customer.get("kundennr") or "").strip() == number
               and (not customer.get("unternehmen_profil")
                    or customer.get("unternehmen_profil") == profile_name
                    or customer.get("unternehmensuebergreifend"))]
    customer = matches[0] if len(matches) == 1 else {}
    seller = _partei_mit_profil(snapshot, profile)
    buyer = _partei_mit_profil(recipient, customer)
    defaults = {**{"seller_" + key: value for key, value in seller.items()},
                **{"buyer_" + key: value for key, value in buyer.items()}}
    defaults.update(leistungswerte(record))
    saved_ref = _profilwert(record, "kaeuferreferenz")
    if not saved_ref and "kaeuferreferenz" not in record:
        saved_ref = _profilwert(record.get("e_rechnung_import") or {}, "kaeuferreferenz")
    customer_ref = kaeuferreferenz_aus_profil(customer)
    defaults["referenz"] = ((customer_ref or saved_ref) if record.get("kaeuferreferenz_automatisch")
                            else (saved_ref or customer_ref))
    category = (_profilwert(record, "nullsteuer") or _profilwert(profile, "nullsteuer")).upper()
    defaults["nullsteuer"] = category if category in ("Z", "E") else ""
    defaults["befreiungsgrund"] = (_profilwert(record, "befreiungsgrund")
                                    or _profilwert(profile, "befreiungsgrund"))
    company = dict(snapshot or profile)
    for key in ("konten", "iban"):
        if not company.get(key) and profile.get(key):
            company[key] = profile[key]
    return company, defaults


def _export_parteien(record, company, options, xrechnung):
    parties = {"seller": parteidaten(company), "buyer": parteidaten(record.get("empfaenger") or {})}
    missing = {}
    for prefix, label in (("seller", "Aussteller"), ("buyer", "Empfänger")):
        party = parties[prefix]
        for key in party:
            party[key] = str(options.get(prefix + "_" + key, party[key]) or "").strip()
        party["country"] = _country(party["country"]) if party["country"] else ""
        for key, field_label in (("name", "Name"), ("street", "Straße und Hausnummer"),
                                 ("postal", "Postleitzahl"), ("city", "Ort")):
            if not party[key]:
                missing[prefix + "_" + key] = f"{field_label} ({label})"
        if not re.fullmatch("[A-Z]{2}", party["country"]):
            missing[prefix + "_country"] = f"ISO-Ländercode ({label})"
        if not _EMAIL_RE.fullmatch(party["email"]):
            if xrechnung:
                missing[prefix + "_email"] = f"E-Mail-Adresse ({label})"
            else:
                party["email"] = ""
    seller = parties["seller"]
    seller["vat"] = _vat(seller["vat"])
    if not (seller["vat"] or seller["tax"]):
        missing["seller_vat"] = "USt-IdNr. oder Steuernummer des Ausstellers"
    reference = str(options.get("referenz") or record.get("kaeuferreferenz") or "").strip()
    if xrechnung:
        if not reference:
            missing["referenz"] = "Käuferreferenz (z. B. Leitweg-ID)"
        if not seller["contact"]:
            missing["seller_contact"] = "Ansprechperson des Ausstellers"
        if not seller["phone"]:
            missing["seller_phone"] = "Telefonnummer des Ausstellers"
    return seller, parties["buyer"], reference, missing


def _positionen(record):
    return [item for item in record.get("items") or []
            if not (item.get("ist_text") or item.get("freitext")
                    or item.get("text") == "Freitext"
                    or (item.get("leerzeile")
                        and not float(item.get("preis", 0) or 0)))]


def kaeuferreferenz_aus_profil(customer):
    return _profilwert(customer, "kaeuferreferenz", "leitweg_id", "leitwegid")


LEISTUNGSFELDER = {
    "leistungsdatum": "Liefer- oder Leistungsdatum",
    "leistungszeitraum_von": "Leistungszeitraum von",
    "leistungszeitraum_bis": "Leistungszeitraum bis",
    "lieferland": "Land der Lieferung oder Leistung (z. B. DE)",
}


def leistungswerte(record):
    imported = record.get("e_rechnung_import") or {}
    delivery = record.get("lieferung") or {}
    values = {}
    for key in LEISTUNGSFELDER:
        value = _profilwert(record, key) or imported.get(key) or delivery.get(key)
        if not value and key == "leistungsdatum":
            value = _profilwert(record, "lieferdatum") or delivery.get("lieferdatum")
        values[key] = str(record.get(key, value) or "").strip()
    return values


def _leistungsangaben(record, options, *, erforderlich):
    values = {key: str(options.get(key, value) or "").strip()
              for key, value in leistungswerte(record).items()}
    missing = {}
    date_key = "leistungsdatum"
    period = ("leistungszeitraum_von", "leistungszeitraum_bis")
    if values[date_key]:
        keys = (date_key,)
        for key in period:
            values[key] = ""
    elif any(values[key] for key in period):
        keys = period
    else:
        keys = ()
        if erforderlich:
            missing["leistungsmodus"] = "Lieferung oder Leistung"
    for key in keys:
        try:
            values[key] = _date(values[key])
        except ValueError:
            missing[key] = LEISTUNGSFELDER[key]
    if values["lieferland"]:
        values["lieferland"] = _country(values["lieferland"])
        if not re.fullmatch("[A-Z]{2}", values["lieferland"]):
            missing["lieferland"] = LEISTUNGSFELDER["lieferland"]
    elif keys == period and erforderlich:
        missing["lieferland"] = LEISTUNGSFELDER["lieferland"]
    if keys == period and not any(key in missing for key in period):
        start, end = period
        if values[start] > values[end]:
            missing[end] = LEISTUNGSFELDER[end] + " (ab Beginn)"
    return values, missing


def fehlende_leistungsangaben(record):
    """Check a supplied date or period without requiring one on every invoice."""
    _, missing = _leistungsangaben(record, {}, erforderlich=False)
    return missing


def offene_exportfelder(record, company, *, xrechnung, angaben):
    _, _, _, missing = _export_parteien(record, company, angaben, xrechnung)
    _, leistung_fehlt = _leistungsangaben(record, angaben, erforderlich=not xrechnung)
    missing.update(leistung_fehlt)
    kategorien = set()
    for item in _positionen(record):
        try:
            rate = _decimal(item.get("mwst"))
        except ValueError:
            continue  # Der Export meldet fehlerhafte Positionswerte.
        if not rate:
            kategorien.add(str(item.get("ust_kategorie") or angaben.get("nullsteuer") or ""))
    if "" in kategorien:
        missing["nullsteuer"] = "Steuerkategorie für 0 %"
    if "E" in kategorien and not angaben.get("befreiungsgrund"):
        missing["befreiungsgrund"] = "Grund der Steuerbefreiung"
    return missing


def rechnungsdaten(record, company, *, xrechnung, angaben=None):
    from core.sammelrechnung import ist_sammelbeleg
    if ist_sammelbeleg(record):raise ValueError("Sammelbeleg ist keine zusätzliche E-Rechnung; bitte Originalrechnungen verwenden.")
    if (record.get("typ") != "Rechnung" or record.get("beleg_richtung") == "eingang"
            or record.get("buchungsart") == "betriebsausgabe"):
        raise ValueError("Nur eigene Ausgangsrechnungen können als E-Rechnung ausgegeben werden.")
    if record.get("entwurf") or record.get("status") in ("entwurf", "storniert", "abgebrochen"):
        raise ValueError("Bitte eine ausgestellte, aktive Rechnung auswählen.")
    options = angaben or {}
    seller, buyer, ref, missing = _export_parteien(record, company, options, xrechnung)
    leistung, leistung_fehlt = _leistungsangaben(record, options, erforderlich=not xrechnung)
    if "leistungsmodus" in leistung_fehlt:
        raise ValueError("Für ZUGFeRD bitte ein Liefer- oder Leistungsdatum oder einen Leistungszeitraum angeben.")
    missing.update(leistung_fehlt)
    if missing:
        raise ValueError("Bitte ergänzen:\n• " + "\n• ".join(missing.values()))

    lines = []
    bases = defaultdict(Decimal)
    erfasstes_brutto = Decimal(0)
    for item in _positionen(record):
        qty = _decimal(item.get("menge"))
        rate = _decimal(item.get("mwst"))
        name = str(item.get("name") or "").strip()
        if not name or not qty or not 0 <= rate <= 100:
            raise ValueError("Jede Position braucht eine Bezeichnung, Menge und einen gültigen Steuersatz.")
        cat = str(item.get("ust_kategorie") or ("S" if rate else options.get("nullsteuer") or ""))
        if cat not in ("S", "Z", "E") or bool(rate) != (cat == "S"):
            raise ValueError("Für 0-%-Positionen bitte Nullsteuersatz oder Steuerbefreiung auswählen. Andere Steuerkategorien werden derzeit nicht ausgegeben.")
        if cat == "E" and not options.get("befreiungsgrund"):
            raise ValueError("Für steuerbefreite Positionen fehlt der Befreiungsgrund.")
        bruttopreis = _decimal(item.get("preis"))
        erfasstes_brutto += qty * bruttopreis
        price = bruttopreis / (1 + rate / 100)
        if price < 0:
            qty, price = -qty, -price
        net = _money(qty * price)
        bases[(cat, rate)] += net
        unit = item.get("einheit") or "Stück"
        lines.append(dict(name=name, qty=qty, unit=UNITS.get(unit, unit if re.fullmatch(r"[A-Z0-9]{2,3}", unit) else "C62"),
                          price=price, net=net, rate=rate, cat=cat,
                          description=str(item.get("beschreibung") or "").strip()))
    if not lines:
        raise ValueError("Die Rechnung enthält keine exportierbaren Positionen.")
    taxes = [(cat, rate, base, _money(base * rate / 100)) for (cat, rate), base in bases.items()]
    net = sum(line["net"] for line in lines)
    vat = sum(tax[3] for tax in taxes)
    gross = net + vat
    zielbetrag = (_money(record["gesamtbetrag"]) if record.get("gesamtbetrag") is not None
                  else _money(erfasstes_brutto))
    if zielbetrag not in (gross, _money(erfasstes_brutto)):
        raise ValueError("Der gespeicherte Bruttobetrag stimmt nicht mit den Positionen und Steuerbeträgen der E-Rechnung überein.")
    rundung = zielbetrag - gross
    paid = _money(record.get("bezahlter_betrag"))
    due = gross - paid + rundung
    due_date = _date(record["faellig"]) if record.get("faellig") else ""
    if due > 0 and not due_date:
        raise ValueError("Bei einem offenen Betrag fehlt das Fälligkeitsdatum.")
    payment = record.get("zahlung") or {}
    methods = payment.get("methoden") or []
    account = primary_konto(payment, company) or {}
    iban = "".join(str(account.get("iban") or "").upper().split())
    if "Überweisung" in methods or (not methods and iban):
        if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", iban):
            raise ValueError("Für Überweisung fehlt eine vollständige IBAN.")
        method = "58"
    else:
        if any("lastschrift" in method.casefold() for method in methods):
            raise ValueError("SEPA-Lastschrift mit Mandatsdaten wird beim E-Rechnungsexport derzeit nicht unterstützt.")
        method = {"Bar":"10", "Karte":"48", "EC-Karte":"48", "Kreditkarte":"48",
                  "PayPal":"68"}.get(methods[0] if methods else "", "1")
    number = str(record.get("rechnungsnummer") or "").strip()
    if not number:
        raise ValueError("Die Rechnung hat keine Belegnummer.")
    return dict(number=number, date=_date(record.get("datum")), due_date=due_date, **leistung,
                exemption=options.get("befreiungsgrund", ""),
                currency=record.get("waehrung") or "EUR", ref=ref, seller=seller, buyer=buyer,
                lines=lines, taxes=taxes, net=net, vat=vat, gross=gross, paid=paid, rounding=rundung,
                due=due, method=method, iban=iban if method == "58" else "",
                note=str(record.get("bemerkung") or "").strip())


def _add(parent, namespace, tag, value=None, **attrs):
    node = etree.SubElement(parent, f"{{{namespace}}}{tag}", **attrs)
    if value is not None:
        node.text = format(value, "f") if isinstance(value, Decimal) else str(value)
    return node


def _ubl_party(root, tag, party, seller=False):
    node = _add(_add(root, CAC, tag), CAC, "Party")
    _add(node, CBC, "EndpointID", party["email"], schemeID="EM")
    address = _add(node, CAC, "PostalAddress")
    for key, tag in (("street", "StreetName"), ("city", "CityName"), ("postal", "PostalZone")):
        _add(address, CBC, tag, party[key])
    _add(_add(address, CAC, "Country"), CBC, "IdentificationCode", party["country"])
    if seller:
        for identifier, scheme in ((party["vat"], "VAT"), (party["tax"], "FC")):
            if identifier:
                tax = _add(node, CAC, "PartyTaxScheme")
                _add(tax, CBC, "CompanyID", identifier)
                _add(_add(tax, CAC, "TaxScheme"), CBC, "ID", scheme)
    _add(_add(node, CAC, "PartyLegalEntity"), CBC, "RegistrationName", party["name"])
    if seller:
        contact = _add(node, CAC, "Contact")
        for key, tag in (("contact", "Name"), ("phone", "Telephone"), ("email", "ElectronicMail")):
            _add(contact, CBC, tag, party[key])


def _ubl_category(node, cat, rate, reason=""):
    _add(node, CBC, "ID", cat)
    _add(node, CBC, "Percent", rate)
    if cat == "E" and reason:
        _add(node, CBC, "TaxExemptionReason", reason)
    _add(_add(node, CAC, "TaxScheme"), CBC, "ID", "VAT")


def xrechnung_xml(data):
    root = etree.Element(f"{{{UBL}}}Invoice", nsmap={None: UBL, "cbc": CBC, "cac": CAC})
    curr = {"currencyID": data["currency"]}
    for tag, value in (("CustomizationID", XRECHNUNG), ("ProfileID", PROCESS),
                       ("ID", data["number"]), ("IssueDate", data["date"]),
                       ("DueDate", data["due_date"]), ("InvoiceTypeCode", "380"),
                       ("Note", data["note"]), ("DocumentCurrencyCode", data["currency"]),
                       ("BuyerReference", data["ref"])):
        if value:
            _add(root, CBC, tag, value)
    if data["leistungszeitraum_von"]:
        period = _add(root, CAC, "InvoicePeriod")
        _add(period, CBC, "StartDate", data["leistungszeitraum_von"])
        _add(period, CBC, "EndDate", data["leistungszeitraum_bis"])
    _ubl_party(root, "AccountingSupplierParty", data["seller"], seller=True)
    _ubl_party(root, "AccountingCustomerParty", data["buyer"])
    if data["leistungsdatum"] or data["lieferland"]:
        delivery = _add(root, CAC, "Delivery")
        if data["leistungsdatum"]:
            _add(delivery, CBC, "ActualDeliveryDate", data["leistungsdatum"])
        if data["lieferland"]:
            location = _add(delivery, CAC, "DeliveryLocation")
            country = _add(_add(location, CAC, "Address"), CAC, "Country")
            _add(country, CBC, "IdentificationCode", data["lieferland"])
    payment = _add(root, CAC, "PaymentMeans")
    _add(payment, CBC, "PaymentMeansCode", data["method"])
    if data["iban"]:
        _add(_add(payment, CAC, "PayeeFinancialAccount"), CBC, "ID", data["iban"])
    tax = _add(root, CAC, "TaxTotal")
    _add(tax, CBC, "TaxAmount", data["vat"], **curr)
    for cat, rate, base, vat in data["taxes"]:
        entry = _add(tax, CAC, "TaxSubtotal")
        _add(entry, CBC, "TaxableAmount", base, **curr)
        _add(entry, CBC, "TaxAmount", vat, **curr)
        _ubl_category(_add(entry, CAC, "TaxCategory"), cat, rate, data["exemption"])
    totals = _add(root, CAC, "LegalMonetaryTotal")
    for tag, key in (("LineExtensionAmount", "net"), ("TaxExclusiveAmount", "net"),
                     ("TaxInclusiveAmount", "gross"), ("PrepaidAmount", "paid")):
        _add(totals, CBC, tag, data[key], **curr)
    if data["rounding"]:
        _add(totals, CBC, "PayableRoundingAmount", data["rounding"], **curr)
    _add(totals, CBC, "PayableAmount", data["due"], **curr)
    for index, line in enumerate(data["lines"], 1):
        node = _add(root, CAC, "InvoiceLine")
        _add(node, CBC, "ID", index)
        _add(node, CBC, "InvoicedQuantity", line["qty"], unitCode=line["unit"])
        _add(node, CBC, "LineExtensionAmount", line["net"], **curr)
        item = _add(node, CAC, "Item")
        if line["description"]:
            _add(item, CBC, "Description", line["description"])
        _add(item, CBC, "Name", line["name"])
        _ubl_category(_add(item, CAC, "ClassifiedTaxCategory"), line["cat"], line["rate"])
        _add(_add(node, CAC, "Price"), CBC, "PriceAmount", line["price"], **curr)
    return etree.tostring(root, encoding="UTF-8", xml_declaration=True)


def _cii_date(parent, tag, value):
    _add(_add(parent, RAM, tag), UDT, "DateTimeString", value.replace("-", ""), format="102")


def _cii_party(root, tag, party, seller=False):
    node = _add(root, RAM, tag)
    _add(node, RAM, "Name", party["name"])
    if seller and any(party[k] for k in ("contact", "phone", "email")):
        contact = _add(node, RAM, "DefinedTradeContact")
        if party["contact"]:
            _add(contact, RAM, "PersonName", party["contact"])
        if party["phone"]:
            _add(_add(contact, RAM, "TelephoneUniversalCommunication"), RAM, "CompleteNumber", party["phone"])
        if party["email"]:
            _add(_add(contact, RAM, "EmailURIUniversalCommunication"), RAM, "URIID", party["email"])
    address = _add(node, RAM, "PostalTradeAddress")
    for tag, key in (("PostcodeCode", "postal"), ("LineOne", "street"), ("CityName", "city"), ("CountryID", "country")):
        _add(address, RAM, tag, party[key])
    if party["email"]:
        _add(_add(node, RAM, "URIUniversalCommunication"), RAM, "URIID", party["email"], schemeID="EM")
    if seller:
        for key, scheme in (("vat", "VA"), ("tax", "FC")):
            if party[key]:
                _add(_add(node, RAM, "SpecifiedTaxRegistration"), RAM, "ID", party[key], schemeID=scheme)


def zugferd_xml(data):
    if not (data["leistungsdatum"] or (data["leistungszeitraum_von"] and data["leistungszeitraum_bis"]
                                     and data["lieferland"])):
        raise ValueError("Für ZUGFeRD fehlt das Liefer-/Leistungsdatum oder der Zeitraum mit Lieferland.")
    root = etree.Element(f"{{{RSM}}}CrossIndustryInvoice", nsmap={"rsm":RSM, "ram":RAM, "udt":UDT})
    ctx = _add(root, RSM, "ExchangedDocumentContext")
    _add(_add(ctx, RAM, "GuidelineSpecifiedDocumentContextParameter"), RAM, "ID", EN16931)
    doc = _add(root, RSM, "ExchangedDocument")
    _add(doc, RAM, "ID", data["number"])
    _add(doc, RAM, "TypeCode", "380")
    _cii_date(doc, "IssueDateTime", data["date"])
    if data["note"]:
        _add(_add(doc, RAM, "IncludedNote"), RAM, "Content", data["note"])
    trade = _add(root, RSM, "SupplyChainTradeTransaction")
    for index, line in enumerate(data["lines"], 1):
        node = _add(trade, RAM, "IncludedSupplyChainTradeLineItem")
        _add(_add(node, RAM, "AssociatedDocumentLineDocument"), RAM, "LineID", index)
        product = _add(node, RAM, "SpecifiedTradeProduct")
        _add(product, RAM, "Name", line["name"])
        if line["description"]:
            _add(product, RAM, "Description", line["description"])
        agreement = _add(node, RAM, "SpecifiedLineTradeAgreement")
        _add(_add(agreement, RAM, "NetPriceProductTradePrice"), RAM, "ChargeAmount", line["price"])
        delivery = _add(node, RAM, "SpecifiedLineTradeDelivery")
        _add(delivery, RAM, "BilledQuantity", line["qty"], unitCode=line["unit"])
        settlement = _add(node, RAM, "SpecifiedLineTradeSettlement")
        tax = _add(settlement, RAM, "ApplicableTradeTax")
        _add(tax, RAM, "TypeCode", "VAT")
        _add(tax, RAM, "CategoryCode", line["cat"])
        _add(tax, RAM, "RateApplicablePercent", line["rate"])
        _add(_add(settlement, RAM, "SpecifiedTradeSettlementLineMonetarySummation"),
             RAM, "LineTotalAmount", line["net"])
    agreement = _add(trade, RAM, "ApplicableHeaderTradeAgreement")
    if data["ref"]:
        _add(agreement, RAM, "BuyerReference", data["ref"])
    _cii_party(agreement, "SellerTradeParty", data["seller"], seller=True)
    _cii_party(agreement, "BuyerTradeParty", data["buyer"])
    delivery = _add(trade, RAM, "ApplicableHeaderTradeDelivery")
    if data["lieferland"]:
        ship_to = _add(delivery, RAM, "ShipToTradeParty")
        _add(_add(ship_to, RAM, "PostalTradeAddress"), RAM, "CountryID", data["lieferland"])
    if data["leistungsdatum"]:
        event = _add(delivery, RAM, "ActualDeliverySupplyChainEvent")
        _cii_date(event, "OccurrenceDateTime", data["leistungsdatum"])
    settlement = _add(trade, RAM, "ApplicableHeaderTradeSettlement")
    _add(settlement, RAM, "InvoiceCurrencyCode", data["currency"])
    payment = _add(settlement, RAM, "SpecifiedTradeSettlementPaymentMeans")
    _add(payment, RAM, "TypeCode", data["method"])
    if data["iban"]:
        _add(_add(payment, RAM, "PayeePartyCreditorFinancialAccount"), RAM, "IBANID", data["iban"])
    for category, rate, base, vat in data["taxes"]:
        tax = _add(settlement, RAM, "ApplicableTradeTax")
        _add(tax, RAM, "CalculatedAmount", vat)
        _add(tax, RAM, "TypeCode", "VAT")
        if category == "E":
            _add(tax, RAM, "ExemptionReason", data["exemption"])
        for tag, value in (("BasisAmount", base),
                           ("CategoryCode", category), ("RateApplicablePercent", rate)):
            _add(tax, RAM, tag, value)
    if data["leistungszeitraum_von"]:
        period = _add(settlement, RAM, "BillingSpecifiedPeriod")
        _cii_date(period, "StartDateTime", data["leistungszeitraum_von"])
        _cii_date(period, "EndDateTime", data["leistungszeitraum_bis"])
    if data["due_date"]:
        _cii_date(_add(settlement, RAM, "SpecifiedTradePaymentTerms"), "DueDateDateTime", data["due_date"])
    sums = _add(settlement, RAM, "SpecifiedTradeSettlementHeaderMonetarySummation")
    for tag, key in (("LineTotalAmount", "net"), ("TaxBasisTotalAmount", "net"), ("TaxTotalAmount", "vat")):
        _add(sums, RAM, tag, data[key], **({"currencyID":data["currency"]} if key == "vat" else {}))
    if data["rounding"]:
        _add(sums, RAM, "RoundingAmount", data["rounding"])
    for tag, key in (("GrandTotalAmount", "gross"), ("TotalPrepaidAmount", "paid"),
                     ("DuePayableAmount", "due")):
        _add(sums, RAM, tag, data[key])
    return etree.tostring(root, encoding="UTF-8", xml_declaration=True)


NS = {"cbc": CBC, "cac": CAC, "rsm": RSM, "ram": RAM, "udt": UDT}


def _text(node, path):
    if node is None:
        return ""
    return (node.findtext(path, default="", namespaces=NS) or "").strip()


def _nodes(node, path):
    return [] if node is None else node.findall(path, NS)


def _import_party(node, *, cii):
    if cii:
        base = "ram:PostalTradeAddress/"
        name = _text(node, "ram:Name")
        street = _text(node, base + "ram:LineOne")
        extra = _text(node, base + "ram:LineTwo")
        postal, city = (_text(node, base + k) for k in ("ram:PostcodeCode", "ram:CityName"))
        land = _text(node, base + "ram:CountryID")
        email = _text(node, "ram:DefinedTradeContact/ram:EmailURIUniversalCommunication/ram:URIID")
        telefon = _text(node, "ram:DefinedTradeContact/ram:TelephoneUniversalCommunication/ram:CompleteNumber")
        endpoint = _text(node, "ram:URIUniversalCommunication/ram:URIID")
    else:
        base = "cac:PostalAddress/"
        name = _text(node, "cac:PartyLegalEntity/cbc:RegistrationName") or _text(node, "cac:PartyName/cbc:Name")
        street = _text(node, base + "cbc:StreetName")
        extra = _text(node, base + "cbc:AdditionalStreetName")
        postal, city = (_text(node, base + k) for k in ("cbc:PostalZone", "cbc:CityName"))
        land = _text(node, base + "cac:Country/cbc:IdentificationCode")
        email = _text(node, "cac:Contact/cbc:ElectronicMail")
        telefon = _text(node, "cac:Contact/cbc:Telephone")
        endpoint = _text(node, "cbc:EndpointID")
    return dict(name=name, adresse_zeilen=[part for part in (street, extra, f"{postal} {city}".strip(), land) if part],
                strasse=street, plz=postal, ort=city, land=land,
                email=email or (endpoint if "@" in endpoint else ""), telefon=telefon)


def _import_datum(value):
    return datetime.strptime(_date(value), "%Y-%m-%d").strftime("%d.%m.%Y") if value else ""


def _import_position(name, description, quantity, net, rate, unit, category, *, sign=1):
    qty = _decimal(quantity)
    if not qty or not name:
        return None
    tax = _decimal(rate)
    return dict(name=name, beschreibung=description, menge=float(abs(qty)),
                preis=float(sign * _decimal(net) / abs(qty) * (1 + tax / 100)), mwst=float(tax),
                einheit=next((k for k,v in UNITS.items() if v == unit), unit or "Stück"),
                ust_kategorie=category)


def rechnung_importieren(raw, *, eingebettet=False):
    if len(raw) > MAX_XML:
        raise ValueError("Rechnungs-XML größer als 10 MB.")
    try:
        root = etree.fromstring(raw, etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False))
    except etree.XMLSyntaxError as exc:
        raise ValueError("Das Rechnungs-XML ist ungültig.") from exc
    if root.getroottree().docinfo.doctype:
        raise ValueError("Rechnungs-XML mit Dokumenttypdefinition wird nicht importiert.")
    if root.tag == f"{{{RSM}}}CrossIndustryInvoice":
        trade = root.find("rsm:SupplyChainTradeTransaction", NS)
        agreement = trade.find("ram:ApplicableHeaderTradeAgreement", NS) if trade is not None else None
        seller = _import_party(agreement.find("ram:SellerTradeParty", NS) if agreement is not None else None, cii=True)
        buyer = _import_party(agreement.find("ram:BuyerTradeParty", NS) if agreement is not None else None, cii=True)
        code = _text(root, "rsm:ExchangedDocument/ram:TypeCode")
        sign = -1 if code == "381" else 1
        number = _text(root, "rsm:ExchangedDocument/ram:ID")
        date = _text(root, "rsm:ExchangedDocument/ram:IssueDateTime/udt:DateTimeString")
        note = _text(root, "rsm:ExchangedDocument/ram:IncludedNote/ram:Content")
        profile = _text(root, "rsm:ExchangedDocumentContext/ram:GuidelineSpecifiedDocumentContextParameter/ram:ID")
        settle = "ram:ApplicableHeaderTradeSettlement/"
        delivery = "ram:ApplicableHeaderTradeDelivery/"
        period = settle + "ram:BillingSpecifiedPeriod/"
        service_date = _text(trade, delivery + "ram:ActualDeliverySupplyChainEvent/ram:OccurrenceDateTime/udt:DateTimeString")
        service_start = _text(trade, period + "ram:StartDateTime/udt:DateTimeString")
        service_end = _text(trade, period + "ram:EndDateTime/udt:DateTimeString")
        delivery_country = _text(trade, delivery + "ram:ShipToTradeParty/ram:PostalTradeAddress/ram:CountryID")
        due = _text(trade, settle + "ram:SpecifiedTradePaymentTerms/ram:DueDateDateTime/udt:DateTimeString")
        currency = _text(trade, settle + "ram:InvoiceCurrencyCode")
        sums = settle + "ram:SpecifiedTradeSettlementHeaderMonetarySummation/"
        gross = _text(trade, sums + "ram:GrandTotalAmount")
        rounding = _text(trade, sums + "ram:RoundingAmount")
        prepaid = _text(trade, sums + "ram:TotalPrepaidAmount")
        payable = _text(trade, sums + "ram:DuePayableAmount")
        payment = settle + "ram:SpecifiedTradeSettlementPaymentMeans/"
        means = _text(trade, payment + "ram:TypeCode")
        iban = _text(trade, payment + "ram:PayeePartyCreditorFinancialAccount/ram:IBANID")
        reference = _text(agreement, "ram:BuyerReference")
        lines = []
        for item in _nodes(trade, "ram:IncludedSupplyChainTradeLineItem"):
            qty = item.find("ram:SpecifiedLineTradeDelivery/ram:BilledQuantity", NS)
            tax = "ram:SpecifiedLineTradeSettlement/ram:ApplicableTradeTax/"
            lines.append(_import_position(
                _text(item, "ram:SpecifiedTradeProduct/ram:Name"),
                _text(item, "ram:SpecifiedTradeProduct/ram:Description"),
                qty.text if qty is not None else "", _text(item, "ram:SpecifiedLineTradeSettlement/ram:SpecifiedTradeSettlementLineMonetarySummation/ram:LineTotalAmount"),
                _text(item, tax + "ram:RateApplicablePercent"), qty.get("unitCode") if qty is not None else "",
                _text(item, tax + "ram:CategoryCode"), sign=sign))
        for item in _nodes(trade, settle + "ram:SpecifiedTradeAllowanceCharge"):
            charge = _text(item, "ram:ChargeIndicator/udt:Indicator") in ("true", "1")
            tax = "ram:CategoryTradeTax/"
            lines.append(_import_position(
                _text(item, "ram:Reason") or ("Zuschlag" if charge else "Nachlass"), "",
                1, _text(item, "ram:ActualAmount"), _text(item, tax + "ram:RateApplicablePercent"),
                "C62", _text(item, tax + "ram:CategoryCode"), sign=sign if charge else -sign))
        source = "ZUGFeRD / Factur-X (eingebettetes CII-XML)" if eingebettet else "CII-Rechnungs-XML"
    elif root.tag in (f"{{{UBL}}}Invoice", f"{{{UBL_CREDIT}}}CreditNote"):
        credit = root.tag.endswith("}CreditNote")
        sign = -1 if credit else 1
        seller = _import_party(root.find("cac:AccountingSupplierParty/cac:Party", NS), cii=False)
        buyer = _import_party(root.find("cac:AccountingCustomerParty/cac:Party", NS), cii=False)
        number, date, due, currency, note, reference, profile = (
            _text(root, "cbc:" + key) for key in
            ("ID", "IssueDate", "DueDate", "DocumentCurrencyCode", "Note", "BuyerReference", "CustomizationID"))
        service_date = _text(root, "cac:Delivery/cbc:ActualDeliveryDate")
        service_start = _text(root, "cac:InvoicePeriod/cbc:StartDate")
        service_end = _text(root, "cac:InvoicePeriod/cbc:EndDate")
        delivery_country = _text(root, "cac:Delivery/cac:DeliveryLocation/cac:Address/cac:Country/cbc:IdentificationCode")
        gross = _text(root, "cac:LegalMonetaryTotal/cbc:TaxInclusiveAmount")
        rounding = _text(root, "cac:LegalMonetaryTotal/cbc:PayableRoundingAmount")
        prepaid = _text(root, "cac:LegalMonetaryTotal/cbc:PrepaidAmount")
        payable = _text(root, "cac:LegalMonetaryTotal/cbc:PayableAmount")
        means = _text(root, "cac:PaymentMeans/cbc:PaymentMeansCode")
        iban = _text(root, "cac:PaymentMeans/cac:PayeeFinancialAccount/cbc:ID")
        lines = []
        for item in _nodes(root, "cac:CreditNoteLine" if credit else "cac:InvoiceLine"):
            qty = item.find("cbc:CreditedQuantity" if credit else "cbc:InvoicedQuantity", NS)
            tax = "cac:Item/cac:ClassifiedTaxCategory/"
            lines.append(_import_position(_text(item, "cac:Item/cbc:Name"), _text(item, "cac:Item/cbc:Description"),
                qty.text if qty is not None else "", _text(item, "cbc:LineExtensionAmount"),
                _text(item, tax + "cbc:Percent"), qty.get("unitCode") if qty is not None else "",
                _text(item, tax + "cbc:ID"), sign=sign))
        for item in _nodes(root, "cac:AllowanceCharge"):
            charge = _text(item, "cbc:ChargeIndicator") in ("true", "1")
            lines.append(_import_position(
                _text(item, "cbc:AllowanceChargeReason") or ("Zuschlag" if charge else "Nachlass"), "",
                1, _text(item, "cbc:Amount"), _text(item, "cac:TaxCategory/cbc:Percent"),
                "C62", _text(item, "cac:TaxCategory/cbc:ID"), sign=sign if charge else -sign))
        source = "UBL-Rechnungs-XML"
    else:
        raise ValueError("Unbekanntes Rechnungs-XML. Unterstützt werden UBL 2.1 und UN/CEFACT CII.")
    if "xrechnung" in profile.lower() and not eingebettet:
        source = "XRechnung (" + source + ")"
    if not number or not date or not gross or not currency:
        raise ValueError("Im Rechnungs-XML fehlen Nummer, Datum, Währung oder Gesamtsumme.")
    if currency != "EUR":
        raise ValueError(f"Die Sortware-Belegbuchung unterstützt derzeit EUR. Die E-Rechnung enthält {currency}.")
    lines = [line for line in lines if line is not None]
    gross = _money(gross) * sign
    rounding = _money(rounding) * sign
    gesamt = gross + rounding
    paid = _money(prepaid) * sign
    due_amount = gesamt - paid
    if payable and _money(payable) * sign != due_amount:
        raise ValueError(f"Zahlbetrag im Rechnungs-XML ({payable} EUR) widerspricht "
                         f"Bruttobetrag, Vorauszahlung und Rundung ({due_amount:.2f} EUR).")
    notes = [f"Daten aus dem Rechnungs-XML. Brutto {gross:.2f} EUR, Zahlbetrag {due_amount:.2f} EUR. Bitte prüfen."]
    if rounding:
        notes.append(f"Rundungsausgleich {rounding:.2f} EUR. Belegsumme {gesamt:.2f} EUR.")
    if not lines:
        lines = [dict(name="Importierter Gesamtbetrag", menge=1, preis=float(gross), mwst=0)]
        notes.append("Das Profil enthält keine Positionen. Die Steueraufteilung bitte anhand des Originals ergänzen.")
    elif abs(_money(sum(_decimal(l["menge"]) * _decimal(l["preis"]) for l in lines)) - gross) > CENT:
        notes.append("Positionen und Gesamtbetrag weichen ab, etwa durch Belegnachlässe, Zuschläge oder Rundung. Bitte ausgleichen.")
    return dict(text=note, quelle=source, typ="Rechnung", positionen=lines, gesamtbetrag=float(gesamt),
                hinweise=notes, quellnummer=number, datum=_import_datum(date), faellig=_import_datum(due),
                empfaenger=seller, aussteller=seller, kaeufer=buyer,
                e_rechnung={"profil":profile, "waehrung":currency, "kaeuferreferenz":reference,
                            "gesamtbetrag":float(gesamt), "rechnungsbrutto":float(gross),
                            "rundungsbetrag":float(rounding), "vorauszahlung":float(paid),
                            "zahlbetrag":float(due_amount), "zahlungscode":means, "iban":iban,
                            "leistungsdatum":_import_datum(service_date),
                            "leistungszeitraum_von":_import_datum(service_start),
                            "leistungszeitraum_bis":_import_datum(service_end), "lieferland":delivery_country})


def aus_datei(path):
    path = Path(path)
    if path.suffix.lower() == ".xml":
        if path.stat().st_size > MAX_XML:
            raise ValueError("Rechnungs-XML größer als 10 MB.")
        return rechnung_importieren(path.read_bytes())
    if path.suffix.lower() == ".pdf":
        import pymupdf
        with pymupdf.open(path) as pdf:
            for name in pdf.embfile_names():
                info = pdf.embfile_info(name)
                names = (name, info.get("filename", ""), info.get("ufilename", ""))
                if any(Path(value).name.casefold() in ("factur-x.xml", "zugferd-invoice.xml", "xrechnung.xml")
                       for value in names):
                    if info.get("size", 0) > MAX_XML:
                        raise ValueError("Eingebettetes Rechnungs-XML größer als 10 MB.")
                    return rechnung_importieren(pdf.embfile_get(name), eingebettet=True)
    return None


def _sicht_pdf(data):
    """Print from the same data as XML, with all fonts embedded."""
    from functools import partial
    from html import escape
    from io import BytesIO
    from pathlib import Path
    import reportlab
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table

    fonts = Path(reportlab.__file__).parent / "fonts"
    for name, file in (("EInvoice", "Vera.ttf"), ("EInvoiceBold", "VeraBd.ttf")):
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(fonts / file)))
    normal = ParagraphStyle("einvoice", fontName="EInvoice", fontSize=9, leading=12)
    strong = ParagraphStyle("einvoice-bold", parent=normal, fontName="EInvoiceBold")
    title = ParagraphStyle("einvoice-title", parent=strong, fontSize=15, leading=20)
    def para(text, style=normal):
        return Paragraph(escape(str(text)).replace("\n", "<br/>"), style)
    def party(p):
        return "\n".join(filter(None, (p["name"], p["street"], f'{p["postal"]} {p["city"]}',
                                       p["country"], p["vat"] or p["tax"], p["email"])))
    buf = BytesIO()
    document = SimpleDocTemplate(buf, pagesize=A4, initialFontName="EInvoice",
                                 title=f'Rechnung {data["number"]}')
    story = [para(f'Rechnung {data["number"]}', title), Spacer(1, 12),
             Table([[para("Aussteller", strong), para("Empfänger", strong)],
                    [para(party(data["seller"])), para(party(data["buyer"]))]],
                   colWidths=[226, 226], hAlign="LEFT", style=[("FONTNAME", (0,0), (-1,-1), "EInvoice"),
                                                                   ("VALIGN", (0,0), (-1,-1), "TOP")]),
             Spacer(1, 12), para(f'Datum {data["date"]}')]
    if data["leistungsdatum"]:
        story.append(para(f'Liefer-/Leistungsdatum {_import_datum(data["leistungsdatum"])}'))
    elif data["leistungszeitraum_von"]:
        start = _import_datum(data["leistungszeitraum_von"])
        end = _import_datum(data["leistungszeitraum_bis"])
        story.append(para(f"Leistungszeitraum {start} bis {end}"))
    if data["lieferland"]:
        story.append(para(f'Land der Lieferung oder Leistung {data["lieferland"]}'))
    if data["ref"]:
        story.append(para(f'Käuferreferenz {data["ref"]}'))
    if data["note"]:
        story.extend([Spacer(1, 8), para(data["note"])])
    story.append(Spacer(1, 12))
    rows = [[para(x, strong) for x in ("Bezeichnung", "Menge", "Einzelpreis netto", "MwSt.", "Netto")]]
    for line in data["lines"]:
        label = line["name"] + ("\n" + line["description"] if line["description"] else "")
        unit_price = f'{line["price"]:.6f}'.rstrip("0").rstrip(".")
        rows.append([para(label), para(f'{line["qty"]:f} {line["unit"]}'), para(unit_price),
                     para(f'{line["rate"]:f} %'), para(f'{line["net"]:.2f}')])
    story.append(Table(rows, colWidths=[190, 61, 80, 49, 72], repeatRows=1, hAlign="LEFT",
                       style=[("FONTNAME",(0,0),(-1,-1),"EInvoice"), ("VALIGN",(0,0),(-1,-1),"TOP"),
                              ("LINEBELOW",(0,0),(-1,0),.6,colors.HexColor("#444444")),
                              ("LINEBELOW",(0,-1),(-1,-1),.6,colors.HexColor("#444444"))]))
    story.append(Spacer(1, 10))
    for cat, rate, base, tax in data["taxes"]:
        story.append(para(f'MwSt. {rate:f} % auf {base:.2f} {data["currency"]}   {tax:.2f} {data["currency"]}'))
    summen = [("Netto", "net"), ("Brutto", "gross")]
    if data["rounding"]:
        summen.append(("Rundungsausgleich", "rounding"))
    summen.extend((("Bereits bezahlt", "paid"), ("Zahlbetrag", "due")))
    for label, key in summen:
        display = data[key]
        if key == "due" and display < 0:
            label, display = "R\u00fcckzahlung f\u00e4llig", -display
        story.append(para(f'{label} {display:.2f} {data["currency"]}', strong if key == "due" else normal))
    if data["exemption"] and any(tax[0] == "E" for tax in data["taxes"]):
        story.append(para(data["exemption"]))
    if data["due_date"]:
        story.append(para(f'Fällig am {data["due_date"]}'))
    if data["iban"]:
        story.append(para(f'Überweisung · IBAN {data["iban"]}'))
    document.build(story, canvasmaker=partial(Canvas, initialFontName="EInvoice", pdfVersion=(1, 7)))
    return buf.getvalue()


_FX_XMP = """<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description rdf:about="" xmlns:pdfaid="http://www.aiim.org/pdfa/ns/id/">
<pdfaid:part>3</pdfaid:part><pdfaid:conformance>B</pdfaid:conformance>
</rdf:Description>
<rdf:Description rdf:about="" xmlns:fx="urn:factur-x:pdfa:CrossIndustryDocument:invoice:1p0#">
<fx:DocumentType>INVOICE</fx:DocumentType><fx:DocumentFileName>factur-x.xml</fx:DocumentFileName>
<fx:Version>1.0</fx:Version><fx:ConformanceLevel>EN 16931</fx:ConformanceLevel>
</rdf:Description>
<rdf:Description rdf:about="" xmlns:pdfaExtension="http://www.aiim.org/pdfa/ns/extension/"
 xmlns:pdfaSchema="http://www.aiim.org/pdfa/ns/schema#" xmlns:pdfaProperty="http://www.aiim.org/pdfa/ns/property#">
<pdfaExtension:schemas><rdf:Bag><rdf:li rdf:parseType="Resource">
<pdfaSchema:schema>Factur-X PDFA Extension Schema</pdfaSchema:schema>
<pdfaSchema:namespaceURI>urn:factur-x:pdfa:CrossIndustryDocument:invoice:1p0#</pdfaSchema:namespaceURI>
<pdfaSchema:prefix>fx</pdfaSchema:prefix><pdfaSchema:property><rdf:Seq>{properties}</rdf:Seq></pdfaSchema:property>
</rdf:li></rdf:Bag></pdfaExtension:schemas></rdf:Description>
</rdf:RDF></x:xmpmeta><?xpacket end="w"?>"""


def _xmp():
    fields = (("DocumentType", "Type of document"), ("DocumentFileName", "Name of the embedded invoice file"),
              ("Version", "Version of the XML specification"), ("ConformanceLevel", "Conformance level of the XML invoice"))
    props = "".join(
        f'<rdf:li rdf:parseType="Resource"><pdfaProperty:name>{key}</pdfaProperty:name>'
        '<pdfaProperty:valueType>Text</pdfaProperty:valueType><pdfaProperty:category>external</pdfaProperty:category>'
        f'<pdfaProperty:description>{description}</pdfaProperty:description></rdf:li>'
        for key, description in fields)
    return _FX_XMP.format(properties=props)


def _partei_fuer_rechnung(original, daten):
    """Übernimmt die Exportwerte und erhält bereits passende Adresszeilen."""
    result = dict(original)
    bisher = parteidaten(original)
    if any(daten[key] != bisher[key] for key in _ADDRESS_FIELDS):
        result["adresse_zeilen"] = [daten["street"], f'{daten["postal"]} {daten["city"]}']
        if daten["country"] != "DE":
            result["adresse_zeilen"].append(daten["country"])
        result.update(strasse=daten["street"], plz=daten["postal"],
                      ort=daten["city"], land=daten["country"])
    for feld, key in (("name", "name"), ("email", "email"), ("telefon", "phone"),
                      ("kontakt", "contact"), ("ustid", "vat"), ("steuernummer", "tax")):
        if daten[key] != bisher[key]:
            result[feld] = daten[key]
    return result


def zugferd_mit_rechnungsvorlage(record, company, data, render_pdf):
    """Rendert über die normale Belegausgabe mit den Werten des XML-Exports."""
    from tempfile import TemporaryDirectory

    seller = _partei_fuer_rechnung(record.get("firma_snapshot") or company, data["seller"])
    buyer = _partei_fuer_rechnung(record.get("empfaenger") or {}, data["buyer"])
    rechnung = {**record, "firma_snapshot": seller, "empfaenger": buyer,
                "kaeuferreferenz": data["ref"],
                **{key: data[key] for key in LEISTUNGSFELDER}}
    if data["iban"]:
        zahlung = dict(record.get("zahlung") or {})
        konten = list(zahlung.get("konten") or company.get("konten") or [])
        # Das XML bestimmt das Konto, vorhandene Angaben wie BIC bleiben erhalten.
        def iban_von(konto):
            return "".join(str(konto.get("iban") or "").upper().split())

        if not any(iban_von(konto) == data["iban"] for konto in konten):
            fallback = primary_konto(zahlung, company) or {}
            konten.append(fallback if iban_von(fallback) == data["iban"] else {"iban": data["iban"]})
        rechnung["zahlung"] = {**zahlung, "konten": konten, "primaer_iban": data["iban"],
                                "methoden": zahlung.get("methoden") or ["Überweisung"]}

    # Temporäres Ziel ohne offenen Dateihandle für den Windows-PDF-Renderer.
    with TemporaryDirectory(prefix="sortware-zugferd-") as folder:
        path = Path(folder) / "rechnung.pdf"
        render_pdf(rechnung, str(path))
        return zugferd_pdf(data, vorlagen_pdf=path.read_bytes())


def _archivseiten(pdf, vorlagen_pdf):
    """Bewahrt die sichtbaren Seiten mit sRGB-Bildern ohne Quell-PDF-Ressourcen."""
    import pymupdf

    with pymupdf.open(stream=vorlagen_pdf, filetype="pdf") as vorlage:
        if not vorlage.page_count or vorlage.needs_pass:
            raise ValueError("Das Rechnungs-PDF ist leer oder passwortgeschützt.")
        for seite in vorlage:
            rect = seite.rect
            # 300 dpi für A4, mit begrenzter Pixelzahl bei großen Anlagen.
            zoom = min(300 / 72, (12_000_000 / (rect.width * rect.height)) ** .5)
            bild = seite.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom),
                                    colorspace=pymupdf.csRGB, alpha=False)
            ziel = pdf.new_page(width=rect.width, height=rect.height)
            ziel.insert_image(ziel.rect, pixmap=bild, keep_proportion=False)


def zugferd_pdf(data, *, vorlagen_pdf=None):
    from PIL import ImageCms
    import pymupdf

    xml = zugferd_xml(data)
    pdf = (pymupdf.open(stream=_sicht_pdf(data), filetype="pdf")
           if vorlagen_pdf is None else pymupdf.open())
    with pdf:
        if vorlagen_pdf is not None:
            _archivseiten(pdf, vorlagen_pdf)
        pdf.set_metadata({})
        catalog = pdf.pdf_catalog()
        icc = pdf.get_new_xref()
        pdf.update_object(icc, "<< /N 3 >>")
        profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
        pdf.update_stream(icc, profile.tobytes())
        pdf.xref_set_key(catalog, "OutputIntents",
                         f"[<< /Type /OutputIntent /S /GTS_PDFA1 /OutputConditionIdentifier (sRGB) /DestOutputProfile {icc} 0 R >>]")
        stream = pdf.embfile_add("factur-x.xml", xml, filename="factur-x.xml", ufilename="factur-x.xml",
                                 desc="Strukturierte Rechnung")
        pdf.xref_set_key(stream, "Subtype", "/text#2Fxml")
        filespec = pdf.get_new_xref()
        pdf.update_object(filespec, f"""<< /Type /Filespec /F (factur-x.xml) /UF (factur-x.xml)
           /Desc (Structured invoice) /AFRelationship /Alternative /EF << /F {stream} 0 R /UF {stream} 0 R >> >>""")
        pdf.xref_set_key(catalog, "Names/EmbeddedFiles/Names", f"[(factur-x.xml) {filespec} 0 R]")
        pdf.xref_set_key(catalog, "AF", f"[{filespec} 0 R]")
        pdf.set_xml_metadata(_xmp())
        return pdf.tobytes(garbage=4, deflate=True)

