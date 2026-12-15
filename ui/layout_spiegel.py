# -*- coding: utf-8 -*-
"""Qt-Seite des UI-Layouts: Überschreibungen auf den Widget-Baum anwenden.

``core/ui_layout.py`` bleibt reine Datenprüfung (kein Qt-Import) - dieses
Modul ist der Teil, der wirklich anfasst, was der Nutzer im PySide6 UI
Designer visuell geändert hat:

``widgets``      Eigenschaften eines Widgets über eine STABILE ID
                 ändern (Text, Sichtbarkeit, Mindestgrößen, Stylesheet)
``anordnung``    Widgets ins Layout eines Containers einfügen, daraus
                 entfernen oder in ein anderes Layout verschieben

Stabile ID = Pfad vom Hauptfenster bis zum Widget, Segment für Segment:
``<objectName>`` oder ``<Klasse>[<Index>]`` bei namenlosen Widgets (siehe
``core.ui_layout.segment``). Der Designer erzeugt dieselben IDs, wenn er
den laufenden Baum importiert - deshalb überleben die Einträge auch
Umbenennungen von Tabs.

Sicherheitsregeln:

* Wird eine ID nicht gefunden (oder ist mehrdeutig), wird das GEMELDET und
  nichts geändert - nie raten, welches Widget gemeint war.
* Eine unbekannte Eigenschaft wird ebenfalls gemeldet (Fehler statt
  stillschweigendem Ignorieren).
* Ohne ``widgets`` und ``anordnung`` kostet der Aufruf nichts (kein
  Baum-Lauf beim Start).
"""
from __future__ import annotations

import importlib

from PySide6.QtWidgets import QGridLayout, QVBoxLayout, QWidget


# ------------------------------------------------------------ Klassen-Auflösung
def klasse_aus(name):
    """Widget-Klasse auflösen - die PROMOTED-CLASS-Liste des Designers.

    Reihenfolge:
    1. ``PySide6.QtWidgets`` (normale Qt-Widgets)
    2. vollqualifizierter Pfad ``modul.modul.Klasse`` (vom Designer
       registrierte Eigene-Klassen, z. B. ``tabs.tabellen_seite.TabellenSeite``)

    Wirft einen verständlichen Fehler statt ``None`` weiterzureichen."""
    text = str(name or "").strip()
    if not text:
        raise ValueError("Widget-Klasse fehlt")
    if "." in text:
        punkt = text.rfind(".")
        modul_name, klasse = text[:punkt], text[punkt + 1:]
        modul = importlib.import_module(modul_name)
        ergebnis = getattr(modul, klasse, None)
        if ergebnis is None:
            raise ValueError(f"Klasse {text!r} nicht gefunden "
                             f"(Modul {modul_name!r} ohne {klasse!r})")
        return ergebnis
    ergebnis = getattr(importlib.import_module("PySide6.QtWidgets"), text, None)
    if ergebnis is None:
        raise ValueError(f"Unbekannte Widget-Klasse {text!r} - entweder "
                         f"PySide6.QtWidgets verwenden oder den vollen "
                         f"Pfad angeben (z. B. tabs.modul.Klasse)")
    return ergebnis


# ------------------------------------------------------------------ Baum-Index
def _segment_index_kinder(wurzel):
    """(Kinder-Widget, Segment) in stabiler Reihenfolge."""
    kinder = [c for c in wurzel.children() if isinstance(c, QWidget)]
    gesehen = {}
    aus = []
    for kind in kinder:
        name = type(kind).__name__
        n = gesehen.get(name, 0)
        gesehen[name] = n + 1
        seg = _segment(kind.objectName(), name, n)
        aus.append((kind, seg))
    return aus


def _segment(w_name, klass, index):
    from core import ui_layout
    return ui_layout.segment(w_name, klass, index)


