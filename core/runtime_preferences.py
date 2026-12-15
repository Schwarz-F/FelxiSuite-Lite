"""Qt-unabhaengige Laufzeitoptionen fuer fachliche Dienste.

Wenn die Anwendung ihr Einstellungsmodul bereits geladen hat, bleiben
alle bisherigen UI-Migrationen und Test-Doubles wirksam. Im reinen
Hintergrund-/CLI-Betrieb wird kein Qt nur wegen einer einzelnen Option
importiert; diese Option liegt direkt im vorhandenen SQLite-Profil.
"""
from __future__ import annotations

import sys
from core import storage


def tse_backend():
    """Aktueller TSE-Backendmodus ohne erzwungenen Qt-Modulimport."""
    ui_einstellungen = sys.modules.get('settings')
    loader = getattr(ui_einstellungen, 'load_settings', None)
    if callable(loader):
        daten = loader(include_secrets=False)
    else:
        daten = storage.load_document(storage.SETTINGS_PATH, {})
    if not isinstance(daten, dict):
        return 'legacy'
    return daten.get('tse_backend', 'legacy')
