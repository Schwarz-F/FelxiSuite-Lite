"""A single row of commands shared by compact ribbon and sidebar."""
from PySide6.QtCore import Qt, QSize, QRect
from PySide6.QtGui import QPainter, QPalette, QIcon
from PySide6.QtWidgets import QFrame, QHBoxLayout, QToolButton, QMenu, QStyleOptionToolButton, QStyleOption, QStyle


class CommandButton(QToolButton):
    """Center the complete icon/caption pair, with a stable eight pixel gap."""
    def paintEvent(self, event):
        if not self.property('compactCommand'):
            return super().paintEvent(event)
        option = QStyleOptionToolButton()
        self.initStyleOption(option)
        option.text = ''
        option.icon = QIcon()
        if self.menu() is not None:
            option.features &= ~QStyleOptionToolButton.HasMenu
        painter = QPainter(self)
        self.style().drawComplexControl(QStyle.CC_ToolButton, option, painter, self)
        caption = self.toolButtonStyle() != Qt.ToolButtonIconOnly
        text = self.accessibleName() or self.text()
        text_width = self.fontMetrics().horizontalAdvance(text) if caption else 0
        size = self.iconSize()
        width = size.width() + (8 + text_width if caption else 0)
        mit_menu = self.menu() is not None
        x = (self.width() - width - (12 if mit_menu else 0)) // 2
        self.icon().paint(painter, QRect(x, (self.height()-size.height())//2,
                                        size.width(), size.height()), Qt.AlignCenter,
                          QIcon.Normal if self.isEnabled() else QIcon.Disabled,
                          QIcon.On if self.isChecked() else QIcon.Off)
        if caption:
            painter.setPen(self.palette().color(QPalette.Active if self.isEnabled()
                                                else QPalette.Disabled, QPalette.ButtonText))
            painter.drawText(QRect(x+size.width()+8, 0, text_width, self.height()),
                             Qt.AlignCenter, text)

        if mit_menu:
            arrow = QStyleOption()
            arrow.initFrom(self)
            arrow.rect = QRect(self.width() - 13, (self.height() - 8) // 2, 8, 8)
            self.style().drawPrimitive(QStyle.PE_IndicatorArrowDown, arrow, painter, self)


# Reserve space for the more ambiguous creation and navigation icons first.
CAPTION_KEYS = {'mail.neu', 'auftraege.neue_bestellung', 'auftraege.neues_dokument',
                'auftraege.vertrag.akte',
                'wws.ansicht_simpel', 'wws.ansicht_erweitert'}


def style_command(button, spec, *, labels=True):
    caption = spec.get('show_text')
    if caption is None:
        caption = labels
    button.setProperty('compactCommand', True)
    button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if caption else Qt.ToolButtonIconOnly)
    kasse = bool(button.parentWidget() and button.parentWidget().property('kassenKompakt'))
    icon = 20 if kasse else 19
    button.setIconSize(QSize(icon, icon))
    button.setFixedHeight(36 if kasse else 32)
    button.setToolTip(spec.get('label', button.text()))
    button.setAccessibleName(spec.get('label', button.text()))
    button.setMinimumWidth(command_width(button, caption))


def command_width(button, caption):
    menu_reserve = 12 if button.menu() is not None else 0
    kasse = bool(button.parentWidget() and button.parentWidget().property('kassenKompakt'))
    if not caption:
        return (40 if kasse else 32) + menu_reserve
    return (button.fontMetrics().horizontalAdvance(button.accessibleName() or button.text())
            + (55 if kasse else 43) + menu_reserve)


def automatic_captions(commands):
    """Allocate text to creation and view commands first."""
    return sorted(((button, spec) for button, spec in commands
                   if spec.get('show_text') is None and not button.isHidden()),
                  key=lambda pair: pair[1].get('key') not in CAPTION_KEYS)


