"""Editor-specific density and window sizing in logical display pixels."""
from PySide6.QtCore import QByteArray, QRect, QSettings, Qt
from PySide6.QtWidgets import QFormLayout, QComboBox, QScrollArea
from ui.sizing import fit_to_screen
from ui.tab_style import DOKUMENT_TABS_QSS, DOCUMENT_EDITOR_TABS_QSS


EDITOR_QSS = '''
QDialog#documentEditorDialog QLineEdit,
QDialog#documentEditorDialog QComboBox,
QDialog#documentEditorDialog QSpinBox,
QDialog#documentEditorDialog QDoubleSpinBox {
    min-height:20px; padding:4px 7px;
}
QDialog#documentEditorDialog QAbstractItemView QLineEdit {
    min-height:0; padding:0 4px; margin:0; border-radius:4px;
}
QDialog#documentEditorDialog QGroupBox {
    margin-top:8px; padding:6px 5px 5px 5px;
}
QDialog#documentEditorDialog QPushButton {
    padding:5px 12px;
}
'''


def form_tabs_qss(*, designer=False):
    base = DOCUMENT_EDITOR_TABS_QSS if designer else DOKUMENT_TABS_QSS
    return base + "QTabBar::tab {padding:5px 10px;min-height:18px;margin-right:1px;}"


_FORM_GEOMETRY_KEY = "geometry_v3"
_CONTRACT_GEOMETRY_KEY = "contract_form_rect_v1"
_PREVIEW_SPLIT_MIN_WIDTH = 900
_PREVIEW_START_WIDTH = 960


def _editor_settings():
    return QSettings(QSettings.defaultFormat(), QSettings.UserScope, "FelxiSuite", "Dokumenteditor")


def setup_editor_window(editor, *, contract_window=False, parent_screen=None):
    editor.setObjectName('documentEditorDialog')
    editor.setStyleSheet(EDITOR_QSS)
    editor._compact_contract_start = contract_window
    if contract_window and parent_screen is not None and editor.screen() != parent_screen:
        # Der Vertrag hat absichtlich keinen nativen Owner. Trotzdem auf
        # dem Monitor starten, auf dem der Benutzer den Auftrag geöffnet hat.
        editor.setScreen(parent_screen)
    available = editor.screen().availableGeometry()
    fit_to_screen(editor, min(1250, int(available.width() * .86),
                              max(200, available.width() - 60)),
                  min(780, int(available.height() * .86),
                      max(200, available.height() - 60)),
                  min_w=min(620, max(480, available.width() - 60)),
                  min_h=min(430, max(360, available.height() - 60)))
    prefs = _editor_settings()
    if contract_window:
        # restoreGeometry() übernimmt auch Maximiert/Vollbild. In der alten,
        # gemeinsam genutzten Einstellung kann noch ein maximierter Designer
        # stehen. Nur normale Vertragsformular-Größen getrennt speichern.
        rect = prefs.value(_CONTRACT_GEOMETRY_KEY)
        if isinstance(rect, QRect) and rect.isValid():
            editor.resize(min(rect.width(), max(200, available.width() - 60)),
                          min(rect.height(), max(200, available.height() - 60)))
            if available.contains(rect.center()):
                editor.move(max(available.left(), min(rect.x(), available.right() - editor.width() - 12)),
                            max(available.top(), min(rect.y(), available.bottom() - editor.height() - 32)))
            else:
                editor.move(available.center() - editor.rect().center())
    else:
        geometry = prefs.value(_FORM_GEOMETRY_KEY)
        if isinstance(geometry, QByteArray) and not geometry.isEmpty() and editor.restoreGeometry(geometry):
            # Die alte gemeinsame Geometrie kann auch reguläre Formulare
            # maximieren. Ihre normale Größe und Position bleiben erhalten.
            editor.setWindowState(editor.windowState() & ~(Qt.WindowMaximized | Qt.WindowFullScreen
                                                           | Qt.WindowMinimized))

    # Eine gespeicherte schmale Fensterbreite ist kein Wunsch, beim nächsten
    # Dokument die Live-Vorschau zu verstecken. Nur beim Start verbreitern,
    # und nur wenn die Arbeitsfläche Platz für Formular und PDF bietet.
    _ensure_preview_start_width(editor)

    def save_geometry(_):
        if (getattr(editor, "_embedded_designer", False)
                or getattr(editor, "_designer_top_level", False) or not editor.isWindow()):
            return
        if contract_window:
            # Manuell weiterhin maximierbar. Der nächste Vertrag öffnet
            # wieder in seiner normalen Größe.
            normal = editor.normalGeometry()
            if normal.isValid():
                prefs.setValue(_CONTRACT_GEOMETRY_KEY, normal)
        else:
            prefs.setValue(_FORM_GEOMETRY_KEY, editor.saveGeometry())

    editor.finished.connect(save_geometry)



def _ensure_preview_start_width(editor):
    area = editor.screen().availableGeometry()
    available_width = area.width() - 60
    if available_width < _PREVIEW_SPLIT_MIN_WIDTH:
        return
    target = min(_PREVIEW_START_WIDTH, available_width)
    if editor.width() >= target:
        return
    editor.resize(target, editor.height())
    # Den bisherigen Platz soweit möglich behalten. Die zusätzliche Breite
    # soll nicht über den rechten Rand des Startmonitors hinauswachsen.
    editor.move(max(area.left() + 8, min(editor.x(), area.right() - target - 16)),
                editor.y())


