"""Word-Dateien (.docx) als Dokumentvorlagen füllen.

Ein Dokumenttyp kann eine selbst in Word erstellte Vorlage hinterlegt
bekommen (Platzhalter: {{nummer}}, {{empfaenger.name}}, {{item.menge}}
…). Beim Erstellen wird die Vorlage kopiert und gefüllt — dieselbe
gefüllte Datei dient 'In Word öffnen' UND der PDF-Erstellung (über
services.docx2pdf), damit PDF und Word-Dokument identisch sind.

Implementierung: reines zipfile + XML über word/document.xml (sowie
Kopf-/Fußzeilen-Teile) — keine externen Abhängigkeiten. Anpassbar in
Word: alles (Layout, Logo, Tabellen, Stile) — die Software füllt nur
die Platzhalter.

Platzhalter
-----------
Kopf/Meta:  {{typ}} {{titel}} {{nummer}} {{nummer_label}} {{datum}}
            {{faellig}} {{bestellnr}} {{zahlung_zeilen}}
Empfänger:  {{empfaenger.name}} {{empfaenger.adresse}} {{empfaenger.land}}
            {{empfaenger.email}} {{empfaenger.telefon}}
Firma:      {{firma.name}} {{firma.adresse}} {{firma.kontakt}}
            {{firma.ustid}} {{firma.email}} {{firma.telefon}} {{firma.logo}}
Summen:     {{summe_netto}} {{mwst_summe}} {{summe_brutto}}
            {{mwst_zeilen}} {{preise_anzeigen}} {{rabatt.wert}}
            {{rabatt.einheit}}
Lieferung:  {{lieferung.datum}} {{lieferung.methode}}
            {{lieferung.tracking}}
Gutschein: {{gutschein.wert}} {{gutschein.code}}
Abonnement:{{abo.intervall}} {{abo.laufzeit}} {{abo.abrechnung}}
Historie:   {{dokumente}} {{verlauf}} {{abbruch_grund}}
Kasse:      {{kasse.zahlart}} {{kasse.zeitpunkt}} {{kasse.trinkgeld}}
            {{kasse.rueckgeld}} {{kasse.terminal}} {{kasse.gegeben}}
            {{kasse.karte}}
Unterschrift: {{unterschrift}} (nur wenn der Typ eine zeigt)
Items:      Block zwischen den Markern {{items}} … {{/items}}:
            - Kopfzeile(n) ohne Platzhalter bleiben stehen (entfallen,
              wenn keine Items existieren)
            - die Zeile mit {{item.feld}} ist die Schablone und wird je
              Position wiederholt (Tabellenzeilen im Block werden
              pro Position dupliziert)
            - ein einsames {{items}} (ohne {{/items}}) = Liste der
              Positionsnamen als Absätze
Sonstige:   {{bemerkung}} {{global_footer}} {{datum_heute}}
            {{zahlung.qr}}
            {{dokument.bilder}}

Bedingungsblöcke
----------------
{{#feld}} … {{/feld}} zeigt den Inhalt nur, wenn 'feld' nicht leer
ist — z. B. '{{#faellig}}Fällig: {{faellig}}{{/faellig}}' verschwindet
komplett (inkl. Label und Zeilenumbruch), ohne Fälligkeitsdatum. So
bleiben Vorlagen ohne hässliche leere 'Label:'-Reste.

Mehrzeilige Werte (\n) erzeugen echte Zeilenumbrüche (bzw. Absätze).
"""
import copy
import os
import re
import shutil
import zipfile

import lxml.etree as ET

__all__ = ["fuelle_docx", "platzhalter_hilfe"]

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"

# document.xml plus Header/Footer (Word legt Kopf-/Fußzeilen in eigenen
# Teilen ab — Platzhalter dort werden mit gefüllt):
_DOC_TEILE = re.compile(
    r"^word/(document\.xml|header\d*\.xml|footer\d*\.xml)$")

_PLATZHALTER = re.compile(r"\{\{\s*([a-zA-Z_][\w.]*)\s*\}\}")

# Bedingungsblöcke: {{#key}} … {{/key}} — Inhalt nur, wenn 'key' einen
# nicht-leeren Wert hat (leere 'Label:'-Zeilen entfallen komplett).
_COND_AUF = re.compile(r"\{\{\s*#([a-zA-Z_][\w.]*)\s*\}\}")
_COND_ZU = re.compile(r"\{\{\s*/([a-zA-Z_][\w.]*)\s*\}\}")


def platzhalter_hilfe():
    """Liste der unterstützten Platzhalter (für die UI-Hilfe)."""
    return [
        ("{{typ}}", "Dokumenttyp (z. B. 'Rechnung')"),
        ("{{titel}}", "Dokumenttitel (z. B. 'Rechnung')"),
        ("{{nummer}}", "Belegnummer (z. B. 'R-000042')"),
        ("{{nummer_label}}", "Nummern-Bezeichnung (z. B. 'Rechnungs-Nr.')"),
        ("{{datum}}", "Belegdatum"),
        ("{{faellig}}", "Fälligkeitsdatum (leer, wenn keins)"),
        ("{{referenz}}", "Nummer des verknüpften Belegs"),
        ("{{bestellnr}}", "Auftrags-/Bestellnummer (leer, wenn keine)"),
        ("{{zahlung_zeilen}}", "Zahlungsinfos (mehrzeilig, leer wenn keine)"),
        ("{{empfaenger.name}}", "Empfängername"),
        ("{{empfaenger.adresse}}", "Empfängeradresse (mehrzeilig)"),
        ("{{empfaenger.land}}", "Empfängerland (leer, wenn keins)"),
        ("{{empfaenger.email}} / {{empfaenger.telefon}}",
         "Kontaktdaten des Empfängers"),
        ("{{firma.name}}", "Firmenname"),
        ("{{firma.adresse}}", "Firmenadresse (mehrzeilig)"),
        ("{{firma.kontakt}}", "Kontaktzeile (Telefon/E-Mail)"),
        ("{{firma.ustid}}", "USt-IdNr."),
        ("{{firma.email}} / {{firma.telefon}}",
         "E-Mail und Telefonnummer des Betriebs"),
        ("{{firma.logo}}", "Firmenlogo an dieser Stelle einfügen"),
        ("{{zahlung.qr}}", "Girocode für eine Überweisung einfügen"),
        ("{{zahlung.paypal_qr}}", "Separaten PayPal-Zahlungs-QR einfügen"),
        ("{{dokument.bilder}}", "Im Word-Roundtrip eingefügte Bilder"),
        ("{{hotels}} … {{/hotels}}", "Wiederholbarer Hotelblock für beliebig viele Reiseoptionen"),
        ("{{reise.gesamtpreis_anzeige}}", "Reise-Gesamtpreis bzw. bekannter Reisepreis mit Hinweisen auf offene Kosten"),
        ("{{reise.optionenpreise_anzeige}} / {{reiseoptionspreise}}", "Hotelalternative: Reisepreis je Option als Text bzw. als Word-Tabelle"),
        ("{{reise.hinweis_anzeige}} / {{reise.grundlage_anzeige}}", "Berechnungsgrundlage und Hinweis zum Reisepreis"),
        ("{{hotel.nummer}} / {{hotel.name}} / {{hotel.link}}", "Hotelnummer, Name und Link innerhalb des Hotelblocks"),
        ("{{hotel.foto}}", "Hotelfoto als eigener Absatz innerhalb des Hotelblocks"),
        ("{{hotel.details}} / {{hotel.angebot}} / {{hotel.bedingungen}}", "Beschreibung, Angebot und Bedingungen einer Hoteloption"),
        ("{{summe_netto}} / {{mwst_summe}} / {{summe_brutto}}",
         "Netto-, Umsatzsteuer- und Bruttosumme"),
        ("{{summe_bezahlt}} / {{saldo}}", "Bereits bezahlt und verbleibender Saldo"),
        ("{{mwst_zeilen}}", "Steueraufschlüsselung je Steuersatz"),
        ("{{preise_anzeigen}}", "'1', wenn der Beleg Preise zeigt "
                                "(Bedingung für Summenblöcke)"),
        ("{{rabatt.wert}} / {{rabatt.einheit}}",
         "Rabattangabe des Belegs"),
        ("{{firma.iban}} / {{firma.bic}}", "Zahlungskontodaten"),
        ("{{intro_text}}", "Einleitung des Dokumenttyps"),
        ("{{anrede}}", "Anrede aus dem Dokument"),
        ("{{lieferung.datum}} / {{lieferung.methode}} / "
         "{{lieferung.tracking}}", "Lieferdetails"),
        ("{{gutschein.wert}} / {{gutschein.code}}", "Gutscheindaten"),
        ("{{gutschein.barcode}}", "Gutschein-Barcode (Code128, scanbar)"),
        ("{{spende_text}}", "Text der Spendenquittung"),
        ("{{abo.intervall}} / {{abo.laufzeit}} / {{abo.abrechnung}}",
         "Abonnementdaten"),
        ("{{dokumente}}", "Dokumente zur Bestellung, je Zeile ein Eintrag"),
        ("{{verlauf}}", "Verlauf des Auftrags, je Zeile ein Eintrag"),
        ("{{abbruch_grund}}", "Grund für den Abbruch"),
        ("{{unterschrift}}", "Unterschriftszeilen (nur wenn der "
                             "Dokumenttyp eine Unterschrift zeigt)"),
        ("{{kasse.zahlart}} / {{kasse.zeitpunkt}} / "
         "{{kasse.trinkgeld}} / {{kasse.rueckgeld}} / "
         "{{kasse.terminal}} / {{kasse.gegeben}} / {{kasse.karte}}",
         "Zahlungs-, Trinkgeld-, Terminal- und Kartendaten eines Kassenbelegs"),
        ("{{items}} … {{/items}}", "Positionsblock: Zeile ohne Platzhalter "
                                   "= Kopfzeile (entfällt ohne Items); die "
                                   "Zeile mit {{item.feld}} wird je Position "
                                   "wiederholt"),
        ("{{item.name}} / {{item.beschreibung}} / {{item.artikelnr}} / "
         "{{item.menge}} / {{item.preis}} / {{item.gesamt}}",
         "Positionsfelder im Items-Block"),
        ("{{items}}", "einsam (ohne {{/items}}): Liste der Positionsnamen"),
        ("{{bemerkung}}", "Bemerkung aus dem Editor (mehrzeilig)"),
        ("{{global_footer}}", "Globale Fußzeile aus den Einstellungen"),
        ("{{datum_heute}}", "Heutiges Datum"),
        ("{{#feld}} … {{/feld}}", "Block nur anzeigen, wenn 'feld' nicht "
                                  "leer ist — z. B. '{{#faellig}}Fällig: "
                                  "{{faellig}}{{/faellig}}'"),
    ]


