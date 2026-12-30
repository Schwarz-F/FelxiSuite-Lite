"""Field metadata only, shared with the standalone designer; no record access."""
WORD_FIELDS = {
    "mitarbeiter": ("Mitarbeiter", "name:Name;personalnummer:Personalnummer;abteilung:Abteilung"),
    "reise": ("Reise", "beginn_datum:Beginn der Reise;beginn_uhrzeit:Beginn – Uhrzeit;ende_datum:Ende der Reise;ende_uhrzeit:Ende – Uhrzeit;ziel:Reiseziel;zweck:Reisezweck;erstattung_via:Erstattung über;auszahlungsdetails:Auszahlungsdetails"),
    "reise.kosten": ("Reisekosten", "fahrt:Fahrtkosten;uebernachtung:Übernachtungskosten;verpflegung:Verpflegungspauschale;bewirtung:Bewirtungskosten;sonstige:Sonstige Kosten;gesamt:Gesamtkosten"),
    "reise.beleg": ("Reisebelege", "fahrt:Beleg Fahrtkosten;uebernachtung:Beleg Übernachtung;verpflegung:Beleg Verpflegung;bewirtung:Beleg Bewirtung;sonstige:Beleg sonstige Kosten"),
    "aenderung": ("Rechnungskorrektur", "fuer:Ursprüngliche Rechnungsnummer;betrag_vorher:Betrag vorher;betrag_nachher:Betrag nachher;differenz:Differenz;details:Änderungen im Detail;aussteller:Aussteller;hinweis:Hinweis zur Eingangsrechnung"),
    "empfaenger": ("Empfänger", "name:Name;kundennr:Kundennummer;adresse:Adresse;land:Land;email:E-Mail;telefon:Telefon"),
    "kasse": ("Kasse und Zahlung", "zahlart:Zahlungsart;zeitpunkt:Zahlungszeitpunkt;trinkgeld:Trinkgeld;rueckgeld:Rückgeld;terminal:Terminal;gegeben:Gegebener Betrag;karte:Karte"),
    "lieferung": ("Lieferung", "datum:Lieferdatum;methode:Liefermethode;tracking:Sendungsverfolgung"),
    "abo": ("Abonnement", "intervall:Intervall;laufzeit:Laufzeit;abrechnung:Abrechnung"),
    "gutschein": ("Gutschein", "wert:Wert;code:Code;barcode:Barcode"),
    "rabatt": ("Rabatt", "wert:Wert;einheit:Einheit"),
    "item": ("Word-Positionszeilen", "pos:Position;name:Bezeichnung;leistungsdatum:Leistungsdatum;beschreibung:Beschreibung;artikelnr:Artikelnummer;menge:Menge;einheit:Einheit;preis:Einzelpreis;rabatt:Positionsrabatt;gesamt:Gesamtbetrag;mwst:Mehrwertsteuer"),
    "": ("Beleg (Word)", "typ:Dokumenttyp;titel:Titel;nummer:Belegnummer;nummer_label:Nummernbezeichnung;datum:Belegdatum;bearbeiter:Issuer;faellig:Fälligkeitsdatum;bestellnr:Bestellnummer;referenz:Belegreferenz;zahlung_zeilen:Zahlungsinformationen;summe_netto:Nettosumme;mwst_summe:Umsatzsteuer;summe_brutto:Bruttosumme;summe_bezahlt:Bereits bezahlt;saldo:Offener Saldo (vorzeichenbehaftet);saldo_bezeichnung:Saldenbezeichnung;saldo_anzeige:Anzeige Saldo oder R\u00fcckzahlung;mwst_zeilen:Steueraufschlüsselung;preise_anzeigen:Preise anzeigen;intro_text:Einleitung;anrede:Anrede;spende_text:Spendenquittung;empfang_text:Zahlungsnachweis;dokumente:Auftragsdokumente;verlauf:Auftragsverlauf;abbruch_grund:Abbruchgrund;unterschrift:Unterschrift;bemerkung:Bemerkung;global_footer:Globale Fußzeile;footer_notes:Fußnotizen;datum_heute:Heutiges Datum"),
    "firma": ("Unternehmen", "ustid:USt-IdNr. (Word);logo:Firmenlogo"),
    "zahlung": ("Zahlung", "qr:Girocode;paypal_qr:PayPal-QR"),
    "anzahlung": ("Anzahlungszeilen", "datum:Zahlungsdatum;beschreibung:Zahlungsart und Referenz;betrag:Betrag der Anzahlung"),
    "dokument": ("Dokument", "bilder:Dokumentbilder"),
}


def word_felder():
    return [{"key": f"{prefix}.{key}" if prefix else key, "label": label,
             "category": prefix or "word_beleg", "categoryLabel": title}
            for prefix, (title, values) in WORD_FIELDS.items()
            for key, label in (entry.split(":", 1) for entry in values.split(";"))]
