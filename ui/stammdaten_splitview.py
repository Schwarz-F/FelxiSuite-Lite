"""Gemeinsame Split-View-Grenzen und bearbeitbare Detailmasken.

Die Fachformulare speichern ihre Daten über die vorhandenen Methoden.
Die gemeinsame Detailansicht überwacht ungespeicherte Änderungen.
"""
from PySide6.QtCore import Qt, QObject, QEvent, QTimer, QByteArray
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QMessageBox, QAbstractSpinBox, QComboBox, QLineEdit,
    QPlainTextEdit, QTextEdit, QCheckBox, QRadioButton, QDateEdit,
    QTimeEdit, QSizePolicy, QSplitter, QPushButton, QToolButton, QHBoxLayout, QWidget, QTabWidget, QTabBar, QDialog, QVBoxLayout)


def splitter_absichern(splitter, *, minimum=300, table_minimum=0, detail_minimum=0):
    """Die Detailseite darf die Tabelle nicht mit einer Layout-Mindestbreite ueberdecken."""
    splitter.setChildrenCollapsible(False)
    splitter.setHandleWidth(1)
    splitter.setProperty('joinedSplit', True)
    splitter.setAttribute(Qt.WA_StyledBackground, True)
    splitter.setContentsMargins(8, 8, 8, 8)
    for index in range(splitter.count()):
        pane = splitter.widget(index)
        pane.setProperty('joinedPane', 'left' if index == 0 else 'right')
        pane.setAttribute(Qt.WA_StyledBackground, True)
        pane.style().unpolish(pane)
        pane.style().polish(pane)
    splitter.style().unpolish(splitter)
    splitter.style().polish(splitter)
    for pane in (splitter.widget(0), splitter.widget(1)):
        if pane is None:
            continue
        pane.setMinimumWidth(0)
        pane.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
    # Der Griff bleibt benutzbar, ohne einen Bereich auf 0 px zu reduzieren.
    def moved(_pos, _index):
        if splitter.orientation() != Qt.Horizontal or not splitter.isVisible():
            return
        sizes = splitter.sizes()
        if len(sizes) != 2:
            return
        # QSplitter verteilt die Größen innerhalb seines Inhaltsrechtecks.
        # Die Außenränder gehören nicht zum Platz, den die Kinder teilen.
        width = sum(sizes)
        # Auch die anfangs sichtbare Position muss nach dem Ziehen
        # wieder erreichbar bleiben. Starre 800-px-Grenzen und eine
        # 42-Prozent-Sperre verhinderten dies insbesondere bei Personal.
        # Lesbare Spalten sichert der horizontale Tabellen-Scrollbereich.
        # Ab ausreichend Platz die dokumentierten 300 px wirklich
        # einhalten; nur bei extrem schmalen Splittern proportional
        # nachgeben. Zuvor erlaubten 22 % sogar bei 1250 px Fenster-
        # breite einen nur 270 px breiten Listenbereich.
        grenze = min(minimum, max(140, width // 2))
        links_min = max(grenze, min(table_minimum, round(width * 0.30)))
        rechts_min = max(grenze, min(detail_minimum, round(width * 0.30)))
        if width < links_min + rechts_min:
            return
        if sizes[0] >= links_min and sizes[1] >= rechts_min:
            return
        splitter.blockSignals(True)
        try:
            left = max(links_min, min(width - rechts_min, sizes[0]))
            splitter.setSizes([left, width - left])
        finally:
            splitter.blockSignals(False)
    splitter.splitterMoved.connect(moved)
    return splitter


_FORM_INPUTS = (QLineEdit, QTextEdit, QPlainTextEdit, QComboBox,
                QAbstractSpinBox, QCheckBox, QRadioButton, QDateEdit, QTimeEdit,
                QPushButton, QToolButton)


class _VorRegisterwechsel(QObject):
    """Fängt Register-Klicks vor der Qt-Seitenumschaltung ab."""

    def __init__(self, tabs, mode):
        super().__init__(tabs)
        self.tabs = tabs
        self.bar = tabs.tabBar() if isinstance(tabs, QTabWidget) else tabs
        self.mode = mode

    def eventFilter(self, watched, event):
        # Beim Qt-Shutdown kann der Python-Wrapper länger leben als sein Tab.
        from shiboken6 import isValid
        if not isValid(self.tabs) or not isValid(watched):
            return False
        if watched is self.bar and event.type() == QEvent.MouseButtonPress:
            target = watched.tabAt(event.position().toPoint())
            if target >= 0 and target != self.tabs.currentIndex():
                if not self.mode.pruefe_verlassen(self.tabs):
                    event.accept()
                    return True
        return False


class DetailEditMode:
    """Bearbeitungszustand und ungespeicherte Werte eines Detailformulars."""
    def __init__(self, host, *, on_save=None, on_cancel=None, wertestand=None,
                 on_editing=None, zusatzwerte=None, direkt=False):
        self.host = host
        self.on_save = on_save
        self.on_cancel = on_cancel
        self.wertestand = wertestand
        self.on_editing = on_editing
        self.zusatzwerte = zusatzwerte
        self.editing = False
        self.direkt = direkt
        self.original = {}
        self._baseline = None
        self._baseline_page = None
        self.button = QPushButton('')
        self.button.setObjectName('splitDetailBearbeiten')
        self.button.setToolTip('Bearbeiten')
        self.button.setAccessibleName('Bearbeiten')
        self.button.setFixedSize(31, 29)
        self.button.setIcon(_stift_icon())
        self.button.setIconSize(QPixmap(18, 18).size())
        self.button.clicked.connect(self._toggle)
        self.button.setVisible(not direkt)
        self.cancel_button = QPushButton('Abbrechen')
        self.cancel_button.setObjectName('splitDetailAbbrechen')
        self.cancel_button.setVisible(False)
        self.cancel_button.clicked.connect(self.cancel)

    def in_tab_leiste(self, tabs=None, *, schutz=True):
        """Bearbeiten rechts neben den Registerreitern, nicht in einer Extrazeile."""
        tabs = tabs or (self.host if isinstance(self.host, QTabWidget) else None)
        if tabs is None:
            return False
        from ui.flat_detail_tabs import ohne_register_trennlinie
        ohne_register_trennlinie(tabs)
        from PySide6.QtWidgets import QWidget
        container = QWidget(tabs)
        container.setObjectName('splitDetailKopfaktionen')
        layout = QHBoxLayout(container)
        # Auch am rechten Fensterrand sichtbarer Abstand; die Aktion darf
        # nicht an der Kante des Detailfensters "kleben".
        layout.setContentsMargins(5, 2, 15, 2)
        layout.setSpacing(6)
        self.cancel_button.setParent(container)
        self.button.setParent(container)
        layout.addWidget(self.cancel_button)
        layout.addWidget(self.button)
        # Qt reserviert den Cornerbereich beim Tab-Scrollen. Eine schmale
        # Icon-Aktion statt einer Worttaste verhindert überdeckte Register.
        tabs.tabBar().setUsesScrollButtons(True)
        tabs.tabBar().setExpanding(False)
        tabs.setCornerWidget(container, Qt.TopRightCorner)
        if schutz:
            self.tabwechsel_schuetzen(tabs)
        return True

    def tabwechsel_schuetzen(self, tabs):
        """Auf Registerwechsel nur bei echten, noch nicht gespeicherten Änderungen fragen."""
        if self.direkt or tabs.property('splitDetailTabGuard'):
            return
        tabs.setProperty('splitDetailTabGuard', True)
        # Mausnavigation noch auf dem bisherigen Register abfragen.
        # currentChanged bleibt als Sicherung für Tastatur- und
        # programmgesteuerte Registerwechsel bestehen.
        tabs._vor_registerwechsel = _VorRegisterwechsel(tabs, self)
        tabs._vor_registerwechsel.bar.installEventFilter(tabs._vor_registerwechsel)
        state = {'index': tabs.currentIndex(), 'restoring': False}
        def changed(index):
            if state['restoring']:
                return
            previous = state['index']
            if index < 0 or previous < 0:
                state['index'] = index
                return
            if index == previous:
                return
            if not self.pruefe_verlassen(tabs):
                state['restoring'] = True
                try:
                    tabs.blockSignals(True)
                    tabs.setCurrentIndex(previous)
                    if isinstance(self.host, QTabWidget) and self.host is not tabs:
                        self.host.setCurrentIndex(previous)
                finally:
                    tabs.blockSignals(False)
                    state['restoring'] = False
            else:
                state['index'] = index
                self.register_aktiviert()
        tabs.currentChanged.connect(changed)

    def toolbar(self):
        line = QHBoxLayout()
        line.setContentsMargins(0, 0, 0, 0)
        line.addStretch(1)
        line.addWidget(self.cancel_button)
        line.addWidget(self.button)
        return line

    def _inputs(self):
        return [w for w in self.host.findChildren(QWidget)
                if isinstance(w, _FORM_INPUTS)
                and w is not self.button and w is not self.cancel_button
                and not isinstance(w.parentWidget(), QTabBar)]

    def _active_page(self):
        return self.host.currentWidget() if isinstance(self.host, QTabWidget) else self.host

    def _values(self, page=None):
        """Formularwerte unabhängig von der Stapelreihenfolge vergleichen."""
        if self.wertestand is not None:
            return self.wertestand()
        page = page or self._active_page()
        if page is None:
            return ()
        values = {}
        for widget in self._inputs():
            if (widget.property("splitDetailIgnoreDirty")
                    or (widget is not page and not page.isAncestorOf(widget))):
                continue
            try:
                if isinstance(widget, QLineEdit):
                    if isinstance(widget.parentWidget(), QComboBox):
                        continue
                    value = widget.text()
                elif isinstance(widget, (QTextEdit, QPlainTextEdit)):
                    value = widget.toPlainText()
                elif isinstance(widget, QComboBox):
                    data = widget.currentData()
                    value = widget.currentText() if widget.isEditable() or data is None else data
                elif isinstance(widget, (QCheckBox, QRadioButton)):
                    value = widget.isChecked()
                elif isinstance(widget, QAbstractSpinBox):
                    value = widget.text()
                elif isinstance(widget, (QDateEdit, QTimeEdit)):
                    value = widget.text()
                else:
                    continue
                values[id(widget)] = value
            except RuntimeError:
                continue
        extra = self.zusatzwerte(page) if self.zusatzwerte is not None else None
        return values, extra

    def is_dirty(self):
        return (self.editing and self._baseline is not None
                and self._baseline_page is not None
                and self._values(self._baseline_page) != self._baseline)

    def register_aktiviert(self):
        """Neues Register hat eigene unveraenderte Ausgangswerte."""
        if self.editing:
            self._baseline_page = self.host if self.direkt else self._active_page()
            self._baseline = self._values(self._baseline_page)

    def pruefe_verlassen(self, parent=None):
        """True nur wenn das Formular gefahrlos verlassen werden darf."""
        if not self.is_dirty():
            return True
        box = QMessageBox(parent or self.host)
        box.setWindowTitle('Ungespeicherte Änderungen')
        box.setText('In diesem Formular gibt es ungespeicherte Änderungen.')
        box.setInformativeText('Möchtest du sie vor dem Wechsel speichern?')
        box.setStandardButtons(QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        box.setDefaultButton(QMessageBox.Save)
        choice = box.exec()
        if choice == QMessageBox.Cancel:
            return False
        if choice == QMessageBox.Save:
            if self.on_save is None or self.on_save() is False:
                return False
        else:
            if self.on_cancel is not None:
                self.on_cancel()
        self.reset()
        return True

    def set_editing(self, editing):
        starting = bool(editing) and not self.editing
        self.editing = bool(editing)
        for w in self._inputs():
            ident = id(w)
            if ident not in self.original:
                # Geschuetzte IDs und anwendungsspezifisch deaktivierte
                # Eingaben nach Bearbeitung NICHT ploetzlich aktivieren.
                self.original[ident] = (w, not w.testAttribute(Qt.WA_ForceDisabled),
                    w.isReadOnly() if hasattr(w, 'isReadOnly') else None)
            _, was_enabled, was_readonly = self.original[ident]
            # readOnly() alleine laesst QLineEdit optisch aktiv aussehen.
            # Deaktivieren liefert die gewuenschte graue Darstellung und
            # verhindert auch Änderungen ueber Combo-/Spinbox-Ereignisse.
            if isinstance(w, (QLineEdit, QTextEdit, QPlainTextEdit)):
                w.setReadOnly(not editing or bool(was_readonly))
            w.setEnabled(bool(editing and was_enabled))
        if self.on_editing is not None:
            self.on_editing(self.editing)
        if starting:
            self.register_aktiviert()
        if not editing:
            self._baseline = None
            self._baseline_page = None
        # Kein zweiter Speichern-Button in der Registerleiste:
        # Speicherung ausschließlich über die Abschlussleiste unten.
        self.button.setVisible(not self.direkt and not editing)
        self.cancel_button.setVisible(editing and not self.direkt)

    def reset(self, *, bearbeitbar=True):
        # Bei neuen Formularseiten sind Python-Wrapper zuvoriger Widgets
        # moeglicherweise schon geloescht; Zustand zuruecksetzen.
        for w, enabled, readonly in self.original.values():
            try:
                w.setEnabled(enabled)
                if readonly is not None:
                    w.setReadOnly(readonly)
            except RuntimeError:
                pass
        self.original.clear()
        self._baseline = None
        self.editing = False
        self.set_editing(self.direkt and bearbeitbar)
        manager = getattr(self, '_split_manager', None)
        if manager is not None and manager.dialog is not None:
            # Speichern im separaten Fenster darf das Formular nicht
            # wieder in einen gesperrten Splitview-Lesemodus versetzen.
            self.set_editing(True)
            self.button.hide()
            self.cancel_button.hide()

    def _toggle(self):
        if not self.editing:
            self.set_editing(True)
            return
        if self.on_save is None or self.on_save() is not False:
            self.set_editing(False)

    def cancel(self):
        if self.on_cancel:
            self.on_cancel()
        self.reset()


def _stift_icon():
    """Kleines inline-SVG, keine externen Icon-Dateien benötigt."""
    raw = QByteArray(b'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><g fill="none" stroke="#dedede" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20H21"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L9 17l-4 1 1-4Z"/></g></svg>''' )
    pix = QPixmap(20, 20)
    pix.fill(Qt.transparent)
    painter = __import__('PySide6.QtGui', fromlist=['QPainter']).QPainter(pix)
    renderer = QSvgRenderer(raw)
    renderer.render(painter)
    painter.end()
    return QIcon(pix)


def abschlussleiste(parent, *, speichern, loeschen):
    """Einheitliche Aktionen unten rechts; auch bei eingebetteten Formularen."""
    row = QHBoxLayout()
    row.setContentsMargins(8, 8, 8, 8)
    row.setSpacing(8)
    row.addStretch(1)
    delete = QPushButton('Löschen', parent)
    delete.setObjectName('splitDetailLoeschen')
    delete.setProperty('class', 'danger')
    delete.clicked.connect(lambda _=False: loeschen())
    save = QPushButton('Speichern', parent)
    save.setObjectName('splitDetailSpeichern')
    save.clicked.connect(lambda _=False: speichern())
    row.addWidget(delete)
    row.addWidget(save)
    return row, save, delete


# Eine einzige Implementierung fuer das Ein-/Ausdockverhalten. Die
# qt-widgets werden in ein Dialogfenster *umgehaengt*, nicht dupliziert.
def splitview_eingeschaltet():
    from settings import load_settings
    return bool(load_settings(include_secrets=False).get('splitview_aktiv', True))


class DetailFenster(QDialog):
    def __init__(self, manager):
        super().__init__(manager.splitter.window())
        self.manager = manager
        self.setWindowTitle(manager.titel)
        self.setObjectName('eigenesDetailfenster')
        self.setLayout(QVBoxLayout())
        self.layout().setContentsMargins(9, 8, 9, 8)
        # Auf skalierten Displays muss die Detailmaske vollständig
        # erreichbar bleiben, statt unter dem Fensterrand zu verschwinden.
        from PySide6.QtWidgets import QScrollArea, QFrame
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.layout().addWidget(self.scroll, 1)
        from ui.sizing import fit_to_screen
        fit_to_screen(self, 880, 650)

    def closeEvent(self, event):
        # Auch der separate Editor darf Änderungen nicht stillschweigend
        # verwerfen. Bei Abbrechen bleibt das Fenster offen.
        mode = self.manager.edit_mode
        if mode is not None and not mode.pruefe_verlassen(self):
            event.ignore()
            return
        self.manager._andocken()
        super().closeEvent(event)


class SplitDetailManager(QObject):
    """Bei wenig Platz oder global deaktivierter Splitview öffnet Doppelklick Details.

    Kein zweites Formular und keine doppelte Fachlogik. Beim Schliessen
    wird das bestehende QWidget wieder in den Splitter eingesetzt.
    """
    def __init__(self, splitter, tree, detail, *, titel='Details bearbeiten', grenze=1100,
                 edit_mode=None, on_double_click=None, can_edit=None):
        super().__init__(splitter)
        self.splitter, self.tree, self.detail = splitter, tree, detail
        self.titel, self.grenze = titel, grenze
        self.dialog = None
        self._before_dialog_sizes = None
        self.edit_mode = edit_mode
        if self.edit_mode is not None:
            self.edit_mode._split_manager = self
        self.on_double_click = on_double_click
        self.can_edit = can_edit
        self._manager_versteckt = False
        # Die fachliche Ansicht kann eine Detailmaske im Kompaktmodus
        # anfordern, ohne sie im Splitter sichtbar zu machen. Diese Absicht
        # muss beim Wechsel zur breiten Ansicht erhalten bleiben.
        self._detail_requested = None
        self._last_ratio = None
        self._restore_on_show = False
        self._update_timer = QTimer(self)
        self._update_timer.setSingleShot(True)
        self._update_timer.timeout.connect(self.aktualisieren)
        tree.itemDoubleClicked.connect(self._doppelklick)
        if edit_mode is not None and edit_mode.direkt:
            tree.installEventFilter(self)
            tree.viewport().installEventFilter(self)
        splitter.splitterMoved.connect(self._groessen_merken)
        splitter.installEventFilter(self)
        detail.installEventFilter(self)

    def separat(self):
        from ui.sizing import compact_display
        return not splitview_eingeschaltet() or compact_display(
            self.splitter, breakpoint=self.grenze)

    def set_detail_requested(self, requested: bool):
        """Fachliche Offen/Geschlossen-Absicht unabhängig vom Layout merken.

        Beim Wechsel von Kompakt- zu Splitansicht darf ein im Hintergrund
        ausgewählter Datensatz nicht plötzlich als "geschlossen" gelten.
        Umgekehrt darf ein bewusst geschlossener Editor nicht auftauchen.
        """
        self._detail_requested = bool(requested)
        self.aktualisieren()

    def _groessen_merken(self, *_):
        sizes = self.splitter.sizes()
        if len(sizes) == 2 and min(sizes) > 0 and sum(sizes) > 0:
            self._last_ratio = sizes[0] / sum(sizes)

    def _groessen_wiederherstellen(self):
        if (self.dialog is not None or self.detail.isHidden() or self.separat()):
            return
        width = max(1, self.splitter.width() - self.splitter.handleWidth())
        # Nach dem kompakten Modus meldet Qt fuer die zuvor versteckte
        # Detailspalte zunaechst 0 Pixel. Ohne initiale Aufteilung wird
        # sie zwar sichtbar, ist aber praktisch nicht bedienbar.
        anteil = self._last_ratio if self._last_ratio is not None else .55
        left = max(1, min(width - 1, round(width * anteil)))
        groessen = self.splitter.sizes()
        zu_klein = (len(groessen) != 2 or min(groessen) <= 0 or
                    groessen[1] < min(280, round(width * .25)))
        if zu_klein or self._restore_on_show:
            self.splitter.setSizes([left, width - left])
        self._restore_on_show = False

    def eventFilter(self, source, event):
        if self.edit_mode is not None and self.edit_mode.direkt:
            mauswechsel = (event.type() == QEvent.MouseButtonPress and source is self.tree.viewport()
                           and self.tree.itemAt(event.position().toPoint()) is not self.tree.currentItem())
            tastaturwechsel = (event.type() == QEvent.KeyPress and source is self.tree
                               and event.key() in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Home, Qt.Key_End,
                                                   Qt.Key_PageUp, Qt.Key_PageDown))
            if (mauswechsel or tastaturwechsel) and not self.edit_mode.pruefe_verlassen(self.tree):
                return True
        if source is self.detail:
            if event.type() == QEvent.Hide:
                self._groessen_merken()
            elif event.type() == QEvent.Show:
                self._restore_on_show = True
                QTimer.singleShot(0, self._groessen_wiederherstellen)
                # Selection handlers may call show() after the last resize.
                # Respect widgets moved to another controller (WWS embedding).
                if self.dialog is None and self.detail.parentWidget() is self.splitter:
                    self._update_timer.start(0)
        elif source is self.splitter and event.type() in (QEvent.Resize, QEvent.Show):
            # Laeuft hoechstens einmal pro Qt-Layoutdurchlauf statt eine
            # Queue von Resize-Callbacks aufzubauen.
            if not self._update_timer.isActive():
                self._update_timer.start(0)
        return False

    def aktualisieren(self):
        if self.dialog is not None or not self.detail or not self.splitter:
            return
        if self.detail.parentWidget() is not self.splitter:
            return
        if self.separat():
            if not self.detail.isHidden():
                self._manager_versteckt = True
            self.detail.hide()
        elif self._detail_requested is not None:
            sichtbar = self._detail_requested
            self._manager_versteckt = False
            self.detail.setVisible(sichtbar)
            if sichtbar:
                self._groessen_wiederherstellen()
        elif self._manager_versteckt:
            self._manager_versteckt = False
            self.detail.show()
            # Keine erzwungene 52/48-Aufteilung nach jedem Oeffnen:
            # Qt und die zuvor vom Benutzer gezogene Position bleiben
            # massgeblich. Nur ein wirklich kollabierter Bereich wird
            # anhand der letzten benutzten Position wiederhergestellt.
            self._groessen_wiederherstellen()
        # Sonst entscheidet weiterhin das Fachformular selbst. 

    def _doppelklick(self, *_):
        if self.can_edit is not None and not self.can_edit():
            return
        if self.on_double_click is not None:
            # Z.B. Personal: Der vorhandene vollstaendige Fachdialog
            # ist die einzige Bearbeitungsmaske, kein zweites Qt-Fenster.
            self.on_double_click()
            return
        # Doppelklick ist immer die vollstaendig editierbare Detailansicht.
        # Nicht gleichzeitig einen zweiten Fachdialog im Tab oeffnen.
        QTimer.singleShot(0, lambda: self.oeffnen(force=True))

    def oeffnen(self, *, force=False):
        if self.can_edit is not None and not self.can_edit():
            return False
        if not force and not self.separat():
            return False
        if self.dialog is not None:
            self.dialog.raise_()
            self.dialog.activateWindow()
            return True
        self._before_dialog_sizes = list(self.splitter.sizes())
        self._groessen_merken()
        self.dialog = DetailFenster(self)
        self.detail.setParent(None)
        self.dialog.scroll.setWidget(self.detail)
        from ui.responsive_forms import protect_form_scroll
        protect_form_scroll(self.dialog.scroll)
        if self.edit_mode is not None:
            self.edit_mode.reset()
            self.edit_mode.set_editing(True)
            # Das separate Fenster ist bereits der Bearbeitungsmodus.
            self.edit_mode.button.hide()
            self.edit_mode.cancel_button.hide()
        self.detail.show()
        self.dialog.show()
        return True

    def _restore_sizes(self, sizes):
        from shiboken6 import isValid
        if (isValid(self.splitter) and self.dialog is None
                and not self.separat() and self.splitter.isVisible()):
            self.splitter.setSizes(sizes)

    def _andocken(self):
        if self.dialog is None:
            return
        dlg = self.dialog
        self.dialog = None
        dlg.scroll.takeWidget()
        if self.edit_mode is not None:
            self.edit_mode.reset()
            # Der Stift gehoert ausschliesslich zur eingebetteten Splitview.
            self.edit_mode.button.setVisible(not self.separat())
        self.detail.setParent(None)
        self.splitter.addWidget(self.detail)
        sizes = self._before_dialog_sizes
        if sizes and len(sizes) == 2:
            self.splitter.setSizes(sizes)
            # Qt berechnet die verfügbaren Pixel nach Reparenting nochmals.
            # Ohne diesen zweiten Aufruf sprang die Liste auf Minimalbreite.
            QTimer.singleShot(0, lambda sizes=sizes: self._restore_sizes(sizes))
        self._before_dialog_sizes = None
        if self.separat():
            self.detail.hide()
        else:
            self.detail.show()


def installiere_detailfenster(splitter, tree, detail, *, titel='Details bearbeiten',
                             grenze=1100, edit_mode=None, on_double_click=None,
                             can_edit=None):
    manager = SplitDetailManager(splitter, tree, detail, titel=titel, grenze=grenze,
                                 edit_mode=edit_mode, on_double_click=on_double_click,
                                 can_edit=can_edit)
    manager.aktualisieren()
    return manager


def aktualisiere_splitviews():
    """Globale Einstellung sofort auf bereits geoeffnete Ansichten anwenden."""
    from PySide6.QtWidgets import QApplication
    app=QApplication.instance()
    if app is None:return
    for top in app.topLevelWidgets():
        for manager in top.findChildren(SplitDetailManager):
            manager.aktualisieren()
