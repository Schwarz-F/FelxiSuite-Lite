"""Zentrale Datenablage: Pfade, JSON-Helfer, Lade-/Speicherfunktionen.

Das Datenverzeichnis ist UMSCHALTBAR: Default ist ~/.beleg_generator,
über setze_datenverzeichnis() kann vor dem Laden der Daten ein anderer
Ordner gewählt werden (Auswahl im Login / Einstellungen-Untertab
'Datenablage'). Alle _PATH-Konstanten werden dynamisch über
__getattr__ berechnet; bestehender Code, der `from core.storage import
BELEGE_PATH` verwendet, erhält beim Import die aktuellen Pfade.
"""
import os
import json
import copy
import logging
import shutil
import tempfile
from core import database as _db
import platform
import sys
from datetime import datetime

IS_WINDOWS = platform.system() == "Windows"
IS_MAC = platform.system() == "Darwin"
IS_LINUX = platform.system() == "Linux"

DEFAULT_DATA_DIR = os.path.join(os.path.expanduser("~"), ".beleg_generator")

_aktives_verzeichnis = DEFAULT_DATA_DIR


def data_dir():
    """Aktuell aktives Datenverzeichnis (Pfad als str)."""
    return _aktives_verzeichnis


def setze_datenverzeichnis(pfad):
    """Datenverzeichnis wechseln (VOR dem ersten Datenzugriff aufrufen).
    Legt den Ordner an und aktualisiert alle abgeleiteten Pfade.
    Liefert den aktivierten Pfad zurück."""
    global _aktives_verzeichnis
    # Kein alter SQLite-Snapshot/Handle bleibt in diesem Thread geöffnet.
    _db._close_thread_connection()
    pfad = os.path.abspath(os.path.expanduser(str(pfad or "").strip()))
    os.makedirs(pfad, exist_ok=True)
    _aktives_verzeichnis = pfad
    os.makedirs(_daten_pfad("mandate"), exist_ok=True)
    # Pfad-Konstanten als echte Modul-Globals aktualisieren, damit auch
    # bare-name-Zugriffe innerhalb dieses Moduls korrekt auflösen.
    _pfad_konstanten_in_globals()
    # Lese-Cache leeren: Pfade wechseln, alte Einträge sind wertlos.
    _LES_CACHE.clear()
    # Profilwechsel soll keine bisher unbenutzten Fachmodule importieren:
    # deren Cache ist in diesem Prozess ohnehin noch leer. Bereits
    # aktive Caches werden dagegen explizit invalidiert (auch Doktypen).
    for modulname in ("core.kontakte", "core.secrets_store",
                      "core.payroll.parameter", "core.doktypen"):
        modul = sys.modules.get(modulname)
        leeren = getattr(modul, "cache_leeren", None)
        if callable(leeren):
            try:
                leeren()
            except Exception:
                logging.getLogger(__name__).exception(
                    "Cache bei Profilwechsel nicht geleert: %s", modulname)
    return pfad



def _daten_pfad(name):
    return os.path.join(_aktives_verzeichnis, name)


_PFADE = {
    "DATA_DIR": lambda: _aktives_verzeichnis,
    "FIRMEN_PATH": lambda: _daten_pfad("firmen.json"),
    "KUNDEN_PATH": lambda: _daten_pfad("kunden.json"),
    "BELEGE_PATH": lambda: _daten_pfad("belege.json"),
    "ARTIKEL_PATH": lambda: _daten_pfad("artikel.json"),
    "DESIGN_PATH": lambda: _daten_pfad("design.json"),
    "MAIL_PATH": lambda: _daten_pfad("mail_vorlagen.json"),
    "KASSE_PATH": lambda: _daten_pfad("kasse.json"),
    "WWS_PATH": lambda: _daten_pfad("warenwirtschaft.json"),
    "SETTINGS_PATH": lambda: _daten_pfad("settings.json"),
    "DOKTYPEN_PATH": lambda: _daten_pfad("dokumenttypen.json"),
    "MANDATE_DIR": lambda: _daten_pfad("mandate"),
    "PERSONAL_PATH": lambda: _daten_pfad("personal.json"),
    "WORKFLOW_PATH": lambda: _daten_pfad("workflows.json"),
    "LIEFERANTEN_PATH": lambda: _daten_pfad("lieferanten.json"),
    "BESTELLUNGEN_PATH": lambda: _daten_pfad("bestellungen.json"),
    # UI-Layout des PySide6 UI Designers (Struktur/Ribbon/Bandhöhe/Overrides)
    "UI_LAYOUT_PATH": lambda: _daten_pfad("ui_layout.json"),
}


