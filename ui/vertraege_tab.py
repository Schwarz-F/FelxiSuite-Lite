"""Vertragsübersicht, Fassungen und ausdrückliche Nachweisaktionen."""

import base64
import hashlib
import tempfile
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea,
                               QSplitter, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from core import reisevertrag
from core.storage import load_profiles
from integrations.reportlab_designer.vendor import vertrags_demo
from services import vertragsakte as dienst
from ui.vertragsfristen_dialog import VertragsfristenDialog, datum_anzeigen


def _entwurfs_pdf_markieren(pdf):
    """Mark a read-only copy; the exact candidate PDF for issuance stays untouched."""
    import pymupdf

    hinweis = "ENTWURF - NICHT AUSGEGEBEN"
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        for page in doc:
            # Sichtbar in der Kopfzone auch auf sehr kleinen Seiten; nichts
            # am Vertragstext, an Links oder an gespeicherten Dateien ändern.
            groesse = min(9, max(5, page.rect.width / 34))
            breite = pymupdf.get_text_length(hinweis, fontname="hebo", fontsize=groesse)
            punkt = pymupdf.Point(max(2, (page.rect.width - breite) / 2), groesse + 4)
            page.insert_text(punkt, hinweis, fontsize=groesse, fontname="hebo",
                             color=(.55, .14, .12), overlay=True)
        return doc.tobytes(garbage=3, deflate=True)


