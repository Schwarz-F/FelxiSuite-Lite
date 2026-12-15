# -*- coding: utf-8 -*-
"""UI-Layout-Dokument: die Oberfläche der Software ohne Codeänderung.

Die Datei ``ui_layout.json`` (im Datenverzeichnis) beschreibt, wie die
Software AUSSEHEN soll - nicht, wie sie funktioniert. Sie ist die
Austauschschicht zwischen dem PySide6 UI Designer und dem Programm:

* ``band``      ... Bandhöhe des Ribbons als FREIER Pixel-Wert
* ``seiten``    ... Hauptseiten: Reihenfolge, Sichtbarkeit, Titel, Icon,
                    Gruppe, Rechte, Ribbon-Zuordnung - und NEUE Seiten
                    vom Typ ``tabelle`` (Quelle + Spalten + Filter +
                    eigene Spalten/Formeln) bzw. ``dashboard``.
* ``kacheln``   ... Anordnung und eigene Typen von Dashboard-Kacheln
* ``widgets``   ... Overrides einzelner Widgets (Text, Sichtbarkeit,
                    Mindestgröße, Stylesheet) über eine stabile ID
* ``anordnung`` ... Einfügen/Entfernen/Verschieben von Widgets in einem
                    Layout (der visuelle Teil des Designers)

WICHTIG: Die Datei wird beim START gelesen und angewendet (BelegApp liest
sie beim Bauen der Oberfläche), nie während des laufenden Betriebs. Eine
Änderung wirkt also erst nach einem Neustart - genau wie gefordert.

Dieses Modul ist REIN DATENSEITIG (kein Qt-Import), damit der Start nicht
mehr kostet als das Lesen einer kleinen JSON-Datei; der Qt-Teil (Baum
spiegeln, Overrides anwenden) liegt in ``ui/layout_spiegel.py``.
"""
from __future__ import annotations

import copy
import json
import os

import core.storage as storage

# Datei- und Versionskonstanten ------------------------------------------------
DATEI = "ui_layout.json"
UI_LAYOUT_STAND = 1

# Grenzwerte (Plausibilität, damit ein kaputtes Dokument nicht jede
# Bandhöhe auf 0 setzt oder tausende Seiten anlegt)
HOEHE_MIN, HOEHE_MAX = 40, 400
MAX_HOEHE_MIN, MAX_HOEHE_MAX = 60, 600
SEITEN_LIMIT = 200
WIDGET_LIMIT = 4000

# Datenquellen für neue Tabellen-Seiten. Die Leser dafür liefern die
# Module selbst (Phase: Tabellen-Seite); ist eine Quelle hier nicht
# gelistet, gilt das Dokument als fehlerhaft und wird NICHT angewendet.
QUELLEN = (
    "artikel", "kunden", "belege", "lieferanten", "bestellungen",
    "lagerorte", "journal", "kasse", "firmen",
)
SEITEN_TYPEN = ("fest", "tabelle", "dashboard")
SPALTEN_TYPEN = ("text", "zahl", "datum", "waehrung", "bool")
FILTER_TYPEN = ("text", "zahl", "datum", "liste")
KACHEL_TYPEN = ("kpi", "liste", "tabelle", "diagramm", "text")
# Aggregation für Kennzahl-Kacheln (Feld -> ein Wert) bzw. die
# Anzeigeform des Ergebnisses.
AGGREGATIONEN = ("anzahl", "summe", "durchschnitt", "minimum", "maximum")
ANZEIGEN = ("zahl", "waehrung", "text")
KACHEL_LIMIT = 100
AKTIONEN_ANORDNUNG = ("einfuegen", "entfernen", "verschieben")
RICHTUNGEN = ("asc", "desc")
# Eigenschaften, die ein Widget-Override setzen darf. Die Liste steht
# HIER (Daten, kein Qt), damit Software UND Designer dieselben Namen
# kennen - ein Tippfehler wird beim Prüfen sichtbar, statt dass der
# Eintrag still nichts bewirkt.
EIGENSCHAFTEN = ("text", "titel", "tooltip", "sichtbar", "aktiv",
                 "min_breite", "min_hoehe", "max_breite", "max_hoehe",
                 "stylesheet")
# Frei positionierte Widgets: NICHT in Pixeln gespeichert, sondern als
# Anteil der Breite/Höhe ihres Elternteils. Beim Vergrößern des Fensters
# rechnet die Software die Maße neu - ein weggezogenes Objekt bleibt also
# genauso dynamisch wie ein layout-gesteuertes.
FREI_LIMIT = 400
FREI_FELDER = ("x", "y", "breite", "hoehe")
# relative Werte; über 1.0 darf ein Widget ruhig hinausragen
FREI_GRENZE = 4.0

