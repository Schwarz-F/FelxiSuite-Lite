"""Haupttab 'Übersicht' – zentrale Dokumentenverwaltung.

- 'Neuer Auftrag' und 'Neues Dokument' öffnen den DokumentEditor;
  Auftrag wird automatisch zugeordnet, wenn zuvor eine Bestellung oder
  eines ihrer Dokumente markiert war (keine Rückfrage mehr)
- Dokumenttypen kommen aus der Registry (core/doktypen.py) und sind
  ohne Codeänderung erweiterbar
- Aufklapp-Zustand des Baums bleibt bei Refresh erhalten
- 'Rechnung'-Dropdown: Als bezahlt / Teilzahlung / Ausstehend / Mahnung
- 'Bestellung'-Dropdown: Fertig markieren / Dokumente neu generieren /
  Lieferung anlegen (Tracking + Lieferschein)
- Entwürfe werden beim Fertigstellen ERSETZT statt storniert
"""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QComboBox,
                               QToolButton, QMenu, QTreeWidget,
                               QTreeWidgetItem,
                               QAbstractItemView, QMessageBox, QInputDialog,
                               QDialog,
                               QTabBar, QGridLayout, QSizePolicy)

from core.storage import save_belege
from application.beleg_batch_service import BelegBatch
from core.sammelrechnung import rechnungs_kunde, sammelrechnungs_quellen
from core.doktypen import ist_intern
from core.beleg_regeln import ist_eingang
from ui.responsive_tables import dynamische_spalten
from ui.belegbaum_qt_model import BelegBaumView
from tabs.uebersicht_belegaktionen import UebersichtBelegaktionen
# QInputDialog bleibt zusätzlich über dieses Modul exportiert: ältere Aufrufer
# und GUI-Tests setzen seine Methoden hier für Dialogsimulationen außer Kraft.
from tabs.uebersicht_zahlungen import UebersichtZahlungen
from tabs.uebersicht_workflows import UebersichtWorkflows
from tabs.uebersicht_baum_darstellung import (
    UebersichtBaumDarstellung, STATUS_LABELS, STATUS_COLORS,
    ANGEBOTS_STATUS, ANGEBOTS_FARBEN, angebots_status,
)
from tabs.uebersicht_baum_refresh import UebersichtBaumRefresh
from tabs.uebersicht_filter import UebersichtFilter, _status_key
from tabs.uebersicht_auswahl import UebersichtAuswahl
# Kompatibilitäts-Exporte für ältere Tests/Integrationen; eigentliche
# Baum-Implementierung liegt in den spezialisierten Mixins.
from ui.belegbaum_refresh_guard import baum_gebuendelt as _baum_gebuendelt
from ui.belegbaum_signatur import baum_signatur
from ui.belegbaum_update_plan import geaenderte_zeilen
from ui.belegbaum_struktur_plan import struktur_delta
from ui.belegbaum_hierarchie import baum_planen
from ui.belegbaum_auswahl import auswahl_sichern, zeilenschluessel, ausklappschluessel
from PySide6.QtGui import QGuiApplication




