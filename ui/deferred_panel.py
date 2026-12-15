"""Nicht sichtbare Einstellungsseiten erst beim ersten Anzeigen aufbauen.

Die Hülle bleibt dieselbe QWidget-Instanz: Qt-Navigation, Unterseiten,
ScrollAreas und Ribbon-Referenzen ändern sich nach dem Laden nicht.
Alle Widgets entstehen weiterhin synchron im Qt-Hauptthread; Datenbank-
und GUI-Arbeit wird ausdrücklich NICHT in einen Worker verschoben.
"""
from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel, QPushButton


class DeferredPanel(QWidget):
    """Stabile QWidget-Hülle mit genau einmaliger, verzögerter Initialisierung."""

    def __init__(self, factory, title, parent=None):
        super().__init__(parent)
        self._factory = factory
        self._title = title
        self._content = None
        self._loading = False
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._message = QLabel(f"{title} wird beim Öffnen geladen …")
        self._message.setWordWrap(True)
        self._layout.addWidget(self._message)
        self._retry = QPushButton("Erneut laden")
        self._retry.hide()
        self._retry.clicked.connect(self.ensure_loaded)
        self._layout.addWidget(self._retry)
        self._layout.addStretch(1)

    def showEvent(self, event):
        super().showEvent(event)
        self.ensure_loaded()

    def ensure_loaded(self):
        """Lädt höchstens einmal erfolgreich; nach Fehler ist Retry möglich."""
        if self._content is not None or self._loading:
            return self._content
        self._loading = True
        try:
            content = self._factory()
            if not isinstance(content, QWidget):
                raise TypeError("Seitenfabrik hat kein QWidget zurückgegeben")
        except Exception as exc:
            self._message.setText(f"{self._title} konnte nicht geladen werden: {exc}")
            self._retry.show()
            return None
        finally:
            self._loading = False
        self._content = content
        self._message.hide()
        self._retry.hide()
        # Der bisherige flexible Lade-Platzhalter darf nach dem Laden nicht
        # die halbe Fensterhöhe reservieren (Qt teilt sonst 1:1 auf).
        while self._layout.count():
            item = self._layout.takeAt(0)
            widget = item.widget()
            if widget is not None and widget not in (self._message, self._retry):
                widget.setParent(None)
        self._layout.addWidget(content, 1)
        return content