# ------------------------------------------------------------- Werte

def _datum_formatiert(iso):
    """ISO-Datum ('2026-09-18') → '18.09.2026' — sonst unverändert."""
    s = str(iso or "")
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return f"{m.group(3)}.{m.group(2)}.{m.group(1)}"
    return s


def _mehrzeilig(*zeilen_quellen):
    """Zeilenlisten/-texte zu einem \n-verbundenen String vereinen."""
    out = []
    for q in zeilen_quellen:
        if q is None:
            continue
        if isinstance(q, str):
            out.extend(q.split("\n"))
        else:
            out.extend(str(z) for z in q)
    return "\n".join(z for z in out if str(z).strip())


def _bemerkung_säubern(bemerkung, footer_notes, global_footer):
    """Die Bemerkung ohne Anteile des globalen Footers — der wird vom
    Platzhalter {{global_footer}} separat gedruckt. Ohne das stehen
    Fußzeilen doppelt (Editor-Pseudo-Records tragen nur footer_notes =
    Bemerkung + globaler Footer, rec.bemerkung fehlt dort).

    Sonderfall: Ist die Bemerkung EXAKT der globale Footer (Nutzer hat
    denselben Text selbst als Bemerkung eingegeben), bleibt sie stehen
    — einmal zeigen ist richtiger als ganz verschwinden."""
    if bemerkung is not None and str(bemerkung).strip():
        roh = str(bemerkung).strip()
        if roh == str(global_footer or "").strip():
            return roh                     # bewusst gleicher Text
    else:
        roh = str(footer_notes or "").strip()
    if not roh:
        return ""
    g = str(global_footer or "").strip()
    if not g:
        return roh
    g_zeilen = [z.strip() for z in g.split("\n") if z.strip()]
    # Komposition erkennen: Bemerkung endet mit dem globalen Footer
    # (Standard beim Editor/word_import: footer_notes = Bemerkung +
    # globaler Footer) -> den anhängenden Teil abschneiden.
    zeilen = [z for z in roh.split("\n")]
    while zeilen and g_zeilen:
        tail = [z.strip() for z in zeilen[-len(g_zeilen):]]
        if tail == g_zeilen:
            zeilen = zeilen[:-len(g_zeilen)]
            break
        # oder einzeln von hinten abgleichen (teilweise Komposition)
        if zeilen[-1].strip() == g_zeilen[-1]:
            zeilen.pop()
            g_zeilen.pop()
            continue
        break
    return "\n".join(zeilen).strip("\n").strip()


