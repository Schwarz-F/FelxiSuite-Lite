"""Tab 'Bondruck' – Kassenbons, Parktickets und freie Bons erstellen
und drucken, mit umfangreichen Personalisierungsoptionen.

Aktivierbar über Einstellungen -> Allgemein -> Modul 'Bondruck'.

Modi:
- Kassenbon:  Positionen + MwSt + Zahlungsblock + optional Girocode
- Parkticket: Kennzeichen, Einfahrt, Tarif -> formatiertes Ticket
- Freitext:   beliebiger Inhalt (#=groß, ---=Linie, ~=Leerzeile)

Personalisierung: Logo, Dokumentbanner, eigene Kopf-/Fußzeilen,
Trennlinien, QR (Girocode ODER freier Inhalt, z. B. Ticket-Nr.),
Bon-Nr.-Aufdruck, Datum/Uhrzeit, Kopienzahl. Vorlagen speicher-/ladbar.
"""
import uuid
from datetime import datetime

from ui.bon_designer_liste import designer_liste_aktualisieren
from PySide6.QtCore import Qt, QEvent, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout,
                               QFormLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QPushButton, QComboBox,
                               QCheckBox, QGroupBox, QSplitter,
                               QMessageBox, QInputDialog, QSpinBox,
                               QStackedWidget, QDialog, QListWidget,
                               QTableWidget,
                               QTableWidgetItem, QHeaderView,
                               QAbstractItemView, QScrollArea, QGridLayout, QSizePolicy)

from core import storage as _S
from core.storage import IS_WINDOWS, _load, _save, next_bon_nr
from core.drucker import send_raw_windows, send_raw_cups
from core.girocode import make_girocode
from core.berechnung import brutto_summe, compute_tax_breakdown, primary_konto
from bon.builder import build_custom_bon_bytes
from bon.metrics import max_chars, amount_line, wrap_text, fit_header_font
from ui.positionen_editor import PositionenEditor
from ui.positions_table import EditablePositionsTable
from ui.positionen_toolbar import positionen_werkzeug

from bon.qr_images import qr_zu_tempdatei as _qr_to_tempfile



