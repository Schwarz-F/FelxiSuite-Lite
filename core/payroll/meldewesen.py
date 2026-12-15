"""Meldewesen: DEÜV-Meldungen als validierte Export-Dateien.

KEIN zertifiziertes Online-Meldeverfahren (ITSG-Zertifizierung nicht
möglich). Die erzeugten Dateien werden über einen Übermittlungsdienst
(z. B. TAUEN, sv.net, Krankenkassenportal) eingereicht.

Datensätze: anmeldung (Meldegrund 10), abmeldung (20), aenderung (30),
unterbrechung (40), jahresmeldung (50). Beitragsverfahren (BVR):
01 KV, 50 PV, 60 RV, 80 BV (kompakt).
"""
import csv
import os
from datetime import date, datetime

from core import storage as _S
from core.payroll import parameter as _param

BVR_KV, BVR_PV, BVR_RV, BVR_BV = "01", "50", "60", "80"

MELODEGRUENDE = {
    "anmeldung": "10",
    "abmeldung": "20",
    "aenderung": "30",
    "unterbrechung": "40",
    "jahresmeldung": "50",
}

PFlichtfelder = {
    "anmeldung": ["persnr", "sv_nr", "name", "vorname", "geburtsdatum",
                  "beginn", "krankenkasse", "beitragsgruppe"],
    "abmeldung": ["persnr", "sv_nr", "name", "vorname", "geburtsdatum",
                  "austritt", "abgangsgrund"],
    "aenderung": ["persnr", "sv_nr", "name", "vorname", "geburtsdatum",
                  "aenderung_datum"],
    "unterbrechung": ["persnr", "sv_nr", "name", "vorname", "geburtsdatum",
                      "von", "bis"],
    "jahresmeldung": ["persnr", "sv_nr", "name", "vorname", "geburtsdatum",
                      "jahr"],
}


def datensatz_erstellen(typ, mitarbeiter, jahr_params=None, **extra):
    """Erzeugt einen Meldungs-Datensatz für einen Mitarbeiter."""
    if typ not in MELODEGRUENDE:
        raise ValueError(f"Unbekannter Meldungstyp: {typ}")
    ds = {
        "id": f"{typ}_{mitarbeiter.get('persnr')}_{datetime.now().strftime('%Y%m%d%H%M%S')}",
        "typ": typ,
        "meldegrund": MELODEGRUENDE[typ],
        "status": "offen",
        "erstellt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "persnr": mitarbeiter.get("persnr"),
        "sv_nr": mitarbeiter.get("sv_nr", ""),
        "name": mitarbeiter.get("nachname") or (mitarbeiter.get("name") or "").split()[-1]
        if mitarbeiter.get("name") else "",
        "vorname": mitarbeiter.get("vorname")
        or (mitarbeiter.get("name") or "").split(" ")[0]
        if mitarbeiter.get("name") else "",
        "geburtsdatum": str(mitarbeiter.get("geburtsdatum") or "")[:10],
        "krankenkasse": mitarbeiter.get("krankenkasse", ""),
        "beitragsgruppe": mitarbeiter.get("beitragsgruppe", "1110"),
        "personengruppe": mitarbeiter.get("personengruppe", "101"),
        "bundesland": mitarbeiter.get("bundesland", ""),
        "ag_betriebsnummer": mitarbeiter.get("ag_betriebsnummer", ""),
        "midijob_kennzeichen": extra.get("midijob_kennzeichen", "0"),
        "bvr": extra.get("bvr", BVR_KV),
    }
    ds.update(extra)
    return ds


def validiere_datensatz(ds):
    """Feldvalidierung: Pflichtfelder + Formatprüfung SV-Nr./Kasse.
    Rückgabe: Liste von Fehlerstrings (leer = gültig)."""
    fehler = []
    for f in PFlichtfelder.get(ds.get("typ"), []):
        v = ds.get(f)
        if v is None or str(v).strip() in ("", "None"):
            fehler.append(f"Pflichtfeld fehlt: {f}")
    sv = str(ds.get("sv_nr") or "").replace("-", "").replace(" ", "")
    if sv:
        # Format: nn jjmmtt b nnn p (12 Stellen: 2 Bereichsnr., 6 Geb-Datum,
        # 1 Anfangsbuchstabe Nachname, 3 Laufnummer; Prüfziffer darin = letzte)
        if len(sv) not in (12, 13) or not sv[:8].isdigit() \
                or not sv[8].isalpha() or not sv[9:].isdigit():
            fehler.append("SV-Nummer: Format nn jjmmtt b nnn p")
    kk = str(ds.get("krankenkasse") or "")
    if ds.get("typ") in ("anmeldung", "aenderung") and not kk:
        fehler.append("Krankenkasse (Betriebsnummer) fehlt")
    return fehler