def _werte(rec, company, meta, footer_notes, global_footer):
    """Flaches Dict aller Platzhalter-Werte (None/leer → '')."""
    empf = rec.get("empfaenger") or {}
    meta = meta or {}
    from integrations.reportlab_designer.vendor.issuer import dokument_issuer
    items = rec.get("items") or []
    from core.berechnung import compute_tax_breakdown, primary_konto
    steuer = compute_tax_breakdown(items)
    brutto = sum(t["brutto"] for t in steuer)
    netto = sum(float(t["netto"]) for t in steuer)
    mwst_summe = sum(float(t["mwst"]) for t in steuer)
    rabatt = rec.get("rabatt") or {}
    lieferung = rec.get("lieferung") or {}
    abo = rec.get("abo") or {}
    kasse = rec.get("kasse") or {}
    kartendaten = kasse.get("kartendaten") or {}
    zahlung = rec.get("zahlung") or {}
    konto = primary_konto(zahlung, company) or {}
    dokumente = rec.get("dokumente") or []
    verlauf = rec.get("verlauf") or []
    spende_text = ""
    if rec.get("spendenquittung"):
        spende_text = ("Der Betrag wurde als Spende im Sinne des § 10b "
                       "des Einkommensteuergesetzes bestätigt.")
    def geld(wert):
        return f"{float(wert or 0):.2f} EUR"
    abo_abrechnung = abo.get("abrechnung_tag")
    if abo_abrechnung:
        abo_abrechnung = f"jeweils am {abo_abrechnung}. des Monats"
        if abo.get("naechste_abrechnung"):
            abo_abrechnung += f"; nächster Termin: {abo['naechste_abrechnung']}"
    # Angebots-Gültigkeit (nur beim Typ Angebot gefüllt; leere Werte
    # verschwinden über die {{#angebot.*}}-Bedingungen in der Vorlage)
    angebot_gueltig = {}
    if rec.get("typ") == "Angebot":
        try:
            tage = int(meta.get("angebot_gueltig_tage") or 0)
        except (TypeError, ValueError):
            tage = 0
        if tage > 0:
            angebot_gueltig["gueltig_tage"] = str(tage)
            try:
                from datetime import datetime as _dt, timedelta as _td
                bis = (_dt.strptime(
                    _datum_formatiert(meta.get("datum", "")), "%d.%m.%Y")
                    + _td(days=tage)).strftime("%d.%m.%Y")
                angebot_gueltig["gueltig_bis"] = bis
            except Exception:
                pass
    vorher = rec.get("aenderung_vorher") or {}
    nachher = rec.get("aenderung_nachher") or {}
    # A correction is booked at zero, but its printed totals refer to
    # the corrected invoice shown in the same document.
    betrag = nachher.get("gesamtbetrag", rec.get("gesamtbetrag", brutto))
    bezahlt = nachher.get("bezahlter_betrag", rec.get("bezahlter_betrag", 0))
    from core.beleg_regeln import zahlungssaldo
    saldo_label, saldo_abs = zahlungssaldo(betrag, bezahlt)
    incoming = rec.get("typ") in ("Eingangsrechnung","Reisekostenabrechnung") or rec.get("beleg_richtung") == "eingang" or rec.get("buchungsart") == "betriebsausgabe"
    rueckzahlung = rec.get("typ") == "Rechnung" and not incoming and saldo_label != "Offen"
    werte = {
        "typ": rec.get("typ", ""),
        "titel": meta.get("titel", ""),
        "nummer": meta.get("nummer", ""),
        "bearbeiter": dokument_issuer(rec, meta),
        "nummer_label": meta.get("nummer_label", ""),
        "datum": _datum_formatiert(meta.get("datum", "")),
        "faellig": _datum_formatiert(meta.get("faellig") or ""),
        "leistungsinfo": str(meta.get("leistungsinfo") or ""),
        "bestellnr": meta.get("bestellnr") or "",
        "referenz": meta.get("referenz", meta.get("bestellnr")) or "",
        "aenderung.fuer": rec.get("aenderung_fuer", ""),
        "aenderung.details": rec.get("aenderung_details", ""),
        "aenderung.betrag_vorher": geld(vorher.get("gesamtbetrag", 0)) if vorher else "",
        "aenderung.betrag_nachher": geld(nachher.get("gesamtbetrag", 0)) if nachher else "",
        "aenderung.differenz": geld(float(nachher.get("gesamtbetrag") or 0)
                                     - float(vorher.get("gesamtbetrag") or 0)) if vorher and nachher else "",
        "aenderung.aussteller": rec.get("korrektur_ausgestellt_von", ""),
        "aenderung.hinweis": ("Interner Änderungsnachweis zur Eingangsrechnung. "
                              "Eine berichtigte Eingangsrechnung muss beim Aussteller angefordert werden."
                              if rec.get("aenderung_fuer") and rec.get("beleg_richtung") == "eingang" else ""),
        "bestellnr_label": meta.get("bestellnr_label") or "Bestellung",
        "intro_text": meta.get("intro_text") or "",
        "anrede": rec.get("anrede") or "",
        "angebot.gueltig_tage": angebot_gueltig.get("gueltig_tage", ""),
        "angebot.gueltig_bis": angebot_gueltig.get("gueltig_bis", ""),
        "zahlung_zeilen": _mehrzeilig(meta.get("zahlung_zeilen") or []),
        "preise_anzeigen": "1" if meta.get("preise_anzeigen", True) else "",
        "unterschrift": ("_______________________________\n"
                         "Ort, Datum / Unterschrift"
                         if meta.get("unterschrift_anzeigen") else ""),
        "empfaenger.name": empf.get("name", ""),
        "empfaenger.kundennr": empf.get("kundennr", ""),
        "empfaenger.adresse": _mehrzeilig(empf.get("adresse_zeilen") or []),
        "empfaenger.land": empf.get("land", ""),
        "empfaenger.email": empf.get("email", ""),
        "empfaenger.telefon": empf.get("telefon", ""),
        "firma.name": company.get("name", ""),
        "firma.adresse": _mehrzeilig(company.get("adresse_zeilen") or []),
        "firma.kontakt": company.get("kontakt", ""),
        "firma.ustid": company.get("ustid", ""),
        "firma.email": company.get("email", ""),
        "firma.website": company.get("website", company.get("webseite", "")),
        "firma.telefon": company.get("telefon", ""),
        "firma.iban": konto.get("iban", ""),
        "firma.bic": konto.get("bic", ""),
        "summe_netto": geld(netto),
        "mwst_summe": geld(mwst_summe),
        "summe_brutto": geld(betrag),
        "summe_bezahlt": geld(bezahlt),
        "saldo": geld(float(betrag or 0) - float(bezahlt or 0)),
        "saldo_bezeichnung": "R\u00fcckzahlung f\u00e4llig" if rueckzahlung else "Offene Verbindlichkeit" if incoming else "Offener Saldo",
        "saldo_anzeige": geld(saldo_abs) if rueckzahlung else geld(float(betrag or 0) - float(bezahlt or 0)),
        "mwst_zeilen": _mehrzeilig([
            f"{t['rate']:g}%: {geld(t['mwst'])} MwSt. auf "
            f"{geld(t['brutto'])}" for t in steuer if t["rate"] > 0]),
        "rabatt.wert": geld(rabatt.get("wert")) if rabatt.get("aktiv") else "",
        "rabatt.einheit": rabatt.get("einheit", "") if rabatt.get("aktiv") else "",
        "rabatt.text": _mehrzeilig([i.get("name", "") for i in items
                                     if float(i.get("preis", 0) or 0) < 0]),
        "lieferung.datum": _datum_formatiert(
            lieferung.get("versanddatum") or lieferung.get("datum", "")),
        "lieferung.methode": (lieferung.get("dienstleister")
                               or lieferung.get("methode", "")),
        "lieferung.tracking": (lieferung.get("tracking_nr")
                               or lieferung.get("tracking", "")),
        "gutschein.wert": geld(rec.get("gesamtbetrag", brutto)),
        "gutschein.code": rec.get("gutschein_code", rec.get("rechnungsnummer", "")),
        "spende_text": ("Bestätigung über Geldzuwendungen/Sachzuwendungen "
                        "im Sinne des § 10b des Einkommensteuergesetzes. "
                        "Es wird bestätigt, dass die Zuwendung nur zur "
                        "Förderung begünstigter Zwecke verwendet wird. "
                        "Es handelt sich nicht um den Verzicht auf "
                        "Erstattung von Aufwendungen."
                        if rec.get("spendenquittung") else ""),
        "empfang_text": (rec.get("quittung_zahlungsdetails") if rec.get("quittung_zahlungsnachweis")
                         else "" if rec.get("spendenquittung")
                         else f"Betrag dankend erhalten: "
                              f"{geld(rec.get('gesamtbetrag', brutto))}"),
        "abo.intervall": abo.get("intervall", ""),
        "abo.laufzeit": ((_datum_formatiert(abo.get("ende", ""))
                           or "unbefristet") if abo else ""),
        "abo.abrechnung": abo_abrechnung or "",
        "dokumente": _mehrzeilig([
            f"{d.get('typ', '')} {d.get('rechnungsnummer', '')}"
            for d in dokumente]),
        "verlauf": _mehrzeilig([
            f"{v.get('zeit', '')} {v.get('text', '')}" for v in verlauf]),
        "abbruch_grund": rec.get("abbruch_grund", ""),
        "kasse.zahlart": kasse.get("zahlart", ""),
        "kasse.zeitpunkt": kasse.get("zeitpunkt", ""),
        "kasse.bonnr": kasse.get("bon_nr", ""),
        "kasse.tse": _mehrzeilig([
            f"TSE-Transaktionsnr.: {kasse.get('tse', {}).get('transaktionsnummer', '')}",
            f"TSE-Signaturzaehler: {kasse.get('tse', {}).get('signatur_zaehler', '')}",
            f"TSE-Start: {kasse.get('tse', {}).get('start_zeit', '')}",
            f"TSE-Ende:  {kasse.get('tse', {}).get('ende_zeit', '')}",
            f"TSE-Seriennummer: {kasse.get('tse', {}).get('tse_seriennummer', '')}",
            f"TSE-Signatur: {kasse.get('tse', {}).get('signatur', '')}"])
        if kasse.get("tse") else "",
        "kasse.tse.transaktionsnr": (kasse.get("tse", {}) or {}).get(
            "transaktionsnummer", ""),
        "kasse.tse.signatur": (kasse.get("tse", {}) or {}).get(
            "signatur", ""),
        "kasse.tse.seriennummer": (kasse.get("tse", {}) or {}).get(
            "tse_seriennummer", ""),
        "kasse.tse.zaehler": (kasse.get("tse", {}) or {}).get(
            "signatur_zaehler", ""),
        "kasse.karte": _mehrzeilig([
            kartendaten.get("kartenart", ""),
            kartendaten.get("autorisierung", "")]),
        "kasse.trinkgeld": (geld(kasse.get("trinkgeld"))
                            if kasse.get("trinkgeld") is not None else ""),
        "kasse.rueckgeld": (geld(kasse.get("rueckgeld"))
                             if kasse.get("rueckgeld") is not None else ""),
        "kasse.terminal": kasse.get("terminal", ""),
        "kasse.gegeben": (geld(kasse.get("gegeben"))
                           if kasse.get("gegeben") is not None else ""),
        "items_namen": _mehrzeilig([i.get("name", "") for i in items]),
        "freitext": _mehrzeilig([i.get("beschreibung", "") for i in items
                                  if i.get("text") == "Freitext"
                                  and str(i.get("beschreibung", "")).strip()]),
        "bemerkung": _bemerkung_säubern(
            rec.get("bemerkung"), footer_notes, global_footer),
        "footer_notes": footer_notes or "",
        "global_footer": global_footer or "",
        "datum_heute": _datum_formatiert(
            __import__("datetime").date.today().isoformat()),
    }

    # Zusätzliche Benutzerfelder werden auf ihre registrierten Schlüssel
    # eingeschränkt. Systemfelder (z.B. firma.name) bleiben geschützt.
    from core.formular_schema import word_werte
    werte.update(word_werte(rec.get("formular_werte") or {}))
    if rec.get("typ") in ("Rechnung","Eingangsrechnung") and (rec.get("beleg_richtung")=="eingang" or rec.get("typ")=="Eingangsrechnung"):
        for key in ("originalbelegnummer","originalbelegdatum","eingangsdatum","kostenkategorie","zahlungsreferenz"):
            werte["beleg."+key]=str(rec.get(key) or "")
        werte["kunde.lieferantennr"]=str(empf.get("lieferantennr") or "")
        werte["zahlung_zeilen"]=""
        if str(werte.get("global_footer") or "").strip().casefold().rstrip(".!") in {"danke für ihren einkauf","vielen dank für ihren einkauf","vielen dank für ihren auftrag","danke für ihren auftrag"}:
            werte["global_footer"]=""
        werte["firma.iban"]="";werte["firma.bic"]=""

    if rec.get("typ") == "Reiseplanung":
        from core.reisegesamtpreis import ausgabevariablen
        from documents.reiseoptionen import zusatzleistungs_werte
        werte.update(ausgabevariablen(rec.get("formular_werte") or {}))
        werte.update(zusatzleistungs_werte(werte))
    # Reisekosten: Nur zur Erstattungsart passende Zahlungsdetails ausgeben.
    # Mitarbeiter-Bankdaten stammen ausschließlich aus dem bereits für dieses
    # Dokument autorisierten Formular-Snapshot; kein zusätzlicher Stammdatenzugriff.
    if rec.get("typ") == "Reisekostenabrechnung":
        via = str(werte.get("reise.erstattung_via") or "").strip()
        if via.casefold() in ("banküberweisung", "ueberweisung", "überweisung", "bank"):
            details = [("Bankname", "mitarbeiter.bankname"),
                       ("IBAN", "mitarbeiter.iban"),
                       ("BIC", "mitarbeiter.bic")]
            lines = [f"{label}: {str(werte.get(key) or '').strip()}"
                     for label, key in details if str(werte.get(key) or '').strip()]
        elif via.casefold() == "paypal":
            mail = str(werte.get("reise.paypal_email") or "").strip()
            lines = [f"PayPal-E-Mail: {mail}"] if mail else []
        elif via.casefold() == "sonstige":
            sonstige = str(werte.get("reise.erstattung_sonstige") or "").strip()
            lines = [sonstige] if sonstige else []
        else:
            lines = []
        werte["reise.auszahlungsdetails"] = "\n".join(lines)
    return werte


def positionen_mit_ausgabedatum(items, record):
    """Use current service dates, not the invoice date, in position rows."""
    from services.e_rechnung import leistungswerte
    dates = leistungswerte(record)
    single = dates.get("leistungsdatum")
    period = dates.get("leistungszeitraum_von") and dates.get("leistungszeitraum_bis")
    result = []
    for item in items or []:
        row = dict(item)
        from core.positionen_bearbeitung import ist_textposition
        if ist_textposition(row):
            row.pop("leistungsdatum", None)
        elif single:
            row["leistungsdatum"] = single
        elif not period:
            row.pop("leistungsdatum", None)
        result.append(row)
    return result


