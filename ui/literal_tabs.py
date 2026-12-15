"""Registertitel sind Texte, keine Qt-Tastenkürzel (z. B. '& Vorlagen')."""
from PySide6.QtWidgets import QTabWidget


def _anzeigetext(text):
    return str(text).replace("&&", "&").replace("&", "&&")


class LiteralTabWidget(QTabWidget):
    """Ampersands sichtbar zeichnen und unveränderte logische Namen liefern."""

    def addTab(self, *args):
        return super().addTab(*args[:-1], _anzeigetext(args[-1]))

    def insertTab(self, *args):
        return super().insertTab(*args[:-1], _anzeigetext(args[-1]))

    def setTabText(self, index, text):
        super().setTabText(index, _anzeigetext(text))

    def tabText(self, index):
        return super().tabText(index).replace("&&", "&")
