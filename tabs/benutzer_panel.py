"""Untertab 'Benutzer & Rechte' der Einstellungen: Personal anlegen,
Gruppen + Rechte definieren, AD-Gruppen-Mapping, LDAP-Konfiguration."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
                               QLabel, QLineEdit, QPushButton, QCheckBox,
                               QGroupBox, QListWidget, QListWidgetItem,
                               QComboBox, QTreeWidget, QTreeWidgetItem,
                               QHeaderView, QMessageBox, QInputDialog,
                               QTabWidget)
from core.auth import (PERMISSIONS, RECHTE_KATEGORIEN, load_benutzer,
                       save_benutzer, load_gruppen_cfg, save_gruppen_cfg,
                       load_ldap_cfg, save_ldap_cfg, _hash_pw)
from ui.sizing import editable_columns


class BenutzerRechtePanel(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        v = QVBoxLayout(self)
        self.sub = QTabWidget()
        v.addWidget(self.sub)
        self.sub.addTab(self._build_benutzer(), "Benutzer")
        self.sub.addTab(self._build_gruppen(), "Gruppen && Rechte")
        self.sub.addTab(self._build_ldap(), "LDAP / Active Directory")
        self.refresh()

    # -------------------------------------------------- Benutzer
    def _build_benutzer(self):
        w = QWidget(); lay = QVBoxLayout(w)
        gb = QGroupBox("Benutzer anlegen / bearbeiten")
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
        form.addRow("Passwort:", self.e_pw)
        form.addRow("", self.cb_aktiv)
        form.addRow("Gruppen:", self.gruppen_liste)
        row = QHBoxLayout()
        for t, slot, cls in (("Speichern", self._save_user, None),
                             ("Neu", self._clear_user, "secondary"),
                             ("Löschen", self._del_user, "danger")):
            b = QPushButton(t)
            if cls: b.setProperty("class", cls)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch()
        form.addRow("", row)
        lay.addWidget(gb)
        self.user_tree = QTreeWidget()
        self.user_tree.setColumnCount(4)
        self.user_tree.setHeaderLabels(["Login", "Name", "Gruppen", "Aktiv"])
        editable_columns(self.user_tree)
        self.user_tree.itemDoubleClicked.connect(lambda *_: self._load_user())
        lay.addWidget(self.user_tree, 1)
        return w

    def _clear_user(self):
        self.e_login.clear(); self.e_name.clear(); self.e_pw.clear()
        self.cb_aktiv.setChecked(True)
        for i in range(self.gruppen_liste.count()):
            self.gruppen_liste.item(i).setCheckState(Qt.Unchecked)

    def _save_user(self):
        login = self.e_login.text().strip()
        if not login:
            return QMessageBox.information(self, "Benutzer", "Login angeben.")
        benutzer = load_benutzer()
        alt = next((b for b in benutzer if b["login"] == login), None)
        gruppen = [self.gruppen_liste.item(i).text()
                   for i in range(self.gruppen_liste.count())
                   if self.gruppen_liste.item(i).checkState() == Qt.Checked]
        if alt:
            alt.update({"name": self.e_name.text().strip(),
                        "aktiv": self.cb_aktiv.isChecked(),
                        "gruppen": gruppen})
            if self.e_pw.text():
                alt["salt"], alt["hash"] = _hash_pw(self.e_pw.text())
        else:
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
        self.refresh()

    def _load_user(self):
        sel = self.user_tree.selectedItems()
        if not sel: return
        u = next((b for b in load_benutzer()
                  if b["login"] == sel[0].text(0)), None)
        if not u: return
        self.e_login.setText(u["login"])
        self.e_name.setText(u.get("name", ""))
        self.cb_aktiv.setChecked(bool(u.get("aktiv")))
        for i in range(self.gruppen_liste.count()):
            it = self.gruppen_liste.item(i)
            it.setCheckState(Qt.Checked if it.text() in u.get("gruppen", [])
                             else Qt.Unchecked)

    def _del_user(self):
        login = self.e_login.text().strip()
        if login == "admin":
            return QMessageBox.warning(self, "Benutzer",
                                       "'admin' kann nicht gelöscht werden.")
        if login and QMessageBox.question(
                self, "Löschen", f"Benutzer '{login}' löschen?") == QMessageBox.Yes:
            save_benutzer([b for b in load_benutzer() if b["login"] != login])
            self._clear_user(); self.refresh()

    # -------------------------------------------------- Gruppen & Rechte
    def _build_gruppen(self):
        """Gruppen & Rechte im Ribbon-Editor-Stil: Links Gruppen, rechts
        ein KATEGORIE-BAUM mit Häkchen (Tabs → Aufträge → …). Kategorien-
        ordner sind reine Anzeige (kein UserRole), Häkchen setzen nur
        Blätter; beim Speichern werden Ordner herausgefiltert."""
        w = QWidget(); h = QHBoxLayout(w)
        left = QVBoxLayout()
        left.addWidget(QLabel("Gruppen:"))
        self.grp_liste = QListWidget()
        self.grp_liste.currentTextChanged.connect(self._load_gruppe)
        left.addWidget(self.grp_liste, 1)
        row = QHBoxLayout()
        b_neu = QPushButton("Neu"); b_neu.setProperty("class", "secondary")
        b_neu.clicked.connect(self._neue_gruppe)
        b_del = QPushButton("Löschen"); b_del.setProperty("class", "danger")
        b_del.clicked.connect(self._del_gruppe)
        row.addWidget(b_neu); row.addWidget(b_del); row.addStretch()
        left.addLayout(row)
        h.addLayout(left, 1)
        right = QVBoxLayout()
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
        b_save = QPushButton("Gruppe speichern")
        b_save.clicked.connect(self._save_gruppe)
        right.addWidget(b_save)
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
        name, ok = QInputDialog.getText(self, "Neue Gruppe", "Name:")
        if ok and name.strip():
            g = load_gruppen_cfg()
            g[name.strip()] = {"rechte": [], "ad_gruppe": ""}
            save_gruppen_cfg(g); self.refresh()

    def _del_gruppe(self):
        name = self.grp_liste.currentItem().text() if self.grp_liste.currentItem() else ""
        if name == "Administratoren":
            return QMessageBox.warning(self, "Gruppe",
                                       "'Administratoren' bleibt erhalten.")
        if name and QMessageBox.question(self, "Löschen",
                                         f"Gruppe '{name}' löschen?") == QMessageBox.Yes:
            g = load_gruppen_cfg(); g.pop(name, None)
            save_gruppen_cfg(g); self.refresh()

    def _load_gruppe(self, name):
        g = load_gruppen_cfg().get(name, {})
        self._rechte_baum_fuellen(g.get("rechte", []))
        self.e_ad_gruppe.setText(g.get("ad_gruppe", ""))

    def _save_gruppe(self):
        it = self.grp_liste.currentItem()
        if not it: return
        g = load_gruppen_cfg()
        g[it.text()] = {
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
    def refresh(self):
        gruppen = sorted(load_gruppen_cfg().keys())
        self.grp_liste.clear(); self.grp_liste.addItems(gruppen)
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
