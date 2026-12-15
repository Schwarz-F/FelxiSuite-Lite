"""Leichtgewichtige Datenzeilen fuer die modellbasierte Beleguebersicht.

Die Zeilen sind bewusst **keine QTreeWidgetItem**. Damit kann das
QAbstractItemModel unabhaengig von dem alten Item-Widget arbeiten.
Qt-Grafikklassen werden nur fuer die Darstellungseigenschaften geladen.
"""
from __future__ import annotations


class BelegBaumKnoten:
    """Baumknoten mit dem kleinen, von den Belegaktionen benoetigten API.

    Knoten werden erst beim Einfuegen in das Modell diesem zugeordnet.
    Die Elternbeziehung und die Position sind bereits ohne Qt benutzbar.
    """

    __slots__ = (
        '_texts', '_children', '_parent', '_row', '_model', '_roles',
        '_fonts', '_foregrounds', '_alignments',
    )

    def __init__(self, texts=()):
        self._texts = [str(x) if x is not None else '' for x in texts]
        self._children = []
        self._parent = None
        self._row = -1
        self._model = None
        self._roles = {}
        self._fonts = {}
        self._foregrounds = {}
        self._alignments = {}

    def uebernehme_anzeige(self, quelle, spalten=12):
        """Uebernimmt nur veraenderte Anzeigeattribute einer neuen Zeile.

        Die alte Zeile bleibt (samt Selektion, Eltern- und Modellindex)
        erhalten. Anders als der alte 12-Spalten-Setter erzeugt dies keine
        QFont-/QBrush-Kopien fuer alle unveraenderten Zellen. Ein fehlendes
        Format in der Quelle entfernt ein mittlerweile veraltetes Format.
        """
        if not isinstance(quelle, BelegBaumKnoten):
            raise TypeError('Anzeigequelle muss ein BelegBaumKnoten sein')
        for column in range(spalten):
            value = quelle.text(column)
            if self.text(column) != value:
                self.setText(column, value)
            for name in ('_foregrounds', '_fonts', '_alignments'):
                ziel = getattr(self, name)
                neu = getattr(quelle, name)
                if column not in neu:
                    ziel.pop(column, None)
                elif ziel.get(column) != neu[column]:
                    ziel[column] = neu[column]
        # Stabile Beleg-ID bleibt erhalten; das Datumssortierfeld kann sich
        # aber auch ohne Textaenderung der sichtbaren Datumsspalte aendern.
        from PySide6.QtCore import Qt
        sort_key = (4, int(Qt.UserRole))
        if sort_key in quelle._roles:
            self._roles[sort_key] = quelle._roles[sort_key]
        else:
            self._roles.pop(sort_key, None)

    def text(self, column):
        return self._texts[column] if 0 <= column < len(self._texts) else ''

    def setText(self, column, value):
        if column < 0:
            return
        if column >= len(self._texts):
            self._texts.extend([''] * (column + 1 - len(self._texts)))
        self._texts[column] = str(value) if value is not None else ''

    def data(self, column, role):
        return self._roles.get((int(column), int(role)))

    def setData(self, column, role, value):
        self._roles[(int(column), int(role))] = value

    def font(self, column):
        from PySide6.QtGui import QFont
        value = self._fonts.get(column)
        return QFont(value) if value is not None else QFont()

    def setFont(self, column, font):
        from PySide6.QtGui import QFont
        self._fonts[column] = QFont(font)

    def foreground(self, column):
        from PySide6.QtGui import QBrush
        value = self._foregrounds.get(column)
        return QBrush(value) if value is not None else QBrush()

    def setForeground(self, column, brush):
        from PySide6.QtGui import QBrush
        self._foregrounds[column] = QBrush(brush)

    def textAlignment(self, column):
        return self._alignments.get(column, 0)

    def setTextAlignment(self, column, alignment):
        self._alignments[column] = alignment

    def parent(self):
        return self._parent

    def childCount(self):
        return len(self._children)

    def child(self, row):
        return self._children[row] if 0 <= row < len(self._children) else None

    def indexOfChild(self, node):
        return node._row if (node is not None and node._parent is self
                             and 0 <= node._row < len(self._children)
                             and self._children[node._row] is node) else -1

    def addChild(self, node):
        if not isinstance(node, BelegBaumKnoten):
            raise TypeError('Modellansicht erwartet einen BelegBaumKnoten')
        if node._parent is not None or node._model is not None:
            raise ValueError('Belegbaum-Knoten ist bereits eingehangen')
        # Auch zyklische Verknuepfungen duerfen nicht entstehen.
        if node is self or self._is_descendant_of(node):
            raise ValueError('Zyklische Belegbaum-Hierarchie')
        model = self._model
        if model is not None:
            model._append_child(self, node)
        else:
            node._parent = self
            node._row = len(self._children)
            self._children.append(node)

    def addChildren(self, nodes):
        for node in nodes:
            self.addChild(node)

    def takeChild(self, row):
        if not 0 <= row < len(self._children):
            return None
        if self._model is not None:
            return self._model._remove_child(self, row)
        child = self._children.pop(row)
        child._parent = None
        child._detach()
        for new_row in range(row, len(self._children)):
            self._children[new_row]._row = new_row
        return child

    def _is_descendant_of(self, node):
        parent = self
        while parent is not None:
            if parent is node:
                return True
            parent = parent._parent
        return False

    def _attach(self, model, row):
        self._model = model
        self._row = row
        for i, child in enumerate(self._children):
            child._parent = self
            child._attach(model, i)

    def _detach(self):
        self._model = None
        self._row = -1
        for child in self._children:
            child._detach()

    def __repr__(self):
        return f'BelegBaumKnoten({self.text(0)!r}, kinder={len(self._children)})'