def _pfad_konstanten_in_globals():
    for _name, _fn in _PFADE.items():
        globals()[_name] = _fn()


_pfad_konstanten_in_globals()


def __getattr__(name):
    # Fallback für noch nicht initialisierte Konstanten (PEP 562); die
    # regulären Werte liegen als echte Modul-Globals vor (s.o.).
    fn = _PFADE.get(name)
    if fn is not None:
        return fn()
    raise AttributeError(
        f"module 'core.storage' has no attribute '{name}'")


os.makedirs(DEFAULT_DATA_DIR, exist_ok=True)


# ---------------------------------------------------------------- SQLite-Helfer
# Öffentliche Funktionsnamen bleiben aus Kompatibilitätsgründen erhalten.
# Für die ganze Anwendung ist nur noch SQLite die aktive Ablage.
_LES_CACHE = {}  # nicht mehr verwendet; keine veralteten Dateistempel


def _json_gelesen(path):
    daten = _db.read_data(path)
    return daten if isinstance(daten, dict) else None


def _load(path, key, default=None):
    """Frische Sammlung aus SQLite; ohne zweite vollständige Tiefenkopie.

    ``domain_store.read_collection`` dekodiert jeden Aufruf in eigenständige
    Python-Objekte. Die zusätzliche deepcopy verdoppelte die Arbeit beim
    Laden großer Kunden-, Artikel- und Beleglisten, ohne zusätzlichen Schutz.
    """
    leer = default if default is not None else []
    ergebnis = _db.read_collection(path, key, leer)
    # Für nicht vorhandene Sammlungen bleibt das übergebene Default-Objekt
    # ebenso unabhängig wie bisher; reguläre SQL-Ergebnisse sind bereits neu.
    return copy.deepcopy(leer) if ergebnis is leer else ergebnis


def _save(path, key, data):
    from core.relational_store import COLLECTIONS
    if key in COLLECTIONS.get(os.path.splitext(os.path.basename(path))[0], ()) and isinstance(data, list):
        _db.write_collection(path, key, data)
        return
    _db.write_object_field(path, key, data)


def append_array_item(path, section, item):
    """Ein Element an eine SQL-Sammlung anhängen statt alle neu zu schreiben."""
    _db.append_array_item(path, section, item)


def update_scalar_fields(path, changes):
    """Gezielte und transaktionssichere Aktualisierung von UI-Einstellungen."""
    _db.update_scalar_fields(path, changes)


# Auch frei strukturierte JSON-Dateien (z. B. Theme, Einstellungen) gehören
# zur Datenbank; nur explizite Exporte außerhalb des Datenverzeichnisses
# werden als JSON-Dateien geschrieben.
load_document = _db.read_data
save_document = _db.write_data
remove_document = _db.remove_data
document_exists = _db.data_exists
transaction = _db.transaction
collection_revision = _db.collection_revision


# Alt-Namen (mpos.py) beibehalten
_load_json = _load
_save_json = _save


# ---------------------------------------------------------------- Stammdaten
def load_profiles():
    return _load(FIRMEN_PATH, "profiles")


def save_profiles(p):
    _save(FIRMEN_PATH, "profiles", p)


def load_kunden():
    return _load(KUNDEN_PATH, "kunden")


def save_kunden(k):
    # Auch bei einer ausdrücklich ausgelösten Massenlöschung werden
    # Kundennummern nicht für andere Personen wieder freigegeben.
    from core.record_operations import kunden_nummern_ohne_nutzlast
    with transaction():
        bisher = kunden_nummern_ohne_nutzlast()
        neu = {str(r.get('kundennr') or '') for r in k}
        kunden_nummern_reservieren(bisher - neu)
        _save(KUNDEN_PATH, "kunden", k)


