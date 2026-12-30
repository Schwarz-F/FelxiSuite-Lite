"""Modellbasierter Belegbaum ohne QTreeWidgetItem-Datencontainer.

QTreeView stellt eigenständige BelegBaumKnoten dar. Der UebersichtTab
verwendet diese Modellansicht standardmäßig. Eine schlanke Kompatibilitätsschicht
bindet die bestehenden Belegaktionen an, ohne QTreeWidgetItem zu erzeugen.
Weder Belege noch Datenbankformat werden verändert.
"""
from __future__ import annotations

from contextlib import contextmanager
from time import perf_counter_ns

from PySide6.QtCore import QAbstractItemModel, QModelIndex, QItemSelection, QItemSelectionModel, Qt, Signal, QPoint, QPointF, QTimer, QEvent
from PySide6.QtWidgets import QTreeView, QAbstractItemView, QApplication
from PySide6.QtGui import QColor, QFont, QIcon, QPalette, QMouseEvent, QPainter, QPixmap, QPen

from ui.belegbaum_knoten import BelegBaumKnoten


_Role = Qt.ItemDataRole
_ANZEIGE_ROLLEN = frozenset((_Role.DisplayRole, _Role.EditRole, _Role.ForegroundRole,
                            _Role.FontRole, _Role.TextAlignmentRole, _Role.DecorationRole, _Role.AccessibleDescriptionRole))


