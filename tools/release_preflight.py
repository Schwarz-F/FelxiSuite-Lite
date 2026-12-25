#!/usr/bin/env python3
"""Nicht-invasive SQLite-Vorabprüfung vor Windows-/macOS-Produktivtests.

Beispiele:
  python tools/release_preflight.py --data-dir /pfad/zu/testdaten
  python tools/release_preflight.py --data-dir /pfad/zu/testdaten \
      --backup-to /andere/platte/sortware_snapshot.sqlite3

Verändert die Quelldatenbank nicht, führt keine Migration aus und benötigt
keine PySide6-Installation. Das optionale Backup ist ein konsistenter SQLite-
Snapshot, aber KEIN vollständiges Backup zusätzlicher Bilder/Dokumentdateien.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile

DATABASE_NAME = 'sortware.sqlite3'
EXPECTED_SCHEMA = 11


def _read_version(connection):
    exists = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone()
    if not exists:
        return None
    row = connection.execute(
        "SELECT value FROM meta WHERE name='relational_schema_version'").fetchone()
    if not row:
        return None
    try:
        return int(row[0])
    except (ValueError, TypeError) as exc:
        raise ValueError('Ungueltige Schema-Versionsnummer') from exc


def _checks(connection):
    integrity = connection.execute('PRAGMA integrity_check').fetchone()
    status = integrity[0] if integrity else 'kein Ergebnis'
    fk_problems = connection.execute('PRAGMA foreign_key_check').fetchall()
    return status, len(fk_problems)


def _read_only(path):
    # Mode=ro vermeidet unabsichtliche Datenänderungen oder Migrationen.
    return sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)


def verify_database(data_dir, backup_to=None):
    """Datenbank read-only prüfen; optional atomaren SQLite-Snapshot sichern."""
    source = Path(data_dir).expanduser().resolve() / DATABASE_NAME
    if not source.is_file():
        raise FileNotFoundError(f'Keine Sortware-Datenbank in: {source.parent}')
    destination = Path(backup_to).expanduser().resolve() if backup_to else None
    if destination is not None and destination == source:
        raise ValueError('Backup darf nicht die Quelldatenbank überschreiben')
    with contextlib.closing(_read_only(source)) as connection:
        status, fk_count = _checks(connection)
        schema = _read_version(connection)
        if status != 'ok' or fk_count:
            raise RuntimeError('Quelle beschädigt: SQLite- oder Fremdschlüsselprüfung fehlgeschlagen')
        if schema is not None and schema > EXPECTED_SCHEMA:
            raise RuntimeError('Die Datenbank stammt aus einer neueren Sortware-Version')
        if destination is not None:
            destination.parent.mkdir(parents=True, exist_ok=True)
            # Niemals in eine existierende Backup-Datei schreiben. Beim
            # Fehler bleibt sie erhalten, ebenso die Originaldatenbank.
            fd, tmp_name = tempfile.mkstemp(prefix='.sortware-snapshot-',
                                            suffix='.sqlite3', dir=destination.parent)
            os.close(fd)
            tmp = Path(tmp_name)
            try:
                with contextlib.closing(sqlite3.connect(tmp)) as target:
                    connection.backup(target)
                    b_status, b_fk = _checks(target)
                    b_schema = _read_version(target)
                    if b_status != 'ok' or b_fk or b_schema != schema:
                        raise RuntimeError('SQLite-Snapshot ist nicht mit der Quelle konsistent')
                # Windows-rename überschreibt nicht. Unter POSIX erreichen
                # wir dieselbe Semantik mit einem atomaren Hartlink.
                if os.name == "nt":
                    os.rename(tmp, destination)
                else:
                    os.link(tmp, destination)
            finally:
                tmp.unlink(missing_ok=True)
    return {
        'datenbank_integritaet': status,
        'fremdschluessel_fehler': fk_count,
        'schema_version': schema,
        'schema_erwartet': EXPECTED_SCHEMA,
        'migration_noetig': schema != EXPECTED_SCHEMA,
        'sqlite_snapshot_erstellt': destination is not None,
        'hinweis': 'Bilder, Vorlagen und sonstige Dateien separat sichern.'
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', required=True, type=Path,
                        help='Ordner mit sortware.sqlite3 (Testkopie empfohlen)')
    parser.add_argument('--backup-to', type=Path,
                        help='Neuer Dateipfad für geprüften SQLite-Snapshot')
    args = parser.parse_args()
    try:
        result = verify_database(args.data_dir, args.backup_to)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (FileNotFoundError, ValueError, RuntimeError, FileExistsError,
            sqlite3.DatabaseError, OSError) as exc:
        parser.exit(2, f'Freigabeprüfung fehlgeschlagen: {exc}\n')


if __name__ == '__main__':
    main()
