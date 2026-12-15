"""Spaltenauswahl für Tabellen/Bäume: ein-/ausblenden + Reihenfolge.

Wiederverwendbar für QTreeWidget und QTableWidget:

    from ui.spalten_wahl import installiere_spaltenwahl
    spalten_oeffnen = installiere_spaltenwahl(self.tree, "personal.mitarbeiter")
    # spalten_oeffnen() -> Dialog; zusätzlich Kontextmenü auf dem Header.

Der Zustand (sichtbare Spalten, Reihenfolge) wird je Tabellen-Schlüssel
in ui_state.json unter "spalten" persistiert und beim Installieren
wiederhergestellt – auch über Neustarts. Spalten werden über ihre
Überschrift identifiziert (muss eindeutig sein), nicht über den Index.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QListWidget,
                               QListWidgetItem, QMenu, QPushButton,
                               QTableView, QTableWidget, QTreeView, QTreeWidget, QVBoxLayout,
                               QWidget, QInputDialog)

from settings import load_ui_state, save_ui_state
from core import ansichtsprofile

_GRUPPE = "spalten"


# ------------------------------------------------------------ Zugriffe
def _labels(view):
    """Spaltenüberschriften (logische Reihenfolge)."""
    if isinstance(view, (QTreeWidget, QTreeView)):
        if isinstance(view, QTreeWidget):
            return [view.headerItem().text(i) for i in range(view.columnCount())]
        model = view.model()
        return ([str(model.headerData(i, Qt.Horizontal, Qt.DisplayRole) or '')
                 for i in range(model.columnCount())] if model else [])
    if isinstance(view, QTableView) and not isinstance(view, QTableWidget):
        model = view.model()
        return ([str(model.headerData(i, Qt.Horizontal, Qt.DisplayRole) or '')
                 for i in range(model.columnCount())] if model else [])
    return [view.horizontalHeaderItem(i).text()
            for i in range(view.columnCount())]


def _header(view):
    return view.header() if isinstance(view, (QTreeWidget, QTreeView)) \
        else view.horizontalHeader()


def _zustand_laden(key):
    spalten = load_ui_state().get(_GRUPPE, {})
    z = spalten.get(key, {})
    return z if isinstance(z, dict) else {}


def _aktueller_spaltenstand(view):
    """Faktische Header-Reihenfolge, unabhaengig vom gespeicherten Zustand."""
    labels = _labels(view)
    header = _header(view)
    reihenfolge = []
    for vis in range(len(labels)):
        log = header.logicalIndex(vis) if hasattr(header, "logicalIndex") else vis
        if 0 <= log < len(labels):
            reihenfolge.append(labels[log])
    sichtbar = [lbl for i, lbl in enumerate(labels)
                if not view.isColumnHidden(i)]
    return {"sichtbar": sichtbar, "reihenfolge": reihenfolge}


def _zustand_speichern(view, key):
    """Aktuelle Spalten persistieren; benannte Vorlagen nie still aendern."""
    aktuell = _aktueller_spaltenstand(view)
    if not aktuell["sichtbar"] or not aktuell["reihenfolge"]:
        return
    daten = load_ui_state()
    try:
        neu = ansichtsprofile.manuell_geaendert(daten, key, aktuell)
        if neu != daten:
            save_ui_state(neu)
    except ValueError:
        # Kein Defekt in den Zusatzprofilen darf bisherige Tabellen blockieren.
        if daten.get(_GRUPPE, {}).get(key) != aktuell:
            daten.setdefault(_GRUPPE, {})[key] = aktuell
            save_ui_state(daten)


# ------------------------------------------------------------ Anwenden
def anwenden_und_speichern(view, key, sichtbar, reihenfolge):
    """Sichtbarkeit + Reihenfolge setzen und persistieren.

    sichtbar/reihenfolge: Listen von Spaltenüberschriften. Spalten, die
    in reihenfolge fehlen, folgen in ihrer natürlichen Reihenfolge.
    """
    labels = _labels(view)
    header = _header(view)
    log_fuer_label = {lbl: i for i, lbl in enumerate(labels)}

    ziel = [log_fuer_label[lbl] for lbl in reihenfolge
            if lbl in log_fuer_label]
    ziel += [i for i, lbl in enumerate(labels) if lbl not in reihenfolge]

    header.blockSignals(True)
    try:
        for pos, log in enumerate(ziel):
            vis = header.visualIndex(log)
            if vis != pos:
                header.moveSection(vis, pos)
        if not sichtbar:                     # nie alles zu machen
            sichtbar = labels[:1]
        for i, lbl in enumerate(labels):
            view.setColumnHidden(i, lbl not in sichtbar)
    finally:
        header.blockSignals(False)
    _zustand_speichern(view, key)


def wende_zustand_an(view, key):
    """Gespeicherte Spaltenansicht erneut auf die View anwenden.

    Nötig, wenn die Spalten NEU gebaut werden (Neufüllung einer Tabelle
    nach Filter-/Suchwechsel): dann sind Sichtbarkeit und Reihenfolge am
    Header verloren und würden still auf Standard zurückfallen.
    True, wenn ein gespeicherter Zustand angewendet wurde."""
    z = _zustand_laden(key)
    if not z.get("reihenfolge") and z.get("sichtbar") is None:
        return False
    anwenden_und_speichern(view, key, z.get("sichtbar") or [],
                           z.get("reihenfolge") or [])
    return True


# ------------------------------------------------------------ Dialog
class SpaltenAuswahlDialog(QDialog):
    """Checkbox-Liste in aktueller Sichtreihenfolge; per Knopf umsortieren."""

    def __init__(self, view, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Spalten ein-/ausblenden")
        self.resize(340, 420)
        self._view = view
        self._key = None

        header = _header(view)
        labels = _labels(view)
        # Items in aktueller VISUALER Reihenfolge, mit Sichtbarkeits-Haken
        vis_labels = []
        for vis in range(len(labels)):
            log = header.logicalIndex(vis) \
                if hasattr(header, "logicalIndex") else vis
            if 0 <= log < len(labels):
                vis_labels.append((labels[log], not view.isColumnHidden(log)))

        v = QVBoxLayout(self)
        self.liste = QListWidget()
        for lbl, sichtbar in vis_labels:
            it = QListWidgetItem(lbl)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if sichtbar else Qt.Unchecked)
            self.liste.addItem(it)
        v.addWidget(self.liste, 1)

        r = QHBoxLayout()
        b_up = QPushButton("Nach oben")
        b_up.setProperty("class", "secondary")
        b_up.clicked.connect(lambda: self._verschieben(-1))
        b_down = QPushButton("Nach unten")
        b_down.setProperty("class", "secondary")
        b_down.clicked.connect(lambda: self._verschieben(1))
        b_alle = QPushButton("Alle einblenden")
        b_alle.setProperty("class", "secondary")
        b_alle.clicked.connect(self._alle_einblenden)
        r.addWidget(b_up)
        r.addWidget(b_down)
        r.addWidget(b_alle)
        r.addStretch()
        v.addLayout(r)

        ok = QPushButton("Übernehmen")
        ok.clicked.connect(self._uebernehmen)
        abbr = QPushButton("Abbrechen")
        abbr.setProperty("class", "secondary")
        abbr.clicked.connect(self.reject)
        r2 = QHBoxLayout()
        r2.addStretch()
        r2.addWidget(abbr)
        r2.addWidget(ok)
        v.addLayout(r2)

    def _verschieben(self, delta):
        zeile = self.liste.currentRow()
        if zeile < 0:
            return
        ziel = zeile + delta
        if not 0 <= ziel < self.liste.count():
            return
        it = self.liste.takeItem(zeile)
        self.liste.insertItem(ziel, it)
        self.liste.setCurrentRow(ziel)

    def _alle_einblenden(self):
        for i in range(self.liste.count()):
            self.liste.item(i).setCheckState(Qt.Checked)

    def _uebernehmen(self):
        if all(self.liste.item(i).checkState() != Qt.Checked
               for i in range(self.liste.count())):
            return QMessageBox.information(
                self, "Spalten", "Mindestens eine Spalte anzeigen.")
        self.accept()

    def ergebnis(self):
        """(sichtbar, reihenfolge) als Listen von Überschriften."""
        reihenfolge, sichtbar = [], []
        for i in range(self.liste.count()):
            it = self.liste.item(i)
            reihenfolge.append(it.text())
            if it.checkState() == Qt.Checked:
                sichtbar.append(it.text())
        return sichtbar, reihenfolge


# Nicht oben importieren (Import-Zyklus mit ui-Paketen vermeiden):
from PySide6.QtWidgets import QMessageBox  # noqa: E402


# ------------------------------------------------------------ Installieren
def installiere_spaltenwahl(view, key, default_sichtbar=None):
    """Spaltenauswahl an View binden; Zustand wiederherstellen.

    Rückgabe: Funktion, die den Auswahl-Dialog öffnet (für eigene
    Menüeinträge). Zusätzlich entsteht ein Kontextmenü auf der
    Kopfzeile (Einzel-Toggle + 'Spalten …'). Das Ziehen von Spalten
    an der Kopfzeile wird automatisch gemerkt.
    """
    assert len(set(_labels(view))) == len(_labels(view)), \
        "Spaltenüberschriften müssen eindeutig sein."

    # Gemeinsame, typisierte Objektregistrierung: die Tabelle besitzt eine
    # stabile technische Kennung, unabhaengig vom gespeicherten Profilnamen.
    from core.anpassbarkeit_komponenten import tabelle_registrieren
    tabelle_registrieren(key)

    # Gespeicherten Zustand anwenden (vor jedem Refresh-Neuaufbau ok:
    # Sichtbarkeit/Reihenfolge hängen an der View, nicht an den Items)
    z = _zustand_laden(key)
    if z.get("reihenfolge") or z.get("sichtbar") is not None:
        anwenden_und_speichern(view, key, z.get("sichtbar") or [],
                               z.get("reihenfolge") or [])
        # sichtbar leer war nie erlaubt -> obiger Fallback greift
    elif default_sichtbar is not None:
        # Sinnvolle Erstansicht, ohne gespeicherte Benutzerauswahl zu ändern.
        for index, name in enumerate(_labels(view)):
            view.setColumnHidden(index, name not in default_sichtbar)

    def oeffnen():
        dlg = SpaltenAuswahlDialog(view, view.window())
        if dlg.exec() == QDialog.Accepted:
            sichtbar, reihenfolge = dlg.ergebnis()
            anwenden_und_speichern(view, key, sichtbar, reihenfolge)

    # Dem Zellen-Kontextmenü (ui.context_menu) anbieten: Rechtsklick
    # IRGENDWO auf der Tabelle bekommt damit den Punkt 'Spalten ein-/
    # ausblenden …'. Dynamisches Attribut -> Reihenfolge der Aufrufe
    # (attach vor/nach installiere_spaltenwahl) ist egal.
    try:
        view._spalten_oeffnen = oeffnen
    except Exception:
        pass

    header = _header(view)

    def _speichern_nach_drag(*_a):
        _zustand_speichern(view, key)

    header.setContextMenuPolicy(Qt.CustomContextMenu)

    def _header_menue(pos):
        menu = QMenu(header)
        labels = _labels(view)
        for i, lbl in enumerate(labels):
            act = menu.addAction(lbl)
            act.setCheckable(True)
            act.setChecked(not view.isColumnHidden(i))
            act.toggled.connect(
                lambda an, idx=i: _toggle_spalte(view, key, idx, an))
        menu.addSeparator()
        menu.addAction("Spalten …", oeffnen)
        _ansichtsprofil_menue(menu.addMenu("Gespeicherte Ansichten"), view, key)
        menu.exec(header.mapToGlobal(pos))

    header.customContextMenuRequested.connect(_header_menue)
    header.sectionMoved.connect(_speichern_nach_drag)
    return oeffnen


def _toggle_spalte(view, key, idx, sichtbar):
    """Einzelne Spalte per Header-Menü ein-/ausblenden (mit Persistenz)."""
    if sichtbar:
        view.setColumnHidden(idx, False)
    elif sum(not view.isColumnHidden(i)
             for i in range(len(_labels(view)))) > 1:
        view.setColumnHidden(idx, True)
    _zustand_speichern(view, key)


# ------------------------------------------------------ Benannte Ansichten
# Benannte Vorlagen sind ein separates, versionsgeprueftes Objekt. Die
# laufende Tabelle nutzt weiterhin denselben ui_state["spalten"]-Zustand.
def _profil_aktion(view, aktion):
    try:
        aktion()
    except (ValueError, KeyError, TypeError) as exc:
        QMessageBox.warning(view, "Tabellenansichten", str(exc))


def _profil_waehlen(view, key, titel):
    profile = ansichtsprofile.alle(load_ui_state(), key)
    if not profile:
        return None
    namen = [p["name"] for p in profile]
    name, ok = QInputDialog.getItem(view, titel, "Gespeicherte Ansicht:",
                                     namen, 0, False)
    if not ok:
        return None
    return next(p for p in profile if p["name"] == name)


def _profil_speichern(view, key, profil=None):
    state = load_ui_state()
    spalten = _aktueller_spaltenstand(view)
    if profil is None:
        name, ok = QInputDialog.getText(view, "Ansicht speichern",
            "Name der neuen Ansicht:")
        if not ok:
            return
        neu, _ = ansichtsprofile.speichern(state, key, name, spalten)
    else:
        if QMessageBox.question(
                view, "Ansicht aktualisieren",
                f"Die gespeicherte Ansicht „{profil['name']}“ mit dem "
                "aktuellen Spaltenaufbau überschreiben?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No) != QMessageBox.Yes:
            return
        neu, _ = ansichtsprofile.speichern(
            state, key, profil["name"], spalten, ident=profil["id"])
    save_ui_state(neu)


def _profil_aktivieren(view, key, ident):
    neu = ansichtsprofile.aktivieren(load_ui_state(), key, ident)
    save_ui_state(neu)
    wende_zustand_an(view, key)


def _profil_umbenennen(view, key):
    p = _profil_waehlen(view, key, "Ansicht umbenennen")
    if p is None:
        return
    neu_name, ok = QInputDialog.getText(
        view, "Ansicht umbenennen", "Neuer Name:", text=p["name"])
    if ok:
        save_ui_state(ansichtsprofile.umbenennen(load_ui_state(), key,
                                                  p["id"], neu_name))


def _profil_loeschen(view, key):
    p = _profil_waehlen(view, key, "Ansicht loeschen")
    if p is None:
        return
    if QMessageBox.question(view, "Ansicht loeschen",
        f"Die gespeicherte Ansicht „{p['name']}“ entfernen? "
        "Die aktuelle Tabellenanzeige bleibt bestehen.",
        QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
        save_ui_state(ansichtsprofile.loeschen(load_ui_state(), key, p["id"]))


def _ansichtsprofil_menue(menu, view, key):
    """Header-Menue fuer jede registrierte Spaltentabelle, Windows/macOS."""
    try:
        state = load_ui_state()
        profile = ansichtsprofile.alle(state, key)
        aktiv = ansichtsprofile.aktive_id(state, key)
    except ValueError as exc:
        disabled = menu.addAction("Ansichten konnten nicht gelesen werden")
        disabled.setEnabled(False)
        menu.addAction("Fehler anzeigen", lambda: QMessageBox.warning(
            view, "Tabellenansichten", str(exc)))
        return
    for p in profile:
        act = menu.addAction(p["name"])
        act.setCheckable(True)
        act.setChecked(p["id"] == aktiv)
        act.triggered.connect(lambda checked=False, ident=p["id"]:
            _profil_aktion(view, lambda: _profil_aktivieren(view, key, ident)))
    if profile:
        menu.addSeparator()
    menu.addAction("Alle Spalten (Standardreihenfolge)", lambda:
        _profil_aktion(view, lambda: anwenden_und_speichern(
            view, key, _labels(view), _labels(view))))
    menu.addAction("Aktuelle Ansicht speichern unter …", lambda:
        _profil_aktion(view, lambda: _profil_speichern(view, key)))
    if profile:
        menu.addAction("Gespeicherte Ansicht aktualisieren …", lambda:
            _profil_aktion(view, lambda: _profil_aktualisieren(view, key)))
        menu.addAction("Ansicht umbenennen …", lambda:
            _profil_aktion(view, lambda: _profil_umbenennen(view, key)))
        menu.addAction("Ansicht loeschen …", lambda:
            _profil_aktion(view, lambda: _profil_loeschen(view, key)))


def _profil_aktualisieren(view, key):
    profil = _profil_waehlen(view, key, "Ansicht aktualisieren")
    if profil is not None:
        _profil_speichern(view, key, profil)
