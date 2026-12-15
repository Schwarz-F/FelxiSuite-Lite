"""Konfigurierbare Tastatur-Shortcuts für die Kasse, mit Profilverwaltung.
Profile werden in kasse.json gespeichert (Keys 'shortcut_profile' und
'aktives_shortcut_profil') und im Untertab 'Shortcuts' der
Kassenverwaltung gepflegt."""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QShortcut, QKeySequence
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QComboBox,
    QTableWidget, QTableWidgetItem, QInputDialog,
    QMessageBox, QHeaderView,
)

from core import storage as _S
from core.storage import _load, _save
from ui.sizing import volle_hoehe_fuer
# KEIN modulweites 'from ui.tastatur import ...' - ui.tastatur importiert
# selbst pos.shortcuts (Kasse-Aktionen): zirkulär. Der Import der
# gemeinsamen KeySequenceEdit-Klasse erfolgt lazy im Panel-Konstruktor.

AKTIONEN = [
    ("bar",         "Barzahlung starten"),
    ("karte",       "Kartenzahlung starten"),
    ("split",       "Zahlung aufteilen"),
    ("rechnung",    "Auf Rechnung (Kunde nötig)"),
    ("suche",       "Produktsuche fokussieren"),
    ("gruppe",      "Sammelgruppe laden"),
    ("menge_plus",  "Menge +1 (gewählte Position)"),
    ("menge_minus", "Menge −1 (gewählte Position)"),
    ("entfernen",   "Position entfernen"),
    ("leeren",      "Warenkorb leeren"),
    ("rabatt",      "Rabattfeld fokussieren"),
    ("belege", "Kassenbelege öffnen"),
]

DEFAULT_SHORTCUTS = {
    "bar": "F2", "karte": "F3", "split": "F4", "rechnung": "F5",
    "suche": "Ctrl+F", "gruppe": "F6", "menge_plus": "+",
    "menge_minus": "-", "entfernen": "Del", "leeren": "Ctrl+Del",
    "rabatt": "F7","belege": "F8",
}


def load_shortcut_profile():
    return _load(_S.KASSE_PATH, "shortcut_profile",
                 {"Standard": dict(DEFAULT_SHORTCUTS)})


def save_shortcut_profile(p):
    _save(_S.KASSE_PATH, "shortcut_profile", p)


def aktives_profil():
    return _load(_S.KASSE_PATH, "aktives_shortcut_profil", "Standard")


def set_aktives_profil(name):
    _save(_S.KASSE_PATH, "aktives_shortcut_profil", name)


class ShortcutManager:
    """Bindet die konfigurierten Shortcuts an die KasseTab-Aktionen."""

    def __init__(self, kasse_tab):
        self.kasse = kasse_tab
        self._shortcuts = []
        self.reload()

    def _slots(self):
        k = self.kasse
        return {
            "bar":         lambda: k._kassieren("bar"),
            "karte":       lambda: k._kassieren("karte"),
            "split":       lambda: k._kassieren("split"),
            "rechnung":    lambda: k._kassieren("rechnung"),
            "suche":       lambda: (k.e_search.setFocus(),
                                    k.e_search.selectAll()),
            "gruppe":      k._gruppe_laden,
            "menge_plus":  lambda: k._change_qty(1),
            "menge_minus": lambda: k._change_qty(-1),
            "entfernen":   k._remove,
            "leeren":      k._clear,
            "rabatt":      lambda: k.e_rabatt.setFocus(),
            "belege":      k._belege_oeffnen,
        }

    def reload(self):
        for sc in self._shortcuts:
            sc.setParent(None)
        self._shortcuts.clear()
        belegung = load_shortcut_profile().get(
            aktives_profil(), dict(DEFAULT_SHORTCUTS))
        slots = self._slots()
        for aktion, keyseq in belegung.items():
            if not keyseq or aktion not in slots:
                continue
            sc = QShortcut(QKeySequence(keyseq), self.kasse)
            sc.setContext(Qt.WidgetWithChildrenShortcut)  # nur im Kassen-Tab
            sc.activated.connect(slots[aktion])
            self._shortcuts.append(sc)


