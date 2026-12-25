"""Gemeinsamer Eigenschafts-Editor für Kunden- und Artikelverwaltung.

Nutzt die Felddefinitionen/Validierung aus dem Formulardesigner für
Aufträge und Dokumente und speichert sie zentral über SQLite.
"""
import re
import unicodedata
from copy import deepcopy

from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel, QPushButton,
    QLineEdit, QPlainTextEdit, QCheckBox, QComboBox, QTabWidget,
    QScrollArea, QDialog, QDialogButtonBox, QMessageBox, QInputDialog,
    QTableWidget, QTableWidgetItem, QAbstractItemView, QHeaderView,
    QSplitter, QGroupBox, QGridLayout,
)

from core.formular_schema import feld_sichtbar, form_werte
from core.stammdaten_eigenschaften import (
    FELDTYPEN, laden, speichern, validiere, vereine_werte, sichtbare_felder, modus_sichtbar,
)
from ui.formular_zeitfelder import DatumFeld, UhrzeitFeld


def _key_vorschlag(label):
    name = unicodedata.normalize("NFKD", label.lower())
    name = "".join(c for c in name if not unicodedata.combining(c))
    name = re.sub(r"[^a-z0-9_]+", "_", name).strip("_")
    return ("feld_" + name) if name else "feld_neu"


