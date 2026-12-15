"""Kassen-Dialoge: Zählprotokoll, Barzahlung, Trinkgeld (NEU), Split,
Gruppenauswahl, Terminal-Auswahl."""
import uuid
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QLineEdit, QPushButton, QComboBox, QCheckBox, QTableWidget,
    QTableWidgetItem, QHeaderView, QAbstractItemView, QMessageBox,
    QScrollArea, QWidget, QSizePolicy, QInputDialog,
)

from core.storage import load_profile, load_gruppen, save_gruppen
from core.berechnung import gruppen_summe
from application.sammelgruppen_service import SammelgruppenService
from application.zahlungs_abgleich_service import ZahlungsAbgleichService
from pos.kassenbuch import kassenbuch_eintrag
from pos.terminal import KartenzahlungDialog
from ui.sizing import fit_to_screen

STUECKELUNG = [("500 €", 500.0), ("200 €", 200.0), ("100 €", 100.0),
               ("50 €", 50.0), ("20 €", 20.0), ("10 €", 10.0), ("5 €", 5.0),
               ("2 €", 2.0), ("1 €", 1.0), ("50 ct", 0.5), ("20 ct", 0.2),
               ("10 ct", 0.1), ("5 ct", 0.05), ("2 ct", 0.02), ("1 ct", 0.01)]

ZAHLUNGSARTEN_GRUPPE = ["Bar", "Karte", "Überweisung (Rechnung)"]
ABRECHNUNGS_OPTIONEN = ZAHLUNGSARTEN_GRUPPE + ["Aufteilen (mehrere Zahlungen)"]


