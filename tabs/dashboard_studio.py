"""Eigenständiges Dashboard-Studio mit Vorschaukatalog und Kopfzeilen-Editor.

Keine neue Datenbankstruktur: persönliche Einstellungen landen im bereits
bestehenden benutzer_widgets-Layout des jeweiligen Dashboards.
"""
from PySide6.QtCore import Qt, Signal, QSize
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QWidget,
    QLabel, QListWidget, QListWidgetItem, QPushButton, QLineEdit, QTabWidget,
    QFrame, QMessageBox, QSplitter, QDialogButtonBox)

from tabs.dashboard_widgets import KIND_NAMES, WidgetEditor, UserWidget, valid_widget
from tabs.dashboard_reports import REPORTS

TEMPLATES = [
    ('Kennzahl · Anzahl Kunden', {'kind': 'zahl', 'source': 'kunden',
                                 'title': 'Kunden gesamt', 'aggregation': 'anzahl'}),
    ('Kennzahl · Artikelbestand', {'kind': 'zahl', 'source': 'artikel',
                                   'title': 'Artikelbestand', 'field': 'bestand',
                                   'aggregation': 'summe'}),
    ('Tabelle · Letzte Belege', {'kind': 'tabelle', 'source': 'belege',
                                  'title': 'Belegübersicht', 'span': 2}),
    ('Tabelle · Kunden', {'kind': 'tabelle', 'source': 'kunden',
                            'title': 'Kundenübersicht', 'span': 2}),
    ('Diagramm · Artikel nach Bestand', {'kind': 'diagramm', 'source': 'artikel',
                                          'title': 'Artikelverteilung',
                                          'group': 'name', 'span': 2}),
    ('Freie Tabelle · Aufgaben', {'kind': 'freie_tabelle', 'source': 'kunden',
                                    'title': 'Aufgaben und Termine', 'span': 2,
                                    'columns': ['Aufgabe', 'Verantwortlich', 'Status']}),
    ('Notiz · Meine Notizen', {'kind': 'notiz', 'source': 'kunden',
                                'title': 'Meine Notizen', 'span': 1}),
]

HEADER_NAMES = {
    'gruss': 'Begrüßung und Datum', 'umsatz': 'Kennzahl: Umsatz heute',
    'offen': 'Kennzahl: Offene Forderungen', 'ueberfaellig': 'Kennzahl: Überfällig',
    'zu_bezahlen': 'Kennzahl: Zu bezahlen (Kreditoren)', 'kosten': 'Kennzahl: Reisekosten', 'kasse': 'Kennzahl: Kassenstand',
    'rechnung': 'Aktion: Neue Rechnung', 'kunde': 'Aktion: Neuer Kunde',
    'kasse_button': 'Aktion: Zur Kasse',
}


from ui.literal_tabs import LiteralTabWidget as QTabWidget


