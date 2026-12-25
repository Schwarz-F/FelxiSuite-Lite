"""Native Eigenschaften- und Variablenansicht des ReportLab Designers.

Der Registry-Katalog bleibt die Quelle der Feldtypen. Änderungen laufen
ausschließlich über das native Modell (Undo/Redo), auch in Dialogen.
"""
from __future__ import annotations

import base64
import copy
import json
import math
import mimetypes
import re
from collections import defaultdict
from pathlib import Path

from PySide6.QtCore import Qt, Signal, QTimer, QLocale
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton,
    QScrollArea, QTableWidget, QTableWidgetItem, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget, QHeaderView, QInputDialog, QSizePolicy, QSpinBox, QDoubleSpinBox,
)

from ui.kit import Panel, field as kit_field
from ui.sizing import fit_to_screen
from ..vendor.app.registry import registry
from ..vendor.app.spec import PAGE_SIZES, parse_number, load_spec
from ..vendor.app.render import build_styles
from .model import _hit, _all


def field(label, control):
    """Use the shared field layout, allowing labels and controls to shrink."""
    wrapper = kit_field(label, control)
    for title in wrapper.findChildren(QLabel, options=Qt.FindDirectChildrenOnly):
        title.setWordWrap(True)
        title.setMinimumWidth(0)
    if isinstance(control, QComboBox):
        control.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        control.setMinimumContentsLength(8)
    control.setMinimumWidth(0)
    control.setSizePolicy(QSizePolicy.Expanding, control.sizePolicy().verticalPolicy())
    return wrapper


class _ReadableTokens:
    """Map visual field labels back to the exact original placeholder strings."""
    pattern = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")

    def __init__(self, labels):
        self.labels = labels
        self.mapping = {}

    def encode(self, text):
        def replace(m):
            original, key = m.group(0), m.group(1).strip()
            label = str(self.labels.get(key) or key.split(".")[-1].replace("_"," ").capitalize())
            label = label.replace("⟦", "(").replace("⟧", ")")
            visible = "⟦" + label + "⟧"
            number = 2
            while visible in self.mapping and self.mapping[visible] != original:
                visible = "⟦" + label + " " + str(number) + "⟧"
                number += 1
            self.mapping[visible] = original
            return visible
        return self.pattern.sub(replace,text)

    def decode(self, text):
        # A whole field may be removed; a partially damaged token must not
        # silently turn into static text.
        def replace(m):
            marker = m.group(0)
            if marker not in self.mapping:
                raise ValueError("Das Variablenfeld ist unvollständig. Bitte erneut einsetzen.")
            return self.mapping[marker]
        result = re.sub(r"⟦[^⟦⟧]+⟧", replace, text)
        if "⟦" in result or "⟧" in result:
            raise ValueError("Das Variablenfeld ist unvollständig. Bitte erneut einsetzen.")
        return result


def _prop(key, label, typ="text", default="", **kw):
    return {"key": key, "label": label, "type": typ, "default": default, **kw}


def _options(*pairs):
    return [{"value": value, "label": label} for value, label in pairs]


def _button(text, slot=None, secondary=True):
    btn = QPushButton(text)
    if secondary:
        btn.setProperty("class", "secondary")
    if slot is not None:
        btn.clicked.connect(slot)
    return btn


def _label(text):
    label = QLabel(text)
    label.setWordWrap(True)
    return label


def _display(value):
    if value is None:
        return ""
    if isinstance(value, (dict, list, bool)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


class _Multiline(QPlainTextEdit):
    editingFinished = Signal()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.editingFinished.emit()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and event.modifiers() & Qt.ControlModifier:
            self.editingFinished.emit()
            event.accept()
        else:
            super().keyPressEvent(event)


class _JsonDialog(QDialog):
    """JSON-Eingaben mit Typprüfung und Fehleranzeige vor der Übernahme."""

    def __init__(self, value, title, parent=None, expected=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.value = copy.deepcopy(value)
        self._expected = expected
        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        self.edit = QPlainTextEdit(json.dumps(value, ensure_ascii=False, indent=2))
        lay.addWidget(self.edit, 1)
        self.error = _label("")
        self.error.hide()
        lay.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Übernehmen")
        buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        fit_to_screen(self, 700, 500, min_w=400, min_h=260)

    def _accept(self):
        try:
            value = json.loads(self.edit.toPlainText(), parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x)))
            if self._expected is not None and not isinstance(value, self._expected):
                raise ValueError("Bitte den angegebenen Datentyp beibehalten.")
        except (ValueError, TypeError) as exc:
            self.error.setText("Ungültige Eingabe: " + str(exc))
            self.error.show()
            return
        self.value = value
        self.accept()


