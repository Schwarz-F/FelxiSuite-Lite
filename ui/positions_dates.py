"""Shared period dates for compact and expanded document position tables."""
from datetime import datetime
from PySide6.QtCore import QDate, Qt, QSignalBlocker, QObject, QEvent, QTimer
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QDateEdit, QStyledItemDelegate, QTableWidgetItem, QHeaderView, QAbstractItemView, QLineEdit
from core.positionen_bearbeitung import ist_textposition
from PySide6.QtCore import QSettings


def parse(value):
    for fmt in ('%d.%m.%Y', '%Y-%m-%d'):
        try: return datetime.strptime(str(value), fmt).date()
        except ValueError: pass
    return None


def service_fields(host):
    while host is not None:
        fields = getattr(host, 'rechnungsangaben', None)
        if fields is not None:
            return fields
        host = host.parentWidget()
    return None


def period(host):
    fields = service_fields(host)
    if fields is None or fields.modus.currentData() != 'zeitraum':
        return None
    return tuple(parse(fields.felder[k].text()) for k in ('leistungszeitraum_von','leistungszeitraum_bis'))


def valid(bounds, value):
    d = parse(value)
    return bool(bounds and all(bounds) and d and bounds[0] <= d <= bounds[1])


def existing(host):
    while host is not None:
        if getattr(host, 'rec', None): return True
        host = host.parentWidget()
    return False


def default_date(host):
    bounds = period(host)
    return bounds[0].strftime('%d.%m.%Y') if bounds and bounds[0] else ''


def fitted_widths(total, weights, minimums):
    """Distribute the available viewport exactly, retaining relative preferences."""
    if not weights: return []
    total = max(sum(minimums), total)
    extra = total - sum(minimums)
    shares = [max(1, w-m) for w,m in zip(weights, minimums)]
    result = [m + extra*w//sum(shares) for m,w in zip(minimums, shares)]
    result[-1] += total - sum(result)
    return result


class _ColumnFit(QObject):
    def __init__(self, table, base):
        super().__init__(table)
        self.table, self.base = table, base
        self.busy = False
        self.prefs = QSettings('FelxiSuite','Positionen')
        defaults = [155,110,55,85,65,90] if base == 6 else [155,105,110,55,85,65,90]
        self.weights = {i: int(self.prefs.value(f'fit/{base}/{i}', w)) for i,w in enumerate(defaults)}
        self.weights[base] = int(self.prefs.value(f'fit/{base}/{base}',100))
        self.weights[base+1] = int(self.prefs.value(f'fit/{base}/{base+1}',104))
        table.viewport().installEventFilter(self)
        table.horizontalHeader().sectionResized.connect(self.changed)
        table.horizontalHeader().geometriesChanged.connect(self.schedule)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.fit)
        self.schedule()

    def schedule(self):
        if not self.busy and hasattr(self, 'timer'): self.timer.start(0)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Resize, QEvent.Show): self.schedule()
        return False

    def changed(self, i, old, new):
        if self.busy or self.table.isColumnHidden(i) or new <= 0: return
        self.weights[i] = new
        self.prefs.setValue(f'fit/{self.base}/{i}', new)
        self.schedule()

    def fit(self):
        table = self.table
        if not table.isVisible() or table.viewport().width() < 20: return
        cols = [i for i in range(table.columnCount()) if not table.isColumnHidden(i)]
        if not cols: return
        fm = table.fontMetrics()
        mins = []
        for i in cols:
            label = table.horizontalHeaderItem(i)
            text = label.text() if label else ''
            if i == self.base+1:
                mins.append(fm.horizontalAdvance("10 % (4,40 EUR)")+12)
            elif i == self.base:
                mins.append(fm.horizontalAdvance('25.03.2027') + 32)
            else:
                mins.append(max(32, fm.horizontalAdvance(text) + 12))
        viewport_breite = table.viewport().width()
        table.setHorizontalScrollBarPolicy(
            Qt.ScrollBarAsNeeded if sum(mins) > viewport_breite else Qt.ScrollBarAlwaysOff
        )
        widths = fitted_widths(viewport_breite, [self.weights.get(i,80) for i in cols], mins)
        self.busy = True
        try:
            for i,w in zip(cols,widths): table.setColumnWidth(i,w)
        finally: self.busy = False


