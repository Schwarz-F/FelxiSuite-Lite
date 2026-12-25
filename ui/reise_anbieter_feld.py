"""Standard-Auswahlfeld für Anbieter mit unverändertem Freitextwert."""
from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QComboBox, QCompleter

from core.reise_anbieter import anbieter_vorschlaege


def anbieter_feld(editor, definition):
    if definition.get("typ") not in {"Text", "Auswahl"}:
        return editor._formular_feld_widget(definition)
    feld = QComboBox()
    feld.setEditable(True)
    feld.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    feld.setPlaceholderText("Anbieter auswählen oder eingeben")
    feld.lineEdit().setPlaceholderText("Anbieter auswählen oder eingeben")
    feld.setAccessibleName(definition["label"])
    feld.completer().setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
    feld.completer().setFilterMode(Qt.MatchFlag.MatchContains)
    feld._anbieter_auswahl = tuple(
        v.strip() for v in definition.get("optionen", "").split(",") if v.strip()
    ) if definition.get("typ") == "Auswahl" else ()
    feld.currentTextChanged.connect(editor._formular_geaendert)
    markieren = getattr(editor, "_mark_dirty", None)
    if markieren:
        feld.currentTextChanged.connect(markieren)
    return feld


def anbieter_aktualisieren(editor, feld, art):
    if not hasattr(feld, "_anbieter_auswahl"):
        return
    cfg = editor._aktive_formular_cfg()
    werte = tuple(dict.fromkeys((*anbieter_vorschlaege(cfg, art), *feld._anbieter_auswahl)))
    if werte == getattr(feld, "_anbieter_letzte_liste", None):
        return
    bisher = feld.currentText()
    with QSignalBlocker(feld), QSignalBlocker(feld.lineEdit()):
        feld.clear()
        feld.addItems(werte)
        feld.setCurrentIndex(-1)
        feld.setEditText(bisher)
    feld._anbieter_letzte_liste = werte
