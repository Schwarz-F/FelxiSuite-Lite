"""Dialoge der Warenwirtschaft: Buchungen, Artikelpflege, Reports.

Kompatibilität: ``warenwirtschaft`` reexportiert alle öffentlichen Klassen.
Die Funktionen zum Laden/Buchen verbleiben in der ursprünglichen WWS-API.
"""
import os
import uuid
from datetime import datetime, timedelta

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QDoubleSpinBox, QFileDialog, QFormLayout, QGridLayout, QGroupBox,
    QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPushButton, QTableWidget,
    QTableWidgetItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)
from application.lagerbewegung_service import LagerbewegungService
from ui.context_menu import attach_standard_context_menu
from ui.sizing import editable_columns
from warenwirtschaft import (
    AUSGANG_GRUENDE, _S, _load, _save, _parse_date,
    artikel_an_ort, bestand_verschieben, build_lieferschein_pdf,
    hauptlager_id, journal_eintrag, load_artikel, load_journal,
    load_lagerorte, load_lieferscheine, save_artikel, status_text,
    sync_bestaende,
)

# ---------------------------------------------------------------------------
# Buchungs-Dialoge (eigene Fenster statt Untertabs)
# ---------------------------------------------------------------------------
class _BuchungsDialog(QDialog):
    """Basis für WWS-Buchungsdialoge:modal, kompakt, nach dem Buchen
    werden Journal + Bestand der Host-Seite aktualisiert."""

    def __init__(self, host, titel):
        super().__init__(host)
        self.host = host
        self.setWindowTitle(titel)
        self.setModal(True)
        self.setMinimumWidth(560)
        self._built = False

    def _journal_baum(self, lay, headers, filter_typ):
        """Journal-Auszug (letzte Bewegungen dieses Typs)."""
        lay.addWidget(QLabel("Letzte Buchungen:"))
        self.journal_tree = QTreeWidget()
        self.journal_tree.setColumnCount(len(headers))
        self.journal_tree.setHeaderLabels(headers)
        self.journal_tree.setRootIsDecorated(False)
        self.journal_tree.setAlternatingRowColors(True)
        editable_columns(self.journal_tree)
        lay.addWidget(self.journal_tree, 1)
        self._filter_typ = filter_typ
        self._journal_refresh()

    def _journal_refresh(self):
        if not hasattr(self, "journal_tree"):
            return
        t = self.journal_tree
        t.setSortingEnabled(False)
        t.clear()
        for e in reversed([x for x in load_journal()
                           if x["typ"] == self._filter_typ][-100:]):
            t.addTopLevelItem(QTreeWidgetItem(self._journal_zeile(e)))
        t.setSortingEnabled(True)

    def _journal_zeile(self, e):
        raise NotImplementedError

    def _fertig(self):
        """Dialog schließen; Host aktualisiert sich selbst."""
        self.accept()


class UmlagerungDialog(_BuchungsDialog):
    """Umlagerung: Artikel suchen, Von/Nach-Lagerort wählen, umbuchen."""

    def __init__(self, host, *, server_binding=None):
        super().__init__(host, "Umlagerung buchen")
        self._server_transfer=server_binding
        v = QVBoxLayout(self)

        gb = QGroupBox("Artikel auswählen")
        av = QVBoxLayout(gb)
        self.suche = QLineEdit()
        self.suche.setPlaceholderText("Artikel suchen (Name oder Artikelnr) …")
        self.suche.textChanged.connect(self._filter)
        av.addWidget(self.suche)
        self.liste = QTreeWidget()
        self.liste.setColumnCount(4)
        self.liste.setHeaderLabels(["Artikel", "Gesamtbestand",
                                    "Am Quellort", "Artikelnr"])
        self.liste.setRootIsDecorated(False)
        self.liste.setAlternatingRowColors(True)
        editable_columns(self.liste)
        self.liste.itemSelectionChanged.connect(self._sel_changed)
        av.addWidget(self.liste, 1)
        v.addWidget(gb, 1)

        gb2 = QGroupBox("Umbuchen")
        form = QGridLayout(gb2)
        form.addWidget(QLabel("Von:"), 0, 0)
        self.von = QComboBox()
        self.von.setMinimumWidth(200)
        self.von.currentIndexChanged.connect(self._orte_changed)
        form.addWidget(self.von, 0, 1)
        form.addWidget(QLabel("Nach:"), 0, 2)
        self.nach = QComboBox()
        self.nach.setMinimumWidth(200)
        form.addWidget(self.nach, 0, 3)
        form.addWidget(QLabel("Menge:"), 1, 0)
        self.menge = QDoubleSpinBox()
        self.menge.setRange(0, 1e6)
        self.menge.setDecimals(2)
        self.menge.setMinimumHeight(34)
        self.menge.setValue(1)
        form.addWidget(self.menge, 1, 1)
        self.lbl_vorh = QLabel("")
        self.lbl_vorh.setStyleSheet("color:#8a8a8a; font-size:11px;")
        form.addWidget(self.lbl_vorh, 1, 2, 1, 2)
        b = QPushButton("Umbuchen");self.b_umbuchen=b
        b.setMinimumHeight(38)
        b.clicked.connect(self._buchen)
        form.addWidget(b, 2, 3, alignment=Qt.AlignRight)
        form.setColumnStretch(1, 1)
        v.addWidget(gb2)

        brow = QHBoxLayout()
        bc = QPushButton("Schließen");self.b_schliessen=bc
        bc.setProperty("class", "secondary")
        bc.clicked.connect(self._fertig)
        brow.addWidget(bc)
        brow.addStretch()
        v.addLayout(brow)

        if server_binding is not None:
            server_binding.attach(self);return
        orte = load_lagerorte()
        for o in orte:
            self.von.addItem(o["name"], o["id"])
            self.nach.addItem(o["name"], o["id"])
        if self.nach.count() > 1:
            self.nach.setCurrentIndex(1)
        self._filter()

    def _artikel(self, node=None):
        if self._server_transfer is not None:return self._server_transfer.product()
        if node is None:
            sel = self.liste.selectedItems()
            if not sel:
                return None
            node = sel[0]
        art_id = node.data(0, Qt.UserRole)
        name = node.data(1, Qt.UserRole)
        stamm = load_artikel()
        if art_id:
            return next((a for a in stamm if a.get("id") == art_id), None)
        return next((a for a in stamm if a.get("name") == name), None)

    def _filter(self):
        if self._server_transfer is not None:return self._server_transfer.filter()
        q = self.suche.text().strip().lower()
        self.liste.setSortingEnabled(False)
        self.liste.clear()
        von_id = self.von.currentData()
        for a in load_artikel():
            hay = (a.get("name", "") + " " + a.get("artikelnr", "")).lower()
            if q and q not in hay:
                continue
            bestand = a.get("bestand")
            am_ort = artikel_an_ort(a, von_id) if von_id else None
            node = QTreeWidgetItem([
                a.get("name", ""),
                "∞" if bestand is None else f"{bestand:g}",
                "-" if am_ort is None else f"{am_ort:g}",
                a.get("artikelnr", "")])
            node.setData(0, Qt.UserRole, a.get("id", ""))
            node.setData(1, Qt.UserRole, a.get("name", ""))
            if am_ort is not None and am_ort <= 0:
                node.setForeground(2, QColor("#e05c5c"))
            self.liste.addTopLevelItem(node)
        self.liste.setSortingEnabled(True)

    def _sel_changed(self):
        if self._server_transfer is not None:return self._server_transfer.controls()
        art = self._artikel()
        von_id = self.von.currentData()
        if not art:
            self.lbl_vorh.setText("")
            return
        vorh = artikel_an_ort(art, von_id)
        if vorh is None:
            self.lbl_vorh.setText("Artikel ist unbegrenzt geführt "
                                  "(keine Lagerbuchung möglich).")
        else:
            self.lbl_vorh.setText(
                f"Verfügbar am Quellort '{self.von.currentText()}': {vorh:g}")

    def _orte_changed(self, *_):
        self._filter()
        self._sel_changed()

    def _buchen(self):
        if self._server_transfer is not None:return self._server_transfer.prepare()
        art = self._artikel()
        von, nach = self.von.currentData(), self.nach.currentData()
        menge = self.menge.value()
        if not art:
            return QMessageBox.warning(self, "Umlagerung", "Artikel wählen.")
        try:
            LagerbewegungService().umlagern(
                art["name"], von, nach, menge,
                artikel_id=art.get("id"),
                von_name=self.von.currentText(), nach_name=self.nach.currentText())
        except (ValueError, RuntimeError) as exc:
            return QMessageBox.warning(self, "Umlagerung", str(exc))
        self.menge.setValue(1)
        self._filter()
        self._sel_changed()
        QMessageBox.information(self, "Umlagerung",
                                f"{menge:g} × '{art['name']}' umgebucht.")

    def _fertig(self):
        if self._server_transfer is not None:return self._server_transfer.reject()
        return super()._fertig()

    def reject(self):
        if getattr(self,'_server_transfer',None) is not None:return self._server_transfer.reject()
        return super().reject()

    def force_close(self):
        if self._server_transfer is not None:return self._server_transfer.force_close()
        return super().reject()

    def closeEvent(self,event):
        if getattr(self,'_server_transfer',None) is None:return super().closeEvent(event)
        self._server_transfer.reject()
        if self._server_transfer.closing:event.accept()
        else:event.ignore()

    def _journal_zeile(self, e):
        return [e["zeit"], e["artikel"], e.get("info", ""),
                f"{abs(e['menge']):g}"]