def kunden_nummern_reservieren(nummern):
    nummern = {str(n).strip() for n in nummern if n}
    if not nummern:
        return
    pfad = _daten_pfad("kunden_nummern_reserviert.json")
    with transaction():
        bisher = set(load_document(pfad, []))
        if not nummern <= bisher:
            save_document(pfad, sorted(bisher | nummern))


def geschuetzte_kundennummern():
    from core.kontakte import laden
    from core.record_operations import beleg_kundenreferenzen_ohne_nutzlast
    pfad = _daten_pfad("kunden_nummern_reserviert.json")
    return (set(load_document(pfad, [])) |
            {str(x.get('firma_kundennr') or '').strip() for x in laden()
             if x.get('firma_kundennr')} |
            beleg_kundenreferenzen_ohne_nutzlast())


def load_artikelstamm():
    return _load(ARTIKEL_PATH, "artikel")


# ---------------------------------------------------------------- Lieferanten
def lieferant_ist_referenz(record):
    """Freigaben sind Live-Referenzen, niemals eigene Lieferanten."""
    return bool(record.get('quelle_firma') or record.get('quelle_bereich'))


def load_eigene_lieferanten():
    return [r for r in _load(LIEFERANTEN_PATH, 'lieferanten')
            if not lieferant_ist_referenz(r)]


def load_lieferanten(profil=None):
    """Eigene plus virtuelle Lieferanten; optional Kunden-Firmenkontext.

    Historische Aufrufer ohne Firmenkontext (Stammdaten-Gesamtverwaltung)
    erhalten die bestehende Gesamtansicht. Ein Belegpicker gibt bewusst sein
    ausgewähltes Profil an und sieht nur freigegebene passende Kunden.
    """
    eigene = load_eigene_lieferanten()
    rows = eigene + _firmen_als_lieferanten(eigene)
    if profil is None:
        return rows
    from core.kunden_scope import profilname, sichtbar
    firma = profilname(profil)
    def passt(record):
        if record.get('quelle_bereich') == 'kunden':
            return sichtbar(record, aktives_profil=firma)
        # Alte und explizit geteilte Lieferanten bleiben global. Bereits
        # zugeordnete eigene Lieferanten bleiben in ihrem Firmenkontext.
        owner = profilname(record.get('unternehmen_profil'))
        return not owner or owner == firma or bool(record.get('unternehmensuebergreifend'))
    return [r for r in rows if passt(r)]


def load_lieferanten_auswahl(profil=None):
    """Aktive Lieferantenauswahl; keine neuen Stammdatensatz-Kopien."""
    return [r for r in load_lieferanten(profil) if not r.get('archiviert')
            and str(r.get('status', 'Aktiv')).casefold() == 'aktiv']


def _firmen_als_lieferanten(eigene):
    """Kompatibilitätsname für konfigurierbare referenzierte Freigaben."""
    from core.stammdaten_freigaben import virtuelle_datensaetze
    return virtuelle_datensaetze('lieferanten', vorhanden=eigene)


def save_lieferanten(l):
    # Keine neuen Kopien von Freigaben persistieren. Bereits irrtümlich
    # gespeicherte Altkopien bleiben unverändert im Rohbestand erhalten
    # (können frühere Benutzereingaben enthalten), erscheinen aber nicht
    # länger anstelle der aktuellen Live-Referenz.
    with transaction():
        altkopien = [r for r in _load(LIEFERANTEN_PATH, 'lieferanten')
                     if lieferant_ist_referenz(r)]
        eigene = [r for r in l if not lieferant_ist_referenz(r)]
        _save(LIEFERANTEN_PATH, "lieferanten", eigene + altkopien)


# ------------------------------------------------------------ EK-Bestellungen
def load_bestellungen():
    return _load(BESTELLUNGEN_PATH, "bestellungen")


def save_bestellungen(b):
    _save(BESTELLUNGEN_PATH, "bestellungen", b)


