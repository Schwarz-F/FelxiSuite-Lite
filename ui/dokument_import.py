"""Import im regulären Dokumenteditor, mit Original und Live-Vorschau."""
from pathlib import Path
import tempfile
from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QFormLayout, QGroupBox, QLabel, QComboBox, QLineEdit, QPlainTextEdit, QTabWidget
from core.doktypen import load_doktypen
from services.dokument_import import erkennen
from ui.dokument_editor import DokumentEditor


class _Erkennung(QThread):
    ergebnis = Signal(object)
    fehler = Signal(str)

    def __init__(self, pfad, typen, parent=None, vorschau_dir=None):
        super().__init__(parent)
        self.pfad, self.typen, self.vorschau_dir = pfad, typen, vorschau_dir

    def run(self):
        try:
            daten = erkennen(self.pfad, self.typen)
            daten["vorschau_pdf"] = self.pfad if Path(self.pfad).suffix.lower() == ".pdf" else ""
            if Path(self.pfad).suffix.lower() == ".docx" and self.vorschau_dir:
                from services.docx2pdf import konvertiere
                ziel = str(Path(self.vorschau_dir) / "original.pdf")
                try:
                    pdf = konvertiere(self.pfad, ziel)
                    if not pdf:
                        from services.docx_reportlab_import import docx_als_pdf
                        pdf = docx_als_pdf(self.pfad, ziel)
                        daten["hinweise"].append("Originalvorschau mit ReportLab konvertiert; Word-Seitenumbrüche können abweichen.")
                    daten["vorschau_pdf"] = str(pdf or "")
                except Exception as exc:
                    daten["hinweise"].append("Originalvorschau nicht verfügbar: " + str(exc))
            self.ergebnis.emit(daten)
        except Exception as exc:
            self.fehler.emit(str(exc))


