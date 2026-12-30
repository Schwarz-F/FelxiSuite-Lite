"""Kassenverwaltung: Kasse & Abschluss, Sammelgruppen, Kartenterminals,
Wechselgeld-Profile, Kassenbuch & Exporte, Shortcuts (NEU).

Änderungen gegenüber der Alt-Version (kasse.py):
- NEU: Untertab 'Shortcuts' (pos/shortcuts.py) mit Profilverwaltung
- NEU: Z-Bericht weist Trinkgeld (bar/Karte) separat aus, damit
  Soll/Ist-Abgleich trotz Trinkgeld stimmig bleibt
- NEU: Transaktionslog der Terminals zeigt die simulierte Kartenart
"""
import csv
import uuid
from datetime import datetime

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QFont, QColor
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QComboBox, QCheckBox, QGroupBox, QTableWidget, QTableWidgetItem,
    QHeaderView, QDialog, QDialogButtonBox, QMessageBox, QAbstractItemView,
    QTreeWidget, QTreeWidgetItem, QInputDialog, QFormLayout, QFileDialog,
    QTabWidget, QPlainTextEdit, QSplitter,
)

from core.optional_dependencies import excel_bibliothek as _excel_bibliothek

from core import storage as _S
from core.storage import (_load, load_kasse_state,
                          save_kasse_state, load_profile, save_profile,
                          load_gruppen, save_gruppen, load_abschluesse,
                          save_abschluesse)
from core.berechnung import gruppen_summe
from pos.kassenbuch import (load_kassenbuch, kassenbuch_eintrag,
                            kassenbuch_verifizieren, TSESimulation)
from pos.terminal import lade_terminals
from pos.dialoge import ZaehlDialog, STUECKELUNG, ZAHLUNGSARTEN_GRUPPE
from pos.shortcuts import ShortcutsPanel
from ui.sizing import editable_columns, fit_to_screen
from application.sammelgruppen_service import SammelgruppenService
from application.kassenbuch_service import KassenLifecycleService
from application.zahlungs_abgleich_service import ZahlungsAbgleichService
from application.ausgabe_service import AusgabeAuftragService
from application.berechtigungen import FachlicheBerechtigung


# Die Threadobjekte leben bis zur Beendigung ihres reinen GET-Aufrufs.
# So wird ein Qt-Thread nicht beim Schließen der Ansicht zerstört.
_AKTIVE_SUMUP_PRUEFUNGEN = set()


class _SumUpAbgleichThread(QThread):
    fertig = Signal(object)

    def __init__(self, parameter):
        super().__init__()
        self.parameter = parameter

    def run(self):
        try:
            ergebnis = ZahlungsAbgleichService().pruefe_sumup_checkout(
                **self.parameter)
            self.fertig.emit((True, ergebnis))
        except Exception as exc:
            self.fertig.emit((False, str(exc)))


# ---------------------------------------------------------------------------
# Kasse & Abschluss
# ---------------------------------------------------------------------------
def _kv_darf(app, recht):
    session = getattr(app, "session", None)
    return session is None or session.darf(recht)