def next_ek_bestellnr_in(bestellungen):
    """Nächste freie EK-Bestellnummer (EK-0001, EK-0002, ...)."""
    max_nr = 0
    for b in bestellungen:
        nr = str(b.get("bestellnr", ""))
        if nr.startswith("EK-"):
            try:
                max_nr = max(max_nr, int(nr[3:]))
            except ValueError:
                pass
    return f"EK-{max_nr + 1:04d}"


def next_lieferantennr_in(lieferanten):
    """Nächste freie Lieferantennummer (L-0001, L-0002, ...)."""
    max_nr = 0
    for l in lieferanten:
        nr = str(l.get("lieferantennr", ""))
        if nr.startswith("L-"):
            try:
                max_nr = max(max_nr, int(nr[2:]))
            except ValueError:
                pass
    return f"L-{max_nr + 1:04d}"


def next_lieferantennr():
    return next_lieferantennr_in(load_lieferanten())


def ensure_lieferantennrn():
    """Migration: vergibt Lieferantennummern für Bestände ohne Nummer."""
    lieferanten = load_lieferanten()
    geaendert = False
    for l in lieferanten:
        if not l.get("lieferantennr"):
            l["lieferantennr"] = next_lieferantennr_in(lieferanten)
            geaendert = True
    if geaendert:
        save_lieferanten(lieferanten)
    return lieferanten


def save_artikelstamm(a):
    _save(ARTIKEL_PATH, "artikel", a)


def load_belege(*, firmenmigration=True):
    records = _load(BELEGE_PATH, "belege")
    from core.firmen_snapshot import (beleg_firma_aenderbar, beleg_firma_ersetzen,
                                     beleg_profilname, firmenprofil_index)

    if firmenmigration and any(record.get("unternehmen_profil") for record in records):
        profile = {p["profil_name"]: p for p in load_profiles() if p.get("profil_name")}
        index = firmenprofil_index(profile.values())

        def nachzuholen(record):
            bisher = record.get("unternehmen_profil")
            if not bisher or not beleg_firma_aenderbar(record):
                return None
            ziel = beleg_profilname(record, index)
            snapshot = record.get("firma_snapshot") or {}
            if ziel and (ziel != bisher or ziel != snapshot.get("profil_name")):
                return ziel
            return None

        if any(nachzuholen(record) for record in records):
            with transaction():
                records = _load(BELEGE_PATH, "belege")
                profile = {p["profil_name"]: p for p in load_profiles() if p.get("profil_name")}
                index = firmenprofil_index(profile.values())
                geaendert = False
                for record in records:
                    if ziel := nachzuholen(record):
                        if (record.get("firma_snapshot") or {}).get("profil_name") == record.get("unternehmen_profil"):
                            record["firma_snapshot"]["profil_name"] = ziel
                            record["unternehmen_profil"] = ziel
                        else:
                            beleg_firma_ersetzen(record, profile[ziel])
                        geaendert = True
                if geaendert:
                    save_belege(records)
    for r in records:
        if "belegnummer" in r and "rechnungsnummer" not in r:
            r["rechnungsnummer"] = r.pop("belegnummer")
        from core.reisekosten_buchung import normalisiere_finanzbeleg
        normalisiere_finanzbeleg(r)
    return records


class BelegAenderungen(list):
    """Belegliste mit bekannten Änderungen an bestehenden Positionen und Anhängen."""

    def __init__(self, records, basis, positionen, basis_digest=None):
        super().__init__(records)
        self.basis = basis
        self.positionen = positionen
        self.basis_digest = basis_digest


def save_belege(records):
    if isinstance(records, BelegAenderungen):
        from core.normalized_store import _digest
        from core.record_operations import DatensatzKonflikt
        erwartet = records.basis_digest or _digest(records.basis)
        with transaction():
            if (_digest(records.basis) == erwartet and _db.write_collection_delta(
                    BELEGE_PATH, "belege", records.basis,
                    [(pos, records[pos]) for pos in records.positionen],
                    records[len(records.basis):])):
                return
            # Delta kann bei normalisierten Altwerten / leerer neuer
            # Sammlung nicht passen. Nur bei unveränderter Arbeitsbasis
            # ist der allgemeine Schreibpfad zulässig. Keine alte Liste
            # über inzwischen gespeicherte fremde Datensätze schreiben.
            if _digest(load_belege(firmenmigration=False)) != erwartet:
                raise DatensatzKonflikt("Der Belegbestand wurde zwischenzeitlich geändert. Bitte aktualisieren.")
            _save(BELEGE_PATH, "belege", records)
        return
    _save(BELEGE_PATH, "belege", records)


