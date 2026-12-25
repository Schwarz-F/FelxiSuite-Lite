"""Bearbeitbare, fallbezogene Seiten für die Vertragsangaben."""

from datetime import date

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (QComboBox, QFormLayout, QGroupBox, QLabel,
                               QMessageBox, QPlainTextEdit, QPushButton, QTabWidget,
                               QVBoxLayout, QWidget)

from core import vertragsangaben
from ui.sizing import wrap_in_scroll


_B2C = {"b2c_vorort", "b2c_fern", "b2c_ausserhalb"}
_VERBRAUCHER = {"abschlussart", "widerruf", "kontakt", "beschwerden", "informationsnachweis",
                "widerruf_hinweis", "widerruf_muster"}


class VertragsangabenEditor(QWidget):
    changed = Signal()

    def __init__(self, *, werte=None, profil=None, vertragstyp=None, parent=None):
        super().__init__(parent)
        self._werte = werte
        self._profil = profil
        self._vertragstyp = vertragstyp
        self.felder = {}
        self._zeilen = {}
        self._seiten = {}
        self._erzwingen = set()
        self._manuell = set()
        self._automatisch = {}
        self._laedt = False
        self._bestandsentwurf = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        self.tabs = QTabWidget(self)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.tabBar().setExpanding(False)
        self.tabs.setToolTip("Nur für den Vertrag passende Angaben ergänzen. Das Standardlayout übernimmt "
                             "ausgefüllte, passende Angaben automatisch. Platziere Variablen aus "
                             "„Vertragsangaben“, wenn sie an einer bestimmten Stelle erscheinen sollen.")
        layout.addWidget(self.tabs)
        self._eingabefehler = QPushButton(self)
        self._eingabefehler.setAccessibleName("Fehlerhafte Vertragsangabe öffnen")
        self._eingabefehler.clicked.connect(self._eingabefehler_oeffnen)
        self._eingabefehler.hide()
        layout.addWidget(self._eingabefehler)
        self._fehler_feld = None

        seiten = [
            ("leistung", "Leistung"), ("preis", "Preis & Laufzeit"), ("typ", "Rahmen / Wartung"),
            ("annahme", "Annahme"), ("verbraucher", "Verbraucherschutz"), ("weitere", "Weitere"),
        ]
        for key, name in seiten:
            seite = QWidget()
            seitenlayout = QVBoxLayout(seite)
            seitenlayout.setContentsMargins(4, 4, 4, 4)
            form = QFormLayout()
            form.setContentsMargins(4, 4, 4, 4)
            form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
            if key == "verbraucher":
                self._pruefbox = QGroupBox("Vor PDF-Ausgabe prüfen")
                prueflayout = QVBoxLayout(self._pruefbox)
                self.hinweise = QLabel(self._pruefbox)
                self.hinweise.setTextFormat(Qt.TextFormat.PlainText)
                self.hinweise.setWordWrap(True)
                self.hinweise.setAccessibleName("Offene Angaben für den gewählten Anwendungsfall")
                prueflayout.addWidget(self.hinweise)
                self._pruefen_knopf = QPushButton("Fehlende Angabe öffnen")
                self._pruefen_knopf.clicked.connect(self._hinweis_oeffnen)
                prueflayout.addWidget(self._pruefen_knopf)
                self._hinweis_feld = None
                seitenlayout.addWidget(self._pruefbox)
            seitenlayout.addLayout(form)
            seitenlayout.addStretch(1)
            scroll = wrap_in_scroll(seite)
            self.tabs.addTab(scroll, name)
            self._seiten[key] = (scroll, form)

        for key, (label, optionen) in vertragsangaben.AUSWAHL_FELDER.items():
            feld = QComboBox(self)
            if not any(not wert for wert, _ in optionen):
                feld.addItem("Nicht angegeben", "")
            for wert, text in optionen:
                feld.addItem(text, wert)
            feld.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            feld.setMinimumContentsLength(12)
            seite = "annahme" if key == "abschlussart" else "verbraucher"
            self._feld_hinzufuegen(key, label, feld, seite)
            feld.currentIndexChanged.connect(lambda *_args, key=key: self._geaendert(key))

        seite_fuer_gruppe = {"Leistung und Anlagen": "leistung", "Preis und Laufzeit": "preis",
                            "Rahmen und Wartung": "typ", "Weitere Vereinbarungen": "weitere"}
        for key, label, gruppe in vertragsangaben.DETAIL_FELDER:
            seite = "verbraucher" if key in _VERBRAUCHER else seite_fuer_gruppe.get(gruppe, "annahme")
            feld = QPlainTextEdit(self)
            feld.setTabChangesFocus(True)
            feld.setMinimumHeight(57)
            feld.setMaximumHeight(110)
            feld.setPlaceholderText("Optional ergänzen")
            self._feld_hinzufuegen(key, label, feld, seite)
            feld.textChanged.connect(lambda key=key: self._geaendert(key))
            if key == "kontakt":
                self.kontakt_uebernehmen = QPushButton("Firmenkontakt übernehmen …", self)
                self.kontakt_uebernehmen.clicked.connect(self._kontakt_uebernehmen)
                self._seiten[seite][1].addRow("", self.kontakt_uebernehmen)

        self.hinweise_anzeigen()

    def _eingabefehler_oeffnen(self):
        if self._fehler_feld:
            self.feld_zeigen(self._fehler_feld).setFocus()

    def _hinweis_oeffnen(self):
        if self._hinweis_feld:
            self.feld_zeigen(self._hinweis_feld).setFocus()

    def _hinweis_ziel(self, text):
        for marker, key in (
            ("anbieter eindeutig", "kontakt"), ("anbieteranschrift", "kontakt"),
            ("gesamtpreis", "preisgrundlage"), ("zusatzkosten", "zusatzkosten"),
            ("zahlungs-", "zahlungsbedingungen"), ("leistung beschreiben", "umfang"),
            ("widerrufsrecht", "widerruf"), ("muster-widerrufsformular", "widerruf_muster"),
            ("widerrufsbelehrung", "widerruf_hinweis"),
        ):
            if marker in text.casefold():
                return key
        return None

    def _feld_hinzufuegen(self, key, label, feld, seite):
        beschriftung = QLabel(label + ":", self)
        beschriftung.setTextFormat(Qt.TextFormat.PlainText)
        beschriftung.setWordWrap(True)
        beschriftung.setMaximumWidth(195)
        beschriftung.setBuddy(feld)
        feld.setAccessibleName(label)
        feld.setToolTip(label)
        form = self._seiten[seite][1]
        form.addRow(beschriftung, feld)
        self.felder[key] = feld
        self._zeilen[key] = (seite, form, beschriftung, label)

    def _geaendert(self, key):
        if not self._laedt:
            self._manuell.add(key)
            self._automatisch.pop(key, None)
            self.hinweise_anzeigen()
            self.changed.emit()

    def _rohwert(self, key):
        feld = self.felder[key]
        return (feld.currentData() or "") if isinstance(feld, QComboBox) else feld.toPlainText()

    def _seiten_aktualisieren(self):
        typ = (self._vertragstyp() if self._vertragstyp else "").casefold()
        kontext, widerruf = self._rohwert("abschlussart"), self._rohwert("widerruf")
        zusatz = {
            "abruf": "rahmen" in typ or "ramen" in typ,
            "wartung": "wartung" in typ,
            "reaktion": "wartung" in typ,
        }
        daten = {"abschlussart": kontext, "widerruf": widerruf}
        sichtbar = {"annahme", "leistung", "preis", "weitere"}
        kontakt_sichtbar = False
        for key, feld in self.felder.items():
            seite, form, beschriftung, label = self._zeilen[key]
            passt = vertragsangaben.feld_passt(key, typ, daten)
            passt = (passt and (kontext in _B2C if key == "kontakt" else
                              bool(widerruf) if key == "widerruf_hinweis" else
                              widerruf == "besteht" if key == "widerruf_muster" else True))
            befuellt = bool(self._rohwert(key).strip())
            aktiv = key in self._erzwingen or befuellt or passt
            form.setRowVisible(feld, aktiv)
            if isinstance(feld, QComboBox):
                feld.setToolTip(label + ": " + feld.currentText())
            if key == "kontakt":
                kontakt_sichtbar = aktiv
            if aktiv:
                sichtbar.add(seite)
            quelle = self._automatisch.get(key, ("", ""))[1]
            zusatztext = f"Übernommen: {quelle}" if quelle else ""
            if befuellt and not passt and key != "kontakt":
                zusatztext = "Gespeichert; für diesen Fall nicht vorgesehen"
            beschriftung.setText(label + ("\n(" + zusatztext + ")" if zusatztext else ":"))
        self._seiten["verbraucher"][1].setRowVisible(self.kontakt_uebernehmen, kontakt_sichtbar)
        for key, (seite, _) in self._seiten.items():
            index = self.tabs.indexOf(seite)
            self.tabs.setTabVisible(index, key in sichtbar)
        if "typ" in sichtbar:
            self.tabs.setTabText(self.tabs.indexOf(self._seiten["typ"][0]),
                                 "Rahmen" if zusatz["abruf"] and not zusatz["wartung"] and
                                 not any(self._rohwert(key).strip() for key in ("wartung", "reaktion"))
                                 else "Wartung" if zusatz["wartung"] and not zusatz["abruf"] and
                                 not self._rohwert("abruf").strip() else "Rahmen / Wartung")

    def feld_zeigen(self, key):
        """Zeigt auch einen explizit aus dem Designer angewählten Sonderfall."""
        feld = self.felder.get(key)
        if feld is not None:
            self._erzwingen.add(key)
            self._seiten_aktualisieren()
            scroll = self._seiten[self._zeilen[key][0]][0]
            self.tabs.setCurrentWidget(scroll)
            scroll.ensureWidgetVisible(feld)
        return feld

    def _firmenkontakt(self):
        firma = (self._profil() if self._profil else None) or {}
        anschrift = firma.get("adresse_zeilen") or []
        if isinstance(anschrift, str):
            anschrift = anschrift.splitlines()
        if not isinstance(anschrift, (list, tuple)):
            anschrift = []
        zeilen = [firma.get("name"), *anschrift, firma.get("telefon"), firma.get("email")]
        text = "\n".join(zeile.strip() for zeile in zeilen if isinstance(zeile, str) and zeile.strip())
        vollstaendig = bool(str(firma.get("name") or "").strip() and str(firma.get("telefon") or "").strip()
                             and any(isinstance(z, str) and z.strip() for z in anschrift))
        return text, vollstaendig

    def _vorschlag(self, key, text, quelle):
        aktuell = self._rohwert(key)
        if key in self._manuell or (aktuell and self._automatisch.get(key, (None,))[0] != aktuell):
            return
        if key in self._automatisch or text:
            with QSignalBlocker(self.felder[key]):
                if aktuell != text:
                    self.felder[key].setPlainText(text)
            if text:
                self._automatisch[key] = (text, quelle)
            else:
                self._automatisch.pop(key, None)

    def _aus_allgemein_uebernehmen(self):
        if self._bestandsentwurf:
            return
        kontext = self._rohwert("abschlussart")
        kontakt, komplett = self._firmenkontakt()
        if kontext in _B2C and komplett:
            self._vorschlag("kontakt", kontakt, "Firmenprofil")
        werte = self._werte() if self._werte else {}
        try:
            beginn, ende = (date.fromisoformat(werte.get(key) or "") for key in ("beginn", "ende"))
            zeitraum = f"Zeitraum: {beginn:%d.%m.%Y} bis {ende:%d.%m.%Y}" if beginn <= ende else ""
        except (ValueError, TypeError):
            zeitraum = ""
        self._vorschlag("laufzeit", zeitraum, "Allgemein")

    def hinweise_anzeigen(self):
        self._aus_allgemein_uebernehmen()
        self._seiten_aktualisieren()
        self._fehler_feld = None
        self._eingabefehler.hide()
        try:
            hinweise = vertragsangaben.ausgabe_hinweise(
                self.daten(), werte=self._werte() if self._werte else None,
                profil=self._profil() if self._profil else None)
        except ValueError as exc:
            self._fehler_feld = next((key for key, feld in self.felder.items()
                                     if isinstance(feld, QPlainTextEdit) and
                                     len(feld.toPlainText().strip()) > vertragsangaben.MAX_TEXTLAENGE), None)
            self._eingabefehler.setText("Eingabe prüfen …")
            self._eingabefehler.setToolTip(str(exc))
            self._eingabefehler.show()
            hinweise = [str(exc)]
        self.hinweise.setText("\n".join("• " + meldung for meldung in hinweise))
        self._pruefbox.setVisible(bool(hinweise) and not self._eingabefehler.isVisibleTo(self))
        self._hinweis_feld = next((key for text in hinweise if (key := self._hinweis_ziel(text))), None)
        self._pruefen_knopf.setVisible(self._hinweis_feld is not None)
        if self._hinweis_feld:
            self._pruefen_knopf.setToolTip(self._zeilen[self._hinweis_feld][3])

    def _kontakt_uebernehmen(self):
        text, _ = self._firmenkontakt()
        if not text:
            QMessageBox.information(self, "Firmenkontakt",
                                    "Im ausgewählten Unternehmen sind keine Kontaktdaten hinterlegt.")
            return
        feld = self.felder["kontakt"]
        vorher = feld.toPlainText().strip()
        if vorher == text:
            return
        if vorher and QMessageBox.question(
                self, "Anbieter-Kontakt ersetzen?",
                "Soll der eingetragene Anbieter-Kontakt durch Name, Anschrift, Telefon und E-Mail "
                "des ausgewählten Unternehmens ersetzt werden?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        feld.setPlainText(text)

    def daten(self):
        return vertragsangaben.bereinigen({key: self._rohwert(key) for key in self.felder})

    def laden(self, daten):
        daten = vertragsangaben.bereinigen(daten or {})
        self._bestandsentwurf = True
        self._laedt = True
        self._automatisch.clear()
        try:
            for key, feld in self.felder.items():
                wert = daten.get(key, "")
                if isinstance(feld, QComboBox):
                    feld.setCurrentIndex(max(0, feld.findData(wert)))
                else:
                    feld.setPlainText(wert)
        finally:
            self._laedt = False
        self.hinweise_anzeigen()