class FeldBearbeitenDialog(QDialog):
    def __init__(self, feld, felder, tabs, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Eigenschaft bearbeiten" if feld else "Eigenschaft hinzufügen")
        self.setMinimumWidth(470)
        self._mapping_ziel = getattr(parent, 'ziel', 'kunden')
        feld = dict(feld or {})
        self.alt_key = feld.get("key")
        self.ergebnis = None
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.label = QLineEdit(str(feld.get("label", "")))
        self.label.setPlaceholderText("z. B. Kundengruppe, Material, Farbe")
        form.addRow("Bezeichnung:", self.label)
        self.key = QLineEdit(str(feld.get("key", "")))
        self.key.setPlaceholderText("z. B. kunden.gruppe")
        # Bestehende Werte hängen an diesem Schlüssel. Umbenennung würde
        # alte Daten abkoppeln, daher Schlüssel nach Anlage unveränderlich.
        self.key.setReadOnly(bool(self.alt_key))
        if self.alt_key:
            self.key.setToolTip("Der Schlüssel ist nach dem Anlegen unveränderlich, damit vorhandene Werte erhalten bleiben.")
        form.addRow("Variablenschlüssel:", self.key)
        self.label.textChanged.connect(
            lambda value: self.key.setText(_key_vorschlag(value))
            if not self.alt_key and (not self.key.text() or self.key.text().startswith("feld_")) else None)
        self.typ = QComboBox()
        self.typ.addItems(FELDTYPEN)
        self.typ.setCurrentText(str(feld.get("typ") or "Text"))
        form.addRow("Feldtyp:", self.typ)
        from core.stammdaten_bereiche import alle
        self.link_quelle = QComboBox()
        for ident, name in alle():
            self.link_quelle.addItem(name, ident)
        self.link_quelle.setCurrentIndex(max(0,self.link_quelle.findData(feld.get('quelle',''))))
        form.addRow('Verknüpfter Stammdatenbereich:', self.link_quelle)
        self.link_mapping = QLineEdit(', '.join(a+'='+b for a,b in (feld.get('zuordnungen') or {}).items()))
        self.link_mapping.setPlaceholderText('name=feld_name, telefon=feld_telefon')
        self.link_mapping_button = QPushButton('Felder zuordnen …')
        self.link_mapping_button.setObjectName('stammdatenFeldmappingGUI')
        self.link_mapping_button.clicked.connect(self._mapping_auswahl)
        form.addRow('Spaltenzuordnung:', self.link_mapping_button)
        self.link_mapping.hide()
        self.tab = QComboBox()
        self.tab.addItems(tabs)
        self.tab.setCurrentText(str(feld.get("tab") or tabs[0]))
        form.addRow("Registerkarte:", self.tab)
        self.pflicht = QCheckBox("Pflichtfeld")
        self.pflicht.setChecked(bool(feld.get("pflicht")))
        form.addRow("", self.pflicht)
        self.optionen = QLineEdit(str(feld.get("optionen", "")))
        form.addRow("Auswahlwerte / Summenfelder:", self.optionen)
        self.standard = QLineEdit(str(feld.get("standard", "")))
        form.addRow("Standardwert:", self.standard)
        self.bedingungsfeld = QComboBox()
        self.bedingungsfeld.addItem("Immer sichtbar", "")
        for eintrag in felder:
            if eintrag.get("typ") == "Auswahl" and eintrag.get("key") != self.alt_key:
                self.bedingungsfeld.addItem(eintrag.get("label", eintrag["key"]), eintrag["key"])
        bed = feld.get("sichtbar_wenn") or {}
        self.bedingungsfeld.setCurrentIndex(max(0, self.bedingungsfeld.findData(bed.get("feld", ""))))
        form.addRow("Anzeigen, wenn:", self.bedingungsfeld)
        self.bedingungswerte = QLineEdit(", ".join(bed.get("werte", [])))
        self.bedingungswerte.setPlaceholderText("z. B. Geschäft, VIP")
        form.addRow("Auswahlwert(e):", self.bedingungswerte)
        lay.addLayout(form)
        from ui.bedienhinweise import als_kurzinfo
        als_kurzinfo(self.typ, "Eigenschaften stehen allen Datensätzen dieser Verwaltung zur Verfügung.")
        self.typ.currentTextChanged.connect(self._aktualisieren)
        self.bedingungsfeld.currentIndexChanged.connect(self._aktualisieren)
        self._aktualisieren()
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._speichern)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def _aktualisieren(self, *_):
        typ = self.typ.currentText()
        self.link_quelle.setEnabled(typ == 'Verknüpfung')
        self.link_mapping_button.setEnabled(typ == 'Verknüpfung')
        self.optionen.setEnabled(typ in ("Auswahl", "Summe"))
        self.optionen.setPlaceholderText("z. B. Rot, Blau, Grün" if typ == "Auswahl"
                                          else "z. B. preis, versand")
        self.standard.setEnabled(typ != "Summe")
        self.pflicht.setEnabled(typ != "Summe")
        self.bedingungswerte.setEnabled(bool(self.bedingungsfeld.currentData()))

    def _mapping_auswahl(self):
        from ui.feldmapping_dialog import FeldmappingDialog
        source = self.link_quelle.currentData()
        if not source:
            QMessageBox.information(self,'Felder zuordnen',
                'Bitte zuerst den Quellbereich auswählen.')
            return
        current = {}
        for pair in self.link_mapping.text().split(','):
            if '=' in pair:
                a,b = (part.strip() for part in pair.split('=',1))
                if a and b:
                    current[a] = b
        dialog = FeldmappingDialog(source,self._mapping_ziel,current,self)
        if dialog.exec() == QDialog.Accepted:
            self.link_mapping.setText(', '.join(a+'='+b for a,b in dialog.ergebnis().items()))

    def _speichern(self):
        key = self.key.text().strip()
        name = self.label.text().strip()
        if not name:
            QMessageBox.warning(self, "Eigenschaft", "Bitte eine Bezeichnung eintragen.")
            return
        if not key:
            QMessageBox.warning(self, "Eigenschaft", "Bitte einen Variablenschlüssel eintragen.")
            return
        self.ergebnis = {
            "key": key, "label": name, "typ": self.typ.currentText(),
            "tab": self.tab.currentText(), "pflicht": self.pflicht.isChecked(),
            "optionen": self.optionen.text().strip(), "standard": self.standard.text(),
        }
        if self.typ.currentText() == 'Verknüpfung':
            mapping = {}
            for pair in self.link_mapping.text().split(','):
                if not pair.strip(): continue
                if '=' not in pair:
                    QMessageBox.warning(self,'Verknüpfung','Bitte Quellfeld=Zielfeld verwenden.')
                    return
                source,target = (x.strip() for x in pair.split('=',1))
                mapping[source]=target
            self.ergebnis['quelle'] = self.link_quelle.currentData()
            self.ergebnis['zuordnungen'] = mapping
        if self.bedingungsfeld.currentData():
            self.ergebnis["sichtbar_wenn"] = {
                "feld": self.bedingungsfeld.currentData(),
                "werte": [v.strip() for v in self.bedingungswerte.text().split(",") if v.strip()],
            }
        self.accept()


