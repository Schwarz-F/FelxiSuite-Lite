"""Vertragsentwurf als zweite Formularansicht im gemeinsamen Auftragsdialog."""
from contextlib import ExitStack

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSignalBlocker, Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QFormLayout, QHBoxLayout, QGroupBox, QLabel,
                               QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)

from core.storage import load_profiles
from core.vertragstypen import EIGENER_VERTRAG
from integrations.reportlab_designer.vendor import vertrags_demo
from services import vertragsklauseln
from ui.formular_zeitfelder import VertragsDatumEingabe
from ui.sizing import wrap_in_scroll
from ui.vertragsklauseln_editor import VertragsklauselnEditor
from ui.vertragsangaben_editor import VertragsangabenEditor
from ui.dokument_vertrag_designer_mixin import VertragsdokumentDesignerMixin


VERTRAG = "Vertrag"
DIENSTLEISTUNGSVERTRAG = "Dienstleistungsvertrag"
REISEVERTRAG = "Reisevertrag"


class AuftragsvertragMixin(VertragsdokumentDesignerMixin):
    def _vertrag_darf(self, recht):
        session = getattr(self.app, "session", None)
        return session is None or session.darf(recht)

    def _vertragsanlage_erlaubt(self):
        return (self._vertrag_darf("tab_uebersicht") and self._vertrag_darf("tab_vertraege")
                and self._vertrag_darf("akt_vertraege_entwurf"))

    def _reiseplanungsanlage_erlaubt(self):
        from core.doktypen import erstellbare_typen
        return (self._vertrag_darf("akt_dokument_erstellen")
                and "Reiseplanung" in erstellbare_typen(mit_auftrag=False))

    def _reisevertrag_erlaubt(self):
        return self._vertragsanlage_erlaubt() and (
            self._vertrag_darf("akt_vertraege_ausgabe") or self._reiseplanungsanlage_erlaubt())

    def _vertragsprofil(self):
        name = ((self._vorgegebenes_vertragsprofil or {}).get("profil_name")
                or self.app.tabs.company_pick.currentText())
        return next((p for p in load_profiles() if p["profil_name"] == name), None)

    def _vertrag_bearbeiter(self):
        session = getattr(self.app, "session", None)
        return (session.name or session.login) if session else "Lokal"

    def _vertragsanlage_aufbauen(self):
        inhalt = QWidget()
        darunter = QVBoxLayout(inhalt)
        darunter.setContentsMargins(0, 0, 0, 0)
        darunter.setSpacing(6)

        def gruppe(titel):
            box = QGroupBox(titel)
            darunter.addWidget(box)
            form = QFormLayout(box)
            form.setContentsMargins(6, 6, 6, 6)
            form.setVerticalSpacing(7)
            form.setHorizontalSpacing(8)
            form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            return box, form

        self.vertragsfelder = {}
        feldnamen = {}
        for key, label, _, pflicht in vertrags_demo.VERTRAGSFELDER:
            if key == "auftraggeber":
                self.vertragsfelder[key] = self.name_combo.lineEdit()
                continue
            if key == "leistung":
                feld = QPlainTextEdit(inhalt)
            elif key in ("beginn", "ende", "faellig"):
                feld = VertragsDatumEingabe(inhalt)
            else:
                feld = QLineEdit(inhalt)
            if key == "leistung":
                feld.setTabChangesFocus(True)
                feld.setMinimumHeight(76)
                feld.setMaximumHeight(120)
            else:
                feld.setMaxLength(160)
            feld.setAccessibleName(label)
            feld.textChanged.connect(self._vertragsfeld_geaendert)
            self.vertragsfelder[key] = feld
            feldnamen[key] = label + (" *" if pflicht else "")

        # Der Vertrag verwendet tatsächlich denselben Empfängerblock wie
        # das Standardformular, inklusive Kundenquelle, Nummer und Adresse.
        self._vertrags_empfaengergruppe = self.gb_e
        self._vertragskunde_knopf = self.b_empfaenger_auswaehlen
        self.vertrags_email = self.e_email
        self._vertrag_empfaenger_name_basis = ""
        self.name_combo.editTextChanged.connect(self._vertrag_empfaenger_name_geaendert)
        for widget in (self.e_kundennr, self.t_adresse, self.e_email, self.e_telefon):
            widget.textChanged.connect(self._vertrag_empfaenger_geaendert)
        for key in ("auftragnehmer", "bearbeiter"):
            self.vertragsfelder[key].hide()
        self._vertragsausgabe = self._ausgabe_combo()
        self._vertragsausgabe.insertItem(0, "Firmenstandard")
        self._vertragsausgabe.setCurrentIndex(0)
        self._vertragsausgabe.setAccessibleName("Ausgabetyp des Vertrags")
        self._vertragsausgabe.setToolTip("Firmenstandard oder einen vorhandenen Ausgabetyp mit Briefkopf auswählen.")
        self._vertragsausgabe.currentIndexChanged.connect(self._vertragsfeld_geaendert)
        self._vertragsausgabe_reise = QLabel("Aus der Reiseplanung")
        self._vertragsart = QComboBox()
        self._vertragsart.setAccessibleName("Vertragsart")
        from core.vertragstypen import allgemeine_vertragstypen
        typen = allgemeine_vertragstypen()
        historisch = (self._offene_vertragsakte or {}).get("typ")
        if historisch:
            typen.setdefault(historisch, {})
        for name in typen:
            self._vertragsart.addItem("Dienstleistung" if name == DIENSTLEISTUNGSVERTRAG else name,
                                      self._vertragsart_code(name))
        if self._reisevertrag_erlaubt():
            self._vertragsart.addItem("Reise", "reise")
        if not self._vertragsart.count():
            self.auftragsart.removeItem(self.auftragsart.findText(VERTRAG))
        self._vertragsart.currentIndexChanged.connect(self._vertragsart_gewechselt)
        kopf = self.gb_k.layout()
        kopf.insertRow(1, "Vertragsart:", self._vertragsart)
        kopf.insertRow(2, "Ausgabe:", self._vertragsausgabe)
        kopf.insertRow(3, "Vertragsnummer:", self.vertragsfelder["nummer"])
        kopf.insertRow(4, "Ausgabe:", self._vertragsausgabe_reise)
        kopf.insertRow(5, "Vertragstitel *:", self.vertragsfelder["titel"])
        self.vertragsfelder["titel"].setPlaceholderText("z. B. Individuelle Projektvereinbarung")
        for feld in (self._vertragsart, self._vertragsausgabe, self.vertragsfelder["nummer"],
                     self._vertragsausgabe_reise, self.vertragsfelder["titel"]):
            kopf.setRowVisible(feld, False)
        _, leistung = gruppe("Leistung und Konditionen")
        for key in ("leistung", "beginn", "ende", "preis", "faellig"):
            leistung.addRow(feldnamen[key] + ":", self.vertragsfelder[key])
        from ui.bedienhinweise import als_kurzinfo
        for schluessel in ("leistung", "beginn", "ende", "preis", "faellig"):
            als_kurzinfo(self.vertragsfelder[schluessel], "Pflichtangabe für die spätere Ausgabe; "
                         "ein Entwurf kann unvollständig gespeichert werden.")
        vertrags_host = QWidget()
        self._vertragsseite_layout = QVBoxLayout(vertrags_host)
        self._vertragsseite_layout.setContentsMargins(4, 4, 4, 4)
        self._vertragsseite = inhalt
        self._vertragsseite_layout.addWidget(inhalt)
        self._vertragsseite.hide()
        self._reisevertragsseite = self._reisefelder_aufbauen(inhalt)
        self._vertragsseite_layout.addWidget(self._reisevertragsseite)
        self._vertragsseite_layout.addStretch(1)
        self._reisevertragsseite.hide()
        self._vertrags_tab = wrap_in_scroll(vertrags_host)
        self._vertrags_tab.hide()
        self._vertragsklauseln_editor = VertragsklauselnEditor(bausteine_laden=self._vertragsklauseln_bibliothek)
        self._vertragsklauseln_editor.changed.connect(self._vertragsfeld_geaendert)
        self._vertragsklauseln_tab = wrap_in_scroll(self._vertragsklauseln_editor)
        self._vertragsklauseln_tab.hide()
        self._vertragsangaben_editor = VertragsangabenEditor(
            werte=self._vertragswerte, profil=self._vertragsprofil, vertragstyp=self._vertragstyp_name)
        self._vertragsangaben_editor.changed.connect(self._vertragsfeld_geaendert)
        self._vertragsangaben_tab = self._vertragsangaben_editor
        self._vertragsangaben_tab.hide()

        self._vertragsstatus = QLabel("PDF-Vorschau des Vertrags")
        self._vertragsstatus.setWordWrap(True)
        self._vertragsstatus.setProperty("uiStatus", "secondary")
        self._designer_right_host.layout().insertWidget(2, self._vertragsstatus)
        self._vertragsstatus.hide()
        self._vertragseditor_vorbereiten()
        if self._offene_vertragsakte:
            self._vertragsakte_laden()

    def _reisefelder_aufbauen(self, parent):
        seite = QWidget(parent)
        layout = QVBoxLayout(seite)
        layout.setContentsMargins(0, 0, 0, 0)
        box = QGroupBox("Reiseplanung")
        layout.addWidget(box)
        self._reiseform = form = QFormLayout(box)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self._reiseplanungswahl = QComboBox()
        self._reiseplanungswahl.setAccessibleName("Reiseplanung für den Vertrag")
        self._reiseplanungswahl.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._reiseplanungswahl.setMinimumContentsLength(18)
        form.addRow("Quelle:", self._reiseplanungswahl)
        self._reisewerte = {}
        for key, name in (("nummer", "Planungsnummer:"), ("kunde", "Kunde:"), ("ziel", "Reiseziel:"),
                          ("zeit", "Reisezeitraum:"), ("status", "Vertragsdaten:")):
            feld = QLabel()
            feld.setTextFormat(Qt.TextFormat.PlainText)
            feld.setWordWrap(True)
            self._reisewerte[key] = feld
            form.addRow(name, feld)
        self._reiseplanungsreferenz = self._reisewerte["nummer"]
        schritte = QGroupBox("Nächster Schritt")
        layout.addWidget(schritte)
        schritte_layout = QVBoxLayout(schritte)
        self._reiseablauf = QLabel()
        self._reiseablauf.setWordWrap(True)
        self._reiseablauf.setTextFormat(Qt.TextFormat.PlainText)
        schritte_layout.addWidget(self._reiseablauf)
        self._reiseplanungswahl.currentIndexChanged.connect(self._reiseauswahl_anzeigen)
        self._reiseplanauswahl = {}
        return seite

    def _gespeicherte_reiseplanungen(self):
        from core.firmen_snapshot import beleg_profilname, firmenprofil_index
        from core.storage import load_belege
        profil = self._vertragsprofil()
        if not profil:
            return []
        index = firmenprofil_index(load_profiles())
        return [r for r in load_belege(firmenmigration=False)
                if r.get("id") and r.get("typ") == "Reiseplanung"
                and r.get("status") not in ("storniert", "abgebrochen")
                and beleg_profilname(r, index) == profil["profil_name"]]

    def _reiseplanungswahl_laden(self, bevorzugt=None):
        auswahl = self._reiseplanungswahl
        if bevorzugt is None:
            bevorzugt = auswahl.currentData() if auswahl.count() else self._reiseplanung_vorlage.get("id")
        quelle = self._gespeicherte_reiseplanungen() if self._vertrag_darf("akt_vertraege_ausgabe") else []
        self._reiseplanauswahl = {r["id"]: r for r in quelle}
        with QSignalBlocker(auswahl):
            auswahl.clear()
            if self._reiseplanungsanlage_erlaubt():
                auswahl.addItem("Neue Reiseplanung anlegen", "")
            if bevorzugt and bevorzugt not in self._reiseplanauswahl:
                auswahl.addItem("Zugeordnete Planung ist hier nicht verfügbar", bevorzugt)
            for record in sorted(quelle, key=lambda r: str(r.get("rechnungsnummer") or ""), reverse=True):
                kunde = str((record.get("empfaenger") or {}).get("name") or "")
                nummer = str(record.get("rechnungsnummer") or "")
                auswahl.addItem(" · ".join(filter(None, (nummer or "Reiseplanung", kunde))), record["id"])
            if not auswahl.count():
                auswahl.addItem("Keine verfügbare Reiseplanung", None)
            if bevorzugt is not None:
                auswahl.setCurrentIndex(max(0, auswahl.findData(bevorzugt)))
            auswahl.setEnabled(auswahl.count() > 1)
        self._reiseauswahl_anzeigen()

    def _reiseauswahl_anzeigen(self, *_):
        if not getattr(self, "_reisevertragsmodus", False):
            return
        from core import reisevertrag
        auswahl = self._reiseplanungswahl.currentData()
        planung = self._reiseplanauswahl.get(auswahl)
        werte = (planung or {}).get("formular_werte") or {}
        beginn, ende = (str(werte.get(k) or "").strip() for k in ("reise.beginn", "reise.ende"))
        aktiv = bool(planung and reisevertrag.aktiv(planung))
        daten = {
            "nummer": str((planung or {}).get("rechnungsnummer") or ""),
            "kunde": str(((planung or {}).get("empfaenger") or {}).get("name") or ""),
            "ziel": str(werte.get("reise.ziel") or ""),
            "zeit": " bis ".join(filter(None, (beginn, ende))),
            "status": ("Verbindliches Angebot vorbereitet" if aktiv else "Verbindliches Angebot noch nicht vorbereitet")
                      if planung else "",
        }
        for key, feld in self._reisewerte.items():
            feld.setText(daten[key])
            self._reiseform.setRowVisible(feld, bool(daten[key]))
        darf_bearbeiten = getattr(self.app, "_aktion_erlaubt", lambda _key: False)("auftraege.bearbeiten")
        if planung:
            self.btn_ok.setText("Reisevertrag prüfen …")
            self._reiseablauf.setText(
                "Prüfe die PDF-Fassung vor der Ausgabe. Nutze „Planung speichern“, um Änderungen zu übernehmen."
                if aktiv else "Ergänze die fehlenden Angaben in den Planungstabs. Die Angebotsart steht unter Allgemein.")
        elif auswahl:
            self.btn_ok.setText("Zuordnung prüfen …")
            self._reiseablauf.setText("Wähle ggf. oben zuerst das Unternehmen der zugeordneten Reiseplanung.")
        else:
            self.btn_ok.setText("Reiseplanung öffnen …")
            self._reiseablauf.setText("Lege zuerst die Reiseplanung an. Die Angebotsart steht unter Allgemein, direkt "
                                     "unter dem Dokumenttyp. Die Planung allein legt noch keinen Vertrag an."
                                     if auswahl == "" else
                                     "Für dieses Unternehmen liegt keine auswählbare Reiseplanung vor.")
        self.btn_ok.setEnabled(bool(auswahl is not None))
        self._reiseplanungsdetails_laden(planung, darf_bearbeiten)
        self._reisevertrag_preview()

    def _reiseplanungsdetails_laden(self, planung, darf_bearbeiten):
        from copy import deepcopy
        from core.storage import data_dir
        tabs = self.form_tabs
        editor = getattr(self, "_reiseplanungseditor", None)
        if (editor and editor._dirty and (not planung or planung["id"] != editor.rec["id"])):
            index = self._reiseplanungswahl.findData(editor.rec["id"])
            if index >= 0 and editor.rec["id"] in self._reiseplanauswahl:
                with QSignalBlocker(self._reiseplanungswahl):
                    self._reiseplanungswahl.setCurrentIndex(index)
                self._reiseauswahl_anzeigen()
            QMessageBox.information(self, "Planungsdetails", "Speichere oder verwirf zuerst die geänderten Planungsdetails.")
            return
        if editor and planung and planung["id"] == editor.rec["id"]:
            self._reiseplanungsseiten_anzeigen(True, darf_bearbeiten)
            return
        for seite in getattr(self, "_reiseplanungsseiten", ()):
            index = tabs.indexOf(seite)
            if index >= 0:
                tabs.removeTab(index)
            seite.deleteLater()
        self._reiseplanungsseiten = []
        self._reiseplanungsdetails = None
        aktionen = getattr(self, "_reiseplanungsaktionen", None)
        if aktionen is not None:
            aktionen.hide()
        if editor:
            editor._prev_timer.stop()
            editor.deleteLater()
        self._reiseplanungseditor = None
        if not planung:
            return

        editor = type(self)(self.app, "Reiseplanung", rec=deepcopy(planung), parent=self)
        editor._reiseplanungs_formstand = editor._reiseplanungs_stand()
        editor._reiseplanungs_host = self
        editor._prev_timer.stop()
        self._reiseplanungseditor = editor
        self._reiseplanungs_basis = deepcopy(planung)
        self._reiseplanungs_datenprofil = data_dir()
        quelle = editor.form_tabs
        for _ in range(quelle.count()):
            seite = quelle.widget(0)
            titel = quelle.tabText(0)
            quelle.removeTab(0)
            tabs.addTab(seite, titel)
            self._reiseplanungsseiten.append(seite)
        # Native Pflichtfeldnavigation und Sichtbarkeitsregeln arbeiten nun
        # direkt mit den Seiten im gemeinsamen Register.
        editor.form_tabs = tabs
        self._reiseplanungsdetails = self._reiseplanungsseiten[0] if self._reiseplanungsseiten else None
        if aktionen is None:
            aktionen = self._reiseplanungsaktionen = QWidget()
            zeile = QHBoxLayout(aktionen)
            zeile.setContentsMargins(0, 0, 0, 0)
            for name, funktion in (("Planung speichern", self._reiseplanungsdetails_speichern),
                                  ("Verwerfen", self._reiseplanungsdetails_verwerfen)):
                knopf = QPushButton(name)
                knopf.setAutoDefault(False)
                knopf.setProperty("class", "secondary" if name == "Planung speichern" else "ghost")
                knopf.clicked.connect(funktion)
                zeile.addWidget(knopf)
            zeile.addStretch()
            tabs.parentWidget().layout().addWidget(aktionen)
        self._reiseplanungsseiten_anzeigen(True, darf_bearbeiten)

    def _reiseplanungsseiten_anzeigen(self, sichtbar, bearbeitbar=False):
        for seite in getattr(self, "_reiseplanungsseiten", ()):
            index = self.form_tabs.indexOf(seite)
            if index >= 0:
                self.form_tabs.setTabVisible(index, sichtbar)
                seite.setEnabled(bearbeitbar)
        if sichtbar and self._reiseplanungseditor:
            self._reiseplanungseditor._formular_sichtbarkeit_aktualisieren()
        aktionen = getattr(self, "_reiseplanungsaktionen", None)
        if aktionen is not None:
            aktionen.setVisible(sichtbar and bearbeitbar)

    def _reiseplanungsdetails_verwerfen(self):
        editor = getattr(self, "_reiseplanungseditor", None)
        if not editor or not editor._dirty:
            return
        if QMessageBox.question(self, "Planungsdetails", "Ungespeicherte Planungsänderungen verwerfen?",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        editor._dirty = False
        ident = self._reiseplanungswahl.currentData()
        self._reiseplanungsdetails_laden(None, False)
        self._reiseplanungswahl_laden(ident)
        if self._reiseplanungseditor:
            self.form_tabs.setCurrentWidget(self._reiseplanungsdetails)

    def _reiseplanungsdetails_speichern(self):
        from copy import deepcopy
        from core.storage import data_dir
        editor = getattr(self, "_reiseplanungseditor", None)
        if not editor or not getattr(self.app, "_aktion_erlaubt", lambda _key: False)("auftraege.bearbeiten"):
            return False
        if not editor._dirty:
            return True
        aktuell = self._zugeordnete_reiseplanung()
        live = next((r for r in self.app.belege_records if r.get("id") == editor.rec["id"]), None)
        if data_dir() != self._reiseplanungs_datenprofil or aktuell != self._reiseplanungs_basis or live != aktuell:
            QMessageBox.warning(self, "Reiseplanung geändert",
                                "Die Planung wurde inzwischen geändert. Öffne den Dialog neu, bevor du sie speicherst.")
            return False
        if editor.cfg.get("bearbeiten_storno_pflicht"):
            QMessageBox.warning(self, "Reiseplanung", "Diese Planungsart verlangt eine Stornierung und muss separat bearbeitet werden.")
            return False
        editor.created_record = None
        editor.rec = live
        editor._speichern_geschuetzt()
        if not editor.created_record:
            return False
        ident = aktuell["id"]
        editor.rec = editor.created_record
        editor._reiseplanungs_formstand = editor._reiseplanungs_stand()
        self._reiseplanungs_basis = deepcopy(self._zugeordnete_reiseplanung())
        self._reiseplanungswahl_laden(ident)
        return True

    def _reisevertrag_preview(self):
        from core import reisevertrag
        from html import escape
        planung = self._reiseplanauswahl.get(self._reiseplanungswahl.currentData())
        if not planung:
            self._vertrags_pdf_leeren()
            self._vertragsstatus.setStyleSheet("")
            self._vertragsstatus.setText("Wähle eine Reiseplanung für die Vorschau.")
            self._vertragsstatus.setToolTip("")
            return
        try:
            editor = getattr(self, "_reiseplanungseditor", None)
            if editor and editor._dirty and editor.rec["id"] == planung["id"]:
                planung = editor._pseudo_record()
            try:
                version = reisevertrag.vorschau_aus_planung(planung)
            except reisevertrag.ReiseangebotsdatenFehlen as exc:
                from pdfs.reisevertrag import render_planungsentwurf
                self._vertrags_pdf_laden(render_planungsentwurf(planung, self._vertragsprofil()))
                fehlend = str(exc).split("\n\n", 1)[-1]
                self._vertragsstatus.setStyleSheet("color: #d9a441; font-size: 12px;")
                self._vertragsstatus.setText("Entwurf · Zur Ausgabe fehlt:\n" + fehlend)
                self._vertragsstatus.setToolTip(escape(fehlend).replace("\n", "<br>"))
            else:
                self._vertrags_pdf_laden(reisevertrag.angebot_pdf_bytes(version))
                self._vertragsstatus.setStyleSheet("")
                self._vertragsstatus.setText("Reisevertrag · Vorschau")
                self._vertragsstatus.setToolTip("")
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
            self._vertrags_pdf_leeren()
            self._vertragsstatus.setStyleSheet("color: #d9a441; font-size: 12px;")
            self._vertragsstatus.setText("Vorschau nicht möglich: " + str(exc))

    def _vertragsakte_laden(self):
        from copy import deepcopy
        entwurf = self._offene_vertragsakte["entwurf"]
        self._vertragsangaben_editor.laden(entwurf.get("angaben"))
        for key, feld in self.vertragsfelder.items():
            if key == "auftraggeber":
                continue
            with QSignalBlocker(feld):
                if isinstance(feld, QPlainTextEdit):
                    feld.setPlainText(entwurf["werte"].get(key, ""))
                else:
                    feld.setText(entwurf["werte"].get(key, ""))
        self.vertragsfelder["nummer"].setReadOnly(True)
        daten = (entwurf.get("empfaenger_daten") or {}) | (entwurf.get("empfaenger_kontakt") or {})
        with ExitStack() as blocker:
            for feld in (self.name_combo, self.e_email, self.e_kundennr, self.t_adresse, self.e_telefon):
                blocker.enter_context(QSignalBlocker(feld))
            self.name_combo.setEditText(entwurf["werte"].get("auftraggeber", ""))
            self.e_kundennr.setText(daten.get("kundennr", ""))
            self.t_adresse.setPlainText("\n".join(daten.get("adresse_zeilen") or []))
            self.vertrags_email.setText(entwurf.get("empfaenger", ""))
            self.e_telefon.setText(daten.get("telefon", ""))
        self._empfaenger_auswahl_id = daten.get("objekt_id", "")
        self._vertrag_empfaenger_name_basis = self.name_combo.currentText().strip()
        self._vertragsdokument_spec = deepcopy(entwurf.get("dokument_spec"))
        self._vertragsklauseln_editor.laden(entwurf.get("klauseln") or [])
        ausgabe = deepcopy(entwurf.get("ausgabe"))
        if ausgabe:
            combo = self._vertragsausgabe
            index = next((i for i in range(1, combo.count())
                          if combo.itemData(i) == ausgabe), -1)
            with QSignalBlocker(combo):
                if index < 0:
                    name = ausgabe.get("label") or ("Digital" if ausgabe.get("art") == "digital" else "Brief")
                    revision = ausgabe.get("format_revision")
                    combo.addItem(f"{name} (gespeichert v{revision})" if revision else name, ausgabe)
                    index = combo.count() - 1
                combo.setCurrentIndex(index)
        self._vertragsdefaults_befuellt = True

    def _vertragsangaben_daten(self):
        return self._vertragsangaben_editor.daten()

    def _vertragsklauseln_daten(self):
        return self._vertragsklauseln_editor.daten()

    def _vertragsklauseln_bibliothek(self):
        from services import vertragsakte
        from integrations.reportlab_designer.vendor import vertragsbausteine
        profil = self._vertragsprofil_start
        eigene = (vertragsbausteine.eigene_bausteine(vertragsakte.firmenbibliothek(profil)) if profil else ())
        return vertragsbausteine.BAUSTEINE + tuple(eigene)

    def _vertragskunde_waehlen(self, *, parent=None):
        return self._kunde_waehlen(parent=parent)

    def _vertragskunde_uebernehmen(self, kunde):
        self._kunde_uebernehmen(kunde)

    def _vertrag_empfaenger_name_geaendert(self, name):
        if not self._vertragsmodus:
            return
        basis = self._vertrag_empfaenger_name_basis
        if basis and basis != name.strip():
            # Manuell geänderter Name darf keine Anschrift oder Kundennummer
            # einer vorher gewählten Person übernehmen.
            self._vertrag_empfaenger_name_basis = ""
            self._empfaenger_auswahl_id = ""
            self._kunden_stamm_basis = None
            for feld in (self.e_kundennr, self.t_adresse, self.e_email, self.e_telefon):
                with QSignalBlocker(feld):
                    feld.clear()
        self._vertragsfeld_geaendert()

    def _vertrag_empfaenger_geaendert(self, *_):
        if self._vertragsmodus:
            self._vertragsfeld_geaendert()

    @property
    def _vertrags_empfaenger_snapshot(self):
        daten = self._empfaenger()
        if not daten["name"]:
            return None
        # Der bisherige Adressblock bleibt das PDF-Binding. Kundennummer und
        # Telefon werden für die echten Folgebelege am Vertrag erhalten.
        basis = getattr(self, "_kunden_stamm_basis", None)
        if basis and basis.get("objekt_id") == daten["objekt_id"] and basis.get("kundennr") != daten["kundennr"]:
            daten["objekt_id"] = ""
        return {key: wert for key, wert in daten.items() if wert and key != "quelle"}

    def _vertrag_empfaenger_einbetten(self, aktiv):
        gruppe = self.gb_e
        if aktiv:
            self._vertrag_empfaenger_alt = gruppe.parentWidget()
            self._vertrag_empfaenger_index = self._vertrag_empfaenger_alt.layout().indexOf(gruppe)
            self._vertrag_empfaenger_sichtbar = not gruppe.isHidden()
            self._vertragsseite.layout().insertWidget(0, gruppe, 0, Qt.AlignTop)
            gruppe.show()
        else:
            alter_host = self._vertrag_empfaenger_alt
            if self._vertrag_empfaenger_index >= 0:
                alter_host.layout().insertWidget(self._vertrag_empfaenger_index, gruppe, 0, Qt.AlignTop)
                gruppe.setVisible(self._vertrag_empfaenger_sichtbar)
            else:
                gruppe.setParent(alter_host)
                gruppe.hide()

    def _vertragsfeld_geaendert(self, *_):
        self._mark_dirty()
        self._contract_dirty = True
        self._vertragsstatus.setText("Vorschau wird aktualisiert …")
        if hasattr(self, "_vertragsangaben_editor"):
            self._vertragsangaben_editor.hinweise_anzeigen()
        if self._vertragsmodus and not self._reisevertragsmodus:
            self._prev_timer.start(300)

    def _vertragsausgabe_wahl(self):
        if self._vertragsausgabe.currentIndex() == 0:
            return None
        return self._ausgabe_wahl_aus_combo(self._vertragsausgabe)

    def _vertragswerte(self):
        return {key: feld.toPlainText() if isinstance(feld, QPlainTextEdit) else feld.text()
                for key, feld in self.vertragsfelder.items()
                if key != "titel" or self._vertragstyp_name() == EIGENER_VERTRAG}

    def _vertragsformular_umhaengen(self, aktiv):
        self._vertrag_empfaenger_einbetten(aktiv)
        tabs = self.form_tabs
        form = self.gb_k.layout()
        if aktiv:
            self._vertragskopf_alt = self.gb_k.parentWidget()
            self._vertragskopf_index = self._vertragskopf_alt.layout().indexOf(self.gb_k)
            self._vertragskopf_zeilen = [form.isRowVisible(row) for row in range(form.rowCount())]
            self._vertragsseite_layout.insertWidget(0, self.gb_k)
            for row in range(1, form.rowCount()):
                form.setRowVisible(row, False)
            self._vertrags_tabs_alt = [(tabs.widget(i), tabs.isTabVisible(i)) for i in range(tabs.count())]
            index = tabs.addTab(self._vertrags_tab, "Allgemein")
            tabs.setCurrentIndex(index)
            for widget, _ in self._vertrags_tabs_alt:
                tabs.setTabVisible(tabs.indexOf(widget), False)
            self.gb_k.show()
        else:
            self._vertragskopf_alt.layout().insertWidget(self._vertragskopf_index, self.gb_k)
            for row, sichtbar in enumerate(self._vertragskopf_zeilen):
                form.setRowVisible(row, sichtbar)
            klauseln = tabs.indexOf(self._vertragsklauseln_tab)
            if klauseln >= 0:
                tabs.removeTab(klauseln)
            angaben = tabs.indexOf(self._vertragsangaben_tab)
            if angaben >= 0:
                tabs.removeTab(angaben)
            tabs.removeTab(tabs.indexOf(self._vertrags_tab))
            for widget, sichtbar in self._vertrags_tabs_alt:
                i = tabs.indexOf(widget)
                if i >= 0:
                    tabs.setTabVisible(i, sichtbar)

    @staticmethod
    def _vertragsart_code(typ):
        return {DIENSTLEISTUNGSVERTRAG: "dienst", REISEVERTRAG: "reise"}.get(typ, typ)

    def _vertragstyp_name(self):
        daten = self._vertragsart.currentData()
        return {"dienst": DIENSTLEISTUNGSVERTRAG, "reise": REISEVERTRAG}.get(daten, daten)

    def _vertragsart_gewechselt(self, *_):
        if self.auftragsart.currentText() == VERTRAG:
            self._vertragsmodus_wechseln(True, reise=self._vertragsart.currentData() == "reise")

    def _vertragsnummer_vorschlagen(self, profil):
        from services import vertragsakte
        from core.doktypen import doktyp
        from core.storage import peek_fortlaufend
        from core.vertragstypen import allgemeine_vertragstypen
        typ = self._vertragstyp_name()
        cfg = allgemeine_vertragstypen(nur_aktive=False).get(typ) or doktyp(typ)
        belegt = {str(akte.get("nummer") or "").casefold() for akte in vertragsakte.akten(profil).values()}
        if cfg.get("nummernkreis") == "fortlaufend":
            prefix, _, stand = peek_fortlaufend(cfg.get("prefix") or "V").rpartition("-")
            # Firmenakten separat berücksichtigen; die Vorschau reserviert keine Nummer.
            hoechste = int(stand) - 1
            for nummer in belegt:
                art, _, suffix = nummer.rpartition("-")
                if art == prefix.casefold() and suffix.isascii() and suffix.isdigit() and len(suffix) < 20:
                    hoechste = max(hoechste, int(suffix))
            return f"{prefix}-{hoechste + 1:04d}"
        if cfg.get("historische_auftragsart"):
            from datetime import datetime
            basis = f"{cfg['prefix']}-{datetime.now():%Y%m%d-%H%M%S}"
        else:
            basis = self.app._make_belegnr(typ)
        nummer, suffix = basis, 1
        while nummer.casefold() in belegt:
            suffix += 1
            nummer = f"{basis}-{suffix:02d}"
        return nummer

    def _vertragsmodus_wechseln(self, aktiv, reise=False):
        if aktiv and not reise:
            typ = self._vertragstyp_name()
            vorher = getattr(self, "_layout_vertragstyp", None)
            if vorher and vorher != typ:
                if not self._vertragseditor_pruefen(vorschau=False):
                    with QSignalBlocker(self._vertragsart):
                        self._vertragsart.setCurrentIndex(self._vertragsart.findData(self._vertragsart_code(vorher)))
                    QMessageBox.warning(self, "Vertragsart",
                                        "Speichere zuerst die offene Dokumenteditor-Fassung.")
                    return
                self._vertragseditor_schliessen()
                layout_kopien = getattr(self, "_layout_vertragsarten", {})
                layout_kopien[vorher] = self._vertragsdokument_spec
                self._vertragsdokument_spec = layout_kopien.get(typ)
                self._layout_vertragsarten = layout_kopien
            self._layout_vertragstyp = typ
        vorher_aktiv = self._vertragsmodus
        self._vertragsmodus = aktiv
        self._reisevertragsmodus = reise if aktiv else False
        if not (aktiv and reise):
            self._reiseplanungsseiten_anzeigen(False)
        if vorher_aktiv != aktiv:
            self._vertragsformular_umhaengen(aktiv)
        if not aktiv:
            self.anhaenge_editor._nur_mail = False
        self._vertragsseite.setVisible(aktiv and not reise)
        self._reisevertragsseite.setVisible(aktiv and reise)
        if aktiv:
            tabs = self.form_tabs
            klauseln = tabs.indexOf(self._vertragsklauseln_tab)
            if klauseln < 0 and not reise:
                klauseln = tabs.insertTab(tabs.indexOf(self._vertrags_tab) + 1, self._vertragsklauseln_tab, "Klauseln")
            if klauseln >= 0:
                tabs.setTabVisible(klauseln, not reise)
            angaben = tabs.indexOf(self._vertragsangaben_tab)
            if angaben < 0 and not reise:
                angaben = tabs.insertTab(klauseln + 1, self._vertragsangaben_tab, "Vertragsangaben")
            if angaben >= 0:
                tabs.setTabVisible(angaben, not reise)
            tabs.setTabText(tabs.indexOf(self._vertrags_tab), "Auftrag" if reise else "Allgemein")
            if reise:
                tabs.setCurrentWidget(self._vertrags_tab)
            kopf = self.gb_k.layout()
            kopf.setRowVisible(self._vertragsart, True)
            kopf.setRowVisible(self._vertragsausgabe, not reise)
            kopf.setRowVisible(self.vertragsfelder["nummer"], not reise)
            kopf.setRowVisible(self._vertragsausgabe_reise, reise)
            kopf.setRowVisible(self.vertragsfelder["titel"], not reise and self._vertragstyp_name() == EIGENER_VERTRAG)
            self._prev_timer.stop()
            self._docx_prev_gen += 1
            self._preview_pending_docx = None
            self._vertragsstatus.show()
            self._vertragsmodus_aktionen()
            anlagen = self.anhaenge_editor
            anlagen._nur_mail = bool(not reise)
            if tabs.indexOf(anlagen) >= 0:
                tabs.setTabVisible(tabs.indexOf(anlagen), not reise)
            if reise:
                self.setWindowTitle("Auftrag erstellen · Reisevertrag")
                self._reiseplanungswahl_laden()
                from ui.document_editor_layout import fit_editor_preview
                fit_editor_preview(self)
                return
            self.btn_ok.setEnabled(True)
            self._vertragsprofil_start = self._vertragsprofil()
            if self._vertragsprofil_start:
                profil = self._vertragsprofil_start
                if not self._offene_vertragsakte:
                    typ = self._vertragstyp_name()
                    nummer = self.vertragsfelder["nummer"]
                    if typ != getattr(self, "_nummer_auto_typ", None):
                        vorschlag = getattr(self, "_nummer_auto_wert", "")
                        if nummer.text() == vorschlag:
                            vorschlag = self._vertragsnummer_vorschlagen(profil)
                            with QSignalBlocker(nummer):
                                nummer.setText(vorschlag)
                            self._nummer_auto_wert = vorschlag
                        self._nummer_auto_typ = typ
                if not getattr(self, "_vertragsdefaults_befuellt", False):
                    defaults = {"auftragnehmer": profil.get("name") or profil["profil_name"],
                                "bearbeiter": self._vertrag_bearbeiter()}
                    for key, wert in defaults.items():
                        feld = self.vertragsfelder[key]
                        if not feld.text():
                            with QSignalBlocker(feld):
                                feld.setText(wert)
                    self._vertragsdefaults_befuellt = True
            self._vertragsmodus_aktionen()
            self.setWindowTitle(("Auftrag bearbeiten" if self._offene_vertragsakte else "Auftrag erstellen")
                                + " · " + self._vertragstyp_name())
            self.btn_ok.setText("Vertragsentwurf speichern")
            self._vertragsangaben_editor.hinweise_anzeigen()
            self._vertrags_preview()
        else:
            self.btn_ok.setEnabled(True)
            self._vertragsstatus.hide()
            self._vertrags_pdf_leeren()
            self._preview_reportlab_signature = None
            self._bon_only_ui_aktualisieren()
            self.b_reportlab_dokument.setText(self._reportlab_normaltext)
            self.b_reportlab_dokument.setToolTip(self._reportlab_normalhinweis)
            self.b_reportlab_dokument.setEnabled(True)
            self._word_button_aktualisieren()
        from ui.document_editor_layout import fit_editor_preview
        fit_editor_preview(self)

    def _vertragsmodus_aktionen(self):
        reise = self._reisevertragsmodus
        self.btn_bon_prev.hide()
        self.bon_preview.hide()
        self.b_word.hide()
        if self.pdf_preview_host is not None:
            self.pdf_preview_host.show()
        self.b_reportlab_dokument.setText("Im Dokumenteditor bearbeiten")
        self.b_reportlab_dokument.setToolTip("Nur diesen Vertragsentwurf im ReportLab-Dokumenteditor gestalten.")
        self.b_reportlab_dokument.setVisible(not reise)
        self.b_reportlab_dokument.setEnabled(bool(getattr(self, "_vertragsprofil_start", None) and
                                                      self._vertragsanlage_erlaubt()))

    def _vertrags_preview(self):
        from services import vertragsakte
        profil = self._vertragsprofil_start
        if not profil:
            self._vertrags_pdf_leeren()
            self._vertragsstatus.setText("Bitte zuerst ein Unternehmen auswählen.")
            return
        try:
            _, vorlage = vertragsakte.vorlage_fuer(profil, vertragstyp=self._vertragstyp_name())
            spec = self._vertrags_entwurfsspec_oder_vorlage(vorlage["spec"])
            if not getattr(self, "_vertragsklauseln_eingerichtet", False):
                basis, klauseln = vertragsklauseln.standardklauseln_uebernehmen(
                    spec, self._vertragsklauseln_daten())
                if basis is not spec:
                    self._vertragsdokument_spec = basis
                    self._vertragsklauseln_editor.laden(klauseln)
                    spec = basis
                self._vertragsklauseln_eingerichtet = True
            werte = self._vertragswerte()
            beispiel = {}
            if not spec.get("_vertrag_editor_bindestand"):
                beispielwerte = vertrags_demo.beispielwerte()
                if "titel" in werte:
                    beispielwerte["titel"] = vertrags_demo.TITEL_FELD[2]
                for key, wert in beispielwerte.items():
                    if key in werte and not werte[key].strip():
                        beispiel[key] = wert
            spec = vertragsklauseln.einsetzen(spec, self._vertragsklauseln_daten())
            self._vertragsklauseln_editor.nummern_anzeigen(spec)
            pdf = vertragsakte.vertrag_pdf_bytes(profil, spec, werte | beispiel,
                                                  empfaenger=self._vertrags_empfaenger_snapshot,
                                                  ausgabe=self._vertragsausgabe_wahl(),
                                                  angaben=self._vertragsangaben_daten(),
                                                  vertragstyp=self._vertragstyp_name())
            self._vertrags_pdf_laden(pdf)
            self._vertragsstatus.setText("PDF-Vorschau mit Beispielwerten für leere Felder" if beispiel
                                         else "PDF-Vorschau mit den eingegebenen Vertragsdaten")
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
            self._vertrags_pdf_leeren()
            self._vertragsstatus.setText("Vorschau nicht möglich: " + str(exc))

    def _vertrags_pdf_leeren(self):
        if self._pdf_doc is not None:
            if self._pdf_raster:
                self._pdf_doc._leeren()
            else:
                self._pdf_doc.close()
        puffer = getattr(self, "_vertrags_preview_buffer", None)
        if puffer is not None:
            puffer.deleteLater()
            self._vertrags_preview_buffer = None
        if self.preview is not None:
            self.preview.clear()

    def _vertrags_pdf_laden(self, pdf):
        self._vertrags_pdf_leeren()
        if self._pdf_doc is None:
            self.preview.setPlainText("Die PDF-Vorschau ist auf diesem Gerät nicht verfügbar.")
        elif self._pdf_raster:
            self._pdf_doc.load(pdf)
        else:
            puffer = QBuffer(self)
            puffer.setData(QByteArray(pdf))
            puffer.open(QIODevice.ReadOnly)
            self._vertrags_preview_buffer = puffer
            self._pdf_doc.load(puffer)

    def _passenden_dokumenteditor_oeffnen(self):
        if self._vertragsmodus:
            if not self._reisevertragsmodus:
                self._vertragsdokument_bearbeiten()
        else:
            self._im_reportlab_dokument_editor()

    def _zugeordnete_reiseplanung(self, *, firmencheck=True):
        from core.storage import load_belege

        ident = self._reiseplanungswahl.currentData()
        if not ident:
            return None
        if firmencheck:
            return next((r for r in self._gespeicherte_reiseplanungen() if r["id"] == ident), None)
        return next((r for r in load_belege(firmenmigration=False)
                     if r.get("id") == ident and r.get("typ") == "Reiseplanung"
                     and r.get("status") not in ("storniert", "abgebrochen")), None)

    def _reisevertrag_oeffnen(self):
        if not self._reisevertrag_erlaubt():
            QMessageBox.warning(self, "Reisevertrag", "Keine Berechtigung für die Reiseplanung.")
            return
        if not self._vertragsprofil():
            QMessageBox.warning(self, "Reisevertrag", "Bitte zuerst ein Unternehmen auswählen.")
            return
        if self._reiseplanungswahl.currentData():
            if not self._vertrag_darf("akt_vertraege_ausgabe"):
                QMessageBox.warning(self, "Reisevertrag", "Dir fehlt das Recht, Vertragsfassungen auszugeben.")
                return
            planung = self._zugeordnete_reiseplanung()
            if not planung:
                hinweis = ("Wähle oben zuerst das Unternehmen der Reiseplanung."
                           if self._zugeordnete_reiseplanung(firmencheck=False)
                           else "Die zugeordnete Reiseplanung ist hier nicht mehr verfügbar.")
                QMessageBox.warning(self, "Reisevertrag", hinweis)
                return
            editor = getattr(self, "_reiseplanungseditor", None)
            if editor and editor._dirty:
                QMessageBox.information(self, "Reisevertrag", "Übernimm deine Änderungen zuerst mit „Planung speichern“.")
                self.form_tabs.setCurrentWidget(self._reiseplanungsdetails)
                return
            from ui.reisevertrag_workflow import reisevertrag_aus_planung
            version = reisevertrag_aus_planung(self.app, planung, self)
            if version is not None:
                self.created_reisevertrag = version
                self.created_record = planung
                self._dirty = self._contract_dirty = False
                self.accept()
            return
        if self._reiseplanungswahl.currentData() is None or not self._reiseplanungsanlage_erlaubt():
            return
        dialog = self._reiseplanungsdialog()
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.created_record:
            self.created_record = dialog.created_record
            self._dirty = self._contract_dirty = False
            self.accept()

    def _reiseplanungsdialog(self):
        return type(self)(self.app, "Reiseplanung", parent=self)

    def _vertragsentwurf_speichern(self):
        from services import vertragsakte
        if not self._vertragsanlage_erlaubt():
            QMessageBox.warning(self, "Vertragsentwurf", "Keine Berechtigung für die Vertragsanlage.")
            return False
        profil = self._vertragsprofil_start
        if not profil or profil != self._vertragsprofil():
            QMessageBox.warning(self, "Vertragsentwurf", "Bitte das Unternehmen wählen und den Dialog erneut öffnen.")
            return False
        try:
            if not self._vertragseditor_pruefen(vorschau=False):
                QMessageBox.warning(self, "Vertragsentwurf",
                                    "Bitte korrigiere und speichere zuerst die offene Dokumenteditor-Fassung.")
                return False
            _, vorlage = vertragsakte.vorlage_fuer(profil, vertragstyp=self._vertragstyp_name())
            dokument_spec = (self._vertrags_entwurfsspec_oder_vorlage(vorlage["spec"])
                             if self._vertragsdokument_spec else None)
            akte = self._offene_vertragsakte or {}
            self.created_contract_id = vertragsakte.entwurf_speichern(
                profil, self._vertragswerte(), self.vertrags_email.text(), self._vertrag_bearbeiter(),
                ident=akte.get("id"), erwartet=akte.get("stand"),
                ausgabe=self._vertragsausgabe_wahl() or ({} if akte else None),
                empfaenger_daten=self._vertrags_empfaenger_snapshot or ({} if akte else None),
                empfaenger_kontakt=self._vertrags_empfaenger_snapshot or {},
                dokument_spec=dokument_spec, klauseln=self._vertragsklauseln_daten(),
                angaben=self._vertragsangaben_daten(),
                vertragstyp=self._vertragstyp_name(),
                mailanhaenge=self.anhaenge_editor.eintraege())
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
            QMessageBox.warning(self, "Vertragsentwurf", str(exc))
            return False
        self._dirty = self._contract_dirty = False
        return True

