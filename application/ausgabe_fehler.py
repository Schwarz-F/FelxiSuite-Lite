"""Fachliche Ausgangszustände für Druck und Export, unabhängig von Qt.

Ein Auftrag gilt nur dann als erfolgreich, wenn die Ausgabe gestartet bzw.
die Datei erzeugt wurde. Der tatsächliche physische Druck kann vom
Drucksystem nicht garantiert werden.
"""


class AusgabeNichtAusgefuehrt(RuntimeError):
    """Die Ausgabe wurde nicht an das Ziel übergeben."""


class AusgabeAbgebrochen(AusgabeNichtAusgefuehrt):
    """Der Benutzer hat einen Druck-/Speicherdialog abgebrochen."""
