"""Konfigurierbare Erfassungsmasken für Dokumente und Aufträge.

Keine Qt-Abhängigkeit: Formulare lassen sich testen, versionieren und in
SQLite über die bestehenden Typ-Registries speichern. Die Schlüssel der
Zusatzfelder sind zugleich die Platzhalter in Word, z.B. {{reise.ziel}}.
"""
import re
import zipfile
from pathlib import Path

SCHLUESSEL = re.compile(r"^[a-zA-Z_][a-zA-Z_0-9]*(?:\.[a-zA-Z_][a-zA-Z_0-9]*)*$")
MARKER = re.compile(r"\{\{\s*([a-zA-Z_][\w.]*)\s*\}\}")
# Dieselben registrierten Feldtypen gelten im Dokument- und Daten-Designer.
# Beschriftungen/IDs werden zentral in der Komponentenregistry gepflegt.
from core.anpassbarkeit_komponenten import formular_feldtypen
TYPEN = formular_feldtypen()
BEREICHE = {
    "kopf": "Dokument / Auftrag",
    "empfaenger": "Empfänger",
    "positionen": "Positionen",
    "text": "Freitext",
    "summe": "Gutscheinwert",
    "bemerkung": "Bemerkung",
    "zahlung": "Zahlung",
    "skonto": "Skonto",
    "rechnungsangaben": "Lieferung und Leistung",
}
DEFAULT_TABS = [
    {"titel": "Allgemein", "bereiche": ["kopf", "empfaenger"]},
    {"titel": "Positionen", "bereiche": ["positionen", "text", "summe"]},
    {"titel": "Weitere Angaben", "bereiche": ["bemerkung", "zahlung", "skonto"]},
]
# Vom nativen Word-Renderer automatisch aufgelöste Schlüssel.
SYSTEM_PREFIXE = ("firma.", "empfaenger.", "item.", "kasse.", "rabatt.",
                  "lieferung.", "gutschein.", "abo.", "angebot.", "aenderung.")
SYSTEM_FELDER = {
    "typ", "titel", "nummer", "nummer_label", "datum", "faellig", "bestellnr", "referenz",
    "bestellnr_label", "intro_text", "anrede", "zahlung_zeilen", "preise_anzeigen",
    "unterschrift", "summe_netto", "mwst_summe", "summe_brutto", "mwst_zeilen",
    "spende_text", "empfang_text", "dokumente", "verlauf", "abbruch_grund",
    "items", "freitext", "bemerkung", "global_footer", "datum_heute",
    "zahlung.qr", "dokument.bilder", "footer_notes", "summe_bezahlt", "saldo",
}


