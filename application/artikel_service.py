"""Artikelpflege und Inventur – alle zusammengehörigen SQL-Änderungen atomar.

Keine PySide6-Abhängigkeit. Das Journal wird in derselben SQLite-Transaktion
wie der Bestand geändert; ein Fehler rollt beide Änderungen zurück.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from math import isfinite
from uuid import uuid4

from core import storage
from application.berechtigungen import FachlicheBerechtigung
from core.record_operations import DatensatzKonflikt
from domain.lager.bestand import gesamtbestand_setzen, menge, ort_bestaende
from repositories.artikel_repository import ArtikelRepository


class ArtikelService:
    def __init__(self, repository=None, *, session=None):
        self.repository = repository or ArtikelRepository()
        self._rechte = FachlicheBerechtigung(session)

    @staticmethod
    def _journal(typ, name, delta, ek, info="", ort="", benutzer="System",
                 wert_vorzeichen=False):
        storage.append_array_item(storage.WWS_PATH, "journal", {
            "zeit": datetime.now().strftime("%d.%m.%Y %H:%M:%S"),
            "typ": typ, "artikel": name, "menge": round(delta, 4),
            "wert": round(float(ek) * (delta if wert_vorzeichen else abs(delta)), 2),
            "info": info,
            "lagerort": ort, "benutzer": benutzer or "System",
        })

    def speichern(self, daten, original_name=None, erwartet=None,
                  lagerort_id="hl", hauptlager_id="hl", lagerort_name="",
                  benutzer="System"):
        self._rechte.erfordern('akt_artikel_bearbeiten')
        felder = deepcopy(daten)
        name = str(felder.get("name") or "").strip()
        if not name:
            raise ValueError("Bitte Artikelbezeichnung eingeben")
        felder["name"] = name
        for field in ("ek_preis", "vk_preis"):
            preis = float(felder.get(field) or 0)
            if not isfinite(preis) or preis < 0:
                raise ValueError(f"{field} muss endlich und nichtnegativ sein")
            felder[field] = preis
        with storage.transaction():
            schneller_name = getattr(self.repository, 'gleicher_name', None)
            schneller_nr = getattr(self.repository, 'gleiche_nummer', None)
            alle = (None if callable(schneller_name) and callable(schneller_nr)
                   else self.repository.alle())
            original = {}
            fingerprint = None
            if original_name is not None:
                original, fingerprint = self.repository.hole(original_name)
                if original is None:
                    raise DatensatzKonflikt("Der Artikel wurde inzwischen gelöscht")
                if erwartet is not None and fingerprint != erwartet:
                    raise DatensatzKonflikt("Der Artikel wurde inzwischen geändert. Bitte neu laden")
            namensgleiche = (schneller_name(name) if callable(schneller_name)
                             else alle)
            if any(str(a.get("name") or "").strip().casefold() == name.casefold()
                   and str(a.get("name") or "") != str(original_name or "")
                   for a in namensgleiche):
                raise ValueError("Ein anderer Artikel mit diesem Namen ist bereits gespeichert")
            art = {**original, **felder}
            nummer = str(art.get("artikelnr") or "").strip()
            if not nummer:
                naechste = getattr(self.repository, 'naechste_nummer', None)
                nummer = (naechste() if callable(naechste)
                          else storage.next_artikelnr_in(alle))
            nummerngleiche = (schneller_nr(nummer) if callable(schneller_nr)
                              else alle)
            if any(str(a.get("artikelnr") or "").strip().casefold() == nummer.casefold()
                   and str(a.get("name") or "") != str(original_name or "")
                   for a in nummerngleiche):
                raise ValueError("Artikelnummer ist bereits vergeben")
            art["artikelnr"] = nummer
            if not art.get("id") and not art.get("uuid") and not art.get("uid"):
                art["id"] = uuid4().hex
            # Ausschließlich fachliche Bestandspflege verändert die Lagerortwerte.
            delta = gesamtbestand_setzen(
                art, original, art.get("bestand"), lagerort_id, hauptlager_id)
            if original_name is not None:
                self.repository.aendern(original_name, art, fingerprint)
            else:
                self.repository.anlegen(art)
            if abs(delta) > 0.00001:
                self._journal("Korrektur (Artikelverwaltung)", name, delta,
                              art.get("ek_preis") or 0, ort=lagerort_name,
                              benutzer=benutzer)
        return art, delta

    def bildzuordnung_setzen(self, name, dateiname, erwartet=None):
        """Nach erfolgreichem Bildschreiben ausschließlich die DB-Referenz ändern."""
        self._rechte.erfordern('akt_artikel_bearbeiten')
        with storage.transaction():
            artikel, fingerprint = self.repository.hole(name)
            if artikel is None:
                raise DatensatzKonflikt("Artikel existiert nicht mehr")
            if erwartet is not None and fingerprint != erwartet:
                raise DatensatzKonflikt("Artikel wurde während der Bildübernahme geändert")
            if dateiname:
                artikel["bild"] = str(dateiname)
            else:
                artikel.pop("bild", None)
            self.repository.aendern(name, artikel, fingerprint)
            return artikel

    def loeschen(self, name, erwartet=None):
        self._rechte.erfordern('akt_artikel_loeschen')
        return self.repository.loeschen(name, erwartet)

    def inventur(self, name, zaehlungen, erwartet=None, hauptlager_id="hl",
                 grund="Inventur", benutzer="System"):
        """Alle Zählungen eines Artikels und die zugehörigen Journaleinträge.

        Erwartete Sollmengen werden mit dem aktuellen Bestand verglichen.
        So kann zwischen Laden der Inventurmaske und Buchen keine Kassen-
        bewegung versehentlich überschrieben werden.
        """
        self._rechte.erfordern('akt_artikel_bearbeiten')
        with storage.transaction():
            artikel, fingerprint = self.repository.hole(name)
            if artikel is None:
                raise DatensatzKonflikt("Der Artikel existiert nicht mehr")
            if erwartet is not None and erwartet != fingerprint:
                raise DatensatzKonflikt("Artikelbestand wurde zwischenzeitlich geändert")
            if artikel.get("bestand") is None:
                raise ValueError("Ein unbegrenzt geführter Artikel kann nicht gezählt werden")
            bo = ort_bestaende(artikel, hauptlager_id)
            seen = set()
            journal = []
            for zeile in zaehlungen:
                oid = str(zeile["ort_id"])
                if oid in seen:
                    raise ValueError("Doppelter Lagerort bei Inventur")
                seen.add(oid)
                ist = menge(zeile["ist"], "Inventur-Istwert")
                soll = menge(zeile["soll"], "Inventur-Sollwert")
                bisher = bo.get(oid, 0.0)
                if abs(soll - bisher) > 0.00011:
                    raise DatensatzKonflikt(f"Bestand im Lagerort {oid} wurde geändert")
                delta = round(ist - soll, 4)
                if abs(delta) > 0.00001:
                    bo[oid] = ist
                    journal.append((delta, f"Zählung: Soll {soll:g} -> Ist {ist:g} · {grund}",
                                    zeile.get("ort_name") or ""))
            if journal:
                artikel["bestand_orte"] = bo
                artikel["bestand"] = round(sum(bo.values()), 4)
                self.repository.aendern(name, artikel, fingerprint)
                for delta, info, ort in journal:
                    self._journal("Inventur", name, delta,
                                  artikel.get("ek_preis") or 0,
                                  info=info, ort=ort, benutzer=benutzer,
                                  wert_vorzeichen=True)
            return artikel, len(journal)