class BelegBaumModell(QAbstractItemModel):
    """Ein echtes Qt-Datenmodell mit inkrementellem Einfügen/Entfernen."""

    def __init__(self, labels, parent=None):
        super().__init__(parent)
        self._labels = list(labels)
        self._roots = []
        self._batch = False
        self._sort_dirty = False
        self._sort_col = 4
        self._sort_order = Qt.DescendingOrder
        self._view = None
        self._ungelesene_reisen = frozenset()
        self._reise_punkt = None

    def index(self, row, column, parent=QModelIndex()):
        if row < 0 or column < 0 or column >= len(self._labels):
            return QModelIndex()
        if parent.isValid():
            if parent.model() is not self or parent.column() != 0:
                return QModelIndex()
            item = parent.internalPointer()
            if row >= item.childCount() or item._model is not self:
                return QModelIndex()
            child = item.child(row)
        else:
            if row >= len(self._roots):
                return QModelIndex()
            child = self._roots[row]
        return self.createIndex(row, column, child)

    def parent(self, index):
        if not index.isValid() or index.model() is not self:
            return QModelIndex()
        node = index.internalPointer().parent()
        return self.index_for_item(node)

    def rowCount(self, parent=QModelIndex()):
        if parent.isValid():
            return (parent.internalPointer().childCount()
                    if parent.model() is self and parent.column() == 0
                    and parent.internalPointer()._model is self
                    else 0)
        return len(self._roots)

    def columnCount(self, parent=QModelIndex()):
        return len(self._labels)

    def data(self, index, role=_Role.DisplayRole):
        # Qt fragt beim Zeichnen jeder Zelle auch ungenutzte Rollen ab.
        if role not in _ANZEIGE_ROLLEN and role < _Role.UserRole:
            return None
        if not index.isValid() or index.model() is not self:
            return None
        item = index.internalPointer()
        if item._model is not self:
            return None
        col = index.column()
        if role in (_Role.DisplayRole, _Role.EditRole):
            return item.text(col)
        # Standardformatierung signalisiert Qt mit None. Erst bei
        # ausdruecklicher Formatierung werden QBrush/QFont angefordert;
        # grosse Baeume sparen so pro sichtbarer Zelle Objekterzeugung.
        if role == _Role.ForegroundRole:
            return item._foregrounds.get(col)
        if role in (_Role.FontRole, _Role.DecorationRole, _Role.AccessibleDescriptionRole):
            ungelesen = (bool(self._ungelesene_reisen) and not item.data(0, Qt.UserRole + 1)
                         and item.data(0, Qt.UserRole) in self._ungelesene_reisen)
            if role == _Role.FontRole:
                basis = item._fonts.get(col)
                if not ungelesen:
                    return basis
                font = QFont(basis if basis is not None else (self._view.font() if self._view else QApplication.font()))
                font.setBold(True)
                return font
            if ungelesen and col == 0:
                if role == _Role.AccessibleDescriptionRole:
                    return item.data(col,_Role.AccessibleDescriptionRole) or "Neue ungelesene Rückmeldung"
                if self._reise_punkt is None:
                    dpr = QApplication.instance().devicePixelRatio()
                    pix = QPixmap(round(12 * dpr), round(12 * dpr))
                    pix.setDevicePixelRatio(dpr)
                    pix.fill(Qt.transparent)
                    painter = QPainter(pix)
                    painter.setRenderHint(QPainter.Antialiasing)
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(QColor("#e5484d"))
                    painter.drawEllipse(2, 2, 8, 8)
                    painter.end()
                    self._reise_punkt = QIcon(pix)
                return self._reise_punkt
            return None
        if role == _Role.TextAlignmentRole:
            return item._alignments.get(col)
        return item.data(col, role)

    def reise_hinweise_setzen(self, ids):
        ids = frozenset(ids)
        delta = self._ungelesene_reisen ^ ids
        if not delta:
            return
        self._ungelesene_reisen = ids
        stapel = list(self._roots)
        while stapel:
            node = stapel.pop()
            stapel.extend(node.child(i) for i in range(node.childCount()))
            if node.data(0, Qt.UserRole) in delta and not node.data(0, Qt.UserRole + 1):
                links = self.index_for_item(node, 0)
                rechts = self.index_for_item(node, self.columnCount() - 1)
                self.dataChanged.emit(links, rechts, [Qt.FontRole, Qt.DecorationRole, Qt.AccessibleDescriptionRole])

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if (orientation == Qt.Horizontal and role == Qt.DisplayRole
                and 0 <= section < len(self._labels)):
            return self._labels[section]
        return None

    def flags(self, index):
        return (Qt.ItemIsEnabled | Qt.ItemIsSelectable) if index.isValid() else Qt.NoItemFlags

    def set_headers(self, labels):
        self.beginResetModel()
        self._labels = list(labels)
        self.endResetModel()

    def index_for_item(self, item, column=0):
        if (not isinstance(item, BelegBaumKnoten) or item._model is not self
                or not 0 <= column < len(self._labels)):
            return QModelIndex()
        parent = item.parent()
        row = item._row
        # Verwaiste oder aus einem alten Refresh stammende Knoten duerfen
        # niemals in einen gueltigen QModelIndex umgewandelt werden.
        if row < 0:
            return QModelIndex()
        if parent is None:
            if row >= len(self._roots) or self._roots[row] is not item:
                return QModelIndex()
        elif (parent._model is not self or row >= parent.childCount()
              or parent.child(row) is not item):
            return QModelIndex()
        return self.createIndex(row, column, item)

    def add_root(self, node):
        if not isinstance(node, BelegBaumKnoten):
            raise TypeError('Das Qt-Modell erwartet BelegBaumKnoten, keine QTreeWidgetItem')
        if node.parent() is not None or node._model is not None:
            raise ValueError('Belegbaum-Knoten ist bereits eingehangen')
        self._sort_dirty = True
        row = len(self._roots)
        if not self._batch:
            self.beginInsertRows(QModelIndex(), row, row)
        self._roots.append(node)
        node._attach(self, row)
        if not self._batch:
            self.endInsertRows()

    def _append_child(self, parent, child):
        """Neues Kind mit korrekter Qt-Einfügemeldung anbinden."""
        index = self.index_for_item(parent)
        if not index.isValid():
            raise ValueError('Elternknoten gehoert nicht zum aktuellen Modell')
        row = parent.childCount()
        if not self._batch:
            self.beginInsertRows(index, row, row)
        parent._children.append(child)
        child._parent = parent
        child._attach(self, row)
        self._sort_dirty = True
        if not self._batch:
            self.endInsertRows()

    def _remove_child(self, parent, row):
        """Einzelnes Kind ohne Model-Reset entfernen und IDs erhalten."""
        index = self.index_for_item(parent)
        if not index.isValid() or not 0 <= row < parent.childCount():
            return None
        if not self._batch:
            self.beginRemoveRows(index, row, row)
        child = parent._children.pop(row)
        child._parent = None
        child._detach()
        for new_row in range(row, parent.childCount()):
            parent._children[new_row]._row = new_row
        self._sort_dirty = True
        if not self._batch:
            self.endRemoveRows()
        return child

    def take_root(self, pos):
        if pos < 0 or pos >= len(self._roots):
            return None
        self._sort_dirty = True
        if not self._batch:
            self.beginRemoveRows(QModelIndex(), pos, pos)
        node = self._roots.pop(pos)
        node._detach()
        for row in range(pos, len(self._roots)):
            self._roots[row]._row = row
        if not self._batch:
            self.endRemoveRows()
        return node

    def clear_roots(self):
        self._sort_dirty = True
        if self._batch:
            for node in self._roots:
                node._detach()
            self._roots.clear()
            return
        self.beginResetModel()
        for node in self._roots:
            node._detach()
        self._roots.clear()
        self.endResetModel()

    def begin_batch(self):
        if self._batch:
            raise RuntimeError('Belegbaum-Reset bereits aktiv')
        self.beginResetModel()
        self._batch = True

    def end_batch(self):
        if not self._batch:
            raise RuntimeError('Kein Belegbaum-Reset aktiv')
        try:
            self._sort_items()
            self._sort_dirty = False
        finally:
            self._batch = False
            self.endResetModel()

    def sort_value(self, item):
        """Tatsaechlichen Sortierwert der aktiven Spalte zentral bestimmen.

        Datum/Faelligkeit verwenden den gespeicherten ISO-Sortierschluessel,
        andere Spalten den sichtbaren Text. Bei einem reinen Betragsupdate
        muss die Datumssortierung keinen Modell-Reset ausloesen.
        """
        col = self._sort_col
        if col in (4, 6):
            return str(item.data(col, Qt.UserRole) or '')
        return item.text(col)

    def _sort_items(self):
        reverse = self._sort_order == Qt.DescendingOrder

        def sort_children(node):
            node._children.sort(key=self.sort_value, reverse=reverse)
            for row, child in enumerate(node._children):
                child._row = row
                sort_children(child)

        self._roots.sort(key=self.sort_value, reverse=reverse)
        for row, root in enumerate(self._roots):
            root._row = row
            sort_children(root)

    def sort(self, column, order=Qt.AscendingOrder):
        if not 0 <= column < len(self._labels):
            return
        if (column == self._sort_col and order == self._sort_order
                and not self._batch and not self._sort_dirty):
            return
        self._sort_col, self._sort_order = column, order
        if self._batch:
            return
        view = self._view
        state = view.snapshot_state() if view is not None else None
        # Sortieren aendert nur die Reihenfolge. Ein Modell-Reset wuerde
        # die automatischen Spaltenbreiten mit einer anderen Stichprobe messen.
        self.layoutAboutToBeChanged.emit()
        alte_indizes = self.persistentIndexList()
        self._sort_items()
        self._sort_dirty = False
        self.changePersistentIndexList(alte_indizes, [
            self.index_for_item(index.internalPointer(), index.column())
            for index in alte_indizes
        ])
        self.layoutChanged.emit()
        if view is not None and state is not None:
            view.restore_state(state)

    def notify_row(self, item, *, sort_key_changed=True):
        left = self.index_for_item(item)
        if not left.isValid():
            return
        # Alte externe Aufrufer bleiben konservativ. Der Teilrefresh darf
        # dagegen explizit melden, dass der aktive Sortierschluessel gleich
        # geblieben ist: Qt soll dann nur dataChanged statt modelReset senden.
        self._sort_dirty |= bool(sort_key_changed)
        right = self.index_for_item(item, self.columnCount() - 1)
        self.dataChanged.emit(left, right, [Qt.DisplayRole, Qt.ForegroundRole,
                                             Qt.FontRole, Qt.TextAlignmentRole])


