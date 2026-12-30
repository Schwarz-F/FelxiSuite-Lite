"""Original Allgemein settings panel with optional server workplace source."""
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QCheckBox,QGroupBox,
                               QPushButton,QComboBox,QMessageBox,QFormLayout)

BETRIEBSMODULE=("rechnungen", "kasse", "warenwirtschaft", "personal", "bondruck", "kommunikation", "dokumentvorlagen")


class AllgemeinPanel(QWidget):
    """Betriebsmodus + Drucker (Inhalt des früheren SettingsTab)."""

    def __init__(self, app, owner=None, *, preference_provider=None):
        super().__init__()
        self.app = app
        self.owner = owner          # SettingsTab (hält self.settings)
        self._preference_provider=preference_provider
        outer = QVBoxLayout(self)

        gb = QGroupBox("Betriebsmodus der Anwendung")
        v = QVBoxLayout(gb)
        gb.setToolTip("Module ändern die Arbeitsbereiche, nicht die vorhandenen Daten oder Benutzerrechte.")
        self.cb_re = QCheckBox("Aufträge & Rechnungen")
        self.cb_re.setToolTip("Belege, Mahnwesen, Verträge und Reiseplanung in Aufträge. "
                              "Die Kasse behält ihre zugehörigen Belege.")
        self.cb_ka = QCheckBox("Kassensystem")
        self.cb_ka.setToolTip("Kasse, Kassenverwaltung, Sammelgruppen und Terminals")
        self.cb_ww = QCheckBox("Warenwirtschaft")
        self.cb_ww.setToolTip("Lager, Wareneingang/-ausgang und Lieferscheine; "
                              "Artikelstamm bleibt für Aufträge und Kasse verfügbar.")
        self.cb_pn = QCheckBox("Personal")
        self.cb_pn.setToolTip("Mitarbeiterportal, Zeiterfassung, Dienstplan und Lohnabrechnung")
        self.cb_bd = QCheckBox("Bondruck")
        self.cb_bd.setToolTip("Freie Bons und Parktickets; Kassenbons gehören zur Kasse.")
        self.cb_mail = QCheckBox("Kommunikation & E-Mail")
        self.cb_mail.setToolTip("Nativer Mailclient, Kundenpost und Reise-Rückmeldungen. "
                                "Externe Outlook-Entwürfe bleiben bei erlaubten Aktionen möglich.")
        self.cb_vorlagen = QCheckBox("Dokumente & Vorlagen")
        self.cb_vorlagen.setToolTip("Konfiguration von Dokumenttypen, Ausgaben, "
                                    "ReportLab-Designvorlagen und Personalisierung.")
        p=preference_provider
        s = self.owner.settings if p is None else {}
        self.module_checkboxen = dict(zip(BETRIEBSMODULE, (
            self.cb_re, self.cb_ka, self.cb_ww, self.cb_pn, self.cb_bd,
            self.cb_mail, self.cb_vorlagen)))
        for modul, cb in self.module_checkboxen.items():
            if p is None:
                from settings import modul_aktiv
                cb.setChecked(modul_aktiv(modul, s))
            else:cb.setChecked(False)
            v.addWidget(cb)
        outer.addWidget(gb)
        if p is not None:
            gb.setTitle("Betriebsmodus der Anwendung (Arbeitsplatz)")
            gb.setToolTip("Zeigt freigegebene Module für den aktuellen Server-Arbeitsplatz an oder blendet sie aus. Keine Änderungen an zentralen Daten, Berechtigungen oder Diensten.")

        # ---- Nach-Erstellung (Dokumente/Aufträge) konfigurieren ----
        # Was der Dialog nach dem Erstellen vorschlägt — bei Brief-
        # Ausgabe kommt die Druck-Option hinzu. 'Dialog überspringen'
        # unterdrückt den Dialog ganz (Voreinstellungen gelten dann
        # nicht; es passiert nichts).
        gb_ne = QGroupBox("Nach dem Erstellen von Dokumenten/Aufträgen")
        v_ne = QVBoxLayout(gb_ne)
        v_ne.addWidget(QLabel(
            "Voreinstellungen des Nach-Erstellung-Dialogs (Dokumente "
            "senden / PDF öffnen / bei Brief-Ausgabe drucken)."))
        self.ne_email = QCheckBox("'E-Mail senden' vorselektieren")
        self.ne_pdf = QCheckBox("'PDF öffnen' vorselektieren")
        self.ne_druck = QCheckBox("'Jetzt drucken' vorselektieren "
                                  "(bei Brief-Ausgabe)")
        self.ne_skip = QCheckBox("Dialog überspringen (nichts tun)")
        self.ne_email.setChecked(
            s.get("nach_erstellung_email", True))
        self.ne_pdf.setChecked(s.get("nach_erstellung_pdf", False))
        self.ne_druck.setChecked(s.get("nach_erstellung_druck", False))
        self.ne_skip.setChecked(
            s.get("nach_erstellung_ueberspringen", False))
        for cb in (self.ne_email, self.ne_pdf, self.ne_druck, self.ne_skip):
            v_ne.addWidget(cb)
        ausgabe_zeile = QHBoxLayout()
        ausgabe_zeile.addWidget(QLabel("Ausgabe im Editor vorbelegen:"))
        self.ne_ausgabe = QComboBox()
        self.ne_ausgabe.addItem("Digital")
        try:
            if p is not None:raise ImportError
            from documents.layouts import UMSCHLAGE as _U
            for _k, _u in _U.items():
                self.ne_ausgabe.addItem(f"Brief ({_u['label']})")
        except Exception:
            pass
        _vorwahl = s.get("ausgabe_vorbelegung", "Digital")
        _idx = self.ne_ausgabe.findText(_vorwahl)
        if _idx >= 0:
            self.ne_ausgabe.setCurrentIndex(_idx)
        ausgabe_zeile.addWidget(self.ne_ausgabe)
        ausgabe_zeile.addStretch()
        v_ne.addLayout(ausgabe_zeile)
        gb_ne.setParent(self)
        gb_ne.hide()  # Per-document/order options live in Dokumente & Vorlagen.

        gb_kassenmail = QGroupBox("Kasse · Beleg per E-Mail")
        kassenmail = QFormLayout(gb_kassenmail)
        self.pos_belegmail = QComboBox()
        for text, modus in (
            ("Nicht anbieten", "aus"),
            ("Manuell über Kassenoptionen", "manuell"),
            ("Vorschau nach abgeschlossenem Verkauf öffnen", "nach_verkauf"),
        ):
            self.pos_belegmail.addItem(text, modus)
        self.pos_belegmail.setToolTip(
            "Nutzt die gemeinsame Mailvorschau und das eingerichtete Mailprogramm. "
            "Es wird nie automatisch eine E-Mail versendet.")
        self._pos_belegmail_laden(s)
        kassenmail.addRow("Rechnung oder Quittung:", self.pos_belegmail)
        outer.addWidget(gb_kassenmail)

        gb3 = QGroupBox("Darstellung")
        v3 = QVBoxLayout(gb3)
        h_modus = QHBoxLayout()
        h_modus.addWidget(QLabel("Ansichtsmodus:"))
        self.modus_combo = QComboBox()
        self.modus_combo.addItem("Sidebar (linke Navigation)", "sidebar")
        self.modus_combo.addItem("Top-Ribbon (Menüband)", "ribbon")
        idx_m = self.modus_combo.findData(
            s.get("ansicht_modus", "sidebar"))
        self.modus_combo.setCurrentIndex(max(0, idx_m))
        h_modus.addWidget(self.modus_combo)
        h_modus.addStretch()
        v3.addLayout(h_modus)
        self.cb_auftraege_getrennt = QCheckBox("Aufträge: Finanzen und Dokumente in getrennten Tabs anzeigen")
        self.cb_auftraege_getrennt.setChecked(s.get("auftraege_getrennte_tabs", False))
        v3.addWidget(self.cb_auftraege_getrennt)
        h_reset = QHBoxLayout()
        self.b_darstellung_reset = QPushButton("Darstellung zurücksetzen")
        self.b_darstellung_reset.setProperty("class", "secondary")
        self.b_darstellung_reset.setToolTip(
            "Fenstergröße/-position und zuletzt gewählte Unterseiten "
            "löschen – alles startet wieder im Auslieferungszustand.")
        self.b_darstellung_reset.clicked.connect(
            self._darstellung_zuruecksetzen)
        h_reset.addWidget(self.b_darstellung_reset)
        h_reset.addStretch()
        v3.addLayout(h_reset)
        outer.addWidget(gb3)

        # Artikelverwaltung: Standard-Einbuchort (nur Artikelverwaltung)
        gb_aw = QGroupBox("Artikelverwaltung – Standard-Lagerort")
        v_aw = QVBoxLayout(gb_aw)
        h_ort = QHBoxLayout()
        h_ort.addWidget(QLabel(
            "Lagerort für neue Artikel und Bestandsänderungen:"))
        self.aw_ort_combo = QComboBox()
        self.aw_ort_combo.setMinimumWidth(220)
        self._fill_aw_orte()
        h_ort.addWidget(self.aw_ort_combo)
        h_ort.addStretch()
        v_aw.addLayout(h_ort)
        from ui.bedienhinweise import als_kurzinfo
        als_kurzinfo(self.aw_ort_combo, "Legt den Buchungsort für neue Artikel und Bestandsänderungen fest. "
                     "In der Artikelverwaltung bleibt der Gesamtbestand über alle Lagerorte sichtbar.")
        outer.addWidget(gb_aw)

        row = QHBoxLayout()
        b = self.b_uebernehmen = QPushButton("Übernehmen && speichern")
        b.clicked.connect(self.uebernehmen)
        row.addWidget(b)
        row.addStretch()
        outer.addLayout(row)
        outer.addStretch()
        if p is not None:
            self.pos_belegmail.setEnabled(False);self.pos_belegmail.setToolTip("Verbindlicher Kassenabschluss und automatischer Belegversand sind im Server-Arbeitsplatz noch nicht freigegeben.")
            self.cb_auftraege_getrennt.setEnabled(False)
            self.cb_auftraege_getrennt.setToolTip("Separate Ansichten für zentrale Dokumente und Rechnungsentwürfe. Verbindliche Finanzbuchungen sind noch nicht freigegeben.")
            self.modus_combo.setCurrentIndex(self.modus_combo.findData("ribbon"))
            self.modus_combo.setEnabled(False);self.modus_combo.setToolTip("Originale Sidebar-/Ribbon-Ansicht, nur im aktuellen Server-Arbeitsplatz gespeichert.")
            self.aw_ort_combo.setEnabled(False);self.aw_ort_combo.setToolTip("Zentraler Standardbuchungsort ist noch nicht angebunden.")
            self.b_darstellung_reset.setToolTip("Setzt die aktuelle Fenstergröße und die freigegebenen Unterseiten auf den Standard zurück. Keine Änderungen an gespeicherten Themes, Ribbon- oder Moduleinstellungen.")
            self.refresh_preferences()

    def refresh_preferences(self):
        p=self._preference_provider
        if p is None:return
        active=p.bound_to(getattr(self.app,"session",None))
        capabilities=self.app.server_general_available_modules() if active else set()
        values=p.load() if active else {}
        for key,cb in self.module_checkboxen.items():
            enabled=key in capabilities
            cb.setChecked(enabled and values.get(key,True));cb.setEnabled(enabled)
            cb.setToolTip("Nur Anzeige im aktuellen Server-Arbeitsplatz. Zentrale Rechte bleiben unverändert." if enabled else "Modul für diesen Server-Arbeitsplatz nicht freigegeben bzw. noch nicht angebunden.")
        if 'kasse' in capabilities:
            prep=getattr(self.app,'kasse_tab',None);kv=getattr(self.app,'kassenverwaltung_tab',None)
            parts=[]
            if prep is not None and prep.active():
                parts.append('ungebuchte Warenkorbvorbereitung')
                client=getattr(self.app,'client',None)
                from services.server_cash_tender_preview import allowed as tender_allowed
                if client is not None and tender_allowed(client,self.app.session):parts.append('unverbindliche Zahlvorschau')
            if kv is not None and kv.profile_panel.active():parts.append('Wechselgeldprofile')
            shortcuts=getattr(kv,'_server_shortcuts',None)
            if shortcuts is not None and shortcuts.active():parts.append('Shortcutprofile')
            self.cb_ka.setToolTip('Verfügbar: '+ ', '.join(parts)+ '; keine verbindliche Zahlung, Belegerstellung oder TSE.' if parts else 'Kassenmodule ohne bestätigte Freigabe.')
        split_supported=active and 'rechnungen' in capabilities and callable(getattr(self.app,'server_order_view_split',None))
        self.cb_auftraege_getrennt.setEnabled(split_supported)
        self.cb_auftraege_getrennt.setChecked(bool(split_supported and p.separate_orders))
        self.modus_combo.setEnabled(active and callable(getattr(self.app,"server_switch_shell",None)))
        self.modus_combo.setCurrentIndex(self.modus_combo.findData(p.mode if active else "ribbon"))
        self.b_uebernehmen.setEnabled(active)
        self.b_darstellung_reset.setEnabled(active)

    def _pos_belegmail_laden(self, daten):
        index = self.pos_belegmail.findData(daten.get("pos_belegmail_modus", "manuell"))
        self.pos_belegmail.setCurrentIndex(index if index >= 0 else self.pos_belegmail.findData("manuell"))

    def _darstellung_zuruecksetzen(self):
        """UI-State (Fenstergeometrie, zuletzt gewählte Unterseiten)
        löschen und die laufende Ansicht auf die Defaults setzen."""
        p=self._preference_provider
        if p is not None:
            if not p.bound_to(self.app.session):return
            token=p.scope_token
            antwort=QMessageBox.question(self,"Darstellung zurücksetzen",
                "Aktuelle Fenstergröße und freigegebene Unterseiten auf Standard zurücksetzen?",
                QMessageBox.Yes | QMessageBox.No,QMessageBox.No)
            if antwort==QMessageBox.Yes and token is p.scope_token and p.bound_to(self.app.session):
                self.app.server_general_reset_view()
            return
        antwort = QMessageBox.question(
            self, "Darstellung zurücksetzen",
            "Gespeicherte Fenstergröße/-position und die zuletzt "
            "gewählten Unterseiten werden gelöscht. Die übrigen "
            "Einstellungen bleiben unverändert.\n\nJetzt zurücksetzen?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if antwort != QMessageBox.Yes:
            return
        from settings import reset_ui_state
        reset_ui_state()

        # Fenster live auf die Boot-Defaults zurücksetzen
        app = self.app
        if not app.isMaximized():
            from ui.sizing import fit_to_screen
            fit_to_screen(app, 1400, 940, min_w=1000, min_h=640)
            app.setMinimumSize(560, 420)

        # Shells live auf Unterseiten-Default (erste Seite) setzen
        for shell in (getattr(app, "tabs", None),):
            if shell is None:
                continue
            for i in range(shell.count()):
                p = getattr(shell, "_pages", [{}])[i]
                sub = p.get("sub")
                if sub and sub.get("items"):
                    it0 = sub["items"][0]
                    shell._show_subpage(p, it0["widget"], it0["title"])

        QMessageBox.information(
            self, "Darstellung zurücksetzen",
            "Die Darstellung wurde zurückgesetzt. Fenstergröße und "
            "Unterseiten starten ab jetzt wieder im Standard.")

    def _fill_aw_orte(self):
        """Lagerorte für den Standard-Einbuchort der Artikelverwaltung
        laden (lazy Import, um Zyklen beim App-Start zu vermeiden)."""
        if self._preference_provider is not None:
            self.aw_ort_combo.clear();self.aw_ort_combo.addItem("Nicht freigegeben")
            return
        try:
            from warenwirtschaft import load_lagerorte
            orte = load_lagerorte()
        except Exception:
            orte = []
        self.aw_ort_combo.clear()
        for o in orte:
            self.aw_ort_combo.addItem(o.get("name", ""), o.get("id"))
        name = self.owner.settings.get("artikel_standard_lagerort", "")
        idx = self.aw_ort_combo.findText(name)
        self.aw_ort_combo.setCurrentIndex(idx if idx >= 0 else 0)
        # Nach-Erstellung-Voreinstellungen beim Refresh nachziehen
        s = self.owner.settings
        self._pos_belegmail_laden(s)
        self.ne_email.setChecked(s.get("nach_erstellung_email", True))
        self.ne_pdf.setChecked(s.get("nach_erstellung_pdf", False))
        self.ne_druck.setChecked(s.get("nach_erstellung_druck", False))
        self.ne_skip.setChecked(
            s.get("nach_erstellung_ueberspringen", False))
        idx_a = self.ne_ausgabe.findText(
            s.get("ausgabe_vorbelegung", "Digital"))
        if idx_a >= 0:
            self.ne_ausgabe.setCurrentIndex(idx_a)

    def uebernehmen(self):
        p=self._preference_provider
        if p is not None:
            if not p.bound_to(self.app.session) or not self.app._shared_navigation_allowed():return
            supported=self.app.server_general_available_modules()
            previous_mode=p.mode
            mode=self.modus_combo.currentData() if self.modus_combo.isEnabled() else previous_mode
            try:p.save({key:cb.isChecked() for key,cb in self.module_checkboxen.items() if key in supported},mode=mode,separate_orders=self.cb_auftraege_getrennt.isChecked() if self.cb_auftraege_getrennt.isEnabled() else None)
            except (OSError,ValueError,RuntimeError,PermissionError) as exc:
                QMessageBox.warning(self,"Einstellungen",str(exc));return
            self.app.server_general_apply_visibility()
            if mode!=getattr(self.app,"_ansicht_modus",mode):
                if not self.app.server_switch_shell(mode):
                    # No false success: retain the live shell preference if
                    # transferring the original native pages failed.
                    try:p.save({},mode=previous_mode)
                    except (ValueError,RuntimeError,PermissionError):pass
                    QMessageBox.warning(self,"Einstellungen","Ansicht konnte nicht gewechselt werden.")
            self.refresh_preferences()
            return
        from settings import save_settings
        # Drucker-Settings (etikettendrucker, logo_auf_bon, qr_auf_bon,
        # drucker_sprache) speichert BondruckerPanel._save() — die Widgets
        # wurden dorthin umgezogen.
        self.owner.settings.update({
            **{modul: cb.isChecked() for modul, cb in self.module_checkboxen.items()},
            "auftraege_getrennte_tabs": self.cb_auftraege_getrennt.isChecked(),
            "ansicht_modus": self.modus_combo.currentData() or "sidebar",
            "artikel_standard_lagerort":
                self.aw_ort_combo.currentText().strip() or "Hauptlager",
            "pos_belegmail_modus": self.pos_belegmail.currentData() or "manuell",
            "nach_erstellung_email": self.ne_email.isChecked(),
            "nach_erstellung_pdf": self.ne_pdf.isChecked(),
            "nach_erstellung_druck": self.ne_druck.isChecked(),
            "nach_erstellung_ueberspringen": self.ne_skip.isChecked(),
            "ausgabe_vorbelegung": self.ne_ausgabe.currentText(),
        })
        save_settings(self.owner.settings)
        if getattr(self.app, "uebersicht_tab", None) is not None:
            self.app._belegansicht_anwenden()
        self.owner.apply_mode()
        # Ansichtsmodus geändert? -> Shell live tauschen (app._switch_shell)
        modus = self.owner.settings.get("ansicht_modus", "sidebar")
        if modus != getattr(self.app, "_ansicht_modus", modus):
            self.app._switch_shell(modus)
            self.app.settings_tab.apply_mode()
            QMessageBox.information(
                self, "Einstellungen",
                "Einstellungen übernommen – Ansicht umgeschaltet.")
            return
        QMessageBox.information(self, "Einstellungen",
                                "Einstellungen übernommen.")

