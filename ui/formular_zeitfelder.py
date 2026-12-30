"""Optionale Datum-/Uhrzeit-Eingaben ohne Aktivierungs-Checkboxen.

Leere Eingaben bleiben leer, solange sie nicht bewusst ausgewählt wurden.
Das Format für gespeicherte Daten bleibt TT.MM.JJJJ beziehungsweise HH:mm.
"""
from functools import lru_cache
from PySide6.QtCore import Qt, QDate, QTime, Signal, QRegularExpression, QSignalBlocker, QByteArray
from PySide6.QtGui import QIcon, QPixmap, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (
    QWidget, QHBoxLayout, QCalendarWidget, QLineEdit,
    QDialog, QVBoxLayout, QFormLayout, QDialogButtonBox, QTimeEdit
)


@lru_cache(maxsize=24)
def _feld_icon(art, farbe="#aebbb4"):
    """Gezeichnetes SVG-Symbol in der Eingabezeile, ohne Emoji und Extrabutton."""
    pfad = (
        '<rect x="3" y="5" width="18" height="16" rx="2"/>'
        '<path d="M7 3v4M17 3v4M3 10h18"/>'
        '<path d="M7 14h3M14 14h3M7 18h3"/>'
        if art == "datum" else
        '<circle cx="12" cy="12" r="9"/>'
        '<path d="M12 7v5l3.5 2"/>'
    )
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" '
           f'viewBox="0 0 24 24" fill="none" stroke="{farbe}" '
           f'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">{pfad}</svg>')
    pixmap = QPixmap(24, 24)
    pixmap.fill(Qt.transparent)
    maler = QPainter(pixmap)
    QSvgRenderer(QByteArray(svg.encode("utf-8"))).render(maler)
    maler.end()
    return QIcon(pixmap)


class DatumEingabe(QLineEdit):
    """Datumseingabe mit festen Trennern; acht Ziffern reichen aus."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setInputMask("00.00.0000;_")
        self.setPlaceholderText("TT.MM.JJJJ")
        self.setToolTip("Datum direkt als 8 Ziffern eingeben, z. B. 08112026")

    def text(self):
        from core.formular_eingaben import normalisiere_datum
        return normalisiere_datum(super().text())

    def setText(self, value):
        from core.formular_eingaben import normalisiere_datum
        value = normalisiere_datum(value)
        super().setText(value)


def datum_im_kalender_waehlen(parent, wert="", *, min_date=None, max_date=None, titel=None):
    """Ein Datum im gemeinsamen nativen Sortware-Kalender auswählen."""
    dlg = QDialog(parent)
    dlg.setWindowTitle(titel or "Datum auswählen")
    dlg.setMinimumWidth(350)
    lay = QVBoxLayout(dlg)
    kalender = QCalendarWidget(dlg)
    kalender.setGridVisible(False)
    kalender.setVerticalHeaderFormat(QCalendarWidget.NoVerticalHeader)
    kalender.setNavigationBarVisible(True)
    kalender.setFirstDayOfWeek(Qt.Monday)
    kalender.setMinimumSize(325, 295)
    kalender.setStyleSheet("""
        QCalendarWidget { border: none; background: palette(base); }
        QCalendarWidget QWidget#qt_calendar_navigationbar {
            background: palette(button); border-radius: 8px; }
        QCalendarWidget QToolButton {
            color: palette(button-text); background: palette(button);
            border: none; border-radius: 6px; padding: 7px; }
        QCalendarWidget QToolButton:hover { background: palette(highlight); }
        QCalendarWidget QAbstractItemView {
            color: palette(text); background: palette(base); border: none;
            selection-background-color: palette(link);
            selection-color: palette(highlighted-text); outline: none; }
    """)
    current = QDate.fromString(wert.strip(), "dd.MM.yyyy")
    if not current.isValid():
        current = QDate.fromString(wert.strip(), "yyyy-MM-dd")
    if min_date is not None:
        kalender.setMinimumDate(min_date)
    if max_date is not None:
        kalender.setMaximumDate(max_date)
    kalender.setSelectedDate(current if current.isValid() else QDate.currentDate())
    lay.addWidget(kalender)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.accepted.connect(dlg.accept)
    buttons.rejected.connect(dlg.reject)
    kalender.activated.connect(dlg.accept)
    lay.addWidget(buttons)
    if dlg.exec() == QDialog.Accepted:
        return kalender.selectedDate()
    return None



class VertragsDatumEingabe(QLineEdit):
    """Bewahrt auch unvollständige Altentwürfe; Kalender schreibt ISO."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setPlaceholderText("JJJJ-MM-TT")
        aktion = self.addAction(_feld_icon("datum"), QLineEdit.TrailingPosition)
        aktion.setToolTip("Datum im Kalender auswählen")
        aktion.triggered.connect(self._dialog)

    def _dialog(self):
        datum = datum_im_kalender_waehlen(self, self.text())
        if datum is not None:
            self.setText(datum.toString("yyyy-MM-dd"))


