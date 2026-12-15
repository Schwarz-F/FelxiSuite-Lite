"""Gezielte Firmenprofil-Operationen im bestehenden SQL-Profilbaum."""
from __future__ import annotations

from core import record_operations as records, storage


class FirmenRepository:
    def alle(self):
        return storage.load_profiles()

    def hole(self, name):
        return records.hole(storage.FIRMEN_PATH, "profiles", "profil_name", str(name))

    def anlegen(self, profil):
        with storage.transaction():
            if self.hole(profil["profil_name"])[0] is not None:
                raise ValueError("Firmenprofil ist bereits vorhanden")
            storage.append_array_item(storage.FIRMEN_PATH, "profiles", profil)
        return profil

    def aendern(self, name, profil, erwartet=None):
        return records.ersetze(storage.FIRMEN_PATH, "profiles", "profil_name",
                               name, profil, erwartet)

    def loeschen(self, name, erwartet=None):
        return records.entferne(storage.FIRMEN_PATH, "profiles", "profil_name",
                               name, erwartet)
