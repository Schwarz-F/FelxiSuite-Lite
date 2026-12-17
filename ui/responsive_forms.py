"""Vertical scrolling with real form row heights, including Windows DPI styles."""
from shiboken6 import isValid
from PySide6.QtCore import QObject, QEvent, QTimer, Qt
from PySide6.QtWidgets import QFormLayout, QScrollArea, QFrame, QHBoxLayout, QBoxLayout, QLabel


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
        height = max(layout.minimumSize().height(), layout.heightForWidth(width))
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


def form_scroll(widget):
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setWidget(widget)
    return protect_form_scroll(scroll)