def fit_editor_forms(editor):
    """Retain QFormLayout fields/labels so all type-specific rules still work."""
    form_tabs = editor.form_tabs
    for form in form_tabs.findChildren(QFormLayout):
        form.setContentsMargins(6, 6, 6, 6)
        form.setVerticalSpacing(7)
        form.setHorizontalSpacing(8)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        form.setFormAlignment(Qt.AlignTop)
    for combo in form_tabs.findChildren(QComboBox):
        combo.setMinimumContentsLength(10)
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)


def fit_editor_footer(editor):
    """Aktionsbuttons einzeilig bzw. in zwei Zeilen anordnen.

    Diese Buttons liegen bewusst AUSSERHALB der scrollenden Formular-Tabs.
    Reflow statt Abschneiden der unteren Button-Leiste bei kleiner Breite.
    """
    buttons = getattr(editor, '_editor_footer_buttons', None)
    grid = getattr(editor, '_editor_footer_layout', None)
    if buttons is None or grid is None:
        return
    compact = editor.width() < 930
    if editor._editor_footer_compact == compact:
        return
    editor._editor_footer_compact = compact
    while grid.count():
        grid.takeAt(0)
    # Alte Stretch-Spalten aus dem vorherigen Layout neutralisieren.
    for column in range(7):
        grid.setColumnStretch(column, 0)
    cancel, preview, word, designer, importer, save = buttons
    if compact:
        # Kleine Displays: Nebenaktionen oben, immer sichtbare
        # Abbrechen-/Erstellen-Aktionen direkt darunter.
        for column, button in enumerate((preview, word, designer, importer)):
            grid.addWidget(button, 0, column)
        grid.addWidget(cancel, 1, 0)
        grid.addWidget(save, 1, 3)
        grid.setColumnStretch(2, 1)
    else:
        for column, button in ((0, cancel), (1, preview), (3, word),
                               (4, designer), (5, importer), (6, save)):
            grid.addWidget(button, 0, column)
        grid.setColumnStretch(2, 1)
    grid.invalidate()


def fit_editor_preview(editor):
    """Verfuegbare Editor-Groesse fuer die Vorschau und Aktionen nutzen."""
    if getattr(editor, "_embedded_designer", False):
        return
    fit_editor_footer(editor)
    for button, original, short in getattr(editor, '_editor_footer_labels', ()):
        if button is getattr(editor, 'b_reportlab_dokument', None) and getattr(editor, '_vertragsmodus', False):
            button.setText('Im Dokumenteditor bearbeiten')
        else:
            button.setText(short if editor.width() < 1150 else original)
    panel = getattr(editor, '_preview_single_panel', None)
    if panel is None:
        return
    if getattr(editor, "_embedded_designer", False):
        if panel._narrow is not False:
            panel.update(editor.width(), is_narrow=False)
        return
    narrow = editor.width() < _PREVIEW_SPLIT_MIN_WIDTH
    if panel._narrow != narrow or not panel._enabled:
        panel.update(editor.width(), is_narrow=narrow)
    if not narrow and panel.dialog is None:
        splitter = editor._layout_splitter
        aktuelle_spalten = splitter.sizes()
        width = sum(aktuelle_spalten) if splitter.isVisible() else editor.width()
        if width < 600:
            width = editor.width() - splitter.handleWidth()
        fraction = getattr(editor, '_preview_fraction', None) or .34
        preview = max(240, min(width - 330, round(width * fraction)))
        if any(abs(a - b) >= 2 for a, b in zip(aktuelle_spalten, [width - preview, preview])):
            editor._preview_fitting = True
            try:
                splitter.setSizes([width - preview, preview])
            finally:
                editor._preview_fitting = False


def fit_editor_window_after_show(editor):
    """Fenster nach Qt-Layoutberechnung vollstaendig sichtbar halten.

    Windows DPI-Skalierung und Qt-sizeHint koennen eine bereits durch
    fit_to_screen berechnete Fenstergroesse nachtraeglich erweitern. Das
    Formular ist scrollbar; deshalb muessen wir fuer seine volle Hoehe
    nicht das Fenster ueber den unteren Bildschirmrand hinausziehen.
    """
    if (not editor.isVisible() or not editor.isWindow()
            or editor.isMaximized() or editor.isFullScreen()
            or getattr(editor, "_embedded_designer", False)):
        return
    screen = editor.screen()
    if screen is None:
        return
    bounds = screen.availableGeometry()
    max_width = max(200, bounds.width() - 60)
    max_height = max(200, bounds.height() - 60)
    target_width = min(editor.width(), max_width)
    target_height = min(editor.height(), max_height)
    tabs = getattr(editor, "form_tabs", None)
    if tabs is not None and not getattr(editor, "_compact_contract_start", False):
        for i in range(tabs.count()):
            page = tabs.widget(i)
            if tabs.tabText(i) == "Allgemein" and isinstance(page, QScrollArea):
                host = page.widget()
                host.layout().activate()
                needed = host.minimumSizeHint().height()
                overhead = max(0, editor.height() - page.viewport().height()) if page.isVisible() else 100
                target_height = min(max_height, max(target_height, needed + overhead + 8))
                break
    if (target_width, target_height) != (editor.width(), editor.height()):
        editor.resize(target_width, target_height)
    frame = editor.frameGeometry()
    x = max(bounds.left(), min(frame.x(), bounds.right() - frame.width() + 1))
    y = max(bounds.top(), min(frame.y(), bounds.bottom() - frame.height() + 1))
    if (x, y) != (frame.x(), frame.y()):
        editor.move(x, y)
    fit_editor_preview(editor)
