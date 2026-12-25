"""Personalisierbare Dashboard-Kacheln (ohne Script-/SQL-Ausführung).

Nur explizit freigegebene Bestandsquellen und Feldnamen; keine dynamischen
Imports, ausführbaren Formeln oder HTML aus Benutzerdaten. Diagramme, Tabellen,
Kennzahlen und Notizen werden im bestehenden Dashboard-Raster verwendet.
"""
import csv
from collections import Counter
from uuid import uuid4

from PySide6.QtCore import Qt, QMimeData, QRectF
from PySide6.QtGui import QColor, QDrag, QPainter, QPen, QPalette
from PySide6.QtWidgets import (QDialog, QFormLayout, QFrame, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QComboBox, QVBoxLayout, QTableWidget,
    QTableWidgetItem, QHeaderView, QMessageBox, QWidget, QPlainTextEdit)

MIME = 'application/x-sortware-dashboard-widget'
SOURCES = {
    'kunden': 'Kunden', 'artikel': 'Artikel', 'belege': 'Belege',
    'lieferanten': 'Lieferanten', 'personal': 'Personal',
}
KIND_NAMES = {'zahl': 'Kennzahl', 'tabelle': 'Tabelle', 'diagramm': 'Diagramm',
              'notiz': 'Text / Notiz', 'freie_tabelle': 'Freie Tabelle',
              'report': 'Vorgefertigter Report'}
# Persönliche sensible Felder nicht im Dashboard-Katalog anbieten.
PERSONAL_FIELDS = ('persnr', 'vorname', 'nachname', 'abteilung', 'position',
                   'aktiv', 'eintritt', 'arbeitszeitmodell', 'urlaubsanspruch')
DEFAULT_FIELDS = {
    'kunden': ['kundennr', 'name', 'ort'],
    'artikel': ['name', 'bestand', 'mindestbestand'],
    'belege': ['rechnungsnummer', 'datum', 'status', 'gesamtbetrag'],
    'lieferanten': ['name', 'ort'],
    'personal': ['persnr', 'vorname', 'nachname', 'abteilung'],
}


def source_rows(source, app=None):
    """Nur bekannte Storage-Funktionen, stets kopierte schreibgeschützte Daten."""
    from core import storage
    loaders = {
        'kunden': storage.load_kunden, 'artikel': storage.load_artikelstamm,
        'belege': lambda: list(getattr(app, 'belege_records', None)
                              or storage.load_belege()),
        'lieferanten': storage.load_lieferanten,
    }
    session = getattr(app, 'session', None)
    needed = {'personal': 'tab_personal', 'kunden': 'tab_kunden',
              'artikel': 'tab_artikel', 'belege': 'tab_uebersicht',
              'lieferanten': 'tab_warenwirtschaft'}
    if session is not None and hasattr(session, 'darf'):
        right = needed.get(source)
        if right and not session.darf(right):
            return []
    if source == 'personal':
        from core.payroll.daten import load_mitarbeiter
        rows = load_mitarbeiter()
        return [{k: r.get(k, '') for k in PERSONAL_FIELDS} for r in rows
                if isinstance(r, dict)]
    fn = loaders.get(source)
    if fn is None:
        return []
    rows = fn() or []
    return [dict(r) for r in rows if isinstance(r, dict)]


def fields_for(source, app=None):
    """Stammdatenfelder und im Datensatz vorhandene Eigenschaften anbieten."""
    defaults = DEFAULT_FIELDS.get(source, [])
    if source == 'personal':
        return list(PERSONAL_FIELDS)
    found = list(defaults)
    # Der Feldkatalog liefert auch Eigenschaften, zu denen es noch keinen
    # Datensatz gibt. Diese dürfen im Dashboard-Editor auswählbar sein.
    try:
        from core.stammdaten_feldkatalog import system_felder
        for field in system_felder(source):
            if field['key'] not in found:
                found.append(field['key'])
        from core.stammdaten_eigenschaften import laden
        for field in laden(source).get('felder', []):
            if field['key'] not in found:
                found.append(field['key'])
    except (ImportError, ValueError, KeyError, TypeError):
        pass
    try:
        for r in source_rows(source, app)[:50]:
            for key in r:
                if key not in found and not key.startswith('_') and key != 'formular_werte':
                    found.append(key)
            for key in (r.get('formular_werte') or {}):
                if key not in found:
                    found.append(key)
    except Exception:
        pass
    return found[:80]


def display_value(record, key):
    value = record.get(key)
    if value is None:
        value = (record.get('formular_werte') or {}).get(key, '')
    if isinstance(value, dict):
        return str(value.get('name') or value.get('wert') or '')
    if isinstance(value, list):
        return ', '.join(map(str, value[:5]))
    return str(value if value is not None else '')