class _HeaderLabels:
    def __init__(self, model):
        self.model = model

    def text(self, column):
        return self.model.headerData(column, Qt.Horizontal, Qt.DisplayRole) or ''


class BelegBaumView(QTreeView):
    """QTreeView mit den noch benötigten QTreeWidget-kompatiblen Methoden.

    Zurückgegebene Items sind ausschließlich einfache BelegBaumKnoten,
    keine (unsichtbar mitgehaltenen) QTreeWidgetItem-Instanzen.
    """
    itemSelectionChanged = Signal()
    auswahlBestaetigt = Signal()
    itemDoubleClicked = Signal(object, int)

    _EIGENES_STYLING = """
QTreeView#belegBaumView {
    background: #252526;
    color: #d4d4d4;
    border: 1px solid #3c3c3c;
    border-radius: 8px;
    /* Abstand haelt Header und deckenden Viewport aus den Ecken. */
    padding: 2px;
    alternate-background-color: #252526;
    selection-background-color: #234433;
    selection-color: #ffffff;
    outline: 0;
    show-decoration-selected: 1;
}
QTreeView#belegBaumView::item {
    padding: 4px 8px;
    border: 0;
    border-bottom: 1px solid #2f2f2f;
}
QTreeView#belegBaumView::item:hover {
    background: rgba(255, 255, 255, 0.02);
}
QTreeView#belegBaumView::item:selected {
    background: #234433;
    color: #ffffff;
}
QTreeView#belegBaumView::branch {
    background: transparent;
}
QTreeView#belegBaumView QHeaderView::section {
    background: #252526;
    color: #a9b5be;
    padding: 6px 8px;
    border: 0;
    border-bottom: 1px solid #3c3c3c;
    border-right: 1px solid #343434;
    font-weight: 500;
}
QTreeView#belegBaumView QScrollBar:vertical,
QTreeView#belegBaumView QScrollBar:horizontal {
    background: #252526;
    margin: 0;
}
QTreeView#belegBaumView QScrollBar:vertical { width: 12px; }
QTreeView#belegBaumView QScrollBar:horizontal { height: 12px; }
QTreeView#belegBaumView QScrollBar::handle:vertical,
QTreeView#belegBaumView QScrollBar::handle:horizontal {
    background: #4a4a4a;
    min-height: 28px;
    min-width: 28px;
    border-radius: 5px;
    margin: 2px;
}
QTreeView#belegBaumView QScrollBar::add-line:vertical,
QTreeView#belegBaumView QScrollBar::sub-line:vertical,
QTreeView#belegBaumView QScrollBar::add-page:vertical,
QTreeView#belegBaumView QScrollBar::sub-page:vertical,
QTreeView#belegBaumView QScrollBar::add-line:horizontal,
QTreeView#belegBaumView QScrollBar::sub-line:horizontal,
QTreeView#belegBaumView QScrollBar::add-page:horizontal,
QTreeView#belegBaumView QScrollBar::sub-page:horizontal {
    background: transparent;
    border: none;
}
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('belegBaumView')
        self.setAllColumnsShowFocus(True)
        self.setIndentation(18)
        self.setAlternatingRowColors(False)
        self.setRootIsDecorated(True)
        self.header().setStretchLastSection(True)
        self._glasaktiv = False
        self._themenfarben_anwenden()
        # Qt kann bereits gezeichnete Pixel eines deckenden Viewports verschieben.
        self.viewport().setAttribute(Qt.WA_OpaquePaintEvent)
        self._beleg_modell = BelegBaumModell([''] * 12, self)
        self._beleg_modell._view = self
        self.setModel(self._beleg_modell)
        # Im Belegbaum haben alle Zeilen die gleiche Hoehe; QTreeView kann
        # dadurch Geometrie und Scrollposition ohne Zeilenmessung berechnen.
        self.setUniformRowHeights(True)
        # QTreeView verwendet sonst ScrollPerItem: jedes Mausrad-Tick
        # springt um ganze Zeilen. Pixelweises Scrollen bleibt mit der
        # Zeilenhoehencache-Optimierung (UniformRowHeights) kompatibel.
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(18)
        self.setAutoScroll(True)
        self.setAutoScrollMargin(32)
        # Mausbewegungen bei gedrueckter linker Taste werden auf ca. 60 fps
        # begrenzt. Qt muss so keine hunderte selektionsChanged/Neuzeichnen-
        # Durchlaeufe pro Sekunde abarbeiten; die letzte Position geht
        # beim Loslassen nicht verloren.
        self._drag_select_active = False
        self._drag_did_move = False
        self._drag_last_ns = 0
        self._drag_pending = None
        self._auswahl_beim_ziehen_geaendert = False
        self._drag_timer = QTimer(self)
        self._drag_timer.setSingleShot(True)
        self._drag_timer.setInterval(16)
        self._drag_timer.timeout.connect(self._flush_drag_move)
        self.selectionModel().selectionChanged.connect(self._auswahl_geaendert)
        self.doubleClicked.connect(self._on_double_click)

    def _themenfarben_anwenden(self):
        app = QApplication.instance()
        if self._glasaktiv or (app and app.property("sortwareThemeAktiv")):
            if self.styleSheet():
                self.setStyleSheet("")
            # Re-enable Qt palette inheritance instead of retaining the local
            # fallback colours on the hierarchy viewport.
            self.setPalette(QPalette())
            return
        if self.styleSheet() == self._EIGENES_STYLING:
            return
        self.setStyleSheet(self._EIGENES_STYLING)
        # Qt zeichnet den Baum-Einrueckungsbereich mit der Palette und
        # nicht mit QTreeView::item. Systemblau daher auch dort vermeiden.
        palette = self.palette()
        palette.setColor(QPalette.Highlight, QColor('#234433'))
        palette.setColor(QPalette.HighlightedText, QColor('#ffffff'))
        palette.setColor(QPalette.Base, QColor('#252526'))
        palette.setColor(QPalette.AlternateBase, QColor('#252526'))
        self.setPalette(palette)

    def _glasstatus_sync(self):
        glas = getattr(self.window(), "fensterglas", None)
        aktiv = bool(glas and glas.aktiv)
        if aktiv == self._glasaktiv:
            return False
        self._glasaktiv = aktiv
        # Im Glasmodus den Elternhintergrund durchlassen. Insbesondere keine
        # bereits gemalten Pixel mitsamt dem Hintergrund beim Scrollen kopieren.
        self.viewport().setAttribute(Qt.WA_OpaquePaintEvent, not aktiv)
        self.viewport().setAutoFillBackground(not aktiv)
        self._themenfarben_anwenden()
        self.viewport().update()
        return True

    def showEvent(self, event):
        self._glasstatus_sync()
        super().showEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if (hasattr(self, "_glasaktiv")
                and event.type() in (QEvent.ApplicationPaletteChange, QEvent.StyleChange)):
            if self._glasstatus_sync():
                return
            # Styled Qt-Spalten können das globale Palette-Ereignis je nach
            # Plattform nur als StyleChange weiterreichen.
            app = QApplication.instance()
            thematisch = self._glasaktiv or bool(app and app.property("sortwareThemeAktiv"))
            if thematisch == bool(self.styleSheet()):
                self._themenfarben_anwenden()

    def _auswahl_geaendert(self, *_):
        self.itemSelectionChanged.emit()
        if self._drag_select_active:
            self._auswahl_beim_ziehen_geaendert = True
        else:
            self.auswahlBestaetigt.emit()

    def _auswahl_abschliessen(self):
        geaendert = self._auswahl_beim_ziehen_geaendert
        self._auswahl_beim_ziehen_geaendert = False
        self._drag_select_active = False
        self._drag_did_move = False
        self._drag_timer.stop()
        self._drag_pending = None
        if geaendert:
            self.auswahlBestaetigt.emit()

    def focusOutEvent(self, event):
        # Auch eine unterbrochene Mausauswahl (z. B. Fensterwechsel)
        # soll keinen veralteten Zustand im Menüband hinterlassen.
        super().focusOutEvent(event)
        if self._drag_select_active:
            self._auswahl_abschliessen()

    def drawBranches(self, painter, rect, index):
        """Zeige die Hierarchie-Pfeile auch unter QSS und AeroUI.

        Qt unterdrückt die Standard-Symbole bei gestylten ::branch-Flächen.
        Die Klickfläche und das Auf-/Zuklappen bleiben Qt-eigen.
        """
        if not index.isValid() or not self.model().hasChildren(index):
            return
        if not self.rootIsDecorated() and not index.parent().isValid():
            return
        if rect.width() < 8:
            return
        rtl = self.layoutDirection() == Qt.RightToLeft
        x = (rect.left() + self.indentation() / 2 if rtl
             else rect.right() - self.indentation() / 2 + 1)
        y = rect.center().y()
        selected = self.selectionModel().isSelected(index)
        color = self.palette().color(QPalette.HighlightedText if selected else QPalette.Text)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        pen = QPen(color, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(pen)
        if self.isExpanded(index):
            points = [(x-4, y-2), (x, y+2), (x+4, y-2)]
        elif rtl:
            points = [(x+2, y-4), (x-2, y), (x+2, y+4)]
        else:
            points = [(x-2, y-4), (x+2, y), (x-2, y+4)]
        painter.drawLine(QPointF(*points[0]), QPointF(*points[1]))
        painter.drawLine(QPointF(*points[1]), QPointF(*points[2]))
        painter.restore()

    def paintEvent(self, event):
        # WA_OpaquePaintEvent ueberlaesst uns auch den Bereich ohne Zeilen.
        if not self._glasaktiv:
            viewport = self.viewport()
            with QPainter(viewport) as painter:
                painter.fillRect(event.rect(), viewport.palette().brush(QPalette.Base))
        super().paintEvent(event)

    def scrollContentsBy(self, dx, dy):
        viewport = self.viewport()
        if (self._glasaktiv or dx or not 0 < abs(dy) < viewport.height()
                or self.verticalScrollMode() != QAbstractItemView.ScrollPerPixel):
            super().scrollContentsBy(dx, dy)
            return
        # QTreeView vergleicht dy mit der Anzahl sichtbarer Zeilen. Im
        # Pixelmodus loest so schon ein Radimpuls einen kompletten Paint aus.
        self.scrollDirtyRegion(0, dy)
        viewport.scroll(0, dy)

    def wheelEvent(self, event):
        if event.modifiers() != Qt.NoModifier:
            super().wheelEvent(event)
            return
        pixels = event.pixelDelta()
        if not pixels.isNull():
            # Praezise Touchpad-Gesten haben unter Qt zum Teil KEIN
            # angleDelta. QTreeView wuerde sie dann einfach ignorieren.
            # Pixel unmittelbar anwenden.
            if pixels.y():
                bar = self.verticalScrollBar()
                bar.setValue(bar.value() - pixels.y())
            if pixels.x():
                bar = self.horizontalScrollBar()
                bar.setValue(bar.value() - pixels.x())
            event.accept()
            return
        angle = event.angleDelta().y()
        if not angle:
            super().wheelEvent(event)
            return
        bar = self.verticalScrollBar()
        # Ein Scrollbar-Update pro Radimpuls vermeidet Nachlauf und Zwischenbilder.
        distance = round(angle / 120 * bar.singleStep() * 3)
        bar.setValue(bar.value() - distance)
        event.accept()

    def mousePressEvent(self, event):
        self._drag_timer.stop()
        self._drag_pending = None
        self._drag_select_active = (event.button() == Qt.LeftButton
            and event.modifiers() == Qt.NoModifier
            and self.indexAt(event.position().toPoint()).isValid())
        self._drag_last_ns = 0
        self._drag_did_move = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (self._drag_select_active and event.buttons() & Qt.LeftButton
                and event.modifiers() == Qt.NoModifier):
            self._drag_did_move = True
            now = perf_counter_ns()
            if self._drag_last_ns and now - self._drag_last_ns < 16_000_000:
                # Nur die letzte, nicht alle Zwischenpositionen merken.
                self._drag_pending = (event.position(), event.globalPosition(), event.modifiers())
                if not self._drag_timer.isActive():
                    self._drag_timer.start()
                event.accept()
                return
            self._drag_timer.stop()
            self._drag_pending = None
            self._drag_last_ns = now
        super().mouseMoveEvent(event)

    def _flush_drag_move(self):
        if not self._drag_select_active or self._drag_pending is None:
            return
        position, global_position, modifiers = self._drag_pending
        self._drag_pending = None
        self._drag_last_ns = perf_counter_ns()
        event = QMouseEvent(QMouseEvent.Type.MouseMove, position, global_position,
                            Qt.NoButton, Qt.LeftButton, modifiers)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_timer.stop()
            if self._drag_select_active and self._drag_did_move:
                # Den Endpunkt auch bei schnellem Mausschwenk uebernehmen.
                self._drag_pending = (event.position(), event.globalPosition(), event.modifiers())
                self._flush_drag_move()
        super().mouseReleaseEvent(event)
        if event.button() == Qt.LeftButton:
            self._auswahl_abschliessen()

    def _on_double_click(self, index):
        if index.isValid():
            self.itemDoubleClicked.emit(index.internalPointer(), index.column())

    def create_item(self, texts):
        return BelegBaumKnoten(texts)

    def model_item(self, index):
        return index.internalPointer() if index.isValid() else None

    def columnCount(self):
        return self._beleg_modell.columnCount()

    def setColumnCount(self, count):
        if count != self.columnCount():
            self._beleg_modell.set_headers([''] * count)

    def setHeaderLabels(self, labels):
        self._beleg_modell.set_headers(labels)

    def headerItem(self):
        return _HeaderLabels(self._beleg_modell)

    def addTopLevelItem(self, node):
        self._beleg_modell.add_root(node)

    def takeTopLevelItem(self, pos):
        return self._beleg_modell.take_root(pos)

    def indexOfTopLevelItem(self, node):
        # Stabile O(1)-Position statt einer linearen Suche im Belegbaum.
        model = self._beleg_modell
        if (not isinstance(node, BelegBaumKnoten)
                or node._model is not model or node.parent() is not None):
            return -1
        row = node._row
        return (row if 0 <= row < len(model._roots)
                and model._roots[row] is node else -1)

    def topLevelItem(self, pos):
        return self._beleg_modell._roots[pos] if 0 <= pos < self.topLevelItemCount() else None

    def topLevelItemCount(self):
        return self._beleg_modell.rowCount()

    def clear(self):
        self._beleg_modell.clear_roots()

    def itemAt(self, pos):
        return self.model_item(self.indexAt(pos))

    def currentItem(self):
        return self.model_item(self.currentIndex())

    def selectedItemCount(self):
        """Anzahl ausgewählter Zeilen ohne Tausende QModelIndex-Objekte.

        ``selectedRows`` iteriert unter PySide6 zellenweise über das
        Auswahlmodell und blockiert bei großen Bereichen die GUI spürbar.
        Eine Zeilenauswahl besteht normalerweise aus wenigen Qt-Bereichen.
        """
        selection = self.selectionModel()
        if selection is None:
            return 0
        return sum(r.bottom() - r.top() + 1 for r in selection.selection()
                   if r.isValid() and r.left() <= 0 <= r.right())

    def selectedItems(self):
        """Belegknoten aus Qt-Auswahlbereichen ohne ``selectedRows`` lesen.

        Volle Zeilenbereiche werden direkt aus den Modellknoten abgebildet.
        So entsteht pro Beleg weder ein QModelIndex noch eine Qt-C++-Wrapper-
        Umwandlung. Auch Auswahlbereiche von Unterbelegen bleiben erhalten.
        """
        selection = self.selectionModel()
        if selection is None:
            return []
        roots = self._beleg_modell._roots
        result, seen = [], set()
        for section in selection.selection():
            if not section.isValid() or not (section.left() <= 0 <= section.right()):
                continue
            parent_index = section.parent()
            if parent_index.isValid():
                parent_node = parent_index.internalPointer()
                if parent_node._model is not self._beleg_modell:
                    continue
                children = parent_node._children
            else:
                children = roots
            for row in range(max(0, section.top()), min(len(children), section.bottom() + 1)):
                node = children[row]
                identifier = id(node)
                if identifier not in seen:
                    seen.add(identifier)
                    result.append(node)
        return result

    def setCurrentItem(self, item):
        idx = self._beleg_modell.index_for_item(item)
        if not idx.isValid():
            self.clearSelection()
            self.selectionModel().setCurrentIndex(QModelIndex(), QItemSelectionModel.NoUpdate)
        else:
            self.selectionModel().setCurrentIndex(idx,
                QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)

    def scrollToItem(self, item):
        idx = self._beleg_modell.index_for_item(item)
        if idx.isValid():
            self.scrollTo(idx)

    def set_item_expanded(self, item, expanded):
        idx = self._beleg_modell.index_for_item(item)
        if idx.isValid():
            self.setExpanded(idx, expanded)

    def is_item_expanded(self, item):
        idx = self._beleg_modell.index_for_item(item)
        return idx.isValid() and self.isExpanded(idx)

    def sort_key_for_item(self, item):
        return self._beleg_modell.sort_value(item)

    def notify_item_changed(self, item, *, sort_key_changed=True):
        self._beleg_modell.notify_row(item, sort_key_changed=sort_key_changed)

    def resort_if_needed(self):
        if self._beleg_modell._sort_dirty and self.isSortingEnabled():
            header = self.header()
            col = header.sortIndicatorSection()
            if col >= 0:
                self._beleg_modell.sort(col, header.sortIndicatorOrder())

    def begin_full_refresh(self):
        self._beleg_modell.begin_batch()

    def end_full_refresh(self):
        self._beleg_modell.end_batch()

    def snapshot_state(self):
        def visit(node):
            if self.is_item_expanded(node):
                expanded.add(id(node))
            for i in range(node.childCount()):
                visit(node.child(i))
        expanded = set()
        for node in self._beleg_modell._roots:
            visit(node)
        # Bei einem Qt-Modellreset kann der Scrollbalken bis ans Ende
        # springen. Den obersten sichtbaren Datenknoten statt eines blossen
        # Scrollwerts merken: die Sortierung aendert die Zeilenpositionen.
        top_index = self.indexAt(QPoint(2, 2)) if self.isVisible() else QModelIndex()
        anchor = self.model_item(top_index)
        return (tuple(self.selectedItems()), self.currentItem(), expanded,
                anchor, self.verticalScrollBar().value(),
                self.horizontalScrollBar().value())

    def restore_state(self, state):
        selected, current, expanded, anchor, vertical, horizontal = state
        for node in self._beleg_modell._roots:
            self._restore_expand(node, expanded)
        self.restore_items(selected, current)
        index = self._beleg_modell.index_for_item(anchor)
        if index.isValid():
            self.scrollTo(index, self.ScrollHint.PositionAtTop)
        else:
            self.verticalScrollBar().setValue(vertical)
        self.horizontalScrollBar().setValue(horizontal)

    def _restore_expand(self, node, expanded):
        self.set_item_expanded(node, id(node) in expanded)
        for i in range(node.childCount()):
            self._restore_expand(node.child(i), expanded)

    def restore_items(self, selected, current=None, expanded=()):
        for node in expanded:
            self.set_item_expanded(node, True)
        selection = self.selectionModel()
        model = self._beleg_modell
        # Große Mehrfachauswahlen in einem Qt-Signal wiederherstellen,
        # statt für jede einzelne Zeile ein teures selectionChanged auszulösen.
        grouped = {}
        for node in selected:
            index = model.index_for_item(node)
            if index.isValid():
                parent = node.parent()
                grouped.setdefault(parent, set()).add(index.row())
        ranges = QItemSelection()
        last_col = max(0, model.columnCount() - 1)
        for parent, rows in grouped.items():
            pindex = model.index_for_item(parent) if parent is not None else QModelIndex()
            start = end = None
            for row in sorted(rows):
                if start is None:
                    start = end = row
                elif row == end + 1:
                    end = row
                else:
                    ranges.select(model.index(start, 0, pindex),
                                  model.index(end, last_col, pindex))
                    start = end = row
            if start is not None:
                ranges.select(model.index(start, 0, pindex),
                              model.index(end, last_col, pindex))
        selection.select(ranges, QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)
        idx = model.index_for_item(current)
        if idx.isValid():
            selection.setCurrentIndex(idx, QItemSelectionModel.NoUpdate)

    @contextmanager
    def batch(self):
        self.begin_full_refresh()
        try:
            yield
        finally:
            self.end_full_refresh()
