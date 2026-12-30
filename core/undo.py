"""Undo stack for destructive actions; the persistent header icon reflects scoped availability."""

import json

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut

MAX_STACK = 5          # letzte Aktionen, per Strg+Z erreichbar


class UndoManager(QObject):
    """Nimmt Snapshots destruktiver Aktionen und stellt sie wieder her."""

    # Klartext der letzten Aktion, nicht als Footer-Widget anzeigen.
    ausgeloest = Signal(str)
    status_geaendert = Signal()

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self._stack = []          # (beschreibung, restore_fn, session, profile)
        self._button = None
        self.status_geaendert.connect(self.aktualisieren)

    # ------------------------------------------------------------ Stapel
    def push(self, beschreibung, restore_fn):
        """Aktion auf den Stapel legen und Kopfleisten-Zustand aktualisieren."""
        from core.storage import data_dir
        self._stack.append((beschreibung, restore_fn,
                            getattr(self.app, "session", None), data_dir()))
        del self._stack[:-MAX_STACK]
        self.ausgeloest.emit(beschreibung)
        self.status_geaendert.emit()

    def pop(self):
        """Letzte Aktion zurückgeben und entfernen (Strg+Z)."""
        value=self._stack.pop() if self._stack else None
        self.status_geaendert.emit()
        return value

    def peek(self):
        return self._stack[-1] if self._stack else None

    def __len__(self):
        return len(self._stack)

    def _verfuegbar(self):
        from core.storage import data_dir
        eintrag=self.peek()
        if eintrag is None:return False
        _,restore,session,profil=eintrag
        if (getattr(self.app,"_gesperrt",False) or getattr(self.app,"_logged_out",False)
            or getattr(self.app,"session",None) is not session or data_dir()!=profil):return False
        recht=getattr(restore,"_undo_recht",None)
        if session is not None and recht:
            darf=getattr(session,"darf",None)
            if not callable(darf) or not darf(recht):return False
        return True

    def bind_shell(self,shell):
        button=getattr(shell,"b_undo",None)
        if button is self._button:
            self.aktualisieren();return
        if self._button is not None:
            try:self._button.clicked.disconnect(self.letzte_wiederherstellen)
            except (RuntimeError,TypeError):pass
        self._button=button
        if button is not None:button.clicked.connect(self.letzte_wiederherstellen)
        self.aktualisieren()

    def aktualisieren(self):
        if self._button is None:return
        try:
            enabled=self._verfuegbar()
            self._button.setEnabled(enabled)
            text="R\u00fcckg\u00e4ngig (Strg+Z)"
            if enabled:text="R\u00fcckg\u00e4ngig: "+str(self.peek()[0])+" (Strg+Z)"
            self._button.setToolTip(text)
            self._button.setAccessibleName(text)
        except RuntimeError:
            self._button=None

    def letzte_wiederherstellen(self):
        """Last scoped undo via the persistent header button or keyboard."""
        if not self._verfuegbar():
            self.aktualisieren();return None
        beschreibung,restore,_,_=self.peek()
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


# ------------------------------------------------------------------ Install
def install(app):
    """Attach the scoped undo stack to the current workspace header, once."""
    if hasattr(app,"undo_manager"):
        return app.undo_manager
    mgr=UndoManager(app)
    app.undo_manager=mgr
    mgr.bind_shell(getattr(app,"tabs",None))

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