LEER = {
    "stand": UI_LAYOUT_STAND,
    "band": {},
    "seiten": [],
    "kacheln": [],
    "widgets": [],
    "anordnung": [],
    "frei": [],
}


# ---------------------------------------------------------------------- Pfad
# Vorschau-/Demo-Modus: Ein ZWEITER Prozess (vom Designer gestartet, mit
# ``--layout <datei>``) liest ein anderes Layout, während das laufende
# Programm seine eigene Datei behält. In diesem Modus wird NIE geschrieben:
# der Vorschau-Prozess darf die Kandidaten-Datei des Designers nicht
# anfassen (Schreibversuch -> LayoutNurLesen, damit niemand glaubt,
# gespeichert worden zu sein).
_PFAD_ERSATZ = None


class LayoutNurLesen(RuntimeError):
    """Schreibversuch, während ein Ersatzpfad (Vorschau) aktiv ist."""


def setze_pfad_ersatz(pfad_wert):
    """Anderes Layout für DIESEN Prozess aktivieren (Vorschau/Demo).

    ``None`` hebt den Ersatz auf. Liefert den aktiven Pfad."""
    global _PFAD_ERSATZ
    if pfad_wert:
        _PFAD_ERSATZ = os.path.abspath(os.path.expanduser(str(pfad_wert)))
    else:
        _PFAD_ERSATZ = None
    return _PFAD_ERSATZ


def pfad_ersatz():
    """Aktiver Ersatzpfad oder None (Normalbetrieb)."""
    return _PFAD_ERSATZ


def pfad():
    """Voller Pfad der Layout-Datei (folgt dem aktiven Datenverzeichnis,
    sofern kein Ersatzpfad für die Vorschau gesetzt ist)."""
    return _PFAD_ERSATZ or storage.UI_LAYOUT_PATH


def _leer() -> dict:
    return copy.deepcopy(LEER)


# ------------------------------------------------------------------ Migration
def migriere(roh):
    """Roh-Dictionary auf den aktuellen Stand heben.

    True als zweiter Rückgabewert = die Datei sollte gespeichert werden.
    Migrationen laufen auf DER ROHDATEI (kein Voll-Dump der Defaults),
    genauso wie in ``settings._migriere_ribbon_baender``."""
    if not isinstance(roh, dict):
        return _leer(), False
    noetig = False
    stand = roh.get("stand", 0)
    try:
        stand = int(stand)
    except (TypeError, ValueError):
        stand = 0
    if stand < 1:
        # Erste bekannte Fassung: leeres Gerüst ergänzen, sonst fehlen
        # die Schlüssel und das Dokument wäre beim Lesen ungültig.
        for k, v in LEER.items():
            roh.setdefault(k, copy.deepcopy(v))
        roh["stand"] = UI_LAYOUT_STAND
        noetig = True
    if stand < UI_LAYOUT_STAND:
        roh["stand"] = UI_LAYOUT_STAND
        noetig = True
    return roh, noetig


# ------------------------------------------------------------------ Validierung
def _ganzzahl(wert, name, probleme, minimum=None, maximum=None):
    if not isinstance(wert, int) or isinstance(wert, bool):
        probleme.append(f"{name}: Ganzzahl erwartet, bekam {wert!r}")
        return None
    if minimum is not None and wert < minimum:
        probleme.append(f"{name}: {wert} unter der Untergrenze {minimum}")
        return None
    if maximum is not None and wert > maximum:
        probleme.append(f"{name}: {wert} über der Obergrenze {maximum}")
        return None
    return wert


def _text(wert, name, probleme, leer_erlaubt=False):
    if not isinstance(wert, str):
        probleme.append(f"{name}: Text erwartet, bekam {wert!r}")
        return None
    if not leer_erlaubt and not wert.strip():
        probleme.append(f"{name}: darf nicht leer sein")
        return None
    return wert


def _liste(wert, name, probleme):
    if wert is None:
        return []
    if not isinstance(wert, list):
        probleme.append(f"{name}: Liste erwartet, bekam {type(wert).__name__}")
        return None
    return wert


