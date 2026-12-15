"""The normal ribbon renderer, embedded below the browser tab strip."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QWidget, QHBoxLayout, QToolButton


class BrowserCommandRibbon(QFrame):
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName('browserCommandRibbon')
        from ui.ribbon import RibbonShell
        self.engine = RibbonShell(self)
        self.engine.hide()
        self.engine.addTab(QWidget(), 'Browser')
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 4, 0)
        self.row.setSpacing(2)
        self.row.addWidget(self.engine.body_stack, 1)
        self.toggle = QToolButton()
        self.toggle.setFixedSize(26, 28)
        self.toggle.setToolTip('Volles Menüband / Symbolleiste')
        self.toggle.setStyleSheet('QToolButton{background:transparent;border:0;padding:2px;}'
                                 'QToolButton:hover{background:#353535;border-radius:4px;}')
        self.toggle.clicked.connect(self._toggle)
        self.row.addWidget(self.toggle, 0, Qt.AlignTop)
        self._signature = None
        self.has_commands = False
        self.buttons = []
        self.hide()

    def configure(self, titles, actions):
        from ui.ribbon import load_ribbon_config, ANSICHT_GRUPPE
        from settings import load_settings
        from ui.sizing import compact_display
        settings = load_settings(include_secrets=False)
        mode = ('symbole' if compact_display(self.window()) else 'klassisch') if settings.get(
            'ribbon_automatik', True) else settings.get('ribbon_darstellung', 'symbole')
        cfg = load_ribbon_config(settings)
        specs, seen = [], set()
        for title in titles:
            for spec in cfg.get(title, []):
                key = spec.get('key')
                if key not in seen and callable(actions.get(key)):
                    specs.append(spec)
                    seen.add(key)
        if 'Warenwirtschaft' in titles:
            specs += [s for s in ANSICHT_GRUPPE['aktionen'] if s['key'] not in seen]
        signature = (repr(specs), tuple((s['key'], id(actions.get(s['key']))) for s in specs))
        if signature != self._signature:
            self._signature = signature
            self.engine.configure({'Browser': specs}, actions=actions, redundanz=False)
        self.engine._presentation_preferences = (False, mode)
        self.engine.refresh()
        self.engine._update_body_visible()
        self.buttons = [(button, spec) for button, spec, *_ in self.engine._buttons]
        self.has_commands = bool(specs)
        self.toggle.setText('⌃' if mode == 'klassisch' else '⌄')
        self.setVisible(self.has_commands)
        self.setFixedHeight(self.engine.body_stack.height())

    def _toggle(self):
        self.engine.toggle_ribbon()
        from ui.responsive_ribbon import presentation
        self.toggle.setText('⌃' if presentation(self.engine) == 'klassisch' else '⌄')
        self.setFixedHeight(self.engine.body_stack.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.has_commands:
            self.engine.bandhoehe_anpassen(nur_aktiv=True)
            self.setFixedHeight(self.engine.body_stack.height())