class WareneingangDialog(_BuchungsDialog):
    """Wareneingang: Artikel (ggf. neu), Lieferant, Lagerort, Menge, EK."""

    def __init__(self, host):
        super().__init__(host, "Wareneingang buchen")
        v = QVBoxLayout(self)
        gb = QGroupBox("Wareneingang buchen")
        grid = QGridLayout(gb)

        def _f(label, widget, r, c):
            grid.addWidget(QLabel(label), r, c)
            grid.addWidget(widget, r, c + 1)

        # Lieferant: Auswahl über Dialog (Stammdaten aus Lieferanten-
        # verwaltung); Feld bleibt 'lieferant', damit das Journal den
        # Namen weiter als Info schreibt.
        lrow = QHBoxLayout()
        self.lieferant = QLineEdit()
        self.lieferant.setPlaceholderText("Lieferant wählen …")
        lrow.addWidget(self.lieferant, 1)
        b_lieferant = QPushButton("Lieferant wählen …")
        b_lieferant.setProperty("class", "secondary")
        b_lieferant.clicked.connect(self._lieferant_waehlen)
        lrow.addWidget(b_lieferant)
        self._lieferant = None
        lw = QWidget()
        lw.setLayout(lrow)
        _f("Lieferant:", lw, 0, 0)
        # Optionaler EK-Bestellabgleich: dieselbe Positionsverwaltung
        # wie in der Einkaufsübersicht; Einzelbuchungen bleiben möglich.
        best_row = QHBoxLayout()
        self.bestell_combo = QComboBox()
        self.bestell_combo.addItem("Ohne Bestellzuordnung", None)
        from core.storage import load_bestellungen
        for best in load_bestellungen():
            if best.get("status") in ("offen", "teilgeliefert"):
                self.bestell_combo.addItem(
                    f"{best.get('bestellnr', '')} · {best.get('lieferant', '')}",
                    best.get("id"))
        best_row.addWidget(self.bestell_combo, 1)
        b_abgleich = QPushButton("Bestellung abgleichen …")
        b_abgleich.clicked.connect(self._bestellung_abgleichen)
        best_row.addWidget(b_abgleich)
        grid.addWidget(QLabel("Bestellung:"), 3, 0)
        grid.addLayout(best_row, 3, 1, 1, 3)
        self.artikel = QComboBox()
        self.artikel.setEditable(True)
        self.artikel.setMinimumWidth(240)
        self.artikel.addItems([a["name"] for a in load_artikel()])
        self.loc = QComboBox()
        for o in load_lagerorte():
            self.loc.addItem(o["name"], o["id"])
        self.menge = QLineEdit("1"); self.menge.setFixedWidth(80)
        self.ek = QLineEdit(); self.ek.setFixedWidth(90)
        self.ek.setPlaceholderText("unverändert")
        _f("Artikel:", self.artikel, 0, 2)
        _f("Lagerort:", self.loc, 1, 0)
        _f("Menge:", self.menge, 1, 2)
        _f("Neuer EK (€, optional):", self.ek, 2, 0)
        b = QPushButton("Einbuchen")
        b.clicked.connect(self._buchen)
        grid.addWidget(b, 2, 2, alignment=Qt.AlignRight)
        v.addWidget(gb)
        self._journal_baum(v, ["Datum", "Lieferant", "Artikel",
                               "Lagerort", "Menge", "EK"], "Eingang")
        brow = QHBoxLayout()
        bc = QPushButton("Schließen")
        bc.setProperty("class", "secondary")
        bc.clicked.connect(self._fertig)
        brow.addWidget(bc)
        brow.addStretch()
        v.addLayout(brow)

    def _bestellung_abgleichen(self):
        ident = self.bestell_combo.currentData()
        if not ident:
            return QMessageBox.information(self, "Wareneingang",
                                           "Bitte zuerst eine Bestellung auswählen.")
        from ww_ribbon_dialoge import BestellAbgleichDialog
        BestellAbgleichDialog(self, ident).exec()
        self._journal_refresh()
        self.host.refresh_bestand()
        from core.storage import load_bestellungen
        previous = ident
        self.bestell_combo.clear()
        self.bestell_combo.addItem("Ohne Bestellzuordnung", None)
        for b in load_bestellungen():
            if b.get("status") in ("offen", "teilgeliefert"):
                self.bestell_combo.addItem(
                    f"{b.get('bestellnr', '')} · {b.get('lieferant', '')}", b.get("id"))
        self.bestell_combo.setCurrentIndex(max(0, self.bestell_combo.findData(previous)))

    def _buchen(self):
        if self.bestell_combo.currentData():
            return self._bestellung_abgleichen()
        name = self.artikel.currentText().strip()
        try:
            menge = float(self.menge.text().replace(",", "."))
        except ValueError:
            return QMessageBox.warning(self, "Fehler", "Menge muss eine Zahl sein.")
        if not name or menge <= 0:
            return QMessageBox.warning(self, "Fehler", "Artikel und Menge > 0 angeben.")
        art = next((a for a in load_artikel()
                    if a.get("name", "").casefold() == name.casefold()), None)
        neu = art is None
        if neu and QMessageBox.question(self, "Neuer Artikel",
                f"'{name}' existiert nicht. Neu anlegen?") != QMessageBox.Yes:
            return
        umstellen = bool(art and art.get('bestand') is None)
        if umstellen and QMessageBox.question(self, "Bestandsführung",
                f"'{name}' ist als unbegrenzt geführt. Auf Bestandsführung umstellen?"
                ) != QMessageBox.Yes:
            return
        ek_text = self.ek.text().strip()
        try:
            ek = float(ek_text.replace(",", ".")) if ek_text else None
            LagerbewegungService().bewegung(
                art['name'] if art else name, menge, self.loc.currentData(),
                typ='Eingang', info=self.lieferant.text().strip(),
                artikel_id=art.get("id") if art else None,
                ort_name=self.loc.currentText(), ek_preis=ek,
                unbegrenzt_umstellen=umstellen, neu_anlegen=neu)
        except (ValueError, RuntimeError) as exc:
            return QMessageBox.warning(self, "Wareneingang", str(exc))
        self.menge.setText("1")
        self.ek.clear()
        self._journal_refresh()
        self.host.refresh_bestand()

    def _lieferant_waehlen(self):
        """Lieferant über Auswahldialog wählen (Lieferantenverwaltung)."""
        from ww_lieferanten import LieferantAuswahlDialog, lieferanten_profil_von_app
        dlg = LieferantAuswahlDialog(self,
                                     vorwahl=self.lieferant.text().strip(),
                                     profil=lieferanten_profil_von_app(getattr(self.host,"app",None)))
        if dlg.exec() == QDialog.Accepted and dlg.gewaehlt:
            self._lieferant = dlg.gewaehlt
            self.lieferant.setText(
                f"{dlg.gewaehlt.get('lieferantennr', '')} · "
                f"{dlg.gewaehlt.get('name', '')}".strip(" ·"))

    def _journal_zeile(self, e):
        wert = e.get("wert", 0)
        ek = f"{abs(wert) / e['menge']:.2f}" if e.get("menge") else "-"
        return [e["zeit"], e.get("info", ""), e["artikel"],
                e.get("lagerort", "-"), f"{e['menge']:g}", f"{ek} EUR"]