def configure_table(table, base):
    if getattr(table, '_date_layout_ready', False): return
    table._date_layout_ready = True
    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.Interactive)
    header.setStretchLastSection(False)
    header.setMinimumSectionSize(1)
    table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    table._column_fit = _ColumnFit(table, base)
    # Der Editor ist ein separates Kind-Widget ueber der Tabellenzelle.
    # Unter Glas darf seine Flaeche nicht durchsichtig sein, sonst bleibt
    # der Originalwert des Delegates unter dem Editiertext sichtbar.
    table._positions_delegate = PositionDelegate(table)
    table.setItemDelegate(table._positions_delegate)
    table.verticalHeader().setDefaultSectionSize(36)
    table.setStyleSheet(table.styleSheet() + ' QTableWidget QLineEdit, QTableWidget QDateEdit { margin:0; padding:0 3px; min-height:0; border-radius:4px; }')


def _opaque_editor(editor, option, selector):
    """Theme-Farbton deckend zeichnen; der Tabellenhintergrund bleibt Glas."""
    # Aus der aktuell vom Theme bereitgestellten Palette; RGB macht nur
    # diesen temporären Editor deckend, auch bei einer Palette mit Alpha.
    farbe = option.palette.color(QPalette.ColorRole.Base).name()
    editor.setStyleSheet(
        f"{selector} {{ background-color: {farbe}; margin:0; padding:0 3px;"
        " min-height:0; border-radius:0; }")
    editor.setAutoFillBackground(True)


class PositionDelegate(QStyledItemDelegate):
    def createEditor(self, parent, option, index):
        # QExpandingLineEdit (Qt-Standardeditor fuer Strings) kann im
        # Bearbeitungsmodus ueber die Spaltengrenze hinauswachsen.
        # Die feste Zelle mit normalem, horizontal scrollendem Editor
        # erhaelt Text/Nummern, Auswahl, Enter/Esc und Tab-Navigation.
        if isinstance(index.data(Qt.EditRole), str):
            editor = QLineEdit(parent)
            alignment = index.data(Qt.TextAlignmentRole)
            if alignment is not None:
                editor.setAlignment(Qt.AlignmentFlag(alignment))
            _opaque_editor(editor, option, "QLineEdit")
            return editor
        return super().createEditor(parent, option, index)

    def updateEditorGeometry(self, editor, option, index):
        editor.setGeometry(option.rect)


class DateDelegate(PositionDelegate):
    def createEditor(self, parent, option, index):
        bounds = getattr(self.parent(), '_position_date_bounds', None)
        if not bounds or not all(bounds) or bounds[0] > bounds[1]: return None
        editor = QDateEdit(parent)
        editor.setCalendarPopup(True)
        editor.setDisplayFormat('dd.MM.yyyy')
        _opaque_editor(editor, option, 'QDateEdit')
        if not getattr(self.parent(), "_allow_outside_period", False):
            editor.setDateRange(*[QDate(d.year,d.month,d.day) for d in bounds])
        return editor
    def setEditorData(self, editor, index):
        d = parse(index.data())
        if d: editor.setDate(QDate(d.year,d.month,d.day))
    def setModelData(self, editor, model, index):
        model.setData(index, editor.date().toString('dd.MM.yyyy'), Qt.EditRole)


