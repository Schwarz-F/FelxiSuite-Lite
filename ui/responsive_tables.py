"""Dynamische Spaltenbreiten ohne verdeckte Daten hinter einem Detail-Splitter.

Tabellen verteilen ihre sichtbaren Spalten auf die verfügbare Breite.
Lange Texte werden von Qt gekürzt; die vollständigen Datensätze bleiben
in der Einzelansicht erreichbar. Kein horizontales Scrolling erforderlich.
Spaltenauswahl und Reihenfolge bleiben unter Kontrolle von ``spalten_wahl``.
"""
from PySide6.QtCore import QObject, QEvent, QTimer, Qt
from PySide6.QtWidgets import QHeaderView, QTreeWidget, QTreeView, QTableWidget, QAbstractItemView


class _DynamischeSpalten(QObject):
    def __init__(self, view, *, mindestbreite=84, max_inhalt=270):
        super().__init__(view)
        self.view = view
        self.min_width = mindestbreite
        self.max_content = max_inhalt
        self.pending = False
        self.updating = False
        # QObject-eigener Timer wird beim Schließen der Ansicht automatisch
        # beendet. Kein verwaister singleShot auf gelöschte Qt-Widgets.
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._update)
        self.header = (view.header() if isinstance(view, (QTreeWidget, QTreeView))
                       else view.horizontalHeader())
        self.header.setStretchLastSection(getattr(view, "objectName", lambda: "")() == "belegBaumView")
        self.header.setMinimumSectionSize(20)
        self.header.setSectionResizeMode(QHeaderView.Interactive)
        view.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        view.viewport().installEventFilter(self)
        view.installEventFilter(self)
        view.model().rowsInserted.connect(self.schedule)
        view.model().modelReset.connect(self.schedule)
        self.header.sectionCountChanged.connect(self.schedule)
        self.schedule()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize and obj is self.view.viewport():
            if event.oldSize().width() == event.size().width():
                # A horizontal scrollbar changes only the height.
                # Do not undo the current column widths in response.
                return False
            # Die Breite der View ist jetzt verbindlich. Direkt VOR dem
            # nächsten Paint berechnen, statt die alte Spaltenaufteilung
            # während der Timer-Verzögerung sichtbar stehen zu lassen.
            # _update verhindert Reentranz und bündelt Header-Anpassungen.
            if not self.updating:
                self.timer.stop()
                self.pending = False
                self._update()
        elif event.type() in (QEvent.Resize, QEvent.Show):
            self.schedule()
        return False

    def schedule(self, *_):
        if self.pending or self.updating:
            return
        self.pending = True
        self.timer.start(35)

    def _update(self):
        self.pending = False
        if self.updating:
            return
        view, header = self.view, self.header
        count = view.model().columnCount() if isinstance(view, QTreeView) else view.columnCount()
        visible = [i for i in range(count) if not view.isColumnHidden(i)]
        available = view.viewport().width()
        if not visible or available < 40:
            return
        self.updating = True
        try:
            fm = header.fontMetrics()
            natural = []
            for col in visible:
                if isinstance(view, QTreeWidget):
                    text = view.headerItem().text(col)
                elif isinstance(view, QTreeView):
                    text = str(view.model().headerData(col, Qt.Horizontal, Qt.DisplayRole) or '')
                else:
                    text = view.horizontalHeaderItem(col).text() if view.horizontalHeaderItem(col) else ''
                width = fm.horizontalAdvance(text) + 35
                count_rows = (view.model().rowCount() if isinstance(view, QTreeView)
                              else view.topLevelItemCount() if isinstance(view, QTreeWidget)
                              else view.rowCount())
                for row in range(min(25, count_rows)):
                    if isinstance(view, QTreeWidget):
                        text = view.topLevelItem(row).text(col)
                    elif isinstance(view, QTreeView):
                        text = view.model().index(row, col).data() or ''
                    else:
                        item = view.item(row, col)
                        text = item.text() if item else '' 
                    width = max(width, fm.horizontalAdvance(str(text)) + 24)
                natural.append(max(self.min_width, min(self.max_content, width)))
            total = sum(natural)
            if total <= available:
                extra = available-total
                weights = [max(1, w) for w in natural]
                weight_sum = sum(weights)
                sizes = [w + round(extra * weight/weight_sum) for w, weight in zip(natural, weights)]
                sizes[-1] += available-sum(sizes)
            elif len(visible)*self.min_width > available:
                # Fit all selected columns. Qt elides long text; full values
                # remain available in the record's separate detail window.
                sizes = [max(20, int(available * w / total)) for w in natural]
                sizes[-1] += available - sum(sizes)
            else:
                shrink = total-available
                capacities = [w-self.min_width for w in natural]
                cap_sum = sum(capacities)
                sizes = [w-round(shrink*c/cap_sum) for w,c in zip(natural, capacities)]
                sizes[-1] += available-sum(sizes)
            # Even one extra pixel would create a horizontal scrollbar.
            if any(header.sectionSize(col) != width
                   for col, width in zip(visible, sizes)):
                header.blockSignals(True)
                view.setUpdatesEnabled(False)
                try:
                    for col, width in zip(visible, sizes):
                        if header.sectionSize(col) != width:
                            header.resizeSection(col, width)
                    if getattr(view, "objectName", lambda: "")() == "belegBaumView" and visible:
                        last = visible[-1]
                        delta = available - sum(header.sectionSize(col) for col in visible)
                        if delta:
                            header.resizeSection(last, max(20, header.sectionSize(last) + delta))
                finally:
                    view.setUpdatesEnabled(True)
                    header.blockSignals(False)
        finally:
            self.updating = False


def dynamische_spalten(view, *, mindestbreite=84):
    if not isinstance(view, (QTreeWidget, QTreeView, QTableWidget)):
        raise TypeError('QTreeWidget, QTreeView oder QTableWidget erwartet')
    controller = getattr(view, '_dynamische_spalten', None)
    if controller is None:
        controller = _DynamischeSpalten(view, mindestbreite=mindestbreite)
        view._dynamische_spalten = controller
    return controller