def _pruefe_band(band, probleme):
    if not isinstance(band, dict):
        probleme.append(f"band: Objekt erwartet, bekam {type(band).__name__}")
        return
    for key, minimum, maximum in (("hoehe", HOEHE_MIN, HOEHE_MAX),
                                  ("max_hoehe", MAX_HOEHE_MIN,
                                   MAX_HOEHE_MAX)):
        if key in band:
            _ganzzahl(band[key], f"band.{key}", probleme,
                      minimum, maximum)
    unbekannt = set(band) - {"hoehe", "max_hoehe"}
    if unbekannt:
        probleme.append("band: unbekannte Felder " +
                        ", ".join(sorted(unbekannt)))


def _pruefe_spalte(sp, i, j, probleme):
    wo = f"seiten[{i}].spalten[{j}]"
    if not isinstance(sp, dict):
        probleme.append(f"{wo}: Objekt erwartet")
        return
    _text(sp.get("key"), f"{wo}.key", probleme)
    if "typ" in sp and sp["typ"] not in SPALTEN_TYPEN:
        probleme.append(f"{wo}.typ: {sp['typ']!r} unbekannt "
                        f"(erlaubt: {', '.join(SPALTEN_TYPEN)})")
    if "breite" in sp:
        _ganzzahl(sp["breite"], f"{wo}.breite", probleme, 40, 2000)


def _pruefe_filter(f, i, j, probleme):
    wo = f"seiten[{i}].filter[{j}]"
    if not isinstance(f, dict):
        probleme.append(f"{wo}: Objekt erwartet")
        return
    _text(f.get("key"), f"{wo}.key", probleme)
    if "typ" in f and f["typ"] not in FILTER_TYPEN:
        probleme.append(f"{wo}.typ: {f['typ']!r} unbekannt "
                        f"(erlaubt: {', '.join(FILTER_TYPEN)})")


def _pruefe_formel(f, i, j, probleme):
    wo = f"seiten[{i}].formeln[{j}]"
    if not isinstance(f, dict):
        probleme.append(f"{wo}: Objekt erwartet")
        return
    _text(f.get("key"), f"{wo}.key", probleme)
    _text(f.get("ausdruck"), f"{wo}.ausdruck", probleme)


def _pruefe_tabelle_inhalt(s, wo, i, probleme):
    """Spalten/Filter/Formeln/Sortierung einer Tabelle prüfen.

    Gilt für eigene SEITEN (``seiten[].typ = 'tabelle'``) und für
    TABELLEN-KACHELN (``kacheln[].typ = 'tabelle'``) - beide lesen
    dieselben Datenquellen mit denselben Spaltenregeln, deshalb auch
    dieselbe Fehlermeldung hier."""
    spalten = _liste(s.get("spalten", []), f"{wo}.spalten", probleme)
    if spalten is not None:
        if not spalten:
            probleme.append(f"{wo}.spalten: mindestens eine Spalte "
                            f"nötig, sonst bleibt die Seite leer")
        for j, sp in enumerate(spalten):
            _pruefe_spalte(sp, i, j, probleme)
    for j, f_ in enumerate(_liste(s.get("filter", []), f"{wo}.filter",
                                  probleme) or []):
        _pruefe_filter(f_, i, j, probleme)
    for j, fo in enumerate(_liste(s.get("formeln", []),
                                  f"{wo}.formeln", probleme) or []):
        _pruefe_formel(fo, i, j, probleme)
    for j, so in enumerate(_liste(s.get("sortierung", []),
                                  f"{wo}.sortierung", probleme) or []):
        if not isinstance(so, dict):
            probleme.append(f"{wo}.sortierung[{j}]: Objekt erwartet")
            continue
        _text(so.get("key"), f"{wo}.sortierung[{j}].key", probleme)
        if "richtung" in so and so["richtung"] not in RICHTUNGEN:
            probleme.append(f"{wo}.sortierung[{j}].richtung: "
                            f"{so['richtung']!r} unbekannt")


def _pruefe_seite(s, i, probleme, gesehene_ids):
    wo = f"seiten[{i}]"
    if not isinstance(s, dict):
        probleme.append(f"{wo}: Objekt erwartet")
        return
    sid = _text(s.get("id"), f"{wo}.id", probleme)
    if sid:
        if sid in gesehene_ids:
            probleme.append(f"{wo}.id: doppelt ({sid!r})")
        gesehene_ids.add(sid)
    typ = s.get("typ", "fest")
    if typ not in SEITEN_TYPEN:
        probleme.append(f"{wo}.typ: {typ!r} unbekannt "
                        f"(erlaubt: {', '.join(SEITEN_TYPEN)})")
        return
    if "titel" in s:
        _text(s["titel"], f"{wo}.titel", probleme)
    if "sichtbar" in s and not isinstance(s["sichtbar"], bool):
        probleme.append(f"{wo}.sichtbar: Ja/Nein erwartet")
    if "reihenfolge" in s:
        _ganzzahl(s["reihenfolge"], f"{wo}.reihenfolge", probleme,
                  -9999, 9999)
    if typ in ("tabelle", "dashboard"):
        quelle = _text(s.get("quelle"), f"{wo}.quelle", probleme)
        if quelle and quelle not in QUELLEN:
            probleme.append(f"{wo}.quelle: {quelle!r} unbekannt "
                            f"(erlaubt: {', '.join(QUELLEN)})")
    if typ == "tabelle":
        _pruefe_tabelle_inhalt(s, wo, i, probleme)


