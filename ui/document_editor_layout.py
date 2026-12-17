"""Editor-specific density and window sizing in logical display pixels."""
from PySide6.QtCore import QByteArray, Qt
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


def setup_editor_window(editor):
    editor.setObjectName('documentEditorDialog')
    editor.setStyleSheet(EDITOR_QSS)
    available = editor.screen().availableGeometry()
    fit_to_screen(editor, min(1250, int(available.width() * .86),
                              max(200, available.width() - 60)),
                  min(780, int(available.height() * .86),
                      max(200, available.height() - 60)),
                  min_w=620, min_h=430)
    from PySide6.QtCore import QSettings
    prefs = QSettings("FelxiSuite", "Dokumenteditor")
    geometry = prefs.value("geometry_v2")
    if isinstance(geometry, QByteArray) and not geometry.isEmpty():
        editor.restoreGeometry(geometry)
    editor.finished.connect(lambda _: prefs.setValue("geometry_v2", editor.saveGeometry()))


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
    fit_editor_footer(editor)
    for button, original, short in getattr(editor, '_editor_footer_labels', ()):
        button.setText(short if editor.width() < 1150 else original)
    panel = getattr(editor, '_preview_single_panel', None)
    if panel is None:
        return
    narrow = editor.width() < 960
    if panel._narrow != narrow:
        panel.update(editor.width(), is_narrow=narrow)
    if (not narrow and panel.dialog is None and not panel.detail.isHidden()
            and not getattr(editor, '_preview_splitter_manual', False)
            and editor._layout_splitter.widget(0).isVisibleTo(editor)):
        width = editor.width()
        preview = max(280, min(round(width * .28), round(editor.height() * .65)))
        editor._layout_splitter.setSizes([width - preview, preview])


def fit_editor_window_after_show(editor):
    """Fenster nach Qt-Layoutberechnung vollstaendig sichtbar halten.

    Windows DPI-Skalierung und Qt-sizeHint koennen eine bereits durch
    fit_to_screen berechnete Fenstergroesse nachtraeglich erweitern. Das
    Formular ist scrollbar; deshalb muessen wir fuer seine volle Hoehe
    nicht das Fenster ueber den unteren Bildschirmrand hinausziehen.
    """
    if not editor.isVisible():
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
    if tabs is not None:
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