class UebersichtTab(UebersichtBelegaktionen, UebersichtZahlungen,
                    UebersichtWorkflows, UebersichtBaumRefresh,
                    UebersichtBaumDarstellung, UebersichtFilter,
                    UebersichtAuswahl, QWidget):
    def __init__(self, app, bereich="finanzen", verankern=True,
                 initial_refresh=True):
        super().__init__()
        self.app = app
        self.bereich = bereich
        outer = QVBoxLayout(self)
        self.ansicht_tabs = QTabBar(self)
        self.ansicht_tabs.addTab("Finanzen")
        self.ansicht_tabs.addTab("Dokumente")
        self.ansicht_tabs.setExpanding(False)
        self.ansicht_tabs.setDrawBase(False)
        self.ansicht_tabs.currentChanged.connect(self.refresh)
        self.ansicht_tabs.hide()

        # ---------------- Aktionsleiste ----------------
        btns = QHBoxLayout()
        b_auftrag = QPushButton("Neuer Auftrag")
        b_auftrag.clicked.connect(self.neue_bestellung)
        btns.addWidget(b_auftrag)
        b_dok = QPushButton("Neues Dokument")
        b_dok.clicked.connect(self.neues_dokument)
        btns.addWidget(b_dok)

        # Bestellung-Dropdown
        self.btn_bestellung_menu = QToolButton()
        self.btn_bestellung_menu.setText("Auftrag")
        self.btn_bestellung_menu.setPopupMode(QToolButton.InstantPopup)
        self.btn_bestellung_menu.setMinimumHeight(32)
        m_b = QMenu(self)
        m_b.addAction("Als Fertig markieren", self.bestellung_fertig)
        m_b.addAction("Dokumente neu generieren",
                      self.bestellung_neu_generieren)
        m_b.addSeparator()
        m_b.addAction("Lieferung anlegen...", self.lieferung_anlegen)
        m_b.addSeparator()
        m_b.addAction("Auftrag abbrechen / stornieren …", self.bestellung_abbrechen)
        m_b.addAction("Auftrag löschen …", self.bestellung_loeschen)
        m_b.addSeparator()
        m_b.addAction("Abonnements abrechnen",
                      lambda: self.app.abonnements_abbuchen())
        m_b.addAction("Kommende Aborechnungen...",
                      self.abor_termine_anzeigen)
        self.btn_bestellung_menu.setMenu(m_b)
        btns.addWidget(self.btn_bestellung_menu)

        # Workflow-Fortschritt: NUR im Ribbon (nicht doppelt hier) —
        # der Ribbon-Button 'Workflow' ruft workflow_fortschritt auf.

        # Rechnung-Dropdown
        self.btn_rechnung = QToolButton()
        self.btn_rechnung.setText("Rechnung")
        self.btn_rechnung.setPopupMode(QToolButton.InstantPopup)
        self.btn_rechnung.setMinimumHeight(32)
        m_r = QMenu(self)
        m_r.addAction("Als bezahlt markieren", self.mark_paid)
        m_r.addAction("Teilzahlung erfassen...", self.mark_partial)
        m_r.addAction("Als ausstehend markieren", self.mark_outstanding)
        m_r.addSeparator()
        self.aktion_mahnung = m_r.addAction("1-Klick Mahnung...", self.create_mahnung)
        self.aktion_mahnung_storno = m_r.addAction("Mahnung stornieren", self.mahnung_stornieren)
        self.aktion_eingangsmahnung = m_r.addAction("Empfangene Mahnung erfassen …", self.eingangsmahnung_erfassen)
        self.btn_rechnung.setMenu(m_r)
        btns.addWidget(self.btn_rechnung)

        b_storno = QPushButton("Stornieren")
        b_storno.setProperty("class", "danger")
        b_storno.clicked.connect(app.storno_beleg)
        b_del = QPushButton("Löschen")
        b_del.setProperty("class", "danger")
        b_del.clicked.connect(self.delete_beleg_entry)
        btns.addWidget(b_storno)
        btns.addWidget(b_del)
        self.b_unternehmen = QPushButton("Beleg verschieben …")
        from ui.ribbon import ICONS
        from ui.shell import ICON_AKZENT, svg_icon
        self.b_unternehmen.setIcon(svg_icon(ICONS["file_move"], ICON_AKZENT["file_move"]))
        self.b_unternehmen.clicked.connect(self.unternehmen_wechseln)
        btns.addWidget(self.b_unternehmen)
        btns.addStretch()

        b_mail = QPushButton("E-Mail")
        b_mail.clicked.connect(self.email_action)
        btns.addWidget(b_mail)
        b_pdf = QPushButton("PDF exportieren")
        b_pdf.clicked.connect(lambda: app.export_record_pdf())
        btns.addWidget(b_pdf)

        # Sammelrechnung: mehrere Rechnungen eines Kunden zusammenführen
        b_sammel = QPushButton("Sammelrechnung …")
        b_sammel.setProperty("class", "secondary")
        b_sammel.setToolTip(
            "Mehrere Rechnungen eines Kunden zu einer Sammelrechnung "
            "zusammenführen")
        b_sammel.clicked.connect(self.sammelrechnung_erstellen)
        btns.addWidget(b_sammel)

        self.btn_drucken = QToolButton()
        self.btn_drucken.setText("Drucken")
        self.btn_drucken.setPopupMode(QToolButton.InstantPopup)
        m_d = QMenu(self)
        m_d.addAction("Dokument drucken", self.drucken_action)
        m_d.addAction("Bon nachdrucken",
                      lambda: app.print_bon_for_record())
        self.btn_drucken.setMenu(m_d)
        btns.addWidget(self.btn_drucken)
        self.aktionsleiste = QWidget()
        self.aktionsleiste.setLayout(btns)
        outer.addWidget(self.aktionsleiste)

        # ---------------- Filterzeile ----------------
        self.filter_grid = QGridLayout()
        self.filter_grid.setContentsMargins(0, 0, 0, 0)
        self.filter_grid.setHorizontalSpacing(10)
        self.filter_grid.setVerticalSpacing(6)
        self.konto_filter = QComboBox()
        self._filteroptionen_aktualisieren()
        self.konto_filter.currentIndexChanged.connect(self.refresh)
        self.firma_combo = QComboBox()
        self.firma_combo.currentIndexChanged.connect(self.refresh)
        self.e_search = QLineEdit()
        self.e_search.setPlaceholderText('Suchen / filtern …')
        # Bei großen Belegbäumen nicht für jeden getippten Buchstaben den
        # gesamten Qt-Modellbaum neu erzeugen. Kleine Bestände bleiben
        # bewusst synchron (z. B. für Tastaturbedienung und bestehende Tests).
        self._such_timer = QTimer(self)
        self._such_timer.setSingleShot(True)
        self._such_timer.setInterval(180)
        self._such_timer.timeout.connect(self.refresh)
        self.e_search.textChanged.connect(self._suche_aktualisieren)
        self.group_combo = QComboBox()
        self.group_combo.addItems(['Keine', 'Empfänger', 'Typ'])
        self.group_combo.currentIndexChanged.connect(self.refresh)
        self.e_status = QComboBox()
        self.e_status.addItems(['Alle', 'Offen', 'Überfällig', 'Bezahlt',
            'Teilweise', 'Zu bezahlen', 'Ausstehend', 'Ausgestellt', 'Entwurf',
            'Storniert', 'Abgebrochen', 'Angebot offen', 'Angebot angenommen', 'Angebot abgelehnt'])
        self.e_status.currentIndexChanged.connect(self.refresh)
        self.lbl_offen = QLabel('')
        font = QFont(); font.setBold(True)
        self.lbl_offen.setFont(font)
        self.lbl_offen.setWordWrap(True)
        self._filter_cells = []
        for title, control in [('Konto', self.konto_filter), ('Unternehmen', self.firma_combo),
                               ('Suche', self.e_search), ('Gruppierung', self.group_combo),
                               ('Status', self.e_status), ('Saldo', self.lbl_offen)]:
            cell = QWidget()
            cell.setMinimumWidth(0)
            cell.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            layout = QVBoxLayout(cell)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(2)
            label = QLabel(title)
            label.setStyleSheet('font-size:12px;color:#bcbcbc;')
            label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            layout.addWidget(label)
            control.setMinimumWidth(0)
            control.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            control.setStyleSheet('font-size:12px;')
            control.setToolTip(title)
            if isinstance(control, QComboBox):
                control.setMinimumContentsLength(6)
                control.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            layout.addWidget(control)
            cell._filter_label = label
            self._filter_cells.append(cell)
        outer.addLayout(self.filter_grid)
        self.lbl_offen.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self._filter_cells[-1].setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self._fit_filters()

        # ---------------- Baum ----------------
        # Die modellbasierte Ansicht ist ab dieser Version der einzige
        # Haupt-Belegbaum. Andere kleine Dialoglisten sind unabhaengig davon.
        # Ribbon und Kontextmenues sprechen ueber BelegBaumView mit
        # eigenstaendigen Datenknoten statt mit QTreeWidgetItem.
        self.tree = BelegBaumView()
        # Direktzugriff fuer "neu angelegten Beleg anzeigen" statt bei jedem
        # Aufruf tausende verschachtelte Qt-Items erneut zu durchlaufen.
        self._knoten_nach_id = {}
        self._beleg_auswahl_index = None
        self._saldo_belege = None
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.setColumnCount(12)
        self.tree.setHeaderLabels(
            ["Nummer", "Typ", "Empfänger/Info", "Unternehmen", "Datum",
             "Uhrzeit", "Fällig", "Gesamtbetrag", "Bezahlt", "Restbetrag",
             "Status", "Frist"])
        self.tree.setAlternatingRowColors(False)
        # Rechtsklick -> Spalten ein-/ausblenden (persistiert)
        try:
            from ui.spalten_wahl import installiere_spaltenwahl
            installiere_spaltenwahl(self.tree, "auftraege.belege")
        except Exception:
            pass
        self._selection_update_timer = QTimer(self)
        self._selection_update_timer.setSingleShot(True)
        self._selection_update_timer.setInterval(40)
        self._selection_update_timer.timeout.connect(self._update_buttons)
        self.tree.itemSelectionChanged.connect(self._schedule_update_buttons)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tree.setSortingEnabled(True)
        # Datum (Spalte 4) absteigend, neueste Dokumente/Aufträge zuerst.
        # QTreeView merkt sich eine später manuell gewählte Sortierung.
        self.tree.sortByColumn(4, Qt.DescendingOrder)
        self.tree.itemDoubleClicked.connect(self._doppelklick)
        # ESC in der Tabelle: Auswahl aufheben (Vorauswahl von
        # Dokument/Auftrag zurücksetzen)
        self.tree.installEventFilter(self)
        # Tastatur: Eingabe öffnet (wie Doppelklick), Entf löscht
        # (mit Bestätigung) - nur wenn der Baum den Fokus hat.
        from ui.context_menu import attach_keyboard_navigation
        attach_keyboard_navigation(self.tree,
                                   on_open=self._doppelklick_aktuell,
                                   on_delete=self.delete_beleg_entry)
        dynamische_spalten(self.tree, mindestbreite=72).max_content = 340
        outer.addWidget(self.tree, 1)

        # ---- Kompatibilität: Auto-Refresh-Anker ----
        if verankern:
            app.belege_tree = self.tree
            app.refresh_belege_view = self.refresh
            app._get_selected_belege = self._get_selected_belege
        self._update_buttons()
        # Bestehende Direktaufrufer behalten den sofortigen Aufbau.
        # Das Hauptfenster übergibt initial_refresh=False: Die beiden
        # unsichtbaren Auftragsansichten sollen den Login nicht bremsen.
        if initial_refresh:
            self.refresh()

    def _fit_filters(self):
        if not hasattr(self, '_filter_cells'):
            return
        columns = 3 if self.width() < 1120 else 6
        for column in range(6):
            self.filter_grid.setColumnStretch(column, (2 if column < 3 else 1)
                                             if column < columns and column != 5 else 0)
        for index, cell in enumerate(self._filter_cells):
            sidebar = getattr(self.app, '_ansicht_modus', 'sidebar') in ('sidebar', 'browser')
            cell._filter_label.setVisible(not sidebar and index in (1, 3, 4))
            cell.layout().setDirection(QVBoxLayout.LeftToRight)
            cell.layout().setSpacing(6)
            self.filter_grid.removeWidget(cell)
            self.filter_grid.addWidget(cell, index // columns, index % columns)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_filters()

    def _schedule_update_buttons(self):
        timer = getattr(self, "_selection_update_timer", None)
        if timer is None:
            self._update_buttons()
            return
        timer.start()

    # ================================================== Neu-Aktionen
    def _context_menu(self, pos):
        item = self.tree.itemAt(pos)
        menu = QMenu(self)
        if hasattr(self.tree, "_spalten_oeffnen"):
            menu.addAction("Spalten ein-/ausblenden …",
                           self.tree._spalten_oeffnen)
            menu.addSeparator()
        if item is None or not item.data(0, Qt.UserRole):
            menu.addAction("Neues Dokument", self.neues_dokument)
            menu.addAction("Neuer Auftrag", self.neue_bestellung)
        else:
            # Ein Rechtsklick auf eine bereits markierte Zeile darf die
            # Mehrfachauswahl nicht unbemerkt auf einen Beleg reduzieren.
            if item not in self.tree.selectedItems():
                self.tree.setCurrentItem(item)
            rec = next((r for r in self.app.belege_records
                        if r["id"] == item.data(0, Qt.UserRole)), None)
            menu.addAction("Vorschau öffnen", self._doppelklick_aktuell)
            menu.addAction("Als PDF exportieren", self._pdf_export_aktuell)
            if self._e_rechnung_auswahl():
                menu.addAction("E-Rechnung exportieren …", self.e_rechnung_exportieren)
            menu.addAction("In Word öffnen", self._word_oeffnen_aktuell)
            menu.addAction("Per E-Mail senden", self.email_action)
            menu.addAction("Drucken", self.drucken_action)
            if rec and rec.get("typ") == "Reiseplanung":
                from core.doktypen import doktyp
                from core.reise_rueckmeldung import STANDARD_LABELS
                cfg = doktyp('Reiseplanung')
                labels = cfg.get('email_rueckmeldung_labels') or {}
                rueck_menu = menu.addMenu("Kundenrückmeldung")
                for status in ("zusage", "absage", "aenderung"):
                    label = str(labels.get(status) or STANDARD_LABELS[status])
                    rueck_menu.addAction(
                        label, lambda _checked=False, key=status, record=rec:
                        self._reiseantwort_markieren(record, key))
                rueck_menu.addSeparator()
                rueck_menu.addAction("Rückmeldung zurücksetzen",
                    lambda _checked=False, record=rec:
                    self._reiseantwort_markieren(record, ""))
            menu.addSeparator()
            stat = (rec or {}).get("status", "")
            menu.addAction("Als bezahlt buchen", self.mark_paid)
            menu.addAction("Teilzahlung buchen…", self.mark_partial)
            menu.addAction("Als offen setzen", self.mark_outstanding)
            menu.addAction("Mahnung erstellen…", self.create_mahnung,
                           stat in ("ausstehend", "zu bezahlen", "teilweise") and
                           rec is not None and
                           not ist_eingang(rec) and
                           rec.get("typ") in ("Rechnung", "Anforderung"))
            if rec and ist_eingang(rec):
                menu.addAction("Empfangene Mahnung erfassen …", self.eingangsmahnung_erfassen)
            menu.addSeparator()
            menu.addAction("Stornieren", self.app.storno_beleg)
            menu.addAction("Löschen", self.delete_beleg_entry)
            verschieben = menu.addAction(
                self.b_unternehmen.icon(), "Beleg verschieben …", self.unternehmen_wechseln)
            verschieben.setEnabled(self._kann_unternehmen_wechseln(
                self._get_selected_belege(quiet=True)))
            if rec and rec.get("typ") == "Angebot" \
                    and not rec.get("entwurf"):
                menu.addSeparator()
                _ang = angebots_status(rec)
                if _ang == "offen":
                    menu.addAction("Bestellung aus Angebot",
                                   self.bestellung_aus_angebot)
                    menu.addAction("Angebot ablehnen",
                                   self.angebot_ablehnen)
                elif _ang == "angenommen":
                    menu.addAction("Bestellung aus Angebot",
                                   self.bestellung_aus_angebot,
                                   False)      # deaktiviert
                    menu.addAction("Angebot ablehnen",
                                   self.angebot_ablehnen)
                else:   # abgelehnt
                    menu.addAction("Angebot wieder öffnen",
                                   self.angebot_wieder_oeffnen)
            if rec and rec.get("typ") in ("Lieferschein",
                                           "Leistungsnachweis"):
                menu.addSeparator()
                menu.addAction("Rechnung ausstellen",
                               self.rechnung_ausstellen_aktuell)
            if rec and (rec.get("typ") == "Bestellung"
                        or rec.get("bestellnr")):
                menu.addSeparator()
                menu.addAction("Workflow-Fortschritt…",
                               self.workflow_fortschritt)
                menu.addAction("Neues Dokument zum Auftrag",
                               self.neues_dokument)
                menu.addAction("Lieferschein/Leistungsnachweis anlegen…",
                               self.aushang_anlegen)
                menu.addAction("Lieferung anlegen...",
                               self.lieferung_anlegen)
            menu.addSeparator()
            # Nicht von der Widgetklasse abhängig: funktioniert auch mit
            # QTreeView/QAbstractItemModel in der Übergangsphase.
            texts = [item.text(c) for c in range(12)] if item is not None else []
            a_copy = menu.addAction("Zeile kopieren (tab-getrennt)")
            a_copy.setEnabled(bool(texts))
            a_copy.triggered.connect(
                lambda: QGuiApplication.clipboard().setText("\t".join(texts)))
        from ui.context_menu import add_selection_actions
        add_selection_actions(menu, self.tree)
        # Die Mehrfachauswahl bleibt bestehen. Nur Einzelaktionen aus diesem
        # Kontextmenue beziehen sich auf die explizit angeklickte Zeile.
        self._kontext_item = item
        try:
            menu.exec(self.tree.viewport().mapToGlobal(pos))
        finally:
            self._kontext_item = None

    def _reiseantwort_markieren(self, record, status):
        """Manuell verifizierte Kundenantwort speichern, unabhängig vom Rechnungsstatus."""
        from datetime import datetime, timezone
        from core.reise_rueckmeldung import RUECKMELDUNGEN
        if (record.get('typ') != 'Reiseplanung'
                or status not in (*RUECKMELDUNGEN, '')):
            return
        vorher = record.get('reise_rueckmeldung')
        if status:
            record['reise_rueckmeldung'] = {
                'status': status,
                'erfasst_am': datetime.now(timezone.utc).isoformat(),
                'quelle': 'manuell',
            }
        else:
            record.pop('reise_rueckmeldung', None)
        try:
            save_belege(self.app.belege_records)
        except Exception as exc:
            if vorher is None:
                record.pop('reise_rueckmeldung', None)
            else:
                record['reise_rueckmeldung'] = vorher
            QMessageBox.warning(self, 'Kundenrückmeldung', str(exc))
            return
        self.app.refresh_belege_view()

    def _kontext_record(self):
        item = getattr(self, "_kontext_item", None)
        identifier = item.data(0, Qt.UserRole) if item is not None else None
        if not identifier:
            return None
        # Wiederverwendung des bereits für die Auswahl angelegten Index.
        # Bei in-place ersetzten/umgeordneten Datensätzen sicher auf die
        # aktuelle Belegliste zurückfallen, statt alte Referenzen zu nutzen.
        index = getattr(self, "_beleg_auswahl_index", None)
        records = self.app.belege_records
        if index is not None and index.aktuell(records, (identifier,)):
            gefunden = index.auswahl((identifier,))
            if gefunden:
                return gefunden[0]
        return next((r for r in records if r.get("id") == identifier), None)

    def _doppelklick_aktuell(self):
        item = getattr(self, "_kontext_item", None)
        if item is None:
            items = self.tree.selectedItems()
            item = items[0] if items else None
        if item is not None:
            self._doppelklick(item, 0)

    def _pdf_export_aktuell(self):
        record = self._kontext_record()
        if record is None:
            recs = self._get_selected_belege(quiet=True)
            record = recs[0] if recs else None
        if record is not None:
            self.app.pdf_service.export_record_pdf(record, oeffnen=True)

    def _word_oeffnen_aktuell(self):
        """Markierten Beleg als .docx exportieren und in Word öffnen
        (nur wenn der Dokumenttyp Word-Bearbeitung erlaubt)."""
        record = self._kontext_record()
        if record is None:
            recs = self._get_selected_belege(quiet=True)
            record = recs[0] if recs else None
        if record is None:
            return
        from core.doktypen import word_verbot_grund
        grund = word_verbot_grund(record.get("typ", ""))
        if grund:
            return QMessageBox.information(self, "Word-Bearbeitung", grund)
        try:
            from services.word_export import word_oeffnen
            word_oeffnen(self.app, record)
        except Exception as exc:
            QMessageBox.warning(
                self, "Word-Export",
                f"Die Word-Datei konnte nicht erstellt werden:\n{exc}")






    def neue_bestellung(self):
        """Neuer Auftrag — aus einem ausgewählten ANGEBOT direkt die
        Bestellung anlegen (Annahme: Empfänger/Positionen übernommen;
        das ANGEBOT erhält 'bestellung_fuer' = Bestellnummer). Ohne
        Angebotsauswahl normaler 'Neuer Auftrag'-Dialog."""
        vorlage = self._sel_beleg()
        if vorlage and vorlage.get("typ") == "Angebot":
            vorhanden = [r for r in self.app.belege_records
                         if r.get("typ") == "Bestellung"
                         and r.get("status") != "storniert"
                         and r.get("rechnungsnummer")
                         == vorlage.get("bestellung_fuer", "")]  # noqa
            if vorhanden:
                return QMessageBox.information(
                    self, "Angebot",
                    f"Für dieses Angebot existiert bereits die Bestellung "
                    f"{vorhanden[0].get('rechnungsnummer', '')}.")
            if QMessageBox.question(
                    self, "Bestellung aus Angebot",
                    f"Aus dem Angebot "
                    f"{vorlage.get('rechnungsnummer', '')} eine "
                    "Bestellung anlegen (Annahme)?") == QMessageBox.Yes:
                self.bestellung_aus_angebot_for(vorlage)
                return
        from ui.dokument_editor import DokumentEditor
        dlg = DokumentEditor(self.app, "Bestellung", parent=self)
        if dlg.exec() == QDialog.Accepted and dlg.created_record:
            rec = dlg.created_record
            rec["bestellnr"] = rec["rechnungsnummer"]
            save_belege(self.app.belege_records)
            self.refresh()
            self.neu_erstellten_beleg_auswaehlen(rec)

    def neues_dokument(self):
        # Optionale Windows-Diagnose: SORTWARE_PERF_LOG=1. Zeiten ab
        # Ribbonklick protokollieren, keine Namen/Kundendaten/Nummern.
        import time
        start = time.perf_counter()
        perf = getattr(self.app, "_perf_log", None)
        from core.doktypen import erstellbare_typen
        if perf is not None:
            perf.record("Neues Dokument - Typmodul importieren",
                        (time.perf_counter() - start) * 1000)
        bestellnr = self._vorgewaehlte_bestellnr()
        # Entwurfphase: keine Dokumente ausstellen (nur Vorschau)
        if bestellnr:
            best = next((r for r in self.app.belege_records
                         if r.get("typ") == "Bestellung"
                         and r.get("rechnungsnummer") == bestellnr), None)
            if best and (best.get("entwurf")
                         or best.get("status") == "entwurf"):
                return QMessageBox.information(
                    self, "Entwurf",
                    f"Auftrag {bestellnr} ist ein ENTWURF. Während der "
                    "Entwurfphase können keine Dokumente ausgestellt "
                    "werden – im Auftrag ist nur die Vorschau möglich.")
        # Folgetypen: bei einem gewählten Beleg die aus IHM erstellbaren
        # Typen anbieten, sonst die global erstellbaren. Bestellungen
        # NICHT hier anbieten — sie entstehen über 'Neuer Auftrag'
        # (Angebots-Annahme), nicht über 'Neues Dokument'.
        sel = self._get_selected_belege(quiet=True)
        if sel and not bestellnr:
            from core.doktypen import folgetypen as _folge
            folge = [t for t in _folge(sel[0].get("typ", ""))
                     if t != "Bestellung"]
            if folge:
                typ = folge[0]
                if perf is not None:
                    perf.record("Neues Dokument - bis Editor Konstruktor",
                                (time.perf_counter() - start) * 1000)
                from ui.dokument_editor import DokumentEditor
                dlg = DokumentEditor(self.app, typ,
                                     bestellnr=sel[0].get("rechnungsnummer"),
                                     parent=self)
                if perf is not None:
                    perf.record("Neues Dokument - Editor konstruiert gesamt",
                                (time.perf_counter() - start) * 1000)
                dlg.exec()
                return
        typen = erstellbare_typen(mit_auftrag=bool(bestellnr))
        if not typen:
            return QMessageBox.information(
                self, "Dokument",
                "Keine erstellbaren Typen konfiguriert "
                "(Dokumente & Vorlagen -> Dokumenttypen).")
        # Kein Extra-Dialog mehr: Der Typ wird direkt im Editor gewählt
        # (kontextabhängige Auswahl unter dem Typ-Schriftzug).
        typ = "Rechnung" if "Rechnung" in typen else typen[0]
        if perf is not None:
            perf.record("Neues Dokument - bis Editor Konstruktor",
                        (time.perf_counter() - start) * 1000)
        from ui.dokument_editor import DokumentEditor
        dlg = DokumentEditor(self.app, typ, bestellnr=bestellnr,
                             parent=self)
        if perf is not None:
            perf.record("Neues Dokument - Editor konstruiert gesamt",
                        (time.perf_counter() - start) * 1000)
        dlg.exec()

    def dokument_importieren(self):
        from PySide6.QtWidgets import QFileDialog
        from ui.dokument_import import DokumentImportDialog
        pfad, _ = QFileDialog.getOpenFileName(self, "Dokument importieren", "", "Dokumente (*.xml *.pdf *.docx *.png *.jpg *.jpeg *.tif *.tiff)")
        if pfad:
            DokumentImportDialog(self.app, pfad, self).exec()

    def lieferung_anlegen(self):
        best = self._sel_bestellung()
        if not best:
            return
        from ui.lieferung_dialog import LieferungDialog
        dlg = LieferungDialog(self.app, best, self)
        if dlg.exec() == QDialog.Accepted:
            self.refresh()

    # ================================================== Doppelklick
    def eventFilter(self, obj, event):
        """ESC in der Belege-Tabelle: Auswahl aufheben (die Vorauswahl
        von 'Neues Dokument'/'Neuer Auftrag' wird damit zurückgesetzt)."""
        from PySide6.QtCore import QEvent
        if obj is self.tree and event.type() == QEvent.KeyPress \
                and event.key() == Qt.Key_Escape:
            self.tree.clearSelection()
            self.tree.setCurrentItem(None)
            self._update_buttons()
            return True
        return super().eventFilter(obj, event)

    def _e_rechnung_auswahl(self):
        records = self._get_selected_belege(quiet=True)
        if len(records) == 1 and records[0].get("typ") == "Rechnung":
            rec = records[0]
            if not (ist_eingang(rec) or rec.get("entwurf")
                    or rec.get("status") in ("entwurf", "storniert", "abgebrochen")):
                return rec
        return None

    def e_rechnung_exportieren(self):
        if not getattr(self.app, "_aktion_erlaubt", lambda _key: True)("auftraege.e_rechnung_export"):
            return
        if rec := self._e_rechnung_auswahl():
            from ui.e_rechnung_export import exportieren
            exportieren(self, rec, render_pdf=self.app.pdf_service.build_record_pdf)

    def _bearbeitbarer_beleg(self):
        records = self._get_selected_belege(quiet=True)
        if len(records) == 1:
            record = records[0]
            if (record.get("status") not in ("storniert", "abgebrochen")
                    and record.get("typ") not in ("Storno", "Abbruch")):
                return record
        return None

    def beleg_bearbeiten(self):
        if record := self._bearbeitbarer_beleg():
            from ui.vorschau_dialog import beleg_bearbeiten
            if beleg_bearbeiten(self.app, record, self):
                self.refresh()

    def _doppelklick(self, item, _col):
        rid = item.data(0, Qt.UserRole)
        wawi_nr = item.data(0, Qt.UserRole + 3)
        if not rid and wawi_nr:
            QMessageBox.information(
                self, "Lieferschein",
                f"Lieferschein {wawi_nr} aus der Warenwirtschaft.\n\n"
                "Details und PDF: Warenwirtschaft → Lieferscheine "
                "(Zeile markieren → 'PDF erneut exportieren').")
            return
        if not rid:
            return                        # Gruppenknoten: nichts, still
        rec = next((r for r in self.app.belege_records
                    if r["id"] == rid), None)
        if not rec:
            return
        from ui.vorschau_dialog import VorschauDialog
        dlg = VorschauDialog(self.app, rec, self)
        dlg.exec()
        self.refresh()

    # ================================================== Drucken / Mail
    def _bestellung_kontext(self):
        """Liefert (bestellung_rec, unterdokumente) falls Auswahl eine
        Bestellung betrifft, sonst (None, [])."""
        sel = self._get_selected_belege(quiet=True)
        if not sel:
            return None, []
        r = sel[0]
        nr = r.get("rechnungsnummer") if r.get("typ") == "Bestellung" \
            else r.get("bestellnr")
        if not nr:
            return None, []
        best = next((x for x in self.app.belege_records
                     if x.get("typ") == "Bestellung"
                     and x.get("rechnungsnummer") == nr), None)
        docs = [x for x in self.app.belege_records
                if x.get("bestellnr") == nr
                and x.get("typ") != "Bestellung"
                and not ist_intern(x.get("typ", ""))]
        return best or r, docs

    def drucken_action(self):
        sel = self._get_selected_belege(quiet=True)
        if sel and sel[0].get("typ") == "Bestellung":
            best, docs = self._bestellung_kontext()
            if docs:
                box = QMessageBox(self)
                box.setWindowTitle("Auftrag drucken")
                box.setText(f"Auftrag {best.get('rechnungsnummer', '')}: "
                            "Was soll gedruckt werden?")
                b_ueber = box.addButton("Nur Bestellungsübersicht",
                                        QMessageBox.YesRole)
                b_alle = box.addButton(f"Alle {len(docs)} Dokumente",
                                       QMessageBox.AcceptRole)
                box.addButton("Abbrechen", QMessageBox.RejectRole)
                box.exec()
                if box.clickedButton() is b_ueber:
                    return self.app.print_record(best)
                if box.clickedButton() is b_alle:
                    for d in docs:
                        self.app.print_record(d)
                    return
            return
        self.app.print_record()

    def email_action(self):
        sel = self._get_selected_belege(quiet=True)
        best, docs = self._bestellung_kontext()
        if best is not None and docs:
            sel_doc = None
            if sel:
                r0 = sel[0]
                if r0.get("typ") != "Bestellung" and r0.get("bestellnr") \
                        and any(d is r0 or d.get("id") == r0.get("id")
                                for d in docs):
                    sel_doc = r0
            box = QMessageBox(self)
            box.setWindowTitle("Auftrag per E-Mail")
            box.setText(f"Auftrag {best.get('rechnungsnummer', '')}: "
                        "Was soll versendet werden?")
            b_dok = None
            if sel_doc:
                # Gewähltes Unterdokument einzeln versenden (Button heißt
                # so wie das Dokument, z.B. 'Nur Rechnung R-…' statt der
                # generischen Bestellbestätigung)
                b_dok = box.addButton(
                    f"Nur {sel_doc.get('typ', 'Dokument')} "
                    f"{sel_doc.get('rechnungsnummer', '')}".strip(),
                    QMessageBox.YesRole)
                b_ueber = None
            else:
                b_ueber = box.addButton("Nur Bestellungsübersicht",
                                        QMessageBox.YesRole)
            b_alle = box.addButton("Alle Dokumente (ein Entwurf)",
                                   QMessageBox.AcceptRole)
            box.addButton("Abbrechen", QMessageBox.RejectRole)
            box.exec()
            if b_dok is not None and box.clickedButton() is b_dok:
                return self.app._email_for_record(sel_doc)
            if b_ueber is not None and box.clickedButton() is b_ueber:
                return self.app._email_for_record(best)
            if box.clickedButton() is b_alle:
                return self.app.email_bestellung_komplett(best, docs)
            return
        self.app.email_record()

    # ================================================== Baumaufbau




















    # ================================================== Rechnung-Menü


    # ------------------------------------------------------ Sammelrechnung
    def sammelrechnung_erstellen(self):
        """Sammelrechnung: mehrere Rechnungen EINES Kunden zu einem
        Sammelbeleg zusammenführen (eine Position je Quellrechnung;
        die Originale bleiben unverändert und werden markiert)."""
        kunde_recs = self._sammelrechnung_kandidaten()
        if not kunde_recs:
            return
        bevorzugter_kunde, kandidaten = kunde_recs
        # Auch ohne markierte Rechnung das eigentliche Fenster öffnen:
        # die Kundenauswahl liegt nun IM Dialog.
        dlg = _SammelrechnungDialog(self, bevorzugter_kunde, kandidaten)
        if dlg.exec() != QDialog.Accepted or not dlg.gewaehlt:
            return
        quellen = dlg.gewaehlt
        kunde = dlg.kunde
        import uuid as _uuid
        from datetime import datetime as _dt
        erste = quellen[0]
        gesamtbetrag = round(sum(r.get("gesamtbetrag", 0)
                                  for r in quellen), 2)
        nr = self.app._make_belegnr("Rechnung")
        rec = {"id": _uuid.uuid4().hex,
               "rechnungsnummer": nr,
               "typ": "Rechnung",
               "kaeuferreferenz": nr,
               "kaeuferreferenz_automatisch": True,
               "firma_snapshot": erste.get("firma_snapshot", {}),
               "empfaenger": dict(erste.get("empfaenger") or {}),
               "items": [{"name": f"Sammelposition: "
                                  f"{r.get('typ', 'Rechnung')} "
                                  f"{r.get('rechnungsnummer', '')} "
                                  f"vom {r.get('datum', '')}",
                          "beschreibung": "", "menge": 1,
                          "preis": round(r.get("gesamtbetrag", 0), 2),
                          "mwst": 0.0} for r in quellen],
               "footer_notes":
                   "Sammelrechnung über "
                   f"{len(quellen)} Rechnungen: "
                   + ", ".join(r.get("rechnungsnummer", "")
                               for r in quellen),
               "datum": _dt.now().strftime("%d.%m.%Y"),
               "uhrzeit": _dt.now().strftime("%H:%M:%S"),
               "faellig": None,
               "gesamtbetrag": gesamtbetrag,
               "bezahlter_betrag": 0.0,
               "status": "ausstehend", "mahnstufe": 0, "mahnungen": [],
               "pdf_pfad": None, "zahlung": None,
               "sammelrechnung": [r.get("id") for r in quellen],
               "sammelrechnung_nrn": [r.get("rechnungsnummer", "")
                                      for r in quellen]}
        # Sammelbeleg, Quellenmarkierung und Auftragsverlauf sind ein
        # Geschäftsfall: ohne einen erfolgreichen Commit kein Zwischenstand.
        batch = BelegBatch(self.app.belege_records)
        batch.hinzufuegen(rec)
        for quelle in quellen:
            batch.bearbeiten(quelle)["in_sammelrechnung"] = nr
        batch.verlauf(
            erste.get("bestellnr"),
            f"Sammelrechnung {nr} über {gesamtbetrag:.2f} EUR "
            f"({len(quellen)} Rechnungen) erstellt")
        batch.commit()
        self.refresh()
        self.beleg_vorauswaehlen(rec["id"])
        QMessageBox.information(
            self, "Sammelrechnung",
            f"Sammelrechnung {nr} über {gesamtbetrag:.2f} EUR "
            f"für {kunde} erstellt ({len(quellen)} Rechnungen).")
        if QMessageBox.question(
                self, "Sammelrechnung",
                f"Sammelrechnung {nr} als PDF ausgeben?") == QMessageBox.Yes:
            self.app.export_record_pdf(rec)

    def _sammelrechnung_kandidaten(self):
        """Sammelfähige Rechnungen unabhängig von aktueller Zeilenauswahl.

        Die Kundenwahl erfolgt im Dialog, damit der Button auch dann
        sinnvoll funktioniert, wenn noch keine Rechnung markiert ist.
        """
        rechnungen = sammelrechnungs_quellen(self.app.belege_records)
        if not rechnungen:
            QMessageBox.information(
                self, "Sammelrechnung",
                "Keine verfügbaren Rechnungen gefunden.")
            return None
        sel = self._get_selected_belege(quiet=True)
        effektive = self._effektive_rechnungen(sel)
        kunde = rechnungs_kunde(effektive[0]) if effektive else None
        return kunde, rechnungen


    # ================================================== Löschen

    # ============================================== Auftrag-Menü


    # ============================================= Workflow-Baukasten


    def rechnung_ausstellen_fuer(self, mutter):
        """Rechnung auf ein bestimmtes Mutterdokument (LS/LN) ausstellen
        (ohne doppelte Rechnung); Editor öffnet mit rechnung_fuer."""
        nr = mutter.get("rechnungsnummer", "")
        vorhanden = [r for r in self.app.belege_records
                     if r.get("rechnung_fuer") == nr
                     and r.get("typ") == "Rechnung"
                     and r.get("status") != "storniert"]
        if vorhanden:
            return QMessageBox.information(
                self, "Rechnung",
                f"Für {nr} existiert bereits die Rechnung "
                f"{vorhanden[0].get('rechnungsnummer', '')}.")
        from ui.dokument_editor import DokumentEditor
        dlg = DokumentEditor(self.app, "Rechnung", rechnung_fuer=nr,
                             parent=self)
        dlg.exec()
        return dlg.created_record

    def bestellung_aus_angebot_for(self, angebot):
        """Bestellung aus einem Angebot anlegen (Annahme): Empfänger/
        Positionen übernimmt der Editor aus dem Angebot; das ANGEBOT
        erhält 'bestellung_fuer' = Bestellnummer (es wird der
        Bestellung zugeordnet) und wechselt in den Status 'angenommen'."""
        from ui.dokument_editor import DokumentEditor
        dlg = DokumentEditor(self.app, "Bestellung",
                             vorlage_record=angebot, parent=self)
        if dlg.exec() == QDialog.Accepted and dlg.created_record:
            angebot["bestellung_fuer"] = \
                dlg.created_record.get("rechnungsnummer", "")
            angebot["angebots_status"] = "angenommen"
            save_belege(self.app.belege_records)
            self.refresh()
            self.neu_erstellten_beleg_auswaehlen(dlg.created_record)
            return dlg.created_record
        return None

    def angebot_ablehnen(self):
        """Angebot als abgelehnt markieren (Workflow endet ohne
        Bestellung; jederzeit über 'Angebot wieder öffnen' revertierbar)."""
        angebot = self._sel_beleg()
        if not angebot or angebot.get("typ") != "Angebot":
            return QMessageBox.information(
                self, "Angebot", "Bitte ein Angebot auswählen.")
        if angebots_status(angebot) == "angenommen":
            return QMessageBox.information(
                self, "Angebot",
                f"Dieses Angebot ist bereits angenommen "
                f"(Bestellung {angebot.get('bestellung_fuer', '')}) "
                "und kann nicht abgelehnt werden.")
        if QMessageBox.question(
                self, "Angebot ablehnen",
                f"Angebot {angebot.get('rechnungsnummer', '')} als "
                "abgelehnt markieren?") == QMessageBox.Yes:
            batch = BelegBatch(self.app.belege_records)
            batch.bearbeiten(angebot)["angebots_status"] = "abgelehnt"
            batch.verlauf(
                angebot.get("bestellung_fuer") or "",
                f"Angebot {angebot.get('rechnungsnummer', '')} abgelehnt")
            batch.commit()
            self.refresh()

    def angebot_wieder_oeffnen(self):
        """Abgelehntes Angebot zurück auf 'offen' setzen."""
        angebot = self._sel_beleg()
        if not angebot or angebot.get("typ") != "Angebot":
            return
        batch = BelegBatch(self.app.belege_records)
        batch.bearbeiten(angebot)["angebots_status"] = "offen"
        batch.commit()
        self.refresh()

    def bestellung_aus_angebot(self):
        angebot = self._sel_beleg()
        if not angebot or angebot.get("typ") != "Angebot":
            return QMessageBox.information(
                self, "Angebot", "Bitte ein Angebot auswählen.")
        vorhanden = [r for r in self.app.belege_records
                     if r.get("typ") == "Bestellung"
                     and r.get("status") != "storniert"
                     and r.get("rechnungsnummer")
                     == angebot.get("bestellung_fuer", "")]  # noqa
        if vorhanden:
            return QMessageBox.information(
                self, "Angebot",
                f"Für dieses Angebot existiert bereits die Bestellung "
                f"{vorhanden[0].get('rechnungsnummer', '')}.")
        self.bestellung_aus_angebot_for(angebot)

    def aushang_anlegen(self):
        """Lieferschein/Leistungsnachweis aus dem markierten Auftrag
        anlegen (Positionen werden nach Ware/Dienstleistung getrennt)."""
        best = self._sel_bestellung()
        if not best:
            return
        from ui.dokument_editor import DokumentEditor
        dlg_e = DokumentEditor(self.app, "Bestellung", rec=best,
                               parent=self)
        dlg_e._ls_ln_aufteilen_dialog(best)
        self.refresh()


    def rechnung_ausstellen_aktuell(self):
        """Rechnung auf den markierten Lieferschein/Leistungsnachweis
        ausstellen (Doppelrechnung wird verhindert)."""
        mutter = self._sel_beleg()
        if not mutter or mutter.get("typ") not in ("Lieferschein",
                                                   "Leistungsnachweis"):
            return QMessageBox.information(
                self, "Rechnung",
                "Bitte einen Lieferschein oder Leistungsnachweis "
                "auswählen.")
        self.rechnung_ausstellen_fuer(mutter)
        self.refresh()


class _SammelrechnungDialog(QDialog):
    """Kunde UND Rechnungen in einem einzigen Dialog auswählen."""

    def __init__(self, parent, bevorzugter_kunde, kandidaten):
        super().__init__(parent)
        self.setWindowTitle("Sammelrechnung erstellen")
        self.resize(720, 510)
        self.gewaehlt = []
        self.kunde = ""
        self._kandidaten = list(kandidaten)
        v = QVBoxLayout(self)
        kundenzeile = QHBoxLayout()
        kundenzeile.addWidget(QLabel("Kunde:"))
        self.kundenwahl = QComboBox()
        self.kundenwahl.addItems(sorted({rechnungs_kunde(r) for r in kandidaten}))
        if bevorzugter_kunde and self.kundenwahl.findText(bevorzugter_kunde) >= 0:
            self.kundenwahl.setCurrentText(bevorzugter_kunde)
        kundenzeile.addWidget(self.kundenwahl, 1)
        v.addLayout(kundenzeile)
        v.addWidget(QLabel("Mindestens zwei Rechnungen desselben Kunden auswählen:"))

        self.tree = QTreeWidget()
        self.tree.setColumnCount(5)
        self.tree.setHeaderLabels(["", "Rechnung", "Datum", "Status", "Gesamt"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        v.addWidget(self.tree, 1)

        self.lbl_summe = QLabel("")
        v.addWidget(self.lbl_summe)
        brow = QHBoxLayout()
        brow.addStretch()
        abbr = QPushButton("Abbrechen")
        abbr.clicked.connect(self.reject)
        self.ok = QPushButton("Sammelrechnung erstellen")
        self.ok.clicked.connect(self._ok)
        brow.addWidget(abbr)
        brow.addWidget(self.ok)
        v.addLayout(brow)

        self.kundenwahl.currentTextChanged.connect(self._kunde_geaendert)
        self.tree.itemChanged.connect(self._summe)
        self._kunde_geaendert()

    def _kunde_geaendert(self, *_):
        self.tree.blockSignals(True)
        try:
            self.tree.clear()
            self.kunde = self.kundenwahl.currentText()
            for r in self._kandidaten:
                if rechnungs_kunde(r) != self.kunde:
                    continue
                rest = float(r.get("gesamtbetrag", 0) or 0) - float(r.get("bezahlter_betrag", 0) or 0)
                node = QTreeWidgetItem(["", r.get("rechnungsnummer", ""),
                                        r.get("datum", ""),
                                        STATUS_LABELS.get(r.get("status"), r.get("status", "")),
                                        f"{float(r.get('gesamtbetrag', 0) or 0):.2f} EUR"])
                node.setCheckState(0, Qt.Checked if rest > 0.005 else Qt.Unchecked)
                node.setData(0, Qt.UserRole, r.get("id"))
                self.tree.addTopLevelItem(node)
        finally:
            self.tree.blockSignals(False)
        self._summe()

    def _gewaehlte(self):
        return [self.tree.topLevelItem(i).data(0, Qt.UserRole)
                for i in range(self.tree.topLevelItemCount())
                if self.tree.topLevelItem(i).checkState(0) == Qt.Checked]

    def _summe(self, *_):
        ids = set(self._gewaehlte())
        summe = sum(float(r.get("gesamtbetrag", 0) or 0)
                    for r in self._kandidaten if r.get("id") in ids)
        self.lbl_summe.setText(
            f"{len(ids)} Rechnungen gewählt · Summe: {summe:.2f} EUR"
            + (" · Mindestens zwei Rechnungen notwendig" if len(ids) < 2 else ""))
        self.ok.setEnabled(len(ids) >= 2)

    def _ok(self):
        ids = set(self._gewaehlte())
        if len(ids) < 2:
            QMessageBox.information(self, "Sammelrechnung", "Bitte mindestens zwei Rechnungen wählen.")
            return
        self.gewaehlt = [r for r in self._kandidaten
                         if r.get("id") in ids and rechnungs_kunde(r) == self.kunde]
        if len(self.gewaehlt) >= 2:
            self.accept()
