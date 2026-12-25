"""Einfacher Bausteineditor vor dem vollständigen ReportLab-Designer."""
from copy import deepcopy
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QInputDialog, QLabel, QListWidget, QListWidgetItem,
    QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from integrations.reportlab_designer.vendor import vertrags_demo
from services import vertragsakte, vertragsbausteine
from ui.pdf_render import PdfPreviewWidget


class _Bausteinauswahl(QDialog):
    def __init__(self, parent, eigene=()):
        super().__init__(parent)
        self.setWindowTitle("Vertragsentwurf aus Bausteinen")
        self.resize(650, 400)
        self.modus = None
        layout = QVBoxLayout(self)
        from ui.bedienhinweise import als_kurzinfo
        spalten = QHBoxLayout()
        layout.addLayout(spalten, 1)
        links, rechts = QVBoxLayout(), QVBoxLayout()
        spalten.addLayout(links, 1)
        spalten.addLayout(rechts, 1)
        links.addWidget(QLabel("Inhalt"))
        rechts.addWidget(QLabel("Platzhalter"))
        self.module = QListWidget()
        self.module.setAccessibleName("Vertragsmodule")
        als_kurzinfo(self.module, "Die Bausteine sind bearbeitbare Entwurfshilfen und keine rechtliche Prüfung.")
        self.variablen = QListWidget()
        self.variablen.setAccessibleName("Vertragsvariablen")
        links.addWidget(self.module)
        rechts.addWidget(self.variablen)
        for modul in vertragsbausteine.BAUSTEINE:
            self._option(self.module, modul.key, modul.titel,
                         modul.key in vertragsbausteine.STANDARD_BAUSTEINE)
        for modul in eigene:
            self._option(self.module, modul.key, modul.titel + " (eigener Baustein)", False)
        for key, label in vertragsbausteine.FELDER.items():
            self._option(self.variablen, key, label, key != "bearbeiter")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Abbrechen")
        self.hinzufuegen = buttons.addButton("Bausteine einfügen", QDialogButtonBox.ButtonRole.ActionRole)
        self.ersetzen = buttons.addButton("Dokumenttext ersetzen …", QDialogButtonBox.ButtonRole.ActionRole)
        self.hinzufuegen.clicked.connect(lambda: self._uebernehmen("einfuegen"))
        self.ersetzen.clicked.connect(lambda: self._uebernehmen("ersetzen"))
        buttons.rejected.connect(self.reject)
        self.module.itemChanged.connect(self._buttons_aktualisieren)
        layout.addWidget(buttons)
        self._buttons_aktualisieren()

    @staticmethod
    def _option(liste, key, label, vorauswahl):
        item = QListWidgetItem(label)
        item.setData(Qt.ItemDataRole.UserRole, key)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Checked if vorauswahl else Qt.CheckState.Unchecked)
        liste.addItem(item)

    @staticmethod
    def _markiert(liste):
        return [item.data(Qt.ItemDataRole.UserRole)
                for index in range(liste.count())
                if (item := liste.item(index)).checkState() == Qt.CheckState.Checked]

    def _buttons_aktualisieren(self, *_):
        hat_module = bool(self._markiert(self.module))
        self.hinzufuegen.setEnabled(hat_module)
        self.ersetzen.setEnabled(hat_module)

    def _uebernehmen(self, modus):
        self.modus = modus
        self.accept()