class EigenschaftenVerwaltenDialog(QDialog):
    """Registerkarten/Felder gemeinsam verwalten; erst bei OK in SQLite schreiben."""
    def __init__(self, ziel, parent=None):
        super().__init__(parent)
        self.ziel = ziel
        self.cfg = laden(ziel)
        self.setWindowTitle("Eigene Eigenschaften – " + ("Kunden" if ziel == "kunden" else "Artikel"))
        from ui.sizing import fit_to_screen
        fit_to_screen(self, 900, 550)
        layout = QVBoxLayout(self)
        from ui.bedienhinweise import als_kurzinfo
        splitter = QSplitter(Qt.Horizontal)
        layout.addWidget(splitter, 1)

        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(8, 8, 8, 8)
        ll.addWidget(QLabel("Registerkarten"))
        self.tab_liste = QTableWidget(0, 1)
        self.tab_liste.setHorizontalHeaderLabels(["Name"])
        self.tab_liste.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tab_liste.verticalHeader().hide()
        self.tab_liste.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tab_liste.setEditTriggers(QAbstractItemView.NoEditTriggers)
        ll.addWidget(self.tab_liste, 1)
        for name, callback in (("+ Tab", self._tab_neu), ("Umbenennen", self._tab_umbenennen),
                               ("Tab entfernen", self._tab_entfernen)):
            b = QPushButton(name)
            b.clicked.connect(callback)
            ll.addWidget(b)
        splitter.addWidget(left)

        right = QWidget()
        rr = QVBoxLayout(right)
        rr.setContentsMargins(8, 8, 8, 8)
        rr.addWidget(QLabel("Eigene Eigenschaften"))
        self.field_liste = QTableWidget(0, 4)
        als_kurzinfo(self.field_liste, "Die Definition gilt für alle Datensätze. Beim Entfernen eines "
                     "Feldes bleiben bereits gespeicherte Werte erhalten.")
        self.field_liste.setHorizontalHeaderLabels(["Bezeichnung", "Schlüssel", "Typ", "Registerkarte"])
        self.field_liste.verticalHeader().hide()
        self.field_liste.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.field_liste.setSelectionMode(QAbstractItemView.SingleSelection)
        self.field_liste.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.field_liste.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.field_liste.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.field_liste.cellDoubleClicked.connect(lambda *_: self._feld_bearbeiten())
        rr.addWidget(self.field_liste, 1)
        buttonrow = QHBoxLayout()
        for name, callback in (("+ Feld", self._feld_neu), ("Bearbeiten", self._feld_bearbeiten),
                               ("Entfernen", self._feld_entfernen), ("↑", lambda: self._verschieben(-1)),
                               ("↓", lambda: self._verschieben(1))):
            b = QPushButton(name)
            b.clicked.connect(callback)
            buttonrow.addWidget(b)
        rr.addLayout(buttonrow)
        splitter.addWidget(right)
        from ui.stammdaten_splitview import splitter_absichern
        splitter_absichern(splitter, table_minimum=220, detail_minimum=310)
        splitter.setSizes([265, 635])
        self._refresh()
        self.tab_liste.cellDoubleClicked.connect(lambda *_: self._tab_umbenennen())
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._speichern)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _refresh(self):
        tab_row = self.tab_liste.currentRow()
        field_row = self.field_liste.currentRow()
        self.tab_liste.setRowCount(len(self.cfg["tabs"]))
        for i, name in enumerate(self.cfg["tabs"]):
            self.tab_liste.setItem(i, 0, QTableWidgetItem(name))
        self.field_liste.setRowCount(len(self.cfg["felder"]))
        for i, feld in enumerate(self.cfg["felder"]):
            for j, value in enumerate((feld["label"], feld["key"], feld["typ"], feld["tab"])):
                self.field_liste.setItem(i, j, QTableWidgetItem(str(value)))
        if self.cfg["tabs"]:
            self.tab_liste.selectRow(min(max(tab_row, 0), len(self.cfg["tabs"]) - 1))
        if self.cfg["felder"] and field_row >= 0:
            self.field_liste.selectRow(min(field_row, len(self.cfg["felder"]) - 1))

    def _tab_neu(self):
        name, ok = QInputDialog.getText(self, "Registerkarte hinzufügen", "Name:")
        if ok and name.strip():
            if name.strip() in self.cfg["tabs"]:
                return QMessageBox.warning(self, "Registerkarte", "Dieser Name existiert bereits.")
            self.cfg["tabs"].append(name.strip())
            self._refresh()

    def _tab_umbenennen(self):
        row = self.tab_liste.currentRow()
        if row < 0:
            return
        alt = self.cfg["tabs"][row]
        neu, ok = QInputDialog.getText(self, "Registerkarte umbenennen", "Name:", text=alt)
        if ok and neu.strip() and (neu.strip() == alt or neu.strip() not in self.cfg["tabs"]):
            self.cfg["tabs"][row] = neu.strip()
            for f in self.cfg["felder"]:
                if f["tab"] == alt:
                    f["tab"] = neu.strip()
            self._refresh()

    def _tab_entfernen(self):
        row = self.tab_liste.currentRow()
        if row < 0 or len(self.cfg["tabs"]) == 1:
            return QMessageBox.information(self, "Registerkarte", "Mindestens eine Registerkarte muss bestehen bleiben.")
        name = self.cfg["tabs"][row]
        if any(f["tab"] == name for f in self.cfg["felder"]):
            return QMessageBox.information(self, "Registerkarte", "Bitte die enthaltenen Felder zuerst verschieben oder entfernen.")
        del self.cfg["tabs"][row]
        self._refresh()

    def _feld_neu(self):
        row = self.tab_liste.currentRow()
        tab = self.cfg["tabs"][row] if row >= 0 else self.cfg["tabs"][0]
        dialog = FeldBearbeitenDialog({"tab": tab}, self.cfg["felder"], self.cfg["tabs"], self)
        if dialog.exec() == QDialog.Accepted:
            probe = deepcopy(self.cfg)
            probe["felder"].append(dialog.ergebnis)
            try:
                validiere(probe)
            except ValueError as exc:
                return QMessageBox.warning(self, "Eigenschaft", str(exc))
            self.cfg = probe
            self._refresh()
            self.field_liste.selectRow(len(self.cfg["felder"]) - 1)

    def _feld_bearbeiten(self):
        row = self.field_liste.currentRow()
        if row < 0:
            return
        dialog = FeldBearbeitenDialog(self.cfg["felder"][row], self.cfg["felder"], self.cfg["tabs"], self)
        if dialog.exec() == QDialog.Accepted:
            probe = deepcopy(self.cfg)
            probe["felder"][row] = dialog.ergebnis
            try:
                validiere(probe)
            except ValueError as exc:
                return QMessageBox.warning(self, "Eigenschaft", str(exc))
            self.cfg = probe
            self._refresh()

    def _feld_entfernen(self):
        row = self.field_liste.currentRow()
        if row < 0:
            return
        key = self.cfg["felder"][row]["key"]
        if any((f.get("sichtbar_wenn") or {}).get("feld") == key
               for f in self.cfg["felder"] if f["key"] != key):
            return QMessageBox.warning(self, "Eigenschaft", "Dieses Feld wird als Anzeigebedingung verwendet. Bitte zuerst die Bedingung entfernen.")
        if QMessageBox.question(self, "Eigenschaft entfernen",
                                "Felddefinition entfernen? Gespeicherte Datenwerte bleiben erhalten.") != QMessageBox.Yes:
            return
        del self.cfg["felder"][row]
        self._refresh()

    def _verschieben(self, offset):
        row = self.field_liste.currentRow()
        neu = row + offset
        if row < 0 or not 0 <= neu < len(self.cfg["felder"]):
            return
        felder = self.cfg["felder"]
        felder[row], felder[neu] = felder[neu], felder[row]
        self._refresh()
        self.field_liste.selectRow(neu)

    def _speichern(self):
        try:
            self.cfg = speichern(self.ziel, self.cfg)
        except (ValueError, OSError) as exc:
            return QMessageBox.warning(self, "Eigenschaften", str(exc))
        self.accept()


