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
        from core.storage import data_dir
        self._stack.append((beschreibung, restore_fn,
                            getattr(self.app, "session", None), data_dir()))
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
        from core.storage import data_dir
        eintrag = self.peek()
        if eintrag is None:
            return None
        beschreibung, restore, session, profil = eintrag
        # Eine Aktion gehört zu genau der Sitzung und dem Datenprofil,
        # in dem der Datensatz gelöscht wurde.
        if (getattr(self.app, "_gesperrt", False) or
                getattr(self.app, "_logged_out", False) or
                getattr(self.app, "session", None) is not session or
                data_dir() != profil):
            return None
        recht = getattr(restore, "_undo_recht", None)
        if session is not None and recht:
            darf = getattr(session, "darf", None)
            if not callable(darf) or not darf(recht):
                return None
        try:
            restore()
        except Exception as exc:
            # Fehler lassen den Snapshot erhalten; ein Konflikt darf
            # weder die Wiederherstellung vortäuschen noch Undo vernichten.
            statusbar = getattr(self.app, "statusBar", None)
            if callable(statusbar):
                statusbar().showMessage(f"Rückgängig nicht möglich: {exc}", 7000)
            return None
        self.pop()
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
        if self.manager.letzte_wiederherstellen() is not None:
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
def _restore_records(live, snapshots, *, schluessel):
    """Kein Überschreiben bereits wiedervergebener Identitäten.

    Eine vollständig identische, schon wiederhergestellte Zeile ist
    idempotent. Bei einer einzigen widersprechenden Identität die ganze
    Wiederherstellung ablehnen, statt einen Teil der Kette einzufügen.
    """
    from core.normalized_store import _digest
    result = list(live)
    for record in snapshots:
        keys = set(schluessel(record))
        if not keys:
            raise ValueError("Datensatz hat keine eindeutige Identität.")
        treffer = [r for r in result if keys.intersection(schluessel(r))]
        if treffer:
            if len(treffer) == 1 and _digest(treffer[0]) == _digest(record):
                continue
            raise ValueError("Datensatznummer oder Identität wurde zwischenzeitlich anderweitig vergeben.")
        result.append(json.loads(json.dumps(record)))
    return result


def _kunde_keys(record):
    return [(kind, str(record[field]).casefold()) for kind, field in
            (("id", "id"), ("kundennr", "kundennr")) if record.get(field)]


def _artikel_keys(record):
    return [(field, str(record[field]).casefold()) for field in
            ("id", "artikelnr", "name") if record.get(field)]


def _beleg_keys(record):
    keys = [("id", str(record["id"]))] if record.get("id") else []
    nummer = record.get("rechnungsnummer") or record.get("belegnummer")
    if nummer:
        keys.append(("nummer", str(record.get("typ") or ""), str(nummer)))
    return keys


def snapshot_kunde(kunde):
    daten = json.loads(json.dumps(kunde))
    def restore():
        from core.storage import load_kunden, save_kunden, transaction
        with transaction():
            kunden = load_kunden()
            save_kunden(_restore_records(kunden, [daten], schluessel=_kunde_keys))
    restore._undo_recht = "akt_kunden_loeschen"
    return f"Kunde '{daten.get('name', '')}'", restore


def snapshot_artikel(artikel):
    daten = json.loads(json.dumps(artikel))
    def restore():
        from core.storage import load_artikelstamm, save_artikelstamm, transaction
        with transaction():
            stamm = load_artikelstamm()
            save_artikelstamm(_restore_records(stamm, [daten], schluessel=_artikel_keys))
    restore._undo_recht = "akt_artikel_loeschen"
    return f"Artikel '{daten.get('name', '')}'", restore


def snapshot_belege(geloeschte, app):
    kopien = [json.loads(json.dumps(r)) for r in geloeschte]
    beschreibung = (f"{len(kopien)} Beleg(e)" if len(kopien) != 1
                    else f"Beleg {kopien[0].get('rechnungsnummer', '')}")
    def restore():
        from core.storage import load_belege, save_belege, transaction
        with transaction():
            # SQLite ist maßgeblich; die GUI kann einen alten Stand haben.
            live = load_belege(firmenmigration=False)
            result = _restore_records(live, kopien, schluessel=_beleg_keys)
            save_belege(result)
        # Erst nach erfolgreichem Commit UI-Stand publizieren.
        if isinstance(getattr(app, "belege_records", None), list):
            app.belege_records[:] = result
        else:
            app.belege_records = result
        refresh = getattr(app, "_belegansichten_refresh", None)
        if callable(refresh):
            refresh()
    restore._undo_recht = "akt_loeschen"
    return beschreibung, restore