class WarenausgangDialog(_BuchungsDialog):
    """Warenausgang ohne Verkauf (Schwund, Verderb, Eigenverbrauch …)."""

    def __init__(self, host):
        super().__init__(host, "Warenausgang buchen")
        v = QVBoxLayout(self)
        gb = QGroupBox("Warenausgang buchen (ohne Verkauf, "
                       "z. B. Schwund/Bruch)")
        grid = QGridLayout(gb)

        def _f(label, widget, r, c):
            grid.addWidget(QLabel(label), r, c)
            grid.addWidget(widget, r, c + 1)

        self.artikel = QComboBox()
        self.artikel.setEditable(True)
        self.artikel.setMinimumWidth(240)
        self.artikel.addItems([a["name"] for a in load_artikel()])
        self.loc = QComboBox()
        for o in load_lagerorte():
            self.loc.addItem(o["name"], o["id"])
        self.menge = QLineEdit("1"); self.menge.setFixedWidth(80)
        self.grund = QComboBox()
        self.grund.addItems(AUSGANG_GRUENDE)
        _f("Artikel:", self.artikel, 0, 0)
        _f("Lagerort:", self.loc, 0, 2)
        _f("Menge:", self.menge, 1, 0)
        _f("Grund:", self.grund, 1, 2)
        b = QPushButton("Ausbuchen")
        b.setProperty("class", "danger")
        b.clicked.connect(self._buchen)
        grid.addWidget(b, 2, 2, alignment=Qt.AlignRight)
        v.addWidget(gb)
        self._journal_baum(v, ["Datum", "Artikel", "Lagerort", "Menge",
                               "Grund"], "Ausgang")
        brow = QHBoxLayout()
        bc = QPushButton("Schließen")
        bc.setProperty("class", "secondary")
        bc.clicked.connect(self._fertig)
        brow.addWidget(bc)
        brow.addStretch()
        v.addLayout(brow)

    def _buchen(self):
        name = self.artikel.currentText().strip()
        try:
            menge = float(self.menge.text().replace(",", "."))
        except ValueError:
            return QMessageBox.warning(self, "Fehler", "Menge muss eine Zahl sein.")
        if not name or menge <= 0:
            return QMessageBox.warning(self, "Fehler", "Artikel und Menge > 0 angeben.")
        try:
            LagerbewegungService().bewegung(
                name, -menge, self.loc.currentData(), typ='Ausgang',
                info=self.grund.currentText(), ort_name=self.loc.currentText())
        except (ValueError, RuntimeError) as exc:
            return QMessageBox.warning(self, "Warenausgang", str(exc))
        self.menge.setText("1")
        self._journal_refresh()
        self.host.refresh_bestand()

    def _journal_zeile(self, e):
        return [e["zeit"], e["artikel"], e.get("lagerort", "-"),
                f"{abs(e['menge']):g}", e.get("info", "")]