class VertragsentwurfDialog(QDialog):
    def __init__(self, profil, bearbeiter, werte, empfaenger, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Dienstleistungsvertrag · Entwurf")
        self.resize(610, 610)
        layout = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        layout.addWidget(scroll)
        inhalt = QWidget()
        scroll.setWidget(inhalt)
        form = QFormLayout(inhalt)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        defaults = {"auftragnehmer": profil.get("name") or profil["profil_name"], "bearbeiter": bearbeiter}
        self.felder = {}
        for key, label, _, pflicht in vertrags_demo.FELDER:
            wert = str(werte.get(key, defaults.get(key, "")))
            if key == "leistung":
                feld = QPlainTextEdit(wert)
                feld.setTabChangesFocus(True)
                feld.setMinimumHeight(90)
                feld.setMaximumHeight(155)
                feld.setPlaceholderText("Leistungen und Umfang für diesen Auftrag beschreiben")
            else:
                feld = QLineEdit(wert)
                feld.setMaxLength(160)
                if key == "nummer" and werte:
                    feld.setReadOnly(True)
                if key in ("beginn", "ende", "faellig"):
                    feld.setPlaceholderText("JJJJ-MM-TT")
            if key in ("auftragnehmer", "bearbeiter"):
                # Kopfwerte bleiben für Bindung und PDF verfügbar, sind im Formular aber keine Eingabefelder.
                feld.setParent(inhalt)
                feld.hide()
            else:
                form.addRow(label + (" *" if pflicht else ""), feld)
            self.felder[key] = feld
        self.empfaenger = QLineEdit(empfaenger)
        self.empfaenger.setPlaceholderText("Optional für den späteren E-Mail-Entwurf")
        form.addRow("E-Mail des Auftraggebers", self.empfaenger)
        hinweis = QLabel("* Pflichtfeld für die Ausgabe. Datumsformat JJJJ-MM-TT.")
        hinweis.setWordWrap(True)
        form.addRow(hinweis)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class VertraegeTab(QWidget):
    geaendert = Signal()

    def __init__(self, app, *, nur_akte=False):
        super().__init__()
        self.app = app
        self.nur_akte = nur_akte
        self._auswahl_fest = (None, None)
        self._anzeige_fest = ("", "")
        self._altdokument = None
        self.profil = None
        self.akten = {}
        self.reiseakten = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        kopf = QHBoxLayout()
        self.unternehmen = QLabel()
        self.unternehmen.setTextFormat(Qt.TextFormat.PlainText)
        self.unternehmen.setWordWrap(True)
        kopf.addWidget(self.unternehmen, 1)
        self.neu = QPushButton("Neuer Auftrag …")
        self.neu.clicked.connect(lambda: self.app.uebersicht_tab.neue_bestellung()
                                 if hasattr(self.app, "uebersicht_tab") else self.neuen_vertrag_anlegen())
        kopf.addWidget(self.neu)
        self.gestalten = QPushButton("Vertragsvorlage gestalten …")
        self.gestalten.clicked.connect(self._vorlage_gestalten)
        kopf.addWidget(self.gestalten)
        layout.addLayout(kopf)
        self.neu.setVisible(not nur_akte)
        self.gestalten.setVisible(not nur_akte)
        self.unternehmen.setVisible(not nur_akte)
        filterzeile = QGridLayout()
        self.suche = QLineEdit()
        self.suche.setPlaceholderText("Vertragsnummer oder Vertragspartner suchen")
        self.suche.textChanged.connect(lambda: self._anzeigen())
        self.suche.setAccessibleName("Verträge suchen")
        filterzeile.addWidget(self.suche, 0, 0)
        self.art_filter = QComboBox()
        self.art_filter.setAccessibleName("Vertragsart filtern")
        self.art_filter.addItem("Alle Vertragsarten", "")
        self._vertragstypfilter_fuellen()
        self.art_filter.currentIndexChanged.connect(lambda: self._anzeigen())
        filterzeile.addWidget(self.art_filter, 0, 1)
        self.status_filter = QComboBox()
        self.status_filter.setAccessibleName("Vertragsstatus filtern")
        self.status_filter.addItem("Alle Status", "")
        self.status_filter.currentIndexChanged.connect(lambda: self._anzeigen())
        filterzeile.addWidget(self.status_filter, 0, 2)
        self.frist_filter = QComboBox()
        self.frist_filter.setAccessibleName("Vertragsfrist filtern")
        self.frist_filter.addItem("Alle Fristen", "")
        self.frist_filter.addItem("Offene Frist", "offen")
        self.frist_filter.addItem("Ohne offene Frist", "keine")
        self.frist_filter.currentIndexChanged.connect(lambda: self._anzeigen())
        filterzeile.addWidget(self.frist_filter, 0, 3)
        filterzeile.setColumnStretch(0, 1)
        layout.addLayout(filterzeile)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        layout.addWidget(self.splitter, 1)
        self.liste = QTreeWidget()
        self.liste.setRootIsDecorated(False)
        self.liste.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.liste.setHeaderLabels(["Vertragsnummer", "Art", "Vertragspartner", "Status", "Nächste offene Frist"])
        self.liste.itemSelectionChanged.connect(self._akte_anzeigen)
        self.liste.setUniformRowHeights(True)
        self.liste.setAlternatingRowColors(True)
        self.liste.setAccessibleName("Vertragsaufträge")
        self.splitter.addWidget(self.liste)
        self.liste.setVisible(not nur_akte)
        self.leer = QLabel()
        self.leer.setWordWrap(True)
        layout.addWidget(self.leer)
        panel = QWidget()
        rechts = QVBoxLayout(panel)
        rechts.setContentsMargins(4, 0, 0, 0)
        self.kopf_titel = QLabel("Vertragsakte")
        self.kopf_titel.setTextFormat(Qt.TextFormat.PlainText)
        self.kopf_titel.setWordWrap(True)
        schrift = self.kopf_titel.font()
        schrift.setBold(True)
        self.kopf_titel.setFont(schrift)
        rechts.addWidget(self.kopf_titel)
        self.fassung = QComboBox()
        self.fassung.currentIndexChanged.connect(self._fassung_anzeigen)
        form = QFormLayout()
        form.addRow("Fassung", self.fassung)
        rechts.addLayout(form)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setAccessibleName("Details und Verlauf des Vertrags")
        rechts.addWidget(self.details, 1)
        self.aktionsbereich = QWidget()
        aktionen = QGridLayout(self.aktionsbereich)
        aktionen.setContentsMargins(0, 0, 0, 0)
        rechts.addWidget(self.aktionsbereich)
        self.splitter.addWidget(panel)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 2)
        buttons = [
            ("bearbeiten", "Entwurf bearbeiten", self._entwurf_bearbeiten),
            ("ausgabe", "Prüfen und ausgeben …", self._entwurf_ausgeben),
            ("vorschau", "PDF ansehen …", self._pdf_vorschau),
            ("export", "PDF speichern …", self._pdf_export),
            ("druck", "PDF drucken …", self._pdf_drucken),
            ("mail", "E-Mail-Entwurf …", self._mailentwurf),
            ("nachweis", "Unterschriebenes PDF zuordnen …", self._nachweis),
            ("nachweis_export", "Nachweis speichern …", self._nachweis_export),
            ("nachtrag", "Nachtrag zur gewählten Fassung …", self._nachtrag_bearbeiten),
            ("fristen", "Fristen …", self._fristen_anzeigen),
        ]
        mehr = QToolButton()
        mehr.setText("Weitere Aktionen")
        mehr.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(mehr)
        mehr.setMenu(menu)
        primaer = {"bearbeiten": (0, 0), "ausgabe": (1, 0), "vorschau": (0, 1)}
        for name, label, slot in buttons:
            if name in primaer:
                button = QPushButton(label)
                button.clicked.connect(slot)
                aktionen.addWidget(button, *primaer[name])
            else:
                button = menu.addAction(label, slot)
            setattr(self, name, button)
        self.mehr = mehr
        aktionen.addWidget(mehr, 1, 1)
        self.vertrags_ribbon_aktionen = {
            "entwurf": self.bearbeiten, "ausgeben": self.ausgabe, "vorschau": self.vorschau,
            "export": self.export, "druck": self.druck, "mail": self.mail, "nachweis": self.nachweis,
            "nachweis_export": self.nachweis_export, "nachtrag": self.nachtrag, "fristen": self.fristen,
        }
        if nur_akte:
            for feld in (self.suche, self.art_filter, self.status_filter, self.frist_filter, self.leer):
                feld.hide()
        self._fassung_anzeigen()
        self.neu.setEnabled(False)
        self.gestalten.setEnabled(False)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.splitter.setOrientation(Qt.Orientation.Vertical if self.width() < 850
                                     else Qt.Orientation.Horizontal)

    def neuen_vertrag_anlegen(self):
        if not self.profil:
            QMessageBox.information(self, "Neuer Auftrag", "Bitte zuerst ein Unternehmen auswählen.")
            return
        self._entwurf_bearbeiten(neu=True)

    def _vorlage_gestalten(self):
        if self.profil and self._darf("akt_vertraege_vorlage"):
            from ui.vertragsgestaltung_dialog import VertragsgestaltungDialog
            try:
                art, ident = self._auswahl()
                typ = self.akten.get(ident, {}).get("typ") if art == "dienst" else None
                VertragsgestaltungDialog(self.app, self.profil, self, vertragstyp=typ).exec()
            except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
                QMessageBox.warning(self, "Vertragsvorlage", str(exc))

    def _darf(self, recht):
        session = getattr(self.app, "session", None)
        return session is None or session.darf(recht)

    def _bearbeiter(self):
        session = getattr(self.app, "session", None)
        return (session.name or session.login) if session else "Lokal"

    def akte_setzen(self, profil, art=None, ident=None, *, nummer="", status="",
                   akte=None, reise=None, altdokument=None, sichtbar=True, vorlage_sichtbar=False):
        self.profil = profil
        self._auswahl_fest = (art, ident)
        self._anzeige_fest = (nummer, status)
        self._altdokument = altdokument
        self.akten = {ident: akte} if akte is not None else {}
        self.reiseakten = {ident: reise} if reise is not None else {}
        self.gestalten.setVisible(vorlage_sichtbar)
        self.gestalten.setEnabled(bool(profil and self._darf("akt_vertraege_vorlage")))
        self.aktionsbereich.setVisible(not bool(
            getattr(self.app, "_ribbon_aktions_versteckt", lambda: False)()))
        self._akte_anzeigen()
        self.setVisible(sichtbar)

    def refresh(self):
        if self.nur_akte:
            return
        name = self.app.tabs.company_pick.currentText() if self._darf("tab_vertraege") else ""
        vorher = self.profil
        self.profil = next((p for p in load_profiles() if p["profil_name"] == name), None)
        self.akten = dienst.akten(self.profil) if self.profil else {}
        self.reiseakten = dienst.reiseakten(self.profil) if self.profil else {}
        self.unternehmen.setText(
            "Unternehmen: " + name if self.profil else "Bitte oben ein Unternehmen wählen.")
        self.gestalten.setEnabled(bool(self.profil and self._darf("akt_vertraege_vorlage")))
        self._anzeigen(auswahl_behalten=self.profil == vorher)

    def _vertragstypfilter_fuellen(self):
        from PySide6.QtCore import QSignalBlocker
        from core.vertragstypen import allgemeine_vertragstypen, REISEVERTRAG
        typen = set(allgemeine_vertragstypen())
        typen.update(akte["typ"] for akte in getattr(self, "akten", {}).values() if akte.get("typ"))
        typen.add(REISEVERTRAG)
        namen = sorted(typen, key=str.casefold)
        combo = self.art_filter
        if [combo.itemData(i) for i in range(1, combo.count())] == namen:
            return
        alt = combo.currentData()
        with QSignalBlocker(combo):
            combo.clear()
            combo.addItem("Alle Vertragsarten", "")
            for name in namen:
                combo.addItem(name, name)
            combo.setCurrentIndex(max(0, combo.findData(alt)))

    def _anzeigen(self, *, auswahl_behalten=True):
        self._vertragstypfilter_fuellen()
        aktuell = self.liste.currentItem()
        vorher = aktuell.data(0, Qt.ItemDataRole.UserRole) if aktuell and auswahl_behalten else None
        self.liste.clear()
        suche = self.suche.text().strip().casefold()
        zeilen = []
        for ident, akte in self.akten.items():
            stand = akte["entwurf"] or akte["fassungen"][-1]
            kunde = stand["werte"].get("auftraggeber") or ""
            status = "Entwurf" if akte["entwurf"] else "Ausgegeben"
            if not akte["entwurf"] and stand.get("nachweise"):
                status = "Manueller Nachweis"
            zeilen.append((("dienst", ident), akte["nummer"], akte["typ"], kunde, status,
                           self._naechste_frist(dienst.fristen(akte))))
        for ident, fassungen in self.reiseakten.items():
            letzte = fassungen[-1]
            zeilen.append((("reise", ident), letzte["nummer"], "Reisevertrag",
                           letzte.get("kunde", ""), dienst.reise_status(letzte),
                           self._naechste_frist(dienst.reisefristen(letzte))))
        alter_status = self.status_filter.currentData()
        statuswerte = sorted({z[4] for z in zeilen}, key=str.casefold)
        if [self.status_filter.itemData(i) for i in range(1, self.status_filter.count())] != statuswerte:
            from PySide6.QtCore import QSignalBlocker
            with QSignalBlocker(self.status_filter):
                self.status_filter.clear()
                self.status_filter.addItem("Alle Status", "")
                for status in statuswerte:
                    self.status_filter.addItem(status, status)
                self.status_filter.setCurrentIndex(max(0, self.status_filter.findData(alter_status)))
        artwahl = self.art_filter.currentData()
        statuswahl = self.status_filter.currentData()
        fristwahl = self.frist_filter.currentData()
        for key, nummer, art, kunde, status, frist in sorted(zeilen, key=lambda x: (x[2], x[1])):
            if suche and suche not in f"{nummer} {art} {kunde}".casefold():
                continue
            if (artwahl and artwahl != art or statuswahl and statuswahl != status
                    or fristwahl == "offen" and not frist or fristwahl == "keine" and frist):
                continue
            row = QTreeWidgetItem([nummer, art, kunde, status, frist])
            row.setData(0, Qt.ItemDataRole.UserRole, key)
            self.liste.addTopLevelItem(row)
            if key == vorher:
                self.liste.setCurrentItem(row)
        self.neu.setEnabled(bool(self.profil and self._darf("akt_vertraege_entwurf")))
        self.leer.setText("Keine Verträge für diese Filter." if zeilen else
                          "Für dieses Unternehmen sind noch keine Verträge vorhanden.")
        self.leer.setVisible(bool(self.profil and not self.liste.topLevelItemCount()))
        if self.liste.currentItem() is None and self.liste.topLevelItemCount():
            self.liste.setCurrentItem(self.liste.topLevelItem(0))
        self._akte_anzeigen()

    @staticmethod
    def _naechste_frist(fristen):
        offen = min((f for f in fristen if not f["erledigt"]), key=lambda f: f["datum"], default=None)
        return f"{datum_anzeigen(offen['datum'])} · {dienst.friststatus(offen)}" if offen else ""

    def _auswahl(self):
        if self.nur_akte:
            return self._auswahl_fest if (self.profil or self._altdokument) and self._darf(
                "tab_vertraege") else (None, None)
        row = self.liste.currentItem()
        if row and self.profil and self._darf("tab_vertraege"):
            return row.data(0, Qt.ItemDataRole.UserRole)
        return None, None

    def _akte_anzeigen(self):
        art, ident = self._auswahl()
        self.fassung.blockSignals(True)
        self.fassung.clear()
        akte = self.akten.get(ident, {}) if art == "dienst" else {}
        folgen = (self.reiseakten.get(ident, []) if art == "reise" else akte.get("fassungen", []))
        if akte.get("entwurf"):
            self.fassung.addItem("Aktueller Entwurf")
        for nummer, fassung in reversed(list(enumerate(folgen, 1))):
            datum = (fassung.get("ausgegeben") or fassung.get("erstellt_utc") or "")[:10]
            nachtrag = fassung.get("nachtrag")
            label = f"Nachtrag {nummer} zu Fassung {nachtrag['basis_nummer']}" if nachtrag else f"Fassung {nummer}"
            self.fassung.addItem(f"{label} · {datum}", fassung)
        self.fassung.blockSignals(False)
        self._fassung_anzeigen()

    def _fassung_anzeigen(self):
        art, ident = self._auswahl()
        fassung = self.fassung.currentData()
        akte = self.akten.get(ident) if art == "dienst" else None
        entwurf = akte and akte.get("entwurf")
        nachtragsentwurf = entwurf and entwurf.get("nachtrag")
        beschreibung = []
        if nachtragsentwurf:
            beschreibung += [f"Nachtragsentwurf zu Fassung {nachtragsentwurf['basis_nummer']}",
                             nachtragsentwurf["titel"]]
        elif entwurf:
            beschreibung += [f"Entwurf · {entwurf['werte'].get('auftraggeber') or 'ohne Vertragspartner'}",
                             entwurf['werte'].get("leistung", "")]
        if fassung and art == "dienst":
            if nachtrag := fassung.get("nachtrag"):
                beschreibung += [f"Nachtrag zu Fassung {nachtrag['basis_nummer']} · {nachtrag['titel']}",
                                 f"Wirksam ab {datum_anzeigen(nachtrag['wirksam_ab'])}"]
            beschreibung += [f"Ausgegeben {fassung['ausgegeben'][:10]} · {fassung['ausgegeben_von']}",
                             f"PDF-Prüfsumme {fassung['sha256']}"]
            beschreibung += ["Nachweis · " + n["beschreibung"] for n in fassung.get("nachweise", [])]
        elif fassung:
            beschreibung += [f"Reiseangebot · {dienst.reise_status(fassung)}",
                             f"Gültig bis {fassung.get('gueltig_bis', '–')}",
                             f"PDF-Prüfsumme {fassung.get('pdf_sha256', '–')}"]
        if akte and akte.get("verlauf"):
            beschreibung += ["", "Verlauf"] + [
                f"{e['zeit'][:10]} · {e['art']} · {e['bearbeiter']}" for e in reversed(akte["verlauf"])]
        altdokument = self._altdokument if art == "beleg" else None
        if altdokument:
            from core.vertragstypen import vertragsart_fuer_beleg
            beschreibung = [vertragsart_fuer_beleg(altdokument) or altdokument.get("typ", "Vertragsdokument"),
                            (altdokument.get("empfaenger") or {}).get("name", ""),
                            "Bestehendes Vertragsdokument. Die Originalakte bleibt unverändert."]
        if not beschreibung:
            beschreibung = ["Keine Vertragsakte ausgewählt."]
        if self.profil and ident:
            from services.vertragsfolgen import folgedokumente
            belege = folgedokumente(self.profil, art, ident, getattr(self.app, "belege_records", []))
            if belege:
                beschreibung += ["", "Folgedokumente"] + [
                    f"{r['typ']} {r.get('rechnungsnummer', '')} · {r.get('status') or 'ohne Status'}"
                    for r in belege]
        self.details.setPlainText("\n".join(beschreibung))
        zeile = self.liste.currentItem() if ident else None
        if self.nur_akte and ident:
            nummer, status = self._anzeige_fest
            self.kopf_titel.setText(f"{nummer} · {status}")
        else:
            self.kopf_titel.setText(f"{zeile.text(0)} · {zeile.text(3)}" if zeile else "Vertragsakte")
        self.mehr.setEnabled(bool(ident))
        self.bearbeiten.setText("Nachtragsentwurf bearbeiten …" if nachtragsentwurf else
                                "Entwurf bearbeiten …" if entwurf else "Entwurf für neue Fassung …")
        self.bearbeiten.setEnabled(bool(akte and self._darf("akt_vertraege_entwurf")))
        self.ausgabe.setEnabled(bool(entwurf and self._darf("akt_vertraege_ausgabe")))
        pdf_verfuegbar = bool(fassung or entwurf or altdokument)
        self.vorschau.setEnabled(pdf_verfuegbar)
        self.export.setEnabled(pdf_verfuegbar and self._darf_belegaktion("auftraege.pdf_export"))
        self.druck.setEnabled(pdf_verfuegbar and self._darf_belegaktion("auftraege.drucken"))
        self.mail.setEnabled(bool(fassung and art == "dienst" and fassung.get("empfaenger")
                                  and self._mail_erlaubt()))
        nachweisrecht = self._darf("akt_vertraege_nachweis")
        self.nachweis.setEnabled(bool(fassung and art == "dienst" and nachweisrecht))
        self.nachweis_export.setEnabled(bool(fassung and nachweisrecht and
                                             (fassung.get("nachweise") or fassung.get("annahme"))))
        self.nachtrag.setEnabled(bool(akte and fassung and not entwurf and self._darf("akt_vertraege_entwurf")))
        self.fristen.setEnabled(bool(akte or (art == "reise" and fassung)))
        if self.nur_akte:
            getattr(self.app, "_ribbon_buttons_aktualisieren", lambda: None)()

    def _darf_belegaktion(self, key):
        pruefen = getattr(self.app, "_aktion_erlaubt", None)
        return not callable(pruefen) or pruefen(key)

    def _mail_erlaubt(self):
        session = getattr(self.app, "session", None)
        return session is None or session.darf_aktion("auftraege.email")

    def _entwurf_bearbeiten(self, *, neu=False):
        if not self.profil or not self._darf("akt_vertraege_entwurf"):
            return
        profil = self.profil
        art, ident = self._auswahl()
        akte = self.akten.get(ident) if not neu and art == "dienst" else None
        if akte and (akte.get("entwurf") or {}).get("nachtrag"):
            return self._nachtrag_bearbeiten()
        if akte and akte.get("entwurf"):
            # Der offene Entwurf verwendet denselben Dokumenteditor wie die Neuanlage.
            from ui.dokument_editor import DokumentEditor
            dialog = DokumentEditor(self.app, "Bestellung", parent=self,
                                     vertragsakte=akte, vertragsprofil=profil)
            if (dialog.exec() == QDialog.DialogCode.Accepted and self.profil == profil
                    and dialog.created_contract_id == ident):
                self._aktualisieren(ident)
            dialog.deleteLater()
            return
        quelle = (akte["entwurf"] or next(f for f in reversed(akte["fassungen"])
                                         if not f.get("nachtrag"))) if akte else {}
        dialog = VertragsentwurfDialog(profil, self._bearbeiter(), quelle.get("werte", {}),
                                        quelle.get("empfaenger", ""), self)
        if self._darf("akt_vertraege_vorlage"):
            buttons = dialog.findChild(QDialogButtonBox)
            gestalten = buttons.addButton("Firmenvorlage gestalten …", QDialogButtonBox.ButtonRole.ActionRole)
            gestalten.setToolTip("Bearbeitet die Vorlage für künftige Fassungen dieses Unternehmens.")
            gestalten.clicked.connect(self._vorlage_gestalten)
        while dialog.exec() and self.profil == profil:
            try:
                ident = dienst.entwurf_speichern(profil,
                    {key: feld.toPlainText() if isinstance(feld, QPlainTextEdit) else feld.text()
                     for key, feld in dialog.felder.items()}, dialog.empfaenger.text(),
                    self._bearbeiter(), ident=akte["id"] if akte else None,
                    erwartet=akte["stand"] if akte else None)
            except (ValueError, RuntimeError, OSError) as exc:
                QMessageBox.warning(self, "Vertragsentwurf", str(exc))
                continue
            self._aktualisieren(ident)
            break

    def _nachtrag_bearbeiten(self):
        art, ident = self._auswahl()
        if art != "dienst" or not self._darf("akt_vertraege_entwurf"):
            return
        profil, akte = self.profil, self.akten[ident]
        bisher = (akte.get("entwurf") or {}).get("nachtrag") or {}
        basis = bisher or self.fassung.currentData()
        if not basis:
            return
        basis_id = bisher.get("basis_id") or basis["id"]
        basis_nummer = bisher.get("basis_nummer") or basis["nummer"]
        dialog = QDialog(self)
        dialog.setWindowTitle(f"Nachtrag zu Fassung {basis_nummer}")
        form = QFormLayout(dialog)
        titel = QLineEdit(bisher.get("titel", ""))
        datum = QLineEdit(datum_anzeigen(bisher["wirksam_ab"]) if bisher else "")
        datum.setPlaceholderText("TT.MM.JJJJ")
        aenderung = QPlainTextEdit(bisher.get("aenderung", ""))
        form.addRow("Titel", titel)
        form.addRow("Wirksam ab", datum)
        form.addRow("Änderung", aenderung)
        fehler = QLabel("")
        fehler.setWordWrap(True)
        form.addRow(fehler)
        knoepfe = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        knoepfe.rejected.connect(dialog.reject)
        form.addRow(knoepfe)

        def speichern():
            if profil != self.profil:
                dialog.reject()
                return
            try:
                dienst.nachtrag_speichern(profil, ident, basis_id, self._bearbeiter(),
                    titel=titel.text(), aenderung=aenderung.toPlainText(), wirksam_ab=datum.text(),
                    erwartet=akte["stand"])
            except (ValueError, RuntimeError, OSError) as exc:
                fehler.setText(str(exc))
                return
            dialog.accept()

        knoepfe.accepted.connect(speichern)
        if dialog.exec():
            self._aktualisieren(ident, basis_id)

    def _fristen_anzeigen(self):
        art, ident = self._auswahl()
        fassung = self.fassung.currentData() or {}
        profil = self.profil
        if art == "reise":
            VertragsfristenDialog(lambda: dienst.reisefristen(fassung), self).exec()
        elif art == "dienst":
            opts = {}
            if self._darf("akt_vertraege_entwurf"):
                opts = {
                    "speichern": lambda titel, datum, key: dienst.frist_speichern(
                        profil, ident, self._bearbeiter(), titel=titel, datum=datum, frist_id=key),
                    "erledigen": lambda key, erledigt: dienst.frist_erledigen(
                        profil, ident, key, self._bearbeiter(), erledigt=erledigt),
                }
            VertragsfristenDialog(lambda: dienst.fristen(dienst.akten(profil).get(ident) or {}),
                                   self, **opts).exec()
            if profil == self.profil:
                self._aktualisieren(ident, fassung.get("id"))

    def _aktualisieren(self, ident, fassung_id=None):
        if self.nur_akte:
            if self.profil and ident in self.akten:
                daten = dienst.akten(self.profil).get(ident)
                self.akten = {ident: daten} if daten else {}
                self._akte_anzeigen()
                if fassung_id:
                    for index in range(self.fassung.count()):
                        if self.fassung.itemData(index).get("id") == fassung_id:
                            self.fassung.setCurrentIndex(index)
                            break
            self.geaendert.emit()
            return
        self.refresh()
        if ident in self.akten and not any(
                tuple(self.liste.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole)) == ("dienst", ident)
                for i in range(self.liste.topLevelItemCount())):
            self.suche.clear()
            for filter_widget in (self.art_filter, self.status_filter, self.frist_filter):
                filter_widget.setCurrentIndex(0)
        for index in range(self.liste.topLevelItemCount()):
            row = self.liste.topLevelItem(index)
            if tuple(row.data(0, Qt.ItemDataRole.UserRole)) == ("dienst", ident):
                self.liste.setCurrentItem(row)
                self._akte_anzeigen()
                if fassung_id:
                    for ix in range(self.fassung.count()):
                        if self.fassung.itemData(ix).get("id") == fassung_id:
                            self.fassung.setCurrentIndex(ix)
                            break
                break

    def _entwurf_ausgeben(self):
        art, ident = self._auswahl()
        if art != "dienst" or not self._darf("akt_vertraege_ausgabe"):
            return
        profil = self.profil
        try:
            vorschau = dienst.entwurf_vorschau(profil, ident)
            if not self._pdf_dialog(vorschau["pdf"], ausgabe=True) or profil != self.profil:
                return
            dienst.fassung_ausgeben(profil, vorschau, self._bearbeiter())
        except (ValueError, RuntimeError, OSError) as exc:
            QMessageBox.warning(self, "Vertragsfassung", str(exc))
            return
        self._aktualisieren(ident)

    def _pdf_dialog(self, pdf, *, ausgabe=False, entwurf=False):
        from ui.vorschau_dialog import VorschauDialog

        profil, auswahl = self.profil, self._auswahl()
        art, ident = auswahl
        nummer = (self.akten.get(ident, {}).get("nummer") if art == "dienst" else
                  (self.fassung.currentData() or {}).get("nummer"))
        titel = ("Vertragsfassung prüfen" if ausgabe else
                 "Vertragsentwurf – nicht ausgegeben" if entwurf else "Vertragsfassung")
        if nummer:
            titel += f" · {nummer}"
        bearbeitbar = (entwurf and art == "dienst" and self._darf("akt_vertraege_entwurf"))
        aktionen = {"ausgabe": ausgabe, "bearbeiten": bearbeitbar}
        def aktuell(aktion):
            if self.profil == profil and self._auswahl() == auswahl and self._darf("tab_vertraege"):
                aktion(pdf, entwurf)

        if not ausgabe and self._darf_belegaktion("auftraege.drucken"):
            aktionen["drucken"] = lambda: aktuell(self._vertrags_pdf_drucken)
        if not ausgabe and self._darf_belegaktion("auftraege.pdf_export"):
            aktionen["exportieren"] = lambda: aktuell(self._vertrags_pdf_exportieren)
        dialog = VorschauDialog(self.app, {}, self, festes_pdf=pdf, pdf_aktionen=aktionen, titel=titel)
        result = dialog.exec()
        bearbeiten = dialog.bearbeiten_gewuenscht
        dialog.deleteLater()
        if (bearbeiten and bearbeitbar and self.profil == profil and self._auswahl() == auswahl
                and not self.fassung.currentData()):
            self._entwurf_bearbeiten()
        return ausgabe and result == QDialog.DialogCode.Accepted

    def _fassung_pdf(self):
        art, _ = self._auswahl()
        fassung = self.fassung.currentData()
        if not art or not fassung:
            raise ValueError("Bitte eine Vertragsfassung auswählen.")
        if art == "dienst":
            return dienst.pdf_lesen(fassung)
        pdf = reisevertrag.angebot_pdf_bytes(fassung)
        if fassung.get("pdf_sha256") and hashlib.sha256(pdf).hexdigest() != fassung["pdf_sha256"]:
            raise ValueError("Die Prüfsumme der gespeicherten Reisefassung stimmt nicht.")
        return pdf

    def _aktuelles_vertrags_pdf(self):
        art, ident = self._auswahl()
        if self.fassung.currentData():
            return self._fassung_pdf(), False
        if art == "dienst" and self.akten.get(ident, {}).get("entwurf"):
            vorschau = dienst.entwurf_vorschau(self.profil, ident)
            return _entwurfs_pdf_markieren(vorschau["pdf"]), True
        raise ValueError("Bitte einen Vertragsentwurf oder eine Vertragsfassung auswählen.")

    def _pdf_vorschau(self):
        if self._altdokument and self._auswahl()[0] == "beleg":
            from ui.vorschau_dialog import VorschauDialog
            VorschauDialog(self.app, self._altdokument, self).exec()
            self.geaendert.emit()
            return
        try:
            pdf, entwurf = self._aktuelles_vertrags_pdf()
            self._pdf_dialog(pdf, entwurf=True) if entwurf else self._pdf_dialog(pdf)
        except (ValueError, RuntimeError, OSError) as exc:
            QMessageBox.warning(self, "Vertrags-PDF", str(exc))

    def _pdf_export(self):
        if not self._darf_belegaktion("auftraege.pdf_export"):
            return
        if self._altdokument and self._auswahl()[0] == "beleg":
            self.app.pdf_service.export_record_pdf(self._altdokument, oeffnen=True)
            return
        try:
            pdf, entwurf = self._aktuelles_vertrags_pdf()
            self._vertrags_pdf_exportieren(pdf, entwurf)
        except (ValueError, RuntimeError, OSError) as exc:
            QMessageBox.warning(self, "Vertrags-PDF", str(exc))

    def _vertrags_pdf_exportieren(self, pdf, entwurf):
        if not self._darf_belegaktion("auftraege.pdf_export"):
            return
        try:
            name = "Vertragsentwurf.pdf" if entwurf else "Vertragsfassung.pdf"
            self._datei_exportieren(pdf, name, "PDF (*.pdf)")
        except (ValueError, RuntimeError, OSError) as exc:
            QMessageBox.warning(self, "Vertrags-PDF", str(exc))

    def _pdf_drucken(self):
        if not self._darf_belegaktion("auftraege.drucken"):
            return
        if self._altdokument and self._auswahl()[0] == "beleg":
            self.app.druck_service.print_record(self._altdokument)
            return
        try:
            pdf, entwurf = self._aktuelles_vertrags_pdf()
            self._vertrags_pdf_drucken(pdf, entwurf)
        except (ValueError, RuntimeError, OSError) as exc:
            QMessageBox.warning(self, "Vertrag drucken", str(exc))

    def _vertrags_pdf_drucken(self, pdf, entwurf):
        if not self._darf_belegaktion("auftraege.drucken"):
            return
        temp = None
        try:
            from services.druck_service import IS_WINDOWS, HAS_PRINTSUPPORT, HAS_QTPDF
            temp = tempfile.TemporaryDirectory(prefix="felxi-vertragsdruck-", ignore_cleanup_errors=True)
            pfad = Path(temp.name) / ("Vertragsentwurf.pdf" if entwurf else "Vertragsfassung.pdf")
            pfad.write_bytes(pdf)
            self.app.druck_service._print_pdf_native(str(pfad))
            if IS_WINDOWS and not (HAS_PRINTSUPPORT and HAS_QTPDF):
                # Nur der asynchrone Windows-Systemdruck braucht die Datei
                # nach der Rückkehr noch kurz.
                QTimer.singleShot(120000, temp.cleanup)
                temp = None
        except (ValueError, RuntimeError, OSError) as exc:
            QMessageBox.warning(self, "Vertrag drucken", str(exc))
        finally:
            if temp is not None:
                temp.cleanup()

    def _datei_exportieren(self, daten, name, filter_text):
        ziel, _ = QFileDialog.getSaveFileName(self, "Datei speichern", name, filter_text)
        if ziel:
            Path(ziel).write_bytes(daten)

    def _nachweis(self):
        art, ident = self._auswahl()
        fassung = self.fassung.currentData()
        profil = self.profil
        if art != "dienst" or not fassung or not self._darf("akt_vertraege_nachweis"):
            return
        pfad, _ = QFileDialog.getOpenFileName(self, "Unterschriebenes PDF auswählen", "", "PDF (*.pdf)")
        if not pfad or profil != self.profil:
            return
        ok = QMessageBox.question(self, "Nachweis zuordnen",
            f"Dieses PDF als manuell geprüften Nachweis zu Fassung {fassung['nummer']} ablegen?")
        if ok != QMessageBox.StandardButton.Yes or profil != self.profil:
            return
        try:
            with open(pfad, "rb") as stream:
                pdf = stream.read(dienst.MAX_PDF_BYTES + 1)
            dienst.nachweis_ablegen(profil, ident, fassung["id"], pdf, self._bearbeiter(),
                                    beschreibung=Path(pfad).name)
        except (ValueError, OSError, RuntimeError) as exc:
            QMessageBox.warning(self, "Vertragsnachweis", str(exc))
            return
        self._aktualisieren(ident, fassung["id"])

    def _nachweis_export(self):
        art, _ = self._auswahl()
        fassung = self.fassung.currentData() or {}
        if not self._darf("akt_vertraege_nachweis"):
            return
        try:
            if art == "reise" and fassung.get("annahme"):
                eml = base64.b64decode(fassung["annahme"]["eml"], validate=True)
                self._datei_exportieren(eml, "Reiseannahme.eml", "E-Mail (*.eml)")
            elif art == "dienst" and fassung.get("nachweise"):
                belege = fassung["nachweise"]
                namen = [f"{i + 1} · {n['beschreibung']}" for i, n in enumerate(belege)]
                auswahl, ok = QInputDialog.getItem(self, "Nachweis speichern", "Nachweis",
                                                   namen, len(namen) - 1, False)
                if ok:
                    self._datei_exportieren(dienst.pdf_lesen(belege[namen.index(auswahl)]),
                                             "Vertragsnachweis.pdf", "PDF (*.pdf)")
        except (ValueError, OSError, KeyError) as exc:
            QMessageBox.warning(self, "Vertragsnachweis", str(exc))

    def _mailentwurf(self):
        from core.doktypen import load_doktypen
        from core.mailentwurf import adresse_pruefen, nachricht_rendern, regeln_fuer
        from core.mailer import open_outlook_mail
        from ui.mailentwurf_dialog import MailentwurfDialog

        art, ident = self._auswahl()
        fassung = self.fassung.currentData() or {}
        profil = self.profil
        if art != "dienst" or not fassung.get("empfaenger") or not self._mail_erlaubt():
            return
        werte = fassung["werte"]
        try:
            werte_fuer_pdf = vertrags_demo.kontext(werte)
            nachtrag = fassung.get("nachtrag")
            nummer = f"{werte['nummer']} · Nachtrag {fassung['nummer']}" if nachtrag else werte["nummer"]
            ausgangstyp = (fassung.get("typ") or self.akten.get(ident, {}).get("typ") or "Dienstleistungsvertrag")
            record = {"typ": "Vertragsnachtrag" if nachtrag else ausgangstyp, "rechnungsnummer": nummer,
                      "datum": datetime.fromisoformat(fassung["ausgegeben"]).strftime("%d.%m.%Y"),
                      "faellig": werte_fuer_pdf["vertrag.faellig"], "bearbeiter": fassung["bearbeiter"],
                      "gesamtbetrag": Decimal(str(werte["preis"]).replace(",", ".")), "bezahlter_betrag": 0,
                      "firma_snapshot": {"name": werte["auftragnehmer"]},
                      "empfaenger": {"name": werte["auftraggeber"]}}
            typ = ausgangstyp
            typen = load_doktypen()
            if typ == "Dienstleistungsvertrag" and typen.get(typ, {}).get("art") != "vertrag":
                typ = next((name for name, cfg in typen.items() if cfg.get("art") == "vertrag"
                            and cfg.get("system") and cfg.get("word_layout") == "dienstleistungsvertrag"), typ)
            from core.vertragstypen import allgemeine_vertragstypen
            konfig = allgemeine_vertragstypen(nur_aktive=False).get(ausgangstyp, {})
            regeln, quellen = regeln_fuer(typ, firma=profil,
                auftragsart=ausgangstyp if konfig.get("historische_auftragsart") else "")
            if nachtrag:
                # Die wirtschaftlichen Angaben der Basisfassung können im
                # Nachtrag geändert werden. Der Mailtext verweist auf dessen PDF.
                vorlage, quelle = regeln_fuer("Vertragsnachtrag")
                for feld in ("betreff", "text", "html"):
                    regeln[feld], quellen[feld] = vorlage[feld], quelle[feld]
                record.update(gesamtbetrag=0, faellig="")
            regeln["absender"] = adresse_pruefen(regeln["absender"])
            regeln["reply_to"] = adresse_pruefen(regeln["reply_to"])
            pdf = self._fassung_pdf()
            zusatz = dict(betrag="", offen="", faellig="") if nachtrag else None
            betreff, text, html, fehlend = nachricht_rendern(regeln, record, zusatz=zusatz)
            if nachtrag and {"betrag", "offen", "faellig"} & set(fehlend):
                raise ValueError("Für Nachtragsmails bitte auf das gespeicherte PDF verweisen, "
                                 "statt Beträge oder Fristen der Basisfassung einzusetzen.")
            adresse = fassung["empfaenger"]
            name = f"Vertrag-Fassung-{fassung['nummer']}.pdf"
            dialog = MailentwurfDialog(self, regeln, (betreff, text, html, fehlend), [name], [adresse],
                                        vorauswahl=adresse, quellen=quellen)
            if not dialog.exec() or self.profil != profil:
                return
            pfad = Path(tempfile.mkdtemp(prefix="felxi-vertragsentwurf-")) / name
            pfad.write_bytes(pdf)
            from services.aerion_mail import route_draft
            ok, hinweis = route_draft(self.app, open_outlook_mail, dialog.empfaengeradresse(), betreff, text, str(pfad),
                html_body=html, anhang_erforderlich=True, mailto_erlaubt=False,
                absender=regeln["absender"], reply_to=regeln["reply_to"], scope_firma=profil["profil_name"])
            try:
                dienst.mailentwurf_protokollieren(profil, ident, fassung["id"], self._bearbeiter(),
                                                  geoeffnet=ok)
                self._aktualisieren(ident, fassung["id"])
            except (ValueError, OSError, RuntimeError) as exc:
                info = "Entwurf geöffnet." if ok else "Entwurfsübergabe nicht bestätigt."
                QMessageBox.warning(self, "E-Mail-Verlauf",
                                    f"{info}\nDer Verlauf konnte nicht gespeichert werden. {exc}")
                return
            if ok:
                QMessageBox.information(self, "Entwurf geöffnet", hinweis or "Der Versand wurde nicht bestätigt.")
            else:
                QMessageBox.warning(self, "E-Mail-Entwurf", hinweis or "Der Entwurf konnte nicht geöffnet werden.")
        except (ValueError, RuntimeError, OSError) as exc:
            QMessageBox.warning(self, "E-Mail-Entwurf", str(exc))
