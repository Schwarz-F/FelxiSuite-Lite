"""Workflow-Fortschritt-Dialog — dynamisch aus core.workflow.

Zeigt die Workflow-Schritte eines Belegs (keine fest codierte Liste:
core.workflow.workflow_schritte(rec) liefert die Schritte) und bietet
jeden offenen Schritt als Button an, der die bestehenden Aktionen
auslöst. Erledigte Schritte sind abgehakt und deaktiviert.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
                               QPushButton, QGroupBox, QMessageBox,
                               QScrollArea, QFrame, QWidget)

from ui.sizing import fit_to_screen
from core.workflow import workflow_schritte


class WorkflowFortschrittDialog(QDialog):
    """Schrittliste eines Belegs; Aktionen rufen Rückrufe (Callbacks)
    im Eigentümer-Tab auf — so bleibt die Dialoglogik frei von der
    Belege-Tabs-Logik und folgt rein der Workflow-Konfiguration."""

    def __init__(self, app, rec, aktionen, eltern=None):
        """aktionen: Dict typ -> callable(rec) für offene Schritte
        (z. B. 'Lieferschein': <fn>, 'Rechnung': <fn>, ...); 'bezahlt',
        'quittung', 'mahnung' sind eingebaute Aktions-Schlüssel."""
        super().__init__(eltern)
        self.app = app
        self.rec = rec
        self.aktionen = aktionen or {}
        self.neu_erstellt = None
        self.setWindowTitle("Workflow-Fortschritt — "
                            f"{rec.get('typ', '')} "
                            f"{rec.get('rechnungsnummer', '')}")
        fit_to_screen(self, 620, 560, min_w=480, min_h=380)
        self.setModal(True)

        v = QVBoxLayout(self)
        v.setSpacing(8)

        kopf = QLabel(
            f"{rec.get('typ', '')} {rec.get('rechnungsnummer', '')} — "
            "Schritte laut Workflow-Konfiguration "
            "(Dokumente & Vorlagen → Workflows):")
        kopf.setWordWrap(True)
        v.addWidget(kopf)

        # ---- Schrittliste (scrollbar, dynamisch) ----
        host = QWidget()
        sv = QVBoxLayout(host)
        sv.setContentsMargins(0, 0, 0, 0)
        sv.setSpacing(6)
        schritte = workflow_schritte(rec, app.belege_records)
        if not schritte:
            sv.addWidget(QLabel(
                "Für diesen Beleg sind keine weiteren Workflow-Schritte "
                "definiert."))
        for s in schritte:
            gb = QGroupBox(("✓ " if s.get("erstellt") else "")
                           + s["typ"]
                           + (f"  ({s['beschreibung']})"
                              if s.get("beschreibung") else ""))
            gv = QVBoxLayout(gb)
            gv.setContentsMargins(8, 4, 8, 4)
            if s.get("erstellt"):
                lbl = QLabel("erledigt")
                lbl.setStyleSheet("color: #6fbf92;")
                gv.addWidget(lbl)
            elif not s.get("moeglich", True):
                lbl = QLabel("noch nicht möglich (Voraussetzung fehlt: "
                             "Mutterdokument erstellen)")
                lbl.setStyleSheet("color: #d9a441;")
                gv.addWidget(lbl)
            else:
                aktion = s.get("aktion")
                callback = self.aktionen.get(s["typ"]) \
                    if aktion in (None, "erstellen") else \
                    self.aktionen.get(aktion)
                b = QPushButton(("Aktion ausführen" if aktion
                                 else "Ansehen/Öffnen"))
                b.clicked.connect(
                    lambda _=False, cb=callback, typ=s["typ"]:
                    self._ausfuehren(cb, typ))
                gv.addWidget(b)
            sv.addWidget(gb)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(host)
        v.addWidget(scroll, 1)

        br = QHBoxLayout()
        b_close = QPushButton("Schließen")
        b_close.setProperty("class", "secondary")
        b_close.clicked.connect(self.accept)
        br.addStretch()
        br.addWidget(b_close)
        v.addLayout(br)

    def _ausfuehren(self, callback, typ):
        if callback is None:
            QMessageBox.information(
                self, "Workflow",
                f"Für '{typ}' ist keine Aktion hinterlegt.")
            return
        try:
            neu = callback(self.rec)
        except Exception as exc:
            QMessageBox.warning(self, "Workflow", str(exc))
            return
        if neu:
            self.neu_erstellt = neu
            self.accept()