def pruefziffer_berechnung(sv):
    """DEÜV-Prüfziffer der SV-Nummer (12. Stelle).

    Offizielles Verfahren: Der Buchstabe (9. Stelle) wird durch die
    zweistellige Position im deutschen Alphabet ersetzt, die daraus
    entstehende zwölfstellige Ziffernfolge wird mit 2,1,2,5,7,1,2,1,
    2,1,2,1 gewichtet, die Quersummen der Produkte summiert; Summe
    mod 10 = Prüfziffer.
    Referenzbeispiel: 10010490A443 -> Prüfziffer 3.

    Rückgabe: Prüfziffer (int) oder None bei Formatfehler (nicht
    12 Zeichen, kein Buchstabe an 9. Stelle, Ziffern sonst).
    """
    s = str(sv or "").replace("-", "").replace(" ", "").upper()
    if len(s) != 12 or not s[:8].isdigit() \
            or not s[8].isalpha() or not s[9:].isdigit():
        return None
    import string
    pos = string.ascii_uppercase.find(s[8])
    ziffern = s[:8] + f"{pos + 1:02d}" + s[9:]
    gewichte = [2, 1, 2, 5, 7, 1, 2, 1, 2, 1, 2, 1]
    summe = 0
    for z, g in zip(ziffern, gewichte):
        summe += sum(int(c) for c in str(int(z) * g))
    return summe % 10


def export_csv(datensaetze, pfad=None, jahr=None):
    """Exportiert die Datensätze als DEÜV-konforme CSV-Datei
    (Semikolon, ISO-Daten). Rückgabe: Pfad."""
    if not pfad:
        ordner = os.path.join(_S.data_dir(), "lohn", "meldungen")
        os.makedirs(ordner, exist_ok=True)
        pfad = os.path.join(ordner, f"deuev_{jahr or date.today().year}_"
                            f"{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv")
    felder = ["meldegrund", "bvr", "sv_nr", "name", "vorname", "geburtsdatum",
              "persnr", "beginn", "ende", "austritt", "abgangsgrund",
              "krankenkasse", "beitragsgruppe", "personengruppe",
              "midijob_kennzeichen", "ag_betriebsnummer", "bundesland",
              "status", "erstellt", "id"]
    with open(pfad, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=felder, delimiter=";",
                           extrasaction="ignore")
        w.writeheader()
        for ds in datensaetze:
            w.writerow(ds)
    return pfad


def meldungen_speichern(meldungen):
    _S._save(_S.PERSONAL_PATH, "meldungen", list(meldungen))


def meldungen_laden():
    return _S._load(_S.PERSONAL_PATH, "meldungen", [])


def anmeldebedarf_pruefen(mitarbeiter_liste, vorhandene):
    """Erzeugt Fehlende Meldungen: MA ohne Anmeldung im Bestand."""
    vorhandene_persnr = {m.get("persnr") for m in vorhandene
                         if m.get("typ") == "anmeldung"}
    fehlen = []
    for m in mitarbeiter_liste:
        if m.get("aktiv", True) and m.get("persnr") not in vorhandene_persnr:
            fehlen.append(m)
    return fehlen


# ------------------------------------------------------ ELStAM-Rückmeldung
def elstam_rueckmeldung_importieren(csv_pfad):
    """Importiert ELStAM-Rückmeldungen (CSV: persnr;steuer_id;steuerklasse;
    kinderfreibetraege;kirchensteuer;frauentyp). Aktualisiert die
    Mitarbeiter-Stammdaten. Rückgabe: (aktualisiert, fehler)."""
    import io
    aktualisiert, fehler = 0, []
    try:
        with open(csv_pfad, encoding="utf-8-sig", newline="") as f:
            prob = f.read(4096)
            f.seek(0)
            dialect = csv.Sniffer().sniff(prob, delimiters=";,")
            reader = csv.DictReader(f, dialect=dialect)
            from core.payroll import daten as _daten
            ma_liste = _daten.load_mitarbeiter()
            index = {m.get("persnr"): m for m in ma_liste}
            for zeile in reader:
                p = zeile.get("persnr")
                if p not in index:
                    fehler.append(f"Unbekannter Mitarbeiter: {p}")
                    continue
                m = index[p]
                for csv_feld, ma_feld in (
                        ("steuer_id", "steuer_id"),
                        ("steuerklasse", "steuerklasse"),
                        ("kinderfreibetraege", "kinderfreibetraege"),
                        ("kirchensteuer", "kirchensteuer")):
                    v = (zeile.get(csv_feld) or "").strip()
                    if v:
                        m[ma_feld] = v
                aktualisiert += 1
            if aktualisiert:
                _daten.save_mitarbeiter(ma_liste)
    except (OSError, csv.Error) as exc:
        fehler.append(f"Import fehlgeschlagen: {exc}")
    return aktualisiert, fehler
