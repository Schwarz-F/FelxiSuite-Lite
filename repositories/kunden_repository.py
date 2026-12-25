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
        next_nr = rows.naechste_prefix_nummer(
            storage.KUNDEN_PATH, 'kunden', 'kundennr', 'K-')
        maximum = int(next_nr[2:]) - 1
        for nr in storage.geschuetzte_kundennummern():
            if nr.startswith("K-"):
                try: maximum = max(maximum, int(nr[2:]))
                except ValueError: pass
        return f"K-{maximum + 1:04d}"

    def anlegen(self, kunde):
        if not kunde.get("kundennr"):
            raise ValueError("Kundennummer fehlt")
        with storage.transaction():
            if (self.hole(kunde["kundennr"])[0] is not None or
                    str(kunde["kundennr"]) in storage.geschuetzte_kundennummern()):
                raise ValueError("Kundennummer ist bereits vergeben")
            storage.append_array_item(storage.KUNDEN_PATH, "kunden", kunde)
        return kunde

    def aendern(self, vorherige_nummer, kunde, erwartet=None):
        with storage.transaction():
            neuer_wert = str(kunde.get("kundennr") or "")
            if neuer_wert != str(vorherige_nummer):
                if neuer_wert in storage.geschuetzte_kundennummern():
                    raise ValueError("Kundennummer ist bereits vergeben")
                storage.kunden_nummern_reservieren([vorherige_nummer])
            return rows.ersetze(storage.KUNDEN_PATH, "kunden", "kundennr",
                                vorherige_nummer, kunde, erwartet)

    def loeschen(self, kundennr, erwartet=None):
        with storage.transaction():
            alt = rows.entferne(storage.KUNDEN_PATH, "kunden", "kundennr",
                                 kundennr, erwartet)
            storage.kunden_nummern_reservieren([kundennr])
            return alt
