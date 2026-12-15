"""Asynchroner DOCX-zu-PDF-Konverter fuer die Formularvorschau.

Nur diese Klasse braucht Qt. Die vorbereitende DOCX-Erzeugung erfolgt im
Qt-unabhaengigen `services.word_vorschau_rendering`. Der originale
Export-/Druckweg wird nie durch die angenaeherte Fallbackausgabe ersetzt.
"""
from PySide6.QtCore import QObject, Signal


class WordVorschauWorker(QObject):
    fertig = Signal(bool)

    def __init__(self, docx_pfad, pdf_pfad, *, office_verfuegbar=True):
        super().__init__()
        self.d = docx_pfad
        self.p = pdf_pfad
        self.office_verfuegbar = office_verfuegbar
        self._angenahert = False

    def run(self):
        ok = False
        try:
            if self.office_verfuegbar:
                from services.docx2pdf import konvertiere
                ok = bool(konvertiere(self.d, self.p))
            if not ok:
                # Nur fuer die Vorschau: DOCX-Import kann Layout
                # angenaehert darstellen, wird NIE als Export verwendet.
                from services.docx_reportlab_import import docx_als_pdf
                ok = bool(docx_als_pdf(self.d, self.p))
                self._angenahert = ok
        except Exception:
            ok = False
        self.fertig.emit(ok)
