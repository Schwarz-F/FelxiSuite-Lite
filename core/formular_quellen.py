"""Sichere Datenquellen für die No-Code-Datensatzsuche im Dokumenteditor.

Nur explizit freigegebene Spalten werden gelesen und an DOCX übergeben;
keine beliebigen SQL-Anweisungen, Python-Ausdrücke oder Objektdumps.
Das Modul lädt Tabellen erst beim Öffnen des Suchdialogs (schneller Start).
"""
from core.formular_schema import SCHLUESSEL, SYSTEM_FELDER, SYSTEM_PREFIXE

QUELLEN = {
    "kunden": {
        "titel": "Kunden", "id": "kundennr", "anzeige": "name",
        "suche": ("name", "kundennr", "email"), "recht": "tab_kunden",
        "felder": {"kundennr": "Kundennummer", "name": "Name",
                   "name2": "Namenszusatz", "email": "E-Mail", "telefon": "Telefon",
                   "strasse": "Straße", "adresszusatz": "Adresszusatz",
                   "plz": "PLZ", "ort": "Ort", "land": "Land",
                   "lieferadresse": "Abweichende Lieferanschrift"},
    },
    "unternehmen": {
        # Bereits in Einstellungen → Firma & Logo gespeicherte Firmenprofile.
        # Nur Adress-/Kontaktdaten, niemals Konten oder Logo-Daten ausgeben.
        "titel": "Unternehmen (Firmenprofile)",
        "id": "profil_name", "anzeige": "name",
        "suche": ("name", "profil_name", "adresse"),
        "recht": "tab_uebersicht",
        "felder": {"profil_name": "Firmenprofil", "name": "Unternehmensname",
                   "adresse": "Anschrift", "kontakt": "Kontakt",
                   "email": "E-Mail", "telefon": "Telefon"},
    },
    "mitarbeiter": {
        "titel": "Mitarbeiter", "id": "persnr", "anzeige": "name",
        "suche": ("name", "persnr", "abteilung"), "recht": "tab_personal",
        "felder": {"persnr": "Personalnummer", "name": "Name",
                   "vorname": "Vorname", "nachname": "Nachname",
                   "abteilung": "Abteilung", "position": "Position",
                   "telefon": "Telefon", "eintritt": "Eintritt",
                   "email": "E-Mail", "strasse": "Straße", "plz": "PLZ",
                   "ort": "Ort", "land": "Land"},
    },
    "lieferanten": {
        "titel": "Lieferanten", "id": "lieferantennr", "anzeige": "name",
        "suche": ("name", "lieferantennr", "email"), "recht": "tab_warenwirtschaft",
        "felder": {"lieferantennr": "Lieferantennummer", "name": "Name",
                   "email": "E-Mail", "telefon": "Telefon",
                   "strasse": "Straße", "plz": "PLZ", "ort": "Ort"},
    },
    "artikel": {
        "titel": "Artikel", "id": "artikelnr", "anzeige": "name",
        "suche": ("name", "artikelnr"), "recht": "tab_artikel",
        "felder": {"artikelnr": "Artikelnummer", "name": "Bezeichnung",
                   "beschreibung": "Beschreibung", "einheit": "Einheit",
                   "preis": "Verkaufspreis"},
    },
    "auftraege": {
        "titel": "Aufträge / Belege", "id": "rechnungsnummer", "anzeige": "rechnungsnummer",
        "suche": ("rechnungsnummer", "typ", "bestellnr"), "recht": "tab_uebersicht",
        "felder": {"rechnungsnummer": "Belegnummer", "bestellnr": "Auftragsnummer",
                   "typ": "Dokumenttyp", "datum": "Datum", "status": "Status"},
    },
}


SENSIBLE_FELDER = {"mitarbeiter": {"iban": "IBAN", "bic": "BIC", "bankname": "Bankname"}}


def freigegebene_felder(quelle, bankdaten=False):
    if quelle not in QUELLEN:
        raise ValueError("Unbekannte Datenquelle")
    fields = dict(QUELLEN[quelle]["felder"])
    if bankdaten:
        fields.update(SENSIBLE_FELDER.get(quelle, {}))
    return fields


