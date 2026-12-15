"""Touch-freundliche Belegübersicht für die Kasse.

- Öffnet sich als eigenes Fenster (QDialog) aus dem Kassen-Tab
- Zeigt alle an der Kasse erstellten Bons und Rechnungen (rec['kasse'])
- Funktionen: Beleg in den Warenkorb laden (wie im Rechnungstool inkl.
  optionalem Storno des Originals), Bon nachdrucken, Bewirtungsbeleg
  (auch nachträglich), PDF erzeugen
- Große Schaltflächen und hohe Zeilen für Touch-Bedienung
"""
from datetime import datetime

from core.pos_quittung import ist_pos_bon
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QColor
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QComboBox, QTreeWidget, QTreeWidgetItem, QHeaderView,
    QAbstractItemView, QMessageBox, QPlainTextEdit, QSpinBox,
    QScrollArea, QWidget,
)

from ui.sizing import editable_columns, fit_to_screen
from core.doktypen import stornierbar

STATUS_LABELS = {"bezahlt": "Bezahlt", "teilweise": "Teilweise",
                 "ausstehend": "Ausstehend", "ausgestellt": "Ausgestellt",
                 "storniert": "Storniert"}
STATUS_COLORS = {"bezahlt": "#4caf7d", "teilweise": "#d9a441",
                 "ausstehend": "#e05c5c", "ausgestellt": "#8ab4e9",
                 "storniert": "#8a8a8a"}


def uhrzeit_of(rec):
    """Uhrzeit (HH:MM:SS) eines Belegs – neue Belege haben rec['uhrzeit'],
    ältere Kassenbelege ersatzweise kasse['zeitpunkt']."""
    if rec.get("uhrzeit"):
        return rec["uhrzeit"]
    zp = (rec.get("kasse") or {}).get("zeitpunkt", "")
    if " " in zp:
        return zp.split(" ", 1)[1]
    return "-"


class _BelegItem(QTreeWidgetItem):
    """Korrekte Sortierung für Datum/Uhrzeit/Betrag im POS-Belegviewer."""

    def __lt__(self, other):
        tree = self.treeWidget()
        col = tree.sortColumn() if tree is not None else 0
        if col in (3, 4, 5):
            return (self.data(col, Qt.UserRole) or "") < (other.data(col, Qt.UserRole) or "")
        return self.text(col) < other.text(col)


def _sort_key(rec):
    datum = str(rec.get("datum") or "")
    zeit = str(uhrzeit_of(rec) or "")
    try:
        return datetime.strptime(f"{datum} {zeit}", "%d.%m.%Y %H:%M:%S")
    except Exception:
        try:
            return datetime.strptime(datum, "%d.%m.%Y")
        except Exception:
            return datetime.min