def belege_unternehmen_zuordnen(ids, profilname, *, erwartet=None):
    """Ändert Zuordnung und Aussteller-Snapshot der Belege atomar."""
    from core.firmen_snapshot import beleg_firma_aenderbar, beleg_firma_ersetzen

    from core.beleg_hierarchie import belegketten

    ids = set(ids)
    with transaction():
        ziel = next((p for p in load_profiles() if p.get("profil_name") == profilname), None)
        if ziel is None:
            raise ValueError("Das Zielunternehmen existiert nicht mehr.")
        records = _load(BELEGE_PATH, "belege")
        if erwartet is not None:
            from core.normalized_store import _digest
            if _digest(load_belege(firmenmigration=False)) != erwartet:
                raise ValueError("Der Belegbestand wurde zwischenzeitlich geändert. Bitte erneut auswählen.")
        if not ids <= {r.get("id") for r in records}:
            raise ValueError("Die Auswahl hat sich geändert. Bitte erneut auswählen.")
        ausgewaehlt = belegketten(records, ids)
        if not all(beleg_firma_aenderbar(record) for record in ausgewaehlt):
            raise ValueError("Kassenbelege und Belege mit einer echten TSE-Signatur können nicht verschoben werden.")
        for record in ausgewaehlt:
            if (record.get("unternehmen_profil") != profilname
                    or (record.get("firma_snapshot") or {}).get("profil_name") != profilname):
                beleg_firma_ersetzen(record, ziel)
        save_belege(records)
    return {record["id"]: record for record in ausgewaehlt}


def append_beleg(record):
    """Einen Beleg atomar anhängen, unveränderte Bestandsbelege schonen."""
    append_array_item(BELEGE_PATH, "belege", record)


def store_mandat_file(src_path, kunden_name, kunden_id=None):
    """Kopiert die Mandatsdatei in die lokale Ablage, liefert den neuen Pfad."""
    ext = os.path.splitext(src_path)[1].lower() or ".pdf"
    safe = "".join(c for c in kunden_name if c.isalnum() or c in "-_ ")
    safe = safe.strip().replace(" ", "_")[:64] or "Mandat"
    ident = "".join(c for c in str(kunden_id or "") if c.isalnum())[:36]
    with open(src_path, "rb") as fsrc:
        fd, dest = tempfile.mkstemp(prefix=f"{safe}_{ident + '_' if ident else ''}",
                                    suffix=ext, dir=MANDATE_DIR)
        try:
            with os.fdopen(fd, "wb") as fdst:
                shutil.copyfileobj(fsrc, fdst)
                fdst.flush()
                os.fsync(fdst.fileno())
        except BaseException:
            os.unlink(dest)
            raise
    return dest


# ---------------------------------------------------------------- Kasse
def load_kasse_state():
    return _load(KASSE_PATH, "state",
                 {"offen": False, "card_only": False, "bargeld": 0.0,
                  "geoeffnet_am": None,
                  "verkaufsort": None, "terminal": None})


def save_kasse_state(s):
    _save(KASSE_PATH, "state", s)


def load_profile():
    return _load(KASSE_PATH, "wechselgeld_profile", {})


def save_profile(p):
    _save(KASSE_PATH, "wechselgeld_profile", p)


def load_gruppen():
    return _load(KASSE_PATH, "sammelgruppen", [])


def save_gruppen(g):
    _save(KASSE_PATH, "sammelgruppen", g)


def load_abschluesse():
    return _load(KASSE_PATH, "abschluesse", [])


def save_abschluesse(a):
    _save(KASSE_PATH, "abschluesse", a)


def next_bon_nr():
    """Bonnummer transaktionssicher erhöhen, ohne Kassendaten neu zu schreiben."""
    with transaction():
        n = _db.read_integer_field(KASSE_PATH, "bon_counter", 0) + 1
        _db.write_integer_field(KASSE_PATH, "bon_counter", n)
        return n