def validiere_tabs(tabs, empfaenger_anzeigen=True):
    if not isinstance(tabs, list):
        raise ValueError("Tabs müssen eine Liste sein")
    ergebnis, titel_gesehen, bereiche_gesehen = [], set(), set()
    for tab in tabs:
        titel = str(tab.get("titel", "")).strip()
        if not titel or len(titel) > 60 or titel in titel_gesehen:
            raise ValueError(f"Ungültiger oder doppelter Tab-Name: {titel!r}")
        titel_gesehen.add(titel)
        bereiche = tab.get("bereiche", [])
        if not isinstance(bereiche, list):
            raise ValueError("Bereiche müssen eine Liste sein")
        for b in bereiche:
            if b not in BEREICHE or b in bereiche_gesehen:
                raise ValueError(f"Unbekannter oder doppelter Bereich: {b!r}")
            bereiche_gesehen.add(b)
        # Optionale Gruppenüberschrift pro Registerkarte. Alte Konfigurationen
        # ohne dieses Attribut behalten die Standardüberschrift.
        feldtitel = str(tab.get("feldtitel") or "").strip()
        if len(feldtitel) > 100 or "\n" in feldtitel or "\r" in feldtitel:
            raise ValueError("Die Überschrift eigener Felder darf höchstens 100 Zeichen lang sein")
        eintrag = {"titel": titel, "bereiche": list(bereiche)}
        if feldtitel:
            eintrag["feldtitel"] = feldtitel
        ergebnis.append(eintrag)
    if not ergebnis:
        raise ValueError("Mindestens ein Tab ist erforderlich")
    # Der erste Tab ist unveränderlich "Allgemein" und trägt den Typ.
    allgemein = next((t for t in ergebnis if t["titel"] == "Allgemein"), None)
    if allgemein is None:
        allgemein = {"titel": "Allgemein", "bereiche": []}
        ergebnis.insert(0, allgemein)
    else:
        ergebnis.remove(allgemein)
        ergebnis.insert(0, allgemein)
    # Dokumenttyp/Auftragsart dürfen nicht aus dem Pflicht-Tab wandern.
    for tab in ergebnis:
        if tab is not allgemein:
            for pflichtbereich in ("kopf", "empfaenger"):
                if pflichtbereich in tab["bereiche"]:
                    tab["bereiche"].remove(pflichtbereich)
    # Beide Pflichtbereiche gehören in »Allgemein«, ihre Position
    # innerhalb dieser Registerkarte ist jedoch bewusst sortierbar.
    # Nur FALLS sie fehlen, ergänzen wir sie an einer sinnvollen Stelle.
    # Früher wurden sie bei jeder Validierung zwangsweise an Position
    # 0/1 eingesetzt; dadurch wirkte die Drag&Drop-Sortierung kaputt.
    if "kopf" not in allgemein["bereiche"]:
        allgemein["bereiche"].insert(0, "kopf")
    if not empfaenger_anzeigen:
        allgemein["bereiche"] = [key for key in allgemein["bereiche"]
                                  if key != "empfaenger"]
    elif "empfaenger" not in allgemein["bereiche"]:
        i = allgemein["bereiche"].index("kopf") + 1
        allgemein["bereiche"].insert(i, "empfaenger")
    # Nur der Dokument-/Auftragstyp ist verpflichtend. Früher wurden hier
    # ALLE nicht zugeordneten Standardbereiche automatisch auf „Allgemein“
    # ergänzt. Nach dem bewussten Entfernen erschienen diese so beim nächsten
    # Öffnen erneut (und konnten dort scheinbar doppelt vorkommen).
    # Optionale Bereiche bleiben daher wirklich abgewählt.
    return ergebnis