def vorschau_felder(quelle, bankdaten=False):
    """Nur für die *nicht interaktive* Formularvorschau.

    Ein System-Empfängerfeld kann ein Platzhalter ohne Datenquelle sein.
    Die Vorschau darf dann nicht die strenge Validierung der produktiven
    Datensatzsuche auslösen. Echte Such-/Rechteprüfungen bleiben in
    ``freigegebene_felder`` und ``lade_datensaetze`` unverändert.
    """
    if not isinstance(quelle, str) or quelle not in QUELLEN:
        return {}
    return freigegebene_felder(quelle, bankdaten)


def _darf_bankdaten(session):
    return session is None or (session.darf("akt_personal_stamm") or
                               session.darf("akt_personal_bescheinigungen"))


def validiere_zuordnungen(quelle, mappings, bankdaten=False):
    if quelle not in QUELLEN or not isinstance(mappings, dict):
        raise ValueError("Ungültige Feldzuordnung")
    allowed = freigegebene_felder(quelle, bankdaten)
    out = {}
    for source, variable in mappings.items():
        source, variable = str(source), str(variable).strip()
        if source not in allowed:
            raise ValueError(f"Datenfeld nicht freigegeben: {source}")
        if not SCHLUESSEL.fullmatch(variable) or variable in SYSTEM_FELDER or any(
                variable.startswith(prefix) for prefix in SYSTEM_PREFIXE):
            raise ValueError(f"Ungültige oder geschützte Word-Variable: {variable}")
        if variable in out.values():
            raise ValueError(f"Doppelte Zielvariable: {variable}")
        out[source] = variable
    return out


def _unternehmen_als_datensatz(profil):
    """Firmenprofil als unkritische, durchsuchbare Empfängerangaben.

    Bankkonten, steuerliche Zusatzdaten, Logo-Base64 und sonstige Felder
    gelangen bewusst nicht in die allgemeine Datensatzsuche.
    """
    adresse = profil.get("adresse_zeilen") or []
    if isinstance(adresse, str):
        adresse = adresse.splitlines()
    if not isinstance(adresse, (list, tuple)):
        adresse = []
    profil_name = str(profil.get("profil_name") or "").strip()
    return {
        "profil_name": profil_name,
        "name": str(profil.get("name") or profil_name),
        "adresse": "\n".join(str(zeile).strip() for zeile in adresse if str(zeile).strip()),
        "kontakt": str(profil.get("kontakt") or ""),
        "email": str(profil.get("email") or ""),
        "telefon": str(profil.get("telefon") or ""),
    }


def empfaenger_aus_datensatz(quelle, record):
    """Ausgewählte Datenquelle in die bestehenden Empfängerfelder übertragen."""
    if quelle not in QUELLEN:
        raise ValueError("Unbekannte Empfängerquelle")
    cfg = QUELLEN[quelle]
    if quelle == "unternehmen":
        anschrift = str(record.get("adresse") or "").splitlines()
    elif quelle == "kunden":
        from core.kunden_adresse import adresszeilen
        anschrift = record.get("adresse_zeilen") or adresszeilen(
            *(str(record.get(key) or "").strip() for key in ("name2", "strasse", "plz", "ort", "land")),
            adresszusatz=str(record.get("adresszusatz") or "").strip())
        if isinstance(anschrift, str):
            anschrift = anschrift.splitlines()
    else:
        anschrift = [record.get("strasse") or "",
                    " ".join(str(record.get(k) or "") for k in ("plz", "ort")).strip(),
                    record.get("land") or ""]
    return {
        "name": str(record.get("name") or ""),
        # Ein Firmenprofilname ist keine Kundennummer; im Formular steht
        # er zur erneuten Suche, im gespeicherten Beleg als objekt_id.
        "kundennr": str(record.get(cfg["id"]) or ""),
        "adresse_zeilen": [str(x).strip() for x in anschrift if str(x).strip()],
        "email": str(record.get("email") or ""),
        "telefon": str(record.get("telefon") or ""),
    }


