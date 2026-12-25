"""Nativer Original-PDF-Editor im ReportLab-Designer-Ribbon.

Das PDF selbst bleibt die Quelle. Nur explizit geänderte Text-/Bildbereiche
werden mit den vorhandenen PDF-Operationen ersetzt. Keine Layoutrekonstruktion.
"""
from __future__ import annotations

from pathlib import Path
import re

import pymupdf
from PySide6.QtCore import Qt, QPoint, QRectF, QSize, Signal, QTimer, QSignalBlocker
from PySide6.QtGui import QAction, QBrush, QColor, QImage, QKeySequence, QPainter, QPen, QPixmap, QFont
from PySide6.QtWidgets import (
    QGraphicsItem, QGraphicsPixmapItem, QGraphicsRectItem, QGraphicsScene,
    QGraphicsView, QFileDialog, QLineEdit, QLabel, QMessageBox, QPushButton, QToolButton,
    QVBoxLayout, QWidget,
)

from ..vendor import native_pdf_session
from ..vendor.desktop.icons import anwendungs_icon
from ..vendor.desktop.original_pdf_window import text_ersetzen, bild_ersetzen
from ..vendor.desktop.theme import ACCENT_LIGHT
from ui.sizing import fit_to_screen
from .window import DesignerGlassWindow, DesignerChrome, designer_palette, designer_qss


class _PdfTreffer(QGraphicsRectItem):
    """Editierbare Originalelemente; nur explizite Auswahl erhält eine Markierung."""

    def __init__(self, editor, art, page, data, rect):
        super().__init__(rect)
        self.editor, self.art, self.page, self.data = editor, art, page, data
        self.setPen(QPen(Qt.PenStyle.NoPen))
        # Transparenter Brush hält die Fläche klickbar, ohne das Papier zu tonen.
        self.setBrush(QBrush(QColor(0, 0, 0, 0)))
        self.setZValue(20)
        self.setAcceptHoverEvents(True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setToolTip("Doppelklick: Text bearbeiten" if art == "text" else "Doppelklick: Bild ersetzen")

    def mark(self, selected=False):
        self.setPen(QPen(QColor(ACCENT_LIGHT), 1.3) if selected else QPen(Qt.PenStyle.NoPen))

    def hoverEnterEvent(self, event):
        self.mark(True)
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):
        self.mark(self.editor._treffer is self)
        super().hoverLeaveEvent(event)

    def mousePressEvent(self, event):
        self.editor._auswahl(self)
        event.accept()

    def mouseDoubleClickEvent(self, event):
        self.editor._auswahl(self)
        if self.art == "text":
            self.editor._begin_inline(self, event.scenePos())
        else:
            self.editor.bearbeiten()
        event.accept()


class _PdfPositionsHover(QGraphicsRectItem):
    """Hover-Zugriff auf tatsächliche Sortware-Positionen."""
    def __init__(self, editor, rect):
        super().__init__(rect)
        self.editor = editor
        self.setZValue(19)
        self.setPen(QPen(Qt.NoPen))
        self.setBrush(QBrush(Qt.NoBrush))
        self.setAcceptHoverEvents(False)
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.plus = QPushButton("+")
        self.plus.setStyleSheet('QPushButton { background: #216e46; color: white; border: 1px solid #34865b; border-radius: 4px; padding: 0px; font-size: 19px; font-weight: 700; } QPushButton:hover { background: #2e8a58; }')
        self.plus.setFixedSize(26, 26)
        self.plus.setToolTip("Positionen bearbeiten")
        self.plus.clicked.connect(lambda: editor.request_host_action("tab:Positionen"))
        from PySide6.QtWidgets import QGraphicsProxyWidget
        self.proxy = QGraphicsProxyWidget(self)
        self.proxy.setWidget(self.plus)
        self.proxy.setPos(rect.right()+3, rect.top())
        self.proxy.setZValue(50)
        self.proxy.hide()

    def contains_hover(self, scene_point):
        return self.sceneBoundingRect().adjusted(-3,-8,32,8).contains(scene_point)


