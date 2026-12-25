"""Interaktiver Cocoa-Material-Smoke mit fiktiven Daten, kein Produktionsprofil.

Ausführen auf einem echten Mac: python tools/macos_glass_smoke.py
Weder Offscreen noch ein Windows-Test belegt echtes AppKit-Glas. Der Smoke
schließt nach manueller visueller Prüfung per nativer Fensterschaltfläche.
"""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette, QColor, QPainter
from PySide6.QtWidgets import (QApplication,QMainWindow,QWidget,QVBoxLayout,QHBoxLayout,
    QFrame,QLabel,QLineEdit,QComboBox,QTableWidget,QTableWidgetItem,QPushButton,QDialog)
from ui.fensterglas import erstelle_fensterglas, unterstuetzt

def main():
    if sys.platform!="darwin":
        print("Nur auf einem echten Mac mit Cocoa ausführbar.")
        return 2
    app=QApplication([])
    if not unterstuetzt("macos"):
        print("Cocoa/AppKit nicht verfügbar.")
        return 2
    p=QPalette(app.palette())
    p.setColor(QPalette.Window,QColor("#1e1e1e"))
    p.setColor(QPalette.Base,QColor("#2d2d2d"))
    p.setColor(QPalette.ToolTipBase,QColor("#252526"))
    p.setColor(QPalette.Text,QColor("#d4d4d4"))
    p.setColor(QPalette.WindowText,QColor("#d4d4d4"))
    p.setColor(QPalette.Link,QColor("#217346"))
    app.setPalette(p)
    class DemoWindow(QMainWindow):
        controller=None
        def closeEvent(self,event):
            if self.controller:
                self.controller.rahmen_stoppen()
            super().closeEvent(event)
            app.quit()
        def paintEvent(self, event):
            super().paintEvent(event)
            if self.controller:
                with QPainter(self) as painter:
                    painter.setCompositionMode(QPainter.CompositionMode_Source)
                    painter.fillRect(event.rect(),self.controller.kopf_toenung())
    w=DemoWindow()
    w.setWindowTitle("Sortware · Cocoa-Material-Test (fiktiv)")
    controller=erstelle_fensterglas(w,"macos","ausgewogen",palette_provider=app.palette)
    w.controller=controller
    shell=QWidget()
    w.setCentralWidget(shell)
    root=QVBoxLayout(shell)
    top=QFrame(); top.setObjectName("ribbonTopbar")
    row=QHBoxLayout(top)
    status=QLabel("Cocoa-Material wird geprüft")
    row.addWidget(status)
    stage=QComboBox()
    stage.addItems(["dezent","ausgewogen","deutlich"]);stage.setCurrentIndex(1)
    stage.currentTextChanged.connect(controller.stufe_setzen)
    row.addWidget(stage)
    root.addWidget(top)
    search=QLineEdit();search.setProperty("glasSuchfeld",True);search.setPlaceholderText("Fiktive Suche")
    root.addWidget(search)
    table=QTableWidget(3,2);table.setHorizontalHeaderLabels(["Nr.","Bezeichnung"])
    for i in range(3):
        table.setItem(i,0,QTableWidgetItem(str(i+1)))
        table.setItem(i,1,QTableWidgetItem("Testbeleg "+str(i+1)))
    root.addWidget(table)
    def dialog():
        d=QDialog(w);d.setWindowTitle("Fiktiver Dialog")
        layout=QVBoxLayout(d)
        layout.addWidget(QLabel("Dialog-Hintergrund und Auswahlliste prüfen"))
        combo=QComboBox();combo.addItems(["A","B","C"]);layout.addWidget(combo)
        d.exec()
    b=QPushButton("Testdialog");b.clicked.connect(dialog);root.addWidget(b)
    # Fiktives Streifenfenster statt Screenshot des echten Desktops.
    class StripeWindow(QWidget):
        def paintEvent(self,event):
            with QPainter(self) as painter:
                for x in range(0,self.width(),16):
                    painter.fillRect(x,0,16,self.height(),
                        QColor("#edcc76" if (x//16)%2 else "#32587c"))
    backdrop=StripeWindow();backdrop.setWindowTitle("Testmuster – keine Benutzerdaten")
    area=app.primaryScreen().availableGeometry()
    backdrop.setGeometry(area.adjusted(20,20,-20,-20))
    backdrop.show()
    w.resize(820,550)
    w.move(area.center()-w.rect().center())
    w.show()
    w.raise_()
    w.activateWindow()
    from PySide6.QtCore import QTimer
    def check():
        controller.aktualisieren()
        status.setText("Material angelegt; echte Unschärfe visuell prüfen" if controller.aktiv
                       else "Deckender Fallback – Material nicht aktiv")
        print(status.text())
    QTimer.singleShot(500,check)
    from PySide6.QtGui import QShortcut,QKeySequence
    s=QShortcut(QKeySequence("F11"),w);s.activated.connect(controller.arbeitsflaeche_umschalten)
    ret=app.exec()
    backdrop.close()
    return ret
if __name__=="__main__":
    raise SystemExit(main())