def lade_datensaetze(quelle, session=None, bankdaten=False):
    """Lesender Zugriff nur auf freigegebene Spalten, mit Rechteprüfung."""
    if quelle not in QUELLEN:
        raise ValueError("Unbekannte Datenquelle")
    cfg = QUELLEN[quelle]
    if session is not None and not session.darf(cfg["recht"]):
        raise PermissionError(f"Für {cfg['titel']} fehlen die Berechtigungen")
    from core import storage
    if quelle == "kunden":
        liste = storage.load_kunden()
    elif quelle == "unternehmen":
        liste = [_unternehmen_als_datensatz(profil)
                 for profil in (storage.load_profiles() or [])
                 if isinstance(profil, dict)]
    elif quelle == "mitarbeiter":
        from core.payroll.daten import load_mitarbeiter
        liste = load_mitarbeiter()
    elif quelle == "lieferanten":
        liste = storage.load_lieferanten()
    elif quelle == "artikel":
        liste = storage.load_artikelstamm()
    else:
        liste = storage.load_belege()
    if bankdaten and quelle == "mitarbeiter" and not _darf_bankdaten(session):
        raise PermissionError("Für Bankdaten fehlen die Personalstamm-/Bescheinigungsrechte")
    erlaubte = freigegebene_felder(quelle, bankdaten)
    def wert(datensatz, key):
        if quelle == "kunden" and key == "lieferadresse" and not datensatz.get("lieferadresse_abweichend"):
            return ""
        value = datensatz.get(key)
        return str(value) if value is not None else ""

    return [{k: wert(datensatz, k) for k in erlaubte}
            for datensatz in (liste or []) if isinstance(datensatz, dict)]


def finde_datensaetze(datensaetze, text, felder):
    """Groß-/Kleinschreibung ignorieren, Ergebnisse begrenzen."""
    needle = str(text or "").casefold().strip()
    if not needle:
        return list(datensaetze[:200])
    return [row for row in datensaetze if any(needle in str(row.get(k, "")).casefold()
            for k in felder)][:200]


def uebernahme_werte(felder, auswahl):
    """Nur ausdrücklich konfigurierte Datenfelder als Word-Werte exportieren."""
    result = {}
    for f in felder:
        if f.get("typ") != "Datensatz-Auswahl":
            continue
        record = (auswahl or {}).get(f["key"]) or {}
        if not isinstance(record, dict):
            continue
        for source, variable in f.get("zuordnungen", {}).items():
            result[variable] = str(record.get(source, "") or "")
    return result


# Freigegebene Standardziele im optionalen Empfängerblock. Nur diese
# Standardfelder dürfen von einer Suche automatisch ausgefüllt werden.
STANDARD_FORMULARZIELE = {
    "empfaenger.name": "Empfängername",
    "empfaenger.email": "Empfänger-E-Mail",
    "empfaenger.telefon": "Empfängertelefon",
    "empfaenger.adresse": "Empfängeradresse",
    "empfaenger.nummer": "Empfängernummer",
}


def pruefe_formular_ziele(quelle, suchschluessel, zuordnungen, felder):
    """Prüft Quellspalten und existierende, beschreibbare Zielfelder.

    Es werden ausschließlich eigene Formularfelder (kein weiterer Lookup,
    kein berechnetes Feld) sowie explizit freigegebene Empfängerfelder
    akzeptiert. Frei formulierbare Attribute oder SQL sind ausgeschlossen.
    """
    if not isinstance(zuordnungen, dict) or quelle not in QUELLEN:
        raise ValueError("Ungültige Formularfeld-Zuordnungen")
    erlaubt = freigegebene_felder(quelle)
    eigene = {f["key"]: f for f in felder
              if f.get("typ") not in ("Datensatz-Auswahl", "Summe")
              and f["key"] != suchschluessel}
    erlaubt_ziele = set(eigene) | set(STANDARD_FORMULARZIELE)
    validiert = {}
    used = set()
    for source, target in zuordnungen.items():
        source, target = str(source), str(target).strip()
        if source not in erlaubt:
            raise ValueError(f"Nicht freigegebene Suchspalte: {source}")
        if target not in erlaubt_ziele:
            raise ValueError(f"Unbekanntes oder schreibgeschütztes Formularziel: {target}")
        if target in used:
            raise ValueError(f"Formularfeld wird mehrfach zugeordnet: {target}")
        used.add(target)
        validiert[source] = target
    return validiert


def auswahl_fuellt_felder(feld, datensatz):
    """Aus EINEM ausgewählten Systemdatensatz mehrere Formularwerte ableiten."""
    if feld.get("typ") != "Datensatz-Auswahl" or not isinstance(datensatz, dict):
        return {}
    # Bei erneutem Aufruf auch die Herkunft validieren, damit importierte
    # oder manipulierte Dokumente keine nicht freigegebenen Spalten nutzen.
    quelle = feld.get("quelle")
    if quelle not in QUELLEN:
        return {}
    erlaubt = freigegebene_felder(quelle, feld.get("bankdaten_erlaubt", False))
    return {ziel: str(datensatz.get(source, "") or "")
            for source, ziel in feld.get("formular_zuordnungen", {}).items()
            if source in erlaubt and isinstance(ziel, str)}


