"""Zentrale, Qt-unabhaengige Registrierung der Endnutzer-Anpassungsbereiche.

Stabile IDs statt verteilter UI-Namen. Ein registrierter Bereich kann in der
Anpassungszentrale angezeigt und an seinen vorhandenen Editor geroutet werden.
Weitere Module registrieren ihre Bereichsdeskriptoren hier (ohne Python-Code
aus Benutzereingaben auszufuehren). Der Status macht Teilumsetzungen sichtbar.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

_ID = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+$")
STATUS = {"verfuegbar", "teilweise", "geplant"}


@dataclass(frozen=True)
class Anpassungsbereich:
    id: str
    titel: str
    beschreibung: str
    hauptseite: str
    unterseite: str = ""
    status: str = "teilweise"
    version: int = 1
    eigenschaften: tuple[str, ...] = ()

    def __post_init__(self):
        if not isinstance(self.id, str) or not _ID.fullmatch(self.id):
            raise ValueError("Anpassungsbereich braucht eine stabile, gueltige ID")
        if not isinstance(self.titel, str) or not self.titel.strip():
            raise ValueError("Titel eines Anpassungsbereiches fehlt")
        if self.status not in STATUS:
            raise ValueError("Unbekannter Ausbaustand")
        if not isinstance(self.version, int) or self.version < 1:
            raise ValueError("Ungueltige Registrierungs-Version")
        if not isinstance(self.hauptseite, str) or not self.hauptseite.strip():
            raise ValueError("Hauptseite eines Anpassungsbereiches fehlt")


class AnpassbarkeitRegistry:
    def __init__(self):
        self._eintraege: dict[str, Anpassungsbereich] = {}

    def registrieren(self, bereich: Anpassungsbereich):
        if not isinstance(bereich, Anpassungsbereich):
            raise TypeError("Anpassungsbereich erwartet")
        if bereich.id in self._eintraege:
            raise ValueError("Anpassungsbereich bereits registriert: " + bereich.id)
        self._eintraege[bereich.id] = bereich
        return bereich

    def holen(self, bereich_id: str) -> Anpassungsbereich:
        return self._eintraege[bereich_id]

    def alle(self) -> tuple[Anpassungsbereich, ...]:
        return tuple(self._eintraege.values())

    def suche(self, begriff: str) -> tuple[Anpassungsbereich, ...]:
        needle = (begriff or "").strip().casefold()
        return tuple(e for e in self.alle() if not needle or needle in
                     (e.id + " " + e.titel + " " + e.beschreibung + " "
                      + " ".join(e.eigenschaften)).casefold())


REGISTRY = AnpassbarkeitRegistry()

# "verfuegbar" bedeutet: der beschriebene Teil ist derzeit bedienbar,
# NICHT dass die betreffende gesamte Fachdomäne vollstaendig anpassbar ist.
for _bereich in (
    Anpassungsbereich("daten.felder", "Datenfelder und Register",
        "Eigene Felder, Register, Filter und Abhaengigkeiten von Stammdaten bearbeiten.",
        "Einstellungen", "Daten", "verfuegbar",
        eigenschaften=("Felder", "Registerkarten", "Sichtbarkeit", "Filter")),
    Anpassungsbereich("dokumente.formulare", "Dokument- und Auftragsformulare",
        "Dokumenttypen, Eingabefelder, Register und Reise-Zusatzleistungen verwalten.",
        "Dokumente & Vorlagen", "Dokumenttypen", "verfuegbar",
        eigenschaften=("Felder", "Leistungen", "Dokumenttypen", "Vorlagen")),
    Anpassungsbereich("oberflaeche.tabellenansichten", "Tabellenansichten",
        "Benannte Spaltenansichten je Tabelle sichern, umschalten und verwalten.",
        "Einstellungen", "Ansichten", "verfuegbar",
        eigenschaften=("Spalten", "Reihenfolge", "Profile")),
    Anpassungsbereich("oberflaeche.ribbon", "Ribbon und Schnellaktionen",
        "Schaltflaechen, Befehle, Reihenfolge und Darstellung anpassen.",
        "Einstellungen", "Ribbon", "teilweise",
        eigenschaften=("Befehle", "Schaltflaechen", "Reihenfolge")),
    Anpassungsbereich("oberflaeche.design", "Farben und Darstellung",
        "Oberflaechenfarben, Themes und Darstellung der Anwendung verwalten.",
        "Einstellungen", "Darstellung", "verfuegbar",
        eigenschaften=("Themes", "Farben", "Layout")),
    Anpassungsbereich("oberflaeche.navigation", "Navigation und Seiten",
        "Anpassung der Navigation und eigener Daten-/Dashboard-Seiten ausbauen.",
        "Einstellungen", "Ribbon", "teilweise",
        eigenschaften=("Navigation", "Seiten", "Dashboard")),
    Anpassungsbereich("ablauf.workflows", "Workflows und Wenn-Dann-Regeln",
        "Vorhandene Dokumenttyp-Regeln; bereichsuebergreifende Automationen folgen.",
        "Dokumente & Vorlagen", "Dokumenttypen", "teilweise",
        eigenschaften=("Status", "Regeln", "Bedingungen")),
    Anpassungsbereich("transfer.anpassungen", "Anpassungen importieren/exportieren",
        "Konfigurationen und eigene Vorlagen als Paket sichern und uebertragen.",
        "Einstellungen", "Import / Export", "verfuegbar",
        eigenschaften=("Export", "Import", "Sicherung")),
):
    REGISTRY.registrieren(_bereich)


def alle():
    return REGISTRY.alle()
