"""Preserve the original, Python-ReportLab-rendered invoice while editing it.

A native Python PDF is not a JSON designer template. This separate document
window therefore starts with the *actual PDF bytes*, not an approximate
reconstructed layout. Page pixels, drawings, logos and tables remain unchanged
until the user explicitly edits individual content. Text spans and raster
images can be replaced in-place; a flowing Word-style PDF re-layout cannot be
promised for a PDF that contains no editable source model.
"""
from __future__ import annotations

import io
from pathlib import Path

import pymupdf
from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QBrush, QPen, QImage, QPixmap, QDesktopServices
from PySide6.QtWidgets import (
    QGraphicsRectItem, QGraphicsPixmapItem, QGraphicsScene, QGraphicsView,
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QInputDialog, QMessageBox, QFileDialog, QComboBox, QStatusBar, QFrame,
)


def _font(span):
    name = str(span.get('font', '')).lower()
    bold = 'bold' in name or 'black' in name
    italic = 'italic' in name or 'oblique' in name
    return 'hebi' if bold and italic else 'hebo' if bold else 'heit' if italic else 'helv'


def _rgb(value):
    n = int(value or 0)
    return (((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255)


def text_ersetzen(pdf, seite, span, neuer_text):
    """Edit one selected text run without regenerating the page layout.

    Uses redaction restricted to the old text rectangle, retaining existing
    vector borders and embedded images. Reject overlong text, rather than
    silently pushing content into adjacent columns.
    """
    neuer_text = str(neuer_text)
    if not neuer_text.strip():
        raise ValueError('Leerer Text kann hier nicht eingesetzt werden.')
    doc = pymupdf.open(stream=pdf, filetype='pdf')
    page = doc[int(seite)]
    rect = pymupdf.Rect(span['bbox'])
    size = float(span.get('size') or 10)
    font = _font(span)
    # The native output may use a different embedded font. Do not allow the
    # replacement to run over the next table cell: a layout change needs the
    # original ReportLab source model, not a PDF text overlay.
    new_width = pymupdf.get_text_length(neuer_text, fontname=font, fontsize=size)
    available = max(1.0, page.rect.x1 - rect.x0 - 8)
    if new_width > available:
        doc.close()
        raise ValueError('Der Ersatztext ist für die vorhandene Zeile zu lang.')
    point = pymupdf.Point(*span.get('origin', (rect.x0, rect.y1 - 2)))
    redaction_rect = pymupdf.Rect(rect.x0, rect.y0 + 0.3, rect.x1, rect.y1 - 0.3)
    page.add_redact_annot(redaction_rect, fill=(1, 1, 1))
    page.apply_redactions(images=0, graphics=0)
    page.insert_text(point, neuer_text, fontname=font, fontsize=size,
                     color=_rgb(span.get('color')), overlay=True)
    result = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return result


def bild_ersetzen(pdf, seite, rect, ersatzdatei):
    """Replace a visible image at its exact original rectangle."""
    path = Path(ersatzdatei)
    if not path.is_file() or path.stat().st_size > 8_000_000:
        raise ValueError('Bilddatei fehlt oder ist größer als 8 MB.')
    doc = pymupdf.open(stream=pdf, filetype='pdf')
    page = doc[int(seite)]
    bbox = pymupdf.Rect(rect)
    page.draw_rect(bbox, color=None, fill=(1, 1, 1), overlay=True)
    page.insert_image(bbox, filename=str(path), keep_proportion=True, overlay=True)
    result = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return result


class _Treffer(QGraphicsRectItem):
    def __init__(self, editor, art, seite, data, rect):
        super().__init__(rect)
        self.editor = editor
        self.art = art
        self.seite = seite
        self.data = data
        self.setPen(QPen(Qt.PenStyle.NoPen))
        self.setBrush(QBrush(Qt.BrushStyle.NoBrush))
        self.setAcceptHoverEvents(True)
        self.setToolTip('Doppelklick: Text ändern' if art == 'text'
                        else 'Doppelklick: Bild ersetzen')
        self.setZValue(20)

    def hoverEnterEvent(self, event):
        self.setPen(QPen(QColor('#238653'), 1.3))
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):
        self.setPen(QPen(Qt.PenStyle.NoPen))
        super().hoverLeaveEvent(event)

    def mouseDoubleClickEvent(self, event):
        self.editor.bearbeiten(self.art, self.seite, self.data)
        event.accept()


class OriginalPdfFenster(QMainWindow):
    """Separate taskbar window for direct editing of the original PDF."""
    def __init__(self, snapshot):
        super().__init__()
        self.snapshot = str(snapshot)
        try:
            from ..native_pdf_session import laden, pdf_bytes
        except ImportError:
            from native_pdf_session import laden, pdf_bytes
        info = laden(self.snapshot)
        self.revision = info['revision']
        self.pdf = pdf_bytes(self.snapshot)
        self.dirty = False
        self.scale = 1.25
        self.setWindowTitle(str(info.get('name') or 'Dokument') + ' – Sortware Dokumenteditor')
        self.resize(1170, 840)
        # Eigenes Fenster im gleichen dunklen Erscheinungsbild wie Sortware.
        self.setStyleSheet("""
            QMainWindow, QWidget { background: #222426; color: #e5eae7; }
            QLabel { background: transparent; color: #e5eae7; }
            QPushButton { background: #303535; color: #e5eae7;
                border: 1px solid #46504c; border-radius: 5px;
                padding: 5px 13px; min-height: 25px; }
            QPushButton:hover { background: #36513f; border-color: #3a9d62; }
            QPushButton:pressed { background: #20663c; }
            QGraphicsView { border: 1px solid #404640; background: #222222; }
            QStatusBar { color: #aeb8b2; border-top: 1px solid #404640; }
        """)
        root = QWidget(self)
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(8, 8, 8, 8)
        toolbar = QHBoxLayout()
        header = QLabel('Original-PDF · Layout unverändert')
        header.setStyleSheet('font-weight:600;color:#5ac48a')
        toolbar.addWidget(header)
        toolbar.addStretch()
        self.btn_minus = QPushButton('−')
        self.btn_plus = QPushButton('+')
        self.btn_minus.clicked.connect(lambda: self.zoomen(-0.15))
        self.btn_plus.clicked.connect(lambda: self.zoomen(0.15))
        self.lbl_scale = QLabel('125 %')
        toolbar.addWidget(self.btn_minus)
        toolbar.addWidget(self.lbl_scale)
        toolbar.addWidget(self.btn_plus)
        self.btn_save = QPushButton('Speichern')
        self.btn_save.clicked.connect(self.speichern)
        toolbar.addWidget(self.btn_save)
        self.btn_export = QPushButton('PDF exportieren')
        self.btn_export.clicked.connect(self.exportieren)
        toolbar.addWidget(self.btn_export)
        layout.addLayout(toolbar)
        self.scene = QGraphicsScene(self)
        self.view = QGraphicsView(self.scene, self)
        self.view.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.view.setBackgroundBrush(QBrush(QColor('#252525')))
        layout.addWidget(self.view, 1)
        self.setStatusBar(QStatusBar(self))
        self.statusBar().showMessage('Doppelklick auf Text oder Bild zum Ändern. Original-Layout bleibt erhalten.')
        self.seiten_anzeigen()

    def zoomen(self, delta):
        self.scale = max(0.65, min(3.0, self.scale + delta))
        self.lbl_scale.setText(f'{round(self.scale * 100)} %')
        self.seiten_anzeigen()

    def seiten_anzeigen(self):
        self.scene.clear()
        pdf = pymupdf.open(stream=self.pdf, filetype='pdf')
        y = 14.0
        for i, page in enumerate(pdf):
            pix = page.get_pixmap(matrix=pymupdf.Matrix(self.scale, self.scale), alpha=False)
            qimage = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888).copy()
            image = QGraphicsPixmapItem(QPixmap.fromImage(qimage))
            image.setPos(12, y)
            self.scene.addItem(image)
            for block in page.get_text('dict').get('blocks', []):
                if 'lines' not in block:
                    continue
                for line in block['lines']:
                    for span in line['spans']:
                        if not span.get('text', '').strip():
                            continue
                        x0, y0, x1, y1 = span['bbox']
                        rect = QRectF(12 + x0*self.scale, y + y0*self.scale,
                                      max(6, (x1-x0)*self.scale), max(7, (y1-y0)*self.scale))
                        self.scene.addItem(_Treffer(self, 'text', i, dict(span), rect))
            # PDF vector drawings are preserved verbatim; embedded raster
            # images are replaceable by their on-page bounding rectangles.
            for info in page.get_image_info(xrefs=True):
                bbox = info.get('bbox')
                if not bbox:
                    continue
                x0, y0, x1, y1 = bbox
                rect = QRectF(12+x0*self.scale, y+y0*self.scale,
                              (x1-x0)*self.scale, (y1-y0)*self.scale)
                self.scene.addItem(_Treffer(self, 'image', i, list(bbox), rect))
            y += pix.height + 20
        pdf.close()
        self.scene.setSceneRect(self.scene.itemsBoundingRect().adjusted(-10, -10, 10, 10))

    def bearbeiten(self, art, seite, data):
        try:
            if art == 'text':
                vorher = str(data.get('text') or '')
                neuer, ok = QInputDialog.getMultiLineText(self, 'Text bearbeiten',
                        'Text im vorhandenen Layout ersetzen:', vorher)
                if not ok or neuer == vorher:
                    return
                result = text_ersetzen(self.pdf, seite, data, neuer)
            else:
                path, _ = QFileDialog.getOpenFileName(self, 'Bild ersetzen', '',
                        'Bilddateien (*.png *.jpg *.jpeg *.webp)')
                if not path:
                    return
                result = bild_ersetzen(self.pdf, seite, data, path)
            self.pdf = result
            self.dirty = True
            self.seiten_anzeigen()
            self.statusBar().showMessage('Änderung übernommen. Zum Übernehmen in Sortware bitte speichern.', 6000)
        except Exception as exc:
            QMessageBox.warning(self, 'Dokumentbearbeitung', str(exc))

    def speichern(self):
        if not self.dirty:
            return
        try:
            try:
                from ..native_pdf_session import speichern
            except ImportError:
                from native_pdf_session import speichern
            info = speichern(self.snapshot, self.pdf, self.revision)
            self.revision = info['revision']
            self.dirty = False
            self.statusBar().showMessage('Gespeichert – Sortware übernimmt die PDF-Revision automatisch.', 6500)
        except Exception as exc:
            QMessageBox.warning(self, 'Speichern', str(exc))

    def exportieren(self):
        path, _ = QFileDialog.getSaveFileName(self, 'PDF exportieren', 'Dokument.pdf', 'PDF (*.pdf)')
        if not path:
            return
        try:
            Path(path).write_bytes(self.pdf)
        except OSError as exc:
            QMessageBox.warning(self, 'PDF-Export', str(exc))

    def closeEvent(self, event):
        if self.dirty:
            answer = QMessageBox.question(self, 'Änderungen speichern?',
                'Das Dokument enthält ungespeicherte Änderungen. Jetzt speichern?',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel)
            if answer == QMessageBox.StandardButton.Cancel:
                event.ignore()
                return
            if answer == QMessageBox.StandardButton.Yes:
                self.speichern()
                if self.dirty:
                    event.ignore()
                    return
        event.accept()
