# -*- coding: utf-8 -*-
"""Eigene Dashboard-Kacheln aus dem UI-Layout (Phase 3).

Der Nutzer legt im Designer eigene Kacheln an - Typ, Datenquelle,
Felder und die Platzierung im Raster. Die Software baut daraus beim
Start echte Kacheln. Die Inhalte stammen IMMER aus den eigenen
Datenbeständen der Software (gleiche Leser wie die Tabellen-Seiten),
niemals aus einem Mockup.

Typen und ihre Felder:

===========  ==========================================================
``text``     Freitext (``inhalt``) - Notiz, Hinweis, Arbeitsanweisung
``kpi``      Eine Zahl: ``quelle`` + ``aggregation`` (+ ``feld``)
``liste``    Werte einer Spalte (``quelle`` + ``feld``, ``limit``)
``diagramm`` Balken je Gruppe (``quelle`` + ``gruppe`` [+ ``feld``])
``tabelle``  Kompakte Tabelle (``quelle`` + ``spalten`` + ``filter`` …)
===========  ==========================================================

Geschwindigkeit: Beim Start entsteht nur das Gerüst. Die Kachel liest
ihre Daten erst im ``refresh()`` - und der läuft erst, wenn das
Dashboard sichtbar wird. Änderungen wirken ohnehin erst nach einem
Neustart (Datenregel des Layout-Dokuments).

Fehler werden IN DER KACHEL gezeigt (rotes Fehlerband), nie still
verschluckt - Projektregel: Ausfälle sichtbar machen.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QProgressBar,
                               QSizePolicy, QVBoxLayout)

from tabs.tabellen_seite import (QUELLEN_LESER, QUELLEN_TITEL, TabellenSeite,
                                 zahl, zahl_text)
from ui.kit import ACCENT, BORDER, DIM, PANEL, TEXT

# Anzeigename der Typen (für den Fall, dass kein Titel gesetzt wurde)
KACHEL_TITEL = {
    "kpi": "Kennzahl",
    "liste": "Liste",
    "tabelle": "Tabelle",
    "diagramm": "Diagramm",
    "text": "Notiz",
}

_PANEL_QSS = (f"QFrame#dashPanel {{ background: {PANEL};"
              f" border: 1px solid {BORDER}; border-radius: 8px; }}")
_STIL_KOPF = ("color:#ffffff; font-size: 12.5px; font-weight:600;"
              " background:transparent;")
_STIL_DIM = (f"color:{DIM}; font-size:11px; background:transparent;")
_STIL_FEHLER = ("background:#3a2525; border:1px solid #e05c5c;"
                " color:#e05c5c; border-radius:8px; padding:7px;"
                " font-size:11.5px;")
_STIL_WERT = ("color:#ffffff; font-size:26px; font-weight:600;"
              " background:transparent;")
_STIL_ZEILE = (f"color:{TEXT}; font-size:12px; background:transparent;"
               f" padding:4px 0; border-bottom:1px solid {BORDER};")
_STIL_BALKEN_LABEL = (f"color:{TEXT}; font-size:11.5px;"
                      f" background:transparent;")
_STIL_BALKEN_WERT = (f"color:{DIM}; font-size:11.5px; font-family:"
                     f" 'IBM Plex Mono', Consolas, monospace;"
                     f" background:transparent;")


def _lese(kachel):
    """Daten der Kachel holen (gleiche Leser wie die Tabellen-Seiten).

    Wirft eine verständliche Fehlermeldung statt eines KeyErrors - die
    Kachel zeigt sie als Fehlerband an."""
    quelle = kachel.get("quelle")
    leser = QUELLEN_LESER.get(quelle)
    if leser is None:
        raise ValueError(
            f"Datenquelle {quelle!r} ist dieser Software nicht bekannt "
            f"(bekannt: {', '.join(sorted(QUELLEN_LESER))})")
    roh = leser()
    if not isinstance(roh, list):
        raise ValueError(f"Datenquelle {quelle!r} lieferte "
                         f"{type(roh).__name__} statt einer Liste")
    return [d for d in roh if isinstance(d, dict)]


def aggregate(kachel, daten):
    """Wert einer Kennzahl: ``aggregation`` über ``feld``.

    Rückgabe (wert, anzahl_geprueft); ``wert`` ist None, wenn kein
    einziger Wert lesbar war (die Kachel zeigt dann 'keine Daten')."""
    agg = str(kachel.get("aggregation") or "anzahl")
    if agg == "anzahl":
        return float(len(daten)), len(daten)
    feld = kachel.get("feld")
    werte = [zahl(z.get(feld)) for z in daten]
    werte = [v for v in werte if v is not None]
    if not werte:
        return None, 0
    if agg == "summe":
        return sum(werte), len(werte)
    if agg == "durchschnitt":
        return sum(werte) / len(werte), len(werte)
    if agg == "minimum":
        return min(werte), len(werte)
    if agg == "maximum":
        return max(werte), len(werte)
    raise ValueError(f"Aggregation {agg!r} ist dieser Software nicht "
                     f"bekannt (bekannt: anzahl, summe, durchschnitt, "
                     f"minimum, maximum)")


def gruppiere(kachel, daten):
    """Werte je Gruppe für das Balkendiagramm.

    Ohne ``feld`` wird pro Gruppe GEZÄHLT, sonst SUMMIERT."""
    gruppe_feld = kachel.get("gruppe")
    wert_feld = kachel.get("feld")
    summen = {}
    for z in daten:
        name = z.get(gruppe_feld)
        name = "—" if name is None or str(name) == "" else str(name)
        if wert_feld:
            v = zahl(z.get(wert_feld))
            if v is None:
                continue
        else:
            v = 1.0
        summen[name] = summen.get(name, 0.0) + v
    return summen


class EigeneKachel(QFrame):
    """Eine aus dem Layout gebaute Dashboard-Kachel."""

    def __init__(self, app, kachel):
        super().__init__()
        self.setObjectName("dashPanel")
        self.setStyleSheet(_PANEL_QSS)
        self.app = app
        self.kachel = dict(kachel or {})
        self.key = str(self.kachel.get("key") or "")
        self.dashboard = str(self.kachel.get("dashboard") or "")
        self.typ = str(self.kachel.get("typ") or "kpi")
        if self.typ not in KACHEL_TITEL:
            raise ValueError(
                f"Kachel-Typ {self.typ!r} ist dieser Software nicht "
                f"bekannt (bekannt: {', '.join(sorted(KACHEL_TITEL))})")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)

        titel_text = str(self.kachel.get("titel") or "").strip() \
            or KACHEL_TITEL.get(self.typ, self.key)
        kopf = QHBoxLayout()
        kopf.setSpacing(8)
        lbl = QLabel(titel_text)
        lbl.setStyleSheet(_STIL_KOPF)
        kopf.addWidget(lbl)
        kopf.addStretch(1)
        quelle = QUELLEN_TITEL.get(self.kachel.get("quelle", ""))
        if quelle and self.typ != "text":
            sub = QLabel(quelle)
            sub.setStyleSheet(_STIL_DIM)
            kopf.addWidget(sub)
        lay.addLayout(kopf)

        self.fehler_band = QLabel("")
        self.fehler_band.setStyleSheet(_STIL_FEHLER)
        self.fehler_band.setWordWrap(True)
        self.fehler_band.setVisible(False)
        lay.addWidget(self.fehler_band)

        self._inhalt = QVBoxLayout()
        self._inhalt.setSpacing(0)
        lay.addLayout(self._inhalt, 1)

        self._tabelle = None
        if self.typ == "tabelle":
            self._tabelle = self._tabelle_bauen()
            self._inhalt.addWidget(self._tabelle)
        elif self.typ == "text":
            self._text_zeigen(str(self.kachel.get("inhalt") or ""))

    # ------------------------------------------------------------- Aufbau
    def _tabelle_bauen(self):
        """Kompakte Tabelle mit den Regeln der Tabellen-Seiten (Spalten,
        Filter, eigene Formeln, Spaltenauswahl) - hier nur ohne eigenen
        Seiten-Titel, weil die Kachel ihn bereits trägt."""
        definition = {
            "id": f"kachel.{self.key}",
            "titel": str(self.kachel.get("titel") or "").strip() or self.key,
            "typ": "tabelle",
            "quelle": self.kachel.get("quelle"),
            "spalten": list(self.kachel.get("spalten") or []),
            "filter": list(self.kachel.get("filter") or []),
            "formeln": list(self.kachel.get("formeln") or []),
            "sortierung": list(self.kachel.get("sortierung") or []),
        }
        seite = TabellenSeite(self.app, definition, parent=self)
        seite.setContentsMargins(0, 0, 0, 0)
        seite.layout().setContentsMargins(0, 0, 0, 0)
        # Den eigenen Titel der Seite ausblenden (Kachel-Kopf ist da).
        if getattr(seite, "lbl_titel", None) is not None:
            seite.lbl_titel.setVisible(False)
        if getattr(seite, "lbl_quelle", None) is not None:
            seite.lbl_quelle.setVisible(False)
        return seite

    def _text_zeigen(self, text):
        lbl = QLabel(text)
        lbl.setWordWrap(True)
        lbl.setStyleSheet(_STIL_ZEILE.replace(
            f"border-bottom:1px solid {BORDER};", "border:none;"))
        lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._inhalt.addWidget(lbl)

    # ------------------------------------------------------------- Füllung
    def refresh(self):
        """Inhalt berechnen. Fehler landen im Fehlerband der Kachel."""
        if self.typ in ("text", "tabelle"):
            return                      # Text: statisch, Tabelle: lazy
        try:
            daten = _lese(self.kachel)
            if self.typ == "kpi":
                self._kpi_zeigen(daten)
            elif self.typ == "liste":
                self._liste_zeigen(daten)
            elif self.typ == "diagramm":
                self._diagramm_zeigen(daten)
            else:
                raise ValueError(f"Kachel-Typ {self.typ!r} ist dieser "
                                 f"Software nicht bekannt")
            self._fehler("")
        except Exception as exc:        # noqa: BLE001 - Kachel nie crashen
            self._inhalt_leeren()
            self._fehler(str(exc))

    # ---------------------------------------------------------- Inhaltstypen
    def _kpi_zeigen(self, daten):
        wert, anzahl = aggregate(self.kachel, daten)
        anzeige = self.kachel.get("anzeige", "zahl")
        self._inhalt_leeren()
        gross = QLabel("—")
        gross.setStyleSheet(_STIL_WERT)
        gross.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        if wert is not None:
            gross.setText(zahl_text(wert, anzeige))
        gross.setToolTip(self._tooltip(daten))
        self._inhalt.addWidget(gross)

        agg = str(self.kachel.get("aggregation") or "anzahl")
        unter = QLabel(f"{agg} · {anzahl} Datensätze")
        unter.setStyleSheet(_STIL_DIM)
        self._inhalt.addWidget(unter)
        self._inhalt.addStretch(1)

    def _liste_zeigen(self, daten):
        feld = self.kachel.get("feld")
        limit = int(self.kachel.get("limit") or 20)
        anzeige = self.kachel.get("anzeige", "text")
        werte = []
        for z in daten:
            roh = z.get(feld)
            if anzeige in ("zahl", "waehrung"):
                wert = zahl(roh)
                if wert is None:
                    continue
                werte.append(zahl_text(wert, anzeige))
            else:
                if roh is None or str(roh) == "":
                    continue
                werte.append(str(roh))
        self._inhalt_leeren()
        if not werte:
            self._leer_zeigen("Keine Daten")
            return
        for text in werte[:limit]:
            lbl = QLabel(text)
            lbl.setStyleSheet(_STIL_ZEILE)
            self._inhalt.addWidget(lbl)
        rest = len(werte) - limit
        if rest > 0:
            mehr = QLabel(f"… und {rest} weitere")
            mehr.setStyleSheet(_STIL_DIM)
            self._inhalt.addWidget(mehr)

    def _diagramm_zeigen(self, daten):
        limit = int(self.kachel.get("limit") or 8)
        anzeige = self.kachel.get("anzeige", "zahl")
        summen = gruppiere(self.kachel, daten)
        self._inhalt_leeren()
        if not summen:
            self._leer_zeigen("Keine Daten")
            return
        paare = sorted(summen.items(), key=lambda t: -t[1])[:limit]
        max_v = max(v for _n, v in paare) or 1.0
        for name, wert in paare:
            row = QHBoxLayout()
            row.setSpacing(8)
            lbl = QLabel(name)
            lbl.setStyleSheet(_STIL_BALKEN_LABEL)
            lbl.setFixedWidth(120)
            lbl.setToolTip(name)
            row.addWidget(lbl)
            balken = QProgressBar()
            balken.setTextVisible(False)
            balken.setFixedHeight(12)
            balken.setRange(0, 1000)
            balken.setValue(int(round(wert / max_v * 1000)))
            balken.setStyleSheet(
                f"QProgressBar {{ background:#2d2d2d;"
                f" border:1px solid {BORDER}; border-radius:4px; }}"
                f" QProgressBar::chunk {{ background:{ACCENT};"
                f" border-radius:3px; }}")
            row.addWidget(balken, 1)
            w = QLabel(zahl_text(wert, anzeige))
            w.setStyleSheet(_STIL_BALKEN_WERT)
            w.setMinimumWidth(70)
            row.addWidget(w)
            self._inhalt.addLayout(row)
        self._inhalt.addStretch(1)

    # --------------------------------------------------------------- Hilfen
    def _tooltip(self, daten):
        quelle = QUELLEN_TITEL.get(self.kachel.get("quelle", ""),
                                   str(self.kachel.get("quelle") or ""))
        return f"{quelle} · {len(daten)} Datensätze"

    def _leer_zeigen(self, text):
        lbl = QLabel(text)
        lbl.setStyleSheet(_STIL_DIM)
        self._inhalt.addWidget(lbl)
        self._inhalt.addStretch(1)

    def _inhalt_leeren(self):
        while self._inhalt.count():
            item = self._inhalt.takeAt(0)
            w = item.widget()
            if w is not None:
                # Erst ausblenden, dann löschen: ein aus dem Layout
                # gelöstes Kind würde sonst mit seiner alten Geometrie
                # über dem neuen Inhalt liegen.
                w.setVisible(False)
                w.deleteLater()
                continue
            lay = item.layout()
            if lay is not None:
                _layout_leeren(lay)

    def _fehler(self, text):
        vorhanden = bool(text)
        self.fehler_band.setVisible(vorhanden)
        self.fehler_band.setText(text or "")
        if text and self.app is not None:
            try:
                self.app.statusBar().showMessage(
                    f"Dashboard-Kachel {self.key!r}: {text.splitlines()[0]}",
                    10000)
            except Exception:            # noqa: BLE001 - Meldung nie crashen
                pass


def _layout_leeren(lay):
    """Layout rekursiv leeren (Zeilen der Diagramme sind Layouts)."""
    while lay.count():
        item = lay.takeAt(0)
        w = item.widget()
        if w is not None:
            w.setVisible(False)
            w.deleteLater()
            continue
        inner = item.layout()
        if inner is not None:
            _layout_leeren(inner)


def kacheln_bauen(app, kacheln):
    """Alle Layout-Kacheln bauen; Fehler einzelner Kacheln werden an
    die Aufrufer zurückgegeben (Statt: eine kaputte Kachel blockiert
    das ganze Dashboard)."""
    probleme = []
    fertig = []
    for k in kacheln:
        key = str(k.get("key") or "")
        try:
            fertig.append(EigeneKachel(app, k))
        except Exception as exc:         # noqa: BLE001
            probleme.append(f"Kachel {key!r} konnte nicht gebaut "
                            f"werden: {exc}")
    return fertig, probleme