class LayoutCanvas(QListWidget):
    """Card-sized drop targets; model order is the persisted dashboard order."""
    orderChanged = Signal()

    def __init__(self):
        super().__init__()
        self.setViewMode(QListWidget.IconMode)
        self.setResizeMode(QListWidget.Adjust)
        self.setMovement(QListWidget.Snap)
        self.setWrapping(True)
        self.setWordWrap(True)
        self.setSpacing(8)
        self.setGridSize(QSize(210, 152))
        self.setIconSize(QSize(190, 96))
        self.setDragDropMode(QListWidget.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setStyleSheet('QListWidget{background:#202020;border:1px solid #454545;color:#d4d4d4;}'
                           'QListWidget::item{background:#2b2b2b;border:1px solid #454545;'
                           'border-radius:7px;padding:6px;}QListWidget::item:selected{'
                           'background:#304038;border-color:#6fbf92;}')

    def move_tile(self, source, target):
        if source == target:
            return
        source_item = next((self.item(i) for i in range(self.count())
                            if self.item(i).data(Qt.UserRole) == source), None)
        target_item = next((self.item(i) for i in range(self.count())
                            if self.item(i).data(Qt.UserRole) == target), None)
        if source_item is None or target_item is None:
            return
        item = self.takeItem(self.row(source_item))
        self.insertItem(self.row(target_item), item)
        self.setCurrentItem(item)
        self.orderChanged.emit()

    def dropEvent(self, event):
        source, target = self.currentItem(), self.itemAt(event.position().toPoint())
        if source is not None and target is not None:
            self.move_tile(source.data(Qt.UserRole), target.data(Qt.UserRole))
            event.acceptProposedAction()
            return
        event.ignore()


class DashboardStudioDialog(QDialog):
    """Nichtmodales Arbeitsfenster; Dashboard bleibt dahinter bedienbar."""
    def __init__(self, dashboard, app):
        super().__init__(dashboard)
        self.dashboard = dashboard
        self.app = app
        self._preview = None
        self._header_pending_labels = {}
        self.setWindowTitle('Dashboard-Studio · Widget-Katalog & Reports')
        self.setWindowFlag(Qt.Window, True)
        self.resize(1020, 680)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 12)
        outer.setSpacing(12)
        intro = QLabel('Dashboard gestalten')
        intro.setStyleSheet('font-size: 20px; font-weight: 600;')
        outer.addWidget(intro)
        tip = QLabel('Kacheln und Reports hinzufügen, eigene Widgets verwalten und den Kopfbereich anpassen. '
                     'Im Dashboard können Kacheln währenddessen am Griff verschoben werden.')
        tip.setWordWrap(True)
        tip.setStyleSheet('color: #b9b9b9;')
        outer.addWidget(tip)
        self.pages = QTabWidget()
        outer.addWidget(self.pages, 1)
        self._catalog_page()
        self._widgets_page()
        self._header_page()
        self._settings_page()
        self.pages.setCurrentIndex(self.layout_page_index)
        bottom = QHBoxLayout()
        bottom.addStretch()
        done = QPushButton('Fertig')
        done.clicked.connect(self.accept)
        bottom.addWidget(done)
        outer.addLayout(bottom)

    def _catalog_page(self):
        page = QWidget()
        lay = QHBoxLayout(page)
        splitter = QSplitter(Qt.Horizontal)
        left = QWidget()
        left_lay = QVBoxLayout(left)
        search = QLineEdit()
        search.setPlaceholderText('Widgets und Reports suchen …')
        self.catalog = QListWidget()
        self.catalog.setAlternatingRowColors(True)
        self.catalog.setMinimumWidth(290)
        for name, template in TEMPLATES:
            item = QListWidgetItem(name)
            item.setData(Qt.UserRole, template)
            self.catalog.addItem(item)
        for key, (name, category, source, view) in REPORTS.items():
            item = QListWidgetItem(f'Report · {category} · {name}')
            item.setData(Qt.UserRole, {'kind': 'report', 'report': key, 'source': source,
                                       'title': name, 'presentation': view, 'span': 2})
            self.catalog.addItem(item)
        search.textChanged.connect(self._filter_catalog)
        self.catalog.currentItemChanged.connect(lambda _a, _b: self._show_preview())
        self.catalog.itemDoubleClicked.connect(lambda _item: self._add_selected())
        left_lay.addWidget(search)
        left_lay.addWidget(self.catalog, 1)
        splitter.addWidget(left)
        self.preview_host = QWidget()
        self.preview_lay = QVBoxLayout(self.preview_host)
        self.preview_title = QLabel('Vorschau und Vorschläge')
        self.preview_title.setStyleSheet('font-size: 16px; font-weight: 600;')
        self.preview_lay.addWidget(self.preview_title)
        self.preview_description = QLabel('Wähle links eine Vorlage.')
        self.preview_description.setWordWrap(True)
        self.preview_lay.addWidget(self.preview_description)
        self.preview_content = QVBoxLayout()
        self.preview_lay.addLayout(self.preview_content, 1)
        add = QPushButton('+ Ausgewähltes Widget hinzufügen …')
        add.clicked.connect(self._add_selected)
        self.preview_lay.addWidget(add)
        splitter.addWidget(self.preview_host)
        splitter.setStretchFactor(1, 1)
        lay.addWidget(splitter)
        self.pages.addTab(page, 'Katalog & Reports')
        if self.catalog.count():
            self.catalog.setCurrentRow(0)

    def _filter_catalog(self, text):
        needle = text.strip().casefold()
        for index in range(self.catalog.count()):
            item = self.catalog.item(index)
            item.setHidden(needle not in item.text().casefold())

    def _show_preview(self):
        current = self.catalog.currentItem()
        if not current:
            return
        config = valid_widget(current.data(Qt.UserRole))
        if config is None:
            return
        self.preview_title.setText(current.text())
        self.preview_description.setText(
            'Vorschau mit deinen Systemdaten (nur lesend). Die Darstellung kann '
            'vor dem Einfügen angepasst werden. Empfohlen: Berichte für '
            'Auswertungen, Tabellen für Listen und Kennzahlen für Schnellübersichten.')
        if self._preview is not None:
            self.preview_lay.removeWidget(self._preview)
            self._preview.deleteLater()
        self._preview = UserWidget(config, self.app, lambda _: None, lambda _: None)
        self._preview.setMinimumHeight(230)
        self.preview_content.addWidget(self._preview)

    def _add_selected(self):
        current = self.catalog.currentItem()
        if current is None:
            return
        if len(self.dashboard._widget_specs) >= 40:
            QMessageBox.information(self, 'Dashboard', 'Maximal 40 eigene Widgets je Dashboard.')
            return
        template = dict(current.data(Qt.UserRole))
        editor = WidgetEditor(self, self.app, template)
        if editor.exec() != QDialog.Accepted or not editor.ergebnis:
            return
        # Neu angelegten Widgets eindeutig neue IDs zuweisen.
        spec = editor.ergebnis
        from uuid import uuid4
        spec['id'] = 'widget_' + uuid4().hex
        self.dashboard._widget_specs.append(spec)
        self.dashboard._widget_order.append(spec['id'])
        self.dashboard._create_custom(spec)
        self.dashboard._arrange_grid()
        self.dashboard._save_widgets()
        self.dashboard._custom_widgets[spec['id']].show()
        self._reload_widgets()

    def _widgets_page(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        instruction = QLabel('Kacheln per Drag-and-drop sortieren. '
                             'Die Änderungen werden nach dem Verschieben gespeichert.')
        instruction.setWordWrap(True)
        lay.addWidget(instruction)
        self.widgets_list = LayoutCanvas()
        self.widgets_list.orderChanged.connect(self._save_order)
        lay.addWidget(self.widgets_list, 1)
        row = QHBoxLayout()
        edit = QPushButton('Konfigurieren …')
        edit.setToolTip('Ausgewählte Kachel konfigurieren')
        edit.clicked.connect(self._edit_selected)
        remove = QPushButton('Entfernen')
        remove.setToolTip('Ausgewählte eigene Kachel entfernen')
        remove.clicked.connect(self._remove_selected)
        row.addWidget(edit)
        row.addWidget(remove)
        for span in (1, 2, 3):
            button = QPushButton(f'{span} Spalte' + ('n' if span > 1 else ''))
            button.setProperty('class', 'secondary')
            button.clicked.connect(lambda _=False, width=span: self._set_span(width))
            row.addWidget(button)
        row.addStretch()
        lay.addLayout(row)
        self.layout_page_index = self.pages.addTab(page, 'Anordnen · Drag & Drop')
        self._reload_widgets()

    def _reload_widgets(self):
        from core.dashboards import KACHEL_KATALOG
        names = dict(KACHEL_KATALOG)
        widget_names = {x['id']: x['title'] for x in self.dashboard._widget_specs}
        self.widgets_list.blockSignals(True)
        self.widgets_list.clear()
        for key in getattr(self.dashboard, '_widget_order', []):
            if key in names or key in widget_names:
                item = QListWidgetItem(widget_names.get(key, names.get(key, key)))
                item.setData(Qt.UserRole, key)
                frame = self.dashboard._custom_widgets.get(key) or self.dashboard._builtin_grid.get(key)
                if frame is not None:
                    image = frame.grab().scaled(190, 96, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    item.setIcon(QIcon(image))
                item.setSizeHint(QSize(202, 144))
                item.setToolTip('Auf eine andere Kachel ziehen; Breite unten einstellen.')
                self.widgets_list.addItem(item)
        self.widgets_list.blockSignals(False)

    def _set_span(self, span):
        key = self._selected_key()
        if key is not None:
            self.dashboard._grid_widths[key] = span
            self.dashboard._arrange_grid()
            self.dashboard._save_widgets()

    def _save_order(self):
        if not self.widgets_list.count():
            return
        keys = [self.widgets_list.item(i).data(Qt.UserRole)
                for i in range(self.widgets_list.count())]
        if set(keys) == set(self.dashboard._widget_order):
            self.dashboard._widget_order = keys
            self.dashboard._arrange_grid()
            self.dashboard._save_widgets()

    def _selected_key(self):
        item = self.widgets_list.currentItem()
        return item.data(Qt.UserRole) if item else None

    def _edit_selected(self):
        key = self._selected_key()
        if key in self.dashboard._custom_widgets:
            self.dashboard._widget_edit(key)
            self._reload_widgets()
        elif key:
            QMessageBox.information(self, 'Dashboard',
                'Die vorhandene System-Kachel ist fest integriert. '
                'Du kannst sie per Dashboard-Freigabe ausblenden oder '
                'eine eigene Variante aus dem Katalog hinzufügen.')

    def _remove_selected(self):
        key = self._selected_key()
        if key in self.dashboard._custom_widgets:
            self.dashboard._widget_remove(key)
            self._reload_widgets()

    def _header_page(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        explain = QLabel('Oberer Dashboard-Bereich: Begrüßung, alle fünf Kennzahlen und '
                         'alle drei Schnellaktionen. Haken steuern die Sichtbarkeit; '
                         'per Ziehen bestimmst du die Reihenfolge innerhalb der Kennzahlen bzw. Buttons.')
        explain.setWordWrap(True)
        lay.addWidget(explain)
        self.header_list = QListWidget()
        self.header_list.setDragDropMode(QListWidget.InternalMove)
        self.header_list.setDefaultDropAction(Qt.MoveAction)
        self.header_list.currentItemChanged.connect(self._selected_header)
        lay.addWidget(self.header_list, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel('Beschriftung / Begrüßung:'))
        self.header_label = QLineEdit()
        self.header_label.setPlaceholderText('Bei Begrüßung: {name} und {datum} möglich')
        row.addWidget(self.header_label, 1)
        lay.addLayout(row)
        save = QPushButton('Kopfbereich übernehmen')
        save.clicked.connect(self._save_header)
        lay.addWidget(save)
        self.pages.addTab(page, 'Kopfbereich')
        self._reload_header()

    def _reload_header(self):
        state = self.dashboard._valid_header_state(self.dashboard._header_state)
        self._header_pending_labels = dict(state['labels'])
        self.header_list.clear()
        for key in state['order']:
            item = QListWidgetItem(HEADER_NAMES[key])
            item.setData(Qt.UserRole, key)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsDragEnabled)
            item.setCheckState(Qt.Unchecked if key in state['hidden'] else Qt.Checked)
            self.header_list.addItem(item)
        if self.header_list.count():
            self.header_list.setCurrentRow(0)

    def _selected_header(self, current, previous):
        if previous is not None:
            self._header_pending_labels[previous.data(Qt.UserRole)] = \
                self.header_label.text().strip()[:80]
        if not current:
            return
        key = current.data(Qt.UserRole)
        self.header_label.setText(self._header_pending_labels.get(key, ''))
        self.header_label.setPlaceholderText('Bei Begrüßung: {name}, {datum}' if key == 'gruss'
            else self.dashboard._header_default_labels.get(key, ''))

    def _save_header(self):
        current = self.header_list.currentItem()
        state = dict(self.dashboard._header_state)
        labels = dict(self._header_pending_labels)
        if current:
            labels[current.data(Qt.UserRole)] = self.header_label.text().strip()[:80]
        order = [self.header_list.item(i).data(Qt.UserRole)
                 for i in range(self.header_list.count())]
        hidden = [self.header_list.item(i).data(Qt.UserRole)
                  for i in range(self.header_list.count())
                  if self.header_list.item(i).checkState() != Qt.Checked]
        state.update({'order': order, 'hidden': hidden, 'labels': labels})
        self.dashboard.update_header(state)
        QMessageBox.information(self, 'Dashboard', 'Kopfbereich gespeichert.')

    def _settings_page(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.addWidget(QLabel('Dashboards erstellen, umbenennen und an andere Nutzer freigeben.'))
        manage = QPushButton('Dashboard-Name, Freigaben und System-Kacheln …')
        manage.clicked.connect(lambda: self.dashboard._dash_editor(
            self.dashboard._aktuelles_dash()))
        lay.addWidget(manage)
        lay.addStretch(1)
        self.pages.addTab(page, 'Freigaben')
