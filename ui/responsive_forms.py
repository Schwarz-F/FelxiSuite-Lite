"""Vertical scrolling with real form row heights, including Windows DPI styles."""
from shiboken6 import isValid
from PySide6.QtCore import QObject, QEvent, QTimer, Qt
from PySide6.QtWidgets import QFormLayout, QScrollArea, QFrame, QHBoxLayout, QBoxLayout, QLabel, QWidget, QApplication


DETAIL_FELDABSTAND = 6
DETAIL_GRUPPENABSTAND = 14
DETAIL_UNTERRAND = 14


def detail_gruppentrenner(form):
    """Add the extra space between logical groups, not between related fields."""
    abstand = QWidget()
    abstand.setFixedHeight(DETAIL_GRUPPENABSTAND - 2 * DETAIL_FELDABSTAND)
    form.addRow(abstand)


class _FormHeight(QObject):
    def __init__(self, scroll):
        super().__init__(scroll)
        self.scroll = scroll
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.update)
        scroll.viewport().installEventFilter(self)
        scroll.widget().installEventFilter(self)
        self.timer.start(0)
        if scroll.property('splitDetailScroll'):
            QApplication.instance().focusChanged.connect(self.fokus_sichern)

    def fokus_sichern(self, _vorher, aktuell):
        if aktuell and self.scroll.widget() is not None and self.scroll.widget().isAncestorOf(aktuell):
            QTimer.singleShot(0, self, lambda: self._feld_sichtbar(aktuell))

    def _feld_sichtbar(self, feld):
        if (isValid(feld) and self.scroll.isVisible() and feld.hasFocus()
                and self.scroll.widget() is not None and self.scroll.widget().isAncestorOf(feld)):
            self.scroll.ensureWidgetVisible(feld, 8, 8)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Resize, QEvent.Show, QEvent.LayoutRequest,
                            QEvent.FontChange, QEvent.StyleChange):
            self.timer.start(0)
        return False

    def update(self):
        widget = self.scroll.widget()
        if widget is None or widget.layout() is None:
            return
        for form in widget.findChildren(QFormLayout):
            if form.rowWrapPolicy() != QFormLayout.WrapLongRows:
                form.setRowWrapPolicy(QFormLayout.WrapLongRows)
            if form.fieldGrowthPolicy() != QFormLayout.AllNonFixedFieldsGrow:
                form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        width = self.scroll.viewport().width()
        for label in widget.findChildren(QLabel):
            if (label.minimumSizeHint().width() > width - 40
                    and label.text() and not label.wordWrap()):
                label.setWordWrap(True)
        # Long action/filter rows must wrap vertically rather than enlarge
        # the scroll content. Preserve their natural width for restoration.
        for row in widget.findChildren(QHBoxLayout):
            # A preceding layout change may synchronously rebuild this form.
            if not isValid(row) or row.property("responsiveFixedRow"):
                continue
            natural_width = row.property('responsiveNaturalWidth')
            required = natural_width if natural_width is not None else row.minimumSize().width()
            budget = width
            ancestor = row.parentWidget()
            while ancestor is not None:
                margins = ancestor.contentsMargins()
                budget -= margins.left() + margins.right()
                parent_layout = ancestor.layout()
                if parent_layout is not None and parent_layout is not row:
                    margins = parent_layout.contentsMargins()
                    budget -= margins.left() + margins.right()
                if ancestor is widget:
                    break
                ancestor = ancestor.parentWidget()
            if not isValid(row):
                continue
            # A compound field in an aligned form gets only its value
            # column, not the entire viewport. Wrap its internal actions
            # before Qt wraps the label plus field onto the left edge.
            if row.property("responsiveAlignedField"):
                owner = row.parentWidget()
                form = owner.layout() if owner is not None else None
                if isinstance(form, QFormLayout):
                    label = form.labelForField(row)
                    if label is not None:
                        budget -= max(label.minimumWidth(), label.sizeHint().width())
                        budget -= max(0, form.horizontalSpacing())
            if required > max(80, budget) and row.direction() != QBoxLayout.TopToBottom:
                row.setProperty('responsiveNaturalWidth', required)
                if isValid(row):
                    row.setDirection(QBoxLayout.TopToBottom)
            elif required <= max(80, budget) and natural_width is not None:
                row.setProperty('responsiveNaturalWidth', None)
                if isValid(row):
                    row.setDirection(QBoxLayout.LeftToRight)
        if not isValid(widget) or self.scroll.widget() is not widget:
            return
        layout = widget.layout()
        if layout is None:
            return
        passform = (layout.totalHeightForWidth(width) if self.scroll.property('splitDetailScroll')
                    else layout.heightForWidth(width))
        height = max(layout.minimumSize().height(), passform)
        if widget.minimumHeight() != height:
            widget.setMinimumHeight(height)


def protect_form_scroll(scroll):
    if hasattr(scroll, '_form_height'):
        return scroll
    # Nach dem Umbrechen weiterhin erreichbare Inhalte sichern, falls
    # z. B. eine eingebettete Tabelle mehr Platz als der Splitter braucht.
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    scroll._form_height = _FormHeight(scroll)
    return scroll


def form_scroll(widget, *, rahmen=True, detail=False):
    """Formular scrollbar machen, ohne in Detailregistern doppelt zu rahmen."""
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    if not rahmen:
        scroll.setObjectName("scrollFormOhneRahmen")
        scroll.setStyleSheet("QScrollArea#scrollFormOhneRahmen { border: none; }")
    if detail:
        scroll.setProperty('splitDetailScroll', True)
    if detail and widget.layout() is not None:
        layout = widget.layout()
        rand = layout.contentsMargins()
        layout.setContentsMargins(rand.left(), rand.top(), rand.right(),
                                  max(rand.bottom(), DETAIL_UNTERRAND))
        if isinstance(layout, QBoxLayout):
            layout.setSpacing(DETAIL_GRUPPENABSTAND)
    scroll.setWidget(widget)
    return protect_form_scroll(scroll)
