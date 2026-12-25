"""Zentrale Tastatursteuerung für FelxiSuite Lite.

Die Anwendung ist komplett per Tastatur bedienbar:

- Globale Shortcuts am Hauptfenster: Strg+1..9 springt in die Tabs,
  Strg+N neuer Auftrag, Strg+D neues Dokument, Strg+P drucken,
  Strg+S speichern, F5 aktualisieren, Strg+Shift+K Kasse öffnen ...
- Seiten-Kontext: Einträge, die nur auf einer Seite Sinn ergeben
  (z. B. 'Kunde speichern'), feuern nur, wenn diese Seite aktiv ist.
  So können sich Kunden- und Artikel-'Speichern' Strg+S teilen.
- Kasse (POS) bleibt Touch-first: ihre Shortcuts (F2-F8 ...) sind
  Widget-scoped und werden hier nur angezeigt/editiert - die Profile
  werden (wie bisher) in kasse.json gespeichert.
- Belegung liegt in settings.json unter 'tastatur'; editierbar in
  Einstellungen -> Tastatur (TastaturPanel).
"""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QTableWidget,
    QTableWidgetItem, QKeySequenceEdit, QMessageBox, QHeaderView,
    QDialog, QScrollArea, QFrame, QLineEdit, QSizePolicy,
)

# Server UI can display the pure registry without importing local settings
# or POS storage. Keep the public functions for the original local callers.
def load_settings(*args, **kwargs):
    from settings import load_settings as fn
    return fn(*args, **kwargs)


def save_settings(*args, **kwargs):
    from settings import save_settings as fn
    return fn(*args, **kwargs)


try:
    from pos.shortcut_catalog import AKTIONEN as _KASSE_AKTIONEN, DEFAULT_SHORTCUTS as _KASSE_DEFAULTS
except ImportError:
    _KASSE_AKTIONEN=[];_KASSE_DEFAULTS={}


def _kasse_aktives_profil():
    from pos.shortcuts import aktives_profil
    return aktives_profil()


def _kasse_profile_laden():
    from pos.shortcuts import load_shortcut_profile
    return load_shortcut_profile()


def _kasse_profile_speichern(profil):
    from pos.shortcuts import save_shortcut_profile
    return save_shortcut_profile(profil)


KASSE_PREFIX = "kasse:"   # Zeilen-Prefix: gehört ins Kasse-Profil


def _pretty(seq):
    """Anzeige-Variante: 'Ctrl' -> 'Strg' (macOS: Cmd-Symbole bleiben
    wie von QKeySequence geliefert)."""
    if not seq:
        return seq
    if seq == "Shift+/":          # kanonische Gmail-Darstellung
        return "?"
    import platform
    if platform.system() == "Darwin":
        return seq
    return (seq.replace("Ctrl+", "Strg+").replace("Shift+", "Shift+")
               .replace("PgDown", "Bild ab").replace("PgUp", "Bild auf"))

