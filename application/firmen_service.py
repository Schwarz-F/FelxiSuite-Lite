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
            # UI und Bestandsauflösung vergleichen Profilnamen ohne
            # Groß-/Kleinschreibung. Keine neue uneindeutige Firma erzeugen.
            if name != original_name and any(
                str(p.get("profil_name") or "").strip().casefold() == name.casefold()
                and p.get("profil_name") != original_name for p in self.repository.alle()
            ):
                raise ValueError("Firmenprofilname ist bereits vorhanden.")
            profil = {**original, **profil}
            # Ein Editierdialog darf nicht versehentlich die stabile
            # Firmenidentität ändern (Mail/Akten/Belege sind daran gebunden).
            for key in ("id", "uuid", "uid"):
                if original.get(key):
                    profil[key] = original[key]
            if original.get("vorgangsablage_id"):
                profil["vorgangsablage_id"] = original["vorgangsablage_id"]
            elif original and not any(original.get(key) for key in ("id", "uuid", "uid")):
                # Bestehende Akten und Zuordnungen alter Firmenprofile
                # behalten beim Nachtragen der Firmen-ID ihre Ablage.
                profil["vorgangsablage_id"] = original["profil_name"]
            else:
                profil.pop("vorgangsablage_id", None)
            if original and not any(original.get(key) for key in ("id","uuid","uid")):
                # Bereits eingerichtete Mailkonten sind kryptografisch an ihre
                # bisherige Namensidentität gebunden. Niemals Schlüssel umhängen.
                profil["mail_scope_id"]=original.get("mail_scope_id") or original["profil_name"]
            elif original.get("mail_scope_id"):
                profil["mail_scope_id"]=original["mail_scope_id"]
            else:
                profil.pop("mail_scope_id",None)
            if not profil.get("id") and not profil.get("uuid") and not profil.get("uid"):
                profil["id"] = uuid4().hex
            if original_name is None:
                self.repository.anlegen(profil)
            else:
                self.repository.aendern(original_name, profil, version)
        return profil

    def loeschen(self, name, erwartet=None):
        return self.repository.loeschen(name, erwartet)
