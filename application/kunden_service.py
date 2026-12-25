"""Fachliche Kundenoperationen ohne Qt-Abhängigkeit.

Prüfung, Nummernvergabe und Speichern erfolgen innerhalb EINER Transaktion.
Die UI benötigt keine Kenntnisse über SQL und Listen-Replacements mehr.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from uuid import uuid4

from core import storage
from application.berechtigungen import FachlicheBerechtigung
from core.record_operations import DatensatzKonflikt
from repositories.kunden_repository import KundenRepository


class KundenService:
    def __init__(self, repository=None, *, session=None):
        self.repository = repository or KundenRepository()
        self._rechte = FachlicheBerechtigung(session)

    def speichern(self, daten, original_nummer=None, erwartet=None):
        self._rechte.erfordern('akt_kunden_bearbeiten')
        kunde = deepcopy(daten)
        kunde["name"] = str(kunde.get("name") or "").strip()
        if not kunde["name"]:
            raise ValueError("Bitte Empfänger-Namen eingeben.")
        with storage.transaction():
            aktuell = None
            if original_nummer:
                vorher, aktuell = self.repository.hole(original_nummer)
                if vorher is None:
                    raise DatensatzKonflikt("Der ursprüngliche Kunde existiert nicht mehr.")
                if erwartet is not None and erwartet != aktuell:
                    raise DatensatzKonflikt("Der Kunde wurde in einem anderen Fenster geändert. Bitte neu laden.")
                # Teilupdates (z.B. Import) müssen vor der Namensprüfung
                # die tatsächliche, bestehende Firmenzuordnung übernehmen.
                kunde = {**vorher, **kunde}
                if vorher.get("id"):
                    kunde["id"] = vorher["id"]
                if not kunde.get("kundennr"):
                    kunde["kundennr"] = original_nummer
            gleiche = getattr(self.repository, 'gleicher_name', None)
            alle = None if callable(gleiche) else self.repository.alle()
            kandidaten = gleiche(kunde['name']) if callable(gleiche) else alle
            if any(str(x.get("name") or "").casefold() == kunde["name"].casefold()
                   and str(x.get("unternehmen_profil") or "") == str(kunde.get("unternehmen_profil") or "")
                   and str(x.get("kundennr") or "") != str(original_nummer or "")
                   for x in kandidaten):
                raise ValueError("Ein anderer Kunde mit diesem Namen ist bereits gespeichert.")
            if original_nummer:
                self.repository.aendern(original_nummer, kunde, aktuell)
            else:
                if not kunde.get("kundennr"):
                    from core.storage import next_kundennr_in
                    naechste = getattr(self.repository, 'naechste_nummer', None)
                    kunde['kundennr'] = (naechste() if callable(naechste)
                                          else next_kundennr_in(alle))
                if not kunde.get("id"):
                    kunde["id"] = uuid4().hex
                if not kunde.get("angelegt_am"):
                    kunde["angelegt_am"] = datetime.now().strftime("%d.%m.%Y")
                self.repository.anlegen(kunde)
        return kunde

    def archivieren(self, nummer, archiviert, erwartet=None):
        self._rechte.erfordern('akt_kunden_bearbeiten')
        with storage.transaction():
            kunde, fingerprint = self.repository.hole(nummer)
            if kunde is None:
                raise DatensatzKonflikt("Der Kunde existiert nicht mehr.")
            if erwartet is not None and fingerprint != erwartet:
                raise DatensatzKonflikt("Der Kunde wurde inzwischen geändert.")
            kunde["archiviert"] = bool(archiviert)
            self.repository.aendern(nummer, kunde, fingerprint)
            return kunde

    def loeschen(self, nummer, erwartet=None):
        self._rechte.erfordern('akt_kunden_loeschen')
        return self.repository.loeschen(nummer, erwartet)