# ------------------------------------------------------------- Registry
# (key, Beschriftung, Standard-Shortcut, Bereich)
REGISTRY = [
    # Navigation / App
    ("tab.1", "Tab 1 (Dashboard)", "Ctrl+1", "Navigation"),
    ("tab.2", "Tab 2", "Ctrl+2", "Navigation"),
    ("tab.3", "Tab 3", "Ctrl+3", "Navigation"),
    ("tab.4", "Tab 4", "Ctrl+4", "Navigation"),
    ("tab.5", "Tab 5", "Ctrl+5", "Navigation"),
    ("tab.6", "Tab 6", "Ctrl+6", "Navigation"),
    ("tab.7", "Tab 7", "Ctrl+7", "Navigation"),
    ("tab.8", "Tab 8", "Ctrl+8", "Navigation"),
    ("tab.9", "Tab 9", "Ctrl+9", "Navigation"),
    ("tab.naechster", "Nächster Tab", "Ctrl+Tab", "Navigation"),
    ("tab.vorheriger", "Vorheriger Tab", "Ctrl+Shift+Tab", "Navigation"),
    ("tab.blatt.naechster", "Nächster Tab (Strg+Bild ab)", "Ctrl+PgDown",
     "Navigation"),
    ("tab.blatt.vorheriger", "Vorheriger Tab (Strg+Bild auf)", "Ctrl+PgUp",
     "Navigation"),
    ("ansicht.wechseln", "Ansicht Ribbon/Sidebar wechseln",
     "Ctrl+Shift+V", "Navigation"),
    ("suche", "Globale Suche fokussieren", "Ctrl+K", "Navigation"),
    ("seite.aktualisieren", "Aktuelle Seite aktualisieren", "F5",
     "Navigation"),
    ("einstellungen", "Einstellungen öffnen", "Ctrl+,", "Navigation"),
    ("app.logout", "Abmelden", "Ctrl+Shift+L", "Navigation"),

    # Aufträge & Belege (nur aktiv auf der Aufträge-Seite)
    ("auftraege.neues_dokument", "Neues Dokument (Auftragseditor)",
     "Ctrl+D", "Aufträge & Belege"),
    ("auftraege.neue_bestellung", "Neuer Auftrag", "Ctrl+N",
     "Aufträge & Belege"),
    ("auftraege.drucken", "Beleg drucken", "Ctrl+P",
     "Aufträge & Belege"),
    ("auftraege.email", "Beleg per E-Mail", "Ctrl+M",
     "Aufträge & Belege"),
    ("auftraege.pdf_export", "PDF-Export", "Ctrl+E",
     "Aufträge & Belege"),
    ("auftraege.lieferschein", "Lieferschein anlegen", "",
     "Aufträge & Belege"),
    ("auftraege.bezahlt", "Als bezahlt markieren", "",
     "Aufträge & Belege"),
    ("auftraege.offen", "Als offen markieren", "", "Aufträge & Belege"),
    ("auftraege.mahnung", "Mahnung erstellen", "", "Aufträge & Belege"),
    ("auftraege.storno", "Storno", "", "Aufträge & Belege"),
    ("auftraege.loeschen", "Beleg löschen", "", "Aufträge & Belege"),

    # Kunden & Artikel (nur aktiv auf der jeweiligen Seite)
    ("kunden.neu", "Neuer Kunde", "Ctrl+Shift+N", "Kunden & Artikel"),
    ("kunden.speichern", "Kunde speichern", "Ctrl+S", "Kunden & Artikel"),
    ("kunden.loeschen", "Kunde löschen", "", "Kunden & Artikel"),
    ("kunden.historie", "Kundenhistorie anzeigen", "",
     "Kunden & Artikel"),
    ("artikel.neu", "Neuer Artikel", "Ctrl+Shift+A", "Kunden & Artikel"),
    ("artikel.speichern", "Artikel speichern", "Ctrl+S",
     "Kunden & Artikel"),
    ("artikel.loeschen", "Artikel löschen", "", "Kunden & Artikel"),

    # Warenwirtschaft (nur aktiv auf der Warenwirtschafts-Seite)
    ("wws.transfer", "Umlagerung", "", "Warenwirtschaft"),
    ("wws.mindestbestand", "Mindestbestand setzen", "",
     "Warenwirtschaft"),
    ("wws.etikett", "Etikett drucken", "", "Warenwirtschaft"),

    # Kassenverwaltung
    ("kv.oeffnen", "Kasse öffnen (Kassenverwaltung)", "Ctrl+Shift+K",
     "Kassenverwaltung"),
    ("kv.einlage", "Einlage buchen", "", "Kassenverwaltung"),
    ("kv.entnahme", "Entnahme buchen", "", "Kassenverwaltung"),
    ("kv.zbericht", "Z-Bericht (Kassenabschluss)", "", "Kassenverwaltung"),
    ("kv.gruppe_anlegen", "Sammelgruppe anlegen", "", "Kassenverwaltung"),
    ("kv.gruppe_abrechnen", "Sammelgruppe abrechnen", "",
     "Kassenverwaltung"),
    ("kv.terminal_toggle", "Kartenterminal aktivieren/deaktivieren", "",
     "Kassenverwaltung"),

    # Hilfe
    ("hilfe.uebersicht", "Tastenkürzel-Übersicht (?)", "Shift+/",
     "Hilfe"),
]

DEFAULT_TASTATUR = {key: std for key, _label, std, _bereich in REGISTRY}

_PREFIX_SEITE = {"auftraege.": "Aufträge", "kunden.": "Kunden",
                 # Artikel liegt als Unterseite im Modul Warenwirtschaft
                 # (kein eigener Tab mehr).
                 "artikel.": "Warenwirtschaft",
                 "wws.": "Warenwirtschaft"}


