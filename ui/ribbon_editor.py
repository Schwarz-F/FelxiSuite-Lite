"""Ribbon-Editor (Einstellungen → Ribbon).

Das Menüband lässt sich hier frei gestalten:
- Je Ribbon-Tab (Modul bzw. Unterseite) die Aktionsliste bearbeiten:
  Aktionen hinzufügen/entfernen/umsortieren, Beschriftung und Icon
  ändern, Large/Small umschalten
- Alle registrierten Aktionen stehen zur Auswahl (das Band kann mehr
  enthalten als der Standard – z. B. PDF-Export, Löschen oder
  'Abo abbrechen' unter Aufträge)
- Bandhöhe (normal/kompakt) und der Redundanz-Schalter (doppelte
  Aktionen im ausgeklappten Band ausblenden) liegen hier ebenfalls
- 'Zurücksetzen' stellt die Standardkonfiguration wieder her

Gespeichert wird in den Einstellungen ('ribbon_config',
'ribbon_redundanz', 'ribbon_hoehe'); angewendet wird live über
app._apply_ribbon_config() (Ribbon-Modus) – im Sidebar-Modus wird beim
Umschalten berücksichtigt.
"""
from PySide6.QtCore import Qt, QSize, QTimer
from PySide6.QtGui import QIcon, QPixmap, QPainter, QColor, QFont, \
    QBrush, QPalette
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, \
    QCheckBox, QGroupBox, QPushButton, QComboBox, QMessageBox, QListWidget, \
    QListWidgetItem, QInputDialog, QLineEdit, QSplitter, QDialog, \
    QDialogButtonBox, QFormLayout
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
                               QCheckBox, QGroupBox, QPushButton, QComboBox,
                               QMessageBox, QListWidget, QListWidgetItem,
                               QInputDialog, QLineEdit, QSplitter,
                               QDialog, QDialogButtonBox, QFormLayout,
                               QTreeWidget, QTreeWidgetItem,
                               QAbstractItemView, QGridLayout)

from settings import load_settings, save_settings
from ui.shell import svg_icon
from ui.ribbon import (ICONS, SEP_KEY, ist_sep, _default_config,
                        load_ribbon_config, load_ribbon_tabs,
                        load_ribbon_baender, load_ribbon_reihenfolge,
                        _flat_groups, _ICON_MAP, _HOME_GRUPPE,
                        _std_baender_bestimmen)


def _icon_for(name, color="#d4d4d4", px=16):
    """SVG-Icon aus dem Ribbon-Icon-Set (Fallback: Standard)."""
    from ui.shell import svg_icon
    return svg_icon(ICONS.get(name, ICONS["_default"]), color, px)


class IconPickerDialog(QDialog):
    """Icon-Auswahl mit VISUELLER Vorschau (Raster aller Katalog-Icons;
    Suche + Klick wählt aus). Ersetzt die reine Text-Combo im
    AktionDialog (Name-Raten ohne Vorschau)."""

    def __init__(self, parent, aktuell=None):
        super().__init__(parent)
        self.setWindowTitle("Icon auswählen")
        self.setMinimumSize(460, 420)
        self.gewaehlt = aktuell or "report"
        v = QVBoxLayout(self)
        self.e_suche = QLineEdit()
        self.e_suche.setPlaceholderText("Icon suchen …")
        self.e_suche.setClearButtonEnabled(True)
        self.e_suche.textChanged.connect(self._fuellen)
        v.addWidget(self.e_suche)
        from PySide6.QtWidgets import QListWidget, QListWidgetItem
        self.raster = QListWidget()
        self.raster.setViewMode(QListWidget.IconMode)
        self.raster.setResizeMode(QListWidget.Adjust)
        self.raster.setSpacing(6)
        self.raster.setIconSize(QSize(24, 24))
        self.raster.itemDoubleClicked.connect(self._uebernehmen)
        self.raster.itemClicked.connect(
            lambda it: setattr(self, "gewaehlt", it.data(Qt.UserRole)))
        v.addWidget(self.raster, 1)
        self.lbl_name = QLabel(self.gewaehlt)
        self.lbl_name.setStyleSheet("color: #8a8a8a;")
        v.addWidget(self.lbl_name)
        buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        v.addWidget(buttons)
        self._fuellen()

    def _fuellen(self):
        q = self.e_suche.text().strip().lower()
        self.raster.clear()
        for name in sorted(ICONS):
            if name.startswith("_"):
                continue          # interne Keys (_default)
            if q and q not in name.lower():
                continue
            it = QListWidgetItem(_icon_for(name, px=24), name)
            it.setData(Qt.UserRole, name)
            if name == self.gewaehlt:
                it.setSelected(True)
            self.raster.addItem(it)

    def _uebernehmen(self, it):
        self.gewaehlt = it.data(Qt.UserRole)
        self.accept()

    @staticmethod
    def waehlen(parent, aktuell=None):
        """Dialog öffnen; Rückgabe: Icon-Name oder None (Abbruch)."""
        dlg = IconPickerDialog(parent, aktuell)
        if dlg.exec() == QDialog.Accepted:
            return dlg.gewaehlt
        return None


