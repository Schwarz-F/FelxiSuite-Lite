"""Daten-Schicht des Personal-Moduls.

Alle Entitäten liegen in personal.json (Pfad dynamisch über
core.storage.PERSONAL_PATH – Datenverzeichnis-Wechsel funktioniert).
Migration: Altbestand (personal.py-Formate: name/adresse, kommen/gehen
als 'TT.MM.JJJJ HH:MM:SS') wird beim Laden normalisiert und ergänzt.
"""
import os
import shutil
import uuid
import copy
import threading
from contextlib import contextmanager
from datetime import datetime

from core import storage as _S

DEFAULT_ABZUEGE = {"lohnsteuer_prozent": 14.0, "sv_prozent": 20.0}

MITARBEITER_STANDARD = {
    "aktiv": True,
    "anrede": "", "vorname": "", "nachname": "",
    "geburtsdatum": "", "telefon": "",
    "eintritt": "", "austritt": "",
    "position": "", "abteilung": "", "unternehmen_profil": "",
    "arbeitszeitmodell": "Vollzeit",
    "urlaubsanspruch": 24,
    "steuer_id": "", "steuerklasse": 1, "steuerfaktor": 0.0,
    "kinderfreibetraege": 0.0,
    "kirchensteuer": "", "bundesland": "Nordrhein-Westfalen",
    "elstam_freibetrag": 0.0,
    "sv_nr": "", "krankenkasse": "", "krankenkasse_zusatzbeitrag": 2.9,
    "beitragsgruppe": "1110", "personengruppe": "101",
    "pvs": 0, "pvz": 0, "pva": 0, "kv_ermaessigt": 0, "krv": 0,
    # Kopffelder des DATEV-Vordrucks LOGN16, die frueher nirgends
    # eintragbar waren (siehe MitarbeiterFormDialog)
    "dba": 0,                        # Doppelbesteuerungsabkommen
    "mfb": 0,                        # Mehrfachbeschaeftigung
    "uml": "1",                      # Umlage-Kennung der Spalte 'Um.'
    "urlaubsuebertrag_vj": 0.0,      # Vorjahres-Resturlaub ('VJ Url. ueb.')
    # Entgeltbescheinigung: Rest-/Auszahlungsbetraege
    "p_verst_zuk_sich": 0.0, "pfand_rest": 0.0,
    "darlehen_rest": 0.0, "kug_auszahlung": 0.0,
    "beschaeftigungsart": "",           # auto: minijob/midijob/normal
    "iban": "", "bic": "", "bankname": "",
    "vl": 0.0, "bav": 0.0,
    "bg_name": "", "bg_betriebsnummer": "", "bg_gefahrtarifstelle": "",
    "bg_lohngruppe": "", "bg_beitragssatz_promille": None,
    "bg_min_jae": None, "bg_max_jae": None,
    "u1_erstattung": 80,
    "notizen": "",
}


# ------------------------------------------------------------ Grund-I/O
# Alle Personalansichten werden beim Fensteraufbau und beim Aktualisieren
# gemeinsam berechnet. Ohne ein begrenztes Lesefenster werden identische
# SQLite-Sammlungen dutzende Male rekonstruiert. Der Cache lebt NUR während
# eines synchronen Refresh-Aufrufs, niemals über Nutzeraktionen hinweg.
_lese_kontext = threading.local()


@contextmanager
def gemeinsamer_lesedurchlauf():
    """Einheitlicher Datenstand für einen UI-Refresh, ohne trägen Tabwechsel.

    Verschachtelte Aufrufer teilen denselben kurzlebigen Cache. Alle Ergebnisse
    bleiben unabhängige Kopien; Speichervorgänge invalidieren den Eintrag.
    Dadurch gibt es weder verzögertes Nachladen noch dauerhafte Stale-Daten.
    """
    vorher = getattr(_lese_kontext, 'werte', None)
    if vorher is None:
        _lese_kontext.werte = {}
    try:
        yield
    finally:
        if vorher is None:
            del _lese_kontext.werte