# ---------------------------------------------------------------- Kundennr
def next_kundennr():
    """Nächste freie Kundennummer, nicht aus alten Belegen/Kontakten."""
    from repositories.kunden_repository import KundenRepository
    return KundenRepository().naechste_nummer()


def ensure_kundennrn():
    """Vergibt fehlende Nummern in einem Durchlauf statt quadratisch.

    Gerade ältere große Datenbestände enthielten viele Kunden ohne ID;
    vorher wurde für JEDEN dieser Kunden die gesamte Liste durchlaufen.
    Das Ergebnis und die einmalige Persistierung bleiben unverändert.
    """
    kunden = load_kunden()
    max_nr = 0
    for nr in geschuetzte_kundennummern() if any(not k.get("kundennr") for k in kunden) else ():
        if nr.startswith("K-"):
            try: max_nr = max(max_nr, int(nr[2:]))
            except ValueError: pass
    for k in kunden:
        nr = str(k.get("kundennr", ""))
        if nr.startswith("K-"):
            try:
                max_nr = max(max_nr, int(nr[2:]))
            except ValueError:
                pass
    geaendert = False
    for k in kunden:
        if not k.get("kundennr"):
            max_nr += 1
            k["kundennr"] = f"K-{max_nr:04d}"
            geaendert = True
        if "kundentyp" not in k:
            k["kundentyp"] = "Privat"
            geaendert = True
    if geaendert:
        save_kunden(kunden)
    return kunden


def next_kundennr_in(kunden):
    max_nr = 0
    for k in kunden:
        nr = str(k.get("kundennr", ""))
        if nr.startswith("K-"):
            try:
                max_nr = max(max_nr, int(nr[2:]))
            except ValueError:
                pass
    return f"K-{max_nr + 1:04d}"


# ---------------------------------------------------------- letztes Profil
def load_last_profile_name():
    return _load(FIRMEN_PATH, "letztes_profil", "")


def save_last_profile_name(name):
    _save(FIRMEN_PATH, "letztes_profil", name)


# ------------------------------------------------------------ Bestellnr
def next_bestellnr():
    return _next_counter("bestell_counter", "B")
# ---------------------------------------------------------------- Artikelnr
def next_artikelnr_in(artikel):
    max_nr = 0
    for a in artikel:
        nr = str(a.get("artikelnr", ""))
        if nr.startswith("A-"):
            try:
                max_nr = max(max_nr, int(nr[2:]))
            except ValueError:
                pass
    return f"A-{max_nr + 1:04d}"


def next_artikelnr():
    return next_artikelnr_in(load_artikelstamm())


def ensure_artikelnrn():
    """Fehlende Artikelnummern linear vergeben (vorher O(n²))."""
    artikel = load_artikelstamm()
    max_nr = 0
    for a in artikel:
        nr = str(a.get("artikelnr", ""))
        if nr.startswith("A-"):
            try:
                max_nr = max(max_nr, int(nr[2:]))
            except ValueError:
                pass
    geaendert = False
    for a in artikel:
        if not a.get("artikelnr"):
            max_nr += 1
            a["artikelnr"] = f"A-{max_nr:04d}"
            geaendert = True
    if geaendert:
        save_artikelstamm(artikel)
    return artikel
# ---------------------------------------------------- Dokument-Nummernkreise
def _next_counter(key, prefix):
    with transaction():
        n = _db.read_integer_field(BELEGE_PATH, key, 0) + 1
        _db.write_integer_field(BELEGE_PATH, key, n)
        return f"{prefix}-{datetime.now().strftime('%Y%m%d')}-{n:04d}"