class DatumFeld(QWidget):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(5)
        self.auswahl = DatumEingabe(self)
        row.addWidget(self.auswahl, 1)
        self.kalender = self.auswahl.addAction(
            _feld_icon("datum"), QLineEdit.TrailingPosition)
        self.kalender.setToolTip("Datum im Kalender auswählen")
        self.kalender.triggered.connect(self._dialog)
        self.auswahl.textChanged.connect(self._datum_geaendert)
        self._status()

    def _status(self):
        pass  # Kein separater Löschbutton; Text über Tastatur entfernen.

    def _datum_geaendert(self, _value):
        self._status()
        self.changed.emit()

    def _dialog(self):
        datum = datum_im_kalender_waehlen(self, self.auswahl.text())
        if datum is not None:
            self.setText(datum.toString("dd.MM.yyyy"))

    def text(self):
        value = self.auswahl.text().strip()
        date = QDate.fromString(value, "dd.MM.yyyy")
        return date.toString("dd.MM.yyyy") if date.isValid() else ""

    def setText(self, value):
        value = str(value or "").strip()
        date = QDate.fromString(value, "dd.MM.yyyy")
        if not date.isValid():
            date = QDate.fromString(value[:10], "yyyy-MM-dd")
        self.auswahl.setText(date.toString("dd.MM.yyyy") if date.isValid() else "")
        self._status()


class DatumIsoFeld(DatumFeld):
    """Datum mit Inline-Kalender, aber ISO-Speicherung für Personal/Zeiten.

    Anzeige TT.MM.JJJJ; nach außen bleibt .text() YYYY-MM-DD. Alte SQLite-
    Datensätze und DATEV-/Zeitkontoschnittstellen ändern sich dadurch nicht.
    """
    def text(self):
        wert = super().text()
        datum = QDate.fromString(wert, "dd.MM.yyyy")
        return datum.toString("yyyy-MM-dd") if datum.isValid() else ""


class UhrzeitFeld(QWidget):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(5)
        from ui.zeit_eingabe import ZeitEingabe
        self.auswahl = ZeitEingabe(parent=self)
        row.addWidget(self.auswahl, 1)
        self.zeit_waehlen = self.auswahl.addAction(
            _feld_icon("zeit"), QLineEdit.TrailingPosition)
        self.zeit_waehlen.setToolTip("Uhrzeit auswählen")
        self.zeit_waehlen.triggered.connect(self._dialog)
        self.auswahl.textChanged.connect(self._zeit_geaendert)
        self._status()

    def _status(self):
        pass  # Kein separater Löschbutton; Text über Tastatur entfernen.

    def _zeit_geaendert(self, _value):
        self._status()
        self.changed.emit()

    def _dialog(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Uhrzeit auswählen")
        lay = QVBoxLayout(dlg)
        form = QFormLayout()
        from ui.zeit_eingabe import ZeitEingabe
        auswahl = ZeitEingabe(parent=dlg)
        current = QTime.fromString(self.auswahl.text().strip(), "HH:mm")
        auswahl.setText((current if current.isValid() else QTime(9, 0)).toString("HH:mm"))
        form.addRow("Uhrzeit:", auswahl)
        lay.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        lay.addWidget(buttons)
        if dlg.exec() == QDialog.Accepted:
            self.setText(auswahl.text())

    def text(self):
        zeit = self.auswahl.text().strip()
        return zeit if QTime.fromString(zeit, "HH:mm").isValid() else ""

    def setText(self, value):
        from ui.zeit_eingabe import normalisiere_uhrzeit
        value = normalisiere_uhrzeit(value)
        value = str(value or "").strip()
        zeit = QTime.fromString(value, "HH:mm")
        if not zeit.isValid():
            zeit = QTime.fromString(value, "H:mm")
        self.auswahl.setText(zeit.toString("HH:mm") if zeit.isValid() else "")
        self._status()
