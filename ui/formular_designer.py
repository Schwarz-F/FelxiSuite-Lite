"""Benutzerfreundlicher Formulardesigner für Dokumente und Aufträge.

Ziele:
- Pflicht-Tab „Allgemein“ immer zuerst
- Registerkarten links verwalten
- Eigene Felder per Doppelklick auf eine Registerkarte bearbeiten
- Live-Vorschau rechts mit dem späteren Erstellungsfenster
- Word-Vorlagen importieren und neue Variablen erkennen
"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QMessageBox, QPushButton, QScrollArea,
    QSplitter, QPlainTextEdit, QTableWidget, QTableWidgetItem, QHeaderView,
    QVBoxLayout, QWidget, QTabWidget, QCompleter
)

from core.formular_schema import (
    DEFAULT_TABS, BEREICHE, TYPEN, SCHLUESSEL,
    validiere_tabs, validiere_felder, unbekannte_variablen,
)

from ui.tab_style import RIBBON_TABS_QSS as TAB_QSS


from ui.literal_tabs import LiteralTabWidget as QTabWidget


def _feldhilfe(widget, text):
    widget.setToolTip(text)
    widget.setAccessibleDescription(text)


class SortierTabelle(QTableWidget):
    """Verschiebt vollständige Zeilen per Drag&Drop ohne Qt-Item-Mischung."""
    zeile_verschoben = Signal(int, int)

    def __init__(self, zeilen=0, spalten=0, parent=None):
        super().__init__(zeilen, spalten, parent)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setDropIndicatorShown(True)

    def dropEvent(self, event):
        if event.source() is not self:
            event.ignore()
            return
        quelle = self.currentRow()
        ziel = self.rowAt(event.position().toPoint().y())
        if ziel < 0:
            ziel = self.rowCount() - 1
        if quelle < 0 or ziel < 0:
            event.ignore()
            return
        if quelle != ziel:
            self.zeile_verschoben.emit(quelle, ziel)
        event.acceptProposedAction()


class FormularDesigner(QWidget):
    """Die Änderungen bleiben lokal, bis der übergeordnete Typ speichert."""
    regelnGeaendert = Signal()

    def __init__(self, parent=None, *, inline_formular=False):
        super().__init__(parent)
        self._inline_formular = inline_formular
        self._feld_meta = {}
        self._tab_feldtitel = {}
        self._element_regeln = []
        self._typ_titel = "Dokument"
        self._vorlage_name = "standard"
        self._vorlage_engine = "word"
        self._berichtfelder = {}
        self._pflicht_standard = []
        self._zahlungs_detail_regeln = {}
        self._empfaenger_anzeigen = True
        self._empfaenger_quelle = "kunden"
        # Genau eine OCR-Option je Dokument-/Auftragsart, im festen Tab Anhänge.
        self.ocr_anhaenge = QCheckBox("Beleg-OCR und automatische Kostenvorschläge anbieten", self)
        # Datenmodell-Checkbox, keine separate sichtbare Steuerung. OCR
        # wird ausschließlich beim Bearbeiten der Registerkarte Anhänge gepflegt.
        self.ocr_anhaenge.hide()
        self._anhaenge_aktiv = True

        root = QVBoxLayout(self)
        from ui.tabellen_seitenlayout import tabellen_seitenrand
        tabellen_seitenrand(root)
        self.preview_oeffnen = QPushButton("Formularvorschau öffnen")
        self.preview_oeffnen.setProperty("class", "secondary")
        root.addWidget(self.preview_oeffnen, 0, Qt.AlignRight)

        splitter = QSplitter(Qt.Horizontal)
        root.addWidget(splitter, 1)

        # Links stehen ausschließlich Registerkarten und ihre Aktionen.
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(0)

        list_box = QGroupBox("Registerkarten")
        lv = QVBoxLayout(list_box)
        self.tabs = SortierTabelle(0, 2)
        _feldhilfe(self.tabs, "Doppelklick zum Bearbeiten; Ziehen ändert die Reihenfolge der Registerkarten.")
        self.tabs.setHorizontalHeaderLabels(["Registerkarte", "Enthaltene Bereiche"])
        self.tabs.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.tabs.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self._tabelle_vorbereiten(self.tabs)
        self.tabs.cellDoubleClicked.connect(lambda r, _c: self._tab_edit(r))
        self.tabs.itemSelectionChanged.connect(self._aktionen_aktualisieren)
        self.tabs.itemSelectionChanged.connect(self._preview_tab_auswahl)
        self.tabs.zeile_verschoben.connect(self._tab_drop)
        lv.addWidget(self.tabs, 1)

        buttons = QHBoxLayout()
        if inline_formular:
            from ui.registry_form_layout import registry_symbolknopf
            for attr, icon, text, slot in (
                    ("b_tab_add", "plus", "Registerkarte hinzufügen", self._tab_add),
                    ("b_anhaenge_restore", "paperclip", "Anhänge wiederherstellen", self._anhaenge_wiederherstellen),
                    ("b_tab_edit", "edit", "Registerkarte bearbeiten", lambda: self._tab_edit(self.tabs.currentRow())),
                    ("b_tab_delete", "trash", "Registerkarte entfernen", self._delete_tab),
                    ("b_tab_up", "up", "Registerkarte nach oben", lambda: self._move(self.tabs, -1)),
                    ("b_tab_down", "down", "Registerkarte nach unten", lambda: self._move(self.tabs, 1))):
                button = registry_symbolknopf(list_box, icon, text, slot)
                setattr(self, attr, button)
                buttons.addWidget(button)
        else:
            self.b_tab_add = self._button(buttons, "+ Registerkarte", self._tab_add)
            self.b_anhaenge_restore = self._button(buttons, "+ Anhänge", self._anhaenge_wiederherstellen)
            self.b_tab_edit = self._button(buttons, "Bearbeiten…",
                                            lambda: self._tab_edit(self.tabs.currentRow()))
            self.b_tab_delete = self._button(buttons, "Entfernen", self._delete_tab)
            self.b_tab_up = self._button(buttons, "↑", lambda: self._move(self.tabs, -1))
            self.b_tab_down = self._button(buttons, "↓", lambda: self._move(self.tabs, 1))
        buttons.addStretch()
        lv.addLayout(buttons)
        self.b_plicht_zahlung = QPushButton("Pflichtfelder & Zahlungsregeln …")
        self.b_plicht_zahlung.setToolTip(
            "Pflichtoptionen und Zahlmethoden-Abhängigkeiten pro Dokumenttyp konfigurieren")
        self.b_plicht_zahlung.clicked.connect(self._pflicht_und_zahlungsregeln)
        lv.addWidget(self.b_plicht_zahlung)
        # Bedingungen sind über »Registerkarte bearbeiten« erreichbar.
        ll.addWidget(list_box, 1)

        splitter.addWidget(left)

        # ---------------- Rechts: Live-Vorschau ----------------
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(8, 8, 8, 8)
        rl.setSpacing(8)
        self.preview_titel = QLabel("Dokument erstellen")
        self.preview_titel.setStyleSheet("font-size: 15px; font-weight: 600; padding: 7px 0;")
        _feldhilfe(self.preview_titel, "Die Vorschau übernimmt die Tab- und Feldreihenfolge aus der linken Liste.")
        rl.addWidget(self.preview_titel)
        self.preview_warnung = QLabel("")
        self.preview_warnung.setWordWrap(True)
        self.preview_warnung.setStyleSheet("color: #e7b56c; padding: 5px 8px;")
        self.preview_warnung.hide()
        rl.addWidget(self.preview_warnung)
        self.preview_tabs = QTabWidget()
        self.preview_tabs.setDocumentMode(True)
        self.preview_tabs.setUsesScrollButtons(True)
        self.preview_tabs.setElideMode(Qt.ElideNone)
        self.preview_tabs.tabBar().setExpanding(False)
        self.preview_tabs.tabBar().setDrawBase(False)
        self.preview_tabs.setStyleSheet(TAB_QSS)
        from ui.flat_detail_tabs import ohne_register_trennlinie
        ohne_register_trennlinie(self.preview_tabs)
        rl.addWidget(self.preview_tabs, 1)
        footer = QHBoxLayout()
        footer.addStretch()
        b_cancel = QPushButton("Abbrechen")
        b_cancel.setEnabled(False)
        b_save = QPushButton("Dokument erstellen")
        b_save.setEnabled(False)
        self.preview_ok = b_save
        footer.addWidget(b_cancel)
        footer.addWidget(b_save)
        if inline_formular:
            b_cancel.hide()
            b_save.hide()
        else:
            rl.addLayout(footer)
        splitter.addWidget(right)
        from ui.stammdaten_splitview import splitter_absichern
        from ui.responsive_single_panel import ResponsiveSinglePanel
        splitter_absichern(splitter, table_minimum=320, detail_minimum=300)
        splitter.setSizes([560, 520])
        self._preview_panel = ResponsiveSinglePanel(
            splitter, right, self.preview_oeffnen, title="Formularvorschau",
            breakpoint=900 if inline_formular else 980, scroll_popup=False)

        # Interner Speicher der Felder (kein eigener UI-Tab mehr)
        self.fields = QTableWidget(0, 7)
        self._tabelle_vorbereiten(self.fields)

        self._aktionen_aktualisieren()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        panel = getattr(self, "_preview_panel", None)
        if panel is not None:
            from ui.sizing import compact_display
            schmal = (event.size().width() < panel.breakpoint if self._inline_formular
                      else compact_display(panel.splitter, event.size().width(), breakpoint=panel.breakpoint))
            if schmal != panel._narrow:
                panel.update(event.size().width(), is_narrow=schmal)

    @staticmethod
    def _button(layout, text, callback):
        button = QPushButton(text)
        button.clicked.connect(callback)
        layout.addWidget(button)
        return button

    @staticmethod
    def _tabelle_vorbereiten(table):
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(32)

    @staticmethod
    def _cell(table, row, col):
        item = table.item(row, col)
        if not item:
            return ""
        original = item.data(Qt.UserRole)
        return str(original).strip() if original is not None else item.text().strip()

    @staticmethod
    def _tabellen_item(table, col, value):
        item = QTableWidgetItem(str(value))
        if table.columnCount() == 2 and col == 1:
            item.setData(Qt.UserRole, str(value))
            item.setText(", ".join(BEREICHE.get(x.strip(), x.strip())
                                   for x in str(value).split(",") if x.strip()))
        return item

    @classmethod
    def _add(cls, table, values):
        row = table.rowCount()
        table.insertRow(row)
        for col, value in enumerate(values):
            table.setItem(row, col, cls._tabellen_item(table, col, value))
        return row

    @classmethod
    def _setzen(cls, table, row, values):
        for i, value in enumerate(values):
            table.setItem(row, i, cls._tabellen_item(table, i, value))

    def _aktionen_aktualisieren(self):
        tr = self.tabs.currentRow()
        name = self._cell(self.tabs, tr, 0) if tr >= 0 else ""
        self.b_tab_edit.setEnabled(tr >= 0)
        self.b_tab_delete.setEnabled(tr >= 0 and name != "Allgemein")
        self.b_anhaenge_restore.setEnabled(not self._anhaenge_aktiv)
        self.b_tab_up.setEnabled(tr > 1 and name != "Allgemein")
        self.b_tab_down.setEnabled(tr > 0 and tr < self.tabs.rowCount() - 1)

    def _felder_liste(self):
        return [self._felddaten(r) for r in range(self.fields.rowCount())]

    def _set_fields_from_list(self, felder):
        self.fields.setRowCount(0)
        self._feld_meta = {}
        for feld in felder:
            self._feld_meta[feld["key"]] = {k: feld[k] for k in (
                "quelle", "suchfelder", "anzeigefeld", "zuordnungen",
                "anzeigen_felder", "formular_zuordnungen", "sichtbar_wenn",
                "editierbare_quellfelder", "bankdaten_erlaubt") if k in feld}
            self._add(self.fields, [
                feld.get("tab", "Allgemein"), feld.get("key", ""),
                feld.get("label", ""), feld.get("typ", "Text"),
                "ja" if feld.get("pflicht") else "nein",
                feld.get("optionen", ""), feld.get("standard", "")])

    def _pflicht_und_zahlungsregeln(self):
        """Standard-Pflichtfelder und wiederverwendbare Zahlungsmethoden-Regeln."""
        from core.formular_eingaben import (STANDARD_PFLICHTFELDER, zahlungsregel)
        dialog = QDialog(self)
        dialog.setWindowTitle("Pflichtfelder und Zahlungslogik")
        dialog.resize(580, 500)
        outer = QVBoxLayout(dialog)
        seiten = QTabWidget(dialog)
        outer.addWidget(seiten, 1)
        pflicht_page = QWidget()
        pflicht_layout = QVBoxLayout(pflicht_page)
        aktuelle = set(self._pflicht_standard)
        pflicht_checks = {}
        for key, beschriftung in STANDARD_PFLICHTFELDER.items():
            check = QCheckBox(beschriftung)
            _feldhilfe(check, "Aktivierte Felder müssen bei der Erstellung ausgefüllt werden. "
                       "Für eigene Felder gilt die Einstellung „Pflichtfeld“ am jeweiligen Feld.")
            check.setChecked(key in aktuelle)
            pflicht_checks[key] = check
            pflicht_layout.addWidget(check)
        pflicht_layout.addStretch()
        seiten.addTab(pflicht_page, "Pflichtfelder")
        z_page = QWidget()
        z_layout = QVBoxLayout(z_page)
        from ui.dokument_editor import lade_lokale_editor_optionen
        zahlungsmethoden, _, _ = lade_lokale_editor_optionen()
        regel_checks = {}
        for methode in dict.fromkeys(zahlungsmethoden):
            box = QGroupBox(methode)
            lay = QHBoxLayout(box)
            regel = zahlungsregel({'zahlungs_detail_regeln': self._zahlungs_detail_regeln}, methode)
            konto = QCheckBox("Kontoauswahl anzeigen")
            qr = QCheckBox("Girocode anbieten")
            _feldhilfe(konto, "Kontoauswahl bei dieser Zahlungsart anbieten. Die POS-Kasse bleibt unverändert.")
            _feldhilfe(qr, "Girocode bei dieser Zahlungsart anbieten. Dafür wird eine IBAN benötigt. "
                      "Die POS-Kasse bleibt unverändert.")
            konto.setChecked(regel['konto'])
            qr.setChecked(regel['girocode'])
            lay.addWidget(konto)
            lay.addWidget(qr)
            lay.addStretch(1)
            z_layout.addWidget(box)
            regel_checks[methode] = (konto, qr)
        z_layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(z_page)
        seiten.addTab(scroll, "Zahlungsregeln")
        actions = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        actions.accepted.connect(dialog.accept)
        actions.rejected.connect(dialog.reject)
        outer.addWidget(actions)
        if dialog.exec() == QDialog.Accepted:
            self._pflicht_standard = [key for key, check in pflicht_checks.items()
                                      if check.isChecked()]
            self._zahlungs_detail_regeln = {
                methode: {'konto': konto.isChecked(), 'girocode': qr.isChecked()}
                for methode, (konto, qr) in regel_checks.items()}
            self._preview_cfg['formular_pflicht_standard'] = list(self._pflicht_standard)
            self._preview_cfg['zahlungs_detail_regeln'] = dict(self._zahlungs_detail_regeln)
            self._refresh_preview()
            self.regelnGeaendert.emit()

    def _tab_add(self):
        self._tab_edit(-1)

    def _anhaenge_wiederherstellen(self):
        """Optionales Anlagenregister wieder aktivieren, Dateien unverändert."""
        if self._anhaenge_aktiv:
            return
        self._anhaenge_aktiv = True
        self._add(self.tabs, ["Anhänge", "PDFs, Bilder, Anlagennummern"])
        self.tabs.selectRow(self.tabs.rowCount() - 1)
        self._aktionen_aktualisieren()
        self._refresh_preview()

    def _feld_dialog(self, feld=None, default_tab="Allgemein", verfuegbare_felder=None):
        feld = dict(feld or {})
        dialog = QDialog(self)
        dialog.setWindowTitle("Eingabefeld bearbeiten" if feld else "Eingabefeld hinzufügen")
        dialog.setMinimumWidth(540)
        layout = QVBoxLayout(dialog)
        form = QFormLayout()

        key = QLineEdit(str(feld.get("key", "")))
        key.setPlaceholderText("z. B. reise.ziel")
        # Der Feldeditor schlägt bekannte, noch nicht belegte Platzhalter
        # der gewählten Word-Vorlage automatisch vor (ohne Doppelanlage).
        from core.formular_variablen import freie_word_variablen, passende_variablen
        bekannte_keys = {f.get("key") for f in (verfuegbare_felder if
            verfuegbare_felder is not None else self._felder_liste())
            if f.get("key") != feld.get("key")}
        freie = (sorted(k for k in self._berichtfelder if k not in bekannte_keys)
                 if self._vorlage_engine == "reportlab" else
                 freie_word_variablen(self._vorlage_name, self._vorlage_engine, bekannte_keys))
        if freie and not feld.get("key"):
            kandidaten = passende_variablen(feld.get("label", ""), freie)
            key.setPlaceholderText(kandidaten[0] if kandidaten else freie[0])
        if freie:
            completer = QCompleter(freie, dialog)
            completer.setCaseSensitivity(Qt.CaseInsensitive)
            completer.setFilterMode(Qt.MatchContains)
            key.setCompleter(completer)
        form.addRow("Variable / Gruppenkennung:", key)
        if freie:
            empfehlung = QComboBox()
            empfehlung.addItem("Vorlagenfeld auswählen …", "")
            for name in passende_variablen(feld.get("label", ""), freie):
                empfehlung.addItem(("Bild-ID: " if self._berichtfelder.get(name) == "Bild" else "{{") + name + ("" if self._berichtfelder.get(name) == "Bild" else "}}"), name)
            empfehlung.currentIndexChanged.connect(
                lambda _i: key.setText(empfehlung.currentData()) if empfehlung.currentData() else None)
            form.addRow("Vorhandene Vorlagenvariable:", empfehlung)

        bezeichnung = QLineEdit(str(feld.get("label", "")))
        bezeichnung.setPlaceholderText("z. B. Reiseziel")
        form.addRow("Beschriftung im Formular:", bezeichnung)

        tab = QComboBox()
        tab_namen = [self._cell(self.tabs, r, 0) for r in range(self.tabs.rowCount())
                     if self._cell(self.tabs, r, 0) != "Anhänge"] or ["Allgemein"]
        tab.addItems(tab_namen)
        tab.setCurrentText(str(feld.get("tab", default_tab or "Allgemein")))
        form.addRow("Registerkarte:", tab)

        typ = QComboBox()
        typ.addItems(TYPEN)
        typ.setCurrentText(str(feld.get("typ", "Text")))
        form.addRow("Eingabetyp:", typ)

        pflicht = QCheckBox("Pflichtfeld")
        pflicht.setChecked(bool(feld.get("pflicht")))
        form.addRow("", pflicht)

        optionen = QLineEdit(str(feld.get("optionen", "")))
        form.addRow("Auswahl / Berechnung:", optionen)

        standard = QLineEdit(str(feld.get("standard", "")))
        standard.setPlaceholderText("Optionaler Vorgabewert")
        form.addRow("Standardwert:", standard)

        metadata = {k: feld[k] for k in ("quelle", "suchfelder", "anzeigefeld", "zuordnungen", "anzeigen_felder", "formular_zuordnungen", "editierbare_quellfelder", "bankdaten_erlaubt") if k in feld}
        bedingung = feld.get("sichtbar_wenn") or {}
        bedingung_feld = QComboBox()
        bedingung_feld.addItem("Immer anzeigen", "")
        source_fields = (verfuegbare_felder if verfuegbare_felder is not None else self._felder_liste())
        for source in source_fields:
            if source.get("typ") == "Auswahl" and source.get("key") != feld.get("key"):
                bedingung_feld.addItem(source.get("label", source["key"]), source["key"])
        idx = bedingung_feld.findData(bedingung.get("feld", ""))
        bedingung_feld.setCurrentIndex(max(0, idx))
        form.addRow("Nur anzeigen, wenn:", bedingung_feld)
        bedingung_werte = QLineEdit(", ".join(bedingung.get("werte", [])))
        bedingung_werte.setPlaceholderText("z. B. PayPal, Sonstige (durch Kommas getrennt)")
        bedingung_werte.setEnabled(bool(bedingung_feld.currentData()))
        bedingung_feld.currentIndexChanged.connect(lambda _i: bedingung_werte.setEnabled(bool(bedingung_feld.currentData())))
        form.addRow("Auswahlwert(e):", bedingung_werte)
        daten_btn = QPushButton("Systemdaten und Gruppenfelder auswählen…")
        daten_info = QLabel()
        daten_info.setWordWrap(True)
        daten_box = QWidget()
        daten_layout = QVBoxLayout(daten_box)
        daten_layout.setContentsMargins(0, 0, 0, 0)
        daten_layout.addWidget(daten_btn)
        daten_layout.addWidget(daten_info)
        form.addRow("System-Datensatz:", daten_box)

        def aktualisiere_info():
            from core.formular_quellen import QUELLEN
            config = QUELLEN.get(metadata.get("quelle"), {})
            if config:
                daten_info.setText(
                    f"{config['titel']} · {len(metadata.get('suchfelder', []))} Suchfelder · "
                    f"{len(metadata.get('anzeigen_felder', metadata.get('zuordnungen', {})))} Gruppenfelder · "
                    "eine gemeinsame Suche")
            else:
                daten_info.setText("Nur für den Typ »Datensatz-Auswahl« relevant")

        def daten_einstellen():
            from ui.datensatz_auswahl import DatensatzKonfigurationDialog
            if not key.text().strip():
                key.setText("mitarbeiter.auswahl")
            dlg = DatensatzKonfigurationDialog(
                key.text().strip(), metadata, self,
                formular_felder=(verfuegbare_felder if verfuegbare_felder is not None
                                else self._felder_liste()))
            if dlg.exec() == QDialog.Accepted:
                metadata.clear()
                metadata.update(dlg.ergebnis)
                # Neue Gruppenkennung aus der gewählten Datenquelle ableiten.
                if key.text().strip() == "mitarbeiter.auswahl" and metadata.get("quelle") != "mitarbeiter":
                    key.setText(f"{metadata['quelle']}.auswahl")
                if not bezeichnung.text().strip():
                    from core.formular_quellen import QUELLEN
                    bezeichnung.setText(f"{QUELLEN[metadata['quelle']]['titel']} auswählen")
                aktualisiere_info()

        daten_btn.clicked.connect(daten_einstellen)
        aktualisiere_info()
        layout.addLayout(form)

        def optionen_sichtbar():
            use = typ.currentText() in ("Auswahl", "Summe")
            optionen.setEnabled(use)
            daten_box.setVisible(typ.currentText() == "Datensatz-Auswahl")
            standard.setEnabled(typ.currentText() != "Datensatz-Auswahl")
            if typ.currentText() == "Summe":
                optionen.setPlaceholderText("z. B. reise.kosten.fahrt, reise.kosten.hotel")
                _feldhilfe(optionen, "Variablen, die addiert werden sollen, durch Kommas trennen.")
            else:
                optionen.setPlaceholderText("z. B. Bahn, Auto, Flugzeug")
                _feldhilfe(optionen, "Auswahlwerte durch Kommas trennen." if use else "")
            pflicht.setEnabled(typ.currentText() != "Summe")

        def typ_geaendert(_text):
            optionen_sichtbar()
            if typ.currentText() == "Datensatz-Auswahl" and not key.text().strip():
                key.setText("mitarbeiter.auswahl")
            if typ.currentText() == "Datensatz-Auswahl" and not bezeichnung.text().strip():
                bezeichnung.setPlaceholderText("z. B. Mitarbeiter auswählen")
        typ.currentTextChanged.connect(typ_geaendert)
        optionen_sichtbar()

        knoepfe = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        knoepfe.accepted.connect(dialog.accept)
        knoepfe.rejected.connect(dialog.reject)
        layout.addWidget(knoepfe)

        while dialog.exec() == QDialog.Accepted:
            variable = key.text().strip()
            name = bezeichnung.text().strip()
            if not SCHLUESSEL.fullmatch(variable):
                QMessageBox.warning(self, "Word-Variable",
                                    "Bitte einen gültigen Variablennamen eingeben, z. B. reise.ziel.")
                continue
            if not name:
                QMessageBox.warning(self, "Eingabefeld", "Bitte eine Feldbezeichnung angeben.")
                continue
            neu = {
                "tab": tab.currentText(), "key": variable, "label": name,
                "typ": typ.currentText(), "pflicht": pflicht.isChecked(),
                "optionen": optionen.text().strip(), "standard": standard.text()
            }
            if bedingung_feld.currentData():
                neu["sichtbar_wenn"] = {"feld": bedingung_feld.currentData(),
                                       "werte": [x.strip() for x in bedingung_werte.text().split(",") if x.strip()]}
            if typ.currentText() == "Datensatz-Auswahl":
                if not metadata.get("quelle"):
                    QMessageBox.warning(self, "Systemsuche",
                        "Bitte zuerst über »Systemdaten und Gruppenfelder auswählen« "
                        "eine Datenquelle zuordnen.")
                    continue
                neu.update(metadata)
            return neu
        return None

    def _tab_edit(self, row=None, *, start_section=None):
        if row is None:
            row = self.tabs.currentRow()
        if row == -1:
            row = 0 if start_section == "regeln" and self.tabs.rowCount() else None
        alter_name = self._cell(self.tabs, row, 0) if row is not None else None
        if alter_name == "Anhänge":
            # Die Registerkarte ist systemfest, ihre OCR-Funktion aber pro Typ einstellbar.
            dlg = QDialog(self)
            dlg.setWindowTitle("Anhänge – Einstellungen")
            lay = QVBoxLayout(dlg)
            aktiv = QCheckBox("Registerkarte Anhänge bei der Erstellung anzeigen")
            _feldhilfe(aktiv, "PDFs und Bilder bleiben als Dokumentseiten erhalten.")
            aktiv.setChecked(self._anhaenge_aktiv)
            lay.addWidget(aktiv)
            cb = QCheckBox("OCR-Erkennung für diesen Typ aktivieren")
            _feldhilfe(cb, "OCR-Ergebnisse werden erst nach Prüfung übernommen.")
            cb.setChecked(self.ocr_anhaenge.isChecked())
            cb.setEnabled(aktiv.isChecked())
            aktiv.toggled.connect(cb.setEnabled)
            lay.addWidget(cb)
            buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
            buttons.accepted.connect(dlg.accept)
            buttons.rejected.connect(dlg.reject)
            lay.addWidget(buttons)
            if dlg.exec() == QDialog.Accepted:
                self._anhaenge_aktiv = aktiv.isChecked()
                self.ocr_anhaenge.setChecked(cb.isChecked())
                self._refresh_preview()
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Registerkarte bearbeiten" if row is not None else "Registerkarte hinzufügen")
        # Drei unabhängige Seiten statt eines überlangen Scrollfensters:
        # Registerdaten, eigene Felder und die globalen Formularbedingungen.
        # Die Schaltflächen bleiben auch auf kleinen Displays am unteren Rand.
        from PySide6.QtGui import QGuiApplication
        bildschirm = self.screen() or QGuiApplication.primaryScreen()
        verfuegbar = bildschirm.availableGeometry() if bildschirm else None
        breite = max(280, min(900, verfuegbar.width() - 60)) if verfuegbar else 850
        hoehe = max(260, min(620, verfuegbar.height() - 90)) if verfuegbar else 590
        dialog.resize(breite, hoehe)
        aussen = QVBoxLayout(dialog)
        aussen.setContentsMargins(12, 10, 12, 8)
        aussen.setSpacing(8)
        bereiche_tabs = QTabWidget(dialog)
        bereiche_tabs.setDocumentMode(True)
        bereiche_tabs.setUsesScrollButtons(True)
        bereiche_tabs.tabBar().setExpanding(False)
        bereiche_tabs.setStyleSheet(TAB_QSS)
        aussen.addWidget(bereiche_tabs, 1)

        register_scroll = QScrollArea(dialog)
        register_scroll.setWidgetResizable(True)
        register_scroll.setFrameShape(QFrame.NoFrame)
        register_seite = QWidget()
        layout = QVBoxLayout(register_seite)
        layout.setContentsMargins(6, 8, 8, 8)
        layout.setSpacing(10)
        register_scroll.setWidget(register_seite)
        bereiche_tabs.addTab(register_scroll, "Registerkarte")

        form = QFormLayout()
        name = QLineEdit(alter_name or "")
        name.setPlaceholderText("z. B. Reisedaten")
        if alter_name == "Allgemein":
            name.setText("Allgemein")
            name.setReadOnly(True)
        form.addRow("Titel:", name)
        feld_ueberschrift = QLineEdit(self._tab_feldtitel.get(alter_name, ""))
        feld_ueberschrift.setMaxLength(100)
        feld_ueberschrift.setPlaceholderText("Eigene Felder (Standard)")
        feld_ueberschrift.setToolTip("Überschrift über eigenen Formularfeldern; leer = Eigene Felder")
        form.addRow("Überschrift der Felder:", feld_ueberschrift)
        layout.addLayout(form)

        # Empfänger gehört in die Bearbeitung von »Allgemein«, nicht in
        # einen separaten Grundaufbau-Block des Designers.
        empfaenger_check = None
        empfaenger_quelle = None
        if alter_name == "Allgemein":
            empfaenger_box = QGroupBox("Empfänger (optional)")
            ef = QFormLayout(empfaenger_box)
            empfaenger_check = QCheckBox("Empfängerauswahl anzeigen")
            empfaenger_check.setChecked(self._empfaenger_anzeigen)
            ef.addRow(empfaenger_check)
            empfaenger_quelle = QComboBox()
            empfaenger_quelle.addItem("Kunden", "kunden")
            empfaenger_quelle.addItem("Mitarbeiter", "mitarbeiter")
            empfaenger_quelle.addItem("Lieferanten", "lieferanten")
            empfaenger_quelle.addItem("Unternehmen (Firmenprofile)", "unternehmen")
            idx = empfaenger_quelle.findData(self._empfaenger_quelle)
            empfaenger_quelle.setCurrentIndex(max(idx, 0))
            empfaenger_quelle.setEnabled(empfaenger_check.isChecked())
            empfaenger_check.toggled.connect(empfaenger_quelle.setEnabled)
            ef.addRow("Empfänger aus:", empfaenger_quelle)
            layout.addWidget(empfaenger_box)

        box = QGroupBox("Standardbereiche auf dieser Registerkarte")
        bvl = QVBoxLayout(box)
        aktuell = set(x.strip() for x in self._cell(self.tabs, row, 1).split(",") if x.strip()) if row is not None else set()
        # Nicht darstellbare Bereiche aus alten Typ-Registries dürfen nicht
        # als aktiviert erscheinen. Das echte Erstellungsformular blendet sie
        # bereits aus (z. B. Positionen/Skonto bei Reisekostenabrechnungen).
        from core.formular_bereiche import verfuegbare_bereiche
        moegliche_bereiche = verfuegbare_bereiche(
            getattr(self, "_preview_cfg", {}), self._typ_titel,
            getattr(self, "_typ_auftrag", False))
        # Die Position in dieser Liste ist die spätere Anzeigereihenfolge.
        # QListWidget mit Item-Checkboxen verhindert, dass Drag&Drop Qt-Widgets
        # aus ihrer Konfiguration trennt.
        from PySide6.QtWidgets import QListWidgetItem
        bereich_liste = QListWidget(box)
        bereich_liste.setDragDropMode(QAbstractItemView.InternalMove)
        bereich_liste.setDefaultDropAction(Qt.MoveAction)
        bereich_liste.setSelectionMode(QAbstractItemView.SingleSelection)
        bereich_liste.setMinimumHeight(190)
        bereich_liste.setMaximumHeight(285)
        bereich_liste.setAlternatingRowColors(False)
        # Qt-Standardauswahl (Windows-Blau) nicht mit aktivierten Häkchen
        # verwechseln; Fokus/Drag bleibt über die Liste bedienbar.
        bereich_liste.setStyleSheet("""
            QListWidget { background: palette(base); }
            QListWidget::item:selected {
                background: palette(base); color: palette(text);
                border: 1px solid #40836a; border-radius: 3px;
            }
            QListWidget::item:hover { background: #303a34; }
        """)
        bereich_liste.setToolTip("Ziehen oder mit den Pfeilen sortieren; Häkchen bestimmen die Sichtbarkeit.")
        bereich_items = {}
        alte_reihenfolge = [key for key in self._cell(self.tabs, row, 1).split(", ")
                             if key in BEREICHE] if row is not None else []
        schluessel = list(dict.fromkeys(alte_reihenfolge + list(BEREICHE)))
        for key in schluessel:
            item = QListWidgetItem(BEREICHE[key], bereich_liste)
            item.setData(Qt.UserRole, key)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsDragEnabled)
            item.setCheckState(Qt.Checked if key in aktuell else Qt.Unchecked)
            bereich_items[key] = item
        def pflicht_aktualisieren(*_):
            for key in ("kopf", "empfaenger"):
                item = bereich_items[key]
                if name.text() == "Allgemein":
                    checked = key == "kopf" or (empfaenger_check.isChecked()
                        if empfaenger_check is not None else self._empfaenger_anzeigen)
                else:
                    checked = False
                item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
                # Pflichtfeld angehakt, aber weiterhin per Drag & Drop
                # sortierbar (nur das Abhaken ist gesperrt).
                if name.text() == "Allgemein" and checked:
                    item.setFlags((item.flags() | Qt.ItemIsEnabled | Qt.ItemIsDragEnabled)
                                  & ~Qt.ItemIsUserCheckable)
                else:
                    item.setFlags(item.flags() & ~Qt.ItemIsEnabled)
            for key, item in bereich_items.items():
                if key not in moegliche_bereiche:
                    item.setCheckState(Qt.Unchecked)
                    item.setFlags(item.flags() & ~Qt.ItemIsEnabled)
                    item.setToolTip("Für diesen Dokumenttyp nicht verfügbar")
        name.textChanged.connect(pflicht_aktualisieren)
        if empfaenger_check is not None:
            empfaenger_check.toggled.connect(pflicht_aktualisieren)
        pflicht_aktualisieren()
        # Direkte Live-Vorschau im Bearbeitungsdialog: Beim Ziehen oder
        # Umschalten wird die Reihenfolge vor dem Speichern sichtbar.
        bereich_live = QLabel()
        bereich_live.setWordWrap(True)
        bereich_live.setMinimumHeight(28)
        bereich_live.setStyleSheet("color:palette(text); padding:5px 3px;")
        def bereiche_aktualisieren(*_):
            aktiv = [bereich_liste.item(i).text()
                     for i in range(bereich_liste.count())
                     if bereich_liste.item(i).checkState() == Qt.Checked]
            bereich_live.setText("  →  ".join(aktiv) if aktiv else
                                 "Keine optionalen Standardbereiche ausgewählt")
        bvl.addWidget(bereich_liste)
        bvl.addWidget(QLabel("Live-Reihenfolge der aktiven Bereiche:"))
        bvl.addWidget(bereich_live)
        from PySide6.QtCore import QTimer
        # QListWidget.InternalMove kann je nach Qt-Version rowsMoved oder
        # rowsInserted/rowsRemoved liefern. Immer NACH dem Drop neu lesen.
        for signal in (bereich_liste.model().rowsMoved,
                       bereich_liste.model().rowsInserted,
                       bereich_liste.model().rowsRemoved):
            signal.connect(lambda *_: QTimer.singleShot(0, bereiche_aktualisieren))
        bereich_liste.itemChanged.connect(bereiche_aktualisieren)
        bereiche_aktualisieren()
        pfeile = QHBoxLayout()
        for label, versatz in (("▲ Höher", -1), ("▼ Tiefer", 1)):
            taste = QPushButton(label)
            def verschieben(_=False, offset=versatz):
                index = bereich_liste.currentRow()
                target = index + offset
                if index < 0 or target < 0 or target >= bereich_liste.count():
                    return
                item = bereich_liste.takeItem(index)
                bereich_liste.insertItem(target, item)
                bereich_liste.setCurrentRow(target)
                bereiche_aktualisieren()
            taste.clicked.connect(verschieben)
            pfeile.addWidget(taste)
        pfeile.addStretch(1)
        bvl.addLayout(pfeile)
        layout.addWidget(box)

        layout.addStretch(1)
        felder_seite = QWidget()
        layout = QVBoxLayout(felder_seite)
        layout.setContentsMargins(6, 8, 8, 8)
        bereiche_tabs.addTab(felder_seite, "Eigene Felder")
        feld_box = QGroupBox("Eigene Felder dieser Registerkarte")
        fv = QVBoxLayout(feld_box)
        feld_table = SortierTabelle(0, 4)
        _feldhilfe(feld_table, "Felder dieser Registerkarte. Doppelklick zum Bearbeiten; Ziehen ändert die Reihenfolge.")
        feld_table.setHorizontalHeaderLabels(["Word-Variable", "Name", "Typ", "Pflicht"])
        feld_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        feld_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        feld_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        feld_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self._tabelle_vorbereiten(feld_table)
        feld_table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        fv.addWidget(feld_table, 1)
        fb = QHBoxLayout()
        b_add = QPushButton("+ Eingabefeld")
        b_group = QPushButton("Suchen zusammenfassen…")
        b_group.setToolTip("Mehrere Datensatz-Suchen derselben Quelle in eine gemeinsame Suchgruppe umwandeln")
        b_edit = QPushButton("Bearbeiten…")
        b_del = QPushButton("Entfernen")
        b_copy = QPushButton("Kopieren")
        b_cut = QPushButton("Ausschneiden")
        b_paste = QPushButton("Einfügen")
        b_up = QPushButton("↑")
        b_down = QPushButton("↓")
        for b in (b_add, b_group, b_edit, b_del):
            fb.addWidget(b)
        fb.addStretch()
        fv.addLayout(fb)
        clipboard_buttons = QHBoxLayout()
        for b in (b_copy, b_cut, b_paste, b_up, b_down):
            clipboard_buttons.addWidget(b)
        clipboard_buttons.addStretch()
        fv.addLayout(clipboard_buttons)
        layout.addWidget(feld_box, 1)

        lokale_felder = [dict(f) for f in self._felder_liste() if f.get("tab") == (alter_name or "")]
        ersetzte_felder = set()

        def gruppenkonflikte_pruefen(neu, old_key=None):
            """Importierte Word-Textfelder durch Gruppenziele ersetzen.

            Das vermeidet doppelte Variablen: eine Suche erzeugt die Werte
            direkt. Komplexe oder ausgefüllte Alt-Felder werden nie entfernt.
            """
            if neu.get("typ") != "Datensatz-Auswahl":
                return True
            targets = set((neu.get("zuordnungen") or {}).values())
            alt = ([f for f in self._felder_liste()
                    if f.get("tab") != alter_name and f.get("key") not in ersetzte_felder]
                   + list(lokale_felder))
            konflikte = [f for f in alt if f.get("key") in targets and f.get("key") != old_key]
            if not konflikte:
                return True
            ungeeignet = [f["key"] for f in konflikte if
                          f.get("typ", "Text") != "Text" or f.get("pflicht") or
                          str(f.get("standard") or "").strip()]
            if ungeeignet:
                QMessageBox.warning(dialog, "Word-Variablen doppelt",
                    "Diese Word-Variablen sind bereits als konfigurierte Felder vorhanden "
                    "und können nicht automatisch ersetzt werden: " + ", ".join(ungeeignet) +
                    "\nBitte die Zuordnung anpassen oder die vorhandenen Felder manuell entfernen.")
                return False
            names = ", ".join(f["key"] for f in konflikte)
            if QMessageBox.question(dialog, "Vorhandene Felder übernehmen",
                    "Die Word-Variablen " + names +
                    " sind bereits als einfache Textfelder vorhanden. "
                    "Sollen sie durch automatisch gefüllte Angaben der EINEN Suche ersetzt werden?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return False
            ersetzte_felder.update(f["key"] for f in konflikte)
            lokale_felder[:] = [f for f in lokale_felder if f.get("key") not in ersetzte_felder]
            return True

        def feld_table_fuellen():
            feld_table.setRowCount(0)
            for f in lokale_felder:
                r = feld_table.rowCount()
                feld_table.insertRow(r)
                feld_table.setItem(r, 0, QTableWidgetItem(f.get("key", "")))
                feld_table.setItem(r, 1, QTableWidgetItem(f.get("label", "")))
                feld_table.setItem(r, 2, QTableWidgetItem(f.get("typ", "Text")))
                feld_table.setItem(r, 3, QTableWidgetItem("Ja" if f.get("pflicht") else "Nein"))

        def feld_add():
            neu = self._feld_dialog(
                default_tab=name.text().strip() or "Allgemein",
                verfuegbare_felder=[f for f in self._felder_liste() if f.get("tab") != alter_name]
                                     + lokale_felder)
            if neu is not None:
                neu["tab"] = name.text().strip() or "Allgemein"
                if not gruppenkonflikte_pruefen(neu):
                    return
                lokale_felder.append(neu)
                feld_table_fuellen()

        def feld_edit():
            idx = feld_table.currentRow()
            if idx < 0:
                return
            neu = self._feld_dialog(
                lokale_felder[idx], default_tab=name.text().strip() or "Allgemein",
                verfuegbare_felder=[f for f in self._felder_liste() if f.get("tab") != alter_name]
                                     + lokale_felder)
            if neu is not None:
                neu["tab"] = name.text().strip() or "Allgemein"
                old_key = lokale_felder[idx]["key"]
                if not gruppenkonflikte_pruefen(neu, old_key=old_key):
                    return
                idx = next((i for i, f in enumerate(lokale_felder)
                            if f.get("key") == old_key), -1)
                if idx >= 0:
                    lokale_felder[idx] = neu
                    feld_table_fuellen()
                    feld_table.selectRow(idx)

        def feld_del():
            idx = feld_table.currentRow()
            if idx >= 0:
                lokale_felder.pop(idx)
                feld_table_fuellen()

        def ausgewahl_indices():
            return sorted({index.row() for index in feld_table.selectedIndexes()})

        def feld_clipboard(cut=False):
            from PySide6.QtWidgets import QApplication
            from core.formular_schema import formular_felder_zwischenablage
            indices = ausgewahl_indices()
            if not indices:
                return
            payload = formular_felder_zwischenablage([lokale_felder[i] for i in indices])
            QApplication.clipboard().setText(payload)
            if cut:
                for i in reversed(indices):
                    lokale_felder.pop(i)
                feld_table_fuellen()

        def feld_paste():
            from PySide6.QtWidgets import QApplication
            from core.formular_schema import formular_felder_einfuegen
            try:
                payload = QApplication.clipboard().text()
                existing = ([f for f in self._felder_liste() if f.get("tab") != alter_name]
                            + lokale_felder)
                keys = {f["key"] for f in existing}
                keys.update(variable for f in existing if f.get("typ") == "Datensatz-Auswahl"
                            for variable in (f.get("zuordnungen") or {}).values())
                neu = formular_felder_einfuegen(payload, keys, name.text().strip() or "Allgemein")
                test = existing + neu
                validiere_felder(test, validiere_tabs([
                    {"titel": self._cell(self.tabs, i, 0),
                     "bereiche": [x.strip() for x in self._cell(self.tabs, i, 1).split(",") if x.strip()]}
                    for i in range(self.tabs.rowCount()) if self._cell(self.tabs, i, 0) != "Anhänge"]))
            except Exception as exc:
                QMessageBox.warning(dialog, "Einfügen nicht möglich", str(exc))
                return
            lokale_felder.extend(neu)
            feld_table_fuellen()
            if neu:
                feld_table.selectRow(len(lokale_felder) - 1)

        b_copy.clicked.connect(lambda: feld_clipboard(False))
        b_cut.clicked.connect(lambda: feld_clipboard(True))
        b_paste.clicked.connect(feld_paste)
        from PySide6.QtGui import QShortcut, QKeySequence
        for sequence, fn in ((QKeySequence.Copy, lambda: feld_clipboard(False)),
                             (QKeySequence.Cut, lambda: feld_clipboard(True)),
                             (QKeySequence.Paste, feld_paste)):
            shortcut = QShortcut(sequence, feld_table)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(fn)

        def feld_move(offset):
            idx = feld_table.currentRow()
            other = idx + offset
            if idx < 0 or other < 0 or other >= len(lokale_felder):
                return
            lokale_felder[idx], lokale_felder[other] = lokale_felder[other], lokale_felder[idx]
            feld_table_fuellen()
            feld_table.selectRow(other)

        def feld_move_to(quelle, ziel):
            if quelle < 0 or ziel < 0 or quelle >= len(lokale_felder) or ziel >= len(lokale_felder):
                return
            lokale_felder.insert(ziel, lokale_felder.pop(quelle))
            feld_table_fuellen()
            feld_table.selectRow(ziel)

        def suchen_zusammenfassen():
            from core.formular_quellen import QUELLEN, gruppierte_systemsuche
            tabname = alter_name or name.text().strip()
            optionen = [quelle for quelle in QUELLEN if sum(
                f.get("typ") == "Datensatz-Auswahl" and f.get("quelle") == quelle
                for f in lokale_felder) >= 2]
            if not optionen:
                QMessageBox.information(dialog, "Suchgruppen",
                    "Mindestens zwei Datensatz-Suchfelder derselben Quelle sind nötig. "
                    "Für eine neue Suchgruppe genügt »+ Eingabefeld« → »Datensatz-Auswahl«.")
                return
            if len(optionen) == 1:
                quelle = optionen[0]
            else:
                from PySide6.QtWidgets import QInputDialog
                labels = [QUELLEN[k]["titel"] for k in optionen]
                label, ok = QInputDialog.getItem(dialog, "Datenquelle", "Welche Suchfelder zusammenfassen?",
                                                 labels, 0, False)
                if not ok:
                    return
                quelle = optionen[labels.index(label)]
            if QMessageBox.question(dialog, "Suchfelder zusammenfassen",
                    f"Die einzelnen {QUELLEN[quelle]['titel']}-Suchen durch eine "
                    "gemeinsame Datensatzsuche ersetzen? Die Word-Zuordnungen "
                    "werden soweit möglich übernommen. Andere Felder bleiben unverändert.",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            zusammen, anzahl = gruppierte_systemsuche(lokale_felder, tabname, quelle)
            lokale_felder[:] = zusammen
            feld_table_fuellen()
            QMessageBox.information(dialog, "Suchgruppen",
                f"{anzahl} Einzelsuchen wurden zu einer Suchgruppe zusammengeführt. "
                "Bitte anschließend die Word-Zuordnungen dieser Gruppe prüfen.")

        b_add.clicked.connect(feld_add)
        b_group.clicked.connect(suchen_zusammenfassen)
        b_edit.clicked.connect(feld_edit)
        b_del.clicked.connect(feld_del)
        b_up.clicked.connect(lambda: feld_move(-1))
        b_down.clicked.connect(lambda: feld_move(1))
        feld_table.zeile_verschoben.connect(lambda q, z: feld_move_to(q, z))
        feld_table.cellDoubleClicked.connect(lambda _r, _c: feld_edit())
        feld_table_fuellen()

        regel_seite = QWidget()
        layout = QVBoxLayout(regel_seite)
        layout.setContentsMargins(6, 8, 8, 8)
        bereiche_tabs.addTab(regel_seite, "Wenn–Dann-Regeln")
        if start_section == "regeln":
            bereiche_tabs.setCurrentWidget(regel_seite)

        # Dieselbe Wenn-Dann-Konfiguration steuert die Vorschau und das echte
        # Erstellungsformular; Standardfelder sind keine Sonderfälle mehr.
        from core.formular_element_regeln import (
            STANDARDZIELE, QUELLEN, MODI, VERGLEICHE,
            validiere_element_regeln,
        )
        regel_box = QGroupBox("Formularweite Bedingungen")
        regel_layout = QVBoxLayout(regel_box)
        regel_table = QTableWidget(0, 4)
        _feldhilfe(regel_table, "Diese Regeln gelten für alle Registerkarten dieses Dokumenttyps. "
                   "Technische Einschränkungen von Word und ReportLab bleiben aktiv.")
        regel_table.setHorizontalHeaderLabels(["Element", "Wenn", "Wert", "Dann"])
        regel_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self._tabelle_vorbereiten(regel_table)
        regel_table.setMinimumHeight(170)
        regel_table.setWordWrap(False)
        regel_layout.addWidget(regel_table, 1)
        aktuelle_regeln = [dict(r) for r in self._element_regeln]

        def regeln_fuellen():
            regel_table.setRowCount(0)
            for regel in aktuelle_regeln:
                z = regel["ziel"]
                if z.startswith("tab:"):
                    ztext = "Registerkarte: " + z[4:]
                elif z.startswith("feld:"):
                    ztext = "Feld: " + z[5:]
                else:
                    ztext = STANDARDZIELE.get(z, z)
                quelle = QUELLEN.get(regel["quelle"], regel["quelle"].replace("feld:", "Feld: "))
                row_idx = regel_table.rowCount()
                regel_table.insertRow(row_idx)
                for col, text in enumerate((ztext,
                         quelle + (" ist nicht" if regel["vergleich"] == "ist_nicht" else " ist"),
                         regel["wert"], MODI[regel["modus"]])):
                    eintrag = QTableWidgetItem(str(text))
                    eintrag.setToolTip(str(text))
                    regel_table.setItem(row_idx, col, eintrag)

        def regel_bearbeiten(idx=None):
            old = aktuelle_regeln[idx] if idx is not None else {}
            sub = QDialog(dialog)
            sub.setWindowTitle("Wenn–Dann-Regel bearbeiten" if old else "Wenn–Dann-Regel anlegen")
            sub.resize(510, 250)
            outer = QVBoxLayout(sub)
            fg = QFormLayout()
            target = QComboBox()
            for tabname in [self._cell(self.tabs, r, 0) for r in range(self.tabs.rowCount())]:
                if tabname not in ("Allgemein", "Anhänge", alter_name):
                    target.addItem("Ganze Registerkarte: " + tabname, "tab:" + tabname)
            if name.text().strip() not in ("Allgemein", "Anhänge"):
                target.addItem("Ganze Registerkarte: " + name.text().strip(), "tab:" + name.text().strip())
            for key, label in STANDARDZIELE.items():
                target.addItem(label, key)
            alle_felder = ([f for f in self._felder_liste() if f.get("tab") != alter_name]
                           + lokale_felder)
            for f in alle_felder:
                target.addItem("Eigenes Feld: " + f["label"], "feld:" + f["key"])
            if target.count() == 0:
                QMessageBox.information(sub, "Regeln", "Bitte zuerst einen Bereich oder ein Eingabefeld anlegen.")
                return
            ix = target.findData(old.get("ziel"))
            target.setCurrentIndex(max(0, ix))
            fg.addRow("Element:", target)
            source = QComboBox()
            for key, label in QUELLEN.items():
                source.addItem(label, key)
            full_fields = ([f for f in self._felder_liste() if f.get("tab") != alter_name]
                           + lokale_felder)
            for f in full_fields:
                if f.get("typ") in ("Auswahl", "Ja/Nein"):
                    source.addItem("Formularfeld: " + f["label"], "feld:" + f["key"])
            source.setCurrentIndex(max(0, source.findData(old.get("quelle"))))
            fg.addRow("Wenn:", source)
            vergleich = QComboBox()
            for key, label in VERGLEICHE.items():
                vergleich.addItem(label, key)
            vergleich.setCurrentIndex(max(0, vergleich.findData(old.get("vergleich"))))
            fg.addRow("Vergleich:", vergleich)
            wert = QComboBox()
            wert.setEditable(True)
            wert.setInsertPolicy(QComboBox.NoInsert)
            def werte_vorbelegen():
                current = wert.currentText() if wert.count() else old.get("wert", "")
                wert.clear()
                quelle = source.currentData()
                if quelle == "pdf_engine":
                    values = [("ReportLab (PDF)", "reportlab"), ("Word (DOCX)", "word")]
                elif quelle == "ausgabeart":
                    values = [("Dokument (PDF/Word)", "dokument"), ("Nur Bon", "bon")]
                elif quelle == "zahlung":
                    values = [("Pflicht", "pflicht"), ("Optional", "optional"), ("Keine", "keine")]
                else:
                    feldkey = str(quelle or "")[5:]
                    fld = next((f for f in full_fields if f.get("key") == feldkey), {})
                    if fld.get("typ") == "Ja/Nein":
                        values = [("Ja", "Ja"), ("Nein", "Nein")]
                    else:
                        values = [(v.strip(), v.strip()) for v in str(fld.get("optionen", "")).split(",") if v.strip()]
                for label, value in values:
                    wert.addItem(label, value)
                idx = next((i for i in range(wert.count()) if str(wert.itemData(i)).casefold() == str(current).casefold()), -1)
                if idx >= 0:
                    wert.setCurrentIndex(idx)
                else:
                    wert.setEditText(str(current or ""))
            source.currentIndexChanged.connect(lambda _i: werte_vorbelegen())
            werte_vorbelegen()
            fg.addRow("Wert:", wert)
            modus = QComboBox()
            for key, label in MODI.items():
                modus.addItem(label, key)
            modus.setCurrentIndex(max(0, modus.findData(old.get("modus"))))
            fg.addRow("Dann:", modus)
            outer.addLayout(fg)
            buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
            buttons.accepted.connect(sub.accept)
            buttons.rejected.connect(sub.reject)
            outer.addWidget(buttons)
            while sub.exec() == QDialog.Accepted:
                raw = wert.currentData() if wert.currentIndex() >= 0 and wert.currentText() == wert.itemText(wert.currentIndex()) else wert.currentText()
                if not str(raw or "").strip():
                    QMessageBox.warning(sub, "Regel", "Bitte einen Vergleichswert eintragen.")
                    continue
                neuer = {"ziel": target.currentData(), "quelle": source.currentData(),
                         "vergleich": vergleich.currentData(), "wert": str(raw),
                         "modus": modus.currentData()}
                test = [dict(r) for i, r in enumerate(aktuelle_regeln) if i != idx] + [neuer]
                try:
                    # Neue Registerkarten/gerade geänderte Namen sind ebenfalls erlaubt.
                    names = [{"titel": name.text().strip()}] + [{"titel": self._cell(self.tabs, r, 0)} for r in range(self.tabs.rowCount()) if self._cell(self.tabs, r, 0) not in (alter_name, "Anhänge")]
                    validiere_element_regeln(test, names, full_fields)
                except ValueError as exc:
                    QMessageBox.warning(sub, "Regel", str(exc))
                    continue
                if idx is None:
                    aktuelle_regeln.append(neuer)
                else:
                    aktuelle_regeln[idx] = neuer
                regeln_fuellen()
                return

        regel_buttons = QHBoxLayout()
        for label, callback in (("+ Regel", lambda: regel_bearbeiten()),
                                ("Bearbeiten…", lambda: regel_bearbeiten(regel_table.currentRow()) if regel_table.currentRow() >= 0 else None),
                                ("Entfernen", lambda: (aktuelle_regeln.pop(regel_table.currentRow()), regeln_fuellen()) if regel_table.currentRow() >= 0 else None)):
            b = QPushButton(label)
            b.clicked.connect(callback)
            regel_buttons.addWidget(b)
        regel_buttons.addStretch()
        regel_layout.addLayout(regel_buttons)
        regel_table.cellDoubleClicked.connect(lambda row, _col: regel_bearbeiten(row))
        regeln_fuellen()
        layout.addWidget(regel_box, 1)

        knoepfe = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        knoepfe.accepted.connect(dialog.accept)
        knoepfe.rejected.connect(dialog.reject)
        aussen.addWidget(knoepfe)

        while dialog.exec() == QDialog.Accepted:
            neuer_name = name.text().strip()
            if not neuer_name or len(neuer_name) > 60:
                QMessageBox.warning(self, "Registerkarte",
                                    "Bitte einen gültigen Namen eingeben.")
                continue
            if neuer_name != "Allgemein" and neuer_name in [self._cell(self.tabs, r, 0)
                                                             for r in range(self.tabs.rowCount()) if r != (row if row is not None else -1)]:
                QMessageBox.warning(self, "Registerkarte", "Dieser Registerkartenname existiert bereits.")
                continue
            bereiche = [bereich_liste.item(i).data(Qt.UserRole)
                       for i in range(bereich_liste.count())
                       if bereich_liste.item(i).checkState() == Qt.Checked]
            neuer_feldtitel = feld_ueberschrift.text().strip()
            test_tabs = []
            for r in range(self.tabs.rowCount()):
                alter_tab = self._cell(self.tabs, r, 0)
                if r == row:
                    test_tabs.append({"titel": neuer_name, "bereiche": bereiche,
                                      "feldtitel": neuer_feldtitel})
                elif alter_tab != "Anhänge":
                    test_tabs.append({
                        "titel": alter_tab,
                        "feldtitel": self._tab_feldtitel.get(alter_tab, ""),
                        "bereiche": [x.strip() for x in self._cell(self.tabs, r, 1).split(",") if x.strip()]})
            if row is None:
                test_tabs.append({"titel": neuer_name, "bereiche": bereiche,
                                  "feldtitel": neuer_feldtitel})

            andere_felder = [dict(f) for f in self._felder_liste()
                             if f.get("tab") != alter_name and
                             f.get("key") not in ersetzte_felder]
            final_felder = andere_felder + [dict(f, tab=neuer_name) for f in lokale_felder]
            try:
                valid_tabs = validiere_tabs(test_tabs, empfaenger_anzeigen=(
                    empfaenger_check.isChecked() if empfaenger_check is not None
                    else self._empfaenger_anzeigen))
                valid_felder = validiere_felder(final_felder, valid_tabs)
                # Vorhandene Regeln an ein umbenanntes Register binden.
                final_regeln = [dict(r) for r in aktuelle_regeln]
                if alter_name and neuer_name != alter_name:
                    for rule in final_regeln:
                        if rule["ziel"] == "tab:" + alter_name:
                            rule["ziel"] = "tab:" + neuer_name
                validiere_element_regeln(final_regeln, valid_tabs, valid_felder)
            except ValueError as exc:
                QMessageBox.warning(self, "Konfiguration", str(exc))
                continue

            anzeigen = ", ".join(bereiche)
            if row is None:
                # Neue eigene Registerkarten standardmäßig VOR Anhänge anlegen.
                pos = next((r for r in range(self.tabs.rowCount())
                            if self._cell(self.tabs, r, 0) == "Anhänge"), self.tabs.rowCount())
                self.tabs.insertRow(pos)
                self._setzen(self.tabs, pos, [neuer_name, anzeigen])
                row = pos
            else:
                self._setzen(self.tabs, row, [neuer_name, anzeigen])
            # Konfigurierte Feldreihenfolge und Überschrift übernehmen.
            if alter_name and alter_name != neuer_name:
                self._tab_feldtitel.pop(alter_name, None)
            if neuer_feldtitel:
                self._tab_feldtitel[neuer_name] = neuer_feldtitel
            else:
                self._tab_feldtitel.pop(neuer_name, None)
            self._set_fields_from_list(final_felder)
            self._element_regeln = final_regeln
            self._preview_cfg["formular_element_regeln"] = list(final_regeln)
            if empfaenger_check is not None:
                self._empfaenger_anzeigen = empfaenger_check.isChecked()
                self._empfaenger_quelle = empfaenger_quelle.currentData()
            self.tabs.selectRow(row)
            self._aktionen_aktualisieren()
            self._refresh_preview()
            self.regelnGeaendert.emit()
            return

    def _delete_tab(self):
        row = self.tabs.currentRow()
        if row < 0:
            return
        name = self._cell(self.tabs, row, 0)
        if name == "Allgemein":
            QMessageBox.information(self, "Registerkarte",
                                    "Allgemein ist eine feste Systemregisterkarte.")
            return
        if name == "Anhänge":
            # Keine Dateien löschen: nur das Eingaberegister ausblenden.
            self._anhaenge_aktiv = False
            self.ocr_anhaenge.setChecked(False)
            self.tabs.removeRow(row)
            self._aktionen_aktualisieren()
            self._refresh_preview()
            return
        verbleibende = [f for f in self._felder_liste() if f.get("tab") != name]
        self.tabs.removeRow(row)
        self._tab_feldtitel.pop(name, None)
        self._element_regeln = [r for r in self._element_regeln
                               if r.get("ziel") != "tab:" + name
                               and r.get("ziel") not in {
                                   "feld:" + f["key"] for f in self._felder_liste()
                                   if f.get("tab") == name}
                               and r.get("quelle") not in {
                                   "feld:" + f["key"] for f in self._felder_liste()
                                   if f.get("tab") == name}]
        self._set_fields_from_list(verbleibende)
        self._aktionen_aktualisieren()
        self._refresh_preview()

    @staticmethod
    def _values_as_field(v):
        return {"tab": v[0], "key": v[1], "label": v[2], "typ": v[3],
                "pflicht": v[4].lower() == "ja", "optionen": v[5], "standard": v[6]}

    def _felddaten(self, row):
        feld = self._values_as_field([self._cell(self.fields, row, c) for c in range(7)])
        feld.update(self._feld_meta.get(feld["key"], {}))
        return feld

    def _tab_drop(self, quelle, ziel):
        if quelle <= 0 or ziel <= 0 or quelle == ziel:
            return  # Pflicht-Tab Allgemein darf nicht verschoben werden.
        zeilen = [[self._cell(self.tabs, r, c) for c in range(2)]
                  for r in range(self.tabs.rowCount())]
        zeilen.insert(ziel, zeilen.pop(quelle))
        for r, werte in enumerate(zeilen):
            self._setzen(self.tabs, r, werte)
        self.tabs.selectRow(ziel)
        self._aktionen_aktualisieren()
        self._refresh_preview()

    def _move(self, table, offset):
        row = table.currentRow()
        self._tab_drop(row, row + offset)

    def _make_preview_widget(self, feld):
        typ = feld.get("typ", "Text")
        if typ == "Ja/Nein":
            w = QCheckBox()
            w.setEnabled(False)
            return w
        if typ == "Auswahl":
            w = QComboBox()
            for x in [x.strip() for x in feld.get("optionen", "").split(",") if x.strip()]:
                w.addItem(x)
            w.setEnabled(False)
            return w
        if typ == "Bild":
            box = QLabel('Bild hochladen · Vorschau nach Auswahl')
            box.setMinimumHeight(50)
            box.setAlignment(Qt.AlignCenter)
            box.setStyleSheet('border:1px dashed #666; border-radius:5px; color:#a0a0a0;')
            return box
        if typ == "Mehrzeilig":
            w = QPlainTextEdit()
            w.setPlainText(str(feld.get("standard", "")))
            w.setFixedHeight(72)
            w.setReadOnly(True)
            return w
        if typ == "Datensatz-Auswahl":
            host = QWidget()
            fl = QFormLayout(host)
            fl.setContentsMargins(0, 0, 0, 0)
            fl.setHorizontalSpacing(12)
            fl.setVerticalSpacing(8)
            fl.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
            row = QWidget()
            hl = QHBoxLayout(row)
            hl.setContentsMargins(0, 0, 0, 0)
            e = QLineEdit()
            e.setPlaceholderText("Datensatz suchen und auswählen …")
            e.setReadOnly(True)
            hl.addWidget(e, 1)
            b = QPushButton("Suchen …")
            b.setEnabled(False)
            hl.addWidget(b)
            fl.addRow(feld.get("label", "Datensatz") +
                      (" *" if feld.get("pflicht") else "") + ":", row)
            from core.formular_quellen import vorschau_felder
            # System-Empfänger in der Vorschau besitzt nicht immer eine
            # eigene Datenquelle. Ohne diese nur die neutrale Suche zeigen.
            labels = vorschau_felder(feld.get("quelle"), feld.get("bankdaten_erlaubt", False))
            sichtbar = feld.get("anzeigen_felder")
            if sichtbar is None:
                sichtbar = list(feld.get("zuordnungen") or {})
            for key in sichtbar:
                if key in labels:
                    edit = QLineEdit()
                    edit.setReadOnly(True)
                    edit.setPlaceholderText("Wird automatisch ausgefüllt")
                    fl.addRow(labels[key] + ":", edit)
            return host
        w = QLineEdit()
        if typ == "Datum":
            from ui.formular_zeitfelder import DatumFeld
            w = DatumFeld()
            w.setText(feld.get("standard", ""))
            w.setEnabled(False)
            return w
        if typ == "Uhrzeit":
            from ui.formular_zeitfelder import UhrzeitFeld
            w = UhrzeitFeld()
            w.setText(feld.get("standard", ""))
            w.setEnabled(False)
            return w
        elif typ in ("Zahl", "Betrag", "Summe"):
            w.setPlaceholderText("0,00")
        if feld.get("standard"):
            w.setText(str(feld.get("standard")))
        w.setEnabled(False)
        return w

    def _preview_regelzustand(self, ziel, *, sichtbar=True, aktiv=True):
        from core.formular_element_regeln import element_zustand, regelkontext
        cfg = {**(getattr(self, "_preview_cfg", {}) or {}),
               "pdf_engine": self._vorlage_engine}
        standard = {f["key"]: f.get("standard", "") for f in self._felder_liste()}
        return element_zustand(self._element_regeln, ziel,
                               regelkontext(cfg, standard), sichtbar=sichtbar,
                               aktiv=aktiv)

    def _bereich_preview(self, key):
        if key == "rechnungsangaben":
            from ui.rechnungsangaben import Rechnungsangaben
            return Rechnungsangaben()
        box = QGroupBox(BEREICHE.get(key, key))
        fl = QFormLayout(box)
        fl.setContentsMargins(10, 10, 10, 10)
        if key == "kopf":
            # Gleiche Reihenfolge wie ui.dokument_editor: nicht nur Typ+Nummer.
            cfg = getattr(self, "_preview_cfg", {}) or {}
            ist_auftrag = getattr(self, "_typ_auftrag", False)
            titel = self._typ_titel or "Dokument"
            if ist_auftrag:
                kopffelder = cfg.get("auftrag_kopffelder") or {}
                fl.addRow("Auftragsart:", self._make_preview_widget({
                    "typ": "Auswahl", "optionen": titel}))
                from core.dokument_ausgabe_regeln import formular_bereich_sichtbar
                basis = kopffelder.get("ausgabe", True) and formular_bereich_sichtbar(
                    'ausgabe', {**cfg, 'pdf_engine': self._vorlage_engine})
                if self._preview_regelzustand('ausgabe', sichtbar=basis, aktiv=basis)[0]:
                    fl.addRow("Ausgabe:", self._make_preview_widget({
                        "typ": "Auswahl", "optionen": "Digital,Brief"}))
                if kopffelder.get("inhalt", True):
                    fl.addRow("Inhalt:", self._make_preview_widget({
                        "typ": "Auswahl", "optionen": "Automatisch (nach Positionen),Produkt,Dienstleistung,Gemischt"}))
                if cfg.get("wiederkehrend", False):
                    if kopffelder.get("intervall", True):
                        fl.addRow("Intervall:", self._make_preview_widget({
                            "typ": "Auswahl", "optionen": "monatlich,quartalsweise,halbjährlich,jährlich"}))
                        fl.addRow("Ende:", self._make_preview_widget({"typ": "Datum"}))
                    if kopffelder.get("abrechnungstag", True):
                        fl.addRow("Abrechnungstag:", self._make_preview_widget({
                            "typ": "Zahl", "standard": "Auftragsdatum"}))
            else:
                fl.addRow("Dokumenttyp:", self._make_preview_widget({
                    "typ": "Auswahl", "optionen": titel}))
                from core.dokument_ausgabe_regeln import formular_bereich_sichtbar
                preview_cfg = {**cfg, 'pdf_engine': self._vorlage_engine}
                basis = formular_bereich_sichtbar('ausgabe', preview_cfg)
                if self._preview_regelzustand('ausgabe', sichtbar=basis, aktiv=basis)[0]:
                    fl.addRow("Ausgabe:", self._make_preview_widget({
                        "typ": "Auswahl", "optionen": "Digital,Brief"}))
            fl.addRow("Nummer:", self._make_preview_widget({
                "typ": "Text", "standard": "(wird vergeben)"}))
            if self._preview_regelzustand('zahlungsziel')[0]:
                fl.addRow("Zahlungsziel (Tage):", self._make_preview_widget({
                    "typ": "Zahl", "standard": str(cfg.get("faellig_tage") or 14)}))
        elif key == "empfaenger":
            fl.addRow(self._make_preview_widget({"typ": "Datensatz-Auswahl",
                                                 "label": "Name",
                                                 "quelle": self._empfaenger_quelle}))
            fl.addRow("Kunden-/Personalnummer:", self._make_preview_widget({"typ": "Text"}))
            fl.addRow("Adresse:", self._make_preview_widget({"typ": "Mehrzeilig"}))
            fl.addRow("E-Mail:", self._make_preview_widget({"typ": "Text"}))
            fl.addRow("Telefon:", self._make_preview_widget({"typ": "Text"}))
            if self._empfaenger_quelle == "kunden":
                speichern = QPushButton("Kundendaten speichern")
                speichern.setEnabled(False)
                fl.addRow("", speichern)
        elif key == "positionen":
            lbl = QLabel("Positionstabelle mit Artikeln / Leistungen")
            lbl.setFrameStyle(QFrame.Box)
            lbl.setStyleSheet("padding: 8px; border: 1px solid #59605b;")
            fl.addRow(lbl)
        elif key == "zahlung":
            if getattr(self, "_preview_cfg", {}).get("zahlung") == "keine":
                box.setVisible(False)
            else:
                choices = QWidget()
                hl = QHBoxLayout(choices)
                hl.setContentsMargins(0, 0, 0, 0)
                for zahlart in ("Bar", "PayPal", "Überweisung", "SEPA"):
                    cb = QCheckBox(zahlart)
                    cb.setEnabled(False)
                    hl.addWidget(cb)
                hl.addStretch()
                fl.addRow("Zahlungsmethoden:", choices)
        elif key == "skonto":
            fl.addRow("Skonto:", self._make_preview_widget({"typ": "Ja/Nein"}))
        elif key == "bemerkung":
            fl.addRow("Bemerkung:", self._make_preview_widget({"typ": "Mehrzeilig"}))
        elif key == "text":
            fl.addRow("Freitext:", self._make_preview_widget({"typ": "Mehrzeilig"}))
        elif key == "summe":
            fl.addRow("Gutscheinwert:", self._make_preview_widget({"typ": "Betrag"}))
        return box

    def _preview_tab_auswahl(self):
        row = self.tabs.currentRow()
        if row >= 0 and row < self.preview_tabs.count():
            self.preview_tabs.setCurrentIndex(row)

    def _refresh_preview(self):
        vorher = self.preview_tabs.currentIndex()
        while self.preview_tabs.count():
            page = self.preview_tabs.widget(0)
            self.preview_tabs.removeTab(0)
            page.deleteLater()
        from core.formular_vorschau import vorschau_daten
        rohe_tabs = [
            {"titel": self._cell(self.tabs, r, 0),
             "feldtitel": self._tab_feldtitel.get(self._cell(self.tabs, r, 0), ""),
             "bereiche": [x.strip() for x in self._cell(self.tabs, r, 1).split(",") if x.strip()]}
            for r in range(self.tabs.rowCount())
            if self._cell(self.tabs, r, 0) != "Anhänge"
        ]
        tabs, felder, warnungen = vorschau_daten(
            rohe_tabs, self._felder_liste(), self._empfaenger_anzeigen)
        self.preview_warnung.setText("Konfiguration prüfen: " + "; ".join(warnungen))
        self.preview_warnung.setVisible(bool(warnungen))
        # Reihenfolge nach dem linken Editor, inklusive systemseitiger Anhänge.
        tab_by_name = {t["titel"]: t for t in tabs}
        names = [self._cell(self.tabs, r, 0) for r in range(self.tabs.rowCount())]
        if "Anhänge" not in names and self._anhaenge_aktiv:
            names.append("Anhänge")
        if not self._anhaenge_aktiv:
            names = [name for name in names if name != "Anhänge"]
        for name in names:
            if name == "Anhänge":
                host = QWidget()
                col = QVBoxLayout(host)
                col.setContentsMargins(14, 14, 14, 14)
                col.addWidget(QLabel("PDFs und Bilder als zusätzliche Dokumentseiten"))
                kasten = QGroupBox("Anhänge")
                fl = QFormLayout(kasten)
                fl.addRow("Anh.-Nr.:", self._make_preview_widget(
                    {"typ": "Text", "standard": "ANH-0001"}))
                fl.addRow("Kostenart:", self._make_preview_widget({
                    "typ": "Auswahl", "optionen": "Fahrt,Übernachtung,Verpflegung,Bewirtung,Sonstige"}))
                fl.addRow("Beschreibung:", self._make_preview_widget({"typ": "Text"}))
                fl.addRow("Datei:", self._make_preview_widget({"typ": "Text", "standard": "Rechnung.pdf"}))
                col.addWidget(kasten)
                col.addWidget(QLabel("+ Anhang hinzufügen     Angaben bearbeiten     Entfernen"))
                if self.ocr_anhaenge.isChecked():
                    col.addWidget(QLabel("Betrag/Kostenart erkennen (OCR) – mit Bestätigung"))
                col.addStretch(1)
            else:
                tab = tab_by_name.get(name)
                if tab is None:
                    continue
                host = QWidget()
                col = QVBoxLayout(host)
                col.setContentsMargins(14, 14, 14, 14)
                col.setSpacing(8 if self._inline_formular else 12)
                for key in tab.get("bereiche", []):
                    sichtbar, aktiv = self._preview_regelzustand(key)
                    if sichtbar:
                        bereich = self._bereich_preview(key)
                        bereich.setEnabled(aktiv)
                        col.addWidget(bereich)
                eig = [f for f in felder if f.get("tab") == name]
                if eig:
                    if self._inline_formular:
                        from ui.dokument_formular_mixin import _formular_feldtitel
                        box = QGroupBox(_formular_feldtitel(self._typ_titel, tab))
                    else:
                        box = QGroupBox(tab.get("feldtitel") or "Eigene Felder")
                    fl = QFormLayout(box)
                    fl.setContentsMargins(10, 15, 10, 12)
                    fl.setHorizontalSpacing(12)
                    fl.setVerticalSpacing(8)
                    for feld in eig:
                        if not self._preview_regelzustand("feld:" + feld["key"])[0]:
                            continue
                        widget = self._make_preview_widget(feld)
                        if feld.get("typ") == "Datensatz-Auswahl":
                            fl.addRow(widget)
                        else:
                            fl.addRow(feld["label"] + (" *" if feld.get("pflicht") else "") + ":", widget)
                        if feld.get("typ") == "Datensatz-Auswahl":
                            zielnamen = {f["key"]: f["label"] for f in felder}
                            from core.formular_quellen import STANDARD_FORMULARZIELE
                            zielnamen.update(STANDARD_FORMULARZIELE)
                            gefuellt = [zielnamen.get(z, z) for z in
                                       feld.get("formular_zuordnungen", {}).values()]
                            if gefuellt:
                                info = QLabel("↳ Füllt bei Auswahl: " + ", ".join(gefuellt))
                                info.setWordWrap(True)
                                info.setStyleSheet("color: #6fbf92; font-size: 11px;")
                                fl.addRow("", info)
                    col.addWidget(box)
                if not tab.get("bereiche") and not eig:
                    empty = QLabel("Diese Registerkarte enthält noch keine Felder. "
                                   "Doppelklick links, um eigene Felder anzulegen.")
                    empty.setWordWrap(True)
                    empty.setStyleSheet("color: palette(mid);")
                    col.addWidget(empty)
                col.addStretch(1)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            # Den uneinheitlichen grauen Vorschaublock durchgehend angleichen.
            host.setObjectName("formularPreviewContent")
            host.setStyleSheet("QWidget#formularPreviewContent { background: #1e1e1e; }")
            scroll.setStyleSheet(
                "QScrollArea { background: #1e1e1e; border: 0px; } "
                "QScrollArea > QWidget { background: #1e1e1e; }")
            scroll.viewport().setAutoFillBackground(False)
            scroll.setWidget(host)
            if self._inline_formular:
                from ui.responsive_forms import protect_form_scroll
                protect_form_scroll(scroll)
            tab_index = self.preview_tabs.addTab(scroll, name)
            if name != "Allgemein":
                sichtbar, aktiv = self._preview_regelzustand("tab:" + name)
                self.preview_tabs.setTabVisible(tab_index, sichtbar)
                self.preview_tabs.setTabEnabled(tab_index, aktiv)
        # Auswahl bleibt beim Doppelklick/Sortieren erhalten.
        selected = self.tabs.currentRow()
        ziel = selected if selected >= 0 else vorher
        if self.preview_tabs.count():
            self.preview_tabs.setCurrentIndex(min(max(0, ziel), self.preview_tabs.count() - 1))

    def set_registrierte_vorlage(self, name, engine="word"):
        """Globale ReportLab-Variablen automatisch zu Formularfeldern machen.

        Der Vorlagenwechsel ändert nur den aktuell bearbeiteten Typ-Entwurf;
        persistiert wird erst beim expliziten Speichern des Dokumenttyps.
        """
        self._vorlage_name = str(name or "standard")
        self._vorlage_engine = "reportlab" if engine == "reportlab" else "word"
        self._berichtfelder = {}
        self._pflicht_standard = []
        self._zahlungs_detail_regeln = {}
        if self._vorlage_engine == "reportlab":
            try:
                from pathlib import Path
                from core.storage import data_dir
                from integrations.reportlab_designer.vendor.sortware_library import Bibliothek
                from integrations.reportlab_designer.template_fields import vorlagen_felder
                lib = Bibliothek(Path(data_dir()) / "vorlagen" / "reportlab_designer")
                doc = lib.vorlage_fuer(self._typ_titel)
                if doc is None:
                    # Noch nicht aktivierte Systemkopien bieten bereits
                    # automatisch erkannte Felder im Formulardesigner.
                    doc = next((lib.hole(m["id"]) for m in lib.liste()
                                if m.get("system_key") == self._vorlage_name), None)
                if doc:
                    self._berichtfelder = vorlagen_felder(doc["spec"])
            except (OSError, ValueError, KeyError):
                pass
            self._berichtfelder_uebernehmen()
        self._refresh_preview()
        return dict(self._berichtfelder)

    def _berichtfelder_uebernehmen(self):
        bestehend = self._felder_liste()
        keys = {f["key"] for f in bestehend}
        neu = []
        for name, typ in self._berichtfelder.items():
            if name in keys:
                continue
            neu.append({"key": name, "label": name.rsplit(".", 1)[-1].replace("_", " ").title(),
                        "typ": typ, "tab": "Allgemein", "pflicht": False,
                        "optionen": "", "standard": ""})
        if neu:
            self._set_fields_from_list(bestehend + neu)
            self._refresh_preview()
        return len(neu)

    def _variablen_ermitteln(self):
        if self._vorlage_engine != "word":
            return
        from documents.layouts import word_template_path
        pfad = word_template_path(self._vorlage_name)
        if not pfad:
            QMessageBox.warning(self, "Word-Vorlage", "Diese registrierte Vorlage ist nicht verfügbar.")
            return
        existing = self._felder_liste()
        bekannte = [f["key"] for f in existing]
        for feld in existing:
            bekannte.extend((feld.get("zuordnungen") or {}).values())
        try:
            variablen = unbekannte_variablen(pfad, bekannte)
            tab = self._cell(self.tabs, self.tabs.currentRow(), 0)
            if tab in ("", "Anhänge"):
                tab = "Allgemein"
            for key in variablen:
                existing.append({"tab": tab, "key": key,
                                 "label": key.split(".")[-1].replace("_", " ").title(),
                                 "typ": "Text", "pflicht": False, "optionen": "", "standard": ""})
            validiere_felder(existing, self.konfiguration()["formular_tabs"])
        except (ValueError, OSError, Exception) as exc:
            QMessageBox.warning(self, "Word-Variablen", str(exc))
            return
        self._set_fields_from_list(existing)
        self._refresh_preview()
        QMessageBox.information(self, "Word-Variablen",
            f"{len(variablen)} neue Eingabefelder erkannt und auf »{tab}« angelegt. "
            "Mit Doppelklick auf die Registerkarte kannst du sie bearbeiten.")

    def set_typ_name(self, name, auftrag=False):
        self._typ_titel = str(name or "Dokument")
        self._typ_auftrag = bool(auftrag)
        self.preview_titel.setText(self._typ_titel + " erstellen")
        self.preview_ok.setText("Dokument erstellen")

    def laden(self, cfg):
        self._preview_cfg = dict(cfg or {})
        self._pflicht_standard = list(cfg.get("formular_pflicht_standard") or [])
        self._zahlungs_detail_regeln = dict(cfg.get("zahlungs_detail_regeln") or {})
        self.ocr_anhaenge.setChecked(bool(cfg.get("ocr_anhaenge", False)))
        self._anhaenge_aktiv = bool(cfg.get("formular_anhaenge_aktiv", True))
        self.tabs.setRowCount(0)
        self.fields.setRowCount(0)
        self._feld_meta = {}
        self._tab_feldtitel = {}
        from core.formular_element_regeln import startregeln
        self._element_regeln = startregeln(cfg)
        self._empfaenger_anzeigen = bool(cfg.get("formular_empfaenger", True))
        self._empfaenger_quelle = cfg.get("formular_empfaenger_quelle", "kunden")
        if self._empfaenger_quelle not in ("kunden", "mitarbeiter", "lieferanten", "unternehmen"):
            self._empfaenger_quelle = "kunden"
        from core.formular_bereiche import rechnungsangaben_in_tabs, sichtbare_bereiche_in_tabs
        gespeicherte_tabs = validiere_tabs(
            cfg.get("formular_tabs") or DEFAULT_TABS,
            empfaenger_anzeigen=cfg.get("formular_empfaenger", True))
        # Historische Registries enthalten teils alle optionalen Standard-
        # bereiche unter Allgemein, obwohl der Dokumenttyp sie ausblendet.
        # Die Auswahl links richtet sich nach der tatsächlichen Sichtbarkeit.
        aktuelle_tabs = sichtbare_bereiche_in_tabs(
            gespeicherte_tabs, cfg, self._typ_titel,
            getattr(self, "_typ_auftrag", False))
        aktuelle_tabs = rechnungsangaben_in_tabs(aktuelle_tabs, cfg, self._typ_titel)
        for tab in aktuelle_tabs:
            beschreibung = ", ".join(BEREICHE.get(x, x) for x in tab.get("bereiche", []))
            r = self._add(self.tabs, [tab["titel"], ", ".join(tab.get("bereiche", []))])
            self.tabs.item(r, 1).setToolTip(beschreibung)
            if tab.get("feldtitel"):
                self._tab_feldtitel[tab["titel"]] = tab["feldtitel"]
        self._set_fields_from_list(cfg.get("formular_felder") or [])
        # Anhänge ist optional. Falls entfernt: nicht erneut erzwingen.
        if self._anhaenge_aktiv:
            from core.formular_reihenfolge import anhaenge_position
            einfügen = anhaenge_position(cfg, self.tabs.rowCount())
            self.tabs.insertRow(einfügen)
            self._setzen(self.tabs, einfügen, ["Anhänge", "PDFs, Bilder, Anlagennummern"])
        if self.tabs.rowCount():
            self.tabs.selectRow(0)
        self._aktionen_aktualisieren()
        self._refresh_preview()

    def konfiguration(self):
        anh_pos = next((r for r in range(self.tabs.rowCount())
                        if self._cell(self.tabs, r, 0) == "Anhänge"), self.tabs.rowCount())
        tabs = validiere_tabs([
            {"titel": self._cell(self.tabs, r, 0),
             "feldtitel": self._tab_feldtitel.get(self._cell(self.tabs, r, 0), ""),
             "bereiche": [x.strip() for x in self._cell(self.tabs, r, 1).split(",") if x.strip()]}
            for r in range(self.tabs.rowCount())
            if self._cell(self.tabs, r, 0) != "Anhänge"],
            empfaenger_anzeigen=self._empfaenger_anzeigen)
        felder = validiere_felder(self._felder_liste(), tabs)
        from core.formular_element_regeln import validiere_element_regeln
        regeln = validiere_element_regeln(self._element_regeln, tabs, felder)
        result = {"formular_tabs": tabs, "formular_felder": felder,
                "formular_element_regeln": regeln,
                "formular_anhaenge_position": max(1, anh_pos),
                "formular_anhaenge_aktiv": self._anhaenge_aktiv,
                "formular_empfaenger": self._empfaenger_anzeigen,
                "formular_empfaenger_quelle": self._empfaenger_quelle,
                "formular_pflicht_standard": list(self._pflicht_standard),
                "zahlungs_detail_regeln": dict(self._zahlungs_detail_regeln),
                "ocr_anhaenge": self.ocr_anhaenge.isChecked()}
        if self._typ_titel == "Rechnung":
            result["formular_rechnungsangaben_aktiv"] = any(
                "rechnungsangaben" in tab["bereiche"] for tab in tabs)
            from core.formular_bereiche import RECHNUNGSANGABEN_POSITION_V2
            result[RECHNUNGSANGABEN_POSITION_V2] = True
        return result
