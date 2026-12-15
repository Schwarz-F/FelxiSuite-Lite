"""Lieferschein als eigenes Fenster: zu einer Bestellung ODER frei (aus
der Warenwirtschaft). Enthält Lagerort-Auswahl und einen Positions-Editor
wie im Bondruck/Rechnungs-Editor – ohne Rabatt-Button (%-Zeichen).

Erzeugt den Lieferschein (PDF + Bestandsabbuchung am gewählten Lagerort);
bei Bestellverknüpfung zusätzlich den Beleg-Datensatz in der Übersicht.
"""
import uuid
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QFormLayout, QLabel,
                               QLineEdit, QComboBox, QTableWidget,
                               QTableWidgetItem, QHeaderView, QPushButton,
                               QHBoxLayout, QMessageBox, QFileDialog,
                               QCompleter, QPlainTextEdit, QWidget)

from core.storage import save_belege, next_lieferscheinnr, load_kunden
from services.word_export import docx_fuer_record
from ui.sizing import fit_to_screen
from ui.positions_table import EditablePositionsTable
from core.positionen_bearbeitung import position_aendern

PAKETDIENSTE = ["DHL", "DPD", "Hermes", "UPS", "GLS", "FedEx", "Spedition",
                "Selbstabholung", "Sonstige"]


def lieferschein_pdf_ueber_docx(app, path, firma, empf, nummer, datum,
                                items, vermerk):
    """Lieferschein-PDF über die zentrale DOCX-Kette erzeugen: Der
    Beleg-Record wird gebaut, der Dispatcher wählt Word-Vorlage bzw.
    das Lieferschein-Layout (Design & Vorlagen wirken mit), die
    Konvertierung nach PDF läuft über Word/LibreOffice. Scheitert die
    Konvertierung, wird RuntimeError geworfen (Aufrufer entscheidet
    über Fallback)."""
    import os as _os
    rec = {"typ": "Lieferschein", "rechnungsnummer": nummer,
           "datum": datum, "empfaenger": empf, "items": items,
           "footer_notes": vermerk, "bemerkung": vermerk,
           "zahlung": None}
    docx = path[:-5] + ".docx" if path.lower().endswith(".pdf") \
        else path + ".docx"
    docx_fuer_record(app, rec, docx, firma_override=firma)
    try:
        from services.docx2pdf import konvertiere
        if konvertiere(docx, path):
            return path
    except Exception:
        pass
    finally:
        try:
            _os.remove(docx)
        except OSError:
            pass
    raise RuntimeError(
        "Keine PDF-Konvertierung verfügbar (Word/LibreOffice fehlt "
        "oder Word-Verbindung defekt — im Tab 'Dokumente' reparierbar).")


