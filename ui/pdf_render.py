"""Plattformunabhängige PDF-Vorschau mit robuster Raster-Darstellung.

QtPdfWidgets ist insbesondere auf macOS nicht immer verfügbar/stabil.
Wir rendern vorzugsweise mit PyMuPDF und verwenden QtPdf bei Bedarf als
Fallback. Die echte PDF-Datei für Export/Druck bleibt unverändert.
"""
import sys
from pathlib import Path
from PySide6.QtCore import Qt, QEvent
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QWidget, QScrollArea, QVBoxLayout, QLabel
from ui.preview_scaling import PreviewScaleCache

try:
    import pymupdf
    HAS_PYMUPDF = True
except ImportError:
    pymupdf = None
    HAS_PYMUPDF = False
try:
    from PySide6.QtPdf import QPdfDocument
    HAS_QTPDF = True
except ImportError:
    QPdfDocument = None
    HAS_QTPDF = False


def kann_rendern() -> bool:
    return HAS_PYMUPDF or HAS_QTPDF


def raster_vorschau_bevorzugt() -> bool:
    """Auf macOS nicht von QtPdfWidgets abhängig sein."""
    return sys.platform == 'darwin'


def _render_pymupdf(quelle, breite):
    if isinstance(quelle, (bytes, bytearray, memoryview)):
        document = pymupdf.open(stream=bytes(quelle), filetype='pdf')
    else:
        document = pymupdf.open(str(quelle))
    bilder = []
    with document:
        if len(document) == 0:
            raise ValueError('PDF enthält keine Seiten')
        for seite in document:
            if seite.rect.width <= 0:
                raise ValueError('Ungültige PDF-Seitengröße')
            faktor = float(breite) / seite.rect.width
            pix = seite.get_pixmap(matrix=pymupdf.Matrix(faktor, faktor),
                                   alpha=False)
            bild = QPixmap()
            if not bild.loadFromData(pix.tobytes('png')):
                raise ValueError('PDF-Seite konnte nicht dargestellt werden')
            bilder.append(bild)
    return bilder


def _render_qtpdf(quelle, breite):
    from PySide6.QtCore import QSize, QBuffer, QByteArray, QIODevice
    document = QPdfDocument()
    buffer = None
    try:
        if isinstance(quelle, (bytes, bytearray, memoryview)):
            buffer = QBuffer()
            buffer.setData(QByteArray(bytes(quelle)))
            if not buffer.open(QIODevice.OpenModeFlag.ReadOnly):
                raise ValueError('PDF-Daten konnten nicht geöffnet werden')
            status = document.load(buffer)
        else:
            status = document.load(str(quelle))
        ok = getattr(QPdfDocument.Error, 'None_', None)
        if ok is not None and status is not None and status != ok:
            raise ValueError(f'QtPdf konnte das PDF nicht laden: {status}')
        if document.pageCount() < 1:
            raise ValueError('QtPdf hat keine PDF-Seiten geladen')
        bilder = []
        for index in range(document.pageCount()):
            mass = document.pagePointSize(index)
            if mass.width() <= 0 or mass.height() <= 0:
                raise ValueError('Ungültige PDF-Seitengröße')
            faktor = float(breite) / mass.width()
            bild = document.render(index, QSize(max(1, int(mass.width()*faktor)),
                                                 max(1, int(mass.height()*faktor))))
            if bild.isNull():
                raise ValueError(f'QtPdf konnte Seite {index + 1} nicht rendern')
            bilder.append(QPixmap.fromImage(bild))
        return bilder
    finally:
        document.close()
        if buffer is not None:
            buffer.close()


def render_seiten(quelle, breite=680, *, prefer_pymupdf=False):
    """Liefert (QPixmap-Liste, Fehlertext). Verarbeitet Dateinamen und Bytes.

    Fehler im ersten Backend werden nicht verschluckt, aber ein zweiter
    Renderer darf dennoch erfolgreich einspringen.
    """
    fehler = []
    # macOS: PyMuPDF vermeidet die von QtPdf/PDFium abhängige Qt-Ansicht.
    backends = ([_render_pymupdf, _render_qtpdf] if sys.platform == 'darwin' or prefer_pymupdf
                else [_render_qtpdf, _render_pymupdf])
    for funktion in backends:
        if funktion is _render_pymupdf and not HAS_PYMUPDF:
            continue
        if funktion is _render_qtpdf and not HAS_QTPDF:
            continue
        try:
            bilder = funktion(quelle, max(150, int(breite)))
            if bilder:
                return bilder, None
            raise ValueError('PDF enthält keine darstellbaren Seiten')
        except Exception as exc:
            fehler.append(f'{funktion.__name__}: {exc}')
    if not fehler:
        return [], 'PDF-Vorschau nicht verfügbar: PyMuPDF oder QtPdf installieren.'
    return [], 'PDF-Vorschau fehlgeschlagen: ' + ' | '.join(fehler)


