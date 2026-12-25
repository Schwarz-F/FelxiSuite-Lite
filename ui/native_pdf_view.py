"""Gemeinsamer nativer QtPdf-Anzeigebaustein, kein Dateizugriff."""
from PySide6.QtCore import QMargins


def native_pdf_view(owner):
    from PySide6.QtPdf import QPdfDocument
    from PySide6.QtPdfWidgets import QPdfView
    document=QPdfDocument(owner)
    view=QPdfView()
    view.setObjectName("documentPdfPreview")
    view.setDocument(document)
    view.verticalScrollBar().setTracking(True)
    view.setPageMode(QPdfView.PageMode.MultiPage)
    view.setZoomMode(QPdfView.ZoomMode.FitInView)
    view.setDocumentMargins(QMargins())
    view.setPageSpacing(0)
    return document,view
