"""Farbvorlagen, gebündelte Live-Vorschau und dauerhafte Farbauswahl."""
import json

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QApplication, QBoxLayout, QColorDialog, QComboBox, QFileDialog,
                               QFormLayout, QGridLayout, QGroupBox, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QSlider, QTabWidget,
                               QVBoxLayout, QWidget)

from core.theme import (DEFAULT_THEME, GRADIENTS, OPACITIES, TOKENS, VORLAGEN,
                        css_zu_qss_verlauf, ist_farbe, liste_themes,
                        theme_aus_einstellungen, theme_exportieren, theme_importieren,
                        theme_laden, theme_loeschen, theme_speichern, theme_vorlage)
from ui.qss_builder import theme_anwenden
from ui.responsive_forms import form_scroll
from ui.flat_detail_tabs import ohne_register_trennlinie
from ui.fensterglas import (STUFEN, fensterglas_modi, fensterglas_schluessel,
                           glas_einstellungen, fensterglas_modus, fensterglas_stufe, unterstuetzt)


class _Farbe(QWidget):
    """Eingabe und Farbmuster stehen unabhängig von der Beschriftung zusammen."""

    def __init__(self, beschriftung, wert):
        super().__init__()
        zeile = QHBoxLayout(self)
        zeile.setContentsMargins(0, 0, 0, 0)
        zeile.setSpacing(6)
        self.btn = QPushButton()
        self.btn.setFixedSize(32, 24)
        self.btn.setToolTip(f"{beschriftung}: Farbe wählen")
        self.btn.setAccessibleName(self.btn.toolTip())
        self.btn.clicked.connect(self._farbe_waehlen)
        zeile.addWidget(self.btn)
        self.edit = QLineEdit(wert)
        self.edit.setMinimumWidth(80)
        self.edit.setMaximumWidth(132)
        self.edit.setPlaceholderText("#RRGGBB")
        self.edit.textChanged.connect(self._muster)
        zeile.addWidget(self.edit)
        zeile.addStretch(1)
        self._muster(wert)

    def wert(self):
        return self.edit.text().strip()

    def _muster(self, wert):
        wert = wert.strip()
        farbe = QColor(wert)
        qss = (f"background: {wert}; border: 1px solid palette(mid);"
               if wert and ist_farbe(wert) and farbe.isValid()
               else "background: transparent; border: 1px dashed palette(mid);")
        qss += " border-radius: 4px;"
        if self.btn.styleSheet() != qss:
            self.btn.setStyleSheet(qss)

    def _farbe_waehlen(self):
        farbe = QColorDialog.getColor(QColor(self.wert() or "#000000"), self, "Farbe wählen")
        if farbe.isValid():
            self.edit.setText(farbe.name())