def seite_fuer(key):
    """Seite, auf der der Eintrag feuern darf (None = überall)."""
    if key == "kv.oeffnen":          # wechselt selbst die Seite
        return None
    if key.startswith("kv."):
        return "Kassenverwaltung"
    for praefix, seite in _PREFIX_SEITE.items():
        if key.startswith(praefix):
            return seite
    return None


# ------------------------------------------------------ Persistenz
def load_belegung():
    """Defaults + gespeicherte Änderungen (settings.json 'tastatur')."""
    belegung = dict(DEFAULT_TASTATUR)
    for key, seq in load_settings().get("tastatur", {}).items():
        if key in belegung:
            belegung[key] = seq
    return belegung


def save_belegung(belegung):
    s = load_settings()
    s["tastatur"] = {k: v for k, v in belegung.items()
                     if k in DEFAULT_TASTATUR}
    save_settings(s)


def kasse_belegung():
    """Aktive Kasse-Belegung (mit 'kasse:'-Prefix), {} ohne Kasse."""
    if not _KASSE_AKTIONEN:
        return {}
    profile = _kasse_profile_laden()
    merged = dict(_KASSE_DEFAULTS)
    merged.update(profile.get(_kasse_aktives_profil(), {}))
    return {KASSE_PREFIX + key: merged.get(key, "")
            for key, _label in _KASSE_AKTIONEN}


def kasse_speichern_belegung(seq_map):
    """Schreibt {aktion: seq} (OHNE Prefix) ins aktive Kasse-Profil."""
    if not _KASSE_AKTIONEN:
        return
    profile = _kasse_profile_laden()
    name = _kasse_aktives_profil()
    merged = dict(_KASSE_DEFAULTS)
    merged.update(profile.get(name, {}))
    merged.update(seq_map)
    profile[name] = merged
    _kasse_profile_speichern(profile)


# ------------------------------------------------------- Dispatch-Helfer
def _aktiver_index(tabs):
    w = tabs.currentWidget()
    for i in range(tabs.count()):
        if tabs.widget(i) is w:
            return i
    return 0


def _aktiver_titel(tabs):
    i = _aktiver_index(tabs)
    return tabs.tabText(i).replace("&&", "&") if i >= 0 else ""


def _tab_springen(app, n):
    """Springt zum n-ten sichtbaren Tab (1-basiert).

    Die Nummerierung zählt nur Seiten, die der Rechtefilter übrig
    lässt (pages[i].visible) - Strg+2 ist also immer der zweite
    anwählbare Tab, auch wenn Module abgeschaltet sind.
    """
    tabs = getattr(app, "tabs", None)
    if tabs is None:
        return
    pages = getattr(tabs, "_pages", [])
    sichtbar = [i for i in range(len(pages))
                if pages[i].get("visible", True)]
    if not (1 <= n <= len(sichtbar)):
        return                       # weniger sichtbare Tabs als n
    tabs.setCurrentIndex(sichtbar[n - 1])


def _tab_relativ(app, schritt):
    tabs = getattr(app, "tabs", None)
    if tabs is None:
        return
    pages = getattr(tabs, "_pages", [])
    cur = _aktiver_index(tabs)
    for _ in range(tabs.count()):
        cur = (cur + schritt) % tabs.count()
        if cur < len(pages) and pages[cur].get("visible", True):
            tabs.setCurrentIndex(cur)
            return


def _fokus_suche(app):
    feld = getattr(getattr(app, "tabs", None), "search_edit", None)
    if feld is not None:
        feld.setFocus()
        feld.selectAll()


def _seite_aktualisieren(app):
    tabs = getattr(app, "tabs", None)
    w = tabs.currentWidget() if tabs is not None else None
    for meth in ("refresh", "refresh_belege_view"):
        f = getattr(w, meth, None)
        if callable(f):
            try:
                f()
            except Exception:
                pass
            return


def _aktions_key(app, key):
    """Feuert eine registrierte Ribbon-Aktion (ein Slot, alle
    Sicherheitsprüfungen des Slots gelten unverändert)."""
    fn = getattr(app, "_ribbon_aktionen", {}).get(key)
    if callable(fn):
        fn()


