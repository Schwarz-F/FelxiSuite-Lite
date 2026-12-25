"""Rechtsklick-Menüs (Kontextmenüs) für Tabellen/Bäumen/Listen — und
generell: Navigation per Rechtsklick auf freie Flächen des Hauptfensters.

- attach_standard_context_menu(view, actions=...): hängt an QTreeWidget,
  QTableWidget oder QListWidget ein Kontextmenü mit den Standard-Aktionen
  'Zelle kopieren' + 'Zeile kopieren' (tab-getrennt, Excel-tauglich),
  optional 'Einfügen' (Clipboard-Zeilen als Positionen) und optionalen
  Menüpunkten des Moduls:
      actions = [(label, callback[, enabled]), ..., None, ...]
  None erzeugt einen Trenner; enabled=False graut den Punkt aus.

- attach_window_context_menu(widget, app): Rechtsklick auf freie Flächen
  des Hauptfensters öffnet ein Navigationsmenü über alle sichtbaren
  Module (Springen zum Tab) + Ansichtswechsel Sidebar/Ribbon.
"""
from itertools import islice

from PySide6.QtCore import Qt, QModelIndex, QItemSelectionModel
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (QMenu, QAbstractItemView, QApplication,
                               QTableWidget, QTreeWidget, QTreeView, QListWidget)


# --------------------------------------------------------------- Text holen
def _cell_text(item):
    """Zelltext (QTableWidgetItem / QListWidgetItem); None -> ''."""
    return item.text() if item is not None else ""


def _alle_baum_eintraege(view):
    """Baum-Items in derselben Vorordnung wie die bisherigen Kontextmenüs.

    Auch eingeklappte Kinder zählen zur bisherigen flachen Zeilennummer;
    die Reihenfolge bleibt deshalb absichtlich unverändert.
    """
    def walk(item):
        yield item
        for k in range(item.childCount()):
            yield from walk(item.child(k))

    for i in range(view.topLevelItemCount()):
        yield from walk(view.topLevelItem(i))


def _baum_eintrag_bei_zeile(view, row):
    """Ein Item anhand der einheitlichen, rekursiven Zeilennummer finden."""
    if row is None or row < 0:
        return None
    return next(islice(_alle_baum_eintraege(view), row, None), None)


def _tree_row_texts(view, item):
    return [item.text(c) for c in range(view.columnCount())]


def _row_texts(view, row):
    """Alle Zellen einer Zeile (tab-getrennt) – für QTreeWidget die
    Spalten des Items, für QTableWidget die Items der Zeile."""
    if isinstance(view, QTreeWidget):
        item = _baum_eintrag_bei_zeile(view, row)
        return _tree_row_texts(view, item) if item is not None else []
    if isinstance(view, QTreeView):
        # Ein QTreeView hat keine flachen Item-Zeilennummern. Der QModelIndex
        # enthält auch den Parent und trifft daher die richtige Unterzeile.
        if not isinstance(row, QModelIndex) or not row.isValid():
            return []
        model, parent = view.model(), row.parent()
        return [str(model.index(row.row(), c, parent).data() or '')
                for c in range(model.columnCount(parent))]
    if isinstance(view, QTableWidget):
        return [_cell_text(view.item(row, c))
                for c in range(view.columnCount())]
    if isinstance(view, QListWidget):
        it = view.item(row)
        return [_cell_text(it)] if it else []
    return []


def _hit_row(view, pos):
    """Zeile (bzw. Item-Index) unter der Maus oder None."""
    if isinstance(view, QTreeWidget):
        item = view.itemAt(pos)
        if item is None:
            return None
        # Flacher Index über alle sichtbaren Zeilen (wie die Anzeige)
        # Keine temporäre Komplettliste für den Rechtsklick anlegen.
        for row, entry in enumerate(_alle_baum_eintraege(view)):
            if entry is item:
                return row
        return None
    if isinstance(view, QTreeView):
        idx = view.indexAt(pos)
        return idx if idx.isValid() else None
    if isinstance(view, QTableWidget):
        idx = view.indexAt(pos)
        return idx.row() if idx.isValid() else None
    if isinstance(view, QListWidget):
        it = view.itemAt(pos)
        return view.row(it) if it else None
    return None