class LieferscheinListeDialog(_BuchungsDialog):
    """Bestehende Lieferscheine: Liste + PDF-Export + Auftrags-Sprung."""

    def __init__(self, host):
        super().__init__(host, "Lieferscheine verwalten")
        self.app = host.app
        v = QVBoxLayout(self)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(6)
        self.tree.setHeaderLabels(["Nummer", "Zu Auftrag", "Empfänger",
                                   "Lagerort", "Datum", "Status"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        editable_columns(self.tree)
        self.tree.itemDoubleClicked.connect(self._auftrag_oeffnen)
        attach_standard_context_menu(
            self.tree,
            actions=[
                ("PDF exportieren…", self._reexport,
                 lambda: bool(self.tree.selectedItems())),
                ("Auftrag in Übersicht öffnen", self._auftrag_aktuell,
                 lambda: bool(self.tree.selectedItems())),
            ])
        v.addWidget(self.tree, 1)
        row = QHBoxLayout()
        b_pdf = QPushButton("PDF erneut exportieren")
        b_pdf.setProperty("class", "secondary")
        b_pdf.clicked.connect(self._reexport)
        b_close = QPushButton("Schließen")
        b_close.setProperty("class", "secondary")
        b_close.clicked.connect(self._fertig)
        row.addWidget(b_pdf)
        row.addStretch()
        row.addWidget(b_close)
        v.addLayout(row)
        self._refresh()

    def _auftraege_nrn(self):
        return {r.get("rechnungsnummer", "")
                for r in getattr(self.app, "belege_records", []) or []
                if r.get("typ") == "Bestellung"}

    def _refresh(self):
        nrn = self._auftraege_nrn()
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        for ls in reversed(load_lieferscheine()):
            bestellnr = (ls.get("bestellnr") or "").strip()
            status = "Ausgestellt"
            if bestellnr and bestellnr in nrn:
                status = "Verknüpft"
            node = QTreeWidgetItem([
                ls["nummer"], bestellnr or "—",
                ls["empfaenger"].get("name", ""),
                ls.get("lagerort", "-"),
                ls["datum"].split(" ")[0], status])
            node.setForeground(1, QColor("#6f9fd8"))
            node.setForeground(5, QColor("#6fbf92"))
            node.setData(0, Qt.UserRole, ls.get("id", ""))
            self.tree.addTopLevelItem(node)
        self.tree.setSortingEnabled(True)

    def _sel(self):
        sel = self.tree.selectedItems()
        if not sel:
            return QMessageBox.information(self, "Lieferscheine",
                                           "Bitte Lieferschein auswählen.")
        return next((x for x in load_lieferscheine()
                     if x["nummer"] == sel[0].text(0)), None)

    def _reexport(self):
        ls = self._sel()
        if not isinstance(ls, dict):
            return
        path, _ = QFileDialog.getSaveFileName(self, "PDF exportieren",
                                              f"{ls['nummer']}.pdf",
                                              "PDF (*.pdf)")
        if not path:
            return
        firma = ls.get("firma_snapshot") or None
        try:
            # Über die DOCX-Kette (Design & Vorlagen wirken mit);
            # scheitert die PDF-Konvertierung, nativer Builder als
            # Fallback.
            from ui.lieferung_dialog import lieferschein_pdf_ueber_docx
            lieferschein_pdf_ueber_docx(
                self.app, path, firma or self.app.get_company_data(),
                ls["empfaenger"], ls["nummer"], ls["datum"].split(" ")[0],
                ls["items"], ls.get("vermerk", ""))
        except Exception as exc:
            try:
                build_lieferschein_pdf(path,
                                       firma or self.app.get_company_data(),
                                       ls["empfaenger"], ls["nummer"],
                                       ls["datum"].split(" ")[0], ls["items"],
                                       ls.get("vermerk", ""))
            except Exception as exc2:
                return QMessageBox.critical(
                    self, "Fehler", f"DOCX-Kette: {exc}\n\nFallback: {exc2}")
        self.app._open_file(path)

    def _auftrag_aktuell(self):
        sel = self.tree.selectedItems()
        if sel:
            self._auftrag_oeffnen(sel[0])

    def _auftrag_oeffnen(self, item, _col=0):
        """Doppelklick: zugehörigen Auftrag/Lieferschein in der
        Belegübersicht zeigen (wenn verknüpft)."""
        nr = (item.text(1) or "").strip()
        if not nr or nr == "—":
            return
        rec = next((r for r in getattr(self.app, "belege_records", [])
                    if r.get("typ") in ("Lieferschein", "Bestellung")
                    and r.get("rechnungsnummer") == nr), None)
        if rec is None:
            return QMessageBox.information(
                self, "Zu Auftrag",
                f"Kein Beleg zu Auftrag {nr} gefunden (der Lieferschein "
                "wurde ohne Verknüpfung angelegt).")
        ueb = getattr(self.app, "uebersicht_tab", None)
        if ueb is None:
            return
        self.app.tabs.setCurrentWidget(self.app.uebersicht_tab)
        ueb.refresh()
        ueb.beleg_vorauswaehlen(rec["id"])


# ---------------------------------------------------------------------------
# Artikel-Dialog (alle Eigenschaften, aus der WWS erreichbar)
# ---------------------------------------------------------------------------
ANLEGE_MWST = [19.0, 7.0, 0.0]


class ArtikelDialog(QDialog):
    """Artikel komplett anlegen/bearbeiten – mit allen Eigenschaften,
    die auch die Artikelverwaltung pflegt (Name, Beschreibung, EK/VK,
    MwSt, Bestand inkl. Lagerortverteilung, Mindestbestand, Kategorie,
    POS-Sichtbarkeit, Artikelnr, Foto).

    bestand_editierbar=False: Bestandsführung (unbegrenzt/Bewegung)
    ausblenden – z. B. beim Umstellen in der Artikelverwaltung.
    """

    def __init__(self, host, artikel=None, bestand_editierbar=True):
        super().__init__(host)
        self.setWindowTitle("Artikel bearbeiten" if artikel
                            else "Neuen Artikel anlegen")
        self.setModal(True)
        self.setMinimumWidth(560)
        self._orig = dict(artikel) if artikel else None
        self._neues_foto = None           # None = unverändert
        self._foto_entfernen = False
        self.result_artikel = None

        v = QVBoxLayout(self)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignLeft)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)

        self.e_name = QLineEdit()
        self.e_name.setPlaceholderText("z. B. Cappuccino 0,3 l")
        self.e_artikelnr = QLineEdit()
        self.e_artikelnr.setPlaceholderText("optional")
        self.e_beschreibung = QLineEdit()
        self.e_kategorie = QComboBox()
        self.e_kategorie.setEditable(True)
        self.e_kategorie.setInsertPolicy(QComboBox.NoInsert)
        self.e_kategorie.setMinimumWidth(200)
        self.e_ek = QLineEdit("0")
        self.e_ek.setFixedWidth(110)
        self.e_ek.setAlignment(Qt.AlignRight)
        self.e_vk = QLineEdit("0")
        self.e_vk.setFixedWidth(110)
        self.e_vk.setAlignment(Qt.AlignRight)
        from ui.steuersatz_feld import SteuersatzFeld
        self.mwst = SteuersatzFeld()
        self.e_min = QDoubleSpinBox()
        self.e_min.setRange(0, 1e6)
        self.e_min.setDecimals(2)
        self.e_min.setFixedWidth(110)
        self.e_min.setAlignment(Qt.AlignRight)
        self.e_min.setSpecialValueText("keine Warnung")
        self.cb_pos = QCheckBox("In der Kasse (POS) anzeigen")
        self.cb_pos.setChecked(True)

        form.addRow("Name:*", self.e_name)
        form.addRow("Artikelnr:", self.e_artikelnr)
        form.addRow("Beschreibung:", self.e_beschreibung)
        form.addRow("Kategorie:", self.e_kategorie)
        prow = QHBoxLayout()
        prow.setSpacing(6)
        prow.addWidget(QLabel("EK (EUR):"))
        prow.addWidget(self.e_ek)
        prow.addSpacing(12)
        prow.addWidget(QLabel("VK (EUR):"))
        prow.addWidget(self.e_vk)
        prow.addSpacing(12)
        prow.addWidget(QLabel("MwSt:"))
        prow.addWidget(self.mwst)
        prow.addStretch()
        form.addRow("Preise:", prow)
        form.addRow("Mindestbestand:", self.e_min)
        form.addRow("", self.cb_pos)

        # ---- Bestandsführung (optional ausblendbar) ----
        self.gb_bestand = QGroupBox("Bestandsführung")
        bv = QVBoxLayout(self.gb_bestand)
        brow = QHBoxLayout()
        self.cb_unbegrenzt = QCheckBox("Unbegrenzt (keine Bestandsführung)")
        self.cb_unbegrenzt.toggled.connect(
            lambda on: self.e_bestand.setEnabled(not on))
        self.e_bestand = QDoubleSpinBox()
        self.e_bestand.setRange(0, 1e9)
        self.e_bestand.setDecimals(2)
        self.e_bestand.setFixedWidth(130)
        self.e_bestand.setAlignment(Qt.AlignRight)
        brow.addWidget(QLabel("Gesamtbestand:"))
        brow.addWidget(self.e_bestand)
        brow.addSpacing(12)
        brow.addWidget(self.cb_unbegrenzt)
        brow.addStretch()
        bv.addLayout(brow)
        vert = QHBoxLayout()
        vert.addWidget(QLabel("Verteilung auf Lagerorte:"))
        self.t_verteilung = QTreeWidget()
        self.t_verteilung.setColumnCount(3)
        self.t_verteilung.setHeaderLabels(["Lagerort", "Bestand", ""])
        self.t_verteilung.setRootIsDecorated(False)
        self.t_verteilung.setAlternatingRowColors(True)
        self.t_verteilung.setMaximumHeight(120)
        self.t_verteilung.itemDoubleClicked.connect(self._menge_editieren)
        vert.addWidget(self.t_verteilung, 1)
        bv.addLayout(vert)
        hinweis = QLabel("Doppelklick auf eine Menge ändert die Verteilung; "
                         "die Summe ergibt den Gesamtbestand.")
        hinweis.setStyleSheet("font-size:11px; color:#8a8a8a;")
        hinweis.setWordWrap(True)
        bv.addWidget(hinweis)
        form.addRow(self.gb_bestand)
        self.gb_bestand.setVisible(bestand_editierbar)

        # ---- Foto ----
        frow = QHBoxLayout()
        self.lbl_foto = QLabel("kein\nFoto")
        self.lbl_foto.setFixedSize(110, 110)
        self.lbl_foto.setAlignment(Qt.AlignCenter)
        self.lbl_foto.setStyleSheet(
            "border: 1px solid #3a3a3a; border-radius: 8px;"
            " background: #2a2a2b; color: #8a8a8a; font-size: 12px;")
        frow.addWidget(self.lbl_foto)
        fcol = QVBoxLayout()
        b_foto = QPushButton("Foto auswählen …")
        b_foto.setProperty("class", "ghost")
        b_foto.clicked.connect(self._foto_waehlen)
        b_foto_weg = QPushButton("Foto entfernen")
        b_foto_weg.setProperty("class", "ghost")
        b_foto_weg.clicked.connect(self._foto_weg)
        self.lbl_foto_hinweis = QLabel("")
        self.lbl_foto_hinweis.setStyleSheet("font-size:11px; color:#8a8a8a;")
        fcol.addWidget(b_foto)
        fcol.addWidget(b_foto_weg)
        fcol.addWidget(self.lbl_foto_hinweis)
        fcol.addStretch()
        frow.addLayout(fcol, 1)
        form.addRow("Foto:", frow)

        v.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok
                                   | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._speichern)
        buttons.rejected.connect(self.reject)
        v.addWidget(buttons)

        self._kategorien_laden()
        if artikel:
            self._fuellen(artikel)
        else:
            self.cb_unbegrenzt.setChecked(False)
            self.e_min.setValue(0)
            self._verteilung_init({})

    # ------------------------------------------------------------- Füllen
    def _kategorien_laden(self):
        kats = sorted({a.get("kategorie") for a in load_artikel()
                       if a.get("kategorie")})
        self.e_kategorie.addItems(kats)

    def _fuellen(self, art):
        self.e_name.setText(art.get("name", ""))
        self.e_artikelnr.setText(art.get("artikelnr", ""))
        self.e_beschreibung.setText(art.get("beschreibung", ""))
        if art.get("kategorie"):
            self.e_kategorie.setEditText(art.get("kategorie"))
        self.e_ek.setText(f"{art.get('ek_preis', 0):.2f}")
        self.e_vk.setText(f"{art.get('vk_preis', 0):.2f}")
        self.mwst.setWert(art.get("mwst", 19))
        self.e_min.setValue(float(art.get("min_bestand") or 0))
        self.cb_pos.setChecked(bool(art.get("pos_sichtbar", True)))
        self.cb_unbegrenzt.setChecked(art.get("bestand") is None)
        self.e_bestand.setValue(float(art.get("bestand") or 0))
        bo = art.get("bestand_orte")
        self._verteilung_init(bo if isinstance(bo, dict) else {})
        from core.artikelbilder import bild_pfad
        p = bild_pfad(art)
        if p:
            pm = QPixmap(p).scaled(110, 110, Qt.KeepAspectRatio,
                                   Qt.SmoothTransformation)
            self.lbl_foto.setPixmap(pm)
            self.lbl_foto.setText("")

    def _verteilung_init(self, bo):
        """Zeilen je Lagerort (bestehende Mengen oder 0)."""
        self.t_verteilung.clear()
        for o in load_lagerorte():
            menge = (bo.get(o["id"], 0) or 0) if bo else 0
            it = QTreeWidgetItem([o.get("name", ""), f"{menge:g}", ""])
            it.setData(0, Qt.UserRole, o["id"])
            it.setForeground(1, QColor("#8a8a8a") if menge == 0
                             else QColor("#d4d4d4"))
            self.t_verteilung.addTopLevelItem(it)
        self._verteilung_summe()

    def _verteilung_summe(self):
        total = sum(self._zeilen_menge(it)
                    for it in self._verteilung_zeilen())
        self.e_bestand.setValue(total)

    def _verteilung_zeilen(self):
        return [self.t_verteilung.topLevelItem(i)
                for i in range(self.t_verteilung.topLevelItemCount())]

    @staticmethod
    def _zeilen_menge(it):
        try:
            return float(it.text(1).replace(",", "."))
        except (ValueError, AttributeError):
            return 0.0

    def _menge_editieren(self, item, col):
        """Doppelklick auf Menge: kleinen Mengen-Dialog zeigen."""
        if col not in (1, 2):
            return
        menge, ok = QInputDialog.getDouble(
            self, "Bestand am Lagerort",
            f"Menge an '{item.text(0)}':",
            self._zeilen_menge(item), 0, 1e9, 2)
        if not ok:
            return
        item.setText(1, f"{menge:g}")
        item.setForeground(1, QColor("#8a8a8a") if menge == 0
                           else QColor("#d4d4d4"))
        self._verteilung_summe()

    # -------------------------------------------------------------- Foto
    def _foto_waehlen(self):
        from settings import load_settings
        from core.artikelbilder import BILD_FILTER
        start = load_settings().get("letzter_bildordner", "")
        pfad, _ = QFileDialog.getOpenFileName(self, "Foto auswählen",
                                              start, BILD_FILTER)
        if not pfad:
            return
        self._neues_foto = pfad
        self._foto_entfernen = False
        pm = QPixmap(pfad).scaled(110, 110, Qt.KeepAspectRatio,
                                  Qt.SmoothTransformation)
        self.lbl_foto.setPixmap(pm)
        self.lbl_foto.setText("")
        self.lbl_foto_hinweis.setText("wird beim Speichern übernommen")

    def _foto_weg(self):
        self._neues_foto = None
        self._foto_entfernen = True
        self.lbl_foto.setPixmap(QPixmap())
        self.lbl_foto.setText("kein\nFoto")
        self.lbl_foto_hinweis.setText("Foto wird beim Speichern entfernt")

    # --------------------------------------------------------- Speichern
    def _speichern(self):
        name = self.e_name.text().strip()
        if not name:
            return QMessageBox.information(self, "Artikel",
                                           "Bitte einen Namen eingeben.")
        try:
            steuersatz = self.mwst.wert()
        except ValueError as exc:
            self.mwst.setFocus()
            return QMessageBox.warning(self, "Artikel", str(exc))
        try:
            ek = float(self.e_ek.text().replace(",", ".") or 0)
            vk = float(self.e_vk.text().replace(",", ".") or 0)
        except ValueError:
            return QMessageBox.warning(self, "Artikel",
                                       "EK/VK müssen Zahlen sein.")
        # Namens-Kollision (anderer Datensatz)?
        stamm = load_artikel()
        kollision = next((a for a in stamm
                          if a.get("name", "").lower() == name.lower()
                          and a.get("id") != (self._orig or {}).get("id")),
                         None)
        if kollision is not None:
            return QMessageBox.warning(
                self, "Artikel",
                f"Ein Artikel '{name}' existiert bereits "
                "(Artikelverwaltung). Bitte anderen Namen wählen.")

        unbegrenzt = self.cb_unbegrenzt.isChecked()
        minb = self.e_min.value()
        vert = {it.data(0, Qt.UserRole): round(self._zeilen_menge(it), 4)
                for it in self._verteilung_zeilen()}
        gesamt = round(sum(vert.values()), 4) if not unbegrenzt else None
        if self.gb_bestand.isVisible() and not unbegrenzt:
            gesamt = round(self.e_bestand.value(), 4)   # Summe == Feld

        neu = dict(self._orig or {})
        neu.update({"id": (self._orig or {}).get("id") or uuid.uuid4().hex,
                    "name": name,
                    "artikelnr": self.e_artikelnr.text().strip(),
                    "beschreibung": self.e_beschreibung.text().strip(),
                    "kategorie": self.e_kategorie.currentText().strip(),
                    "ek_preis": ek, "vk_preis": vk,
                    "mwst": steuersatz,
                    "min_bestand": minb if minb > 0 else None,
                    "pos_sichtbar": self.cb_pos.isChecked(),
                    "bestand": gesamt})
        if gesamt is not None:
            neu["bestand_orte"] = vert
        else:
            neu["bestand_orte"] = None

        # Journal: Anlage bzw. Bestandsdifferenz (nur bei Änderung)
        if self._orig is None:
            journal_eintrag("Anlage", name, gesamt or 0, 0.0,
                            "Artikel neu angelegt (WWS)")
        elif self._orig.get("bestand") is not None \
                and gesamt is not None \
                and abs((self._orig.get("bestand") or 0) - gesamt) > 1e-9:
            delta = gesamt - (self._orig.get("bestand") or 0)
            journal_eintrag("Korrektur", name, delta,
                            delta * ek, "Bestandsanpassung (WWS)")

        self.result_artikel = neu
        self.accept()

    def speichere_foto(self, art):
        """Foto-Aktion nach dem Speichern anwenden (Dateioperationen
        erst nach bestätigtem Dialog)."""
        if self._foto_entfernen:
            from core.artikelbilder import bild_entfernen
            bild_entfernen(art)
            art.pop("bild", None)
            return
        if not self._neues_foto:
            return
        from core.artikelbilder import bild_speichern
        from settings import load_settings, save_settings
        datei, fehler = bild_speichern(art, self._neues_foto)
        if fehler:
            QMessageBox.warning(self, "Artikelfoto",
                                f"Foto konnte nicht gespeichert werden:\n"
                                f"{fehler}")
        else:
            art["bild"] = datei
            s = load_settings()
            s["letzter_bildordner"] = os.path.dirname(self._neues_foto)
            save_settings(s)


