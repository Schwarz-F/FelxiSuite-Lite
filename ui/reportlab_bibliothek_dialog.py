"""Sortware-Dialog für die eigene versionierte ReportLab-Vorlagenbibliothek.

Bewusst KEIN Import des Designer-Backends: Die Dokument-UI bleibt beim Start
schnell und der Designer erhält ein eigenständiges Fenster mit eigenem Icon.
"""
from __future__ import annotations

from pathlib import Path
import json

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QHBoxLayout, QGridLayout, QInputDialog, QLabel,
    QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QHeaderView,
    QVBoxLayout, QMenu,
)

from core import storage as _storage
from integrations.reportlab_designer.vendor.sortware_library import (
    Bibliothek, VorlagenFehler, spec_pruefen,
)


def library_dir():
    return Path(_storage.data_dir()) / "vorlagen" / "reportlab_designer"


def _firmen_name(app):
    tabs = getattr(app, "tabs", None)
    pick = getattr(tabs, "company_pick", None)
    if pick is not None:
        value = str(pick.currentText() or "").strip()
        if value:
            return value
    try:
        return _storage.load_last_profile_name() or ""
    except Exception:
        return ""


class ReportLabBibliothekDialog(QDialog):
    vorlage_gewaehlt = Signal(str)
    liste_aktualisiert = Signal()

    def __init__(self, app=None, parent=None, *, eingebettet=False):
        super().__init__(parent)
        self.app = app
        self._eingebettet = bool(eingebettet)
        if eingebettet:
            # Der Bibliotheks-Controller ist nur noch ein Widget innerhalb von
            # "Design & Vorlagen". Ein eigenständiges Bibliotheksfenster darf
            # aus Sortware nicht mehr geöffnet werden.
            self.setWindowFlags(Qt.Widget)
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.setWindowTitle("ReportLab Designer – FelxiSuite Lite Vorlagen")
        if not eingebettet:
            self.resize(1020, 650)
        self._tasks = []
        self._bibliothek = Bibliothek(library_dir())

        root = QVBoxLayout(self)
        intro = QLabel("Eigene und übernommene ReportLab-Vorlagen gestalten und wiederbearbeiten. "
                       "Jeder Speichervorgang erzeugt eine wiederherstellbare Version. "
                       "Systemvorlagen werden nicht verändert. Jede Word-Vorlage erhält automatisch ein "
                       "ReportLab-Gegenstück mit ihren Absätzen, Tabellen und Formatierungen.")
        intro.setWordWrap(True)
        if not eingebettet:
            root.addWidget(intro)
        row = QHBoxLayout()
        if not eingebettet:
            row.addWidget(QLabel("Globale ReportLab-Vorlagen:"))
        # Kompatibilitätsreferenz: Bestand enthält u.U. alte Firmen-Zuordnungen.
        # Ab jetzt sind Vorlagen und Aktivierungen grundsätzlich firmenübergreifend.
        self.company = QComboBox()
        self.company.addItem("Alle Unternehmen", "")
        self.company.hide()
        row.addStretch()
        self.count = QLabel("")
        row.addWidget(self.count)
        root.addLayout(row)

        self.table = QTableWidget(0, 5, self)
        self.table.setHorizontalHeaderLabels(
            ["Vorlage", "Dokumenttyp", "Version", "Status", "Zuletzt geändert"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.itemDoubleClicked.connect(lambda *_: self.bearbeiten())
        self.table.itemSelectionChanged.connect(self._auswahl_aktualisieren)
        self.table.itemSelectionChanged.connect(
            lambda: self.vorlage_gewaehlt.emit(self.auswahl() or ""))
        self.table.setMinimumHeight(240)
        root.addWidget(self.table, 1)

        self.btn_new = QPushButton("+ Neue ReportLab-Vorlage")
        self.btn_new.clicked.connect(self.neu)
        self.btn_system = QPushButton("Systemformular übernehmen")
        self.btn_system.setToolTip("Rechnung, Angebot oder Lieferschein als neue, editierbare Kopie anlegen. Bestehende Systemvorlagen bleiben unverändert.")
        self.btn_system.clicked.connect(self.systemformular_uebernehmen)
        self.btn_import = QPushButton("JSON-Vorlage importieren")
        self.btn_import.clicked.connect(self.importieren)
        self.btn_open = QPushButton("Im Designer bearbeiten")
        self.btn_open.clicked.connect(self.bearbeiten)
        self.btn_copy = QPushButton("Duplizieren")
        self.btn_copy.clicked.connect(self.duplizieren)
        self.btn_restore = QPushButton("Version wiederherstellen")
        self.btn_restore.clicked.connect(self.wiederherstellen)
        self.btn_archive = QPushButton("Archivieren")
        self.btn_archive.clicked.connect(self.archivieren)
        self.btn_activate = QPushButton("Für Dokumenttyp aktivieren")
        self.btn_activate.setToolTip("Diese Vorlage bei der ReportLab-Ausgabe des gewählten Dokumenttyps verwenden.")
        self.btn_activate.clicked.connect(self.aktivieren)
        self.btn_default = QPushButton("Standardvorlage nutzen")
        self.btn_default.setToolTip("Designer-Zuordnung aufheben; bestehende PDF-Vorlage wieder verwenden.")
        self.btn_default.clicked.connect(self.standard_wiederherstellen)
        refresh = QPushButton("Aktualisieren")
        refresh.clicked.connect(self.refresh)
        done = QPushButton("Schließen")
        done.clicked.connect(self.close)

        # Nur die drei häufigen Aktionen zeigen; Verwaltung im Menü bündeln.
        compact = QHBoxLayout()
        for button in (self.btn_new, self.btn_open, self.btn_activate):
            compact.addWidget(button)
        self.mehr = QPushButton("Weitere Aktionen ▾")
        menu = QMenu(self.mehr)
        self._menu_actions = []
        for button in (self.btn_copy, self.btn_restore, self.btn_archive,
                       self.btn_default, self.btn_import, refresh):
            action = menu.addAction(button.text(), button.click)
            action.setEnabled(button.isEnabled())
            self._menu_actions.append((button, action))
            button.hide()
        self.btn_system.hide()  # Gegenstücke sind bereits automatisch vorhanden.
        self.mehr.setMenu(menu)
        compact.addWidget(self.mehr)
        if not eingebettet:
            compact.addWidget(done)
        root.addLayout(compact)

        self._watch = QTimer(self)
        self._watch.setInterval(1100)
        self._watch.timeout.connect(self._check_processes)
        self.refresh()

    def refresh(self, *_):
        # Sortware kann zwischen separaten Datenverzeichnissen wechseln;
        # ein altes Dialogobjekt darf nie weiter in der vorherigen Ablage speichern.
        aktuell = library_dir().resolve()
        if self._bibliothek.root != aktuell:
            self._bibliothek = Bibliothek(aktuell)
        ident = self.auswahl()
        try:
            from integrations.reportlab_designer.system_templates import alle_systemvorlagen_sichern
            alle_systemvorlagen_sichern(self._bibliothek)
            entries = self._bibliothek.liste()
            self.table.setRowCount(len(entries))
            for row, m in enumerate(entries):
                fields = [m.get("name", ""), m.get("dokumenttyp", ""),
                          f"v{m.get('revision', 1)}",
                          m.get("status", "Entwurf"), m.get("geaendert", "")]
                for col, value in enumerate(fields):
                    item = QTableWidgetItem(str(value))
                    item.setData(Qt.UserRole, m["id"])
                    self.table.setItem(row, col, item)
                if m["id"] == ident:
                    self.table.selectRow(row)
            if entries and not self.auswahl():
                self.table.setCurrentCell(0, 0)
                self.table.selectRow(0)
            self.count.setText(f"{len(entries)} globale Vorlagen · Benutzerablage")
            errors = getattr(self._bibliothek, "konvertierungsfehler", {})
            if errors:
                self.count.setText(self.count.text() + f" · {len(errors)} nicht konvertierbar")
            self._auswahl_aktualisieren()
            self.liste_aktualisiert.emit()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Vorlagenbibliothek", str(exc))

    def _auswahl_aktualisieren(self):
        selected = bool(self.auswahl())
        for name in ("btn_open", "btn_copy", "btn_restore", "btn_archive",
                     "btn_activate", "btn_default"):
            btn = getattr(self, name, None)
            if btn is not None:
                btn.setEnabled(selected)
        for button, action in self._menu_actions:
            action.setEnabled(button.isEnabled())
        if selected:
            try:
                notes = self._bibliothek.hole(self.auswahl())["spec"].get("conversion_notes", [])
                notes = list(notes) + [f"{key}: {reason}" for key, reason in
                         getattr(self._bibliothek, "konvertierungsfehler", {}).items()]
                self.count.setToolTip("\n".join(notes))
            except (OSError, VorlagenFehler):
                pass

    def waehlen(self, ident):
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.data(Qt.UserRole) == ident:
                self.table.selectRow(row)
                self.table.setCurrentCell(row, 0)
                return True
        return False

    def auswahl(self):
        row = self.table.currentRow()
        item = self.table.item(row, 0) if row >= 0 else None
        return item.data(Qt.UserRole) if item else None

    def _starten(self, ident):
        try:
            from integrations.reportlab_designer.field_catalog import exportieren
            exportieren(self._bibliothek.root)
            from integrations.reportlab_designer.launcher import starten
            proc = starten(ident, self._bibliothek.root)
            self._tasks.append(proc)
            self._watch.start()
        except (OSError, VorlagenFehler) as exc:
            QMessageBox.warning(self, "Designer starten", str(exc))

    def _check_processes(self):
        aktive = [proc for proc in self._tasks if proc.poll() is None]
        catalog = self._bibliothek.root / "katalog.json"
        aktualisiert = catalog.stat().st_mtime_ns if catalog.exists() else None
        if len(aktive) != len(self._tasks) or aktualisiert != getattr(self, "_last_catalog_stamp", None):
            self.refresh()
        self._last_catalog_stamp = aktualisiert
        self._tasks = aktive
        if not aktive:
            self._watch.stop()

    def neu(self):
        name, ok = QInputDialog.getText(self, "Neue Vorlage", "Name der Vorlage:")
        if not ok or not name.strip():
            return
        dokumenttyp, ok = QInputDialog.getText(self, "Dokumenttyp", "Dokumenttyp (optional):")
        if not ok:
            return
        try:
            owner = str(getattr(getattr(self.app, "session", None), "login", "") or "")
            meta = self._bibliothek.anlegen(name, dokumenttyp=dokumenttyp,
                                            unternehmen="",
                                            eigentuemer=owner)
        except (VorlagenFehler, OSError) as exc:
            return QMessageBox.warning(self, "Neue Vorlage", str(exc))
        self.refresh()
        self.waehlen(meta["id"])
        self._starten(meta["id"])

    def systemformular_uebernehmen(self):
        """Editierbaren Layout-Nachbau anlegen, ohne den aktiven PDF-Builder zu ändern."""
        from integrations.reportlab_designer.system_templates import (
            VORLAGEN, vorlage_in_bibliothek_uebernehmen)
        typ, ok = QInputDialog.getItem(
            self, "Systemformular übernehmen", "Welches ReportLab-Formular?",
            list(VORLAGEN), 0, False)
        if not ok:
            return
        try:
            from pdfs.a4 import load_design
            meta = vorlage_in_bibliothek_uebernehmen(
                self._bibliothek, typ,
                unternehmen="",
                design=load_design(),
                eigentuemer=str(getattr(getattr(self.app, "session", None), "login", "") or ""))
        except (OSError, ValueError, TypeError) as exc:
            return QMessageBox.warning(self, "Systemformular übernehmen", str(exc))
        self.refresh()
        self.waehlen(meta["id"])
        self._starten(meta["id"])

    def importieren(self):
        """Vorhandene Standalone-Designer-JSONs sicher übernehmen."""
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Designer-Vorlage importieren", "", "ReportLab Designer JSON (*.json)")
        if not file_path:
            return
        try:
            with open(file_path, encoding="utf-8") as fh:
                spec = spec_pruefen(json.load(fh))
            name = str(spec.get("name") or Path(file_path).stem).strip()
            meta = self._bibliothek.anlegen(
                name, unternehmen="",
                spec=spec)
        except (OSError, ValueError) as exc:
            return QMessageBox.warning(self, "Vorlage importieren", str(exc))
        self.refresh()
        self.waehlen(meta["id"])
        self._starten(meta["id"])

    def bearbeiten(self):
        ident = self.auswahl()
        if not ident:
            return QMessageBox.information(self, "Vorlagen", "Bitte eine Vorlage auswählen.")
        self._starten(ident)

    def duplizieren(self):
        ident = self.auswahl()
        if not ident:
            return
        original = self._bibliothek.hole(ident)["meta"]
        name, ok = QInputDialog.getText(self, "Vorlage duplizieren", "Name:",
                                        text=original["name"] + " – Kopie")
        if not ok or not name.strip():
            return
        try:
            meta = self._bibliothek.duplizieren(ident, name)
        except (VorlagenFehler, OSError) as exc:
            return QMessageBox.warning(self, "Duplizieren", str(exc))
        self.refresh()
        self.waehlen(meta["id"])
        self._starten(meta["id"])

    def wiederherstellen(self):
        ident = self.auswahl()
        if not ident:
            return
        meta = self._bibliothek.hole(ident)["meta"]
        if meta["revision"] <= 1:
            return QMessageBox.information(self, "Version", "Es gibt noch keine ältere Version.")
        values = [f"v{n}" for n in range(meta["revision"] - 1, 0, -1)]
        version, ok = QInputDialog.getItem(self, "Vorlage wiederherstellen",
                                            "Welche Version?", values, 0, False)
        if not ok:
            return
        try:
            self._bibliothek.wiederherstellen(ident, int(version[1:]))
        except (VorlagenFehler, OSError) as exc:
            return QMessageBox.warning(self, "Wiederherstellen", str(exc))
        self.refresh()

    def _zuordnungs_parameter(self):
        ident = self.auswahl()
        if not ident:
            raise VorlagenFehler("Bitte zuerst eine ReportLab-Vorlage auswählen.")
        meta = self._bibliothek.hole(ident)["meta"]
        from core.doktypen import load_doktypen
        types = sorted({str(key) for key in load_doktypen() if str(key).strip()})
        default = str(meta.get("dokumenttyp") or "").strip()
        if default and default not in types:
            types.insert(0, default)
        if not types:
            if not default:
                raise VorlagenFehler("Kein Dokumenttyp registriert.")
            types = [default]
        chosen, ok = QInputDialog.getItem(self, "Vorlage zuordnen",
                                          "Dokumenttyp (firmenübergreifend):",
                                          types, types.index(default) if default in types else 0, False)
        if not ok:
            raise VorlagenFehler("Auswahl abgebrochen.")
        return ident, chosen, ""

    def aktivieren(self):
        try:
            ident, typ, firma = self._zuordnungs_parameter()
            if QMessageBox.question(
                    self, "Designer-Vorlage aktivieren",
                    f"Die Vorlage wird künftig für ReportLab-Dokumente vom Typ „{typ}“"
                    " für alle Unternehmen verwendet. Fortfahren?"
                    ) != QMessageBox.Yes:
                return
            self._bibliothek.zuordnen(ident, typ, firma)
            self.refresh()
            QMessageBox.information(self, "ReportLab", "Vorlage aktiviert. Die bisherige Standardvorlage bleibt erhalten.")
        except (VorlagenFehler, ValueError, OSError) as exc:
            QMessageBox.warning(self, "ReportLab", str(exc))

    def standard_wiederherstellen(self):
        try:
            _ident, typ, firma = self._zuordnungs_parameter()
            self._bibliothek.zuordnen(None, typ, firma)
            self.refresh()
            QMessageBox.information(self, "ReportLab", "Für diesen Dokumenttyp gilt wieder die Standardvorlage.")
        except (VorlagenFehler, ValueError, OSError) as exc:
            QMessageBox.warning(self, "ReportLab", str(exc))

    def archivieren(self):
        ident = self.auswahl()
        if not ident:
            return
        if QMessageBox.question(self, "Vorlage archivieren",
                                "Vorlage aus der aktiven Liste entfernen? Alle Versionen bleiben erhalten.") != QMessageBox.Yes:
            return
        try:
            self._bibliothek.archivieren(ident)
        except (VorlagenFehler, OSError) as exc:
            return QMessageBox.warning(self, "Archivieren", str(exc))
        self.refresh()