def _hit_column(view, pos):
    if isinstance(view, QTreeView):
        idx = view.indexAt(pos)
        return idx.column() if idx.isValid() else None
    if isinstance(view, QTableWidget):
        idx = view.indexAt(pos)
        return idx.column() if idx.isValid() else None
    if isinstance(view, QTreeWidget):
        return view.columnAt(pos.x())
    return None


def _select_row(view, row):
    if row is None:
        return
    if isinstance(view, QTreeWidget):
        item = _baum_eintrag_bei_zeile(view, row)
        if item is not None:
            view.setCurrentItem(item)
    elif isinstance(view, QTreeView):
        if isinstance(row, QModelIndex) and row.isValid():
            view.selectionModel().setCurrentIndex(
                row, QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)
    elif isinstance(view, QTableWidget):
        view.selectRow(row)
    elif isinstance(view, QListWidget):
        view.setCurrentRow(row)


# ------------------------------------------------------------- Tastatur-Navi
def attach_keyboard_navigation(view, on_open=None, on_delete=None):
    """Tastatur-Navigation für Baum/Tabelle/Liste (Kontext: nur wenn
    der Fokus auf dem View liegt):

    - Eingabe / Enter (Zehnerblock): ruft on_open() - analog Doppelklick
    - Entf: ruft on_delete()
    - Pfeiltasten: Standard-Auswahlbewegung (bereits eingebaut)

    on_open/on_delete können None sein (Taste bleibt unbelegt). Die
    Callbacks selbst tragen ihre Sicherheitsprüfungen (nichts gewählt ->
    still, Lösch-Dialog mit Bestätigung usw.).
    """
    belegungen = ((Qt.Key_Return, on_open), (Qt.Key_Enter, on_open),
                  (Qt.Key_Delete, on_delete))
    for taste, fn in belegungen:
        if fn is None:
            continue
        sc = QShortcut(QKeySequence(taste), view)
        sc.setContext(Qt.WidgetWithChildrenShortcut)
        sc.activated.connect(fn)


def attach_standard_context_menu(view, actions=None, on_paste=None,
                                 paste_label="Einfügen"):
    """Standard-Kontextmenü an eine Tabelle/Liste/Baum hängen.

    actions: optionale Liste von (label, callback[, enabled]) bzw. None
             (Trenner); 'enabled' als bool oder callable -> bool.
    on_paste: optionaler Callback(clipboard_text, zeilen) für 'Einfügen'
             (nur angezeigt, wenn on_paste gesetzt ist).
    """
    view.setContextMenuPolicy(Qt.CustomContextMenu)

    def _menu(pos):
        menu = QMenu(view)
        row = _hit_row(view, pos)
        col = _hit_column(view, pos)
        has_row = row is not None
        cb = QGuiApplication.clipboard()

        if has_row:
            index = view.indexAt(pos)
            if not index.isValid() or not view.selectionModel().isSelected(index):
                _select_row(view, row)
            texts = _row_texts(view, row)
            cell = (texts[col] if col is not None and 0 <= col < len(texts)
                    else (texts[0] if texts else ""))

            a_cell = menu.addAction(f"Zelle kopieren"
                                    + (f":  {cell[:32]}" if cell else ""))
            a_row = menu.addAction("Zeile kopieren"
                                   + (" (tab-getrennt)" if texts else ""))
            menu.addSeparator()

            def _copy_cell():
                cb.setText(cell)

            def _copy_row():
                cb.setText("\t".join(texts))

            a_cell.triggered.connect(_copy_cell)
            a_row.triggered.connect(_copy_row)

            if on_paste is not None:
                a_paste = menu.addAction(paste_label)
                a_paste.triggered.connect(
                    lambda: on_paste(cb.text(),
                                     [l.split("\t") for l in
                                      cb.text().splitlines() if l.strip()]))
                menu.addSeparator()
        add_selection_actions(menu, view)

        for entry in (actions or []):
            if entry is None:
                menu.addSeparator()
                continue
            label, callback = entry[0], entry[1]
            enabled = entry[2] if len(entry) > 2 else True
            if callable(enabled):
                enabled = bool(enabled())
            act = menu.addAction(label)
            act.setEnabled(bool(enabled))
            act.triggered.connect(lambda _=False, f=callback: f())

        # Spaltenauswahl (ui.spalten_wahl) anbieten, sobald sie an der
        # View installiert ist (installiere_spaltenwahl setzt das
        # Attribut dynamisch - Reihenfolge der Aufrufe egal).
        spalten_fn = getattr(view, "_spalten_oeffnen", None)
        if callable(spalten_fn):
            if not menu.isEmpty():
                menu.addSeparator()
            menu.addAction("Spalten ein-/ausblenden …", spalten_fn)

        if not menu.isEmpty():
            menu.exec(view.viewport().mapToGlobal(pos))

    view.customContextMenuRequested.connect(_menu)
    return view