class BondruckTab(EditablePositionsTable, QWidget):
    MODI = ["Kassenbon", "Parkticket", "Freitext", "Designer", "Deutsche Post"]

    DES_TYPEN = [("Text", "text"), ("Betragszeile", "amount"),
                 ("Trennlinie", "line"), ("Leerzeile", "spacer"),
                 ("QR-Code", "qr"), ("Firmenlogo", "logo"),
                 ("Positionen-Block", "positionen")]

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.items = []
        outer = QVBoxLayout(self)
        splitter = QSplitter(Qt.Horizontal)
        outer.addWidget(splitter, 1)
        self.main_splitter = splitter
        splitter.setChildrenCollapsible(False)
        left_host = QWidget()
        left = QVBoxLayout(left_host)
        self.left_scroll = QScrollArea()
        self.left_scroll.setProperty("glasScrollInhalt", True)
        self.left_scroll.setFrameShape(QScrollArea.NoFrame)
        self.left_scroll.setWidgetResizable(True)
        self.left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.left_scroll.setWidget(left_host)
        splitter.addWidget(self.left_scroll)

        # ---------------- Modus + Vorlagen ----------------
        top = QGridLayout()
        top.setHorizontalSpacing(8)
        modus_label = QLabel("Modus:")
        top.addWidget(modus_label, 0, 0)
        self.modus_combo = QComboBox()
        self.modus_combo.addItems(self.MODI)
        self.modus_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.modus_combo.setMinimumContentsLength(8)
        self.modus_combo.setToolTip(self.modus_combo.currentText())
        self.modus_combo.currentTextChanged.connect(self.modus_combo.setToolTip)
        modus_label.setBuddy(self.modus_combo)
        self.modus_combo.currentIndexChanged.connect(self._modus_wechsel)
        top.addWidget(self.modus_combo, 0, 1)
        self.lbl_vorlage = QLabel("Vorlage:")
        top.addWidget(self.lbl_vorlage, 0, 2)
        self.vorlagen_combo = QComboBox()
        self.vorlagen_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.vorlagen_combo.setMinimumContentsLength(7)
        self.lbl_vorlage.setBuddy(self.vorlagen_combo)
        self.vorlagen_combo.currentTextChanged.connect(self._vorlage_laden)
        top.addWidget(self.vorlagen_combo, 0, 3)
        self.b_vs = QPushButton("Speichern")
        self.b_vs.setProperty("class", "secondary")
        self.b_vs.clicked.connect(self._vorlage_speichern)
        self.b_vd = QPushButton("Löschen")
        self.b_vd.setProperty("class", "danger")
        self.b_vd.clicked.connect(self._vorlage_loeschen)
        # Eine gemeinsame Rasterzeile bleibt auch beim responsiven Formularumbruch erhalten.
        top.addWidget(self.b_vs, 0, 4)
        top.addWidget(self.b_vd, 0, 5)
        top.setColumnStretch(1, 1)
        top.setColumnStretch(3, 2)
        left.addLayout(top)

        # ---------------- Modus-Seiten ----------------
        self.stack = QStackedWidget()
        self.stack.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        left.addWidget(self.stack)

        # -- Seite 0: Kassenbon --
        # Positionen wie in der Rechnungserstellung (ui/dokument_editor.py):
        # Toolbar (+ − ▲ ▼ ⛶) + schreibgeschützte Tabelle + Summenzeile.
        page_bon = QWidget()
        vb = QVBoxLayout(page_bon)
        vb.setContentsMargins(0, 0, 0, 0)
        gb_p = QGroupBox("Positionen")
        gb_p.setObjectName("bonPositionenGruppe")
        hp = QHBoxLayout(gb_p)
        hp.setSpacing(8)

        tools = QVBoxLayout()

        def _tool(text, tip, slot, cls="secondary"):
            return positionen_werkzeug(tools, text, tip, slot, cls=cls)

        _tool("+", "Artikel hinzufügen...", self._add_item_dialog, cls=None)
        _tool("−", "Markierte Position entfernen", self._remove_item)
        _tool("▲", "Position nach oben", lambda: self._move_item(-1))
        _tool("▼", "Position nach unten", lambda: self._move_item(1))
        _tool("⛶", "Großer Positions-Editor (Excel-Import/Export, ...)",
              self._positions_editor)
        tools.addWidget(self._rabatt_button())
        tools.addStretch()
        hp.addLayout(tools)

        vp = QVBoxLayout()
        self.table = QTableWidget(0, 6)
        self.table.setObjectName("bonPositionenTabelle")
        self.table.setHorizontalHeaderLabels(
            ["Artikel", "Bemerkung", "Menge", "Preis", "MwSt", "Summe"])
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.Stretch)
        self.table.setMinimumHeight(200)
        # ALLE Felder per Doppelklick auf die jeweilige Zelle editierbar –
        # der große Positions-Editor öffnet sich nur noch über ⛶.
        self._pos_setup_table(rabattspalte=True)
        vp.addWidget(self.table, 1)

        prow = QHBoxLayout()
        self.lbl_pos = QLabel("0 Positionen – 0.00 EUR")
        prow.addWidget(self.lbl_pos)
        prow.addStretch()
        self.lbl_total = QLabel("Gesamt: 0.00 EUR")
        f_tot = QFont(); f_tot.setBold(True); f_tot.setPointSize(12)
        self.lbl_total.setFont(f_tot)
        prow.addWidget(self.lbl_total)
        vp.addLayout(prow)
        hp.addLayout(vp, 1)
        vb.addWidget(gb_p, 1)
        zrow = QHBoxLayout()
        zrow.addWidget(QLabel("Zahlart-Text:"))
        self.e_zahlart = QLineEdit("Bar")
        zrow.addWidget(self.e_zahlart)
        self.cb_girocode = QCheckBox("Girocode (Primärkonto)")
        zrow.addWidget(self.cb_girocode)
        vb.addLayout(zrow)
        self.stack.addWidget(page_bon)

        # -- Seite 1: Parkticket --
        page_park = QWidget()
        fp = QFormLayout(page_park)
        self.e_kennzeichen = QLineEdit()
        self.e_kennzeichen.setPlaceholderText("z. B. HS-AB 123")
        fp.addRow("Kennzeichen:", self.e_kennzeichen)
        self.e_einfahrt = QLineEdit(
            datetime.now().strftime("%d.%m.%Y %H:%M"))
        fp.addRow("Einfahrt:", self.e_einfahrt)
        self.e_tarif = QLineEdit("2.00")
        self.e_tarif.setFixedWidth(80)
        trow = QHBoxLayout()
        trow.addWidget(self.e_tarif)
        trow.addWidget(QLabel("EUR / Stunde"))
        trow.addStretch()
        fp.addRow("Tarif:", trow)
        self.e_park_hinweis = QLineEdit(
            "Ticket gut sichtbar hinter die Windschutzscheibe legen.")
        fp.addRow("Hinweis:", self.e_park_hinweis)
        self.cb_ticket_qr = QCheckBox("Ticket-Nr. als QR aufdrucken")
        self.cb_ticket_qr.setChecked(True)
        fp.addRow(self.cb_ticket_qr)
        self.stack.addWidget(page_park)

        # -- Seite 2: Freitext --
        page_frei = QWidget()
        vf = QVBoxLayout(page_frei)
        vf.addWidget(QLabel("Inhalt ('#'=große Schrift, '---'=Linie, "
                            "'~'=Leerzeile):"))
        self.t_freitext = QPlainTextEdit()
        self.t_freitext.setFont(QFont("Consolas", 10))
        self.t_freitext.setPlainText("#HINWEIS\n---\nIhr Text hier\n~\n"
                                     "Vielen Dank!")
        vf.addWidget(self.t_freitext, 1)
        self.stack.addWidget(page_frei)

        # -- Seite 3: Bondesigner (vollständiger Element-Editor) --
        page_des = QWidget()
        hd = QHBoxLayout(page_des)
        left_des = QVBoxLayout()
        arow = QHBoxLayout()
        self.des_typ = QComboBox()
        for label, typ in self.DES_TYPEN:
            self.des_typ.addItem(label, userData=typ)
        b_add = QPushButton("+ Hinzufügen")
        b_add.clicked.connect(self._des_add)
        arow.addWidget(self.des_typ, 1)
        arow.addWidget(b_add)
        left_des.addLayout(arow)
        left_des.addWidget(QLabel("Bon-Elemente (Reihenfolge = Druckreihenfolge):"))
        self.des_liste = QListWidget()
        self.des_liste.currentRowChanged.connect(self._des_select)
        left_des.addWidget(self.des_liste, 1)
        mrow = QHBoxLayout()
        for txt, slot in (("▲", self._des_move_up), ("▼", self._des_move_down),
                          ("−", self._des_del)):
            b = QPushButton(txt)
            b.setProperty("class", "secondary")
            b.setFixedWidth(40)
            b.clicked.connect(slot)
            mrow.addWidget(b)
        mrow.addStretch()
        left_des.addLayout(mrow)
        hd.addLayout(left_des, 1)

        gb_des = QGroupBox("Eigenschaften des gewählten Elements")
        self.des_form = QFormLayout(gb_des)
        self.des_e_text = QLineEdit()
        self.des_e_text.textChanged.connect(self._des_prop_changed)
        self.des_e_label = QLineEdit()
        self.des_e_label.textChanged.connect(self._des_prop_changed)
        self.des_size = QComboBox()
        self.des_size.addItems(["1 (normal)", "2 (mittel)", "3 (groß)"])
        self.des_size.currentIndexChanged.connect(self._des_prop_changed)
        self.des_align = QComboBox()
        self.des_align.addItems(["links", "mitte", "rechts"])
        self.des_align.currentIndexChanged.connect(self._des_prop_changed)
        self.des_form.addRow("Inhalt:", self.des_e_text)
        self.des_form.addRow("Label:", self.des_e_label)
        self.des_form.addRow("Schriftgröße:", self.des_size)
        self.des_form.addRow("Ausrichtung:", self.des_align)
        hd.addWidget(gb_des, 1)
        self.stack.addWidget(page_des)

        from ui.postdruck_panel import PostdruckPanel
        self.post_panel = PostdruckPanel(self)
        self.stack.addWidget(self.post_panel)
        # Die Etikettvorschau erscheint einheitlich rechts neben den Einstellungen.
        self.post_panel.preview_area.hide()
        self.post_panel.layout().setAlignment(Qt.AlignTop)


        # ---------------- Personalisierung ----------------
        gb_p = QGroupBox("Personalisierung")
        fp2 = QFormLayout(gb_p)
        row1 = QGridLayout()
        row1.setHorizontalSpacing(8)
        self.cb_logo = QCheckBox("Logo")
        self.cb_logo.setChecked(True)
        self.cb_kopf = QCheckBox("Firmenkopf")
        self.cb_kopf.setChecked(True)
        self.cb_bon_nr = QCheckBox("Bon-Nr.")
        self.cb_bon_nr.setChecked(True)
        self.cb_datum = QCheckBox("Datum/Uhrzeit")
        self.cb_datum.setChecked(True)
        self.cb_linien = QCheckBox("Trennlinien")
        self.cb_linien.setChecked(True)
        for i, cb in enumerate((self.cb_logo, self.cb_kopf, self.cb_bon_nr,
                                self.cb_datum, self.cb_linien)):
            row1.addWidget(cb, i // 3, i % 3)
        fp2.addRow("Elemente:", row1)
        self.e_banner = QLineEdit()
        self.e_banner.setPlaceholderText(
            "Optionaler Banner-Text (groß, mittig) ...")
        fp2.addRow("Banner:", self.e_banner)
        self.t_kopfzeilen = QPlainTextEdit()
        self.t_kopfzeilen.setFixedHeight(3 * self.t_kopfzeilen.fontMetrics().lineSpacing() + 14)
        self.t_kopfzeilen.setPlaceholderText(
            "Eigene Zeilen oben (eine pro Zeile) ...")
        fp2.addRow("Kopfzeilen:", self.t_kopfzeilen)
        self.t_fusszeilen = QPlainTextEdit()
        self.t_fusszeilen.setFixedHeight(3 * self.t_fusszeilen.fontMetrics().lineSpacing() + 14)
        self.t_fusszeilen.setPlaceholderText(
            "Eigene Zeilen unten (eine pro Zeile) ...")
        fp2.addRow("Fußzeilen:", self.t_fusszeilen)
        self.e_qr_frei = QLineEdit()
        self.e_qr_frei.setPlaceholderText(
            "Freier QR-Inhalt (URL, Ticket-Nr., WLAN, ...) – leer = kein QR")
        fp2.addRow("QR-Inhalt:", self.e_qr_frei)
        # ---- Ausrichtung je Block (Bon-Druck-Menü) ----
        #    Die Blöcke des Standard-Bons lassen sich einzeln ausrichten
        #    (links / mitte / rechts) — z. B. Firmenkopf zentriert.
        from bon.editor_config import BLOCK_DEFS as _BD
        arow = QHBoxLayout()
        arow.addWidget(QLabel("Block:"))
        self.align_block_combo = QComboBox()
        for _k, lbl, _d in _BD:
            self.align_block_combo.addItem(lbl, userData=_k)
        arow.addWidget(self.align_block_combo, 1)
        arow.addWidget(QLabel("Ausrichtung:"))
        self.align_combo = QComboBox()
        self.align_combo.addItems(["links", "mitte", "rechts"])
        self.align_combo.currentTextChanged.connect(
            self._align_gespeichert)
        arow.addWidget(self.align_combo)
        fp2.addRow("Überschriften:", arow)
        self.align_block_combo.currentIndexChanged.connect(
            self._align_block_gewechselt)
        # Die Positionen bleiben vor der gemeinsamen Personalisierung.
        left.addWidget(gb_p)
        self.personalisierung = gb_p

        self._aligns_laden()

        # ---------------- Drucken ----------------
        drow = QHBoxLayout()
        drow.addWidget(QLabel("Kopien:"))
        self.spin_kopien = QSpinBox()
        self.spin_kopien.setRange(1, 50)
        drow.addWidget(self.spin_kopien)
        drow.addStretch()
        b_print = QPushButton("BON DRUCKEN")
        b_print.setMinimumHeight(48)
        b_print.setMinimumWidth(200)
        b_print.clicked.connect(self._drucken)
        drow.addWidget(b_print)
        left.addLayout(drow)

        # ---------------- Vorschau ----------------
        right_host = QWidget()
        right = QVBoxLayout(right_host)
        preview_title = QLabel('Druckbild · 203 dpi')
        preview_title.setToolTip('Tatsächliche ZPL/EPL-Positionen')
        preview_title.setWordWrap(True)
        right.addWidget(preview_title)
        self.preview_scroll = QScrollArea()
        self.preview_scroll.setWidgetResizable(False)
        self.preview_scroll.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.preview_scroll.setObjectName("bonDruckbildScroll")
        self.preview_scroll.setProperty("glasScrollInhalt", True)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.preview.setObjectName("bonDruckbildBild")
        self.preview.setStyleSheet("color:palette(text); padding:0;")
        self.preview.setMinimumWidth(0)
        self.preview_scroll.setWidget(self.preview)
        self.preview_scroll.viewport().installEventFilter(self)
        self._preview_original = None
        right.addWidget(self.preview_scroll, 1)
        b_ref = QPushButton("Vorschau aktualisieren")
        from ui.bedienhinweise import als_kurzinfo
        als_kurzinfo(b_ref, "Zebra-Geräteschrift und Hardwaredichte können von der Vorschau abweichen.")
        b_ref.setProperty("class", "secondary")
        b_ref.clicked.connect(self._update_preview)
        right.addWidget(b_ref)
        self.post_panel.aktualisiert.connect(self._update_preview)
        splitter.addWidget(right_host)
        self.preview_host = right_host
        right_host.setMinimumWidth(140)
        self.left_scroll.setMinimumWidth(0)
        from ui.responsive_forms import protect_form_scroll
        protect_form_scroll(self.left_scroll)
        self.preview_open_button = QPushButton('Druckbild öffnen')
        self.preview_open_button.setObjectName('bonPreviewOeffnenKompakt')
        left.addWidget(self.preview_open_button)
        self.preview_open_button.hide()
        from ui.responsive_single_panel import ResponsiveSinglePanel
        self._single_preview = ResponsiveSinglePanel(
            splitter, right_host, self.preview_open_button,
            title='Bon-Vorschau', breakpoint=1100)
        splitter.setStretchFactor(0, 7)
        splitter.setStretchFactor(1, 3)
        splitter.setSizes([750, 300])
        self._responsive_splitter_anpassen(self.width())

        # Live-Vorschau bei Änderungen
        for w in (self.e_banner, self.e_zahlart, self.e_kennzeichen,
                  self.e_einfahrt, self.e_tarif, self.e_park_hinweis,
                  self.e_qr_frei):
            w.textChanged.connect(self._update_preview)
        for w in (self.t_kopfzeilen, self.t_fusszeilen, self.t_freitext):
            w.textChanged.connect(self._update_preview)
        for cb in (self.cb_logo, self.cb_kopf, self.cb_bon_nr,
                   self.cb_datum, self.cb_linien, self.cb_girocode,
                   self.cb_ticket_qr):
            cb.toggled.connect(self._update_preview)
        self.designer_elements = [
            {"typ": "text", "text": "GUTSCHEIN", "size": 3,
             "align": "mitte"},
            {"typ": "line"},
            {"typ": "amount", "label": "Wert:", "text": "10.00 EUR",
             "size": 2},
            {"typ": "spacer"},
            {"typ": "text", "text": "Gültig bis: ____________",
             "size": 1, "align": "links"},
            {"typ": "text", "text": "Vielen Dank!", "size": 1,
             "align": "mitte"},
            {"typ": "line"},
        ]
        self._des_refresh_list()
        self._refresh_vorlagen()
        self._modus_wechsel(self.modus_combo.currentIndex())
        self._render_pos()
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, self._update_preview)

    # ================================================== Modus / Positionen
    def _modus_wechsel(self, idx):
        # QComboBox emittiert schon beim erstmaligen Befüllen ein Signal.
        if not hasattr(self, "stack") or not hasattr(self, "preview"):
            return
        post = self.modus_combo.currentText() == "Deutsche Post"
        self.stack.setCurrentIndex(idx)
        for widget in (self.lbl_vorlage, self.vorlagen_combo, self.b_vs, self.b_vd,
                       self.personalisierung):
            widget.setVisible(not post)
        self._update_preview()

    # ------------------------------------------------------ Positionen
    def _positions_editor(self):
        dlg = PositionenEditor(self.items, self)
        if dlg.exec() == QDialog.Accepted:
            self.items = [dict(i) for i in dlg.items]
            self._render_pos()

    # Mixin-Anbindung (ui.positions_table)
    def _pos_refresh(self):
        self._render_pos()

    def _rabatt_anwenden(self, name, betrag, mwst, basis_gesamt, prozent):
        """Rabatt aus dem Dialog als Rabatt-Position einarbeiten (wie im
        großen Positions-Editor / POS)."""
        gesamt = brutto_summe(self.items)
        betrag = min(betrag, max(gesamt, 0.0))
        if betrag <= 0:
            return
        from core.dokument_rabatt import belegrabatt_anlegen
        belegrabatt_anlegen(self.items,prozent if prozent is not None else betrag,"%" if prozent is not None else "EUR")
        self._render_pos()

    def _render_pos(self):
        """Tabelle + Summen + Vorschau aus self.items aktualisieren."""
        from core.dokument_rabatt import synchronisieren,belegrabatte_sync
        synchronisieren(self.items);belegrabatte_sync(self.items)
        self._pos_render_table()
        brutto = brutto_summe(self.items)
        self.lbl_total.setText(f"Gesamt: {brutto:.2f} EUR")
        self.lbl_pos.setText(
            f"{len(self.items)} Positionen – {brutto:.2f} EUR")
        self._update_preview()

    # ================================================== Ausrichtung
    def _aligns_laden(self):
        """Gespeicherte Block-Ausrichtungen (bon_layout.json 'aligns')
        in die Bedienelemente laden."""
        from bon.editor_config import load_bon_layout
        self._aligns = dict((load_bon_layout().get("aligns") or {}))
        self._align_block_gewechselt()

    def _align_block_gewechselt(self, *_):
        """Align-Combo auf den gewählten Block setzen."""
        key = self.align_block_combo.currentData()
        self.align_combo.blockSignals(True)
        self.align_combo.setCurrentText(
            (self._aligns or {}).get(key) or "links")
        self.align_combo.blockSignals(False)
    
    def _align_gespeichert(self, text):
        """Ausrichtung des gewählten Blocks persistieren + Vorschau."""
        key = self.align_block_combo.currentData()
        if not key:
            return
        from bon.editor_config import load_bon_layout, save_bon_layout
        cfg = load_bon_layout()
        cfg.setdefault("aligns", {})[key] = text
        if text == "links":              # 'links' = Standard -> weglassen
            cfg["aligns"].pop(key, None)
        save_bon_layout(cfg)
        self._aligns = dict(cfg.get("aligns") or {})
        self._update_preview()

    # ================================================== Instruktionsbau
    def _instructions(self, ticket_nr=None, bon_nr=None):
        instr = []
        w = max_chars(1)

        def line():
            if self.cb_linien.isChecked():
                instr.extend([("spacer", 6), ("line",), ("spacer", 14)])
                
        def texts(lines, font=1):
            for l in lines:
                for part in wrap_text(l, font):
                    instr.append(("text", part, font))

        # Kopf
        if self.cb_kopf.isChecked():
            c = self.app.get_company_data()
            name = c.get("name", "")
            if self.cb_logo.isChecked() and c.get("logo_path"):
                instr.append(("image", c["logo_path"], 0.6, True))
            if name:
                texts([name], fit_header_font(name))
            texts(c.get("adresse_zeilen", []))
        banner = self.e_banner.text().strip()
        if banner:
            line()
            texts([banner], 3)
            line()
        if self.cb_bon_nr.isChecked():
            texts([f"Bon-Nr. {bon_nr if bon_nr is not None else '(wird beim Druck vergeben)'}"])
        texts([l for l in
               self.t_kopfzeilen.toPlainText().splitlines() if l.strip()])

        modus = self.modus_combo.currentText()
        qr_inhalt = self.e_qr_frei.text().strip() or None

        if modus == "Kassenbon":
            line()
            for it in self.items:
                texts([it["name"]])
                if it.get("beschreibung"):
                    texts([f"  {it['beschreibung']}"])
                texts([amount_line(
                    f"  {it['menge']:g} x {it['preis']:.2f} "
                    f"({it['mwst']:.0f}%)",
                    f"{it['menge'] * it['preis']:.2f} EUR")])
            line()
            bd = compute_tax_breakdown(self.items)
            for b in bd:
                texts([amount_line(
                    f"MwSt {b['rate']:.0f}%: {b['netto']:.2f}"
                    f"+{b['mwst']:.2f}", f"{b['brutto']:.2f} EUR")])
            texts([amount_line("GESAMT:",
                               f"{sum(b['brutto'] for b in bd):.2f} EUR",
                               3)], 3)
            if self.e_zahlart.text().strip():
                texts([f"Zahlung: {self.e_zahlart.text().strip()}"])
            if self.cb_girocode.isChecked() and not qr_inhalt:
                zd = {"konten": self.app._collect_konten()}
                prim = primary_konto(
                    {"konten": zd["konten"],
                     "primaer_iban": zd["konten"][0].get("iban")
                     if zd["konten"] else None})
                if prim and prim.get("iban"):
                    p = make_girocode(
                        (self.app.get_company_data() or {}).get("name", ""), prim["iban"],
                        prim.get("bic", ""),
                        sum(b["brutto"] for b in bd), "Kassenbon")
                    if p:
                        instr.append(("spacer", 8))
                        texts(["Bezahlen per Banking-App:"])
                        instr.append(("image", p, 0.5, False))
        elif modus == "Parkticket":
            line()
            texts(["P A R K T I C K E T"], 3)
            line()
            texts([f"Ticket-Nr.: {ticket_nr or 'PT-VORSCHAU'}",
                   f"Kennzeichen: {self.e_kennzeichen.text().strip()}",
                   f"Einfahrt: {self.e_einfahrt.text().strip()}",
                   f"Tarif: {self.e_tarif.text().strip()} EUR/Std."])
            hinweis = self.e_park_hinweis.text().strip()
            if hinweis:
                instr.append(("spacer", 8))
                texts([hinweis])
            if self.cb_ticket_qr.isChecked() and not qr_inhalt:
                qr_inhalt = ticket_nr or "PT-VORSCHAU"
        elif modus == "Designer":
            return self._designer_instructions()
        else:                                       # Freitext
            line()
            for raw in self.t_freitext.toPlainText().splitlines():
                if raw.strip() == "---":
                    line()
                elif raw.strip() == "~":
                    instr.append(("spacer", 22))
                elif raw.startswith("#"):
                    texts([raw[1:]], 3)
                else:
                    texts([raw])

        if qr_inhalt:
            p = _qr_to_tempfile(qr_inhalt)
            if p:
                instr.append(("spacer", 8))
                instr.append(("image", p, 0.5, False))
        texts([l for l in
               self.t_fusszeilen.toPlainText().splitlines() if l.strip()])
        if self.cb_datum.isChecked():
            line()
            texts([datetime.now().strftime("%d.%m.%Y  %H:%M:%S")])
        return instr

    # ================================================== Bondesigner
    @staticmethod
    def _des_label(el):
        t = el.get("typ", "text")
        if t == "text":
            return f"Text: {el.get('text', '')[:28]}"
        if t == "amount":
            return f"Betrag: {el.get('label', '')} {el.get('text', '')}"
        if t == "line":
            return "— Trennlinie —"
        if t == "spacer":
            return "Leerzeile"
        if t == "qr":
            return f"QR-Code: {el.get('text', '')[:24]}"
        if t == "logo":
            return "Firmenlogo"
        if t == "positionen":
            return "Positionen-Block (Artikel)"
        return t

    def _des_refresh_list(self):
        designer_liste_aktualisieren(self.des_liste,
                                   self.designer_elements, self._des_label)

    def _des_add(self):
        typ = self.des_typ.currentData()
        el = {"typ": typ}
        if typ in ("text", "qr"):
            el["text"] = "Beispieltext" if typ == "text" else ""
            el["size"] = 1
            el["align"] = "links"
        elif typ == "amount":
            el["label"] = "Betrag:"
            el["text"] = "0.00 EUR"
            el["size"] = 1
        self.designer_elements.append(el)
        self._des_refresh_list()
        self.des_liste.setCurrentRow(len(self.designer_elements) - 1)
        self._update_preview()

    def _des_move(self, delta):
        row = self.des_liste.currentRow()
        if not 0 <= row < len(self.designer_elements):
            return
        neu = row + delta
        if not 0 <= neu < len(self.designer_elements):
            return
        els = self.designer_elements
        els[row], els[neu] = els[neu], els[row]
        self._des_refresh_list()
        self.des_liste.setCurrentRow(neu)
        self._update_preview()

    def _des_move_up(self):
        self._des_move(-1)

    def _des_move_down(self):
        self._des_move(1)

    def _des_del(self):
        row = self.des_liste.currentRow()
        if not 0 <= row < len(self.designer_elements):
            return
        del self.designer_elements[row]
        self._des_refresh_list()
        self._update_preview()

    def _des_select(self, row):
        if not 0 <= row < len(self.designer_elements):
            return
        el = self.designer_elements[row]
        typ = el.get("typ", "text")
        for w in (self.des_e_text, self.des_e_label, self.des_size,
                  self.des_align):
            w.blockSignals(True)
        self.des_e_text.setText(el.get("text", ""))
        self.des_e_label.setText(el.get("label", ""))
        self.des_size.setCurrentIndex(
            max(0, min(2, int(el.get("size", 1)) - 1)))
        self.des_align.setCurrentText(el.get("align", "links"))
        for w in (self.des_e_text, self.des_e_label, self.des_size,
                  self.des_align):
            w.blockSignals(False)
        # Zeilen je Typ ein-/ausblenden
        self.des_form.setRowVisible(0, typ in ("text", "amount", "qr"))
        self.des_form.setRowVisible(1, typ == "amount")
        self.des_form.setRowVisible(2, typ in ("text", "amount"))
        self.des_form.setRowVisible(3, typ == "text")
        self.des_form.labelForField(self.des_e_text).setText(
            "Inhalt:" if typ != "amount" else "Wert:")

    def _des_prop_changed(self, *_):
        row = self.des_liste.currentRow()
        if not 0 <= row < len(self.designer_elements):
            return
        el = self.designer_elements[row]
        typ = el.get("typ", "text")
        if typ in ("text", "amount", "qr"):
            el["text"] = self.des_e_text.text()
        if typ == "amount":
            el["label"] = self.des_e_label.text()
        if typ in ("text", "amount"):
            el["size"] = self.des_size.currentIndex() + 1
        if typ == "text":
            el["align"] = self.des_align.currentText()
        self.des_liste.blockSignals(True)
        self.des_liste.item(row).setText(self._des_label(el))
        self.des_liste.blockSignals(False)
        self._update_preview()

    def _designer_instructions(self):
        instr = []
        for el in self.designer_elements:
            t = el.get("typ", "text")
            if t == "text":
                size = int(el.get("size", 1))
                align = el.get("align", "links")
                for part in wrap_text(el.get("text", ""), size):
                    if align == "mitte":
                        part = part.strip().center(max_chars(size)).rstrip()
                    elif align == "rechts":
                        part = part.rjust(max_chars(size))
                    instr.append(("text", part, size))
            elif t == "amount":
                size = int(el.get("size", 1))
                instr.append(("text", amount_line(el.get("label", ""),
                                                  el.get("text", ""), size),
                              size))
            elif t == "line":
                instr.extend([("spacer", 6), ("line",), ("spacer", 14)])
            elif t == "spacer":
                instr.append(("spacer", 22))
            elif t == "qr":
                p = _qr_to_tempfile(el.get("text", ""))
                if p:
                    instr.append(("spacer", 8))
                    instr.append(("image", p, 0.5, False))
            elif t == "logo":
                try:
                    lp = self.app.get_company_data().get("logo_path")
                except Exception:
                    lp = None
                if lp:
                    instr.append(("image", lp, 0.6, True))
            elif t == "positionen":
                for it in self.items:
                    instr.append(("text", it["name"], 1))
                    instr.append(("text", amount_line(
                        f"  {it['menge']:g} x {it['preis']:.2f}",
                        f"{it['menge'] * it['preis']:.2f} EUR"), 1))
        return instr

    # ================================================== Vorschau / Druck
    def _update_preview(self, *_):
        if self.modus_combo.currentText() == "Deutsche Post" and not self.post_panel._path:
            self.preview.setText("Bitte ein gekauftes Deutsche-Post-Etikett (PDF/Bild) auswählen.")
            return
        try:
            from bon.builder import build_custom_bon_bytes
            from services.vorschau_rendering import bon_png_aus_rohdaten
            from PySide6.QtGui import QPixmap
            if self.modus_combo.currentText() == "Deutsche Post":
                # Exakt die Rohdaten des Postdrucks statt des normalen Bons:
                # inkl. Rotation, Crop, Skalierung und Papierkoordinaten.
                data = self.post_panel.druckdaten()
            else:
                data = build_custom_bon_bytes(self._instructions())
            bild = QPixmap()
            if not bild.loadFromData(bon_png_aus_rohdaten(data), "PNG"):
                raise RuntimeError("Das Druckbild konnte nicht dekodiert werden")
            self._preview_original = bild
            self._preview_anpassen()
        except Exception as exc:
            self._preview_original = None
            self.preview.clear()
            self.preview.setText(f"Druckbild nicht verfügbar: {exc}")

    def _drucken(self):
        drucker = self.app.kb_printer_combo.currentText()
        if not drucker:
            return QMessageBox.critical(self, "Fehler",
                                        "Kein Bondrucker definiert "
                                        "(Einstellungen).")
        kopien = self.spin_kopien.value()
        try:
            if self.modus_combo.currentText() == "Deutsche Post":
                data = self.post_panel.druckdaten() * kopien
            else:
                data = self._bon_druckdaten(kopien)
            if IS_WINDOWS:
                send_raw_windows(drucker, data)
            else:
                send_raw_cups(drucker, data)
        except Exception as exc:
            return QMessageBox.critical(self, "Druckfehler", str(exc))
        self.app.statusBar().showMessage(f"{kopien} Druck(e) gesendet.", 5000)

    def _bon_druckdaten(self, kopien):
        data = b""
        for _ in range(kopien):
            ticket_nr = (f"PT-{datetime.now():%Y%m%d%H%M%S}-"
                         f"{uuid.uuid4().hex[:4].upper()}"
                         if self.modus_combo.currentText() == "Parkticket" else None)
            data += build_custom_bon_bytes(self._instructions(
                ticket_nr, bon_nr=next_bon_nr() if self.cb_bon_nr.isChecked() else None))
        return data

    # ================================================== Vorlagen
    def _vorlage_dict(self):
        return {"modus": self.modus_combo.currentText(),
                "banner": self.e_banner.text(),
                "kopfzeilen": self.t_kopfzeilen.toPlainText(),
                "fusszeilen": self.t_fusszeilen.toPlainText(),
                "qr_frei": self.e_qr_frei.text(),
                "zahlart": self.e_zahlart.text(),
                "tarif": self.e_tarif.text(),
                "park_hinweis": self.e_park_hinweis.text(),
                "freitext": self.t_freitext.toPlainText(),
                "designer": [dict(e) for e in self.designer_elements],
                "post": {"drehen": self.post_panel.drehen.isChecked(),
                         "zuschneiden": self.post_panel.crop.isChecked(),
                         "skalieren": self.post_panel.scale.isChecked()},
                "flags": {cb.objectName() or n: cb.isChecked()
                          for n, cb in (("logo", self.cb_logo),
                                        ("kopf", self.cb_kopf),
                                        ("bon_nr", self.cb_bon_nr),
                                        ("datum", self.cb_datum),
                                        ("linien", self.cb_linien),
                                        ("girocode", self.cb_girocode),
                                        ("ticket_qr", self.cb_ticket_qr))}}

    def _vorlage_speichern(self):
        name, ok = QInputDialog.getText(self, "Vorlage speichern", "Name:",
                                        text=self.vorlagen_combo
                                        .currentText())
        if not ok or not name.strip():
            return
        v = _load(_S.KASSE_PATH, "bondruck_vorlagen", {})
        v[name.strip()] = self._vorlage_dict()
        _save(_S.KASSE_PATH, "bondruck_vorlagen", v)
        self._refresh_vorlagen()
        self.vorlagen_combo.setCurrentText(name.strip())

    def _vorlage_laden(self, name):
        v = _load(_S.KASSE_PATH, "bondruck_vorlagen", {}).get(name)
        if not v:
            return
        self.modus_combo.setCurrentText(v.get("modus", "Kassenbon"))
        self.e_banner.setText(v.get("banner", ""))
        self.t_kopfzeilen.setPlainText(v.get("kopfzeilen", ""))
        self.t_fusszeilen.setPlainText(v.get("fusszeilen", ""))
        self.e_qr_frei.setText(v.get("qr_frei", ""))
        self.e_zahlart.setText(v.get("zahlart", "Bar"))
        self.e_tarif.setText(v.get("tarif", "2.00"))
        self.e_park_hinweis.setText(v.get("park_hinweis", ""))
        self.t_freitext.setPlainText(v.get("freitext", ""))
        if v.get("designer") is not None:
            self.designer_elements = [dict(e) for e in v["designer"]]
            self._des_refresh_list()
        post = v.get("post") or {}
        self.post_panel.drehen.setChecked(post.get("drehen", True))
        self.post_panel.crop.setChecked(post.get("zuschneiden", True))
        self.post_panel.scale.setChecked(post.get("skalieren", False))
        flags = v.get("flags", {})
        for n, cb in (("logo", self.cb_logo), ("kopf", self.cb_kopf),
                      ("bon_nr", self.cb_bon_nr), ("datum", self.cb_datum),
                      ("linien", self.cb_linien),
                      ("girocode", self.cb_girocode),
                      ("ticket_qr", self.cb_ticket_qr)):
            cb.setChecked(flags.get(n, cb.isChecked()))

    def _vorlage_loeschen(self):
        name = self.vorlagen_combo.currentText()
        if name and QMessageBox.question(
                self, "Löschen", f"Vorlage '{name}' löschen?") \
                == QMessageBox.Yes:
            v = _load(_S.KASSE_PATH, "bondruck_vorlagen", {})
            v.pop(name, None)
            _save(_S.KASSE_PATH, "bondruck_vorlagen", v)
            self._refresh_vorlagen()

    def _refresh_vorlagen(self):
        cur = self.vorlagen_combo.currentText()
        self.vorlagen_combo.blockSignals(True)
        self.vorlagen_combo.clear()
        self.vorlagen_combo.addItem("")
        self.vorlagen_combo.addItems(
            sorted(_load(_S.KASSE_PATH, "bondruck_vorlagen", {}).keys()))
        idx = self.vorlagen_combo.findText(cur)
        if idx >= 0:
            self.vorlagen_combo.setCurrentIndex(idx)
        self.vorlagen_combo.blockSignals(False)
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._responsive_splitter_anpassen(event.size().width())

    def _responsive_splitter_anpassen(self, breite):
        splitter = getattr(self, "main_splitter", None)
        if splitter is None:
            return
        self._single_preview.update(breite)
        # Nur breite Displays bekommen die eingebettete Vorschau. Auf
        # schmalen Ansichten bleibt die Eingabeseite allein sichtbar;
        # der Benutzer öffnet das originale Vorschau-Widget per Button.
        if self._single_preview._narrow or self._single_preview.dialog is not None:
            return
        if getattr(self, '_preview_layout_width', None) != breite:
            self._preview_layout_width = breite
            preview_width = max(140, min(320, int(breite * .29)))
            splitter.setSizes([max(1, breite - preview_width), preview_width])

    def eventFilter(self, watched, event):
        from shiboken6 import isValid
        scroll = getattr(self, 'preview_scroll', None)
        if scroll is not None and isValid(scroll) and watched is scroll.viewport() and event.type() == QEvent.Resize:
            QTimer.singleShot(0, self._preview_anpassen)
        return super().eventFilter(watched, event)

    def _preview_anpassen(self):
        """Druckbild ohne Abschneiden zentriert in der rechten Vorschau halten."""
        from shiboken6 import isValid
        scroll = getattr(self, 'preview_scroll', None)
        preview = getattr(self, 'preview', None)
        if (not isValid(self) or scroll is None or preview is None
                or not isValid(scroll) or not isValid(preview)):
            return
        pm = getattr(self, "_preview_original", None)
        if pm is None or pm.isNull():
            return
        breite = max(70, self.preview_scroll.viewport().width() - 24)
        ziel = min(pm.width(), breite)
        # Native 203-dpi preview must not be blurred by repeated filtering.
        # When the viewport is narrower, SmoothTransformation avoids moire.
        bild = (pm if ziel == pm.width() else
                pm.scaledToWidth(ziel, Qt.SmoothTransformation))
        self.preview.setPixmap(bild)
        self.preview.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.preview.setFixedSize(bild.size())