def _pruefe_kachel(k, i, probleme, gesehene_ids):
    wo = f"kacheln[{i}]"
    if not isinstance(k, dict):
        probleme.append(f"{wo}: Objekt erwartet")
        return
    key = _text(k.get("key"), f"{wo}.key", probleme)
    if key:
        if key in gesehene_ids:
            probleme.append(f"{wo}.key: doppelt ({key!r})")
        gesehene_ids.add(key)
    if "dashboard" in k:
        _text(k["dashboard"], f"{wo}.dashboard", probleme)
    if "titel" in k:
        _text(k["titel"], f"{wo}.titel", probleme)
    typ = k.get("typ", "kpi")
    if typ not in KACHEL_TYPEN:
        probleme.append(f"{wo}.typ: {typ!r} unbekannt "
                        f"(erlaubt: {', '.join(KACHEL_TYPEN)})")
        return
    for key_ in ("spalte", "zeile", "span_x", "span_y"):
        if key_ in k:
            _ganzzahl(k[key_], f"{wo}.{key_}", probleme, 0, 24)

    # ---- Freitext-Kachel braucht keine Datenquelle ----
    if typ == "text":
        _text(k.get("inhalt"), f"{wo}.inhalt", probleme)
        return

    # ---- Daten-Kacheln: Quelle + Felder ----
    quelle = _text(k.get("quelle"), f"{wo}.quelle", probleme)
    if quelle and quelle not in QUELLEN:
        probleme.append(f"{wo}.quelle: {quelle!r} unbekannt "
                        f"(erlaubt: {', '.join(QUELLEN)})")
    if "anzeige" in k and k["anzeige"] not in ANZEIGEN:
        probleme.append(f"{wo}.anzeige: {k['anzeige']!r} unbekannt "
                        f"(erlaubt: {', '.join(ANZEIGEN)})")

    if typ == "kpi":
        agg = k.get("aggregation", "anzahl")
        if agg not in AGGREGATIONEN:
            probleme.append(f"{wo}.aggregation: {agg!r} unbekannt "
                            f"(erlaubt: {', '.join(AGGREGATIONEN)})")
        if agg == "anzahl":
            if "feld" in k:
                _text(k["feld"], f"{wo}.feld", probleme, leer_erlaubt=True)
        else:
            _text(k.get("feld"), f"{wo}.feld", probleme)
        return

    if typ == "liste":
        _text(k.get("feld"), f"{wo}.feld", probleme)
    elif typ == "diagramm":
        _text(k.get("gruppe"), f"{wo}.gruppe", probleme)
        if "feld" in k:
            _text(k["feld"], f"{wo}.feld", probleme, leer_erlaubt=True)
    for key_ in ("limit",):
        if key_ in k:
            _ganzzahl(k[key_], f"{wo}.{key_}", probleme, 1, 200)

    if typ == "tabelle":
        _pruefe_tabelle_inhalt(k, wo, i, probleme)


def _pruefe_widget(w, i, probleme, gesehene_ids):
    wo = f"widgets[{i}]"
    if not isinstance(w, dict):
        probleme.append(f"{wo}: Objekt erwartet")
        return
    wid = _text(w.get("id"), f"{wo}.id", probleme)
    if wid:
        if wid in gesehene_ids:
            probleme.append(f"{wo}.id: doppelt ({wid!r})")
        gesehene_ids.add(wid)
    eig = w.get("eigenschaften")
    if not isinstance(eig, dict):
        probleme.append(f"{wo}.eigenschaften: Objekt erwartet, bekam "
                        f"{type(eig).__name__}")
        return
    for name, wert in eig.items():
        if not isinstance(name, str) or not name.strip():
            probleme.append(f"{wo}.eigenschaften: leerer Property-Name")
            continue
        if name.strip() not in EIGENSCHAFTEN:
            probleme.append(f"{wo}.eigenschaften.{name}: dieser Software "
                            f"nicht bekannt (erlaubt: "
                            f"{', '.join(EIGENSCHAFTEN)})")
        if isinstance(wert, (dict, list)):
            probleme.append(f"{wo}.eigenschaften.{name}: nur Text, Zahl, "
                            f"Ja/Nein erlaubt")


