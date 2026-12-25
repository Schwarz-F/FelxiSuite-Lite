"""Optionale Vertragsangaben und fallbezogene Vollständigkeitshinweise.

Keine automatische rechtliche Einstufung: Der Vertragstitel oder die
Auftragsart sagt nichts über Verbraucherstatus oder Abschlussweg aus.
"""

MAX_TEXTLAENGE = 2500

DETAIL_FELDER = (
    ("umfang", "Leistungsumfang, Ort und Ausschlüsse", "Leistung und Anlagen"),
    ("anlagen", "Anlagen und maßgebliche Fassungen", "Leistung und Anlagen"),
    ("mitwirkung", "Mitwirkung und Zuständigkeiten", "Leistung und Anlagen"),
    ("abnahme", "Abnahme und Mängelmeldung, falls einschlägig", "Leistung und Anlagen"),
    ("preisgrundlage", "Preisgrundlage, Steuern und Abrechnung", "Preis und Laufzeit"),
    ("zusatzkosten", "Zusatzkosten (ggf. keine) und Berechnung", "Preis und Laufzeit"),
    ("zahlungsbedingungen", "Zahlungs- und Leistungsbedingungen", "Preis und Laufzeit"),
    ("laufzeit", "Laufzeit, Mindestbindung und Verlängerung", "Preis und Laufzeit"),
    ("kuendigung", "Kündigung und Beendigung", "Preis und Laufzeit"),
    ("abruf", "Einzelabruf, Freigaben und Mindestmenge", "Rahmen und Wartung"),
    ("wartung", "Wartungsobjekte, Intervalle und Servicefenster", "Rahmen und Wartung"),
    ("reaktion", "Störmeldung, Reaktions- und Wiederherstellungszeit", "Rahmen und Wartung"),
    ("haftung", "Haftung und Gewährleistung, falls vereinbart", "Weitere Vereinbarungen"),
    ("vertraulichkeit", "Vertraulichkeit und Datenschutz, falls vereinbart", "Weitere Vereinbarungen"),
    ("nutzungsrechte", "Nutzungsrechte, falls vereinbart", "Weitere Vereinbarungen"),
    ("vertretung", "Vertretung und Unterzeichnende", "Annahme und Verbraucherinformationen"),
    ("annahme", "Annahme des Vertrags und Ablauf", "Annahme und Verbraucherinformationen"),
    ("kontakt", "Anbieteranschrift und Kontakt (Telefon, ggf. E-Mail)", "Annahme und Verbraucherinformationen"),
    ("beschwerden", "Beschwerdeanschrift und Verfahren, falls relevant", "Annahme und Verbraucherinformationen"),
    ("informationsnachweis", "Interner Nachweis separat bereitgestellter Informationen", "Annahme und Verbraucherinformationen"),
    ("widerruf_hinweis", "Widerrufsbelehrung oder Hinweis auf eine Ausnahme", "Annahme und Verbraucherinformationen"),
    ("widerruf_muster", "Muster-Widerrufsformular oder benannte Anlage", "Annahme und Verbraucherinformationen"),
)

AUSWAHL_FELDER = {
    "abschlussart": ("Abschlusskontext", (
        ("", "Nicht festgelegt"), ("b2b", "Zwischen Unternehmen"),
        ("b2c_vorort", "Verbrauchervertrag im Geschäft"),
        ("b2c_fern", "Verbrauchervertrag im Fernabsatz"),
        ("b2c_ausserhalb", "Verbrauchervertrag außerhalb von Geschäftsräumen"),
    )),
    "widerruf": ("Widerrufsrecht im konkreten Fall", (
        ("", "Noch nicht eingeordnet"),
        ("besteht", "Widerrufsrecht besteht"),
        ("ausnahme", "Kein Widerrufsrecht (Ausnahme geprüft)"),
    )),
}