def number(value):
    if isinstance(value, bool):
        return float(value)
    try:
        text = str(value).replace('€', '').replace(' ', '').strip()
        if ',' in text:
            text = text.replace('.', '').replace(',', '.')
        return float(text)
    except (TypeError, ValueError, OverflowError):
        return 0.0


def valid_widget(raw):
    """Persistierbare, begrenzte Konfiguration gegen fehlerhafte JSONs."""
    if not isinstance(raw, dict) or raw.get('kind') not in KIND_NAMES:
        return None
    source = raw.get('source', 'kunden')
    if source not in SOURCES:
        source = 'kunden'
    manual = raw['kind'] == 'freie_tabelle'
    allowed = fields_for(source) if source == 'personal' and not manual else None
    columns = raw.get('columns') or (['Spalte 1', 'Spalte 2', 'Spalte 3']
                                   if manual else DEFAULT_FIELDS[source])
    if not isinstance(columns, list):
        columns = DEFAULT_FIELDS[source]
    columns = [str(c)[:80] for c in columns[:8]
               if isinstance(c, str) and (allowed is None or c in allowed)]
    rows = raw.get('rows') if isinstance(raw.get('rows'), list) else []
    rows = [[str(value)[:500] for value in row[:8]]
            for row in rows[:100] if isinstance(row, list)]
    return {
        'id': str(raw.get('id') or 'widget_' + uuid4().hex)[:80],
        'kind': raw['kind'], 'title': str(raw.get('title') or KIND_NAMES[raw['kind']])[:80],
        'source': source, 'field': str(raw.get('field') or '')[:80],
        'columns': columns or (['Spalte 1'] if manual else DEFAULT_FIELDS[source]),
        'rows': rows,
        'aggregation': raw.get('aggregation') if raw.get('aggregation') in
                       ('anzahl', 'summe', 'mittel') else 'anzahl',
        'group': str(raw.get('group') or '')[:80],
        'note': str(raw.get('note') or '')[:3000],
        'span': 2 if raw.get('span') == 2 else 1,
        'report': str(raw.get('report') or '')[:60],
        'presentation': raw.get('presentation') if raw.get('presentation') in
                        ('zahl', 'tabelle', 'diagramm') else 'tabelle',
    }


class DragHandle(QLabel):
    """Drag-Hitbox nur im Bearbeitungsmodus sichtbar."""
    def __init__(self, owner, key):
        super().__init__('⠿  Ziehen', owner)
        self.owner = owner
        self.key = key
        self.setToolTip('Kachel auf eine andere Kachel ziehen, um sie zu verschieben')
        self.setStyleSheet('color: #a4cbb4; font-size: 11px; background: transparent;')
        self.setCursor(Qt.OpenHandCursor)
        self._press = None

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press = event.position().toPoint()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._press is None or not (event.buttons() & Qt.LeftButton):
            return super().mouseMoveEvent(event)
        if (event.position().toPoint() - self._press).manhattanLength() < 8:
            return
        self._press = None
        drag = QDrag(self)
        data = QMimeData()
        data.setData(MIME, self.key.encode('utf-8'))
        drag.setMimeData(data)
        drag.exec(Qt.MoveAction)

    def mouseReleaseEvent(self, event):
        self._press = None
        super().mouseReleaseEvent(event)


class BarChart(QWidget):
    """Leichtes Qt-Balkendiagramm; kein WebView, kein externer Renderer."""
    def __init__(self):
        super().__init__()
        self.values = []
        self.setMinimumHeight(130)

    def set_data(self, pairs):
        self.values = list(pairs)[:12]
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), self.palette().color(QPalette.ToolTipBase))
        if not self.values:
            p.setPen(QColor('#919191'))
            p.drawText(self.rect(), Qt.AlignCenter, 'Keine Daten vorhanden')
            return
        area = self.rect().adjusted(12, 10, -8, -27)
        maxval = max((abs(n) for _, n in self.values), default=1) or 1
        step = area.width() / max(1, len(self.values))
        for i, (label, val) in enumerate(self.values):
            x = area.x() + i * step
            bar_height = int(area.height() * max(0, val) / maxval)
            p.fillRect(QRectF(x + 4, area.bottom() - bar_height,
                              max(4, step - 9), bar_height), self.palette().color(QPalette.Link))
            p.setPen(QColor('#cacaca'))
            p.drawText(QRectF(x, area.bottom() + 4, step, 19),
                       Qt.AlignHCenter | Qt.AlignVCenter, str(label)[:10])
        p.end()


