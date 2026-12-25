"""Kontrolliertes Entfernen von Werten einer Stammdaten-Spalte.

Löscht *nicht* die Definition und niemals Identitäten, Bestände, Buchungen.
Vor jeder Massenoperation wird eine konsistente SQLite-Sicherung erstellt.
"""
from datetime import datetime, timezone
from pathlib import Path

from core import storage, database
from core.stammdaten_feldkatalog import ist_systemfeld, ist_geschuetzt
from core.stammdaten_eigenschaften import laden


def _datenquelle(ziel):
    if ziel == 'kunden':
        return storage.load_kunden, storage.save_kunden
    if ziel == 'artikel':
        return storage.load_artikelstamm, storage.save_artikelstamm
    if ziel == 'firmen':
        return storage.load_profiles, storage.save_profiles
    if ziel == 'lieferanten':
        return storage.load_eigene_lieferanten, storage.save_lieferanten
    if ziel == 'personal':
        from core.payroll import daten
        return daten.load_mitarbeiter, daten.save_mitarbeiter
    raise ValueError('Unbekannter Stammdatenbereich')


def spaltenwerte_loeschen(ziel, key, *, session):
    """Entfernt alle Werte genau einer Spalte, reversibel via Sicherung.

    Rückgabe: (Anzahl betroffener Datensätze, Pfad zur SQLite-Sicherung).
    Setzt voraus, dass die UI zuvor die passende Berechtigung kontrolliert.
    """
    from application.berechtigungen import FachlicheBerechtigung
    rechte = FachlicheBerechtigung(session, session_erforderlich=True)
    rechte.erfordern('tab_einstellungen')
    rechte.erfordern({'kunden':'akt_kunden_loeschen',
                      'artikel':'akt_artikel_loeschen',
                      'personal':'akt_personal_stamm',
                      'firmen':'akt_loeschen', 'lieferanten':'akt_loeschen'}.get(ziel, 'akt_loeschen'))
    if ist_geschuetzt(ziel, key):
        raise ValueError('Dieses Systemfeld ist für den Datenbetrieb erforderlich und geschützt.')
    cfg = laden(ziel)
    ist_custom = any(f['key'] == key for f in cfg['felder'])
    if not ist_systemfeld(ziel, key) and not ist_custom:
        raise ValueError('Unbekanntes Feld – kein Datensatz wird verändert.')
    if ziel in ('kunden','firmen','personal','artikel','lieferanten'):
        load, save = _datenquelle(ziel)
    else:
        from core.stammdaten_bereiche import daten_dokument
        filename=daten_dokument(ziel)
        load=lambda: storage.load_document(filename, [])
        save=lambda records: storage.save_document(filename,records)
    # Snapshot *vor* Beginn des Schreibvorgangs. Nie SQLite-Dateien bei
    # laufender Anwendung durch direktes Dateikopieren sichern.
    now = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')
    backup = Path(storage.data_dir()) / 'migration_backups' / f'vor_spaltenloeschung_{ziel}_{now}.sqlite3'
    # In einem globalen SQLite-Schreiblock wären Datenbanksicherungen unzulässig;
    # Sicherung vor der Transaktion erzeugen. Die Operation selbst ist atomar.
    database.backup_database(backup)
    geaendert = 0
    with storage.transaction():
        rows = load()
        for record in rows:
            if not isinstance(record, dict):
                continue
            if ist_custom:
                werte = record.get('formular_werte')
                if isinstance(werte, dict) and key in werte:
                    werte.pop(key)
                    geaendert += 1
            elif key in record:
                record.pop(key)
                geaendert += 1
        if geaendert:
            save(rows)
    return geaendert, str(backup)