class _TableDataDialog(QDialog):
    """Native Zellentabelle; unveränderte Zellen behalten JSON-Typ und Knotenbezüge."""

    def __init__(self, value, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Tabellendaten bearbeiten")
        self.value = copy.deepcopy(value)
        rows = value if isinstance(value, list) else []
        rows = [r if isinstance(r, list) else [r] for r in rows]
        cols = max(1, max((len(row) for row in rows), default=0))
        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        self.table = QTableWidget(max(1, len(rows)), cols)
        self.table.setObjectName("designerTableData")
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().setDefaultSectionSize(30)
        for ri, row in enumerate(rows):
            for ci, cell in enumerate(row):
                self.table.setItem(ri, ci, self._item(cell))
        lay.addWidget(self.table, 1)
        row_actions = QHBoxLayout()
        for txt, callback in (
            ("Zeile +", lambda: self.table.insertRow(self.table.rowCount())),
            ("Zeile −", self._remove_row),
            ("Spalte +", lambda: self.table.insertColumn(self.table.columnCount())),
            ("Spalte −", self._remove_col),
        ):
            row_actions.addWidget(_button(txt, callback))
        row_actions.addStretch()
        lay.addLayout(row_actions)
        self.error = _label("")
        self.error.hide()
        lay.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Übernehmen")
        buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        fit_to_screen(self, 850, 580, min_w=480, min_h=320)

    @staticmethod
    def _item(value):
        item = QTableWidgetItem(_display(value))
        item.setData(Qt.UserRole, copy.deepcopy(value))
        item.setData(Qt.UserRole + 1, _display(value))
        if isinstance(value, (dict, list)):
            item.setToolTip("Strukturierte Zelle (JSON); unverändert bleiben verknüpfte Knoten erhalten.")
        return item

    def _remove_row(self):
        index = self.table.currentRow()
        if index >= 0 and self.table.rowCount() > 1:
            self.table.removeRow(index)

    def _remove_col(self):
        index = self.table.currentColumn()
        if index >= 0 and self.table.columnCount() > 1:
            self.table.removeColumn(index)

    def _accept(self):
        result = []
        try:
            for ri in range(self.table.rowCount()):
                row = []
                for ci in range(self.table.columnCount()):
                    item = self.table.item(ri, ci)
                    if item is None:
                        row.append("")
                        continue
                    original = item.data(Qt.UserRole)
                    initial = item.data(Qt.UserRole + 1)
                    if item.text() == initial:
                        row.append(original)
                    elif isinstance(original, (dict, list)):
                        parsed = json.loads(item.text())
                        if not isinstance(parsed, type(original)):
                            raise ValueError(f"Zelle {ri+1}/{ci+1} hat einen anderen Datentyp.")
                        row.append(parsed)
                    else:
                        row.append(item.text())
                result.append(row)
        except (ValueError, TypeError) as exc:
            self.error.setText("Strukturierte Zelle ungültig: " + str(exc))
            self.error.show()
            return
        self.value = result
        self.accept()


class _TableCommandsDialog(QDialog):
    """ReportLab-Tabellenstilbefehle mit nativem Befehls-/Bereichseditor."""

    def __init__(self, value, commands, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Tabellenstilbefehle")
        self.value = copy.deepcopy(value)
        self._commands = commands
        root = QVBoxLayout(self)
        root.setSpacing(8)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Befehl", "Von [Spalte, Zeile]", "Bis [Spalte, Zeile]", "Werte (JSON)"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        root.addWidget(self.table, 1)
        for command in value or []:
            self._add(command)
        row = QHBoxLayout()
        row.addWidget(_button("Stilbefehl +", lambda: self._add(["GRID", [0, 0], [-1, -1], 0.5, "#c9c9c9"])))
        def remove():
            if self.table.currentRow() >= 0:
                self.table.removeRow(self.table.currentRow())
        row.addWidget(_button("Entfernen", remove))
        row.addStretch()
        root.addLayout(row)
        self.error = _label("")
        self.error.hide()
        root.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Übernehmen")
        buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        fit_to_screen(self, 900, 520, min_w=550, min_h=340)

    def _add(self, command):
        i = self.table.rowCount()
        self.table.insertRow(i)
        combo = QComboBox()
        for option in self._commands:
            val = str(option.get("value", ""))
            combo.addItem(val, val)
            combo.setItemData(combo.count()-1, option.get("help", ""), Qt.ToolTipRole)
        if combo.findData(command[0]) < 0:
            combo.addItem(str(command[0]), command[0])
        combo.setCurrentIndex(combo.findData(command[0]))
        self.table.setCellWidget(i, 0, combo)
        for index, value in ((1, command[1]), (2, command[2]), (3, command[3:])):
            self.table.setItem(i, index, QTableWidgetItem(json.dumps(value, ensure_ascii=False)))

    def _accept(self):
        try:
            result = []
            for i in range(self.table.rowCount()):
                combo = self.table.cellWidget(i, 0)
                start, end, args = [json.loads(self.table.item(i, j).text()) for j in (1, 2, 3)]
                if not all(isinstance(v, list) and len(v) == 2 and
                           all(isinstance(x, int) and not isinstance(x, bool) for x in v)
                           for v in (start, end)):
                    raise ValueError(f"Zeile {i+1}: Bereich benötigt zwei ganze Zahlen.")
                if not isinstance(args, list):
                    raise ValueError(f"Zeile {i+1}: Werte als JSON-Liste angeben.")
                result.append([combo.currentData(), start, end, *args])
            self.value = result
        except (ValueError, TypeError, AttributeError) as exc:
            self.error.setText("Ungültiger Stilbefehl: " + str(exc))
            self.error.show()
            return
        self.accept()


class _ItemsDialog(QDialog):
    """Native Aufzählung mit hinzufügen, entfernen und sortieren."""

    def __init__(self, value, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Aufzählung bearbeiten")
        self.value = copy.deepcopy(value)
        root = QVBoxLayout(self)
        self.list = QListWidget()
        root.addWidget(self.list, 1)
        for v in value or []:
            self._add(v)
        controls = QHBoxLayout()
        controls.addWidget(_button("Eintrag +", lambda: self._add("", edit=True)))
        def remove():
            if self.list.currentRow() >= 0:
                self.list.takeItem(self.list.currentRow())
        controls.addWidget(_button("Entfernen", remove))
        def move(delta):
            i = self.list.currentRow()
            j = i + delta
            if i >= 0 and 0 <= j < self.list.count():
                item = self.list.takeItem(i)
                self.list.insertItem(j, item)
                self.list.setCurrentItem(item)
        controls.addWidget(_button("↑", lambda: move(-1)))
        controls.addWidget(_button("↓", lambda: move(1)))
        controls.addStretch()
        root.addLayout(controls)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Übernehmen")
        buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        fit_to_screen(self, 650, 400, min_w=480, min_h=320)

    def _add(self, value, edit=False):
        item = QListWidgetItem(_display(value))
        item.setFlags(item.flags() | Qt.ItemIsEditable)
        item.setData(Qt.UserRole, copy.deepcopy(value))
        item.setData(Qt.UserRole + 1, _display(value))
        self.list.addItem(item)
        if edit:
            self.list.setCurrentItem(item)
            self.list.editItem(item)

    def _accept(self):
        self.value = []
        for i in range(self.list.count()):
            value = self.list.item(i)
            self.value.append(copy.deepcopy(value.data(Qt.UserRole)) if value.text() == value.data(Qt.UserRole + 1) else value.text())
        self.accept()


class PropertyInspector(QWidget):
    """Rechter Eigenschaftenbereich: typisierte Felder und native Fachdatenaktionen."""

    def __init__(self, model, parent=None):
        super().__init__(parent)
        self.model = model
        # Der integrierte Workspace routet native Hostaktionen unmittelbar
        # an den bestehenden Sortware-Dialog; standalone ist die direkte
        # Snapshot-Schnittstelle weiterhin nutzbar.
        self.host_action_handler = None
        self.setObjectName("designerPropertyInspector")
        self.setMinimumWidth(225)
        self._mode = "element"
        self._pending = []
        self._busy = False
        self._style_name = ""
        self._output_region = "company_text"
        self._render_scheduled = False
        self._element_fields = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(3, 3, 5, 3)
        root.setSpacing(6)
        header = QVBoxLayout()
        header.setSpacing(4)
        self.title = QLabel("Eigenschaften")
        self.title.setProperty("heading", True)
        header.addWidget(self.title)
        self.mode_combo = QComboBox()
        for key, name in (("element", "Element"), ("advanced", "Erweitert"), ("page", "Seite"), ("style", "Stile"),
                          ("variables", "Variablen"), ("metadata", "Dokumentinfo"),
                          ("build", "PDF-Optionen"), ("fonts", "Schriften"), ("output", "Ausgabeformat")):
            self.mode_combo.addItem(name, key)
        self.mode_combo.setObjectName("designerInspectorMode")
        self.mode_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.mode_combo.setMinimumContentsLength(10)
        self.mode_combo.setMinimumHeight(30)
        self.mode_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.mode_combo.currentIndexChanged.connect(self._mode_changed)
        header.addWidget(self.mode_combo)
        root.addLayout(header)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        root.addWidget(self.scroll, 1)
        self.message = _label("")
        self.message.hide()
        root.addWidget(self.message)
        model.changed.connect(self._changed)
        model.selection_changed.connect(self._selection_changed)
        self._rebuild()

    def _registry(self):
        fn = getattr(self.model.session, "registry", None)
        result = fn() if callable(fn) else registry(self.model.spec.get("styles", {}))
        result = copy.deepcopy(result)
        result["style_names"] = sorted(set(result.get("style_names", [])) | set(self.model.spec.get("styles", {})))
        return result

    def _mode_changed(self, _index):
        mode = self.mode_combo.currentData()
        if mode and mode != self._mode:
            self._show(mode)

    def _show(self, mode):
        if not self.commit_pending():
            self.mode_combo.blockSignals(True)
            self.mode_combo.setCurrentIndex(self.mode_combo.findData(self._mode))
            self.mode_combo.blockSignals(False)
            return
        self._mode = mode
        self.mode_combo.blockSignals(True)
        idx = self.mode_combo.findData(mode)
        if idx >= 0:
            self.mode_combo.setCurrentIndex(idx)
        self.mode_combo.blockSignals(False)
        self._rebuild()

    def show_advanced(self):
        self._show("advanced")

    def geometry(self):
        self._show("element")

    def show_page_settings(self):
        self._show("page")

    def show_styles(self):
        self._show("style")

    def show_variables(self):
        self._show("variables")

    def show_metadata(self):
        self._show("metadata")

    def show_output_settings(self):
        self._show("output")

    def show_build_settings(self):
        self._show("build")

    def show_fonts(self):
        self._show("fonts")

    def _changed(self):
        if not self._busy:
            self._queue_rebuild()

    def _selection_changed(self, _node_id):
        if not self._busy:
            self._mode = "element"
            self.mode_combo.blockSignals(True)
            self.mode_combo.setCurrentIndex(0)
            self.mode_combo.blockSignals(False)
            self._queue_rebuild()

    def _queue_rebuild(self):
        if not self._render_scheduled:
            self._render_scheduled = True
            QTimer.singleShot(0, self._rebuild_queued)

    def _rebuild_queued(self):
        self._render_scheduled = False
        # Unübernommene Eingaben nicht stillschweigend verwerfen.
        if self.commit_pending():
            self._rebuild()

    def _failure(self, exc):
        self.message.setText(str(exc))
        self.message.show()

    def _run(self, callback):
        if self._busy:
            return False
        self._busy = True
        try:
            callback()
            self.message.clear()
            self.message.hide()
            return True
        except (ValueError, TypeError, OSError, RuntimeError, KeyError) as exc:
            self._failure(exc)
            return False
        finally:
            self._busy = False

    def commit_pending(self):
        """Offene Steuerelemente übernehmen; Fehler verhindern Save/Export."""
        if self._busy:
            return True
        for commit in tuple(self._pending):
            if not commit():
                return False
        return True

    def _rebuild(self):
        self._pending.clear()
        self._element_fields.clear()
        old = self.scroll.takeWidget()
        if old is not None:
            old.deleteLater()
        host = QWidget()
        lay = QVBoxLayout(host)
        lay.setContentsMargins(2, 4, 5, 4)
        lay.setSpacing(8)
        self.body = lay
        self.scroll.setWidget(host)
        handlers = {"element": self._element, "advanced": self._element, "page": self._page, "style": self._styles,
                    "variables": self._variables, "metadata": self._metadata,
                    "build": self._build_opts, "fonts": self._fonts, "output": self._output}
        try:
            handlers[self._mode]()
        except (ValueError, TypeError, OSError, RuntimeError, KeyError) as exc:
            self._failure(exc)
        lay.addStretch(1)

    def _group(self, title):
        box = QGroupBox(title)
        layout = QVBoxLayout(box)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(7)
        self.body.addWidget(box)
        return layout

    def _variable_labels(self):
        labels = {}
        for group in self.model.session.fields() or []:
            if isinstance(group,dict):
                for f in group.get("fields",[]) or []:
                    if f.get("key"):
                        labels[f["key"]] = f.get("label") or f["key"]
        for f in self.model.session.host.get("contractFields",[]) or []:
            if f.get("key"):
                key = str(f["key"])
                labels[key] = labels["custom.vertrag." + key] = f.get("label") or key
        return labels

    def _editors(self, layout, descs, values, setter, *, element=False):
        for desc in descs:
            key = desc["key"]
            current = copy.deepcopy(values.get(key, desc.get("default")))
            linked = []
            if element and self.model.session.mode == "document":
                field_keys = self._bound_fields(self.model.selected_id,key)
                if isinstance(field_keys, list):
                    wanted = set(field_keys)
                    linked = [f for f in self._host_records() if f.get("key") in wanted]
            if linked:
                # Bereits gebundene Werte sind keine frei zu ändernden
                # Designtexte. Das native Sortware-Fachformular bleibt ihre
                # einzige Datenquelle (auch wenn die Vorlage keine Tokens
                # mehr enthält, weil der Beleg bereits gebunden ist).
                control = QWidget()
                v = QVBoxLayout(control)
                v.setContentsMargins(0, 0, 0, 0)
                v.setSpacing(4)
                value_label = _label(_ReadableTokens(self._variable_labels()).encode(_display(current)) if not isinstance(current,(list,dict)) else
                                     f"{len(current)} Eintraege mit verknuepften Fachdaten")
                value_label.setTextFormat(Qt.PlainText)
                v.addWidget(value_label)
                generic = bool(self.model.session.host.get("documentFields"))
                for f in linked[:40]:
                    if generic:
                        value = str(f.get("value") or "–")
                        caption = str(f.get("label") or f["key"]) + ((" (berechnet)") if f.get("calculated") else "")
                        line = _label(caption + ": " + value)
                        line.setTextFormat(Qt.PlainText)
                        v.addWidget(line)
                        text = "Berechnungsgrundlage prüfen" if f.get("calculated") else "Daten bearbeiten" if f.get("editable") else "Daten anzeigen"
                    else:
                        text = str(f.get("label") or f["key"]) + " bearbeiten"
                    button = _button(text, lambda _checked=False, k=f["key"]: self._host_field(k))
                    button.setProperty("sortwareFieldKey", f["key"])
                    v.addWidget(button)
                if len(linked)>40:
                    v.addWidget(_button("Weitere Dokumentfelder", self.show_variables))
            else:
                control = self._control(desc, current, lambda val, k=key: setter(k, val), readable=element and self._mode != "advanced")
            control.setObjectName("designerProp_" + key)
            if element:
                self._element_fields[key] = control
            layout.addWidget(field(desc.get("label", key), control))
            if desc.get("help"):
                control.setToolTip(desc["help"])

    def _pending_text(self, widget, getter, initial, setter, signal):
        baseline = [copy.deepcopy(initial)]
        def commit():
            try:
                value = getter()
            except (TypeError, ValueError) as exc:
                self._failure(exc)
                return False
            if value == baseline[0]:
                return True
            if self._run(lambda: setter(value)):
                baseline[0] = copy.deepcopy(value)
                return True
            return False
        signal.connect(commit)
        self._pending.append(commit)
        return commit

    def _control(self, p, value, setter, *, readable=False):
        kind = p["type"]
        if kind == "bool":
            cb = QCheckBox("Aktiv")
            cb.setChecked(value is True or str(value).lower() in ("true", "1", "ja"))
            cb.toggled.connect(lambda val: self._run(lambda: setter(val)))
            return cb
        if kind in ("select", "style", "font"):
            cb = QComboBox()
            cb.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(8)
            options = p.get("options", [])
            if kind == "style":
                options = [{"value": x, "label": x or "Automatisch"} for x in
                           ([""] + self._registry().get("style_names", []))]
            elif kind == "font":
                names = self._registry().get("fonts", []) + [
                    f.get("name", "") for f in self.model.spec.get("fonts", []) if isinstance(f, dict)]
                options = [{"value": f, "label": f} for f in dict.fromkeys(names)]
            for opt in options:
                if isinstance(opt, dict):
                    cb.addItem(str(opt.get("label", opt.get("value", ""))), opt.get("value"))
                else:
                    cb.addItem(str(opt), opt)
            ix = next((i for i in range(cb.count()) if cb.itemData(i) == value), -1)
            if ix < 0:
                cb.addItem(str(value or "Automatisch"), value)
                ix = cb.count() - 1
            cb.setCurrentIndex(ix)
            cb.currentIndexChanged.connect(lambda _: self._run(lambda: setter(cb.currentData())))
            return cb
        if kind in ("tabledata", "json", "shapes", "commands", "items"):
            wrapper = QWidget()
            line = QHBoxLayout(wrapper)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(6)
            data = [copy.deepcopy(value)]
            summary = QLabel()
            summary.setWordWrap(True)
            def refresh():
                v = data[0]
                if kind == "tabledata" and isinstance(v, list):
                    summary.setText(f"{len(v)} Zeilen / {max((len(r) for r in v if isinstance(r,list)), default=0)} Spalten")
                elif isinstance(v, (list, dict)):
                    summary.setText(f"{len(v)} Einträge")
                else:
                    summary.setText(_display(v)[:70] or "Leer")
            def open_dialog():
                if kind == "tabledata":
                    dlg = _TableDataDialog(data[0], self)
                elif kind == "commands" and isinstance(data[0], list) and all(
                    isinstance(c, list) and len(c) >= 3 for c in data[0]):
                    dlg = _TableCommandsDialog(data[0], self._registry().get("table_commands", []), self)
                elif kind == "items" and isinstance(data[0], list):
                    dlg = _ItemsDialog(data[0], self)
                else:
                    expected = list if kind in ("shapes", "commands", "items") else None
                    initial = data[0]
                    if expected is list and not isinstance(initial, list):
                        initial = []
                    dlg = _JsonDialog(initial, p.get("label", "Eigenschaft"), self, expected=expected)
                if dlg.exec() == QDialog.Accepted and self._run(lambda: setter(dlg.value)):
                    data[0] = copy.deepcopy(dlg.value)
                    refresh()
            refresh()
            line.addWidget(summary, 1)
            line.addWidget(_button("Bearbeiten …", open_dialog))
            return wrapper
        if kind in ("textarea", "code"):
            w = _Multiline()
            raw = _display(value)
            tokens = _ReadableTokens(self._variable_labels()) if readable and kind != "code" and "{{" in raw else None
            visible = tokens.encode(raw) if tokens else raw
            markup = readable and kind != "code" and bool(re.search(r"<[^>]+>",raw))
            if markup:
                from .canvas import NativeCanvas
                visible = NativeCanvas._plain_markup(visible)
            w.setPlainText(visible)
            w.setMinimumHeight(76)
            w.setMaximumHeight(min(200, 30 + 24 * int(p.get("rows", 4))))
            if kind == "code":
                # Ausführbarer Python bleibt im nativen Designer gesperrt.
                w.setReadOnly(True)
            else:
                def read_text():
                    edited = w.toPlainText()
                    if edited == visible:
                        return raw
                    decoded = tokens.decode(edited) if tokens else edited
                    return NativeCanvas._rewrite_markup(raw,decoded) if markup else decoded
                self._pending_text(w, read_text, raw, setter, w.editingFinished)
            return w
        if kind == "color":
            wrapper = QWidget()
            line = QHBoxLayout(wrapper)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(6)
            edit = QLineEdit(_display(value))
            def get_color():
                val = edit.text().strip()
                if edit.text() == _display(value):
                    return copy.deepcopy(value)
                if val and not QColor(val).isValid():
                    raise ValueError("Bitte eine gültige Farbe eingeben.")
                return val
            commit = self._pending_text(edit, get_color, value, setter, edit.editingFinished)
            def choose():
                current = QColor(edit.text())
                if not current.isValid():
                    current = QColor("black")
                selected = QColorDialog.getColor(current, self, p.get("label", "Farbe"))
                if selected.isValid():
                    edit.setText(selected.name())
                    commit()
            line.addWidget(edit, 1)
            line.addWidget(_button("Farbe …", choose))
            return wrapper
        if kind == "file":
            wrapper = QWidget()
            line = QHBoxLayout(wrapper)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(6)
            existing = _display(value)
            embedded = existing.startswith("data:")
            edit = QLineEdit("Eingebettete Datei" if embedded else existing)
            edit.setReadOnly(True)
            def choose():
                central = bool(getattr(self.model.session,"central_design",False))
                filename, _ = QFileDialog.getOpenFileName(self, "Lokale Datei auswählen", "",
                                    "Portables Bild (*.png *.jpg *.jpeg)" if central else
                                    "Bilder (*.png *.jpg *.jpeg *.gif *.bmp *.webp *.svg);;Alle Dateien (*)")
                if not filename:
                    return
                try:
                    path = Path(filename)
                    if central and (path.suffix.lower() not in (".png",".jpg",".jpeg") or path.stat().st_size > 180000):
                        raise ValueError("Für zentrale Vorlagen bitte ein PNG oder JPEG unter 180 kB wählen.")
                    if path.stat().st_size > 3_000_000:
                        raise ValueError("Bitte eine Datei unter 3 MB wählen.")
                    # In Vorlagen bleibt das Bild unabhängig vom lokalen Pfad.
                    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
                    if mime.startswith("image/"):
                        encoded = "data:" + mime + ";base64," + base64.b64encode(path.read_bytes()).decode("ascii")
                    else:
                        encoded = str(path)
                    if self._run(lambda: setter(encoded)):
                        edit.setText(path.name)
                except (ValueError, OSError) as exc:
                    self._failure(exc)
            line.addWidget(edit, 1)
            line.addWidget(_button("Datei …", choose))
            def clear():
                if self._run(lambda: setter("")):
                    edit.clear()
            line.addWidget(_button("×", clear))
            return wrapper
        edit = QLineEdit()
        if kind == "lengthlist" and isinstance(value, list):
            initial = "; ".join(str(x) for x in value)
        else:
            initial = _display(value)
        tokens = _ReadableTokens(self._variable_labels()) if readable and kind == "text" and "{{" in initial else None
        shown = tokens.encode(initial) if tokens else initial
        markup = readable and kind == "text" and p["key"] == "text" and bool(re.search(r"<[^>]+>",initial))
        if markup:
            from .canvas import NativeCanvas
            shown = NativeCanvas._plain_markup(shown)
        edit.setText(shown)
        if p.get("password"):
            edit.setEchoMode(QLineEdit.Password)
        def read():
            val = edit.text()
            if kind == "number":
                if val.strip() == "":
                    if p.get("default") in ("", None):
                        return ""
                    raise ValueError("Bitte eine Zahl eingeben.")
                number = parse_number(val)
                if number is None or not math.isfinite(number):
                    raise ValueError("Bitte eine gültige Zahl eingeben.")
                if number < p.get("min", float("-inf")) or number > p.get("max", float("inf")):
                    raise ValueError(f"Wert außerhalb des zulässigen Bereichs für {p.get('label', p['key'])}.")
                return int(number) if number.is_integer() else number
            decoded = tokens.decode(val) if tokens else val
            return NativeCanvas._rewrite_markup(initial,decoded) if markup else decoded
        # Numerische und Listenwerte unverändert belassen, solange der Benutzer
        # nur den Fokus wechselt; konvertiert wird erst nach echter Eingabe.
        def read_if_edited():
            return copy.deepcopy(value) if edit.text() == shown else read()
        self._pending_text(edit, read_if_edited, value, setter, edit.editingFinished)
        return edit

    def _set_path(self, path, key, value, label="Eigenschaft bearbeiten"):
        def mutate(spec):
            section = spec
            for part in path:
                section = section.setdefault(part, {})
            section[key] = copy.deepcopy(value)
        self.model.edit_document(mutate, label)

    def _set_node_prop(self, node_id, key, value):
        if key == "file" and value:
            def mutate(spec):
                def visit(nodes):
                    for item in nodes:
                        if item.get("id") == node_id:
                            props = item.setdefault("props", {})
                            props["file"] = value
                            props.pop("sortwareImageId", None)
                            return True
                        if visit(item.get("children") or []):
                            return True
                    return False
                if visit(spec.get("story") or []):
                    return
                for nodes in spec.get("decorations", {}).values():
                    if visit(nodes):
                        return
                raise ValueError("Das Bildelement ist nicht mehr vorhanden.")
            self.model.edit_document(mutate, "Bildquelle ändern")
        else:
            self.model.set_prop(key, value, node_id)

    def _descriptor(self, node):
        if not node:
            return {}
        node_id = node["id"]
        reg = self._registry()
        location = getattr(self.model, "location", lambda _: None)(node_id)
        zone = location[0] if location else "story"
        parent_id = location[1] if location else None
        while parent_id:
            parent = self.model.node(parent_id)
            if parent and parent.get("type") == "word_band":
                zone = "story"
                break
            parent_loc = getattr(self.model, "location", lambda _: None)(parent_id)
            parent_id = parent_loc[1] if parent_loc else None
        candidates = reg.get("elements", []) if zone == "story" else reg.get("decorations", [])
        return next((d for d in candidates if d["type"] == node["type"]),
                    next((d for d in reg.get("elements", []) + reg.get("decorations", [])
                          if d["type"] == node["type"]), {}))

    def _format_context(self):
        node = self.model.node()
        if not node:
            return {}, {}, {}
        desc = {d["key"]: d for d in self._descriptor(node).get("props", [])}
        props = node.get("props") or {}
        return node, desc, props

    @staticmethod
    def _style_key(desc):
        return next((k for k in ("style", "cellStyle") if k in desc), None)

    def format_state(self):
        node, desc, props = self._format_context()
        result = {"_supported": []}
        if not node:
            return result
        supported = result["_supported"]
        skey = self._style_key(desc)
        alignkey = next((k for k in ("align", "hAlign") if k in desc), None)
        if skey:
            style_name = props.get(skey) or node.get(skey) or desc[skey].get("default") or (
                "Heading" + str(int(props.get("level", 0)) + 1) if node["type"] == "heading" else "Normal")
            result["style"] = style_name
            supported.extend(["style", "fontName", "fontSize", "textColor", "bold", "italic", "leading"])
            if not alignkey:
                supported.append("align")
            try:
                styles = build_styles(load_spec(self.model.spec))
                sty = styles.get(style_name) or styles.get("Normal")
                result.update(fontName=sty.fontName, fontSize=sty.fontSize, leading=sty.leading,
                              textColor=sty.textColor.hexval().replace("0x", "#"),
                              align={0:"left",1:"center",2:"right",4:"justify"}.get(sty.alignment,"left"))
            except (ValueError, TypeError, AttributeError, KeyError):
                result.update(fontName="Helvetica", fontSize=10, leading=12, textColor="#000000", align="left")
        if alignkey:
            supported.append("align")
            result["align"] = props.get(alignkey) or result.get("align") or desc[alignkey].get("default")
        for direct, canonical in (("font","fontName"),("size","fontSize"),("color","textColor")):
            if direct in desc:
                supported.append(canonical)
                result[canonical] = props.get(direct,desc[direct].get("default"))
        font = str(result.get("fontName") or "")
        if font.startswith(("Helvetica","Times","Courier")):
            for k in ("bold","italic"):
                if k not in supported:
                    supported.append(k)
        else:
            supported[:] = [k for k in supported if k not in ("bold","italic")]
        result["bold"] = "bold" in font.lower()
        result["italic"] = "italic" in font.lower() or "oblique" in font.lower()
        if node["type"] in ("paragraph","heading") and "text" in desc and not self._bound_fields(node["id"], "text"):
            supported.append("underline")
            result["underline"] = bool(re.fullmatch(r"<u>.*</u>",str(props.get("text","")),re.S))
        return result

    def _host_records(self):
        host = self.model.session.host or {}
        return host.get("documentFields") or host.get("contractFields") or []

    def _host_bindings(self):
        host = self.model.session.host or {}
        return host.get("documentBindings") or host.get("contractBindings") or {}

    def _bound_fields(self, node_id, key):
        slots = self._host_bindings().get(node_id,{})
        if not isinstance(slots,dict):
            return []
        keys = slots.get(key,[])
        keys = list(keys) if isinstance(keys,list) else []
        if key == "data":
            keys.extend(k for slot, linked in slots.items() if slot.startswith("data") and isinstance(linked,list) for k in linked)
        return list(dict.fromkeys(keys))

    def _format_apply(self, callback):
        ok = self._run(callback)
        if ok:
            self._queue_rebuild()
        return ok

    def format_value(self, key, value):
        if not self.commit_pending():
            return False
        node, desc, props = self._format_context()
        state = self.format_state()
        if not node or key not in state["_supported"]:
            return False
        node_id = node["id"]
        skey = self._style_key(desc)
        if key == "style":
            return self._format_apply(lambda: self._set_node_prop(node_id,skey,value))
        if key == "underline":
            text = str(props.get("text",""))
            if bool(value) == bool(state.get("underline")):
                return True
            return self._format_apply(lambda: self._set_node_prop(node_id,"text",
                "<u>"+text+"</u>" if value else text[3:-4]))
        if key in ("bold","italic"):
            bold = bool(value) if key == "bold" else state.get("bold",False)
            italic = bool(value) if key == "italic" else state.get("italic",False)
            family = next((f for f in ("Helvetica","Courier","Times") if str(state.get("fontName")).startswith(f)),None)
            if not family:
                return False
            if family == "Times":
                value = family + ("-BoldItalic" if bold and italic else "-Bold" if bold else "-Italic" if italic else "-Roman")
            else:
                value = family + ("-BoldOblique" if bold and italic else "-Bold" if bold else "-Oblique" if italic else "")
            key = "fontName"
        direct = {"fontName":"font","fontSize":"size","textColor":"color",
                  "align": next((k for k in ("align","hAlign") if k in desc),"")}.get(key)
        if direct in desc:
            return self._format_apply(lambda: self._set_node_prop(node_id,direct,value))
        style_key = {"align":"alignment"}.get(key,key)
        if not skey:
            return False
        # Der ausgewählte Absatz erhält einen eigenen abgeleiteten Stil.
        # Gemeinsame Vorlagen-Stile und andere Elemente bleiben unverändert.
        previous = state["style"]
        name = "Element_" + re.sub(r"[^a-zA-Z0-9_]", "_", node_id)
        def mutate(spec):
            styles = spec.setdefault("styles",{})
            target = _hit(spec,node_id)[0].setdefault("props",{})
            shared = any(other.get("id") != node_id and any(
                other.get("props",{}).get(k) == previous or other.get(k) == previous
                for k in ("style","cellStyle","titleStyle"))
                for other,*_ in _all(spec)) or any(
                    k != previous and isinstance(v,dict) and v.get("parent") == previous
                    for k,v in styles.items())
            if not shared and previous in styles and re.fullmatch(re.escape(name) + r"(?:_[0-9]+)?", str(previous)):
                styles[previous][style_key] = value
            else:
                unique = name
                suffix = 2
                while unique in styles:
                    unique = name + "_" + str(suffix)
                    suffix += 1
                styles[unique] = {"parent":previous,style_key:value}
                target[skey] = unique
        return self._format_apply(lambda: self.model.edit_document(mutate,"Element formatieren"))

    def edit_element_data(self, node_id=None, key=None):
        """Elementdaten in einem nativen Dialog, z.B. per Doppelklick."""
        if not self.commit_pending():
            return False
        node = self.model.node(node_id)
        if not node:
            return False
        ident = node["id"]
        desc = self._descriptor(node)
        props = node.get("props") or {}
        if key is None:
            key = next((k for k in ("data","items","text","file","shapes","title","recipient_address")
                        if any(p["key"] == k for p in desc.get("props",[]))),None)
        keys = self._bound_fields(ident,key)
        if keys:
            if len(keys) == 1:
                return self._host_field(keys[0])
            self.model.select(ident)
            self._show("advanced")
            return True
        p = next((p for p in desc.get("props",[]) if p["key"] == key),None)
        if not p or p.get("type") == "code":
            return False
        value = copy.deepcopy(props.get(key,p.get("default")))
        typ = p["type"]
        if typ == "tabledata":
            dlg = _TableDataDialog(value,self)
        elif typ == "commands":
            dlg = _TableCommandsDialog(value or [], self._registry().get("table_commands",[]),self)
        elif typ == "items":
            dlg = _ItemsDialog(value or [],self)
        elif typ in ("json","shapes"):
            dlg = _JsonDialog(value,p["label"],self)
        else:
            # Scalar editors share existing validated behavior; advanced panel
            # remains the native source of file/colour/variable pickers.
            self.model.select(ident)
            self._show("element")
            control = self._element_fields.get(key)
            if control is None:
                self._show("advanced")
                control = self._element_fields.get(key)
            if control:
                if node["type"] == "signature_block" and not control.isVisibleTo(self.scroll):
                    self._show("advanced")
                    control = self._element_fields.get(key)
                if control:
                    self.scroll.ensureWidgetVisible(control)
                    control.setFocus()
                    return True
            return False
        if dlg.exec() == QDialog.Accepted:
            return self._run(lambda: self._set_node_prop(ident,key,dlg.value))
        return False

    def table_operation(self,key):
        return self.edit_element_data(key=key)

    def _signature_properties(self,node,descriptor,group):
        """Edit the real signature-block node, not its derived PDF table."""
        ident = node["id"]
        props = node.get("props") or {}
        fields = {d["key"]: d for d in descriptor.get("props",[])}
        handled = set()
        advanced = self._mode == "advanced"
        def set_value(key,value):
            self._set_node_prop(ident,key,value)

        def editors(layout,*keys):
            descs = [fields[key] for key in keys if key in fields]
            handled.update(d["key"] for d in descs)
            self._editors(layout,descs,props,set_value,element=True)

        def spin(layout,key,label,integer=False):
            desc = fields[key]
            widget = QSpinBox() if integer else QDoubleSpinBox()
            if not integer:
                widget.setDecimals(1)
                widget.setSuffix(" pt")
            widget.setRange(desc["min"],desc["max"])
            widget.setKeyboardTracking(False)
            value = parse_number(props.get(key),desc.get("default"))
            widget.setValue(int(value) if integer else float(value))
            widget.setObjectName("designerProp_"+key)
            self._element_fields[key] = widget
            handled.add(key)
            widget.valueChanged.connect(lambda value: self._run(lambda: set_value(key,value)))
            layout.addWidget(field(label,widget))
            return widget

        editors(group,"title")
        count = spin(group,"fieldCount","Anzahl Unterschriftsfelder",True)
        editors(group,"layout")
        labels = self._group("Beschriftungen")
        editors(labels,"label1","label2","label3","label4")
        for i in range(1,5):
            control = self._element_fields.get("label"+str(i))
            if control is not None:
                # The shared field wrapper carries both the control and label.
                control.parentWidget().setVisible(advanced or i <= count.value())

        def update_labels(value):
            for i in range(1,5):
                control = self._element_fields.get("label"+str(i))
                if control is not None:
                    control.parentWidget().setVisible(advanced or i <= value)
        count.valueChanged.connect(update_labels)

        date = QCheckBox("Ort und Datum unter den Linien")
        current = props.get("showDate",fields["showDate"].get("default"))
        date.setChecked(current is True or str(current).lower() in ("true","1","ja"))
        date.setObjectName("designerProp_showDate")
        self._element_fields["showDate"] = date
        handled.add("showDate")
        labels.addWidget(date)
        editors(labels,"dateLabel")
        date_label = self._element_fields.get("dateLabel")
        if date_label is not None:
            date_label.parentWidget().setVisible(advanced or date.isChecked())
            date.toggled.connect(lambda checked: date_label.parentWidget().setVisible(advanced or checked))
        date.toggled.connect(lambda checked: self._run(lambda: set_value("showDate",checked)))

        geometry = self._group("Linien und Abstände")
        spin(geometry,"fieldHeight","Freiraum über der Linie")
        spin(geometry,"gap","Abstand zwischen Unterschriftsfeldern")

        # Signature heading and field captions use different real styles.
        appearance = self._group("Schriftstile")
        editors(appearance,"style","cellStyle")
        # New registry properties remain available without a second editor.
        remaining = [entry for entry in fields.values() if entry["key"] not in handled]
        if remaining:
            self._editors(self._group("Weitere Eigenschaften"),remaining,props,set_value,element=True)

    def _element(self):
        node = self.model.node()
        if not node:
            group = self._group("Kein Element ausgewählt")
            group.addWidget(_label("Wähle ein Dokumentelement in der Vorschau aus."))
            group.addWidget(_button("Seiteneinstellungen", self.show_page_settings))
            return
        node_id = node["id"]
        props = node.get("props") or {}
        descriptor = self._descriptor(node)
        advanced = self._mode == "advanced"
        heading = descriptor.get("label", node["type"])
        if props.get("sortwareContractClause"):
            heading = "Vertragsklausel"
        group = self._group(heading)
        if descriptor.get("doc") and not props.get("sortwareContractClause"):
            group.setProperty("description", descriptor["doc"])
        if node["type"] == "signature_block" and descriptor:
            self._signature_properties(node,descriptor,group)
            return
        if props.get("sortwareContractClause"):
            labels = self._variable_labels()
            tokens = _ReadableTokens(labels)
            old_title = str(props.get("vertragKlauselTitel", ""))
            old_body = str(props.get("vertragKlauselText", ""))
            title = QLineEdit(tokens.encode(old_title))
            body = _Multiline()
            body.setPlainText(tokens.encode(old_body))
            body.setMinimumHeight(116)
            body.setMaximumHeight(190)
            title.setObjectName("designerProp_vertragKlauselTitel")
            body.setObjectName("designerProp_vertragKlauselText")
            title_link = self._bound_fields(node_id,"vertragKlauselTitel")
            body_link = self._bound_fields(node_id,"vertragKlauselText")
            title.setReadOnly(bool(title_link))
            body.setReadOnly(bool(body_link))
            group.addWidget(field("Überschrift", title))
            group.addWidget(field("Klauseltext", body))
            baseline = [(old_title, old_body)]
            baseline_visible = [(title.text(),body.toPlainText())]
            def commit():
                try:
                    current = (title.text(),body.toPlainText())
                    values = (baseline[0][0] if title_link or current[0] == baseline_visible[0][0] else tokens.decode(current[0]),
                              baseline[0][1] if body_link or current[1] == baseline_visible[0][1] else tokens.decode(current[1]))
                except ValueError as exc:
                    self._failure(exc)
                    return False
                if values == baseline[0]:
                    return True
                if self._run(lambda: self.model.set_contract_clause(node_id,*values)):
                    baseline[0] = values
                    baseline_visible[0] = current
                    return True
                return False
            title.editingFinished.connect(commit)
            body.editingFinished.connect(commit)
            self._pending.append(commit)
            fields = self.model.session.host.get("contractFields",[]) or []
            if not fields:
                fields = [{"key": k.removeprefix("custom.vertrag."), "label": value}
                          for k,value in labels.items() if k.startswith("custom.vertrag.")]
            if fields:
                combo = QComboBox()
                combo.setObjectName("designerClauseVariable")
                for f in fields:
                    label = str(f.get("label") or f["key"])
                    value = f.get("value")
                    if value not in (None,""):
                        label += " – " + str(value).replace("\n"," ")[:45]
                    combo.addItem(label,f["key"])
                group.addWidget(field("Vertragsfeld",combo))
                actions = QHBoxLayout()
                def insert():
                    key = combo.currentData()
                    if key and not body_link:
                        body.insertPlainText(tokens.encode("{{custom.vertrag."+key+"}}"))
                        commit()
                add = _button("+",insert)
                add.setToolTip("Variable an der Cursorposition einsetzen")
                add.setEnabled(not body_link)
                add.setFixedWidth(34)
                actions.addWidget(add)
                open_data = _button("Daten öffnen",lambda: self._host_field(combo.currentData()))
                open_data.setVisible(bool(self.model.session.host.get("contractFields")))
                actions.addWidget(open_data,1)
                group.addLayout(actions)
                for key in dict.fromkeys(title_link + body_link):
                    combo_ix = combo.findData(key)
                    if combo_ix >= 0:
                        combo.setCurrentIndex(combo_ix)
                        break
        elif props.get("sortwareImageId") is not None:
            group.addWidget(_label("Verknüpftes Bild: " + str(props["sortwareImageId"])))
            group.addWidget(_button("Bildvariablen auswählen", self.show_variables))
        if descriptor:
            bygroup = defaultdict(list)
            for p in descriptor.get("props", []):
                if node["type"] == "document_header" and self.model.session.mode == "output" and p["key"] == "details_text" and p["key"] not in props:
                    continue
                key = p["key"]
                bound = self._bound_fields(node_id, key)
                if not advanced and not bound:
                    if key in ("style","cellStyle","align","hAlign","font","size","color"):
                        continue
                category = p.get("group", "Inhalt")
                bygroup[category].append(p)
            order = {"Inhalt":0,"Position":1,"Layout":2,"DIN 5008":2,"Gliederung":3,"Achsen":3,"Darstellung":4}
            for i, (name, descs) in enumerate(sorted(bygroup.items(),key=lambda entry:order.get(entry[0],5))):
                target = group if name == "Inhalt" and not props.get("sortwareContractClause") else self._group(name)
                values = dict(props)
                if "style" not in values and node.get("style"):
                    values["style"] = node["style"]
                self._editors(target, descs, values,
                              lambda k, v: self._set_node_prop(node_id, k, v), element=True)
        else:
            group.addWidget(_label("Dieses Element ist im aktuellen Katalog nicht editierbar. Seine Daten bleiben beim Speichern erhalten."))
        # Verträge können auch an bestehenden Absätzen / Tabellen verbundene Felder tragen.
        fields = self._host_records()
        if fields and not props.get("sortwareContractClause"):
            bound = set(re.findall(r"\{\{\s*custom\.vertrag\.([a-z_]+)\s*\}\}", json.dumps(props, ensure_ascii=False)))
            slots = self._host_bindings().get(node_id, {})
            if isinstance(slots, dict):
                # Verknüpfungen einzelner Zellen/Teilbereiche ebenfalls
                # anzeigen, ohne statische Nachbarzellen zu sperren.
                for slot, keys in slots.items():
                    if slot not in self._element_fields and isinstance(keys, list):
                        bound.update(keys)
            for f in fields:
                if f.get("key") in bound:
                    btn = _button(str(f.get("label", f["key"])) + ": " + str(f.get("value") or "–"),
                                  lambda _checked=False, k=f["key"]: self._host_field(k))
                    btn.setProperty("sortwareFieldKey",f["key"])
                    group.addWidget(btn)

    def _page(self):
        pg = self.model.spec.get("page", {})
        group = self._group("Seitenformat")
        descriptors = [
            _prop("size", "Papierformat", "select", "A4",
                  options=[{"value": size, "label": size} for size in PAGE_SIZES]),
            _prop("orientation", "Ausrichtung", "select", "portrait",
                  options=_options(("portrait", "Hochformat"), ("landscape", "Querformat"))),
            _prop("columns", "Spalten", "number", 1, min=1, max=12),
            _prop("gutter", "Spaltenabstand", "length", "6mm"),
        ]
        self._editors(group, descriptors, pg, lambda k, v: self._set_path(("page",), k, v, "Seitenformat"))
        margins = self._group("Seitenränder")
        self._editors(margins, [
            _prop("top", "Oben", "length", "20mm"),
            _prop("bottom", "Unten", "length", "20mm"),
            _prop("left", "Links", "length", "15mm"),
            _prop("right", "Rechts", "length", "15mm"),
        ], pg.get("margins", {}), lambda k, v: self._set_path(("page", "margins"), k, v, "Seitenränder"))

    def _metadata(self):
        records=self._host_records()
        if records:
            group=self._group("Dokumentdaten (Sortware)")
            tree=QTreeWidget()
            tree.setObjectName("designerDocumentValues")
            tree.setHeaderLabels(["Feld","Aktueller Wert"])
            tree.header().setSectionResizeMode(0,QHeaderView.Stretch)
            tree.header().setSectionResizeMode(1,QHeaderView.Stretch)
            categories={}
            for f in records:
                section=f.get("section") or "Dokumentdaten"
                root=categories.get(section)
                if root is None:
                    root=QTreeWidgetItem([section])
                    categories[section]=root
                    tree.addTopLevelItem(root)
                title=str(f.get("label") or f["key"]) + (" (berechnet)" if f.get("calculated") else "")
                item=QTreeWidgetItem([title,str(f.get("value") or "–")])
                item.setData(0,Qt.UserRole,f["key"])
                item.setToolTip(1,str(f.get("value") or ""))
                root.addChild(item)
                root.setExpanded(True)
            tree.itemDoubleClicked.connect(lambda item,_col:
                self._host_field(item.data(0,Qt.UserRole)) if item.data(0,Qt.UserRole) else None)
            tree.setMinimumHeight(250)
            group.addWidget(tree)
        group = self._group("PDF-Dokumentinformationen")
        self._editors(group, [_prop("title", "Titel"), _prop("author", "Verfasser"),
                              _prop("subject", "Betreff"), _prop("keywords", "Schlagwörter"),
                              _prop("creator", "Erstellungsprogramm", default="ReportLab Document Designer")],
                      self.model.spec.get("meta", {}), lambda k, v: self._set_path(("meta",), k, v, "Dokumentinfo"))

    def _build_opts(self):
        opts = self.model.spec.get("build", {})
        group = self._group("PDF-Einstellungen")
        self._editors(group, [_prop("compression", "Komprimieren", "bool", True),
                              _prop("pdf_version", "PDF-Version", "select", "1.7",
                                    options=[{"value": s, "label": s} for s in ("1.3", "1.4", "1.5", "1.6", "1.7")]),
                              _prop("toc", "Inhaltsverzeichnis", "bool", False),
                              _prop("show_boundaries", "Layout-Grenzen drucken", "bool", False),
                              _prop("invariant", "Reproduzierbare PDF-Metadaten", "bool", False)],
                      opts, lambda k, v: self._set_path(("build",), k, v, "PDF-Einstellungen"))
        security = self._group("PDF-Schutz")
        self._editors(security, [_prop("user_password", "Lesepasswort", password=True),
                                _prop("owner_password", "Besitzerpasswort", password=True),
                                _prop("can_print", "Drucken erlauben", "bool", True),
                                _prop("can_modify", "Ändern erlauben", "bool", True),
                                _prop("can_copy", "Kopieren erlauben", "bool", True),
                                _prop("can_annotate", "Notizen erlauben", "bool", True)],
                      opts, lambda k, v: self._set_path(("build",), k, v, "PDF-Schutz"))

    def _styles(self):
        styles = self.model.spec.get("styles", {})
        group = self._group("Absatzstile")
        combo = QComboBox()
        for name in sorted(styles):
            combo.addItem(name, name)
        if combo.count():
            index = combo.findData(self._style_name)
            combo.setCurrentIndex(max(0, index))
            self._style_name = combo.currentData()
        else:
            self._style_name = ""
        def switch(_index):
            if self.commit_pending():
                self._style_name = combo.currentData() or ""
                self._rebuild()
        combo.currentIndexChanged.connect(switch)
        group.addWidget(combo)
        def new():
            if not self.commit_pending():
                return
            name, ok = QInputDialog.getText(self, "Stil anlegen", "Stilname:")
            name = name.strip()
            if not ok or not name:
                return
            if name in self._registry().get("style_names", []):
                self._failure(ValueError("Dieser Stilname ist bereits vergeben."))
                return
            if self._run(lambda: self._set_path(("styles",), name, {"parent": "Normal"}, "Stil anlegen")):
                self._style_name = name
                self._rebuild()
        group.addWidget(_button("Neuer Stil", new, secondary=False))
        # Benutzereigene Stile können entfernt werden, wenn keine Elemente oder
        # anderen Stildefinitionen darauf verweisen.
        def remove():
            name = self._style_name
            if not name or not self.commit_pending():
                return
            spec = copy.deepcopy(self.model.spec)
            spec.get("styles", {}).pop(name, None)
            def uses(value):
                if isinstance(value, dict):
                    return any((key in ("style", "cellStyle", "titleStyle", "parent") and entry == name)
                               or uses(entry) for key, entry in value.items())
                if isinstance(value, list):
                    return any(uses(x) or x == name for x in value)
                return False
            if uses(spec):
                self._failure(ValueError("Dieser Stil wird noch im Dokument verwendet."))
                return
            if QMessageBox.question(self, "Stil entfernen", f"Stil „{name}“ entfernen?") != QMessageBox.Yes:
                return
            if self._run(lambda: self.model.edit_document(
                    lambda s: s.get("styles", {}).pop(name, None), "Stil entfernen")):
                self._style_name = ""
                self._rebuild()
        remove_btn = _button("Stil entfernen", remove)
        remove_btn.setEnabled(bool(self._style_name))
        group.addWidget(remove_btn)
        if self._style_name:
            name = self._style_name
            groups = defaultdict(list)
            for item in self._registry().get("style_props", []):
                groups[item.get("group", "Eigenschaften")].append(item)
            for title, props in groups.items():
                target = self._group(title)
                self._editors(target, props, styles[name],
                              lambda k, v: self._set_path(("styles", name), k, v, "Absatzstil"))

    def _fonts(self):
        group = self._group("Registrierte Schriften")
        fonts = self.model.spec.get("fonts") or []
        listing = QListWidget()
        for font in fonts:
            if isinstance(font, dict):
                listing.addItem(str(font.get("name", "")))
        listing.setMaximumHeight(150)
        group.addWidget(listing)
        def edit():
            dlg = _JsonDialog(fonts, "Schriftregistrierungen bearbeiten", self, expected=list)
            if dlg.exec() == QDialog.Accepted and self._run(lambda: self._set_path((), "fonts", dlg.value, "Schriften registrieren")):
                self._rebuild()
        def add():
            dlg = QDialog(self)
            dlg.setWindowTitle("Schrift registrieren")
            layout = QFormLayout(dlg)
            name = QLineEdit()
            layout.addRow("Schriftname", name)
            paths = {}
            for key, title in (("file", "Schriftdatei"), ("bold", "Fett"), ("italic", "Kursiv"), ("bold_italic", "Fett/kursiv")):
                line = QLineEdit()
                wrapper = QWidget()
                row = QHBoxLayout(wrapper)
                row.setContentsMargins(0, 0, 0, 0)
                row.addWidget(line, 1)
                def choose(_checked=False, inp=line):
                    chosen, _ = QFileDialog.getOpenFileName(dlg, "Schriftdatei", "", "Schriften (*.ttf *.otf)")
                    if chosen:
                        inp.setText(chosen)
                row.addWidget(_button("Datei …", choose))
                layout.addRow(title, wrapper)
                paths[key] = line
            box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            box.accepted.connect(dlg.accept)
            box.rejected.connect(dlg.reject)
            layout.addRow(box)
            fit_to_screen(dlg, 560, 320, min_w=400, min_h=240)
            if dlg.exec() != QDialog.Accepted:
                return
            result = {"name": name.text().strip(), **{k: edit.text().strip() for k, edit in paths.items()}}
            if not result["name"] or not result["file"]:
                self._failure(ValueError("Schriftname und Datei sind erforderlich."))
                return
            if any(f.get("name") == result["name"] for f in fonts):
                self._failure(ValueError("Schriftname bereits vorhanden."))
                return
            if self._run(lambda: self._set_path((), "fonts", fonts + [result], "Schrift registrieren")):
                self._rebuild()
        group.addWidget(_button("Schrift hinzufügen", add))
        group.addWidget(_button("Registrierungen bearbeiten …", edit))

    def _host_field(self, key):
        host = self.model.session.host or {}
        document = {f.get("key") for f in host.get("documentFields", [])}
        contract = {f.get("key") for f in host.get("contractFields", [])}
        if key not in document and key not in contract:
            self._failure(ValueError("Dieses Feld kann nicht im Sortware-Datendialog geöffnet werden."))
            return
        if not self.commit_pending():
            return
        action = ("document-field:" if key in document else "contract-field:") + key
        if callable(self.host_action_handler):
            self._run(lambda: self.host_action_handler(action))
            return
        def ask():
            if self.model.dirty:
                self.model.save()
            self.model.session.request_host_action(action)
        self._run(ask)

    def _variables(self):
        group = self._group("Variablen")
        search = QLineEdit()
        search.setPlaceholderText("Feld suchen …")
        group.addWidget(search)
        groups = self.model.session.fields() or []
        tree = QTreeWidget()
        tree.setObjectName("designerVariableTree")
        records = self._host_records()
        hosted = bool(records) and self.model.session.mode == "document"
        if hosted:
            tree.setHeaderLabels(["Feld", "Aktueller Wert", "Variablen-ID"])
            tree.setColumnHidden(2, True)
        else:
            tree.setHeaderLabels(["Feld", "Variablen-ID"])
            tree.setColumnHidden(1, True)
        tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        tree.header().setSectionResizeMode(1, QHeaderView.Stretch if hosted else QHeaderView.ResizeToContents)
        tree.setMinimumHeight(280)
        record_map = {f["key"]:f for f in records}
        for category in groups:
            if not isinstance(category, dict):
                continue
            root = QTreeWidgetItem([str(category.get("label", category.get("key", "Felder")))])
            tree.addTopLevelItem(root)
            for f in category.get("fields", []) or []:
                key = str(f.get("key", ""))
                if not key:
                    continue
                actual = record_map.get(key)
                if hosted and actual is not None:
                    label = str(actual.get("label", key))
                    if actual.get("calculated"):
                        label += " (berechnet)"
                    item = QTreeWidgetItem([label, str(actual.get("value") or "–"), key])
                    item.setData(0, Qt.UserRole, {"key":key, "host_field":True})
                    item.setToolTip(1, str(actual.get("value") or ""))
                elif hosted:
                    continue
                else:
                    item = QTreeWidgetItem([str(f.get("label", key)), key])
                    item.setData(0, Qt.UserRole, f)
                item.setToolTip(0, key)
                root.addChild(item)
            root.setExpanded(True)
        # PDF-Platzhalter sind auch ohne Sortware-Sitzung verfügbar.
        root = QTreeWidgetItem(["Seitenplatzhalter"])
        tree.addTopLevelItem(root)
        for key in self._registry().get("placeholders", []):
            item = QTreeWidgetItem([str(key), "", str(key)] if hosted else [str(key), str(key)])
            item.setData(0, Qt.UserRole, {"key": key, "literal": True})
            root.addChild(item)
        root.setExpanded(True)
        def filter_tree():
            value = search.text().casefold().strip()
            for i in range(tree.topLevelItemCount()):
                category = tree.topLevelItem(i)
                found = False
                for j in range(category.childCount()):
                    child = category.child(j)
                    matches = not value or value in (child.text(0) + " " + child.text(1) + " " + child.text(2) + " " + category.text(0)).casefold()
                    child.setHidden(not matches)
                    found = found or matches
                category.setHidden(not found)
        search.textChanged.connect(filter_tree)
        def insert(item=None):
            item = item if isinstance(item, QTreeWidgetItem) else tree.currentItem()
            if item is not None:
                record = item.data(0, Qt.UserRole)
                if record:
                    if record.get("host_field"):
                        self._host_field(record["key"])
                    else:
                        self.insert_variable(record)
        tree.itemDoubleClicked.connect(lambda item, _col: insert(item))
        group.addWidget(tree, 1)
        group.addWidget(_button("Ausgewähltes Feld einsetzen / öffnen", insert, secondary=False))
        if self.model.session.mode in ("template", "standalone"):
            def custom(is_image=False):
                key, ok = QInputDialog.getText(self, "Eigene Variable", "Variablen-ID (Buchstaben, Ziffern, _):")
                if not ok:
                    return
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,79}", key):
                    self._failure(ValueError("Ungültige Variablen-ID."))
                    return
                self.insert_variable({"key": "custom.bild." + key if is_image else "custom." + key,
                                      "typ": "Bild" if is_image else "Text"})
            group.addWidget(_button("Eigene Textvariable", lambda: custom(False)))
            group.addWidget(_button("Eigene Bildvariable", lambda: custom(True)))
        try:
            ctx = self.model.session.field_context()
            if ctx.get("vertrag"):
                group.addWidget(_button("Vertragsentwurf aus Bausteinen …", self.show_contract_draft))
        except (AttributeError, OSError, ValueError):
            pass

    def insert_variable(self, record):
        if not self.commit_pending():
            return False
        key = str(record.get("key", ""))
        if not key:
            return False
        if record.get("host_field"):
            self._host_field(key)
            return True
        is_image = record.get("typ") == "Bild" or key == "firma.logo"
        image_id = key.removeprefix("custom.") if is_image else ""
        if self.model.session.mode == "output":
            if is_image and image_id != "firma.logo" or not is_image and not (
                key.startswith(("firma.", "kunde.", "empfaenger.")) or record.get("literal")
            ):
                self._failure(ValueError("Belegdaten gehören in das Dokument, nicht in den Ausgabetyp."))
                return False
        text = key if record.get("literal") else "{{" + key + "}}"
        def action():
            node = self.model.node()
            mode = self.model.session.mode
            if mode == "output":
                if not node or node["type"] not in ("document_header", "text", "image"):
                    raise ValueError("Bitte zuerst einen Kopf-, Text- oder Bildbereich auswählen.")
                ident = node["id"]
                if not is_image:
                    prop = self._output_region if node["type"] == "document_header" else "text"
                    if prop == "logo":
                        prop = "company_text"
            elif is_image:
                ident = self.model.add_element("image")
                prop = "file"
            elif node and node.get("props", {}).get("sortwareContractClause"):
                props = node["props"]
                self.model.set_contract_clause(node["id"], props.get("vertragKlauselTitel", ""),
                                               props.get("vertragKlauselText", "") + text)
                return
            elif node and node["type"] in ("text", "paragraph", "heading", "preformatted"):
                ident = node["id"]
                prop = "text"
            else:
                ident = self.model.add_element("paragraph")
                self.model.set_prop("text", text, ident)
                return
            if is_image:
                self.model.set_prop("sortwareImageId", image_id, ident)
                self.model.set_prop("file", "", ident)
            else:
                props = (self.model.node(ident) or {}).get("props", {})
                self.model.set_prop(prop, str(props.get(prop, "") or "") + text, ident)
        success = self._run(action)
        if success:
            self._rebuild()
        return success

    def _output(self):
        if self.model.session.mode != "output":
            group = self._group("Ausgabeformat")
            group.addWidget(_label("In diesem Modus wird die Briefkopfvorlage separat in Sortware geändert."))
            if self.model.session.mode == "document":
                def open_formats():
                    if not self.commit_pending():
                        return
                    if callable(self.host_action_handler):
                        self._run(lambda: self.host_action_handler("output-formats"))
                        return
                    def ask():
                        if self.model.dirty:
                            self.model.save()
                        self.model.session.request_host_action("output-formats")
                    self._run(ask)
                group.addWidget(_button("Ausgabetypen in Sortware", open_formats))
            return
        cfg = self.model.spec.get("output_format") or {}
        group = self._group("Ausgabetyp")
        self._editors(group, [
            _prop("art", "Ausgabe", "select", "digital", options=_options(("digital", "Digital"), ("brief", "Brief"))),
            _prop("umschlag", "Umschlag", "select", "din-lang", options=_options(
                ("din-lang", "DIN lang"), ("c6-5", "C6/5"), ("c5", "C5"), ("c4", "C4"), ("ohne-fenster", "Ohne Fenster"))),
            _prop("brief_form", "Briefbogenform", "select", "B", options=_options(("A", "A"), ("B", "B"))),
        ], cfg, lambda k, v: self._set_path(("output_format",), k, v, "Ausgabetyp"))
        group.addWidget(_button("Seitenformat ändern", self.show_page_settings))
        area = self._group("Briefkopfbereiche")
        select = QComboBox()
        for k, label in (("company_text", "Firmenangaben"), ("recipient_text", "Empfänger"),
                         ("sender_text", "Rücksendeangabe"), ("logo", "Firmenlogo")):
            select.addItem(label, k)
        has_details = any(n.get("props", {}).get("details_text") for entries in self.model.spec.get("decorations", {}).values()
                          for n in entries if n.get("type") == "document_header")
        if has_details:
            select.addItem("Zusatztext", "details_text")
        select.setCurrentIndex(max(0, select.findData(self._output_region)))
        self._output_region = select.currentData()
        def switch(_):
            if self.commit_pending():
                self._output_region = select.currentData()
                self._rebuild()
        select.currentIndexChanged.connect(switch)
        area.addWidget(select)
        region = self._output_region
        pos = self._group("Position und Größe (mm)")
        self._editors(pos, [_prop(k, label, "number", "", min=0, max=500)
                            for k, label in (("x", "Links"), ("top", "Oben"), ("width", "Breite"), ("height", "Höhe"))],
                      (cfg.get("positions") or {}).get(region, {}),
                      lambda k, v: self._set_output_value("positions", region, k, v))
        if region != "logo":
            style = self._group("Schriftgestaltung")
            self._editors(style, [
                _prop("fontName", "Schrift", "select", "Helvetica", options=[{"value": f, "label": f} for f in ("Helvetica", "Times-Roman", "Courier")]),
                _prop("fontSize", "Größe (pt)", "number", 10, min=4, max=72),
                _prop("color", "Farbe", "color", "#333333"),
                _prop("align", "Ausrichtung", "select", "left", options=_options(("left", "Links"), ("center", "Mitte"), ("right", "Rechts"))),
            ], (cfg.get("styles") or {}).get(region, {}), lambda k, v: self._set_path(("output_format", "styles", region), k, v, "Briefkopfstil"))
        area.addWidget(_button("Variablen auswählen", self.show_variables))

    def _set_output_value(self, kind, region, key, value):
        def mutate(spec):
            target = spec.setdefault("output_format", {}).setdefault(kind, {}).setdefault(region, {})
            if value == "":
                target.pop(key, None)
            else:
                target[key] = value
        self.model.edit_document(mutate, "Briefkopfposition")

    def show_contract_draft(self):
        """Vertragsbausteine in einem nativen Dialog auswählen; keine automatische Speicherung."""
        if not self.commit_pending():
            return
        try:
            catalog = self.model.session.field_context().get("vertrag")
        except (AttributeError, ValueError, OSError) as exc:
            self._failure(exc)
            return
        if not catalog:
            self._failure(ValueError("Für dieses Dokument sind keine Vertragsbausteine verfügbar."))
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Vertragsentwurf aus Bausteinen")
        layout = QVBoxLayout(dlg)
        choices = QTreeWidget()
        choices.setHeaderLabels(["Baustein oder Feld"])
        clauses = QTreeWidgetItem(["Klauseln"])
        fields = QTreeWidgetItem(["Vertragsfelder"])
        choices.addTopLevelItems([clauses, fields])
        for parent, items in ((clauses, catalog.get("bausteine", [])), (fields, catalog.get("felder", []))):
            for f in items:
                item = QTreeWidgetItem([str(f.get("label", f["key"]))])
                item.setData(0, Qt.UserRole, f["key"])
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(0, Qt.Checked if f.get("default", parent is fields) else Qt.Unchecked)
                item.setToolTip(0, str(f.get("text", "")))
                parent.addChild(item)
            parent.setExpanded(True)
        layout.addWidget(choices, 1)
        replace = QCheckBox("Bestehenden Vertragstext ersetzen")
        modern = QCheckBox("Modernes Vertragslayout aus Vorlage generieren")
        modern.toggled.connect(lambda checked: replace.setChecked(True) if checked else None)
        layout.addWidget(replace)
        layout.addWidget(modern)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Ok).setText("Entwurf übernehmen")
        box.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        box.accepted.connect(dlg.accept)
        box.rejected.connect(dlg.reject)
        layout.addWidget(box)
        fit_to_screen(dlg, 720, 640, min_w=440, min_h=320)
        if dlg.exec() != QDialog.Accepted:
            return
        if replace.isChecked() and QMessageBox.question(
                self, "Vertragstext ersetzen", "Den vorhandenen Vertragstext im Entwurf ersetzen?") != QMessageBox.Yes:
            return
        def selected(parent):
            return [parent.child(i).data(0, Qt.UserRole) for i in range(parent.childCount())
                    if parent.child(i).checkState(0) == Qt.Checked]
        def generate():
            result = self.model.session.contract_draft(selected(clauses), selected(fields),
                                                       ersetzen=replace.isChecked(), modern=modern.isChecked())
            story = copy.deepcopy(result.get("story") or [])
            if not story:
                raise ValueError("Keine Vertragsbausteine erzeugt.")
            def mutate(spec):
                mappings = {}
                styles = spec.setdefault("styles", {})
                proposed = result.get("styles") or {}
                # Entspricht den bisherigen Vertragsbausteinen: nur neue
                # Überschriften erhalten den Vertragsstil; bestehende Stile
                # bleiben auch bei Namenskonflikten unverändert.
                if not modern.isChecked():
                    proposed = {
                        "Vertrag_Titel": {"parent": "Heading1", "fontSize": 16, "leading": 20,
                                           "spaceBefore": 0, "spaceAfter": 10, "textColor": "#17212a"},
                        "Vertrag_Abschnitt": {"parent": "Heading2", "fontSize": 11, "leading": 14,
                                              "spaceBefore": 9, "spaceAfter": 4, "textColor": "#17212a"},
                    }
                    for node in story:
                        if node.get("type") == "heading":
                            props = node.setdefault("props", {})
                            props["style"] = "Vertrag_Abschnitt" if props.get("level") else "Vertrag_Titel"
                for name, cfg in proposed.items():
                    unique = name
                    i = 2
                    while unique in styles and styles[unique] != cfg:
                        unique = f"{name}_{i}"
                        i += 1
                    styles.setdefault(unique, cfg)
                    mappings[name] = unique
                def rebind(nodes):
                    for node in nodes:
                        for k in ("style", "cellStyle"):
                            props = node.get("props", {})
                            if props.get(k) in mappings:
                                props[k] = mappings[props[k]]
                        rebind(node.get("children") or [])
                rebind(story)
                if replace.isChecked():
                    spec["story"] = story
                else:
                    spec.setdefault("story", []).extend(story)
            self.model.edit_document(mutate, "Vertragsentwurf übernehmen")
            self.model.select(story[0]["id"])
        if self._run(generate):
            self._show("element")