# ------------------------------------------------------- Kürzel-Overlay
class ShortcutOverlay(QDialog):
    """Modales Overlay mit allen aktiven Tastenkürzeln, gruppiert nach
    Bereich (Navigation, Aufträge & Belege, Kasse (POS), …).

    Gmail-Stil: nur der aktive Eintrag je Taste - unbenutzte Aktionen
    (leere Belegung) erscheinen nicht. Mit '?' geöffnet, mit Esc/ '?' /
    Klick auf Schließen wieder zu. Nur-Lese-Ansicht: nichts ist
    editierbar, nichts feuert beim Klick.
    """

    def __init__(self, app, parent=None, *, preference_provider=None):
        parent = parent or app
        super().__init__(parent)
        self.app = app
        self._preference_provider=preference_provider
        self.setObjectName("ShortcutOverlay")
        self.setWindowTitle("Tastenkürzel")
        self.setModal(True)
        self.resize(560, 520)
        v = QVBoxLayout(self)
        v.setContentsMargins(18, 14, 18, 12)
        v.setSpacing(8)
        self._v = v               # von _baue_tabelle aus befüllt

        kopf = QHBoxLayout()
        titel = QLabel("Tastenkürzel")
        titel.setObjectName("overlayTitle")
        kopf.addWidget(titel)
        kopf.addStretch()
        hinweis = QLabel("Esc oder ? zum Schließen")
        hinweis.setObjectName("overlayHint")
        kopf.addWidget(hinweis)
        b = QPushButton("Schließen")
        b.setProperty("class", "secondary")
        b.clicked.connect(self.close)
        kopf.addWidget(b)
        v.addLayout(kopf)

        self._baue_tabelle()

    # ------------------------------------------------------------ Inhalt
    def _baue_tabelle(self):
        """Einträge je Bereich sammeln (nur aktive) und rendern."""
        p=self._preference_provider
        belegung = p.load() if p is not None else load_belegung()
        if p is not None:
            mgr=self.app.tastatur_manager
            belegung={key:seq for key,seq in belegung.items() if mgr.available(key)}
        kasse = {} if p is not None else kasse_belegung()

        zeilen = []              # (bereich, seq, label)
        for key, label, _std, bereich in REGISTRY:
            seq = belegung.get(key, "")
            if seq:
                zeilen.append((bereich, _pretty(seq), label))
        for kkey, seq in sorted(kasse.items()):
            if seq:
                label = next((lbl for k, lbl in _KASSE_AKTIONEN
                              if k == kkey[len(KASSE_PREFIX):]),
                             kkey[len(KASSE_PREFIX):])
                zeilen.append(("Kasse (POS)", _pretty(seq),
                               f"Kasse: {label}"))

        # Bereiche in Registry-Reihenfolge, Kasse hinten
        reihenfolge = list(dict.fromkeys(
            [b for _k, _l, _s, b in REGISTRY] + ["Kasse (POS)"]))

        gruppen = {}
        for bereich, seq, label in zeilen:
            gruppen.setdefault(bereich, []).append((seq, label))

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        host = QWidget()
        hv = QVBoxLayout(host)
        hv.setContentsMargins(0, 0, 0, 0)
        hv.setSpacing(4)
        for bereich in reihenfolge:
            eintraege = gruppen.get(bereich)
            if not eintraege:
                continue
            grp_lbl = QLabel(bereich)
            grp_lbl.setObjectName("overlayGroup")
            hv.addWidget(grp_lbl)
            for seq, label in sorted(eintraege):
                zeile = QHBoxLayout()
                zeile.setContentsMargins(10, 0, 0, 0)
                kb = QLabel(seq)
                kb.setObjectName("overlayKey")
                kb.setMinimumWidth(130)
                zeile.addWidget(kb)
                zeile.addWidget(QLabel(label), 1)
                hv.addLayout(zeile)
        hv.addStretch()
        scroll.setWidget(host)
        self._v.addWidget(scroll, 1)

    # ------------------------------------------------------ Fenstertasten
    def keyPressEvent(self, ev):
        """'?' schließt; Esc übernimmt QDialog nativ (reject -> hide)."""
        if ev == QKeySequence(Qt.Key_Question):
            self.close()
            return
        super().keyPressEvent(ev)

    # ------------------------------------------------- Offen/Zu-Verwaltung
    @classmethod
    def toggle(cls, app, parent=None, *, preference_provider=None):
        """Overlay umschalten: offen -> zu; zu/geschlossen -> auf (neue
        Belegung). Geschlossene Reste werden aufgeräumt."""
        bestehend = app.window().findChild(QDialog, "ShortcutOverlay")
        if bestehend is not None and bestehend.isVisible():
            bestehend.close()
            return bestehend
        if bestehend is not None:
            bestehend.setParent(None)   # sofort aus den Children raus
            bestehend.deleteLater()
        ov = cls(app, parent, preference_provider=preference_provider)
        ov.show()
        ov.raise_()
        ov.activateWindow()
        return ov