def _pruefe_anordnung(a, i, probleme):
    wo = f"anordnung[{i}]"
    if not isinstance(a, dict):
        probleme.append(f"{wo}: Objekt erwartet")
        return
    # eltern = bei 'einfuegen'/'verschieben' der Ziel-Container,
    # bei 'entfernen' das zu entfernende Widget (jeweils stabile ID).
    _text(a.get("eltern"), f"{wo}.eltern", probleme)
    aktion = a.get("aktion")
    if aktion not in AKTIONEN_ANORDNUNG:
        probleme.append(f"{wo}.aktion: {aktion!r} unbekannt "
                        f"(erlaubt: {', '.join(AKTIONEN_ANORDNUNG)})")
    if aktion == "einfuegen":
        if not isinstance(a.get("widget"), dict):
            probleme.append(f"{wo}.widget: bei 'einfuegen' nötig "
                            f"(Klasse + Eigenschaften)")
        else:
            _text(a["widget"].get("klasse"),
                  f"{wo}.widget.klasse", probleme)
    if aktion == "verschieben":
        # WOHIN verschoben wird steht in 'eltern', WAS verschoben wird
        # steht in 'ziel' - ohne beides stünde das Widget im Nichts.
        _text(a.get("ziel"), f"{wo}.ziel", probleme)
    if "position" in a:
        _ganzzahl(a["position"], f"{wo}.position", probleme, 0, 999)


def pruefe(roh):
    """Validiert ein ROH-Dokument und liefert die Fehler als Textliste.

    Es wird NIE still verworfen: Was fehlerhaft ist, landet in der Liste,
    damit die Oberfläche es anzeigen kann. Ein leeres Dokument ist gültig
    (noch nichts konfiguriert)."""
    probleme = []
    if roh is None:
        return probleme
    if not isinstance(roh, dict):
        return [f"Layout: Objekt erwartet, bekam {type(roh).__name__}"]
    unbekannt = set(roh) - set(LEER)
    if unbekannt:
        probleme.append("Layout: unbekannte Abschnitte " +
                        ", ".join(sorted(unbekannt)))
    if "band" in roh:
        _pruefe_band(roh["band"], probleme)
    for key, pruefer in (("seiten", None), ("kacheln", None),
                         ("widgets", None),
                         ("anordnung", _pruefe_anordnung)):
        wert = _liste(roh.get(key, []), key, probleme)
        if wert is None:
            continue
        if key == "seiten" and len(wert) > SEITEN_LIMIT:
            probleme.append(f"seiten: {len(wert)} Einträge - das "
                            f"Oberlimit ist {SEITEN_LIMIT}")
            wert = wert[:SEITEN_LIMIT]
        if key == "kacheln" and len(wert) > KACHEL_LIMIT:
            probleme.append(f"kacheln: {len(wert)} Einträge - das "
                            f"Oberlimit ist {KACHEL_LIMIT}")
            wert = wert[:KACHEL_LIMIT]
        if key == "widgets" and len(wert) > WIDGET_LIMIT:
            probleme.append(f"widgets: {len(wert)} Einträge - das "
                            f"Oberlimit ist {WIDGET_LIMIT}")
            wert = wert[:WIDGET_LIMIT]
        ids = set()
        for i, eintrag in enumerate(wert):
            if key == "seiten":
                _pruefe_seite(eintrag, i, probleme, ids)
            elif key == "kacheln":
                _pruefe_kachel(eintrag, i, probleme, ids)
            elif key == "widgets":
                _pruefe_widget(eintrag, i, probleme, ids)
            else:
                pruefer(eintrag, i, probleme)
    return probleme


# --------------------------------------------------- pfad-expizite Zugriffe
# Der Designer arbeitet mit EIGENEN Dateien (Entwurf, Kandidat, Kopie) und
# darf dazu die Pfadwahl des laufenden Programms nicht umbiegen. Diese
# Funktionen nehmen deshalb IMMER einen Pfad; ``lesen()``/``speichern()``
# sind nur ihre dünnen Hüllen um ``pfad()`` herum.
def _normal(p):
    return os.path.abspath(os.path.expanduser(str(p)))


