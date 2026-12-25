"""Klauseln eines einzelnen Vertragsentwurfs bearbeiten, nicht die Firmenvorlage."""
from copy import deepcopy
import re

from PySide6.QtCore import QEvent, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPalette, QTextDocument
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFormLayout, QHBoxLayout, QLabel,
                               QHeaderView, QInputDialog, QLineEdit, QMessageBox, QPlainTextEdit,
                               QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QToolButton,
                               QVBoxLayout, QWidget)

from integrations.reportlab_designer.vendor import vertragsbausteine
from services import vertragsklauseln
from ui.shell import svg_icon


class _KlauselTabelle(QTableWidget):
    """Zwei Tabellenspalten, aber dieselbe zeilenbasierte Auswahlschnittstelle."""
    currentRowChanged = Signal(int)

    def __init__(self):
        super().__init__(0, 2)
        self.currentCellChanged.connect(self._zelle_gewechselt)
        self.setHorizontalHeaderLabels(["Nr.", "Überschrift"])
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.setSortingEnabled(False)  # Dokumentreihenfolge ist keine Alphabet-Sortierung.
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(32)
        kopf = self.horizontalHeader()
        kopf.setSectionsMovable(False)
        kopf.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        kopf.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.setMinimumHeight(155)

    def _zelle_gewechselt(self, row, _col, old_row, _old_col):
        if row != old_row:
            self.currentRowChanged.emit(row)

    def setCurrentRow(self, row):
        if 0 <= row < self.rowCount():
            self.setCurrentCell(row, 1)
        else:
            self.setCurrentCell(-1, -1)

    def item(self, row, column=1):
        return super().item(row, column)


_ICON_PFADE = {
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "hoch": '<path d="M12 19V5m-6 6 6-6 6 6"/>',
    "runter": '<path d="M12 5v14m-6-6 6 6 6-6"/>',
    "entfernen": '<path d="m6 6 12 12M18 6 6 18"/>',
}


