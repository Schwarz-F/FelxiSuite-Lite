"""Qt-unabhängiger Hierarchieplan für die Dokumentenübersicht.

Der Plan ist die Qt-unabhängige Fachschicht für QAbstractItemModel und
QTreeView. Die Bedienlogik (Kontextmenüs, Spalten und Ribbon) bleibt
über stabile Beleg-IDs an die Modellansicht angebunden.

Wichtig: Die Reihenfolge und Zuordnung entsprechen dem bisherigen Qt-Aufbau.
Bei gleichen Belegnummern hat bislang der letzte sichtbare Datensatz Vorrang;
diese Legacy-Regel wird nicht stillschweigend geändert.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence


@dataclass(frozen=True)
class BaumEintrag:
    """Eine zu zeichnende Zeile; ``parent_objekt`` ist die Python-ID des Elternbelegs.

    Nicht alle Einträge haben einen eindeutigen gespeicherten Datenbankbeleg:
    Ein Wawi-Lieferschein hat beispielsweise nur eine externe Nummer.
    Deshalb darf seine Identität nicht durch die Beleg-ID vorgetäuscht werden.
    """

    daten: Mapping[str, Any]
    parent_objekt: int | None = None
    gruppe: str | None = None
    art: str = "beleg"  # "beleg" oder "wawi"


@dataclass(frozen=True)
class BaumPlan:
    eintraege: tuple[BaumEintrag, ...]
    korrektur_eltern: tuple[str, ...]
    hat_bestellungen: bool


def _gruppenname(record: Mapping[str, Any], gruppierung: str) -> str | None:
    if gruppierung == "Empfänger":
        return (record.get("empfaenger") or {}).get("name") or "(ohne Empfänger)"
    if gruppierung == "Typ":
        return record.get("typ", "")
    return None


def baum_planen(
    sichtbare: Sequence[Mapping[str, Any]],
    korrekturen: Sequence[tuple[Mapping[str, Any], Mapping[str, Any]]] = (),
    *,
    gruppierung: str = "Keine",
    ist_intern: Callable[[str], bool] = lambda _typ: False,
    wawi_lieferscheine: Sequence[Mapping[str, Any]] = (),
    suche_aktiv: bool = False,
) -> BaumPlan:
    """Belegbeziehungen in linearer Zeit vorplanen, ohne Qt-Objekte anzulegen.

    ``sichtbare`` kommt aus dem vorhandenen Fachfilter und enthält bereits
    ggf. durch Korrekturen eingeblendete Rechnungen. Die spezielle Behandlung
    von Mahnstufen (Kindzeilen im jeweiligen Beleg) bleibt beim Renderer.
    """
    bestellungen = [r for r in sichtbare if r.get("typ") == "Bestellung"]
    angebote = [r for r in sichtbare if r.get("typ") == "Angebot"]
    rest = [r for r in sichtbare if r.get("typ") != "Bestellung"]
    stornos = [r for r in rest if r.get("typ") == "Storno"]
    abbrueche = [r for r in rest if r.get("typ") == "Abbruch"]
    quittungen = [r for r in rest if r.get("typ") == "Quittung"
                  and r.get("quittung_fuer")]
    bonspiegel = [r for r in rest if r.get("typ") in ("Kassenbon", "Quittung")
                  and r.get("bon_fuer")]
    bonspiegel_objekte = {id(r) for r in bonspiegel}
    normale = [r for r in rest
               if id(r) not in bonspiegel_objekte
               and r.get("typ") not in ("Storno", "Abbruch", "Angebot")
               and not (r.get("typ") == "Quittung" and r.get("quittung_fuer"))]

    best_nach_nummer: dict[str, Mapping[str, Any]] = {}
    normal_nach_nummer: dict[str, Mapping[str, Any]] = {}
    for record in bestellungen:
        best_nach_nummer[record.get("rechnungsnummer", "")] = record
    for record in normale:
        normal_nach_nummer[record.get("rechnungsnummer", "")] = record
    normal_objekte = {id(record) for record in normale}

    eintraege: list[BaumEintrag] = []

    def aufnehmen(record, parent=None, *, gruppieren=True, art="beleg"):
        eintraege.append(BaumEintrag(
            daten=record,
            parent_objekt=id(parent) if parent is not None else None,
            gruppe=_gruppenname(record, gruppierung) if parent is None and gruppieren else None,
            art=art,
        ))

    for record in bestellungen:
        aufnehmen(record)
    for record in angebote:
        parent = best_nach_nummer.get(record.get("bestellung_fuer") or "") \
            if record.get("bestellung_fuer") else None
        aufnehmen(record, parent)
    for record in normale:
        referenz = record.get("rechnung_fuer") or ""
        parent = (normal_nach_nummer.get(referenz) if referenz else None) \
            or best_nach_nummer.get(record.get("bestellnr") or "")
        if parent is record or ist_intern(record.get("typ", "")):
            parent = None
        aufnehmen(record, parent)

    expandieren: list[str] = []
    for korrektur, rechnung in korrekturen:
        # Bei unvollständigen alten Daten wurde bisher ein KeyError ausgelöst;
        # statt falsch zuzuordnen wird der Sonderbeleg als Top-Level gezeigt.
        parent = rechnung if id(rechnung) in normal_objekte else None
        aufnehmen(korrektur, parent, gruppieren=False)
        if suche_aktiv and parent is not None:
            expandieren.append(rechnung.get("id"))

    for record in bonspiegel:
        parent = normal_nach_nummer.get(record.get("bon_fuer", ""))
        aufnehmen(record, parent, gruppieren=False)
    for record in stornos:
        parent = normal_nach_nummer.get(record.get("storno_fuer", "")) \
            or best_nach_nummer.get(record.get("bestellnr") or "")
        aufnehmen(record, parent)
    for record in quittungen:
        parent = normal_nach_nummer.get(record.get("quittung_fuer", ""))
        aufnehmen(record, parent, gruppieren=False)
    for record in abbrueche:
        parent = best_nach_nummer.get(record.get("bestellnr") or "")
        aufnehmen(record, parent, gruppieren=False)

    # Wawi liefert seine eigene Liste; sie wird in umgekehrter Reihenfolge
    # an existierende Aufträge gehängt. Fehlende Aufträge nicht erfinden.
    if bestellungen:
        for lieferschein in reversed(wawi_lieferscheine):
            nummer = (lieferschein.get("bestellnr") or "").strip()
            parent = best_nach_nummer.get(nummer) if nummer else None
            if parent is not None:
                aufnehmen(lieferschein, parent, gruppieren=False, art="wawi")

    return BaumPlan(tuple(eintraege), tuple(expandieren), bool(bestellungen))