def _dispatch_slots(app):
    """key -> ausführbare Funktion (Lazy-Closures auf die App)."""

    def rb(key):
        return lambda: _aktions_key(app, key)

    slots = {
        "tab.naechster": lambda: _tab_relativ(app, 1),
        "tab.vorheriger": lambda: _tab_relativ(app, -1),
        # Browser-übliche Aliase für den Tabwechsel
        "tab.blatt.naechster": lambda: _tab_relativ(app, 1),
        "tab.blatt.vorheriger": lambda: _tab_relativ(app, -1),
        "ansicht.wechseln": lambda: app._switch_shell(
            "sidebar" if getattr(app, "_ansicht_modus", "sidebar")
            != "sidebar" else "ribbon"),
        "suche": lambda: _fokus_suche(app),
        "seite.aktualisieren": lambda: _seite_aktualisieren(app),
        "einstellungen": lambda: app._tab_aktiv_setzen("Einstellungen"),
        "app.logout": lambda: app._logout(),
        "hilfe.uebersicht": lambda: ShortcutOverlay.toggle(app),
    }
    for i in range(1, 10):
        slots[f"tab.{i}"] = (lambda n=i: _tab_springen(app, n))
    for key, _label, _std, _bereich in REGISTRY:
        if key not in slots:
            slots[key] = rb(key)
    return slots


# ---------------------------------------------------------------- Manager
class TastaturManager:
    """Bindet die konfigurierten Shortcuts an das Hauptfenster.

    Pro Tastenkombination wird EIN QShortcut angelegt (doppelte
    Belegungen teilen sich den Shortcut); beim Auslösen feuert der
    erste Eintrag, dessen Seite gerade aktiv ist.
    """

    def __init__(self, app):
        self.app = app
        self._shortcuts = []
        self._slots = {}
        self.apply()

    def apply(self):
        for sc in self._shortcuts:
            sc.setParent(None)
        self._shortcuts.clear()
        self._slots = _dispatch_slots(self.app)
        mapping = {}
        for key, seq in load_belegung().items():
            if seq and key in self._slots:
                mapping.setdefault(seq, []).append(key)
        for seq, keys in mapping.items():
            sc = QShortcut(QKeySequence(seq), self.app)
            sc.setContext(Qt.WindowShortcut)
            sc.activated.connect(
                lambda keys=tuple(keys): self._feuern(keys))
            self._shortcuts.append(sc)

    def _feuern(self, keys):
        """Führt den ersten passenden Eintrag aus; True bei Treffer."""
        tabs = getattr(self.app, "tabs", None)
        if tabs is None:
            return False
        titel = _aktiver_titel(tabs)
        for key in keys:
            seite = seite_fuer(key)
            belegseite = key.startswith("auftraege.") and titel in ("Aufträge", "Dokumente")
            if seite is not None and seite != titel and not belegseite:
                continue             # Eintrag gehört zu anderer Seite
            slot = self._slots.get(key)
            if slot is None:
                continue
            # Artikel-Shortcuts: erst die Unterseite 'Artikel' zeigen,
            # sonst würde der Treffer im unsichtbaren Editor liegen,
            # während z. B. 'Bestand' offen ist.
            if key.startswith("artikel."):
                zeigen = getattr(self.app, "_artikel_oeffnen", None)
                if callable(zeigen):
                    zeigen()
            try:
                slot()
            except Exception as exc:
                print(f"Shortcut '{key}': {exc}")
            return True
        return False