def index_bauen(wurzel):
    """Stabile ID -> Widget für den gesamten Baum.

    Mehrdeutige IDs (z. B. doppelte objectNames) werden NICHT in den
    Index aufgenommen: Ein Überschrieb soll nie am falschen Widget
    landen. Der Aufrufer meldet sie als "nicht gefunden". """
    from core import ui_layout
    index = {}

    def lauf(node, seg, pfad):
        voll = ui_layout.id_aus_pfad(pfad + [seg])
        if voll in index:
            # Zweites Widget mit derselben ID (z. B. doppeltes
            # objectName): mehrdeutig - NICHT raten, welches gemeint ist.
            index[voll] = None
        else:
            index[voll] = node
        for kind, kind_seg in _segment_index_kinder(node):
            lauf(kind, kind_seg, pfad + [seg])

    wurzel_seg = _segment(wurzel.objectName(), type(wurzel).__name__, 0)
    lauf(wurzel, wurzel_seg, [])
    return index


# ------------------------------------------------------------- Eigenschaften
def _bool(wert, name):
    if isinstance(wert, bool):
        return wert
    if isinstance(wert, (int, float)) and wert in (0, 1):
        return bool(wert)
    if isinstance(wert, str):
        t = wert.strip().lower()
        if t in ("ja", "true", "1", "yes", "on"):
            return True
        if t in ("nein", "false", "0", "no", "off"):
            return False
    raise ValueError(f"{name}: Ja/Nein erwartet, bekam {wert!r}")


def _zahl(wert, name):
    if isinstance(wert, bool) or not isinstance(wert, (int, float)):
        raise ValueError(f"{name}: Zahl erwartet, bekam {wert!r}")
    return int(wert)


def _set_text(widget, wert):
    text = str(wert)
    if hasattr(widget, "setText"):
        widget.setText(text)
        return None
    if hasattr(widget, "setPlainText"):
        widget.setPlainText(text)
        return None
    if hasattr(widget, "setTitle"):
        widget.setTitle(text)
        return None
    return f"{type(widget).__name__} hat keine Text-Eigenschaft"


def _set_titel(widget, wert):
    widget.setWindowTitle(str(wert))
    return None


def _set_tooltip(widget, wert):
    widget.setToolTip(str(wert))
    return None


def _set_sichtbar(widget, wert):
    widget.setVisible(_bool(wert, "sichtbar"))
    return None


def _set_aktiv(widget, wert):
    widget.setEnabled(_bool(wert, "aktiv"))
    return None


def _set_min_breite(widget, wert):
    widget.setMinimumWidth(_zahl(wert, "min_breite"))
    return None


def _set_min_hoehe(widget, wert):
    widget.setMinimumHeight(_zahl(wert, "min_hoehe"))
    return None


def _set_max_breite(widget, wert):
    widget.setMaximumWidth(_zahl(wert, "max_breite"))
    return None


def _set_max_hoehe(widget, wert):
    widget.setMaximumHeight(_zahl(wert, "max_hoehe"))
    return None


def _set_stylesheet(widget, wert):
    widget.setStyleSheet(str(wert))
    return None


# Die Namen sind bewusst wie im Designer (klein, ohne Leerzeichen).
_EIGENSCHAFTEN = {
    "text": _set_text,
    "titel": _set_titel,
    "tooltip": _set_tooltip,
    "sichtbar": _set_sichtbar,
    "aktiv": _set_aktiv,
    "min_breite": _set_min_breite,
    "min_hoehe": _set_min_hoehe,
    "max_breite": _set_max_breite,
    "max_hoehe": _set_max_hoehe,
    "stylesheet": _set_stylesheet,
}


def eigenschaft_setzen(widget, name, wert):
    """Eine Eigenschaft setzen. Liefert None (ok) oder eine Meldung."""
    schluessel = str(name or "").strip().lower()
    setzen = _EIGENSCHAFTEN.get(schluessel)
    if setzen is None:
        return (f"Eigenschaft {name!r} ist dieser Software nicht bekannt "
                f"(bekannt: {', '.join(sorted(_EIGENSCHAFTEN))})")
    if isinstance(wert, (dict, list)):
        return f"{name}: nur Text, Zahl, Ja/Nein erlaubt"
    try:
        return setzen(widget, wert)
    except (TypeError, ValueError) as exc:
        return f"{name}={wert!r} nicht setzbar: {exc}"
    except RuntimeError as exc:      # gelöschtes Qt-Objekt
        return f"{name}: Widget nicht mehr verfügbar ({exc})"


