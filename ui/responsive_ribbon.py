"""Fit ribbon commands to the viewport; overflow uses the original buttons."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QToolButton, QMenu, QLabel, QFrame
from shiboken6 import isValid
from ui.sizing import compact_display


def _invalidate_layout(layout):
    """Nested rows cache minima after a button is hidden or resized."""
    for index in range(layout.count()):
        item = layout.itemAt(index)
        child = item.layout()
        if child is None and item.widget() is not None:
            child = item.widget().layout()
        if child is not None:
            _invalidate_layout(child)
    layout.invalidate()


def presentation(shell):
    preferences = getattr(shell, '_presentation_preferences', None)
    if preferences is None:
        from settings import load_settings
        settings = load_settings(include_secrets=False)
        preferences = (settings.get('ribbon_automatik', True),
                       settings.get('ribbon_darstellung', 'symbole'))
        shell._presentation_preferences = preferences
    automatic, mode = preferences
    return ('symbole' if compact_display(shell) else 'klassisch') if automatic else mode


def fit_body(shell, body):
    host, layout = body['lay'].parentWidget(), body['lay']
    mode = presentation(shell)
    compact = mode != 'klassisch'
    buttons = [(b, s) for b, s, *_ in shell._buttons if host.isAncestorOf(b)]
    overflow = body.get('overflow')
    if (overflow is None or not isValid(overflow)
            or overflow.parentWidget() is not host or layout.indexOf(overflow) < 0):
        # A configuration rebuild removes old widgets before deferred deletion.
        # Never revive that detached button with its previous geometry.
        if overflow is not None and isValid(overflow):
            overflow.hide()
        overflow = QToolButton(host)
        overflow.setStyleSheet('QToolButton{padding:2px 4px;} QToolButton::menu-indicator{image:none;width:0;}')
        overflow.setText('Weitere ▾')
        overflow.setToolTip('Weitere Befehle (auch per Rechtsklick auf das Menüband)')
        overflow.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(overflow)
        overflow.setMenu(menu)
        layout.insertWidget(max(0, layout.count() - 1), overflow)
        body['overflow'] = overflow
        body['hidden_commands'] = []
        menu.aboutToShow.connect(lambda: fill_menu(body))
        if not body.get('context_connected'):
            body['scroll'].setContextMenuPolicy(Qt.CustomContextMenu)
            body['scroll'].customContextMenuRequested.connect(
                lambda pos: show_context(body, pos))
            body['context_connected'] = True
    mode_changed = body.get('fitted_mode') != mode
    if mode_changed:
        body['fitted_mode'] = mode
        overflow.setText('⋯' if compact else 'Weitere ▾')
        overflow.setAccessibleName('Weitere Befehle')
        if compact:
            overflow.setFixedSize(32, 32)
        else:
            overflow.setMinimumSize(0, 0)
            overflow.setMaximumSize(16777215, 16777215)
    overflow.hide()
    hidden = []
    # Restore only buttons hidden by us; domain visibility remains authoritative.
    for btn, spec in buttons:
        if btn.property('ribbonOverflow'):
            from ui.ribbon import aktionssichtbarkeit
            visible = aktionssichtbarkeit(spec, shell._actions)
            allowed = bool(visible()) if callable(visible) else True
            from ui.ribbon import REDUNDANT_WHEN_EXPANDED
            if shell._redundanz_an and not shell._collapsed and spec.get('key') in REDUNDANT_WHEN_EXPANDED:
                allowed = False
            btn.setVisible(allowed)
            btn.setProperty('ribbonOverflow', False)
        large = spec.get('size', 'large') == 'large'
        normal = getattr(btn, '_ribbon_normal', None)
        if normal is None:
            normal = (btn.minimumWidth(), btn.minimumHeight(), btn.iconSize(), btn.maximumHeight())
            btn._ribbon_normal = normal
        if compact:
            from ui.compact_commands import style_command
            style_command(btn, spec, labels=mode == 'beschriftet')
        elif mode_changed:
            btn.setProperty('compactCommand', False)
            btn.setToolButtonStyle(Qt.ToolButtonTextUnderIcon if large
                                   else Qt.ToolButtonTextBesideIcon)
            if spec.get('show_text') is False:
                btn.setToolButtonStyle(Qt.ToolButtonIconOnly)
            btn.setMinimumSize(normal[0], normal[1])
            if spec.get('show_text') is False:
                btn.setMinimumWidth(max(32, normal[2].width() + 16))
            btn.setMaximumHeight(normal[3])
            btn.setIconSize(normal[2])
        if compact and spec.get('key') in ('wws.import_csv', 'wws.export_csv'):
            if not btn.isHidden():
                hidden.append(btn)
                btn.hide()
                btn.setProperty('ribbonOverflow', True)
    frames = [(frame, title) for frame, title in shell._group_frames
              if frame.parentWidget() is host]
    for frame, title in frames:
        group_layout = frame.layout()
        row = group_layout.itemAt(0).layout()
        if not hasattr(frame, '_ribbon_origins'):
            origins = []
            def collect(layout):
                for index in range(layout.count()):
                    item = layout.itemAt(index)
                    if isinstance(item.widget(), QToolButton):
                        origins.append((item.widget(), layout, index))
                    elif item.layout() is not None:
                        collect(item.layout())
                    elif item.widget() is not None and item.widget().layout() is not None:
                        collect(item.widget().layout())
            collect(row)
            frame._ribbon_origins = origins
            frame._ribbon_wraps = [row.itemAt(i).widget() for i in range(row.count())
                                   if row.itemAt(i).widget() is not None and
                                   not isinstance(row.itemAt(i).widget(), (QToolButton, QFrame))]
        if compact and mode_changed:
            for btn, origin, _ in frame._ribbon_origins:
                if origin is not row:
                    row.insertWidget(max(0, row.count() - 1), btn)
            group_layout.setContentsMargins(2, 0, 2, 0)
            group_layout.setSpacing(0)
        elif mode_changed:
            for btn, origin, index in frame._ribbon_origins:
                if origin is not row:
                    origin.insertWidget(index, btn)
            group_layout.setContentsMargins(6, 4, 6, 2)
            group_layout.setSpacing(2)
        for wrap in frame._ribbon_wraps:
            wrap.setVisible(not compact)
        # Context restrictions are applied by the shell before this function.
        allowed = shell._vis(title) and any(not b.isHidden() for b in frame.findChildren(QToolButton))
        frame.setVisible(allowed)
        for label in frame.findChildren(QLabel, 'RibbonGroupLabel'):
            label.setVisible(not compact)
        _invalidate_layout(frame.layout())
        frame.updateGeometry()
    # Bei inaktiven Seiten meldet das Band nur seine Platzhalter-
    # Breite (teilweise 1px). Fuer die Vorausberechnung die Groesse
    # des tatsaechlichen Ribbon-Stacks heranziehen.
    available = max(1, body['scroll'].width())
    if not body['scroll'].isVisible():
        available = max(available, getattr(shell, 'body_stack', shell).width() - 12)
    owners = {btn: frame for frame, _title in frames for btn in frame.findChildren(QToolButton)}
    if compact:
        for sep, _, _ in shell._separatoren:
            if sep.parentWidget() is host and sep.property('ribbonSeparatorVisible') is None:
                sep.setProperty('ribbonSeparatorVisible', not sep.isHidden())
                sep.hide()
    # Remove individual commands, retaining as many neighbours as fit.
    for frame, title in sorted(reversed(frames), key=lambda pair: pair[1] == 'Ansicht'):
        layout.invalidate()
        reserve = overflow.sizeHint().width() + 12 if hidden else 0
        if layout.minimumSize().width() + reserve <= available:
            break
        if frame.isHidden():
            continue
        for btn in reversed(frame.findChildren(QToolButton)):
            if not btn.isHidden():
                hidden.append(btn)
                btn.hide()
                btn.setProperty('ribbonOverflow', True)
                _invalidate_layout(frame.layout())
                frame.updateGeometry()
                if not any(not b.isHidden() for b in frame.findChildren(QToolButton)):
                    frame.hide()
                layout.invalidate()
                if layout.minimumSize().width() + overflow.sizeHint().width() + 12 <= available:
                    break
    for sep, _, _ in shell._separatoren:
        if sep.parentWidget() is host:
            if hidden or compact:
                if sep.property('ribbonSeparatorVisible') is None:
                    sep.setProperty('ribbonSeparatorVisible', not sep.isHidden())
                sep.hide()
            elif sep.property('ribbonSeparatorVisible') is not None:
                sep.setVisible(bool(sep.property('ribbonSeparatorVisible')))
                sep.setProperty('ribbonSeparatorVisible', None)
    # Qt propagates nested size hints lazily. Refill against the settled
    # geometry after separators and empty groups have disappeared.
    overflow.setVisible(bool(hidden))
    layout.invalidate()
    layout.activate()
    for btn in list(reversed(hidden)):
        spec = next((spec for candidate, spec in buttons if candidate is btn), {})
        if compact and spec.get('key') in ('wws.import_csv', 'wws.export_csv'):
            continue
        frame = owners[btn]
        btn.show()
        frame.show()
        overflow.setVisible(len(hidden) > 1)
        _invalidate_layout(frame.layout())
        frame.updateGeometry()
        layout.invalidate()
        layout.activate()
        if layout.minimumSize().width() <= available:
            hidden.remove(btn)
            btn.setProperty('ribbonOverflow', False)
        else:
            btn.hide()
            if not any(not candidate.isHidden() for candidate in frame.findChildren(QToolButton)):
                frame.hide()
            overflow.show()
            _invalidate_layout(frame.layout())
            frame.updateGeometry()
            layout.invalidate()
            layout.activate()
    body['hidden_commands'] = hidden
    overflow.setVisible(bool(hidden))
    layout.invalidate()
    if mode == 'symbole':
        from ui.compact_commands import automatic_captions, command_width, style_command
        for btn, spec in automatic_captions(
                [(btn, spec) for btn, spec in buttons if not owners[btn].isHidden()]):
            extra = command_width(btn, True) - btn.minimumWidth()
            if layout.minimumSize().width() + extra <= available:
                style_command(btn, spec)
                frame = owners[btn]
                _invalidate_layout(frame.layout())
                frame.updateGeometry()
                layout.invalidate()
    layout.activate()
    return compact


def fill_menu(body):
    menu = body['overflow'].menu()
    menu.clear()
    for btn in body['hidden_commands']:
        action = menu.addAction(btn.icon(), btn.text())
        action.setEnabled(btn.isEnabled())
        action.setCheckable(btn.isCheckable())
        action.setChecked(btn.isChecked())
        # click() preserves the registered slot, authorization and checked state.
        action.triggered.connect(lambda _=False, b=btn: b.click())


def show_context(body, pos):
    if not body['hidden_commands']:
        return
    fill_menu(body)
    body['overflow'].menu().exec(body['scroll'].mapToGlobal(pos))