def _item_werte(items):
    """Item-Felder für die {{item.*}}-Schablone (ein Dict je Position).
    Freitext-Items (text='Freitext') sind keine Positionen — sie laufen
    über {{freitext}} als Absätze (wie im nativen Builder)."""
    out = []
    pos_nr = 0
    from core.dokument_rabatt import druckpositionen,belastung_text
    for it in druckpositionen(items or []):
        if it.get("text") == "Freitext":
            continue
        pos_nr += 1
        try:
            menge = float(it.get("menge", 0) or 0)
        except (TypeError, ValueError):
            menge = 0.0
        try:
            preis = float(it.get("preis", 0) or 0)
        except (TypeError, ValueError):
            preis = 0.0
        from core.positionen_bearbeitung import ist_textposition
        textzeile = ist_textposition(it)
        out.append({
            "item.pos": "" if textzeile else str(pos_nr),
            "item.name": str(it.get("name", "")
                              or it.get("text", "")),
            "item.beschreibung": str(it.get("beschreibung", "") or ""),
            "item.leistungsdatum": "" if textzeile else _datum_formatiert(it.get("leistungsdatum", "") or ""),
            **({"datum": ""} if textzeile else {"datum": _datum_formatiert(it["leistungsdatum"])} if it.get("leistungsdatum") else {}),
            "item.artikelnr": "" if textzeile else str(it.get("artikelnr", "") or "-"),
            "item.menge": "" if textzeile else f"{menge:g}",
            "item.einheit": "" if textzeile else str(it.get("einheit") or ""),
            "item.preis": "" if textzeile else f"{preis:.2f} EUR",
            "item.gesamt": "" if textzeile else belastung_text(it,f"{menge*preis:.2f} EUR"),
            "item.rabatt": "" if textzeile else str(it.get("rabatt_fmt", "")),
            "item.mwst": "" if textzeile else f"{float(it.get('mwst', 0) or 0):g}%",
        })
    return out


# ------------------------------------------------- Text-Helfer

def _absatz_text(p):
    """Konkatenierter Text aller <w:t> eines Absatzes (Word zerlegt Text
    gern über mehrere Runs — der Platzhalter muss über Runs hinweg
    erkannt werden)."""
    return "".join(t.text or "" for t in p.iter(f"{{{_W_NS}}}t"))


def _ist_zeilen_br(el):
    """Echter Zeilenumbruch (kein <w:br w:type="page"/> Seitenumbruch)."""
    return (el.tag in (f"{{{_W_NS}}}br", f"{{{_W_NS}}}cr")
            and el.get(f"{{{_W_NS}}}type") in (None, "textWrapping"))


def _brs_in(p):
    """Alle Zeilen-<w:br/>-Elemente des Absatzes (Dokumentreihenfolge,
    ohne Seitenumbrüche)."""
    return [el for el in p.iter() if _ist_zeilen_br(el)]


def _segmente(p):
    """Text je <w:br/>-Segment: Liste von Listen der <w:t>-Elemente —
    jedes Zeilen-<w:br/> beendet ein Segment (eine Zeile)."""
    segs, akt = [], []
    for el in p.iter():
        if el.tag == f"{{{_W_NS}}}t":
            akt.append(el)
        elif _ist_zeilen_br(el):
            segs.append(akt)
            akt = []
    segs.append(akt)
    return segs


def _fuege_zeile_an(p, anker, zeile):
    """Zeile als eigenen Run (<w:br/> + <w:t>) hinter 'anker' einfügen —
    für \n-Werte innerhalb eines Absatzes (z. B. Adresse in einer
    Tabellenzelle). Gibt das neue Element als nächsten Anker zurück."""
    el = ET.Element(f"{{{_W_NS}}}r")
    if anker is not None and anker.tag == f"{{{_W_NS}}}r":
        rpr = anker.find(f"{{{_W_NS}}}rPr")
        if rpr is not None:
            el.append(copy.deepcopy(rpr))
    br = ET.SubElement(el, f"{{{_W_NS}}}br")
    t = ET.SubElement(el, f"{{{_W_NS}}}t")
    t.set(_XML_SPACE, "preserve")
    t.text = zeile
    if anker is not None and anker.getparent() is not None:
        anker.addnext(el)
    else:
        p.append(el)
    return el


_INNERSTES_COND = re.compile(
    r"\{\{\s*#([a-zA-Z_][\w.]*)\s*\}\}"
    r"((?:(?!\{\{\s*[#/]).)*?)"
    r"\{\{\s*/\1\s*\}\}", re.S)

# Aneinanderklebende Bedingungsblöcke (Schließer direkt vor Öffner)
# — Zeilentrenner zwischen den Resultaten, siehe _bedingungs_aufloesen.
_KLEBER = re.compile(r"(\{\{/[^}]+\}\})(\{\{#)")


def _bedingungs_aufloesen(text, werte):
    """{{#key}} … {{/key}}-Blöcke auflösen: Bei leerem Wert Inhalt samt
    Markern verwerfen, sonst nur die Marker entfernen. Verschachtelte
    Blöcke werden von innen nach außen aufgelöst; falsche {{/key}} und
    nicht geschlossene {{#key}} verschwinden (bzw. ihr Inhalt bleibt
    stehen). Zeilenumbrüche sind als \x00-Marker im Text enthalten."""
    # Direkt aneinanderklebende Blöcke ('{{/a}}{{#b}}') trennen, BEVOR
    # die Blöcke aufgelöst werden: Der Schließer endet eine Vorlagen-
    # zeile, der nächste Block beginnt die folgende (Nummer/Datum,
    # Fällig/Bestellung, Abo-Felder …). Steht ein echter <w:br/>-
    # Umbruch dazwischen (\x00), greift die Regel nicht. Nach der
    # Auflösung wären die Marker weg — der Trenner müsste sonst
    # zwischen den Resultaten erraten werden.
    text = _KLEBER.sub(lambda m: m.group(1) + "\x00" + m.group(2), text)
    for _ in range(50):                      # Verschachtelungstiefe
        erg = _INNERSTES_COND.sub(
            lambda m: (m.group(2)
                       if str(werte.get(m.group(1)) or "").strip()
                       else ""), text)
        if erg == text:
            break
        text = erg
    # Nicht geschlossene Öffner: Marker entfernen, Inhalt bleibt.
    text = _COND_AUF.sub("", text)
    # Überzogene Schließer — '{{/items}}' bleibt (eigener Marker):
    text = _COND_ZU.sub(
        lambda m: m.group(0) if m.group(1) == "items" else "", text)
    return text


