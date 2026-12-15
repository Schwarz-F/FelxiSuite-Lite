"""Wiederverwendbare, konfigurierbare Suchmaske für Dokumente und Aufträge."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QTableView, QTableWidget, QTableWidgetItem, QHeaderView,
    QDialogButtonBox, QWidget, QMessageBox, QFormLayout, QListWidget, QListWidgetItem,
    QComboBox, QCheckBox, QGroupBox, QAbstractItemView)
from core.formular_quellen import QUELLEN, lade_datensaetze, finde_datensaetze
from ui.readonly_rows_model import ReadonlyRowsModel


class DatensatzSuche(QDialog):
    def __init__(self, feld, session=None, parent=None):
        super().__init__(parent)
        self.feld = feld
        self.quelle = feld['quelle']
        self.cfg = QUELLEN[self.quelle]
        self.gewaehlt = None
        self.setWindowTitle(self.cfg['titel'] + ' auswählen')
        self.resize(720, 530)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('Suchbegriff eingeben, Datensatz auswählen und übernehmen.'))
        self.suche = QLineEdit()
        self.suche.setPlaceholderText('Name, Nummer oder weitere konfigurierte Angaben suchen …')
        self.suche.setClearButtonEnabled(True)
        layout.addWidget(self.suche)
        spalten = [feld.get('anzeigefeld') or self.cfg['anzeige']]
        spalten += [s for s in feld['suchfelder'] if s not in spalten]
        self.spalten = spalten
        self.modell = ReadonlyRowsModel(
            spalten, [self.cfg['felder'][k] for k in spalten], self)
        self.tabelle = QTableView()
        self.tabelle.setModel(self.modell)
        self.tabelle.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tabelle.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tabelle.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tabelle.verticalHeader().hide()
        self.tabelle.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.tabelle.doubleClicked.connect(lambda _idx: self._uebernehmen())
        layout.addWidget(self.tabelle, 1)
        self.status = QLabel('')
        layout.addWidget(self.status)
        actions = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        actions.button(QDialogButtonBox.Ok).setText('Übernehmen')
        actions.accepted.connect(self._uebernehmen)
        actions.rejected.connect(self.reject)
        layout.addWidget(actions)
        self.datensaetze = lade_datensaetze(self.quelle, session=session,
                                             bankdaten=bool(feld.get("bankdaten_erlaubt")))
        self.anzeige = []
        self.suche.textChanged.connect(self._filtern)
        self._filtern('')
        self.suche.setFocus()

    def _filtern(self, text):
        self.anzeige = finde_datensaetze(self.datensaetze, text, self.feld['suchfelder'])
        self.modell.set_rows(self.anzeige)
        self.status.setText(f'{len(self.anzeige)} Treffer angezeigt (maximal 200)')
        if self.anzeige:
            self.tabelle.selectRow(0)

    def _uebernehmen(self):
        index = self.tabelle.currentIndex().row()
        if index < 0 or index >= len(self.anzeige):
            QMessageBox.information(self, 'Datensatz', 'Bitte einen Datensatz auswählen.')
            return
        self.gewaehlt = dict(self.anzeige[index])
        self.accept()


class DatensatzFeld(QWidget):
    """Eine Suche mit direkt darunter angeordneten Ergebniszeilen.

    Der Elterneditor fügt dieses Widget als *ganze* Formularzeile hinzu.
    Somit haben Name und übernommene Eigenschaften dieselbe linke Kante;
    es gibt keine zusätzliche eingerückte Gruppe und keine zweite Suche.
    """
    changed = Signal()

    def __init__(self, feld, session=None, parent=None):
        super().__init__(parent)
        self.feld = feld
        self.session = session
        self.datensatz = {}
        self._resultate = {}
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)

        row = QWidget(self)
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(8)
        self.anzeige = QLineEdit()
        self.anzeige.setReadOnly(True)
        self.anzeige.setPlaceholderText("Datensatz suchen und auswählen …")
        rl.addWidget(self.anzeige, 1)
        btn = QPushButton("Suchen …")
        btn.clicked.connect(self._suchen)
        rl.addWidget(btn)
        reset = QPushButton("✕")
        reset.setToolTip("Auswahl zurücksetzen")
        reset.clicked.connect(self.leeren)
        rl.addWidget(reset)
        form.addRow(feld.get("label", "Datensatz") + (" *" if feld.get("pflicht") else "") + ":", row)

        from core.formular_quellen import QUELLEN
        from core.formular_quellen import freigegebene_felder
        labels = freigegebene_felder(feld.get("quelle"), feld.get("bankdaten_erlaubt", False))
        zeigen = feld.get("anzeigen_felder")
        if zeigen is None:
            zeigen = list(feld.get("zuordnungen") or {})
        for source in zeigen:
            if source not in labels:
                continue
            edit = QLineEdit()
            edit.setReadOnly(source not in feld.get("editierbare_quellfelder", []))
            if source in feld.get("editierbare_quellfelder", []):
                edit.setPlaceholderText("Automatisch ausgefüllt · danach änderbar")
                edit.textEdited.connect(self._quellwert_geaendert)
            else:
                edit.setPlaceholderText("Wird automatisch ausgefüllt")
            edit.setToolTip("Word: {{" + str(feld.get("zuordnungen", {}).get(source, "")) + "}}")
            self._resultate[source] = edit
            form.addRow(labels[source] + ":", edit)

    def _suchen(self):
        try:
            dialog = DatensatzSuche(self.feld, self.session, self)
        except Exception as exc:
            import logging
            logging.exception("Datensatzsuche konnte nicht geöffnet werden")
            QMessageBox.warning(self, "Datensatzsuche", str(exc))
            return
        if dialog.exec() == QDialog.Accepted and dialog.gewaehlt is not None:
            self.set_datensatz(dialog.gewaehlt)

    def set_datensatz(self, record, emit=True):
        self.datensatz = dict(record or {})
        self.anzeige.setText(str(self.datensatz.get(self.feld["anzeigefeld"], "")))
        for key, widget in self._resultate.items():
            widget.setText(str(self.datensatz.get(key, "")))
        if emit:
            self.changed.emit()

    def _quellwert_geaendert(self, _text):
        self.changed.emit()

    def quellwert(self, source):
        w = self._resultate.get(source)
        if source in self.feld.get("editierbare_quellfelder", []) and w is not None:
            return w.text()
        return str(self.datensatz.get(source, "") or "")

    def set_quellwert(self, source, value):
        if source in self.feld.get("editierbare_quellfelder", []) and source in self._resultate:
            self._resultate[source].setText(str(value or ""))

    def leeren(self):
        self.set_datensatz({})

    def text(self):
        return self.anzeige.text()


class DatensatzKonfigurationDialog(QDialog):
    """Eine Datenquelle, eine Suche, beliebig viele Gruppenfelder.

    Pro Systemspalte wird die Word-Variable nur einmal eingegeben. Ein
    Häkchen entscheidet, ob die Spalte direkt unter dem Suchfeld erscheint.
    Ältere Formular-Zielzuordnungen bleiben beim Bearbeiten erhalten.
    """

    def __init__(self, variable, bestehend=None, parent=None, formular_felder=None):
        super().__init__(parent)
        from core.formular_quellen import QUELLEN
        self.variable = str(variable or "").strip()
        self.bestehend = dict(bestehend or {})
        self.formular_felder = list(formular_felder or [])
        self.setWindowTitle("Systemdaten als Gruppe zuordnen")
        self.resize(820, 670)
        v = QVBoxLayout(self)
        info = QLabel(
            "Eine Suche füllt alle ausgewählten Angaben. Wähle die Datenquelle "
            "und markiere, was angezeigt werden soll. Für jede Eigenschaft "
            "kannst du direkt hier den Word-Platzhalter festlegen – keine "
            "weiteren Suchfelder erforderlich.")
        info.setWordWrap(True)
        v.addWidget(info)
        form = QFormLayout()
        self.quelle = QComboBox()
        for key, config in QUELLEN.items():
            self.quelle.addItem(config["titel"], key)
        form.addRow("Systemdaten aus:", self.quelle)
        self.anzeigefeld = QComboBox()
        form.addRow("Angezeigter Datensatzname:", self.anzeigefeld)
        v.addLayout(form)
        self.bankdaten = QCheckBox("Bankdaten (IBAN, BIC, Bankname) freigeben – Personalrechte erforderlich")
        self.bankdaten.setChecked(bool(self.bestehend.get("bankdaten_erlaubt", False)))
        self.bankdaten.toggled.connect(lambda _v: self._quelle_geaendert())
        v.addWidget(self.bankdaten)

        searches = QGroupBox("Suchen in")
        s_layout = QVBoxLayout(searches)
        self.suchfelder = QListWidget()
        self.suchfelder.setMaximumHeight(105)
        s_layout.addWidget(self.suchfelder)
        v.addWidget(searches)

        group = QGroupBox("Angaben der ausgewählten Person / des Objekts")
        group_layout = QVBoxLayout(group)
        hint = QLabel(
            "Word-Variable: z. B. mitarbeiter.personalnummer für "
            "{{mitarbeiter.personalnummer}}. Häkchen: Angabe sichtbar im Formular.")
        hint.setWordWrap(True)
        group_layout.addWidget(hint)
        self.mapping = QTableWidget(0, 4)
        self.mapping.setHorizontalHeaderLabels([
            "Systemfeld", "Word-Variable", "Im Formular anzeigen", "Nach Auswahl ändern"])
        self.mapping.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.mapping.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.mapping.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.mapping.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.mapping.verticalHeader().hide()
        self.mapping.setSelectionBehavior(QAbstractItemView.SelectRows)
        group_layout.addWidget(self.mapping, 1)
        v.addWidget(group, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._pruefen)
        buttons.rejected.connect(self.reject)
        v.addWidget(buttons)
        self.quelle.currentIndexChanged.connect(self._quelle_geaendert)
        index = self.quelle.findData(self.bestehend.get("quelle", "mitarbeiter"))
        self.quelle.setCurrentIndex(max(index, 0))
        self._quelle_geaendert()

    def _quelle_geaendert(self, *_):
        from core.formular_quellen import QUELLEN, standard_gruppenfelder
        quelle = self.quelle.currentData()
        cfg = QUELLEN[quelle]
        from core.formular_quellen import freigegebene_felder
        bank = bool(self.bankdaten.isChecked() and quelle == "mitarbeiter")
        self.bankdaten.setVisible(quelle == "mitarbeiter")
        felder = freigegebene_felder(quelle, bank)
        same = quelle == self.bestehend.get("quelle")
        template_var = (f"{quelle}.auswahl" if not self.bestehend and
                        self.variable == "mitarbeiter.auswahl" else self.variable)
        stored = (dict(self.bestehend.get("zuordnungen") or {}) if same
                  else standard_gruppenfelder(quelle, template_var))
        visible = (self.bestehend.get("anzeigen_felder") if same else None)
        if visible is None:
            visible = list(stored)
        search = (self.bestehend.get("suchfelder") if same else None) or cfg["suche"]
        self.anzeigefeld.clear()
        for key, label in felder.items():
            self.anzeigefeld.addItem(label, key)
        desired = self.bestehend.get("anzeigefeld", cfg["anzeige"]) if same else cfg["anzeige"]
        self.anzeigefeld.setCurrentIndex(max(0, self.anzeigefeld.findData(desired)))
        self.suchfelder.clear()
        for key, label in felder.items():
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, key)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if key in search else Qt.Unchecked)
            self.suchfelder.addItem(item)
        self.mapping.setRowCount(0)
        for src, label in cfg["felder"].items():
            row = self.mapping.rowCount()
            self.mapping.insertRow(row)
            it = QTableWidgetItem(label)
            it.setData(Qt.UserRole, src)
            it.setFlags(it.flags() & ~Qt.ItemIsEditable)
            self.mapping.setItem(row, 0, it)
            self.mapping.setItem(row, 1, QTableWidgetItem(stored.get(src, "")))
            state = QTableWidgetItem()
            state.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable)
            state.setCheckState(Qt.Checked if src in visible else Qt.Unchecked)
            self.mapping.setItem(row, 2, state)
            edit_state = QTableWidgetItem()
            edit_state.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable)
            editable = self.bestehend.get("editierbare_quellfelder", []) if same else []
            edit_state.setCheckState(Qt.Checked if src in editable else Qt.Unchecked)
            self.mapping.setItem(row, 3, edit_state)

    def _pruefen(self):
        from core.formular_quellen import (QUELLEN, standard_gruppenfelder,
                                           validiere_zuordnungen)
        quelle = self.quelle.currentData()
        suche = [self.suchfelder.item(i).data(Qt.UserRole)
                 for i in range(self.suchfelder.count())
                 if self.suchfelder.item(i).checkState() == Qt.Checked]
        if not suche:
            QMessageBox.warning(self, "Suchfelder", "Mindestens eine Suchspalte auswählen.")
            return
        template_var = (f"{quelle}.auswahl" if not self.bestehend and
                        self.variable == "mitarbeiter.auswahl" else self.variable)
        vorgeschlagen = standard_gruppenfelder(quelle, template_var)
        mappings = {}
        anzeigen = []
        editierbar = []
        for row in range(self.mapping.rowCount()):
            src = self.mapping.item(row, 0).data(Qt.UserRole)
            variable = self.mapping.item(row, 1).text().strip()
            show = self.mapping.item(row, 2).checkState() == Qt.Checked
            if show and not variable:
                variable = vorgeschlagen.get(src, f"{quelle}.{src}")
            if variable:
                mappings[src] = variable
            if show:
                anzeigen.append(src)
                if self.mapping.item(row, 3).checkState() == Qt.Checked:
                    editierbar.append(src)
        if not mappings:
            QMessageBox.warning(self, "Feldzuordnung",
                                "Bitte mindestens ein Feld für die Übernahme auswählen.")
            return
        try:
            mappings = validiere_zuordnungen(quelle, mappings,
                                             self.bankdaten.isChecked() and quelle == "mitarbeiter")
        except ValueError as exc:
            QMessageBox.warning(self, "Word-Variablen", str(exc))
            return
        self.ergebnis = {
            "quelle": quelle,
            "anzeigefeld": self.anzeigefeld.currentData(),
            "suchfelder": suche,
            "zuordnungen": mappings,
            "anzeigen_felder": anzeigen,
            "editierbare_quellfelder": editierbar,
            "bankdaten_erlaubt": bool(self.bankdaten.isChecked() and quelle == "mitarbeiter"),
            # Frühere, ausdrücklich gesetzte Formularziele bleiben erhalten.
            "formular_zuordnungen": dict(self.bestehend.get("formular_zuordnungen") or {})
            if quelle == self.bestehend.get("quelle") else {},
        }
        self.accept()
