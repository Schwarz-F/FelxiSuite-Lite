"""Universelle Auswahl: Engine und registrierte Vorlage, keine Dateipfade."""
from PySide6.QtWidgets import QComboBox, QGridLayout, QLabel, QWidget, QSizePolicy
from documents.layouts import registrierte_vorlagen


class VorlagenSelector(QWidget):
    """Eine zentrale Logik für Dokumenttypen und Auftragsarten."""

    def __init__(self, parent=None):
        super().__init__(parent)
        form = QGridLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        form.setVerticalSpacing(10)
        form.setHorizontalSpacing(10)
        self.engine = QComboBox()
        self.engine.addItem("ReportLab (PDF direkt)", "reportlab")
        self.engine.addItem("Word (DOCX → PDF)", "word")
        self.vorlage = QComboBox()
        for combo in (self.engine, self.vorlage):
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(12)
        self.engine.currentIndexChanged.connect(self._vorlagen_erneuern)
        # A nested QFormLayout sometimes gave its two combo rows too little
        # height on Windows 125–175% display scaling, so the second label
        # appeared across the first combo. Grid rows have independent sizes.
        form.addWidget(QLabel("Ausgabeart:"), 0, 0)
        form.addWidget(self.engine, 0, 1)
        form.addWidget(QLabel("Registrierte Vorlage:"), 1, 0)
        form.addWidget(self.vorlage, 1, 1)
        form.setColumnStretch(1, 1)
        self.engine.setMinimumHeight(32)
        self.vorlage.setMinimumHeight(32)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        self._vorlagen_erneuern()

    def vorlagenaktion(self, knopf):
        self.layout().addWidget(knopf, 1, 2)

    def _vorlagen_erneuern(self, *_):
        bisher = self.vorlage.currentData()
        self.vorlage.blockSignals(True)
        self.vorlage.clear()
        for key, label in registrierte_vorlagen(self.engine.currentData()).items():
            self.vorlage.addItem(f"{label}  ({key})", key)
        idx = self.vorlage.findData(bisher)
        if idx < 0:
            idx = self.vorlage.findData("standard")
        if idx >= 0:
            self.vorlage.setCurrentIndex(idx)
        self.vorlage.blockSignals(False)

    def setzen(self, vorlage, engine="reportlab"):
        engine = "reportlab" if engine == "reportlab" else "word"
        idx = self.engine.findData(engine)
        self.engine.setCurrentIndex(max(0, idx))
        self._vorlagen_erneuern()
        idx = self.vorlage.findData(vorlage or "standard")
        if idx >= 0:
            self.vorlage.setCurrentIndex(idx)

    def auswahl(self):
        return ((self.vorlage.currentData() or "standard"),
                (self.engine.currentData() or "reportlab"))