class ArtikelBearbeitenDialog(ArtikelDialog):
    """Bearbeiten-Variante: Bestand wird über die Verteilung gepflegt;
    das Feld 'Unbegrenzt' bleibt schaltbar (Datenbestand darf wechseln)."""

    def __init__(self, host, artikel):
        super().__init__(host, artikel=artikel)
        self.setWindowTitle(f"Artikel bearbeiten – "
                            f"{artikel.get('name', '')}")


# ---------------------------------------------------------------------------
# Custom Reports (WWS): benutzerdefinierte Auswertungen
# ---------------------------------------------------------------------------
CUSTOM_REPORT_FELDER = {
    # key -> (Spaltentitel, Typ)
    "name": ("Artikel", "text"),
    "artikelnr": ("Artikelnr", "text"),
    "kategorie": ("Kategorie", "text"),
    "beschreibung": ("Beschreibung", "text"),
    "bestand": ("Bestand", "zahl"),
    "min_bestand": ("Mindestbestand", "zahl"),
    "ek_preis": ("EK-Preis", "zahl"),
    "vk_preis": ("VK-Preis", "zahl"),
    "lagerwert": ("Lagerwert (EK)", "zahl"),
    "verkaufswert": ("Verkaufswert (VK)", "zahl"),
    "status": ("Status", "text"),
}

REPORT_QUELLEN = {
    "bestand": "Bestand (Artikel)",
    "bewegungen": "Bewegungen (Lagerjournal)",
}

REPORT_ZEITRAEUME = ["Gesamt", "Heute", "Letzte 7 Tage", "Dieser Monat",
                     "Dieses Jahr"]


def load_custom_reports():
    return _load(_S.WWS_PATH, "custom_reports", [])


def save_custom_reports(reports):
    _save(_S.WWS_PATH, "custom_reports", reports)