class DarstellungPanel(QWidget):
    """Vorlagen auswählen oder Farben bearbeiten, ohne jeden Tastendruck neu zu stylen."""
    VORSCHAU_PAUSE_MS = 260

    def __init__(self, app, owner=None, *, preference_provider=None):
        super().__init__()
        self.app, self.owner = app, owner
        self._preference_provider = preference_provider
        self._laedt = False
        self._vorlage = ""
        self._vorschau_timer = QTimer(self)
        self._vorschau_timer.setSingleShot(True)
        self._vorschau_timer.setInterval(self.VORSCHAU_PAUSE_MS)
        self._vorschau_timer.timeout.connect(self._live_anwenden)
        self._baue_ui()
        self._gespeicherten_stand_laden(anwenden=False)

    def reload_preferences(self):
        """Nach An-/Abmeldung und Mandantenwechsel: keine alte Vorschau behalten."""
        self._vorschau_timer.stop()
        self._meld()
        self._gespeicherten_stand_laden()

    def _scope_token(self):
        p = self._preference_provider
        return p.scope_token if p is not None else None

    def _scope_unchanged(self, token):
        p = self._preference_provider
        return p is None or (p.active and p.scope_token is token)

    def _lade_einstellungen(self):
        p = self._preference_provider
        if p is not None:
            return p.load()
        from settings import load_settings
        return load_settings(include_secrets=False)

    def _eigene_themes(self):
        p = self._preference_provider
        return p.list_themes() if p is not None else liste_themes()

    def _theme_laden(self, name):
        p = self._preference_provider
        return p.load_theme(name) if p is not None else theme_laden(name)

    def _baue_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(9, 8, 9, 8)
        outer.setSpacing(8)
        self.inhalt = QBoxLayout(QBoxLayout.LeftToRight)
        self.inhalt.setSpacing(9)
        outer.addLayout(self.inhalt, 1)

        self.themenblock = QGroupBox("Themes")
        linke_spalte = QVBoxLayout(self.themenblock)
        self.lst_themes = QListWidget()
        self.lst_themes.setMinimumHeight(72)
        self.lst_themes.itemDoubleClicked.connect(lambda *_: self._theme_aktivieren())
        self.lst_themes.currentItemChanged.connect(self._listenaktionen)
        linke_spalte.addWidget(self.lst_themes, 1)
        aktionen = QGridLayout()
        aktionen.setSpacing(5)
        for i, (attr, text, slot) in enumerate((
                ("b_theme_vorschau", "Vorschau", self._theme_aktivieren),
                ("b_kopie", "Kopie speichern …", self._theme_speichern_unter),
                ("b_ueberschreiben", "Überschreiben", self._theme_überschreiben),
                ("b_del", "Löschen", self._theme_loeschen),
                ("b_import", "Importieren …", self._theme_importieren),
                ("b_export", "Exportieren …", self._theme_exportieren))):
            b = QPushButton(text)
            b.setProperty("class", "secondary")
            b.clicked.connect(slot)
            setattr(self, attr, b)
            aktionen.addWidget(b, i // 2, i % 2)
        linke_spalte.addLayout(aktionen)
        self.inhalt.addWidget(self.themenblock, 1)

        self.editor = QWidget()
        rechts = QVBoxLayout(self.editor)
        rechts.setContentsMargins(0, 0, 0, 0)
        rechts.setSpacing(7)
        self.e_name = QLineEdit()
        self.e_name.setPlaceholderText("Name für ein eigenes Theme")
        name = QFormLayout()
        name.addRow("Theme-Name:", self.e_name)
        rechts.addLayout(name)
        self.tabs = QTabWidget()
        ohne_register_trennlinie(self.tabs)
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setExpanding(False)
        self.tabs.tabBar().setUsesScrollButtons(True)
        rechts.addWidget(self.tabs, 1)
        self.inhalt.addWidget(self.editor, 3)

        def formular(titel):
            seite = QWidget()
            form = QFormLayout(seite)
            form.setContentsMargins(4, 5, 5, 5)
            form.setHorizontalSpacing(12)
            form.setVerticalSpacing(8)
            form.setRowWrapPolicy(QFormLayout.WrapLongRows)
            form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
            self.tabs.addTab(form_scroll(seite, rahmen=False), titel)
            return form

        farben = formular("Farben")
        self.farb_zeilen = {}
        for key, label, default, hinweis in TOKENS:
            zeile = _Farbe(label, default)
            zeile.edit.textChanged.connect(self._vorschau_planen)
            zeile.edit.setAccessibleName(label)
            if hinweis:
                zeile.edit.setToolTip(hinweis)
            self.farb_zeilen[key] = zeile
            farben.addRow(label + ":", zeile)

        verlauf = formular("Verläufe")
        self.grad_edits = {}
        for key, label, hinweis in GRADIENTS:
            e = QLineEdit()
            e.setPlaceholderText("linear-gradient(180deg, #101418, #2a3340)")
            e.setToolTip(hinweis + " Beispiel: " + e.placeholderText())
            e.textChanged.connect(self._vorschau_planen)
            self.grad_edits[key] = e
            verlauf.addRow(label + ":", e)

        transparenz = formular("Transparenz")
        self.fenstereffekt = QComboBox()
        for kennung, titel in fensterglas_modi():
            self.fenstereffekt.addItem(titel, kennung)
            if kennung != "aus" and not unterstuetzt(kennung):
                self.fenstereffekt.model().item(self.fenstereffekt.count() - 1).setEnabled(False)
        self.fenstereffekt.setToolTip(
            "Native Fensterunschärfe; unterstützt auf Windows und macOS. "
            "Moduswechsel nach Neustart. Bei fehlender Unterstützung bleibt die Oberfläche deckend.")
        self.glasinhalt = QComboBox()
        for kennung, titel in STUFEN:
            self.glasinhalt.addItem(titel, kennung)
        self.glasinhalt.setToolTip(
            "Hintergrund, Gruppen, Karten und Tabellen bleiben unterschiedlich stark getönt.")
        self.b_fenstereffekt = QPushButton("Fenstereffekt speichern")
        self.b_fenstereffekt.setProperty("class", "secondary")
        self.b_fenstereffekt.clicked.connect(self._fenstereffekt_speichern)
        self.fenstereffekt_status = QLabel()
        self.fenstereffekt_status.setWordWrap(True)
        self.fenstereffekt.currentIndexChanged.connect(self._fenstereffekt_status)
        self.glasinhalt.currentIndexChanged.connect(self._fenstereffekt_status)
        transparenz.addRow("Fenstereffekt:", self.fenstereffekt)
        transparenz.addRow("Glas auf Inhaltsflächen:", self.glasinhalt)
        transparenz.addRow("", self.b_fenstereffekt)
        transparenz.addRow("", self.fenstereffekt_status)
        self.opacity_slider = {}
        for key, label, default, hinweis in OPACITIES:
            zeile = QWidget()
            row = QHBoxLayout(zeile)
            row.setContentsMargins(0, 0, 0, 0)
            slider = QSlider(Qt.Horizontal)
            slider.setRange(0, 100)
            slider.setValue(default)
            slider.setToolTip(hinweis)
            slider.setAccessibleName(label)
            slider.valueChanged.connect(self._vorschau_planen)
            wert = QLabel(f"{default} %")
            slider.valueChanged.connect(lambda v, w=wert: w.setText(f"{v} %"))
            self.opacity_slider[key] = slider
            row.addWidget(slider, 1)
            row.addWidget(wert)
            transparenz.addRow(label + ":", zeile)

        self.hinweis = QLabel()
        self.hinweis.setWordWrap(True)
        self.hinweis.setProperty("uiStatus", "secondary")
        self.hinweis.hide()
        outer.addWidget(self.hinweis)
        self.fuss = QBoxLayout(QBoxLayout.LeftToRight)
        self.fuss.setSpacing(6)
        self.b_verwerfen = QPushButton("Vorschau zurücknehmen")
        self.b_verwerfen.setProperty("class", "secondary")
        self.b_verwerfen.clicked.connect(self._gespeicherten_stand_laden)
        self.b_aktivieren = QPushButton("Speichern & aktivieren")
        self.b_aktivieren.clicked.connect(self._speichern_aktivieren)
        self.fuss.addStretch(1)
        self.fuss.addWidget(self.b_verwerfen)
        self.fuss.addWidget(self.b_aktivieren)
        outer.addLayout(self.fuss)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        schmal = event.size().width() < 710
        self.inhalt.setDirection(QBoxLayout.TopToBottom if schmal else QBoxLayout.LeftToRight)
        self.themenblock.setMaximumHeight(235 if schmal else 16777215)
        self.fuss.setDirection(QBoxLayout.TopToBottom if event.size().width() < 390
                               else QBoxLayout.LeftToRight)

    def _meld(self, text=""):
        self.hinweis.setText(text)
        self.hinweis.setVisible(bool(text))

    def aktuelles_theme(self):
        return {**DEFAULT_THEME, "name": self.e_name.text().strip(),
                **{k: w.wert() for k, w in self.farb_zeilen.items()},
                **{k: w.text().strip() for k, w in self.grad_edits.items()},
                **{k: w.value() for k, w in self.opacity_slider.items()}}

    def _werte_in_ui(self, t, vorlage=""):
        self._vorschau_timer.stop()
        self._laedt = True
        self._vorlage = vorlage
        try:
            self.e_name.setText(t.get("name") or "")
            for key, zeile in self.farb_zeilen.items():
                zeile.edit.setText(t.get(key) or "")
            for key, edit in self.grad_edits.items():
                edit.setText(t.get(key) or "")
            for key, slider in self.opacity_slider.items():
                slider.setValue(int(t[key]))
        finally:
            self._laedt = False

    def _vorschau_planen(self, *_):
        if not self._laedt and self._scope_unchanged(self._scope_token()):
            self._vorschau_timer.start()

    @staticmethod
    def _validieren(t):
        for key, label, _default, _hilfe in TOKENS:
            if not ist_farbe(t.get(key)):
                return f"Ungültige Farbe: {label}"
        for key, label, _hilfe in GRADIENTS:
            if t.get(key) and not css_zu_qss_verlauf(t[key]):
                return f"Ungültiger Verlauf: {label}"
        return ""

    def _unveraenderte_vorlage(self, t):
        if self._vorlage in VORLAGEN and t == theme_vorlage(self._vorlage):
            return self._vorlage
        return ""

    def _live_anwenden(self):
        self._vorschau_timer.stop()
        p = self._preference_provider
        if p is not None and not p.active:
            # Der Anmeldebildschirm erhält die Standardpalette zurück, niemals
            # die auslaufende Vorschau des alten Server-Arbeitsplatzes.
            app = QApplication.instance()
            if app is not None:
                theme_anwenden(app)
            return False
        t = self.aktuelles_theme()
        fehler = self._validieren(t)
        self._meld(fehler)
        if fehler:
            return False
        app = QApplication.instance()
        if app is not None:
            theme_anwenden(app, None if self._unveraenderte_vorlage(t) == "standard" else t)
        return True

    def _auswahl(self):
        item = self.lst_themes.currentItem()
        return item.data(Qt.UserRole) if item else None

    def _listenaktionen(self, *_):
        auswahl = self._auswahl()
        self.b_theme_vorschau.setEnabled(bool(auswahl))
        for b in (self.b_ueberschreiben, self.b_del):
            b.setEnabled(bool(auswahl and auswahl[0] == "eigen"))

    def _themes_auffrischen(self, auswahl=None):
        self.lst_themes.clear()
        for quelle, items in (("vorlage", ((k, name) for k, (name, _) in VORLAGEN.items())),
                              ("eigen", ((name, name) for name, _ in self._eigene_themes()))):
            for kennung, titel in items:
                item = QListWidgetItem(titel)
                item.setData(Qt.UserRole, (quelle, kennung))
                item.setToolTip("Mitgelieferte Vorlage" if quelle == "vorlage" else "Eigenes Theme")
                self.lst_themes.addItem(item)
                if (quelle, kennung) == auswahl:
                    self.lst_themes.setCurrentItem(item)
        self._listenaktionen()

    def _gespeicherten_stand_laden(self, _checked=False, *, anwenden=True):
        einstellungen = self._lade_einstellungen()
        self._gespeicherter_fenstereffekt, self._gespeicherte_glasstufe = glas_einstellungen(einstellungen)
        self.fenstereffekt.setCurrentIndex(
            self.fenstereffekt.findData(self._gespeicherter_fenstereffekt))
        self.glasinhalt.setCurrentIndex(self.glasinhalt.findData(self._gespeicherte_glasstufe))
        self._fenstereffekt_status()
        p = self._preference_provider
        t = p.active_theme() if p is not None else theme_aus_einstellungen(einstellungen)
        name = einstellungen.get("theme_aktiv") or ""
        if name and t:
            self._werte_in_ui(t)
            self._themes_auffrischen(("eigen", name))
        else:
            kennung = einstellungen.get("theme_vorlage") or "standard"
            if kennung not in VORLAGEN:
                kennung = "standard"
            self._werte_in_ui(theme_vorlage(kennung), kennung)
            self._themes_auffrischen(("vorlage", kennung))
        if anwenden:
            self._live_anwenden()

    def _fenstereffekt_status(self, *_):
        if self._preference_provider is not None and not (self._preference_provider.active and getattr(self.app,"server_glass_supported",False)):
            # Native HWND-/Cocoa-Lebenszyklusfreigabe bleibt lokal. Die
            # regulären Theme-Deckkraftregler darunter funktionieren weiter.
            self.fenstereffekt.setEnabled(False)
            self.glasinhalt.setEnabled(False)
            self.b_fenstereffekt.setEnabled(False)
            self.fenstereffekt_status.setText("Native Fenstereffekte sind im Server-Arbeitsplatz noch nicht verfügbar.")
            return
        self.fenstereffekt.setEnabled(True)
        modus = fensterglas_modus(self.fenstereffekt.currentData())
        gespeichert = getattr(self, "_gespeicherter_fenstereffekt", "aus")
        stufe = fensterglas_stufe(self.glasinhalt.currentData())
        stufe_anders = stufe != getattr(self, "_gespeicherte_glasstufe", "ausgewogen")
        self.glasinhalt.setEnabled(modus != "aus" and unterstuetzt(modus))
        self.b_fenstereffekt.setEnabled(
            (modus != gespeichert or (modus != "aus" and stufe_anders))
            and (modus == "aus" or unterstuetzt(modus)))
        if not unterstuetzt():
            text = "Native Fenstereffekte sind auf diesem System nicht verfügbar."
        elif modus != gespeichert:
            text = "Wird nach dem Speichern beim nächsten Start geladen."
        elif modus != "aus" and stufe_anders:
            text = "Inhaltsstufe speichern. Bei bereits aktivem Glas gilt sie sofort."
        else:
            glas = getattr(self.app, "fensterglas", None)
            if (glas.modus if glas else "aus") != gespeichert:
                text = "Gespeichert. Beim nächsten Start wird der Fenstereffekt geändert."
            elif glas and gespeichert != "aus":
                text = ("Nativer Effekt aktiv." if glas.aktiv else
                        "Nativer Effekt nicht aktiv. Die Oberfläche bleibt deckend.")
            else:
                text = "Native Fensterunschärfe mit gestuften Inhaltsflächen. Systemvorgaben werden berücksichtigt."
        if self._preference_provider is not None:
            text=text.replace("beim nächsten Start", "bei der nächsten Anmeldung bzw. beim Firmenwechsel")
            self.fenstereffekt.setToolTip("Natives Windows-Glas; Moduswechsel bei erneuter Anmeldung oder Firmenwechsel.")
        self.fenstereffekt_status.setText(text)

    def _fenstereffekt_speichern(self, _checked=False):
        p=self._preference_provider
        if p is not None and not (p.active and getattr(self.app,"server_glass_supported",False)):
            return
        modus = fensterglas_modus(self.fenstereffekt.currentData())
        if modus != "aus" and not unterstuetzt(modus):
            return
        try:
            stufe = fensterglas_stufe(self.glasinhalt.currentData())
            modus_key, stufe_key = fensterglas_schluessel()
            if p is not None:
                p.persist_glass(modus,stufe)
            else:
                from settings import load_settings, save_settings
                s = load_settings(include_secrets=False)
                s[modus_key] = modus
                s[stufe_key] = stufe
                save_settings(s)
        except (OSError, ValueError, RuntimeError) as exc:
            self._meld(f"Fenstereffekt nicht gespeichert: {exc}")
            return
        self._gespeicherter_fenstereffekt = modus
        self._gespeicherte_glasstufe = stufe
        glas = getattr(self.app, "fensterglas", None)
        if glas is not None and glas.modus == modus:
            glas.stufe_setzen(stufe)
        if self.owner is not None and isinstance(getattr(self.owner, "settings", None), dict):
            self.owner.settings.update({modus_key: modus, stufe_key: stufe})
        self._fenstereffekt_status()

    def _theme_aktivieren(self):
        auswahl = self._auswahl()
        if not auswahl:
            return
        quelle, kennung = auswahl
        t = theme_vorlage(kennung) if quelle == "vorlage" else self._theme_laden(kennung)
        if t:
            self._werte_in_ui(t, kennung if quelle == "vorlage" else "")
            self._live_anwenden()

    def _theme_name_erfragen(self, vorbelegung=""):
        from PySide6.QtWidgets import QInputDialog

        name, ok = QInputDialog.getText(self, "Theme speichern", "Name des Themes:",
                                        text=vorbelegung)
        return name.strip() if ok else ""

    def _theme_schreiben(self, t, name, *, ueberschreiben=False):
        p = self._preference_provider
        token = self._scope_token()
        fehler = self._validieren(t)
        if fehler:
            self._meld(fehler)
            return False
        if p is None:
            from core import database
            from core.theme import theme_pfad
            vorhanden = database.json_exists(theme_pfad(name))
        else:
            vorhanden = p.load_theme(name) is not None
        if not ueberschreiben and vorhanden:
            if QMessageBox.question(self, "Theme überschreiben", f"„{name}“ ersetzen?",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return False
        if not self._scope_unchanged(token):
            return False
        try:
            if p is not None:
                p.save_theme({**t, "name": name})
            else:
                theme_speichern({**t, "name": name})
        except (OSError, ValueError, RuntimeError) as exc:
            self._meld(f"Theme nicht gespeichert: {exc}")
            return False
        return True

    def _theme_speichern_unter(self):
        token = self._scope_token()
        name = self._theme_name_erfragen(self.e_name.text().strip() or "Mein Theme")
        if name and self._scope_unchanged(token) and self._theme_schreiben(self.aktuelles_theme(), name):
            self._vorlage = ""
            self.e_name.setText(name)
            self._themes_auffrischen(("eigen", name))
            self._meld(f"„{name}“ gespeichert. Noch nicht aktiviert.")

    def _theme_überschreiben(self):
        auswahl = self._auswahl()
        if auswahl and auswahl[0] == "eigen":
            name = auswahl[1]
            if self._theme_schreiben(self.aktuelles_theme(), name):
                self._vorlage = ""
                self.e_name.setText(name)
                self._themes_auffrischen(auswahl)
                self._live_anwenden()
                self._meld(f"„{name}“ gespeichert.")

    def _persistieren(self, name, kennung):
        p = self._preference_provider
        if p is not None:
            p.persist_selection(name, kennung)
            return
        from settings import load_settings, save_settings

        s = load_settings(include_secrets=False)
        if s.get("theme_aktiv") != name or s.get("theme_vorlage") != kennung:
            s.update(theme_aktiv=name, theme_vorlage=kennung)
            save_settings(s)
        if self.owner is not None and isinstance(getattr(self.owner, "settings", None), dict):
            self.owner.settings.update(theme_aktiv=name, theme_vorlage=kennung)

    def _speichern_aktivieren(self):
        token = self._scope_token()
        if not self._scope_unchanged(token):
            return
        t = self.aktuelles_theme()
        fehler = self._validieren(t)
        if fehler:
            self._meld(fehler)
            return
        vorlage = self._unveraenderte_vorlage(t)
        name = "" if vorlage else t["name"]
        if not vorlage:
            if not name or (self._vorlage and name == theme_vorlage(self._vorlage)["name"]):
                name = self._theme_name_erfragen(f"{name} (eigen)" if name else "Mein Theme")
            if not name or not self._scope_unchanged(token):
                return
            alt = self._theme_laden(name)
            if alt != {**t, "name": name} and not self._theme_schreiben(
                    t, name, ueberschreiben=bool(alt and self._auswahl() == ("eigen", name))):
                return
        try:
            self._persistieren(name, vorlage or "standard")
        except (OSError, ValueError, RuntimeError) as exc:
            self._meld(f"Theme nicht aktiviert: {exc}")
            return
        self.e_name.setText(name or t["name"])
        self._vorlage = vorlage
        self._themes_auffrischen(("vorlage", vorlage) if vorlage else ("eigen", name))
        self._live_anwenden()
        self._meld(f"„{name or t['name']}“ ist aktiv.")

    def _theme_loeschen(self):
        auswahl = self._auswahl()
        if not auswahl or auswahl[0] != "eigen":
            return
        name = auswahl[1]
        token = self._scope_token()
        if QMessageBox.question(self, "Theme löschen", f"„{name}“ wirklich löschen?",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        if not self._scope_unchanged(token):
            return
        p = self._preference_provider
        try:
            aktiv = self._lade_einstellungen().get("theme_aktiv") == name
            if p is not None:
                p.delete_theme(name)
            else:
                if aktiv:
                    self._persistieren("", "standard")
                theme_loeschen(name)
        except (OSError, ValueError, RuntimeError) as exc:
            self._meld(f"Theme konnte nicht gelöscht werden: {exc}")
            return
        if aktiv:
            self._gespeicherten_stand_laden()
        else:
            self._themes_auffrischen()
        self._meld(f"„{name}“ gelöscht.")

    def _theme_importieren(self):
        token = self._scope_token()
        pfad, _ = QFileDialog.getOpenFileName(self, "Theme importieren", "", "Theme-Dateien (*.json)")
        if not pfad or not self._scope_unchanged(token):
            return
        p = self._preference_provider
        def importieren(*, overwrite):
            if p is not None:
                return p.import_theme(pfad, overwrite=overwrite)
            return theme_importieren(pfad, ueberschreiben=overwrite)
        try:
            try:
                name, t = importieren(overwrite=False)
            except FileExistsError as exc:
                if QMessageBox.question(self, "Theme überschreiben", f"„{exc}“ ersetzen?",
                                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                    return
                if not self._scope_unchanged(token):
                    return
                name, t = importieren(overwrite=True)
        except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
            self._meld(f"Import fehlgeschlagen: {exc}")
            return
        self._themes_auffrischen(("eigen", name))
        self._werte_in_ui(t)
        self._live_anwenden()
        self._meld(f"„{name}“ importiert, noch nicht aktiviert.")

    def _theme_exportieren(self):
        token = self._scope_token()
        t = self.aktuelles_theme()
        fehler = self._validieren(t)
        if fehler:
            self._meld(fehler)
            return
        pfad, _ = QFileDialog.getSaveFileName(
            self, "Theme exportieren", f"theme_{t['name'] or 'standard'}.json", "Theme-Dateien (*.json)")
        if not pfad or not self._scope_unchanged(token):
            return
        try:
            theme_exportieren(t, pfad)
        except (OSError, ValueError) as exc:
            self._meld(f"Export fehlgeschlagen: {exc}")
            return
        self._meld("Theme exportiert.")
