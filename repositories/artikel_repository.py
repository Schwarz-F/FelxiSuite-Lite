"""Einzeldatensatz-Zugriff für Artikel auf vorhandener SQLite-Speicherung."""
from __future__ import annotations

from core import record_operations as records, storage


class ArtikelRepository:
    def alle(self):
        return storage.load_artikelstamm()

    def hole(self, name):
        return records.hole(storage.ARTIKEL_PATH, "artikel", "name", str(name))

    def hole_id(self, artikel_id):
        return records.hole(storage.ARTIKEL_PATH, "artikel", "id", str(artikel_id))

    def gleicher_name(self, name):
        return records.finde_gleich_ohne_datensatzliste(
            storage.ARTIKEL_PATH, 'artikel', 'name', name, strip=True)

    def gleiche_nummer(self, nummer):
        return records.finde_gleich_ohne_datensatzliste(
            storage.ARTIKEL_PATH, 'artikel', 'artikelnr', nummer)

    def naechste_nummer(self):
        return records.naechste_prefix_nummer(
            storage.ARTIKEL_PATH, 'artikel', 'artikelnr', 'A-')

    def anlegen(self, artikel):
        if not str(artikel.get("name") or "").strip():
            raise ValueError("Artikelbezeichnung fehlt")
        with storage.transaction():
            if self.hole(artikel["name"])[0] is not None:
                raise ValueError("Artikelbezeichnung ist bereits vergeben")
            storage.append_array_item(storage.ARTIKEL_PATH, "artikel", artikel)
        return artikel

    def aendern(self, vorheriger_name, artikel, erwartet=None):
        return records.ersetze(storage.ARTIKEL_PATH, "artikel", "name",
                               vorheriger_name, artikel, erwartet)

    def aendern_id(self, artikel_id, artikel, erwartet):
        return records.ersetze(storage.ARTIKEL_PATH, "artikel", "id",
                               str(artikel_id), artikel, erwartet)

    def loeschen(self, name, erwartet=None):
        return records.entferne(storage.ARTIKEL_PATH, "artikel", "name", name, erwartet)