def _ersetze_im_baum(root, werte):
    """Platzhalter in allen Absätzen ersetzen (cross-Run über den
    konkatenierten Text).

    - <w:br/>-Zeilenstruktur bleibt erhalten: je Zeile wird nur der
      eigene Text ersetzt; Umbrüche neben Zeilen, die NACH dem Füllen
      leer sind, entfallen (keine Leerzeilen durch leere Werte wie
      'Fällig:' ohne Datum).
    - Mehrzeilige Werte (\n): weitere Zeilen als <w:br/>-Zeilen im
      selben Absatz (bleibt auch in Tabellenzellen korrekt).
    - Bedingungsblöcke {{#key}} … {{/key}}: Inhalt nur bei nicht-leerem
      Wert. Wird ein Absatz dadurch komplett leer, entfällt er ganz
      (in Tabellenzellen nur der Text — Zellen müssen mit einem Absatz
      enden).

    Absätze ohne Platzhalter/Bedingungen bleiben unangetastet.
    Unbekannte Platzhalter (Tippfehler, item.* außerhalb des Blocks)
    bleiben sichtbar — der Nutzer sieht sie im Ergebnis und kann die
    Vorlage korrigieren."""
    for p in list(root.iter(f"{{{_W_NS}}}p")):
        ts = list(p.iter(f"{{{_W_NS}}}t"))
        if not ts:
            continue
        roh = "".join(t.text or "" for t in ts)
        if "{" not in roh:
            continue
        hat_bedingung = bool(_COND_AUF.search(roh) or _COND_ZU.search(roh))

        # Absatztext mit \x00-Markern an den <w:br/>-Grenzen:
        teile = []
        for el in p.iter():
            if el.tag == f"{{{_W_NS}}}t":
                teile.append(el.text or "")
            elif el.tag in (f"{{{_W_NS}}}br", f"{{{_W_NS}}}cr"):
                teile.append("\x00")
        text = _bedingungs_aufloesen("".join(teile), werte)

        segs = _segmente(p)
        n_seg = len(segs)
        brs = _brs_in(p)                 # vor allen Änderungen erfassen
        orig = ["".join(t.text or "" for t in zl) for zl in segs]
        zeilen2 = text.split("\x00")
        # Bedingungs-Auflösung darf keine <w:br/>-Grenze verschoben
        # haben (sonst wird der Absatz sicherheitshalber neu gebaut):
        struktur_ok = text.count("\x00") == n_seg - 1

        def _subst(s):
            return _PLATZHALTER.sub(
                lambda m: str(werte[m.group(1)])
                if m.group(1) in werte else m.group(0), s)

        neu = [_subst(zeilen2[i] if i < len(zeilen2) else "")
               for i in range(n_seg)]

        if struktur_ok:
            # --- In-place: Werte in die vorhandenen <w:t> je Zeile ---
            for i, zl in enumerate(segs):
                if neu[i] == orig[i]:
                    continue
                ez = neu[i].split("\n")
                for j, t in enumerate(zl):
                    t.text = ez[0] if j == 0 else ""
                    t.set(_XML_SPACE, "preserve")
                if len(ez) > 1 and zl:
                    anker = zl[0].getparent()
                    if anker is not None and anker.tag != f"{{{_W_NS}}}r":
                        anker = None
                    for zeile in ez[1:]:
                        anker = _fuege_zeile_an(p, anker, zeile)
        else:
            # --- Bedingungen haben Zeilen (inkl. <w:br/>-Grenzen)
            # --- entfernt: Absatz aus dem aufgelösten Text neu bauen.
            ganz = _subst(text.replace("\x00", "\n"))
            inhalt = [z for z in ganz.split("\n") if str(z).strip()]
            for zl in segs:
                for t in zl:
                    t.text = ""
            erst = next((zl[0] for zl in segs if zl), None)
            if inhalt and erst is not None:
                erst.text = inhalt[0]
                erst.set(_XML_SPACE, "preserve")
                anker = erst.getparent()
                if anker is not None and anker.tag != f"{{{_W_NS}}}r":
                    anker = None
                for zeile in inhalt[1:]:
                    anker = _fuege_zeile_an(p, anker, zeile)
            for br in brs:
                halt = br.getparent()
                if halt is not None:
                    try:
                        halt.remove(br)
                    except ValueError:
                        pass
            neu = inhalt

        if struktur_ok:
            # Umbrüche neben leer gewordenen Zeilen entfernen — genau
            # EINEN je leerer Zeile, damit Nachbar-Zeilen nicht
            # zusammenrutschen: eine leere Zeile nimmt den Folge-
            # Umbruch mit, die letzte den Vorgänger. Nur Zeilen, die
            # vorher einen Platzhalter hatten (statische Leerzeilen
            # bleiben als Abstand erhalten).
            weg = set()
            for k in range(n_seg):
                if str(neu[k]).strip() or "{" not in orig[k]:
                    continue
                if k < n_seg - 1:
                    weg.add(k)
                elif k > 0:
                    weg.add(k - 1)
            for k, br in enumerate(brs):
                if k in weg:
                    halt = br.getparent()
                    if halt is not None:
                        try:
                            halt.remove(br)
                        except ValueError:
                            pass

        # Durch Bedingungen/leere Platzhalter komplett leerer Absatz:
        # entfernen (in Tabellenzellen nur den Text leeren) — keine
        # schwebenden Leerzeilen im Dokument. Nur-Platzhalter-Absätze
        # ({{intro_text}}, {{empfang_text}} …) fallen ebenfalls, wenn
        # der Wert leer ist; Absätze mit statischem Text bleiben.
        nur_platzhalter = all(
            ("{" in o) for o in orig if str(o).strip())
        if ((hat_bedingung or nur_platzhalter)
                and all(not str(z).strip() for z in neu)):
            parent = p.getparent()
            if parent is None:
                continue
            if parent.tag == f"{{{_W_NS}}}tc":
                for t in ts:
                    t.text = ""
            else:
                try:
                    parent.remove(p)
                except ValueError:
                    pass
    return root


# ------------------------------------------------- Items-Block

def _hat_platzhalter(el):
    return any(_PLATZHALTER.search(_absatz_text(p) or "")
               for p in el.iter(f"{{{_W_NS}}}p"))


def _standard_issuer_beschriftung(root):
    """Altes Standardlabel genau an der Word-Feldzeile normalisieren."""
    for absatz in root.iter(f"{{{_W_NS}}}p"):
        for seg in _segmente(absatz):
            text = "".join(t.text or "" for t in seg)
            treffer = re.fullmatch(r"\s*(Bearbeiter)\s*:\s*\{\{\s*bearbeiter\s*\}\}\s*", text)
            if not treffer:
                continue
            start, ende = treffer.span(1)
            offset = 0
            for t in seg:
                value = t.text or ""
                finish = offset + len(value)
                if start < finish and ende > offset:
                    lokal = max(0, start - offset)
                    t.text = value[:lokal] + ("Issuer" if offset <= start else "") + value[ende - offset:]
                offset = finish


def _standard_issuer_einfuegen(root):
    """Add an editable normal Word row, once, to a proven stock DOCX.

    The shipped source is not rewritten. Prefer the actual document metadata
    paragraph with date, then the ordinary document title on other layouts.
    """
    paras = list(root.iter(f"{{{_W_NS}}}p"))
    if any(re.search(r"\{\{\s*(?:beleg\.)?bearbeiter\s*\}\}", _absatz_text(p))
           for p in paras):
        return
    anchor = next((p for p in paras if "{{datum}}" in _absatz_text(p)
                   and ("Datum:" in _absatz_text(p) or "{{nummer}}" in _absatz_text(p))), None)
    if anchor is None:
        anchor = next((p for p in paras if "{{titel}}" in _absatz_text(p)), None)
    if anchor is not None:
        runs = list(anchor.findall(f"{{{_W_NS}}}r"))
        _fuege_zeile_an(anchor, runs[-1] if runs else None, "Issuer: {{bearbeiter}}")
        return
    # Special forms without standard number/date anchors still get an ordinary
    # editable paragraph after their first body paragraph, never an overlay.
    body = root.find(f".//{{{_W_NS}}}body")
    if body is not None:
        paragraph = ET.Element(f"{{{_W_NS}}}p")
        run = ET.SubElement(paragraph, f"{{{_W_NS}}}r")
        ET.SubElement(run, f"{{{_W_NS}}}t").text = "Issuer: {{bearbeiter}}"
        i = next((i + 1 for i, element in enumerate(body)
                  if element.tag == f"{{{_W_NS}}}p"), 0)
        body.insert(i, paragraph)


def _marker_zusammenfuehren(root):
    """Word zergliedert beim Speichern Marker-Text gern über mehrere
    <w:t>/Runs — für die Ersetzung müssen sie ganz vorliegen.

    ZEILENSTRUKTUR ERHALTEN: Es wird SEGMENTWEISE (zwischen den
    Zeilen-<w:br/>s) verschmolzen — Umbrüche zwischen Elementen
    (Name ↵ Adresse ↵ …) sind echte Vorlagenzeilen und bleiben.
    Nur wenn GAR KEIN Segment einen vollständigen Marker enthält,
    ist der Marker selbst über Zeilenumbrüche zerrissen
    (z. B. '{{↵titel↵}}') — dann Absatz zusammenführen und die
    Marker-BRs entfallen (alter Fallback)."""
    for p in list(root.iter(f"{{{_W_NS}}}p")):
        ts = list(p.iter(f"{{{_W_NS}}}t"))
        if len(ts) < 2:
            continue
        roh = "".join(t.text or "" for t in ts)
        if "{" not in roh:
            continue
        ganze = len(_PLATZHALTER.findall(roh))
        if not ganze:
            continue
        einzeln = sum(len(_PLATZHALTER.findall(t.text or "")) for t in ts)
        if einzeln >= ganze:
            continue          # alle Marker schon je Run komplett
        segs = _segmente(p)
        hat_ganze_segment = any(
            _PLATZHALTER.search("".join(t.text or "" for t in seg))
            for seg in segs)
        if hat_ganze_segment:
            # Fall A: Marker über Runs zerrissen, aber Zeilenumbrüche
            # trennen Elemente → nur je Segment verschmelzen.
            for seg in segs:
                if len(seg) < 2:
                    continue
                seg_roh = "".join(t.text or "" for t in seg)
                if "{" not in seg_roh:
                    continue
                seg[0].text = seg_roh
                seg[0].set(_XML_SPACE, "preserve")
                for t in seg[1:]:
                    t.text = ""
            continue
        # Fall B: Marker selbst über BRs zerrissen ('{{↵titel↵}}') —
        # Absatz zusammenführen, BRs gehörten zum Marker.
        ts[0].text = roh
        ts[0].set(_XML_SPACE, "preserve")
        for t in ts[1:]:
            t.text = ""
        for br in list(p.iter(f"{{{_W_NS}}}br")) \
                + list(p.iter(f"{{{_W_NS}}}cr")):
            elter = br.getparent()
            if elter is not None:
                elter.remove(br)


def _einschliessende_tbl(p):
    """Umgebende Tabelle des Elements (None, wenn nicht in einer)."""
    el = p.getparent()
    while el is not None:
        if el.tag == f"{{{_W_NS}}}tbl":
            return el
        el = el.getparent()
    return None


def _marker_weg(p):
    """Marker-Absatz entfernen — AUSSER in Tabellenzellen: Jede Zelle
    muss mit einem Absatz enden (Word-Validity), dort wird der Text
    nur geleert."""
    parent = p.getparent()
    if parent is None:
        return
    if parent.tag == f"{{{_W_NS}}}tc":
        for t in p.iter(f"{{{_W_NS}}}t"):
            t.text = ""
    else:
        try:
            parent.remove(p)
        except ValueError:
            pass


