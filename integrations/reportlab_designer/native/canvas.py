"""Native Seitenvorschau und editierbare Dokumentstruktur des ReportLab-Designers.

Die Vorschau besteht ausschließlich aus den tatsächlich von ReportLab
erzeugten PDF-Seiten. Der Baum ist die vollständige Struktur des JSON-Modells.
Treffer auf dem Papier verwenden echte PDF-Textrechtecke bzw. die bekannten
Punktkoordinaten der Dekorationen; unklare Textzuordnungen bleiben bewusst
im Baum editierbar, statt eine falsche Position zu erfinden.
"""
from __future__ import annotations

import html
import re
from collections import Counter

import pymupdf
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QDrag, QFont, QFontMetrics, QImage, QPainter, QPen, QPixmap, QTextOption
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFrame, QGraphicsScene, QGraphicsView, QHBoxLayout,
    QLabel, QLineEdit, QMenu, QPlainTextEdit, QPushButton, QSpinBox,
    QSplitter, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ..vendor.app.spec import eval_position, load_spec, substitution_context, substitute
from ..vendor.app.registry import registry
from ..vendor.desktop.icons import svg_icon

_ZONES = {
    "story": "Dokumentinhalt",
    "all": "Dekoration · alle Seiten",
    "first": "Dekoration · erste Seite",
    "later": "Dekoration · Folgeseiten",
}
_ID = int(Qt.ItemDataRole.UserRole)
_ZONE = _ID + 1
_CATEGORY = _ID + 2


def _walk(nodes):
    for node in nodes or []:
        yield node
        yield from _walk(node.get("children"))


def _zones(spec):
    yield "story", spec.get("story") or []
    decorations = spec.get("decorations") or {}
    for key in ("all", "first", "later"):
        yield key, decorations.get(key) or []


def _text(value):
    """ReportLab-Markup als kurzer, lesbarer Baumeintrag/PDF-Suchbegriff."""
    value = re.sub(r"<br\s*/?>", " ", str(value or ""), flags=re.IGNORECASE)
    return " ".join(html.unescape(re.sub(r"<[^>]*>", "", value)).split())


def _clause(node):
    return node.get("type") == "keep_together" and node.get("props", {}).get("sortwareContractClause") is True


def _description(node):
    p = node.get("props") or {}
    if _clause(node):
        heading = next((child for child in node.get("children") or [] if child.get("type") == "heading"), {})
        return _text(heading.get("props", {}).get("text") or p.get("vertragKlauselTitel"))
    text = p.get("text") or p.get("title") or p.get("file") or p.get("recipient_name")
    if not text and isinstance(p.get("items"), list):
        text = ", ".join(map(str, p["items"][:2]))
    if str(text or "").startswith("data:"):
        return "Eingebettetes Bild"
    return _text(text)


def _search_prefix(value):
    """Keine überlange, über mehrere Zeilen umbrechende Suche."""
    value = _text(value)
    # Nur literal enthaltene Ausschnitte suchen, keine Platzhalter.
    parts = re.split(r"\{\{.*?\}\}|\{[^{}]*\}", value)
    value = max(parts, key=len, default="").strip()
    if not value:
        return ""
    if len(value) > 48:
        value = value[:48].rsplit(" ", 1)[0] or value[:48]
    return value if len(value) >= 3 else ""


def _text_candidates(nodes):
    """Klausel-Kinder beim visuellen Treffer auf ihre atomare Klausel abbilden."""
    for node in nodes:
        if _clause(node):
            for child in _walk(node.get("children")):
                p = child.get("props") or {}
                needle = _search_prefix(p.get("text"))
                if needle:
                    yield node["id"], needle
            continue
        p = node.get("props") or {}
        # The Word-imported position cells are generated business data.
        # They must select their table, not a free-text paragraph.
        if node.get("type") == "table" and (p.get("wordPositionTable") or p.get("sortwareRows")):
            continue
        if node.get("type") in ("paragraph", "heading", "preformatted", "text", "page_number", "signature_block"):
            needle = _search_prefix(p.get("text") or p.get("title"))
            if needle:
                yield node["id"], needle
        elif node.get("type") in ("document_header", "din_address"):
            for key in ("company_text", "recipient_text", "details_text", "sender_text",
                        "sender", "recipient_name", "recipient_address"):
                needle = _search_prefix(p.get(key))
                if needle:
                    yield node["id"], needle
        yield from _text_candidates(node.get("children") or [])


def _decoration_hits(spec, page_index, pages, width, height):
    """Geometrisch eindeutige Dekorationen in PDF-Punktkoordinaten (Y oben)."""
    ctx = substitution_context(load_spec(spec), page=page_index + 1,
                               pages=pages, width=width, height=height)
    deco = spec.get("decorations") or {}
    for zone in ("all", "first" if page_index == 0 else "later"):
        for node in deco.get(zone) or []:
            props = node.get("props") or {}
            try:
                def pos(key):
                    return eval_position(props.get(key, 0), ctx)
                typ = node.get("type")
                if typ == "line":
                    x1, y1, x2, y2 = pos("x1"), height-pos("y1"), pos("x2"), height-pos("y2")
                    rect = QRectF(QPointF(x1, y1), QPointF(x2, y2)).normalized()
                    rect = rect.adjusted(-3, -3, 3, 3)
                elif typ in ("rect", "image") and props.get("width") and props.get("height"):
                    x, y = pos("x"), pos("y")
                    w, h = pos("width"), pos("height")
                    rect = QRectF(x, height-y-h, w, h).normalized()
                else:
                    continue
                if rect.isValid():
                    yield str(node["id"]), rect
            except (TypeError, ValueError, KeyError):
                # Die echte Render-/Validierungsmeldung wird separat angezeigt.
                continue


def _embedded_image_fingerprint(source):
    """Fingerprint only bounded embedded image bytes already present in preview spec.

    Never open a local/remote path a second time for hit testing.
    PyMuPDF hashes the PDF image's decoded pixel samples, excluding SMask.
    """
    import base64
    import hashlib
    import io
    from PIL import Image
    if not isinstance(source,str) or not source.startswith(("data:image/png;base64,","data:image/jpeg;base64,")):
        return None
    if len(source)>7_000_000:
        return None
    try:
        raw = base64.b64decode(source.split(",",1)[1],validate=True)
        if len(raw)>5_000_000:
            return None
        with Image.open(io.BytesIO(raw)) as im:
            if im.width*im.height>16_000_000 or im.format not in ("PNG","JPEG"):
                # Exact digests only; JPEG decoders may differ and simply produce no hit.
                return None
            if im.mode in ("L","LA","1"):
                pic=im.convert("L")
            elif im.mode in ("RGB","RGBA","P"):
                pic=im.convert("RGB")
            else:
                return None
            return pic.width,pic.height,hashlib.md5(pic.tobytes()).digest()
    except (ValueError,OSError,Image.DecompressionBombError):
        return None


def _embedded_image_hits(spec,page,index):
    from collections import defaultdict
    sources=defaultdict(list)
    for zone,nodes in _zones(spec):
        if zone not in ("all","story","first" if index == 0 else "later"):
            continue
        for node in _walk(nodes):
            typ=node.get("type")
            p=node.get("props") or {}
            if typ not in ("image","document_header"):
                continue
            if typ == "document_header" and not p.get("show_logo",True):
                continue
            key=_embedded_image_fingerprint(p.get("file"))
            if key:
                sources[key].append(str(node["id"]))
    if not sources:
        return
    matches=defaultdict(list)
    for entry in page.get_image_info(hashes=True):
        key=entry.get("width"),entry.get("height"),entry.get("digest")
        if key in sources:
            matches[key].append(entry["bbox"])
    for key,identifiers in sources.items():
        bboxes=matches.get(key,[])
        if len(identifiers)==1 and len(bboxes)==1:
            x0,y0,x1,y1=bboxes[0]
            r=QRectF(x0,y0,x1-x0,y1-y0)
            if r.isValid():
                yield identifiers[0],r


def _offset(value, delta):
    """Formeln beibehalten, nur den bewusst verschobenen Punktabstand ergänzen."""
    if abs(delta) < .001:
        return value
    if isinstance(value, (int, float)):
        return round(float(value) + delta, 3)
    if value in ("", None):
        return round(delta, 3)
    return f"({value}) + ({delta:.3f})"


