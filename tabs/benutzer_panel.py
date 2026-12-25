"""Untertab 'Benutzer & Rechte' der Einstellungen: Personal anlegen,
Gruppen + Rechte definieren, AD-Gruppen-Mapping, LDAP-Konfiguration."""
from PySide6.QtCore import Qt, QSignalBlocker, QSize
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
                               QLabel, QLineEdit, QPushButton, QCheckBox,
                               QGroupBox, QListWidget, QListWidgetItem,
                               QComboBox, QTreeWidget, QTreeWidgetItem,
                               QHeaderView, QMessageBox, QInputDialog,
                               QTabWidget, QAbstractItemView)
from core.auth import (PERMISSIONS, RECHTE_KATEGORIEN, load_benutzer,
                       save_benutzer, load_gruppen_cfg, save_gruppen_cfg,
                       load_ldap_cfg, save_ldap_cfg, _hash_pw)
from ui.sizing import editable_columns


class BenutzerRechtePanel(QWidget):
    def __init__(self, app, *, data_source=None):
        super().__init__()
        self.app = app
        self._geladen = None
        self._data_source = data_source
        self._server_source = data_source is not None
        v = QVBoxLayout(self)
        if not self._server_source and not self._darf_verwalten():
            v.addWidget(QLabel("Keine Berechtigung für Benutzer und Rechte."))
            return
        self.sub = QTabWidget()
        v.addWidget(self.sub)
        self.sub.addTab(self._build_benutzer(), "Benutzer")
        if not self._server_source:
            self.sub.addTab(self._build_gruppen(), "Gruppen && Rechte")
            self.sub.addTab(self._build_ldap(), "LDAP / Active Directory")
        self.refresh()

    def _darf_verwalten(self):
        if self._server_source:
            return False  # Keine lokale oder zentrale Mutation verfügbar.
        session = getattr(self.app, "session", None)
        if session is None:
            return True  # isolierte interne Start-/Testpfade
        darf = getattr(session, "darf", None)
        return bool(callable(darf) and darf("akt_benutzer_verwalten"))

    # -------------------------------------------------- Benutzer
    def _build_benutzer(self):
        w = QWidget(); lay = QVBoxLayout(w)
        gb = QGroupBox("Benutzer" if self._server_source else "Benutzer anlegen / bearbeiten")
        self._user_form_group = gb
        form = QFormLayout(gb)
        self.e_login = QLineEdit()
        self.e_name = QLineEdit()
        self.e_pw = QLineEdit(); self.e_pw.setEchoMode(QLineEdit.Password)
        self.e_pw.setPlaceholderText("leer lassen = unverändert")
        self.cb_aktiv = QCheckBox("Aktiv"); self.cb_aktiv.setChecked(True)
        self.gruppen_liste = QListWidget()
        self.gruppen_liste.setFixedHeight(110)
        form.addRow("Login:", self.e_login)
        form.addRow("Anzeigename:", self.e_name)
        if not self._server_source:
            form.addRow("Passwort:", self.e_pw)
        else:
            self.e_pw.setParent(gb)
            self.e_pw.hide()
        form.addRow("", self.cb_aktiv)
        form.addRow("Serverrolle:" if self._server_source else "Gruppen:", self.gruppen_liste)
        row = QHBoxLayout()
        for t, slot, cls in (("Speichern", self._save_user, None),
                             ("Neu", self._clear_user, "secondary"),
                             ("Löschen", self._del_user, "danger")):
            b = QPushButton(t)
            if cls: b.setProperty("class", cls)
            b.clicked.connect(slot)
            row.addWidget(b)
            if self._server_source:
                b.hide()
                b.setEnabled(False)
        row.addStretch()
        form.addRow("", row)
        lay.addWidget(gb)
        self.user_tree = QTreeWidget()
        self.user_tree.setColumnCount(4)
        self.user_tree.setHeaderLabels(["Login", "Name", "Serverrolle" if self._server_source else "Gruppen", "Aktiv"])
        editable_columns(self.user_tree)
        self.user_tree.itemDoubleClicked.connect(lambda *_: self._load_user())
        if self._server_source:
            self.e_login.setReadOnly(True)
            self.e_name.setReadOnly(True)
            self.e_pw.setReadOnly(True)
            self.cb_aktiv.setEnabled(False)
            self.gruppen_liste.setSelectionMode(QListWidget.NoSelection)
            self.user_tree.itemSelectionChanged.connect(self._load_user)
        lay.addWidget(self.user_tree, 1)
        return w

    def _clear_user(self):
        self._geladen = None
        self.e_login.clear(); self.e_name.clear(); self.e_pw.clear()
        self.cb_aktiv.setChecked(not self._server_source)
        if self._server_source:
            self.gruppen_liste.clear()
            return
        for i in range(self.gruppen_liste.count()):
            self.gruppen_liste.item(i).setCheckState(Qt.Unchecked)

    def _save_user(self):
        if not self._darf_verwalten():
            return
        login = self.e_login.text().strip()
        if not login:
            return QMessageBox.information(self, "Benutzer", "Login angeben.")
        if login.casefold() == "admin" and not self.cb_aktiv.isChecked():
            return QMessageBox.warning(self, "Benutzer", "Der eingebaute Administrator kann nicht deaktiviert werden.")
        gruppen = [self.gruppen_liste.item(i).text()
                   for i in range(self.gruppen_liste.count())
                   if self.gruppen_liste.item(i).checkState() == Qt.Checked]
        from core import storage
        with storage.transaction():
            benutzer = load_benutzer()
            treffer = [b for b in benutzer if str(b.get("login") or "").casefold() == login.casefold()]
            if len(treffer) > 1 or (treffer and treffer[0].get("login") != login):
                return QMessageBox.warning(self, "Benutzer", "Dieser Login existiert bereits oder ist nicht eindeutig.")
            alt = treffer[0] if treffer else None
            if alt:
                if not self._geladen or self._geladen.get("login") != login:
                    return QMessageBox.warning(self, "Benutzer", "Dieser Login ist bereits vergeben. Zum Bearbeiten den Benutzer auswählen.")
                if alt != self._geladen:
                    return QMessageBox.warning(self, "Benutzer", "Benutzer wurde zwischenzeitlich geändert. Bitte neu laden.")
                alt.update({"name": self.e_name.text().strip(),
                            "aktiv": self.cb_aktiv.isChecked(),
                            "gruppen": gruppen})
                if self.e_pw.text():
                    alt["salt"], alt["hash"] = _hash_pw(self.e_pw.text())
                    alt["passwortwechsel_erforderlich"] = False
                    alt.pop("pin_salt", None)
                    alt.pop("pin_hash", None)
            else:
                if self._geladen is not None:
                    return QMessageBox.warning(self, "Benutzer", "Der geladene Benutzer existiert nicht mehr oder der Login wurde geändert. Bitte 'Neu' wählen.")
                if not self.e_pw.text():
                    return QMessageBox.information(self, "Benutzer",
                                                   "Passwort für neuen Benutzer angeben.")
                salt, h = _hash_pw(self.e_pw.text())
                benutzer.append({"login": login,
                                 "name": self.e_name.text().strip() or login,
                                 "salt": salt, "hash": h,
                                 "aktiv": self.cb_aktiv.isChecked(),
                                 "gruppen": gruppen, "quelle": "lokal"})
            save_benutzer(benutzer)
            from copy import deepcopy
            self._geladen = deepcopy(next(b for b in benutzer if b.get("login")==login))
        self.e_pw.clear()
        self.refresh()

    def _load_user(self):
        if self._server_source:
            self._clear_user()
            sel = self.user_tree.selectedItems()
            if not sel or not self._data_source.authorized:
                return
            ident = sel[0].data(0, Qt.UserRole)
            row = next((u for u in self._data_source.users() if u["id"] == ident), None)
            if row is not None:
                self._geladen = row
                self.e_login.setText(row["username"])
                self.e_name.setText(row["display_name"])
                self.cb_aktiv.setChecked(row["enabled"])
                self.gruppen_liste.addItem(row["role"])
            return
        if not self._darf_verwalten():
            return
        sel = self.user_tree.selectedItems()
        if not sel: return
        treffer = [b for b in load_benutzer() if b.get("login")==sel[0].text(0)]
        if len(treffer) != 1:
            return
        u = treffer[0]
        from copy import deepcopy
        self._geladen = deepcopy(u)
        self.e_pw.clear()
        self.e_login.setText(u["login"])
        self.e_name.setText(u.get("name", ""))
        self.cb_aktiv.setChecked(bool(u.get("aktiv")))
        for i in range(self.gruppen_liste.count()):
            it = self.gruppen_liste.item(i)
            it.setCheckState(Qt.Checked if it.text() in u.get("gruppen", [])
                             else Qt.Unchecked)

    def _del_user(self):
        if not self._darf_verwalten():
            return
        login = self.e_login.text().strip()
        if login.casefold() == "admin":
            return QMessageBox.warning(self, "Benutzer",
                                       "'admin' kann nicht gelöscht werden.")
        if not login:
            return
        vorher = [b for b in load_benutzer()
                  if str(b.get("login") or "").casefold() == login.casefold()]
        if len(vorher) != 1 or vorher[0].get("login") != login:
            return QMessageBox.warning(self, "Benutzer", "Benutzer nicht eindeutig vorhanden.")
        if QMessageBox.question(self, "Löschen", f"Benutzer '{login}' löschen?") != QMessageBox.Yes:
            return
        if not self._darf_verwalten():
            return
        from core import storage, auth
        with storage.transaction():
            jetzt = [b for b in load_benutzer()
                     if str(b.get("login") or "").casefold() == login.casefold()]
            if jetzt != vorher:
                return QMessageBox.warning(self, "Benutzer", "Benutzer wurde zwischenzeitlich geändert.")
            # Auch den Mitarbeiter-Spiegel lösen. Ein neu angelegtes
            # gleichnamiges Konto darf nicht das alte Portal erben.
            auth.zuordnung_setzen(login, "")
            save_benutzer([b for b in load_benutzer() if b["login"] != login])
        self._clear_user()
        self.refresh()

    # -------------------------------------------------- Gruppen & Rechte
    def _build_gruppen(self):
        """Gruppen & Rechte im Ribbon-Editor-Stil: Links Gruppen, rechts
        ein KATEGORIE-BAUM mit Häkchen (Tabs → Aufträge → …). Kategorien-
        ordner sind reine Anzeige (kein UserRole), Häkchen setzen nur
        Blätter; beim Speichern werden Ordner herausgefiltert."""
        w = QWidget(); h = QHBoxLayout(w)
        from ui.tabellen_seitenlayout import tabellen_seitenrand
        tabellen_seitenrand(h)
        h.setSpacing(12)
        left = QVBoxLayout(); left.setSpacing(8)
        row = QHBoxLayout()
        row.addWidget(QLabel("Gruppen"))
        row.addStretch()
        from ui.shell import svg_icon, ICON_AKZENT
        from ui.ribbon import ICONS
        from ui.kit import TEXT
        def aktion(label, symbol, slot, gefahr=False):
            button = QPushButton()
            button.setProperty("class", "danger" if gefahr else "secondary")
            button.setFixedSize(32, 30)
            button.setIcon(svg_icon(ICONS[symbol], ICON_AKZENT.get(symbol, TEXT), 17))
            button.setIconSize(QSize(17, 17))
            button.setToolTip(label); button.setAccessibleName(label)
            button.clicked.connect(slot)
            row.addWidget(button)
            return button
        self.b_gruppe_neu = aktion("Neue Gruppe", "plus", self._neue_gruppe)
        self.b_gruppe_loeschen = aktion("Gruppe löschen", "trash", self._del_gruppe, gefahr=True)
        self.b_gruppe_loeschen.setEnabled(False)
        left.addLayout(row)
        # Die gleiche QTreeWidget-Oberfläche wie bei den Stammdaten:
        # Standard-Theme/AeroUI, abgerundeter Rahmen, dichte moderne Zeilen.
        self.grp_liste = QTreeWidget()
        self.grp_liste.setAccessibleName("Gruppen")
        self.grp_liste.setColumnCount(1)
        self.grp_liste.setHeaderHidden(True)
        self.grp_liste.setRootIsDecorated(False)
        self.grp_liste.setIndentation(0)
        self.grp_liste.setItemsExpandable(False)
        self.grp_liste.setAlternatingRowColors(True)
        self.grp_liste.setSelectionMode(QAbstractItemView.SingleSelection)
        self.grp_liste.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.grp_liste.setUniformRowHeights(True)
        self.grp_liste.header().setSectionResizeMode(QHeaderView.Stretch)
        self.grp_liste.itemSelectionChanged.connect(self._gruppen_auswahl)
        left.addWidget(self.grp_liste, 1)
        h.addLayout(left, 1)
        right = QVBoxLayout(); right.setSpacing(8)
        right.addWidget(QLabel(
            "Rechte der Gruppe (Häkchen = erlaubt, nach Bereichen "
            "sortiert):"))
        self.rechte_baum = QTreeWidget()
        self.rechte_baum.setHeaderHidden(True)
        self.rechte_baum.itemChanged.connect(self._rechte_knoten_geaendert)
        right.addWidget(self.rechte_baum, 1)
        arow = QHBoxLayout()
        arow.addWidget(QLabel("AD-Gruppe (CN):"))
        self.e_ad_gruppe = QLineEdit()
        self.e_ad_gruppe.setPlaceholderText("z. B. APP-Buchhaltung – leer = kein Mapping")
        arow.addWidget(self.e_ad_gruppe, 1)
        right.addLayout(arow)
        self.b_gruppe_speichern = QPushButton("Gruppe speichern")
        self.b_gruppe_speichern.clicked.connect(self._save_gruppe)
        right.addWidget(self.b_gruppe_speichern)
        h.addLayout(right, 2)
        self._rechte_baum_fuellen()
        return w

    def _rechte_baum_fuellen(self, rechte=None):
        """Kategorie-Baum füllen: Ordner je Modul, Blatt je Recht
        (Häkchen = erlaubt). Ordner tragen ein TRI-STATE-Häkchen: Klick
        gibt/entzieht ALLE Rechte des Moduls auf einmal (Anforderung:
        'Rechte für ganze Tabs per einem Klick')."""
        rechte = set(rechte or ())
        self.rechte_baum.blockSignals(True)
        try:
            self.rechte_baum.clear()
            self._rechte_items = {}      # Key -> Blatt-Item
            self._kategorie_items = []   # Ordner (tri-state)
            label_map = dict(PERMISSIONS)
            for kategorie, keys in RECHTE_KATEGORIEN:
                ordner = QTreeWidgetItem([kategorie])
                ordner.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
                ordner.setData(0, Qt.UserRole, "__kategorie__")
                f = ordner.font(0); f.setBold(True)
                ordner.setFont(0, f)
                self.rechte_baum.addTopLevelItem(ordner)
                self._kategorie_items.append((ordner, keys))
                for key in keys:
                    blatt = QTreeWidgetItem([label_map.get(key, key)])
                    blatt.setData(0, Qt.UserRole, key)
                    blatt.setFlags(Qt.ItemIsEnabled
                                   | Qt.ItemIsUserCheckable)
                    blatt.setCheckState(
                        0, Qt.Checked if key in rechte else Qt.Unchecked)
                    blatt.setToolTip(0, key)
                    ordner.addChild(blatt)
                    self._rechte_items[key] = blatt
            self._kategorie_states_aktualisieren()
            self.rechte_baum.expandAll()
        finally:
            self.rechte_baum.blockSignals(False)

    def _kategorie_states_aktualisieren(self):
        """Ordner-Häkchen aus den Blättern ableiten (voll/partial/leer)."""
        for ordner, keys in self._kategorie_items:
            geprüft = sum(1 for k in keys
                          if self._rechte_items[k].checkState(0)
                          == Qt.Checked)
            if geprüft == 0:
                ordner.setCheckState(0, Qt.Unchecked)
            elif geprüft == len(keys):
                ordner.setCheckState(0, Qt.Checked)
            else:
                ordner.setCheckState(0, Qt.PartiallyChecked)

    def _rechte_knoten_geaendert(self, item, spalte):
        """Häkchen im Rechte-Baum: Blatt = einzelnes Recht; ORDNER =
        alle Rechte des Moduls auf einmal umschalten. Qt liefert hier
        den Zustand NACH dem Klick-Toggle (Unchecked->Checked usw.):
        Checked = alle AN, Unchecked = alle AUS. PartiallyChecked kommt
        nur programmatisch vor (Anzeige-Refresh) und wird ignoriert."""
        if getattr(self, "_rechte_baum_laeuft", False) or spalte != 0:
            return
        if item.data(0, Qt.UserRole) != "__kategorie__":
            self._kategorie_states_aktualisieren()
            return
        state = item.checkState(0)
        if state == Qt.PartiallyChecked:
            return          # reiner Anzeige-Stand, kein Klick
        ziel = Qt.Checked if state == Qt.Checked else Qt.Unchecked
        keys = next(keys for ordner, keys in self._kategorie_items
                    if ordner is item)
        self._rechte_baum_laeuft = True
        try:
            for k in keys:
                self._rechte_items[k].setCheckState(0, ziel)
            item.setCheckState(0, ziel)
        finally:
            self._rechte_baum_laeuft = False

    def _neue_gruppe(self):
        if not self._darf_verwalten():
            return
        name, ok = QInputDialog.getText(self, "Neue Gruppe", "Name:")
        if ok and name.strip() and self._darf_verwalten():
            from core import storage
            with storage.transaction():
                g = load_gruppen_cfg()
                if any(n.casefold() == name.strip().casefold() for n in g):
                    return QMessageBox.warning(self, "Gruppe", "Dieser Gruppenname existiert bereits.")
                g[name.strip()] = {"rechte": [], "ad_gruppe": ""}
                save_gruppen_cfg(g)
            self.refresh(gruppenwahl=name.strip())

    def _gruppenname(self):
        gewaehlte = self.grp_liste.selectedItems()
        return gewaehlte[0].text(0) if len(gewaehlte) == 1 else ""

    def _gruppen_auswahl(self):
        name = self._gruppenname()
        erlaubt = self._darf_verwalten()
        self.b_gruppe_neu.setEnabled(erlaubt)
        self.b_gruppe_loeschen.setEnabled(erlaubt and bool(name) and name.casefold() != "administratoren")
        self.b_gruppe_speichern.setEnabled(erlaubt and bool(name))
        self.rechte_baum.setEnabled(erlaubt and bool(name))
        self.e_ad_gruppe.setEnabled(erlaubt and bool(name))
        if erlaubt:
            self._load_gruppe(name)

    def _del_gruppe(self):
        if not self._darf_verwalten():
            return
        name = self._gruppenname()
        if name.casefold() == "administratoren":
            return QMessageBox.warning(self, "Gruppe",
                                       "'Administratoren' bleibt erhalten.")
        if name and QMessageBox.question(self, "Löschen",
                                         f"Gruppe '{name}' löschen?") == QMessageBox.Yes:
            if not self._darf_verwalten():
                return
            from core import storage
            with storage.transaction():
                g = load_gruppen_cfg(); g.pop(name, None)
                save_gruppen_cfg(g)
            self.refresh()

    def _load_gruppe(self, name):
        if not self._darf_verwalten():
            return
        g = load_gruppen_cfg().get(name, {})
        self._rechte_baum_fuellen(g.get("rechte", []))
        self.e_ad_gruppe.setText(g.get("ad_gruppe", ""))

    def _save_gruppe(self):
        if not self._darf_verwalten():
            return
        name = self._gruppenname()
        if not name: return
        from core import storage
        with storage.transaction():
            g = load_gruppen_cfg()
            if name not in g:
                return QMessageBox.warning(self, "Gruppe", "Die Gruppe existiert nicht mehr.")
            g[name] = {
                "rechte": [self._rechte_items[k].data(0, Qt.UserRole)
                           for k in self._rechte_items
                           if self._rechte_items[k].checkState(0)
                           == Qt.Checked],
                "ad_gruppe": self.e_ad_gruppe.text().strip()}
            save_gruppen_cfg(g)
        QMessageBox.information(self, "Gruppe", "Gespeichert – gilt ab "
                                                "nächster Anmeldung.")

    # -------------------------------------------------- LDAP
    def _build_ldap(self):
        w = QWidget(); form = QFormLayout(w)
        c = load_ldap_cfg()
        self.cb_ldap = QCheckBox("LDAP/AD-Anmeldung aktivieren")
        self.cb_ldap.setChecked(bool(c.get("aktiv")))
        self.e_server = QLineEdit(c.get("server", ""))
        self.e_port = QLineEdit(str(c.get("port", 389)))
        self.cb_ssl = QCheckBox("LDAPS statt StartTLS")
        self.cb_ssl.setChecked(bool(c.get("use_ssl")))
        self.e_base = QLineEdit(c.get("base_dn", ""))
        self.e_bind = QLineEdit(c.get("bind_user_template", "{login}@firma.local"))
        form.addRow(self.cb_ldap)
        form.addRow("Server:", self.e_server)
        form.addRow("Port:", self.e_port)
        form.addRow("", self.cb_ssl)
        form.addRow("Base-DN:", self.e_base)
        form.addRow("Bind-Vorlage:", self.e_bind)
        hint = QLabel("AD-Gruppen werden über das Feld 'AD-Gruppe' im Tab "
                      "'Gruppen & Rechte' auf App-Rechte gemappt. "
                      "Die Verbindung erfordert TLS und ein vertrauenswürdiges Serverzertifikat.")
        hint.setStyleSheet("color:#8a8a8a;"); hint.setWordWrap(True)
        form.addRow(hint)
        b = QPushButton("LDAP-Einstellungen speichern")
        b.clicked.connect(self._save_ldap)
        form.addRow(b)
        return w

    def _save_ldap(self):
        if not self._darf_verwalten():
            return
        try:
            port = int(self.e_port.text() or (636 if self.cb_ssl.isChecked() else 389))
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            return QMessageBox.warning(self, "LDAP", "Bitte einen Port von 1 bis 65535 eingeben.")
        save_ldap_cfg({"aktiv": self.cb_ldap.isChecked(),
                       "server": self.e_server.text().strip(),
                       "port": port,
                       "use_ssl": self.cb_ssl.isChecked(),
                       "base_dn": self.e_base.text().strip(),
                       "bind_user_template": self.e_bind.text().strip(),
                       "gruppen_attribut": "memberOf"})
        QMessageBox.information(self, "LDAP", "Gespeichert.")

    # -------------------------------------------------- Refresh
    def set_server_user_source(self, source):
        if not self._server_source or source is None:
            raise RuntimeError("Keine Server-Benutzeransicht.")
        if source is not self._data_source:
            self._data_source.clear()
        self._data_source = source
        self.refresh()

    def clear_server_user_view(self):
        if self._server_source:
            self._data_source.clear()
            self.refresh()

    def _refresh_server_users(self):
        ident = self._geladen.get("id") if self._geladen is not None else None
        self._clear_user()
        with QSignalBlocker(self.user_tree):
            self.user_tree.clear()
            for row in self._data_source.users():
                item = QTreeWidgetItem([row["username"], row["display_name"],
                                        row["role"], "Ja" if row["enabled"] else "Nein"])
                item.setData(0, Qt.UserRole, row["id"])
                self.user_tree.addTopLevelItem(item)
                if ident == row["id"]:
                    self.user_tree.setCurrentItem(item)
        self._user_form_group.setTitle("Benutzer (Teilliste)" if self._data_source.truncated else "Benutzer")
        self.setEnabled(self._data_source.authorized)
        self._load_user()

    def refresh(self, *, gruppenwahl=None):
        if self._server_source:
            return self._refresh_server_users()
        if not self._darf_verwalten():
            return
        gruppen = sorted(load_gruppen_cfg().keys())
        vorher = gruppenwahl if gruppenwahl is not None else self._gruppenname()
        with QSignalBlocker(self.grp_liste):
            self.grp_liste.clear()
            ziel = None
            for name in gruppen:
                item = QTreeWidgetItem([name])
                item.setSizeHint(0, QSize(0, max(32, self.grp_liste.fontMetrics().height() + 12)))
                self.grp_liste.addTopLevelItem(item)
                if name == vorher:
                    ziel = item
            if ziel is None and self.grp_liste.topLevelItemCount():
                ziel = self.grp_liste.topLevelItem(0)
            if ziel is not None:
                self.grp_liste.setCurrentItem(ziel)
                ziel.setSelected(True)
        self._gruppen_auswahl()
        self.gruppen_liste.clear()
        for g in gruppen:
            it = QListWidgetItem(g)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Unchecked)
            self.gruppen_liste.addItem(it)
        self.user_tree.clear()
        for b in load_benutzer():
            self.user_tree.addTopLevelItem(QTreeWidgetItem(
                [b["login"], b.get("name", ""), ", ".join(b.get("gruppen", [])),
                 "Ja" if b.get("aktiv") else "Nein"]))
