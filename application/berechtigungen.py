"""Zentrale Prüfung fachlicher Mutationen (nicht nur UI-Buttons).

Der explizite Session-Kontext wird von authentifizierten UI-Aufrufern
übergeben. Interne Migrations- und Testaufrufe ohne Session bleiben aus
Kompatibilitätsgründen zulässig; diese Schnittstelle ersetzt deshalb keine
API-Authentifizierung für einen künftig extern erreichbaren Server.
"""
from __future__ import annotations

from core.auth import ALL_PERMISSION_KEYS


class FachlicheBerechtigung:
    def __init__(self, session=None, *, session_erforderlich=False):
        self.session = session
        # Für neue, von außen erreichbare Schnittstellen streng aktivieren.
        # Bestehende lokale Migrationswerkzeuge ohne Login bleiben bis zu
        # ihrer expliziten Umstellung kompatibel.
        self.session_erforderlich = bool(session_erforderlich)

    def erfordern(self, recht):
        if recht not in ALL_PERMISSION_KEYS:
            raise ValueError(f'Unbekannte Berechtigung: {recht}')
        if self.session is None and self.session_erforderlich:
            raise PermissionError(f'Für diese Aktion ist eine Sitzung erforderlich: {recht}')
        if self.session is not None and not self.session.darf(recht):
            raise PermissionError(f'Berechtigung fehlt: {recht}')
