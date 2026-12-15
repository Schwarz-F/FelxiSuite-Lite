"""Kompakte Aktionszeilen ohne abgeschnittene Buttons.

Hält die ursprünglichen QPushButtons mitsamt ihren Signalverbindungen am Leben.
Die Kopien im Menü delegieren auf .click(), sodass Berechtigungen und
vorhandene Handler unverändert bleiben. Kein horizontaler Scrollzwang.
"""
from PySide6.QtWidgets import QToolButton, QMenu


class ActionOverflow:
    def __init__(self, layout, buttons, *, grenze=1050, behalten=2, immer_kompakt=False):
        self.buttons = tuple(buttons)
        self.grenze = grenze
        self.behalten = behalten
        self.immer_kompakt = immer_kompakt
        self.more = QToolButton()
        self.more.setText('Weitere Aktionen')
        self.more.setPopupMode(QToolButton.InstantPopup)
        self.menu = QMenu(self.more)
        self.more.setMenu(self.menu)
        self.actions = []
        for button in self.buttons:
            action = self.menu.addAction(button.text())
            action.setToolTip(button.toolTip())
            action.triggered.connect(lambda _checked=False, b=button: b.click())
            self.actions.append(action)
        layout.addWidget(self.more)
        self.aktualisieren(grenze + 1)

    def aktualisieren(self, breite):
        kompakt = self.immer_kompakt or breite < self.grenze
        verborgen = False
        for i, (button, action) in enumerate(zip(self.buttons, self.actions)):
            verstecken = kompakt and i >= self.behalten
            button.setHidden(verstecken)
            action.setVisible(verstecken)
            action.setEnabled(button.isEnabled())
            verborgen |= verstecken
        self.more.setVisible(verborgen)