class AktionDialog(QDialog):
    """Aktion anlegen/bearbeiten: Befehl, Beschriftung, Icon, Größe."""

    def __init__(self, parent, aktionen, eintrag=None):
        super().__init__(parent)
        self.setWindowTitle(
            "Aktion bearbeiten" if eintrag else "Aktion hinzufügen")
        self.setMinimumWidth(420)
        self.aktionen = aktionen          # key -> Beschriftung (Katalog)
        self.eintrag = dict(eintrag) if eintrag else None
        form = QFormLayout(self)

        self.cb_befehl = QComboBox()
        for key in sorted(aktionen):
            self.cb_befehl.addItem(f"{aktionen[key]}  ({key})", key)
        self.e_label = QLineEdit()
        self.e_group = QLineEdit()
        self.e_group.setPlaceholderText("z. B. Workflow oder Einkauf")
        self.e_group.setToolTip("Untertitel unter den Aktionen im Ribbon; je Gruppe frei benennbar")
        # Icon: visuelle Auswahl über den Picker (Raster mit Vorschau);
        # das Feld zeigt den aktuellen Namen + Icon, Klick öffnet den
        # Picker (Tipp des Namens direkt ins Feld bleibt möglich).
        icon_row = QHBoxLayout()
        self.e_icon = QLineEdit()
        self.e_icon.setPlaceholderText("Icon-Name (oder auswählen …)")
        self.e_icon.textEdited.connect(
            lambda _t: self._icon_vorschau_aktualisieren())
        icon_row.addWidget(self.e_icon, 1)
        self.b_icon_vorschau = QPushButton()
        self.b_icon_vorschau.setFixedSize(34, 26)
        self.b_icon_vorschau.setFlat(True)
        self.b_icon_vorschau.clicked.connect(self._icon_auswaehlen)
        icon_row.addWidget(self.b_icon_vorschau)
        b_icon = QPushButton("auswählen …")
        b_icon.setProperty("class", "secondary")
        b_icon.clicked.connect(self._icon_auswaehlen)
        icon_row.addWidget(b_icon)
        icon_container = QWidget()
        icon_container.setLayout(icon_row)
        self.cb_size = QComboBox()
        self.cb_size.addItem("Groß (Icon über Text)", "large")
        self.cb_size.addItem("Klein (Icon neben Text)", "small")

        form.addRow("Befehl:", self.cb_befehl)
        form.addRow("Beschriftung:", self.e_label)
        form.addRow("Untertitel / Gruppe:", self.e_group)
        form.addRow("Icon:", icon_container)
        form.addRow("Größe:", self.cb_size)
        self.cb_text = QComboBox()
        self.cb_text.addItem('Automatisch', None)
        self.cb_text.addItem('Icon und Text', True)
        self.cb_text.addItem('Nur Icon (Text als Tooltip)', False)
        self.cb_text.setCurrentIndex(max(0, self.cb_text.findData((eintrag or {}).get('show_text'))))
        self.cb_text.setToolTip('Automatisch blendet den Text in der adaptiven Symbolleiste bei Platzmangel aus.')
        form.addRow('Text in der Symbolleiste:', self.cb_text)

        buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

        self.cb_befehl.currentIndexChanged.connect(self._befehl_gewaehlt)
        if eintrag:
            idx = self.cb_befehl.findData(eintrag.get("key"))
            if idx >= 0:
                self.cb_befehl.setCurrentIndex(idx)
            self.e_label.setText(eintrag.get("label", ""))
            self.e_group.setText(eintrag.get("group") or _HOME_GRUPPE.get(eintrag.get("key"), "Aktionen"))
            self.e_icon.setText(eintrag.get("icon", ""))
            s = self.cb_size.findData(eintrag.get("size", "large"))
            self.cb_size.setCurrentIndex(max(0, s))
        else:
            self._befehl_gewaehlt()
        self._icon_vorschau_aktualisieren()

    def _icon_auswaehlen(self):
        """Icon-Picker öffnen; gewähltes Icon übernehmen."""
        name = IconPickerDialog.waehlen(self,
                                        self.e_icon.text().strip() or None)
        if name:
            self.e_icon.setText(name)
            self._icon_vorschau_aktualisieren()

    def _icon_vorschau_aktualisieren(self):
        """Vorschau-Button auf das aktuelle Icon setzen (Fallback:
        Standard-Icon bei unbekanntem Namen)."""
        name = self.e_icon.text().strip()
        self.b_icon_vorschau.setIcon(
            _icon_for(name, px=18) if name else _icon_for("_default", px=18))
        self.b_icon_vorschau.setToolTip(
            f"Icon: {name or '—'} (Klick: auswählen)")

    def _befehl_gewaehlt(self):
        key = self.cb_befehl.currentData()
        if key and not self.e_label.text().strip():
            self.e_label.setText(self.aktionen.get(key, key))
        if key and not self.e_group.text().strip():
            self.e_group.setText(_HOME_GRUPPE.get(key, "Aktionen"))
        # Icon-Vorbelegung: Standard-Icon des Befehls (Überschreibbar -
        # das Feld bleibt editierbar, der Picker zeigt die Auswahl).
        if key:
            from ui.ribbon import _ICON_MAP
            self.e_icon.setText(_ICON_MAP.get(key, "report"))
            self._icon_vorschau_aktualisieren()

    def result_eintrag(self):
        key = self.cb_befehl.currentData()
        return {"key": key,
                "label": self.e_label.text().strip() or self.aktionen.get(
                    key, key),
                "icon": self.e_icon.text().strip() or _ICON_MAP.get(
                    key, "report"),
                "size": self.cb_size.currentData() or "large",
                "show_text": self.cb_text.currentData(),
                "group": self.e_group.text().strip() or _HOME_GRUPPE.get(key, "Aktionen"),
                "enabled_key": self._orig_attribut("enabled_key"),
                "sichtbar_key": self._orig_attribut("sichtbar_key")}

    def _orig_attribut(self, name):
        """enabled_key/sichtbar_key des Katalog-Eintrags erhalten
        (Aktivierungs-/Sichtbarkeitslogik des Befehls)."""
        if self.eintrag and self.eintrag.get("key") == \
                self.cb_befehl.currentData():
            return self.eintrag.get(name)
        from ui.ribbon import _default_config
        for tab, entries in _default_config().items():
            for e in entries:
                if e["key"] == self.cb_befehl.currentData():
                    return e.get(name)
        return None


