"""Importiert Stammdaten als eine rückrollbare fachliche Einheit.

CSV/XLSX ist nur Transportformat; ID-, Bild- und Custom-Felder
bestehender Datensätze bleiben erhalten. Keine Gesamtlisten-Replacements.
"""
from __future__ import annotations

from core import storage
from core.record_operations import DatensatzKonflikt
from application.artikel_service import ArtikelService
from application.kunden_service import KundenService


class StammdatenImportService:
    def __init__(self, artikel=None, kunden=None, *, session=None):
        # Ein authentifizierter UI-Aufruf muss seine tatsächliche Sitzung
        # übergeben; sonst würde der alte interne Kompatibilitätspfad
        # Berechtigungsprüfungen umgehen.
        self.artikel = artikel or ArtikelService(session=session)
        self.kunden = kunden or KundenService(session=session)

    @staticmethod
    def _hauptlager_id():
        lagerorte = storage._load(storage.WWS_PATH, 'lagerorte', [])
        return str(lagerorte[0]['id']) if lagerorte else 'hl'

    def artikel_importieren(self, datensaetze):
        haupt = self._hauptlager_id()
        with storage.transaction():
            # Vorher wurde der gesamte Artikelstamm fuer JEDE Importzeile
            # neu geladen (quadratisch bei grossen CSV-Dateien).
            nach_name = {}
            for artikel in self.artikel.repository.alle():
                key = str(artikel.get('name') or '').casefold()
                nach_name.setdefault(key, []).append(artikel)
            anzahl = 0
            for zeile in datensaetze:
                name = str(zeile.get('name') or '').strip()
                if not name:
                    continue
                matches = nach_name.get(name.casefold(), [])
                if len(matches) > 1:
                    raise DatensatzKonflikt(f'Doppelter Artikelname {name}')
                original = matches[0]['name'] if matches else None
                aktuelle_version = (self.artikel.repository.hole(original)[1]
                                    if original else None)
                gespeichert, _delta = self.artikel.speichern(
                    dict(zeile, name=original or name),
                    original_name=original, erwartet=aktuelle_version,
                    lagerort_id=haupt, hauptlager_id=haupt,
                    lagerort_name='Hauptlager', benutzer='Import')
                nach_name[name.casefold()] = [gespeichert]
                anzahl += 1
            return anzahl

    def kunden_importieren(self, datensaetze):
        with storage.transaction():
            # Den Index einmal pro Transaktion aufbauen und bei jedem
            # gespeicherten Importdatensatz fortschreiben.
            nach_name = {}
            for kunde in self.kunden.repository.alle():
                key = str(kunde.get('name') or '').casefold()
                nach_name.setdefault(key, []).append(kunde)
            anzahl = 0
            for zeile in datensaetze:
                name = str(zeile.get('name') or '').strip()
                if not name:
                    continue
                alle_treffer = nach_name.get(name.casefold(), [])
                # Eine explizite Firma im Import ist Teil des
                # Identitätskontextes, auch wenn nur ein Namenstreffer
                # bei einer anderen Firma existiert.
                treffer = alle_treffer
                if 'unternehmen_profil' in zeile:
                    firma = str(zeile.get('unternehmen_profil') or '').strip()
                    treffer = [k for k in alle_treffer
                               if str(k.get('unternehmen_profil') or '').strip() == firma]
                if len(treffer) > 1:
                    raise DatensatzKonflikt(
                        f'Kunde {name} ist in mehreren Unternehmensprofilen vorhanden')
                nr = treffer[0].get('kundennr') if treffer else None
                if treffer and not nr:
                    raise ValueError(f'Kunde {name} hat keine Kundennummer; erst Daten bereinigen')
                version = self.kunden.repository.hole(nr)[1] if nr else None
                gespeichert = self.kunden.speichern(
                    dict(zeile, name=treffer[0]['name'] if treffer else name),
                    original_nummer=nr, erwartet=version)
                nach_name[name.casefold()] = [
                    k for k in alle_treffer
                    if k.get('kundennr') != (nr or gespeichert.get('kundennr'))
                ] + [gespeichert]
                anzahl += 1
            return anzahl
