"""Gemeinsame freie Suche und optionale inklusive Datumsgrenzen für Kassenlisten."""
from datetime import date, datetime

from PySide6.QtCore import QEvent, QSize, Signal
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QBoxLayout, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from ui.formular_zeitfelder import DatumEingabe, _feld_icon, datum_im_kalender_waehlen


def filter_tag(wert):
    if isinstance(wert, datetime):
        return wert.date()
    if isinstance(wert, date):
        return wert
    text = str(wert or "").strip()
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        try:
            return datetime.strptime(text[:10], "%d.%m.%Y").date()
        except ValueError:
            return None


class _FilterDatum(DatumEingabe):
    def __init__(self, grenze, parent=None):
        super().__init__(parent)
        self.kalender = self.addAction(self._symbol(), QLineEdit.ActionPosition.TrailingPosition)
        self.kalender.setText(grenze + "-Datum im Kalender auswählen")
        self.kalender.setToolTip(self.kalender.text())
        self.kalender.triggered.connect(self._kalender_oeffnen)
        self.setClearButtonEnabled(True)
        self.setMinimumWidth(118)
        self.setMaximumWidth(145)

    def _symbol(self):
        return _feld_icon("datum", self.palette().color(QPalette.ColorRole.Text).name())

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange and hasattr(self, "kalender"):
            self.kalender.setIcon(self._symbol())

    def _kalender_oeffnen(self):
        datum = datum_im_kalender_waehlen(self, self.text())
        if datum is not None:
            self.setText(datum.toString("dd.MM.yyyy"))


class KassenFilter(QWidget):
    geaendert = Signal()

    def __init__(self, platzhalter="Suchen …", parent=None, *, zusatz=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(3)
        row = QHBoxLayout()
        self.suche = QLineEdit()
        self.suche.setProperty("glasSuchfeld", True)
        self.suche.setPlaceholderText(platzhalter)
        self.suche.setAccessibleName("Freitextsuche")
        self.suche.setClearButtonEnabled(True)
        row.addWidget(self.suche, 1)
        self.von, self.bis = _FilterDatum("Von"), _FilterDatum("Bis")
        for grenze in (self.von, self.bis):
            grenze.setProperty("glasSuchfeld", True)
        for text, widget in (("Von", self.von), ("Bis", self.bis)):
            widget.setAccessibleName(text + " (einschließlich)")
            widget.setToolTip(text + " einschließlich (TT.MM.JJJJ); leer = ohne Grenze")
            label = QLabel(text)
            label.setBuddy(widget)
            row.addWidget(label)
            row.addWidget(widget)
        self._zusatz = zusatz
        self._filterzeilen = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._filterzeilen.addLayout(row, 1)
        if zusatz is not None:
            self._filterzeilen.addWidget(zusatz)
        v.addLayout(self._filterzeilen)
        self.warnung = QLabel()
        self.warnung.setWordWrap(True)
        self.warnung.hide()
        v.addWidget(self.warnung)
        for widget in (self.suche, self.von, self.bis):
            widget.textChanged.connect(self._geaendert)

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        if self._zusatz is not None:
            # Qt muss erst unter die horizontale Mindestbreite kommen
            # können, damit der Zusatzfilter in die zweite Zeile wechselt.
            return QSize(min(410, hint.width()), hint.height())
        return hint

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._zusatz is not None:
            richtung = (QBoxLayout.Direction.TopToBottom if event.size().width() < 640
                        else QBoxLayout.Direction.LeftToRight)
            if self._filterzeilen.direction() != richtung:
                self._filterzeilen.setDirection(richtung)

    @staticmethod
    def _angegeben(widget):
        return any(zeichen.isdigit() for zeichen in QLineEdit.text(widget))

    def aktiv(self):
        return bool(self.suche.text().strip() or self._angegeben(self.von) or self._angegeben(self.bis))

    def _grenzen(self):
        von, bis = filter_tag(self.von.text()), filter_tag(self.bis.text())
        if (self._angegeben(self.von) and von is None) or (self._angegeben(self.bis) and bis is None):
            return von, bis, "Bitte ein vollständiges Datum eingeben."
        if von and bis and von > bis:
            return von, bis, "Von darf nicht nach Bis liegen."
        return von, bis, ""

    def _geaendert(self, *_):
        meldung = self._grenzen()[2]
        self.warnung.setText(meldung)
        self.warnung.setVisible(bool(meldung))
        self.geaendert.emit()

    def matcher(self):
        """Eingaben einmal auswerten, nicht für jede geladene Buchung."""
        terms = self.suche.text().casefold().split()
        von, bis, fehler = self._grenzen()

        def passt(text, zeitwert):
            if fehler or (terms and not all(term in str(text).casefold() for term in terms)):
                return False
            if not von and not bis:
                return True
            tag = filter_tag(zeitwert)
            return tag is not None and (not von or tag >= von) and (not bis or tag <= bis)

        return passt

    def passt(self, text, zeitwert):
        return self.matcher()(text, zeitwert)
