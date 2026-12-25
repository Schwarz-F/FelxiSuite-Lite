"""Route application dialogs into browser tabs, preserving Qt result contracts."""
import weakref
from PySide6.QtWidgets import (QDialog, QMessageBox, QFileDialog, QInputDialog,
                               QLineEdit, QColorDialog, QFontDialog, QApplication)
from PySide6.QtGui import QColor, QFont
from PySide6.QtCore import Qt
from shiboken6 import isValid

_owner = None
_installed = False
_bindings = []
_original_exec = QDialog.exec
_original_show = QDialog.show
_original_open = QDialog.open
_original_message_exec = QMessageBox.exec
_original_messages = {name: getattr(QMessageBox, name) for name in
                      ('information', 'warning', 'critical', 'question')}
_original_files = {name: getattr(QFileDialog, name) for name in
                   ('getOpenFileName', 'getOpenFileNames', 'getSaveFileName', 'getExistingDirectory')}
_original_inputs = {name: getattr(QInputDialog, name) for name in
                    ('getText', 'getInt', 'getDouble', 'getItem')}
_original_color, _original_font = QColorDialog.getColor, QFontDialog.getFont


def current_shell(dialog=None):
    app = _owner() if _owner else None
    if app is None or not isValid(app) or not getattr(getattr(app, 'tabs', None), 'is_browser', False):
        return None
    if dialog is not None:
        # The document layout designer/editor remains its own workspace.
        node = dialog
        while node is not None and node is not app:
            name = type(node).__name__.lower()
            if (getattr(node, '_designer_top_level', False)
                    or 'designer' in name or ('reportlab' in name and 'editor' in name)):
                return None
            node = node.parentWidget()
        if isinstance(dialog, QFileDialog):
            dialog.setOption(QFileDialog.DontUseNativeDialog, True)
    return app.tabs