# ----------------------------------------------------------------- Anordnung
def _layout_lies(widget):
    """Layout eines Widgets - bei Bedarf ein leeres anlegen."""
    lay = widget.layout()
    if lay is None:
        lay = QVBoxLayout(widget)
    return lay


def _finde_in(lay, ziel):
    """(Layout, Index) des Positiones, an der ``ziel`` gerade sitzt."""
    for i in range(lay.count()):
        item = lay.itemAt(i)
        if item.widget() is ziel:
            return lay, i
        inner = item.layout()
        if inner is not None:
            gefunden = _finde_in(inner, ziel)
            if gefunden is not None:
                return gefunden
    return None


def _einfuegen(eltern, position, spec):
    """Neues Widget in den Container ``eltern`` einsetzen."""
    if not isinstance(spec, dict):
        raise ValueError("widget: Objekt mit Klasse erwartet")
    widget = klasse_aus(spec.get("klasse"))
    instanz = widget()
    for pname, wert in (spec.get("eigenschaften") or {}).items():
        fehler = eigenschaft_setzen(instanz, pname, wert)
        if fehler:
            raise ValueError(fehler)
    lay = _layout_lies(eltern)
    pos = 0 if position is None else max(0, min(int(position), lay.count()))
    if isinstance(lay, QGridLayout):
        # Position = Zeile, Spalte 0 (das Raster ist zweispaltig).
        lay.addWidget(instanz, pos, 0)
    else:
        lay.insertWidget(pos, instanz)
    instanz.show()
    return instanz


def _entfernen(widget):
    """Widget aus dem Layout seines Elternteils lösen."""
    vater = widget.parentWidget()
    if vater is None:
        return "kein Elternteil mehr vorhanden"
    quelle = vater.layout()
    if quelle is None:
        return "Elternteil hat kein Layout"
    fund = _finde_in(quelle, widget)
    if fund is None:
        return "nicht im Layout des Elternteils gefunden"
    lay, i = fund
    lay.takeAt(i)
    widget.setVisible(False)
    widget.setParent(None)      # sonst läge es mit alter Geometrie darüber
    widget.deleteLater()
    return None


def _verschieben(ziel, eltern, position):
    """Widget in den Layout-Container ``eltern`` umsetzen."""
    fund = None
    vater = ziel.parentWidget()
    if vater is not None and vater.layout() is not None:
        fund = _finde_in(vater.layout(), ziel)
    if fund is not None:
        fund[0].takeAt(fund[1])
    lay = _layout_lies(eltern)
    pos = 0 if position is None else max(0, min(int(position), lay.count()))
    if isinstance(lay, QGridLayout):
        lay.addWidget(ziel, pos, 0)
    else:
        lay.insertWidget(pos, ziel)
    ziel.show()
    return None


# ------------------------------------------------------------------- Anwenden
# --------------------------------------------------------------- Baum-Export
def text_von(widget):
    """Anzeigetext eines Widgets (Label, Schaltfläche, Reiter …) oder ''."""
    for name in ("text", "title", "windowTitle"):
        if not hasattr(widget, name):
            continue
        try:
            wert = getattr(widget, name)()
        except Exception:                      # noqa: BLE001 - kein Text
            continue
        if isinstance(wert, str) and wert:
            return wert
    return ""


def baum_exportieren(wurzel, grenze=20000):
    """Widget-Baum in die Austauschform des Designers überführen.

    Liefert ``(knoten, abgeschnitten)``. Jeder Knoten trägt genau die
    stabile ID, mit der die Software Overrides später sucht, plus die ID
    des Elternteils - der Designer kann daraus den echten Baum bauen,
    ohne diese Module importieren zu müssen.

    Aufgenommen wird der ZUSTAND NACH dem Anwenden des Layouts: was das
    Layout versteckt hat, steht hier auch so drin (und lässt sich dort
    ändern)."""
    from core import ui_layout
    knoten: list[dict] = []
    abgeschnitten = [False]

    def lauf(node, seg, pfad, tiefe, eltern_id):
        if len(knoten) >= grenze:
            abgeschnitten[0] = True
            return
        voll = ui_layout.id_aus_pfad(pfad + [seg])
        knoten.append({
            "id": voll,
            "eltern": eltern_id,
            "klasse": type(node).__name__,
            "name": node.objectName(),
            "text": text_von(node),
            "verborgen": bool(node.isHidden()),
            "tiefe": tiefe,
        })
        for kind, kind_seg in _segment_index_kinder(node):
            lauf(kind, kind_seg, pfad + [seg], tiefe + 1, voll)

    wurzel_seg = _segment(wurzel.objectName(), type(wurzel).__name__, 0)
    lauf(wurzel, wurzel_seg, [], 0, None)
    return knoten, abgeschnitten[0]