class VertragsklauselnEditor(QWidget):
    changed = Signal()

    def __init__(self, *, bausteine_laden=None, parent=None):
        super().__init__(parent)
        self._bausteine_laden = bausteine_laden
        self._klauseln = []
        self._paragrafen = None
        self._laden = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)
        from ui.bedienhinweise import als_kurzinfo
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setObjectName("vertragsklauselnSplit")
        self.splitter.setAccessibleName("Klauseltabelle und Details")
        als_kurzinfo(self.splitter, "Standard- und eigene Klauseln bearbeiten und sortieren. "
                     "Im Dokumenteditor lassen sich die Klauseln direkt platzieren.")
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setOpaqueResize(True)
        self.splitter.setHandleWidth(7)
        layout.addWidget(self.splitter, 1)

        links, rechts = QWidget(), QWidget()
        links.setMinimumWidth(152)
        rechts.setMinimumWidth(232)
        self.splitter.addWidget(links)
        self.splitter.addWidget(rechts)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 2)
        self.splitter.handle(1).setToolTip("Breite von Klauseltabelle und Details ändern")
        self.splitter.handle(1).setAccessibleName("Teilung zwischen Klauseln und Details")
        links_layout, rechts_layout = QVBoxLayout(links), QVBoxLayout(rechts)
        for spalte in (links_layout, rechts_layout):
            spalte.setContentsMargins(0, 0, 0, 0)
            spalte.setSpacing(7)
        self._icon_knoepfe = {}
        links_layout.addWidget(self._ueberschrift("Klauselübersicht"))
        werkzeuge = QHBoxLayout()
        werkzeuge.setContentsMargins(0, 0, 0, 0)
        werkzeuge.setSpacing(5)
        links_layout.addLayout(werkzeuge)
        self.neu_knopf = self._icon_knopf(werkzeuge, "plus", "Klausel hinzufügen", self._neu)
        werkzeuge.addSpacing(2)
        self.hoch_knopf = self._icon_knopf(werkzeuge, "hoch", "Klausel nach oben", lambda: self._verschieben(-1))
        self.runter_knopf = self._icon_knopf(werkzeuge, "runter", "Klausel nach unten", lambda: self._verschieben(1))
        self.loeschen_knopf = self._icon_knopf(werkzeuge, "entfernen", "Klausel entfernen", self._loeschen)
        werkzeuge.addStretch(1)
        self.liste = _KlauselTabelle()
        self.liste.setAccessibleName("Vertragsklauseln")
        links_layout.addWidget(self.liste, 1)
        self.liste.currentRowChanged.connect(self._auswahl_geaendert)
        katalog = QHBoxLayout()
        links_layout.addLayout(katalog)
        self.baustein_knopf = self._knopf(katalog, "Aus Bausteinen …", self._baustein)
        katalog.addStretch()
        self._details_titel = self._ueberschrift("Klauseldetails")
        rechts_layout.addWidget(self._details_titel)

        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(8)
        form.setVerticalSpacing(7)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        rechts_layout.addLayout(form, 1)
        self.titel = QLineEdit()
        self.titel.setMaxLength(vertragsklauseln.MAX_TITEL)
        self.titel.setAccessibleName("Klauselüberschrift")
        self.titel.setPlaceholderText("z. B. Übergabe der Ergebnisse")
        form.addRow("Überschrift:", self.titel)
        self.text = QPlainTextEdit()
        self.text.setAccessibleName("Klauseltext")
        self.text.setPlaceholderText("Vereinbarte Einzelheiten und Absätze eingeben.")
        self.text.setMinimumHeight(155)
        self.text.setTabChangesFocus(True)
        form.addRow("Klauseltext:", self.text)
        self.zaehler = QLabel()
        form.addRow("", self.zaehler)
        felder = QHBoxLayout()
        self.feld = QComboBox()
        self.feld.setAccessibleName("Vertragsfeld in Klausel einsetzen")
        for key, label in vertragsbausteine.FELDER.items():
            self.feld.addItem(label, "{{custom.vertrag." + key + "}}")
        felder.addWidget(self.feld, 1)
        self.feld_knopf = self._knopf(felder, "Feld einsetzen", self._feld_einsetzen)
        form.addRow("Platzhalter:", felder)
        self.titel.textChanged.connect(self._aktualisieren)
        self.text.textChanged.connect(self._aktualisieren)
        self._auswahl_geaendert(-1)
        self._icons_aktualisieren()

    @staticmethod
    def _ueberschrift(text):
        label = QLabel(text)
        font = label.font()
        font.setBold(True)
        label.setFont(font)
        label.setWordWrap(True)
        return label

    def _icon_knopf(self, layout, symbol, label, slot):
        btn = QToolButton()
        btn.setObjectName("vertragsklauselIcon")
        btn.setFixedSize(32, 32)
        btn.setIconSize(QSize(22, 22))
        # Normale App-Dropdownschaltflächen reservieren 12 px je Seite.
        # Das würde das Symbol im quadratischen Werkzeugknopf wegskalieren.
        btn.setStyleSheet("QToolButton#vertragsklauselIcon { padding: 0px; }")
        btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        btn.setToolTip(label)
        btn.setAccessibleName(label)
        btn.clicked.connect(slot)
        layout.addWidget(btn)
        self._icon_knoepfe[symbol] = btn
        return btn

    def _icons_aktualisieren(self):
        palette = self.palette()
        dunkel = palette.color(QPalette.ColorRole.Base).lightness() < 130
        neutral = palette.color(QPalette.ColorRole.Text).name()
        for symbol, btn in self._icon_knoepfe.items():
            farben = {"plus": "#74c99a" if dunkel else "#217346",
                      "entfernen": "#ef9996" if dunkel else "#9c302d"}
            icon = svg_icon(_ICON_PFADE[symbol], farben.get(symbol, neutral), size=22)
            inaktiv = svg_icon(_ICON_PFADE[symbol], palette.color(QPalette.ColorGroup.Disabled,
                                                                 QPalette.ColorRole.Text).name(), size=22)
            icon.addPixmap(inaktiv.pixmap(QSize(22, 22)), QIcon.Mode.Disabled)
            btn.setIcon(icon)

    def changeEvent(self, event):
        super().changeEvent(event)
        if hasattr(self, "_icon_knoepfe") and event.type() in (QEvent.Type.PaletteChange, QEvent.Type.StyleChange):
            self._icons_aktualisieren()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "splitter"):
            return
        orientation = Qt.Orientation.Horizontal if event.size().width() >= 470 else Qt.Orientation.Vertical
        if self.splitter.orientation() != orientation:
            self.splitter.setOrientation(orientation)
        if not getattr(self, "_teiler_gesetzt", False) and orientation == Qt.Orientation.Horizontal:
            self.splitter.setSizes([max(150, event.size().width() // 3), event.size().width() * 2 // 3])
            self._teiler_gesetzt = True

    @staticmethod
    def _knopf(layout, label, slot):
        btn = QPushButton(label)
        btn.setProperty("class", "secondary")
        btn.setAutoDefault(False)
        btn.clicked.connect(slot)
        layout.addWidget(btn)
        return btn

    def daten(self):
        return deepcopy(self._klauseln)

    def laden(self, klauseln):
        aktuell = self.liste.currentRow()
        ident = self._klauseln[aktuell]["id"] if 0 <= aktuell < len(self._klauseln) else None
        self._klauseln = vertragsklauseln.pruefen(klauseln, vollstaendig=False)
        row = next((i for i, klausel in enumerate(self._klauseln) if klausel["id"] == ident),
                   0 if self._klauseln else -1)
        self._liste_aufbauen(row)

    def _listentitel(self, row):
        return self._klauseln[row]["titel"].strip() or "Neue Klausel"

    def _nummer(self, row):
        if self._paragrafen is None:
            return str(row + 1)
        return self._paragrafen.get(self._klauseln[row]["id"], "–")

    def nummern_anzeigen(self, spec):
        self._paragrafen = {}
        for node in spec.get("story", []):
            ident = node.get("id", "")
            if not vertragsklauseln.ist_klauselknoten(ident):
                continue
            titel = next((child for child in node.get("children", []) if child.get("type") == "heading"), None)
            text = (titel or {}).get("props", {}).get("text", "")
            nummer = re.match(r"^§\s*(\d+)", text)
            if nummer:
                self._paragrafen[ident[len(vertragsklauseln.PRAEFIX):]] = "§ " + nummer[1]
        for row in range(self.liste.rowCount()):
            item = self.liste.item(row, 0)
            if item is not None:
                item.setText(self._nummer(row))

    def _liste_aufbauen(self, row):
        with QSignalBlocker(self.liste):
            self.liste.clearContents()
            self.liste.setRowCount(len(self._klauseln))
            for i in range(len(self._klauseln)):
                nr = QTableWidgetItem(self._nummer(i))
                nr.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                titel = self._listentitel(i)
                kopf = QTableWidgetItem(titel)
                kopf.setToolTip(titel)
                self.liste.setItem(i, 0, nr)
                self.liste.setItem(i, 1, kopf)
            self.liste.setCurrentRow(row)
        self._auswahl_geaendert(row)

    def _auswahl_geaendert(self, row):
        index_ok = 0 <= row < len(self._klauseln)
        klausel = self._klauseln[row] if index_ok else {}
        self._laden = True
        try:
            self.titel.setText(klausel.get("titel", ""))
            self.text.setPlainText(klausel.get("text", ""))
        finally:
            self._laden = False
        for widget in (self.titel, self.text, self.feld, self.feld_knopf, self.loeschen_knopf):
            widget.setEnabled(index_ok)
        self._details_titel.setText(f"Klauseldetails · {row + 1} von {len(self._klauseln)}" if index_ok else "Klauseldetails")
        self.hoch_knopf.setEnabled(index_ok and row > 0)
        self.runter_knopf.setEnabled(index_ok and row + 1 < len(self._klauseln))
        weitere = len(self._klauseln) < vertragsklauseln.MAX_ANZAHL
        self.neu_knopf.setEnabled(weitere)
        self.baustein_knopf.setEnabled(weitere)
        self._zaehler()

    def _zaehler(self):
        self.zaehler.setText(f"{len(self.text.toPlainText())} von {vertragsklauseln.MAX_TEXT} Zeichen")

    def _aktualisieren(self, *_):
        row = self.liste.currentRow()
        if self._laden or not 0 <= row < len(self._klauseln):
            return
        klausel = self._klauseln[row]
        titel = self.titel.text()
        text = self.text.toPlainText()
        if klausel["titel"] == titel and klausel["text"] == text:
            return
        klausel.update(titel=titel, text=text)
        eintrag = self.liste.item(row)
        titel_anzeige = self._listentitel(row)
        eintrag.setText(titel_anzeige)
        eintrag.setToolTip(titel_anzeige)
        self._zaehler()
        self.changed.emit()

    def _hinzufuegen(self, titel="", text=""):
        if len(self._klauseln) >= vertragsklauseln.MAX_ANZAHL:
            return
        klausel = vertragsklauseln.neue_klausel(titel, text)
        if self._klauseln and "vor" in self._klauseln[-1]:
            klausel["vor"] = self._klauseln[-1]["vor"]
        self._klauseln.append(klausel)
        self._liste_aufbauen(len(self._klauseln) - 1)
        self.titel.setFocus()
        self.changed.emit()

    def _neu(self):
        self._hinzufuegen()

    def _baustein(self):
        try:
            katalog = tuple(self._bausteine_laden() if self._bausteine_laden else vertragsbausteine.BAUSTEINE)
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
            QMessageBox.warning(self, "Vertragsbausteine", str(exc))
            return
        namen = [f"{i + 1}. {baustein.titel}" for i, baustein in enumerate(katalog)]
        name, okay = QInputDialog.getItem(self, "Vertragsbaustein übernehmen",
                                         "Als bearbeitbare Kopie in diesen Entwurf übernehmen:", namen, editable=False)
        if not okay or name not in namen:
            return
        baustein = katalog[namen.index(name)]
        # Der Dokumenteditor speichert Bausteine zum Teil mit HTML-Formatierung.
        # Das getrennte Klauselfeld zeigt und speichert bewusst Klartext.
        doc = QTextDocument()
        doc.setHtml(baustein.text or "")
        inhalt = doc.toPlainText()
        felder = [vertragsbausteine.FELDER[s] + ": {{custom.vertrag." + s + "}}" for s in baustein.felder
                  if s in vertragsbausteine.FELDER]
        self._hinzufuegen(baustein.titel, "\n\n".join(filter(None, (inhalt, "\n".join(felder)))))

    def _verschieben(self, richtung):
        aktuell = self.liste.currentRow()
        ziel = aktuell + richtung
        if not (0 <= aktuell < len(self._klauseln) and 0 <= ziel < len(self._klauseln)):
            return
        # Die beiden Tabellenplätze behalten ihren jeweiligen Dokumentanker.
        # Fehlt er, gilt weiterhin die normale Position vor den Unterschriften.
        verschoben, nachbar = self._klauseln[aktuell], self._klauseln[ziel]
        von, nach = verschoben.pop("vor", None), nachbar.pop("vor", None)
        if nach is not None:
            verschoben["vor"] = nach
        if von is not None:
            nachbar["vor"] = von
        self._klauseln.insert(ziel, self._klauseln.pop(aktuell))
        self._liste_aufbauen(ziel)
        self.changed.emit()

    def _loeschen(self):
        row = self.liste.currentRow()
        if not 0 <= row < len(self._klauseln):
            return
        frage = QMessageBox.question(self, "Klausel entfernen",
                                     "Diese Klausel aus dem aktuellen Entwurf entfernen?")
        if frage != QMessageBox.StandardButton.Yes:
            return
        del self._klauseln[row]
        self._liste_aufbauen(min(row, len(self._klauseln) - 1))
        self.changed.emit()

    def _feld_einsetzen(self):
        if self.text.isEnabled():
            self.text.insertPlainText(self.feld.currentData())
            self.text.setFocus()

