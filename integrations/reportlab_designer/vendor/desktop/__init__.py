"""Desktop-Shell des ReportLab Document Designers (PySide6).

Elektron-artige Bauweise: die vorhandene Weboberfläche läuft in einer
Chromium-Ansicht (``QWebEngineView``), drumherum ein natives Python-Shell mit
Menüleiste, Statusleiste, nativen Dateidialogen und Download-Verwaltung.

Start: ``python -m desktop`` oder ``python -m desktop.main``.
"""

__all__ = ["main"]


def main(argv=None) -> int:
    """Anwendung starten (späte Importe halten die Paketimport billig)."""
    from .main import main as _main

    return _main(argv)