class _Outline(QTreeWidget):
    """Nur den tatsächlichen Modellbaum ändern; kein internes Qt-Umsortieren."""
    move_requested = Signal(str, str, object, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("reportlabNativeOutline")
        self.setHeaderHidden(True)
        self.setColumnCount(1)
        self.setRootIsDecorated(True)
        self.setAlternatingRowColors(True)
        self.setUniformRowHeights(True)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

    def startDrag(self, supported_actions):
        source = self.currentItem()
        self._dragged_id = source.data(0, _ID) if source else None
        if not self._dragged_id:
            return
        try:
            drag = QDrag(self)
            drag.setMimeData(self.model().mimeData([self.currentIndex()]))
            # Anders als QAbstractItemView.startDrag() entfernt dieser Pfad
            # beim akzeptierten Move keine Zeile aus einem frisch aufgebauten
            # Qt-Baum. Ausschließlich NativeModel.move() ändert die Struktur.
            drag.exec(Qt.DropAction.MoveAction)
        finally:
            self._dragged_id = None

    def dropEvent(self, event):
        target = self.itemAt(event.position().toPoint())
        if event.source() is not self or target is None:
            event.ignore()
            return
        sid = getattr(self, "_dragged_id", None)
        if not sid or sid == target.data(0, _ID):
            event.ignore()
            return
        mode = self.dropIndicatorPosition()
        target_id = target.data(0, _ID)
        if not target_id:
            zone, parent_id, index = target.data(0, _ZONE), None, target.childCount()
        elif (mode == QAbstractItemView.DropIndicatorPosition.OnItem
              and target.data(0, _CATEGORY) == "container"):
            zone, parent_id, index = target.data(0, _ZONE), target_id, target.childCount()
        else:
            ancestor = target.parent()
            if ancestor is None:
                event.ignore()
                return
            zone = target.data(0, _ZONE)
            parent_id = ancestor.data(0, _ID) or None
            index = ancestor.indexOfChild(target)
            if mode != QAbstractItemView.DropIndicatorPosition.AboveItem:
                index += 1
        self.move_requested.emit(str(sid), str(zone), parent_id, index)
        # Native model changed its own tree on success; don't ask Qt to mutate
        # its internal model, which would otherwise duplicate/remove the node.
        event.acceptProposedAction()


class _PageView(QGraphicsView):
    page_clicked = Signal(QPointF)
    page_double_clicked = Signal(QPointF)
    page_dragged = Signal(QPointF, QPointF)
    drag_progress = Signal(QPointF,QPointF,object)
    drag_cancelled = Signal()
    edge_page = Signal(int)
    page_hovered = Signal(QPointF)
    zoom_requested = Signal(int)
    viewport_resized = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("reportlabNativePdfView")
        self.setScene(QGraphicsScene(self))
        self.setBackgroundBrush(QBrush(Qt.BrushStyle.NoBrush))
        self.viewport().setAutoFillBackground(False)
        self.setRenderHints(self.renderHints() | QPainter.RenderHint.SmoothPixmapTransform)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self._pressed = None
        self._drag_active=False
        self._press_view = None

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.viewport_resized.emit()

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            if event.angleDelta().y():
                self.zoom_requested.emit(1 if event.angleDelta().y() > 0 else -1)
            event.accept()
        else:
            delta=event.angleDelta().y() or event.pixelDelta().y()
            bar=self.verticalScrollBar()
            if delta and ((delta<0 and bar.value()>=bar.maximum()) or
                          (delta>0 and bar.value()<=bar.minimum())):
                self.edge_page.emit(1 if delta<0 else -1)
                event.accept()
            else:
                super().wheelEvent(event)

    def mouseMoveEvent(self, event):
        if not event.buttons():
            self.page_hovered.emit(self.mapToScene(event.position().toPoint()))
        elif self._pressed is not None and (event.position().toPoint()-self._press_view).manhattanLength()>=7:
            self._drag_active=True
            self.drag_progress.emit(self._pressed,self.mapToScene(event.position().toPoint()),event.position().toPoint())
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self.page_hovered.emit(QPointF(-10000, -10000))
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_active=False
            self._press_view = event.position().toPoint()
            self._pressed = self.mapToScene(self._press_view)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._pressed is not None:
            real = event.position().toPoint()
            end = self.mapToScene(real)
            start, self._pressed = self._pressed, None
            if self._drag_active or (real - self._press_view).manhattanLength() >= 7:
                self.page_dragged.emit(start, end)
            else:
                self.page_clicked.emit(start)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self,event):
        if event.key()==Qt.Key.Key_Escape and self._pressed is not None:
            self._pressed=None
            self._drag_active=False
            self.drag_cancelled.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = None
            self.page_double_clicked.emit(self.mapToScene(event.position().toPoint()))
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class NativeCanvas(QWidget):
    """Dokumentbaum, direkter Texteditor und echte ReportLab-PDF-Seiten."""

    preview_status = Signal(str)
    host_field_requested = Signal(str)
    host_action_requested = Signal(str)
    element_data_requested = Signal(str)

    def __init__(self, model, parent=None):
        super().__init__(parent)
        self.model = model
        self.setObjectName("reportlabNativeCanvas")
        self._pdf = None
        self._preview_spec = {}
        self._preview_stale = True
        self._current_page = 0
        self._page_pixmap = None
        self._hit_cache = {}
        self._layout_records = []
        self._drag_context = None
        self._drag_items = []
        self._drag_edge_direction=0
        self._drag_point=None
        self._drag_edge_timer=QTimer(self)
        self._drag_edge_timer.setInterval(650)
        self._drag_edge_timer.timeout.connect(self._drag_edge_page)
        self._selection_rects = []
        self._fit = True
        self._syncing = False
        self._inline_editor = None
        self._inline_edit = None
        self._inline_appearance = None
        self._inline_background = "#ffffff"
        self._inline_variables = []
        self._inline_cell = None
        self._table_id = None
        self._resize_hit = None
        self._saved_expanded = set()
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(180)
        self._preview_timer.timeout.connect(self.refresh_preview)

        # Baum und Papier können unabhängig voneinander angepasst werden.
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.splitter.setChildrenCollapsible(False)
        outer.addWidget(self.splitter, 1)
        self.outline_panel = QFrame(self.splitter)
        self.outline_panel.setObjectName("reportlabNativeStructure")
        sidebar = QVBoxLayout(self.outline_panel)
        sidebar.setContentsMargins(8, 8, 8, 8)
        sidebar.setSpacing(8)
        heading = QHBoxLayout()
        heading.addWidget(QLabel("Dokumentstruktur"), 1)
        self._duplicate = self._tool("copy", "Element duplizieren", self._duplicate_selection)
        self._delete = self._tool("trash", "Element entfernen", self._delete_selection)
        heading.addWidget(self._duplicate)
        heading.addWidget(self._delete)
        sidebar.addLayout(heading)
        self.tree = _Outline()
        self.tree.setMinimumWidth(190)
        sidebar.addWidget(self.tree, 1)

        self.preview_panel = QFrame(self.splitter)
        self.preview_panel.setObjectName("reportlabNativePreview")
        preview_layout = QVBoxLayout(self.preview_panel)
        preview_layout.setContentsMargins(8, 8, 8, 8)
        preview_layout.setSpacing(8)
        preview_bar = QHBoxLayout()
        preview_bar.setSpacing(4)
        self.preview_label = QLabel("Vorschau")
        preview_bar.addWidget(self.preview_label)
        preview_bar.addStretch()
        self.prev_button = QPushButton("‹")
        self.prev_button.setProperty("class", "secondary")
        self.prev_button.setToolTip("Vorherige Seite")
        self.prev_button.setMinimumWidth(28)
        self.prev_button.clicked.connect(self.previous_page)
        preview_bar.addWidget(self.prev_button)
        self.page_spin = QSpinBox()
        self.page_spin.setRange(1, 1)
        self.page_spin.setFixedWidth(64)
        self.page_spin.setToolTip("Zur Seite springen")
        self.page_spin.valueChanged.connect(lambda value: self.go_to_page(value-1))
        preview_bar.addWidget(self.page_spin)
        self.pages_label = QLabel("/ 0")
        preview_bar.addWidget(self.pages_label)
        self.next_button = QPushButton("›")
        self.next_button.setProperty("class", "secondary")
        self.next_button.setToolTip("Nächste Seite")
        self.next_button.setMinimumWidth(28)
        self.next_button.clicked.connect(self.next_page)
        preview_bar.addWidget(self.next_button)
        preview_bar.addSpacing(8)
        preview_bar.addWidget(self._tool("zoomout", "Verkleinern", self.zoom_out))
        preview_bar.addWidget(self._tool("zoomin", "Vergrößern", self.zoom_in))
        preview_bar.addWidget(self._tool("fullscreen", "Ganze Seite", self.fit_page))
        preview_bar.addWidget(self._tool("refresh", "PDF-Vorschau aktualisieren", self.refresh_preview))
        preview_layout.addLayout(preview_bar)
        self.view = _PageView()
        self.scene = self.view.scene()
        self.table_plus = QToolButton(self.view.viewport())
        self.table_plus.setObjectName("reportlabNativeTablePlus")
        self.table_plus.setText("+")
        self.table_plus.setStyleSheet('QToolButton { background: #216e46; color: white; border: 1px solid #34865b; border-radius: 4px; padding: 0px; font-size: 19px; font-weight: 700; } QToolButton:hover { background: #2e8a58; }')
        self.table_plus.setToolTip("Zeile / Position bearbeiten")
        self.table_plus.setAccessibleName("Zeile / Position bearbeiten")
        self.table_plus.setFixedSize(28, 28)
        self.table_plus.clicked.connect(self._edit_table_hover)
        self.table_plus.hide()
        preview_layout.addWidget(self.view, 1)
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        preview_layout.addWidget(self.status_label)
        self.splitter.addWidget(self.outline_panel)
        self.splitter.addWidget(self.preview_panel)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([280, 820])

        self.tree.currentItemChanged.connect(self._tree_selected)
        self.tree.itemDoubleClicked.connect(lambda *_: self._focus_inline())
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.move_requested.connect(self._move)
        self.model.changed.connect(self._model_changed)
        self.model.selection_changed.connect(self._selection_changed)
        self.view.page_clicked.connect(self._select_at)
        self.view.page_double_clicked.connect(self._select_at_and_edit)
        self.view.page_dragged.connect(self._drag_on_page)
        self.view.drag_progress.connect(self._drag_progress)
        self.view.drag_cancelled.connect(self._cancel_drag)
        self.view.edge_page.connect(self._wheel_page)
        self.view.page_hovered.connect(self._hover_page)
        self.view.zoom_requested.connect(lambda direction: self.zoom_in() if direction > 0 else self.zoom_out())
        self.view.viewport_resized.connect(self._fit_if_needed)
        self.view.horizontalScrollBar().valueChanged.connect(lambda *_: self._position_inline())
        self.view.verticalScrollBar().valueChanged.connect(lambda *_: self._position_inline())
        self._rebuild_tree()
        self._selection_changed(self.model.selected_id)
        self._navigation_state()
        # Erst nach dem ersten Aufbau des Fensters rendern.
        self._schedule_preview()

    @staticmethod
    def _tool(icon, tooltip, slot):
        button = QToolButton()
        button.setIcon(svg_icon(icon))
        button.setToolTip(tooltip)
        button.setAccessibleName(tooltip)
        button.setProperty("class", "secondary")
        button.clicked.connect(slot)
        return button

    def _catalog(self):
        session = self.model.session
        return session.registry() if callable(getattr(session, "registry", None)) else registry(self.model.spec.get("styles"))

    def _notify(self, message):
        self.status_label.setText(str(message))
        self.preview_status.emit(str(message))

    def _rebuild_tree(self):
        if self._syncing:
            return
        self._syncing = True
        try:
            expanded = set()
            def remember(item):
                if item.isExpanded():
                    expanded.add(item.data(0, _ID) or f"zone:{item.data(0, _ZONE)}")
                for i in range(item.childCount()):
                    remember(item.child(i))
            for i in range(self.tree.topLevelItemCount()):
                remember(self.tree.topLevelItem(i))
            initial = self.tree.topLevelItemCount() == 0
            self.tree.clear()
            specs = self._catalog()
            names = {e["type"]: e for e in specs.get("elements", [])}
            decorations = {e["type"]: e for e in specs.get("decorations", [])}
            self._items = {}
            def add(parent, node, zone, in_story=False):
                ident = str(node.get("id") or "")
                definition = (names if zone == "story" or in_story else decorations).get(node.get("type"), {})
                typ = "Klausel" if _clause(node) else definition.get("label", node.get("type", "Element"))
                desc = _description(node)
                text = f"{typ} · {desc}" if desc else typ
                item = QTreeWidgetItem(parent, [text[:150]])
                item.setData(0, _ID, ident)
                item.setData(0, _ZONE, zone)
                item.setToolTip(0, text)
                flags = item.flags() | Qt.ItemFlag.ItemIsDragEnabled
                can_nest = definition.get("children") not in (None, "none") and not _clause(node)
                if can_nest:
                    flags |= Qt.ItemFlag.ItemIsDropEnabled
                    item.setData(0, _CATEGORY, "container")
                else:
                    flags &= ~Qt.ItemFlag.ItemIsDropEnabled
                item.setFlags(flags)
                if ident:
                    self._items[ident] = item
                # Verwaltete Klauseln bleiben atomar; Titel/Text werden
                # direkt als zusammengehörige Felder bearbeitet.
                if not _clause(node):
                    for child in node.get("children") or []:
                        add(item, child, zone, in_story or node.get("type") == "word_band")
                item.setExpanded(ident in expanded)
            for zone, nodes in _zones(self.model.spec):
                root = QTreeWidgetItem(self.tree, [_ZONES[zone]])
                root.setFlags((root.flags() | Qt.ItemFlag.ItemIsDropEnabled) & ~Qt.ItemFlag.ItemIsDragEnabled)
                root.setData(0, _ZONE, zone)
                font = root.font(0)
                font.setBold(True)
                root.setFont(0, font)
                for node in nodes:
                    add(root, node, zone)
                root.setExpanded(initial and (zone == "story" or bool(nodes)) or f"zone:{zone}" in expanded)
            item = self._items.get(self.model.selected_id)
            if item is not None:
                self.tree.setCurrentItem(item)
            else:
                self.tree.setCurrentItem(None)
        finally:
            self._syncing = False

    def _model_changed(self):
        self._schedule_preview()
        self._rebuild_tree()
        self._selection_changed(self.model.selected_id)

    def _tree_selected(self, item, _previous):
        if not self._syncing:
            ident = str(item.data(0, _ID) or "") if item is not None else ""
            if self.commit_pending():
                self.model.select(ident)
            else:
                self._selection_changed(self.model.selected_id)

    def _selection_changed(self, ident):
        syncing = self._syncing
        self._syncing = True
        try:
            item = self._items.get(ident)
            if item is not None:
                self.tree.setCurrentItem(item)
                ancestor = item.parent()
                while ancestor is not None:
                    ancestor.setExpanded(True)
                    ancestor = ancestor.parent()
                self.tree.scrollToItem(item)
            elif self.tree.currentItem() and self.tree.currentItem().data(0, _ID):
                self.tree.setCurrentItem(None)
            self._duplicate.setEnabled(bool(item))
            self._delete.setEnabled(bool(item))
            self._highlight_selection()
        finally:
            self._syncing = syncing

    def _host_keys(self, ident, slot):
        host = self.model.session.host or {}
        mapping = (host.get("contractBindings") or {}).get(ident) or {}
        records = {r.get("key"): r for r in host.get("contractFields") or []
                   if isinstance(r, dict) and r.get("key")}
        node = self.model.node(ident) or {}
        value = str((node.get("props") or {}).get(slot) or "")
        keys = list(mapping.get(slot) or [])
        keys += re.findall(r"\{\{\s*custom\.vertrag\.([a-z_]+)\s*\}\}", value)
        return [(key, records[key].get("label") or key) for key in dict.fromkeys(keys) if key in records]

    def _document_keys(self,ident,slot):
        host=self.model.session.host or {}
        mapping=(host.get("documentBindings") or {}).get(ident) or {}
        fields={field.get("key"):field for field in host.get("documentFields") or []
                if isinstance(field,dict)}
        return [(key,fields[key].get("label") or key) for key in mapping.get(slot) or [] if key in fields]

    def _route_document_fields(self,keys,point):
        if len(keys)==1:
            self.host_action_requested.emit("document-field:"+str(keys[0][0]))
        elif keys:
            menu=QMenu(self.view)
            for key,label in keys:
                menu.addAction(str(label),lambda checked=False,k=key:self.host_action_requested.emit("document-field:"+str(k)))
            menu.exec(self.view.viewport().mapToGlobal(self.view.mapFromScene(point)))

    def _route_fields(self, keys, point):
        if len(keys) == 1:
            self.host_field_requested.emit(str(keys[0][0]))
        elif keys:
            menu = QMenu(self.view)
            for key, label in keys:
                menu.addAction(str(label), lambda checked=False, k=key: self.host_field_requested.emit(str(k)))
            menu.exec(self.view.viewport().mapToGlobal(self.view.mapFromScene(point)))

    def _focus_inline(self):
        ident = self.model.selected_id
        hit = next((r for i, r in self._hits() if i == ident), None)
        if hit is not None and not self._preview_stale:
            self._start_inline(ident, hit, hit.center())
        elif ident:
            self.element_data_requested.emit(ident)

    @staticmethod
    def _plain_markup(value):
        return html.unescape(re.sub(r"<[^>]*>", "", re.sub(r"<br\s*/?>", "\n", value, flags=re.I)))

    @staticmethod
    def _rewrite_markup(original, new):
        # Keep original tags in place, applying a text diff to their content.
        # Untouched spans retain styling and unchanged values remain byte-exact.
        from difflib import SequenceMatcher
        plain = NativeCanvas._plain_markup(original)
        if plain == new:
            return original
        if not re.search(r"<[^>]+>", original):
            return html.escape(new).replace("\n", "<br/>")
        tokens = re.split(r"(<[^>]+>)", original)
        text_slots = []
        for i, token in enumerate(tokens):
            if token and not token.startswith("<"):
                text_slots.extend((i, j) for j in range(len(html.unescape(token))))
            elif re.fullmatch(r"<br\s*/?>", token, flags=re.I):
                text_slots.append((i, 0))
        edits = {i: [] for i, token in enumerate(tokens) if token and not token.startswith("<")}
        keep_breaks = set()
        for op, a, b, x, y in SequenceMatcher(None, plain, new, autojunk=False).get_opcodes():
            if op == "equal":
                for n, char in zip(range(a,b), new[x:y]):
                    i, _ = text_slots[n]
                    if i in edits:
                        edits[i].append(char)
                    else:
                        keep_breaks.add(i)
            elif op in ("replace", "insert"):
                near = [i for i, _ in text_slots[a:b] if i in edits]
                if not near:
                    near = [i for i, _ in text_slots[a:] if i in edits] or [i for i, _ in text_slots[:a] if i in edits][-1:]
                if not near:
                    return html.escape(new).replace("\n", "<br/>")
                edits[near[0]].append(new[x:y])
        for i in edits:
            tokens[i] = html.escape("".join(edits[i])).replace("\n", "<br/>")
        for i, token in enumerate(tokens):
            if re.fullmatch(r"<br\s*/?>", token, flags=re.I) and i not in keep_breaks:
                tokens[i] = ""
        return "".join(tokens)

    def _inline_pdf_style(self,rect):
        """Actual PDF span style in the selection, independent of application theme."""
        page=self._pdf[self._current_page]
        spans=[]
        for block in page.get_text("dict").get("blocks",[]):
            for line in block.get("lines",[]):
                for span in line.get("spans",[]):
                    x0,y0,x1,y1=span["bbox"]
                    r=QRectF(x0,y0,x1-x0,y1-y0)
                    intersection=r.intersected(rect)
                    if intersection.isValid():
                        spans.append((intersection.width()*intersection.height(),span))
        span=max(spans,key=lambda pair:pair[0],default=(0,{}))[1]
        name=str(span.get("font","Helvetica")).split("+")[-1]
        if "helvetica" in name.lower():
            name="Arial"
        elif "times" in name.lower():
            name="Times New Roman"
        elif "courier" in name.lower():
            name="Courier New"
        else:
            name=re.sub(r"[-,](?:Bold|Italic|Oblique|Regular|Roman).*$","",name,flags=re.I)
        flags=int(span.get("flags",0))
        color="#%06x"%(int(span.get("color",0))&0xffffff)
        return name,float(span.get("size",max(8,rect.height()*.8))),bool(flags&16),bool(flags&2),color

    def _variable_display(self,original):
        """Keep variables as immutable, human-readable spans in a mixed text edit."""
        plain=self._plain_markup(original)
        replacements=[]
        labels={"kunde":"Kunde","firma":"Firma","beleg":"Dokument","custom":"Eigene Angaben",
                "position":"Position","vertrag":"Vertrag"}
        def replace(m):
            token=m.group(0)
            key=m.group(1).strip()
            parts=key.split(".")
            label=" · ".join(labels.get(part,part.replace("_"," ").capitalize()) for part in parts)
            display="["+label+"]"
            try:
                from ..vendor.sortware_bindings import bind_text
                context=self.model.session.field_context().get("preview") or {}
                resolved=str(bind_text(token,context))
                if resolved and resolved!=token and "{{" not in resolved and resolved not in plain:
                    display=self._plain_markup(resolved)
            except (TypeError,ValueError,KeyError):
                pass
            # Distinct variable identifiers may share a value; retain readable
            # labels in that case instead of conflating their identities.
            if any(d==display and t!=token for d,t in replacements):
                display="["+label+"]"
            replacements.append((display,token))
            return display
        return re.sub(r"\{\{\s*([^{}]+?)\s*\}\}",replace,plain),replacements

    def _start_inline(self, ident, rect, point):
        node = self.model.node(ident) or {}
        props = node.get("props") or {}
        typ = node.get("type")
        slot = "text"
        if _clause(node):
            # Identify the actual heading, not the first hit on a continuation page.
            heading=next((c for c in node.get("children") or [] if c.get("type")=="heading"),{})
            title=_search_prefix((heading.get("props") or {}).get("text") or "")
            title_match=False
            if title:
                for r in self._pdf[self._current_page].search_for(title):
                    if QRectF(r.x0,r.y0,r.width,r.height).intersects(rect):
                        title_match=True
                        break
            slot = "vertragKlauselTitel" if title_match else "vertragKlauselText"
        elif typ == "signature_block":
            # The whole block selects as one object, but each visible label
            # can be edited directly at its own real glyph rectangle.
            found_slot=None
            for key in ("title","label1","label2","label3","label4","dateLabel"):
                value=str(props.get(key) or "")
                if not value:
                    continue
                for item in self._pdf[self._current_page].search_for(self._plain_markup(value)):
                    rr=QRectF(item.x0,item.y0,item.width,item.height)
                    if rr.adjusted(-2,-2,2,2).contains(point):
                        slot,rect=key,rr
                        found_slot=key
                        break
                if found_slot:
                    break
            if not found_slot:
                self.element_data_requested.emit(ident)
                return
        elif typ not in ("paragraph", "heading", "preformatted", "text", "page_number"):
            if typ == "table":
                self._edit_table(ident)
            else:
                slots=(self.model.session.host or {}).get("documentBindings",{}).get(ident,{})
                doc_keys=[record for k in slots for record in self._document_keys(ident,k)]
                if doc_keys:
                    self._route_document_fields(list(dict.fromkeys(doc_keys)),point)
                    return
                keys = [k for k in (self.model.session.host or {}).get("contractBindings", {}).get(ident, {})]
                linked = [record for k in keys for record in self._host_keys(ident,k)]
                if linked:
                    self._route_fields(list(dict.fromkeys(linked)),point)
                else:
                    self.element_data_requested.emit(ident)
            return
        document_keys=self._document_keys(ident,slot)
        if document_keys:
            self._route_document_fields(document_keys,point)
            return
        keys = self._host_keys(ident, slot)
        if keys:
            self._route_fields(keys, point)
            return
        original = str(props.get(slot) or "")
        # Keep the generated § number painted by the original PDF; edit only
        # the title glyph rectangle (rather than a second detached title field).
        if slot=="vertragKlauselTitel" and original:
            matches=self._pdf[self._current_page].search_for(self._plain_markup(original))
            for r in matches:
                glyphs=QRectF(r.x0,r.y0,r.width,r.height)
                if glyphs.intersects(rect):
                    rect=glyphs
                    break
        elif slot=="vertragKlauselText" and original and "{{" not in original:
            literal=_text(original)
            if literal:
                lines=self._pdf[self._current_page].search_for(literal)
                if lines and QRectF(lines[0].x0,lines[0].y0,lines[0].width,lines[0].height).intersects(rect):
                    for r in lines:
                        actual=QRectF(r.x0,r.y0,r.width,r.height)
                        if actual.top()-rect.bottom()>max(12,actual.height()*2):
                            break
                        rect=rect.united(actual)
        self._open_text_editor(ident,slot,original,rect,point,typ)

    def _edit_cell(self,ident,cell,rect,point):
        node=self.model.node(ident) or {}
        props=node.get("props") or {}
        row=cell.get("source_row",cell.get("row"))
        col=cell.get("column")
        try:
            row,col=int(row),int(col)
        except (ValueError,TypeError):
            return
        slot=f"data:{row}:{col}"
        keys=self._document_keys(ident,slot)
        if keys:
            self._route_document_fields(keys,point)
            return
        keys=self._host_keys(ident,slot)
        if keys:
            self._route_fields(keys,point)
            return
        source=props.get("sortwareRows") or props.get("wordPositionTable")
        if source:
            self._edit_table(ident)
            return
        rows=props.get("data") or []
        if not (0<=row<len(rows) and isinstance(rows[row],list) and 0<=col<len(rows[row])):
            return
        original=rows[row][col]
        if isinstance(original,dict):
            refs=cell.get("child_ids") or original.get("nodes") or []
            valid=[str(ref) for ref in refs if (self.model.node(str(ref)) or {}).get("type") in ("paragraph","heading","text","preformatted")]
            for child_id in valid:
                keys=self._document_keys(child_id,"text")
                if keys:
                    self._route_document_fields(keys,point)
                    return
            if len(valid)==1:
                self._start_inline(valid[0],rect,point)
            elif valid:
                self.element_data_requested.emit(ident)
            return
        if original is not None and not isinstance(original,(str,int,float)):
            return
        # The exact rendered cell bounds are available, even for an empty
        # cell. Respect ReportLab padding and use the actual glyph height for
        # the edited row where a unique literal can be located.
        r=QRectF(rect).adjusted(3,2,-3,-2)
        value=str(original if original is not None else "")
        if value:
            for literal in self._pdf[self._current_page].search_for(self._plain_markup(value)):
                found=QRectF(literal.x0,literal.y0,literal.width,literal.height)
                if rect.contains(found.center()):
                    # Give the native editor the available width inside its
                    # own cell so typing never covers adjacent columns.
                    r=QRectF(found.x(),found.y(),max(1,rect.right()-found.x()-3),found.height())
                    break
        if not r.isValid():
            r=QRectF(rect)
        self._inline_cell=(ident,row,col,original)
        self._open_text_editor(ident,slot,value,r,point,"table")

    def _inline_cell_background(self, rect):
        """Dominante tatsächliche Zell-Hintergrundfarbe aus dem kleinen PDF-Ausschnitt."""
        try:
            page = self._pdf[self._current_page]
            clip = pymupdf.Rect(rect.left(), rect.top(), rect.right(), rect.bottom()) & page.rect
            if clip.is_empty:
                return "#ffffff"
            # Auf eine geringe Auflösung begrenzen; auch breite Tabellen
            # dürfen beim ersten Tastendruck nicht das komplette PDF kopieren.
            scale = min(1.0, 400 / max(clip.width, clip.height, 1))
            pix = page.get_pixmap(matrix=pymupdf.Matrix(scale,scale),
                                  clip=clip, colorspace=pymupdf.csRGB, alpha=False)
            raw = pix.samples
            if not raw:
                return "#ffffff"
            modes = Counter(zip(raw[0::3],raw[1::3],raw[2::3]))
            (r,g,b),count = modes.most_common(1)[0]
            if count >= pix.width*pix.height*.35:
                return QColor(r,g,b).name()
        except (RuntimeError, ValueError, TypeError, IndexError):
            pass
        return "#ffffff"

    def _open_text_editor(self,ident,slot,original,rect,point,typ):
        self._inline_appearance=self._inline_pdf_style(rect)
        background = self._inline_cell_background(rect) if typ == "table" else "#ffffff"
        self._inline_background = background
        # Empty coloured cells have no glyph metadata. Keep their future
        # keystrokes readable without changing actual document style.
        if typ == "table" and not original and QColor(background).lightness() < 100:
            self._inline_appearance = (*self._inline_appearance[:4], "#ffffff")
        plain=original if typ in ("text","page_number","preformatted") else self._plain_markup(original)
        self._inline_variables=[]
        if "{{" in original:
            plain,self._inline_variables=self._variable_display(original)
        editor = QPlainTextEdit(self.view.viewport())
        editor.setObjectName("reportlabNativeInPlaceText")
        editor.setAccessibleName("Text im Dokument bearbeiten")
        editor.setFrameShape(QFrame.Shape.NoFrame)
        editor.setStyleSheet("QPlainTextEdit#reportlabNativeInPlaceText { background: "+background+"; color: "+self._inline_appearance[4]+"; border: 0px; border-radius: 0px; padding: 0px; margin: 0px; }")
        editor.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        editor.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        editor.document().setDocumentMargin(0)
        single_line = rect.height()<self._inline_appearance[1]*1.8
        editor.setWordWrapMode(QTextOption.WrapMode.NoWrap if single_line or slot.endswith("Titel") or typ in ("heading","text","page_number") else QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        editor.setPlainText(plain)
        editor.setTabChangesFocus(True)
        editor.installEventFilter(self)
        self._inline_editor = editor
        self._inline_edit = (ident, slot, original, QRectF(rect))
        self._highlight_selection()
        self._position_inline()
        editor.show()
        editor.raise_()
        editor.setFocus()
        # Real caret placement at click location, not select-all on a popup.
        click=self.view.mapFromScene(point)-editor.pos()
        editor.setTextCursor(editor.cursorForPosition(click))

    def _position_inline(self):
        editor = self._inline_editor
        if editor is None or self._inline_edit is None:
            return
        rect = self.view.mapFromScene(self._inline_edit[3]).boundingRect()
        vp = self.view.viewport()
        name,size,bold,italic,color=self._inline_appearance
        font=QFont(name)
        font.setPixelSize(max(1,round(size*self.view.transform().m11())))
        font.setBold(bold)
        font.setItalic(italic)
        editor.setFont(font)
        family=re.sub(r"[^\w .-]","",name)
        sheet=("QPlainTextEdit#reportlabNativeInPlaceText { background: "+self._inline_background+"; color: "+color+
               "; border: 0px; border-radius: 0px; padding: 0px; margin: 0px; min-height: 0px; min-width: 0px; font-family: '"+family+
               "'; font-size: "+str(font.pixelSize())+"px; font-weight: "+("bold" if bold else "normal")+
               "; font-style: "+("italic" if italic else "normal")+"; }")
        if editor.styleSheet()!=sheet:
            editor.setStyleSheet(sheet)
        # Tight page-aligned editor. Even on a fit-to-page preview the
        # document's own glyph size, not app-control min height, sets height.
        metrics=QFontMetrics(font)
        w=min(rect.width()+3,max(1,vp.width()-rect.x()))
        h=min(max(rect.height(),metrics.height()+1),max(1,vp.height()-rect.y()))
        editor.setGeometry(rect.x(),rect.y(),max(1,w),max(1,h))

    def _cancel_inline(self):
        editor, self._inline_editor = self._inline_editor, None
        self._inline_edit = None
        self._inline_appearance = None
        self._inline_background = "#ffffff"
        self._inline_variables=[]
        self._inline_cell=None
        if editor is not None:
            editor.removeEventFilter(self)
            editor.hide()
            editor.deleteLater()
        self._highlight_selection()

    def eventFilter(self, watched, event):
        if watched is self._inline_editor:
            if event.type() == QEvent.Type.KeyPress:
                if event.key() == Qt.Key.Key_Escape:
                    self._cancel_inline()
                    self.view.setFocus()
                    return True
                if event.key() in (Qt.Key.Key_Return,Qt.Key.Key_Enter) and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                    if self.commit_pending():
                        self.view.setFocus()
                    return True
            if event.type() == QEvent.Type.FocusOut:
                self.commit_pending()
        return super().eventFilter(watched,event)

    def commit_pending(self):
        if self._inline_editor is None:
            return True
        ident, slot, original, _ = self._inline_edit
        new = self._inline_editor.toPlainText()
        for display,token in dict.fromkeys(self._inline_variables):
            expected=sum(1 for d,t in self._inline_variables if d==display and t==token)
            if new.count(display)!=expected:
                self._notify("Verknüpfte Variablen bleiben erhalten. Bitte nur den umgebenden Text bearbeiten.")
                return False
            new=new.replace(display,token)
        typ = (self.model.node(ident) or {}).get("type")
        cell=self._inline_cell
        updated = new if typ in ("text","page_number","preformatted") else self._rewrite_markup(original,new)
        self._cancel_inline()
        if updated == original or not self.model.node(ident):
            return True
        try:
            if cell:
                table_id,row,col,initial=cell
                def replace_cell(spec):
                    table=next(n for _,ns in _zones(spec) for n in _walk(ns) if n.get("id")==table_id)
                    data=table["props"]["data"]
                    if data[row][col]!=initial:
                        raise ValueError("Diese Zelle wurde zwischenzeitlich geändert.")
                    data[row][col]=updated
                self.model.edit_document(replace_cell,"Tabellenzelle bearbeiten")
            elif slot.startswith("vertragKlausel"):
                p = self.model.node(ident)["props"]
                self.model.edit_clause(ident, updated if slot.endswith("Titel") else p.get("vertragKlauselTitel",""),
                                       updated if slot.endswith("Text") else p.get("vertragKlauselText",""))
            else:
                self.model.set_prop(slot,updated,ident)
            return True
        except (ValueError, KeyError, TypeError) as exc:
            self._notify(f"Text nicht übernommen: {exc}")
            return False

    def _edit_table(self, ident):
        node = self.model.node(ident) or {}
        props = node.get("props") or {}
        source = "positionen" if props.get("wordPositionTable") else props.get("sortwareRows")
        if source:
            tabs = (self.model.session.host or {}).get("tabs") or []
            if source == "positionen" and "Positionen" in tabs:
                self.host_action_requested.emit("tab:Positionen")
            else:
                self._notify("Datengebundene Tabelle: Daten im zugehörigen Sortware-Formular bearbeiten.")
            return
        self.element_data_requested.emit(ident)

    def _hover_page(self, point):
        if self._preview_stale:
            self.table_plus.hide()
            return
        if self.table_plus.underMouse():
            return
        hit = next(((ident,r) for ident,r in self._hits()
                    if (self.model.node(ident) or {}).get("type") == "table" and r.contains(point)),None)
        if hit is None:
            self.table_plus.hide()
            self._table_id = None
            return
        self._table_id, rect = hit
        corner = self.view.mapFromScene(rect.topRight())
        self.table_plus.move(max(0,min(corner.x()-28,self.view.viewport().width()-28)),max(0,corner.y()))
        self.table_plus.show()
        self.table_plus.raise_()

    def _edit_table_hover(self):
        ident = self._table_id
        if ident and not self._preview_stale and self.commit_pending():
            self.model.select(ident)
            self._edit_table(ident)

    def focus_outline(self):
        self.tree.setFocus()

    def _delete_selection(self):
        self._perform(lambda: self.model.delete(self.model.selected_id))

    def _duplicate_selection(self):
        self._perform(lambda: self.model.duplicate(self.model.selected_id))

    def _perform(self, callback):
        try:
            callback()
        except (ValueError, TypeError, KeyError) as exc:
            self._notify(str(exc))

    def _move(self, ident, zone, parent_id, index):
        self._perform(lambda: self.model.move(ident, zone, parent_id, index))

    def _move_by(self, delta):
        ident = self.model.selected_id
        location = self.model.location(ident)
        if location is None:
            return
        zone, parent_id, index = location
        # Modell nimmt Einfügeslot vor Entfernung, daher für einen Schritt
        # nach unten zwei Slots weiter.
        self._move(ident, zone, parent_id, max(0, index + (-1 if delta < 0 else 2)))

    def _context_menu(self, pos):
        item = self.tree.itemAt(pos)
        if item is None or not item.data(0, _ID):
            return
        ident = str(item.data(0, _ID))
        if not self.commit_pending():
            return
        self.model.select(ident)
        menu = QMenu(self.tree)
        menu.addAction("Nach oben verschieben", lambda: self._move_by(-1))
        menu.addAction("Nach unten verschieben", lambda: self._move_by(1))
        menu.addSeparator()
        menu.addAction("Duplizieren", self._duplicate_selection)
        menu.addAction("Entfernen", self._delete_selection)
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _schedule_preview(self):
        self._preview_stale = True
        self.table_plus.hide()
        self._highlight_selection()
        self._notify("PDF-Vorschau wird aktualisiert …")
        self._preview_timer.start()

    def refresh_preview(self):
        """PDF neu aus derselben Spezifikation erzeugen, ohne temporäre Dateien."""
        if not self.commit_pending():
            return False
        self._preview_timer.stop()
        self._preview_stale = True
        self._highlight_selection()
        try:
            render_bound = getattr(self.model.session, "render_bound_preview", None)
            if callable(render_bound):
                payload, records, checked_spec = render_bound(self.model.spec)
            else:
                render_preview=getattr(self.model.session,"render_preview",None)
                if callable(render_preview):
                    payload,records=render_preview(self.model.spec)
                else:
                    payload,records=self.model.render_pdf(),[]
                checked_spec = self.model.session.preview_spec(self.model.spec)
            pdf = pymupdf.open(stream=payload, filetype="pdf")
            if pdf.needs_pass:
                build = self.model.spec.get("build") or {}
                if not pdf.authenticate(str(build.get("user_password") or build.get("owner_password") or "")):
                    pdf.close()
                    raise ValueError("Für dieses PDF ist ein gültiges Passwort erforderlich.")
            if not pdf.page_count:
                pdf.close()
                raise ValueError("Das Dokument enthält noch keine PDF-Seite.")
        except Exception as exc:
            # Letzte funktionierende PDF nicht als aktuelle Ausgabe ausgeben.
            self._notify(f"Vorschau nicht aktualisiert: {exc}")
            return False
        previous = self._pdf
        self._pdf = pdf
        self._preview_spec = checked_spec
        self._layout_records = records or []
        self._hit_cache.clear()
        if previous is not None:
            previous.close()
        self._current_page = min(self._current_page, pdf.page_count-1)
        self._preview_stale = False
        try:
            self._render_page()
        except Exception as exc:
            self._preview_stale = True
            self._notify(f"PDF-Seite konnte nicht angezeigt werden: {exc}")
            return False
        self._notify(f"ReportLab-PDF · {pdf.page_count} {'Seite' if pdf.page_count == 1 else 'Seiten'}")
        return True

    @property
    def page_count(self):
        return self._pdf.page_count if self._pdf is not None else 0

    @property
    def current_page(self):
        return self._current_page

    def _render_page(self):
        if self._pdf is None:
            return
        page = self._pdf[self._current_page]
        # Hohe DPI für Zoom; Speicherbudget pro Seite begrenzen.
        ratio = max(1.0, self.devicePixelRatioF())
        resolution = min(3.0 * ratio, 4000 / max(page.rect.width, page.rect.height))
        pix = page.get_pixmap(matrix=pymupdf.Matrix(resolution, resolution), alpha=False)
        image = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888).copy()
        self.table_plus.hide()
        self.scene.clear()
        self._drag_items=[]
        self._selection_rects = []
        self._page_pixmap = self.scene.addPixmap(QPixmap.fromImage(image))
        self._page_pixmap.setScale(1.0 / resolution)
        # QGraphicsPixmapItem zeichnet sonst trotz View-RenderHint mit Fast-
        # Transformation; die PDF-Schrift bleibt beim Einpassen zu pixelig.
        self._page_pixmap.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self._page_pixmap.setZValue(0)
        self.scene.setSceneRect(-10, -10, page.rect.width + 20, page.rect.height + 20)
        self._fit_if_needed()
        self._navigation_state()
        self._highlight_selection()

    def _navigation_state(self):
        count = self.page_count
        self.page_spin.blockSignals(True)
        self.page_spin.setRange(1, max(1, count))
        self.page_spin.setValue(self._current_page + 1)
        self.page_spin.blockSignals(False)
        self.page_spin.setEnabled(bool(count))
        self.pages_label.setText(f"/ {count}")
        self.prev_button.setEnabled(count > 0 and self._current_page > 0)
        self.next_button.setEnabled(count > 0 and self._current_page < count-1)

    def go_to_page(self, index):
        if not self.page_count:
            return
        index = max(0, min(int(index), self.page_count-1))
        if self._current_page == index or not self.commit_pending():
            return
        self._current_page = index
        try:
            self._render_page()
        except Exception as exc:
            self._notify(f"PDF-Seite konnte nicht angezeigt werden: {exc}")

    def _wheel_page(self,direction):
        previous=self._current_page
        self.go_to_page(previous+direction)
        if previous!=self._current_page:
            bar=self.view.verticalScrollBar()
            bar.setValue(bar.minimum() if direction>0 else bar.maximum())

    def next_page(self):
        self.go_to_page(self._current_page+1)

    def previous_page(self):
        self.go_to_page(self._current_page-1)

    def fit_page(self):
        self._fit = True
        self._fit_if_needed()

    def _fit_if_needed(self):
        if self._fit and self._page_pixmap is not None:
            self.view.fitInView(self.scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
        self._position_inline()

    def _zoom(self, factor):
        if not self.page_count:
            return
        scale = self.view.transform().m11()
        target = min(5.0, max(.15, scale*factor))
        if scale:
            self._fit = False
            self.view.scale(target/scale, target/scale)
            self._position_inline()

    def zoom_in(self):
        self._zoom(1.20)

    def zoom_out(self):
        self._zoom(1/1.20)

    @staticmethod
    def _record_rect(record):
        x0,y0,x1,y1=record["rect"]
        return QRectF(x0,y0,x1-x0,y1-y0).normalized()

    def _geometry(self):
        results=[]
        for record in self._layout_records:
            if record.get("page") != self._current_page:
                continue
            ident=str(record.get("id",""))
            if not self.model.node(ident):
                continue
            try:
                rect=self._record_rect(record)
            except (TypeError,ValueError,KeyError):
                continue
            if rect.isValid():
                results.append((ident,rect,record))
        return results

    def _table_cell_at(self,point):
        if self._preview_stale:
            return None
        for ident,rect,record in self._geometry():
            if (self.model.node(ident) or {}).get("type")!="table" or not rect.contains(point):
                continue
            for cell in record.get("cells") or []:
                try:
                    rr=self._record_rect(cell)
                except (TypeError,ValueError,KeyError):
                    continue
                if rr.contains(point):
                    return ident,cell,rr
        return None

    def _managed_parent(self,ident):
        # Managed contract clauses and signatures are semantic atomic blocks.
        current=ident
        while current:
            loc=self.model.location(current)
            parent=loc[1] if loc else None
            if parent:
                p=self.model.node(parent) or {}
                if _clause(p) or p.get("type")=="signature_block":
                    return parent
            current=parent
        return ident

    def _top_story(self,ident):
        loc=self.model.location(ident)
        if loc is None or loc[0]!="story":
            return None
        while loc[1]:
            ident=loc[1]
            loc=self.model.location(ident)
            if loc is None:
                return None
        return ident

    def _hits(self):
        if self._pdf is None:
            return []
        idx = self._current_page
        if idx in self._hit_cache:
            return self._hit_cache[idx]
        page = self._pdf[idx]
        spec = self._preview_spec
        candidates = []
        for zone, nodes in _zones(spec):
            if zone == "all" or zone == "story" or (zone == "first" and idx == 0) or (zone == "later" and idx != 0):
                candidates.extend(_text_candidates(nodes))
        tables = []
        for node in _walk(spec.get("story")):
            if node.get("type") != "table":
                continue
            rows = (node.get("props") or {}).get("data") or []
            childnodes = {str(n.get("id")):n for n in _walk(node.get("children"))}
            referenced = set()
            needles = []
            for row in rows:
                if not isinstance(row,list):
                    continue
                for cell in row:
                    if isinstance(cell,str):
                        values=[cell]
                    elif isinstance(cell,dict):
                        values=[]
                        for ref in cell.get("nodes") or ():
                            child=childnodes.get(str(ref))
                            if child:
                                referenced.add(str(ref))
                                values.append((child.get("props") or {}).get("text") or "")
                    else:
                        continue
                    for value in values:
                        for line in re.split(r"<br\s*/?>|\n",str(value),flags=re.I):
                            needle=_search_prefix(line)
                            if needle:
                                needles.append(needle)
            tables.append((str(node.get("id")),needles,referenced))
        counts = Counter(text.casefold() for _ident, text in candidates)
        table_counts = Counter(t.casefold() for _, needles, _ in tables for t in set(needles))

        hits = []
        text_page = page.get_textpage()
        for ident, needle in candidates:
            if counts[needle.casefold()] != 1 or self.model.node(ident) is None:
                continue
            rects = page.search_for(needle, textpage=text_page)
            if len(rects) != 1:
                continue
            r = rects[0]
            node = self.model.node(ident) or {}
            if not _clause(node):
                full = _text((node.get("props") or {}).get("text") or "")
                if full and "{" not in full and full != needle:
                    full_rects = page.search_for(full,textpage=text_page)
                    if full_rects and full_rects[0].intersects(r):
                        # a continuous wrapped paragraph, not a duplicate later on the page
                        group = [full_rects[0]]
                        for line in full_rects[1:]:
                            if line.y0 < group[-1].y0 or line.y0-group[-1].y1 > max(12,line.height*2):
                                break
                            group.append(line)
                        for line in group:
                            r |= line
            hits.append((ident, QRectF(r.x0, r.y0, r.width, r.height)))
        for ident, needles, referenced in tables:
            outside = Counter(t.casefold() for i,t in candidates if i not in referenced)
            if self.model.node(ident) is None:
                continue
            found = []
            for needle in dict.fromkeys(needles):
                if outside[needle.casefold()] or table_counts[needle.casefold()] != 1:
                    continue
                rects = page.search_for(needle, textpage=text_page)
                if len(rects) == 1:
                    found.append(rects[0])
            # Only a confirmed group of cells: no invented page position.
            if len(found) >= 2:
                rect = found[0]
                for r in found[1:]:
                    rect |= r
                hits.append((ident,QRectF(rect.x0,rect.y0,rect.width,rect.height).adjusted(-6,-3,6,3)))
        try:
            hits.extend((ident,rect) for ident,rect in _embedded_image_hits(spec,page,idx)
                        if self.model.node(ident) is not None
                        and not any(i==ident and r.intersects(rect) for i,r in hits))
            hits.extend((ident, rect) for ident, rect in _decoration_hits(
                spec, idx, self.page_count, page.rect.width, page.rect.height) if self.model.node(ident) is not None)
        except (TypeError, ValueError):
            pass
        authoritative=[(ident,r) for ident,r,_ in self._geometry()
                       if (self.model.node(ident) or {}).get("type") in ("table","signature_block","image")]
        if authoritative:
            geometry_ids={ident for ident,_ in authoritative}
            hits=[(i,r) for i,r in hits if i not in geometry_ids]+authoritative
        self._hit_cache[idx] = hits
        return hits

    def _highlight_selection(self):
        for item in self._selection_rects:
            self.scene.removeItem(item)
        self._selection_rects = []
        self._resize_hit = None
        ident = self.model.selected_id
        if not ident or self._pdf is None or self._preview_stale or self._inline_editor is not None:
            return
        # Die Overlay-Markierung ist rein visuell und ändert kein PDF.
        color = self.palette().link().color()
        pen = QPen(color)
        pen.setCosmetic(True)
        pen.setWidthF(1.5)
        fill = QColor(color)
        fill.setAlpha(32)
        recorded=[(i,r) for i,r,_ in self._geometry() if i==ident]
        for node_id, rect in (recorded or self._hits()):
            if node_id == ident:
                overlay = self.scene.addRect(rect.adjusted(-1, -1, 1, 1), pen, QBrush(fill))
                overlay.setZValue(5)
                self._selection_rects.append(overlay)
                node = self.model.node(ident) or {}
                loc = self.model.location(ident)
                if loc and (node.get("type") == "image" or (loc[0] != "story" and node.get("type") == "rect")):
                    factor = max(.15,self.view.transform().m11())
                    size = 8/factor
                    handle = QRectF(rect.right()-size/2,rect.bottom()-size/2,size,size)
                    h = self.scene.addRect(handle,pen,QBrush(color))
                    h.setZValue(6)
                    self._selection_rects.append(h)
                    self._resize_hit = (ident, handle, QRectF(rect))

    def _hit_at(self, point):
        if self._preview_stale:
            return None
        cell=self._table_cell_at(point)
        if cell:
            return cell[0],cell[2]
        geometry=[(self._managed_parent(ident),r) for ident,r,_ in self._geometry() if r.contains(point)]
        # Glyphs remain useful for direct caret placement. Actual rendered
        # rectangles add empty spaces and repeated/ambiguous text.
        eligible = [(ident, rect) for ident, rect in self._hits() if rect.adjusted(-3, -3, 3, 3).contains(point)]
        exact = [(ident, rect) for ident, rect in eligible if rect.contains(point)]
        eligible = exact or geometry or eligible
        # Text über einer Hintergrundform hat Vorrang. Bei benachbarten
        # Zeilen überlappen sich PDF-Fontrechtecke manchmal, daher entscheidet
        # dort der Abstand zur tatsächlichen Zeilenmitte.
        texts = [(ident, rect) for ident, rect in eligible
                 if (self.model.node(ident) or {}).get("type") not in ("rect", "image", "line")]
        if texts:
            return min(texts, key=lambda x: (abs(x[1].center().y()-point.y()),
                                              x[1].width()*x[1].height()))
        return min(eligible, key=lambda x: x[1].width()*x[1].height(), default=None)

    def _select_at(self, point):
        hit = self._hit_at(point)
        if hit and self.commit_pending():
            self.model.select(hit[0])

    def _select_at_and_edit(self, point):
        cell=self._table_cell_at(point)
        if cell and self.commit_pending():
            self.model.select(cell[0])
            self._edit_cell(*cell,point)
            return
        hit = self._hit_at(point)
        if hit and self.commit_pending():
            self.model.select(hit[0])
            self._start_inline(hit[0], hit[1], point)

    def _cancel_drag(self):
        self._drag_edge_timer.stop()
        self._drag_edge_direction=0
        self._drag_context=None
        self._clear_drag_items()

    def _clear_drag_items(self):
        for item in self._drag_items:
            self.scene.removeItem(item)
        self._drag_items=[]

    def _flow_drop_target(self,point,source):
        blocks=[]
        for ident,rect,_ in self._geometry():
            if self._top_story(ident)==ident and ident!=source:
                blocks.append((ident,rect))
        if not blocks:
            blocks=[(i,r) for i,r in self._hits() if self._top_story(i)==i and i!=source]
        if not blocks:
            return None
        ident,rect=min(blocks,key=lambda pair:min(abs(point.y()-pair[1].top()),abs(point.y()-pair[1].bottom())))
        loc=self.model.location(ident)
        after=abs(point.y()-rect.bottom())<abs(point.y()-rect.top())
        return loc[2]+int(after),rect.bottom() if after else rect.top(),rect

    def _drag_progress(self,start,end,view_point):
        if self._preview_stale or self._inline_editor is not None:
            return
        if self._drag_context is None:
            if self._resize_hit and self._resize_hit[1].contains(start):
                return
            hit=self._hit_at(start)
            if not hit:
                return
            ident=self._top_story(hit[0])
            if not ident:
                return
            original=next((r for i,r,_ in self._geometry() if i==ident),hit[1])
            # Actual cropped page raster, not an invented flow placeholder.
            ghost_pix=None
            try:
                resolution=min(2.0,1200/max(original.width(),original.height()))
                clip=pymupdf.Rect(original.left(),original.top(),original.right(),original.bottom())
                pix=self._pdf[self._current_page].get_pixmap(matrix=pymupdf.Matrix(resolution,resolution),clip=clip,alpha=False)
                image=QImage(pix.samples,pix.width,pix.height,pix.stride,QImage.Format.Format_RGB888).copy()
                ghost_pix=QPixmap.fromImage(image)
            except (TypeError,ValueError,RuntimeError,ZeroDivisionError):
                pass
            self._drag_context=(ident,self._current_page,QRectF(original),ghost_pix)
            self.model.select(ident)
        ident,origin_page,origin_rect,ghost_pix=self._drag_context
        self._drag_point=view_point
        self._clear_drag_items()
        color=self.palette().link().color()
        pen=QPen(color)
        pen.setCosmetic(True)
        pen.setWidthF(2)
        fill=QColor(color)
        fill.setAlpha(70)
        # Preview is rendered from the actual source geometry; no writes to spec
        # until drop. Move the translucent source shape under the pointer.
        ghost=QRectF(origin_rect)
        ghost.moveCenter(end)
        if ghost_pix is not None and not ghost_pix.isNull():
            image=self.scene.addPixmap(ghost_pix)
            image.setScale(ghost.width()/ghost_pix.width())
            image.setPos(ghost.topLeft())
            image.setOpacity(.72)
            image.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
            image.setZValue(10)
            self._drag_items.append(image)
        item=self.scene.addRect(ghost,pen,QBrush(fill))
        item.setZValue(11)
        self._drag_items.append(item)
        target=self._flow_drop_target(end,ident)
        if target:
            _,y,r=target
            line=self.scene.addLine(r.left(),y,r.right(),y,pen)
            line.setZValue(12)
            self._drag_items.append(line)
        bar=self.view.verticalScrollBar()
        vp=self.view.viewport()
        direction=0
        if view_point.y()<20 and bar.value()<=bar.minimum() and self._current_page>0:
            direction=-1
        elif view_point.y()>vp.height()-20 and bar.value()>=bar.maximum() and self._current_page<self.page_count-1:
            direction=1
        elif view_point.y()<20 and bar.value()>bar.minimum():
            bar.setValue(max(bar.minimum(),bar.value()-bar.singleStep()))
        elif view_point.y()>vp.height()-20 and bar.value()<bar.maximum():
            bar.setValue(min(bar.maximum(),bar.value()+bar.singleStep()))
        if direction!=self._drag_edge_direction:
            self._drag_edge_direction=direction
            if direction:
                self._drag_edge_timer.start()
            else:
                self._drag_edge_timer.stop()

    def _drag_edge_page(self):
        if not self._drag_context or not self._drag_edge_direction or self._drag_point is None:
            self._drag_edge_timer.stop()
            return
        previous=self._current_page
        self._wheel_page(self._drag_edge_direction)
        if previous==self._current_page:
            self._drag_edge_timer.stop()
            return
        point=self._drag_point
        self._drag_progress(QPointF(),self.view.mapToScene(point),point)

    def _drag_on_page(self, start, end):
        self._drag_edge_timer.stop()
        self._drag_edge_direction=0
        context,self._drag_context=self._drag_context,None
        self._clear_drag_items()
        if context:
            ident,_,_,_=context
            if self.commit_pending() and not self._preview_stale:
                target=self._flow_drop_target(end,ident)
                if target:
                    self._move(ident,"story",None,target[0])
            return
        resize = self._resize_hit
        if resize and resize[1].contains(start) and not self._preview_stale and self.commit_pending():
            ident, _, rect = resize
            dx, dy = end.x()-start.x(),end.y()-start.y()
            if rect.width()+dx > 4 and rect.height()+dy > 4:
                def scale_decoration(spec):
                    target = next(n for _,ns in _zones(spec) for n in _walk(ns) if n.get("id")==ident)
                    p = target["props"]
                    if self.model.location(ident)[0] == "story" and target.get("type")=="image":
                        w,h=rect.width()+dx,rect.height()+dy
                        if p.get("preserveAspectRatio",True):
                            sx,sy=w/rect.width(),h/rect.height()
                            scale=sx if abs(sx-1)>=abs(sy-1) else sy
                            w,h=rect.width()*scale,rect.height()*scale
                        p["width"],p["height"]=round(w,3),round(h,3)
                    else:
                        p["width"] = _offset(p["width"],dx)
                        p["height"] = _offset(p["height"],dy)
                        p["y"] = _offset(p["y"],-dy)
                self._perform(lambda: self.model.edit_document(scale_decoration,"Dekoration skalieren"))
            return
        origin = self._hit_at(start)
        if not origin or not self.commit_pending() or self._preview_stale:
            return
        ident, _rect = origin
        self.model.select(ident)
        location = self.model.location(ident)
        if location is None:
            return
        zone, parent_id, _index = location
        node = self.model.node(ident)
        if zone != "story" and parent_id is None and node:
            props = node.get("props") or {}
            typ = node.get("type")
            xdelta = end.x()-start.x()
            ydelta = start.y()-end.y()
            if typ in ("text", "page_number") and props.get("align") == "right":
                xdelta *= -1
            if typ in ("text", "page_number", "rect", "image") and all(k in props for k in ("x", "y")):
                shifts = {"x": xdelta, "y": ydelta}
            elif typ == "line" and all(k in props for k in ("x1", "x2", "y1", "y2")):
                shifts = {"x1": xdelta, "x2": xdelta, "y1": ydelta, "y2": ydelta}
            else:
                shifts = {}
            if shifts:
                def move_decoration(spec):
                    target = next(n for z, ns in _zones(spec) if z == zone for n in _walk(ns) if n.get("id") == ident)
                    for key, delta in shifts.items():
                        target["props"][key] = _offset(target["props"].get(key), delta)
                self._perform(lambda: self.model.edit_document(move_decoration, "Dekoration verschieben"))
            return
        top=self._top_story(ident)
        if top:
            target=self._flow_drop_target(end,top)
            if target:
                self._move(top,"story",None,target[0])

    def closeEvent(self, event):
        self._cancel_inline()
        self._drag_edge_timer.stop()
        self._preview_timer.stop()
        if self._pdf is not None:
            self._pdf.close()
            self._pdf = None
        super().closeEvent(event)