class _PdfInlineEdit(QLineEdit):
    cancelled = Signal()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.cancelled.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class _PdfView(QGraphicsView):
    def __init__(self, scene, editor):
        super().__init__(scene, editor)
        self.editor = editor
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)

    def _position_hover(self, scene_point):
        for item in self.editor._positions_hovers:
            item.proxy.setVisible(item.contains_hover(scene_point))

    def wheelEvent(self, event):
        if event.modifiers() & Qt.ControlModifier:
            if event.angleDelta().y():
                self.editor.zoomen(.15 if event.angleDelta().y() > 0 else -.15)
            event.accept()
            return
        super().wheelEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QTimer.singleShot(0, self.editor, self.editor._sichtbare_seite_aktualisieren)

    def mouseMoveEvent(self, event):
        self._position_hover(self.mapToScene(event.position().toPoint()))
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        for item in self.editor._positions_hovers:
            item.proxy.hide()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if self.editor._inline_edit is None and not isinstance(self.itemAt(event.position().toPoint()), _PdfTreffer):
            self.editor._auswahl(None)
        super().mousePressEvent(event)


class NativeOriginalPdfWorkspace(DesignerChrome):
    """Natives Original-PDF mit optionalen direkten Sortware-Hostaktionen."""

    host_action_requested = Signal(str)
    saved = Signal()

    def __init__(self, snapshot, parent=None, embedded=False, host_tabs=()):
        super().__init__(parent)
        self.embedded = bool(embedded)
        self.host_tabs = tuple(str(t) for t in host_tabs)
        self.setPalette(designer_palette())
        # Das eigenständige Fenster besitzt den lokalen Theme-/Glasstil.
        # Ein zweites deckendes Workspace-Stylesheet würde ihn überdecken.
        if self.embedded or parent is None:
            self.setStyleSheet(designer_qss())
        self._embedded_glass_signature = None
        self._inline_edit = None
        self._inline_proxy = None
        self._inline_hit = None
        self._inline_committing = False
        self.snapshot = str(snapshot)
        info = native_pdf_session.laden(self.snapshot)
        self.revision = info["revision"]
        self.name = str(info.get("name") or "Dokument")
        self.pdf = native_pdf_session.pdf_bytes(self.snapshot)
        self._gespeichert = self.pdf
        self._generated_pdf = self.pdf
        self._undo: list[bytes] = []
        self._redo: list[bytes] = []
        self._treffer = None
        self._pages = []
        self._positions_hovers = []
        self._page_index = 0
        self.scale = 1.25

        self.document_status.setText(self.name + " · Original-PDF")

        self.scene = QGraphicsScene(self)
        self.view = _PdfView(self.scene, self)
        self.view.setObjectName("nativeOriginalPdfView")
        self.view.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.view.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        self.view.setBackgroundBrush(QBrush(Qt.BrushStyle.NoBrush))
        self.view.viewport().setAutoFillBackground(False)
        content = QWidget(self)
        content.setObjectName("nativeOriginalPdfContent")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        layout.addWidget(self.view, 1)
        self.add_content(content)

        self._ribbon_bauen()
        self.view.verticalScrollBar().valueChanged.connect(self._sichtbare_seite_aktualisieren)
        self._status("Doppelklick auf Text oder Bild zum Bearbeiten. Das Original-Layout bleibt erhalten.")
        self.seiten_anzeigen()
        if self.embedded:
            self._apply_embedded_glass()

    def _apply_embedded_glass(self):
        if not self.embedded:
            return
        host = self.window()
        native = getattr(host, "_native_designer_glass", None)
        if native is not None:
            self._embedded_glass_signature = None
            if self.styleSheet():
                self.setStyleSheet("")
            return
        glas = getattr(host, "_dokument_glas", None)
        source = native or getattr(glas, "quelle", None)
        signature = (bool(glas and glas.aktiv), getattr(source, "stufe", "ausgewogen"), self.objectName())
        if signature != self._embedded_glass_signature:
            self._embedded_glass_signature = signature
            qss = designer_qss()
            if signature[0]:
                from ui.fensterglas import _glas_qss
                rules = _glas_qss(designer_palette(), signature[1], nativ=True)
                qss += rules if native else rules.replace("#fensterglasShell", "#designerWorkspace")
            self.setStyleSheet(qss)

    def showEvent(self, event):
        super().showEvent(event)
        if self.embedded:
            QTimer.singleShot(0, self._apply_embedded_glass)
            QTimer.singleShot(180, self._apply_embedded_glass)

    @property
    def dirty(self):
        return self.pdf != self._gespeichert

    def _status(self, message, *_):
        self.status_label.setText(message)

    def _aktion(self, text, slot, icon_key=None, shortcut=None):
        action = QAction(text, self)
        if icon_key:
            from .window import designer_icon
            from ..vendor.desktop.icons import ICONS as DESIGNER_ICONS
            paths = {"expand": DESIGNER_ICONS["fullscreen"],
                     "chevron_left": '<path d="M15 5l-7 7 7 7"/>',
                     "chevron_right": '<path d="M9 5l7 7-7 7"/>'}
            action.setIcon(designer_icon(icon_key, paths=paths))
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        action.triggered.connect(slot)
        self.addAction(action)
        return action

    def _ribbon_bauen(self):
        self.act_save = self._aktion("Speichern", self.speichern, "save", "Ctrl+S")
        self.act_export = self._aktion("PDF exportieren", self.exportieren, "download")
        self.act_edit = self._aktion("Auswahl bearbeiten", self.bearbeiten, "edit")
        self.act_undo = self._aktion("Rückgängig", self.undo, "undo", "Ctrl+Z")
        self.act_redo = self._aktion("Wiederholen", self.redo, "redo", "Ctrl+Y")
        self.act_zoom_out = self._aktion("Verkleinern", lambda: self.zoomen(-0.15), "minus", "Ctrl+-")
        self.act_zoom_in = self._aktion("Vergrößern", lambda: self.zoomen(0.15), "plus", "Ctrl++")
        self.act_fit = self._aktion("Seite einpassen", self.fit_page, "expand")
        self.act_prev = self._aktion("Vorherige Seite", lambda: self._zu_seite(self._page_index - 1), "chevron_left")
        self.act_next = self._aktion("Nächste Seite", lambda: self._zu_seite(self._page_index + 1), "chevron_right")
        self.act_close = self._aktion("Schließen", lambda: self.request_host_action("cancel")
                                      if self.embedded else self.window().close(), "close")
        self.act_data = self._aktion("Dokumentdaten bearbeiten", lambda: self.request_host_action(
            "tab:" + (self.host_tabs[0] if self.host_tabs else "Allgemein")), "edit")
        self.act_positions = self._aktion("Positionen bearbeiten", lambda: self.request_host_action("tab:Positionen"), "plus")
        self.act_create = self._aktion("Anlegen / Übernehmen", lambda: self.request_host_action("create"), "check")
        self.act_sync = self._aktion("Daten synchronisieren", lambda: self.request_host_action("sync"), "refresh")
        self.act_output = self._aktion("Ausgabeformate", lambda: self.request_host_action("output-formats"), "file_move")
        self.file_menu.addAction(self.act_save)
        self.file_menu.addAction(self.act_export)
        self.file_menu.addSeparator()
        self.file_menu.addAction(self.act_close)
        start = [("Datei", [self.act_save, self.act_export]),
                 ("Bearbeiten", [self.act_edit, self.act_undo, self.act_redo])]
        if self.embedded:
            start.insert(0, ("Sortware", [self.act_data, self.act_positions, self.act_create]))
            top = self.topbar.layout()
            for action in (self.act_data, self.act_create):
                btn = QToolButton(self.topbar)
                btn.setObjectName("designerQuickAction")
                btn.setDefaultAction(action)
                btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
                btn.setIconSize(QSize(16, 16))
                btn.setAutoRaise(True)
                top.insertWidget(top.count()-1, btn)
        self.add_tab("Start", start)
        if self.embedded:
            self.add_tab("Daten", [("Sortware-Dokument", [self.act_data, self.act_positions,
                self.act_sync, self.act_output, self.act_create])])
        self.add_tab("Ansicht", [
            ("Zoom", [self.act_zoom_in, self.act_zoom_out, self.act_fit]),
            ("Seiten", [self.act_prev, self.act_next]),
        ])
        self.ribbon.select_tab("Start")
        self._aktions_zustand()

    def set_host_tabs(self, tabs):
        self.host_tabs = tuple(str(t) for t in tabs)
        self._aktions_zustand()

    def request_host_action(self, action):
        if not self.embedded:
            return False
        if action.startswith("tab:") and action[4:] not in self.host_tabs:
            return False
        if action != "cancel" and not self.commit_pending():
            return False
        if action in ("create", "sync") and self.dirty:
            if not self.speichern():
                return False
        self.host_action_requested.emit(action)
        return True

    def _aktions_zustand(self):
        self.act_save.setEnabled(self.dirty or self._inline_edit is not None)
        self.act_data.setEnabled(self.embedded and bool(self.host_tabs))
        self.act_positions.setEnabled(self.embedded and "Positionen" in self.host_tabs)
        self.act_create.setEnabled(self.embedded)
        self.act_edit.setEnabled(self._treffer is not None)
        self.act_undo.setEnabled(bool(self._undo))
        self.act_redo.setEnabled(bool(self._redo))
        self.act_prev.setEnabled(self._page_index > 0)
        self.act_next.setEnabled(self._page_index < len(self._pages) - 1)
        marker = " •" if self.dirty else ""
        self.document_status.setText(f"{self.name}{marker} · Original-PDF")

    def _auswahl(self, hit):
        if self._treffer is not None:
            self._treffer.mark(False)
        self._treffer = hit
        if hit is not None:
            hit.mark(True)
        self._aktions_zustand()

    def seiten_anzeigen(self):
        # Beim Neurendern einer fortlaufenden PDF darf die vorübergehende
        # leere Scene nicht die aktive Seite auf 1 zurücksetzen.
        block_scroll = QSignalBlocker(self.view.verticalScrollBar())
        self._clear_inline()
        self._treffer = None
        self.scene.clear()
        self._pages = []
        self._positions_hovers = []
        y = 16.0
        with pymupdf.open(stream=self.pdf, filetype="pdf") as doc:
            for i, page in enumerate(doc):
                pix = page.get_pixmap(matrix=pymupdf.Matrix(self.scale, self.scale), alpha=False)
                qimage = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888).copy()
                image = QGraphicsPixmapItem(QPixmap.fromImage(qimage))
                image.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
                image.setPos(14, y)
                self.scene.addItem(image)
                self._pages.append(QRectF(14, y, pix.width, pix.height))
                spans = []
                for block in page.get_text("dict").get("blocks", []):
                    for line in block.get("lines", []):
                        for span in line.get("spans", []):
                            if not span.get("text", "").strip():
                                continue
                            spans.append(span)
                            x0, y0, x1, y1 = span["bbox"]
                            rect = QRectF(14 + x0*self.scale, y + y0*self.scale,
                                          max(6, (x1-x0)*self.scale), max(7, (y1-y0)*self.scale))
                            self.scene.addItem(_PdfTreffer(self, "text", i, dict(span), rect))
                for info in page.get_image_info(xrefs=True):
                    if info.get("bbox"):
                        x0, y0, x1, y1 = info["bbox"]
                        rect = QRectF(14+x0*self.scale, y+y0*self.scale,
                                      (x1-x0)*self.scale, (y1-y0)*self.scale)
                        self.scene.addItem(_PdfTreffer(self, "image", i, list(info["bbox"]), rect))
                if self.embedded and "Positionen" in self.host_tabs:
                    row = self._positions_header(spans)
                    if row is not None:
                        x0, y0, x1, y1 = row
                        hover = _PdfPositionsHover(self, QRectF(
                            14+x0*self.scale, y+y0*self.scale,
                            (x1-x0)*self.scale, max(22, (y1-y0)*self.scale+16)))
                        self.scene.addItem(hover)
                        self._positions_hovers.append(hover)
                y += pix.height + 24
        self.scene.setSceneRect(self.scene.itemsBoundingRect().adjusted(-10, -10, 10, 10))
        block_scroll.unblock()
        self._zu_seite(self._page_index)
        self._aktions_zustand()

    @staticmethod
    def _positions_header(spans):
        # Nur eine tatsächlich erkannte Kopfzeile des Positionentableaus
        # verlinken; keine beliebige PDF-Grafik als Positionentabelle ausgeben.
        rows = []
        for span in sorted(spans, key=lambda sp: sp["bbox"][1]):
            box = span["bbox"]
            row = next((r for r in rows if abs(r[0]["bbox"][1]-box[1]) < 4), None)
            if row is None:
                rows.append([span])
            else:
                row.append(span)
        for row in rows:
            text = " ".join(str(sp.get("text", "")).casefold() for sp in row)
            item_header = (any(k in text for k in ("artikel", "beschreibung", "bezeichnung"))
                           and any(k in text for k in ("menge", "einzelpreis", "pos.")))
            invoice_header = all(k in text for k in ("datum", "beschreibung", "belastung", "zahlung"))
            if item_header or invoice_header:
                boxes = [sp["bbox"] for sp in row]
                return (min(b[0] for b in boxes), min(b[1] for b in boxes),
                        max(b[2] for b in boxes), max(b[3] for b in boxes))
        return None

    def _seitenstatus(self):
        self._status(
            f"Original-PDF · Seite {self._page_index+1}/{len(self._pages)} · {round(self.scale*100)} %")
        self._aktions_zustand()

    def _sichtbare_seite_aktualisieren(self, *_):
        if not self._pages or not hasattr(self, "act_next"):
            return
        sichtbar = self.view.mapToScene(self.view.viewport().rect()).boundingRect()
        # Die Seite mit dem größten sichtbaren Anteil ist die aktuelle Seite.
        # Bei Lücken entscheidet die Nähe zur Viewport-Mitte.
        def rang(i):
            rect = self._pages[i]
            overlap = sichtbar.intersected(rect)
            return (overlap.width()*overlap.height(),
                    -abs(rect.center().y()-sichtbar.center().y()))
        index = max(range(len(self._pages)), key=rang)
        if index != self._page_index:
            self._page_index = index
            self._seitenstatus()

    def _zu_seite(self, page):
        if not self._pages:
            return
        if self._inline_edit is not None and not self.commit_pending():
            return
        self._page_index = max(0, min(len(self._pages)-1, page))
        with QSignalBlocker(self.view.verticalScrollBar()):
            self.view.ensureVisible(self._pages[self._page_index], 8, 8)
        self._seitenstatus()

    def zoomen(self, delta):
        if not self.commit_pending():
            return
        new = max(0.5, min(3.0, self.scale + delta))
        if new != self.scale:
            self.scale = new
            self.seiten_anzeigen()

    def fit_page(self):
        if not self.commit_pending():
            return
        with pymupdf.open(stream=self.pdf, filetype="pdf") as doc:
            if not len(doc):
                return
            page = doc[min(self._page_index, len(doc)-1)]
            self.scale = max(0.5, min(3.0, (self.view.viewport().width()-46)/page.rect.width,
                                     (self.view.viewport().height()-46)/page.rect.height))
        self.seiten_anzeigen()

    def _push(self, stack, content):
        stack.append(content)
        while len(stack) > 12 or (len(stack) > 1 and sum(map(len, stack)) > 64*1024*1024):
            stack.pop(0)

    def _clear_inline(self):
        proxy = self._inline_proxy
        edit = self._inline_edit
        self._inline_proxy = self._inline_edit = self._inline_hit = None
        if edit is not None:
            edit.blockSignals(True)
        if proxy is not None:
            self.scene.removeItem(proxy)
            proxy.deleteLater()

    def _cancel_inline(self):
        self._clear_inline()
        self._aktions_zustand()

    def _begin_inline(self, hit, punkt=None):
        if self._inline_edit is not None:
            if self._inline_hit is hit:
                self._inline_edit.setFocus()
                return
            if not self.commit_pending():
                return
        edit = _PdfInlineEdit()
        edit.setText(str(hit.data.get("text") or ""))
        edit.setPalette(designer_palette())
        # Auf dem Papier dieselben Maße und Textfarben wie im PDF verwenden.
        # Kein dunkles Eingabefeld oder Popup, keine überdeckten Folgezeilen.
        pdf_font = str(hit.data.get("font") or "Helvetica").split("+")[-1]
        lower = pdf_font.casefold()
        if "times" in lower:
            family = "Times New Roman"
        elif "courier" in lower:
            family = "Courier New"
        elif "helvetica" in lower:
            family = "Arial"
        else:
            family = re.sub(r"[^\w\s-]", "", pdf_font.split("-")[0]) or "Arial"
        flags = int(hit.data.get("flags") or 0)
        bold = bool(flags & 16) or "bold" in lower
        italic = bool(flags & 2) or any(t in lower for t in ("italic", "oblique"))
        pixels = max(6, round(float(hit.data.get("size") or 10)*self.scale))
        font = QFont(family)
        font.setPixelSize(pixels)
        font.setBold(bold)
        font.setItalic(italic)
        ink = QColor.fromRgb(int(hit.data.get("color") or 0) & 0xFFFFFF)
        edit.setFont(font)
        edit.setFrame(False)
        edit.setTextMargins(0,0,0,0)
        edit.setStyleSheet(f"""QLineEdit, QLineEdit:focus {{
            background: white; color: {ink.name()}; border: 0; border-radius: 0;
            padding: 0; margin: 0; font-family: "{family}"; font-size: {pixels}px;
            font-weight: {"bold" if bold else "normal"}; font-style: {"italic" if italic else "normal"};
            selection-background-color: #4a145f; selection-color: white;
        }}""")
        edit.setFixedSize(max(9, round(hit.rect().width()+2)), max(7, round(hit.rect().height())))
        proxy = self.scene.addWidget(edit)
        proxy.setPos(hit.rect().x(), hit.rect().y())
        proxy.setZValue(100)
        self._inline_edit, self._inline_proxy, self._inline_hit = edit, proxy, hit
        edit.cancelled.connect(self._cancel_inline)
        edit.returnPressed.connect(self.commit_pending)
        # Focus-out may be caused by a mouse event on another scene item;
        # never delete that item while Qt is still dispatching the event.
        edit.editingFinished.connect(lambda: QTimer.singleShot(
            0, self, lambda: self.commit_pending() if self._inline_edit is edit else None))
        edit.setFocus(Qt.MouseFocusReason)
        if punkt is not None:
            edit.setCursorPosition(edit.cursorPositionAt(QPoint(round(punkt.x()-hit.rect().x()),
                                                               round(punkt.y()-hit.rect().y()))))
        else:
            edit.setCursorPosition(len(edit.text()))
        self._aktions_zustand()

    def commit_pending(self):
        if self._inline_edit is None or self._inline_committing:
            return True
        self._inline_committing = True
        try:
            hit = self._inline_hit
            text = self._inline_edit.text()
            if text == str(hit.data.get("text") or ""):
                self._clear_inline()
                self._aktions_zustand()
                return True
            try:
                result = text_ersetzen(self.pdf, hit.page, hit.data, text)
            except (ValueError, OSError, RuntimeError) as exc:
                QMessageBox.warning(self, "Dokumentbearbeitung", str(exc))
                return False
            self._clear_inline()
            self._push(self._undo, self.pdf)
            self._redo.clear()
            self.pdf = result
            self.seiten_anzeigen()
            self._status("Änderung übernommen. Zum Übernehmen in Sortware bitte speichern.")
            return True
        finally:
            self._inline_committing = False

    def bearbeiten(self):
        hit = self._treffer
        if hit is None:
            return
        if hit.art == "text":
            self._begin_inline(hit)
            return
        if not self.commit_pending():
            return
        try:
            path, _ = QFileDialog.getOpenFileName(self, "Bild ersetzen", "", "Bilddateien (*.png *.jpg *.jpeg *.webp)")
            if not path:
                return
            result = bild_ersetzen(self.pdf, hit.page, hit.data, path)
            self._push(self._undo, self.pdf)
            self._redo.clear()
            self.pdf = result
            self.seiten_anzeigen()
            self._status("Bild ersetzt. Zum Übernehmen in Sortware bitte speichern.")
        except (ValueError, OSError, RuntimeError) as exc:
            QMessageBox.warning(self, "Dokumentbearbeitung", str(exc))

    def undo(self):
        if self._undo:
            self._push(self._redo, self.pdf)
            self.pdf = self._undo.pop()
            self.seiten_anzeigen()

    def redo(self):
        if self._redo:
            self._push(self._undo, self.pdf)
            self.pdf = self._redo.pop()
            self.seiten_anzeigen()

    def speichern(self):
        if not self.commit_pending():
            return False
        if not self.dirty:
            return True
        try:
            info = native_pdf_session.speichern(self.snapshot, self.pdf, self.revision)
            self.revision = info["revision"]
            self._gespeichert = self.pdf
            self._aktions_zustand()
            self.saved.emit()
            self._status("Gespeichert – Sortware übernimmt die PDF-Revision.")
            return True
        except (ValueError, OSError, RuntimeError) as exc:
            QMessageBox.warning(self, "Speichern", str(exc))
            return False

    @property
    def has_manual_edits(self):
        return self.dirty or self.pdf != self._generated_pdf

    def replace_pdf(self, pdf, *, discard_confirmed=False):
        if not self.commit_pending():
            return False
        if self.has_manual_edits and not discard_confirmed:
            return False
        pdf = bytes(pdf)
        if not pdf.startswith(b"%PDF-"):
            raise ValueError("Kein gültiges PDF.")
        with pymupdf.open(stream=pdf, filetype="pdf") as doc:
            if not len(doc):
                raise ValueError("Das PDF enthält keine Seite.")
        self.pdf = self._generated_pdf = pdf
        self._undo.clear()
        self._redo.clear()
        self.seiten_anzeigen()
        return True

    def refresh_snapshot(self):
        if self.dirty or self._inline_edit is not None:
            return False
        info = native_pdf_session.laden(self.snapshot)
        if int(info["revision"]) == self.revision:
            return False
        self.revision = int(info["revision"])
        self.pdf = self._gespeichert = native_pdf_session.pdf_bytes(self.snapshot)
        self._undo.clear()
        self._redo.clear()
        self.seiten_anzeigen()
        return True

    def exportieren(self):
        if not self.commit_pending():
            return
        path, _ = QFileDialog.getSaveFileName(self, "PDF exportieren", "Dokument.pdf", "PDF (*.pdf)")
        if not path:
            return
        try:
            if Path(path).suffix.lower() != ".pdf":
                path += ".pdf"
            Path(path).write_bytes(self.pdf)
        except OSError as exc:
            QMessageBox.warning(self, "PDF-Export", str(exc))

    def confirm_discard(self):
        if not self.commit_pending():
            return False
        if not self.dirty:
            return True
        answer = QMessageBox.question(self, "Änderungen speichern?",
            "Das Original-PDF enthält ungespeicherte Änderungen. Jetzt speichern?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Cancel:
            return False
        if answer == QMessageBox.StandardButton.Yes:
            return self.speichern()
        return True


class NativeOriginalPdfWindow(DesignerGlassWindow):
    """Eigenständige, native Variante des gemeinsam genutzten Workspaces."""
    def __init__(self, snapshot, parent=None):
        super().__init__(parent)
        old = self.takeCentralWidget()
        old.deleteLater()
        self.workspace = NativeOriginalPdfWorkspace(snapshot, self)
        self.chrome = self.workspace
        self.setCentralWidget(self.workspace)
        self.setWindowTitle(self.workspace.name + " – Sortware Dokumenteditor")
        self.setWindowIcon(anwendungs_icon())
        fit_to_screen(self, 1350, 910, min_w=760, min_h=570)
        self.enable_glass()

    def __getattr__(self, name):
        # Kompatible Oberfläche für vorhandene Tests / direkte Aufrufer.
        workspace = self.__dict__.get("workspace")
        if workspace is not None and hasattr(workspace, name):
            return getattr(workspace, name)
        raise AttributeError(name)

    def closeEvent(self, event):
        if not self.workspace.confirm_discard():
            event.ignore()
            return
        if self.fensterglas:
            self.fensterglas.rahmen_stoppen()
        super().closeEvent(event)
