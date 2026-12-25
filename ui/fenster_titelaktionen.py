"""Gemeinsamer Maximieren-/Wiederherstellen-Pfad der Titeloberflaechen."""
from PySide6.QtCore import QEvent, QObject, Qt


def maximieren_umschalten(fenster):
    """Glas-Arbeitsflaeche statt nativem Zoom mit inkompatiblen Rahmen."""
    glas = getattr(fenster, "fensterglas", None)
    if glas is not None and glas.arbeitsflaeche_verfuegbar():
        planen = getattr(glas, "_max_knopf_planen", None)
        if callable(planen):
            return planen()
        return glas.arbeitsflaeche_umschalten()
    if fenster.isFullScreen():
        verlassen = getattr(fenster, "_vollbild_umschalten", None)
        if callable(verlassen):
            verlassen()
        else:
            fenster.showNormal()
    elif fenster.isMaximized():
        fenster.showNormal()
    else:
        fenster.showMaximized()
    return True


class MarkenDoppelklick(QObject):
    """Qt-Clientpfad fuer die Marke, falls kein natives HTCAPTION greift."""
    def __init__(self, marke):
        super().__init__(marke)
        marke.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.MouseButtonDblClick and event.button() == Qt.LeftButton:
            if maximieren_umschalten(obj.window()):
                event.accept()
                return True
        return False


def marke_verbinden(*marken):
    for marke in marken:
        marke._fenster_doppelklick = MarkenDoppelklick(marke)