# ---------------------------------------------------------------- Panel
class KeySequenceEdit(QKeySequenceEdit):
    """QKeySequenceEdit mit deutschem Platzhalter.

    Qt überschreibt bei FocusOut den Platzhalter intern mit
    'Press shortcut' (auch wenn zuvor 'Nicht belegt' gesetzt war) -
    hier wird NACH dem Qt-Handler der korrekte Zustand wiederhergestellt:
    leer -> 'Nicht belegt', belegt -> kein Platzhalter.
    """

    def __init__(self, *, tabellenzelle=False):
        super().__init__()
        self.setMinimumWidth(145)
        # Nur das eigentliche Eingabefeld zeichnen. Doppelte Rahmen und QSS-
        # Außenabstände am Container verzerren dessen Größenberechnung.
        le = self.findChild(QLineEdit)
        if le is not None:
            le.setStyleSheet("QLineEdit { padding: 3px 7px; min-height: 0px; }")
            le.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding if tabellenzelle else QSizePolicy.Fixed)
            if self.layout() is not None:
                self.layout().setContentsMargins(*(0, 0, 0, 0) if tabellenzelle else (5, 4, 5, 4))
                self.layout().setAlignment(le, Qt.AlignmentFlag(0) if tabellenzelle else Qt.AlignVCenter)
            le.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            le.textChanged.connect(
                lambda text: le.setPlaceholderText(
                    "Nicht belegt" if not text else ""))
            le.setPlaceholderText("Nicht belegt")

    def _fix_placeholder(self):
        """Platzhalter anhand der Belegung korrigieren (auf dem inneren
        QLineEdit - QKeySequenceEdit selbst hat keinen)."""
        le = self.findChild(QLineEdit)
        if le is not None:
            le.setPlaceholderText(
                "" if self.keySequence().toString() else "Nicht belegt")

    def focusOutEvent(self, ev):
        super().focusOutEvent(ev)        # Qt setzt 'Press shortcut' ...
        self._fix_placeholder()          # ... danach korrigieren

    def setKeySequence(self, seq):       # noqa: N802 (Qt-API)
        super().setKeySequence(seq)      # resetet den Platzhalter ...
        self._fix_placeholder()          # ... danach korrigieren