def _laden(key, default=None):
    leer = default if default is not None else []
    werte = getattr(_lese_kontext, 'werte', None)
    if werte is None:
        return _S._load(_S.PERSONAL_PATH, key, leer)
    # Das Datenverzeichnis ist Teil des Schlüssels: ein Wechsel während
    # des Durchlaufs darf niemals Datensätze eines anderen Profils liefern.
    token = (_S.data_dir(), key)
    if token not in werte:
        werte[token] = _S._load(_S.PERSONAL_PATH, key, leer)
    return copy.deepcopy(werte[token])


def _speichern(key, daten):
    _S._save(_S.PERSONAL_PATH, key, daten)
    werte = getattr(_lese_kontext, 'werte', None)
    if werte is not None:
        werte.pop((_S.data_dir(), key), None)


# ------------------------------------------------------------ Mitarbeiter
def load_mitarbeiter():
    return _laden("mitarbeiter", [])


def save_mitarbeiter(m):
    _speichern("mitarbeiter", m)


# ------------------------------------------------------------ Fotos
_FOTO_EXT = (".jpg", ".jpeg", ".png", ".bmp")


def _fotos_dir():
    return os.path.join(_S.data_dir(), "fotos")


def foto_pfad(persnr):
    """Pfad des gespeicherten Mitarbeiterfotos oder None."""
    if not persnr:
        return None
    for ext in _FOTO_EXT:
        p = os.path.join(_fotos_dir(), f"{persnr}{ext}")
        if os.path.exists(p):
            return p
    return None


def foto_speichern(persnr, quell_pfad):
    """Foto ins Datenverzeichnis kopieren (fotos/<PersNr><ext>)."""
    os.makedirs(_fotos_dir(), exist_ok=True)
    ext = os.path.splitext(quell_pfad)[1].lower() or ".jpg"
    ziel = os.path.join(_fotos_dir(), f"{persnr}{ext}")
    shutil.copyfile(quell_pfad, ziel)
    for e in _FOTO_EXT:                 # alte Varianten anderer Endung weg
        alt = os.path.join(_fotos_dir(), f"{persnr}{e}")
        if alt != ziel and os.path.exists(alt):
            os.remove(alt)
    return ziel


def foto_loeschen(persnr):
    for e in _FOTO_EXT:
        p = os.path.join(_fotos_dir(), f"{persnr}{e}")
        if os.path.exists(p):
            os.remove(p)


def normalisiere_mitarbeiter(m):
    """Altbestand ergänzen: name -> vorname/nachname, Standard-Felder."""
    for k, v in MITARBEITER_STANDARD.items():
        m.setdefault(k, v)
    name = (m.get("name") or "").strip()
    if name and not (m.get("vorname") or m.get("nachname")):
        teile = name.split(" ", 1)
        m["vorname"] = teile[0]
        m["nachname"] = teile[1] if len(teile) > 1 else ""
    if not m.get("name"):
        m["name"] = f"{m.get('vorname', '')} {m.get('nachname', '')}".strip()
    if m.get("geburtsdatum"):
        m["geburtsdatum"] = str(m["geburtsdatum"])[:10]
    return m


def kv_zusatzbeitrag(m):
    """KV-Zusatzbeitrag des Mitarbeiters in Prozent — oder None.

    Das Personal-Formular schreibt den Key ``krankenkasse_zusatzbeitrag``,
    ältere Ablagen und Tests führen dagegen ``kv_zusatzbeitrag``. Die
    Berechnung und das DATEV-Feld 'KK %' lesen bisher ausschließlich den
    zweiten Key — der im Formular eingetragene Satz wäre damit wirkungs-
    los und es fände immer auf den Jahres-Default zurück. Beide Keys
    werden hier gelesen."""
    for key in ("kv_zusatzbeitrag", "krankenkasse_zusatzbeitrag"):
        if m.get(key) is None:
            continue
        try:
            return float(m[key])
        except (TypeError, ValueError):
            continue
    return None