class LieferungDialog(QDialog, EditablePositionsTable):
    """Lieferschein-Fenster.

    bestellung=None -> freier Lieferschein (Empfänger frei erfassbar
    oder als Kunde wählbar). Im freien Fall lässt sich über
    'aus Bestellung...' nachträglich ein Auftrag zuordnen: Der
    Empfänger wird automatisch aus der Bestellung übernommen, die
    Kunden-Felder werden ausgegraut und der erzeugte Lieferschein
    erhält dieselbe Auftragsverknüpfung wie ein über die Übersicht
    gestarteter.
    """

    def exec(self):
        from ui.browser_shell import browser_exec
        embedded = browser_exec(self)
        return super().exec() if embedded is None else embedded

    def __init__(self, app, bestellung=None, parent=None):
        super().__init__(parent)
        self.app = app
        self.best = bestellung
        self.created_record = None
        self.created_wawi_ls = None
        frei = bestellung is None
        self.setWindowTitle("Lieferschein erstellen" if frei
                            else f"Lieferung zu Bestellung "
                                 f"{bestellung.get('rechnungsnummer', '')}")
        self.setModal(True)
        fit_to_screen(self, 960, 760, min_w=600, min_h=480)
        lay = QVBoxLayout(self)

        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setVerticalSpacing(8)
        self.dienst = QComboBox(); self.dienst.addItems(PAKETDIENSTE)
        self.e_tracking = QLineEdit()
        self.e_tracking.setPlaceholderText("Sendungsnummer / Tracking-ID")
        self.e_versanddatum = QLineEdit(datetime.now().strftime("%d.%m.%Y"))
        self.e_hinweis = QLineEdit()
        # Bestellungs-Zuordnung: per Konstruktor (Lieferung zu Bestellung)
        # oder nachträglich über die Bestellungs-Auswahl im Dialog.
        self._best_wahl = bestellung
        # Lagerort: wo abgebucht wird (frei wählbar)
        from warenwirtschaft import load_lagerorte
        self.e_lagerort = QComboBox()
        for o in load_lagerorte():
            self.e_lagerort.addItem(o["name"], o["id"])
        # Empfänger: bestehenden Kunden wählbar (Dropdown mit Tipp-
        #_filter wie im Beleg-Editor) ODER freien Namen erfassen.
        self.e_empfaenger = QComboBox()
        self.e_empfaenger.setEditable(True)
        self.e_empfaenger.setInsertPolicy(QComboBox.NoInsert)
        self.e_empfaenger.addItem("")
        self.e_empfaenger.addItems([k.get("name", "")
                                    for k in load_kunden()])
        comp = QCompleter(self.e_empfaenger.model(), self)
        comp.setCaseSensitivity(Qt.CaseInsensitive)
        comp.setFilterMode(Qt.MatchContains)
        self.e_empfaenger.setCompleter(comp)
        comp.activated.connect(self._kunde_laden)
        self.e_empfaenger.activated.connect(
            lambda _i: self._kunde_laden(self.e_empfaenger.currentText()))
        # Kein Dropdown-Pfeil (Eingabe + Completer genügen, wie im
        # Beleg-Editor)
        self.e_empfaenger.setStyleSheet(
            "QComboBox::drop-down { border: none; width: 0px; }"
            "QComboBox::down-arrow { image: none; }")
        emp_row = QHBoxLayout()
        emp_row.addWidget(self.e_empfaenger, 1)
        self.b_kunde = QPushButton("auswählen...")
        self.b_kunde.setProperty("class", "secondary")
        self.b_kunde.setToolTip("Kunde aus der Kundenliste suchen "
                                "(Name, Kundennr, E-Mail)")
        self.b_kunde.clicked.connect(self._kunde_waehlen)
        emp_row.addWidget(self.b_kunde)
        kunde_container = QWidget()
        kunde_container.setLayout(emp_row)
        form.addRow("Empfänger:", kunde_container)
        # Kundennr (Anzeige; wird bei Kunden-/Bestellungswahl gefüllt)
        self.e_kundennr = QLineEdit()
        self.e_kundennr.setPlaceholderText("wird bei Kundenwahl übernommen")
        self.e_kundennr.setReadOnly(True)
        form.addRow("Kundennr.:", self.e_kundennr)
        # Adresse mehrzeilig (Straße, PLZ Ort, Land, ...): Höhe aus der
        # Zeilenhöhe der Schrift ableiten (4 Zeilen sichtbar) - ein fester
        # Kleinwert schneidet bei den Placeholder-Zeilen die letzte Zeile
        # ab (User-Meldung 'Adresse leicht abgeschnitten').
        self.e_adresse = QPlainTextEdit()
        self.e_adresse.setPlaceholderText(
            "Straße und Hausnummer\nPLZ Ort\nLand (optional)")
        _fm = self.e_adresse.fontMetrics()
        self.e_adresse.setFixedHeight(max(72, _fm.lineSpacing() * 4 + 12))
        form.addRow("Adresse:", self.e_adresse)
        self._empf_email = QLineEdit()
        self._empf_email.setPlaceholderText("optional – Kontakt für Rückfragen")
        form.addRow("E-Mail:", self._empf_email)
        # Bestellungs-Auswahl (freier Lieferschein): Der Lieferschein
        # lässt sich nachträglich einem Auftrag zuordnen - der Kunde
        # wird automatisch übernommen und die Kundenfelder werden
        # gesperrt, solange eine Bestellung gewählt ist.
        self.b_bestellung = QPushButton("aus Bestellung...")
        self.b_bestellung.setProperty("class", "secondary")
        self.b_bestellung.setToolTip(
            "Bestellung (Auftrag) wählen: Der Empfänger wird automatisch "
            "übernommen und der Lieferschein der Bestellung zugeordnet")
        self.b_bestellung.clicked.connect(self._bestellung_waehlen)
        self.b_bestellung_loschen = QPushButton("×")
        self.b_bestellung_loschen.setProperty("class", "ghost")
        self.b_bestellung_loschen.setFixedWidth(32)
        self.b_bestellung_loschen.setToolTip(
            "Bestellungs-Zuordnung entfernen")
        self.b_bestellung_loschen.clicked.connect(
            self._bestellung_entfernen)
        self.lbl_bestellung = QLabel("")
        self.lbl_bestellung.setStyleSheet(
            "color:#8a8a8a; font-size:11px;")
        best_row = QHBoxLayout()
        best_row.addWidget(self.b_bestellung)
        best_row.addWidget(self.b_bestellung_loschen)
        best_row.addWidget(self.lbl_bestellung, 1)
        best_container = QWidget()
        best_container.setLayout(best_row)
        form.addRow("Bestellung:", best_container)
        self.b_bestellung_loschen.setVisible(False)
        form.addRow("Paketdienstleister:", self.dienst)
        form.addRow("Tracking-Nr.:", self.e_tracking)
        form.addRow("Versanddatum:", self.e_versanddatum)
        form.addRow("Lagerort:", self.e_lagerort)
        form.addRow("Hinweis:", self.e_hinweis)
        from ui.responsive_forms import form_scroll
        form_host = QWidget()
        form_host.setLayout(form)
        self.form_scroll = form_scroll(form_host)
        lay.addWidget(self.form_scroll, 3)

        if not frei:
            # Werte aus der Bestellung vorbelegen (Kundenfelder gesperrt)
            empf = bestellung.get("empfaenger") or {}
            if empf.get("name"):
                self.e_empfaenger.setEditText(empf["name"])
            zeilen = [l for l in (empf.get("adresse_zeilen") or [])
                      if str(l).strip()]
            if zeilen:
                self.e_adresse.setPlainText("\n".join(zeilen))
            if empf.get("kundennr"):
                self.e_kundennr.setText(empf["kundennr"])
            if empf.get("email"):
                self._empf_email.setText(empf["email"])
            # Kundenfelder sperren (Empfänger kommt aus der Bestellung)
            self._kundenfelder_gesperrt(True,
                                        bestelltext="aus Bestellung")
            self.lbl_bestellung.setText(
                f"zugeordnet: {bestellung.get('rechnungsnummer', '')}")

        lay.addWidget(QLabel("Positionen (Menge anpassbar für "
                             "Teillieferungen):"))
        vp = QHBoxLayout()
        tools = QVBoxLayout()

        def _tool(text, tip, slot, cls="secondary"):
            b = QPushButton(text)
            if cls:
                b.setProperty("class", cls)
            b.setFixedWidth(40)
            b.setMinimumHeight(28)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            tools.addWidget(b)
            return b

        _tool("+", "Artikel hinzufügen...", self._add_item_dialog, cls=None)
        _tool("−", "Markierte Position entfernen", self._remove_item)
        _tool("▲", "Position nach oben", lambda: self._move_item(-1))
        _tool("▼", "Position nach unten", lambda: self._move_item(1))
        _tool("⛶", "Großer Positions-Editor (Excel-Import/Export, ...)",
              self._positions_editor)
        tools.addStretch()
        vp.addLayout(tools)

        vtab = QVBoxLayout()
        # Eigene 4-Spalten-Tabelle des Lieferschein-Dialogs (das Mixin
        # erwartet 6 Spalten - Rendering/Editierung wird unten
        # überschrieben, u. a. für die Offen-Spalte).
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(
            ["Artikel", "Menge", "Verfügbar", "Offen"])
        self.table.setColumnHidden(3, True)   # erst bei Bestell-Zuordnung
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.Stretch)
        self.table.setMinimumHeight(180)
        # Positionseditor wie im Bondruck: alle Felder inline editierbar,
        # aber OHNE %-Rabatt-Button
        self._pos_setup_table(mit_rabatt=False)
        vtab.addWidget(self.table, 1)
        self.lbl_summe = QLabel("0 Positionen")
        vtab.addWidget(self.lbl_summe)
        vp.addLayout(vtab, 1)
        lay.addLayout(vp, 1)

        self.items = []
        if not frei:
            # Bestellpositionen als Startbefüllung (ohne Rabattzeilen)
            # - als OFFENE Restmengen (bestellt minus bereits geliefert;
            # komplett gelieferte Positionen entfallen).
            for it in bestellung.get("items", []):
                if it.get("preis", 0) < 0:
                    continue
                self.items.append({"name": it["name"],
                                   "beschreibung": "",
                                   "menge": it.get("menge", 1),
                                   "preis": it.get("preis", 0),
                                   "mwst": it.get("mwst", 0)})
            self._restmengen_vorbelegen()
            self._pos_refresh()

        brow = QHBoxLayout()
        b_cancel = QPushButton("Abbrechen")
        b_cancel.setProperty("class", "secondary")
        b_cancel.clicked.connect(self.reject)
        b_ok = QPushButton("Lieferschein erstellen (PDF + Bestand abbuchen)")
        b_ok.setMinimumHeight(40)
        b_ok.clicked.connect(self._anlegen)
        brow.addWidget(b_cancel)
        brow.addStretch()
        brow.addWidget(b_ok)
        lay.addLayout(brow)

        self.e_lagerort.currentIndexChanged.connect(self._verfuegbar)
        self._verfuegbar()

        # Endgröße aus dem echten Layout-Bedarf: Nach den neuen Zeilen
        # (Kundennr, Bestellung) reichte die starre Wunschgröße nicht
        # mehr - QFormLayout hat die Zeilen gequetscht (Buttons
        # abgeschnitten, Felder überlappt). sizeHint/Hint messen hier
        # ALLES; das Minimum garantiert Lesbarkeit, das Maximum bleibt
        # an die Arbeitsfläche geklemmt.
        self.layout().activate()
        _hint = self.sizeHint()
        _min = self.layout().totalMinimumSize()
        fit_to_screen(self,
                      max(720, _hint.width()),
                      max(700, _hint.height(), _min.height()),
                      min_w=640, min_h=min(_min.height(), 700))

    # ------------------------------------------------ Kunde
    def _kundenfelder_gesperrt(self, gesperrt, bestelltext=""):
        """Kunden-Felder bei Bestellungs-Zuordnung ausgrauen - der
        Empfänger kommt dann aus der Bestellung."""
        for w in (self.e_empfaenger, self.e_adresse, self._empf_email):
            w.setEnabled(not gesperrt)
        self.b_kunde.setVisible(not gesperrt)
        self.b_bestellung_loschen.setVisible(gesperrt)
        self.lbl_bestellung.setText(bestelltext)

    def _bestellung_waehlen(self):
        """Bestellung (Auftrag) wählen: Empfänger automatisch übernehmen
        und den Lieferschein dieser Bestellung zuordnen."""
        from ui.auswahl_dialoge import AuftragAuswahlDialog
        dlg = AuftragAuswahlDialog(self.app, self)
        if dlg.exec() != QDialog.Accepted or not dlg.selected:
            return
        self._bestellung_zuordnen(dlg.selected)

    def _bestellung_zuordnen(self, bestellung):
        """Gewählte Bestellung übernehmen: interner Zustand + Empfänger
        (Name, Adresse, Kundennr, E-Mail) + Kundenfelder ausgrauen."""
        bestellung = bestellung or None
        if bestellung is None:
            return
        self._best_wahl = bestellung
        empf = bestellung.get("empfaenger") or {}
        self.e_empfaenger.setEditText(empf.get("name", ""))
        zeilen = [l for l in (empf.get("adresse_zeilen") or [])
                  if str(l).strip()]
        self.e_adresse.setPlainText("\n".join(zeilen))
        self.e_kundennr.setText(str(empf.get("kundennr", "") or ""))
        self._empf_email.setText(str(empf.get("email", "") or ""))
        nr = bestellung.get("rechnungsnummer", "")
        self.setWindowTitle(f"Lieferung zu Bestellung {nr}".strip())
        self._kundenfelder_gesperrt(True, bestelltext=f"zugeordnet: {nr}")
        # Positionen auf die offenen Restmengen setzen (Teillieferungen
        # berücksichtigt); manuelle Positionen bleiben erhalten.
        self._restmengen_vorbelegen()
        self._pos_refresh()

    def _bestellung_entfernen(self):
        """Zuordnung lösen: Kundenfelder wieder freigeben, Offen-Spalte
        ausblenden (Positionen bleiben unverändert stehen)."""
        self._best_wahl = None
        self.setWindowTitle("Lieferschein erstellen")
        self._kundenfelder_gesperrt(False)
        self._pos_refresh()

    def _kunde_laden(self, name=None):
        """Kunde zum gewählten/übergebenen Namen suchen und Name, Adresse
        und E-Mail übernehmen (leere Felder im Kundendatensatz
        überschreiben bestehende Eingaben nicht)."""
        name = (name if name is not None
                else self.e_empfaenger.currentText()).strip()
        if not name:
            self.e_kundennr.clear()
            return
        kunde = next((k for k in load_kunden()
                      if k.get("name", "").lower() == name.lower()), None)
        if not kunde:
            self.e_kundennr.clear()   # Freitext-Empfänger ohne Datensatz
            return
        self.e_kundennr.setText(str(kunde.get("kundennr", "") or ""))
        zeilen = [l for l in (kunde.get("adresse_zeilen") or [])
                  if str(l).strip()]
        if not zeilen:
            zeilen = [z for z in (
                kunde.get("strasse", "").strip(),
                " ".join(x for x in (kunde.get("plz", "").strip(),
                                     kunde.get("ort", "").strip()) if x))
                if z]
        if zeilen:
            self.e_adresse.setPlainText("\n".join(zeilen))
        if kunde.get("email") and not self._empf_email.text().strip():
            self._empf_email.setText(kunde["email"])

    def _kunde_waehlen(self):
        """Kunde über den Auswahl-Dialog suchen (Name, Kundennr, E-Mail)."""
        from ui.auswahl_dialoge import KundenAuswahlDialog
        dlg = KundenAuswahlDialog(self)
        if dlg.exec() == QDialog.Accepted and dlg.selected:
            k = dlg.selected
            self.e_empfaenger.setEditText(k.get("name", ""))
            self._kunde_laden(k.get("name", ""))

    # ------------------------------------------------ Mixin-Anbindung
    def _pos_refresh(self):
        self._pos_render_table()
        self.lbl_summe.setText(f"{len(self.items)} Positionen")
        self._verfuegbar()

    def _pos_render_table(self):
        """Tabelle im Dialog-Spaltenlayout füllen: Artikel | Menge |
        Verfügbar | Offen. (Bewusst NICHT das 6-Spalten-Layout des
        Mixins - dessen Renderer würde 'Bemerkung' in die Menge-Spalte
        schreiben und Summen/Preis in nicht existierende Spalten.)

        'Offen' zeigt je Position die Restmenge gegen die zugeordnete
        Bestellung ('x von y' bzw. 'x von y (z gel.)'); ohne Zuordnung
        oder für manuelle Positionen '-'. Die Spalte ist ausgeblendet,
        solange keine Bestellung zugeordnet ist.
        """
        self._pos_updating = True
        try:
            self.table.setRowCount(0)
            quelle = self.best or self._best_wahl
            bestellnr = ((quelle.get("rechnungsnummer") or "").strip()
                         if quelle else "")
            bestellt = self._bestell_mengen(quelle) if quelle else {}
            geliefert = self._geliefert_pro_name(bestellnr) \
                if bestellnr else {}
            self.table.setColumnHidden(3, not bestellt)
            for it in self.items:
                r = self.table.rowCount()
                self.table.insertRow(r)
                self.table.setItem(r, 0, QTableWidgetItem(
                    it.get("name", "")))
                c_m = QTableWidgetItem(f"{it.get('menge', 0):g}")
                c_m.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(r, 1, c_m)
                name = (it.get("name") or "").strip().lower()
                if name in bestellt:
                    best, gel = bestellt[name], geliefert.get(name, 0.0)
                    offen = max(best - gel, 0.0)
                    txt = f"{offen:g} von {best:g}"
                    if gel > 1e-9:
                        txt += f" ({gel:g} gel.)"
                    c_o = QTableWidgetItem(txt)
                    c_o.setToolTip(f"Bestellt: {best:g} · Geliefert: "
                                   f"{gel:g} · Offen: {offen:g}")
                else:
                    c_o = QTableWidgetItem("–")
                c_o.setFlags(c_o.flags() & ~Qt.ItemIsEditable)
                c_o.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(r, 3, c_o)
            # 'Verfügbar' (Spalte 2) füllt _verfuegbar direkt danach.
        finally:
            self._pos_updating = False

    def _pos_cell_changed(self, item):
        """Das abweichende Lieferscheinlayout hat nur Name und Menge."""
        if getattr(self, "_pos_updating", False):
            return
        zeile, spalte = item.row(), item.column()
        if not 0 <= zeile < len(self.items):
            return
        feld = {0: "name", 1: "menge"}.get(spalte)
        if feld is None:
            return  # Verfügbar/Offen dürfen nicht bearbeitet werden.
        position_aendern(self.items[zeile], feld, item.text())
        self._pos_refresh()

    def _verfuegbar(self):
        """Spalte 'Verfügbar' je Position am gewählten Lagerort."""
        try:
            from warenwirtschaft import artikel_an_ort, load_artikel
        except ImportError:
            return
        loc = self.e_lagerort.currentData()
        stamm = load_artikel()
        self.table.setUpdatesEnabled(False)
        for r in range(min(self.table.rowCount(), len(self.items))):
            art = next((a for a in stamm
                        if a.get("name", "").lower()
                        == self.items[r]["name"].lower()), None)
            vorh = artikel_an_ort(art, loc) if art else None
            c = QTableWidgetItem("∞" if vorh is None else f"{vorh:g}")
            c.setFlags(c.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(r, 2, c)
        self.table.setUpdatesEnabled(True)

    # ------------------------------------------------ Anlegen
    def _geliefert_pro_name(self, bestellnr):
        """Bereits gelieferte Mengen je Positionsname (normalisiert) für
        ALLE Lieferscheine mit der gegebenen Bestellnummer - Teilliefe-
        rungen kumuliert."""
        geliefert = {}
        if not bestellnr:
            return geliefert
        try:
            from warenwirtschaft import load_lieferscheine
            for ls in load_lieferscheine():
                if (ls.get("bestellnr") or "").strip() != bestellnr:
                    continue
                for it in ls.get("items", []):
                    name = (it.get("name") or "").strip().lower()
                    geliefert[name] = (geliefert.get(name, 0.0)
                                       + (it.get("menge", 0) or 0))
        except Exception:
            pass        # Register nicht lesbar -> als 'nichts geliefert'
        return geliefert

    def _bestell_mengen(self, quelle):
        """Bestellte Mengen je Positionsname (normalisiert, ohne
        Rabattzeilen)."""
        bestellt = {}
        for it in (quelle or {}).get("items", []):
            name = (it.get("name") or "").strip().lower()
            if not name or it.get("preis", 0) < 0:
                continue
            bestellt[name] = (bestellt.get(name, 0.0)
                              + (it.get("menge", 0) or 0))
        return bestellt

    def _offene_mengen(self):
        """Offene Restmengen der zugeordneten Bestellung als Liste
        [{name, menge, preis, mwst}] - bestellt minus bereits geliefert,
        ohne komplett gelieferte Positionen. Ohne Zuordnung: leer.
        """
        quelle = self.best or self._best_wahl
        if quelle is None:
            return []
        bestellnr = (quelle.get("rechnungsnummer") or "").strip()
        bestellt = self._bestell_mengen(quelle)
        if not bestellt:
            return []
        geliefert = self._geliefert_pro_name(bestellnr)
        offen = []
        for it in quelle.get("items", []):
            if it.get("preis", 0) < 0:
                continue
            name = (it.get("name") or "").strip().lower()
            if name not in bestellt:
                continue        # Rabattzeile o. ä.
            rest = bestellt[name] - geliefert.get(name, 0.0)
            if rest <= 1e-9:
                continue        # komplett geliefert
            offen.append({"name": it.get("name", ""),
                          "beschreibung": "",
                          "menge": rest,
                          "preis": it.get("preis", 0),
                          "mwst": it.get("mwst", 0)})
        return offen

    def _restmengen_vorbelegen(self):
        """Positionsliste auf die offenen Restmengen der zugeordneten
        Bestellung setzen. Manuell hinzugefügte Positionen, die nicht
        zur Bestellung gehören, bleiben erhalten (kein Wipe); die
        Bestellpositionen werden auf ihre offene Menge geklemmt und
        entfallen, wenn sie komplett geliefert sind.
        """
        quelle = self.best or self._best_wahl
        if quelle is None:
            return          # freier Lieferschein -> nichts tun
        bestellnamen = self._bestell_mengen(quelle)
        if not bestellnamen:
            return          # Bestellung ohne Positionen -> nichts tun
        offen = {((o.get("name") or "").strip().lower()): o
                 for o in self._offene_mengen()}
        neue = []
        for it in self.items:
            name = (it.get("name") or "").strip().lower()
            if name not in bestellnamen:
                neue.append(it)          # manuelle Position bleibt
                continue
            o = offen.pop(name, None)
            if o is not None:            # Restmenge als Vorschlag
                neue.append({**o, "mwst": it.get("mwst", o["mwst"])})
            # sonst: komplett geliefert -> entfällt
        vorhanden = {(x.get("name") or "").strip().lower() for x in neue}
        for name, o in offen.items():    # fehlende Bestellpositionen
            if name not in vorhanden:
                neue.append(o)
        self.items = neue

    def _restmengen_pruefen(self, items):
        """Mengen gegen die zugeordnete Bestellung prüfen.

        Liefert Meldungen für Positionen, deren gelieferte Menge die
        offene Menge übersteigt (bestellt minus bereits geliefert aus
        ALLEN Lieferscheinen mit derselben Bestellnummer - Teilliefe-
        rungen zählen also mit). Leer = alles im Rahmen.
        """
        quelle = self.best or self._best_wahl
        if quelle is None:
            return []
        bestellnr = (quelle.get("rechnungsnummer") or "").strip()
        if not bestellnr:
            return []
        bestellt = self._bestell_mengen(quelle)
        if not bestellt:
            return []
        geliefert = self._geliefert_pro_name(bestellnr)
        meldungen = []
        for it in items:
            name = (it.get("name") or "").strip().lower()
            if name not in bestellt:
                continue
            menge = it.get("menge", 0) or 0
            offen = bestellt[name] - geliefert.get(name, 0.0)
            if menge > offen + 1e-9:
                meldungen.append(
                    f"• {it['name']}: {menge:g} geliefert, aber nur "
                    f"{max(offen, 0):g} offen (bestellt "
                    f"{bestellt[name]:g}, bereits geliefert "
                    f"{geliefert[name]:g})")
        return meldungen

    def _identischen_lieferschein_pruefen(self, items):
        """Lieferschein der zugeordneten Bestellung mit IDENTISCHEN
        Positionen (gleiche Namen-und-Mengen-Multimenge, gleiche
        Reihenfolge egal) suchen. Rückgabe: der bereits vorhandene
        Lieferschein-Datensatz oder None. Ohne Zuordnung: None.
        """
        quelle = self.best or self._best_wahl
        if quelle is None:
            return None
        bestellnr = (quelle.get("rechnungsnummer") or "").strip()
        if not bestellnr:
            return None
        if not items:
            return None

        def _signatur(positionen):
            """Multimenge (Name_norm, Menge) sortiert - Positionen mit
            Menge 0 fallen weg (werden ohnehin nicht gebucht)."""
            tupel = [((it.get("name") or "").strip().lower(),
                      round(it.get("menge", 0) or 0, 4))
                     for it in positionen
                     if (it.get("menge", 0) or 0) > 1e-9]
            return sorted(tupel)

        ziel = _signatur(items)
        try:
            from warenwirtschaft import load_lieferscheine
            for ls in load_lieferscheine():
                if (ls.get("bestellnr") or "").strip() != bestellnr:
                    continue
                if _signatur(ls.get("items", [])) == ziel:
                    return ls
        except Exception:
            pass        # Register nicht lesbar -> keine Dopplungs-Warnung
        return None

    @staticmethod
    def _lieferschein_ueber_docx(app, path, firma, empf, nummer, datum,
                                 items, vermerk):
        return lieferschein_pdf_ueber_docx(app, path, firma, empf, nummer,
                                           datum, items, vermerk)

    def _anlegen(self):
        items = [dict(it) for it in self.items if it.get("menge", 0) > 0]
        if not items:
            return QMessageBox.information(self, "Lieferschein",
                                           "Keine Positionen gewählt.")
        from warenwirtschaft import (artikel_an_ort, load_artikel,
                                     save_artikel, journal_eintrag,
                                     load_lieferscheine, save_lieferscheine,
                                     build_lieferschein_pdf, hauptlager_id)
        loc_id = self.e_lagerort.currentData()
        loc_name = self.e_lagerort.currentText()
        stamm = load_artikel()
        # Bestand am gewählten Lagerort prüfen
        for it in items:
            art = next((a for a in stamm
                        if a.get("name", "").lower()
                        == it["name"].lower()), None)
            vorh = artikel_an_ort(art, loc_id) if art else None
            if vorh is not None and vorh + 1e-9 < it.get("menge", 0):
                return QMessageBox.warning(
                    self, "Lager",
                    f"Nur {vorh:g} von '{it['name']}' am Lagerort "
                    f"'{loc_name}'.")
        # Restmengen-Prüfung gegen die zugeordnete Bestellung:
        # Überschießende Mengen nur mit Bestätigung liefern (vor
        # Nummernvergabe/Dateidialog - Abbruch hinterlässt nichts).
        ueberschuss = self._restmengen_pruefen(items)
        if ueberschuss:
            antwort = QMessageBox.question(
                self, "Menge über Bestellung",
                "Die Lieferung übersteigt die offene Menge der "
                "zugeordneten Bestellung:\n\n"
                + "\n".join(ueberschuss)
                + "\n\nTrotzdem liefern?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if antwort != QMessageBox.Yes:
                return
        # Doppel-Lieferungsschutz: Für dieselbe Bestellung existiert
        # bereits ein Lieferschein mit identischen Positionen (Name +
        # Menge) - sehr likely ein Doppelklick/Refresh-Duplikat.
        duplikat = self._identischen_lieferschein_pruefen(items)
        if duplikat:
            antwort = QMessageBox.question(
                self, "Möglicher Doppel-Lieferschein",
                f"Für die Bestellung {duplikat.get('bestellnr', '')} "
                f"existiert bereits Lieferschein "
                f"{duplikat.get('nummer', '')} mit identischen "
                f"Positionen ({duplikat.get('datum', '')}).\n\n"
                "Trotzdem einen weiteren Lieferschein erstellen?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if antwort != QMessageBox.Yes:
                return
        nummer = next_lieferscheinnr()
        empf = {"name": self.e_empfaenger.currentText().strip(),
                "adresse_zeilen": [l.strip() for l in
                                   self.e_adresse.toPlainText().splitlines()
                                   if l.strip()]}
        # Kundendaten (E-Mail/Kundennr) aus dem Datensatz mitliefern,
        # wenn der Empfänger einem bekannten Kunden entspricht.
        if empf["name"]:
            kunde = next((k for k in load_kunden()
                          if k.get("name", "").lower()
                          == empf["name"].lower()), None)
            if kunde:
                if kunde.get("email"):
                    empf["email"] = kunde["email"]
                if kunde.get("kundennr"):
                    empf["kundennr"] = kunde["kundennr"]
        elif self._empf_email.text().strip():
            empf["email"] = self._empf_email.text().strip()
        if self.best is not None and not empf["name"]:
            bempf = self.best.get("empfaenger") or {}
            empf = {"name": bempf.get("name", ""),
                    "adresse_zeilen": bempf.get("adresse_zeilen", [])}
        if self._best_wahl is not None and not empf["name"]:
            bempf = self._best_wahl.get("empfaenger") or {}
            empf = {"name": bempf.get("name", ""),
                    "adresse_zeilen": bempf.get("adresse_zeilen", [])}
        vermerk = self.e_hinweis.text().strip()
        path, _ = QFileDialog.getSaveFileName(
            self, "Lieferschein speichern", f"{nummer}.pdf", "PDF (*.pdf)")
        if not path:
            return
        firma = None
        for quelle in (self.best, self._best_wahl):
            if quelle is not None:
                snap = quelle.get("firma_snapshot") or {}
                if snap:
                    firma = snap
                    break
        try:
            # Lieferschein über DIESELBE DOCX-Kette wie alle Belege:
            # Vorlagen-/Layout-Änderungen (Design & Vorlagen, Word-
            # Version des Belegs) wirken damit auch hier.
            lieferschein_pdf_ueber_docx(
                self.app, path,
                firma or self.app.get_company_data(), empf, nummer,
                datetime.now().strftime("%d.%m.%Y"), items, vermerk)
        except Exception as exc:
            # Fallback: nativer Lieferschein-Builder (ohne DOCX-Kette)
            try:
                from warenwirtschaft import build_lieferschein_pdf
                build_lieferschein_pdf(
                    path, firma or self.app.get_company_data(), empf,
                    nummer, datetime.now().strftime("%d.%m.%Y"), items,
                    vermerk)
            except Exception as exc2:
                return QMessageBox.critical(
                    self, "Fehler",
                    f"DOCX-Kette: {exc}\n\nFallback: {exc2}")

        # Bestand am gewählten Lagerort abbuchen + Journal
        for it in items:
            art = next((a for a in stamm
                        if a.get("name", "").lower()
                        == it["name"].lower()), None)
            if art and art.get("bestand") is not None:
                bo = art.get("bestand_orte")
                if not isinstance(bo, dict):
                    bo = {hauptlager_id(): art.get("bestand", 0) or 0}
                bo[loc_id] = max(0.0, (bo.get(loc_id, 0) or 0)
                                 - it.get("menge", 0))
                art["bestand_orte"] = bo
                art["bestand"] = round(sum(bo.values()), 4)
            journal_eintrag("Lieferschein", it["name"], -it.get("menge", 0),
                            -it.get("menge", 0)
                            * (art.get("ek_preis", 0) if art else 0),
                            f"{nummer} an {empf['name']}",
                            lagerort=loc_name)
        save_artikel(stamm)

        # Wawi-Lieferschein-Register (auch für freie Lieferscheine)
        ls = load_lieferscheine()
        ls.append({"id": uuid.uuid4().hex, "nummer": nummer,
                   "datum": datetime.now().strftime("%d.%m.%Y %H:%M"),
                   "empfaenger": empf, "items": items,
                   "vermerk": vermerk, "lagerort": loc_name,
                   "status": "ausgestellt",
                   "bestellnr": (self.best or self._best_wahl
                                 or {}).get("rechnungsnummer", ""),
                   "pdf_pfad": path})
        save_lieferscheine(ls)
        self.created_wawi_ls = nummer

        quelle = self.best or self._best_wahl
        if quelle is not None:
            # Beleg-Lieferschein (Auftragsverknüpfung) zusätzlich erzeugen
            # - auch bei freiem Lieferschein mit nachträglicher
            # Bestellungs-Zuordnung.
            from app import company_data_to_storage
            lieferung = {"dienstleister": self.dienst.currentText(),
                         "tracking_nr": self.e_tracking.text().strip(),
                         "versanddatum": self.e_versanddatum.text().strip(),
                         "hinweis": vermerk}
            rec = {"id": uuid.uuid4().hex, "rechnungsnummer": nummer,
                   "typ": "Lieferschein",
                   "firma_snapshot": company_data_to_storage(
                       self.app.get_company_data()),
                   "empfaenger": dict(quelle.get("empfaenger") or {}),
                   "items": items,
                   "footer_notes": vermerk,
                   "datum": datetime.now().strftime("%d.%m.%Y"),
                   "uhrzeit": datetime.now().strftime("%H:%M:%S"),
                   "faellig": None, "gesamtbetrag": 0.0,
                   "bezahlter_betrag": 0.0,
                   "status": "ausgestellt", "mahnstufe": 0, "mahnungen": [],
                   "pdf_pfad": None, "zahlung": None,
                   "bestellnr": quelle.get("rechnungsnummer"),
                   "lieferung": lieferung}
            self.app.belege_records.append(rec)
            save_belege(self.app.belege_records)
            self.app.bestellung_log(
                quelle.get("rechnungsnummer"),
                f"Lieferung angelegt: {lieferung['dienstleister']} "
                f"{lieferung['tracking_nr']} -> Lieferschein {nummer}")
            self.created_record = rec

        self.app.refresh_belege_view()
        self.accept()