def add_selection_actions(menu, view):
    """Shared, read-only actions; domain commands keep their own safeguards."""
    model = view.model()
    selection = view.selectionModel()
    if model is None or selection is None:
        return
    indices = selection.selectedIndexes()
    def copy_selection():
        rows = {}
        for index in selection.selectedIndexes():
            if hasattr(view, 'isColumnHidden') and view.isColumnHidden(index.column()):
                continue
            parent = index.parent()
            path = []
            while parent.isValid():
                path.insert(0, parent.row())
                parent = parent.parent()
            key = tuple(path + [index.row()])
            value = index.data()
            rows.setdefault(key, {})[index.column()] = '' if value is None else str(value)
        QGuiApplication.clipboard().setText('\n'.join(
            '\t'.join(values[column] for column in sorted(values))
            for _, values in sorted(rows.items())))
    menu.addSeparator()
    action = menu.addAction('Auswahl kopieren (tab-getrennt)', copy_selection)
    action.setEnabled(bool(indices))
    menu.addAction('Alles auswählen', view.selectAll).setEnabled(model.rowCount() > 0)
    menu.addAction('Auswahl aufheben', view.clearSelection).setEnabled(bool(indices))
    if isinstance(view, (QTreeWidget, QTreeView)):
        menu.addAction('Alle Gruppen aufklappen', view.expandAll)
        menu.addAction('Alle Gruppen zuklappen', view.collapseAll)


def install_missing_context_menus(root):
    """Supply table operations where a module has no own menu yet."""
    for view in root.findChildren(QAbstractItemView):
        if (isinstance(view, (QTableWidget, QTreeWidget, QListWidget))
                and view.contextMenuPolicy() == Qt.DefaultContextMenu):
            attach_standard_context_menu(view)


# ------------------------------------------------------- Fenster-weit (generell)
def attach_window_context_menu(widget, app):
    """Generelles Rechtsklick-Menü auf freie Flächen: Navigation zwischen
    allen sichtbaren Modul-Tabs + Ansichtsmodus wechseln."""
    widget.setContextMenuPolicy(Qt.CustomContextMenu)

    def _menu(pos):
        shell = getattr(app, "tabs", None)
        if shell is None:
            return
        menu = QMenu(widget)
        nav = []
        for i in range(shell.count()):
            # Anzeigename (Darf der Designer umbenennen) - nur optisch.
            titel = (shell.tabLabel(i) if hasattr(shell, "tabLabel")
                     else shell.tabText(i))
            if hasattr(shell, "_pages") and not shell._pages[i]["visible"]:
                continue
            act = menu.addAction(f"→ {titel}" if False else titel)
            nav.append((act, i))
        if not nav:
            return
        menu.addSeparator()
        modes = menu.addMenu('Oberflächenmodus')
        for title, mode in [('Sidebar', 'sidebar'), ('Ribbon', 'ribbon')]:
            action = modes.addAction(title)
            action.setCheckable(True)
            action.setChecked(getattr(app, '_ansicht_modus', 'sidebar') == mode)
            def switch(_checked=False, value=mode):
                app._switch_shell(value)
                if getattr(app, '_ansicht_modus', None) == value:
                    from settings import load_settings, save_settings
                    settings = load_settings(include_secrets=False)
                    settings['ansicht_modus'] = value
                    save_settings(settings)
            action.triggered.connect(switch)
        act = menu.exec(widget.mapToGlobal(pos))
        if act is None:
            return
        for a, i in nav:
            if a is act:
                shell.setCurrentIndex(i)
                w = shell.widget(i)
                for meth in ("refresh", "refresh_belege_view"):
                    f = getattr(w, meth, None)
                    if callable(f):
                        try:
                            f()
                        except Exception:
                            pass
                break

    widget.customContextMenuRequested.connect(_menu)
    return widget
