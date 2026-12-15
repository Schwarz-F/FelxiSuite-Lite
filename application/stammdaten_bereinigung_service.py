"""Gesicherte Massenbereinigung eines Stammdatenbereichs.

Nur authentifizierte Sitzungen dürfen diese irreversible Fachoperation
starten; Konfigurationen und andere Stammdaten bleiben erhalten.
"""
from datetime import datetime, timezone
from pathlib import Path
from application.berechtigungen import FachlicheBerechtigung
from application.stammdaten_spalten_service import _datenquelle
from core import storage, database

RECHTE = {
    'kunden': 'akt_kunden_loeschen',
    'firmen': 'akt_loeschen',
    'personal': 'akt_personal_stamm',
    'artikel': 'akt_artikel_loeschen',
}


def datensaetze_loeschen(ziel, *, session):
    if ziel not in RECHTE:
        from core.stammdaten_bereiche import laden as eigene_bereiche
        if ziel not in {r['id'] for r in eigene_bereiche()}:
            raise ValueError('Unbekannter Stammdatenbereich')
    rechte = FachlicheBerechtigung(session, session_erforderlich=True)
    rechte.erfordern('tab_einstellungen')
    rechte.erfordern(RECHTE.get(ziel, 'akt_loeschen'))
    if ziel in RECHTE:
        load, save = _datenquelle(ziel)
    else:
        from core.stammdaten_bereiche import daten_dokument
        filename=daten_dokument(ziel)
        load=lambda: storage.load_document(filename, [])
        save=lambda records: storage.save_document(filename,records)
    backup = (Path(storage.data_dir()) / 'migration_backups' /
              (f'vor_stammdatenloeschung_{ziel}_' +
               datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f') + '.sqlite3'))
    # Vor jeder Mutation zuerst konsistent sichern; das vermeidet auch
    # gesperrte SQLite-Verbindungen während des Backup-Prozesses.
    database.backup_database(backup)
    with storage.transaction():
        bestand = load()
        if not isinstance(bestand, list):
            raise ValueError('Ungültiger Stammdatenbestand')
        anzahl = len(bestand)
        if anzahl:
            save([])
    return anzahl, str(backup)