def roh_datei(p):
    """ROH-Inhalt einer bestimmten Datei - OHNE Migration und Prüfung.

    Rückgabe ``(roh, fehler)``: ``fehler`` ist None, wenn die Datei als
    Objekt gelesen werden konnte. Der Designer braucht das Roh-Dokument,
    um auch fehlerhafte Entwürfe zu ÖFFNEN und die Fehler zu reparieren -
    ein Layout, das ``lesen()`` ablehnt, wäre dort sonst unsichtbar."""
    p = _normal(p)
    if not storage.document_exists(p):
        return None, f"{os.path.basename(p)} nicht gefunden"
    try:
        roh = storage.load_document(p)
    except Exception as exc:
        return None, f"{os.path.basename(p)} nicht lesbar: {exc}"
    if not isinstance(roh, dict):
        return None, (f"{os.path.basename(p)}: Objekt erwartet, "
                      f"bekam {type(roh).__name__}")
    return roh, None


def lesen_datei(p):
    """Bestimmte Datei lesen -> ``(layout, probleme)``. Nie eine Ausnahme.

    Fehlende Datei = leeres Layout OHNE Meldung (beim Programm ist das der
    Normalzustand "noch nichts konfiguriert"); fehlerhafte Datei = leeres
    Layout MIT der Fehlerliste, damit niemand eine halb umgebaute
    Oberfläche sieht und nicht weiß, woran es liegt."""
    p = _normal(p)
    if not storage.document_exists(p):
        return _leer(), []
    roh, fehler = roh_datei(p)
    if fehler:
        return _leer(), [fehler]
    roh, _noetig = migriere(roh)
    probleme = pruefe(roh)
    if probleme:
        return _leer(), probleme
    out = _leer()
    out.update(roh)
    return out, []


def schreibe_datei(p, layout):
    """Bestimmte Datei schreiben. Wirft bei I/O-Fehlern (Aufrufer meldet).

    Es gibt bewusst KEINE Inhaltsprüfung: der Designer soll seinen Entwurf
    auch dann speichern dürfen, wenn er gerade Fehler enthält - sonst
    könnte er sie gar nicht reparieren. Geprüft wird beim ANWENDEN
    (``lesen()``), nicht beim Sichern."""
    p = _normal(p)
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    roh = _leer()
    if isinstance(layout, dict):
        roh.update(layout)
    roh["stand"] = UI_LAYOUT_STAND
    storage.save_document(p, roh)
    return p


def loesche_datei(p):
    """Bestimmte Datei entfernen. Fehlende Datei ist kein Fehler."""
    return storage.remove_document(_normal(p))


# ---------------------------------------------------------------------- Lesen
def lesen():
    """Layout + Problemliste. Brich nie aus - ein fehlerhaftes Dokument
    führt zu leerem Layout UND einer meldbaren Fehlerliste."""
    p = pfad()
    if not storage.document_exists(p) and _PFAD_ERSATZ:
        # Vorschau: fehlende Datei darf NICHT still als "nichts
        # konfiguriert" durchgehen - der Nutzer sähe sonst ein
        # "sauberes" Fenster und wüsste nicht, warum sein Entwurf
        # nicht greift.
        return _leer(), [f"Vorschau-Layout {p} nicht gefunden - "
                         f"es wurde nichts angewendet"]
    return lesen_datei(p)


def laden():
    """Nur das Layout (Probleme unterdrückt - für Stellen, die sie nicht
    zeigen können; zum Anzeigen immer ``lesen()`` benutzen)."""
    return lesen()[0]


# --------------------------------------------------------------------- Schreiben
def speichern(layout):
    """Layout schreiben. Wirft bei Fehlern (der Aufrufer meldet sie).

    Im Vorschau-Modus (Ersatzpfad) wird NICHT geschrieben und ein
    ``LayoutNurLesen`` geworfen - ein stiller "Erfolg" würde den Nutzer
    glauben lassen, sein Entwurf sei gesichert, obwohl die Datei des
    Designers unberührt blieb."""
    if _PFAD_ERSATZ:
        raise LayoutNurLesen(
            f"Vorschau-Modus: {os.path.basename(pfad())} ist nur lesbar "
            f"({pfad()}) - gespeichert wird nur aus dem Designer")
    return schreibe_datei(pfad(), layout)


def loeschen():
    """Layoutdatei entfernen (Zurücksetzen im Designer)."""
    if _PFAD_ERSATZ:
        raise LayoutNurLesen(
            f"Vorschau-Modus: {pfad()} ist nur lesbar - gelöscht wird "
            f"nur aus dem Designer")
    return loesche_datei(pfad())