class TastaturPanel(QWidget):
    """Untertab 'Tastatur' in den Einstellungen.

    Alle globalen Shortcuts sind editierbar (leeres Feld = deaktiviert).
    Darunter die Kasse-Belegung: wird ins aktive Kasse-Profil
    (kasse.json) geschrieben - Profile selbst werden wie bisher in der
    Kassenverwaltung verwaltet.
    """

    def __init__(self, app, *, preference_provider=None):
        super().__init__()
        self.app = app
        self._preference_provider=preference_provider
        v = QVBoxLayout(self)

        kopf = QHBoxLayout()
        kopf.addWidget(QLabel(
            "Tastenkombinationen – leeres Feld deaktiviert die Aktion."))
        kopf.addStretch()
        b_speichern = self.b_speichern = QPushButton("Speichern && aktivieren")
        b_speichern.clicked.connect(self._speichern)
        kopf.addWidget(b_speichern)
        b_reset = self.b_reset = QPushButton("Zurücksetzen")
        b_reset.setProperty("class", "secondary")
        b_reset.clicked.connect(self._zuruecksetzen)
        kopf.addWidget(b_reset)
        v.addLayout(kopf)

        self._meta = []              # (key, label, bereich, ist_kasse)
        for key, label, _std, bereich in REGISTRY:
            self._meta.append((key, label, bereich, False))
        for key, label in _KASSE_AKTIONEN:
            self._meta.append((KASSE_PREFIX + key, f"Kasse: {label}",
                               "Kasse (POS)", True))

        self.table = QTableWidget(len(self._meta), 3)
        self.table.setHorizontalHeaderLabels(
            ["Aktion", "Tastenkombination", "Bereich"])
        hh = self.table.horizontalHeader()
        # Spalten-Priorität: 'Aktion' und 'Tastenkombination' folgen ihrem
        # INHALT (nie kollabierbar) - früher war 'Aktion' die Stretch-
        # Spalte und kollabierte bei engem Viewport auf ~0, sodass die
        # Kombi-Felder links klebten (Nutzer-Screenshot: nur noch
        # 'Ctrl+1'-Felder ohne Aktion sichtbar). 'Bereich' ist die
        # flexible Restspalte: füllt breite Fenster, darf schrumpfen.
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.Stretch)
        hh.setMinimumSectionSize(60)   # keine Spalte verschwindet ganz
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setMinimumSectionSize(32)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        # Horizontales Scrollen der Tabelle selbst ERLAUBT (AsNeeded):
        # Bei schmalen Fenstern wird der Inhaltsbereich sonst ABGESCHNITTEN
        # (Nutzer-Screenshot: Spalte 'Bereich' nur noch als 'Na…' am Rand,
        # nicht erreichbar), weil der eigene Scrollbalken fehlt. Der
        # frühere Fix ('Scrollen sperren + Panel-Mindestbreite') griff
        # nicht zuverlässig, weil die Mindestbreite aus Font-Metriken
        # geschätzt wurde - QSS-Paddings/High-DPI machen die echten
        # Spalten breiter als die Schätzung. Der Header-Delegat unten
        # verhindert trotzdem das seitliche Wegdriften bei Fokus-Wechseln:
        # Nach jedem Größen-/Sektions-Update springt der Scroll zurück,
        # SOLANGE alles passt; erst wenn echte Breite fehlt, wird
        # gescrollt (statt abzuschneiden).
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        def _scroll_zurueck(_v=0):
            """Fokus-Nachführen neutralisieren: Nur wenn ALLE Spalten in
            den Viewport passen (kein echtes Scrollbedürfnis), bleibt der
            Scroll-Pos auf 0 - die 'Aktion'-Spalte verschwindet nicht
            mehr links (alter Bug)."""
            hs = self.table.horizontalScrollBar()
            if hs.maximum() <= 0:
                hs.setValue(0)

        self.table.horizontalScrollBar().valueChanged.connect(
            _scroll_zurueck)
        # Panel-Mindestbreite: Aktion- + Kombination-Spalte (echte
        # Content-Breite, nie kollabierbar) + sinnvolles Minimum für die
        # Bereich-Spalte. Der äußere Scrollbereich übernimmt bei
        # schmaleren Fenstern.
        def _panel_min_breite():
            hh2 = self.table.horizontalHeader()
            need = hh2.sectionSize(0) + hh2.sectionSize(1) + 110
            return max(need + 24, 560)

        QTimer.singleShot(0, lambda: self.setMinimumWidth(
            _panel_min_breite()))
        for i, (key, label, bereich, _k) in enumerate(self._meta):
            it = QTableWidgetItem(label)
            it.setData(Qt.UserRole, key)
            it.setFlags(it.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(i, 0, it)
            edit=KeySequenceEdit()
            if preference_provider is not None:edit.setMaximumSequenceLength(1)
            self.table.setCellWidget(i, 1, edit)
            b = QTableWidgetItem(bereich)
            b.setFlags(b.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(i, 2, b)
        v.addWidget(self.table, 1)

        aktiv = _kasse_aktives_profil() if preference_provider is None and _KASSE_AKTIONEN else "-"
        hinweis = QLabel(
            f"Einträge mit Bereich 'Kasse (POS)' gelten nur im Kassen-Tab "
            f"und werden im aktiven Profil '{aktiv}' gespeichert (Profile: "
            f"Kassenverwaltung → Shortcuts). Seiten-Einträge feuern nur, "
            f"wenn die passende Seite aktiv ist – so teilen sich z. B. "
            f"Kunden- und Artikel-Speichern Strg+S.")
        if preference_provider is not None:
            hinweis.setText("Grau hinterlegte Aktionen sind in der aktuellen Server-Freigabe nicht verfügbar. F11 bleibt für den Fenstermodus reserviert.")
        hinweis.setStyleSheet("color: #8a8a8a;")
        hinweis.setWordWrap(True)
        v.addWidget(hinweis)
        # Panel-Mindesthöhe: volle Tabelle + Hinweiszeile – sonst quetscht
        # das übergeordnete Layout den unteren Hinweistext weg (Nutzer-
        # Fehler: 'Text unten abgeschnitten / Zeile zu kurz'). Mit
        # garantiertem Minimum scrollt der äußere Scrollbereich statt
        # zu kürzen.
        from ui.sizing import volle_hoehe_fuer
        QTimer.singleShot(0, lambda: volle_hoehe_fuer(self))
        self.refresh()

    # ------------------------------------------------------------ laden
    def _setzen(self, i, seq):
        """Belegung setzen (KeySequenceEdit korrigiert den Platzhalter
        selbst - Qt resetet ihn sonst auf 'Press shortcut')."""
        self.table.cellWidget(i, 1).setKeySequence(QKeySequence(seq))

    def refresh(self):
        """Tabelle mit gespeicherten/Standard-Belegungen füllen."""
        p=self._preference_provider
        global_belegung = p.load() if p is not None else load_belegung()
        kasse_belegung_werte = {} if p is not None else kasse_belegung()
        if p is not None:
            active=p.active
            self.b_speichern.setEnabled(active);self.b_reset.setEnabled(active)
        for i, (key, _label, _bereich, _k) in enumerate(self._meta):
            seq = kasse_belegung_werte.get(key) if key.startswith(
                KASSE_PREFIX) else global_belegung.get(key, "")
            if p is not None:
                available=p.active and self.app.tastatur_manager.available(key)
                self.table.cellWidget(i,1).setEnabled(available)
                item=self.table.item(i,0);item.setFlags(item.flags()|Qt.ItemIsEnabled if available else item.flags() & ~Qt.ItemIsEnabled)
                item.setToolTip("" if available else "Nicht im aktuellen Server-Arbeitsplatz freigegeben")
                if not available:seq=""
            self._setzen(i, seq or "")

    # --------------------------------------------------------- speichern
    def _sammeln(self):
        """{key: seq} aller Zeilen; None bei Konflikt.

        Seiten-gebundene Einträge dürfen dieselbe Taste nutzen
        (Kunden-/Artikel-Speichern teilen sich Strg+S) - kollidieren
        tun nur Kombinationen, deren Gültigkeitsbereiche sich
        überschneiden (beide global, oder gleiche Seite).
        """
        werte, belegt = {}, {}      # seq -> (scope, label)
        for i, (key, label, _bereich, _k) in enumerate(self._meta):
            if self._preference_provider is not None and not self.app.tastatur_manager.available(key):continue
            seq = self.table.cellWidget(i, 1).keySequence().toString(QKeySequence.PortableText if self._preference_provider is not None else QKeySequence.NativeText)
            werte[key] = seq
            if not seq:
                continue
            if key.startswith(KASSE_PREFIX):
                scope = "Kasse"    # Widget-Shortcut, nur im Kassen-Tab
            else:
                scope = seite_fuer(key)
            alt = belegt.get(seq)
            if alt is not None and (alt[0] is None or scope is None
                                    or alt[0] == scope):
                QMessageBox.warning(
                    self, "Konflikt",
                    f"'{seq}' ist mehrfach vergeben "
                    f"({alt[1]} und {label}).")
                return None
            belegt[seq] = (scope, label)
        return werte

    def _speichern(self):
        werte = self._sammeln()
        if werte is None:
            return
        p=self._preference_provider
        if p is not None:
            try:p.save(werte)
            except (ValueError,RuntimeError,PermissionError) as exc:
                QMessageBox.warning(self,"Tastatur",str(exc));return
            self.app.tastatur_manager.apply()
            return
        save_belegung({k: v for k, v in werte.items()
                       if not k.startswith(KASSE_PREFIX)})
        kasse_werte = {k[len(KASSE_PREFIX):]: v for k, v in werte.items()
                       if k.startswith(KASSE_PREFIX)}
        if kasse_werte:
            kasse_speichern_belegung(kasse_werte)
        mgr = getattr(self.app, "tastatur_manager", None)
        if mgr is not None:
            mgr.apply()
        QMessageBox.information(
            self, "Tastatur",
            "Tastenkombinationen gespeichert und sofort aktiv.")

    def _zuruecksetzen(self):
        p=self._preference_provider
        token=p.scope_token if p is not None else None
        if QMessageBox.question(
                self, "Zurücksetzen",
                "Alle Tastenkombinationen auf den Standard zurücksetzen?",
                QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        if p is not None:
            if not p.active or token is not p.scope_token:return
            try:p.reset()
            except (ValueError,RuntimeError,PermissionError) as exc:
                QMessageBox.warning(self,"Tastatur",str(exc));return
            self.app.tastatur_manager.apply();self.refresh();return
        save_belegung(dict(DEFAULT_TASTATUR))
        if _KASSE_AKTIONEN:
            kasse_speichern_belegung(dict(_KASSE_DEFAULTS))
        mgr = getattr(self.app, "tastatur_manager", None)
        if mgr is not None:
            mgr.apply()
        self.refresh()