def validiere_felder(felder, tabs=None):
    if not isinstance(felder, list):
        raise ValueError("Felder müssen eine Liste sein")
    titel = {t["titel"] for t in (tabs or DEFAULT_TABS)}
    keys, result = set(), []
    # Auch von Datenbankfeldern exportierte Word-Variablen müssen eindeutig sein.
    ausgabe_keys = set()
    for f in felder:
        key = str(f.get("key", "")).strip()
        if not SCHLUESSEL.fullmatch(key) or key in keys or key in SYSTEM_FELDER \
                or any(key.startswith(p) for p in SYSTEM_PREFIXE):
            raise ValueError(f"Ungültige, doppelte oder reservierte Variable: {key!r}")
        typ = str(f.get("typ") or "Text")
        if typ not in TYPEN:
            raise ValueError(f"Ungültiger Feldtyp: {typ!r}")
        tab = str(f.get("tab") or next(iter(titel), "Allgemein"))
        if tab not in titel:
            raise ValueError(f"Der Tab {tab!r} ist nicht definiert")
        label = str(f.get("label") or key).strip()
        if not label or len(label) > 100:
            raise ValueError("Ungültige Feldbeschriftung")
        feld = {"key": key, "label": label, "typ": typ, "tab": tab,
                "pflicht": bool(f.get("pflicht", False)),
                "optionen": str(f.get("optionen", "")),
                "standard": str(f.get("standard", ""))}
        # Conditional visibility can be configured for any custom field.
        condition = f.get("sichtbar_wenn") or {}
        if condition:
            if not isinstance(condition, dict) or not isinstance(condition.get("feld"), str) \
                    or not isinstance(condition.get("werte"), list):
                raise ValueError(f"Ungültige Anzeigebedingung für {key}")
            feld["sichtbar_wenn"] = {"feld": condition["feld"],
                                      "werte": [str(x).strip() for x in condition["werte"] if str(x).strip()]}
        # A lookup's copied values may be edited after the lookup (e.g. staff number).
        if typ == "Datensatz-Auswahl":
            feld["editierbare_quellfelder"] = [str(x) for x in f.get("editierbare_quellfelder", [])]

        if typ == "Datensatz-Auswahl":
            from core.formular_quellen import QUELLEN, validiere_zuordnungen, freigegebene_felder
            quelle = str(f.get("quelle") or "").strip()
            if quelle not in QUELLEN:
                raise ValueError(f"Unbekannte Datenquelle: {quelle!r}")
            feld["quelle"] = quelle
            feld["bankdaten_erlaubt"] = bool(f.get("bankdaten_erlaubt", False))
            erlaubt = freigegebene_felder(quelle, feld["bankdaten_erlaubt"])
            suchfelder = f.get("suchfelder") or list(QUELLEN[quelle]["suche"])
            if not isinstance(suchfelder, list) or not suchfelder or any(
                    x not in erlaubt for x in suchfelder):
                raise ValueError(f"Ungültige Suchfelder für {quelle!r}")
            feld["suchfelder"] = list(dict.fromkeys(suchfelder))
            feld["anzeigefeld"] = str(f.get("anzeigefeld") or QUELLEN[quelle]["anzeige"])
            if feld["anzeigefeld"] not in erlaubt:
                raise ValueError("Ungültiges Anzeigefeld")
            feld["zuordnungen"] = validiere_zuordnungen(
                quelle, f.get("zuordnungen") or {}, feld["bankdaten_erlaubt"])
            # Gruppenanzeige: mehrere beschriftete Werte bei einer einzigen Suche.
            # In alten Formularen wurde diese Liste noch nicht gespeichert.
            sichtbar = f.get("anzeigen_felder")
            if sichtbar is None:
                sichtbar = list(feld["zuordnungen"])
            if not isinstance(sichtbar, list) or any(
                    not isinstance(x, str) or x not in erlaubt
                    for x in sichtbar):
                raise ValueError("Ungültige Gruppenfelder der Datensatzsuche")
            feld["anzeigen_felder"] = list(dict.fromkeys(sichtbar))
            if any(x not in feld["anzeigen_felder"] for x in feld["editierbare_quellfelder"]):
                raise ValueError("Nur angezeigte Gruppenfelder dürfen änderbar sein")
            # Systemspalten können zusätzlich sichtbare Eingabefelder füllen.
            # Erst nach der gesamten Feldliste validieren (auch spätere Ziele).
            feld["formular_zuordnungen"] = f.get("formular_zuordnungen") or {}
            for variable in feld["zuordnungen"].values():
                if variable == key:
                    raise ValueError("Die Auswahlvariable darf nicht gleichzeitig ein Zielfeld sein")
                if variable in keys or variable in ausgabe_keys:
                    raise ValueError(f"Doppelte Word-Variable: {variable}")
                ausgabe_keys.add(variable)
        if key in ausgabe_keys:
            raise ValueError(f"Word-Variable ist schon als Datenfeld vergeben: {key}")
        result.append(feld)
        keys.add(key)
    # Validate dependencies only after all keys are known; prevent hidden required fields.
    by_key = {f["key"]: f for f in result}
    for feld in result:
        cond = feld.get("sichtbar_wenn")
        if cond and (cond["feld"] == feld["key"] or cond["feld"] not in by_key
                     or by_key[cond["feld"]]["typ"] != "Auswahl"):
            raise ValueError(f"Anzeigebedingung muss ein anderes Auswahlfeld referenzieren: {feld['key']}")
    from core.formular_quellen import pruefe_formular_ziele
    for feld in result:
        if feld["typ"] == "Datensatz-Auswahl":
            feld["formular_zuordnungen"] = pruefe_formular_ziele(
                feld["quelle"], feld["key"], feld["formular_zuordnungen"], result)
    return result


def feld_sichtbar(feld, werte):
    """Pure function for per-document conditional fields, no eval()."""
    cond = feld.get("sichtbar_wenn") or {}
    if not cond:
        return True
    value = str((werte or {}).get(cond.get("feld", ""), "")).strip().casefold()
    return value in {str(v).strip().casefold() for v in cond.get("werte", [])}


def formular_felder_zwischenablage(felder):
    """Portable, versioned payload. Never uses pickle or executes content."""
    import json
    return json.dumps({"format": "sortware-formfields-v1", "felder": list(felder)}, ensure_ascii=False)