def iban_gueltig(iban):
    """IBAN-Prüfung nach ISO 13616 (ISO 7064 Modulo-97).

    True bei syntaktisch und rechnerisch gültiger IBAN. Ein leeres Feld
    gilt als gültig — die Auszahlungs-Warnung im Abrechnungslauf
    (``lauf.py``) meldet einen fehlenden IBAN ohnehin; hier geht es nur
    um offensichtlich unvollständige Eingaben (z. B. 13 Zeichen)."""
    s = "".join(str(iban or "").split()).upper()
    if not s:
        return True
    zulassen = set("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    if any(c not in zulassen for c in s):
        return False
    if not (15 <= len(s) <= 34):          # ISO 13616: 15 bis 34 Zeichen
        return False
    if not s[:2].isalpha() or not s[2:4].isdigit():
        return False
    # Land + Prüfziffer ans Ende, Buchstaben als Ziffernpaare (A = 10)
    umgeordnet = "".join(str(ord(c) - 55) if c.isalpha() else c
                         for c in s[4:] + s[:4])
    rest = 0
    for c in umgeordnet:
        rest = (rest * 10 + int(c)) % 97
    return rest == 1


def next_persnr():
    nrn = []
    for m in load_mitarbeiter():
        p = str(m.get("persnr", ""))
        if p.startswith("P-"):
            try:
                nrn.append(int(p[2:]))
            except ValueError:
                pass
    return f"P-{(max(nrn) + 1) if nrn else 1:04d}"


def mitarbeiter_mit_abhaengigkeiten(persnr):
    """Zählt abhängige Datensätze (Lösch-Schutz)."""
    zeiten = load_zeiten()
    antraege = load_antraege()
    abrechnungen = 0
    for l in load_laeufe():
        for a in l.get("abrechnungen", []):
            if str(a.get("persnr")) == str(persnr):
                abrechnungen += 1
    return {
        "zeiten": sum(1 for z in zeiten if str(z.get("persnr")) == str(persnr)),
        "antraege": sum(1 for a in antraege
                        if str(a.get("persnr")) == str(persnr)),
        "abrechnungen": abrechnungen,
    }


# ------------------------------------------------------------ Zeiten
def load_zeiten():
    return _migration_zeiten(_laden("zeiten", []))


def save_zeiten(z):
    _speichern("zeiten", z)


def _migration_zeiten(zeiten):
    """Altformat (kommen/gehen 'TT.MM.JJJJ HH:MM:SS') -> datum/von/bis."""
    geaendert = False
    for z in zeiten:
        if "datum" not in z:
            kommen = z.get("kommen", "")
            if " " in str(kommen):
                datum, uhrzeit = str(kommen).split(" ", 1)
                z["datum"] = _iso_datum(datum)
                z["von"] = uhrzeit[:5]
            else:
                z["datum"] = _iso_datum(kommen)
                z["von"] = ""
            geaendert = True
        if "von" not in z:
            z["von"] = (str(z.get("kommen", "")).split(" ")[-1]
                        if z.get("kommen") else "")[:5]
            geaendert = True
        if "bis" not in z:
            gehen = z.get("gehen") or ""
            z["bis"] = (str(gehen).split(" ")[-1] if gehen and " " in gehen
                        else "")[:5]
            geaendert = True
        z.setdefault("typ", "arbeit")
        z.setdefault("pause_min", 0)
    return zeiten


def _iso_datum(d):
    """'TT.MM.JJJJ' -> 'JJJJ-MM-TT' (sonst unverändert)."""
    s = str(d or "").strip()
    if "." in s:
        teile = s.split(".")
        if len(teile) == 3:
            tt, mm, jjjj = teile
            return f"{jjjj}-{mm.zfill(2)}-{tt.zfill(2)}"
    return s[:10]


# ------------------------------------------------------------ Anträge
def load_antraege():
    return _laden("urlaubsantraege", [])


def save_antraege(a):
    _speichern("urlaubsantraege", a)


def load_urlaubsantraege():
    return load_antraege()


def save_urlaubsantraege(a):
    save_antraege(a)


def load_abzuege():
    return _laden("abzuege", dict(DEFAULT_ABZUEGE))


def save_abzuege(a):
    _speichern("abzuege", a)


# ------------------------------------------------------------ Dienstplan
def load_schichten():
    return _laden("dienstplan", [])


def save_schichten(s):
    _speichern("dienstplan", s)


def load_plan_wuensche():
    """Dienstplan-Wünsche der Mitarbeiter (Portal): [{persnr, jahr, kw,
    wochentag, von, bis, notiz, status, erstellt}, ...]. Status:
    beantragt | genehmigt | abgelehnt | storniert."""
    return _laden("plan_wuensche", [])


def save_plan_wuensche(w):
    _speichern("plan_wuensche", w)


def schicht_fuer_woche(schichten, jahr, kw):
    """Schichten einer Kalenderwoche."""
    return [s for s in schichten if int(s.get("jahr", 0)) == jahr
            and int(s.get("kw", 0)) == kw]


# ------------------------------------------------------------ Entgeltarten
def load_entgeltarten():
    eigene = _laden("entgeltarten", [])
    from core.payroll.entgeltarten import zusammenfuehren
    return zusammenfuehren(eigene)


def save_entgeltarten_eigene(eigene):
    _speichern("entgeltarten", list(eigene))


# ------------------------------------------------------------ Abrechnungsläufe
def load_laeufe():
    return _laden("abrechnungslaeufe", [])


def save_laeufe(l):
    _speichern("abrechnungslaeufe", l)


def lauf_fuer_monat(jahr, monat):
    lauf_id = f"{jahr}-{monat:02d}"
    for l in load_laeufe():
        if l.get("id") == lauf_id:
            return l
    return None


def lauf_speichern(lauf):
    from core.payroll.lauf import StatusFehler
    with _S.transaction():
        laeufe = load_laeufe()
        alte = [l for l in laeufe if l.get("id") == lauf.get("id")]
        if len(alte) > 1:
            raise StatusFehler("Mehrere Abrechnungsläufe mit identischer ID")
        if alte:
            alt = alte[0]
            status = alt.get("status")
            if status in ("freigegeben", "abgeschlossen"):
                erlaubt = (status == "freigegeben" and lauf.get("status") == "abgeschlossen")
                vergleiche = {k: v for k, v in alt.items() if k not in ("status", "status_geaendert", "jahresabschluss")}
                neu = {k: v for k, v in lauf.items() if k not in ("status", "status_geaendert", "jahresabschluss")}
                if lauf == alt:
                    return
                if not erlaubt or vergleiche != neu:
                    raise StatusFehler("Freigegebener oder abgeschlossener Lauf darf nicht verändert werden")
        laeufe = [l for l in laeufe if l.get("id") != lauf.get("id")]
        laeufe.append(lauf)
        save_laeufe(laeufe)


# ------------------------------------------------------------ Feiertage
def load_feiertage_zusatz():
    return _laden("feiertage", [])


def save_feiertage_zusatz(f):
    _speichern("feiertage", list(f))


# ------------------------------------------------------------ Audit-Log
def audit(eintrag_typ, beschreibung, details=None, benutzer=""):
    """Änderungshistorie: jeder datenändernde Vorgang schreibt einen
    Eintrag (persnr optional in details)."""
    log = _laden("audit_log", [])
    log.append({
        "id": uuid.uuid4().hex[:12],
        "zeit": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "typ": eintrag_typ,
        "beschreibung": beschreibung,
        "details": details or {},
        "benutzer": benutzer,
    })
    _speichern("audit_log", log[-2000:])          # Ringpuffer
    return log[-1]


def load_audit(limit=200, persnr=None):
    log = _laden("audit_log", [])
    if persnr is not None:
        log = [e for e in log
               if str(e.get("details", {}).get("persnr")) == str(persnr)]
    return list(reversed(log[-limit:]))


# ------------------------------------------------------------ Kompatibilität
def load_abrechnungen():
    """Alt-Schnittstelle (personal.py): flache Liste der Abrechnungen."""
    out = []
    for l in load_laeufe():
        out.extend(l.get("abrechnungen", []))
    return out


def save_zeiten_alt(zeiten):
    save_zeiten(zeiten)


# PDF-Pflege des Altbestands (LohnDialog) bleibt funktionsfähig, indem
# abrechnungen als flache Struktur gelesen/geschrieben werden kann.
def save_abrechnungen_flach(abrechnungen):
    _speichern("lohnabrechnungen", list(abrechnungen))