class CompactCommandRibbon(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('compactCommandRibbon')
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(8, 2, 8, 2)
        self.row.setSpacing(4)
        self.more = QToolButton(self)
        self.more.setText('⋯')
        self.more.setAccessibleName('Weitere Befehle')
        self.more.setToolTip('Weitere Befehle / Rechtsklick')
        self.more.setFixedSize(32, 32)
        self.more.setPopupMode(QToolButton.InstantPopup)
        self.menu = QMenu(self.more)
        self.more.setMenu(self.menu)
        self.menu.aboutToShow.connect(self._fill_menu)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._context)
        self.row.addWidget(self.more)
        self.row.addStretch()
        self.buttons = []
        self.hidden_commands = []
        self._signature = None
        self.has_commands = False
        self.setFixedHeight(36)
        self.hide()

    def configure(self, titles, actions, *, config=None):
        from ui.ribbon import load_ribbon_config, ICONS, ANSICHT_GRUPPE
        from ui.shell import svg_icon, ICON_AKZENT, klick_verbinden
        kasse = 'Kassenverwaltung' in titles
        if bool(self.property('kassenKompakt')) != kasse:
            self.setProperty('kassenKompakt', kasse)
            self.row.setSpacing(6 if kasse else 4)
            self.setFixedHeight(40 if kasse else 36)
            self.more.setFixedSize(40 if kasse else 32, 36 if kasse else 32)
            for widget in (self, self.more, *(button for button, _ in self.buttons)):
                widget.style().unpolish(widget)
                widget.style().polish(widget)
        if config is None:
            from settings import load_settings
            cfg = load_ribbon_config(load_settings(include_secrets=False))
        else:
            cfg = config
        if 'Warenwirtschaft' in titles:
            cfg = dict(cfg)
            cfg['Warenwirtschaft'] = list(cfg.get('Warenwirtschaft', [])) + ANSICHT_GRUPPE['aktionen']
        specs, seen = [], set()
        for title in titles:
            for spec in cfg.get(title, []):
                if spec.get('hidden') or spec.get('server_unavailable'):
                    continue
                key = spec.get('key')
                if (key and key not in seen and
                        (callable(actions.get(key)) or callable(actions.get(spec.get('menu_key'))))):
                    seen.add(key)
                    specs.append(spec)
        signature = (repr(specs), tuple((id(actions.get(s['key'])),
                                        id(actions.get(s.get('menu_key')))) for s in specs))
        if signature != self._signature:
            self._signature = signature
            for button, _ in self.buttons:
                self.row.removeWidget(button)
                button.hide()
                button.deleteLater()
            self.buttons = []
            for spec in specs:
                button = CommandButton(self)
                button.setText(spec['label'])
                name = spec.get('icon', '_default')
                button.setIcon(svg_icon(ICONS.get(name, ICONS['_default']),
                                        ICON_AKZENT.get(name, '#6fbf92'), 19))
                populate = actions.get(spec.get('menu_key'))
                if callable(populate):
                    self._install_menu(button, populate)
                else:
                    klick_verbinden(button, actions[spec['key']])
                style_command(button, spec)
                self.row.insertWidget(self.row.count() - 2, button)
                self.buttons.append((button, spec))
        self._actions = actions
        self.refresh()

    def refresh(self):
        from ui.wws_actions import UNABHAENGIGE_WWS_AKTIONEN
        self.hidden_commands = []
        candidates = []
        for button, spec in self.buttons:
            from ui.ribbon import aktionssichtbarkeit
            visible = aktionssichtbarkeit(spec, self._actions)
            try:
                allowed = bool(visible()) if callable(visible) else True
                enabled = self._actions.get(spec.get('enabled_key'))
                active = bool(enabled()) if callable(enabled) and (spec.get('server_guarded') or
                              spec['key'] not in UNABHAENGIGE_WWS_AKTIONEN) else True
            except Exception:
                if not spec.get('server_guarded'):raise
                allowed=active=False
            button.setVisible(allowed)
            button.setEnabled(active)
            checked_key = ('dokumente.systembearbeitung_aktiv' if
                           spec['key'] == 'dokumente.systembearbeitung' else spec.get('checked_key'))
            checked = self._actions.get(checked_key)
            button.setCheckable(callable(checked))
            if callable(checked):
                button.setChecked(bool(checked()))
            if allowed:
                candidates.append((button, spec))
        self.more.hide()
        self.has_commands = bool(candidates)
        for button, spec in candidates:
            if spec['key'] in ('wws.import_csv', 'wws.export_csv'):
                self.hidden_commands.append(button)
                button.hide()
        # Vor der ersten sichtbaren Layoutphase kann width() nur 100px
        # betragen. Dann die echte Viewportbreite des Elternlayouts nutzen.
        width = self.width()
        if width <= 100 and not self.isVisible() and self.parentWidget() is not None:
            width = self.parentWidget().width()
        rand = self.row.contentsMargins()
        available = max(0, width - rand.left() - rand.right())
        visible = [(button, spec) for button, spec in candidates if not button.isHidden()]
        for button, spec in visible:
            style_command(button, spec, labels=False)
        abstand = self.row.spacing()
        ueberlauf = self.more.width() + abstand
        needed = sum(button.minimumWidth() + abstand for button, _ in visible)
        reserve = ueberlauf if self.hidden_commands else 0
        for button, _ in reversed(visible):
            if needed + reserve <= available:
                break
            button.hide()
            self.hidden_commands.append(button)
            needed -= button.minimumWidth() + abstand
            reserve = ueberlauf
        for button, spec in automatic_captions(visible):
            extra = command_width(button, True) - button.minimumWidth()
            if needed + reserve + extra <= available:
                style_command(button, spec)
                needed += extra
        self.more.setVisible(bool(self.hidden_commands))
        self.setVisible(self.has_commands)

    @staticmethod
    def _install_menu(button, populate):
        menu = QMenu(button)
        menu.aboutToShow.connect(lambda: _populate_menu(menu, populate))
        button.setPopupMode(QToolButton.InstantPopup)
        button.setMenu(menu)
        button._populate_command_menu = populate

    def _fill_menu(self):
        self.menu.clear()
        for button in self.hidden_commands:
            populate = getattr(button, '_populate_command_menu', None)
            if populate is not None:
                sub = self.menu.addMenu(button.icon(), button.text())
                sub.setEnabled(button.isEnabled())
                sub.aboutToShow.connect(lambda m=sub, fn=populate: _populate_menu(m, fn))
                continue
            action = self.menu.addAction(button.icon(), button.text())
            action.setEnabled(button.isEnabled())
            action.setCheckable(button.isCheckable())
            action.setChecked(button.isChecked())
            action.triggered.connect(lambda _=False, b=button: b.click())

    def _context(self, point):
        if self.hidden_commands:
            self._fill_menu()
            self.menu.exec(self.mapToGlobal(point))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, '_actions'):
            self.refresh()


def _populate_menu(menu, populate):
    menu.clear()
    populate(menu)