class DokumentImportDialog(DokumentEditor):
    """Alle Typattribute, Positionen und Validierungen des normalen Editors."""
    def __init__(self, app, pfad, parent=None):
        self._import_modus = True
        self._import_bereit = False
        self._import_geschlossen = False
        self._import_temp = tempfile.TemporaryDirectory(prefix="sortware-import-", ignore_cleanup_errors=True)
        self._import_daten = {"pfad": str(pfad), "quelle": "Manuell geprüfter Import", "beleg_richtung": ""}
        super().__init__(app, "Rechnung", parent=parent)
        self.btn_import.hide()  # kein Import innerhalb des Imports
        self.pfad, self.daten = str(pfad), None
        self.setWindowTitle("Dokument importieren · Erkennung prüfen")
        self.hinweis = QLabel("Dokument wird lokal gelesen …")
        self.hinweis.setWordWrap(True)
        gruppe = QGroupBox("Import · Originalbeleg")
        form = QFormLayout(gruppe)
        form.addRow(self.hinweis)
        self.import_richtung = QComboBox()
        self.import_richtung.addItem("Bitte auswählen", "")
        self.import_richtung.addItem("Kreditor · Eingang", "eingang")
        self.import_richtung.addItem("Debitor · Ausgang", "ausgang")
        self.import_nummer = QLineEdit()
        from ui.formular_zeitfelder import DatumFeld
        self.import_datum, self.import_faellig = DatumFeld(), DatumFeld()
        form.addRow("Zuordnung", self.import_richtung)
        form.addRow("Originalbelegnummer", self.import_nummer)
        form.addRow("Belegdatum", self.import_datum)
        form.addRow("Fällig am", self.import_faellig)
        self.gb_k.layout().addRow(gruppe)
        self.import_richtung.currentIndexChanged.connect(self._import_aktualisieren)
        self.import_richtung.currentIndexChanged.connect(self._kaeuferreferenz_aktualisieren)
        self.typ_combo.currentTextChanged.connect(self._import_aktualisieren)
        self.import_nummer.textChanged.connect(self._update_preview)
        self.import_datum.changed.connect(self._update_preview)
        self.import_faellig.changed.connect(self._update_preview)
        # Normale Live-Vorschau bleibt erhalten; daneben alle Originalseiten.
        host = self.pdf_preview_host
        layout = host.parentWidget().layout()
        index = layout.indexOf(host)
        layout.removeWidget(host)
        self.import_vorschau = QTabWidget()
        from ui.pdf_render import raster_vorschau_bevorzugt
        try:
            if raster_vorschau_bevorzugt():
                raise ImportError('macOS verwendet die native Rastervorschau')
            from PySide6.QtPdf import QPdfDocument
            from PySide6.QtPdfWidgets import QPdfView
            self._original_doc = QPdfDocument(self)
            self.original_vorschau = QPdfView(self)
            self.original_vorschau.setDocument(self._original_doc)
            self.original_vorschau.setPageMode(QPdfView.PageMode.MultiPage)
            self.original_vorschau.setZoomMode(QPdfView.ZoomMode.FitToWidth)
        except ImportError:
            from ui.pdf_render import PdfPreviewWidget
            self._original_doc = None
            self.original_vorschau = PdfPreviewWidget(self, breite=440)
        if Path(pfad).suffix.lower() == ".xml":
            xml_view = QPlainTextEdit()
            xml_view.setReadOnly(True)
            with Path(pfad).open("rb") as source:
                xml_view.setPlainText(source.read(512_000).decode("utf-8-sig", errors="replace"))
            self.import_vorschau.addTab(xml_view, "Original · XML")
        else:
            self.import_vorschau.addTab(self.original_vorschau, "Original · alle Seiten")
        self.import_vorschau.addTab(host, "Dokument · live")
        layout.insertWidget(index, self.import_vorschau, 1)
        if Path(pfad).suffix.lower() == ".pdf":
            self._original_laden(str(pfad))
        self.btn_ok.setEnabled(False)
        self.worker = _Erkennung(str(pfad), load_doktypen(), self, self._import_temp.name)
        self.worker.ergebnis.connect(self._geladen)
        self.worker.fehler.connect(self._fehler)
        self.finished.connect(self._import_aufraeumen)
        self.worker.start()

    def _import_aktualisieren(self, *_):
        self._import_daten["beleg_richtung"] = self.import_richtung.currentData()
        self.cfg = {**self.cfg, "beleg_richtung": self.import_richtung.currentData()}
        richtung = self.import_richtung.currentData()
        self._rechnung_richtung_geaendert()
        if self.daten and self.daten.get("e_rechnung") and richtung != getattr(self, "_partei_richtung", None):
            partei = self.daten["kaeufer" if richtung == "ausgang" else "aussteller"]
            self.name_combo.setEditText(partei["name"])
            self.t_adresse.setPlainText("\n".join(partei["adresse_zeilen"]))
            self.e_email.setText(partei["email"])
            self.e_telefon.setText(partei["telefon"])
            self._partei_richtung = richtung
        self._update_preview()

    def _pseudo_record(self):
        record = super()._pseudo_record()
        if hasattr(self, "import_datum"):
            record["beleg_richtung"] = self.import_richtung.currentData()
            record["originalbelegnummer"] = self.import_nummer.text().strip()
            if record["beleg_richtung"]=="eingang":
                record["erfassung_fremdrechnung"]=True
                record["originalbelegdatum"]=self.import_datum.text()
                record["original_faellig"]=self.import_faellig.text()
            if self.import_datum.text():
                record["datum"] = self.import_datum.text()
            if self.import_faellig.text():
                record["faellig"] = self.import_faellig.text()
            elif self.import_datum.text():
                record["faellig"] = self._faelligkeitsdatum(self.cfg,self.import_datum.text())
        return record

    def _original_laden(self, pfad):
        if self._original_doc is not None:
            self._original_doc.load(pfad)
        else:
            self.original_vorschau.load(pfad)

    def _geladen(self, daten):
        if self._import_geschlossen:
            return
        self.daten = daten
        self.hinweis.setText(daten["quelle"] + " · " + " ".join(daten["hinweise"]))
        self.typ_combo.setCurrentText(daten["typ"])
        self._load_record({"empfaenger": daten.get("empfaenger", {}), "items": daten["positionen"],
                           "bemerkung": daten["text"] if not daten["positionen"] else "",
                           "e_rechnung_import": daten.get("e_rechnung") or {}})
        self._referenz_kunde_laden()
        self._pos_refresh()
        self.import_nummer.setText(daten.get("quellnummer", ""))
        self.import_datum.setText(daten.get("datum", ""))
        self.import_faellig.setText(daten.get("faellig", ""))
        self._import_daten["quelle"] = daten["quelle"]
        if daten.get("e_rechnung"):
            self._import_daten["e_rechnung"] = daten["e_rechnung"]
            self._import_aktualisieren()
        if daten.get("vorschau_pdf"):
            self._original_laden(daten["vorschau_pdf"])
        self._import_bereit = True
        self.btn_ok.setEnabled(True)

    def _fehler(self, text):
        if self._import_geschlossen:
            return
        self.hinweis.setText("Erkennung nicht möglich: " + text + " · Daten können manuell eingegeben werden.")
        self._import_bereit = True
        self.btn_ok.setEnabled(True)

    def _import_aufraeumen(self, *_):
        self._import_geschlossen = True
        if getattr(self, "_original_doc", None) is not None:
            self._original_doc.close()
        self._import_temp.cleanup()

    def reject(self):
        if hasattr(self, "worker") and self.worker.isRunning():
            return
        super().reject()

    def closeEvent(self, event):
        if hasattr(self, "worker") and self.worker.isRunning():
            event.ignore()
        else:
            super().closeEvent(event)
            if event.isAccepted():
                self._import_aufraeumen()