# ------------------------------------------------------------------ Zugriffshilfen
def band_werte(layout):
    """(Mindesthöhe, Maximalhöhe) des Bands - jeweils None, wenn nicht
    gesetzt. Der WertNone bedeutet: die Festwerte aus ui/ribbon.py gelten."""
    band = (layout or {}).get("band") or {}
    hoehe = band.get("hoehe")
    maximum = band.get("max_hoehe")
    if not isinstance(hoehe, int) or isinstance(hoehe, bool):
        hoehe = None
    if not isinstance(maximum, int) or isinstance(maximum, bool):
        maximum = None
    return hoehe, maximum


def seiten(layout):
    """Seiten-Einträge in Layout-Reihenfolge.

    Sortiert wird NUR nach ``reihenfolge``; die Sortierung ist stabil,
    Seiten mit gleichem (oder fehlendem) Wert behalten damit die
    REIHENFOLGE DER DATEI. Genau diese Reihenfolge meint auch der
    Reihenfolge-Schalter des Designers - ein Umsortieren nach Titel
    würde die Absicht 'diese Seite soll VOR jener stehen' zufällig
    zerstören."""
    roh = (layout or {}).get("seiten") or []
    gueltig = [s for s in roh if isinstance(s, dict) and s.get("id")]
    return sorted(gueltig, key=lambda s: s.get("reihenfolge", 0))


def kacheln(layout):
    """Eigene Kacheln des Layouts in Raster-Reihenfolge (Zeile, Spalte).

    Reihenfolge ist wichtig: Die Kacheln werden in dieser Reihenfolge in
    das Dashboard-Raster eingefügt, doppelte Positionen würde das
    Layout vorher abgelehnt haben (doppelte ``key`` ebenfalls)."""
    roh = (layout or {}).get("kacheln") or []
    gueltig = [k for k in roh if isinstance(k, dict) and k.get("key")]
    return sorted(gueltig,
                  key=lambda k: (k.get("zeile", 0), k.get("spalte", 0)))


def widgets(layout):
    """Widget-Überschreibungen (stabile ID -> Eigenschaften) in Datei-Reihenfolge."""
    roh = (layout or {}).get("widgets") or []
    return [w for w in roh if isinstance(w, dict) and w.get("id")]


def anordnung(layout):
    """Struktur-Eingriffe (einfügen/entfernen/verschieben) in Datei-Reihenfolge."""
    roh = (layout or {}).get("anordnung") or []
    return [a for a in roh if isinstance(a, dict) and a.get("aktion")]


def seite_holen(layout, seiten_id):
    for s in (layout or {}).get("seiten") or []:
        if isinstance(s, dict) and s.get("id") == seiten_id:
            return s
    return None


# --------------------------------------------------------------- Stabile IDs
# Konvention (wichtig für die Richtigkeit der Overrides): eine ID ist der
# Pfad vom Wurzel-Widget zum Ziel, segmentweise. Ein Segment ist das
# objectName, wenn gesetzt, sonst ``Klassenname[Index]`` - Index zählt die
# Geschwister DERSSELBEN Klasse. So überlebt das Einfügen einer Spalte
# vor dem Widget die IDs der nachfolgenden. Beide Seiten (App-Export und
# Designer-Import) müssen dieselbe Rechnung benutzen.
SEPARATOR = "/"


def _sauber(wert):
    """Trenner aus einem Segment entfernen, damit es ein Segment bleibt."""
    return str(wert).replace(SEPARATOR, "_")


def segment(w_name, klass, index):
    """Ein Pfadsegment aus objectName, Klasse und Geschwister-Index."""
    if w_name:
        return _sauber(w_name).strip() or f"{klass}[{index}]"
    return f"{klass}[{index}]"


def id_aus_pfad(segmente):
    """ID aus einer Segmentliste bauen (Wurzel zuerst).

    Trenner innerhalb eines Segments werden ersetzt - sonst ließe sich
    die ID nicht mehr eindeutig zerlegen (``segment()`` macht dasselbe)."""
    return SEPARATOR.join(_sauber(s) for s in segmente if s)


def segmente_aus_id(widget_id):
    """ID wieder in ihre Segmentliste zerlegen."""
    if not widget_id:
        return []
    return [s for s in str(widget_id).split(SEPARATOR) if s]


# ---------------------------------------------------------------- Baum-Datei
# Der Designer kann das laufende Programm NICHT selbst bauen (dafür bräuchte
# er die Module der Software). Die Software schreibt deshalb beim Start
# einen Abzug ihres Widget-Baums - mit denselben stabilen IDs, die sie beim
# Anwenden der Overrides sucht. Beide Seiten lesen/schreiben HIER, damit die
# Form identisch bleibt.
BAUM_SUFFIX = ".baum.json"
BAUM_LIMIT = 20000
BAUM_LEER = {"stand": 1, "quelle": "", "abgeschnitten": False, "knoten": []}
BAUM_FELDER = ("id", "eltern", "klasse", "name", "text", "verborgen", "tiefe")