def formular_felder_einfuegen(payload, bestehende_keys, ziel_tab):
    """Paste fields with independent keys; preserve all safe configuration."""
    import json
    from copy import deepcopy
    from core.formular_quellen import QUELLEN
    if not isinstance(payload, str) or len(payload) > 400_000:
        raise ValueError("Zwischenablage ist zu groß oder ungültig")
    data = json.loads(payload)
    if not isinstance(data, dict) or data.get("format") != "sortware-formfields-v1":
        raise ValueError("Keine Sortware-Formularfelder in der Zwischenablage")
    felder = data.get("felder")
    if not isinstance(felder, list) or len(felder) > 100:
        raise ValueError("Ungültige Anzahl kopierter Felder")
    occupied = set(bestehende_keys)
    # Group variables and their generated targets must not collide.
    copied = []
    for original in felder:
        if not isinstance(original, dict):
            raise ValueError("Ungültige kopierte Felddaten")
        item = deepcopy(original)
        key = str(item.get("key", ""))
        if not SCHLUESSEL.fullmatch(key):
            raise ValueError("Ungültiger Feldschlüssel")
        new_key = key
        i = 2
        while new_key in occupied:
            new_key = f"{key}_kopie{i}"
            i += 1
        item["key"] = new_key
        item["tab"] = ziel_tab
        occupied.add(new_key)
        copied.append(item)
    # Source lookup output variables are independent Word variables, and
    # therefore also require renaming on a copied lookup group.
    for item in copied:
        if item.get("typ") != "Datensatz-Auswahl":
            continue
        mapped = {}
        for source, target in (item.get("zuordnungen") or {}).items():
            result = target
            n = 2
            while result in occupied:
                result = f"{target}_kopie{n}"
                n += 1
            mapped[source] = result
            occupied.add(result)
        item["zuordnungen"] = mapped
    # Remap conditional references when copying a group together.
    remap = {src["key"]: dst["key"] for src, dst in zip(felder, copied)}
    for item in copied:
        cond = item.get("sichtbar_wenn")
        if cond and cond.get("feld") in remap:
            cond["feld"] = remap[cond["feld"]]
        if item.get("typ") == "Summe":
            item["optionen"] = ",".join(
                remap.get(source.strip(), source.strip()) for source in
                str(item.get("optionen") or "").split(",") if source.strip())
    return copied


def _zahl(value):
    try:
        return float(str(value or "0").strip().replace(" ", "").replace(",", "."))
    except (ValueError, TypeError):
        return 0.0


def form_werte(felder, werte):
    """Typkonvertierung und sichere Summenfelder; kein eval()."""
    werte = werte if isinstance(werte, dict) else {}
    result = {}
    for f in felder:
        key = f["key"]
        raw = (werte.get(key, f.get("standard", "")) if feld_sichtbar(f, werte) else "")
        if f["typ"] == "Ja/Nein":
            value = raw is True or str(raw).lower() in ("1", "true", "ja", "yes")
        elif f["typ"] in ("Betrag", "Zahl"):
            value = _zahl(raw)
        elif f["typ"] == "Summe":
            # Summe der durch Komma getrennten anderen Variablenschlüssel.
            namen = [x.strip() for x in f.get("optionen", "").split(",") if x.strip()]
            value = round(sum(_zahl(result.get(n, werte.get(n, 0))) for n in namen), 2)
        else:
            value = str(raw or "")
        result[key] = value
    return result



def leere_suchvariablen(felder, werte):
    """Bekannte Word-Zielvariablen ohne Datensatzauswahl leer vorbelegen.

    Ohne Datensatzauswahl gibt es noch keine Quellwerte; der Word-Renderer
    würde sonst {{mitarbeiter.name}} und ähnliche Platzhalter drucken.
    Nur explizit im Formular konfigurierte Zielvariablen werden ergänzt.
    Bereits vorhandene (auch manuell korrigierte) Werte haben Vorrang.
    """
    result = dict(werte or {})
    for f in felder or []:
        if not isinstance(f, dict) or f.get("typ") != "Datensatz-Auswahl":
            continue
        for word_key in (f.get("zuordnungen") or {}).values():
            if isinstance(word_key, str) and SCHLUESSEL.fullmatch(word_key):
                result.setdefault(word_key, "")
    return result

def word_werte(werte):
    """Nur validierte benutzerdefinierte Platzhalter, keine Systemüberschreibung."""
    result = {}
    for key, value in (werte or {}).items():
        if not SCHLUESSEL.fullmatch(str(key)) or key in SYSTEM_FELDER or \
                any(key.startswith(p) for p in SYSTEM_PREFIXE):
            continue
        if isinstance(value, bool):
            result[key] = "Ja" if value else ""
        elif isinstance(value, float):
            result[key] = f"{value:.2f}".replace(".", ",")
        else:
            result[key] = str(value or "")
    return result