class EigenschaftenBereich(QWidget):
    """Als eigener Detail-Tab verwendbar; Widgets für beliebige Eigenschaftstypen."""
    def __init__(self, ziel, parent=None, *, configuration_loader=None):
        super().__init__(parent)
        self.ziel = ziel
        self._configuration_loader = configuration_loader or laden
        self.konfiguration = self._configuration_loader(ziel)
        self._originalwerte = {}
        self.modus = "einfach"
        self.widgets = {}
        self.rows = {}
        self._einbau_host = None
        self._einbau_standard = "Stammdaten"
        self._einbau_gruppen = []
        self._einbau_grid_start = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        bar = QHBoxLayout()
        info = QLabel("Weitere Stammdatenfelder")
        bar.addWidget(info)
        bar.addStretch(1)
        self.b_verwalten = QPushButton("Felder verwalten …")
        self.b_verwalten.setToolTip("Eigenschaften und Registerkarten für alle Datensätze festlegen")
        self.b_verwalten.clicked.connect(self._verwalten)
        # Definitionen werden ausschließlich unter Einstellungen → Daten
        # bearbeitet; in Datensatzformularen stehen nur Werte.
        self.b_verwalten.hide()
        root.addLayout(bar)
        self.container = QWidget()
        self.contents = QVBoxLayout(self.container)
        self.contents.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self.container, 1)
        self._anzeigen()

    def _verwalten(self):
        """Alte Aufrufer zum eingebetteten Designer in Einstellungen leiten."""
        main = self.window()
        settings = getattr(main, "settings_tab", None)
        if settings is not None:
            main.tabs.setCurrentWidget(settings)
            settings.sub.setCurrentWidget(settings.daten)

    def aktualisieren(self):
        alt = {**self._originalwerte, **self.rohwerte()}
        self.konfiguration = self._configuration_loader(self.ziel)
        self._anzeigen()
        self.laden(alt)
        self._native_beschriftungen()

    def set_modus(self, modus):
        if modus not in ("einfach", "erweitert", "alle") or modus == self.modus:
            return
        alt = {**self._originalwerte, **self.rohwerte()}
        self.modus = modus
        self._anzeigen()
        self.laden(alt)
        self._native_beschriftungen()

    def _clear_layout(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                self._clear_layout(item.layout())

    def einbetten(self, tabs, standard_tab="Stammdaten"):
        """Konfigurierte Felder unmittelbar in die fachlich passenden Tabs setzen.

        Die Definitionen bleiben in Einstellungen → Daten. Ein eigenes
        Eigenschaften-Register erscheint in Datensatzformularen nicht mehr.
        Benutzerdefinierte Tab-Namen bleiben als fachliche Register erhalten.
        """
        self._einbau_host = tabs
        self._einbau_standard = standard_tab
        self._anzeigen()
        self._native_beschriftungen()
        # Qt übernimmt manche bereits gebauten Tabs erst nach dem
        # Konstruktor in die Fensterhierarchie. Noch einmal nach Abschluss
        # des aktuellen Eventloops anwenden, sonst fehlen Kunden-Labels.
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, self._native_beschriftungen)
        self.hide()

    def _native_beschriftungen(self):
        from ui.native_stammdaten_ui import anwenden
        # Die Fachwidgets bleiben dieselben; der Editor verändert nur ihre
        # zentral definierten Beschriftungen und Sichtbarkeit.
        from shiboken6 import isValid
        if not isValid(self):
            return
        anwenden(self.parentWidget(), self.ziel, self.modus, configuration=self.konfiguration)
        # Die Reihenfolge im Designer ist auch die Reihenfolge im echten
        # Stammdatenformular. Nur Registerkarten desselben Fachmoduls
        # verschieben; native Eingabefelder bleiben funktional unverändert.
        host = self._einbau_host
        if isinstance(host, QTabWidget):
            from core.stammdaten_feldkatalog import editor_konfiguration
            order = editor_konfiguration(self.ziel, self.konfiguration)['tabs']
            bar = host.tabBar()
            for index, tab_name in enumerate(order):
                old = next((j for j in range(host.count())
                            if host.tabText(j).casefold() == tab_name.casefold()), -1)
                if old >= 0 and old != index and index < host.count():
                    bar.moveTab(old, index)

    def _einbau_seite(self, tab_name):
        host = self._einbau_host
        name = (self._einbau_standard if tab_name.strip().casefold()
                in ("eigenschaften", "eigene felder", "zusatzfelder")
                else tab_name)
        for index in range(host.count()):
            if host.tabText(index).casefold() == name.casefold():
                return host.widget(index), index
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(10, 10, 10, 10)
        v.addStretch()
        index = host.addTab(page, name)
        page.setProperty("_eigene_tab_seite", True)
        return page, index

    @staticmethod
    def _einbau_layout(seite):
        """Formularfläche in normalen und scrollbaren Stammdaten-Tabs finden.

        Personal besitzt ein direktes QScrollArea als Tab; bei Artikel liegt
        die eigentliche Formularfläche innerhalb eines QScrollArea. Beide
        müssen unterstützt werden, damit Felder nicht unsichtbar bleiben.
        """
        if isinstance(seite, QScrollArea):
            innen = seite.widget()
            if innen is not None and innen.layout() is not None:
                # Personal: horizontales Foto-/Formularlayout; zusätzliche
                # Felder am Ende des bestehenden Formular-Grids anzeigen.
                for i in range(innen.layout().count()):
                    widget = innen.layout().itemAt(i).widget()
                    if isinstance(widget, QGroupBox) and isinstance(widget.layout(), QGridLayout):
                        return widget.layout()
                return innen.layout()
        layout = seite.layout()
        if layout is not None:
            for index in range(layout.count()):
                child = layout.itemAt(index).widget()
                if isinstance(child, QScrollArea) and child.widget() is not None:
                    inner = child.widget().layout()
                    if isinstance(inner, QVBoxLayout):
                        return inner
        return layout

    def _anzeigen_eingebettet(self):
        self.widgets = {}
        self.rows = {}
        felder = sichtbare_felder(self.konfiguration, self.modus)
        grid_naechste_zeile = {}
        for tab in self.konfiguration["tabs"]:
            if not modus_sichtbar(
                    self.konfiguration.get("tab_modus", {}).get(tab), self.modus):
                continue
            gruppe_felder = [f for f in felder if f["tab"] == tab]
            if not gruppe_felder:
                continue
            seite, index = self._einbau_seite(tab)
            layout = self._einbau_layout(seite)
            if not isinstance(layout, (QVBoxLayout, QGridLayout)):
                continue
            titel = "Zusätzliche Angaben" if tab == "Eigenschaften" else tab
            gruppe = QGroupBox(titel)
            form = QFormLayout(gruppe)
            form.setHorizontalSpacing(12)
            form.setVerticalSpacing(9)
            for feld in gruppe_felder:
                widget = self._feld_widget(feld)
                form.addRow(
                    feld["label"] + (" *" if feld["pflicht"] else "") + ":",
                    widget)
                self.widgets[feld["key"]] = widget
                if feld.get("sichtbar_wenn"):
                    self.rows[feld["key"]] = (form, widget)
            if isinstance(layout, QGridLayout):
                # Ein QGridLayout reduziert rowCount() nach removeWidget()
                # nicht zwingend. Die zusätzlichen Felder sonst bei jedem
                # Ansichtwechsel eine Reihe weiter unten erscheinen lassen.
                kennung = id(layout)
                basis = self._einbau_grid_start.setdefault(
                    kennung, layout.rowCount())
                zeile = grid_naechste_zeile.get(kennung, basis)
                layout.addWidget(gruppe, zeile, 0, 1, 4)
                grid_naechste_zeile[kennung] = zeile + 1
            else:
                layout.insertWidget(max(0, layout.count() - 1), gruppe)
            self._einbau_gruppen.append(gruppe)
            if seite.property("_eigene_tab_seite"):
                self._einbau_host.setTabVisible(index, True)
        self._bedingte_anzeigen()
        self._summen_aktualisieren()

    def _anzeigen(self):
        for gruppe in self._einbau_gruppen:
            parent = gruppe.parentWidget()
            if parent is not None and parent.layout() is not None:
                parent.layout().removeWidget(gruppe)
            gruppe.hide()
            gruppe.deleteLater()
        self._einbau_gruppen.clear()
        if self._einbau_host is not None:
            for index in range(self._einbau_host.count()):
                page = self._einbau_host.widget(index)
                if page.property("_eigene_tab_seite"):
                    self._einbau_host.setTabVisible(index, False)
            self._clear_layout(self.contents)
            self._anzeigen_eingebettet()
            return
        self._clear_layout(self.contents)
        self.widgets = {}
        self.rows = {}
        felder = sichtbare_felder(self.konfiguration, self.modus)
        tabs = [t for t in self.konfiguration["tabs"]
                if modus_sichtbar(self.konfiguration.get("tab_modus", {}).get(t), self.modus)]
        if not felder:
            hinweis = QLabel("Keine Eigenschaften für diese Ansicht definiert. "
                             "Felder unter Einstellungen → Daten konfigurieren.")
            hinweis.setWordWrap(True)
            self.contents.addWidget(hinweis)
            self.contents.addStretch()
            return
        book = QTabWidget() if len(tabs) > 1 else None
        if book:
            self.contents.addWidget(book, 1)
        for tab in tabs:
            page = QWidget()
            outer = QVBoxLayout(page)
            outer.setContentsMargins(4, 8, 4, 4)
            outer.setSpacing(6)
            form_widget = QWidget()
            form = QFormLayout(form_widget)
            form.setHorizontalSpacing(12)
            form.setVerticalSpacing(9)
            for feld in felder:
                if feld["tab"] != tab:
                    continue
                key = feld["key"]
                widget = self._feld_widget(feld)
                form.addRow(feld["label"] + (" *" if feld["pflicht"] else "") + ":", widget)
                self.widgets[key] = widget
                if feld.get("sichtbar_wenn"):
                    self.rows[key] = (form, widget)
            outer.addWidget(form_widget)
            outer.addStretch(1)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QScrollArea.NoFrame)
            scroll.setWidget(page)
            if book:
                book.addTab(scroll, tab)
            else:
                self.contents.addWidget(scroll, 1)
        self._bedingte_anzeigen()

    def _feld_widget(self, feld):
        typ = feld["typ"]
        if typ == 'Verknüpfung':
            from core.stammdaten_verknuepfungen import auswahl
            w = QComboBox()
            w.setProperty('verknuepfung',True)
            w.addItem('— nicht verknüpft —','')
            for ref,name,_ in auswahl(feld.get('quelle')):
                w.addItem(name,ref)
            w.currentIndexChanged.connect(
                lambda _idx, f=feld, c=w: self._relation_geaendert(f,c))
        elif typ == "Ja/Nein":
            w = QCheckBox()
            w.toggled.connect(self._geandert)
        elif typ == "Auswahl":
            w = QComboBox()
            w.addItem("")
            w.addItems([x.strip() for x in feld.get("optionen", "").split(",") if x.strip()])
            w.currentTextChanged.connect(self._geandert)
        elif typ == "Datum":
            w = DatumFeld(self)
            w.changed.connect(self._geandert)
        elif typ == "Uhrzeit":
            w = UhrzeitFeld(self)
            w.changed.connect(self._geandert)
        elif typ == "Mehrzeilig":
            w = QPlainTextEdit()
            w.setMinimumHeight(75)
            w.setMaximumHeight(110)
            w.textChanged.connect(self._geandert)
        else:
            w = QLineEdit()
            if typ in ("Zahl", "Betrag"):
                w.setPlaceholderText("0,00")
            elif typ == "Summe":
                w.setReadOnly(True)
                w.setToolTip("Automatisch aus den gewählten Feldern berechnet")
            else:
                w.setPlaceholderText(feld.get("standard", ""))
            if typ != "Summe":
                w.textChanged.connect(self._geandert)
        return w

    def _relation_geaendert(self, feld, combo):
        from core.stammdaten_verknuepfungen import hole, mapping_anwenden
        if combo.currentData():
            rec=hole(feld.get('quelle'),combo.currentData())
            if rec:
                for target,value in mapping_anwenden(rec,feld.get('zuordnungen') or {}).items():
                    widget=self.widgets.get(target)
                    if widget is None: continue
                    if isinstance(widget,QLineEdit):widget.setText(str(value or ''))
                    elif isinstance(widget,QPlainTextEdit):widget.setPlainText(str(value or ''))
                    elif isinstance(widget,QCheckBox):widget.setChecked(bool(value))
        self._geandert()

    def _geandert(self, *_):
        self._bedingte_anzeigen()
        self._summen_aktualisieren()

    def _bedingte_anzeigen(self):
        werte = self.rohwerte()
        for feld in sichtbare_felder(self.konfiguration, self.modus):
            pair = self.rows.get(feld["key"])
            if pair:
                form, widget = pair
                sichtbar = feld_sichtbar(feld, werte)
                form.setRowVisible(widget, sichtbar)

    def _summen_aktualisieren(self):
        felder = sichtbare_felder(self.konfiguration, self.modus)
        werte = form_werte(felder, self.rohwerte())
        for f in felder:
            if f["typ"] == "Summe" and f["key"] in self.widgets:
                with QSignalBlocker(self.widgets[f["key"]]):
                    self.widgets[f["key"]].setText(str(werte[f["key"]]).replace(".", ","))

    def rohwerte(self):
        ergebnis = {}
        for key, w in self.widgets.items():
            if isinstance(w, QCheckBox):
                ergebnis[key] = w.isChecked()
            elif isinstance(w, QComboBox):
                ergebnis[key] = (w.currentData() if w.property('verknuepfung') else w.currentText())
            elif isinstance(w, QPlainTextEdit):
                ergebnis[key] = w.toPlainText()
            else:
                ergebnis[key] = w.text()
        return ergebnis

    def laden(self, werte=None):
        self._originalwerte = deepcopy(werte) if isinstance(werte, dict) else {}
        for f in self.konfiguration["felder"]:
            w = self.widgets.get(f["key"])
            if w is None:
                continue
            wert = self._originalwerte.get(f["key"], f.get("standard", ""))
            with QSignalBlocker(w):
                if isinstance(w, QCheckBox):
                    w.setChecked(wert is True or str(wert).lower() in ("true", "ja", "1"))
                elif isinstance(w, QComboBox):
                    wert = str(wert or '')
                    if w.property('verknuepfung'):
                        w.setCurrentIndex(max(0,w.findData(wert)))
                    else:
                        if w.findText(wert) < 0:w.addItem(wert)
                        w.setCurrentText(wert)
                elif isinstance(w, QPlainTextEdit):
                    w.setPlainText(str(wert or ""))
                else:
                    w.setText(str(wert if wert is not None else ""))
        self._bedingte_anzeigen()
        self._summen_aktualisieren()

    def werte(self):
        return vereine_werte(self.konfiguration, self._originalwerte, self.rohwerte(), self.modus)