class AbschlussPanel(QWidget):
    """Kasse & Abschluss: Öffnung, Einlage/Entnahme (mit Stückelung),
    Z-Berichte mit vollständigem Zählprotokoll vorher/nachher."""

    def __init__(self, app):
        super().__init__()
        self.app = app
        v = QVBoxLayout(self)
        from ui.tabellen_seitenlayout import tabellen_seitenrand
        tabellen_seitenrand(v)
        row = QHBoxLayout()
        self.b_open = QPushButton("Kasse öffnen")
        self.b_open.setToolTip(
            "Öffnet die Kasse. Verkaufsort und – bei mehreren verbundenen "
            "Terminals – das Zahlterminal werden im Dialog mit abgefragt "
            "(wie im Tab 'Kasse').")
        self.b_open.clicked.connect(self._oeffnen_aus_toolbar)
        self.b_ein = QPushButton("Einlage")
        self.b_ein.setProperty("class", "secondary")
        self.b_ein.clicked.connect(lambda: self._toolbar_mit_recht("akt_kv_bewegung", lambda: self._bewegung("Einlage")))
        self.b_aus = QPushButton("Entnahme")
        self.b_aus.setProperty("class", "secondary")
        self.b_aus.clicked.connect(lambda: self._toolbar_mit_recht("akt_kv_bewegung", lambda: self._bewegung("Entnahme")))
        self.b_z = QPushButton("Abschluss")
        self.b_z.setProperty("class", "danger")
        self.b_ein.setToolTip("Bargeld mit Stückelung einlegen.")
        self.b_aus.setToolTip("Bargeld mit Stückelung entnehmen.")
        self.b_z.setToolTip("Kassenabschluss mit Z-Bericht.")
        self.b_z.clicked.connect(lambda: self._toolbar_mit_recht("akt_kasse_abschluss", self.kassenabschluss))
        for b in (self.b_open, self.b_ein, self.b_aus, self.b_z):
            row.addWidget(b)
        row.addStretch(1)
        self.b_pdf = QPushButton("Export PDF")
        self.b_xls = QPushButton("Export Excel")
        for knopf, formatname in ((self.b_pdf, "pdf"), (self.b_xls, "xlsx")):
            knopf.setProperty("class", "secondary")
            knopf.clicked.connect(lambda _checked=False, fmt=formatname: self._export(fmt))
            row.addWidget(knopf)
        self.b_druck = QPushButton("Drucken")
        self.b_bondruck = QPushButton("Bon drucken")
        for knopf, als_bon in ((self.b_druck, False), (self.b_bondruck, True)):
            knopf.setProperty("class", "secondary")
            knopf.setEnabled(False)
            knopf.clicked.connect(lambda _checked=False, bon=als_bon: self._bericht_drucken(bon=bon))
            row.addWidget(knopf)
        self._band_eigene_elemente = (self.b_open, self.b_ein, self.b_aus, self.b_z, self.b_pdf, self.b_xls,
                                      self.b_druck, self.b_bondruck)
        v.addLayout(row)
        from pos.kassen_filter import KassenFilter
        self.filter = KassenFilter("Z-Berichte suchen …", self)
        v.addWidget(self.filter)
        self.filter.geaendert.connect(self._berichte_laden)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(10)
        kurz = ["Nr.", "Datum", "Geöffnet", "Soll", "Ist", "Diff.", "Bar", "Karte", "Trinkg.", "Bons"]
        lang = ["Z-Bericht-Nr.", "Datum und Uhrzeit des Abschlusses", "Kasse geöffnet",
                "Sollbestand", "Istbestand", "Differenz", "Barumsatz", "Kartenumsatz",
                "Trinkgeld bar und Karte", "Anzahl Bons"]
        self.tree.setHeaderLabels(kurz)
        for spalte, hilfe in enumerate(lang):
            self.tree.headerItem().setToolTip(spalte, hilfe)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSortingEnabled(True)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tree.header().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.tree.header().setMinimumSectionSize(12)
        self.tree.header().setStretchLastSection(False)
        self.tree.viewport().installEventFilter(self)
        self._split = QSplitter(Qt.Horizontal)
        self._split.addWidget(self.tree)
        self._bericht_detail = QPlainTextEdit()
        self._bericht_detail.setAccessibleName("Gewählter Z-Bericht")
        self._bericht_detail.setReadOnly(True)
        self._split.addWidget(self._bericht_detail)
        from ui.stammdaten_splitview import splitter_absichern, installiere_detailfenster
        splitter_absichern(self._split)
        self._bericht_manager = installiere_detailfenster(
            self._split, self.tree, self._bericht_detail, titel="Z-Bericht",
            can_edit=lambda: bool(self.tree.selectedItems()))
        self._bericht_manager.set_detail_requested(False)
        self.tree.itemSelectionChanged.connect(self._bericht_auswahl)
        v.addWidget(self._split, 1)
        self.refresh()

    def _state(self):
        return load_kasse_state()

    def _verkaufsorte_fuer_oeffnung(self):
        """Lagerorte für die Öffnungs-Abfrage (Verkaufsort-Pflichtfeld)."""
        try:
            from warenwirtschaft import load_lagerorte
            return [(o["id"], o["name"]) for o in load_lagerorte()]
        except Exception:
            return None

    def _terminals_fuer_oeffnung(self):
        """Alle Terminals zum Öffnungs-Zeitpunkt verbinden (Simulation
        sofort, echte SumUp-Reader per Cloud-API-Statuscheck) und
        vollständig zurückgeben – der Öffnungs-Dialog zeigt immer eine
        Terminal-Auswahl, inkl. 'Kein Terminal' (Nur-Bar-Kasse).
        """
        from pos.terminal import verbinde_terminals
        try:
            alle = lade_terminals()
        except Exception:
            return []
        verbinde_terminals(alle)
        return alle

    def refresh(self):
        s = self._state()
        status_setzen = getattr(self.app, "set_kassen_status", None)
        if callable(status_setzen):
            status_setzen(bool(s.get("offen")), s.get("geoeffnet_am") or "",
                          s.get("bargeld", 0), bool(s.get("card_only")))
        self.b_open.setEnabled(not s.get("offen") and _kv_darf(self.app, "akt_kv_oeffnen"))
        bargeld = bool(s.get("offen")) and not s.get("card_only") and _kv_darf(self.app, "akt_kv_bewegung")
        self.b_ein.setEnabled(bargeld)
        self.b_aus.setEnabled(bargeld)
        self.b_z.setEnabled(bool(s.get("offen")) and _kv_darf(self.app, "akt_kasse_abschluss"))
        for knopf in (self.b_pdf, self.b_xls):
            knopf.setEnabled(_kv_darf(self.app, "akt_kv_export"))
        self._bericht_data = load_abschluesse()
        self._berichte_laden()

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent, QTimer
        if hasattr(self, "tree") and obj is self.tree.viewport() and event.type() == QEvent.Type.Resize:
            QTimer.singleShot(0, self, self._bericht_spalten)
        return super().eventFilter(obj, event)

    def _bericht_spalten(self):
        breite = self.tree.viewport().width()
        sichtbar = (0, 1, 3, 4, 5, 9) if breite < 700 else range(10)
        gewichte = (5, 17, 15, 8, 8, 8, 9, 9, 8, 6)
        gesamt = sum(gewichte[i] for i in sichtbar)
        rest = breite
        for i in range(10):
            self.tree.setColumnHidden(i, i not in sichtbar)
            if i in sichtbar:
                px = rest if i == 9 else (breite * gewichte[i]) // gesamt
                self.tree.setColumnWidth(i, max(12, px))
                rest -= px

    def _berichte_laden(self):
        vorher = self.tree.currentItem()
        nr = vorher.text(0) if vorher is not None and vorher.isSelected() else None
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        passt = self.filter.matcher()
        self._gefilterte_berichte = [a for a in self._bericht_data if passt(str(a), a.get("zeit"))]
        for a in reversed(self._gefilterte_berichte):
            tg = a.get("trinkgeld_bar", 0) + a.get("trinkgeld_karte", 0)
            node = QTreeWidgetItem([
                str(a.get("nr", "")), a.get("zeit", ""),
                a.get("geoeffnet_am", "") or "",
                f"{a.get('soll', 0):.2f}", f"{a.get('ist', 0):.2f}",
                f"{a.get('differenz', 0):+.2f}",
                f"{a.get('bar_umsatz', 0):.2f}",
                f"{a.get('karten_umsatz', 0):.2f}",
                f"{tg:.2f}",
                str(a.get("anzahl_bons", 0))])
            if abs(a.get("differenz", 0)) > 0.005:
                node.setForeground(5, QColor("#e05c5c"))
            for spalte in range(10):
                node.setToolTip(spalte, node.text(spalte))
            node.setData(0, Qt.UserRole, a)
            self.tree.addTopLevelItem(node)
            if nr is not None and node.text(0) == nr:
                self.tree.setCurrentItem(node)
        self.tree.setSortingEnabled(True)
        self._bericht_spalten()

    def _toolbar_mit_recht(self, recht, aktion):
        if _kv_darf(self.app, recht):
            return aktion()

    def _oeffnen_aus_toolbar(self):
        if _kv_darf(self.app, "akt_kv_oeffnen"):
            self.kasse_oeffnen(verkaufsorte=self._verkaufsorte_fuer_oeffnung(),
                               terminals=self._terminals_fuer_oeffnung())

    def kasse_oeffnen(self, verkaufsorte=None, terminals=None):
        """Kasse öffnen.

        verkaufsorte/terminals können von der Kasse
        (KasseTab._kasse_oeffnen) übergeben werden; ohne Übergabe
        (z. B. Kassenverwaltung/Ribbon) werden sie automatisch geladen,
        alle Terminals werden verbunden (inkl. echter SumUp-Reader).
        Der Öffnungs-Dialog fragt Verkaufsort und Zahlterminal ab
        (inkl. 'Kein Terminal' für die Nur-Bar-Kasse).
        """
        service = KassenLifecycleService()
        erwartet = service.snapshot()
        if erwartet[1].get("offen"):
            return QMessageBox.warning(self, "Kasse öffnen", "Kasse ist bereits geöffnet.")
        if verkaufsorte is None:
            verkaufsorte = self._verkaufsorte_fuer_oeffnung()
        if terminals is None:
            terminals = self._terminals_fuer_oeffnung()
        dlg = ZaehlDialog("Kasse öffnen – Anfangsbestand zählen", self,
                          mit_profilen=True, card_only_option=True,
                          verkaufsorte=verkaufsorte, terminals=terminals)
        if dlg.exec() != QDialog.Accepted:
            return
        state = {"offen": True, "card_only": dlg.card_only,
                 "bargeld": 0.0 if dlg.card_only else dlg.summe,
                 "geoeffnet_am": datetime.now().strftime("%d.%m.%Y %H:%M"),
                 "oeffnung_zaehlung": dict(dlg.zaehlung),
                 "verkaufsort": dlg.verkaufsort_id,
                 "terminal": (f"{dlg.terminal.name} ({dlg.terminal.modell})"
                              if dlg.terminal else None),
                 "terminal_name": (dlg.terminal.name
                                   if dlg.terminal else None)}
        stk = ", ".join(f"{n}x {l}" for l, n in dlg.zaehlung.items()) \
            or "Card-only"
        info = f"Anfangsbestand: {stk}"
        if dlg.verkaufsort_id:
            ort_name = next((n for oid, n in (verkaufsorte or [])
                             if oid == dlg.verkaufsort_id), "")
            if ort_name:
                info += f" – Verkaufsort: {ort_name}"
        if dlg.terminal:
            info += f" – Terminal: {dlg.terminal.name}"
        try:
            service.oeffnen(erwartet, state, info, dlg.zaehlung)
        except (ValueError, RuntimeError, OSError) as exc:
            return QMessageBox.warning(self, "Kasse öffnen", str(exc))
        self.refresh()
        if getattr(self.app, "kasse_tab", None):
            self.app.kasse_tab.refresh_produkte()

    def _bewegung(self, typ):
        service = KassenLifecycleService()
        erwartet = service.snapshot()
        if not erwartet[1].get("offen") or erwartet[1].get("card_only"):
            return QMessageBox.warning(self, typ, "Bargeldkasse ist nicht geöffnet.")
        dlg = ZaehlDialog(f"{typ} – Stückelung zählen", self,
                          mit_profilen=False)
        if dlg.exec() != QDialog.Accepted or dlg.summe <= 0:
            return
        grund, ok = QInputDialog.getText(self, typ,
                                         "Grund / Vermerk (Pflicht):")
        if not ok or not grund.strip():
            return QMessageBox.warning(
                self, typ,
                "Ohne Grund keine Buchung (GoBD-Nachvollziehbarkeit).")
        try:
            service.bewegung(erwartet, typ, dlg.summe, grund.strip(), dlg.zaehlung)
        except (ValueError, RuntimeError, OSError) as exc:
            return QMessageBox.warning(self, typ, str(exc))
        self.refresh()
        if getattr(self.app, "kasse_tab", None):
            self.app.kasse_tab.refresh_produkte()

    def kassenabschluss(self):
        service = KassenLifecycleService()
        erwartet = service.snapshot()
        state = erwartet[1]
        if not state.get("offen"):
            return QMessageBox.warning(self, "Abschluss", "Kasse ist bereits geschlossen.")
        offene = [g for g in load_gruppen()
                  if g.get("status") == "offen" and g.get("items")]
        if offene and QMessageBox.question(
                self, "Offene Sammelgruppen",
                f"{len(offene)} offene Gruppe(n) mit Posten. "
                "Trotzdem abschließen?",
                QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        soll = state.get("bargeld", 0.0)
        ist_zaehlung = {}
        if state.get("card_only"):
            ist, diff = 0.0, 0.0
        else:
            dlg = ZaehlDialog("Kassenabschluss – Ist-Bestand zählen "
                              "(Zählprotokoll)", self, mit_profilen=False)
            if dlg.exec() != QDialog.Accepted:
                return
            ist = dlg.summe
            diff = round(ist - soll, 2)
            ist_zaehlung = dict(dlg.zaehlung)
        if abs(diff) > 0.005:
            grund, ok = QInputDialog.getText(
                self, "Kassendifferenz",
                f"Differenz {diff:+.2f} EUR – Erläuterung (Pflicht):")
            if not ok or not grund.strip():
                return QMessageBox.warning(
                    self, "Abschluss",
                    "Differenzen müssen erläutert werden.")
            diff_grund = grund.strip()
        else:
            diff_grund = ""
        buch = load_kassenbuch()
        bewegungen, bar_umsatz, karten_umsatz, bons = [], 0.0, 0.0, set()
        # NEU: Trinkgeld separat aufsummieren (bar erhöht das Soll bereits
        # über den Kassenbuch-Saldo; Karte ist rein informativ)
        trinkgeld_bar, trinkgeld_karte = 0.0, 0.0
        for e in reversed(buch):
            if e["typ"] == "Öffnung":
                bewegungen.append(e)
                break
            bewegungen.append(e)
            if e["typ"] == "Verkauf (bar)":
                bar_umsatz += e["betrag"]
            if e["typ"] == "Verkauf (Karte)":
                karten_umsatz += e["betrag"]
            if e["typ"] == "Trinkgeld (bar)":
                trinkgeld_bar += e["betrag"]
            if e["typ"] == "Trinkgeld (Karte)":
                # Betrag steht im Info-Text, Buchungsbetrag ist 0.00
                try:
                    trinkgeld_karte += float(
                        e.get("info", "").split("Trinkgeld ")[1].split(" EUR")[0])
                except (IndexError, ValueError):
                    pass
            if e.get("bon_nr"):
                bons.add(e["bon_nr"])
        bewegungen.reverse()
        bericht = {
            "zeit": datetime.now().strftime("%d.%m.%Y %H:%M"),
            "geoeffnet_am": state.get("geoeffnet_am"),
            "card_only": state.get("card_only", False),
            "soll": round(soll, 2), "ist": round(ist, 2), "differenz": diff,
            "differenz_grund": diff_grund,
            "bar_umsatz": round(bar_umsatz, 2),
            "karten_umsatz": round(karten_umsatz, 2),
            "trinkgeld_bar": round(trinkgeld_bar, 2),          # NEU
            "trinkgeld_karte": round(trinkgeld_karte, 2),      # NEU
            "anzahl_bons": len(bons),
            "oeffnung_zaehlung": state.get("oeffnung_zaehlung", {}),
            "abschluss_zaehlung": ist_zaehlung,
            "bewegungen": bewegungen,
            "tse_seriennummer": TSESimulation.SERIENNUMMER}
        try:
            gespeichert = service.abschliessen(
                erwartet, bericht,
                f"Soll {soll:.2f} / Ist {ist:.2f} / Diff {diff:+.2f} "
                f"{('- ' + diff_grund) if diff_grund else ''}", ist_zaehlung)
            nr = gespeichert["nr"]
        except (ValueError, RuntimeError, OSError) as exc:
            return QMessageBox.warning(self, "Abschluss", str(exc))
        self.refresh()
        if getattr(self.app, "kasse_tab", None):
            self.app.kasse_tab.refresh_produkte()
        # FIX: Das Popup zeigt dieselben Summen wie die Z-Berichts-Liste
        # (Baum/Details/PDF) - früher fehlten Bar-/Kartenumsatz und Bons,
        # bei Card-only-Kassen standen dadurch "nur Nullen" da, obwohl
        # z. B. 176 EUR kartenzahlungslaufe verbucht waren.
        QMessageBox.information(
            self, "Z-Bericht",
            f"Z-Bericht Nr. {nr} erstellt.\n"
            f"Soll {soll:.2f} / Ist {ist:.2f} / Differenz {diff:+.2f} EUR\n"
            f"Barumsatz: {bar_umsatz:.2f} EUR   "
            f"Kartenumsatz: {karten_umsatz:.2f} EUR\n"
            f"Trinkgeld: bar {trinkgeld_bar:.2f} EUR, "
            f"Karte {trinkgeld_karte:.2f} EUR\n"
            f"Bons: {len(bons)}")

    def _selected(self):
        gewaehlte = {i.text(0) for i in self.tree.selectedItems()}
        return [a for a in self._gefilterte_berichte
                if not gewaehlte or str(a.get("nr", "")) in gewaehlte]

    def _bericht_auswahl(self):
        item = self.tree.currentItem()
        if item is None or not item.isSelected():
            auswahl = self.tree.selectedItems()
            item = auswahl[0] if auswahl else None
        bericht = item.data(0, Qt.UserRole) if item else None
        self._bericht_detail.setPlainText(self._bericht_text(bericht) if bericht else "")
        self._bericht_manager.set_detail_requested(bool(bericht))
        erlaubt = self._bericht_druckbar() and _kv_darf(self.app, "akt_kv_export")
        self.b_druck.setEnabled(erlaubt)
        self.b_bondruck.setEnabled(erlaubt)
        refresh = getattr(self.app, "_ribbon_buttons_aktualisieren", None)
        if callable(refresh):
            refresh()


    @staticmethod
    def _bericht_text(a):
        lines = [f"Z-BERICHT Nr. {a.get('nr')}  ({a.get('zeit')})",
                 f"Kasse geöffnet: {a.get('geoeffnet_am')}",
                 f"TSE: {a.get('tse_seriennummer')} (SIMULIERT)", "",
                 "ANFANGSBESTAND (Zählprotokoll):"]
        for l, n in a.get("oeffnung_zaehlung", {}).items():
            lines.append(f"  {n}x {l}")
        lines += ["", "BEWEGUNGEN (chronologisch):"]
        for e in a.get("bewegungen", []):
            stk = ", ".join(f"{n}x {l}"
                            for l, n in e.get("stueckelung", {}).items())
            bon = f" Bon {e['bon_nr']}" if e.get("bon_nr") else ""
            lines.append(f"  {e['zeit']}  {e['typ']:<22} "
                         f"{e['betrag']:+9.2f} EUR  "
                         f"Saldo {e['saldo']:.2f}{bon}  {e.get('info', '')}"
                         + (f"  [{stk}]" if stk else ""))
        lines += ["", "ENDBESTAND (Zählprotokoll):"]
        for l, n in a.get("abschluss_zaehlung", {}).items():
            lines.append(f"  {n}x {l}")
        lines += ["", f"Soll: {a.get('soll', 0):.2f} EUR   "
                      f"Ist: {a.get('ist', 0):.2f} EUR   "
                      f"Differenz: {a.get('differenz', 0):+.2f} EUR"]
        if a.get("differenz_grund"):
            lines.append(f"Differenz-Erläuterung: {a['differenz_grund']}")
        lines.append(f"Barumsatz: {a.get('bar_umsatz', 0):.2f} EUR   "
                     f"Kartenumsatz: {a.get('karten_umsatz', 0):.2f} EUR   "
                     f"Bons: {a.get('anzahl_bons', 0)}")
        # NEU: Trinkgeld-Zeile
        lines.append(f"Trinkgeld bar: {a.get('trinkgeld_bar', 0):.2f} EUR   "
                     f"Trinkgeld Karte: {a.get('trinkgeld_karte', 0):.2f} EUR")
        return "\n".join(lines)

    def _bericht_druckbar(self):
        gewaehlt = self.tree.selectedItems()
        return len(gewaehlt) == 1 and isinstance(gewaehlt[0].data(0, Qt.UserRole), dict)

    def _bericht_drucken(self, *, bon=False):
        # Keine neue Abschlussbuchung/Bonnummer: nur das exakte Archivobjekt.
        if not (_kv_darf(self.app, "akt_kv_export") and self._bericht_druckbar()):
            return False
        snapshot = self.tree.selectedItems()[0].data(0, Qt.UserRole)
        try:
            aktuelle = [a for a in load_abschluesse() if a.get("nr") == snapshot.get("nr")]
            if len(aktuelle) != 1 or aktuelle[0] != snapshot:
                raise ValueError("Der gewählte Z-Bericht ist nicht mehr unverändert verfügbar. Bitte aktualisieren.")
            service = self.app.druck_service
            if bon:
                return service.print_archived_report_bon(self._bericht_text(snapshot))
            from tempfile import TemporaryDirectory
            from pathlib import Path
            with TemporaryDirectory(prefix="felxi-z-bericht-") as temp:
                pfad = str(Path(temp) / "z-bericht.pdf")
                self._bericht_pdf(pfad, [snapshot])
                return service.print_archived_report_pdf(pfad)
        except Exception as exc:
            QMessageBox.warning(self, "Druckfehler", str(exc))
            return False

    @staticmethod
    def _bericht_pdf(path, daten):
        """Derselbe gespeicherte Z-Bericht für Export und A4-Nachdruck."""
        from xml.sax.saxutils import escape
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.units import mm
        from reportlab.lib import colors
        from reportlab.lib.styles import (getSampleStyleSheet,
                                          ParagraphStyle)
        from reportlab.platypus import (SimpleDocTemplate, Table,
                                        TableStyle, Paragraph,
                                        Spacer, PageBreak)
        styles = getSampleStyleSheet()
        mono = ParagraphStyle("M", parent=styles["Normal"],
                              fontName="Courier", fontSize=7.5,
                              leading=9)
        doc = SimpleDocTemplate(path, pagesize=A4,
                                leftMargin=15 * mm,
                                rightMargin=15 * mm,
                                topMargin=15 * mm,
                                bottomMargin=15 * mm)
        el = []
        for a in daten:
            el.append(Paragraph(
                f"Z-Bericht Nr. {a.get('nr')} – {a.get('zeit')}",
                styles["Heading1"]))
            kopf = [["Geöffnet", a.get("geoeffnet_am") or ""],
                    ["Soll / Ist / Differenz",
                     f"{a.get('soll', 0):.2f} / {a.get('ist', 0):.2f} "
                     f"/ {a.get('differenz', 0):+.2f} EUR"],
                    ["Differenz-Erläuterung",
                     a.get("differenz_grund", "") or "-"],
                    ["Barumsatz / Kartenumsatz",
                     f"{a.get('bar_umsatz', 0):.2f} / "
                     f"{a.get('karten_umsatz', 0):.2f} EUR"],
                    ["Trinkgeld (bar / Karte)",              # NEU
                     f"{a.get('trinkgeld_bar', 0):.2f} / "
                     f"{a.get('trinkgeld_karte', 0):.2f} EUR"],
                    ["Anzahl Bons", str(a.get("anzahl_bons", 0))],
                    ["TSE", f"{a.get('tse_seriennummer', '')} "
                            "(SIMULIERT)"],
                    ["Anfangsbestand",
                     ", ".join(f"{n}x {l}" for l, n in
                               a.get("oeffnung_zaehlung", {}).items())
                     or "-"],
                    ["Endbestand",
                     ", ".join(f"{n}x {l}" for l, n in
                               a.get("abschluss_zaehlung", {}).items())
                     or "-"]]
            t = Table(kopf, colWidths=[55 * mm, 120 * mm])
            t.setStyle(TableStyle([
                ("GRID", (0, 0), (-1, -1), 0.3, colors.grey),
                ("FONTSIZE", (0, 0), (-1, -1), 8)]))
            el.append(t)
            el.append(Spacer(1, 4 * mm))
            el.append(Paragraph("Bewegungen:", styles["Heading3"]))
            for e in a.get("bewegungen", []):
                stk = ", ".join(f"{n}x {l}" for l, n in
                                e.get("stueckelung", {}).items())
                el.append(Paragraph(
                    escape(f"{e['zeit']}  {e['typ']}  "
                    f"{e['betrag']:+.2f} EUR  Saldo {e['saldo']:.2f}"
                    + (f"  Bon {e['bon_nr']}" if e.get("bon_nr")
                       else "")
                    + (f"  [{stk}]" if stk else "")
                    + (f"  {e.get('info', '')}" if e.get("info")
                       else "")), mono))
            el.append(PageBreak())
        doc.build(el[:-1] if el else el)

    def _export(self, fmt):
        if not _kv_darf(self.app, "akt_kv_export"):
            return
        daten = self._selected()
        if not daten:
            return QMessageBox.information(self, "Hinweis",
                                           "Keine Z-Berichte vorhanden.")
        path, _ = QFileDialog.getSaveFileName(
            self, "Z-Berichte exportieren",
            f"Z-Berichte_{datetime.now().strftime('%Y%m%d')}.{fmt}",
            f"{fmt.upper()} (*.{fmt})")
        if not path:
            return
        try:
            if fmt == "xlsx":
                if not _excel_bibliothek():
                    return QMessageBox.critical(self, "Fehler",
                                                "openpyxl fehlt.")
                wb = _excel_bibliothek().Workbook()
                ws = wb.active; ws.title = "Z-Berichte"
                ws.append(["Z-Nr", "Zeit", "Geöffnet", "Soll", "Ist",
                           "Differenz", "Diff-Grund", "Barumsatz",
                           "Kartenumsatz", "Trinkgeld bar",
                           "Trinkgeld Karte", "Bons",
                           "Anfangszählung", "Endzählung"])
                for a in daten:
                    ws.append([a.get("nr"), a.get("zeit"),
                               a.get("geoeffnet_am"),
                               a.get("soll"), a.get("ist"),
                               a.get("differenz"),
                               a.get("differenz_grund", ""),
                               a.get("bar_umsatz"), a.get("karten_umsatz"),
                               a.get("trinkgeld_bar", 0),        # NEU
                               a.get("trinkgeld_karte", 0),      # NEU
                               a.get("anzahl_bons"),
                               ", ".join(f"{n}x {l}" for l, n in
                                         a.get("oeffnung_zaehlung", {}).items()),
                               ", ".join(f"{n}x {l}" for l, n in
                                         a.get("abschluss_zaehlung", {}).items())])
                ws2 = wb.create_sheet("Bewegungen")
                ws2.append(["Z-Nr", "Zeit", "Vorgang", "Betrag", "Saldo",
                            "Bon", "Stückelung", "Info"])
                for a in daten:
                    for e in a.get("bewegungen", []):
                        ws2.append([a.get("nr"), e["zeit"], e["typ"],
                                    e["betrag"], e["saldo"],
                                    e.get("bon_nr", ""),
                                    ", ".join(f"{n}x {l}" for l, n in
                                              e.get("stueckelung", {}).items()),
                                    e.get("info", "")])
                wb.save(path)
            else:
                self._bericht_pdf(path, daten)
            QMessageBox.information(self, "Export", f"Exportiert nach:\n{path}")
            self.app._open_file(path)
        except Exception as exc:
            QMessageBox.critical(self, "Fehler", str(exc))


# ---------------------------------------------------------------------------
# Kartenterminals
# ---------------------------------------------------------------------------
class TerminalsPanel(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        v = QVBoxLayout(self)
        from ui.tabellen_seitenlayout import tabellen_seitenrand
        tabellen_seitenrand(v)
        self.e_suche = QLineEdit()
        self.e_suche.setProperty("glasSuchfeld", True)
        self.e_suche.setObjectName("terminalSuche")
        self.e_suche.setAccessibleName("Kartenterminals suchen")
        self.e_suche.setPlaceholderText("Terminal, Modell, Protokoll oder Status suchen …")
        self.e_suche.setClearButtonEnabled(True)
        v.addWidget(self.e_suche)
        self._letztes_terminal = None
        self.tree = QTreeWidget()
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(["Terminal", "Modell", "Protokoll", "Status"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        from ui.responsive_tables import dynamische_spalten
        dynamische_spalten(self.tree, mindestbreite=84)
        self.tree.currentItemChanged.connect(self._terminal_gemerkt)
        self.e_suche.textChanged.connect(self._filter_anwenden)
        v.addWidget(self.tree, 1)
        row = QHBoxLayout()
        self.b_toggle = QPushButton("Verbinden/Trennen")
        self.b_toggle.setToolTip("Echte SumUp-Solo-Reader werden in Einstellungen → SumUp-Terminals gekoppelt. "
                                 "Simulationen sind in der Terminalliste gekennzeichnet.")
        self.e_suche.setToolTip(self.b_toggle.toolTip())
        self.b_toggle.clicked.connect(self._toggle)
        b_log = QPushButton("Transaktionslog")
        b_log.setProperty("class", "secondary")
        b_log.clicked.connect(self._log)
        b_abgleich = QPushButton("Offene Kartenzahlungen prüfen")
        b_abgleich.setProperty("class", "secondary")
        b_abgleich.setToolTip("Nur lokaler Abgleich, keine automatische Erstattung oder zweite Belastung")
        b_abgleich.clicked.connect(self._offene_kartenzahlungen)
        row.addWidget(self.b_toggle)
        row.addWidget(b_log)
        row.addWidget(b_abgleich)
        b_online = QPushButton('SumUp-Checkout online prüfen')
        b_online.setToolTip('Nur vorhandenen Checkout abfragen (GET), keine neue Belastung oder Erstattung')
        b_online.clicked.connect(self._sumup_abgleich_anfragen)
        row.addWidget(b_online)
        row.addStretch()
        self._band_eigene_elemente = (self.b_toggle, b_log, b_abgleich, b_online)
        erlaubte_bedienung = _kv_darf(self.app, "akt_kv_terminals")
        for knopf in self._band_eigene_elemente:
            knopf.setEnabled(erlaubte_bedienung)
        v.addLayout(row)
        self.refresh()

    def refresh(self):
        from pos.terminal import SimuliertesTerminal
        self.tree.clear()
        for t in lade_terminals():
            if t.verbunden:
                status = "verbunden"
            elif getattr(t, "fehler", ""):
                status = f"getrennt ({t.fehler})"
            else:
                status = "getrennt"
            if isinstance(t, SimuliertesTerminal):
                status += " · Simulation"
            texte = [t.name, t.modell, t.protokoll, status]
            node = QTreeWidgetItem(texte)
            for spalte, text in enumerate(texte):
                node.setToolTip(spalte, text)
            node.setForeground(3, QColor("#4caf7d" if t.verbunden
                                         else "#e05c5c"))
            self.tree.addTopLevelItem(node)
        self._filter_anwenden()

    def _terminal_gemerkt(self, item, _vorher):
        if item is not None and not item.isHidden():
            self._letztes_terminal = item.text(0)

    def _filter_anwenden(self, *_):
        suchwoerter = self.e_suche.text().casefold().split()
        auswahl = None
        for index in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(index)
            text = " ".join(item.text(i) for i in range(self.tree.columnCount())).casefold()
            passt = all(wort in text for wort in suchwoerter)
            item.setHidden(not passt)
            if passt and item.text(0) == self._letztes_terminal:
                auswahl = item
        aktuell = self.tree.currentItem()
        if aktuell is not None and aktuell.isHidden():
            self.tree.clearSelection()
            self.tree.setCurrentItem(None)
        if auswahl is not None and self.tree.currentItem() is not auswahl:
            self.tree.setCurrentItem(auswahl)

    def _sel(self):
        sel = [item for item in self.tree.selectedItems() if not item.isHidden()]
        if not sel:
            QMessageBox.information(self, "Hinweis",
                                    "Bitte Terminal auswählen.")
            return None
        return next((t for t in lade_terminals()
                     if t.name == sel[0].text(0)), None)

    def _toggle(self):
        if not _kv_darf(self.app, "akt_kv_terminals"):
            return
        t = self._sel()
        if not t:
            return
        verbunden_vorher = t.verbunden
        t.trennen() if t.verbunden else t.verbinden()
        if (not t.verbunden and not verbunden_vorher
                and getattr(t, "fehler", "")):
            QMessageBox.warning(self, "Terminal", t.fehler)
        self.refresh()
        if getattr(self.app, "kasse_tab", None):
            self.app.kasse_tab._update_status()

    def _offene_kartenzahlungen(self):
        if not _kv_darf(self.app, "akt_kv_terminals"):
            return
        try:
            offen = ZahlungsAbgleichService().offene()
        except Exception as exc:
            QMessageBox.warning(self, "Kartenabgleich", str(exc))
            return
        if not offen:
            QMessageBox.information(self, "Kartenabgleich",
                                    "Keine lokal vorgemerkten offenen Terminalzahlungen.")
            return
        zeilen = [
            f"{e['registriert_utc']}  |  {e['terminal']}  |  "
            f"{e['betrag_cent'] / 100:.2f} EUR  |  "
            f"Bon {e['bon_nr']}  |  Transaktion {e['transaktions_id']}"
            for e in offen
        ]
        QMessageBox.warning(
            self, "Offene Kartenzahlungen – manuell abgleichen",
            "Diese Terminalzahlungen wurden lokal bestätigt, aber noch keinem "
            "erfolgreich verbuchten POS-Beleg zugeordnet. Bitte beim "
            "Zahlungsanbieter und anhand der Belege prüfen, bevor erneut "
            "kassiert oder erstattet wird. Keine automatische Aktion.\n\n"
            + "\n".join(zeilen[:40])
            + (f"\n... weitere {len(zeilen)-40} Einträge" if len(zeilen)>40 else ""))

    def _sumup_abgleich_anfragen(self):
        """Bewusster manueller GET-Abgleich. Nie einen Zahlungsvorgang starten."""
        try:
            FachlicheBerechtigung(getattr(self.app, 'session', None)).erfordern(
                'akt_kv_terminals')
            offene = ZahlungsAbgleichService().offene()
            if not offene:
                return QMessageBox.information(self, 'SumUp-Abgleich',
                                                'Keine offenen lokalen Zahlungen.')
            from core import sumup
            cfg = sumup.load_konfig()
            if sumup.konfig_fehler(cfg):
                raise ValueError(sumup.konfig_fehler(cfg))
            items = [f"{x['terminal']} – {x['transaktions_id']} – "
                     f"{x['betrag_cent'] / 100:.2f} EUR – Bon {x['bon_nr']}"
                     for x in offene]
            auswahl, ok = QInputDialog.getItem(
                self, 'SumUp-Abgleich', 'Offene lokale Kartenzahlung:', items, 0, False)
            if not ok:
                return
            beleg = offene[items.index(auswahl)]
            readers = [(r.get('name') or r.get('reader_id') or 'Reader',
                        str(r.get('reader_id') or '')) for r in cfg['readers']
                       if r.get('reader_id')]
            if not readers:
                raise ValueError('Kein SumUp-Reader mit ID konfiguriert')
            reader_name, ok = QInputDialog.getItem(
                self, 'SumUp-Abgleich', 'SumUp-Reader:',
                [r[0] for r in readers], 0, False)
            if not ok:
                return
            reader_id = readers[[r[0] for r in readers].index(reader_name)][1]
            checkout_id, ok = QInputDialog.getText(
                self, 'SumUp-Abgleich',
                'Checkout-ID aus SumUp (nicht einfach die Trace-ID übernehmen):')
            if not ok or not checkout_id.strip():
                return
            parameter = {
                'transaktions_id': beleg['transaktions_id'],
                'terminal': beleg['terminal'], 'reader_id': reader_id,
                'checkout_id': checkout_id.strip(),
            }
            thread = _SumUpAbgleichThread(parameter)
            _AKTIVE_SUMUP_PRUEFUNGEN.add(thread)
            thread.fertig.connect(self._sumup_abgleich_fertig)
            thread.finished.connect(lambda t=thread: _AKTIVE_SUMUP_PRUEFUNGEN.discard(t))
            thread.finished.connect(thread.deleteLater)
            thread.start()
        except Exception as exc:
            QMessageBox.warning(self, 'SumUp-Abgleich', str(exc))

    def _sumup_abgleich_fertig(self, ergebnis):
        erfolg, daten = ergebnis
        if not erfolg:
            QMessageBox.warning(self, 'SumUp-Abgleich',
                                f'Abgleich nicht möglich: {daten}')
            return
        pruefung = daten['provider_pruefungen'][-1]
        QMessageBox.information(
            self, 'SumUp-Checkout geprüft',
            f"Anbieterstatus: {pruefung['provider_status']}\n"
            f"Checkout-ID: {pruefung['checkout_id']}\n"
            f"Lokaler Status: {daten['status']}\n\n"
            'Es wurde KEINE Zahlung ausgelöst, KEIN Beleg automatisch '
            'verbucht und KEINE Erstattung durchgeführt. '
            'Abweichungen bitte weiterhin manuell abstimmen.')

    def _log(self):
        if not _kv_darf(self.app, "akt_kv_terminals"):
            return
        t = self._sel()
        if not t:
            return
        if not t.transaktionen:
            return QMessageBox.information(
                self, "Log", f"{t.name}: keine Transaktionen.")
        # NEU: Kartenart im Log anzeigen
        lines = [f"{tx['zeit']}  {tx['betrag']:.2f} EUR  {tx['status']}  "
                 f"{tx.get('kartenart', '-'):<18} {tx['id']}"
                 for tx in t.transaktionen[-30:]]
        QMessageBox.information(self, f"Transaktionslog – {t.name}",
                                "\n".join(lines))


# ---------------------------------------------------------------------------
# Wechselgeld-Profile
# ---------------------------------------------------------------------------
class ProfilePanel(QWidget):
    zustand_geaendert = Signal()

    def __init__(self, app):
        super().__init__()
        self.app = app
        self._updating = False
        self._geladen = ()
        v = QVBoxLayout(self)
        from ui.tabellen_seitenlayout import tabellen_seitenrand
        tabellen_seitenrand(v)
        row = QHBoxLayout()
        auswahl_label = QLabel("Profil:")
        row.addWidget(auswahl_label)
        self.combo = QComboBox()
        self.combo.setPlaceholderText("Kein Profil")
        self.combo.setToolTip("Zuerst ein neues Wechselgeld-Profil anlegen oder ein vorhandenes wählen.")
        self.combo.currentTextChanged.connect(self._load)
        row.addWidget(self.combo)
        band_elemente = [auswahl_label, self.combo]
        for text, slot, cls in (("Neu", self._neu, "secondary"),
                                ("Speichern", self._speichern, None),
                                ("Löschen", self._loeschen, "danger")):
            b = QPushButton(text)
            if cls:
                b.setProperty("class", cls)
            b.setEnabled(self._may_write())
            b.clicked.connect(slot)
            if slot == self._speichern:
                self.b_speichern = b
            elif slot == self._loeschen:
                self.b_loeschen = b
            else:
                self.b_neu = b
            row.addWidget(b)
            band_elemente.append(b)
        row.addStretch()
        self.lbl = QLabel("Summe: 0.00 EUR")
        f = QFont(); f.setBold(True)
        self.lbl.setFont(f)
        self._band_eigene_elemente = tuple(band_elemente)
        v.addLayout(row)
        self.table = QTableWidget(len(STUECKELUNG), 2)
        self.table.setHorizontalHeaderLabels(["Stückelung", "Anzahl"])
        self.table.verticalHeader().hide()
        editable_columns(self.table)
        for i, (label, _w) in enumerate(STUECKELUNG):
            it = QTableWidgetItem(label)
            it.setFlags(it.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(i, 0, it)
            self.table.setItem(i, 1, QTableWidgetItem("0"))
        self.table.itemChanged.connect(self._calc)
        v.addWidget(self.table, 1)
        footer = QHBoxLayout()
        footer.addStretch(1)
        footer.addWidget(self.lbl)
        v.addLayout(footer)
        self.refresh()

    def _may_write(self):
        return _kv_darf(self.app, "akt_kv_profile")

    def _calc(self, *_):
        if self._updating:
            return
        total = 0.0
        for i, (_l, w) in enumerate(STUECKELUNG):
            try:
                total += int(self.table.item(i, 1).text() or 0) * w
            except (ValueError, AttributeError):
                pass
        from core.format_de import fmt_eur
        self.lbl.setText("Summe: " + fmt_eur(total))
        self.b_speichern.setEnabled(self.speicherbar())
        self.b_loeschen.setEnabled(bool(self.combo.currentText()) and _kv_darf(self.app, "akt_kv_profile"))
        self.zustand_geaendert.emit()

    def _werte(self):
        return tuple(self.table.item(i, 1).text().strip() for i in range(len(STUECKELUNG)))

    def speicherbar(self):
        return bool(self.combo.currentText()) and _kv_darf(self.app, "akt_kv_profile") and (
            self._werte() != self._geladen)

    def _load(self, name):
        p = load_profile().get(name, {})
        self._updating = True
        bearbeitbar = bool(name) and _kv_darf(self.app, "akt_kv_profile")
        for i, (label, _w) in enumerate(STUECKELUNG):
            item = self.table.item(i, 1)
            item.setText(str(p.get(label, 0)))
            if bearbeitbar:
                item.setFlags(item.flags() | Qt.ItemIsEditable)
            else:
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
        self._geladen = self._werte()
        self._updating = False
        self._calc()

    def _neu(self):
        if not _kv_darf(self.app, "akt_kv_profile"):
            return
        name, ok = QInputDialog.getText(self, "Neues Profil", "Name:")
        if ok and name.strip():
            p = load_profile()
            if any(profil.casefold() == name.strip().casefold() for profil in p):
                return QMessageBox.warning(self, "Neues Profil", "Dieser Profilname ist bereits vergeben.")
            p[name.strip()] = {}
            save_profile(p)
            self.refresh()
            self.combo.setCurrentText(name.strip())

    def _speichern(self):
        if not self.speicherbar():
            return
        name = self.combo.currentText()
        if not name:
            return
        daten = {}
        for i, (label, _w) in enumerate(STUECKELUNG):
            try:
                n = int(self.table.item(i, 1).text() or 0)
            except (ValueError, AttributeError):
                return QMessageBox.warning(self, "Wechselgeld", "Bitte ganze Stückzahlen eingeben.")
            if n < 0:
                return QMessageBox.warning(self, "Wechselgeld", "Stückzahlen dürfen nicht negativ sein.")
            if n:
                daten[label] = n
        p = load_profile()
        if name not in p:
            return QMessageBox.warning(self, "Wechselgeld", "Das gewählte Profil ist nicht mehr vorhanden.")
        p[name] = daten
        save_profile(p)
        self._load(name)
        QMessageBox.information(self, "Profil", f"'{name}' gespeichert.")

    def _loeschen(self):
        if not _kv_darf(self.app, "akt_kv_profile"):
            return
        name = self.combo.currentText()
        if name and QMessageBox.question(
                self, "Löschen",
                f"Profil '{name}' löschen?") == QMessageBox.Yes:
            p = load_profile()
            p.pop(name, None)
            save_profile(p)
            self.refresh()

    def refresh(self):
        cur = self.combo.currentText()
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItems(sorted(load_profile().keys()))
        self.combo.blockSignals(False)
        if cur and self.combo.findText(cur) >= 0:
            self.combo.setCurrentText(cur)
        self._load(self.combo.currentText())


# ---------------------------------------------------------------------------
# Kassenbuch & Exporte
# ---------------------------------------------------------------------------
class KassenbuchPanel(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        v = QVBoxLayout(self)
        from ui.tabellen_seitenlayout import tabellen_seitenrand
        tabellen_seitenrand(v)
        row = QHBoxLayout()
        band_elemente = []
        for text, hilfe, handler in (
            ("Integrität", "GoBD-Integrität der Hash-Kette prüfen. Korrekturen erfolgen durch Gegenbuchung.", self._verify),
            ("Offene Ausgaben", "Ungeklärte Bon- und PDF-Ausgaben anzeigen; nichts erneut ausgeben.", self._ausgabestatus),
            ("Ausgabe klären", "Nach Kontrolle als geklärt markieren; kein erneuter Druck.", self._ausgabe_pruefen),
        ):
            button = QPushButton(text)
            button.setProperty("class", "secondary")
            button.setToolTip(hilfe)
            if text == "Integrität":
                button.setEnabled(_kv_darf(self.app, "akt_kv_export"))
            button.clicked.connect(handler)
            row.addWidget(button)
            band_elemente.append(button)
        row.addStretch(1)
        for text, handler in (("Export Excel", lambda: self._export("xlsx")),
                              ("Export CSV", lambda: self._export("csv")),
                              ("DSFinV-K-Export", self._export_dsfinvk)):
            button = QPushButton(text)
            button.setProperty("class", "secondary")
            button.setToolTip(text if text != "DSFinV-K-Export" else "DSFinV-K-orientierten Export erstellen.")
            button.setEnabled(_kv_darf(self.app, "akt_kv_export"))
            button.clicked.connect(handler)
            row.addWidget(button)
            band_elemente.append(button)
        self._band_eigene_elemente = tuple(band_elemente)
        v.addLayout(row)
        from pos.kassen_filter import KassenFilter
        self.vorgangsfilter = QComboBox(self)
        self.vorgangsfilter.setProperty("glasSuchfeld", True)
        self.vorgangsfilter.setAccessibleName("Vorgang")
        self.vorgangsfilter.setToolTip("Nach Vorgang filtern")
        self.vorgangsfilter.addItem("Alle Vorgänge", "")
        self.vorgangsfilter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.vorgangsfilter.setMinimumContentsLength(14)
        self.kassenfilter = KassenFilter(platzhalter="Buchung, Bon oder Vermerk suchen",
                                         zusatz=self.vorgangsfilter)
        v.addWidget(self.kassenfilter)
        self.filterstatus = QLabel(self)
        self.filterstatus.setWordWrap(True)
        self.filterstatus.hide()
        v.addWidget(self.filterstatus)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(7)
        self.tree.setHeaderLabels(["Lfd.Nr", "Zeit", "Vorgang", "Betrag",
                                   "Saldo", "Bon", "Vermerk / Stückelung"])
        self.tree.setAlternatingRowColors(True)
        editable_columns(self.tree)
        v.addWidget(self.tree, 1)
        self._buch = []
        self.kassenfilter.geaendert.connect(self._buch_filtern)
        self.vorgangsfilter.currentIndexChanged.connect(self._buch_filtern)
        self.refresh()

    def refresh(self):
        self._buch = load_kassenbuch()
        vorher = self.vorgangsfilter.currentData()
        from PySide6.QtCore import QSignalBlocker
        with QSignalBlocker(self.vorgangsfilter):
            self.vorgangsfilter.clear()
            self.vorgangsfilter.addItem("Alle Vorgänge", "")
            vorgaenge = {str(e["typ"]) for e in self._buch if e.get("typ")}
            for vorgang in sorted(vorgaenge, key=str.casefold):
                self.vorgangsfilter.addItem(vorgang, vorgang)
            self.vorgangsfilter.setCurrentIndex(max(0, self.vorgangsfilter.findData(vorher)))
        self._buch_filtern()

    @staticmethod
    def _buchung_spalten(e):
        stk = ", ".join(f"{n}x {l}" for l, n in e.get("stueckelung", {}).items())
        info = str(e.get("info") or "") + (f"  [{stk}]" if stk else "")
        return [str(e.get("lfd_nr", "")), e["zeit"], e["typ"],
                f"{e['betrag']:+.2f} EUR", f"{e['saldo']:.2f} EUR",
                str(e.get("bon_nr") or ""), info]

    def _buch_filtern(self, *_):
        vorgang = self.vorgangsfilter.currentData()
        # Der Filter sucht im gesamten geladenen Kassenbuch. Erst die Anzeige
        # wird begrenzt; Integrität und Exporte verwenden weiterhin alle Daten.
        if not (vorgang or self.kassenfilter.aktiv()):
            anzahl = len(self._buch)
            treffer = [(e, self._buchung_spalten(e)) for e in reversed(self._buch[-400:])]
        else:
            passt = self.kassenfilter.matcher()
            treffer = []
            anzahl = 0
            passt = self.kassenfilter.matcher()
            for e in reversed(self._buch):
                if vorgang and e["typ"] != vorgang:
                    continue
                spalten = self._buchung_spalten(e)
                if not passt(" ".join(spalten), e["zeit"]):
                    continue
                anzahl += 1
                if len(treffer) < 400:
                    treffer.append((e, spalten))
        status = ""
        if anzahl > len(treffer):
            status = f"{len(treffer)} von {anzahl} Buchungen angezeigt."
        elif not treffer:
            status = ("Keine Buchungen für diese Filter."
                      if self._buch else "Das Kassenbuch ist leer.")
        self.filterstatus.setText(status)
        self.filterstatus.setVisible(bool(status))
        self.tree.clear()
        for e, spalten in treffer:
            node = QTreeWidgetItem(spalten)
            if e["betrag"] < 0:
                node.setForeground(3, QColor("#e05c5c"))
            elif e["betrag"] > 0:
                node.setForeground(3, QColor("#4caf7d"))
            self.tree.addTopLevelItem(node)

    def _ausgabestatus(self):
        if not _kv_darf(self.app, "akt_kv_export"):
            return
        try:
            auftraege = AusgabeAuftragService().ungeklärt()
        except Exception as exc:
            QMessageBox.warning(self, "Ausgabestatus", str(exc))
            return
        if not auftraege:
            QMessageBox.information(self, "Ausgabestatus", "Keine ungeklärten Ausgaben.")
            return
        zeilen = [
            f"{a['rechnungsnummer']} | {a['art']} | {a['status']}"
            + (f" | {a['fehler']}" if a.get('fehler') else '')
            for a in auftraege[-40:]
        ]
        QMessageBox.warning(
            self, "Ungeklärte POS-Ausgaben",
            "Diese Belege wurden bereits gebucht. Druck/PDF bitte anhand "
            "des gespeicherten Belegs kontrollieren, bevor manuell erneut "
            "ausgegeben wird. Keine automatische Wiederholung.\n\n"
            + "\n".join(zeilen))

    def _ausgabe_pruefen(self):
        try:
            FachlicheBerechtigung(getattr(self.app, 'session', None)).erfordern(
                'akt_kv_export')
            service = AusgabeAuftragService()
            offene = service.ungeklärt()
            if not offene:
                return QMessageBox.information(self, 'Ausgabeprüfung',
                                                'Keine ungeklärten Ausgabeaufträge.')
            texte = [f"{e['rechnungsnummer']} / {e['art']} / {e['status']} "
                     f"({e['id'][:8]})" for e in offene]
            auswahl, ok = QInputDialog.getItem(
                self, 'Ausgabeprüfung', 'Kontrollierter Beleg:',
                texte, 0, False)
            if not ok:
                return
            auftrag = offene[texte.index(auswahl)]
            notiz, ok = QInputDialog.getText(
                self, 'Ausgabeprüfung',
                'Prüfergebnis (Drucker/gespeicherter Beleg):')
            if not ok or not notiz.strip():
                return
            if QMessageBox.question(
                self, 'Ausgabeprüfung',
                'Ausgabe ohne erneuten Druck nur als manuell geklärt markieren?',
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            session = getattr(self.app, 'session', None)
            service.manuelle_pruefung(
                auftrag['id'], benutzer=getattr(session, 'login', 'System'),
                bemerkung=notiz, als_geklaert=True)
            QMessageBox.information(self, 'Ausgabeprüfung',
                                    'Prüfvermerk gespeichert. Kein Nachdruck ausgelöst.')
        except Exception as exc:
            QMessageBox.warning(self, 'Ausgabeprüfung', str(exc))

    def _verify(self):
        if not _kv_darf(self.app, "akt_kv_export"):
            return
        result = kassenbuch_verifizieren()
        ok, nr = result[0], result[1]
        migriert = result[2] if len(result) > 2 else 0
        if ok:
            zusatz = (f"\n\nHinweis: {migriert} Alt-Einträge wurden "
                      "nachträglich in die Hash-Kette aufgenommen "
                      "(Migration)." if migriert else "")
            QMessageBox.information(self, "Integrität",
                                    "Hash-Kette intakt – keine Manipulation "
                                    "feststellbar." + zusatz)
        else:
            QMessageBox.critical(self, "Integrität verletzt!",
                                 f"Hash-Kette ab Eintrag Nr. {nr} ungültig – "
                                 "Daten wurden nachträglich verändert!")

    def _export(self, fmt):
        if not _kv_darf(self.app, "akt_kv_export"):
            return
        buch = load_kassenbuch()
        if not buch:
            return QMessageBox.information(self, "Hinweis",
                                           "Kassenbuch ist leer.")
        path, _ = QFileDialog.getSaveFileName(
            self, "Kassenbuch exportieren",
            f"Kassenbuch_{datetime.now().strftime('%Y%m%d')}.{fmt}",
            f"{fmt.upper()} (*.{fmt})")
        if not path:
            return
        header = ["LfdNr", "Zeit", "Vorgang", "Betrag", "Saldo", "Bon",
                  "Vermerk", "Stückelung", "Hash"]
        rows = [[e.get("lfd_nr"), e["zeit"], e["typ"], e["betrag"],
                 e["saldo"], e.get("bon_nr", ""), e.get("info", ""),
                 ", ".join(f"{n}x {l}"
                           for l, n in e.get("stueckelung", {}).items()),
                 e.get("hash", "")] for e in buch]
        try:
            if fmt == "xlsx":
                if not _excel_bibliothek():
                    return QMessageBox.critical(self, "Fehler",
                                                "openpyxl fehlt.")
                wb = _excel_bibliothek().Workbook()
                ws = wb.active; ws.title = "Kassenbuch"
                ws.append(header)
                for r in rows:
                    ws.append(r)
                wb.save(path)
            else:
                with open(path, "w", encoding="utf-8", newline="") as f:
                    w = csv.writer(f)
                    w.writerow(header)
                    w.writerows(rows)
            QMessageBox.information(self, "Export", f"Exportiert:\n{path}")
        except Exception as exc:
            QMessageBox.critical(self, "Fehler", str(exc))

    def _export_dsfinvk(self):
        if not _kv_darf(self.app, "akt_kv_export"):
            return
        recs = [r for r in self.app.belege_records if r.get("kasse")]
        if not recs:
            return QMessageBox.information(self, "Hinweis",
                                           "Keine Kassenbelege vorhanden.")
        path, _ = QFileDialog.getSaveFileName(
            self, "DSFinV-K-orientierter Export",
            f"DSFinVK_Bonpos_{datetime.now().strftime('%Y%m%d')}.csv",
            "CSV (*.csv)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8", newline="") as f:
                w = csv.writer(f, delimiter=";")
                w.writerow(["BON_NR", "BON_TYP", "BELEG_NR", "DATUM",
                            "ZEITPUNKT", "ZAHLART", "KARTENART",   # NEU
                            "TRINKGELD",                            # NEU
                            "POS_ZEILE", "ARTIKEL", "MENGE",
                            "EINZELPREIS_BRUTTO", "UST_SATZ", "POS_BRUTTO",
                            "BON_BRUTTO", "TSE_SERIENNR",
                            "TSE_SIG_ZAEHLER", "TSE_SIGNATUR"])
                for r in recs:
                    k = r["kasse"]
                    tse = k.get("tse", {})
                    kartenart = (k.get("kartendaten") or {}).get("kartenart", "")
                    for i, it in enumerate(r.get("items", []), 1):
                        w.writerow([k.get("bon_nr", ""), "Beleg",
                                    r.get("rechnungsnummer", ""),
                                    r.get("datum", ""),
                                    k.get("zeitpunkt", ""),
                                    k.get("zahlart", ""),
                                    kartenart,
                                    f"{k.get('trinkgeld', 0):.2f}",
                                    i, it["name"], it["menge"],
                                    f"{it['preis']:.2f}",
                                    f"{it['mwst']:.0f}",
                                    f"{it['menge'] * it['preis']:.2f}",
                                    f"{r.get('gesamtbetrag', 0):.2f}",
                                    tse.get("tse_seriennummer", ""),
                                    tse.get("signatur_zaehler", ""),
                                    tse.get("signatur", "")])
            QMessageBox.information(
                self, "Export",
                f"DSFinV-K-orientierter Export erstellt:\n{path}\n\n"
                "Hinweis: Vollständige DSFinV-K-Konformität erfordert das "
                "amtliche Taxonomie-Schema und eine zertifizierte TSE.")
        except Exception as exc:
            QMessageBox.critical(self, "Fehler", str(exc))


# ---------------------------------------------------------------------------
# Sammelgruppen
# ---------------------------------------------------------------------------
class SammelgruppenPanel(QWidget):
    """Sammelgruppen als Untertab der Kassenverwaltung."""

    def __init__(self, app):
        super().__init__()
        self.app = app
        v = QVBoxLayout(self)
        from ui.tabellen_seitenlayout import tabellen_seitenrand
        from ui.stammdaten_splitview import splitter_absichern, installiere_detailfenster
        from ui.responsive_tables import dynamische_spalten
        from ui.context_menu import attach_keyboard_navigation, attach_standard_context_menu
        from ui.shell import svg_icon
        from ui.ribbon import ICONS
        from PySide6.QtWidgets import QToolButton
        tabellen_seitenrand(v)
        self._gruppen = {}
        row = QHBoxLayout()
        self._aktionen = []
        for titel, icon, slot, css in (
                ("Neue Gruppe", "plus", self._neu, None),
                ("Aktualisieren", "refresh", self.refresh, "secondary"),
                ("Kunde/Zahlung ändern", "edit", self._aendern, "secondary"),
                ("Abrechnen", "euro", self._abrechnen, "secondary"),
                ("Löschen", "trash", self._loeschen, "danger")):
            button = QToolButton(self)
            button.setText(titel)
            button.setToolTip(titel)
            button.setAccessibleName(titel)
            button.setIcon(svg_icon(ICONS[icon]))
            if css:
                button.setProperty("class", css)
            button.clicked.connect(slot)
            row.addWidget(button)
            self._aktionen.append(button)
        row.addStretch()
        self.lbl = QLabel("")
        f = QFont(); f.setBold(True)
        self.lbl.setFont(f)
        v.addLayout(row)
        self.gruppen_suche = QLineEdit(self)
        self.gruppen_suche.setProperty("glasSuchfeld", True)
        self.gruppen_suche.setPlaceholderText("Gruppe, Kunde, Zahlung oder Status suchen …")
        self.gruppen_suche.setAccessibleName("Sammelgruppen durchsuchen")
        self.gruppen_suche.setClearButtonEnabled(True)
        suche_zeile = QHBoxLayout()
        suche_zeile.addWidget(self.gruppen_suche, 1)
        self.lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        suche_zeile.addWidget(self.lbl)
        v.addLayout(suche_zeile)
        self._split = QSplitter(Qt.Horizontal)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(8)
        self.tree.setHeaderLabels(["Gruppe", "Kunde", "Zahlung", "Permanent",
                                   "Erstellt", "Status", "Posten", "Summe"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        editable_columns(self.tree)
        dynamische_spalten(self.tree)
        self._split.addWidget(self.tree)

        # Die Positionstabelle ist selbst die rechte Split-Seite. Damit
        # gilt der gemeinsame Rahmen statt eines Rahmens in einem Rahmen.
        self.posten = self.detail = QTreeWidget()
        self.posten.setColumnCount(4)
        self.posten.setHeaderLabels(["Position", "Menge", "Einzelpreis", "Summe"])
        self.posten.setRootIsDecorated(False)
        self.posten.setAlternatingRowColors(True)
        self.posten.setAccessibleName("Posten der ausgewählten Sammelgruppe")
        editable_columns(self.posten)
        kopf = self.posten.header()
        kopf.setStretchLastSection(False)
        kopf.setSectionResizeMode(0, QHeaderView.Stretch)
        for spalte in range(1, 4):
            kopf.setSectionResizeMode(spalte, QHeaderView.ResizeToContents)
        self._split.addWidget(self.detail)
        splitter_absichern(self._split)
        self.detail_manager = installiere_detailfenster(
            self._split, self.tree, self.detail, titel="Sammelgruppe",
            can_edit=lambda: self._sel_id(quiet=True) is not None)
        self.detail_manager.set_detail_requested(False)
        self.tree.itemSelectionChanged.connect(self._details)
        self.tree.viewport().installEventFilter(self)
        attach_keyboard_navigation(self.tree, on_open=self._details_oeffnen)
        attach_standard_context_menu(self.tree)
        v.addWidget(self._split, 1)
        self.gruppen_suche.textChanged.connect(self._liste_anzeigen)
        self._details()
        self._aktionen_kompakt()

    def eventFilter(self, source, event):
        from PySide6.QtCore import QEvent
        from shiboken6 import isValid
        tree = getattr(self, "tree", None)
        if tree is not None and isValid(tree) and source is tree.viewport():
            if (event.type() == QEvent.MouseButtonPress
                    and tree.itemAt(event.position().toPoint()) is None):
                tree.clearSelection()
        return super().eventFilter(source, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._aktionen_kompakt()

    def _aktionen_kompakt(self):
        if not hasattr(self, "_aktionen"):
            return
        stil = Qt.ToolButtonIconOnly if self.width() < 790 else Qt.ToolButtonTextBesideIcon
        for button in self._aktionen:
            button.setToolButtonStyle(stil)

    def _details_oeffnen(self):
        if self._sel_id(quiet=True):
            self.detail_manager.oeffnen()

    def _details(self):
        from ui.kit import fmt_eur, fmt_menge
        gid = self._sel_id(quiet=True)
        gruppe = self._gruppen.get(gid)
        darf = _kv_darf(self.app, "akt_kv_gruppen")
        self._aktionen[0].setEnabled(darf)
        self._aktionen[2].setEnabled(bool(darf and gruppe))
        self._aktionen[3].setEnabled(bool(darf and gruppe and getattr(self.app, "kasse_tab", None)))
        self._aktionen[4].setEnabled(bool(darf and gruppe))
        self.posten.clear()
        if gruppe:
            self.posten.setAccessibleDescription(
                f"{gruppe['name']} · {gruppe.get('status') or 'offen'}")
            for it in gruppe.get("items", ()):
                menge, preis = it["menge"], it["preis"]
                item = QTreeWidgetItem([str(it["name"]), fmt_menge(menge),
                                        fmt_eur(preis), fmt_eur(menge * preis)])
                item.setToolTip(0, str(it["name"]))
                for spalte in range(1, 4):
                    item.setTextAlignment(spalte, Qt.AlignRight | Qt.AlignVCenter)
                self.posten.addTopLevelItem(item)
        else:
            self.posten.setAccessibleDescription("")
        self.detail_manager.set_detail_requested(bool(gruppe))

    def refresh(self):
        self._gruppen = {g["id"]: g for g in load_gruppen()}
        self._liste_anzeigen()

    def _liste_anzeigen(self, *_):
        from PySide6.QtCore import QSignalBlocker
        from ui.kit import fmt_eur
        gid = self._sel_id(quiet=True)
        filterwoerter = self.gruppen_suche.text().casefold().split()
        blocker = QSignalBlocker(self.tree)
        self.tree.clear()
        total = 0.0
        for g in self._gruppen.values():
            zahlung = str(g.get("zahlungsmethode") or "Bei Abrechnung")
            status = str(g.get("status") or "offen")
            kunde = str(g.get("kunde") or "")
            suchindex = " ".join((str(g["name"]), kunde, zahlung, status)).casefold()
            if not all(wort in suchindex for wort in filterwoerter):
                continue
            summe = gruppen_summe(g)
            total += summe
            werte = [g["name"], kunde or "–", zahlung, "Ja" if g.get("permanent") else "Nein",
                     g.get("erstellt", ""), status, str(len(g.get("items", ()))), fmt_eur(summe)]
            node = QTreeWidgetItem(werte)
            for spalte, wert in enumerate(werte):
                node.setToolTip(spalte, str(wert))
            node.setData(0, Qt.UserRole, g["id"])
            node.setTextAlignment(7, Qt.AlignRight | Qt.AlignVCenter)
            self.tree.addTopLevelItem(node)
            if g["id"] == gid:
                self.tree.setCurrentItem(node)
        del blocker
        beschriftung = "Gesamt (gefiltert)" if filterwoerter else "Gesamt"
        self.lbl.setText(f"{beschriftung}: {fmt_eur(total)}")
        self.lbl.setAccessibleName(f"{beschriftung}, offene Sammelgruppen: {fmt_eur(total)}")
        self._details()

    def _sel_id(self, quiet=False):
        sel = self.tree.selectedItems()
        if not sel:
            if not quiet:
                QMessageBox.information(self, "Hinweis",
                                        "Bitte Gruppe auswählen.")
            return None
        item = sel[0]
        if item.parent():
            item = item.parent()
        return item.data(0, Qt.UserRole)

    @staticmethod
    def _kundenoptionen():
        optionen = {"": {"kunde": "", "kundennr": ""}}
        for k in _load(_S.KUNDEN_PATH, "kunden"):
            name, nr = k.get("name", ""), k.get("kundennr", "")
            if name and nr:
                optionen[f"{name} · {nr}"] = {"kunde": name, "kundennr": nr}
        return optionen

    def _neu(self):
        if not _kv_darf(self.app, "akt_kv_gruppen"):
            return
        from ui.sizing import fit_to_screen
        dialog = QDialog(self)
        dialog.setWindowTitle("Neue Sammelgruppe")
        form = QFormLayout(dialog)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        name = QLineEdit()
        kunde = QComboBox()
        kunde.setEditable(True)
        optionen = self._kundenoptionen()
        for label in optionen:
            kunde.addItem(label)
        methode = QComboBox()
        methode.addItems([""] + ZAHLUNGSARTEN_GRUPPE)
        permanent = QCheckBox("Permanent (nach Abrechnung leeren statt löschen)")
        form.addRow("Name:", name)
        form.addRow("Kunde (optional):", kunde)
        form.addRow("Zahlungsmethode (optional):", methode)
        form.addRow(permanent)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setEnabled(False)
        name.textChanged.connect(lambda text: buttons.button(QDialogButtonBox.Save).setEnabled(bool(text.strip())))
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        fit_to_screen(dialog, 500, 300)
        if dialog.exec() == QDialog.Accepted:
            self._anlegen(name.text(), kunde.currentText(), methode.currentText(), permanent.isChecked())
        dialog.deleteLater()

    def _anlegen(self, name, kunde, methode, permanent):
        if not _kv_darf(self.app, "akt_kv_gruppen"):
            return
        name = name.strip()
        if not name:
            return QMessageBox.warning(self, "Fehler", "Bitte Namen eingeben.")
        gid = uuid.uuid4().hex
        SammelgruppenService().anlegen({"id": gid, "name": name,
                        **self._kundenoptionen().get(kunde, {"kunde": kunde.strip(), "kundennr": ""}),
                        "zahlungsmethode": methode,
                        "items": [],
                        "permanent": permanent,
                        "erstellt": datetime.now().strftime("%d.%m.%Y %H:%M"),
                        "status": "offen"})
        if self.gruppen_suche.text():
            self.gruppen_suche.clear()
        self.refresh()
        for i in range(self.tree.topLevelItemCount()):
            zeile = self.tree.topLevelItem(i)
            if zeile.data(0, Qt.UserRole) == gid:
                self.tree.setCurrentItem(zeile)
                break

    def _aendern(self):
        if not _kv_darf(self.app, "akt_kv_gruppen"):
            return
        gid = self._sel_id()
        if not gid:
            return
        gruppen = load_gruppen()
        g = next((x for x in gruppen if x["id"] == gid), None)
        if not g:
            return
        revision = SammelgruppenService().hole(gid)[1]
        optionen = self._kundenoptionen()
        bisher = g.get("kunde", "")
        aktuell = next((label for label, daten in optionen.items()
                        if g.get("kundennr") and daten["kundennr"] == g["kundennr"]), bisher)
        if aktuell not in optionen:
            optionen[aktuell] = {"kunde": bisher, "kundennr": g.get("kundennr", "")}
        kunden = list(optionen)
        idx = kunden.index(aktuell)
        kunde, ok = QInputDialog.getItem(self, "Kunde", "Kunde:",
                                         kunden, idx, True)
        if not ok:
            return
        methoden = [""] + ZAHLUNGSARTEN_GRUPPE
        idx = methoden.index(g.get("zahlungsmethode", "")) \
            if g.get("zahlungsmethode", "") in methoden else 0
        methode, ok = QInputDialog.getItem(self, "Zahlung", "Methode:",
                                           methoden, idx, False)
        if not ok:
            return
        try:
            SammelgruppenService().aendern(
                gid, {**optionen.get(kunde, {"kunde": kunde.strip(), "kundennr": ""}),
                      "zahlungsmethode": methode},
                erwartet=revision)
        except (ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "Gruppe wurde geändert", str(exc))
        self.refresh()

    def _abrechnen(self):
        if not _kv_darf(self.app, "akt_kv_gruppen"):
            return
        gid = self._sel_id()
        if gid and getattr(self.app, "kasse_tab", None):
            self.app.kasse_tab.gruppe_abrechnen(gid)
            self.refresh()

    def _loeschen(self):
        if not _kv_darf(self.app, "akt_kv_gruppen"):
            return
        gid = self._sel_id()
        if not gid:
            return
        gruppen = load_gruppen()
        g = next((x for x in gruppen if x["id"] == gid), None)
        if not g:
            return
        if g.get("items"):
            return QMessageBox.warning(
                self, "Löschen nicht möglich",
                "Gruppe hat offene Posten – zuerst abrechnen.")
        if QMessageBox.question(self, "Löschen",
                                f"'{g['name']}' löschen?") == QMessageBox.Yes:
            try:
                SammelgruppenService().loeschen(gid)
            except ValueError as exc:
                QMessageBox.warning(self, "Sammelgruppe inzwischen geändert", str(exc))
                return
            self.refresh()


# ---------------------------------------------------------------------------
# Haupttab
# ---------------------------------------------------------------------------
class KassenverwaltungTab(QWidget):
    def __init__(self, app, *, server_mode=False):
        super().__init__()
        self.app = app
        v = QVBoxLayout(self)
        rand = v.contentsMargins()
        v.setContentsMargins(0, rand.top(), 0, rand.bottom())  # Seiten besitzen ihre eigenen Raender.
        self.sub = QTabWidget()
        v.addWidget(self.sub)
        self._server_mode = bool(server_mode)
        if self._server_mode:
            from pos.server_cash_float_ui import ServerProfilePanel
            self.profile_panel = ServerProfilePanel(app)
            # Unsupported operational POS panels are never constructed: they
            # would read local cash, terminals and financial state.
            self.abschluss_panel = self.gruppen_panel = self.terminals_panel = None
            self.kassenbuch_panel = self.shortcuts_panel = None
            self.sub.addTab(self.profile_panel, "Wechselgeld-Profile")
            from pos.server_cash_shortcut_ui import ServerShortcutsPanel
            self._server_shortcuts=ServerShortcutsPanel(app)
            self.sub.addTab(self._server_shortcuts,"Shortcuts")
            return
        self.abschluss_panel = AbschlussPanel(app)
        self.gruppen_panel = SammelgruppenPanel(app)
        self.terminals_panel = TerminalsPanel(app)
        self.profile_panel = ProfilePanel(app)
        self.kassenbuch_panel = KassenbuchPanel(app)
        self.shortcuts_panel = ShortcutsPanel(app)          # NEU
        # In einen Scrollbereich packen: Bei kleineren Fenstern scrollt
        # das Panel, statt den unteren Hinweistext abzuschneiden (der
        # Panel-Mindesthöhe-Setzer ergänzt nur den nötigen Schutz).
        from ui.sizing import wrap_in_scroll as _wrap
        self.sub.addTab(self.abschluss_panel, "Kasse && Abschluss")
        self.sub.addTab(self.gruppen_panel, "Sammelgruppen")
        self.sub.addTab(self.terminals_panel, "Kartenterminals")
        self.sub.addTab(self.profile_panel, "Wechselgeld-Profile")
        self.sub.addTab(self.kassenbuch_panel, "Kassenbuch && Exporte")
        self.sub.addTab(_wrap(self.shortcuts_panel), "Shortcuts")  # NEU
        app.gruppen_tab = self.gruppen_panel  # Kompatibilität

    def set_ribbon_aktiv(self, aktiv):
        """Blendet lokale Dubletten aus, auch bei ausgelagerten Unterseiten."""
        if self._server_mode:
            self.profile_panel.sync_native_actions();self._server_shortcuts.sync_native_actions();return
        for panel in (self.abschluss_panel, self.gruppen_panel, self.terminals_panel,
                      self.profile_panel, self.kassenbuch_panel, self.shortcuts_panel):
            elemente = getattr(panel, "_band_eigene_elemente", getattr(panel, "_aktionen", ()))
            for widget in elemente:
                widget.setVisible(not aktiv)

    def refresh(self):
        if self._server_mode:
            self.profile_panel.refresh();self._server_shortcuts.refresh();return
        self.abschluss_panel.refresh()
        self.gruppen_panel.refresh()
        self.terminals_panel.refresh()
        self.profile_panel.refresh()
        self.kassenbuch_panel.refresh()
        self.shortcuts_panel.refresh()                      # NEU