def vorlagen_variablen(pfad):
    """Platzhalter aus allen Word-XML-Teilen (auch Header/Footer) lesen."""
    result = set()
    with zipfile.ZipFile(pfad) as z:
        if "word/document.xml" not in z.namelist():
            raise ValueError("Keine gültige DOCX-Hauptdatei")
        for name in z.namelist():
            if re.fullmatch(r"word/(document|header\d*|footer\d*)\.xml", name):
                import lxml.etree as ET
                root = ET.fromstring(z.read(name))
                ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t"
                # Absätze zusammenfügen: Word darf Platzhalter in Runs aufteilen.
                pns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"
                for p in root.iter(pns):
                    text = "".join(t.text or "" for t in p.iter(ns))
                    result.update(MARKER.findall(text))
    return sorted(result)


def unbekannte_variablen(pfad, bestehende=()):
    bekannt = set(SYSTEM_FELDER) | set(bestehende)
    return [k for k in vorlagen_variablen(pfad) if k not in bekannt
            and not any(k.startswith(p) for p in SYSTEM_PREFIXE)
            and SCHLUESSEL.fullmatch(k)]


def beispiel_reisekosten():
    """Aus dem mitgelieferten Word-Muster abgeleitet, ohne automatische Installation."""
    tabs = [
        {"titel": "Allgemein", "bereiche": ["kopf"]},
        {"titel": "Mitarbeiter", "bereiche": []},
        {"titel": "Reisedaten", "bereiche": []},
        {"titel": "Kosten & Belege", "bereiche": []},
        {"titel": "Abschluss", "bereiche": ["bemerkung", "zahlung", "skonto", "positionen", "text", "summe"]},
    ]
    fields = []
    fields.append(dict(key="mitarbeiter.auswahl", label="Mitarbeiter auswählen",
                       typ="Datensatz-Auswahl", tab="Mitarbeiter",
                       bankdaten_erlaubt=True,
                       quelle="mitarbeiter", suchfelder=["name", "persnr", "abteilung"],
                       anzeigefeld="name", zuordnungen={
                           "name": "mitarbeiter.name",
                           "persnr": "mitarbeiter.personalnummer",
                           "abteilung": "mitarbeiter.abteilung",
                           "iban": "mitarbeiter.iban", "bic": "mitarbeiter.bic",
                           "bankname": "mitarbeiter.bankname"},
                       anzeigen_felder=["persnr", "abteilung", "iban", "bic", "bankname"],
                       editierbare_quellfelder=["persnr"]))
    for key, label, typ in (
        ("reise.beginn_datum", "Beginn", "Datum"),
        ("reise.beginn_uhrzeit", "Beginn Uhrzeit", "Uhrzeit"),
        ("reise.ende_datum", "Ende", "Datum"),
        ("reise.ende_uhrzeit", "Ende Uhrzeit", "Uhrzeit"),
        ("reise.ziel", "Reiseziel", "Text"),
        ("reise.zweck", "Reisezweck", "Mehrzeilig"),
    ):
        fields.append(dict(key=key, label=label, typ=typ, tab="Reisedaten"))
    kategorien = ["fahrt", "uebernachtung", "verpflegung", "bewirtung", "sonstige"]
    for kat in kategorien:
        titel = kat.replace("ue", "ü").capitalize()
        fields.extend([dict(key=f"reise.kosten.{kat}", label=f"{titel} (EUR)",
                            typ="Betrag", tab="Kosten & Belege"),
                       dict(key=f"reise.belegnr.{kat}", label=f"Beleg-Nr. {titel}",
                            typ="Text", tab="Kosten & Belege")])
    fields.append(dict(key="reise.kosten.gesamt", label="Gesamtkosten (EUR)",
                       typ="Summe", tab="Kosten & Belege",
                       optionen=",".join(f"reise.kosten.{x}" for x in kategorien)))
    fields.append(dict(key="reise.erstattung_via", label="Zu erstatten via",
                       typ="Auswahl", tab="Abschluss",
                       optionen="Banküberweisung,Bar,PayPal,Sonstige"))
    for key, label in (("reise.paypal_email", "PayPal-E-Mail"),
                       ("reise.erstattung_sonstige", "Sonstige Erstattungsart")):
        fields.append(dict(key=key, label=label, typ="Text", tab="Abschluss",
                           sichtbar_wenn={"feld": "reise.erstattung_via",
                                         "werte": ["PayPal" if "paypal" in key else "Sonstige"]}))
    return validiere_tabs(tabs, empfaenger_anzeigen=False), validiere_felder(fields, tabs)
