"""Mitarbeiter-Stammdatenpflege ohne UI-Abhängigkeit.

Stammdatensatz, Konfliktprüfung, Abhängigkeitsprüfung und Auditlog werden
in derselben SQLite-Transaktion behandelt. Lohn-, Zeit- und Dienstplan-
Berechnungsregeln werden hier ausdrücklich nicht geändert.
"""
from __future__ import annotations

from copy import deepcopy
from uuid import uuid4

from core import storage
from application.berechtigungen import FachlicheBerechtigung
from core.payroll import daten
from core.record_operations import DatensatzKonflikt
from repositories.personal_repository import PersonalRepository


class MitarbeiterHatAbhaengigkeiten(ValueError):
    def __init__(self, anzahl):
        self.anzahl = anzahl
        text = ", ".join(f"{name}: {wert}" for name, wert in anzahl.items() if wert)
        super().__init__(f"Mitarbeiter hat abhängige Daten ({text}); bitte deaktivieren")


class PersonalService:
    def __init__(self, repository=None, *, session=None):
        self.repository = repository or PersonalRepository()
        self._rechte = FachlicheBerechtigung(session)

    @staticmethod
    def _naechste_nummer(datensaetze):
        nummern = []
        for eintrag in datensaetze:
            text = str(eintrag.get("persnr") or "")
            if text.startswith("P-") and text[2:].isdigit():
                nummern.append(int(text[2:]))
        return f"P-{(max(nummern, default=0) + 1):04d}"

    @staticmethod
    def _abhaengigkeiten(persnr):
        nummer = str(persnr)
        werte = daten.mitarbeiter_mit_abhaengigkeiten(nummer)
        # Zusätzlich den Dienstplan prüfen: keine Schichten oder Wünsche
        # mit einer gelöschten Personalnummer verwaisen lassen.
        werte["dienstplan"] = sum(
            str(item.get("persnr")) == nummer for item in daten.load_schichten())
        werte["plan_wuensche"] = sum(
            str(item.get("persnr")) == nummer for item in daten.load_plan_wuensche())
        return werte

    def speichern(self, datenfelder, original_persnr=None, erwartet=None,
                  nummer_automatisch=False):
        self._rechte.erfordern('akt_personal_stamm')
        mitarbeiter = deepcopy(datenfelder)
        if not isinstance(mitarbeiter, dict):
            raise TypeError("Mitarbeiterdaten müssen ein Objekt sein")
        name = str(mitarbeiter.get("name") or "").strip()
        if not name:
            name = " ".join(str(mitarbeiter.get(k) or "").strip()
                            for k in ("vorname", "nachname")).strip()
        if not name:
            raise ValueError("Ein Mitarbeitername muss angegeben werden")
        mitarbeiter["name"] = name
        with storage.transaction():
            if original_persnr is None:
                # In Dialogen vorbelegte Nummern sind nur Vorschläge und
                # könnten zwischen Dialogöffnung und Speichern veraltet sein.
                if nummer_automatisch:
                    naechste = getattr(self.repository, 'naechste_nummer', None)
                    mitarbeiter["persnr"] = (naechste() if callable(naechste)
                                              else self._naechste_nummer(self.repository.alle()))
                nummer = str(mitarbeiter.get("persnr") or "").strip()
                if not nummer:
                    raise ValueError("Personalnummer fehlt")
                mitarbeiter["persnr"] = nummer
                if not any(mitarbeiter.get(k) for k in ("id", "uid", "uuid")):
                    mitarbeiter["id"] = uuid4().hex
                self.repository.anlegen(mitarbeiter)
                meldung = f"Mitarbeiter {name} angelegt"
            else:
                vorher, fingerprint = self.repository.hole(original_persnr)
                if vorher is None:
                    raise DatensatzKonflikt("Der Mitarbeiter existiert nicht mehr")
                if erwartet is not None and erwartet != fingerprint:
                    raise DatensatzKonflikt("Mitarbeiter wurde zwischenzeitlich geändert. Bitte neu laden")
                mitarbeiter = {**vorher, **mitarbeiter}
                mitarbeiter["persnr"] = str(mitarbeiter.get("persnr") or "").strip()
                if not mitarbeiter["persnr"]:
                    raise ValueError("Personalnummer darf nicht leer sein")
                # Die Personalnummer referenziert Zeit-, Lohn- und Dienstplan-
                # daten. Der bisherige Dialog ist deshalb bewusst read-only.
                # Eine spätere Nummernänderung braucht eine eigene atomare
                # Migration sämtlicher Referenzen.
                if mitarbeiter["persnr"] != str(original_persnr):
                    raise ValueError("Personalnummer kann nicht geändert werden")
                # Historische IDs, individuelle Stammdatenfelder und der
                # ursprüngliche Speicherplatz bleiben erhalten.
                self.repository.aendern(original_persnr, mitarbeiter, fingerprint)
                meldung = f"Mitarbeiter {name} gespeichert"
            daten.audit("mitarbeiter", meldung, {"persnr": mitarbeiter["persnr"]})
        return mitarbeiter

    def aktiv_setzen(self, persnr, aktiv, erwartet=None):
        self._rechte.erfordern('akt_personal_stamm')
        with storage.transaction():
            mitarbeiter, fingerprint = self.repository.hole(persnr)
            if mitarbeiter is None:
                raise DatensatzKonflikt("Der Mitarbeiter existiert nicht mehr")
            if erwartet is not None and erwartet != fingerprint:
                raise DatensatzKonflikt("Mitarbeiter wurde zwischenzeitlich geändert")
            mitarbeiter["aktiv"] = bool(aktiv)
            self.repository.aendern(persnr, mitarbeiter, fingerprint)
            daten.audit("mitarbeiter", f"{mitarbeiter.get('name', persnr)}: "
                        f"{'aktiviert' if aktiv else 'deaktiviert'}", {"persnr": persnr})
        return mitarbeiter

    def abhaengigkeiten(self, persnr):
        """Unverbindliche UI-Vorschau; beim Löschen erneut atomar geprüft."""
        return self._abhaengigkeiten(persnr)

    def loeschen(self, persnr, erwartet=None):
        self._rechte.erfordern('akt_personal_stamm')
        with storage.transaction():
            mitarbeiter, fingerprint = self.repository.hole(persnr)
            if mitarbeiter is None:
                raise DatensatzKonflikt("Der Mitarbeiter existiert nicht mehr")
            if erwartet is not None and erwartet != fingerprint:
                raise DatensatzKonflikt("Mitarbeiter wurde zwischenzeitlich geändert")
            abhaengigkeiten = self._abhaengigkeiten(persnr)
            if any(abhaengigkeiten.values()):
                raise MitarbeiterHatAbhaengigkeiten(abhaengigkeiten)
            self.repository.loeschen(persnr, fingerprint)
            daten.audit("mitarbeiter", f"Mitarbeiter {mitarbeiter['name']} gelöscht",
                        {"persnr": persnr})
        return mitarbeiter