class VertragsgestaltungDialog(QDialog):
    def __init__(self, app, profil, parent=None, *, vertragstyp=None):
        super().__init__(parent)
        from core.vertragstypen import DIENSTLEISTUNGSVERTRAG
        self.app, self.profil = app, dict(profil)
        self.vertragstyp = vertragstyp or DIENSTLEISTUNGSVERTRAG
        self.setWindowTitle(f"{self.vertragstyp}: Vorlage gestalten")
        self.resize(1060, 670)
        self.bibliothek, self.vorlage = vertragsakte.vorlage_fuer(
            self.profil, prototyp_uebernehmen=True, vertragstyp=self.vertragstyp)
        self.spec = deepcopy(self.vorlage["spec"])
        self.index = -1
        self.geaendert = False
        layout = QVBoxLayout(self)
        from ui.bedienhinweise import als_kurzinfo
        self.bausteine_starter = QPushButton("Entwurf aus Bausteinen …")
        als_kurzinfo(self.bausteine_starter, "Texte, Überschriften und Platzhalter bearbeiten. "
                     "Änderungen werden erst für künftige PDF-Fassungen verwendet.")
        self.bausteine_starter.setEnabled(self._darf())
        self.bausteine_starter.clicked.connect(self._entwurf_aus_bausteinen)
        baustein_aktionen = QHBoxLayout()
        baustein_aktionen.addWidget(self.bausteine_starter)
        modern = QPushButton("Modernen Aufbau übernehmen …")
        modern.setEnabled(self._darf())
        modern.clicked.connect(self._modernen_aufbau)
        baustein_aktionen.addWidget(modern)
        self.eigenen_baustein = QPushButton("Absatz als eigenen Baustein speichern …")
        self.eigenen_baustein.clicked.connect(self._eigenen_baustein_speichern)
        self.eigenen_baustein.setToolTip("Separat im aktuellen Unternehmen speichern, nicht als Vorlagenrevision")
        baustein_aktionen.addWidget(self.eigenen_baustein)
        baustein_aktionen.addStretch()
        layout.addLayout(baustein_aktionen)
        split = QSplitter()
        layout.addWidget(split, 1)
        links = QWidget()
        split.addWidget(links)
        bearbeitung = QVBoxLayout(links)
        self.liste = QListWidget()
        self.liste.setAccessibleName("Vertragsbausteine")
        bearbeitung.addWidget(self.liste, 2)
        aktionen = QHBoxLayout()
        bearbeitung.addLayout(aktionen)
        for titel, slot in [
            ("Überschrift", lambda: self._add("heading", "Neue Überschrift")),
            ("Absatz", lambda: self._add("paragraph", "Neuer Absatz")),
            ("Hoch", lambda: self._verschieben(-1)),
            ("Runter", lambda: self._verschieben(1)),
            ("Entfernen", self._entfernen),
        ]:
            knopf = QPushButton(titel)
            knopf.clicked.connect(slot)
            aktionen.addWidget(knopf)
        self.text = QPlainTextEdit()
        self.text.setAccessibleName("Text des Vertragsbausteins")
        bearbeitung.addWidget(self.text, 2)
        felder = QHBoxLayout()
        bearbeitung.addLayout(felder)
        self.feld = QComboBox()
        self.feld.setAccessibleName("Vertragsfeld")
        for key, label, *_ in vertrags_demo.FELDER:
            self.feld.addItem(label, "{{custom.vertrag." + key + "}}")
        felder.addWidget(self.feld, 1)
        einfuegen = QPushButton("Feld einsetzen")
        einfuegen.clicked.connect(self._einfuegen)
        felder.addWidget(einfuegen)
        self.pdf = PdfPreviewWidget()
        split.addWidget(self.pdf)
        split.setSizes([470, 560])
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.addButton("Vorschau mit Beispieldaten",
                          QDialogButtonBox.ButtonRole.ActionRole).clicked.connect(self._vorschau)
        buttons.addButton("Erweitertes PDF-Layout …",
                          QDialogButtonBox.ButtonRole.ActionRole).clicked.connect(self._erweitert)
        buttons.accepted.connect(self._speichern)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.liste.currentRowChanged.connect(self._waehlen)
        self.text.textChanged.connect(self._text_aktualisieren)
        self._liste(0)
        self._vorschau()

    @property
    def _story(self):
        return self.spec["story"]

    def _darf(self):
        session = getattr(self.app, "session", None)
        return session is None or session.darf("akt_vertraege_vorlage")

    @staticmethod
    def _titel(node):
        art = {"heading": "Überschrift", "paragraph": "Absatz"}.get(node["type"])
        if not art:
            props = node.get("props", {})
            if node["type"] == "table" and str(props.get("cellStyle") or "").startswith("VertragDaten"):
                return "Unterschriftsfelder" if props.get("rowHeights") else "Vertragsdaten (Tabelle)"
            return f"Layoutbaustein ({node['type']})"
        text = node.get("props", {}).get("text", "").strip().splitlines()
        return f"{art}: {(text[0] if text else 'Leer')[:65]}"

    def _liste(self, index):
        self.liste.blockSignals(True)
        self.liste.clear()
        self.liste.addItems([self._titel(node) for node in self._story])
        self.liste.setCurrentRow(index)
        self.liste.blockSignals(False)
        self._waehlen(self.liste.currentRow())

    def _waehlen(self, index):
        self.index = index
        node = self._story[index] if index >= 0 else {}
        edit = node.get("type") in ("heading", "paragraph")
        self.text.blockSignals(True)
        self.text.setEnabled(edit and self._darf())
        self.eigenen_baustein.setEnabled(node.get("type") == "paragraph" and self._darf())
        self.text.setPlainText(node.get("props", {}).get("text", "") if edit else "")
        self.text.setPlaceholderText("Diesen Layoutbaustein im erweiterten PDF-Designer bearbeiten.")
        self.text.blockSignals(False)

    def _text_aktualisieren(self):
        if self.index >= 0 and self.text.isEnabled() and self._darf():
            node = self._story[self.index]
            node.setdefault("props", {})["text"] = self.text.toPlainText()
            self.liste.item(self.index).setText(self._titel(node))
            self.geaendert = True

    def _einfuegen(self):
        if self.text.isEnabled() and self._darf():
            self.text.insertPlainText(self.feld.currentData())
            self.text.setFocus()

    def _add(self, art, text):
        if not self._darf():
            return
        index = self.index + 1
        props = {"text": text}
        if art == "heading":
            props["level"] = 1
        self._story.insert(index, {"id": "vertrag-" + uuid4().hex, "type": art, "props": props})
        self.geaendert = True
        self._liste(index)
        self.text.selectAll()
        self.text.setFocus()

    def _verschieben(self, richtung):
        ziel = self.index + richtung
        if self._darf() and self.index >= 0 and 0 <= ziel < len(self._story):
            self._story.insert(ziel, self._story.pop(self.index))
            self.geaendert = True
            self._liste(ziel)

    def _entfernen(self):
        if not self._darf() or self.index < 0:
            return
        if QMessageBox.question(self, "Baustein entfernen", "Ausgewählten Baustein entfernen?") != QMessageBox.StandardButton.Yes:
            return
        del self._story[self.index]
        self.geaendert = True
        self._liste(min(self.index, len(self._story) - 1))

    def _eigenen_baustein_speichern(self):
        if not self._darf() or self.index < 0 or self._story[self.index].get("type") != "paragraph":
            return
        titel, ok = QInputDialog.getText(self, "Eigener Vertragsbaustein", "Name des Bausteins:")
        if not ok:
            return
        titel = titel.strip()
        try:
            vorhanden = next((entry for entry in self.bibliothek.liste()
                              if entry["dokumenttyp"] == vertragsbausteine.KLAUSEL_TYP
                              and entry["name"].casefold() == titel.casefold()), None)
            if vorhanden is not None and QMessageBox.question(
                self, "Eigenen Baustein aktualisieren?",
                "Eine neue Fassung dieses Bausteins separat speichern? Vorlagen und bisherige Fassungen "
                "bleiben unverändert.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
            ) != QMessageBox.StandardButton.Yes:
                return
            vertragsbausteine.eigenen_baustein_speichern(
                self.bibliothek, titel, self.text.toPlainText(), erwartet=vorhanden)
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
            QMessageBox.warning(self, "Eigener Vertragsbaustein", str(exc))
            return
        QMessageBox.information(self, "Eigener Vertragsbaustein",
                                "Für dieses Unternehmen separat gespeichert. Die Vorlage ist unverändert.")

    def _entwurf_aus_bausteinen(self):
        if not self._darf():
            return
        try:
            eigene = vertragsbausteine.eigene_bausteine(self.bibliothek)
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
            QMessageBox.warning(self, "Vertragsbausteine", str(exc))
            return
        dialog = _Bausteinauswahl(self, eigene)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            module = dialog._markiert(dialog.module)
            felder = dialog._markiert(dialog.variablen)
            ersetzen = dialog.modus == "ersetzen"
        finally:
            dialog.deleteLater()
        self._uebernehme_bausteine(module, felder, ersetzen=ersetzen, eigene=eigene)

    def _uebernehme_bausteine(self, module, felder, *, ersetzen=False, eigene=()):
        if not self._darf():
            return False
        try:
            bausteine = vertragsbausteine.entwurf_bausteine(
                module, felder, kompletter_text=ersetzen, eigene=eigene)
            if ersetzen:
                self._typueberschrift_setzen(bausteine)
        except (ValueError, TypeError) as exc:
            QMessageBox.warning(self, "Vertragsentwurf", str(exc))
            return False
        if ersetzen:
            if self._story and QMessageBox.question(
                self, "Dokumenttext ersetzen?",
                "Alle aktuellen Inhaltsbausteine im Editor werden ersetzt. "
                "Briefkopf, Seitenformat und gespeicherte Fassungen bleiben unverändert. "
                "Die neue Fassung wird erst mit „Speichern“ übernommen.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            ) != QMessageBox.StandardButton.Yes:
                return False
            self.spec["story"] = bausteine
            index = 0
        else:
            index = self.index + 1
            self._story[index:index] = bausteine
        self.geaendert = True
        self._liste(index)
        return True

    def _modernen_aufbau(self):
        if not self._darf() or QMessageBox.question(
                self, "Modernen Aufbau übernehmen",
                "Den bisherigen Vertragstext durch den modernen Starter ersetzen? "
                "Briefkopf und Papier bleiben erhalten. Die Vorlage wird erst beim Speichern geändert."
        ) != QMessageBox.StandardButton.Yes:
            return
        layout = vertrags_demo.modernes_layout()
        self._typueberschrift_setzen(layout["story"])
        self.spec = vertrags_demo.modernes_layout_uebernehmen(self.spec, layout)
        self.geaendert = True
        self._liste(0)
        self._vorschau()

    def _typueberschrift_setzen(self, story):
        from html import escape
        from core.vertragstypen import vertragstyp_titel
        if story and story[0].get("type") == "heading":
            story[0]["props"]["text"] = escape(vertragstyp_titel(self.vertragstyp))

    def _pdf_bytes(self):
        if not self._story:
            raise ValueError("Die Vorlage braucht mindestens einen Baustein.")
        muster = vertrags_demo.beispielwerte()
        return vertragsakte.vertrag_pdf_bytes(
            self.profil, self.spec, muster,
            empfaenger={"name": muster["auftraggeber"],
                        "adresse_zeilen": ["Beispielweg 10", "54321 Beispielstadt"]})

    def _vorschau(self):
        try:
            self.pdf.load(self._pdf_bytes())
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
            QMessageBox.warning(self, "PDF-Vorschau", str(exc))

    def _schreiben(self):
        self._pdf_bytes()
        ident = self.vorlage["meta"]["id"]
        if ident:
            self.bibliothek.speichern(ident, self.spec, erwartet=self.vorlage["revision"])
        else:
            _, aktuell = vertragsakte.vorlage_fuer(self.profil, vertragstyp=self.vertragstyp)
            if aktuell["meta"]["id"]:
                raise ValueError("Die Vorlage wurde inzwischen angelegt. Bitte den Editor neu öffnen.")
            typenschluessel = vertragsakte.vertragstyp_bibliothek_schluessel(self.vertragstyp)
            meta = self.bibliothek.anlegen(self.spec["name"], dokumenttyp=typenschluessel, spec=self.spec)
            ident = meta["id"]
        self.geaendert = False
        return ident

    def _speichern(self):
        if not self._darf():
            return
        try:
            if self.geaendert:
                self._schreiben()
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
            QMessageBox.warning(self, "Vertragsvorlage", str(exc))
            return
        self.accept()

    def _erweitert(self):
        if not self._darf():
            return
        from integrations.reportlab_designer.launcher import starten

        try:
            if self.geaendert:
                if QMessageBox.question(self, "Erweitertes PDF-Layout",
                                         "Änderungen speichern und den PDF-Designer öffnen?") != QMessageBox.StandardButton.Yes:
                    return
                ident = self._schreiben()
            else:
                _, vorlage = vertragsakte.vorlage_fuer(self.profil, anlegen=True, vertragstyp=self.vertragstyp)
                ident = vorlage["meta"]["id"]
            starten(ident, self.bibliothek.root)
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
            QMessageBox.warning(self, "Erweitertes PDF-Layout", str(exc))
            return
        self.accept()