class ReportDialog(QDialog):
    """Benutzerdefinierten Report anlegen/bearbeiten: Quelle, Filter
    (Lagerort, Kategorie, Suchtext, Zeitraum), Spaltenauswahl, Sortierung
    und Summen. Speichert die Definition; die Ausführung passiert im
    WWS-Reports-Tab.
    """

    def __init__(self, host, definition=None, *, server_choices=None, server_definitions=None):
        super().__init__(host)
        self._server_choices=server_choices;self._server_definitions=server_definitions
        self.setWindowTitle("Report bearbeiten" if definition
                            else "Neuen Report erstellen")
        self.setModal(True)
        self.setMinimumWidth(560)
        self._orig = dict(definition) if definition else None
        self.result_def = None

        v = QVBoxLayout(self)
        form = QFormLayout()
        self.e_name = QLineEdit()
        self.e_name.setPlaceholderText("z. B. Bestandsliste Getränke")
        form.addRow("Name:*", self.e_name)
        self.cb_quelle = QComboBox()
        for k, label in REPORT_QUELLEN.items():
            if server_choices is None or k=="bestand" or server_choices.get("journal",False):self.cb_quelle.addItem(label, k)
        self.cb_quelle.currentIndexChanged.connect(self._quelle_geaendert)
        form.addRow("Datenquelle:", self.cb_quelle)
        self.cb_zeitraum = QComboBox()
        self.cb_zeitraum.addItems(REPORT_ZEITRAEUME if server_choices is None or server_choices.get("journal",False) else ["Gesamt"])
        if server_choices is not None:
            self.cb_zeitraum.setEnabled(False);self.cb_quelle.setToolTip("Zentraler Bestand und gespeicherte Lagerjournalmengen; keine rekonstruierten historischen Werte." if server_choices.get("journal",False) else "Zentral nur aktueller erfasster Bestand.")
        form.addRow("Zeitraum:", self.cb_zeitraum)
        self.cb_ort = QComboBox()
        self.cb_ort.addItem("Alle Lagerorte", "all")
        for o in (load_lagerorte() if server_choices is None else server_choices["sites"]):
            self.cb_ort.addItem(o["name"], o["id"])
        form.addRow("Lagerort:", self.cb_ort)
        self.cb_kategorie = QComboBox()
        self.cb_kategorie.addItem("Alle Kategorien", "")
        for k in (sorted({a.get("kategorie") for a in load_artikel() if a.get("kategorie")}) if server_choices is None else server_choices["categories"]):
            self.cb_kategorie.addItem(k, k)
        if server_choices is not None and definition and definition.get("kategorie") and self.cb_kategorie.findData(definition["kategorie"])<0:self.cb_kategorie.addItem(definition["kategorie"],definition["kategorie"])
        form.addRow("Kategorie:", self.cb_kategorie)
        self.e_filter = QLineEdit()
        self.e_filter.setPlaceholderText("Name enthält … (optional)")
        form.addRow("Filter:", self.e_filter)
        v.addLayout(form)

        # ---- Spalten + Sortierung ----
        cols = QHBoxLayout()
        col_l = QVBoxLayout()
        col_l.addWidget(QLabel("Verfügbare Spalten:"))
        self.lst_verfuegbar = QListWidget()
        self.lst_verfuegbar.setSelectionMode(
            QAbstractItemView.ExtendedSelection)
        col_l.addWidget(self.lst_verfuegbar)
        col_m = QVBoxLayout()
        b_hin = QPushButton(">>")
        b_hin.setToolTip("Spalte übernehmen")
        b_hin.clicked.connect(self._spalte_hin)
        b_zurueck = QPushButton("<<")
        b_zurueck.setToolTip("Spalte entfernen")
        b_zurueck.clicked.connect(self._spalte_zurueck)
        col_m.addWidget(b_hin)
        col_m.addWidget(b_zurueck)
        col_m.addStretch()
        col_r = QVBoxLayout()
        col_r.addWidget(QLabel("Spalten im Report (Reihenfolge):"))
        self.lst_gewaehlt = QListWidget()
        col_r.addWidget(self.lst_gewaehlt)
        sort_row = QHBoxLayout()
        b_up = QPushButton("↑")
        b_up.setFixedWidth(34)
        b_up.clicked.connect(lambda: self._verschieben(-1))
        b_down = QPushButton("↓")
        b_down.setFixedWidth(34)
        b_down.clicked.connect(lambda: self._verschieben(1))
        sort_row.addWidget(b_up)
        sort_row.addWidget(b_down)
        sort_row.addStretch()
        col_r.addLayout(sort_row)
        cols.addLayout(col_l, 1)
        cols.addLayout(col_m)
        cols.addLayout(col_r, 1)
        v.addLayout(cols, 1)

        opt = QHBoxLayout()
        self.cb_summen = QCheckBox("Summenzeile (Bestand/Wert)")
        self.cb_summen.setChecked(True)
        opt.addWidget(self.cb_summen)
        opt.addSpacing(16)
        opt.addWidget(QLabel("Sortieren nach:"))
        self.cb_sort = QComboBox()
        self.cb_sort.setMinimumWidth(180)
        opt.addWidget(self.cb_sort)
        opt.addStretch()
        v.addLayout(opt)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok
                                   | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._speichern)
        buttons.rejected.connect(self.reject)
        v.addWidget(buttons)

        self._spalten_laden()
        if definition:
            self._fuellen(definition)
        else:
            self._vorschlag()

    # ------------------------------------------------------------ Spalten
    def _felder(self):
        """Felder der gewählten Quelle."""
        if self.cb_quelle.currentData() == "bewegungen":
            if self._server_choices is not None:
                return {"zeit":("Zeit (UTC)","text"),"typ":("Typ","text"),"artikel":("Artikel (aktuell)","text"),"lagerort":("Lagerort (aktuell)","text"),"menge":("Journalmenge","zahl"),"benutzer":("Benutzer","text")}
            return {"zeit": ("Zeit", "text"), "typ": ("Typ", "text"),
                    "artikel": ("Artikel", "text"),
                    "lagerort": ("Lagerort", "text"),
                    "menge": ("Menge", "zahl"), "wert": ("Wert", "zahl"),
                    "info": ("Info", "text"),
                    "benutzer": ("Benutzer", "text")}
        return CUSTOM_REPORT_FELDER

    def _spalten_laden(self):
        self.lst_verfuegbar.clear()
        for k, (titel, _typ) in self._felder().items():
            if k not in self._gewaehlte_keys():
                self.lst_verfuegbar.addItem(QListWidgetItem(titel))
                self.lst_verfuegbar.item(
                    self.lst_verfuegbar.count() - 1).setData(
                    Qt.UserRole, k)

    def _gewaehlte_keys(self):
        return [self.lst_gewaehlt.item(i).data(Qt.UserRole)
                for i in range(self.lst_gewaehlt.count())]

    def _spalte_hin(self):
        for it in self.lst_verfuegbar.selectedItems():
            w = QListWidgetItem(it.text())
            w.setData(Qt.UserRole, it.data(Qt.UserRole))
            self.lst_gewaehlt.addItem(w)
            self.lst_verfuegbar.takeItem(
                self.lst_verfuegbar.row(it))
        self._sort_combo_aktualisieren()

    def _spalte_zurueck(self):
        for it in self.lst_gewaehlt.selectedItems():
            self.lst_gewaehlt.takeItem(self.lst_gewaehlt.row(it))
        self._spalten_laden()
        self._sort_combo_aktualisieren()

    def _verschieben(self, delta):
        row = self.lst_gewaehlt.currentRow()
        if row < 0:
            return
        neu = max(0, min(self.lst_gewaehlt.count() - 1, row + delta))
        it = self.lst_gewaehlt.takeItem(row)
        self.lst_gewaehlt.insertItem(neu, it)
        self.lst_gewaehlt.setCurrentRow(neu)

    def _sort_combo_aktualisieren(self):
        cur = self.cb_sort.currentData()
        self.cb_sort.blockSignals(True)
        self.cb_sort.clear()
        for k in self._gewaehlte_keys():
            titel = self._felder().get(k, (k, ""))[0]
            self.cb_sort.addItem(titel, k)
        idx = self.cb_sort.findData(cur)
        if idx >= 0:
            self.cb_sort.setCurrentIndex(idx)
        self.cb_sort.blockSignals(False)

    def _quelle_geaendert(self):
        if self._server_choices is not None:
            journal=self.cb_quelle.currentData()=="bewegungen"
            self.cb_zeitraum.setEnabled(journal)
            self.cb_kategorie.setEnabled(not journal);self.cb_summen.setEnabled(not journal)
            if journal:self.cb_kategorie.setCurrentIndex(0)
            else:self.cb_zeitraum.setCurrentIndex(0)
            self.cb_summen.setChecked(not journal)
        self.lst_gewaehlt.clear()
        self._spalten_laden()
        self._vorschlag()

    def _vorschlag(self):
        """Sinnvolle Default-Spalten je Quelle vorbelegen."""
        quelle = self.cb_quelle.currentData()
        defaults = ((["zeit","typ","artikel","lagerort","menge","benutzer"] if self._server_choices is not None else ["artikel", "lagerort", "menge", "wert", "typ"])
                    if quelle == "bewegungen"
                    else ["name", "artikelnr", "kategorie", "bestand",
                          "min_bestand", "ek_preis", "lagerwert",
                          "status"])
        felder = self._felder()
        self.lst_gewaehlt.clear()
        for k in defaults:
            if k in felder:
                w = QListWidgetItem(felder[k][0])
                w.setData(Qt.UserRole, k)
                self.lst_gewaehlt.addItem(w)
        self._spalten_laden()
        self._sort_combo_aktualisieren()

    def _fuellen(self, d):
        self.e_name.setText(d.get("name", ""))
        qi = self.cb_quelle.findData(d.get("quelle", "bestand"))
        self.cb_quelle.setCurrentIndex(max(0, qi))
        self._vorschlag()                        # Default-Spalten zuerst
        self.lst_gewaehlt.clear()
        felder = self._felder()
        for k in d.get("spalten", []):
            if k in felder:
                w = QListWidgetItem(felder[k][0])
                w.setData(Qt.UserRole, k)
                self.lst_gewaehlt.addItem(w)
        self._spalten_laden()
        self._sort_combo_aktualisieren()
        zi = self.cb_zeitraum.findText(d.get("zeitraum", "Gesamt"))
        self.cb_zeitraum.setCurrentIndex(max(0, zi))
        oi = self.cb_ort.findData(d.get("lagerort", "all"))
        self.cb_ort.setCurrentIndex(max(0, oi))
        ki = self.cb_kategorie.findData(d.get("kategorie", ""))
        self.cb_kategorie.setCurrentIndex(max(0, ki))
        self.e_filter.setText(d.get("filter", ""))
        self.cb_summen.setChecked(d.get("summen", True))
        sk = d.get("sortierung") or (d.get("spalten") or [None])[0]
        if sk:
            idx = self.cb_sort.findData(sk)
            if idx >= 0:
                self.cb_sort.setCurrentIndex(idx)

    def _speichern(self):
        name = self.e_name.text().strip()
        if not name:
            return QMessageBox.information(self, "Report",
                                           "Bitte einen Namen eingeben.")
        if not self._gewaehlte_keys():
            return QMessageBox.information(self, "Report",
                                           "Bitte mindestens eine Spalte "
                                           "wählen.")
        reports = load_custom_reports() if self._server_choices is None else self._server_definitions
        if any(r.get("name", "").casefold() == name.casefold()
               and r.get("id") != (self._orig or {}).get("id")
               for r in reports):
            return QMessageBox.warning(self, "Report",
                                       "Ein Report mit diesem Namen "
                                       "existiert bereits.")
        self.result_def = {
            "id": (self._orig or {}).get("id") or (uuid.uuid4().hex if self._server_choices is None else str(uuid.uuid4())),
            "name": name,
            "quelle": self.cb_quelle.currentData(),
            "zeitraum": self.cb_zeitraum.currentText(),
            "lagerort": self.cb_ort.currentData(),
            "kategorie": self.cb_kategorie.currentData() or "",
            "filter": self.e_filter.text().strip(),
            "spalten": self._gewaehlte_keys(),
            "sortierung": self.cb_sort.currentData(),
            "summen": self.cb_summen.isChecked(),
        }
        if self._server_choices is not None:
            from core.inventory_custom_reports import definition
            try:self.result_def=definition(self.result_def)
            except ValueError:
                self.result_def=None
                return QMessageBox.warning(self,"Report","Ungueltige Reportdefinition.")
        self.accept()