class UserWidget(QFrame):
    """Dynamisch konfigurierbare Kachel, Daten nur lesend."""
    def __init__(self, spec, app, on_edit, on_remove):
        super().__init__()
        self.spec = valid_widget(spec)
        self.app = app
        self.setObjectName('dashCustomWidget')
        self.setMinimumHeight(140)
        box = QVBoxLayout(self)
        box.setContentsMargins(12, 10, 12, 10)
        row = QHBoxLayout()
        self.heading = QLabel(self.spec['title'])
        self.heading.setStyleSheet('font-weight: 600; border: none;')
        row.addWidget(self.heading, 1)
        self.edit_button = QPushButton('⚙')
        self.edit_button.setFixedSize(25, 23)
        self.edit_button.setToolTip('Kachel konfigurieren')
        self.edit_button.clicked.connect(lambda: on_edit(self.spec['id']))
        row.addWidget(self.edit_button)
        self.remove_button = QPushButton('×')
        self.remove_button.setFixedSize(24, 23)
        self.remove_button.setToolTip('Kachel entfernen')
        self.remove_button.clicked.connect(lambda: on_remove(self.spec['id']))
        row.addWidget(self.remove_button)
        box.addLayout(row)
        self.content = QWidget()
        self.contents = QVBoxLayout(self.content)
        self.contents.setContentsMargins(0, 2, 0, 0)
        box.addWidget(self.content, 1)
        self.body = None
        self.set_editing(False)
        self.refresh()

    def set_editing(self, active):
        self.edit_button.setVisible(active)
        self.remove_button.setVisible(active)

    def refresh(self):
        while self.contents.count():
            entry = self.contents.takeAt(0)
            if entry.widget():
                entry.widget().deleteLater()
        spec = self.spec
        self.heading.setText(spec['title'])
        kind = spec['kind']
        if kind == 'report':
            self._render_report(spec)
            return
        if kind == 'notiz':
            label = QLabel(spec['note'] or 'Notiz im Bearbeitungsmodus ergänzen.')
            label.setWordWrap(True)
            label.setTextFormat(Qt.PlainText)
            label.setStyleSheet('color: #dddddd; border: none;')
            self.contents.addWidget(label)
            return
        if kind == 'freie_tabelle':
            data = []  # Nutzerdaten kommen ausschließlich aus dieser Kachel.
        else:
            try:
                data = source_rows(spec['source'], self.app)
            except Exception as exc:
                label = QLabel('Datenquelle nicht verfügbar: ' + str(exc)[:100])
                label.setWordWrap(True)
                self.contents.addWidget(label)
                return
        if kind == 'zahl':
            vals = [number(display_value(r, spec['field'])) for r in data]
            agg = spec['aggregation']
            value = (sum(vals) if agg == 'summe' else
                     sum(vals) / len(vals) if agg == 'mittel' and vals else
                     len(data))
            label = QLabel(f'{value:,.2f}' if agg != 'anzahl' else str(int(value)))
            label.setStyleSheet('font-size: 26px; color: #73c69b; border: none;')
            self.contents.addWidget(label)
        elif kind in ('tabelle', 'freie_tabelle'):
            cols = spec['columns'][:8]
            free = kind == 'freie_tabelle'
            table = QTableWidget(min(len(spec['rows']), 100) if free
                                 else min(len(data), 30), len(cols))
            table.setHorizontalHeaderLabels(cols)
            table.setEditTriggers(QTableWidget.NoEditTriggers)
            table.setSelectionBehavior(QTableWidget.SelectRows)
            table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
            table.horizontalHeader().setStretchLastSection(True)
            if free:
                for r, line in enumerate(spec['rows'][:100]):
                    for c in range(min(len(line), len(cols))):
                        table.setItem(r, c, QTableWidgetItem(line[c]))
            else:
                for r, record in enumerate(data[:30]):
                    for c, field in enumerate(cols):
                        table.setItem(r, c, QTableWidgetItem(display_value(record, field)))
            table.setMinimumHeight(165)
            self.contents.addWidget(table)
        elif kind == 'diagramm':
            field = spec['field']
            group = spec['group'] or field
            if group:
                counts = Counter(display_value(r, group) or 'Ohne Wert' for r in data)
                pairs = counts.most_common(10)
            else:
                pairs = [(str(i + 1), number(display_value(r, field)))
                         for i, r in enumerate(data[:10])]
            chart = BarChart()
            chart.set_data(pairs)
            self.contents.addWidget(chart)


    def _render_report(self, spec):
        from tabs.dashboard_reports import REPORTS, report_rows
        name = spec.get('report')
        if name not in REPORTS:
            self.contents.addWidget(QLabel('Bitte einen gültigen Report wählen.'))
            return
        source = REPORTS[name][2]
        session = getattr(self.app, 'session', None)
        needed = {'personal': 'tab_personal', 'kunden': 'tab_kunden',
                  'artikel': 'tab_artikel', 'belege': 'tab_uebersicht'}
        if session is not None and hasattr(session, 'darf') and not session.darf(needed[source]):
            self.contents.addWidget(QLabel('Keine Berechtigung für diesen Report.'))
            return
        try:
            columns, rows = report_rows(name, self.app)
        except Exception as exc:
            self.contents.addWidget(QLabel('Report nicht verfügbar: ' + str(exc)[:100]))
            return
        mode = spec.get('presentation', 'tabelle')
        if mode == 'zahl':
            # Einzelwerte direkt, sonst Summe der numerischen Werte.
            value = sum(number(r[-1]) for r in rows if r)
            label = QLabel(f'{value:,.2f}' if columns and '€' in columns[-1] else f'{int(value):,}')
            label.setStyleSheet('font-size: 26px; color: #73c69b; border: none;')
            self.contents.addWidget(label)
        elif mode == 'diagramm':
            chart = BarChart()
            chart.set_data([(str(r[0]), number(r[-1])) for r in rows if r][:12])
            self.contents.addWidget(chart)
        else:
            table = QTableWidget(min(30, len(rows)), len(columns))
            table.setHorizontalHeaderLabels(columns)
            table.setEditTriggers(QTableWidget.NoEditTriggers)
            table.setSelectionBehavior(QTableWidget.SelectRows)
            table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
            table.horizontalHeader().setStretchLastSection(True)
            for ri, record in enumerate(rows[:30]):
                for ci, value in enumerate(record):
                    table.setItem(ri, ci, QTableWidgetItem(str(value)))
            table.setMinimumHeight(165)
            self.contents.addWidget(table)