class ShortcutsPanel(QWidget):
    """Untertab in der Kassenverwaltung: Shortcuts einstellen + Profile."""

    def __init__(self, app):
        super().__init__()
        self.app = app
        from ui.tastatur import KeySequenceEdit   # lazy (Zirkel vermeiden)
        v = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(QLabel("Profil:"))
        self.combo = QComboBox()
        self.combo.setMinimumWidth(200)
        self.combo.currentTextChanged.connect(self._load_profil)
        row.addWidget(self.combo)
        for text, slot, cls in (
                ("Neu", self._neu, "secondary"),
                ("Speichern && aktivieren", self._speichern, None),
                ("Löschen", self._loeschen, "danger")):
            b = QPushButton(text)
            if cls:
                b.setProperty("class", cls)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch()
        self.lbl_aktiv = QLabel("")
        row.addWidget(self.lbl_aktiv)
        v.addLayout(row)
        self.table = QTableWidget(len(AKTIONEN), 2)
        self.table.setHorizontalHeaderLabels(["Aktion", "Tastenkombination"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        # Spalte 'Tastenkombination' folgt ihrem Inhalt (nie kollabierbar);
        # 'Aktion' bleibt die flexible Spalte. Horizontales Scrollen ist
        # erlaubt (AsNeeded), damit nichts abgeschnitten wird, wenn der
        # Viewport schmaler ist als die Kombi-Spalte (Nutzer-Screenshot:
        # Kombi-Felder ohne Beschriftung, Kopf '…bination' angeschnitten).
        self.table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeToContents)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        # Panel-Mindestbreite = Spalte 0 (Stretch-Spalte bekommt sinnvolles
        # Minimum) + Kombi-Spalte (echte Content-Breite) + Rand. Der
        # übergeordnete Scrollbereich scrollt dann bei schmalen Fenstern,
        # statt Inhalte abzuschneiden.
        def _panel_min_breite():
            hh = self.table.horizontalHeader()
            need = hh.sectionSize(0) + hh.sectionSize(1) + 48
            self.setMinimumWidth(max(int(need), 560))

        QTimer.singleShot(0, _panel_min_breite)
        # Panel-Mindesthöhe: volle Tabelle + Hinweiszeile – sonst quetscht
        # das übergeordnete Layout den unteren Hinweistext weg (Nutzer-Fehler:
        # 'Text unten abgeschnitten / Zeile zu kurz').
        QTimer.singleShot(0, lambda: volle_hoehe_fuer(self))
        for i, (key, label) in enumerate(AKTIONEN):
            it = QTableWidgetItem(label)
            it.setData(Qt.UserRole, key)
            it.setFlags(it.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(i, 0, it)
            self.table.setCellWidget(i, 1, KeySequenceEdit())
        v.addWidget(self.table, 1)
        hint = QLabel("Die Shortcuts gelten im Kassen-Tab. 'Speichern & "
                      "aktivieren' übernimmt die Belegung sofort. Ein leeres "
                      "Feld deaktiviert die jeweilige Aktion.")
        hint.setStyleSheet("color: #8a8a8a;")
        hint.setWordWrap(True)
        v.addWidget(hint)
        self.refresh()

    def refresh(self):
        cur = self.combo.currentText() or aktives_profil()
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItems(sorted(load_shortcut_profile().keys()))
        self.combo.blockSignals(False)
        if self.combo.findText(cur) >= 0:
            self.combo.setCurrentText(cur)
        self._load_profil(self.combo.currentText())
        self.lbl_aktiv.setText(f"Aktiv: {aktives_profil()}")

    def _load_profil(self, name):
        belegung = load_shortcut_profile().get(name, dict(DEFAULT_SHORTCUTS))
        for i, (key, _label) in enumerate(AKTIONEN):
            self.table.cellWidget(i, 1).setKeySequence(
                QKeySequence(belegung.get(key, "")))

    def _neu(self):
        name, ok = QInputDialog.getText(self, "Neues Profil", "Name:")
        if not ok or not name.strip():
            return
        p = load_shortcut_profile()
        if name.strip() in p:
            return QMessageBox.warning(self, "Profil",
                                       "Ein Profil mit diesem Namen existiert.")
        p[name.strip()] = dict(DEFAULT_SHORTCUTS)
        save_shortcut_profile(p)
        self.refresh()
        self.combo.setCurrentText(name.strip())

    def _speichern(self):
        name = self.combo.currentText()
        if not name:
            return
        belegung, benutzt = {}, set()
        for i, (key, label) in enumerate(AKTIONEN):
            seq = self.table.cellWidget(i, 1).keySequence().toString()
            if seq and seq in benutzt:
                return QMessageBox.warning(
                    self, "Konflikt",
                    f"'{seq}' ist mehrfach vergeben (zuletzt: {label}).")
            if seq:
                benutzt.add(seq)
            belegung[key] = seq
        p = load_shortcut_profile()
        p[name] = belegung
        save_shortcut_profile(p)
        set_aktives_profil(name)
        kasse = getattr(self.app, "kasse_tab", None)
        if kasse and getattr(kasse, "shortcut_manager", None):
            kasse.shortcut_manager.reload()
        self.lbl_aktiv.setText(f"Aktiv: {name}")
        QMessageBox.information(self, "Shortcuts",
                                f"Profil '{name}' gespeichert und aktiviert.")

    def _loeschen(self):
        name = self.combo.currentText()
        if name == "Standard":
            return QMessageBox.warning(self, "Löschen",
                                       "Das Profil 'Standard' bleibt erhalten.")
        if not name:
            return
        if QMessageBox.question(self, "Löschen",
                                f"Profil '{name}' löschen?") != QMessageBox.Yes:
            return
        p = load_shortcut_profile()
        p.pop(name, None)
        save_shortcut_profile(p)
        if aktives_profil() == name:
            set_aktives_profil("Standard")
            kasse = getattr(self.app, "kasse_tab", None)
            if kasse and getattr(kasse, "shortcut_manager", None):
                kasse.shortcut_manager.reload()
        self.refresh()