def baum_pfad(layout_pfad):
    """Pfad der Baum-Datei zu einer Layout-Datei."""
    basis, _ext = os.path.splitext(_normal(layout_pfad))
    return basis + BAUM_SUFFIX


def _baum_leer():
    return copy.deepcopy(BAUM_LEER)


def baum_pruefe(roh):
    """Struktur einer Baum-Datei prüfen -> Fehlerliste. Nie Ausnahme."""
    probleme = []
    if not isinstance(roh, dict):
        return [f"Baum: Objekt erwartet, bekam {type(roh).__name__}"]
    unbekannt = set(roh) - set(BAUM_LEER)
    if unbekannt:
        probleme.append("Baum: unbekannte Abschnitte " +
                        ", ".join(sorted(unbekannt)))
    knoten = roh.get("knoten")
    if knoten is None:
        knoten = []
    if not isinstance(knoten, list):
        probleme.append(f"Baum.knoten: Liste erwartet, bekam "
                        f"{type(knoten).__name__}")
        return probleme
    if len(knoten) > BAUM_LIMIT:
        probleme.append(f"Baum.knoten: {len(knoten)} Einträge - das "
                        f"Oberlimit ist {BAUM_LIMIT}")
        knoten = knoten[:BAUM_LIMIT]
    ids = set()
    for i, k in enumerate(knoten):
        wo = f"Baum.knoten[{i}]"
        if not isinstance(k, dict):
            probleme.append(f"{wo}: Objekt erwartet")
            continue
        kid = _text(k.get("id"), f"{wo}.id", probleme, leer_erlaubt=True)
        if kid:
            ids.add(kid)
        _text(k.get("klasse"), f"{wo}.klasse", probleme)
        eltern = k.get("eltern")
        if eltern is not None and not isinstance(eltern, str):
            probleme.append(f"{wo}.eltern: Text oder leer erwartet")
        if "tiefe" in k:
            _ganzzahl(k["tiefe"], f"{wo}.tiefe", probleme, 0, 400)
        if "verborgen" in k and not isinstance(k["verborgen"], bool):
            probleme.append(f"{wo}.verborgen: Ja/Nein erwartet")
    # Wurzel zuerst: Jeder Knoten braucht ein vorhandenes Elternteil,
    # sonst könnte der Designer keinen Baum daraus bauen.
    for i, k in enumerate(knoten):
        if isinstance(k, dict) and isinstance(k.get("eltern"), str) \
                and k["eltern"] and k["eltern"] not in ids:
            probleme.append(f"Baum.knoten[{i}].eltern: {k['eltern']!r} "
                            f"kommt in der Datei nicht vor")
    return probleme


def baum_schreiben(p, knoten, quelle="", abgeschnitten=False):
    """Baum-Abzug in eine bestimmte Datei schreiben. Wirft bei I/O-Fehlern."""
    p = _normal(p)
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    roh = _baum_leer()
    roh["quelle"] = str(quelle or "")
    roh["abgeschnitten"] = bool(abgeschnitten)
    roh["knoten"] = list(knoten or [])
    storage.save_document(p, roh)
    return p


def baum_lesen(p):
    """Baum-Datei lesen -> ``(daten, probleme)``. Nie eine Ausnahme.

    Fehlende Datei ist HIER ein Fehler (der Designer wartet darauf und
    soll nicht so tun, als gäbe es keine Oberfläche)."""
    p = _normal(p)
    if not storage.document_exists(p):
        return _baum_leer(), [f"{os.path.basename(p)} nicht gefunden - "
                              f"erst mit „Baum aufnehmen“ erzeugen"]
    try:
        roh = storage.load_document(p)
    except Exception as exc:
        return _baum_leer(), [f"{os.path.basename(p)} nicht lesbar: {exc}"]
    if not isinstance(roh, dict):
        return _baum_leer(), [f"{os.path.basename(p)}: Objekt erwartet, "
                              f"bekam {type(roh).__name__}"]
    probleme = baum_pruefe(roh)
    if probleme:
        return _baum_leer(), probleme
    out = _baum_leer()
    out.update(roh)
    if len(out["knoten"]) > BAUM_LIMIT:
        out["knoten"] = out["knoten"][:BAUM_LIMIT]
    return out, []