class CustomReportDialog(QDialog):
    """Ergebnisansicht eines Custom Reports: Tabelle + Summenzeile +
    Export (CSV/Excel/PDF)."""

    def __init__(self, host, definition, app, *, server_result=None, server_valid=None, server_authorize_export=None):
        super().__init__(host)
        self._server_result=server_result;self._server_valid=server_valid;self._server_authorize_export=server_authorize_export
        self.setWindowTitle(f"Report: {definition.get('name', '')}")
        self.setModal(False)
        self.setMinimumWidth(760)
        self.setMinimumHeight(520)
        self._def = dict(definition)
        self._app = app
        self._zeilen = []
        self._summen = {}

        v = QVBoxLayout(self)
        kopf=QLabel()
        if server_result is not None:
            kopf.setTextFormat(Qt.PlainText);kopf.setText(definition.get("name","")+(" - gespeichertes Lagerjournal" if definition.get("quelle")=="bewegungen" else " - aktueller erfasster Bestand"))
        else:
            from html import escape
            kopf.setTextFormat(Qt.RichText)
            kopf.setText(f"<b>{escape(definition.get('name',''))}</b> - {REPORT_QUELLEN.get(definition.get('quelle'),'')}")
        v.addWidget(kopf)
        self.lbl_info = QLabel("")
        self.lbl_info.setStyleSheet("color:#8a8a8a; font-size:11px;")
        v.addWidget(self.lbl_info)

        self.table = QTableWidget()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        v.addWidget(self.table, 1)

        row = QHBoxLayout()
        b_csv = QPushButton("Export CSV")
        b_csv.setProperty("class", "ghost")
        b_csv.clicked.connect(lambda: self._export("csv"))
        b_xlsx = QPushButton("Export Excel")
        b_xlsx.setProperty("class", "ghost")
        b_xlsx.clicked.connect(lambda: self._export("xlsx"))
        b_pdf = QPushButton("Export PDF")
        b_pdf.setProperty("class", "secondary")
        b_pdf.clicked.connect(lambda: self._export("pdf"))
        b_close = QPushButton("Schließen")
        b_close.setProperty("class", "secondary")
        b_close.clicked.connect(self.close)
        row.addWidget(b_csv)
        row.addWidget(b_xlsx)
        row.addWidget(b_pdf)
        row.addStretch()
        row.addWidget(b_close)
        v.addLayout(row)

        if server_result is None:self._ausfuehren()
        else:
            self.setModal(True)
            b_xlsx.setToolTip("Verifizierten zentralen Report als Excel-Datei speichern.");b_pdf.setToolTip("Verifizierten zentralen Report als PDF speichern.")
            self._render_server_result()

    def _server_fields(self):
        if self._def.get("quelle")=="bewegungen":
            return {"zeit":"Zeit (UTC)","typ":"Typ","artikel":"Artikel (aktuell)","lagerort":"Lagerort (aktuell)","menge":"Journalmenge","benutzer":"Benutzer"}
        return {k:title for k,(title,_typ) in CUSTOM_REPORT_FELDER.items()}

    def _render_server_result(self):
        from core.inventory_custom_reports import NUMERIC
        from decimal import Decimal
        cols=self._def["spalten"];self._zeilen=self._server_result["rows"];self._summen=self._server_result["sums"]
        self.table.setColumnCount(len(cols));self.table.setHorizontalHeaderLabels([self._server_fields()[k] for k in cols]);self.table.setRowCount(len(self._zeilen))
        for r,row in enumerate(self._zeilen):
            for c,k in enumerate(cols):
                val=row[k];text="—" if val is None else str(val)
                if val is not None and k in ("lagerwert","verkaufswert"):
                    text=format(Decimal(val),',.2f').replace(',','_').replace('.',',').replace('_','.')+" EUR"
                elif val is not None and k in NUMERIC:text=str(val).replace(".",",")+(" EUR" if k in ("ek_preis","vk_preis") else "")
                item=QTableWidgetItem(text)
                if k in NUMERIC:item.setTextAlignment(Qt.AlignRight|Qt.AlignVCenter)
                self.table.setItem(r,c,item)
        parts=[f"{self._server_fields()[k]}: "+("unvollstaendig" if v is None else str(v).replace(".",",")) for k,v in self._summen.items()]
        self.lbl_info.setText(str(len(self._zeilen))+" Zeilen | "+("Gespeicherte Journalmengen (keine historische Bewertung; Zeit UTC)" if self._def.get("quelle")=="bewegungen" else "Aktueller erfasster Bestand")+(" | Summen: "+" | ".join(parts) if parts else ""))

    def _server_export(self,fmt):
        from wws.server_report_export import export_bytes,FORMATS
        if fmt not in FORMATS or not self._server_valid or not self._server_valid():return
        from PySide6.QtCore import QSaveFile,QIODevice
        import re
        label,file_filter=FORMATS[fmt]
        name=re.sub(r"[^A-Za-z0-9_-]+","_",self._def["name"])[:80] or "Report"
        path,_=QFileDialog.getSaveFileName(self,label+" exportieren",name+"."+fmt,file_filter)
        if not path or not self._server_valid():return
        try:data=export_bytes(fmt,self._def,self._zeilen,self._summen,self._server_fields())
        except Exception:
            if self._server_valid():QMessageBox.warning(self,"Export","Report konnte nicht vollstaendig erzeugt werden. Format, Zeichensatz und Datenumfang pruefen.")
            return
        if not self._server_valid():return
        if not self._server_authorize_export or not self._server_authorize_export() or not self._server_valid():
            if self._server_valid():QMessageBox.warning(self,"Export","Zentrale Reportrevision oder Freigabe nicht mehr bestaetigt. Bitte Report neu oeffnen.")
            return
        f=QSaveFile(path);f.setDirectWriteFallback(False)
        if not f.open(QIODevice.WriteOnly) or f.write(data)!=len(data) or not f.commit():
            f.cancelWriting();QMessageBox.warning(self,"Export",label+" konnte nicht gespeichert werden.")

    # ---------------------------------------------------------- Ausführen
    def _in_zeitraum(self, s):
        d = _parse_date(s)
        if d is None:
            return True
        heute = datetime.now().date()
        p = self._def.get("zeitraum", "Gesamt")
        if p == "Heute":
            return d == heute
        if p == "Letzte 7 Tage":
            return d >= heute - timedelta(days=7)
        if p == "Dieser Monat":
            return d.year == heute.year and d.month == heute.month
        if p == "Dieses Jahr":
            return d.year == heute.year
        return True

    def _ausfuehren(self):
        d = self._def
        orte = {o["id"]: o.get("name", "") for o in load_lagerorte()}
        ort_filter = d.get("lagerort") or "all"
        kat = d.get("kategorie", "")
        txt = (d.get("filter", "") or "").lower()
        spalten = d.get("spalten", [])
        felder = ({"zeit": "Zeit", "typ": "Typ", "artikel": "Artikel",
                   "lagerort": "Lagerort", "menge": "Menge",
                   "wert": "Wert", "info": "Info",
                   "benutzer": "Benutzer"}
                  if d.get("quelle") == "bewegungen"
                  else {k: t for k, (t, _typ) in
                        CUSTOM_REPORT_FELDER.items()})

        zeilen = []
        if d.get("quelle") == "bewegungen":
            for e in load_journal():
                if not self._in_zeitraum(e.get("zeit", "")):
                    continue
                if ort_filter != "all" \
                        and e.get("lagerort", "") != orte.get(ort_filter):
                    continue
                if txt and txt not in e.get("artikel", "").lower():
                    continue
                zeilen.append({"zeit": e.get("zeit", ""),
                               "typ": e.get("typ", ""),
                               "artikel": e.get("artikel", ""),
                               "lagerort": e.get("lagerort", "-"),
                               "menge": e.get("menge", 0),
                               "wert": e.get("wert", 0),
                               "info": e.get("info", ""),
                               "benutzer": e.get("benutzer", "")})
        else:
            for a in sync_bestaende():
                if kat and a.get("kategorie") != kat:
                    continue
                if txt and txt not in a.get("name", "").lower():
                    continue
                bestand = a.get("bestand")
                menge = bestand if ort_filter == "all" \
                    else (artikel_an_ort(a, ort_filter)
                          if bestand is not None else None)
                if ort_filter != "all" and bestand is not None \
                        and not menge:
                    menge = menge or 0
                status, _farbe = status_text(menge, a.get("min_bestand"))
                zeilen.append({
                    "name": a.get("name", ""),
                    "artikelnr": a.get("artikelnr", ""),
                    "kategorie": a.get("kategorie", ""),
                    "beschreibung": a.get("beschreibung", ""),
                    "bestand": menge,
                    "min_bestand": a.get("min_bestand"),
                    "ek_preis": a.get("ek_preis", 0),
                    "vk_preis": a.get("vk_preis", 0),
                    "lagerwert": (menge or 0) * a.get("ek_preis", 0)
                    if menge is not None else None,
                    "verkaufswert": (menge or 0) * a.get("vk_preis", 0)
                    if menge is not None else None,
                    "status": status})

        # Sortierung (numerisch bei Zahl-Spalten)
        sort_key = d.get("sortierung") or (spalten[0] if spalten else None)
        zahl_felder = {k for k, (_t, typ) in
                       ({**CUSTOM_REPORT_FELDER,
                         "zeit": ("Zeit", "text"), "typ": ("Typ", "text"),
                         "artikel": ("Artikel", "text"),
                         "lagerort": ("Lagerort", "text"),
                         "menge": ("Menge", "zahl"),
                         "wert": ("Wert", "zahl"), "info": ("Info", "text"),
                         "benutzer": ("Benutzer", "text")}).items()
                       if typ == "zahl"}
        if sort_key:
            try:
                if sort_key in zahl_felder:
                    zeilen.sort(key=lambda z: (z.get(sort_key) is None,
                                               z.get(sort_key) or 0))
                else:
                    zeilen.sort(key=lambda z: (z.get(sort_key) is None,
                                               str(z.get(sort_key) or "")))
            except Exception:
                pass

        self._zeilen = zeilen
        # Tabelle füllen
        self.table.setColumnCount(len(spalten))
        self.table.setHorizontalHeaderLabels(
            [felder.get(k, k) for k in spalten])
        self.table.setRowCount(len(zeilen))
        summen = {}
        for r, z in enumerate(zeilen):
            for c, k in enumerate(spalten):
                val = z.get(k)
                if k in zahl_felder:
                    text = "-" if val is None else f"{val:g}"
                    if val is not None and k in ("ek_preis", "vk_preis",
                                                 "lagerwert", "verkaufswert",
                                                 "wert"):
                        text = f"{val:,.2f} EUR".replace(",", "X")\
                            .replace(".", ",").replace("X", ".")
                        try:
                            summen[k] = summen.get(k, 0.0) + float(val)
                        except (TypeError, ValueError):
                            pass
                    elif val is not None and k in ("bestand", "menge"):
                        try:
                            summen[k] = summen.get(k, 0.0) + float(val)
                        except (TypeError, ValueError):
                            pass
                    item = QTableWidgetItem(text)
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                else:
                    item = QTableWidgetItem("" if val is None else str(val))
                self.table.setItem(r, c, item)
        self._summen = summen if d.get("summen", True) else {}
        info = f"{len(zeilen)} Zeilen"
        if self._summen:
            teile = [f"{felder.get(k, k)}: {v:,.2f}".replace(",", "X")
                     .replace(".", ",").replace("X", ".")
                     for k, v in self._summen.items()]
            info += " · Summen: " + " · ".join(teile)
        self.lbl_info.setText(info)

    # ------------------------------------------------------------- Export
    def _export(self, fmt):
        if self._server_result is not None:return self._server_export(fmt)
        if not self._zeilen:
            return QMessageBox.information(self, "Export",
                                           "Keine Zeilen zu exportieren.")
        spalten = self._def.get("spalten", [])
        felder = ({"zeit": "Zeit", "typ": "Typ", "artikel": "Artikel",
                   "lagerort": "Lagerort", "menge": "Menge",
                   "wert": "Wert", "info": "Info",
                   "benutzer": "Benutzer"}
                  if self._def.get("quelle") == "bewegungen"
                  else {k: t for k, (t, _typ) in
                        CUSTOM_REPORT_FELDER.items()})
        datei = self._def.get("name", "report").replace(" ", "_")
        if fmt == "csv":
            path, _ = QFileDialog.getSaveFileName(
                self, "CSV exportieren", f"{datei}.csv", "CSV (*.csv)")
            if not path:
                return
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                import csv as _csv
                w = _csv.writer(f, delimiter=";")
                w.writerow([felder.get(k, k) for k in spalten])
                for z in self._zeilen:
                    w.writerow(["" if z.get(k) is None else z.get(k)
                                for k in spalten])
            self._app._open_file(path)
            return
        if fmt == "xlsx":
            try:
                import openpyxl
            except ImportError:
                return QMessageBox.warning(self, "Export",
                                           "openpyxl ist nicht installiert "
                                           "(pip install openpyxl).")
            path, _ = QFileDialog.getSaveFileName(
                self, "Excel exportieren", f"{datei}.xlsx",
                "Excel (*.xlsx)")
            if not path:
                return
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Report"
            ws.append([felder.get(k, k) for k in spalten])
            for z in self._zeilen:
                ws.append([z.get(k) for k in spalten])
            for k, v in self._summen.items():
                c = spalten.index(k) if k in spalten else None
                if c is not None:
                    cell = ws.cell(row=ws.max_row + 1, column=c + 1,
                                   value=v)
            wb.save(path)
            self._app._open_file(path)
            return
        # PDF
        try:
            from reportlab.lib.pagesizes import A4
            from reportlab.lib.units import mm
            from reportlab.lib import colors
            from reportlab.platypus import (SimpleDocTemplate, Table,
                                            TableStyle)
        except ImportError:
            return QMessageBox.warning(self, "Export",
                                       "reportlab ist nicht installiert.")
        path, _ = QFileDialog.getSaveFileName(
            self, "PDF exportieren", f"{datei}.pdf", "PDF (*.pdf)")
        if not path:
            return
        data = [[felder.get(k, k) for k in spalten]]
        for z in self._zeilen:
            data.append(["" if z.get(k) is None else str(z.get(k))
                         for k in spalten])
        if self._summen:
            data.append([f"Summe {felder.get(k, k)}: {v:,.2f}"
                         .replace(",", "X").replace(".", ",")
                         .replace("X", ".") if k in self._summen else ""
                         for k in spalten])
        t = Table(data, repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e3d2f")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cccccc")),
            ("FONTSIZE", (0, 0), (-1, -1), 8)]))
        doc = SimpleDocTemplate(path, pagesize=A4, leftMargin=15 * mm,
                                rightMargin=15 * mm, topMargin=12 * mm,
                                bottomMargin=12 * mm)
        try:
            doc.build([t])
        except Exception as exc:
            return QMessageBox.critical(self, "Export", str(exc))
        self._app._open_file(path)
