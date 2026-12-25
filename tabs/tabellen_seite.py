# -*- coding: utf-8 -*-
"""Datengetriebene Seite aus dem UI-Layout (PySide6 UI Designer).

Der Nutzer legt im Designer NEUE Tabs an: Quelle + Spalten + Filter +
Sortierung + eigene Spalten (Formeln). Die Software baut daraus beim
Start diese Seite - ohne Codeänderung, ohne Neukompilieren.

Eigenschaften:

* **strikt lesend** - hier wird nie geschrieben, damit nichts an den
  Datenbeständen kaputtgehen kann.
* **Formeln laufen in einer eigenen, gekapselten Auswertung** (AST mit
  Weißliste): kein ``__import__``, keine Attribute, keine dunders.
* **Fehler werden angezeigt** (Fehlerband oben in der Seite), nie
  geschluckt (Projektregel: Ausfälle sichtbar machen).
* **Latenz**: Beim ersten Betreten geladen; davor existiert nur das
  Gerüst, damit der Start die Datenbestände nicht unnötig liest.

Neue Datenquellen kommen in ``QUELLEN_LESER`` - jede Quelle muss eine
Liste von Dicts liefern (sonst meldet die Seite das als Fehlerband).

Gestaltung folgt der FelxiSuite-Design-Richtlinie: dunkle Office-Welt,
Tokens aus ``ui/kit.py``, flache 1-px-Rahmen, keine neuen Farben.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QPushButton,
                               QStackedWidget, QTableView,
                               QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

import core.storage as storage
from ui.kit import DIM
from core.tabellen_filter import (zahlenfilter, datumsfilter, tabellenbedingungen)
from ui.layout_table_model import LayoutTabellenModell

# ------------------------------------------------------------------ Quellen
def _lese_artikel():
    return storage.load_artikelstamm()


def _lese_kunden():
    return storage.load_kunden()


def _lese_belege():
    return storage.load_belege()


def _lese_lieferanten():
    return storage.load_lieferanten()


def _lese_bestellungen():
    return storage.load_bestellungen()


def _lese_lagerorte():
    import warenwirtschaft as wws
    return wws.load_lagerorte()


def _lese_journal():
    import warenwirtschaft as wws
    return wws.load_journal()


def _lese_kasse():
    from pos.kassenbuch import load_kassenbuch
    return load_kassenbuch()


def _lese_firmen():
    return storage.load_profiles()


QUELLEN_LESER = {
    "artikel": _lese_artikel,
    "kunden": _lese_kunden,
    "belege": _lese_belege,
    "lieferanten": _lese_lieferanten,
    "bestellungen": _lese_bestellungen,
    "lagerorte": _lese_lagerorte,
    "journal": _lese_journal,
    "kasse": _lese_kasse,
    "firmen": _lese_firmen,
}

QUELLEN_TITEL = {
    "artikel": "Artikelstamm",
    "kunden": "Kunden",
    "belege": "Belege",
    "lieferanten": "Lieferanten",
    "bestellungen": "Bestellungen",
    "lagerorte": "Lagerorte",
    "journal": "Lagerjournal",
    "kasse": "Kassenbuch",
    "firmen": "Firmen / Profile",
}


# Der bisherige Importpfad bleibt für bestehende Aufrufer erhalten.
from core.tabellen_formeln import (
    Formel, FormelFehler, zahl, zahl_text, datum_text,
    anzeige_text, normalisiere_datum,
)


# ------------------------------------------------------------------- Zellen
class _Zelle(QTableWidgetItem):
    """Zelle mit getrenntem Anzeige- und Sortierwert.

    Die Anzeige bleibt formatierter Text (``14,40``), die Sortierung
    vergleicht aber den ZAHLENWERT - sonst stünde '9' vor '10' und
    'Bestand' wäre nicht mehr sortierbar. ``sort_wert=None`` bedeutet
    "Textzelle": dann vergleicht die Zelle weiterhin ihren Text."""

    def __init__(self, text="", sort_wert=None):
        super().__init__(text)
        self._sort_wert = sort_wert

    def __lt__(self, other):
        if not isinstance(other, _Zelle):
            return super().__lt__(other)
        a, b = self._sort_wert, other._sort_wert
        if a is None and b is None:
            return super().__lt__(other)
        if a is None:
            return False                  # leere Zelle ans Ende
        if b is None:
            return True
        if isinstance(a, str) or isinstance(b, str):
            return str(a).lower() < str(b).lower()
        return a < b


# ------------------------------------------------------------------- Seite
class TabellenSeite(QWidget):
    """Seite mit Tabelle, Spalten, Filtern und Sortierung.

    ``definition`` ist ein ``seiten``-Eintrag aus ``ui_layout.json``
    (Typ ``tabelle``): ``quelle``, ``spalten``, ``filter``, ``formeln``,
    ``sortierung``, ``titel``."""

    # Grosse, streng lesende Layout-Tabellen ohne QTableWidgetItems anzeigen.
    MODELL_AB_ZEILEN = 750

    _STIL_TITEL = ("color:#ffffff; font-size:15px; "
                   "font-weight:600; background:transparent;")
    _STIL_DIM = (f"color:{DIM}; font-size:11px; "
                 "background:transparent;")
    _STIL_FEHLER = ("background:#3a2525; border:1px solid #e05c5c;"
                    " color:#e05c5c; border-radius:8px; padding:7px;"
                    " font-size:12px;")

    def __init__(self, app, definition, parent=None):
        super().__init__(parent)
        self.app = app
        self.defn = dict(definition or {})
        self._daten = []
        self._formeln = {}
        self._fehler = []
        self._geladen = False
        self._erster_aufbau = True
        self._spalten_installiert = False
        self._spalten_installiert_views = set()
        self._spalten_schema = None
        self._spalten_schema_modell = None
        self._sortier_indikator_views = set()
        # Formatierte Suchwerte nur bei einem Daten-/Spaltenwechsel neu bilden.
        self._such_index = {}
        self._such_schema = None
        self._anzeige_index = {}
        self._filter_felder = {}
        # Langes Neuzeichnen nach jeder Taste vermeiden (nur grosse Tabellen).
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(140)
        self._filter_timer.timeout.connect(self._aufbauen)
        self._bauen()

    # ------------------------------------------------------------ Aufbau
    def _bauen(self):
        v = QVBoxLayout(self)
        v.setContentsMargins(12, 10, 12, 10)
        v.setSpacing(8)

        kopf = QHBoxLayout()
        kopf.setSpacing(8)
        titel = QLabel(str(self.defn.get("titel") or "Tabelle"))
        titel.setStyleSheet(self._STIL_TITEL)
        self.lbl_titel = titel        # für Einbettung (z. B. Dashboard-Kachel)
        kopf.addWidget(titel)
        self.lbl_quelle = QLabel(QUELLEN_TITEL.get(
            self.defn.get("quelle", ""), self.defn.get("quelle", "")))
        self.lbl_quelle.setStyleSheet(self._STIL_DIM)
        kopf.addWidget(self.lbl_quelle)
        kopf.addStretch(1)
        self.e_suche = QLineEdit()
        self.e_suche.setProperty("glasSuchfeld", True)
        self.e_suche.setPlaceholderText("Suchen …")
        self.e_suche.setClearButtonEnabled(True)
        self.e_suche.setMaximumWidth(240)
        self.e_suche.textChanged.connect(self._filter_geaendert)
        kopf.addWidget(self.e_suche)
        b_spalten = QPushButton("Spalten …")
        b_spalten.clicked.connect(self._spalten_dialog)
        kopf.addWidget(b_spalten)
        b_neu = QPushButton("Neu laden")
        b_neu.setToolTip("Datenquelle erneut lesen (z. B. nach neuem "
                         "Beleg aus einem anderen Fenster)")
        b_neu.clicked.connect(lambda: self.refresh(force=True))
        kopf.addWidget(b_neu)
        v.addLayout(kopf)

        self.fehler_band = QLabel("")
        self.fehler_band.setStyleSheet(self._STIL_FEHLER)
        self.fehler_band.setWordWrap(True)
        self.fehler_band.setVisible(False)
        v.addWidget(self.fehler_band)

        filter_lay = QHBoxLayout()
        filter_lay.setSpacing(6)
        for f in self.defn.get("filter") or []:
            if isinstance(f, dict) and f.get("key"):
                self._filter_bauen(f, filter_lay)
        filter_lay.addStretch(1)
        if filter_lay.count() > 1:            # > 1: nur Stretch vorhanden
            v.addLayout(filter_lay)

        self.tabelle = QTableWidget()
        self.tabelle.setAlternatingRowColors(True)
        self.tabelle.setSelectionBehavior(QTableWidget.SelectRows)
        self.tabelle.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tabelle.setSortingEnabled(False)
        self.tabelle.horizontalHeader().setStretchLastSection(False)
        self.tabelle.horizontalHeader().setSectionResizeMode(
            QHeaderView.Interactive)
        self.tabelle.verticalHeader().setVisible(False)
        # Modellansicht erst bei der ersten grossen Datenquelle anlegen,
        # damit leere Layout-Seiten beim Programmstart billig bleiben.
        self.modell = None
        self.modell_tabelle = None
        self._tabellen_stack = QStackedWidget()
        self._tabellen_stack.addWidget(self.tabelle)
        v.addWidget(self._tabellen_stack, 1)

        self.fuss = QLabel("")
        self.fuss.setStyleSheet(self._STIL_DIM)
        v.addWidget(self.fuss)

    def _filter_bauen(self, f, lay):
        key = str(f.get("key"))
        typ = f.get("typ", "text")
        beschriftung = str(f.get("titel") or key)
        if typ == "liste":
            cb = QComboBox()
            cb.addItem("Alle", "")
            cb.setMinimumWidth(160)
            cb.currentIndexChanged.connect(self._filter_geaendert)
            lay.addWidget(QLabel(beschriftung + ":"))
            lay.addWidget(cb)
            self._filter_felder[key] = ("liste", cb)
            return
        e = QLineEdit()
        e.setPlaceholderText(self._filter_platzhalter(typ))
        e.setClearButtonEnabled(True)
        e.setMaximumWidth(210)
        e.textChanged.connect(self._filter_geaendert)
        lay.addWidget(QLabel(beschriftung + ":"))
        lay.addWidget(e)
        self._filter_felder[key] = (typ, e)

    @staticmethod
    def _filter_platzhalter(typ):
        if typ == "zahl":
            return "10, 5-20, >10, <5"
        if typ == "datum":
            return "TT.MM.JJJJ oder von-bis"
        return "enthält …"

    # ------------------------------------------------------------ Spalten
    def _spalten_definitionen(self):
        """[(key, titel, typ, breite)] aus Spalten + Formeln."""
        aus = []
        gesehen_keys = set()
        gesehen_titel = set()
        teile = ((list(self.defn.get("spalten") or []), "text", False),
                 (list(self.defn.get("formeln") or []), "zahl", True))
        for quelle, standard_typ, ist_formel in teile:
            for s in quelle:
                if not isinstance(s, dict):
                    continue
                key = str(s.get("key") or "").strip()
                if not key or key in gesehen_keys:
                    continue
                if ist_formel and self._geladen and key not in self._formeln:
                    continue          # kaputte Formel: Spalte weglassen
                gesehen_keys.add(key)
                titel = str(s.get("titel") or key)
                if titel in gesehen_titel:      # Spaltenauswahl braucht
                    titel = f"{titel} ({key})"   # eindeutige Überschriften
                gesehen_titel.add(titel)
                breite = s.get("breite")
                aus.append((key, titel, s.get("typ", standard_typ),
                            breite if isinstance(breite, int) else 140))
        return aus

    def _speicher_key(self):
        return "layout." + str(self.defn.get("id") or "tabelle")

    def _spalten_dialog(self):
        """Spaltenauswahl öffnen (gleicher Dialog wie überall sonst)."""
        view = self.aktive_tabelle
        if view not in self._spalten_installiert_views:
            self._wahl_installieren(view)
        oeffnen = getattr(view, "_spalten_oeffnen", None)
        if oeffnen:
            oeffnen()
            return
        self._fehler_zeigen(
            "Spaltenauswahl steht noch nicht zur Verfügung - die "
            "Tabelle zuerst mit 'Neu laden' füllen.")

    # -------------------------------------------------------------- Laden
    def showEvent(self, event):
        super().showEvent(event)
        if not self._geladen:
            self.refresh()

    def refresh(self, force=False):
        """Datenquelle lesen und Tabelle füllen (erst beim ersten
        Betreten, sonst auf Zuruf). Fehler landen im Fehlerband."""
        if self._geladen and not force:
            return
        self._fehler = []
        quelle = self.defn.get("quelle")
        leser = QUELLEN_LESER.get(quelle)
        roh = []
        if leser is None:
            self._fehler.append(
                f"Datenquelle {quelle!r} ist dieser Software nicht "
                f"bekannt (bekannt: {', '.join(sorted(QUELLEN_LESER))})")
        else:
            try:
                roh = leser()
            except Exception as exc:           # noqa: BLE001
                self._fehler.append(f"Datenquelle {quelle!r}: {exc}")
                roh = []
            if not isinstance(roh, list):
                self._fehler.append(
                    f"Datenquelle {quelle!r} lieferte "
                    f"{type(roh).__name__} statt einer Liste")
                roh = []
        self._daten = [d for d in roh if isinstance(d, dict)]
        if len(self._daten) != len(roh):
            self._fehler.append(
                f"{len(roh) - len(self._daten)} Einträge ohne "
                f"Felder wurden übersprungen")
        self._formeln = self._formeln_aufbauen()
        self._liste_fuelle()
        self._liste_filter_fuellen()
        self._such_index = {}
        self._anzeige_index = {}
        self._such_schema = None
        self._filter_timer.stop()
        self._geladen = True
        self._aufbauen()

    def _formeln_aufbauen(self):
        aus = {}
        for fo in self.defn.get("formeln") or []:
            if not isinstance(fo, dict):
                continue
            key = str(fo.get("key") or "").strip()
            if not key:
                continue
            try:
                aus[key] = Formel(str(fo.get("ausdruck") or ""))
            except FormelFehler as exc:
                self._fehler.append(f"Formel {key!r}: {exc}")
        return aus

    def _liste_fuelle(self):
        """Formeln auf ALLE Zeilen anwenden (Vorausberechnung)."""
        for zeile in self._daten:
            for key, formel in self._formeln.items():
                try:
                    zeile[key] = formel.wert(zeile)
                except FormelFehler as exc:
                    meldung = f"Formel {key!r}: {exc}"
                    if meldung not in self._fehler:
                        self._fehler.append(meldung)
                    zeile[key] = None

    def _liste_filter_fuellen(self):
        """Auswahlfelder mit den vorhandenen Werten füllen."""
        for key, (typ, feld) in self._filter_felder.items():
            if typ != "liste":
                continue
            vorhanden = set()
            for z in self._daten:
                wert = z.get(key)
                if wert is not None and str(wert) != "":
                    vorhanden.add(str(wert))
            wahl = feld.currentData()
            feld.blockSignals(True)
            feld.clear()
            feld.addItem("Alle", "")
            for w in sorted(vorhanden, key=str.lower):
                feld.addItem(w, w)
            if wahl:
                idx = feld.findData(wahl)
                feld.setCurrentIndex(idx if idx >= 0 else 0)
            feld.blockSignals(False)

    @property
    def aktive_tabelle(self):
        """Sichtbare Tabelle: QWidget fuer klein, QTableView fuer gross."""
        return self._tabellen_stack.currentWidget()

    def _wahl_installieren(self, view=None):
        """Spaltenkontextmenue in beiden Tabellenarten einhaengen."""
        view = view or self.aktive_tabelle
        if view in self._spalten_installiert_views:
            return
        anzahl = (view.model().columnCount() if view is self.modell_tabelle
                  else view.columnCount())
        if not anzahl:
            return
        from ui.spalten_wahl import installiere_spaltenwahl
        try:
            installiere_spaltenwahl(view, self._speicher_key())
            self._spalten_installiert_views.add(view)
            self._spalten_installiert = True
        except Exception as exc:               # noqa: BLE001
            meldung = f"Spaltenauswahl: {exc}"
            if meldung not in self._fehler:
                self._fehler.append(meldung)

    def _zustand_anwenden(self, view=None):
        """Gespeichertes Layout auf die aktive Ansicht anwenden."""
        view = view or self.aktive_tabelle
        if view not in self._spalten_installiert_views:
            return
        from ui.spalten_wahl import wende_zustand_an
        wende_zustand_an(view, self._speicher_key())

    # ------------------------------------------------------------ Filtern
    def _filter_geaendert(self, *_args):
        """Bei grossen Ergebnismengen Tastatureingaben zusammenfassen.

        Kleinere Tabellen bleiben fuer die gewohnte Direktreaktion (und
        bestehende Testaufrufer) synchron; refresh() rendert stets sofort.
        """
        if len(self._daten) >= 400:
            self._filter_timer.start()
        else:
            self._aufbauen()

    def _passt(self, zeile, spalten, bedingungen=None, suche=None):
        # Die Filter werden fuer die ganze Tabelle EINMAL vorbereitet.
        if bedingungen is None:
            bedingungen = tabellenbedingungen(self._filter_felder)
        if suche is None:
            suche = self.e_suche.text().strip().lower()
        for key, pruefen in bedingungen:
            if not pruefen(zeile.get(key)):
                return False
        if suche:
            werte = self._such_index.get(id(zeile))
            if werte is None:
                werte = tuple(anzeige_text(zeile.get(k), ty).lower()
                              for k, _t, ty, _b in spalten)
            if not any(suche in zellen_text for zellen_text in werte):
                return False
        return True

    @staticmethod
    def _passt_zahl(wert, roh):
        """Kompatibler Aufruf fuer bestehende Tests und Plugins."""
        return zahlenfilter(roh)(wert)

    @staticmethod
    def _passt_datum(wert, roh):
        """Kompatibler Aufruf fuer bestehende Tests und Plugins."""
        return datumsfilter(roh)(wert)

    # ------------------------------------------------------------- Zeigen
    def _aufbauen(self, *_args):
        """Tabelle aus den gefilterten Daten neu füllen."""
        self._filter_timer.stop()
        spalten = self._spalten_definitionen()
        such_schema = tuple((key, typ) for key, _titel, typ, _breite in spalten)
        suche = self.e_suche.text().strip().lower()
        if suche and (self._such_schema != such_schema or not self._such_index):
            # Ein Formatierungslauf fuer Suche UND Darstellung. Bei
            # nachfolgenden Tastenanschlaegen bleiben beide Indizes gueltig.
            self._anzeige_index = {
                id(zeile): tuple(anzeige_text(zeile.get(key), typ)
                                 for key, typ in such_schema)
                for zeile in self._daten
            }
            self._such_index = {
                ident: tuple(text.lower() for text in werte)
                for ident, werte in self._anzeige_index.items()
            }
            self._such_schema = such_schema
        elif not suche and self._such_index:
            # Index nur solange noetig vorhalten und nach Ende der Suche
            # wieder freigeben. Der naechste Suchlauf liest aktuelle Werte.
            self._such_index.clear()
            self._anzeige_index.clear()
            self._such_schema = None
        bedingungen = tabellenbedingungen(self._filter_felder)
        zeilen = [z for z in self._daten
                  if self._passt(z, spalten, bedingungen, suche)]
        zeilen = self._sortieren(zeilen)

        # Die Datensatzanzahl (nicht die aktuelle Trefferanzahl) bestimmt
        # den Ansichtsmodus. Beim Suchen bleibt dadurch die Scroll-/
        # Spaltenkonfiguration stabil, auch wenn nur ein Treffer uebrig ist.
        if len(self._daten) >= self.MODELL_AB_ZEILEN:
            self._modell_aufbauen(spalten, zeilen)
        else:
            self._widget_aufbauen(spalten, zeilen, suche, such_schema)

        self.fuss.setText(
            f"{len(zeilen)} von {len(self._daten)} Zeilen"
            + (f"  ·  Summe: {self._summen_text(zeilen, spalten)}"
               if spalten else ""))
        self._fehler_zeigen("\n".join(self._fehler))

    def _modell_ansicht_anlegen(self):
        """Qt-Datenmodell nur bei Bedarf initialisieren (Lazy Loading)."""
        if self.modell_tabelle is not None:
            return
        self.modell = LayoutTabellenModell(self)
        t = QTableView()
        t.setModel(self.modell)
        t.setAlternatingRowColors(True)
        t.setSelectionBehavior(QTableView.SelectRows)
        t.setEditTriggers(QTableView.NoEditTriggers)
        t.horizontalHeader().setStretchLastSection(False)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        t.horizontalHeader().setSectionsClickable(True)
        t.horizontalHeader().setSortIndicatorShown(True)
        t.horizontalHeader().sortIndicatorChanged.connect(self.modell.sort)
        t.verticalHeader().setVisible(False)
        self.modell_tabelle = t
        self._tabellen_stack.addWidget(t)

    def _modell_aufbauen(self, spalten, zeilen):
        self._modell_ansicht_anlegen()
        t = self.modell_tabelle
        schema = tuple(tuple(spalte) for spalte in spalten)
        spalten_neu = schema != self._spalten_schema_modell
        t.setUpdatesEnabled(False)
        try:
            self.modell.set_table(spalten, zeilen)
            self._tabellen_stack.setCurrentWidget(t)
            if spalten_neu:
                for c, (_k, _t, _ty, breite) in enumerate(spalten):
                    t.setColumnWidth(c, max(60, int(breite)))
            if t not in self._sortier_indikator_views:
                self._sortier_indikator_setzen(t, spalten)
                self._sortier_indikator_views.add(t)
                self._erster_aufbau = False
            if t not in self._spalten_installiert_views:
                self._wahl_installieren(t)
            elif spalten_neu:
                self._zustand_anwenden(t)
            self._spalten_schema_modell = schema
        finally:
            t.setUpdatesEnabled(True)

    def _widget_aufbauen(self, spalten, zeilen, suche, such_schema):
        t = self.tabelle
        self._tabellen_stack.setCurrentWidget(t)
        schema = tuple(tuple(spalte) for spalte in spalten)
        spalten_neu = schema != self._spalten_schema
        # QWidget-Paint und teure Header/Spalten-Persistenz erst nach
        # vollständiger Neubefüllung. Ein geänderter Suchbegriff darf
        # gespeicherte Spaltenbreiten/-reihenfolge nicht zurücksetzen.
        t.setUpdatesEnabled(False)
        try:
            t.setSortingEnabled(False)
            if spalten_neu:
                t.clear()
                t.setColumnCount(len(spalten))
                t.setHorizontalHeaderLabels([s[1] for s in spalten])
                self._spalten_schema = schema
            else:
                t.clearContents()
            t.setRowCount(len(zeilen))
            for r, zeile in enumerate(zeilen):
                for c, (key, _titel, typ, _breite) in enumerate(spalten):
                    wert = zeile.get(key)
                    vorformatiert = self._anzeige_index.get(id(zeile))
                    text = (vorformatiert[c] if suche and vorformatiert is not None
                            and self._such_schema == such_schema
                            else anzeige_text(wert, typ))
                    if typ in ("zahl", "waehrung"):
                        ist_zahl = isinstance(wert, (int, float)) \
                            and not isinstance(wert, bool)
                        item = _Zelle(text, float(wert) if ist_zahl else None)
                        item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    elif typ == "bool":
                        ja = wert in (True, 1, "1", "ja", "Ja")
                        nein = wert in (False, 0, "0", "nein", "Nein")
                        item = _Zelle(text,
                                      (1 if ja else 0) if (ja or nein) else None)
                    elif typ == "datum":
                        item = _Zelle(text, normalisiere_datum(text) or None)
                    else:
                        item = _Zelle(text)
                    item.setData(Qt.UserRole, key)
                    t.setItem(r, c, item)
            if spalten_neu:
                for c, (_k, _t, _ty, breite) in enumerate(spalten):
                    t.setColumnWidth(c, max(60, int(breite)))
            # Sortier-Indikator aus Definition NUR beim ersten Aufbau.
            if t not in self._sortier_indikator_views:
                self._sortier_indikator_setzen(t, spalten)
                self._sortier_indikator_views.add(t)
                self._erster_aufbau = False
            if t not in self._spalten_installiert_views:
                self._wahl_installieren(t)
            elif spalten_neu:
                self._zustand_anwenden(t)
            t.setSortingEnabled(True)
        finally:
            t.setUpdatesEnabled(True)

    def _summen_text(self, zeilen, spalten):
        teile = []
        for key, titel, typ, _b in spalten:
            if typ not in ("zahl", "waehrung"):
                continue
            summe = 0.0
            vorhanden = False
            for z in zeilen:
                v = zahl(z.get(key))
                if v is not None:
                    summe += v
                    vorhanden = True
            if vorhanden:
                teile.append(f"{titel}: {zahl_text(summe, typ)}")
        return "  ·  ".join(teile)

    def _sortieren(self, zeilen):
        regeln = [r for r in (self.defn.get("sortierung") or [])
                  if isinstance(r, dict) and r.get("key")]
        if not regeln:
            return zeilen
        kopie = list(zeilen)
        # von hinten nach vorn: stabile Sortierung, letzte Regel zuerst
        for r in reversed(regeln):
            key = r.get("key")
            desc = r.get("richtung") == "desc"

            def feld(z, k=key):
                wert = z.get(k)
                if isinstance(wert, (int, float)) \
                        and not isinstance(wert, bool):
                    return (0, float(wert), "")
                return (1, 0.0,
                        str(wert if wert is not None else "").lower())
            kopie.sort(key=feld, reverse=desc)
        return kopie

    def _sortier_indikator_setzen(self, t, spalten):
        regeln = [r for r in (self.defn.get("sortierung") or [])
                  if isinstance(r, dict) and r.get("key")]
        if not regeln:
            return
        schluessel = [s[0] for s in spalten]
        if regeln[0].get("key") not in schluessel:
            return
        idx = schluessel.index(regeln[0]["key"])
        richtung = Qt.DescendingOrder \
            if regeln[0].get("richtung") == "desc" else Qt.AscendingOrder
        header = t.horizontalHeader()
        header.blockSignals(True)
        header.setSortIndicator(idx, richtung)
        header.blockSignals(False)

    def _fehler_zeigen(self, text):
        vorhanden = bool(text)
        self.fehler_band.setVisible(vorhanden)
        self.fehler_band.setText(text or "")
        if text and self.app is not None:
            try:
                self.app.statusBar().showMessage(
                    "Layout-Seite: " + text.splitlines()[0], 10000)
            except Exception:                  # noqa: BLE001
                pass