def anwenden(layout, wurzel, meldungen=None, besitzer=None):
    """``widgets`` + ``anordnung`` eines Layouts auf den Baum anwenden.

    * ``widgets`` laufen BEI JEDEM Aufruf - sie sind idempotent und
      müssen es auch, denn der Ribbon-Wechsel baut Teile der Oberfläche
      neu auf (dann greift die Änderung sofort wieder).
    * ``anordnung`` läuft nur EINMAL pro Prozess (und nur, wenn
      ``besitzer`` übergeben wird): Einfügen/Löschen wäre sonst beim
      zweiten Aufruf doppelt oder würde "Widget nicht gefunden"
      melden, obwohl der Nutzer es selbst entfernt hat.
    * ``besitzer`` ist das Hauptfenster, das sich den Lauf merkt.

    Meldungen sind bewusst streng: jede nicht umgesetzte Absicht steht
    dort, damit der Nutzer im Fenster sieht, was nicht griff."""
    from core import ui_layout
    meldungen = [] if meldungen is None else meldungen
    eig = ui_layout.widgets(layout)
    anord = ui_layout.anordnung(layout)
    if not eig and not anord:
        return meldungen          # häufigster Fall: nichts zu tun, schnell

    index = index_bauen(wurzel)

    def suchen(sid, wo):
        widget = index.get(sid)
        if widget is None:
            meldungen.append(
                f"{wo}: Widget {sid!r} nicht gefunden (oder mehrdeutig) - "
                f"Eintrag übersprungen")
        return widget

    for nr, eintrag in enumerate(eig):
        widget = suchen(eintrag.get("id"), f"widgets[{nr}]")
        if widget is None:
            continue
        for pname, wert in (eintrag.get("eigenschaften") or {}).items():
            fehler = eigenschaft_setzen(widget, pname, wert)
            if fehler:
                meldungen.append(f"widgets[{nr}]: {fehler}")

    if not anord:
        return meldungen
    if besitzer is not None:
        if getattr(besitzer, "_ui_layout_struktur_gelaufen", False):
            return meldungen      # Struktur-Eingriffe nur einmal
        besitzer._ui_layout_struktur_gelaufen = True

    for nr, eintrag in enumerate(anord):
        wo = f"anordnung[{nr}]"
        aktion = eintrag.get("aktion")
        try:
            if aktion == "einfuegen":
                eltern = suchen(eintrag.get("eltern"), wo)
                if eltern is not None:
                    _einfuegen(eltern, eintrag.get("position"),
                               eintrag.get("widget"))
            elif aktion == "entfernen":
                # eltern = das zu entfernende Widget
                ziel = suchen(eintrag.get("eltern"), wo)
                if ziel is not None:
                    fehler = _entfernen(ziel)
                    if fehler:
                        meldungen.append(f"{wo}: {fehler}")
            elif aktion == "verschieben":
                ziel = suchen(eintrag.get("ziel"), wo)
                eltern = suchen(eintrag.get("eltern"), wo)
                if ziel is not None and eltern is not None:
                    _verschieben(ziel, eltern, eintrag.get("position"))
        except Exception as exc:         # noqa: BLE001 - nie den Start blocken
            meldungen.append(f"{wo}: {exc}")
    return meldungen


__all__ = ["anwenden", "index_bauen", "eigenschaft_setzen", "klasse_aus",
           "baum_exportieren", "text_von"]
