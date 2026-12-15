"""SQL-Repository für Kunden; bestehende Import-/Exportformate bleiben erhalten."""
from __future__ import annotations

from core import record_operations as rows, storage


class KundenRepository:
    def alle(self):
        return storage.load_kunden()

    def hole(self, kundennr):
        return rows.hole(storage.KUNDEN_PATH, "kunden", "kundennr", str(kundennr))

    def gleicher_name(self, name):
        return rows.finde_gleich_ohne_datensatzliste(
            storage.KUNDEN_PATH, 'kunden', 'name', name)

    def naechste_nummer(self):
        return rows.naechste_prefix_nummer(
            storage.KUNDEN_PATH, 'kunden', 'kundennr', 'K-')

    def anlegen(self, kunde):
        if not kunde.get("kundennr"):
            raise ValueError("Kundennummer fehlt")
        with storage.transaction():
            if self.hole(kunde["kundennr"])[0] is not None:
                raise ValueError("Kundennummer ist bereits vergeben")
            storage.append_array_item(storage.KUNDEN_PATH, "kunden", kunde)
        return kunde

    def aendern(self, vorherige_nummer, kunde, erwartet=None):
        return rows.ersetze(storage.KUNDEN_PATH, "kunden", "kundennr",
                            vorherige_nummer, kunde, erwartet)

    def loeschen(self, kundennr, erwartet=None):
        return rows.entferne(storage.KUNDEN_PATH, "kunden", "kundennr",
                             kundennr, erwartet)
