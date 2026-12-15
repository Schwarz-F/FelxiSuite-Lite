"""Lieferantenverwaltung (Warenwirtschaft → Tab 'Lieferanten').

Analog zur Kundenverwaltung:
- LieferantenPanel: Liste mit Suche + Rechtsklick, Spaltenwahl
  (Rechtsklick → 'Spalten ein-/ausblenden …', persistiert), Neu/
  Bearbeiten/Löschen.
- LieferantenDialog: alle Stammdaten (Name, Adresse, Kontakt, USt-ID,
  Zahlungsbedingungen/Skonto, Lieferkonditionen, Notizen, Status).
- LieferantAuswahlDialog: kompakte Auswahl für Buchungsdialoge
  (Wareneingang, Bestellung).

Ablage: core.storage (lieferanten.json) mit load_/save_lieferanten.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
                               QLabel, QLineEdit, QPushButton, QComboBox,
                               QCheckBox, QGroupBox, QTreeWidget,
                               QTreeWidgetItem, QHeaderView,
                               QAbstractItemView, QMessageBox, QDialog,
                               QPlainTextEdit, QSpinBox, QDoubleSpinBox)

from core.storage import (load_lieferanten, save_lieferanten,
                          next_lieferantennr_in)
from ui.sizing import editable_columns, fit_to_screen

LEERE_FELDER = {
    "name": "", "ansprechpartner": "", "strasse": "", "plz": "", "ort": "",
    "land": "Deutschland", "telefon": "", "email": "", "web": "",
    "ust_id": "", "zahlungsziel_tage": 14, "skonto_prozent": 0.0,
    "skonto_tage": 0, "lieferkonditionen": "", "notizen": "",
    "status": "Aktiv",
}


def _f(v):
    """Zahl-Text -> float (Komma erlaubt)."""
    try:
        return float(str(v).replace(",", ".").strip() or 0)
    except (TypeError, ValueError):
        return 0.0


# ---------------------------------------------------------------- Panel
class LieferantenPanel(QWidget):
    """Tab 'Lieferanten' in der Warenwirtschaft."""

    SPALTEN = ["L-Nr.", "Name / Firma", "Ansprechpartner", "Telefon",
               "E-Mail", "PLZ", "Ort", "USt-ID", "Zahlungsziel",
               "Skonto", "Status"]

    def __init__(self, app):
        super().__init__()
        self.app = app
        v = QVBoxLayout(self)

        row = QHBoxLayout()
        row.addWidget(QLabel("Suchen:"))
        self.e_search = QLineEdit()
        self.e_search.setPlaceholderText("Name, Ort, USt-ID …")
        self.e_search.textChanged.connect(self.refresh)
        row.addWidget(self.e_search, 1)
        self.b_neu = QPushButton("Lieferant anlegen …")
        self.b_neu.setProperty("class", "secondary")
        self.b_neu.clicked.connect(self._neu)
        row.addWidget(self.b_neu)
        self.b_bearbeiten = QPushButton("Bearbeiten …")
        self.b_bearbeiten.setProperty("class", "ghost")
        self.b_bearbeiten.setEnabled(False)
        self.b_bearbeiten.clicked.connect(self._bearbeiten)
        row.addWidget(self.b_bearbeiten)
        self.b_loeschen = QPushButton("Löschen")
        self.b_loeschen.setProperty("class", "ghost")
        self.b_loeschen.setEnabled(False)
        self.b_loeschen.clicked.connect(self._loeschen)
        row.addWidget(self.b_loeschen)
        v.addLayout(row)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(len(self.SPALTEN))
        self.tree.setHeaderLabels(self.SPALTEN)
        self.tree.setAlternatingRowColors(True)
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tree.setSortingEnabled(True)
        editable_columns(self.tree)
        from ui.responsive_tables import dynamische_spalten
        dynamische_spalten(self.tree)
        self.tree.itemSelectionChanged.connect(self._sel_changed)
        self.tree.itemDoubleClicked.connect(lambda *_: self._bearbeiten())
        v.addWidget(self.tree, 1)

        # Rechtsklick: Standardmenü (Kopieren) + Spaltenauswahl
        from ui.context_menu import (attach_standard_context_menu,
                                     attach_keyboard_navigation)
        from ui.spalten_wahl import installiere_spaltenwahl
        installiere_spaltenwahl(self.tree, "wws.lieferanten")
        attach_standard_context_menu(
            self.tree,
            actions=[
                ("Bearbeiten …", self._bearbeiten,
                 lambda: bool(self.tree.selectedItems())),
                ("Neuer Lieferant …", self._neu),
                None,
                ("Löschen", self._loeschen,
                 lambda: bool(self.tree.selectedItems())),
            ])
        attach_keyboard_navigation(self.tree, on_open=self._bearbeiten)

        self.refresh()

    # -------------------------------------------------- Hilfsfunktionen
    def _sel_lieferant(self, quiet=False):
        sel = self.tree.selectedItems()
        if not sel:
            if not quiet:
                QMessageBox.information(self, "Lieferanten",
                                        "Bitte einen Lieferanten auswählen.")
            return None
        nr = sel[0].text(0)
        return next((l for l in load_lieferanten()
                     if l.get("lieferantennr") == nr), None)

    def _sel_changed(self):
        hat = bool(self.tree.selectedItems())
        self.b_bearbeiten.setEnabled(hat)
        self.b_loeschen.setEnabled(hat)

    def refresh(self, *_):
        q = self.e_search.text().strip().lower() \
            if hasattr(self, "e_search") else ""
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        for l in load_lieferanten():
            hay = " ".join(str(l.get(k, "")) for k in
                           ("name", "ort", "ust_id", "lieferantennr",
                            "ansprechpartner")).lower()
            if q and q not in hay:
                continue
            node = QTreeWidgetItem([
                l.get("lieferantennr", ""), l.get("name", ""),
                l.get("ansprechpartner", ""), l.get("telefon", ""),
                l.get("email", ""), l.get("plz", ""), l.get("ort", ""),
                l.get("ust_id", ""),
                f"{l.get('zahlungsziel_tage', 0):g} Tage",
                f"{_f(l.get('skonto_prozent')):.2f} %".replace(".", ","),
                l.get("status", "Aktiv")])
            if str(l.get("status", "Aktiv")).lower() != "aktiv":
                node.setForeground(10, Qt.gray)
            self.tree.addTopLevelItem(node)
        self.tree.setSortingEnabled(True)

    # -------------------------------------------------- Aktionen
    def _neu(self):
        dlg = LieferantenDialog(self)
        if dlg.exec() == QDialog.Accepted:
            self.refresh()

    def _bearbeiten(self):
        l = self._sel_lieferant()
        if not l:
            return
        if l.get('quelle_firma'):
            QMessageBox.information(self, 'Lieferanten',
                'Dieser Lieferant ist mit einem Firmenprofil verknüpft. '
                'Änderungen bitte unter Einstellungen → Firma & Logo vornehmen.')
            return
        dlg = LieferantenDialog(self, lieferant=l)
        if dlg.exec() == QDialog.Accepted:
            self.refresh()

    def _loeschen(self):
        l = self._sel_lieferant()
        if not l:
            return
        if QMessageBox.question(
                self, "Löschen",
                f"Lieferant '{l.get('name')}' löschen?") != QMessageBox.Yes:
            return
        alle = load_lieferanten()
        save_lieferanten([x for x in alle
                          if not x.get('quelle_firma') and x.get("id") != l.get("id")])
        self.refresh()


# ---------------------------------------------------------------- Dialog
class LieferantenDialog(QDialog):
    """Stammdaten-Dialog (neu/bearbeiten)."""

    def __init__(self, parent=None, lieferant=None):
        super().__init__(parent)
        self.setWindowTitle("Lieferant bearbeiten" if lieferant
                            else "Neuer Lieferant")
        fit_to_screen(self, 560, 640, min_w=520, min_h=520)
        self._alt = lieferant
        v = QVBoxLayout(self)
        gb = QGroupBox("Stammdaten")
        f = QFormLayout(gb)

        self.e_name = QLineEdit((lieferant or {}).get("name", ""))
        self.e_ansprech = QLineEdit((lieferant or {}).get("ansprechpartner", ""))
        f.addRow("Name / Firma:*", self.e_name)
        f.addRow("Ansprechpartner:", self.e_ansprech)
        self.e_strasse = QLineEdit((lieferant or {}).get("strasse", ""))
        f.addRow("Straße:", self.e_strasse)
        prow = QHBoxLayout()
        self.e_plz = QLineEdit((lieferant or {}).get("plz", ""))
        self.e_plz.setFixedWidth(90)
        self.e_ort = QLineEdit((lieferant or {}).get("ort", ""))
        prow.addWidget(self.e_plz)
        prow.addWidget(self.e_ort, 1)
        f.addRow("PLZ / Ort:", prow)
        self.e_land = QLineEdit((lieferant or {}).get("land", "Deutschland"))
        f.addRow("Land:", self.e_land)
        self.e_telefon = QLineEdit((lieferant or {}).get("telefon", ""))
        self.e_email = QLineEdit((lieferant or {}).get("email", ""))
        f.addRow("Telefon:", self.e_telefon)
        f.addRow("E-Mail:", self.e_email)
        self.e_web = QLineEdit((lieferant or {}).get("web", ""))
        f.addRow("Web:", self.e_web)
        self.e_ust = QLineEdit((lieferant or {}).get("ust_id", ""))
        self.e_ust.setPlaceholderText("DE123456789")
        f.addRow("USt-ID:", self.e_ust)
        v.addWidget(gb)

        gb2 = QGroupBox("Zahlungs- & Lieferkonditionen")
        f2 = QFormLayout(gb2)
        zrow = QHBoxLayout()
        self.sp_ziel = QSpinBox()
        self.sp_ziel.setRange(0, 180)
        self.sp_ziel.setSuffix(" Tage")
        self.sp_ziel.setValue(int((lieferant or {}).get("zahlungsziel_tage", 14)))
        zrow.addWidget(QLabel("Zahlungsziel:"))
        zrow.addWidget(self.sp_ziel)
        zrow.addSpacing(16)
        self.d_skonto = QDoubleSpinBox()
        self.d_skonto.setRange(0, 30)
        self.d_skonto.setDecimals(2)
        self.d_skonto.setSuffix(" %")
        self.d_skonto.setValue(_f((lieferant or {}).get("skonto_prozent")))
        zrow.addWidget(QLabel("Skonto:"))
        zrow.addWidget(self.d_skonto)
        self.sp_skonto_tage = QSpinBox()
        self.sp_skonto_tage.setRange(0, 180)
        self.sp_skonto_tage.setSuffix(" Tage")
        self.sp_skonto_tage.setValue(
            int((lieferant or {}).get("skonto_tage", 0)))
        zrow.addWidget(self.sp_skonto_tage)
        zrow.addStretch()
        f2.addRow(zrow)
        self.e_konditionen = QLineEdit((lieferant or {}).get("lieferkonditionen", ""))
        self.e_konditionen.setPlaceholderText(
            "z. B. frei Haus, Mindestbestellwert 100 €, Lieferzeit 3 Tage")
        f2.addRow("Lieferkonditionen:", self.e_konditionen)
        self.t_notizen = QPlainTextEdit((lieferant or {}).get("notizen", ""))
        self.t_notizen.setFixedHeight(64)
        f2.addRow("Notizen:", self.t_notizen)
        srow = QHBoxLayout()
        self.cb_status = QComboBox()
        self.cb_status.addItems(["Aktiv", "Inaktiv"])
        self.cb_status.setCurrentText(
            (lieferant or {}).get("status", "Aktiv"))
        srow.addWidget(QLabel("Status:"))
        srow.addWidget(self.cb_status)
        srow.addStretch()
        f2.addRow(srow)
        v.addWidget(gb2)

        brow = QHBoxLayout()
        brow.addStretch()
        abbr = QPushButton("Abbrechen")
        abbr.setProperty("class", "secondary")
        abbr.clicked.connect(self.reject)
        ok = QPushButton("Speichern")
        ok.clicked.connect(self._speichern)
        brow.addWidget(abbr)
        brow.addWidget(ok)
        v.addLayout(brow)

    def _speichern(self):
        name = self.e_name.text().strip()
        if not name:
            return QMessageBox.information(self, "Lieferant",
                                           "Bitte einen Namen eingeben.")
        alle = load_lieferanten()
        daten = {
            "name": name,
            "ansprechpartner": self.e_ansprech.text().strip(),
            "strasse": self.e_strasse.text().strip(),
            "plz": self.e_plz.text().strip(),
            "ort": self.e_ort.text().strip(),
            "land": self.e_land.text().strip(),
            "telefon": self.e_telefon.text().strip(),
            "email": self.e_email.text().strip(),
            "web": self.e_web.text().strip(),
            "ust_id": self.e_ust.text().strip(),
            "zahlungsziel_tage": self.sp_ziel.value(),
            "skonto_prozent": self.d_skonto.value(),
            "skonto_tage": self.sp_skonto_tage.value(),
            "lieferkonditionen": self.e_konditionen.text().strip(),
            "notizen": self.t_notizen.toPlainText().strip(),
            "status": self.cb_status.currentText(),
        }
        if self._alt:
            rec = next((x for x in alle if x.get("id") == self._alt["id"]), None)
            if rec is None:
                QMessageBox.warning(self, "Lieferant",
                                    "Datensatz nicht mehr gefunden.")
                return
            rec.update(daten)
            nr = rec.get("lieferantennr")
        else:
            nr = next_lieferantennr_in(alle)
            import uuid
            daten.update({"id": uuid.uuid4().hex, "lieferantennr": nr})
            alle.append(daten)
        save_lieferanten(alle)
        self._nr = nr
        self.accept()


# ---------------------------------------------------------------- Auswahl
class LieferantAuswahlDialog(QDialog):
    """Lieferanten-Auswahl (für Wareneingang/Bestellung)."""

    def __init__(self, parent=None, vorwahl=""):
        super().__init__(parent)
        self.setWindowTitle("Lieferant auswählen")
        fit_to_screen(self, 520, 460, min_w=460, min_h=380)
        self.gewaehlt = None
        v = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(QLabel("Suchen:"))
        self.e_search = QLineEdit()
        self.e_search.textChanged.connect(self._filter)
        row.addWidget(self.e_search, 1)
        v.addLayout(row)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(5)
        self.tree.setHeaderLabels(["L-Nr.", "Name / Firma", "Ort",
                                   "Telefon", "Zahlungsziel"])
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tree.itemDoubleClicked.connect(lambda *_: self._ok())
        v.addWidget(self.tree, 1)

        brow = QHBoxLayout()
        brow.addStretch()
        abbr = QPushButton("Abbrechen")
        abbr.setProperty("class", "secondary")
        abbr.clicked.connect(self.reject)
        ok = QPushButton("Übernehmen")
        ok.clicked.connect(self._ok)
        brow.addWidget(abbr)
        brow.addWidget(ok)
        v.addLayout(brow)

        self._fuellen()
        if vorwahl:
            self.e_search.setText(vorwahl)

    def _fuellen(self):
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        for l in load_lieferanten():
            if str(l.get("status", "Aktiv")).lower() != "aktiv":
                continue
            self.tree.addTopLevelItem(QTreeWidgetItem([
                l.get("lieferantennr", ""), l.get("name", ""),
                l.get("ort", ""), l.get("telefon", ""),
                f"{l.get('zahlungsziel_tage', 0):g} Tage"]))
        self.tree.setSortingEnabled(True)

    def _filter(self, text):
        text = (text or "").strip().lower()
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            hay = " ".join(it.text(c) for c in range(3)).lower()
            it.setHidden(bool(text) and text not in hay)

    def _ok(self):
        sel = self.tree.selectedItems()
        if not sel:
            return QMessageBox.information(self, "Lieferant",
                                           "Bitte einen Lieferanten wählen.")
        nr = sel[0].text(0)
        self.gewaehlt = next((l for l in load_lieferanten()
                              if l.get("lieferantennr") == nr), None)
        self.accept()