class _TabBaum(QTreeWidget):
    """Modul-/Tab-Baum: Drag & Drop NUR auf oberster Ebene (Reihenfolge
    der Haupt-Tabs). Drops auf Unterseiten oder IN andere Items werden
    auf Geschwister-Ebene umgebogen - der Baum kann nicht verschachtelt
    werden und Unterseiten bleiben Kinder ihres Moduls."""

    bei_reihenfolge = None      # Callback des Editors (Reihenfolge geändert)

    def dropEvent(self, event):
        quelle = self.currentItem()
        if quelle is None or quelle.parent() is not None:
            event.ignore()
            return
        ziel = self.itemAt(event.pos())
        if ziel is quelle:
            event.ignore()
            return
        while ziel is not None and ziel.parent() is not None:
            ziel = ziel.parent()          # Drop auf Unterseite -> deren Modul
        von = self.indexOfTopLevelItem(quelle)
        if ziel is None:
            einfueg = self.topLevelItemCount()      # ans Ende (nach take)
        else:
            zi = self.indexOfTopLevelItem(ziel)
            if self.dropIndicatorPosition() == QAbstractItemView.AboveItem:
                einfueg = zi
            else:            # OnItem / BelowItem -> hinter das Ziel
                einfueg = zi + 1
            if zi > von:
                einfueg -= 1     # eigenes Entfernen schiebt Ziel nach vorn
        event.setDropAction(Qt.MoveAction)
        event.accept()
        it = self.takeTopLevelItem(von)
        self.insertTopLevelItem(max(0, einfueg), it)
        self.setCurrentItem(it)
        if callable(self.bei_reihenfolge):
            self.bei_reihenfolge()