def _items_in_tabelle(root, start, ende, items):
    """{{items}}-Marker sitzt in einer Tabelle: Die Schablonen-Zeile
    (letzte Zeile der Tabelle mit {{item.*}}) wird je Position
    dupliziert und gefüllt; Kopfzeilen bleiben stehen. Rückgabe:
    Anzahl eingefügter Positionen."""
    tbl = _einschliessende_tbl(start)
    if tbl is None:
        return 0
    zeilen = tbl.findall(f"{{{_W_NS}}}tr")
    schablone = None
    for tr in reversed(zeilen):
        if any("{{item." in _absatz_text(p) for p in tr.iter(f"{{{_W_NS}}}p")):
            schablone = tr
            break
    if schablone is None:
        # Keine Platzhalter-Zeile: die Zeile des Markers ist die Schablone
        el = start
        while el is not None and el.tag != f"{{{_W_NS}}}tr":
            el = el.getparent()
        schablone = el
    if schablone is None:
        return 0
    n = 0
    idx = list(tbl).index(schablone)
    for it in _item_werte(items):
        neu = copy.deepcopy(schablone)
        _ersetze_im_baum(neu, it)
        idx += 1
        tbl.insert(idx, neu)
        n += 1
    tbl.remove(schablone)
    _marker_weg(start)
    if ende is not None:
        _marker_weg(ende)
    return n


def _items_block(root, items):
    """{{items}} … {{/items}}-Block auswerten.

    - Tabellen zwischen den Markern: die Zeile mit {{item.*}} (letzte
      Platzhalter-Zeile) wird je Position dupliziert und gefüllt,
      die Schablonen-Zeile entfernt; Kopfzeilen und die Tabelle selbst
      bleiben stehen.
    - Freie Absätze: Kopfzeilen (ohne Platzhalter) bleiben stehen,
      die Schablonen-Zeile wird je Position wiederholt.
    - Ohne Items: der gesamte Block (inkl. Marker) entfällt.
    Rückgabe: Anzahl eingefügter Positionen."""
    start = ende = None
    for p in root.iter(f"{{{_W_NS}}}p"):
        txt = _absatz_text(p).strip()
        if start is None and txt == "{{items}}":
            start = p
        elif start is not None and txt == "{{/items}}":
            ende = p
            break
    if start is None:
        return 0
    if ende is None:
        # Nur {{items}} ohne Abschluss: als einsames {{items}} behandeln
        return _items_allein(root, _mehrzeilig(
            [i.get("name", "") for i in items]))
    parent = start.getparent()
    if parent is None or parent is not ende.getparent():
        # Marker liegen nicht auf derselben Ebene (z. B. in Tabellen-
        # zellen): Tabellen-Fall behandeln, sonst Fallback einsames
        # {{items}}.
        if _einschliessende_tbl(start) is not None:
            return _items_in_tabelle(root, start, ende, items)
        return _items_allein(root, _mehrzeilig(
            [i.get("name", "") for i in items]))
    # Elemente zwischen den Markern (gleiche Ebene):
    zwischen = []
    seen = False
    for el in list(parent):
        if el is start:
            seen = True
            continue
        if el is ende:
            break
        if seen:
            zwischen.append(el)

    def _entfernen():
        for el in zwischen:
            parent.remove(el)
        parent.remove(start)
        parent.remove(ende)

    item_w = _item_werte(items)
    if not item_w:
        _entfernen()                   # keine Items -> Block entfällt
        return 0

    n = 0
    # --- Tabellen im Block: Schablonen-Zeile je Position duplizieren
    for tbl in [el for el in zwischen
                if el.tag == f"{{{_W_NS}}}tbl"]:
        zeilen = tbl.findall(f"{{{_W_NS}}}tr")
        schablone = None
        for tr in reversed(zeilen):
            if any("{{item." in _absatz_text(p) for p in tr.iter(f"{{{_W_NS}}}p")):
                schablone = tr
                break
        if schablone is None:
            continue
        idx = list(tbl).index(schablone)
        for it in item_w:
            neu = copy.deepcopy(schablone)
            _ersetze_im_baum(neu, it)
            idx += 1
            tbl.insert(idx, neu)
            n += 1
        tbl.remove(schablone)
    # --- Freie Absätze: Schablone je Position wiederholen
    schablonen_p = [el for el in zwischen
                    if el.tag == f"{{{_W_NS}}}p" and _hat_platzhalter(el)]
    if schablonen_p:
        vorlage = schablonen_p[0]
        idx = list(parent).index(vorlage)
        for it in item_w:
            neu = copy.deepcopy(vorlage)
            _ersetze_im_baum(neu, it)
            idx += 1
            parent.insert(idx, neu)
            n += 1
    # Marker + Schablonen-Absätze entfernen; Kopfzeilen (ohne Platz-
    # halter) und die gefüllten Tabellen BLEIBEN stehen.
    for el in zwischen:
        if el.tag == f"{{{_W_NS}}}p" and _hat_platzhalter(el):
            parent.remove(el)
    parent.remove(start)
    parent.remove(ende)
    return n


def _items_schablone_tabelle(root, items):
    """Positionstabelle OHNE {{items}}-Marker (Word-Version): Die Zeile
    mit {{item.*}} wird je Position dupliziert und gefüllt; Kopfzeilen
    bleiben. Rückgabe: Anzahl Positionen."""
    item_w = _item_werte(items)
    n = 0
    for tbl in list(root.iter(f"{{{_W_NS}}}tbl")):
        hat_schablone = any("{{item." in _absatz_text(p)
                            for p in tbl.iter(f"{{{_W_NS}}}p"))
        if not hat_schablone:
            continue
        zeilen = tbl.findall(f"{{{_W_NS}}}tr")
        schablone = None
        for tr in reversed(zeilen):
            if any("{{item." in _absatz_text(p) for p in tr.iter(f"{{{_W_NS}}}p")):
                schablone = tr
                break
        if schablone is None:
            continue
        idx = list(tbl).index(schablone)
        for it in item_w:
            neu = copy.deepcopy(schablone)
            _ersetze_im_baum(neu, it)
            idx += 1
            tbl.insert(idx, neu)
            n += 1
        tbl.remove(schablone)
    return n


def _items_allein(root, items_namen):
    """Einsames {{items}} (ohne {{/items}}): Positionsnamen als Absätze
    an der Stelle des Platzhalters."""
    for p in list(root.iter(f"{{{_W_NS}}}p")):
        if _absatz_text(p).strip() != "{{items}}":
            continue
        parent = p.getparent()
        if parent is None:
            return 0
        zeilen = [z for z in str(items_namen or "").split("\n")
                  if z.strip()]
        idx = list(parent).index(p)
        for extra in reversed(zeilen):
            np = copy.deepcopy(p)
            n_ts = list(np.iter(f"{{{_W_NS}}}t"))
            for j, nt in enumerate(n_ts):
                nt.text = extra if j == 0 else ""
            parent.insert(idx + 1, np)
        if not zeilen:
            parent.remove(p)
        else:
            for t in p.iter(f"{{{_W_NS}}}t"):
                t.text = ""
        return len(zeilen)
    return 0


def _setze_footer_marken(root):
    """Unsichtbare SWFooter-Marken vor {{bemerkung}} und
    {{global_footer}} setzen — der Roundtrip-Import trennt daran
    Freitext, Bemerkung und globalen Footer. Fehlen beide Marker,
    kommt die Marke ans Dokumentende."""
    def _marke(name, mid):
        return ('<w:p xmlns:w="' + _W_NS + '"><w:pPr>'
                '<w:spacing w:after="0"/></w:pPr>'
                f'<w:bookmarkStart w:id="{mid}" w:name="{name}"/>'
                f'<w:bookmarkEnd w:id="{mid}"/></w:p>')

    body = root.find(f"{{{_W_NS}}}body")
    if body is None:
        return
    geplant = []
    for p in list(body.iter(f"{{{_W_NS}}}p")):
        txt = _absatz_text(p)
        if "{{bemerkung}}" in txt:
            geplant.append(("SWFooterStart", 9001, p))
        if "{{global_footer}}" in txt:
            geplant.append(("SWFooterGlobalStart", 9002, p))
    if not geplant:
        kinder = list(body)
        marke = ET.fromstring(_marke("SWFooterStart", 9001))
        if kinder and kinder[-1].tag == f"{{{_W_NS}}}sectPr":
            body.insert(len(kinder) - 1, marke)
        else:
            body.append(marke)
        return
    for name, mid, p in geplant:
        parent = p.getparent()
        if parent is None:
            continue
        parent.insert(list(parent).index(p),
                      ET.fromstring(_marke(name, mid)))


def _brief_standard_din(root, rec, company, logo_xml):
    """Replace ONLY the built-in brief template's legacy header/address tables.

    Custom templates without the exact placeholder geometry stay untouched.
    The native DOCX builder and the default DOCX now use the same physical
    85x45mm DIN5008 field, with a separate sender zone and no customer number.
    """
    from documents.din_brief import geometrie
    from documents import native
    body = root.find(f".//{{{_W_NS}}}body")
    if body is None:
        return False
    elements = list(body)
    def text(el):
        return ''.join(_absatz_text(p) for p in el.iter(f"{{{_W_NS}}}p"))
    if len(elements) < 4 or not (
            'firma.logo' in text(elements[0]) and
            'umschlag_spacer' in text(elements[2]) and
            'empfaenger.name' in text(elements[3])):
        return False
    d = _design('brief')
    g = geometrie(rec.get('brief_form') or d.get('brief_form') or 'B')
    u = dict(top=g.top_mm, rueckzeile=True, fenster=True)
    class ExistingLogo:
        def hinzufuegen(self, *_args, **_kw):
            return logo_xml
    kopf_h = max(g.top_mm - 4.0 - native._TOP_RAND_MM, 6.0)
    kopf = native._kopf_din(rec, company, ExistingLogo(), kopf_h)
    empf = rec.get('empfaenger') or {}
    meta = rec.get('meta') or {}
    info = []
    if meta.get('nummer'):
        info.append(f"{meta.get('nummer_label', 'Nummer')}: {meta['nummer']}")
    if meta.get('datum'):
        info.append('Datum: ' + str(meta['datum']))
    adresse = native._adressfeld_din(
        u, empf, company, info,
        max(g.top_mm - native._TOP_RAND_MM - kopf_h, 0.1))
    # Default template has header table, empty paragraph, spacer table,
    # and the old unbounded address table. Replace the four as a unit.
    first_index = body.index(elements[0])
    for e in elements[:4]:
        body.remove(e)
    for i, fragment in enumerate((kopf, adresse)):
        wrapped = ('<wrap xmlns:w="' + _W_NS + '">' + fragment + '</wrap>')
        body.insert(first_index + i, list(ET.fromstring(wrapped.encode('utf-8')))[0])
    # The old Word template has 20mm top margin while the native DIN letter
    # starts its header at 12.7mm. Align this built-in template's page geometry
    # too; otherwise the correct address table still starts 7.3mm too low.
    sect = body.find(f'{{{_W_NS}}}sectPr')
    margins = sect.find(f'{{{_W_NS}}}pgMar') if sect is not None else None
    if margins is not None:
        margins.set(f'{{{_W_NS}}}top', '720')
    return True


