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
    QTabWidget, QPlainTextEdit,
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
class AbschlussPanel(QWidget):
    """Kasse & Abschluss: Öffnung, Einlage/Entnahme (mit Stückelung),
    Z-Berichte mit vollständigem Zählprotokoll vorher/nachher."""

    def __init__(self, app):
        super().__init__()
        self.app = app
        v = QVBoxLayout(self)
        row = QHBoxLayout()
        self.lbl_status = QLabel("")
        f = QFont(); f.setBold(True)
        self.lbl_status.setFont(f)
        row.addWidget(self.lbl_status)
        row.addStretch()
        self.b_open = QPushButton("Kasse öffnen (Zählprotokoll)")
        self.b_open.setToolTip(
            "Öffnet die Kasse. Verkaufsort und – bei mehreren verbundenen "
            "Terminals – das Zahlterminal werden im Dialog mit abgefragt "
            "(wie im Tab 'Kasse').")
        self.b_open.clicked.connect(lambda: self.kasse_oeffnen(
            verkaufsorte=self._verkaufsorte_fuer_oeffnung(),
            terminals=self._terminals_fuer_oeffnung()))
        self.b_ein = QPushButton("Einlage (mit Stückelung)")
        self.b_ein.setProperty("class", "secondary")
        self.b_ein.clicked.connect(lambda: self._bewegung("Einlage"))
        self.b_aus = QPushButton("Entnahme (mit Stückelung)")
        self.b_aus.setProperty("class", "secondary")
        self.b_aus.clicked.connect(lambda: self._bewegung("Entnahme"))
        self.b_z = QPushButton("Kassenabschluss (Z-Bericht)")
        self.b_z.setProperty("class", "danger")
        self.b_z.clicked.connect(self.kassenabschluss)
        for b in (self.b_open, self.b_ein, self.b_aus, self.b_z):
            row.addWidget(b)
        v.addLayout(row)

        exp = QHBoxLayout()
        exp.addWidget(QLabel("Z-Berichte (Doppelklick = Details):"))
        exp.addStretch()
        b_det = QPushButton("Details anzeigen")
        b_det.setProperty("class", "secondary")
        b_det.clicked.connect(self._details)
        b_pdf = QPushButton("Export PDF")
        b_pdf.clicked.connect(lambda: self._export("pdf"))
        b_xls = QPushButton("Export Excel")
        b_xls.clicked.connect(lambda: self._export("xlsx"))
        exp.addWidget(b_det); exp.addWidget(b_pdf); exp.addWidget(b_xls)
        v.addLayout(exp)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(10)
        self.tree.setHeaderLabels(["Z-Nr", "Abschluss", "Geöffnet", "Soll",
                                   "Ist", "Differenz", "Barumsatz",
                                   "Kartenumsatz", "Trinkgeld", "Bons"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setSortingEnabled(True)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        editable_columns(self.tree)
        v.addWidget(self.tree, 1)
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
        if s.get("offen"):
            mode = "Card-only" if s.get("card_only") else \
                f"Bargeld {s.get('bargeld', 0):.2f} EUR"
            self.lbl_status.setText(
                f"Kasse GEÖFFNET seit {s.get('geoeffnet_am')} – {mode}")
            self.lbl_status.setStyleSheet("color: #4caf7d;")
        else:
            self.lbl_status.setText("Kasse GESCHLOSSEN")
            self.lbl_status.setStyleSheet("color: #e05c5c;")
        self.b_open.setEnabled(not s.get("offen"))
        self.b_ein.setEnabled(bool(s.get("offen")) and not s.get("card_only"))
        self.b_aus.setEnabled(bool(s.get("offen")) and not s.get("card_only"))
        self.b_z.setEnabled(bool(s.get("offen")))
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        for a in reversed(load_abschluesse()):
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
            self.tree.addTopLevelItem(node)
        self.tree.setSortingEnabled(True)

    def kasse_oeffnen(self, verkaufsorte=None, terminals=None):
        """Kasse öffnen.

        verkaufsorte/terminals können von der Kasse
        (KasseTab._kasse_oeffnen) übergeben werden; ohne Übergabe
        (z. B. Kassenverwaltung/Ribbon) werden sie automatisch geladen,
        alle Terminals werden verbunden (inkl. echter SumUp-Reader).
        Der Öffnungs-Dialog fragt Verkaufsort und Zahlterminal ab
        (inkl. 'Kein Terminal' für die Nur-Bar-Kasse).
        """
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
        save_kasse_state(state)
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
        kassenbuch_eintrag("Öffnung", 0.0 if dlg.card_only else dlg.summe,
                           state["bargeld"], info,
                           stueckelung=dlg.zaehlung)
        self.refresh()
        if getattr(self.app, "kasse_tab", None):
            self.app.kasse_tab.refresh_produkte()

    def _bewegung(self, typ):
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
        state = self._state()
        if typ == "Entnahme":
            if dlg.summe > state.get("bargeld", 0):
                return QMessageBox.warning(self, "Entnahme",
                                           "Nicht genug Bargeld in der Kasse.")
            state["bargeld"] = round(state["bargeld"] - dlg.summe, 2)
            kassenbuch_eintrag("Entnahme", -dlg.summe, state["bargeld"],
                               grund.strip(), stueckelung=dlg.zaehlung)
        else:
            state["bargeld"] = round(state["bargeld"] + dlg.summe, 2)
            kassenbuch_eintrag("Einlage", dlg.summe, state["bargeld"],
                               grund.strip(), stueckelung=dlg.zaehlung)
        save_kasse_state(state)
        self.refresh()
        if getattr(self.app, "kasse_tab", None):
            self.app.kasse_tab.refresh_produkte()

    def kassenabschluss(self):
        state = self._state()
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
        nr = len(load_abschluesse()) + 1
        kassenbuch_eintrag(
            "Abschluss (Z-Bericht)", 0.0, ist,
            f"Z{nr}: Soll {soll:.2f} / Ist {ist:.2f} / Diff {diff:+.2f} "
            f"{('– ' + diff_grund) if diff_grund else ''}",
            stueckelung=ist_zaehlung)
        abschluesse = load_abschluesse()
        abschluesse.append({
            "nr": nr, "zeit": datetime.now().strftime("%d.%m.%Y %H:%M"),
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
            "tse_seriennummer": TSESimulation.SERIENNUMMER})
        save_abschluesse(abschluesse)
        save_kasse_state({"offen": False, "card_only": False, "bargeld": 0.0,
                          "geoeffnet_am": None,
                          "verkaufsort": None, "terminal": None})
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
        alle = load_abschluesse()
        nrs = {i.text(0) for i in self.tree.selectedItems()}
        sel = [a for a in alle if str(a.get("nr")) in nrs]
        return sel or alle

    def _details(self):
        sel = self._selected()
        if not sel:
            return
        a = sel[-1]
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
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Z-Bericht Nr. {a.get('nr')}")
        fit_to_screen(dlg, 820, 560, min_w=620, min_h=420)
        v = QVBoxLayout(dlg)
        t = QPlainTextEdit("\n".join(lines))
        t.setReadOnly(True)
        t.setFont(QFont("Consolas", 9))
        v.addWidget(t)
        b = QDialogButtonBox(QDialogButtonBox.Close)
        b.rejected.connect(dlg.reject)
        b.clicked.connect(dlg.accept)
        v.addWidget(b)
        dlg.exec()

    def _export(self, fmt):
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
                            f"{e['zeit']}  {e['typ']}  "
                            f"{e['betrag']:+.2f} EUR  Saldo {e['saldo']:.2f}"
                            + (f"  Bon {e['bon_nr']}" if e.get("bon_nr")
                               else "")
                            + (f"  [{stk}]" if stk else "")
                            + (f"  {e.get('info', '')}" if e.get("info")
                               else ""), mono))
                    el.append(PageBreak())
                doc.build(el[:-1] if el else el)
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
        v.addWidget(QLabel("Kartenterminals verbinden/trennen. Echte "
                           "SumUp-Solo-Reader werden in den Einstellungen "
                           "(SumUp-Terminals) gekoppelt; Simulation zum "
                           "Testen:"))
        self.tree = QTreeWidget()
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(["Terminal", "Modell", "Protokoll", "Status"])
        self.tree.setAlternatingRowColors(True)
        editable_columns(self.tree)
        v.addWidget(self.tree, 1)
        row = QHBoxLayout()
        self.b_toggle = QPushButton("Verbinden/Trennen")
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
        v.addLayout(row)
        self.refresh()

    def refresh(self):
        self.tree.clear()
        for t in lade_terminals():
            if t.verbunden:
                status = "verbunden"
            elif getattr(t, "fehler", ""):
                status = f"getrennt ({t.fehler})"
            else:
                status = "getrennt"
            node = QTreeWidgetItem([t.name, t.modell, t.protokoll, status])
            node.setForeground(3, QColor("#4caf7d" if t.verbunden
                                         else "#e05c5c"))
            self.tree.addTopLevelItem(node)

    def _sel(self):
        sel = self.tree.selectedItems()
        if not sel:
            QMessageBox.information(self, "Hinweis",
                                    "Bitte Terminal auswählen.")
            return None
        return next((t for t in lade_terminals()
                     if t.name == sel[0].text(0)), None)

    def _toggle(self):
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
    def __init__(self, app):
        super().__init__()
        self.app = app
        self._updating = False
        v = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(QLabel("Profil:"))
        self.combo = QComboBox()
        self.combo.currentTextChanged.connect(self._load)
        row.addWidget(self.combo)
        for text, slot, cls in (("Neu", self._neu, "secondary"),
                                ("Speichern", self._speichern, None),
                                ("Löschen", self._loeschen, "danger")):
            b = QPushButton(text)
            if cls:
                b.setProperty("class", cls)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch()
        self.lbl = QLabel("Summe: 0.00 EUR")
        f = QFont(); f.setBold(True)
        self.lbl.setFont(f)
        row.addWidget(self.lbl)
        v.addLayout(row)
        self.table = QTableWidget(len(STUECKELUNG), 2)
        self.table.setHorizontalHeaderLabels(["Stückelung", "Anzahl"])
        editable_columns(self.table)
        for i, (label, _w) in enumerate(STUECKELUNG):
            it = QTableWidgetItem(label)
            it.setFlags(it.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(i, 0, it)
            self.table.setItem(i, 1, QTableWidgetItem("0"))
        self.table.itemChanged.connect(self._calc)
        v.addWidget(self.table, 1)
        self.refresh()

    def _calc(self, *_):
        if self._updating:
            return
        total = 0.0
        for i, (_l, w) in enumerate(STUECKELUNG):
            try:
                total += int(self.table.item(i, 1).text() or 0) * w
            except (ValueError, AttributeError):
                pass
        self.lbl.setText(f"Summe: {total:.2f} EUR")

    def _load(self, name):
        p = load_profile().get(name, {})
        self._updating = True
        for i, (label, _w) in enumerate(STUECKELUNG):
            self.table.item(i, 1).setText(str(p.get(label, 0)))
        self._updating = False
        self._calc()

    def _neu(self):
        name, ok = QInputDialog.getText(self, "Neues Profil", "Name:")
        if ok and name.strip():
            p = load_profile()
            p[name.strip()] = {}
            save_profile(p)
            self.refresh()
            self.combo.setCurrentText(name.strip())

    def _speichern(self):
        name = self.combo.currentText()
        if not name:
            return
        daten = {}
        for i, (label, _w) in enumerate(STUECKELUNG):
            try:
                n = int(self.table.item(i, 1).text() or 0)
            except (ValueError, AttributeError):
                n = 0
            if n:
                daten[label] = n
        p = load_profile()
        p[name] = daten
        save_profile(p)
        QMessageBox.information(self, "Profil", f"'{name}' gespeichert.")

    def _loeschen(self):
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
        else:
            self._load(self.combo.currentText())


# ---------------------------------------------------------------------------
# Kassenbuch & Exporte
# ---------------------------------------------------------------------------
class KassenbuchPanel(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        v = QVBoxLayout(self)
        row = QHBoxLayout()
        b_ver = QPushButton("GoBD-Integrität prüfen (Hash-Kette)")
        b_ver.clicked.connect(self._verify)
        b_x = QPushButton("Export Excel")
        b_x.setProperty("class", "secondary")
        b_x.clicked.connect(lambda: self._export("xlsx"))
        b_c = QPushButton("Export CSV")
        b_c.setProperty("class", "secondary")
        b_c.clicked.connect(lambda: self._export("csv"))
        b_d = QPushButton("DSFinV-K-orientierter Export")
        b_d.clicked.connect(self._export_dsfinvk)
        row.addWidget(b_ver); row.addWidget(b_x); row.addWidget(b_c)
        row.addWidget(b_d); row.addStretch()
        v.addLayout(row)
        hint = QLabel("Das Kassenbuch ist unveränderbar (append-only, "
                      "SHA-256-Kette). Korrekturen nur durch Gegenbuchung.")
        hint.setStyleSheet("color: #8a8a8a;")
        v.addWidget(hint)
        b_ausgaben = QPushButton("Ungeklärte Bon- und PDF-Ausgaben")
        b_ausgaben.setProperty('class', 'secondary')
        b_ausgaben.setToolTip('Offene/fehlgeschlagene Ausgaben anzeigen, keine automatische Wiederholung')
        b_ausgaben.clicked.connect(self._ausgabestatus)
        v.addWidget(b_ausgaben)
        b_pruefen = QPushButton('Ausgabe nach Kontrolle als geklärt markieren')
        b_pruefen.setToolTip('Nur Prüfvermerk, ausdrücklich KEIN erneuter Druck')
        b_pruefen.clicked.connect(self._ausgabe_pruefen)
        v.addWidget(b_pruefen)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(7)
        self.tree.setHeaderLabels(["Lfd.Nr", "Zeit", "Vorgang", "Betrag",
                                   "Saldo", "Bon", "Vermerk / Stückelung"])
        self.tree.setAlternatingRowColors(True)
        editable_columns(self.tree)
        v.addWidget(self.tree, 1)
        self.refresh()

    def refresh(self):
        self.tree.clear()
        for e in reversed(load_kassenbuch()[-400:]):
            stk = ", ".join(f"{n}x {l}"
                            for l, n in e.get("stueckelung", {}).items())
            info = e.get("info", "") + (f"  [{stk}]" if stk else "")
            node = QTreeWidgetItem([str(e.get("lfd_nr", "")), e["zeit"],
                                    e["typ"], f"{e['betrag']:+.2f} EUR",
                                    f"{e['saldo']:.2f} EUR",
                                    str(e.get("bon_nr") or ""), info])
            if e["betrag"] < 0:
                node.setForeground(3, QColor("#e05c5c"))
            elif e["betrag"] > 0:
                node.setForeground(3, QColor("#4caf7d"))
            self.tree.addTopLevelItem(node)

    def _ausgabestatus(self):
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
        gb = QGroupBox("Neue Sammelgruppe anlegen")
        form = QFormLayout(gb)
        self.e_name = QLineEdit()
        self.kunde_combo = QComboBox()
        self.kunde_combo.setEditable(True)
        self.methode_combo = QComboBox()
        self.methode_combo.addItems([""] + ZAHLUNGSARTEN_GRUPPE)
        self.cb_permanent = QCheckBox(
            "Permanent (nach Abrechnung leeren statt löschen)")
        form.addRow("Name:", self.e_name)
        form.addRow("Kunde (optional):", self.kunde_combo)
        form.addRow("Zahlungsmethode (optional):", self.methode_combo)
        form.addRow(self.cb_permanent)
        b_add = QPushButton("Gruppe anlegen")
        b_add.clicked.connect(self._anlegen)
        form.addRow(b_add)
        v.addWidget(gb)
        row = QHBoxLayout()
        for text, slot, cls in (("Aktualisieren", self.refresh, "secondary"),
                                ("Abrechnen", self._abrechnen, None),
                                ("Kunde/Zahlung ändern", self._aendern,
                                 "secondary"),
                                ("Löschen", self._loeschen, "danger")):
            b = QPushButton(text)
            if cls:
                b.setProperty("class", cls)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch()
        self.lbl = QLabel("")
        f = QFont(); f.setBold(True)
        self.lbl.setFont(f)
        row.addWidget(self.lbl)
        v.addLayout(row)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(7)
        self.tree.setHeaderLabels(["Gruppe / Position", "Kunde", "Zahlung",
                                   "Permanent", "Erstellt", "Posten", "Summe"])
        self.tree.setAlternatingRowColors(True)
        editable_columns(self.tree)
        v.addWidget(self.tree, 1)

    def refresh(self):
        cur = self.kunde_combo.currentText()
        self.kunde_combo.clear()
        self.kunde_combo.addItem("")
        for label, daten in self._kundenoptionen().items():
            if label:
                self.kunde_combo.addItem(label, daten)
        self.kunde_combo.setEditText(cur)
        self.tree.clear()
        total = 0.0
        for g in load_gruppen():
            s = gruppen_summe(g)
            total += s
            node = QTreeWidgetItem([g["name"], g.get("kunde", "") or "-",
                                    g.get("zahlungsmethode", "")
                                    or "(bei Abrechnung)",
                                    "Ja" if g.get("permanent") else "Nein",
                                    g.get("erstellt", ""),
                                    str(len(g.get("items", []))),
                                    f"{s:.2f} EUR"])
            node.setData(0, Qt.UserRole, g["id"])
            node.setForeground(6, QColor("#6fbf92"))
            for it in g.get("items", []):
                c = QTreeWidgetItem([f"  {it['name']}", "", "", "", "",
                                     f"{it['menge']:g} x {it['preis']:.2f}",
                                     f"{it['menge'] * it['preis']:.2f} EUR"])
                for col in range(7):
                    c.setForeground(col, QColor("#8a8a8a"))
                node.addChild(c)
            self.tree.addTopLevelItem(node)
        self.lbl.setText(f"Offene Gruppen gesamt: {total:.2f} EUR")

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

    def _anlegen(self):
        name = self.e_name.text().strip()
        if not name:
            return QMessageBox.warning(self, "Fehler",
                                       "Bitte Namen eingeben.")
        SammelgruppenService().anlegen({"id": uuid.uuid4().hex, "name": name,
                        **self._kundenoptionen().get(self.kunde_combo.currentText(),
                            {"kunde": self.kunde_combo.currentText().strip(), "kundennr": ""}),
                        "zahlungsmethode": self.methode_combo.currentText(),
                        "items": [],
                        "permanent": self.cb_permanent.isChecked(),
                        "erstellt": datetime.now().strftime("%d.%m.%Y %H:%M"),
                        "status": "offen"})
        self.e_name.clear()
        self.cb_permanent.setChecked(False)
        self.refresh()

    def _aendern(self):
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
        gid = self._sel_id()
        if gid and getattr(self.app, "kasse_tab", None):
            self.app.kasse_tab.gruppe_abrechnen(gid)
            self.refresh()

    def _loeschen(self):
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
    def __init__(self, app):
        super().__init__()
        self.app = app
        v = QVBoxLayout(self)
        self.sub = QTabWidget()
        v.addWidget(self.sub)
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

    def refresh(self):
        self.abschluss_panel.refresh()
        self.gruppen_panel.refresh()
        self.terminals_panel.refresh()
        self.profile_panel.refresh()
        self.kassenbuch_panel.refresh()
        self.shortcuts_panel.refresh()                      # NEU