class WidgetEditor(QDialog):
    """Eigene Kachel: Quelle, Eigenschaften und Darstellung auswählen."""
    def __init__(self, parent, app, spec=None):
        super().__init__(parent)
        self.app = app
        self.original = dict(spec or {})
        self.ergebnis = None
        self.setWindowTitle('Dashboard-Kachel konfigurieren')
        self.resize(540, 490)
        v = QVBoxLayout(self)
        form = QFormLayout()
        self.title_edit = QLineEdit(self.original.get('title', 'Neue Kachel'))
        form.addRow('Titel:', self.title_edit)
        self.kind = QComboBox()
        for key, name in KIND_NAMES.items():
            self.kind.addItem(name, key)
        self.kind.setCurrentIndex(max(0, self.kind.findData(self.original.get('kind', 'zahl'))))
        form.addRow('Typ:', self.kind)
        self.source = QComboBox()
        for key, name in SOURCES.items():
            self.source.addItem(name, key)
        self.source.setCurrentIndex(max(0, self.source.findData(self.original.get('source', 'kunden'))))
        form.addRow('Systembereich:', self.source)
        from tabs.dashboard_reports import REPORTS
        self.report = QComboBox()
        for key, (name, category, _src, _default) in REPORTS.items():
            self.report.addItem(f'{category} · {name}', key)
        self.report.setCurrentIndex(max(0, self.report.findData(self.original.get('report'))))
        form.addRow('Report:', self.report)
        self.presentation = QComboBox()
        for key, name in [('zahl', 'Kennzahl'), ('tabelle', 'Tabelle'),
                          ('diagramm', 'Diagramm')]:
            self.presentation.addItem(name, key)
        self.presentation.setCurrentIndex(max(0, self.presentation.findData(
            self.original.get('presentation', 'tabelle'))))
        form.addRow('Darstellung:', self.presentation)
        self.field = QComboBox()
        form.addRow('Wert / Eigenschaft:', self.field)
        self.group = QComboBox()
        form.addRow('Gruppieren nach:', self.group)
        self.cols = QLineEdit(', '.join(self.original.get('columns') or []))
        self.cols.setToolTip('Kommagetrennte Feldschlüssel aus dem gewählten Bereich')
        form.addRow('Tabellenspalten:', self.cols)
        self.free_rows = QPlainTextEdit()
        self.free_rows.setMinimumHeight(80)
        self.free_rows.setMaximumHeight(130)
        self.free_rows.setPlaceholderText('Eine Tabellenzeile pro Zeile, Werte mit | trennen.\n'
                                          'Beispiel: Kundenbesuch | Morgen | offen')
        self.free_rows.setPlainText('\n'.join(' | '.join(map(str, line))
                                            for line in self.original.get('rows', [])
                                            if isinstance(line, list)))
        form.addRow('Freie Tabellenzeilen:', self.free_rows)
        self.free_rows_label = form.labelForField(self.free_rows)
        self.aggr = QComboBox()
        for k, name in [('anzahl','Anzahl'),('summe','Summe'),('mittel','Mittelwert')]:
            self.aggr.addItem(name, k)
        self.aggr.setCurrentIndex(max(0, self.aggr.findData(self.original.get('aggregation', 'anzahl'))))
        form.addRow('Kennzahl:', self.aggr)
        self.span = QComboBox()
        self.span.addItem('Halbe Breite', 1)
        self.span.addItem('Volle Breite', 2)
        self.span.setCurrentIndex(1 if self.original.get('span') == 2 else 0)
        form.addRow('Breite:', self.span)
        self.note = QLineEdit(self.original.get('note', ''))
        self.note.setMaxLength(3000)
        form.addRow('Notiz:', self.note)
        v.addLayout(form)
        self._previous_source = self.source.currentData()
        self.source.currentIndexChanged.connect(self._refresh_fields)
        self.kind.currentIndexChanged.connect(self._toggle)
        self._refresh_fields()
        self._toggle()
        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton('Abbrechen')
        cancel.clicked.connect(self.reject)
        save = QPushButton('Übernehmen')
        save.clicked.connect(self._save)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        v.addLayout(buttons)

    def _refresh_fields(self):
        source = self.source.currentData()
        changed = source != self._previous_source
        self._previous_source = source
        fields = fields_for(source, self.app)
        for combo, key in [(self.field, 'field'), (self.group, 'group')]:
            previous = combo.currentData() or self.original.get(key, '')
            combo.clear()
            combo.addItem('—', '')
            for field in fields:
                combo.addItem(field.replace('_', ' ').title(), field)
            idx = combo.findData(previous)
            combo.setCurrentIndex(max(0, idx))
        if changed or not self.cols.text().strip():
            self.cols.setText(', '.join(DEFAULT_FIELDS[source]))

    def _toggle(self):
        kind = self.kind.currentData()
        self.source.setEnabled(kind not in ('notiz', 'report'))
        self.report.setEnabled(kind == 'report')
        self.presentation.setEnabled(kind == 'report')
        self.field.setEnabled(kind in ('zahl', 'diagramm'))
        self.group.setEnabled(kind == 'diagramm')
        self.cols.setEnabled(kind in ('tabelle', 'freie_tabelle'))
        self.free_rows.setVisible(kind == 'freie_tabelle')
        if self.free_rows_label is not None:
            self.free_rows_label.setVisible(kind == 'freie_tabelle')
        self.aggr.setEnabled(kind == 'zahl')
        self.note.setEnabled(kind == 'notiz')

    def _save(self):
        source = self.source.currentData()
        cols = [x.strip() for x in self.cols.text().split(',') if x.strip()]
        allowed = set(fields_for(source, self.app))
        kind = self.kind.currentData()
        if kind == 'tabelle' and (not cols or any(c not in allowed for c in cols)):
            QMessageBox.warning(self, 'Kachel', 'Bitte gültige Spalten aus dem Systembereich wählen.\n'
                                'Mögliche Felder: ' + ', '.join(sorted(allowed)[:25]))
            return
        if kind == 'freie_tabelle' and not cols:
            QMessageBox.warning(self, 'Kachel', 'Bitte mindestens eine Spalte angeben.')
            return
        rows = []
        if kind == 'freie_tabelle':
            for line in self.free_rows.toPlainText().splitlines()[:100]:
                if line.strip():
                    rows.append([part.strip() for part in next(csv.reader(
                        [line], delimiter='|'))[:len(cols)]])
        spec = dict(self.original)
        spec.update({'id': spec.get('id') or 'widget_' + uuid4().hex,
                     'kind': self.kind.currentData(),
                     'report': self.report.currentData(),
                     'presentation': self.presentation.currentData(),
                     'title': self.title_edit.text().strip() or KIND_NAMES[self.kind.currentData()],
                     'source': source, 'field': self.field.currentData() or '',
                     'group': self.group.currentData() or '', 'columns': cols or DEFAULT_FIELDS[source],
                     'aggregation': self.aggr.currentData(),
                     'span': self.span.currentData(), 'note': self.note.text(),
                     'rows': rows})
        self.ergebnis = valid_widget(spec)
        self.accept()
