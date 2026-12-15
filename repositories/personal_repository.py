"""Gezielte Mitarbeiter-Stammdatenzugriffe über die vorhandene SQLite-Engine.

Personalnummern bleiben Geschäftskennzeichen; IDs werden bestehenden Sätzen
nicht nachträglich aufgedrückt. Geänderte Sätze werden konfliktgesichert
adressiert, ohne alle übrigen Mitarbeiter neu zu schreiben.
"""
from __future__ import annotations

from core import record_operations as records, storage
from core.payroll import daten


class PersonalRepository:
    def alle(self):
        return daten.load_mitarbeiter()

    def naechste_nummer(self):
        """Nur Personalnummern aus SQL lesen, nicht alle Mitarbeiter."""
        return records.naechste_prefix_nummer(
            storage.PERSONAL_PATH, "mitarbeiter", "persnr", "P-",
            nur_ziffern=True)

    def hole(self, persnr):
        return records.hole(storage.PERSONAL_PATH, "mitarbeiter", "persnr", str(persnr))

    def anlegen(self, mitarbeiter):
        nummer = str(mitarbeiter.get("persnr") or "").strip()
        if not nummer:
            raise ValueError("Personalnummer fehlt")
        with storage.transaction():
            if self.hole(nummer)[0] is not None:
                raise ValueError("Personalnummer ist bereits vergeben")
            storage.append_array_item(storage.PERSONAL_PATH, "mitarbeiter", mitarbeiter)
        return mitarbeiter

    def aendern(self, persnr, mitarbeiter, erwartet=None):
        return records.ersetze(storage.PERSONAL_PATH, "mitarbeiter", "persnr",
                               str(persnr), mitarbeiter, erwartet)

    def loeschen(self, persnr, erwartet=None):
        return records.entferne(storage.PERSONAL_PATH, "mitarbeiter", "persnr",
                               str(persnr), erwartet)
