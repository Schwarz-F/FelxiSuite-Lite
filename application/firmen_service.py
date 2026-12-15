"""Firmenprofile ohne Ganzlisten-Schreiboperation und ohne Qt."""
from __future__ import annotations

from copy import deepcopy
from uuid import uuid4

from core import storage
from core.record_operations import DatensatzKonflikt
from repositories.firmen_repository import FirmenRepository


class FirmenService:
    def __init__(self, repository=None):
        self.repository = repository or FirmenRepository()

    def speichern(self, daten, original_name=None, erwartet=None):
        profil = deepcopy(daten)
        name = str(profil.get("profil_name") or "").strip()
        if not name:
            raise ValueError("Profilname fehlt")
        profil["profil_name"] = name
        with storage.transaction():
            original = {}
            version = None
            if original_name is not None:
                original, version = self.repository.hole(original_name)
                if original is None:
                    raise DatensatzKonflikt("Das ursprüngliche Firmenprofil existiert nicht mehr")
                if erwartet is not None and version != erwartet:
                    raise DatensatzKonflikt("Firmenprofil wurde zwischenzeitlich verändert")
            profil = {**original, **profil}
            if not profil.get("id") and not profil.get("uuid") and not profil.get("uid"):
                profil["id"] = uuid4().hex
            if original_name is None:
                self.repository.anlegen(profil)
            else:
                self.repository.aendern(original_name, profil, version)
        return profil

    def loeschen(self, name, erwartet=None):
        return self.repository.loeschen(name, erwartet)