def standard_gruppenfelder(quelle, auswahlvariable):
    """Passende Word-Ziele für EINE Systemsuche vorschlagen.

    Konfigurierbar statt verpflichtend: die Oberfläche erlaubt zusätzliche
    freigegebene Spalten, ohne einzelne Suchfelder dafür anzulegen.
    """
    if quelle not in QUELLEN:
        raise ValueError("Unbekannte Datenquelle")
    cfg = QUELLEN[quelle]
    schluessel = str(auswahlvariable)
    rest = schluessel.rsplit(".", 1)[-1]
    prefix = (schluessel.rsplit(".", 1)[0]
              if rest == "auswahl" or (rest.startswith("auswahl_") and
                                        rest[8:].isdigit())
              else schluessel)
    if not SCHLUESSEL.fullmatch(prefix):
        prefix = quelle
    keys = list(dict.fromkeys([cfg["anzeige"], cfg["id"],
                               *(x for x in cfg["suche"] if x in cfg["felder"])]))
    if quelle == "mitarbeiter":
        keys = ["name", "persnr", "abteilung"]
    namen = {"mitarbeiter": {"persnr": "personalnummer"}}
    return {key: f"{prefix}.{namen.get(quelle, {}).get(key, key)}"
            for key in keys if key in cfg["felder"] and
            f"{prefix}.{namen.get(quelle, {}).get(key, key)}" != auswahlvariable}


def gruppierte_systemsuche(felder, tab, quelle):
    """Mehrere Datensatzsuchfelder kontrolliert in eine Gruppe umwandeln.

    Gibt (neue_felder, anzahl) zurück. Es werden nur die Suchfelder der
    angegebenen Quelle auf dem angegebenen Tab zusammengefasst. Bereits
    konfigurierte Word-Zuordnungen haben Vorrang vor Default-Vorschlägen.
    Die Funktion ändert keine übergebenen Listen/Dicts.
    """
    import copy
    result = copy.deepcopy(list(felder))
    selected = [(i, f) for i, f in enumerate(result)
                if f.get("typ") == "Datensatz-Auswahl"
                and f.get("tab") == tab and f.get("quelle") == quelle]
    if len(selected) < 2:
        return result, 0
    occupied = {f.get("key") for f in result}
    base = f"{quelle}.auswahl"
    key = base
    n = 2
    while key in occupied:
        key = f"{base}_{n}"
        n += 1
    used_source = set()
    used_target = set()
    mappings = {}
    visible = []
    extras = {}
    for _, f in selected:
        # Bereits zugewiesene Ausgabevariablen haben Vorrang.
        existing = dict(f.get("zuordnungen") or {})
        if not existing:
            col = f.get("anzeigefeld")
            name = f.get("key", "")
            if col in QUELLEN[quelle]["felder"] and SCHLUESSEL.fullmatch(name):
                existing[col] = name
        for src, dst in existing.items():
            if src not in QUELLEN[quelle]["felder"] or src in used_source or dst in used_target:
                continue
            if dst == key:
                continue
            mappings[src] = dst
            visible.append(src)
            used_source.add(src)
            used_target.add(dst)
        for src, dst in (f.get("formular_zuordnungen") or {}).items():
            if src not in extras and dst not in extras.values():
                extras[src] = dst
    if not mappings:
        mappings = standard_gruppenfelder(quelle, key)
        visible = list(mappings)
    anchor_index = selected[0][0]
    anchor = selected[0][1]
    group = {"key": key, "label": f"{QUELLEN[quelle]['titel']} auswählen",
             "typ": "Datensatz-Auswahl", "tab": tab,
             "pflicht": any(f.get("pflicht") for _, f in selected),
             "quelle": quelle, "suchfelder": list(anchor.get("suchfelder") or QUELLEN[quelle]["suche"]),
             "anzeigefeld": anchor.get("anzeigefeld") or QUELLEN[quelle]["anzeige"],
             "zuordnungen": mappings, "anzeigen_felder": visible,
             "formular_zuordnungen": extras}
    remaining = []
    for i, f in enumerate(result):
        if i == anchor_index:
            remaining.append(group)
        elif not any(i == idx for idx, _ in selected):
            remaining.append(f)
    return remaining, len(selected)
