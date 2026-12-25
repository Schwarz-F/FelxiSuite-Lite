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
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
                               QCheckBox, QGroupBox, QPushButton, QComboBox,
                               QMessageBox, QListWidget, QListWidgetItem,
                               QInputDialog, QLineEdit, QSplitter,
                               QDialog, QDialogButtonBox, QFormLayout,
                               QTreeWidget, QTreeWidgetItem,
                               QAbstractItemView, QGridLayout)

# Importing settings eagerly resolves the local business data directory.
# Only the local editor may do that; server UI uses its injected provider.
def load_settings(*args, **kwargs):
    from settings import load_settings as fn
    return fn(*args, **kwargs)


def save_settings(*args, **kwargs):
    from settings import save_settings as fn
    return fn(*args, **kwargs)
from ui.shell import svg_icon
from ui.ribbon import (ICONS, SEP_KEY, ist_sep, _default_config,
                        load_ribbon_config, load_ribbon_reihenfolge,
                        _ICON_MAP, _HOME_GRUPPE, _KV_KOMPAKT_PREFIX)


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

    def __init__(self, parent, aktionen, eintrag=None, *, nur_kompakt=False):
        super().__init__(parent)
        self.setWindowTitle(
            "Aktion bearbeiten" if eintrag else "Aktion hinzufügen")
        self.setMinimumWidth(420)
        aktionen = dict(aktionen)
        if eintrag and eintrag.get("key"):
            aktionen.setdefault(eintrag["key"], eintrag.get("label") or eintrag["key"])
        self.aktionen = aktionen          # key -> Beschriftung (Katalog)
        self.eintrag = dict(eintrag) if eintrag else None
        self.nur_kompakt = nur_kompakt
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
        b_icon = self.b_icon_auswahl = QPushButton("auswählen …")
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
        if nur_kompakt:
            self.cb_size.hide()
            self.cb_size.setCurrentIndex(self.cb_size.findData("small"))
        else:
            form.addRow("Größe:", self.cb_size)
        self.cb_anzeigen = QCheckBox("Im Menüband anzeigen")
        self.cb_anzeigen.setChecked(not (eintrag or {}).get("hidden", False))
        if nur_kompakt:
            form.addRow(self.cb_anzeigen)
        else:
            self.cb_anzeigen.hide()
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
            self._befehl_gewaehlt()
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
        automatisch = key == "personal.management"
        tipp = "Beschriftung und Symbol wechseln automatisch mit dem Personalbereich." if automatisch else ""
        for feld in (self.e_label, self.e_icon, self.b_icon_vorschau, self.b_icon_auswahl):
            feld.setEnabled(not automatisch)
            feld.setToolTip(tipp)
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
                "size": "small" if self.nur_kompakt else (self.cb_size.currentData() or "large"),
                **({"hidden": not self.cb_anzeigen.isChecked()} if self.nur_kompakt else {}),
                "show_text": self.cb_text.currentData(),
                "group": self.e_group.text().strip() or _HOME_GRUPPE.get(key, "Aktionen"),
                "enabled_key": self._orig_attribut("enabled_key"),
                "sichtbar_key": self._orig_attribut("sichtbar_key"),
                "checked_key": self._orig_attribut("checked_key"),
                "menu_key": self._orig_attribut("menu_key")}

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
        ziel = self.itemAt(event.position().toPoint())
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

    def __init__(self, app, owner, *, preference_provider=None):
        super().__init__()
        self.preference_provider = preference_provider
        self.app = app
        self._listen_tab = None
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

        opt.addWidget(QLabel("Klassische Bandhöhe:"), 1, 0)
        self.cb_hoehe = QComboBox()
        self.cb_hoehe.addItem("Normal", "normal")
        self.cb_hoehe.addItem("Kompakt", "kompakt")
        self.cb_hoehe.setToolTip("Kompakt reduziert die Höhe und Button-Größe des Menübandes.")
        opt.addWidget(self.cb_hoehe, 1, 1)
        def optionen_aktualisieren():
            automatisch = self.cb_automatik.isChecked()
            self.cb_darstellung.setEnabled(not automatisch)
            self.cb_hoehe.setEnabled(automatisch or self.cb_darstellung.currentData() == "klassisch")
        self.cb_automatik.toggled.connect(optionen_aktualisieren)
        self.cb_darstellung.currentIndexChanged.connect(optionen_aktualisieren)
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
        lv.setContentsMargins(8, 8, 8, 8)
        lv.addWidget(QLabel("Bereiche und Unterseiten"))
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
        rv.setContentsMargins(8, 8, 8, 8)
        rv.addWidget(QLabel("Befehle im gewählten Bereich"))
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
        self.b_add = b_add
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
        self.b_sep = b_sep
        rh.addWidget(b_sep)
        rh.addWidget(b_edit)
        rh.addWidget(b_del)
        rh.addStretch()
        rv.addLayout(rh)
        split.addWidget(right)
        from ui.stammdaten_splitview import splitter_absichern
        splitter_absichern(split, minimum=150)
        self.tree_tabs.setProperty("joinedPane", "left")
        self.lst.setProperty("joinedPane", "left")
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

        self.cfg = self._config_laden()
        self._katalog_laden()
        self._baum_reihenfolge = None      # Drag&Drop-Reihenfolge (Baum)
        self._tree_fuellen()
        self._baum_reihenfolge_geaendert() # Start-Reihenfolge merken
        s = self._settings_laden()
        self.cb_automatik.setChecked(s.get('ribbon_automatik', True))
        self.cb_darstellung.setCurrentIndex(max(0, self.cb_darstellung.findData(s.get('ribbon_darstellung', 'symbole'))))
        optionen_aktualisieren()
        self.cb_hoehe.setCurrentIndex(max(
            0, self.cb_hoehe.findData(s.get("ribbon_hoehe", "normal"))))
        self._letzte_gruppe = None          # Gruppenkopf-Reduktion
        self._liste_wird_geladen = False    # rowsInserted-Filter
        self._ersten_baum_knoten_waehlen()

    # ------------------------------------------------------------ Katalog
    def _katalog_laden(self):
        """Alle bekannten Aktionen (key -> Beschriftung) sammeln."""
        self.katalog = {}
        defaults = self.preference_provider.default_config() if self.preference_provider is not None else _default_config()
        for tab, entries in defaults.items():
            for e in entries:
                if not ist_sep(e):
                    self.katalog.setdefault(e["key"], e["label"])

    # -------------------------------------------------------- Modul-Baum
    def showEvent(self, event):
        """Editor sichtbar gemacht: Baum auffrischen - die Auto-
        Erkennung braucht die aktive Ribbon-Shell, die beim App-Start
        (Sidebar-Modus) noch nicht existiert. Gespeicherte Stände
        haben Vorrang, es gehen also keine Nutzer-Einstellungen
        verloren; nur die Tree-Anzeige wird aktualisiert."""
        super().showEvent(event)
        try:
            merker = self._aktueller_tab()
            self._aktuelle_config()
            self._tree_fuellen()
            self._baum_reihenfolge_geaendert()
            if merker in self._tree_items:
                self._waehle_tab(merker)
            else:
                self._ersten_baum_knoten_waehlen()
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
                if (self.preference_provider is not None and titel == "Kommunikation"
                        and self.preference_provider.catalog_for_page("Kommunikation: Mailclient")):
                    subs.append("Kommunikation: Mailclient")
                bandlos = titel not in standard
                aus.append((titel, subs, bandlos, anzeige))
        except Exception:
            pass
        return aus

    def _tree_fuellen(self):
        """Hauptbereiche und Unterseiten der aktuellen Shell abbilden."""
        from ui.shell import ICONS as _SICONS
        from ui.kv_ribbon import kassenverwaltung_abschnitt
        self.tree_tabs.blockSignals(True)
        try:
            self.tree_tabs.clear()
            self._tree_items = {}
            for titel, subs, _bandlos, anzeige in self._baun_daten():
                ordner = QTreeWidgetItem([anzeige])
                ordner.setIcon(0, svg_icon(_SICONS.get(titel, _SICONS["_default"])))
                ordner.setData(0, Qt.UserRole, titel)
                flags = Qt.ItemIsEnabled | Qt.ItemIsDragEnabled
                if titel != "Kassenverwaltung":
                    flags |= Qt.ItemIsSelectable
                ordner.setFlags(flags)
                self.tree_tabs.addTopLevelItem(ordner)
                self._tree_items[titel] = ordner
                for sub in subs:
                    kind = QTreeWidgetItem([sub])
                    schluessel = (kassenverwaltung_abschnitt(sub) or _KV_KOMPAKT_PREFIX + sub
                                  if titel == "Kassenverwaltung" else sub)
                    kind.setData(0, Qt.UserRole, schluessel)
                    kind.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                    ordner.addChild(kind)
                    self._tree_items[schluessel] = kind
            # Gespeicherte Reihenfolge anwenden (falls vorhanden)
            reihenfolge = self._baum_reihenfolge or load_ribbon_reihenfolge(self._settings_laden())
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
        if self.tree_tabs.topLevelItemCount():
            self.tree_tabs.setCurrentItem(self.tree_tabs.topLevelItem(0))

    # -------------------------------------------------- Tab-Sichtbarkeit
    def _tabs_laden(self):
        """(Kompatibilitäts-Wrapper, z. B. für _zuruecksetzen) Die Tab-
        Checkliste ist jetzt als Häkchen direkt in der Modul-/Tab-Liste
        integriert - der Baum wird neu gefüllt."""
        merker = self._aktueller_tab()
        self._tree_fuellen()
        if merker:
            self._waehle_tab(merker)

    # ------------------------------------------------------------ Listen
    def _waehle_tab(self, titel):
        """Tab/Unterseite im Modul-Baum anwählen (programmatisch)."""
        it = self._tree_items.get(titel)
        if it is not None and (it.flags() & Qt.ItemIsSelectable) \
                and (it.flags() & Qt.ItemIsEnabled):
            self.tree_tabs.setCurrentItem(it)

    def _tab_gewechselt(self):
        self._aktuelle_config()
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
                f"{'[Ausgeblendet] ' if e.get('hidden') else ''}{e.get('label', e['key'])}   ·   {e['key']}")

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
            self._listen_tab = tab
            eintraege = self.cfg.get(tab, [])
            if self.preference_provider is not None:
                available = bool(self.preference_provider.catalog_for_page(tab or ''))
                self.b_add.setEnabled(available)
                self.b_add.setToolTip('' if available else 'Keine registrierten Befehle in diesem Bereich.')
                self.b_sep.setEnabled(bool(eintraege))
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
                if not callable(getattr(self.app, "_ribbon_aktionen", {}).get(e["key"])):
                    item.setToolTip("Zurzeit nicht verfügbar (Modul, Berechtigung oder Kontext). "
                                    "Der gespeicherte Befehl bleibt erhalten.")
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

    def _aktionsdialog(self, eintrag=None):
        tab = self._aktueller_tab() or ''
        kompakt = tab.startswith(_KV_KOMPAKT_PREFIX)
        if self.preference_provider is not None:
            katalog = self.preference_provider.catalog_for_page(tab)
        else:
            katalog = ({e["key"]: e["label"] for e in _default_config().get(tab, [])}
                       if kompakt else self.katalog)
        dlg = AktionDialog(self, katalog, eintrag, nur_kompakt=kompakt)
        if self.preference_provider is not None and (eintrag or {}).get('key') in self.preference_provider.REQUIRED:
            dlg.cb_befehl.setEnabled(False)
            dlg.cb_befehl.setToolTip('Dieser Befehl muss für offene Serveränderungen erreichbar bleiben.')
        return dlg

    def _hinzufuegen(self):
        if self.preference_provider is not None and not self.preference_provider.catalog_for_page(self._aktueller_tab() or ''):
            return
        dlg = self._aktionsdialog()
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
        dlg = self._aktionsdialog(e_alt)
        if dlg.exec() != QDialog.Accepted:
            return
        e = dlg.result_eintrag()
        if e["key"] != e_alt["key"] and any(
                (anderes.data(Qt.UserRole) or {}).get("key") == e["key"]
                for anderes in self._items() if anderes is not item):
            QMessageBox.information(self, "Ribbon", "Dieser Befehl ist im Bereich bereits vorhanden.")
            return
        item.setIcon(_icon_for(e["icon"]))
        item.setText(self._item_text(e))
        item.setData(Qt.UserRole, e)
        self._aktuelle_config()
        self._liste_laden()

    def _entfernen(self):
        item = self.lst.currentItem()
        if item is None or item.data(Qt.UserRole) is None:
            return          # Kopfzeilen sind nicht entfernbar
        if self.preference_provider is not None and item.data(Qt.UserRole).get('key') in self.preference_provider.REQUIRED:
            QMessageBox.information(self, 'Ribbon', 'Dieser Befehl muss für offene Serveränderungen erreichbar bleiben.')
            return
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
        tab = self._listen_tab
        if tab:
            self.cfg[tab] = [it.data(Qt.UserRole) for it in self._items()
                             if it.data(Qt.UserRole) is not None]

    def _settings_laden(self):
        return self.preference_provider.load() if self.preference_provider is not None else load_settings(include_secrets=False)

    def _config_laden(self):
        return self.preference_provider.config() if self.preference_provider is not None else load_ribbon_config(self._settings_laden())

    def _settings_speichern(self, data):
        if self.preference_provider is not None:
            try:
                self.preference_provider.save(data)
            except (ValueError, RuntimeError, PermissionError) as exc:
                QMessageBox.warning(self, "Ribbon", str(exc))
                return False
        else:
            save_settings(data)
            self.owner.settings.update(data)
        return True

    def sync_presentation(self):
        """Nativer Ribbon-Pfeil aktualisiert nur seine beiden Auswahlfelder."""
        if self.preference_provider is None:
            return
        data = self._settings_laden()
        self.cb_automatik.setChecked(data.get('ribbon_automatik', True))
        self.cb_darstellung.setCurrentIndex(max(0,self.cb_darstellung.findData(data.get('ribbon_darstellung','symbole'))))

    def reload_preferences(self):
        """Neuen Serverscope laden; kein alter Editorinhalt bleibt erhalten."""
        self._listen_tab = None
        self._baum_reihenfolge = None
        self.cfg = self._config_laden()
        data = self._settings_laden()
        self._katalog_laden()
        self._tree_fuellen()
        self._baum_reihenfolge_geaendert()
        self.cb_automatik.setChecked(data.get('ribbon_automatik', True))
        self.cb_darstellung.setCurrentIndex(max(0,self.cb_darstellung.findData(data.get('ribbon_darstellung','symbole'))))
        self.cb_hoehe.setCurrentIndex(max(0,self.cb_hoehe.findData(data.get('ribbon_hoehe','normal'))))
        self._ersten_baum_knoten_waehlen()

    def _speichern(self):
        self._aktuelle_config()
        s = self._settings_laden()
        s["ribbon_config"] = self.cfg
        s["ribbon_hoehe"] = self.cb_hoehe.currentData() or "normal"
        s['ribbon_automatik'] = self.cb_automatik.isChecked()
        s['ribbon_darstellung'] = self.cb_darstellung.currentData() or 'symbole'
        s["ribbon_config_explizit"] = True
        s["ribbon_shortcuts_layout_editiert"] = True
        s["ribbon_abschluss_druck_layout_editiert"] = True
        s["ribbon_abschluss_druck_layout_v2"] = True
        # Reihenfolge nur persistieren, wenn der Nutzer sie im Baum
        # verändert hat (sonst alte Werte mit aktuellen Tabs auffrischen)
        self._baum_reihenfolge_geaendert()
        s["ribbon_reihenfolge"] = self._baum_reihenfolge
        s["ribbon_kommunikation_position_v2"] = True
        if not self._settings_speichern(s):
            return
        self.app._apply_ribbon_config()
        self.app._apply_ribbon_tabs()
        if self.preference_provider is not None:
            self.cfg = self._config_laden()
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
        s = self._settings_laden()
        s["ribbon_config"] = None
        s.pop("ribbon_config_explizit", None)
        self._listen_tab = None
        self._baum_reihenfolge = None
        s["ribbon_tabs"] = {}          # Bänder: alle Standard wieder
        s["ribbon_reihenfolge"] = []    # Tab-Reihenfolge: Standard wieder
        if not self._settings_speichern(s):
            return
        self.cfg = self._config_laden()
        self._liste_laden()
        self._tabs_laden()          # Baum (inkl. Häkchen) neu füllen
        self._ersten_baum_knoten_waehlen()
        self.app._apply_ribbon_config()
        self.app._apply_ribbon_tabs()
        QMessageBox.information(
            self, "Ribbon", "Standardband wiederhergestellt.")