def _umschlag_spacer(root, rec):
    """{{umschlag_spacer}}: Tabellenzeile mit exakter Höhe (hRule=
    'exact') für das DIN-Adressfeld je Umschlag — die Höhe wird je
    Record gesetzt (DIN lang/C6-5/C5/C4, wie im nativen Brief).

    Die Zeile ENDET auf der Fenster-Oberkante (u['top'] mm ab
    Blattoberkante): Höhe = top minus oberer Seitenrand der Vorlage
    (720 Twips = 12,7 mm, wie generate_templates/__BRIEF_SECT). So
    beginnt die Empfängeradresse exakt am Umschlagfenster."""
    marker_p = None
    for p in root.iter(f"{{{_W_NS}}}p"):
        if _absatz_text(p).strip() == "{{umschlag_spacer}}":
            marker_p = p
            break
    if marker_p is None:
        return
    from documents.layouts import UMSCHLAGE
    u_key = str(rec.get("umschlag") or "din-lang")
    u = UMSCHLAGE.get(u_key, UMSCHLAGE["din-lang"])
    if not u.get("fenster", True):
        # Ohne Fenster: kein Adressfeld-Spacer (Adresse läuft im
        # normalen Briefkopf; Etikett separat).
        _marker_weg(marker_p)
        return
    # oberer Seitenrand der BRIEF-Seitenränder (pgMar top=1134 Twips
    # = 20 mm bei den Systemvorlagen, siehe generate_templates/baue)
    _TOP_RAND_TWIPS = 1134
    from documents.din_brief import geometrie
    mm = max(geometrie(rec.get('brief_form') or 'B').top_mm
             - (_TOP_RAND_TWIPS * 25.4 / 1440.0), 0.0)
    twips = int(round(mm * 1440.0 / 25.4))
    el = marker_p
    while el is not None and el.tag != f"{{{_W_NS}}}tr":
        el = el.getparent()
    if el is None:
        return
    tr_pr = el.find(f"{{{_W_NS}}}trPr")
    if tr_pr is None:
        tr_pr = ET.Element(f"{{{_W_NS}}}trPr")
        el.insert(0, tr_pr)
    hoehe = tr_pr.find(f"{{{_W_NS}}}trHeight")
    if hoehe is None:
        hoehe = ET.SubElement(tr_pr, f"{{{_W_NS}}}trHeight")
    hoehe.set(f"{{{_W_NS}}}val", str(twips))
    hoehe.set(f"{{{_W_NS}}}hRule", "exact")
    _marker_weg(marker_p)


def _design(vorlage=None):
    """Design-Dict für die Vorlage (global + Overrides + Scoped-Override
    der Live-Vorschau) — dieselbe Quelle wie der native Builder."""
    try:
        from documents.layouts import design_fuer
        return design_fuer(vorlage)
    except Exception:
        from documents.settings import DEFAULT_DESIGN
        return dict(DEFAULT_DESIGN)


def _logo_cm(design):
    """Logo-Breite in cm aus dem Design (logo_mm, Default 40)."""
    try:
        cm = float(design.get("logo_mm", 40)) / 10.0
    except (TypeError, ValueError):
        cm = 4.0
    return max(cm, 0.5)


def _logo_rechts(design):
    return str(design.get("logo_pos", "links")).lower() == "rechts"


def _logo_nach_rechts(root):
    """Kopf-Tabelle für logo_pos='rechts' drehen: Der {{firma.logo}}-
    Absatz wandert in die zweite Zelle (rechts), die Firmendaten in die
    erste (links, Ausrichtung links), Zellbreiten werden getauscht —
    analog zum nativen Builder (word_export/native._kopf)."""
    for p in list(root.iter(f"{{{_W_NS}}}p")):
        if _absatz_text(p).strip() != "{{firma.logo}}":
            continue
        logo_tc = p.getparent()
        while logo_tc is not None and logo_tc.tag != f"{{{_W_NS}}}tc":
            logo_tc = logo_tc.getparent()
        if logo_tc is None:
            return
        zeile = logo_tc.getparent()
        if zeile is None or zeile.tag != f"{{{_W_NS}}}tr":
            return
        tcs = zeile.findall(f"{{{_W_NS}}}tc")
        if len(tcs) < 2:
            return
        firma_tc = tcs[1] if tcs[0] is logo_tc else tcs[0]
        if firma_tc is logo_tc:
            return
        logo_kinder = [k for k in list(logo_tc)
                       if k.tag != f"{{{_W_NS}}}tcPr"]
        firma_kinder = [k for k in list(firma_tc)
                        if k.tag != f"{{{_W_NS}}}tcPr"]
        for k in logo_kinder:
            logo_tc.remove(k)
        for k in firma_kinder:
            firma_tc.remove(k)
        for k in firma_kinder:            # Firma → linke Zelle
            logo_tc.append(k)
        for k in logo_kinder:             # Logo → rechte Zelle
            firma_tc.append(k)
            if k.tag == f"{{{_W_NS}}}p":
                ppr = k.find(f"{{{_W_NS}}}pPr")
                if ppr is None:
                    ppr = ET.Element(f"{{{_W_NS}}}pPr")
                    k.insert(0, ppr)
                jc = ppr.find(f"{{{_W_NS}}}jc")
                if jc is None:
                    jc = ET.SubElement(ppr, f"{{{_W_NS}}}jc")
                jc.set(f"{{{_W_NS}}}val", "right")
        # Firmentext jetzt linksbündig:
        for fp in firma_kinder:
            ppr = fp.find(f"{{{_W_NS}}}pPr")
            if ppr is None:
                continue
            jc = ppr.find(f"{{{_W_NS}}}jc")
            if jc is not None:
                jc.set(f"{{{_W_NS}}}val", "left")
        # Zellbreiten tauschen (Firmenblock braucht mehr Platz):
        def _breite(tc_el):
            tcpr = tc_el.find(f"{{{_W_NS}}}tcPr")
            if tcpr is None:
                return None
            return tcpr.find(f"{{{_W_NS}}}tcW")
        w1, w2 = _breite(logo_tc), _breite(firma_tc)
        if w1 is not None and w2 is not None:
            v1, v2 = w1.get(f"{{{_W_NS}}}val"), w2.get(f"{{{_W_NS}}}val")
            if v1 and v2:
                w1.set(f"{{{_W_NS}}}val", v2)
                w2.set(f"{{{_W_NS}}}val", v1)
        return


