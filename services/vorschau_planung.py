"""Gemeinsame, nebenwirkungsfreie Vorschau-Taktung fuer Beleg-/Vorlageneditor.

Die PDF-/Bon-Renderer behalten ihre bestehenden Druck- und Bindungswege.
Das Modul koordiniert nur Aenderungsserien und die Lebensdauer der Qt-Timer.
Qt wird erst bei tatsaechlicher Erstellung eines Widgets importiert.
"""
from __future__ import annotations

import sys


def dokument_intervall_ms(engine, *, plattform=None, eingebettet=False,
                          erste_anzeige=False):
    """Millisekunden zwischen letzter Eingabe und teurem Neurendern.

    ReportLab kann nahezu sofort neu rechnen; Word/LibreOffice wird bei
    Tippserien gebuendelt, damit sich keine Konvertierungsjobs stapeln.
    """
    plattform = sys.platform if plattform is None else plattform
    if eingebettet and not erste_anzeige:
        return 250
    if engine == 'reportlab':
        return 60 if erste_anzeige else 40
    return 1800 if plattform == 'darwin' else 1050


def vorlagen_intervall_ms(*, dateiaenderung=False):
    """Externes Word-Speichern braucht eine laengere Ruhephase."""
    return 900 if dateiaenderung else 350


def einzel_vorschau_timer(eltern, aufruf, intervall_ms):
    """Qt-Timer an das Widget binden und parallele Tipp-Auftraege buendeln.

    Die vorhandenen .start()/.stop()-Schnittstellen bleiben erhalten.
    """
    from PySide6.QtCore import QTimer

    timer = QTimer(eltern)
    timer.setSingleShot(True)
    timer.setInterval(int(intervall_ms))
    timer.timeout.connect(aufruf)
    return timer