def feld_passt(key, vertragstyp=None, daten=None):
    """Eignung eines Feldes, ohne früher gespeicherte Werte zu verändern."""
    fall = (daten or {}).get("abschlussart", "")
    typ = str(vertragstyp or "").strip().casefold()
    if key in {"widerruf", "widerruf_hinweis", "widerruf_muster"}:
        return fall in {"b2c_fern", "b2c_ausserhalb"}
    if key in {"beschwerden", "informationsnachweis"}:
        return fall.startswith("b2c_")
    ist_rahmen = "rahmenvertrag" in typ or "ramenvertrag" in typ
    ist_wartung = "wartungsvertrag" in typ
    ist_dienst = "dienstleistungsvertrag" in typ
    if key == "abruf" and (ist_wartung or ist_dienst):
        return False
    if key in {"wartung", "reaktion"} and (ist_rahmen or ist_dienst):
        return False
    return True


def automatisch_im_pdf(key, vertragstyp=None, daten=None):
    """Nur automatisch eingefügte Bausteine begrenzen, nicht explizite Vorlagenbindungen."""
    return key != "informationsnachweis" and feld_passt(key, vertragstyp, daten)


def bereinigen(daten):
    """Nur bekannte, ausdrücklich eingegebene Felder am Entwurf speichern."""
    if not daten:
        return {}
    if not isinstance(daten, dict):
        raise ValueError("Vertragsangaben müssen als Formularwerte vorliegen.")
    stand = {}
    for key, label, _gruppe in DETAIL_FELDER:
        value = daten.get(key)
        if value is None:
            continue
        if not isinstance(value, str):
            raise ValueError(f"{label}: Bitte einen Text eingeben.")
        wert = value.replace("\r\n", "\n").replace("\r", "\n").strip()
        if len(wert) > MAX_TEXTLAENGE:
            raise ValueError(f"{label}: Höchstens {MAX_TEXTLAENGE} Zeichen eingeben.")
        if wert:
            stand[key] = wert
    for key, (label, optionen) in AUSWAHL_FELDER.items():
        wert = daten.get(key)
        if wert in (None, ""):
            continue
        if not isinstance(wert, str) or wert not in {option for option, _ in optionen}:
            raise ValueError(f"{label}: Bitte eine vorhandene Option wählen.")
        stand[key] = wert
    return stand


def ausgabe_hinweise(daten, werte=None, profil=None):
    """Prüft nur dokumentierte Angaben im ausdrücklich ausgewählten Fall.

    Textinhalte, gesetzliche Ausnahmen und bereits erfüllte Rechtspflichten
    bewertet das Programm nicht. Der interne Nachweis ist eine bewusste
    alternative Dokumentation, keine vom Programm erteilte Rechtsfreigabe.
    """
    angaben = bereinigen(daten)
    fall = angaben.get("abschlussart")
    if fall not in {"b2c_vorort", "b2c_fern", "b2c_ausserhalb"}:
        return []
    werte = werte or {}
    remote = fall in {"b2c_fern", "b2c_ausserhalb"}
    separat = bool(angaben.get("informationsnachweis"))
    hinweise = []
    if not werte.get("auftragnehmer"):
        hinweise.append("Anbieter eindeutig bezeichnen.")
    if not (werte.get("leistung") or angaben.get("umfang")):
        hinweise.append("Wesentliche Eigenschaften der Leistung beschreiben.")
    if not separat and not angaben.get("kontakt"):
        hinweise.append("Anbieteranschrift und Kontakt eintragen oder separate Bereitstellung dokumentieren.")
    if not separat and not angaben.get("preisgrundlage"):
        hinweise.append("Gesamtpreis einschließlich Steuern und Abgaben oder Preisberechnung dokumentieren.")
    if remote:
        if not separat and not angaben.get("zahlungsbedingungen"):
            hinweise.append("Zahlungs- und Leistungsbedingungen angeben oder separat dokumentieren.")
        rechte = angaben.get("widerruf")
        if not rechte:
            hinweise.append("Widerrufsrecht für diesen Abschluss konkret einordnen.")
        elif not angaben.get("widerruf_hinweis"):
            hinweise.append("Widerrufsbelehrung bzw. zutreffenden Hinweis auf die geprüfte Ausnahme angeben.")
        if rechte == "besteht" and not angaben.get("widerruf_muster"):
            hinweise.append("Muster-Widerrufsformular oder die dazu übermittelte Anlage bezeichnen.")
    return hinweise