def _bildmarker_ersetzen(root, marker, bild_xml):
    """Bildmarker als DrawingML einsetzen; ohne Bild den Marker entfernen."""
    for p in list(root.iter(f"{{{_W_NS}}}p")):
        if _absatz_text(p).strip() != marker:
            continue
        for r in list(p.findall(f"{{{_W_NS}}}r")):
            p.remove(r)
        if bild_xml:
            wrapper = ET.fromstring(
                '<w:wrap xmlns:w="' + _W_NS + '" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                + bild_xml + '</w:wrap>')
            run = ET.Element(f"{{{_W_NS}}}r")
            for child in list(wrapper):
                run.append(child)
            p.append(run)
        else:
            _marker_weg(p)


def baue_adress_etikett_pdf(rec, pfad, *, direkt_etikett=False):
    """70×35-mm postal label; A4 stock sheet if no label printer selected.

    Never include internal customer numbers in a postal address. For direct
    thermal printer output the PDF page itself is exactly 70×35mm.
    """
    from documents.din_brief import adresszeilen, pruefe_adresse
    zeilen = pruefe_adresse(adresszeilen(rec.get('empfaenger') or {}))
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas as _canvas
    size = (70*mm, 35*mm) if direkt_etikett else A4
    c = _canvas.Canvas(pfad, pagesize=size)
    x = 3*mm if direkt_etikett else 20*mm
    top = 3*mm if direkt_etikett else 20*mm
    baseline = size[1] - top - 10
    # Up to 6 lines at 11pt/12.7pt, with room for printer's quiet margin.
    for i, line in enumerate(zeilen):
        fontsize = 10
        if c.stringWidth(line, 'Helvetica', fontsize) > 64*mm:
            raise ValueError(f'Adresszeile zu lang für 70-mm-Etikett: {line!r}')
        c.setFont('Helvetica', fontsize)
        c.drawString(x, baseline - i*12.5, line)
    c.showPage()
    c.save()
    return pfad


# ------------------------------------------------- Einstieg

def fuelle_docx(vorlage_pfad, ziel_pfad, rec, company, meta,
                footer_notes="", global_footer="", zusatz_bilder=(),
                design=None):
    """Word-Vorlage füllen: kopiert die Datei und ersetzt alle
    Platzhalter in word/document.xml + Kopf-/Fußzeilen. Zeilenumbrüche
    in Werten werden zu echten Word-Zeilen.

    design: Design-Dict oder Vorlagen-Name (None → 'standard') —
    steuert Logo-Breite (logo_mm) und Logo-Position (logo_pos
    links/rechts) wie beim nativen Builder."""
    shutil.copyfile(vorlage_pfad, ziel_pfad)
    d = design if isinstance(design, dict) else _design(design)
    werte = _werte(rec, company, meta, footer_notes, global_footer)
    items = positionen_mit_ausgabedatum(rec.get("items"), rec)
    from services.word_export import _Bilder
    bilder = _Bilder()
    logo_xml = bilder.hinzufuegen(company.get("logo_path"),
                                  max_cm=_logo_cm(d))
    qr_pfad = None
    zusatz_bilder_xml = []
    for pfad, _name in zusatz_bilder or ():
        xml = bilder.hinzufuegen(pfad, max_cm=14.0)
        if xml:
            zusatz_bilder_xml.append(xml)
    try:
        from core.girocode import girocode_for_record
        qr_pfad, _konto = girocode_for_record(rec)
        qr_xml = bilder.hinzufuegen(qr_pfad, max_cm=2.5)
    except Exception:
        qr_xml = ""
    # Gutschein-Barcode (Code128 aus dem Gutschein-Code) — Marker
    # '{{gutschein.barcode}}'; ohne Code/Fehler bleibt der Marker leer.
    barcode_pfad = None
    try:
        _gs_code = (rec.get("gutschein_code")
                    or (rec.get("rechnungsnummer", "")
                        if rec.get("typ") == "Gutschein" else ""))
        if _gs_code:
            from documents.barcode import code128_png
            barcode_pfad = code128_png(_gs_code)
            barcode_xml = bilder.hinzufuegen(barcode_pfad, max_cm=6.0)
        else:
            barcode_xml = ""
    except Exception:
        barcode_xml = ""
    tmp_out = ziel_pfad + ".fuellen"
    import tempfile
    hotel_bild_dir = tempfile.TemporaryDirectory(prefix="sortware-hotelfotos-")
    try:
        # PayPal uses the same validated residual-EUR QR as the PDF renderer.
        # Its temporary image must live through ZIP assembly and be cleaned on
        # every path, including non-PayPal documents and failed conversion.
        paypal_xml = ""
        try:
            from core.paypal_zahlung import qr_png_data
            import base64
            payload=qr_png_data(rec)
            if payload.startswith("data:image/png;base64,"):
                paypal_pfad=os.path.join(hotel_bild_dir.name,"paypal-qr.png")
                with open(paypal_pfad,"wb") as file:
                    file.write(base64.b64decode(payload.split(",",1)[1],validate=True))
                paypal_xml=bilder.hinzufuegen(paypal_pfad,max_cm=2.5)
        except Exception:
            paypal_xml=""
        with zipfile.ZipFile(vorlage_pfad) as zin:
            namen = zin.namelist()
            root = ET.fromstring(zin.read("word/document.xml"))
            # Word-Roundtrip: zerrissene Marker zuerst reparieren,
            # damit Marker-Erkennung und Ersetzung greifen.
            _marker_zusammenfuehren(root)
            _standard_issuer_beschriftung(root)
            from integrations.reportlab_designer.standard_layout import TEMPLATES, ist_systemquelle
            from pathlib import Path
            key = Path(vorlage_pfad).stem
            if (TEMPLATES / (key + ".docx")).is_file() and ist_systemquelle(vorlage_pfad, key):
                # If an approved template already uses the variable in a
                # header/footer, leave its authored placement unchanged.
                existing = False
                for name in namen:
                    if _DOC_TEILE.match(name) and name != "word/document.xml":
                        other = ET.fromstring(zin.read(name))
                        if any(re.search(r"\{\{\s*(?:beleg\.)?bearbeiter\s*\}\}",
                                         _absatz_text(p)) for p in other.iter(f"{{{_W_NS}}}p")):
                            existing = True
                            break
                if not existing:
                    _standard_issuer_einfuegen(root)
            from documents.reiseoptionen import (hotelblock, hotelbilder, hotelvergleich,
                                            leistungsblock, zusatzvergleich, reiseoptionspreise)
            zusatzvergleich(root, werte)
            leistungsblock(root, werte)
            hotelvergleich(root, werte)
            reiseoptionspreise(root, werte)
            hotelblock(root, werte)
            hotelbilder(root, werte, bilder, hotel_bild_dir.name)
            # Block-Marker (PAAR), einsames {{items}} ODER freie
            # {{item.*}}-Schablonentabelle (Word-Version des Belegs: die
            # Positionstabelle wurde beim Sichern dynamisiert — ohne
            # Marker-Absätze):
            markiert_start = markiert_ende = False
            item_schablone_tbl = None
            for p in root.iter(f"{{{_W_NS}}}p"):
                txt = _absatz_text(p).strip()
                if txt == "{{items}}":
                    markiert_start = True
                elif txt == "{{/items}}":
                    markiert_ende = True
            if not markiert_start:
                for tbl in root.iter(f"{{{_W_NS}}}tbl"):
                    for p in tbl.iter(f"{{{_W_NS}}}p"):
                        if "{{item." in _absatz_text(p):
                            item_schablone_tbl = tbl
                            break
                    if item_schablone_tbl is not None:
                        break
            if markiert_start:
                _items_block(root, items)
            elif item_schablone_tbl is not None:
                # Freie Schablonentabelle: Zeile mit {{item.*}} je
                # Position duplizieren (wie _items_in_tabelle), ohne
                # Marker-Absätze zu erwarten.
                _items_schablone_tabelle(root, items)
            else:
                _items_allein(root, werte["items_namen"])
            _setze_footer_marken(root)
            if (str(rec.get('typ', '')).casefold() == 'brief'
                    and os.path.abspath(vorlage_pfad) == os.path.abspath(
                        os.path.join(os.path.dirname(__file__), 'templates', 'brief.docx'))):
                _brief_standard_din(root, rec, company, logo_xml)
            _umschlag_spacer(root, rec)
            if _logo_rechts(d):
                _logo_nach_rechts(root)
            _bildmarker_ersetzen(root, "{{firma.logo}}", logo_xml)
            _bildmarker_ersetzen(root, "{{zahlung.qr}}", qr_xml)
            _bildmarker_ersetzen(root, "{{zahlung.paypal_qr}}", paypal_xml)
            _bildmarker_ersetzen(root, "{{gutschein.barcode}}", barcode_xml)
            _bildmarker_ersetzen(root, "{{dokument.bilder}}",
                                 "".join(zusatz_bilder_xml))
            _ersetze_im_baum(root, werte)
            neue_teile = {"word/document.xml": ET.tostring(
                root, xml_declaration=True, encoding="UTF-8",
                standalone=True)}
            for name in namen:
                if _DOC_TEILE.match(name) and name != "word/document.xml":
                    r2 = ET.fromstring(zin.read(name))
                    _marker_zusammenfuehren(r2)
                    _standard_issuer_beschriftung(r2)
                    _ersetze_im_baum(r2, werte)
                    neue_teile[name] = ET.tostring(
                        r2, xml_declaration=True, encoding="UTF-8",
                        standalone=True)
            rel_name = "word/_rels/document.xml.rels"
            if bilder.dateien and rel_name in namen:
                rel_root = ET.fromstring(zin.read(rel_name))
                rels = ET.fromstring(
                    '<wrap xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    + bilder.rels_teile() + '</wrap>')
                for rel in list(rels):
                    rel_root.append(rel)
                neue_teile[rel_name] = ET.tostring(
                    rel_root, xml_declaration=True, encoding="UTF-8",
                    standalone=True)
            ct_name = "[Content_Types].xml"
            if bilder.dateien and ct_name in namen:
                ct_root = ET.fromstring(zin.read(ct_name))
                defaults = ET.fromstring(
                    '<wrap xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                    + bilder.content_types() + '</wrap>')
                bekannte = {e.get("Extension") for e in
                            ct_root.findall("{http://schemas.openxmlformats.org/package/2006/content-types}Default")}
                for item in list(defaults):
                    if item.get("Extension") not in bekannte:
                        ct_root.append(item)
                neue_teile[ct_name] = ET.tostring(
                    ct_root, xml_declaration=True, encoding="UTF-8",
                    standalone=True)
            with zipfile.ZipFile(tmp_out, "w", zipfile.ZIP_DEFLATED) as zout:
                for name in namen:
                    if name in neue_teile:
                        zout.writestr(name, neue_teile[name])
                    else:
                        zout.writestr(name, zin.read(name))
                bilder.schreibe(zout)
        os.replace(tmp_out, ziel_pfad)
    except Exception:
        try:
            os.remove(tmp_out)
        except OSError:
            pass
        raise
    finally:
        hotel_bild_dir.cleanup()
        if qr_pfad:
            try:
                os.remove(qr_pfad)
            except OSError:
                pass
        if barcode_pfad:
            try:
                os.remove(barcode_pfad)
            except OSError:
                pass
    return ziel_pfad