class RibbonEditorPanel(QWidget):
    """Untertab 'Ribbon': Band-Inhalte, Icons, Größe und Redundanz."""

    def __init__(self, app, owner):
        super().__init__()
        self.app = app
        self.owner = owner          # SettingsTab (hält self.settings)
        outer = QVBoxLayout(self)

        # Hilfe bei Bedarf über Tooltips an den einzelnen Einstellungen;
        # keine mehrzeilige Entwicklerbeschreibung in der Oberfläche.
        # ---- Globale Optionen ----
        opt = QGridLayout()
        self.cb_automatik = QCheckBox('Ribbon-Automatik')
        self.cb_automatik.setToolTip('Passt das Menüband an die verfügbare Displaygröße an. Die Sidebar verwendet immer die schmale Symbolleiste.')
        opt.addWidget(self.cb_automatik, 0, 0)
        self.cb_darstellung = QComboBox()
        self.cb_darstellung.addItem('Schmal · Beschriftung nach Platz', 'symbole')
        self.cb_darstellung.addItem('Schmal · Beschriftung beibehalten', 'beschriftet')
        self.cb_darstellung.addItem('Klassisch · großes Menüband', 'klassisch')
        opt.addWidget(self.cb_darstellung, 0, 1, 1, 3)
        self.cb_automatik.toggled.connect(lambda checked: self.cb_darstellung.setEnabled(not checked))
        opt.addWidget(QLabel("Klassische Bandhöhe:"), 1, 0)
        self.cb_hoehe = QComboBox()
        self.cb_hoehe.addItem("Normal", "normal")
        self.cb_hoehe.addItem("Kompakt", "kompakt")
        self.cb_hoehe.setToolTip("Kompakt reduziert die Höhe und Button-Größe des Menübandes.")
        opt.addWidget(self.cb_hoehe, 1, 1)
        self.cb_redundanz = QCheckBox(
            "Redundante Aktionen im ausgeklappten Band ausblenden "
            "(empfohlen)")
        self.cb_redundanz.setToolTip(
            "Befehle, die zusätzlich als Button in der Modulseite "
            "existieren (z. B. 'Neuer Auftrag', 'PDF exportieren', "
            "'Speichern'), werden im Band versteckt – beim Einklappen "
            "kommen sie zurück.")
        opt.addWidget(self.cb_redundanz, 2, 0, 1, 4)
        outer.addLayout(opt)

        # ---- Modul-Auswahl als Ordner-Baum ----
        # Haupt-Tabs als Ordner, Unterseiten als Kinder (bandlose
        # Haupt-Tabs deaktiviert - dort gibt es nichts zu konfigurieren).
        # Ersetzt die flache Combo: Unterseiten sind keinen Geschwistern
        # gleichgestellt (wirkte 'doppelt') und bandlose Module fehlten.
        split = QSplitter(Qt.Horizontal)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(QLabel("Module / Tabs:"))
        self.tree_tabs = _TabBaum()
        self.tree_tabs.setHeaderHidden(True)
        self.tree_tabs.setAlternatingRowColors(False)
        self.tree_tabs.setDragDropMode(QTreeWidget.InternalMove)
        self.tree_tabs.setDefaultDropAction(Qt.MoveAction)
        self.tree_tabs.bei_reihenfolge = self._baum_reihenfolge_geaendert
        self.tree_tabs.itemSelectionChanged.connect(self._tab_gewechselt)
        lv.addWidget(self.tree_tabs, 1)
        split.addWidget(left)

        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.addWidget(QLabel("Band-Aktionen dieses Tabs:"))
        self.lst = QListWidget()
        self.lst.setDragDropMode(QListWidget.InternalMove)
        self.lst.itemDoubleClicked.connect(self._bearbeiten)
        # Drag & Drop: Qt übernimmt beim InternalMove die Item-Flags der
        # gezogenen Zeilen (Kopfzeilen-Flags) - ohne Neuaufbau wären
        # verschobene Einträge danach nicht mehr anwählbar und die
        # Gruppenköpfe veraltet. Eigene Inserts (Laden/Hinzufügen) sind
        # über Flags markiert und lösen KEINE Konsolidierung aus.
        self._interne_aenderung = False
        self.lst.model().rowsInserted.connect(self._nach_insert)
        rv.addWidget(self.lst, 1)
        rh = QHBoxLayout()
        b_add = QPushButton("Hinzufügen …")
        b_add.setProperty("class", "secondary")
        b_add.clicked.connect(self._hinzufuegen)
        b_edit = QPushButton("Bearbeiten …")
        b_edit.setProperty("class", "secondary")
        b_edit.clicked.connect(self._bearbeiten)
        b_del = QPushButton("Entfernen")
        b_del.setProperty("class", "danger")
        b_del.clicked.connect(self._entfernen)
        rh.addWidget(b_add)
        b_sep = QPushButton("Trennstrich")
        b_sep.setProperty("class", "ghost")
        b_sep.setToolTip(
            "Trennstrich an der markierten Position einfügen. Innerhalb "
            "einer Gruppe: teilt sie (vertikale Linie im Band). An einer "
            "Gruppengrenze: hebt die Grenze zusätzlich hervor (Abstand "
            "neben dem Standard-Trennstrich). Per Drag & Drop "
            "verschiebbar.")
        b_sep.clicked.connect(self._trennstrich_hinzufuegen)
        rh.addWidget(b_sep)
        rh.addWidget(b_edit)
        rh.addWidget(b_del)
        rh.addStretch()
        rv.addLayout(rh)
        split.addWidget(right)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 2)
        outer.addWidget(split, 1)

        # ---- Speichern / Zurücksetzen ----
        row = QHBoxLayout()
        b_save = QPushButton("Übernehmen && speichern")
        b_save.clicked.connect(self._speichern)
        b_reset = QPushButton("Zurücksetzen (Standardband)")
        b_reset.setProperty("class", "ghost")
        b_reset.clicked.connect(self._zuruecksetzen)
        row.addWidget(b_save)
        row.addWidget(b_reset)
        row.addStretch()
        outer.addLayout(row)

        self.cfg = load_ribbon_config(load_settings())
        self._katalog_laden()
        self._tree_check_laeuft = False     # itemChanged-Guard
        self._tree_check_states = {}       # Tabtitel -> Häkchen-Stand
        self._baum_reihenfolge = None      # Drag&Drop-Reihenfolge (Baum)
        self._tree_fuellen()
        self._baum_reihenfolge_geaendert() # Start-Reihenfolge merken
        self.tree_tabs.itemChanged.connect(self._tree_item_geaendert)
        s = load_settings()
        self.cb_automatik.setChecked(s.get('ribbon_automatik', True))
        self.cb_darstellung.setCurrentIndex(max(0, self.cb_darstellung.findData(s.get('ribbon_darstellung', 'symbole'))))
        self.cb_darstellung.setEnabled(not self.cb_automatik.isChecked())
        self.cb_hoehe.setCurrentIndex(max(
            0, self.cb_hoehe.findData(s.get("ribbon_hoehe", "normal"))))
        self.cb_redundanz.setChecked(s.get("ribbon_redundanz", True))
        self._letzte_gruppe = None          # Gruppenkopf-Reduktion
        self._liste_wird_geladen = False    # rowsInserted-Filter
        self._ersten_baum_knoten_waehlen()

    # ------------------------------------------------------------ Katalog
    def _katalog_laden(self):
        """Alle bekannten Aktionen (key -> Beschriftung) sammeln."""
        self.katalog = {}
        from ui.ribbon import _default_config
        for tab, entries in _default_config().items():
            for e in entries:
                self.katalog.setdefault(e["key"], e["label"])

    # -------------------------------------------------------- Modul-Baum
    def _auto_baender(self):
        """Auto-Vorbelegung {Körper-Titel: bool} aus dem AKTUELLEN
        Zustand ableiten. Mit aktiver Ribbon-Shell: echte Bandkörper
        ablesen (_std_baender_bestimmen). Beim App-Start existiert die
        Ribbon-Shell noch nicht (Start immer im Sidebar-Modus) - dann
        aus der Standard-Konfiguration ableiten: Titel MIT Einträgen
        = Band (Warenwirtschaft/Bestand …), alle anderen Tabs und
        Unterseiten (Dashboard, Kasse, Reports, Einstellungen, …)
        ohne.
        """
        if getattr(self.app.tabs, "body_stack", None) is not None:
            return _std_baender_bestimmen(self.app.tabs)
        std = _default_config()
        aus = {}
        # _baun_daten liefert (titel, subs, bandlos, anzeige) - die
        # Anzeige wird hier nicht gebraucht, deshalb mit Rest abfangen.
        for titel, subs, _bandlos, *_rest in self._baun_daten():
            aus[titel] = titel in std and bool(std[titel])
            for sub in subs:
                aus[sub] = sub in std and bool(std[sub])
        return aus

    def showEvent(self, event):
        """Editor sichtbar gemacht: Baum auffrischen - die Auto-
        Erkennung braucht die aktive Ribbon-Shell, die beim App-Start
        (Sidebar-Modus) noch nicht existiert. Gespeicherte Stände
        haben Vorrang, es gehen also keine Nutzer-Einstellungen
        verloren; nur die Tree-Anzeige wird aktualisiert."""
        super().showEvent(event)
        try:
            merker = self._aktueller_tab()
            self._tree_fuellen()
            self._baum_reihenfolge_geaendert()
            if merker:
                self._waehle_tab(merker)
        except RuntimeError:
            pass          # Shell gerade getauscht - nächster Show holt es

    def _baun_daten(self):
        """Baum-Struktur der Module: [(Haupttab, [Unterseiten], bandlos),
        ...] - Haupt-Tabs in Tab-Leisten-Reihenfolge, Unterseiten aus
        der Ribbon-Shell (defineSubPages); bandlose Module (kein
        Band-Eintrag in der Standard-Konfiguration) als deaktivierte
        Knoten (kein Bandinhalt konfigurierbar)."""
        standard = _default_config()
        aus = []
        try:
            for i in range(self.app.tabs.count()):
                titel = self.app.tabs.tabText(i).replace("&&", "&")
                # Anzeigename (Darf der Designer umbenennen) - der
                # Schlüssel `titel` bleibt für Band/Reihenfolge stabil.
                anzeige = (self.app.tabs.tabLabel(i).replace("&&", "&")
                           if hasattr(self.app.tabs, "tabLabel") else titel)
                page = self.app.tabs._pages[i]
                subs = []
                if page.get("sub"):
                    subs = [it["title"] for it in page["sub"]["items"]]
                bandlos = titel not in standard
                aus.append((titel, subs, bandlos, anzeige))
        except Exception:
            pass
        return aus

    def _tree_fuellen(self):
        """Ordner-Baum füllen: Ein Ordner je Haupt-Tab, Kinder je
        Unterseite. Jeder HAUPT-Tab-Knoten trägt ein HÄKCHEN = Tab
        bekommt ein MENÜBAND (Abwahl: Tab bleibt sichtbar, nur ohne
        Band - Sichtbarkeit steuern Rechte und Moduleinstellungen).
        Per Drag & Drop lässt sich die Modul-Reihenfolge ändern (wird
        beim Speichern als 'ribbon_reihenfolge' abgelegt und von der
        Shell übernommen).
        """
        from ui.shell import ICONS as _SICONS
        self.tree_tabs.blockSignals(True)
        try:
            self.tree_tabs.clear()
            self._tree_items = {}
            gespeichert = load_ribbon_baender(load_settings())
            # AUTO-Erkennung (kein Eintrag gespeichert): Der aktuelle
            # Zustand wird abgeleitet - Tabs, die real KEIN Band haben
            # (bandlose Module, KV-Band abgeschafft), starten UNANGEHAKT.
            standard = self._auto_baender()
            self._tree_check_states = {}
            for titel, subs, bandlos, anzeige in self._baun_daten():
                ordner = QTreeWidgetItem([anzeige])
                ordner.setIcon(
                    0, svg_icon(_SICONS.get(titel, _SICONS["_default"])))
                ordner.setData(0, Qt.UserRole, titel)
                # Häkchen je Haupt-Tab = Band ja/nein; gespeicherter
                # Stand hat Vorrang, sonst Auto-Erkennung; ALLE Haupt-
                # Tabs sind anwählbar (auch bandlose - dort ist die
                # Aktionsliste leer), damit nichts 'tot' wirkt.
                band = True
                self._tree_check_states[titel] = band
                ordner.setFlags(Qt.ItemIsEnabled
                                | Qt.ItemIsSelectable
                                | Qt.ItemIsDragEnabled)

                tip = []
                if bandlos and not subs:
                    tip.append("Standardmäßig ohne Band - hier lassen "
                               "sich trotzdem Aktionen hinzufügen; ohne "
                               "Inhalt bleibt das Band ausgeblendet")
                if not band:
                    tip.append("Ohne Häkchen: Der Tab bleibt sichtbar, "
                               "erhält aber kein Menüband.")
                if tip:
                    ordner.setToolTip(0, "\n".join(tip))
                self.tree_tabs.addTopLevelItem(ordner)
                self._tree_items[titel] = ordner
                # cfg-Eintrag sicherstellen, damit die Aktionsliste des
                # bandlosen Moduls leer aber editierbar ist (kein Sperren
                # mehr - Anforderung: 'Dashboard lässt sich nicht wählen')
                self.cfg.setdefault(titel, [])
                bandlos_kind = titel not in self.cfg
                for sub in subs:
                    kind = QTreeWidgetItem([sub])
                    kind.setData(0, Qt.UserRole, sub)
                    # Auch Unterseiten tragen ein Band-Häkchen (je Unter-
                    # seite eigenes Band ja/nein); gespeicherter Stand
                    # hat Vorrang, sonst Auto-Erkennung
                    sub_band = True
                    self._tree_check_states[sub] = sub_band
                    kind.setFlags(Qt.ItemIsEnabled
                                  | Qt.ItemIsSelectable)

                    if not sub_band:
                        kind.setToolTip(
                            0, "Ohne Häkchen: Die Unterseite bleibt "
                               "sichtbar, erhält aber kein Menüband.")
                    if sub not in self.cfg:
                        self.cfg.setdefault(sub, [])
                    ordner.addChild(kind)
                    self._tree_items[sub] = kind
                if bandlos_kind and not subs and titel in self.cfg:
                    pass      # sollte nicht vorkommen (cfg folgt Standard)
            # Gespeicherte Reihenfolge anwenden (falls vorhanden)
            reihenfolge = load_ribbon_reihenfolge(load_settings())
            if reihenfolge:
                pos = {t: i for i, t in enumerate(reihenfolge)}
                items = []
                while self.tree_tabs.topLevelItemCount():
                    knoten = self.tree_tabs.takeTopLevelItem(0)
                    items.append(
                        (pos.get(knoten.data(0, Qt.UserRole), 10 ** 6),
                         knoten))
                items.sort(key=lambda x: x[0])
                for _p, knoten in items:
                    self.tree_tabs.addTopLevelItem(knoten)
            self.tree_tabs.expandAll()
        finally:
            self.tree_tabs.blockSignals(False)

    def _baum_reihenfolge_geaendert(self):
        """Drag & Drop im Modul-Baum: Reihenfolge intern merken (wird
        beim Speichern als 'ribbon_reihenfolge' persistiert)."""
        self._baum_reihenfolge = [
            self.tree_tabs.topLevelItem(i).data(0, Qt.UserRole)
            for i in range(self.tree_tabs.topLevelItemCount())]

    def _ersten_baum_knoten_waehlen(self):
        """Ersten WÄHLBAREN Knoten im Baum anwählen (Default-Auswahl):
        Kriterium ist die Flag-Kombination Selectable+Enabled - bandlose
        Module ohne Unterseiten sind nicht anwählbar (haben aber ein
        Häkchen), ausgeblendete Tabs dagegen schon."""
        def _walk(item):
            f = item.flags()
            if (f & Qt.ItemIsSelectable) and (f & Qt.ItemIsEnabled) \
                    and item.data(0, Qt.UserRole) in self.cfg:
                return item
            for i in range(item.childCount()):
                r = _walk(item.child(i))
                if r:
                    return r
            return None
        for i in range(self.tree_tabs.topLevelItemCount()):
            r = _walk(self.tree_tabs.topLevelItem(i))
            if r:
                self.tree_tabs.setCurrentItem(r)
                return

    # -------------------------------------------------- Tab-Sichtbarkeit
    def _tabs_laden(self):
        """(Kompatibilitäts-Wrapper, z. B. für _zuruecksetzen) Die Tab-
        Checkliste ist jetzt als Häkchen direkt in der Modul-/Tab-Liste
        integriert - der Baum wird neu gefüllt."""
        merker = self._aktueller_tab()
        self._tree_fuellen()
        if merker:
            self._waehle_tab(merker)

    def _tabs_sichtbar(self):
        """Aktuelle Häkchen-Stände des Baums als vollständige
        {Körper-Titel: bool}-Zuordnung (Haupt-Tabs UND Unterseiten) -
        Semantik: True = bekommt ein MENÜBAND. Der Schlüssel bleibt
        'ribbon_tabs' (Bestandsdaten laufen ohne Migration weiter)."""
        out = {}

        def _sammel(it):
            titel = it.data(0, Qt.UserRole)
            if titel:
                out[titel] = True
            for j in range(it.childCount()):
                _sammel(it.child(j))

        for i in range(self.tree_tabs.topLevelItemCount()):
            _sammel(self.tree_tabs.topLevelItem(i))
        return out

    def _tree_item_geaendert(self, item, spalte):
        """Häkchen im Modul-Baum umgelegt (= Band ja/nein, für Haupt-
        tabs UND Unterseiten). Angewendet wird erst beim SPEICHERN.
        """
        if getattr(self, "_tree_check_laeuft", False) or spalte != 0:
            return
        titel = item.data(0, Qt.UserRole)
        if not titel:
            return
        self._tree_check_states[titel] = True

    # ------------------------------------------------------------ Listen
    def _waehle_tab(self, titel):
        """Tab/Unterseite im Modul-Baum anwählen (programmatisch)."""
        it = self._tree_items.get(titel)
        if it is not None and (it.flags() & Qt.ItemIsSelectable) \
                and (it.flags() & Qt.ItemIsEnabled):
            self.tree_tabs.setCurrentItem(it)

    def _tab_gewechselt(self):
        self._liste_laden()

    def _aktueller_tab(self):
        it = self.tree_tabs.currentItem()
        if it is None:
            return None
        f = it.flags()
        if not (f & Qt.ItemIsSelectable) or not (f & Qt.ItemIsEnabled):
            return None
        return it.data(0, Qt.UserRole) or None

    @staticmethod
    def _item_text(e):
        """Listentext eines Konfigurations-Eintrags (Aktion oder
        Trennstrich)."""
        if ist_sep(e):
            return "——— Trennstrich ———"
        return (f"{'[G] ' if e.get('size') == 'large' else '[K] '}"
                f"{e.get('label', e['key'])}   ·   {e['key']}")

    def _gruppe_von(self, e):
        """Gruppentitel eines Eintrags (Fallback wie im Band: Standard-
        Gruppe des Befehls bzw. 'Aktionen')."""
        return (e.get("group") or _HOME_GRUPPE.get(e.get("key"), "Aktionen"))

    def _kopfzeile(self, titel):
        """Nicht-interaktive Gruppenkopf-Zeile für die Liste (macht die
        GRUPPENGRENZEN - und damit die Standard-Trennstriche im Band -
        im Editor sichtbar). Kein UserRole -> wird beim Speichern
        herausgefiltert; nicht auswählbar (keine Runsen-Marker)."""
        it = QListWidgetItem(titel)
        it.setForeground(QColor("#8a8a8a"))
        f = QFont()
        f.setBold(True)
        f.setPointSizeF(max(7.0, f.pointSizeF() - 1.5))
        it.setFont(f)
        it.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        # Der Gruppenuntertitel ist auswählbar und per Doppelklick /
        # "Bearbeiten" umbenennbar; er bleibt selbst kein Aktionsdatensatz.
        it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        it.setToolTip("Doppelklick: Untertitel aller Aktionen dieser Gruppe bearbeiten")
        it.setBackground(QColor("#2a2a2a"))
        it.setSizeHint(QSize(0, 22))
        return it

    def _liste_laden(self):
        """Liste mit GRUPPENSTRUKTUR füllen: Kopfzeile je Gruppe, darunter
        ihre Aktionen (bzw. der Nutzer-Trennstrich). Zwischen zwei
        Kopfzeilen liegen die Grenzen, die im Band als Standard-
        Trennstrich erscheinen."""
        self._liste_wird_geladen = True
        try:
            self.lst.clear()
            tab = self._aktueller_tab()
            eintraege = self.cfg.get(tab, [])
            self._letzte_gruppe = None
            for e in eintraege:
                if ist_sep(e):
                    item = QListWidgetItem(self._item_text(e))
                    item.setForeground(QColor("#8a8a8a"))
                    item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                    item.setData(Qt.UserRole, {"key": SEP_KEY})
                    self.lst.addItem(item)
                    continue
                g = self._gruppe_von(e)
                if g != self._letzte_gruppe:
                    self.lst.addItem(self._kopfzeile(g))
                self._letzte_gruppe = g
                item = QListWidgetItem(self._item_text(e))
                item.setIcon(_icon_for(e.get("icon", "report")))
                item.setData(Qt.UserRole, dict(e))
                self.lst.addItem(item)
        finally:
            self._liste_wird_geladen = False

    def _trennstrich_hinzufuegen(self):
        """Trennstrich an der aktuellen Position einfügen. Innerhalb
        einer Gruppe teilt er sie (im Band: Trennlinie innerhalb des
        Gruppen-Kastens); an einer Gruppengrenze eingefügt markiert er
        die Grenze zusätzlich (im Band: sichtbarer Abstand neben dem
        Standard-Trennstrich). Die Kopfzeilen folgen live."""
        zeilen = self._items()
        row = self.lst.currentRow()
        # Einfügeposition: HINTER der markierten Zeile (bei Kopfzeile:
        # direkt dahinter = erstes Element dieser Gruppe; ohne Markierung:
        # ans Ende). Der Trennstrich gehört immer IN eine Gruppe, nie vor
        # die Liste.
        eintrag_row = len(zeilen) if row < 0 else row + 1

        def _aktion_bis(i):
            """Letzte Aktion bei Index < i (Köpfe/Trenner überspringen)."""
            for j in range(min(i, len(zeilen)) - 1, -1, -1):
                d = zeilen[j].data(Qt.UserRole)
                if d is not None and not ist_sep(d):
                    return d
            return None

        def _aktion_ab(i):
            """Erste Aktion bei Index >= i."""
            for j in range(max(0, i), len(zeilen)):
                d = zeilen[j].data(Qt.UserRole)
                if d is not None and not ist_sep(d):
                    return d
            return None

        davor = _aktion_bis(eintrag_row)
        danach = _aktion_ab(eintrag_row)
        item = QListWidgetItem(self._item_text({"key": SEP_KEY}))
        item.setForeground(QColor("#8a8a8a"))
        item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        item.setData(Qt.UserRole, {"key": SEP_KEY})
        if davor is not None and danach is not None \
                and self._gruppe_von(davor) == self._gruppe_von(danach):
            # SPLITT innerhalb einer Gruppe: zweite Hälfte bekommt einen
            # frischen Kopf ('Gruppe (2)'), damit die Teilung sofort
            # sichtbar ist (im Band: Trennlinie, nur EIN Label).
            self._interne_aenderung = True
            try:
                self.lst.insertItem(eintrag_row, item)
                self.lst.insertItem(eintrag_row + 1,
                                    self._kopfzeile(
                                        f"{self._gruppe_von(davor)} (2)"))
            finally:
                self._interne_aenderung = False
            self.lst.setCurrentItem(item)
            return
        self._interne_aenderung = True
        try:
            self.lst.insertItem(eintrag_row, item)
        finally:
            self._interne_aenderung = False
        self.lst.setCurrentItem(item)

    def _hinzufuegen(self):
        dlg = AktionDialog(self, self.katalog)
        if dlg.exec() != QDialog.Accepted:
            return
        e = dlg.result_eintrag()
        if any((it.data(Qt.UserRole) or {}).get("key") == e["key"]
               for it in self._items()
               if it.data(Qt.UserRole) and not ist_sep(it.data(Qt.UserRole))):
            QMessageBox.information(
                self, "Ribbon", "Diese Aktion ist in diesem Tab bereits "
                "vorhanden.")
            return
        # Gruppe vom aktuell gewählten Eintrag ERBEN (Neu hinzugefügte
        # Aktionen landen so in der gleichen Gruppe wie die Nachbar-
        # aktion - statt kopflos in 'Aktionen' zu rutschen). Kein Eintrag
        # gewählt: die letzte Aktion der Liste erbt.
        cur = self.lst.currentItem()
        cur_d = cur.data(Qt.UserRole) if cur else None
        # Der im Aktionsdialog bearbeitete Untertitel hat Vorrang.
        # Position: hinter dem gewählten Eintrag (bzw. ans Ende) - auch
        # Mitten in eine Gruppe hinein, nicht hinter die Kopfzeile.
        zeilen = self._items()
        row = self.lst.currentRow()
        if cur_d is not None and not ist_sep(cur_d) and 0 <= row < len(zeilen):
            eintrag_row = row + 1
        else:
            eintrag_row = len(zeilen)
        item = QListWidgetItem(
            _icon_for(e["icon"]),
            f"{'[G] ' if e['size'] == 'large' else '[K] '}{e['label']}"
            f"   ·   {e['key']}")
        item.setData(Qt.UserRole, e)
        self._interne_aenderung = True
        try:
            self.lst.insertItem(eintrag_row, item)
        finally:
            self._interne_aenderung = False
        self.lst.setCurrentItem(item)

    def _gruppe_bearbeiten(self, item):
        """Gruppentitel direkt auswählen und für alle ihre Aktionen ändern."""
        alt = item.text().strip()
        # Gruppentitel existieren als Kopfzeile ohne UserRole; nur Aktionen
        # BIS zum nächsten Gruppentitel gehören zu dieser Kopfzeile.
        start = self.lst.row(item)
        if start < 0:
            return
        positionen = []
        for idx in range(start + 1, self.lst.count()):
            eintrag = self.lst.item(idx)
            daten = eintrag.data(Qt.UserRole)
            if daten is None:
                break
            if isinstance(daten, dict) and not ist_sep(daten):
                positionen.append(idx)
        if not positionen:
            return
        name, ok = QInputDialog.getText(
            self, "Ribbon-Untertitel bearbeiten", "Untertitel / Gruppe:", text=alt)
        name = name.strip()
        if not ok or not name or name == alt:
            return
        for idx in positionen:
            eintrag = self.lst.item(idx)
            daten = dict(eintrag.data(Qt.UserRole))
            daten["group"] = name
            eintrag.setData(Qt.UserRole, daten)
        self._aktuelle_config()
        self._liste_laden()
        for idx in range(self.lst.count()):
            candidate = self.lst.item(idx)
            if candidate.data(Qt.UserRole) is None and candidate.text() == name:
                self.lst.setCurrentItem(candidate)
                break

    def _bearbeiten(self, item=None):
        item = item or self.lst.currentItem()
        if item is None:
            return
        e_alt = item.data(Qt.UserRole)
        if e_alt is None:
            # Eine Gruppen-Kopfzeile ist kein gespeicherter Aktionsdatensatz.
            # Zum Bearbeiten alle zugehörigen Aktionen gemeinsam umbenennen.
            self._gruppe_bearbeiten(item)
            return
        if ist_sep(e_alt):
            return
        dlg = AktionDialog(self, self.katalog, e_alt)
        if dlg.exec() != QDialog.Accepted:
            return
        e = dlg.result_eintrag()
        item.setIcon(_icon_for(e["icon"]))
        item.setText(self._item_text(e))
        item.setData(Qt.UserRole, e)
        self._aktuelle_config()
        self._liste_laden()

    def _entfernen(self):
        item = self.lst.currentItem()
        if item is None or item.data(Qt.UserRole) is None:
            return          # Kopfzeilen sind nicht entfernbar
        self.lst.takeItem(self.lst.row(item))

    def _items(self):
        return [self.lst.item(i) for i in range(self.lst.count())]

    def _nach_insert(self, *args):
        """rowsInserted-Filter: eigene Inserts (Liste laden, Trennstrich/
        Aktion einfügen) sind über _interne_aenderung markiert - nur
        UNMARKIERTE Inserts stammen aus einem echten Drag & Drop."""
        if not (self._interne_aenderung or self._liste_wird_geladen):
            QTimer.singleShot(0, self._nach_drop_konsolidieren)

    def _nach_drop_konsolidieren(self):
        """Nach Drag & Drop: Kopfzeilen aus der neuen Reihenfolge neu
        aufbauen (und die Item-Flags der verschobenen Einträge
        wiederherstellen)."""
        tab = self._aktueller_tab()
        if not tab:
            return
        self._aktuelle_config()          # Einträge (ohne Köpfe) sichern
        self._liste_laden()

    # ------------------------------------------------------------ Speichern
    def _aktuelle_config(self):
        """Config der Liste in self.cfg zurückschreiben (aktueller Tab).
        Kopfzeilen (kein UserRole-Dict) fliegen heraus - sie sind reine
        Anzeige-Struktur, keine Konfigurations-Einträge."""
        tab = self._aktueller_tab()
        if tab:
            self.cfg[tab] = [it.data(Qt.UserRole) for it in self._items()
                             if it.data(Qt.UserRole) is not None]

    def _speichern(self):
        self._aktuelle_config()
        s = load_settings()
        s["ribbon_config"] = self.cfg
        s["ribbon_redundanz"] = self.cb_redundanz.isChecked()
        s["ribbon_hoehe"] = self.cb_hoehe.currentData() or "normal"
        s['ribbon_automatik'] = self.cb_automatik.isChecked()
        s['ribbon_darstellung'] = self.cb_darstellung.currentData() or 'symbole'
        s["ribbon_tabs"] = self._tabs_sichtbar()      # = Band ja/nein
        # Reihenfolge nur persistieren, wenn der Nutzer sie im Baum
        # verändert hat (sonst alte Werte mit aktuellen Tabs auffrischen)
        self._baum_reihenfolge_geaendert()
        s["ribbon_reihenfolge"] = self._baum_reihenfolge
        save_settings(s)
        self.owner.settings.update(s)
        self.app._apply_ribbon_config()
        self.app._apply_ribbon_tabs()
        self._liste_laden()                 # Kopfzeilen neu (Splits/Grenzen)
        QMessageBox.information(
            self, "Ribbon",
            "Ribbon-Konfiguration gespeichert und angewendet.")

    def _zuruecksetzen(self):
        if QMessageBox.question(
                self, "Ribbon zurücksetzen",
                "Band-Konfiguration auf den Standard zurücksetzen?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No) != QMessageBox.Yes:
            return
        s = load_settings()
        s["ribbon_config"] = None
        s["ribbon_tabs"] = {}          # Bänder: alle Standard wieder
        s["ribbon_reihenfolge"] = []    # Tab-Reihenfolge: Standard wieder
        self._tree_check_states = {}   # Häkchen-Merker ebenfalls zurück
        save_settings(s)
        self.owner.settings.update(s)
        self.cfg = load_ribbon_config(s)
        self._liste_laden()
        self._tabs_laden()          # Baum (inkl. Häkchen) neu füllen
        self._ersten_baum_knoten_waehlen()
        self.app._apply_ribbon_config()
        self.app._apply_ribbon_tabs()
        QMessageBox.information(
            self, "Ribbon", "Standardband wiederhergestellt.")
