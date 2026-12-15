"""Scrollbare Bestätigung für Stornierung vieler Belege."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QLabel,
                               QPlainTextEdit, QDialogButtonBox)


def massenstorno_bestaetigen(parent, belegnummern):
    nummern = [str(n or "(ohne Nummer)") for n in belegnummern]
    dlg = QDialog(parent)
    dlg.setWindowTitle("Belege stornieren")
    dlg.setModal(True)
    dlg.resize(550, 430)
    dlg.setMinimumSize(360, 260)
    v = QVBoxLayout(dlg)
    label = QLabel(f"{len(nummern)} Beleg(e) wirklich stornieren?")
    label.setWordWrap(True)
    v.addWidget(label)
    hinweis = QLabel("Die ausgewählten Belege werden storniert und bleiben "
                     "für die Historie nachvollziehbar erhalten.")
    hinweis.setWordWrap(True)
    v.addWidget(hinweis)
    liste = QPlainTextEdit(dlg)
    liste.setReadOnly(True)
    liste.setPlainText("\n".join(nummern))
    liste.setMinimumHeight(120)
    v.addWidget(liste, 1)
    buttons = QDialogButtonBox(QDialogButtonBox.Yes | QDialogButtonBox.No, parent=dlg)
    buttons.button(QDialogButtonBox.Yes).setText("Ja, stornieren")
    buttons.button(QDialogButtonBox.No).setText("Nein")
    buttons.accepted.connect(dlg.accept)
    buttons.rejected.connect(dlg.reject)
    buttons.button(QDialogButtonBox.Yes).clicked.connect(dlg.accept)
    buttons.button(QDialogButtonBox.No).clicked.connect(dlg.reject)
    buttons.button(QDialogButtonBox.No).setDefault(True)
    v.addWidget(buttons, 0)
    return dlg.exec() == QDialog.Accepted
