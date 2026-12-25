"""Gemeinsame, platzsparende Oberflaeche fuer Dokument- und Auftragsarten.

Die Logik zum Speichern der jeweiligen Registry bleibt in den Panels.
Dieses Modul behandelt nur die Darstellung und Bedienung.
"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QFormLayout, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QScrollArea, QSizePolicy, QSplitter, QTabWidget, QDialog,
    QVBoxLayout, QWidget,
)


TAB_TEXTE = {
    "Allgemein": ("Grundeinstellungen", "Name, Nummerierung und grundlegende Angaben festlegen."),
    "Verhalten": ("Verhalten", "Bestimmen, welche Funktionen bei diesem Typ erlaubt sind."),
    "Nach-Erstellung": ("Nach dem Erstellen", "Was nach dem Speichern eines Dokuments vorgeschlagen wird."),
    "Bezeichnung & Status": ("Bezeichnung und Status", "Texte und Statuswerte fuer neu erstellte Dokumente."),
    "PDF & Editor": ("Ausgabe und Editor", "Word- oder PDF-Vorlage und sichtbare Eingabebereiche waehlen."),
    "Word & PDF": ("Word und PDF", "Vorlage fuer die Ausgabe dieser Auftragsart waehlen."),
}


def erstelle_teiler(layout, tabelle):
    """Registry als kompakte Liste oberhalb eines skalierbaren Editors."""
    splitter = QSplitter(Qt.Vertical)
    splitter.setObjectName("registryEditorSplitter")
    splitter.setHandleWidth(5)
    splitter.setStyleSheet("QSplitter#registryEditorSplitter::handle:vertical { background: transparent; }")
    splitter.setChildrenCollapsible(False)
    splitter.setStretchFactor(0, 0)
    splitter.setStretchFactor(1, 1)
    tabelle.setMinimumHeight(145)
    tabelle.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
    tabelle.setWordWrap(False)
    tabelle.verticalHeader().setDefaultSectionSize(31)
    splitter.addWidget(tabelle)
    layout.addWidget(splitter, 1)
    return splitter


def editor_einsetzen(splitter, editor, tabs):
    editor.setMinimumHeight(350)
    splitter.addWidget(editor)
    editor.setVisible(False)
    tabs.setDocumentMode(True)
    tabs.setUsesScrollButtons(True)
    tabs.setElideMode(Qt.ElideNone)
    tabs.tabBar().setExpanding(False)
    tabs.tabBar().setDrawBase(False)
    for i in range(tabs.count()):
        tabs.setTabToolTip(i, tabs.tabText(i))
    # Bei kleinen Fenstern duerfen die Listenhoehen nicht den Editor verdraengen.
    splitter.setSizes([225, 760])


def editor_zeigen(splitter):
    """Bei jedem Oeffnen einen nutzbaren Splitter-Zustand herstellen."""
    hoehe = max(splitter.height(), 670)
    listen_hoehe = min(260, max(165, hoehe // 4))
    splitter.setSizes([listen_hoehe, max(390, hoehe - listen_hoehe)])


from ui.literal_tabs import LiteralTabWidget


class RegistryTabWidget(LiteralTabWidget):
    sichtbarkeitGeaendert = Signal(int, bool)

    def setTabVisible(self, index, sichtbar):
        was_sichtbar = self.isTabVisible(index)
        super().setTabVisible(index, sichtbar)
        if was_sichtbar != bool(sichtbar):
            self.sichtbarkeitGeaendert.emit(index, bool(sichtbar))


def _durchgehende_registerleiste(dialog, tabs, layout):
    from PySide6.QtWidgets import QTabBar
    leiste = QTabBar(dialog)
    leiste.setObjectName("registryEditorRegister")
    leiste.setDocumentMode(True)
    leiste.setUsesScrollButtons(True)
    leiste.setExpanding(False)
    leiste.setDrawBase(False)
    leiste.setStyleSheet(tabs.styleSheet())
    for i in range(tabs.count()):
        titel = tabs.tabText(i)
        leiste.addTab(titel.replace("&", "&&"))
        leiste.setTabToolTip(i, titel)
        leiste.setTabVisible(i, tabs.isTabVisible(i))
        leiste.setTabEnabled(i, tabs.isTabEnabled(i))
    leiste.setCurrentIndex(tabs.currentIndex())
    leiste.currentChanged.connect(tabs.setCurrentIndex)
    tabs.currentChanged.connect(leiste.setCurrentIndex)
    tabs.sichtbarkeitGeaendert.connect(leiste.setTabVisible)
    tabs.tabBar().hide()
    layout.insertWidget(0, leiste)
    dialog.registerleiste = leiste


class RegistryEditorDialog(QDialog):
    platzGeaendert = Signal()

    def showEvent(self, event):
        super().showEvent(event)
        if self.property("festeRegister"):
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, self, self._fensterrahmen_begrenzen)

    def _fensterrahmen_begrenzen(self):
        if not self.isVisible():
            return
        arbeitsflaeche = self.screen().availableGeometry().adjusted(10, 10, -10, -10)
        rahmen = self.frameGeometry()
        ränder_x = max(0, rahmen.width() - self.width())
        ränder_y = max(0, rahmen.height() - self.height())
        self.resize(min(self.width(), arbeitsflaeche.width() - ränder_x),
                    min(self.height(), arbeitsflaeche.height() - ränder_y))
        rahmen = self.frameGeometry()
        x = max(arbeitsflaeche.left(), min(rahmen.left(), arbeitsflaeche.right() - rahmen.width() + 1))
        y = max(arbeitsflaeche.top(), min(rahmen.top(), arbeitsflaeche.bottom() - rahmen.height() + 1))
        self.move(x, y)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.platzGeaendert.emit()


class RegistryEditorInhalt(QWidget):
    """Titel für den Fensterrahmen ohne zweite, mitscrollende Überschrift."""
    def __init__(self, titel, parent=None):
        super().__init__(parent)
        self._titel = titel

    def title(self):
        return self._titel

    def setTitle(self, titel):
        self._titel = titel


def _formularseiten_scrollen(tabs):
    from PySide6.QtCore import QSignalBlocker
    with QSignalBlocker(tabs):
        vorher = tabs.currentIndex()
        for i in range(tabs.count()):
            page = tabs.widget(i)
            form = page.layout()
            if not isinstance(form, QFormLayout):
                continue  # Formular-Designer, Listen und Mail haben eigene Größenlogik.
            form.setContentsMargins(16, 14, 16, 12)
            form.setHorizontalSpacing(16)
            form.setVerticalSpacing(7)
            form.setFormAlignment(Qt.AlignLeft | Qt.AlignTop)
            # Die Dropdownliste darf breite Einträge vollständig zeigen,
            # aber der geschlossene Picker darf insbesondere bei breiten
            # Systemschriftmetriken die ganze Formularseite nicht aufspreizen.
            from PySide6.QtWidgets import QComboBox
            for combo in page.findChildren(QComboBox):
                if combo.minimumWidth() != combo.maximumWidth():
                    policy = combo.sizePolicy()
                    policy.setHorizontalPolicy(QSizePolicy.Ignored)
                    combo.setSizePolicy(policy)
                    combo.setMinimumWidth(max(100, combo.minimumWidth()))
                    combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
                    combo.setMinimumContentsLength(8)
            name = tabs.tabText(i)
            tabs.removeTab(i)
            scroll = QScrollArea()
            scroll.setObjectName("registryEditorPageScroll")
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setWidgetResizable(True)
            scroll.setWidget(page)
            tabs.insertTab(i, scroll, name)
        tabs.setCurrentIndex(vorher)


def editor_dialog_einsetzen(parent, editor, tabs, *, preview=None, aktionen=None,
                            feste_register=False):
    """Eigenständiges modales Editorfenster statt eingeklemmtem Splitter.

    Die bereits aufgebauten Formularseiten behalten ihren Widgetbaum und
    Signalverbindungen; nur ihr äußerer Container wird in den Dialog gehängt.
    """
    from ui.sizing import fit_to_screen
    dialog = RegistryEditorDialog(parent)
    dialog.setObjectName("registryEditorDialog")
    dialog.setModal(True)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(8, 8, 8, 8)
    layout.setSpacing(0)
    if feste_register:
        dialog.setProperty("festeRegister", True)
        _formularseiten_scrollen(tabs)
        scroller = editor
    else:
        scroller = QScrollArea(dialog)
        scroller.setObjectName("registryEditorAdaptiveScroll")
        scroller.setFrameShape(QFrame.NoFrame)
        scroller.setWidgetResizable(True)
        scroller.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroller.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroller.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        scroller.setMinimumSize(0, 0)
        scroller.setWidget(editor)
    if preview is None:
        layout.addWidget(scroller, 1)
    else:
        splitter = QSplitter(Qt.Horizontal, dialog)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(scroller)
        splitter.addWidget(preview)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([850, 470])
        layout.addWidget(splitter, 1)
    if aktionen is not None:
        # Der Dialogfuß ist niemals Teil der scrollbaren Formulare.
        layout.setSpacing(6)
        layout.addLayout(aktionen)
    tabs.setDocumentMode(True)
    tabs.setUsesScrollButtons(True)
    tabs.setElideMode(Qt.ElideNone)
    tabs.tabBar().setExpanding(False)
    tabs.tabBar().setDrawBase(False)
    for i in range(tabs.count()):
        tabs.setTabToolTip(i, tabs.tabText(i))
    if feste_register:
        _durchgehende_registerleiste(dialog, tabs, layout)

        def auf_arbeitsflaeche():
            fit_to_screen(dialog, 1240, 770, min_w=540, min_h=400)
            for i in range(tabs.count()):
                page = tabs.widget(i)
                if isinstance(page, QScrollArea):
                    page.verticalScrollBar().setValue(0)
                    page.horizontalScrollBar().setValue(0)

        dialog._sortware_resize = auf_arbeitsflaeche
        auf_arbeitsflaeche()
        editor.hide()
        return dialog

    if aktionen is not None:
        # Auf diesem Dialog ändern weder Seitenminimum noch PDF/Bon den
        # Fensterrahmen. Nur beim Öffnen auf die aktuelle Arbeitsfläche passen.
        def auf_arbeitsflaeche():
            fit_to_screen(dialog, 1260, 750, min_w=540, min_h=400)
            scroller.horizontalScrollBar().setValue(0)
            scroller.verticalScrollBar().setValue(0)

        dialog._sortware_resize = auf_arbeitsflaeche
        def scroll_position_zuruecksetzen(*_):
            scroller.horizontalScrollBar().setValue(0)
            scroller.verticalScrollBar().setValue(0)
        tabs.currentChanged.connect(scroll_position_zuruecksetzen)
        auf_arbeitsflaeche()
        editor.hide()
        return dialog

    # Breite und Höhe richten sich nach der aktiven Seite – kurze
    # Stammdatenmasken belegen nicht mehr die gesamte Arbeitsfläche.
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QTimer
    from shiboken6 import isValid
    import weakref
    # Ein ausstehender Timer darf nach Schließen des modalen Dialogs
    # nicht mehr auf das bereits freigegebene QTabWidget zugreifen.
    tabs_ref = weakref.ref(tabs)
    dialog_ref = weakref.ref(dialog)
    def groesse_aktualisieren(*_):
        aktive_tabs = tabs_ref()
        aktiver_dialog = dialog_ref()
        if (aktive_tabs is None or aktiver_dialog is None
                or not isValid(aktive_tabs) or not isValid(aktiver_dialog)):
            return
        page = aktive_tabs.currentWidget()
        title = aktive_tabs.tabText(aktive_tabs.currentIndex()) if aktive_tabs.count() else ""
        screen = aktiver_dialog.screen() or QApplication.primaryScreen()
        area = screen.availableGeometry() if screen else None
        max_w = max(320, int(area.width() * .93)) if area else 1450
        max_h = max(320, int(area.height() * .93)) if area else 950
        # Der alte Editor verwendete 850 px unabhängig von Display-Skalierung
        # und Labelbreiten. Bei hohem DPI-Faktor wurden Felder dadurch links
        # abgeschnitten, teilweise blieb die horizontale Scrollbar verschoben.
        grundbreite = 1110 if title in ("Formular & Variablen", "Bon-Druck") else 970
        content_hint = page.sizeHint() if page is not None else scroller.sizeHint()
        ziel_w = max(grundbreite, content_hint.width() + 85)
        if preview is not None and not preview.isHidden():
            ziel_w += 470
        # Der Dialog wächst höchstens bis zur freien Bildschirmfläche; die
        # Formulare behalten den Scrollbereich, die Fußleiste bleibt sichtbar.
        ziel_h = min(max_h, max(620, content_hint.height() + 160))
        aktiver_dialog.setMinimumSize(min(550, max_w), min(420, max_h))
        aktiver_dialog.resize(min(max_w, ziel_w), ziel_h)
        scroller.horizontalScrollBar().setValue(0)
    tabs.currentChanged.connect(lambda _: QTimer.singleShot(0, groesse_aktualisieren))
    dialog._sortware_resize = groesse_aktualisieren
    fit_to_screen(dialog, 1010, 690, min_w=480, min_h=360)
    editor.hide()
    return dialog

def kompakte_formulare(tabs, breite=860):
    """Formularseiten sicher darstellen, ohne ihre Widgets neu zu parenten.

    Frühere Implementierung baute für jede QFormLayout-Seite einen weiteren
    QWidget-Baum, was auf Windows unsichtbare/leere Tabs verursachte. Die
    ursprünglichen Seiten bleiben nun DIREKT im QTabWidget. Nur Felder werden
    auf lesbare Breiten begrenzt. Qt rendert sie so an ihrem Originalplatz.
    """
    from PySide6.QtWidgets import QComboBox, QLineEdit, QPlainTextEdit
    for i in range(tabs.count()):
        seite = tabs.widget(i)
        formular = seite.layout()
        if not isinstance(formular, QFormLayout):
            continue
        formular.setContentsMargins(22, 22, 22, 16)
        formular.setHorizontalSpacing(20)
        formular.setRowWrapPolicy(QFormLayout.WrapLongRows)
        formular.setVerticalSpacing(12)
        formular.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
        formular.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for widget_type in (QLineEdit, QComboBox, QPlainTextEdit):
            for edit in seite.findChildren(widget_type):
                if edit.maximumWidth() >= 16777215:
                    edit.setMaximumWidth(min(520, breite))
                if edit.maximumWidth() >= 320 and edit.minimumWidth() < 260:
                    edit.setMinimumWidth(0)
    tabs.setCurrentIndex(0)


def registry_symbolknopf(parent, symbol, beschriftung, aktion):
    from PySide6.QtCore import QSize
    from PySide6.QtWidgets import QPushButton
    from ui.ribbon import ICONS
    from ui.shell import svg_icon

    knopf = QPushButton(parent)
    knopf.setProperty("class", "secondary")
    knopf.setIcon(svg_icon(ICONS[symbol], "#72ad92", 18))
    knopf.setIconSize(QSize(18, 18))
    knopf.setFixedSize(32, 32)
    knopf.setToolTip(beschriftung)
    knopf.setAccessibleName(beschriftung)
    knopf.setAutoDefault(False)
    knopf.clicked.connect(aktion)
    return knopf


def folgetypen_raster(namen, erzeugen, spalten=4):
    """Erreichbare Chips in Zeilen nach verfügbarer Breite statt fixer Spalten."""
    from PySide6.QtCore import QRect, QSize
    from PySide6.QtWidgets import QLayout

    class ChipLayout(QLayout):
        def __init__(self, parent):
            super().__init__(parent)
            self.items = []
            self.setContentsMargins(0, 0, 0, 0)
            self.setSpacing(7)

        def addItem(self, item):
            self.items.append(item)

        def count(self):
            return len(self.items)

        def itemAt(self, index):
            return self.items[index] if 0 <= index < len(self.items) else None

        def takeAt(self, index):
            return self.items.pop(index) if 0 <= index < len(self.items) else None

        def hasHeightForWidth(self):
            return True

        def minimumSize(self):
            return QSize(max((i.minimumSize().width() for i in self.items), default=0),
                         max((i.minimumSize().height() for i in self.items), default=0))

        def sizeHint(self):
            minimum = self.minimumSize()
            breite = min(660, minimum.width() * spalten + self.spacing() * (spalten - 1))
            return QSize(breite, self.heightForWidth(breite))

        def setGeometry(self, rect):
            super().setGeometry(rect)
            self._ordnen(rect, True)

        def heightForWidth(self, breite):
            return self._ordnen(QRect(0, 0, breite, 0), False)

        def _ordnen(self, rect, anwenden):
            x = y = h = 0
            abstand = self.spacing()
            for item in self.items:
                w, zeilenhoehe = item.sizeHint().width(), item.sizeHint().height()
                if x and x + w > rect.width():
                    y += h + abstand
                    x = h = 0
                if anwenden:
                    item.setGeometry(QRect(rect.x() + x, rect.y() + y, w, zeilenhoehe))
                x += w + abstand
                h = max(h, zeilenhoehe)
            return y + h

    raster_widget = QWidget()
    raster = ChipLayout(raster_widget)
    result = {}
    for name in namen:
        chip = erzeugen(name)
        chip.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        chip.setToolTip(f"{name} als Folgedokument erlauben")
        raster.addWidget(chip)
        result[name] = chip
    return raster_widget, result


def tab_reihenfolge(tabs, namen):
    """Tabs ohne Neuanlage verschieben; Konfiguration und Widgets bleiben erhalten."""
    for position, name in enumerate(namen):
        for i in range(tabs.count()):
            if tabs.tabText(i) == name:
                if i != position:
                    tabs.tabBar().moveTab(i, position)
                break
    tabs.setCurrentIndex(0)


def filter_tabelle(tabelle, suchbegriff):
    suchbegriff = (suchbegriff or "").strip().casefold()
    for r in range(tabelle.rowCount()):
        inhalt = " ".join(
            tabelle.item(r, c).text() for c in range(min(3, tabelle.columnCount()))
            if tabelle.item(r, c) is not None
        )
        tabelle.setRowHidden(r, suchbegriff not in inhalt.casefold())


def suchfeld(placeholder, tabelle):
    eingabe = QLineEdit()
    eingabe.setPlaceholderText(placeholder)
    eingabe.setClearButtonEnabled(True)
    eingabe.setMaximumWidth(295)
    eingabe.setToolTip("Liste durchsuchen. Zum Zuruecksetzen das Kreuz anklicken.")
    eingabe.textChanged.connect(lambda text: filter_tabelle(tabelle, text))
    return eingabe
