"""Optionale schwergewichtige Pakete erst beim tatsächlichen Gebrauch laden."""

_openpyxl = None


def excel_bibliothek():
    """Lädt openpyxl höchstens einmal erfolgreich; ohne Paket: None.

    Bei fehlender Bibliothek bleibt ein späterer Installationsversuch möglich.
    """
    global _openpyxl
    if _openpyxl is None:
        try:
            import openpyxl as paket
        except ImportError:
            return None
        _openpyxl = paket
    return _openpyxl
