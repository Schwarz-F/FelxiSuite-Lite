"""Einstellungen -> Anpassbarkeit: zentrale Orientierung und Ansichtsverwaltung.

Die Liste zeigt bewusst den tatsachlichen Ausbaustand. Die vorhandenen
Fach-Editoren bleiben zustaendig; keine zweite abweichende Konfiguration.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
    QInputDialog,
)

from core import ansichtsprofile
from core.anpassbarkeit_registry import REGISTRY
from settings import load_ui_state, save_ui_state


_STATUS = {"verfuegbar": "Bearbeitbar", "teilweise": "Teilweise", "geplant": "Geplant"}


class AnpassbarkeitPanel(QWidget):
    def __init__(self, app, owner=None):
        super().__init__()
        self.app = app
        self.owner = owner
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(10)

        titel = QLabel("FelxiSuite Lite anpassen")
        titel.setStyleSheet("font-size: 17px; font-weight: 600;")
        layout.addWidget(titel)
        hinweis = QLabel(
            "Felder, Ansichten und Regeln werden schrittweise ueber gemeinsame "
            "Konfigurationsmodelle einstellbar. Bereits vorhandene Fach-Editoren "
            "bleiben die einzige Speicherstelle. Noch nicht bearbeitbare "
            "Bereiche sind ehrlich als Teilumsetzung gekennzeichnet.")
        hinweis.setWordWrap(True)
        layout.addWidget(hinweis)

        self.suche = QLineEdit()
        self.suche.setPlaceholderText("Anpassungsbereiche durchsuchen …")
        self.suche.textChanged.connect(self._bereiche_laden)
        layout.addWidget(self.suche)
        self.bereiche = QTreeWidget()
        self.bereiche.setColumnCount(3)
        self.bereiche.setHeaderLabels(("Bereich", "Stand", "Anpassungsmöglichkeiten"))
        self.bereiche.setRootIsDecorated(False)
        self.bereiche.setAlternatingRowColors(False)
        self.bereiche.itemDoubleClicked.connect(lambda *_: self.editor_oeffnen())
        layout.addWidget(self.bereiche, 2)
        btns = QHBoxLayout()
        self.oeffnen = QPushButton("Ausgewählten Editor öffnen")
        self.oeffnen.clicked.connect(self.editor_oeffnen)
        btns.addWidget(self.oeffnen)
        btns.addStretch()
        layout.addLayout(btns)

        box = QGroupBox("Gespeicherte Tabellenansichten")
        box_lay = QVBoxLayout(box)
        inf = QLabel(
            "An jeder Tabelle mit Spaltenauswahl: Rechtsklick auf die "
            "Spaltenüberschrift → Gespeicherte Ansichten. Dort neue Ansichten "
            "anlegen, umschalten oder gezielt aktualisieren. "
            "Hier können bestehende Ansichten umbenannt oder gelöscht werden.")
        inf.setWordWrap(True)
        box_lay.addWidget(inf)
        self.profile = QTreeWidget()
        self.profile.setColumnCount(2)
        self.profile.setHeaderLabels(("Tabelle", "Ansicht"))
        self.profile.setRootIsDecorated(False)
        self.profile.setAlternatingRowColors(False)
        self.profile.setMinimumHeight(110)
        box_lay.addWidget(self.profile, 1)
        profile_btns = QHBoxLayout()
        self.refresh_btn = QPushButton("Aktualisieren")
        self.refresh_btn.clicked.connect(self._profile_laden)
        self.rename_btn = QPushButton("Umbenennen …")
        self.rename_btn.clicked.connect(self.profil_umbenennen)
        self.delete_btn = QPushButton("Löschen …")
        self.delete_btn.clicked.connect(self.profil_loeschen)
        for b in (self.refresh_btn, self.rename_btn, self.delete_btn):
            profile_btns.addWidget(b)
        profile_btns.addStretch()
        box_lay.addLayout(profile_btns)
        layout.addWidget(box, 1)

        self._bereiche_laden()
        self._profile_laden()

    def _bereiche_laden(self, *_):
        old = self.bereiche.currentItem()
        selected = old.data(0, Qt.UserRole) if old is not None else None
        self.bereiche.clear()
        for bereich in REGISTRY.suche(self.suche.text()):
            item = QTreeWidgetItem((bereich.titel,
                 _STATUS.get(bereich.status, bereich.status),
                 ", ".join(bereich.eigenschaften)))
            item.setData(0, Qt.UserRole, bereich.id)
            item.setToolTip(0, bereich.beschreibung)
            self.bereiche.addTopLevelItem(item)
            if selected == bereich.id:
                self.bereiche.setCurrentItem(item)
        for index in range(3):
            self.bereiche.resizeColumnToContents(index)

    def editor_oeffnen(self):
        item = self.bereiche.currentItem()
        if item is None:
            return
        bereich = REGISTRY.holen(item.data(0, Qt.UserRole))
        if bereich.status == "geplant":
            QMessageBox.information(self, "Noch in Entwicklung", bereich.beschreibung)
            return
        if bereich.id == "oberflaeche.tabellenansichten":
            self.profile.setFocus()
            return
        if bereich.hauptseite == "Einstellungen":
            if self.owner is None:
                return
            ziel = self.owner.sub
            for i in range(ziel.count()):
                if ziel.tabText(i) == bereich.unterseite:
                    ziel.setCurrentIndex(i)
                    return
        elif bereich.hauptseite == "Dokumente & Vorlagen":
            if hasattr(self.app, "_dokumente_untersite"):
                self.app._dokumente_untersite(bereich.unterseite)
                return
        QMessageBox.information(self, "Bereich derzeit nicht erreichbar",
                                bereich.beschreibung)

    def _profile_laden(self):
        self.profile.clear()
        try:
            state = load_ui_state()
            for key in ansichtsprofile.tabellen_mit_profilen(state):
                for eintrag in ansichtsprofile.alle(state, key):
                    item = QTreeWidgetItem((key, eintrag["name"]))
                    item.setData(0, Qt.UserRole, (key, eintrag["id"]))
                    self.profile.addTopLevelItem(item)
        except ValueError as exc:
            QMessageBox.warning(self, "Tabellenansichten", str(exc))

    def _auswahl(self):
        item = self.profile.currentItem()
        if item is None:
            QMessageBox.information(self, "Tabellenansichten",
                "Bitte eine gespeicherte Ansicht in der Liste auswählen.")
            return None
        return item.data(0, Qt.UserRole)

    def profil_umbenennen(self):
        auswahl = self._auswahl()
        if not auswahl:
            return
        key, ident = auswahl
        name, ok = QInputDialog.getText(self, "Ansicht umbenennen",
                             "Neuer Ansichtsname:", text=self.profile.currentItem().text(1))
        if not ok:
            return
        try:
            save_ui_state(ansichtsprofile.umbenennen(load_ui_state(), key, ident, name))
        except (ValueError, KeyError) as exc:
            QMessageBox.warning(self, "Tabellenansichten", str(exc))
            return
        self._profile_laden()

    def profil_loeschen(self):
        auswahl = self._auswahl()
        if not auswahl:
            return
        key, ident = auswahl
        if QMessageBox.question(
                self, "Ansicht löschen",
                "Diese gespeicherte Tabellenansicht löschen? "
                "Die aktuelle Tabellenanzeige bleibt unverändert.",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            save_ui_state(ansichtsprofile.loeschen(load_ui_state(), key, ident))
        except (ValueError, KeyError) as exc:
            QMessageBox.warning(self, "Tabellenansichten", str(exc))
            return
        self._profile_laden()
