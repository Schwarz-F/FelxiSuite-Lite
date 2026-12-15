"""Gemeinsame, typisierte Registrierung fachlich anpassbarer UI-Komponenten.

Zweck: Neue Feldtypen, Tabellenansichten, Ausgabeobjekte oder Aktionen
muessen zuerst als sichere Komponente mit stabiler ID registriert werden.
Daten aus Nutzereinstellungen werden hier *nicht* als Python-Code ausgefuehrt.
Diese erste Stufe stellt die bestehenden Formular-Feldtypen auf eine zentrale
Quelle um; weitere Konsumenten folgen in den naechsten Ausbaustufen.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
import hashlib

KATEGORIEN = ("feldtyp", "tabelle", "aktion", "ausgabe", "workflow_trigger")
_IDENT = re.compile(r"^[a-z][a-z0-9_.:-]{1,127}$")


@dataclass(frozen=True)
class Komponente:
    id: str
    kategorie: str
    label: str
    version: int = 1
    beschreibung: str = ""

    def __post_init__(self):
        if not isinstance(self.id, str) or not _IDENT.fullmatch(self.id):
            raise ValueError("Komponenten-ID muss stabil und eindeutig sein")
        if self.kategorie not in KATEGORIEN:
            raise ValueError("Nicht unterstützte Komponenten-Kategorie")
        if not isinstance(self.label, str) or not self.label.strip():
            raise ValueError("Komponenten-Beschriftung fehlt")
        if not isinstance(self.version, int) or isinstance(self.version, bool) or self.version < 1:
            raise ValueError("Ungültige Komponenten-Version")


class KomponentenRegistry:
    def __init__(self):
        self._komponenten: dict[str, Komponente] = {}

    def registrieren(self, item: Komponente):
        if not isinstance(item, Komponente):
            raise TypeError("Komponente erwartet")
        if item.id in self._komponenten:
            if self._komponenten[item.id] == item:
                return item  # Wiederholte Initialisierung derselben UI ist erlaubt.
            raise ValueError("Komponenten-ID bereits anders registriert: " + item.id)
        self._komponenten[item.id] = item
        return item

    def holen(self, ident: str) -> Komponente:
        return self._komponenten[ident]

    def alle(self, kategorie: str | None = None) -> tuple[Komponente, ...]:
        if kategorie is not None and kategorie not in KATEGORIEN:
            raise ValueError("Unbekannte Kategorie")
        return tuple(item for item in self._komponenten.values()
                     if kategorie is None or item.kategorie == kategorie)


KOMPONENTEN = KomponentenRegistry()
# Bestehende Bezeichnungen unveraendert: bestehende Feld-Konfigurationen
# werden weiter erkannt, ohne Migration oder Neuanlage von Feldern.
_FELDTYPEN = (
    ("text", "Text"), ("mehrzeilig", "Mehrzeilig"),
    ("datum", "Datum"), ("uhrzeit", "Uhrzeit"),
    ("zahl", "Zahl"), ("betrag", "Betrag"),
    ("auswahl", "Auswahl"), ("bool", "Ja/Nein"),
    ("summe", "Summe"), ("datensatz", "Datensatz-Auswahl"),
    ("bild", "Bild"),
)
for _ident, _label in _FELDTYPEN:
    KOMPONENTEN.registrieren(Komponente("feld." + _ident, "feldtyp", _label))


def formular_feldtypen() -> tuple[str, ...]:
    return tuple(item.label for item in KOMPONENTEN.alle("feldtyp"))


def tabelle_registrieren(key: str):
    """Bekannte Tabellen-ID aufnehmen; unbekannte Nutzer-Konfigurationen
    werden dadurch NICHT automatisch als Datenquelle oder Aktion aktiviert."""
    if (not isinstance(key, str) or not 1 <= len(key) <= 256 or
            not key.isprintable()):
        raise ValueError("Ungültiger Tabellenschlüssel")
    # Freie Layout-IDs koennen Unicode/Leerzeichen enthalten. Diese werden
    # als menschenlesbares Label erhalten und fuer die Registry in eine
    # stabile technische ID ohne Kollision mit Systemtabellen uebersetzt.
    ident = ("tabelle." + key) if _IDENT.fullmatch("tabelle." + key) else (
        "tabelle.id-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:32])
    return KOMPONENTEN.registrieren(Komponente(ident, "tabelle", key))