class ZaehlDialog(QDialog):
    """Zählprotokoll nach Stückelung (Kassensturzfähigkeit).

    Bei der Kasseneröffnung (verkaufsorte/terminals übergeben) lassen
    sich zusätzlich der Verkaufsort sowie die Nutzung eines
    Kartenterminals festlegen.

    NEU: Statt einer Terminal-Combo mit Option 'Kein Terminal' gibt es
    eine Checkbox 'Kartenterminal nutzen' (Terminal vorbelegt, bei
    mehreren Terminal-Auswahlfenster). Eine Kasse kann nur geöffnet
    werden, wenn sie BARGELD (Zählung > 0 bzw. Card-only) ODER ein
    KARTENTERMINAL hat - eine leere Kasse ohne Terminal ist nicht
    erlaubt. Vorab werden alle Terminals verbunden (Simulation sofort,
    echte SumUp-Reader per Cloud-API-Statuscheck).
    """

    def __init__(self, titel, parent=None, mit_profilen=True,
                 card_only_option=False, verkaufsorte=None,
                 terminals=None):
        super().__init__(parent)
        self.setWindowTitle(titel)
        self.setModal(True)
        self.summe = 0.0
        self.card_only = False
        self.zaehlung = {}
        self.verkaufsort_id = None
        self.terminal = None
        self.terminals = list(terminals or [])
        self._aktives_terminal = None   # Terminal der Checkbox-Vorwahl
        # Pflicht-Validierung ('Kasse braucht Bargeld ODER Kartenterminal')
        # nur beim ÖFFNUNGS-Dialog - bei Einlage/Entnahme/Abschluss ist
        # eine 0.00-Zählung legitim (der Dialog wird für alles genutzt).
        self._pflicht_validierung = bool(card_only_option)
        lay = QVBoxLayout(self)
        if verkaufsorte:
            vrow = QHBoxLayout()
            vrow.addWidget(QLabel("Verkaufsort:"))
            self.verkaufsort_combo = QComboBox()
            for ort_id, name in verkaufsorte:
                self.verkaufsort_combo.addItem(name, ort_id)
            try:            # Standard-Verkaufsort vorbelegen
                from warenwirtschaft import verkaufsort_id
                idx = self.verkaufsort_combo.findData(verkaufsort_id())
                if idx >= 0:
                    self.verkaufsort_combo.setCurrentIndex(idx)
            except Exception:
                pass
            vrow.addWidget(self.verkaufsort_combo, 1)
            lay.addLayout(vrow)
        if terminals:
            # NEU: Checkbox statt Combo mit 'Kein Terminal'. Vorbelegt,
            # wenn es ein VERBUNDENES Terminal gibt (Kartenzahlung ist
            # dann sofort möglich). Ohne verbundenes Terminal bleibt die
            # Box abgewählt (Trennung in der Terminal-Verwaltung möglich).
            verb = [t for t in terminals if t.verbunden]
            self._aktives_terminal = verb[0] if verb else None
            self.cb_kartenterminal = QCheckBox(
                "Kartenterminal nutzen"
                + (f" ({self._aktives_terminal.name})"
                   if self._aktives_terminal else ""))
            if self._aktives_terminal:
                self.cb_kartenterminal.setChecked(True)
            else:
                self.cb_kartenterminal.setToolTip(
                    "Kein Terminal verbunden – Kartenzahlung ist nicht "
                    "möglich (Kassenverwaltung → Kartenterminals).")
            lay.addWidget(self.cb_kartenterminal)
            self.cb_kartenterminal.toggled.connect(self._terminal_toggle)
        if card_only_option:
            self.cb_card_only = QCheckBox("Card-only-Kasse (keine Bargeldlade)")
            self.cb_card_only.toggled.connect(self._toggle)
            lay.addWidget(self.cb_card_only)
        if mit_profilen:
            prow = QHBoxLayout()
            prow.addWidget(QLabel("Wechselgeld-Profil:"))
            self.profil_combo = QComboBox()
            self.profil_combo.addItem("")
            self.profil_combo.addItems(sorted(load_profile().keys()))
            self.profil_combo.currentTextChanged.connect(self._load_profil)
            prow.addWidget(self.profil_combo)
            prow.addStretch()
            lay.addLayout(prow)
        else:
            self.profil_combo = None
        self.host = QWidget()
        grid = QGridLayout(self.host)
        self.felder = {}
        for i, (label, wert) in enumerate(STUECKELUNG):
            grid.addWidget(QLabel(label), i % 8, (i // 8) * 3)
            e = QLineEdit("0"); e.setFixedWidth(60)
            e.setAlignment(Qt.AlignRight)
            e.textChanged.connect(self._calc)
            self.felder[label] = (e, wert)
            grid.addWidget(e, i % 8, (i // 8) * 3 + 1)
            grid.addWidget(QLabel("Stk."), i % 8, (i // 8) * 3 + 2)
        lay.addWidget(self.host)
        self.lbl_summe = QLabel("Summe: 0.00 EUR")
        f = QFont(); f.setPointSize(15); f.setBold(True)
        self.lbl_summe.setFont(f)
        lay.addWidget(self.lbl_summe)
        self.btns = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.btns.accepted.connect(self.accept)
        self.btns.rejected.connect(self.reject)
        lay.addWidget(self.btns)
        # Startzustand validieren (leerer Dialog: OK nur mit Terminal)
        self._zaehlung_validieren()

    def _toggle(self, on):
        self.card_only = on
        self.host.setEnabled(not on)
        if self.profil_combo:
            self.profil_combo.setEnabled(not on)
        # Card-only UND Kartenterminal schließen sich nicht aus
        # (Card-only-Kasse kann trotzdem Karte anbieten). Aber die
        # Kasse braucht mind. eine Zahlungsart -> Validierung in accept().
        self._calc()

    def _terminal_toggle(self, an):
        """Checkbox 'Kartenterminal nutzen': Bei mehreren verbundenen
        Terminals Terminal abfragen; bei einem direkt wählen. Abgewählt
        = keine Kartenzahlung an dieser Kasse."""
        self._aktives_terminal = None
        if an:
            verb = [t for t in self.terminals if t.verbunden]
            if len(verb) > 1:
                dlg = TerminalAuswahlDialog(verb, betrag=0.0, parent=self)
                if dlg.exec() != QDialog.Accepted or dlg.terminal is None:
                    # Abbruch der Auswahl -> Checkbox zurücknehmen
                    self.cb_kartenterminal.blockSignals(True)
                    self.cb_kartenterminal.setChecked(False)
                    self.cb_kartenterminal.blockSignals(False)
                    return
                self._aktives_terminal = dlg.terminal
            elif verb:
                self._aktives_terminal = verb[0]
            else:
                QMessageBox.warning(
                    self, "Kartenterminal",
                    "Kein Terminal verbunden (Kassenverwaltung → "
                    "Kartenterminals).")
                self.cb_kartenterminal.blockSignals(True)
                self.cb_kartenterminal.setChecked(False)
                self.cb_kartenterminal.blockSignals(False)
        self._zaehlung_validieren()

    def _calc(self):
        total = 0.0
        self.zaehlung = {}
        if not self.card_only:
            for label, (e, wert) in self.felder.items():
                try:
                    n = int(e.text() or 0)
                except ValueError:
                    n = 0
                if n:
                    self.zaehlung[label] = n
                total += n * wert
        self.summe = round(total, 2)
        self.lbl_summe.setText("Card-only – kein Bargeld" if self.card_only
                               else f"Summe: {self.summe:.2f} EUR")
        self._zaehlung_validieren()

    def _zaehlung_validieren(self):
        """OK-Button (nur Öffnungs-Dialog): Die Kasse braucht mindestens
        EINE Zahlungsart - Bargeld (Zählung > 0) oder ein aktiviertes
        Kartenterminal. Eine Card-only-Kasse hat KEIN Bargeld und braucht
        deshalb zwingend ein Terminal."""
        if not hasattr(self, "btns") or not self._pflicht_validierung:
            return
        terminal_an = bool(getattr(self, "cb_kartenterminal", None)
                           and self.cb_kartenterminal.isChecked()
                           and self._aktives_terminal is not None)
        bar_da = (not self.card_only) and self.summe > 0
        self.btns.button(QDialogButtonBox.Ok).setEnabled(
            bar_da or terminal_an)

    def accept(self):
        """Auswahl (Verkaufsort/Terminal) übernehmen - beim Öffnungs-
        Dialog mit Validierung: Eine Kasse OHNE Bargeld (keine Zählung,
        kein Card-only) und OHNE Kartenterminal kann nicht geöffnet
        werden."""
        if hasattr(self, "verkaufsort_combo"):
            self.verkaufsort_id = self.verkaufsort_combo.currentData()
        terminal_an = bool(getattr(self, "cb_kartenterminal", None)
                           and self.cb_kartenterminal.isChecked()
                           and self._aktives_terminal is not None)
        if not self._pflicht_validierung:
            # Einlage/Entnahme/Abschluss: kein Öffnungs-Regelwerk,
            # gewähltes Terminal trotzdem übernehmen (schadet nicht).
            self.terminal = self._aktives_terminal if terminal_an else None
            return super().accept()
        terminal_da = (terminal_an and self._aktives_terminal is not None)
        if (not self.card_only) and self.summe > 0:
            self.terminal = self._aktives_terminal if terminal_da else None
            return super().accept()
        # Kein Bargeld (Zählung 0 oder Card-only): Kartenterminal PFLICHT
        if not terminal_da:
            hinweis = ("Card-only-Kassen haben kein Bargeld – "
                       "bitte 'Kartenterminal nutzen' wählen."
                       if self.card_only else
                       "Die Kasse hat weder Bargeld noch ein "
                       "Kartenterminal.\n\nBitte Bargeld zählen oder die "
                       "Option 'Kartenterminal nutzen' wählen.")
            return QMessageBox.warning(self, "Kasse öffnen", hinweis)
        self.terminal = self._aktives_terminal
        super().accept()

    def _load_profil(self, name):
        p = load_profile().get(name)
        if p:
            for label, (e, _w) in self.felder.items():
                e.setText(str(p.get(label, 0)))


class BarzahlungDialog(QDialog):
    def __init__(self, betrag, kassenbestand, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Barzahlung")
        self.setModal(True)
        self.betrag, self.kassenbestand = betrag, kassenbestand
        self.gegeben = self.rueckgeld = 0.0
        lay = QVBoxLayout(self)
        lbl = QLabel(f"Zu zahlen: {betrag:.2f} EUR")
        f = QFont(); f.setPointSize(16); f.setBold(True)
        lbl.setFont(f)
        lay.addWidget(lbl)
        lay.addWidget(QLabel(f"Bargeld in der Kasse: {kassenbestand:.2f} EUR"))
        row = QHBoxLayout()
        row.addWidget(QLabel("Gegeben (EUR):"))
        self.e_gegeben = QLineEdit()
        self.e_gegeben.textChanged.connect(self._calc)
        row.addWidget(self.e_gegeben)
        lay.addLayout(row)
        quick = QHBoxLayout()
        for v in ("Passend", "5", "10", "20", "50", "100"):
            b = QPushButton(v)
            b.setProperty("class", "secondary")
            b.clicked.connect(lambda _=False, val=v: self.e_gegeben.setText(
                f"{self.betrag:.2f}" if val == "Passend" else val))
            quick.addWidget(b)
        lay.addLayout(quick)
        self.lbl_rueck = QLabel("Rückgeld: –")
        f2 = QFont(); f2.setPointSize(14); f2.setBold(True)
        self.lbl_rueck.setFont(f2)
        lay.addWidget(self.lbl_rueck)
        self.btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.btns.button(QDialogButtonBox.Ok).setEnabled(False)
        self.btns.accepted.connect(self.accept)
        self.btns.rejected.connect(self.reject)
        lay.addWidget(self.btns)
        # NEU: 0-EUR-Bons (100 % Rabatt) sofort bestätigbar machen
        if abs(self.betrag) < 0.005:
            self.e_gegeben.setText("0")

    def _calc(self):
        try:
            g = float(self.e_gegeben.text().replace(",", "."))
        except ValueError:
            self.lbl_rueck.setText("Rückgeld: –")
            self.btns.button(QDialogButtonBox.Ok).setEnabled(False)
            return
        self.gegeben = g
        self.rueckgeld = round(g - self.betrag, 2)
        if self.rueckgeld < 0:
            self.lbl_rueck.setText(f"Es fehlen {-self.rueckgeld:.2f} EUR")
            self.lbl_rueck.setStyleSheet("color: #e05c5c;")
            self.btns.button(QDialogButtonBox.Ok).setEnabled(False)
        elif self.rueckgeld > self.kassenbestand:
            self.lbl_rueck.setText(
                f"Rückgeld {self.rueckgeld:.2f} EUR – NICHT GENUG BARGELD "
                f"({self.kassenbestand:.2f} EUR)!")
            self.lbl_rueck.setStyleSheet("color: #e05c5c;")
            self.btns.button(QDialogButtonBox.Ok).setEnabled(False)
        else:
            self.lbl_rueck.setText(f"Rückgeld: {self.rueckgeld:.2f} EUR")
            self.lbl_rueck.setStyleSheet("color: #4caf7d;")
            self.btns.button(QDialogButtonBox.Ok).setEnabled(True)


class TrinkgeldDialog(QDialog):
    """NEU: Optionales Trinkgeld vor der Zahlung erfassen (Bar & Karte)."""

    def __init__(self, betrag, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Trinkgeld")
        self.setModal(True)
        self.betrag = betrag
        self.trinkgeld = 0.0
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Rechnungsbetrag: {betrag:.2f} EUR"))
        row = QHBoxLayout()
        row.addWidget(QLabel("Trinkgeld (EUR):"))
        self.e_tg = QLineEdit("0")
        self.e_tg.setFixedWidth(90)
        self.e_tg.setAlignment(Qt.AlignRight)
        row.addWidget(self.e_tg)
        row.addStretch()
        lay.addLayout(row)
        quick = QHBoxLayout()
        aufrunden = (int(betrag) + 1 - betrag) % 1
        for txt, val in (("kein", 0.0), ("5%", betrag * 0.05),
                         ("10%", betrag * 0.10), ("aufrunden", aufrunden)):
            b = QPushButton(txt)
            b.setProperty("class", "secondary")
            b.clicked.connect(lambda _=False, v=val: self.e_tg.setText(f"{v:.2f}"))
            quick.addWidget(b)
        lay.addLayout(quick)
        self.lbl = QLabel(f"Gesamt: {betrag:.2f} EUR")
        f = QFont(); f.setPointSize(14); f.setBold(True)
        self.lbl.setFont(f)
        lay.addWidget(self.lbl)
        self.e_tg.textChanged.connect(self._calc)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _calc(self):
        try:
            self.trinkgeld = max(0.0, round(
                float(self.e_tg.text().replace(",", ".")), 2))
        except ValueError:
            self.trinkgeld = 0.0
        self.lbl.setText(f"Gesamt: {self.betrag + self.trinkgeld:.2f} EUR")


class SplitZahlungDialog(QDialog):
    def __init__(self, betrag, kasse_tab, info="", parent=None, bon_nr=None):
        super().__init__(parent)
        self.bon_nr = bon_nr
        self.setWindowTitle("Zahlung aufteilen")
        self.setModal(True)
        self.setMinimumWidth(460)
        self.kasse_tab = kasse_tab
        self.rest = round(betrag, 2)
        self.info = info
        self.splits = []
        self.abgeschlossen = False
        lay = QVBoxLayout(self)
        self.lbl_rest = QLabel()
        f = QFont(); f.setPointSize(18); f.setBold(True)
        self.lbl_rest.setFont(f)
        lay.addWidget(self.lbl_rest)
        row = QHBoxLayout()
        row.addWidget(QLabel("Methode:"))
        self.methode = QComboBox()
        self.methode.addItems(["Bar", "Karte"])
        row.addWidget(self.methode)
        row.addWidget(QLabel("Betrag:"))
        self.e_betrag = QLineEdit()
        self.e_betrag.setFixedWidth(90)
        row.addWidget(self.e_betrag)
        b_rest = QPushButton("Rest")
        b_rest.setProperty("class", "secondary")
        b_rest.clicked.connect(lambda: self.e_betrag.setText(f"{self.rest:.2f}"))
        row.addWidget(b_rest)
        self.b_add = QPushButton("Teilzahlung ausführen")
        self.b_add.clicked.connect(self._add)
        row.addWidget(self.b_add)
        lay.addLayout(row)
        self.liste = QTableWidget(0, 3)
        self.liste.setHorizontalHeaderLabels(["Methode", "Betrag", "Referenz"])
        self.liste.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.liste.setEditTriggers(QAbstractItemView.NoEditTriggers)
        lay.addWidget(self.liste)
        self.btns = QDialogButtonBox()
        self.b_ok = self.btns.addButton("Abschließen", QDialogButtonBox.AcceptRole)
        self.b_cancel = self.btns.addButton("Abbrechen", QDialogButtonBox.RejectRole)
        self.b_ok.setEnabled(False)
        self.btns.accepted.connect(self.accept)
        self.btns.rejected.connect(self.reject)
        lay.addWidget(self.btns)
        self._update()

    def _update(self):
        self.lbl_rest.setText(f"Noch offen: {self.rest:.2f} EUR")
        fertig = self.rest <= 0.005
        self.lbl_rest.setStyleSheet("color: #4caf7d;" if fertig
                                    else "color: #d9a441;")
        self.b_ok.setEnabled(fertig)
        self.b_add.setEnabled(not fertig)
        if self.splits:
            self.b_cancel.setEnabled(False)
        if fertig:
            self.abgeschlossen = True

    def _add(self):
        try:
            betrag = round(float(self.e_betrag.text().replace(",", ".")), 2)
        except ValueError:
            return QMessageBox.warning(self, "Split",
                                       "Bitte gültigen Betrag eingeben.")
        if betrag <= 0 or betrag > self.rest + 0.005:
            return QMessageBox.warning(
                self, "Split", f"Betrag zwischen 0.01 und {self.rest:.2f} EUR.")
        methode = self.methode.currentText()
        eintrag = {"methode": methode, "betrag": betrag}
        if methode == "Bar":
            st = self.kasse_tab.state
            if not st.get("offen") or st.get("card_only"):
                return QMessageBox.warning(
                    self, "Kasse", "Barzahlung nicht möglich (zu / Card-only).")
            dlg = BarzahlungDialog(betrag, st.get("bargeld", 0), self)
            if dlg.exec() != QDialog.Accepted:
                return
            eintrag["gegeben"] = dlg.gegeben
            eintrag["rueckgeld"] = dlg.rueckgeld
            # Kassenzahlung erst mit dem gesamten POS-Beleg buchen.
            # Vorheriger Sofort-Commit ließ verwaiste Split-Buchungen zurück.
        else:
            t = self.kasse_tab._current_terminal()
            if not t or not t.verbunden:
                return QMessageBox.warning(
                    self, "Terminal",
                    "Terminal nicht verbunden (siehe Kassenverwaltung).")
            dlg = KartenzahlungDialog(t, betrag, self)
            dlg.exec()
            if not dlg.erfolgreich:
                return
            eintrag["transaktions_id"] = dlg.transaktions_id
            eintrag["terminal"] = f"{t.name} ({t.modell})"
            eintrag["kartendaten"] = dlg.kartendaten          # NEU: auf den Bon
            # Extern bereits belastet: vor Rückkehr in die Kasse dauerhaft
            # vormerken, aber erst beim POS-Commit als verbucht markieren.
            if self.bon_nr is not None:
                try:
                    ZahlungsAbgleichService().registrieren(
                        transaktions_id=eintrag['transaktions_id'],
                        terminal=eintrag['terminal'], betrag=betrag,
                        bon_nr=self.bon_nr)
                except Exception as exc:
                    QMessageBox.critical(
                        self, "Kartenzahlung – Abgleich erforderlich",
                        f"Kartenzahlung wurde bestätigt, konnte aber nicht "
                        f"im lokalen Abgleich registriert werden: {exc}\n"
                        f"Transaktion: {eintrag['transaktions_id']}\n"
                        "NICHT erneut belasten; zuerst manuell abgleichen.")
                    # Die Kartenzahlung ist erfolgt. Nicht durch ein erneutes
                    # _add() unbeabsichtigt eine weitere Belastung erlauben.
                    self.b_add.setEnabled(False)
                    self.b_cancel.setEnabled(False)
                    return
        self.splits.append(eintrag)
        r = self.liste.rowCount()
        self.liste.insertRow(r)
        ref = eintrag.get("transaktions_id") or \
            f"Rückgeld {eintrag.get('rueckgeld', 0):.2f} EUR"
        if eintrag.get("kartendaten"):
            ref = f"{eintrag['kartendaten']['kartenart']} – {ref}"
        for c, v in enumerate([methode, f"{betrag:.2f} EUR", ref]):
            self.liste.setItem(r, c, QTableWidgetItem(v))
        self.rest = round(self.rest - betrag, 2)
        self.e_betrag.clear()
        self._update()


class GruppenAuswahlDialog(QDialog):
    """Kachel-Auswahl mit Suchleiste (Optik wie Artikelauswahl)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Sammelgruppe laden")
        self.setModal(True)
        fit_to_screen(self, 600, 500, min_w=520, min_h=420)
        self.selected_id = None
        lay = QVBoxLayout(self)
        srow = QHBoxLayout()
        srow.addWidget(QLabel("Suchen:"))
        self.e_search = QLineEdit()
        self.e_search.textChanged.connect(self._render)
        srow.addWidget(self.e_search)
        b_neu = QPushButton("Neue Gruppe")
        b_neu.setProperty("class", "secondary")
        b_neu.clicked.connect(self._neu)
        srow.addWidget(b_neu)
        lay.addLayout(srow)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.host = QWidget()
        self.grid = QGridLayout(self.host)
        self.grid.setSpacing(6)
        scroll.setWidget(self.host)
        lay.addWidget(scroll, 1)
        btns = QDialogButtonBox(QDialogButtonBox.Cancel)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        self._render()

    def _render(self):
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        q = self.e_search.text().strip().lower()
        gruppen = [g for g in load_gruppen() if g.get("status") == "offen"
                   and (not q or q in g.get("name", "").lower()
                        or q in g.get("kunde", "").lower())]
        for i, g in enumerate(gruppen):
            txt = g["name"] + ("  [permanent]" if g.get("permanent") else "")
            txt += (f"\n{gruppen_summe(g):.2f} EUR – "
                    f"{len(g.get('items', []))} Posten")
            if g.get("kunde"):
                txt += f"\n{g['kunde']}"
            b = QPushButton(txt)
            b.setMinimumHeight(76)
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            b.clicked.connect(lambda _=False, gid=g["id"]: self._pick(gid))
            self.grid.addWidget(b, i // 3, i % 3)
        if not gruppen:
            self.grid.addWidget(QLabel("Keine offenen Gruppen vorhanden."), 0, 0)

    def _pick(self, gid):
        self.selected_id = gid
        self.accept()

    def _neu(self):
        name, ok = QInputDialog.getText(self, "Neue Sammelgruppe", "Name:")
        if not ok or not name.strip():
            return
        permanent = QMessageBox.question(
            self, "Permanente Gruppe",
            "Permanent? (Wird nach Abrechnung geleert statt gelöscht.)",
            QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes
        SammelgruppenService().anlegen({"id": uuid.uuid4().hex, "name": name.strip(),
                        "kunde": "", "zahlungsmethode": "", "items": [],
                        "permanent": permanent,
                        "erstellt": datetime.now().strftime("%d.%m.%Y %H:%M"),
                        "status": "offen"})
        self._render()


class TerminalAuswahlDialog(QDialog):
    """Terminal-Auswahl als EINZELNES Fenster beim Klick auf
    KARTENZAHLUNG – nur nötig, wenn MEHRERE Terminals verbunden sind.
    Bei 0/1 verbundenem Terminal wird der Dialog gar nicht erst
    geöffnet (0 -> Warnung, 1 -> direkt genutzt).
    """

    def __init__(self, terminals, betrag=0.0, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Zahlterminal wählen")
        self.setModal(True)
        self.setMinimumWidth(380)
        self.terminal = None
        lay = QVBoxLayout(self)
        info = QLabel(f"Betrag: {betrag:.2f} EUR\n"
                      "Bitte Zahlterminal für die Kartenzahlung wählen:")
        lay.addWidget(info)
        for t in terminals:
            status = "verbunden" if t.verbunden else "GETRENNT"
            txt = f"{t.name} – {t.modell} [{status}]"
            b = QPushButton(txt)
            if not t.verbunden:
                b.setEnabled(False)
                b.setToolTip("Terminal ist getrennt (Kassenverwaltung).")
            b.setMinimumHeight(44)
            b.clicked.connect(lambda _=False, term=t: self._pick(term))
            lay.addWidget(b)
        btns = QDialogButtonBox(QDialogButtonBox.Cancel)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _pick(self, terminal):
        self.terminal = terminal
        self.accept()