class KassenBelegeDialog(QDialog):
    """Belegübersicht des Kassensystems (touch-optimiert)."""

    def __init__(self, kasse_tab, parent=None):
        super().__init__(parent)
        self.kasse = kasse_tab
        self.app = kasse_tab.app
        self.setWindowTitle("Kassenbelege – Übersicht")
        fit_to_screen(self, 980, 640, min_w=720, min_h=480)
        self.setModal(True)
        lay = QVBoxLayout(self)

        srow = QHBoxLayout()
        srow.addWidget(QLabel("Suchen:"))
        self.e_search = QLineEdit()
        self.e_search.setMinimumHeight(44)
        self.e_search.textChanged.connect(self.refresh)
        srow.addWidget(self.e_search, 1)
        self.filter_combo = QComboBox()
        self.filter_combo.setMinimumHeight(44)
        self.filter_combo.addItems(["Alle", "Nur Bons", "Nur Rechnungen",
                                    "Nur heute"])
        self.filter_combo.currentIndexChanged.connect(self.refresh)
        srow.addWidget(self.filter_combo)
        lay.addLayout(srow)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(8)
        self.tree.setHeaderLabels(["Nummer", "Typ", "Kunde", "Datum",
                                   "Uhrzeit", "Betrag", "Zahlart", "Status"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setSortingEnabled(True)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tree.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tree.sortByColumn(3, Qt.DescendingOrder)
        editable_columns(self.tree)
        # Touch: hohe Zeilen + größere Schrift
        f = self.tree.font(); f.setPointSize(12)
        self.tree.setFont(f)
        self.tree.setStyleSheet("QTreeWidget::item { height: 44px; }")
        # Doppelklick: Bon-Vorschau mit Wahl Kopie laden / Laden + Storno
        self.tree.itemDoubleClicked.connect(lambda *_: self._vorschau())
        from ui.context_menu import attach_standard_context_menu
        attach_standard_context_menu(
            self.tree,
            actions=[
                ("In Warenkorb laden", self._laden,
                 lambda: bool(self.tree.selectedItems())),
                ("Bon nachdrucken", self._nachdruck,
                 lambda: bool(self.tree.selectedItems())),
                ("Bewirtungsbeleg…", self._bewirtung,
                 lambda: bool(self.tree.selectedItems())),
                ("PDF exportieren…", self._pdf,
                 lambda: bool(self.tree.selectedItems())),
            ])
        lay.addWidget(self.tree, 1)

        brow = QHBoxLayout()
        for text, slot, cls in (
                ("IN WARENKORB LADEN", self._laden, None),
                ("BON NACHDRUCKEN", self._nachdruck, None),
                ("BEWIRTUNGSBELEG", self._bewirtung, "secondary"),
                ("PDF", self._pdf, "secondary"),
                ("SCHLIESSEN", self.accept, "danger")):
            b = QPushButton(text)
            b.setMinimumHeight(60)
            bf = b.font(); bf.setPointSize(12); bf.setBold(True)
            b.setFont(bf)
            if cls:
                b.setProperty("class", cls)
            b.clicked.connect(slot)
            brow.addWidget(b)
        lay.addLayout(brow)
        self.refresh()

    # ------------------------------------------------------------ Daten
    def _records(self):
        """Alle an der Kasse erstellten Belege (rec['kasse']) plus ihre
        Storno-Belege (storno_fuer verweist auf die Original-Nummer) —
        sonst verschwindet der Storno-Beleg aus der Übersicht."""
        kasse_nr = {r.get("rechnungsnummer") for r in self.app.belege_records
                    if r.get("kasse")}
        return [r for r in self.app.belege_records
                if r.get("kasse")
                or (r.get("typ") == "Storno"
                    and r.get("storno_fuer") in kasse_nr)]

    def refresh(self):
        q = self.e_search.text().strip().lower()
        modus = self.filter_combo.currentText()
        heute = datetime.now().strftime("%d.%m.%Y")
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        recs = self._records()
        # Kassenbon-Spiegel (bon_fuer): unter ihrer Rechnung hängen,
        # nicht als eigener Top-Level-Eintrag.
        by_id = {}
        for r in recs:
            by_id[r["id"]] = r
        bon_kinder = {}
        for r in recs:
            mutter = r.get("bon_fuer")
            if mutter:
                kind = next((x for x in recs
                             if x.get("rechnungsnummer") == mutter), None)
                if kind is not None and kind is not r:
                    bon_kinder.setdefault(kind["id"], []).append(r)
        top = [r for r in recs
               if not (r.get("bon_fuer")
                       and any(x.get("rechnungsnummer") == r["bon_fuer"]
                               for x in recs if x is not r))]
        for r in sorted(top, key=_sort_key, reverse=True):
            if modus == "Nur Bons" and not ist_pos_bon(r):
                continue
            if modus == "Nur Rechnungen" and r.get("typ") != "Rechnung":
                continue
            if modus == "Nur heute" and r.get("datum") != heute:
                continue
            k = r.get("kasse") or {}
            kunde = (r.get("empfaenger") or {}).get("name", "") or \
                k.get("kunde", "") or "-"
            zahlart = k.get("zahlart", "")
            kd = k.get("kartendaten") or {}
            if kd.get("kartenart"):
                zahlart = f"Karte ({kd['kartenart']})"
            hay = " ".join([r.get("rechnungsnummer", ""), r.get("typ", ""),
                            kunde, zahlart, r.get("datum", "")]).lower()
            if q and q not in hay:
                continue
            node = _BelegItem([
                r.get("rechnungsnummer", ""), r.get("typ", ""), kunde,
                r.get("datum", ""), uhrzeit_of(r),
                f"{r.get('gesamtbetrag', 0):.2f} EUR", zahlart,
                STATUS_LABELS.get(r.get("status"), r.get("status", ""))])
            node.setData(3, Qt.UserRole, _sort_key(r).strftime("%Y%m%d%H%M%S"))
            node.setData(4, Qt.UserRole, _sort_key(r).strftime("%Y%m%d%H%M%S"))
            node.setData(5, Qt.UserRole, float(r.get('gesamtbetrag', 0) or 0))
            node.setData(0, Qt.UserRole, r["id"])
            node.setForeground(7, QColor(
                STATUS_COLORS.get(r.get("status"), "#d4d4d4")))
            if r.get("status") == "storniert":
                for c in range(8):
                    node.setForeground(c, QColor("#8a8a8a"))
            # Kassenbon-Spiegel als Unterpunkt (eingerückt)
            for kind in sorted(bon_kinder.get(r["id"], []), key=_sort_key, reverse=True):
                kk = kind.get("kasse") or {}
                child = _BelegItem([
                    kind.get("rechnungsnummer", ""),
                    kind.get("typ", ""), kunde,
                    kind.get("datum", ""), uhrzeit_of(kind),
                    f"{kind.get('gesamtbetrag', 0):.2f} EUR",
                    kk.get("zahlart", zahlart),
                    STATUS_LABELS.get(kind.get("status"),
                                      kind.get("status", ""))])
                child.setData(3, Qt.UserRole, _sort_key(kind).strftime("%Y%m%d%H%M%S"))
                child.setData(4, Qt.UserRole, _sort_key(kind).strftime("%Y%m%d%H%M%S"))
                child.setData(5, Qt.UserRole, float(kind.get('gesamtbetrag', 0) or 0))
                child.setData(0, Qt.UserRole, kind["id"])
                f = child.font(0); f.setItalic(True); child.setFont(0, f)
                child.setForeground(1, QColor("#8a8a8a"))
                node.addChild(child)
            self.tree.addTopLevelItem(node)
        self.tree.expandAll()
        self.tree.setSortingEnabled(True)

    def _sel(self):
        sel = self.tree.selectedItems()
        if not sel:
            QMessageBox.information(self, "Hinweis",
                                    "Bitte einen Beleg auswählen.")
            return None
        rid = sel[0].data(0, Qt.UserRole)
        return next((r for r in self.app.belege_records
                     if r["id"] == rid), None)

    # ---------------------------------------------------------- Aktionen
    def _vorschau(self):
        """Die gemeinsame PDF-/Bon-Vorschau mit zusätzlichen POS-Aktionen."""
        rec = self._sel()
        if not rec:
            return
        from ui.vorschau_dialog import VorschauDialog
        dlg = VorschauDialog(self.app, rec, self)
        # POS-Bedienung bleibt im gleichen Fenster verfügbar; alle Belege
        # nutzen jetzt die identische PDF-/Bon-Vorschau wie die Übersicht.
        pos_actions = QHBoxLayout()
        pos_actions.addStretch()
        copy = QPushButton("Als Kopie in die Kasse laden")
        storno = QPushButton("Laden und Original stornieren")
        storno.setEnabled(rec.get("status") != "storniert" and stornierbar(rec.get("typ", "")))
        def aktionswahl(art):
            dlg.accept()
            self._laden(ohne_frage=True, mit_storno=(art == "storno"))
        copy.clicked.connect(lambda: aktionswahl("kopie"))
        storno.clicked.connect(lambda: aktionswahl("storno"))
        pos_actions.addWidget(copy)
        pos_actions.addWidget(storno)
        dlg.layout().insertLayout(1, pos_actions)
        return dlg.exec()

    def _vorschau_rechnung(self, rec):
        """Rechnungen aus dem POS: echte PDF-Vorschau; Buttons Drucken
        (A4), Drucken (Bon, mit Girocode) und Storno."""
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Rechnung {rec.get('rechnungsnummer', '')} "
                           "– Vorschau")
        fit_to_screen(dlg, 820, 860, min_w=640, min_h=560)
        v = QVBoxLayout(dlg)
        try:
            pdf = self.app.pdf_service.build_temp_pdf(rec)
            from ui.pdf_render import render_seiten, kann_rendern
            if not kann_rendern():
                raise RuntimeError("kein PDF-Renderer verfügbar")
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            host = QWidget()
            lay = QVBoxLayout(host)
            lay.setAlignment(Qt.AlignHCenter)
            pics, fehler = render_seiten(pdf, breite=760)
            if fehler:
                raise RuntimeError(fehler)
            for qpm in pics:
                lbl = QLabel()
                lbl.setPixmap(qpm)
                lbl.setStyleSheet("background: white; "
                                  "border: 1px solid #3c3c3c;")
                lay.addWidget(lbl)
            scroll.setWidget(host)
            v.addWidget(scroll, 1)
        except Exception as exc:
            v.addWidget(QLabel(f"PDF-Vorschau nicht verfügbar: {exc}"))
        row = QHBoxLayout()
        b_a4 = QPushButton("DRUCKEN (A4)")
        b_bon = QPushButton("DRUCKEN (BON)")
        b_storno = QPushButton("STORNO")
        b_zu = QPushButton("SCHLIESSEN")
        b_zu.setProperty("class", "secondary")
        storno_ok = (rec.get("status") not in ("storniert",)
                     and stornierbar(rec.get("typ", "")))
        b_storno.setEnabled(storno_ok)
        if not storno_ok:
            b_storno.setToolTip("Beleg ist storniert oder nicht "
                                "stornierbar.")
        for b in (b_a4, b_bon, b_storno, b_zu):
            b.setMinimumHeight(48)
            row.addWidget(b)
        v.addLayout(row)

        b_a4.clicked.connect(lambda: self.app.print_record(rec))
        b_bon.clicked.connect(lambda: self.app.print_bon_for_record(rec))

        def _storno():
            dlg.accept()
            storno = self.app._create_storno_record(rec, export_dialog=False)
            # Ansicht sofort aktualisieren (Status 'storniert' + neuer
            # Storno-Beleg), ohne den Dialog schließen/öffnen zu müssen.
            self.refresh()
            # Automatik-Optionen (PDF und Bon) werden bereits vom
            # Original-Dokumenttyp in _create_storno_record ausgewertet.
            # Kein weiterer Word-Aufruf oder PDF-Dialog an dieser Stelle.

        b_storno.clicked.connect(_storno)
        b_zu.clicked.connect(dlg.reject)
        dlg.exec()

    def _vorschau_bon(self, rec):
        """Kassenbon-Vorschau (Textbild des Bondrucks) mit Wahl:
        Drucken / Kopie laden / Laden && Storno."""
        from ui.bon_designer import design_fuer_record, \
            instruktionen_fuer_record
        from bon.layout import instructions_to_text
        from app import storage_to_company_data
        company = storage_to_company_data(rec.get("firma_snapshot") or {})
        design, _ziel = design_fuer_record(rec)
        if design.get("designer"):
            try:
                from core.doktypen import doktyp
                preise = doktyp(rec.get("typ", "")).get(
                    "preise_anzeigen", True)
            except Exception:
                preise = True
            instr = instruktionen_fuer_record(
                dict(rec, _preise_anzeigen=preise), company, design,
                bon_nr=rec.get("rechnungsnummer"))
        else:
            # Standard-Bon (POS-Layout) als Vorschau rendern
            from services.druck_service import DruckService
            instr = DruckService(self.app).bon_instructions_for_record(rec)
        text = instructions_to_text(instr)

        dlg = QDialog(self)
        dlg.setWindowTitle(f"Vorschau {rec.get('rechnungsnummer', '')}")
        fit_to_screen(dlg, 640, 760, min_w=480, min_h=560)
        v = QVBoxLayout(dlg)
        prev = QPlainTextEdit()
        prev.setReadOnly(True)
        prev.setFont(QFont("Consolas", 10))
        prev.setPlainText(text or "(keine Vorschau verfügbar)")
        v.addWidget(prev, 1)
        row = QHBoxLayout()
        kopien = QSpinBox()
        kopien.setRange(1, 10)
        row.addWidget(QLabel("Kopien:"))
        row.addWidget(kopien)
        row.addStretch()
        b_druck = QPushButton("NUR DRUCKEN")
        b_kopie = QPushButton("ALS KOPIE LADEN")
        b_storno = QPushButton("LADEN && STORNO")
        b_zu = QPushButton("SCHLIESSEN")
        b_zu.setProperty("class", "secondary")
        if rec.get("status") == "storniert" \
                or not stornierbar(rec.get("typ", "")):
            b_storno.setEnabled(False)
            b_storno.setToolTip(
                "Beleg ist storniert oder nicht stornierbar.")
        for b in (b_druck, b_kopie, b_storno, b_zu):
            b.setMinimumHeight(48)
            row.addWidget(b)
        v.addLayout(row)

        ergebnis = {"aktion": None}

        def _druck():
            for _ in range(kopien.value()):
                self.app.print_bon_for_record(rec)
            ergebnis["aktion"] = "druck"
            dlg.accept()

        def _kopie():
            ergebnis["aktion"] = "kopie"
            dlg.accept()

        def _storno():
            ergebnis["aktion"] = "storno"
            dlg.accept()

        b_druck.clicked.connect(_druck)
        b_kopie.clicked.connect(_kopie)
        b_storno.clicked.connect(_storno)
        b_zu.clicked.connect(dlg.reject)
        dlg.exec()
        if ergebnis["aktion"] == "kopie":
            self._laden(ohne_frage=True)
        elif ergebnis["aktion"] == "storno":
            self._laden(ohne_frage=True, mit_storno=True)

    def _laden(self, ohne_frage=False, mit_storno=False):
        rec = self._sel()
        if not rec:
            return
        if rec.get("status") == "storniert":
            return QMessageBox.warning(self, "Laden",
                                       "Stornierte Belege können nicht "
                                       "geladen werden.")
        if ohne_frage:
            storno_wahl = mit_storno
        else:
            box = QMessageBox(self)
            box.setWindowTitle("Beleg in den Warenkorb laden")
            box.setText(f"'{rec.get('rechnungsnummer', '')}' laden?\n\n"
                        "Der aktuelle Warenkorb wird ersetzt. Beim erneuten "
                        "Kassieren entsteht ein NEUER Beleg mit neuer Bon-Nr.")
            b_storno = box.addButton("Laden && Original stornieren",
                                     QMessageBox.AcceptRole)
            b_copy = box.addButton("Nur als Kopie laden", QMessageBox.YesRole)
            box.addButton("Abbrechen", QMessageBox.RejectRole)
            box.exec()
            if box.clickedButton() not in (b_storno, b_copy):
                return
            storno_wahl = box.clickedButton() is b_storno
        if storno_wahl:
            if not stornierbar(rec.get("typ", "")):
                return QMessageBox.warning(
                    self, "Storno",
                    f"Auf '{rec.get('typ', 'Beleg')}' kann keine "
                    "Stornorechnung ausgestellt werden (Einstellung in "
                    "Einstellungen → Dokumenttypen).\n\n"
                    "Der Beleg wird nur als Kopie geladen.")
            self.app._create_storno_record(rec, export_dialog=False)
            # Ansicht sofort aktualisieren (Status + Storno-Beleg).
            self.refresh()
        self.kasse.active_group_id = None
        self.kasse._gruppe_ui()
        self.kasse.cart = [dict(it) for it in rec.get("items", [])]
        kunde = (rec.get("empfaenger") or {}).get("name", "")
        if kunde:
            self.kasse.kunden_combo.setEditText(kunde)
        self.kasse._render()
        self.accept()
    def _nachdruck(self):
        rec = self._sel()
        if not rec:
            return
        self.app.print_bon_for_record(rec)

    def _bewirtung(self):
        """NEU: Bewirtungsbeleg drucken – auch nachträglich.
        Setzt kasse['bewirtung'] = True und druckt den Bon mit dem
        Bewirtungsblock (bon/layout.py: bewirtung_lines)."""
        rec = self._sel()
        if not rec:
            return
        k = rec.get("kasse") or {}
        if QMessageBox.question(
                self, "Bewirtungsbeleg",
                f"Bewirtungsbeleg zu '{rec.get('rechnungsnummer', '')}' "
                "drucken?\n\nDer Beleg enthält zusätzlich die Felder für "
                "bewirtete Personen, Anlass und Unterschrift "
                "(§ 4 Abs. 5 Nr. 2 EStG).",
                QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        k["bewirtung"] = True
        rec["kasse"] = k
        # dauerhaft speichern, damit der Nachdruck reproduzierbar ist
        from core.storage import save_belege
        save_belege(self.app.belege_records)
        self.app.print_bon_for_record(rec)

    def _pdf(self):
        rec = self._sel()
        if not rec:
            return
        self.app.export_record_pdf(rec)