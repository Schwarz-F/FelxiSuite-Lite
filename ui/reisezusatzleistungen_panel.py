"""Repeatable, user-defined additional travel services in the document editor.

The editable ``leistung1.*`` definitions are cloned for each new service.
Custom field rules, order and type selections are inherited unchanged.
"""
from copy import deepcopy
import json
import re

from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
                               QStackedWidget, QComboBox, QPushButton, QMessageBox)
from core.reisezusatzleistungen import leistungs_ids, LEISTUNG_KEY


class ReisezusatzleistungenPanel(QWidget):
    def __init__(self, editor, definitions, values, parent=None):
        super().__init__(parent)
        self.editor = editor
        self.definitions = deepcopy(definitions)
        self.ids = []
        self._next_ident = 1
        self.pages = {}
        self._loading = True
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        self.previous = QPushButton('‹')
        self.next = QPushButton('›')
        self.combo = QComboBox()
        self.combo.setMinimumWidth(190)
        self.add = QPushButton('+ Zusatzleistung')
        self.add.setToolTip('Flug, Mietwagen, Aktivität, Transfer oder eigene Leistung hinzufügen')
        self.remove = QPushButton('−')
        self.remove.setToolTip('Aktuelle Zusatzleistung entfernen')
        for widget in (self.previous, self.combo, self.next, self.add, self.remove):
            bar.addWidget(widget)
        bar.setStretch(1, 1)
        layout.addLayout(bar)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack)
        self.combo.currentIndexChanged.connect(self.stack.setCurrentIndex)
        self.previous.clicked.connect(lambda: self.cycle(-1))
        self.next.clicked.connect(lambda: self.cycle(1))
        self.add.clicked.connect(lambda: self.add_option())
        self.remove.clicked.connect(self.remove_option)
        for ident in leistungs_ids(values, include_empty=True):
            self.add_option(ident, notify=False)
        self._loading = False
        self.combo.setCurrentIndex(0 if self.ids else -1)
        self._refresh_buttons()

    def _refresh_buttons(self):
        enabled = bool(self.ids)
        for widget in (self.remove, self.previous, self.next, self.combo):
            widget.setEnabled(enabled)

    def cycle(self, direction):
        if self.ids:
            self.combo.setCurrentIndex((self.combo.currentIndex() + direction) % len(self.ids))

    def add_option(self, ident=None, notify=True):
        ident = ident or self._next_ident
        if ident in self.ids:
            return ident
        self._next_ident = max(self._next_ident, ident + 1)
        page = QWidget()
        form = QFormLayout(page)
        form.setVerticalSpacing(9)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        exact = [f for f in self.definitions if f['key'].startswith(f'leistung{ident}.')]
        base = [f for f in self.definitions if f['key'].startswith('leistung1.')]
        template = deepcopy(exact or base)
        for field in template:
            original = field['key']
            prefix = original.split('.')[0] + '.'
            def change(key):
                return (f'leistung{ident}.' + key[len(prefix):]
                        if isinstance(key, str) and key.startswith(prefix) else key)
            if isinstance(field.get('sichtbar_wenn'), dict):
                field['sichtbar_wenn']['feld'] = change(field['sichtbar_wenn'].get('feld', ''))
            if field.get('typ') == 'Summe':
                field['optionen'] = ','.join(change(key.strip()) for key in field.get('optionen', '').split(','))
            for prop in ('zuordnungen', 'formular_zuordnungen'):
                if isinstance(field.get(prop), dict):
                    field[prop] = {k: change(v) for k, v in field[prop].items()}
            field['key'] = re.sub(r'^leistung[0-9]+\.', f'leistung{ident}.', original)
            if field['key'].endswith('.anbieter'):
                from ui.reise_anbieter_feld import anbieter_feld
                widget = anbieter_feld(self.editor, field)
            else:
                widget = self.editor._formular_feld_widget(field)
            if field['key'].endswith('.art') and isinstance(widget, QComboBox):
                # Preserve user-defined category names even when the configured
                # category options are later changed in the document type editor.
                widget.setEditable(not getattr(self.editor,"_is_server_travel",False))
                widget.currentTextChanged.connect(self.refresh_titles)
            elif field['key'].endswith('.titel'):
                signal = getattr(widget, 'textChanged', None) or getattr(widget, 'changed', None)
                if signal is not None:
                    signal.connect(self.refresh_titles)
            self.editor._formular_widgets[field['key']] = widget
            self.editor._formular_felder.append(field)
            form.addRow(field['label'] + (' *' if field.get('pflicht') else '') + ':', widget)
            if field.get('sichtbar_wenn'):
                self.editor._bedingte_form_rows[field['key']] = (form, widget)
        self.ids.append(ident)
        self.pages[ident] = page
        self.stack.addWidget(page)
        self.combo.addItem(f'Leistung {len(self.ids)}', ident)
        self.combo.setCurrentIndex(len(self.ids) - 1)
        self._refresh_buttons()
        self._anbieterliste_aktualisieren(ident)
        if notify and not self._loading:
            self.editor._formular_geaendert()
        return ident

    def _anbieterliste_aktualisieren(self, ident):
        from ui.reise_anbieter_feld import anbieter_aktualisieren
        feld = self.editor._formular_widgets.get(f'leistung{ident}.anbieter')
        anbieter_aktualisieren(self.editor, feld, self.editor._zielwert(f'leistung{ident}.art'))

    def refresh_titles(self, *_):
        for pos, ident in enumerate(self.ids):
            self._anbieterliste_aktualisieren(ident)
            typ = self.editor._zielwert(f'leistung{ident}.art').strip()
            title = self.editor._zielwert(f'leistung{ident}.titel').strip()
            summary = ' · '.join(x for x in (typ, title) if x)
            self.combo.setItemText(pos, f'Leistung {pos + 1}' + (' · ' + summary[:70] if summary else ''))

    def remove_option(self):
        if not self.ids:
            return
        pos = self.combo.currentIndex()
        if pos < 0:
            return
        ident = self.ids[pos]
        answer = QMessageBox.question(
            self, 'Zusatzleistung entfernen', 'Diese Zusatzleistung mit allen Eingaben entfernen?',
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        prefix = f'leistung{ident}.'
        page = self.pages.pop(ident)
        for key in list(self.editor._formular_widgets):
            if key.startswith(prefix):
                del self.editor._formular_widgets[key]
                self.editor._bedingte_form_rows.pop(key, None)
        self.editor._formular_felder[:] = [f for f in self.editor._formular_felder
                                           if not f['key'].startswith(prefix)]
        self.ids.pop(pos)
        self.stack.removeWidget(page)
        self.combo.removeItem(pos)
        page.deleteLater()
        self.refresh_titles()
        self._refresh_buttons()
        self.editor._formular_geaendert()

    def state(self):
        return json.dumps(self.ids)
