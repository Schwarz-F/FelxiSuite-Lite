"""Interaktiver Editor für einen abgebrochenen SQLite-Altdatenimport.

Nichts in diesem Dialog schreibt Originaldaten. Erst die Bestätigung gibt
geprüfte Reparaturanweisungen an den normalen Migrations-Worker zurück.
"""
from __future__ import annotations

import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QHeaderView, QInputDialog, QLabel, QMessageBox, QPlainTextEdit, QPushButton,
    QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from core.migration_repair import inspect_migration


class _JsonEditor(QDialog):
    def __init__(self, source, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Quellinhalt bearbeiten – ' + source.key)
        self.resize(850, 650)
        self.value = None
        layout = QVBoxLayout(self)
        title = QLabel('JSON-Daten für die Migration bearbeiten – die Originalquelle bleibt unverändert.')
        title.setWordWrap(True)
        layout.addWidget(title)
        self.text = QPlainTextEdit()
        self.text.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.text.setPlainText(source.text if source.parse_error or not source.edited else
                               json.dumps(source.data, ensure_ascii=False, indent=2))
        layout.addWidget(self.text, 1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Save).setText('Prüfen und übernehmen')
        self.buttons.button(QDialogButtonBox.Cancel).setText('Abbrechen')
        self.buttons.accepted.connect(self._check)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    def _check(self):
        from core.migration_repair import _strict_json, _serialize
        try:
            self.value = _strict_json(self.text.toPlainText())
            _serialize(self.value)
        except (ValueError, TypeError) as exc:
            QMessageBox.warning(self, 'Ungültiges JSON', str(exc))
            return
        self.accept()


class MigrationsReparaturDialog(QDialog):
    """Fehlerliste, Datensatzvorschau, gezielte Änderungen und Freigabe."""

    def __init__(self, fehlermeldung='', parent=None):
        super().__init__(parent)
        self.setWindowTitle('Migration reparieren – FelxiSuite Lite')
        self.resize(1120, 760)
        self.setMinimumSize(800, 550)
        self.fixes = None
        self.report = None
        self.fehler = fehlermeldung

        main = QVBoxLayout(self)
        titel = QLabel('Migrationsprobleme direkt beheben')
        titel.setStyleSheet('font-size: 19px; font-weight: 600;')
        main.addWidget(titel)
        hint = QLabel('Alle Änderungen werden zunächst nur als Reparaturvorschlag vorgemerkt. '
                      'Die unveränderten Originaldaten werden vor der Migration gesichert. '
                      'Bei doppelten IDs bleibt der erste Datensatz bestehen; ändere nur die weiteren IDs.')
        hint.setWordWrap(True)
        main.addWidget(hint)

        self.status = QLabel('Datenquellen werden geprüft …')
        self.status.setWordWrap(True)
        main.addWidget(self.status)
        splitter = QSplitter(Qt.Vertical)
        main.addWidget(splitter, 1)

        top = QWidget()
        top_l = QVBoxLayout(top)
        top_l.setContentsMargins(0, 0, 0, 0)
        top_l.addWidget(QLabel('Gefundene Probleme – Eintrag auswählen, um ihn zu bearbeiten'))
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(['Fehler', 'Quelle', 'Bereich', 'Datensatz', 'Beschreibung'])
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(4, QHeaderView.Stretch)
        for col in range(4):
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        top_l.addWidget(self.table, 1)
        actions = QHBoxLayout()
        self.btn_id = QPushButton('Ausgewählte ID ändern …')
        self.btn_auto = QPushButton('Doppelte IDs automatisch korrigieren')
        self.btn_key = QPushButton('Quellnamen ändern …')
        self.btn_id.clicked.connect(self._edit_id)
        self.btn_auto.clicked.connect(self._fix_all_ids)
        self.btn_key.clicked.connect(self._rename)
        for button in (self.btn_id, self.btn_auto, self.btn_key):
            actions.addWidget(button)
        actions.addStretch(1)
        top_l.addLayout(actions)
        splitter.addWidget(top)

        bottom = QWidget()
        bottom_l = QVBoxLayout(bottom)
        bottom_l.setContentsMargins(0, 0, 0, 0)
        sourcebar = QHBoxLayout()
        sourcebar.addWidget(QLabel('Datenquelle:'))
        self.source_combo = QComboBox()
        self.source_combo.setMinimumWidth(300)
        sourcebar.addWidget(self.source_combo, 1)
        self.btn_json = QPushButton('JSON-Inhalt bearbeiten …')
        self.btn_json.clicked.connect(self._edit_json)
        sourcebar.addWidget(self.btn_json)
        bottom_l.addLayout(sourcebar)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setLineWrapMode(QPlainTextEdit.NoWrap)
        bottom_l.addWidget(self.preview, 1)
        splitter.addWidget(bottom)
        splitter.setSizes([420, 230])

        risk = QLabel('Hinweis: Geänderte Datensatz-IDs können bestehende Verweise beeinflussen. '
                      'Prüfe solche Verknüpfungen nach der Migration.')
        risk.setWordWrap(True)
        main.addWidget(risk)
        footer = QHBoxLayout()
        self.btn_copy = QPushButton('Fehlerdetails kopieren')
        self.btn_copy.clicked.connect(self._copy_errors)
        footer.addWidget(self.btn_copy)
        footer.addStretch(1)
        self.btn_cancel = QPushButton('Migration abbrechen')
        self.btn_cancel.clicked.connect(self.reject)
        footer.addWidget(self.btn_cancel)
        self.btn_finish = QPushButton('Prüfen und Migration erneut starten')
        self.btn_finish.clicked.connect(self._finish)
        footer.addWidget(self.btn_finish)
        main.addLayout(footer)

        self.table.itemSelectionChanged.connect(self._select_issue)
        self.source_combo.currentIndexChanged.connect(self._show_source)
        try:
            self.report = inspect_migration()
        except Exception as exc:
            self.status.setText('Die Datenquellen konnten nicht gelesen werden: ' + str(exc))
        self._refresh()

    def _issue(self):
        if not self.report:
            return None
        row = self.table.currentRow()
        if 0 <= row < len(self.report.errors):
            return self.report.errors[row]
        return None

    def _source(self):
        if not self.report:
            return None
        origin = self.source_combo.currentData()
        return next((s for s in self.report.sources if s.origin == origin), None)

    def _refresh(self, origin=None):
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        if self.report:
            self.report.refresh()
            for issue in self.report.errors:
                row = self.table.rowCount()
                self.table.insertRow(row)
                kind = {'id': 'Doppelte ID', 'json': 'JSON-Fehler',
                        'source': 'Quellkonflikt', 'value': 'Datenfehler'}.get(issue.code, issue.code)
                cells = [kind, issue.key, issue.section or '–',
                         str(issue.index + 1) if issue.index >= 0 else '–', issue.message]
                for col, value in enumerate(cells):
                    item = QTableWidgetItem(value)
                    item.setToolTip(value)
                    self.table.setItem(row, col, item)
        self.table.blockSignals(False)
        previous = origin or self.source_combo.currentData()
        self.source_combo.blockSignals(True)
        self.source_combo.clear()
        if self.report:
            for src in self.report.sources:
                self.source_combo.addItem(f'{src.key}   [{src.origin}]', src.origin)
        found = self.source_combo.findData(previous)
        self.source_combo.setCurrentIndex(found if found >= 0 else (0 if self.source_combo.count() else -1))
        self.source_combo.blockSignals(False)
        self._show_source()
        count = len(self.report.errors) if self.report else 0
        if self.report and not count:
            self.status.setText(f'{len(self.report.sources)} Quellen geprüft – keine offenen Konflikte. '
                                'Die Reparatur kann jetzt übernommen werden.')
        else:
            self.status.setText(f'{count} offene Probleme in den Altdaten. '
                                f'Ursprünglicher Migrationsfehler: {self.fehler}')
        self.btn_finish.setEnabled(bool(self.report and not count and self.report.sources))
        self.btn_auto.setEnabled(bool(self.report and any(e.code == 'id' for e in self.report.errors)))
        self._select_issue()

    def _select_issue(self):
        issue = self._issue()
        self.btn_id.setEnabled(bool(issue and issue.code == 'id'))
        self.btn_key.setEnabled(bool(issue and issue.code == 'source'))
        if issue:
            index = self.source_combo.findData(issue.origin)
            if index >= 0:
                self.source_combo.setCurrentIndex(index)
        self._show_source()

    def _show_source(self, *_):
        source = self._source()
        self.btn_json.setEnabled(source is not None)
        if source is None:
            self.preview.clear()
            return
        issue = self._issue()
        if issue and issue.origin == source.origin and issue.index >= 0 and isinstance(source.data, dict):
            try:
                row = source.data[issue.section][issue.index]
                self.preview.setPlainText(
                    f'Ausgewählter Datensatz {issue.index+1} · ID {issue.stable_id}\n'
                    f'Konflikt mit Datensatz {issue.previous_index+1}\n\n' +
                    json.dumps(row, indent=2, ensure_ascii=False))
                return
            except (KeyError, IndexError, TypeError):
                pass
        try:
            text = json.dumps(source.data, indent=2, ensure_ascii=False) if not source.parse_error else source.text
        except (TypeError, ValueError):
            text = source.text
        self.preview.setPlainText(text)

    def _edit_id(self):
        issue = self._issue()
        if not issue or issue.code != 'id':
            return
        value, ok = QInputDialog.getText(self, 'Doppelte ID ersetzen',
            f'{issue.key} / {issue.section} / Datensatz {issue.index+1}\n'
            f'Bisherige ID: {issue.stable_id}\nNeue eindeutige ID:',
            text=issue.stable_id + '-2')
        if not ok:
            return
        try:
            self.report.set_id(issue.origin, issue.section, issue.index, value)
        except ValueError as exc:
            QMessageBox.warning(self, 'ID ungültig', str(exc))
            return
        self._refresh(issue.origin)

    def _fix_all_ids(self):
        reply = QMessageBox.question(self, 'IDs automatisch korrigieren',
              'Nur mehrfach verwendete IDs ab dem zweiten Vorkommen erhalten neue '
              'eindeutige IDs. Alle anderen Datenfelder bleiben erhalten.\n\n'
              'Externe Verweise auf die alten IDs lassen sich nicht immer eindeutig '
              'zuordnen. Anschließend solltest du Verknüpfungen prüfen. Fortfahren?',
              QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reply != QMessageBox.Yes:
            return
        changed = self.report.auto_fix_ids()
        self._refresh()
        QMessageBox.information(self, 'IDs korrigiert',
                                f'{changed} doppelte Datensatz-IDs wurden im Reparaturvorschlag ersetzt.')

    def _rename(self):
        issue = self._issue()
        if not issue or issue.code != 'source':
            return
        name, ok = QInputDialog.getText(self, 'Doppelte Datenquelle umbenennen',
                                        'Neuer eindeutiger SQL-Quellname (ohne .json):',
                                        text=issue.key + '-alt')
        if not ok:
            return
        try:
            self.report.rename(issue.origin, name)
        except ValueError as exc:
            QMessageBox.warning(self, 'Ungültiger Name', str(exc))
            return
        self._refresh(issue.origin)

    def _edit_json(self):
        source = self._source()
        if source is None:
            return
        dlg = _JsonEditor(source, self)
        if dlg.exec() != QDialog.Accepted:
            return
        try:
            self.report.edit_json(source.origin, dlg.text.toPlainText())
        except (ValueError, TypeError) as exc:
            QMessageBox.warning(self, 'Inhalt ungültig', str(exc))
            return
        self._refresh(source.origin)

    def _copy_errors(self):
        lines = [self.fehler]
        if self.report:
            lines.extend(f'{issue.code}: {issue.origin} ({issue.key}/{issue.section}) – {issue.message}'
                         for issue in self.report.errors)
        QApplication.clipboard().setText('\n'.join(lines))

    def _finish(self):
        if not self.report:
            return
        try:
            self.fixes = self.report.fixes()
        except ValueError as exc:
            QMessageBox.warning(self, 'Weitere Korrekturen nötig', str(exc))
            return
        self.accept()