def install_browser_dialogs(app):
    global _owner, _installed
    _owner = weakref.ref(app)
    if not getattr(getattr(app, 'tabs', None), 'is_browser', False):
        return
    if _installed:
        for cls, name, value in _bindings:
            setattr(cls, name, value)
        return
    _installed = True
    original_exec, original_show, original_open = _original_exec, _original_show, _original_open
    original_message_exec = _original_message_exec

    def execute(dialog):
        shell = current_shell(dialog)
        if shell is not None:
            return shell.exec_dialog(dialog)
        return original_message_exec(dialog) if isinstance(dialog, QMessageBox) else original_exec(dialog)

    def show(dialog):
        shell = current_shell(dialog)
        if shell is not None:
            shell.open_dialog_tab(dialog)
        else:
            original_show(dialog)

    def open_dialog(dialog):
        shell = current_shell(dialog)
        if shell is not None:
            shell.open_dialog_tab(dialog)
        else:
            original_open(dialog)

    QDialog.exec = execute
    QMessageBox.exec = execute
    QDialog.show = show
    QDialog.open = open_dialog

    for name, icon in [('information', QMessageBox.Information), ('warning', QMessageBox.Warning),
                       ('critical', QMessageBox.Critical), ('question', QMessageBox.Question)]:
        original = _original_messages[name]
        def message(parent, title, text, buttons=None,
                    defaultButton=QMessageBox.NoButton, _original=original, _icon=icon):
            if current_shell(parent) is None:
                if buttons is None:
                    return _original(parent, title, text)
                return _original(parent, title, text, buttons, defaultButton)
            if buttons is None:
                buttons = QMessageBox.Yes | QMessageBox.No if _icon == QMessageBox.Question else QMessageBox.Ok
            dialog = QMessageBox(_icon, title, text, buttons, parent)
            if defaultButton != QMessageBox.NoButton:
                dialog.setDefaultButton(defaultButton)
            return QMessageBox.StandardButton(execute(dialog))
        setattr(QMessageBox, name, staticmethod(message))

    for name, save, multiple in [('getOpenFileName', False, False),
                                 ('getOpenFileNames', False, True),
                                 ('getSaveFileName', True, False),
                                 ('getExistingDirectory', False, False)]:
        original = _original_files[name]
        def choose(parent=None, caption='', dir='', filter='', selectedFilter='',
                   options=QFileDialog.Option(0), _original=original, _name=name,
                   _save=save, _multiple=multiple, **kwargs):
            if _name == 'getExistingDirectory' and not isinstance(filter, str):
                options, filter = filter, ''
            if current_shell() is None:
                if _name == 'getExistingDirectory':
                    return _original(parent, caption, dir, options=options)
                return _original(parent, caption, dir, filter, selectedFilter, options)
            dialog = QFileDialog(parent, caption, dir, filter)
            dialog.setOptions(options | QFileDialog.DontUseNativeDialog)
            if _name == 'getExistingDirectory':
                dialog.setFileMode(QFileDialog.Directory)
                dialog.setOption(QFileDialog.ShowDirsOnly, True)
            else:
                dialog.setAcceptMode(QFileDialog.AcceptSave if _save else QFileDialog.AcceptOpen)
                dialog.setFileMode(QFileDialog.AnyFile if _save else
                                   QFileDialog.ExistingFiles if _multiple else QFileDialog.ExistingFile)
                if selectedFilter:
                    dialog.selectNameFilter(selectedFilter)
            accepted = execute(dialog) == QDialog.Accepted
            files = getattr(dialog, '_browser_selected_files', dialog.selectedFiles()) if accepted else []
            if _name == 'getExistingDirectory':
                return files[0] if files else ''
            return (files if _multiple else files[0] if files else '',
                    getattr(dialog, '_browser_selected_filter', dialog.selectedNameFilter()) if accepted else '')
        setattr(QFileDialog, name, staticmethod(choose))

    original_text = _original_inputs['getText']
    def get_text(parent, title, label, echo=QLineEdit.Normal, text='', flags=Qt.WindowFlags(),
                 inputMethodHints=Qt.ImhNone):
        if current_shell(parent) is None:
            return original_text(parent, title, label, echo, text, flags, inputMethodHints)
        dialog = QInputDialog(parent)
        dialog.setWindowTitle(title)
        dialog.setLabelText(label)
        dialog.setTextEchoMode(echo)
        dialog.setTextValue(text)
        accepted = execute(dialog) == QDialog.Accepted
        return dialog.textValue(), accepted
    QInputDialog.getText = staticmethod(get_text)

    for name in ('getInt', 'getDouble', 'getItem'):
        original = _original_inputs[name]
        def get_value(*args, _name=name, _original=original, **kwargs):
            def value(index, key, default):
                return args[index] if len(args) > index else kwargs.get(key, default)
            parent = value(0, 'parent', None)
            if current_shell(parent) is None:
                return _original(*args, **kwargs)
            dialog = QInputDialog(parent)
            dialog.setWindowTitle(value(1, 'title', ''))
            dialog.setLabelText(value(2, 'label', ''))
            if _name == 'getItem':
                items = value(3, 'items', [])
                dialog.setComboBoxItems(items)
                dialog.setComboBoxEditable(value(5, 'editable', True))
                selected = value(4, 'current', 0)
                if items and 0 <= selected < len(items):
                    dialog.setTextValue(items[selected])
                getter = dialog.textValue
            elif _name == 'getInt':
                dialog.setInputMode(QInputDialog.IntInput)
                dialog.setIntRange(value(4, 'minValue', -2147483647), value(5, 'maxValue', 2147483647))
                dialog.setIntStep(value(6, 'step', 1))
                dialog.setIntValue(value(3, 'value', 0))
                getter = dialog.intValue
            else:
                dialog.setInputMode(QInputDialog.DoubleInput)
                dialog.setDoubleRange(value(4, 'minValue', -2147483647), value(5, 'maxValue', 2147483647))
                dialog.setDoubleDecimals(value(6, 'decimals', 1))
                dialog.setDoubleStep(kwargs.get('step', 1.0))
                dialog.setDoubleValue(value(3, 'value', 0))
                getter = dialog.doubleValue
            accepted = execute(dialog) == QDialog.Accepted
            return getter(), accepted
        setattr(QInputDialog, name, staticmethod(get_value))

    def get_color(*args, **kwargs):
        parent = args[1] if len(args) > 1 else kwargs.get('parent')
        if current_shell(parent) is None:
            return _original_color(*args, **kwargs)
        initial = args[0] if args else kwargs.get('initial', Qt.white)
        dialog = QColorDialog(QColor(initial), parent)
        dialog.setWindowTitle(args[2] if len(args) > 2 else kwargs.get('title', 'Farbe auswählen'))
        if len(args) > 3 or 'options' in kwargs:
            dialog.setOptions(args[3] if len(args) > 3 else kwargs['options'])
        dialog.setOption(QColorDialog.DontUseNativeDialog, True)
        return dialog.currentColor() if execute(dialog) == QDialog.Accepted else QColor()
    QColorDialog.getColor = staticmethod(get_color)

    def get_font(*args, **kwargs):
        has_initial = bool(args and isinstance(args[0], QFont)) or 'initial' in kwargs
        initial = args[0] if args and has_initial else kwargs.get('initial', QApplication.font())
        parent = (args[1] if len(args) > 1 else kwargs.get('parent')) if has_initial else (
            args[0] if args else kwargs.get('parent'))
        if current_shell(parent) is None:
            return _original_font(*args, **kwargs)
        dialog = QFontDialog(initial, parent)
        if len(args) > 2:
            dialog.setWindowTitle(args[2])
        dialog.setOption(QFontDialog.DontUseNativeDialog, True)
        accepted = execute(dialog) == QDialog.Accepted
        return dialog.selectedFont(), accepted
    QFontDialog.getFont = staticmethod(get_font)

    for cls, names in [(QDialog, ('exec', 'show', 'open')), (QMessageBox, ('exec', 'information', 'warning', 'critical', 'question')),
                       (QFileDialog, tuple(_original_files)), (QInputDialog, tuple(_original_inputs)),
                       (QColorDialog, ('getColor',)), (QFontDialog, ('getFont',))]:
        for name in names:
            value = getattr(cls, name)
            _bindings.append((cls, name, value if name in ('exec', 'show', 'open') else staticmethod(value)))