class PdfPreviewWidget(QWidget):
    """Gemeinsamer PDF-Viewer ohne QtPdfWidgets (auch für macOS).

    ``load()`` lädt die Seiten und meldet beschädigte PDFs ausdrücklich.
    Beim Verkleinern der Fensterbreite wird jede Seite passend skaliert,
    statt horizontal abgeschnitten zu werden. Ganze Seiten werden optional
    zusätzlich an die Höhe des sichtbaren Bereichs angepasst.
    """

    def __init__(self, parent=None, breite=850, *, ganze_seite=False, prefer_pymupdf=False):
        super().__init__(parent)
        self._ganze_seite = ganze_seite
        self._prefer_pymupdf = prefer_pymupdf
        self._breite = max(250, int(breite))
        self._seiten = []
        self._labels = []
        self._scale_cache = PreviewScaleCache(max_entries=8)
        self._letzte_abmessungen = None
        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._host = QWidget()
        self._lay = QVBoxLayout(self._host)
        self._lay.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self._lay.setContentsMargins(6, 6, 6, 6)
        self._lay.setSpacing(12)
        self._scroll.setWidget(self._host)
        self._scroll.viewport().installEventFilter(self)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._scroll)

    def eventFilter(self, obj, event):
        if obj is self._scroll.viewport() and event.type() == QEvent.Type.Resize:
            self._seiten_anpassen()
        return super().eventFilter(obj, event)

    def _leeren(self):
        self._seiten.clear()
        self._labels.clear()
        self._scale_cache.clear()
        self._letzte_abmessungen = None
        while self._lay.count():
            item = self._lay.takeAt(0)
            element = item.widget()
            if element is not None:
                element.deleteLater()

    def _seiten_anpassen(self):
        ziel = max(100, self._scroll.viewport().width() - 26)
        margins = self._lay.contentsMargins()
        hoehe = max(1, self._scroll.viewport().height() - margins.top() - margins.bottom() - 4)
        abmessungen = (ziel, hoehe if self._ganze_seite else None)
        if self._letzte_abmessungen == abmessungen:
            return
        self._letzte_abmessungen = abmessungen
        for bild, label in zip(self._seiten, self._labels):
            # Keine Vergrößerung über die gerenderte Quellauflösung hinaus.
            breite = min(ziel, bild.width())
            if self._ganze_seite:
                breite = min(breite, max(1, hoehe * bild.width() // bild.height()))
            pixmap = self._scale_cache.scaled(
                bild, breite, Qt.TransformationMode.SmoothTransformation)
            label.setPixmap(pixmap)
            # Keine erzwungene Streckung auf die Höhe des Containers.
            # Pixmap- und Widget-Geometrie müssen übereinstimmen.
            label.setFixedSize(pixmap.width() + 2, pixmap.height() + 2)

    def load(self, quelle):
        bilder, fehler = render_seiten(quelle, breite=max(
            self._breite, self._scroll.viewport().width() - 26),
            prefer_pymupdf=self._prefer_pymupdf)
        self._leeren()
        if fehler:
            label = QLabel(fehler)
            label.setWordWrap(True)
            self._lay.addWidget(label)
            raise ValueError(fehler)
        self._bilder_anzeigen(bilder)
        return None

    def load_rasterbilder(self, paths):
        """Nur im GUI-Thread bereits im Kindprozess gerasterte Bilder laden."""
        bilder = []
        for path in paths:
            pixmap = QPixmap()
            if not pixmap.load(str(path), "PNG") or pixmap.isNull():
                raise ValueError("Vorschau-Bild konnte nicht geladen werden.")
            bilder.append(pixmap)
        if not bilder:
            raise ValueError("Keine Vorschau-Seiten.")
        self._leeren()
        self._bilder_anzeigen(bilder)

    def _bilder_anzeigen(self, bilder):
        self._seiten = bilder
        for bild in bilder:
            label = QLabel()
            label.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            label.setStyleSheet('background:white;border:1px solid #3c3c3c;')
            self._lay.addWidget(label)
            self._labels.append(label)
        self._seiten_anpassen()
        # Beim ersten load() hat Qt die Scrollarea häufig noch nicht
        # ausgemessen: nach der Layoutphase erneut passend skalieren.
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, self._seiten_anpassen)
        return None
