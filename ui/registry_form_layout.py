"""Gemeinsame, platzsparende Oberflaeche fuer Dokument- und Auftragsarten.

Die Logik zum Speichern der jeweiligen Registry bleibt in den Panels.
Dieses Modul behandelt nur die Darstellung und Bedienung.
"""
from PySide6.QtCore import Qt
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


def editor_dialog_einsetzen(parent, editor, tabs, *, preview=None):
    """Eigenständiges modales Editorfenster statt eingeklemmtem Splitter.

    Die bereits aufgebauten Formularseiten behalten ihren Widgetbaum und
    Signalverbindungen; nur ihr äußerer Container wird in den Dialog gehängt.
    """
    from ui.sizing import fit_to_screen
    dialog = QDialog(parent)
    dialog.setObjectName("registryEditorDialog")
    dialog.setModal(True)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(8, 8, 8, 8)
    layout.setSpacing(0)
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
    tabs.setDocumentMode(True)
    tabs.setUsesScrollButtons(True)
    tabs.setElideMode(Qt.ElideNone)
    tabs.tabBar().setExpanding(False)
    tabs.tabBar().setDrawBase(False)
    for i in range(tabs.count()):
        tabs.setTabToolTip(i, tabs.tabText(i))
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


def folgetypen_raster(namen, erzeugen, spalten=4):
    """Breite Chip-Reihen vermeiden, damit Dialoge auch schmal nutzbar sind."""
    from PySide6.QtWidgets import QGridLayout
    raster_widget = QWidget()
    raster = QGridLayout(raster_widget)
    raster.setContentsMargins(0, 0, 0, 0)
    raster.setHorizontalSpacing(7)
    raster.setVerticalSpacing(7)
    result = {}
    for i, name in enumerate(namen):
        chip = erzeugen(name)
        # Keine kachelbreiten, die sich mit der gesamten Dialogbreite
        # aufblasen. Der Workflow bleibt bewusst eine kompakte Chip-Auswahl.
        chip.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        chip.setToolTip(f"{name} als Folgedokument erlauben")
        raster.addWidget(chip, i // spalten, i % spalten, Qt.AlignLeft)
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