def next_fortlaufend(prefix, typ=None):
    """Fortlaufende Nummer atomar vergeben, ohne Belege neu zu schreiben.

    Ein Beleg mit dieser Nummer darf nicht existieren. Kollisionen werden
    mit gezielten SQL-Abfragen der Nummernfelder ermittelt (auch für ältere
    Datensätze mit dem Feld ``belegnummer``). Der Zähler selbst wird nur
    einmal und direkt im SQL-Datenbaum aktualisiert.
    """
    import core.storage as _self
    key = f"fortlaufend_{prefix}"
    with transaction():
        n = _db.read_integer_field(_self.BELEGE_PATH, key, 0)
        # Innerhalb der Transaktion ermitteln, damit zwischen Kollisions-
        # prüfung und Persistierung keine konkurrierende Ausgabe erfolgt.
        from core.record_operations import (belegnummer_vergeben,
                                            alle_belegnummern_ohne_belegdaten)
        belegte = None
        while True:
            n += 1
            nummer = f"{prefix}-{n:04d}"
            if not typ:
                break
            if belegte is None:
                if not belegnummer_vergeben(nummer):
                    break
                # Importierte Altbestände können den Zähler über Hunderte
                # bereits belegter Nummern hinweg zurückgesetzt haben.
                # In diesem Sonderfall einmal NUR Nummern lesen.
                belegte = alle_belegnummern_ohne_belegdaten()
            if nummer not in belegte:
                break
        _db.write_integer_field(_self.BELEGE_PATH, key, n)
        return nummer


def peek_fortlaufend(prefix):
    """Nächste fortlaufende Nummer ohne Vergabe anzeigen."""
    import core.storage as _self
    n = _db.read_integer_field(_self.BELEGE_PATH, f"fortlaufend_{prefix}", 0) + 1
    return f"{prefix}-{n:04d}"


def set_fortlaufend(prefix, naechste):
    """Zähler so setzen, dass beim nächsten Aufruf 'naechste' folgt."""
    import core.storage as _self
    try:
        n = max(0, int(naechste))
    except (TypeError, ValueError):
        return
    _db.write_integer_field(_self.BELEGE_PATH, f"fortlaufend_{prefix}", n - 1)


def peek_naechste_nummer(typ):
    """Anzeige der nächsten Nummer für einen Dokumenttyp (ohne sie zu
    verbrauchen) – je nach konfiguriertem Nummernkreis."""
    import core.storage as _self
    from core.doktypen import doktyp
    cfg = doktyp(typ)
    kreis = cfg.get("nummernkreis", "zeitstempel")
    prefix = cfg.get("prefix") or "X"
    if kreis == "fortlaufend":
        return peek_fortlaufend(prefix)
    if kreis == "lieferschein":
        n = _db.read_integer_field(_self.BELEGE_PATH, "lieferschein_counter", 0) + 1
        return f"LS-{datetime.now().strftime('%Y%m%d')}-{n:04d}"
    if kreis == "gutschein":
        return "GC-XXXXXXXXXXXX"
    return f"{prefix}-JJJJMMTT-HHMMSS"


def next_lieferscheinnr():
    return _next_counter("lieferschein_counter", "LS")


def next_gutscheinnr():
    """Gutschein-Code NICHT nach Schemaerrat (kein GS-Datum-Laufindex):
    zuf\u00e4lliger, gehasht wirkender Code (GC-XXXXXXXXXXXX, 48 Bit aus
    secrets) \u2013 nicht aus fr\u00fcheren Codes ableitbar. Kollisionspr\u00fcfung
    gegen vorhandene Gutscheincodes."""
    import secrets as _secrets
    vorhandene = set()
    for g in _load(BELEGE_PATH, "gutscheine", []):
        code = g.get("code") or g.get("nummer") if isinstance(g, dict)\
            else None
        if code:
            vorhandene.add(str(code))
    for r in _load(BELEGE_PATH, "belege", []):
        if isinstance(r, dict)\
                and r.get("typ") == "Gutschein":
            if r.get("rechnungsnummer"):
                vorhandene.add(str(r["rechnungsnummer"]))
    while True:
        code = "GC-" + _secrets.token_hex(6).upper()
        if code not in vorhandene:
            return code
# ------------------------------------------------------------ Aufträge/Abos
def next_auftragsnr():
    return _next_counter("auftrag_counter", "B")

# ------------------------------------------------------------ Gutscheine
def load_gutscheine():
    return _load(BELEGE_PATH, "gutscheine", [])

def save_gutscheine(g):
    _save(BELEGE_PATH, "gutscheine", g)