def render_dates(host, base):
    table = host.table
    bounds = period(host)
    mode = getattr(host, "_positions_date_mode", "auto")
    visible = mode == "always" or (mode == "auto" and bounds is not None)
    configure_table(table, base)
    table._allow_outside_period = existing(host)
    with QSignalBlocker(table):
        if table.columnCount() == base:
            if not visible: return
            table.setColumnCount(base+1)
            table.setHorizontalHeaderItem(base,QTableWidgetItem('Datum'))
        if getattr(table,"_date_delegate",None) is None:
            table._date_delegate=DateDelegate(table)
            table.setItemDelegateForColumn(base,table._date_delegate)

        table.setColumnHidden(base, not visible)
        header = table.horizontalHeader()
        if visible:
            header.moveSection(header.visualIndex(base), 1)
            if base == 7:
                header.moveSection(header.visualIndex(2), 2)
        elif base == 7:
            header.moveSection(header.visualIndex(1), 1)
        table._column_fit.schedule()
        table._position_date_bounds = bounds
        fields = service_fields(host)
        single_field = fields.felder.get('leistungsdatum') if fields is not None else None
        single = single_field.text() if single_field is not None and bounds is None else ''
        for row, item in enumerate(host.items):
            if table.isRowHidden(row): continue
            if ist_textposition(item):
                cell = QTableWidgetItem('')
                cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
                table.setItem(row,base,cell)
                continue
            if bounds is not None and not item.get('leistungsdatum') and bounds[0] and not existing(host):
                item['leistungsdatum'] = bounds[0].strftime('%d.%m.%Y')
            value = item.get('leistungsdatum','') if bounds is not None else single or (item.get('leistungsdatum','') if fields is None else '')
            cell = QTableWidgetItem(str(value))
            if bounds is None:
                cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
                if single: cell.setToolTip('Gemeinsames Liefer-/Leistungsdatum des Dokuments.')
            elif not valid(bounds, cell.text()):
                cell.setForeground(QColor('#e5a84c' if existing(host) else '#e36b6b'))
                cell.setToolTip('Datum liegt außerhalb des gültigen Leistungszeitraums.')
            table.setItem(row,base,cell)
            if mode == "hidden" and value and table.item(row,0):
                table.item(row,0).setToolTip("Liefer-/Leistungsdatum: " + str(value))


def editable_date_row(item):
    return not (ist_textposition(item) or item.get("doc_rabatt_ziel") or item.get("doc_belegrabatt_id"))


def pick_position_date(host, row, refresh, *, allow_common=False):
    """Native calendar; do not silently change a shared service date."""
    from copy import deepcopy
    from PySide6.QtWidgets import QMessageBox
    from ui.formular_zeitfelder import datum_im_kalender_waehlen
    if not 0 <= row < len(host.items) or not editable_date_row(host.items[row]):
        return
    before = deepcopy(host.items)
    bounds = period(host)
    fields = service_fields(host)
    if bounds is None:
        if not allow_common or fields is None:
            return QMessageBox.information(host, "Leistungsdatum", "Einzelne Leistungsdaten sind im Leistungszeitraum bearbeitbar. Das gemeinsame Datum steht im Dokument.")
        field = fields.felder["leistungsdatum"]
        old = field.text()
        chosen = datum_im_kalender_waehlen(host, old, titel="Gemeinsames Leistungsdatum (alle Positionen)")
        if (chosen is not None and chosen.isValid() and host.items == before
                and service_fields(host) is fields and period(host) is None and field.text() == old):
            field.setText(chosen.toString("dd.MM.yyyy"))
        return
    if not all(bounds) or bounds[0] > bounds[1]:
        return QMessageBox.warning(host, "Leistungszeitraum", "Bitte zuerst einen gültigen Leistungszeitraum angeben.")
    min_date, max_date = (QDate(d.year,d.month,d.day) for d in bounds)
    value = str(before[row].get("leistungsdatum") or bounds[0].strftime("%d.%m.%Y"))
    chosen = datum_im_kalender_waehlen(host, value,
        min_date=None if existing(host) else min_date, max_date=None if existing(host) else max_date,
        titel="Leistungsdatum der Position")
    if chosen is None or not chosen.isValid() or before != host.items or period(host) != bounds:
        return
    neu = chosen.toString("dd.MM.yyyy")
    if (valid(bounds, neu) or existing(host)) and neu != before[row].get("leistungsdatum"):
        host.items[row]["leistungsdatum"] = neu
        refresh()


def change_date(host, cell, base):
    if cell.column() != base: return False
    item = host.items[cell.row()]
    neu = cell.text()
    if ist_textposition(item) or neu == item.get('leistungsdatum', ''):
        return False
    if valid(period(host), neu) or (existing(host) and parse(neu)):
        item['leistungsdatum'] = neu
        return True
    return False


def invalid_rows(host):
    bounds = period(host)
    if bounds is None: return []
    return [str(i+1) for i,item in enumerate(host.items) if not ist_textposition(item) and not valid(bounds,item.get('leistungsdatum'))]
