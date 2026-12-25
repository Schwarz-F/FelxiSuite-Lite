# -*- coding: utf-8 -*-
"""Schrittweise Treffersuche und Vorschau-Dialoge des Hauptfensters."""
from sqlite3 import Error as SQLiteError
from time import perf_counter

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QDialog, QLabel, QMessageBox, QPushButton, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout,
)
from ui.sizing import fit_to_screen, editable_columns


def _sammlung(path, section):
    from core.record_operations import sammlungsseite
    position = -1
    while seite := sammlungsseite(path, section, position):
        for position, record in seite:
            yield record


def _suchtext(*werte):
    return " ".join(str(wert) if wert is not None else "" for wert in werte).lower()


def _suchtreffer(records, query):
    """Ein Schritt pro Datensatz, auch bei einer Suche ohne Treffer."""
    from core import storage
    for rec in records:
        empf = rec.get("empfaenger") or {}
        positionen = " ".join(str(item.get("name") or "") for item in rec.get("items") or []
                              if isinstance(item, dict))
        hay = _suchtext(rec.get("rechnungsnummer"), rec.get("typ"), rec.get("bestellnr"),
                         empf.get("name"), empf.get("kundennr"), rec.get("status"),
                         rec.get("datum"), rec.get("bemerkung"), positionen)
        if query in hay:
            yield ("Beleg", f"{rec.get('typ', '')} {rec.get('rechnungsnummer', '')}".strip(),
                   f"{empf.get('name', '')} · {rec.get('datum', '')} · {rec.get('status', '')}",
                   f"{rec.get('gesamtbetrag', 0):.2f} EUR", {"id": rec.get("id")})
        else:
            yield None

    for kunde in _sammlung(storage.KUNDEN_PATH, "kunden"):
        hay = _suchtext(*(kunde.get(feld) for feld in
                         ("name", "kundennr", "email", "telefon", "ort", "ansprechpartner")))
        if query in hay:
            yield ("Kunde", kunde.get("name", ""),
                   f"Kundennr {kunde.get('kundennr', '')} · {kunde.get('ort', '')}",
                   kunde.get("email", ""), kunde)
        else:
            yield None

    for artikel in _sammlung(storage.ARTIKEL_PATH, "artikel"):
        if query in _suchtext(artikel.get("name"), artikel.get("beschreibung")):
            yield ("Artikel", artikel.get("name", ""), (artikel.get("beschreibung") or "")[:60],
                   f"VK {artikel.get('vk_preis', 0):.2f} EUR", artikel)
        else:
            yield None

    for person in _sammlung(storage.PERSONAL_PATH, "mitarbeiter"):
        adresse = person.get("adresse", "")
        if isinstance(adresse, list):
            adresse = " ".join(map(str, adresse))
        hay = _suchtext(person.get("name"), person.get("persnr"), person.get("email"),
                         person.get("lohnart"), adresse)
        if query in hay:
            yield ("Mitarbeiter", person.get("name", ""),
                   f"Pers.-Nr. {person.get('persnr', '')} · {person.get('lohnart', '')}",
                   person.get("email", ""), person)
        else:
            yield None


