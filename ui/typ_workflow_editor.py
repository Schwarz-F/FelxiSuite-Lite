"""Workflow-Einstellungen einer Auftragsart; dieselbe Engine wie im Ablauf."""
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QGroupBox, QCheckBox,
                               QLabel, QGridLayout)
from core.workflow import workflow_fuer, save_workflow


class AuftragWorkflowEditor(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._name = ""
        self._auto = {}
        root = QVBoxLayout(self)
        root.setSpacing(10)
        root.addWidget(QLabel("Automatisch erzeugte Dokumente beim Auftragsabschluss:"))
        gruppe = QGroupBox("Automatische Folgedokumente")
        self.grid = QGridLayout(gruppe)
        root.addWidget(gruppe)
        self.cb_ls = QCheckBox("Rechnung kann auf Lieferschein folgen")
        self.cb_ln = QCheckBox("Rechnung kann auf Leistungsnachweis folgen")
        self.cb_quittung = QCheckBox("Bei Zahlung automatisch Quittung erstellen")
        for w in (self.cb_ls, self.cb_ln, self.cb_quittung):
            root.addWidget(w)
        root.addStretch()

    def laden(self, name):
        from core.doktypen import load_doktypen
        self._name = name
        for cb in self._auto.values():
            self.grid.removeWidget(cb)
            cb.deleteLater()
        self._auto.clear()
        cfg = workflow_fuer(name)
        candidates = sorted(n for n, c in load_doktypen().items()
                            if c.get("aktiv", True) and not c.get("intern")
                            and c.get("art") != "vertrag"
                            and n not in {"Bestellung", "Kassenbon", "Storno", "Abbruch"})
        for i, n in enumerate(candidates):
            cb = QCheckBox(n)
            cb.setChecked(n in cfg["auto_dokumente"])
            self._auto[n] = cb
            self.grid.addWidget(cb, i // 3, i % 3)
        self.cb_ls.setChecked("Lieferschein" in cfg["rechnung_auf"])
        self.cb_ln.setChecked("Leistungsnachweis" in cfg["rechnung_auf"])
        self.cb_quittung.setChecked(cfg["quittung_bei_zahlung"])

    def speichern(self):
        if not self._name:
            return
        save_workflow(self._name, {
            "auto_dokumente": [n for n, cb in self._auto.items() if cb.isChecked()],
            "rechnung_auf": [n for n, cb in (("Lieferschein", self.cb_ls),
                                              ("Leistungsnachweis", self.cb_ln)) if cb.isChecked()],
            "quittung_bei_zahlung": self.cb_quittung.isChecked(),
        })
