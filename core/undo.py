"""Undo-Puffer für destruktive Aktionen (Kunden/Belege löschen).

Ablauf: Vor dem Löschen wird der komplette Datensatz gesichert
(Kunden-Dict bzw. Beleg-Records inkl. Kaskade). Die Statusleiste zeigt
danach eine klickbare Leiste ("'Müller' gelöscht — Rückgängig"), die
nach 30 s verschwindet. Strg+Z holt die letzte Aktion zurück (bis zu
5 im Stapel); in Textfeldern greift die Widget-eigene Undo-Funktion
zuerst, dort stört die globale Bindung also nicht.
"""

import json

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget, QSizePolicy

MAX_STACK = 5          # letzte Aktionen, per Strg+Z erreichbar
BAR_TIMEOUT_MS = 30_000


class UndoManager(QObject):
    """Nimmt Snapshots destruktiver Aktionen und stellt sie wieder her."""

    # arg: Klartext für die Leiste ("Kunde 'Müller'", "3 Beleg(e)")
    ausgeloest = Signal(str)

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self._stack = []          # (beschreibung, restore_fn)

    # ------------------------------------------------------------ Stapel
    def push(self, beschreibung, restore_fn):
        """Aktion auf den Stapel legen; Leiste in der Statusleiste zeigen."""
        self._stack.append((beschreibung, restore_fn))
        del self._stack[:-MAX_STACK]
        self.ausgeloest.emit(beschreibung)

    def pop(self):
        """Letzte Aktion zurückgeben und entfernen (Strg+Z)."""
        return self._stack.pop() if self._stack else None

    def peek(self):
        return self._stack[-1] if self._stack else None

    def __len__(self):
        return len(self._stack)

    def letzte_wiederherstellen(self):
        """Letzte Aktion zurückholen (Strg+Z / Rückgängig-Knopf)."""
        eintrag = self.pop()
        if eintrag is None:
            return None
        beschreibung, restore = eintrag
        try:
            restore()
        except Exception as exc:
            print(f"Undo '{beschreibung}': {exc}")
            return None
        return beschreibung


# ------------------------------------------------------------------ Leiste
class _UndoBarWidget(QWidget):
    """Klickbare Leiste in der Statusleiste nach dem Löschen."""

    def __init__(self, manager):
        super().__init__()
        self.manager = manager
        h = QHBoxLayout(self)
        h.setContentsMargins(7, 0, 5, 0)
        h.setSpacing(8)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(20)
        self.text = QLabel()
        self.text.setMinimumWidth(0)
        self.text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.text.setStyleSheet("background: transparent; color: #d4d4d4; border: none;")
        h.addWidget(self.text, 1)
        self.btn = QPushButton("Rückgängig")
        self.btn.setObjectName("undoRückgängig")
        self.btn.setToolTip("Löschung rückgängig machen (Strg+Z)")
        self.btn.setFixedHeight(19)
        self.btn.setStyleSheet("QPushButton { background: #254f39; color: #e9fff0; "
            "border: 1px solid #387f58; border-radius: 4px; padding: 0 8px; }"
            "QPushButton:hover { background: #337d51; }")
        self.btn.clicked.connect(self._undo_klick)
        h.addWidget(self.btn)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def zeige(self, beschreibung):
        self.text.setText(f"{beschreibung} gelöscht.")
        self.show()
        self._timer.start(BAR_TIMEOUT_MS)

    def _undo_klick(self):
        self.manager.letzte_wiederherstellen()
        self.hide()


# ------------------------------------------------------------------ Install
def install(app):
    """Undo-System an die App hängen (einmalig beim Boot)."""
    if hasattr(app, "undo_manager"):
        return app.undo_manager
    mgr = UndoManager(app)
    app.undo_manager = mgr

    bar = _UndoBarWidget(mgr)
    app.undo_bar = bar
    # Streckbares Widget VOR den festen Kassen-/TSE-Anzeigen. Dadurch
    # wird die Statusleiste nicht breiter als das Fenster; die Leiste
    # bleibt auf einer Zeile, auch bei kleinen Fensterbreiten.
    app.statusBar().insertPermanentWidget(0, bar, 1)
    bar.hide()
    mgr.ausgeloest.connect(bar.zeige)

    # Strg+Z: letzte Lösch-Aktion zurückholen. Window-Scope; in
    # Textfeldern greift die Widget-eigene Undo-Funktion zuerst.
    sc = QShortcut(QKeySequence.StandardKey.Undo, app)
    sc.setContext(Qt.WindowShortcut)
    sc.activated.connect(mgr.letzte_wiederherstellen)
    return mgr


# ------------------------------------------------------------- Snapshots
def snapshot_kunde(kunde):
    """(beschreibung, restore_fn) für einen gelöschten Kunden.

    Der Restore hängt eine tiefe Kopie wieder an; ist die Kundennummer
    inzwischen neu vergeben, bekommt der restored Kunde eine freie.
    """
    daten = json.loads(json.dumps(kunde))     # tiefe Kopie
    nr = daten.get("kundennr", "")
    name = daten.get("name", "")

    def restore():
        from core.storage import load_kunden, save_kunden, next_kundennr
        kunden = load_kunden()
        if nr and any(k.get("kundennr") == nr for k in kunden):
            daten["kundennr"] = next_kundennr()
        kunden.append(daten)
        save_kunden(kunden)

    return f"Kunde '{name}'", restore


def snapshot_artikel(artikel):
    """(beschreibung, restore_fn) für einen gelöschten Artikel.

    Restore hängt eine tiefe Kopie wieder an; Name-Kollisionen werden
    bewusst ignoriert (Artikelnamen sind der Schlüssel - ein Duplikat
    wäre schlechter als ein fehlender Artikel).
    """
    daten = json.loads(json.dumps(artikel))
    name = daten.get("name", "")

    def restore():
        from core.storage import load_artikelstamm, save_artikelstamm
        stamm = load_artikelstamm()
        if any(a.get("name") == name for a in stamm):
            return              # existiert schon (z. B. neu angelegt)
        stamm.append(daten)
        save_artikelstamm(stamm)

    return f"Artikel '{name}'", restore


def snapshot_belege(geloeschte, app):
    """(beschreibung, restore_fn) für gelöschte Belege (inkl. Kaskade).

    Der Restore liest app.belege_records dynamisch (die Liste wird bei
    jedem Lösen neu zugewiesen) und hängt nur Ids an, die nicht schon
    wieder existieren.
    """
    kopien = [json.loads(json.dumps(r)) for r in geloeschte]
    beschreibung = (f"{len(kopien)} Beleg(e)" if len(kopien) != 1
                    else f"Beleg {kopien[0].get('rechnungsnummer', '')}")

    def restore():
        from core.storage import save_belege
        live = list(getattr(app, "belege_records", []))
        vorhanden = {r.get("id") for r in live if isinstance(r, dict)}
        live.extend(k for k in kopien if k.get("id") not in vorhanden)
        app.belege_records = live
        save_belege(live)

    return beschreibung, restore