class GlobaleSucheMixin:
    def _globale_suche(self, query, *, server_snapshot=None, register=None):
        """Öffnet die Suche über Belege, Kunden, Artikel und Personal."""
        if not query:
            return
        schritte = (iter(server_snapshot.hits) if server_snapshot is not None
                    else _suchtreffer(tuple(self.belege_records), query.lower()))
        deferred = []
        treffer = []
        seitengroesse = 100
        sichtlimit = seitengroesse
        sichtbar = 0
        sucht = True
        fehler = False

        dlg = QDialog(self)
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        dlg.setWindowTitle(f"Globale Suche – '{query}'")
        fit_to_screen(dlg, 760, 520, min_w=520, min_h=360)
        v = QVBoxLayout(dlg)
        tree = QTreeWidget()
        tree.setColumnCount(4)
        tree.setHeaderLabels(["Bereich", "Treffer", "Details", "Zusatz"])
        tree.setAlternatingRowColors(True)
        tree.setRootIsDecorated(False)
        tree.setUniformRowHeights(True)
        v.addWidget(tree, 1)

        status = QLabel("Suche läuft …")
        v.addWidget(status)
        weitere = QPushButton("Weitere Treffer")
        weitere.hide()
        v.addWidget(weitere, alignment=Qt.AlignRight)

        timer = QTimer(dlg)
        timer.setInterval(5)

        def anzeigen():
            nonlocal sichtbar
            ende = min(sichtlimit, len(treffer))
            if ende > sichtbar:
                eintraege = []
                for bereich, titel, details, zusatz, payload in treffer[sichtbar:ende]:
                    texte = [str(wert) if wert is not None else ""
                             for wert in (bereich, titel, details, zusatz)]
                    item = QTreeWidgetItem(texte)
                    item.setData(0, Qt.UserRole, payload)
                    eintraege.append(item)
                tree.addTopLevelItems(eintraege)
                if sichtbar == 0:
                    editable_columns(tree)
                sichtbar = ende
            weitere.setVisible(sichtbar < len(treffer))
            if fehler:
                status.setText(f"Suche abgebrochen · {len(treffer)} Treffer gefunden")
            elif sucht:
                status.setText(f"Suche läuft … · {sichtbar} von {len(treffer)} Treffern")
            elif treffer:
                status.setText(f"{sichtbar} von {len(treffer)} Treffern")
            else:
                status.setText("Keine Treffer in den freigegebenen zentralen Bereichen."
                               if server_snapshot is not None else "Keine Treffer in Belegen, Kunden, Artikeln oder Personal.")
            if server_snapshot is not None and not sucht and server_snapshot.limited:
                status.setText(status.text()+" · Suchumfang begrenzt")

        def weitersuchen():
            nonlocal sucht, fehler
            bis = perf_counter() + 0.008
            try:
                while perf_counter() < bis:
                    treffer_schritt = next(schritte)
                    if treffer_schritt is not None:
                        treffer.append(treffer_schritt)
            except StopIteration:
                sucht = False
                timer.stop()
            except (SQLiteError, OSError, TypeError, ValueError):
                sucht = False
                fehler = True
                timer.stop()
            anzeigen()

        def weitere_anzeigen():
            nonlocal sichtlimit
            sichtlimit += seitengroesse
            anzeigen()

        timer.timeout.connect(weitersuchen)
        weitere.clicked.connect(weitere_anzeigen)

        def _oeffnen(item, _col=0):
            """Rechtsklick/Manuell: zum Treffer im jeweiligen Programmteil."""
            bereich = item.text(0)
            data = item.data(0, Qt.UserRole)
            if server_snapshot is not None:
                deferred.append(("navigate",data));dlg.accept();return
            if bereich == "Beleg":
                self.tabs.setCurrentWidget(self.uebersicht_tab)
                self.uebersicht_tab.refresh()
                self.uebersicht_tab.beleg_vorauswaehlen(data["id"])
            elif bereich == "Kunde":
                self.tabs.setCurrentWidget(self.kunden_tab)
                self.kunden_tab.e_search.setText(data.get("name", ""))
                self.kunden_tab.refresh()
            elif bereich == "Artikel":
                self._artikel_oeffnen(data.get("name", ""))
            elif bereich == "Mitarbeiter":
                if getattr(self, "personal_tab", None):
                    self.tabs.setCurrentWidget(self.personal_tab)
                    self.personal_tab.refresh()

        def _vorschau(item, _col=0):
            """Doppelklick: Objekt direkt in einem neuen Fenster öffnen."""
            bereich = item.text(0)
            data = item.data(0, Qt.UserRole)
            if server_snapshot is not None:
                deferred.append(("preview",data));dlg.accept();return
            if bereich == "Beleg":
                rec = next((r for r in self.belege_records
                            if r.get("id") == data.get("id")), None)
                if not rec:
                    return QMessageBox.information(
                        dlg, "Globale Suche",
                        "Dieser Beleg ist nicht mehr vorhanden (gel\u00f6scht).")
                from ui.vorschau_dialog import VorschauDialog
                VorschauDialog(self, rec, dlg).exec()
            elif bereich == "Kunde":
                self._kunde_vorschau(data, dlg)
            elif bereich == "Artikel":
                self._artikel_vorschau(data, dlg)
            elif bereich == "Mitarbeiter":
                self._mitarbeiter_vorschau(data, dlg)

        from PySide6.QtWidgets import QMenu
        tree.setContextMenuPolicy(Qt.CustomContextMenu)

        def _menu(pos):
            item = tree.itemAt(pos)
            if not item:
                return
            data = item.data(0, Qt.UserRole)
            bereich = item.text(0)
            ziel = {"Beleg": "\u00dcbersicht",
                    "Kunde": "Kunden-Tab",
                    "Artikel": "Artikel",
                    "Mitarbeiter": "Personal"}.get(bereich, "")
            menu = QMenu(tree)
            act_v = menu.addAction("Vorschau \u00f6ffnen")
            act_s = menu.addAction(f"In {ziel} anzeigen"
                                   if ziel else "Anzeigen")
            act_w = (menu.addAction("In Word \u00f6ffnen")
                     if bereich == "Beleg" and server_snapshot is None else None)
            act = menu.exec(tree.viewport().mapToGlobal(pos))
            if act is act_v:
                _vorschau(item)
            elif act is act_s:
                _oeffnen(item)
            elif act_w is not None and act is act_w:
                rec = next((r for r in self.belege_records
                            if r.get("id") == data.get("id")), None)
                if rec:
                    from core.doktypen import word_verbot_grund
                    grund = word_verbot_grund(rec.get("typ", ""))
                    if grund:
                        QMessageBox.information(
                            self, "Word-Bearbeitung", grund)
                        return
                    try:
                        from services.word_export import word_oeffnen
                        word_oeffnen(self, rec)
                    except Exception:
                        pass

        tree.itemDoubleClicked.connect(_vorschau)
        tree.customContextMenuRequested.connect(_menu)
        hint = QLabel("Doppelklick: Vorschau \u00f6ffnen · Rechtsklick: "
                      "im jeweiligen Programmteil anzeigen")
        hint.setStyleSheet("color: #8a8a8a;")
        v.addWidget(hint)
        b = QPushButton("Schließen")
        b.clicked.connect(dlg.reject)
        v.addWidget(b, alignment=Qt.AlignRight)
        dlg.finished.connect(timer.stop)
        if server_snapshot is not None:
            hint.setText(hint.text()+" · Zentral: "+", ".join(server_snapshot.areas))
        if register is not None:register(dlg,tree)
        timer.start()
        dlg.exec()
        return deferred[0] if deferred else None

    # ------------------------------------------------------------ Suchvorschau
    def _kunde_vorschau(self, kunde, parent=None, *, server_projection=False, register=None):
        """Kunde als Vorschau-Fenster (Details, ohne Bearbeiten)."""
        k = kunde or {}
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Kundenvorschau – {k.get('name', '')}")
        fit_to_screen(dlg, 520, 480, min_w=380, min_h=340)
        v = QVBoxLayout(dlg)
        tree = QTreeWidget()
        tree.setColumnCount(2)
        tree.setHeaderLabels(["Feld", "Wert"])
        editable_columns(tree)
        felder = [("Name", k.get("name", "")),
                  ("Kundennr", k.get("kundennr", "")),
                  ("Anrede", k.get("anrede", "")),
                  ("Ansprechpartner", k.get("ansprechpartner", "")),
                  ("E-Mail", k.get("email", "")),
                  ("Telefon", k.get("telefon", "")),
                  ("USt-IdNr.", k.get("ustid", "")),
                  ("Kauf auf Rechnung", "Nicht verfügbar" if server_projection and "kauf_auf_rechnung" not in k
                   else ("ja" if k.get("kauf_auf_rechnung") else "nein"))]
        for zeile in k.get("adresse_zeilen", []) or [
                "\n".join([k.get("strasse", ""),
                           f"{k.get('plz', '')} {k.get('ort', '')}"]).strip()]:
            felder.append(("Adresse", zeile))
        for feld, wert in felder:
            if str(wert or "").strip():
                tree.addTopLevelItem(QTreeWidgetItem([feld, str(wert)]))
        v.addWidget(tree, 1)
        b = QPushButton("Schließen")
        b.clicked.connect(dlg.accept)
        v.addWidget(b, alignment=Qt.AlignRight)
        if register is not None:register(dlg,tree)
        dlg.exec()

    def _artikel_vorschau(self, artikel, parent=None, *, server_projection=False, register=None):
        """Artikel als Vorschau-Fenster."""
        a = artikel or {}
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Artikelvorschau – {a.get('name', '')}")
        fit_to_screen(dlg, 520, 420, min_w=380, min_h=300)
        v = QVBoxLayout(dlg)
        tree = QTreeWidget()
        tree.setColumnCount(2)
        tree.setHeaderLabels(["Feld", "Wert"])
        editable_columns(tree)
        bestand = a.get("bestand")
        def price(field, suffix, digits, fallback):
            return ("Nicht verfügbar" if server_projection and field not in a
                    else f"{a.get(field,fallback):.{digits}f}{suffix}")
        for feld, wert in [
                ("Name", a.get("name", "")),
                ("Beschreibung", a.get("beschreibung", "")),
                ("EK-Preis", price("ek_preis"," EUR",2,0)),
                ("VK-Preis", price("vk_preis"," EUR",2,0)),
                ("MwSt", price("mwst","%",0,19)),
                ("Bestand", "Nicht verfügbar" if server_projection and bestand is None else ("∞" if bestand is None
                 else f"{bestand:g}"))]:
            if str(wert or "").strip():
                tree.addTopLevelItem(QTreeWidgetItem([feld, str(wert)]))
        v.addWidget(tree, 1)
        b = QPushButton("Schließen")
        b.clicked.connect(dlg.accept)
        v.addWidget(b, alignment=Qt.AlignRight)
        if register is not None:register(dlg,tree)
        dlg.exec()

    def _mitarbeiter_vorschau(self, m, parent=None):
        """Mitarbeiter als Vorschau-Fenster."""
        m = m or {}
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Mitarbeiter-Vorschau – {m.get('name', '')}")
        fit_to_screen(dlg, 520, 420, min_w=380, min_h=300)
        v = QVBoxLayout(dlg)
        tree = QTreeWidget()
        tree.setColumnCount(2)
        tree.setHeaderLabels(["Feld", "Wert"])
        editable_columns(tree)
        adresse = m.get("adresse")
        if isinstance(adresse, list):
            adresse = "\n".join(adresse)
        for feld, wert in [
                ("Name", m.get("name", "")),
                ("Personal-Nr.", m.get("persnr", "")),
                ("E-Mail", m.get("email", "")),
                ("Lohnart", m.get("lohnart", "")),
                ("Stundensatz", f"{m.get('satz', 0):.2f} EUR"),
                ("Wochenstunden", f"{m.get('wochenstunden', 0):g}"),
                ("Adresse", adresse or "")]:
            if str(wert or "").strip():
                tree.addTopLevelItem(QTreeWidgetItem([feld, str(wert)]))
        v.addWidget(tree, 1)
        b = QPushButton("Schließen")
        b.clicked.connect(dlg.accept)
        v.addWidget(b, alignment=Qt.AlignRight)
        dlg.exec()

