#!/usr/bin/env python3
"""Warenwirtschaft (WWS) – UI-Tab und Lagerfunktionen.

Große Buchungs-/Artikel-/Report-Dialoge liegen in wws/dialoge.py.

Untertabs: Bestand (mit Lagerort-Filter, Etiketten, Mindestbeständen),
Lagerorte (eigener Tab: Anschrift, Kontakt, Eigenschaften),
Umlagerung (eigener Tab mit Artikelauswahl aus der Wawi),
Wareneingang, Warenausgang, Lieferscheine, WWS-Reports, Lagerjournal.

Datenmodell:
- Lagerorte in warenwirtschaft.json (key 'lagerorte'):
  [{id, name, typ, adresse, plz, ort, land, telefon, email,
    aktiv, verkauf, notizen}]
- pro Artikel: 'bestand' (Gesamt) + 'bestand_orte' {lagerort_id: menge}
- sync_bestaende() migriert Altbestände (nur 'bestand') auf 'bestand_orte'
  und gleicht POS-Korrekturen (Kasse) wieder mit dem Hauptlager ab.
- Journal: warenwirtschaft.json (key 'journal'), optional mit 'lagerort'.
"""
import os
import json
import uuid
from datetime import datetime, timedelta
from collections import defaultdict

from PySide6.QtCore import Qt, QEvent, QSignalBlocker, QTimer
from PySide6.QtGui import QFont, QColor, QPixmap
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QFormLayout, QLabel,
    QLineEdit, QPushButton, QComboBox, QGroupBox, QFrame, QTableWidget,
    QTableWidgetItem, QTreeWidget, QTreeWidgetItem, QHeaderView,
    QProgressBar, QTabWidget, QMessageBox, QFileDialog, QInputDialog,
    QPlainTextEdit, QAbstractItemView, QDialog, QListWidget,
    QListWidgetItem, QDoubleSpinBox, QDialogButtonBox, QCheckBox,
    QSplitter, QSpinBox,
)
import platform
import subprocess
import tempfile

from ui.kit import Panel, field, form_row, badge, kpi_card
from ui.sizing import editable_columns
from ui.context_menu import attach_standard_context_menu
from core.storage import next_lieferscheinnr, save_belege

try:
    from core.artikelbilder import bild_pfad as _bild_pfad
except ImportError:                                  # Modul fehlt (Altstand)
    _bild_pfad = lambda a: None

# Pfade NICHT statisch berechnen: Das Datenverzeichnis ist über
# core.storage.setze_datenverzeichnis() umschaltbar (Datenablage),
# daher werden alle Pfade dynamisch über das Modul aufgelöst.
from core import storage as _S

ORT_TYPEN = ["Lager", "Filiale", "Verkauf"]
AUSGANG_GRUENDE = ["Schwund", "Verderb", "Eigenverbrauch", "Sonstiges"]

# Standard-Felder eines Lagerorts (abwärtskompatibel zu Altbeständen
# ohne die neuen Felder)
ORT_STANDARD = {"adresse": "", "plz": "", "ort": "", "land": "Deutschland",
                "telefon": "", "email": "", "aktiv": True,
                "verkauf": False, "notizen": ""}


def _etiketten_drucker():
    from settings import load_settings
    return load_settings().get("etikett_drucker", "")


def build_etikett_epl(name, preis, art_id):
    """Kompatibilitäts-API: ein EPL-Etikett mit sicherem Standardprofil."""
    from core.etikettendruck import etiketten_bytes
    return etiketten_bytes(name, preis, art_id, settings={"etikett_sprache": "epl"})


def _send_raw(printer, data):
    from core.drucker import send_raw_windows, send_raw_cups
    if platform.system() == "Windows":
        send_raw_windows(printer, data)
    else:
        send_raw_cups(printer, data)


def _load(path, key, default=None):
    return _S._load(path, key, default)


def _save(path, key, data):
    _S._save(path, key, data)


def load_artikel():
    # Gleicher Speicher wie die Artikelverwaltung (artikel.json,
    # Key "artikel") — zentrale Funktionen verwenden.
    return _S.load_artikelstamm()


def save_artikel(a):
    _S.save_artikelstamm(a)


def load_journal():
    return _load(_S.WWS_PATH, "journal")


def _aktueller_benutzer():
    """Angemeldeter Benutzer (app.session); Fallback 'System'."""
    app = getattr(WarenwirtschaftTab, "_app_ref", None)
    sess = getattr(app, "session", None) if app else None
    return (sess.name or sess.login) if sess else "System"


def journal_eintrag(typ, artikel, menge, wert, info="", lagerort="",
                    benutzer=None):
    if benutzer is None:
        benutzer = _aktueller_benutzer()
    record = {"zeit": datetime.now().strftime("%d.%m.%Y %H:%M:%S"), "typ": typ,
              "artikel": artikel, "menge": round(menge, 4),
              "wert": round(wert, 2), "info": info, "lagerort": lagerort,
              "benutzer": benutzer}
    # Das Journal ist append-only. Nicht bei jeder Lagerbewegung den
    # gesamten WWS-Datenbaum rekonstruieren und zurückschreiben.
    _S.append_array_item(_S.WWS_PATH, "journal", record)


# Lokale Änderungsnummer für die Auftragsliste: Warenwirtschafts-
# Lieferscheine werden dort als Unterpunkte angezeigt, auch wenn sich
# der eigentliche Belegbestand nicht geändert hat.
_lieferscheine_version = 0


def load_lieferscheine():
    return _load(_S.WWS_PATH, "lieferscheine")


def save_lieferscheine(ls):
    global _lieferscheine_version
    _save(_S.WWS_PATH, "lieferscheine", ls)
    _lieferscheine_version += 1  # Nur nach erfolgreichem Speichern


def _parse_date(s):
    try:
        return datetime.strptime(s.split(" ")[0], "%d.%m.%Y").date()
    except (ValueError, TypeError, AttributeError):
        return None


# ---------------------------------------------------------------------------
# Lagerorte & Bestände
# ---------------------------------------------------------------------------
def load_lagerorte():
    orte = _load(_S.WWS_PATH, "lagerorte", [])
    if not orte:
        orte = [dict(ORT_STANDARD, id="hl", name="Hauptlager", typ="Lager")]
        _save(_S.WWS_PATH, "lagerorte", orte)
    # fehlende Felder (Altdaten) ergänzen, ohne zu speichern
    for o in orte:
        for k, v in ORT_STANDARD.items():
            o.setdefault(k, v)
    return orte


def save_lagerorte(orte):
    _save(_S.WWS_PATH, "lagerorte", orte)


def update_lagerort(ort_id, felder):
    """Einzelnen Lagerort aktualisieren (Teilfelder per dict merge)."""
    orte = load_lagerorte()
    for o in orte:
        if o["id"] == ort_id:
            o.update(felder)
            save_lagerorte(orte)
            return o
    return None


def hauptlager_id():
    return load_lagerorte()[0]["id"]


def verkaufsort_id():
    """Lagerort, an dem POS-Verkäufe gebucht werden.

    Erster Lagerort mit Typ 'Verkauf' (z. B. 'Kasse (Verkaufsraum)');
    fällt auf das Hauptlager zurück, wenn keiner angelegt ist.
    """
    orte = load_lagerorte()
    for o in orte:
        if o.get("typ") == "Verkauf":
            return o["id"]
    return orte[0]["id"]


def verkaufsort_name():
    """Anzeigename des Verkaufsorts (für das Lagerjournal)."""
    orte = load_lagerorte()
    vid = verkaufsort_id()
    return next((o["name"] for o in orte if o["id"] == vid), "")


def sync_bestaende():
    """Migriert Altbestände und gleicht Fremdänderungen (Kasse/POS) ab.

    - Artikel ohne 'bestand_orte' -> nur im Hauptlager.
    - Differenz zwischen Summe(bestand_orte) und 'bestand' (z. B. durch
      POS-Verkäufe, die nur 'bestand' ändern) wird dem Hauptlager
      zugeschlagen. (POS bucht seit der Lagerorte-Umstellung selbst am
      Verkaufsort; die Differenzkorrektur bleibt als Sicherheitsnetz für
      alte Datenstände und externe Änderungen.)
    """
    orte = load_lagerorte()
    if not orte:
        return load_artikel()
    haupt = orte[0]["id"]
    stamm = load_artikel()
    geaendert = False
    for a in stamm:
        if a.get("bestand") is None:
            if a.get("bestand_orte") not in (None, {}):
                a["bestand_orte"] = None
                geaendert = True
            continue
        bo = a.get("bestand_orte")
        if not isinstance(bo, dict):
            a["bestand_orte"] = {haupt: a.get("bestand", 0) or 0}
            geaendert = True
            continue
        total = sum(bo.values())
        bestand = a.get("bestand", 0) or 0
        if abs(total - bestand) > 1e-9:
            # Bei Bestandsabweichungen niemals still Bestand vernichten
            # oder künstlich erzeugen. Der Betreiber muss die Ursache
            # über eine explizite, dokumentierte Korrektur prüfen.
            import logging
            logging.getLogger(__name__).warning(
                "Bestandsabweichung Artikel %r: Gesamt=%s, Lagerorte=%s",
                a.get("name"), bestand, total)
    if geaendert:
        save_artikel(stamm)
    return stamm


def artikel_an_ort(artikel, ort_id):
    """Menge eines Artikels an einem Lagerort (0 bei unbegrenzt)."""
    if artikel.get("bestand") is None:
        return None
    bo = artikel.get("bestand_orte")
    if not isinstance(bo, dict):
        return artikel.get("bestand", 0) if ort_id == hauptlager_id() else 0
    return bo.get(ort_id, 0) or 0


def set_bestand_am_ort(artikel, ort_id, menge):
    """Bestand eines Artikels an EINEM Lagerort setzen.

    Nur die gewählte Stelle wird geändert; alle anderen Lagerorte bleiben
    unangetastet. 'bestand' (Gesamt) wird neu summiert. Gibt False zurück,
    wenn der Artikel unbegrenzt geführt wird.
    """
    if artikel.get("bestand") is None:
        return False
    bo = artikel.get("bestand_orte")
    if not isinstance(bo, dict):
        bo = {hauptlager_id(): artikel.get("bestand", 0) or 0}
    bo[ort_id] = round(max(0.0, menge), 4)
    for ort in load_lagerorte():
        bo.setdefault(ort["id"], 0)
    artikel["bestand_orte"] = bo
    artikel["bestand"] = round(sum(bo.values()), 4)
    return True


def bestand_verschieben(artikel, von_id, nach_id, menge):
    """Umbuchen zwischen Lagerorten; aktualisiert auch 'bestand'."""
    if artikel.get("bestand") is None:
        return False
    bo = artikel.get("bestand_orte")
    if not isinstance(bo, dict):
        bo = {hauptlager_id(): artikel.get("bestand", 0) or 0}
    von = bo.get(von_id, 0) or 0
    if von + 1e-9 < menge:
        return False
    bo[von_id] = round(von - menge, 4)
    bo[nach_id] = round((bo.get(nach_id, 0) or 0) + menge, 4)
    for ort in load_lagerorte():
        bo.setdefault(ort["id"], 0)
    artikel["bestand_orte"] = bo
    artikel["bestand"] = round(sum(bo.values()), 4)
    return True


def verkauf_an_ort(artikel, ort_id, delta):
    """POS-Verkauf/Korrektur direkt am Verkaufsort abbuchen.

    delta < 0 = Verkauf (abuchen), delta > 0 = Rückbuchung (Storno).
    'bestand' (Gesamt) wird mitgeführt, damit POS & Artikelverwaltung
    unverändert weiterarbeiten.
    """
    if artikel.get("bestand") is None:
        return False
    bo = artikel.get("bestand_orte")
    if not isinstance(bo, dict):
        bo = {hauptlager_id(): artikel.get("bestand", 0) or 0}
    neu = (bo.get(ort_id, 0) or 0) + delta
    if neu < -1e-9:
        raise ValueError(
            f"Nicht genug Bestand am Lagerort {ort_id}: "
            f"verfügbar {bo.get(ort_id, 0)}, Änderung {delta}")
    bo[ort_id] = round(max(0.0, neu), 4)
    for ort in load_lagerorte():
        bo.setdefault(ort["id"], 0)
    artikel["bestand_orte"] = bo
    artikel["bestand"] = round(sum(bo.values()), 4)
    return True


# ---------------------------------------------------------------------------
# Lieferschein-PDF
# ---------------------------------------------------------------------------
def build_lieferschein_pdf(path, company, empfaenger, nummer, datum, items,
                           vermerk=""):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import (SimpleDocTemplate, Table, TableStyle,
                                    Paragraph, Spacer)
    styles = getSampleStyleSheet()
    normal = styles["Normal"]
    title = ParagraphStyle("T", parent=styles["Heading1"], fontSize=20,
                           textColor=colors.HexColor("#1e3d2f"))
    doc = SimpleDocTemplate(path, pagesize=A4, leftMargin=20 * mm,
                            rightMargin=20 * mm, topMargin=18 * mm,
                            bottomMargin=18 * mm)
    el = []
    firma = [f"<b>{company.get('name', '')}</b>"] + company.get("adresse_zeilen", [])
    if company.get("kontakt"):
        firma.append(company["kontakt"])
    el.append(Paragraph("<br/>".join(firma), normal))
    el.append(Spacer(1, 8 * mm))
    el.append(Paragraph("Lieferschein", title))
    el.append(Spacer(1, 4 * mm))
    meta = [f"Lieferschein-Nr.: {nummer}", f"Datum: {datum}"]
    if vermerk and vermerk.startswith("Zu Auftrag "):
        kopf = vermerk.split("\n")[0]
        meta.append(kopf)
    empf = [f"<b>{empfaenger.get('name', '')}</b>"] + empfaenger.get("adresse_zeilen", [])
    info = Table([[Paragraph("<br/>".join(empf), normal),
                   Paragraph("<br/>".join(meta), normal)]],
                 colWidths=[95 * mm, 60 * mm])
    info.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    el.append(info)
    el.append(Spacer(1, 8 * mm))
    data = [["Pos", "Artikel", "Menge"]]
    for i, it in enumerate(items, 1):
        data.append([str(i), it["name"], f"{it['menge']:g}"])
    t = Table(data, colWidths=[12 * mm, 118 * mm, 25 * mm], repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e3d2f")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cccccc")),
        ("ALIGN", (2, 0), (2, -1), "RIGHT"), ("FONTSIZE", (0, 0), (-1, -1), 9)]))
    el.append(t)
    el.append(Spacer(1, 8 * mm))
    if vermerk:
        el.append(Paragraph(vermerk.replace("\n", "<br/>"), normal))
        el.append(Spacer(1, 8 * mm))
    el.append(Paragraph("Ohne Berechnung. Die Ware bleibt bis zur vollständigen "
                        "Bezahlung Eigentum des Lieferanten.", normal))
    el.append(Spacer(1, 16 * mm))
    sig = Table([["_________________________", "", "_________________________"],
                 ["Datum, Unterschrift Lieferant", "",
                  "Datum, Unterschrift Empfänger"]],
                colWidths=[65 * mm, 20 * mm, 65 * mm])
    sig.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 8)]))
    el.append(sig)
    doc.build(el)


# ---------------------------------------------------------------------------
# Kleine Bausteine (KPI-Karte, Bestandsbalken)
# ---------------------------------------------------------------------------
class KpiCard(QFrame):
    def __init__(self, label, value="", accent="#217346"):
        super().__init__()
        self.setObjectName("kpiCard")
        if accent == "#217346":
            accent = "palette(link)"
        self.setStyleSheet(
            "QFrame#kpiCard { border:1px solid palette(mid);"
            f" border-top:3px solid {accent}; border-radius:8px; }}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 10)
        self.lbl = QLabel(label)
        self.lbl.setStyleSheet("color:palette(placeholder-text); font-size:10.5px; background:transparent;")
        self.val = QLabel(value)
        self.val.setStyleSheet("color:palette(text); font-family:'IBM Plex Mono', "
                               "Consolas, monospace; font-size:20px; "
                               "font-weight:600; background:transparent;")
        lay.addWidget(self.lbl)
        lay.addWidget(self.val)

    def set_value(self, text):
        self.val.setText(text)


def stock_widget(qty, minb):
    """Zahl + kleiner Bestandsbalken (grün = ok, rot = unter Mindestbestand)."""
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(6)
    h.addWidget(QLabel("∞" if qty is None else f"{qty:g}"))
    if qty is not None and minb is not None:
        bar = QProgressBar()
        bar.setFixedSize(60, 6)
        bar.setRange(0, 100)
        bar.setValue(min(100, int(qty / minb * 100)) if minb > 0 else 100)
        low = qty < minb
        farbe = "#e05c5c" if low else "#4caf7d"
        bar.setStyleSheet(
            "QProgressBar { background:#333333; border:none; border-radius:3px;}"
            f" QProgressBar::chunk {{ background:{farbe}; border-radius:3px; }}")
        h.addWidget(bar)
    h.addStretch()
    return w


def status_text(bestand, minb):
    if bestand is None:
        return "Unbegrenzt", "#8a8a8a"
    if bestand <= 0:
        return "Leer", "#e05c5c"
    if minb is not None and bestand < minb:
        return "Unterbestand", "#d9a441"
    return "OK", "#4caf7d"


def _kpi_row(labels_werte):
    """Eine Zeile KPI-Karten: [(label, wert, accent), ...]"""
    row = QHBoxLayout()
    for label, wert, accent in labels_werte:
        row.addWidget(KpiCard(label, wert, accent), 1)
    return row


# ---------------------------------------------------------------------------
# WWS-Tab
# ---------------------------------------------------------------------------
from wws.massenaktionen import BestandsMassenaktionen, auswahlschluessel


class WarenwirtschaftTab(BestandsMassenaktionen, QWidget):
    def resizeEvent(self, event):
        super().resizeEvent(event)
        from ui.stammdaten_splitview import SplitDetailManager
        for key in ('bestand_splitter', 'lagerort_splitter'):
            pane=getattr(self,key,None)
            if pane is not None:
                pane.setOrientation(Qt.Horizontal)
                for manager in pane.findChildren(SplitDetailManager):
                    manager.aktualisieren()

    def __init__(self, app, artikel=None, *, initial_refresh=True, server_supplier_source=None, server_inventory_source=None, server_journal_source=None, server_reports_source=None):
        super().__init__()
        self.app = app
        # Artikelverwaltung: Unterseite des Moduls (früher eigener Tab)
        self.artikel_tab = artikel
        self._server_supplier_source = server_supplier_source
        self._server_inventory_source = server_inventory_source
        self._server_journal_source = server_journal_source
        self._server_reports_source = server_reports_source
        # Modulweite App-Referenz (für _aktueller_benutzer im Journal)
        if server_supplier_source is None:
            WarenwirtschaftTab._app_ref = app
        self._build_ui()
        if server_supplier_source is not None:
            self._initial_refresh_pending = False
            return
        # Bestandsabgleich bleibt beim Start erhalten (Datenintegrität).
        # Nur die teure Anzeige aller Unterseiten wird bei Bedarf gefüllt.
        sync_bestaende()
        self._initial_refresh_pending = not initial_refresh
        if initial_refresh:
            self.refresh()

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.sub = QTabWidget()
        self.sub.setObjectName("segmented")
        outer.addWidget(self.sub)
        # 'Artikel' immer als erste Unterseite: In der Simpel-Ansicht
        # ist sie die einzige, in der erweiterten steht sie vorne.
        if self.artikel_tab is not None:
            self.sub.addTab(self.artikel_tab, "Artikel")
        if self._server_supplier_source is not None:
            # Bestand/Lagerorte/Reports/Journal require their authoritative
            # services. Never instantiate local storage-backed controllers.
            if self._server_inventory_source is not None:
                self._build_bestand()
                self._build_lagerorte()
            self._build_lieferanten()
            if self._server_reports_source is not None:self._build_reports()
            if self._server_journal_source is not None:
                self._build_journal()
            return
        self._build_bestand()
        self._build_lagerorte()
        self._build_lieferanten()
        self._build_reports()
        self._build_journal()

    # ------------------------------------------------------- Lieferanten
    def _build_lieferanten(self):
        """Tab 'Lieferanten' (Stammdaten wie Kundenverwaltung)."""
        from ww_lieferanten import LieferantenPanel
        self.panel_lieferanten = LieferantenPanel(self.app, data_source=self._server_supplier_source)
        self.sub.addTab(self.panel_lieferanten, "Lieferanten")

    # ------------------------------------------------------------ Bestand
    def _build_bestand(self):
        server = getattr(self, "_server_inventory_source", None) is not None
        w = QWidget(); v = QVBoxLayout(w)
        from ui.tabellen_seitenlayout import tabellen_seitenrand
        w.setProperty("wwsListenSeite", True)
        w.setAttribute(Qt.WA_StyledBackground, True)
        tabellen_seitenrand(v)

        # ---- Aktionsleiste, Zeile 1: Filter + Suche + Lagerwert ----
        row1 = QHBoxLayout()
        row1.addWidget(QLabel("Lagerort:"))
        self.bestand_loc = QComboBox()
        self.bestand_loc.setProperty("glasSuchfeld", True)
        self.bestand_loc.setMinimumWidth(180)
        self.bestand_loc.currentIndexChanged.connect(self.refresh_bestand)
        row1.addWidget(self.bestand_loc)
        self.e_search = QLineEdit()
        self.e_search.setProperty("glasSuchfeld", True)
        self.e_search.setPlaceholderText("Artikel suchen …")
        self.e_search.setMinimumWidth(110)
        self.e_search.setMaximumWidth(320)
        self.e_search.textChanged.connect(self.refresh_bestand)
        row1.addWidget(self.e_search, 1)
        row1.addStretch(1)
        self.lbl_bestandsauswahl = QLabel("")
        self.lbl_bestandsauswahl.hide()
        row1.addWidget(self.lbl_bestandsauswahl)
        from PySide6.QtWidgets import QToolButton, QMenu
        self.b_bestandsauswahl = QToolButton()
        self.b_bestandsauswahl.setText("Massenaktionen")
        self.b_bestandsauswahl.setToolTip("Mehrere Artikel mit Strg oder Umschalt markieren")
        self.b_bestandsauswahl.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self.b_bestandsauswahl)
        self._bestandsaktionen = {}
        for label, feld in self._bestand_bulk_aktionen():
            aktion = menu.addAction(label)
            aktion.triggered.connect(lambda _checked=False, key=feld: self._bestand_bulk_ausfuehren(key))
            self._bestandsaktionen[feld] = aktion
        if server:
            retry=menu.addAction("Offene Massenaktion erneut senden …")
            retry.triggered.connect(lambda _checked=False:self._bestand_bulk_ausfuehren("retry"))
            retry.setVisible(False);retry.setEnabled(False);self._bestandsaktionen["retry"]=retry
        self.b_bestandsauswahl.setMenu(menu)
        self.b_bestandsauswahl.setEnabled(False)
        self.b_bestandsauswahl.setVisible(not server)
        row1.addWidget(self.b_bestandsauswahl)
        self.lbl_wert = QLabel("")
        row1.addWidget(self.lbl_wert)
        v.addLayout(row1)

        # ---- Aktionsleiste, Zeile 2: Artikel-Aktionen ----
        # Diese Buttons existieren parallel im Ribbon (Tab 'Bestand');
        # im Ribbon-Modus mit ausgeklapptem Band werden sie über das
        # '_dyn'-Markierung + app._hide_native_buttons_for() ausge-
        # blendet, damit kein Befehl doppelt sichtbar ist.
        row2 = QHBoxLayout()
        self.lbl_akt_dyn = QLabel("Artikel:")
        self.lbl_akt_dyn.setProperty("_dyn", True)
        row2.addWidget(self.lbl_akt_dyn)
        self.b_neu = QPushButton("Artikel anlegen …")
        self.b_neu.setProperty("class", "secondary")
        self.b_neu.setProperty("_dyn", True)
        self.b_neu.setToolTip("Neuen Artikel mit allen Eigenschaften "
                              "anlegen (Dialog)")
        self.b_neu.clicked.connect(self._artikel_neu_dialog)
        row2.addWidget(self.b_neu)
        self.b_bearbeiten = QPushButton("Bearbeiten …")
        self.b_bearbeiten.setProperty("class", "ghost")
        self.b_bearbeiten.setProperty("_dyn", True)
        self.b_bearbeiten.setEnabled(False)
        self.b_bearbeiten.setToolTip("Gewählten Artikel bearbeiten. Erst "
                                     "verfügbar, sobald ein Artikel "
                                     "ausgewählt ist.")
        self.b_bearbeiten.clicked.connect(self._artikel_bearbeiten_dialog)
        row2.addWidget(self.b_bearbeiten)
        self.b_eti = QPushButton("Etiketten drucken")
        self.b_eti.setProperty("class", "ghost")
        self.b_eti.setProperty("_dyn", True)
        self.b_eti.setEnabled(False)
        self.b_eti.setToolTip("Erst verfügbar, sobald ein Artikel "
                              "ausgewählt ist.")
        self.b_eti.clicked.connect(self._etikett_drucken)
        row2.addWidget(self.b_eti)
        self.b_min = QPushButton("Mindestbestand festlegen")
        self.b_min.setProperty("class", "ghost")
        self.b_min.setProperty("_dyn", True)
        self.b_min.setEnabled(False)
        self.b_min.setToolTip("Erst verfügbar, sobald ein Artikel "
                              "ausgewählt ist.")
        self.b_min.clicked.connect(self._set_min)
        row2.addWidget(self.b_min)
        self.b_foto = QPushButton("Artikelfoto …")
        self.b_foto.setProperty("class", "ghost")
        self.b_foto.setProperty("_dyn", True)
        self.b_foto.setEnabled(False)
        self.b_foto.setToolTip(
            "Foto wählen, das an der Kasse statt des Platzhalters "
            "angezeigt wird. Erst verfügbar, sobald ein Artikel "
            "ausgewählt ist.")
        self.b_foto.clicked.connect(self._artikel_foto)
        row2.addWidget(self.b_foto)
        row2.addStretch()
        v.addLayout(row2)

        # ---- Aktionsleiste, Zeile 3: Buchungen als Buttons mit eigenem
        #      Fenster (statt Untertabs). '_dyn'-Markierung:
        #      app._hide_native_buttons_for() blendet die Zeile im
        #      Ribbon-Modus aus, solange das Band dieselben Befehle
        #      zeigt (Gruppen 'Buchungen' + 'Lieferscheine' im Modul-
        #      und Bestand-Band). ----
        row3 = QHBoxLayout()
        self.lbl_buch_dyn = QLabel("Buchungen:")
        self.lbl_buch_dyn.setProperty("_dyn", True)
        row3.addWidget(self.lbl_buch_dyn)
        self.b_umlag = QPushButton("Umlagerung …")
        self.b_umlag.setProperty("class", "secondary")
        self.b_umlag.setProperty("_dyn", True)
        self.b_umlag.setToolTip("Bestand zwischen Lagerorten umbuchen")
        self.b_umlag.clicked.connect(self._umlagerung_dialog)
        row3.addWidget(self.b_umlag)
        if server:
            self.b_inventur_preview=QPushButton("Inventur prüfen")
            self.b_inventur_preview.setProperty("class","secondary")
            self.b_inventur_preview.clicked.connect(self._inventur_dialog)
            self.b_inventur_preview.hide();row3.addWidget(self.b_inventur_preview)
        self.b_eingang = QPushButton("Wareneingang …")
        self.b_eingang.setProperty("class", "secondary")
        self.b_eingang.setProperty("_dyn", True)
        self.b_eingang.clicked.connect(self._eingang_dialog)
        row3.addWidget(self.b_eingang)
        self.b_ausgang = QPushButton("Warenausgang …")
        self.b_ausgang.setProperty("class", "secondary")
        self.b_ausgang.setProperty("_dyn", True)
        self.b_ausgang.clicked.connect(self._ausgang_dialog)
        row3.addWidget(self.b_ausgang)
        row3.addSpacing(16)
        self.b_lieferschein = QPushButton("Lieferschein …")
        self.b_lieferschein.setProperty("class", "secondary")
        self.b_lieferschein.setProperty("_dyn", True)
        self.b_lieferschein.setToolTip(
            "Freien Lieferschein erstellen (Lagerort + Positionen)")
        self.b_lieferschein.clicked.connect(self._lieferschein_dialog)
        row3.addWidget(self.b_lieferschein)
        self.b_ls_verwalten = QPushButton("Lieferscheine verwalten …")
        self.b_ls_verwalten.setProperty("class", "ghost")
        self.b_ls_verwalten.setProperty("_dyn", True)
        self.b_ls_verwalten.setToolTip(
            "Bestehende Lieferscheine ansehen und PDF erneut exportieren. "
            "Lieferscheine aus Aufträgen erscheinen in der Belegübersicht.")
        self.b_ls_verwalten.clicked.connect(self._ls_verwalten)
        row3.addWidget(self.b_ls_verwalten)
        row3.addStretch()
        v.addLayout(row3)

        # Bestandstabelle: Elternzeile pro Artikel + Kindzeilen je Lagerort
        # Spalten 6 (Kategorie) + 7 (POS) per Doppelklick editierbar
        self.t_bestand = QTreeWidget()
        self.t_bestand.setProperty("wwsListenTabelle", True)
        self.t_bestand.setColumnCount(8)
        self.t_bestand.setHeaderLabels(["Artikel / Lagerort", "Bestand",
                                        "Mindestbestand", "Status",
                                        "Lagerwert (EK)", "Foto",
                                        "Kategorie", "Kasse (POS)"])
        self.t_bestand.setAlternatingRowColors(True)
        from ui.responsive_tables import dynamische_spalten
        dynamische_spalten(self.t_bestand, mindestbreite=98)
        self.t_bestand.setRootIsDecorated(True)
        self.t_bestand.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.t_bestand.setSelectionMode(QAbstractItemView.ExtendedSelection)
        if not server:
            attach_standard_context_menu(self.t_bestand, actions=[
                (label, lambda key=feld: self._bestand_bulk_ausfuehren(key),
                 lambda key=feld: bool(self._bestandschluessel()) and self._bestand_bulk_darf(key))
                for label, feld in self._bestand_bulk_aktionen()
            ])
            self.t_bestand.itemSelectionChanged.connect(self._bestand_sel_changed)
            self.t_bestand.viewport().installEventFilter(self)
            self.t_bestand.itemChanged.connect(self._bestand_zelle_geaendert)
            # Gleiche Edit-Triggers wie die funktionierenden Bäume
            # (Artikel/Belege): Doppelklick oder F2/Enter startet die
            # Zell-Editierung, außerhalb des Edit-Modus gehen Enter/Entf
            # an attach_keyboard_navigation (unten).
            self.t_bestand.setEditTriggers(
                QAbstractItemView.DoubleClicked
                | QAbstractItemView.EditKeyPressed)
            editable_columns(self.t_bestand)
            # Rechtsklick -> Spalten ein-/ausblenden (persistiert)
            try:
                from ui.spalten_wahl import installiere_spaltenwahl
                installiere_spaltenwahl(self.t_bestand, "wws.bestand")
            except Exception:
                pass
            # Tastatur wie in Kunden/Belegen: Enter lädt den Artikel in die
            # Artikelverwaltung, Entf löscht ihn über denselben Pfad
            # (Bestätigung + Undo). Die Zell-Editierung (F6/EditKey)
            # bleibt unangetastet.
            from ui.context_menu import attach_keyboard_navigation
            attach_keyboard_navigation(
                self.t_bestand,
                on_open=self._bestand_artikel_laden,
                on_delete=self._bestand_artikel_loeschen)
        else:
            from wws.server_inventory_bulk_binding import sync,selection,permitted
            self.t_bestand.itemSelectionChanged.connect(lambda:sync(self))
            attach_standard_context_menu(self.t_bestand,actions=[(label,lambda key=feld:self._bestand_bulk_ausfuehren(key),lambda key=feld:bool(selection(self)) and permitted(self,key)) for label,feld in self._bestand_bulk_aktionen()])
            self.t_bestand.setHeaderLabels(["Artikel / Lagerort", "Bestand", "Reserviert", "Verfügbar", "", "", "", ""])
            for col in range(4,8): self.t_bestand.setColumnHidden(col, True)
            for button in (self.b_neu, self.b_bearbeiten, self.b_eti, self.b_min, self.b_foto, self.b_umlag, self.b_eingang, self.b_ausgang, self.b_lieferschein, self.b_ls_verwalten):
                button.setEnabled(False); button.hide()
            self.lbl_akt_dyn.hide(); self.lbl_buch_dyn.hide()
        # Erweiterter Modus: identische Artikeldetails wie in der
        # vereinfachten Artikelverwaltung, rechts neben der Tabelle.
        # Der vollständige Formularbereich wird erst bei erster Auswahl
        # erzeugt; ein Tabwechsel bleibt dadurch kostengünstig.
        self.bestand_splitter = QSplitter(Qt.Horizontal)
        self.bestand_splitter.setChildrenCollapsible(False)
        self.bestand_splitter.setHandleWidth(2)
        self.t_bestand.setMinimumWidth(280)
        self.bestand_splitter.addWidget(self.t_bestand)
        self.bestand_detail_host = QWidget()
        self.bestand_detail_layout = QVBoxLayout(self.bestand_detail_host)
        self.bestand_detail_layout.setContentsMargins(6, 2, 6, 0)
        self.bestand_detail_layout.setSpacing(0)
        self.bestand_splitter.addWidget(self.bestand_detail_host)
        from ui.stammdaten_splitview import splitter_absichern
        splitter_absichern(self.bestand_splitter, table_minimum=770)
        self.bestand_splitter.setStretchFactor(0, 11)
        self.bestand_splitter.setStretchFactor(1, 10)
        self.bestand_detail_host.setMinimumWidth(0)
        self.bestand_detail_host.setVisible(False)
        from ui.stammdaten_splitview import installiere_detailfenster
        if not server:
            self.bestand_detail_manager = installiere_detailfenster(
                self.bestand_splitter, self.t_bestand, self.bestand_detail_host,
                titel='Artikelbestand bearbeiten')
        self._bestand_detail_editor = None
        v.addWidget(self.bestand_splitter, 1)
        self.sub.addTab(w, "Bestand")

    def eventFilter(self, obj, event):
        """Freier Platz in der Bestandsliste hebt die Auswahl samt Detailansicht auf."""
        tree = getattr(self, "t_bestand", None)
        # Beim Qt-Shutdown kann das C++-Widget bereits gelöscht sein,
        # obwohl das Python-Attribut noch auf den Wrapper verweist.
        try:
            from shiboken6 import isValid
            viewport = tree.viewport() if tree is not None and isValid(tree) else None
        except RuntimeError:
            viewport = None
        if (viewport is not None and obj is viewport
                and event.type() == QEvent.MouseButtonPress
                and tree.itemAt(event.position().toPoint()) is None):
            self.t_bestand.clearSelection()
            self.t_bestand.setCurrentItem(None)
            self._bestand_detail_anzeigen(None)
        return super().eventFilter(obj, event)

    def ansichtszustand(self, modus):
        """Suchtext und eindeutigen Artikel über beide WWS-Darstellungen sichern.

        Der Lagerortfilter bleibt in der Bestand-Ansicht erhalten; im
        einfachen Artikelstamm existiert kein Lagerortselektor.
        """
        if modus == "simpel":
            editor = self.artikel_tab
            if editor is None:
                return {"name": "", "suche": ""}
            rows = editor.tree.selectedItems()
            return {"name": rows[0].text(0) if rows else "",
                    "suche": editor.e_search.text()}
        rows = self.t_bestand.selectedItems()
        node = rows[0] if rows else None
        if node is not None and node.parent() is not None:
            node = node.parent()
        return {"name": node.text(0) if node is not None else "",
                "suche": self.e_search.text(),
                "lagerort": self.bestand_loc.currentData()}

    def ansichtszustand_uebernehmen(self, modus, zustand):
        """Beim Moduswechsel denselben Filter und denselben Artikel anzeigen."""
        if not zustand:
            return
        name = str(zustand.get("name") or "")
        suche = str(zustand.get("suche") or "")
        if modus == "simpel":
            editor = self.artikel_tab
            if editor is None:
                return
            suchtext_geaendert = editor.e_search.text() != suche
            with QSignalBlocker(editor.e_search):
                editor.e_search.setText(suche)
            # 'refresh' lädt gefilterte Zeilen, die ursprüngliche Auswahl
            # aus dem versteckten Panel darf nicht den Wechsel überlagern.
            editor._original_name = name or None
            if suchtext_geaendert:
                editor.refresh()
            treffer = editor.tree.findItems(name, Qt.MatchExactly, 0) if name else []
            if treffer:
                editor.tree.setCurrentItem(treffer[0])
                editor.load_selected()
            else:
                editor.tree.clearSelection()
                editor._panel_zu()
        else:
            suchtext_geaendert = self.e_search.text() != suche
            with QSignalBlocker(self.e_search):
                self.e_search.setText(suche)
            # Lagerort-Filtrierung bleibt unverändert, da sie in der
            # Simpel-Ansicht kein Gegenstück hat.
            if suchtext_geaendert:
                self.refresh_bestand()
            treffer = self.t_bestand.findItems(name, Qt.MatchExactly, 0) if name else []
            if treffer:
                self.t_bestand.setCurrentItem(treffer[0])
            else:
                self.t_bestand.clearSelection()
                self._bestand_detail_anzeigen(None)

    def _open_lagerorte_tab(self):
        """Springt in den eigenen 'Lagerorte'-Untertab."""
        for i in range(self.sub.count()):
            if self.sub.tabText(i) == "Lagerorte":
                self.sub.setCurrentIndex(i)
                return

    def _dyn_aktions_buttons(self):
        """Alle Widgets der dynamischen Aktionszeilen. Hängt die
        app._hide_native_buttons_for() im Ribbon-Modus aus, solange das
        Band dieselben Befehle zeigt (Artikel-Aktionen der Bestand-
        Seite plus die Buchungen-/Lieferschein-Zeile: die Gruppen
        'Buchungen' und 'Lieferscheine' stecken im Modul- UND im
        Bestand-Band).

        WICHTIG: Explizite Attribute statt findChildren() – die
        Unterseiten-Widgets werden beim Einhängen in die Shell aus
        self.sub umgehängt (_subpages/wrap_in_scroll) und sind dann
        KEINE Nachfahren des WarenwirtschaftTab mehr.
        """
        return [w for w in (self.lbl_akt_dyn, self.b_neu,
                            self.b_bearbeiten, self.b_eti, self.b_min,
                            self.b_foto,
                            # Zeile 3: Buchungen + Lieferscheine
                            self.lbl_buch_dyn, self.b_umlag,
                            self.b_eingang, self.b_ausgang,
                            self.b_lieferschein, self.b_ls_verwalten)
                if w is not None]

    def _dyn_unterseiten_widgets(self):
        """Als '_dyn' markierte Widgets der UNTERSEITEN (Lagerorte,
        WWS-Reports). Nicht self.findChildren(): Die Seiten werden beim
        Einhängen in die Ribbon-Shell aus self.sub umgehängt und sind
        dann keine Nachfahren des Tabs mehr - deshalb über die
        gespeicherten Seiten-Container suchen (Objekt-Identität bleibt
        beim Re-Parenting erhalten). Die Bestand-Seite bleibt bewusst
        draußen: Ihre Zeilen laufen über _dyn_aktions_buttons().
        """
        gef = []
        for page in (getattr(self, "_page_lagerorte", None),
                     getattr(self, "_page_reports", None)):
            if page is None:
                continue
            for kind in (QLabel, QPushButton):
                for w in page.findChildren(kind):
                    if w.property("_dyn") and w not in gef:
                        gef.append(w)
        return gef

    def _bestand_detail_anzeigen(self, art):
        """Beim einmaligen Anklicken Artikelformular rechts öffnen.

        Verwendet dieselbe formular- und speicherfähige Detailansicht wie
        die einfache WWS. Ein neues Editorobjekt wird nur bei der ersten
        Auswahl erstellt; dessen Liste bleibt unsichtbar und die WWS-
        Bestandsliste bleibt links die einzige Artikeltabelle.
        """
        if art is None:
            self.bestand_detail_host.hide()
            return
        if self._bestand_detail_editor is None:
            from tabs.artikelverwaltung_tab import ArtikelverwaltungTab
            # Konstruktor setzt app.refresh_artikelverwaltung. Der neue
            # Editor ist ausschließlich für die WWS-Detailansicht; die
            # öffentliche Refresh-Anbindung des echten Artikel-Tabs
            # muss unbedingt unverändert bleiben.
            original_refresh = getattr(self.app, "refresh_artikelverwaltung", None)
            editor = ArtikelverwaltungTab(self.app)
            if original_refresh is not None:
                self.app.refresh_artikelverwaltung = original_refresh
            self._bestand_detail_editor = editor
            editor.panel.setParent(self.bestand_detail_host)
            editor.panel.setMinimumWidth(320)
            self.bestand_detail_layout.addWidget(editor.panel, 1)
            # panel wurde aus dem ursprünglichen QSplitter ausgehängt:
            # seine Auf/Zu-Methoden dürfen den alten Splitter nicht nutzen.
            def zeigen():
                editor.panel.show()
                editor._aktualisiere_bearbeitungsaktionen()
            editor._panel_auf = zeigen
            editor._panel_zu = lambda: editor.panel.hide()
            editor.b_save.clicked.connect(self._bestand_nach_speichern)
        editor = self._bestand_detail_editor
        self.bestand_detail_host.show()
        name = str(art.get("name") or "")
        if editor.e_search.text():
            editor.e_search.blockSignals(True)
            editor.e_search.clear()
            editor.e_search.blockSignals(False)
            editor.refresh()
        matches = editor.tree.findItems(name, Qt.MatchExactly, 0)
        if not matches:
            editor.refresh()
            matches = editor.tree.findItems(name, Qt.MatchExactly, 0)
        if matches:
            editor.tree.setCurrentItem(matches[0])
            editor.load_selected()
            editor.panel.show()
        if self.bestand_splitter.sizes()[1] < 200:
            self.bestand_splitter.setSizes([620, 560])

    def _bestand_nach_speichern(self):
        # Signale beim Aktualisieren nicht als neue Auswahl interpretieren.
        self.refresh_bestand()
        editor = self._bestand_detail_editor
        if editor and editor._original_name:
            for i in range(self.t_bestand.topLevelItemCount()):
                item = self.t_bestand.topLevelItem(i)
                if item.text(0) == editor._original_name:
                    self.t_bestand.setCurrentItem(item)
                    break

    def _bestand_sel_changed(self):
        """Artikel-Aktionen farblich erkennbar aktivieren, sobald ein
        Artikel ausgewählt ist (ghost/grau -> secondary/grün). Die
        Band-Buttons folgen über das 'wws.artikel_gewaehlt'-Prädikat
        (Ribbon-Refresh nachziehen)."""
        auswahl = self._bestandschluessel()
        anzahl = len(auswahl)
        self.lbl_bestandsauswahl.setText(f"{anzahl} Artikel ausgewählt")
        self.lbl_bestandsauswahl.setVisible(anzahl > 0)
        for feld, aktion in self._bestandsaktionen.items():
            aktion.setEnabled(bool(auswahl) and self._bestand_bulk_darf(feld))
        self.b_bestandsauswahl.setEnabled(any(a.isEnabled() for a in self._bestandsaktionen.values()))
        art = self._sel_artikel(quiet=True)
        self._bestand_detail_anzeigen(art)
        hat = art is not None
        for b in (self.b_eti, self.b_min, self.b_foto, self.b_bearbeiten):
            b.setEnabled(hat)
        if hat:
            name = art.get("name", "")
            self.b_eti.setText(f"Etiketten drucken – {name[:24]}")
            self.b_min.setText(f"Mindestbestand – {name[:24]}")
            self.b_foto.setText(f"Artikelfoto – {name[:24]}")
            self.b_bearbeiten.setText(f"Bearbeiten – {name[:24]}")
        else:
            self.b_eti.setText("Etiketten drucken")
            self.b_min.setText("Mindestbestand festlegen")
            self.b_foto.setText("Artikelfoto …")
            self.b_bearbeiten.setText("Bearbeiten …")
        for b in (self.b_eti, self.b_min, self.b_foto, self.b_bearbeiten):
            b.setProperty("class", "secondary" if hat else "ghost")
            b.style().unpolish(b)
            b.style().polish(b)
        # Ribbon-Buttons (enabled_key) ohne Poll-Timer nachziehen
        app = getattr(self, "app", None)
        if app is not None and hasattr(app, "_ribbon_buttons_aktualisieren"):
            app._ribbon_buttons_aktualisieren()

    def set_server_inventory_source(self, source):
        if getattr(self, "_server_inventory_source", None) is None or source is None:
            raise ValueError("Keine Server-Lageransicht.")
        self._server_inventory_source = source
        self.refresh_server_inventory()

    def refresh_server_inventory(self):
        if getattr(self, "_server_inventory_source", None) is not None:
            self._fill_loc_combo()
            self.refresh_bestand()
            self._refresh_loc_list()

    def _fill_loc_combo(self):
        if getattr(self, "_server_inventory_source", None) is not None:
            from wws.server_inventory_view import fill_sites
            return fill_sites(self)
        orte = load_lagerorte()
        cur = self.bestand_loc.currentData()
        self.bestand_loc.blockSignals(True)
        self.bestand_loc.clear()
        self.bestand_loc.addItem("Alle Lagerorte", "all")
        for o in orte:
            self.bestand_loc.addItem(o["name"], o["id"])
        if cur and self.bestand_loc.findData(cur) >= 0:
            self.bestand_loc.setCurrentIndex(self.bestand_loc.findData(cur))
        elif self.bestand_loc.count() > 1:
            # Hauptlager vorauswählen (erster Lagerort)
            self.bestand_loc.setCurrentIndex(1)
        self.bestand_loc.blockSignals(False)

    # ------------------------------------------------------- Lagerorte-Tab
    def _build_lagerorte(self):
        """Eigener Untertab 'Lagerorte': Liste + Detailformular mit
        Anschrift, Kontakt, Eigenschaften und Bestand je Ort."""
        server = getattr(self, "_server_inventory_source", None) is not None
        w = QWidget(); v = QVBoxLayout(w)
        from ui.tabellen_seitenlayout import tabellen_seitenrand
        w.setProperty("wwsListenSeite", True)
        w.setAttribute(Qt.WA_StyledBackground, True)
        tabellen_seitenrand(v)
        split = QSplitter(Qt.Horizontal)

        zeile = QHBoxLayout()
        zeile.addWidget(QLabel("Suchen:"))
        self.loc_suche = QLineEdit()
        self.loc_suche.setProperty("glasSuchfeld", True)
        self.loc_suche.setPlaceholderText("Lagerort, Typ oder Ort …")
        self.loc_suche.setMinimumWidth(110)
        self.loc_suche.setMaximumWidth(320)
        self.loc_suche.setAccessibleName("Lagerorte durchsuchen")
        zeile.addWidget(self.loc_suche, 1)
        zeile.addStretch(1)
        v.addLayout(zeile)
        self._loc_filter = ""
        self._loc_neu = False
        self.t_locs = QTreeWidget()
        self.t_locs.setProperty("wwsListenTabelle", True)
        self.t_locs.setColumnCount(3)
        self.t_locs.setHeaderLabels(["Name", "Typ", "Status"])
        self.t_locs.setRootIsDecorated(False)
        self.t_locs.setAlternatingRowColors(True)
        from ui.responsive_tables import dynamische_spalten
        dynamische_spalten(self.t_locs, mindestbreite=95)
        editable_columns(self.t_locs)
        if not server:
            try:
                from ui.spalten_wahl import installiere_spaltenwahl
                installiere_spaltenwahl(self.t_locs, "wws.lagerorte")
            except Exception:
                pass
            self.t_locs.itemSelectionChanged.connect(self._loc_select)
            # Entf entfernt den gewählten Lagerort (mit Schutz-Dialogen aus
            # _loc_remove); Enter ist hier schon 'Details laden' (Auswahl).
            from ui.context_menu import attach_keyboard_navigation
            attach_keyboard_navigation(self.t_locs,
                                       on_open=self._loc_oeffnen, on_delete=self._loc_remove)
        # Die Tabelle ist die linke Splitseite; der Standardrahmen wird
        # nur um den gemeinsamen Splitter gezeichnet.
        split.addWidget(self.t_locs)

        # -- Rechts: Detailformular --
        rechts = QWidget(); rv = QVBoxLayout(rechts)
        rv.setContentsMargins(0, 0, 0, 0)
        gb_details = QGroupBox("Details des gewählten Lagerorts")
        form = QFormLayout(gb_details)
        form.setHorizontalSpacing(12)
        from ui.responsive_forms import DETAIL_FELDABSTAND
        form.setVerticalSpacing(DETAIL_FELDABSTAND)
        form.setLabelAlignment(Qt.AlignLeft)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.ld_name = QLineEdit()
        self.ld_typ = QComboBox()
        if server:self.ld_typ.addItem("")
        self.ld_typ.addItems(ORT_TYPEN)
        self.ld_adresse = QLineEdit()
        self.ld_adresse.setPlaceholderText("Straße und Hausnummer")
        self.ld_plz = QLineEdit()
        self.ld_plz.setFixedWidth(120)
        self.ld_ort = QLineEdit()
        self.ld_land = QLineEdit("Deutschland")
        self.ld_telefon = QLineEdit()
        self.ld_email = QLineEdit()
        self.ld_aktiv = QCheckBox("Aktiv (in Auswahl listen)")
        self.ld_aktiv.setChecked(True)
        self.ld_verkauf = QCheckBox(
            "Verkaufsort (POS-Verkäufe werden hier gebucht)")
        self.ld_notizen = QPlainTextEdit()
        self.ld_notizen.setFixedHeight(64)
        self.ld_notizen.setPlaceholderText("Interne Notizen zum Lagerort …")
        form.addRow("Name:", self.ld_name)
        form.addRow("Typ:", self.ld_typ)
        form.addRow("Adresse:", self.ld_adresse)
        zeile_plz = QHBoxLayout()
        zeile_plz.setSpacing(8)
        zeile_plz.addWidget(self.ld_plz)
        zeile_plz.addWidget(QLabel("Ort:"))
        zeile_plz.addWidget(self.ld_ort, 1)
        form.addRow("PLZ:", zeile_plz)
        form.addRow("Land:", self.ld_land)
        form.addRow("Telefon:", self.ld_telefon)
        form.addRow("E-Mail:", self.ld_email)
        form.addRow("", self.ld_aktiv)
        form.addRow("", self.ld_verkauf)
        form.addRow("Notizen:", self.ld_notizen)
        self.ld_bestand = QLabel("")
        self.ld_bestand.setStyleSheet("color:#8a8a8a; font-size:11px;")
        form.addRow("Lagerwert (EK):", self.ld_bestand)
        from ui.responsive_forms import form_scroll
        details = QWidget()
        details_layout = QVBoxLayout(details)
        details_layout.setContentsMargins(8, 8, 8, 0)
        details_layout.addWidget(gb_details)
        details_layout.addStretch()
        rv.addWidget(form_scroll(details, rahmen=False, detail=True), 1)
        from ui.stammdaten_splitview import abschlussleiste
        bottom, self.b_loc_save_bottom, self.b_loc_del_bottom = abschlussleiste(
            rechts, speichern=self._loc_save_details, loeschen=self._loc_remove)
        rv.addLayout(bottom)
        from ui.stammdaten_splitview import splitter_absichern, DetailEditMode
        self.lagerort_edit_mode=DetailEditMode(rechts, direkt=True,
                    on_save=self._loc_save_details,on_cancel=self._loc_select)
        split.addWidget(rechts)
        splitter_absichern(split, table_minimum=300)
        self.lagerort_splitter=split
        from ui.stammdaten_splitview import installiere_detailfenster
        self.lagerort_detail_manager = installiere_detailfenster(
            split, self.t_locs, rechts, titel='Lagerort bearbeiten', edit_mode=self.lagerort_edit_mode,
            can_edit=lambda: self._loc_neu or bool(self.t_locs.selectedItems()),
            leer_klick_geschlossen=self._loc_select)
        self.lagerort_detail_manager.set_detail_requested(False)
        self.loc_suche.textChanged.connect(self._loc_filter_wechseln)
        if server:
            self.t_locs.setColumnHidden(1, True)
            from wws.server_site_details_binding import context
            self.lagerort_detail_manager.can_edit = lambda: context(self) is not None and getattr(self,"_server_site_record",None) is not None
            self.t_locs.itemSelectionChanged.connect(self._loc_select)
            self.ld_verkauf.setToolTip("Zentrale POS-Lagerortzuordnung noch nicht verfügbar")
            rechts.hide()
        if not server:
            attach_standard_context_menu(self.t_locs, actions=[
            ("Bearbeiten", self._loc_oeffnen, lambda: bool(self.t_locs.selectedItems())),
            ("Neuer Lagerort …", self._loc_add),
        ])
        split.setSizes([320, 560])
        v.addWidget(split, 1)
        self._page_lagerorte = w   # für _dyn_unterseiten_widgets()
        self.sub.addTab(w, "Lagerorte")

    def _loc_erlaubt(self, key):
        if getattr(self, "_server_inventory_source", None) is not None:
            return False
        session = getattr(self.app, "session", None)
        return session is None or session.darf_aktion(key)

    def _loc_filter_wechseln(self, text):
        if getattr(self, "_server_inventory_source", None) is not None:
            if self.lagerort_edit_mode.is_dirty() or getattr(self.app,"_pending_write",None):
                with QSignalBlocker(self.loc_suche):self.loc_suche.setText(self._loc_filter)
                return
            self._loc_filter=text
            return self._refresh_loc_list()
        if not self.lagerort_edit_mode.pruefe_verlassen(self):
            with QSignalBlocker(self.loc_suche):
                self.loc_suche.setText(self._loc_filter)
            return
        self._loc_filter = text
        self._refresh_loc_list()

    def _loc_oeffnen(self):
        if getattr(self, "_server_inventory_source", None) is not None:
            if getattr(self,"_server_site_record",None):return self.lagerort_detail_manager.oeffnen()
            return False
        if self.t_locs.selectedItems():
            return self.lagerort_detail_manager.oeffnen()

    def _loc_select(self):
        if getattr(self, "_server_inventory_source", None) is not None:
            from wws.server_site_details_binding import load
            if self.lagerort_edit_mode.is_dirty() or getattr(self.app,"_pending_write",None):
                record=getattr(self,"_server_site_record",None)
                if record:
                    with QSignalBlocker(self.t_locs):
                        for i in range(self.t_locs.topLevelItemCount()):
                            item=self.t_locs.topLevelItem(i)
                            if item.data(0,Qt.UserRole)==record["site_id"]:self.t_locs.setCurrentItem(item);break
                if hasattr(self.app,"status"):self.app.status.setText("Lagerortdetails zuerst speichern oder per Aktualisieren verwerfen.")
                return False
            return load(self)
        self._loc_neu = False
        sel = self.t_locs.selectedItems()
        ort_id = sel[0].data(0, Qt.UserRole) if sel else None
        ort = next((o for o in load_lagerorte() if o["id"] == ort_id), None)
        if not ort:
            self.lagerort_detail_manager.set_detail_requested(False)
            self.lagerort_edit_mode.reset(bearbeitbar=False)
            return
        self._loc_form(ort)
        self.lagerort_detail_manager.set_detail_requested(True)

    def _loc_form(self, ort):
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        ort_id = ort.get("id")
        for wdg in (self.ld_name, self.ld_adresse, self.ld_plz, self.ld_ort,
                    self.ld_land, self.ld_telefon, self.ld_email,
                    self.ld_notizen):
            wdg.blockSignals(True)
        self.ld_name.setText(ort.get("name", ""))
        self.ld_typ.setCurrentText(ort.get("typ", "Lager"))
        self.ld_adresse.setText(ort.get("adresse", ""))
        self.ld_plz.setText(ort.get("plz", ""))
        self.ld_ort.setText(ort.get("ort", ""))
        self.ld_land.setText(ort.get("land", ""))
        self.ld_telefon.setText(ort.get("telefon", ""))
        self.ld_email.setText(ort.get("email", ""))
        self.ld_notizen.setPlainText(ort.get("notizen", ""))
        for wdg in (self.ld_name, self.ld_adresse, self.ld_plz, self.ld_ort,
                    self.ld_land, self.ld_telefon, self.ld_email,
                    self.ld_notizen):
            wdg.blockSignals(False)
        self.ld_aktiv.setChecked(bool(ort.get("aktiv", True)))
        self.ld_verkauf.setChecked(bool(ort.get("verkauf", False)))
        erlaubt = self._loc_erlaubt("wws.ort_details")
        self.lagerort_edit_mode.reset(bearbeitbar=erlaubt)
        self.b_loc_save_bottom.setEnabled(erlaubt)
        self.b_loc_del_bottom.setEnabled(not self._loc_neu and self._loc_erlaubt("wws.ort_loeschen"))
        if not ort_id:
            self.ld_bestand.setText("–")
            return
        # Bestand & Wert am Ort
        stamm = load_artikel()
        menge = sum(artikel_an_ort(a, ort_id) or 0 for a in stamm)
        wert = sum((artikel_an_ort(a, ort_id) or 0)
                   * a.get("ek_preis", 0) for a in stamm)
        self.ld_bestand.setText(
            f"{menge:g} Einheiten am Lagerort – Wert {wert:.2f} EUR")

    def _loc_save_details(self):
        """Formular -> Lagerort speichern (inkl. Typ- und Verkauf-Fokus)."""
        if getattr(self, "_server_inventory_source", None) is not None:
            from wws.server_site_details_binding import save
            return save(self)
        if not self._loc_erlaubt("wws.ort_neu" if self._loc_neu else "wws.ort_details"):
            return False
        sel = self.t_locs.selectedItems()
        if not self._loc_neu and not sel:
            return False
        ort_id = sel[0].data(0, Qt.UserRole) if sel else None
        name = self.ld_name.text().strip()
        if not name:
            QMessageBox.warning(self, "Lagerorte", "Name darf nicht leer sein.")
            return False
        orte = load_lagerorte()
        if any(o["name"].lower() == name.lower() and o["id"] != ort_id
               for o in orte):
            QMessageBox.warning(self, "Lagerorte", "Name bereits vergeben.")
            return False
        felder = {"name": name,
                  "typ": self.ld_typ.currentText(),
                  "adresse": self.ld_adresse.text().strip(),
                  "plz": self.ld_plz.text().strip(),
                  "ort": self.ld_ort.text().strip(),
                  "land": self.ld_land.text().strip(),
                  "telefon": self.ld_telefon.text().strip(),
                  "email": self.ld_email.text().strip(),
                  "aktiv": self.ld_aktiv.isChecked(),
                  "verkauf": self.ld_verkauf.isChecked(),
                  "notizen": self.ld_notizen.toPlainText().strip()}
        if self._loc_neu:
            ort_id = self._loc_anlegen(orte, felder)
            self._loc_filter = ""
            with QSignalBlocker(self.loc_suche):
                self.loc_suche.clear()
        else:
            update_lagerort(ort_id, felder)
        self._loc_neu = False
        self.lagerort_edit_mode.reset()
        self.refresh()
        for i in range(self.t_locs.topLevelItemCount()):
            zeile = self.t_locs.topLevelItem(i)
            if zeile.data(0, Qt.UserRole) == ort_id:
                self.t_locs.setCurrentItem(zeile)
                break
        self.app.statusBar().showMessage(
            f"Lagerort '{name}' gespeichert.", 3000)
        return True

    def _loc_add(self):
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        if not self._loc_erlaubt("wws.ort_neu") or not self.lagerort_edit_mode.pruefe_verlassen(self):
            return
        self.t_locs.clearSelection()
        self._loc_neu = True
        self._loc_form(dict(ORT_STANDARD))
        self.lagerort_detail_manager.set_detail_requested(True)
        self.lagerort_detail_manager.oeffnen()
        self.ld_name.setFocus()

    def _loc_anlegen(self, orte, felder):
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        neu = dict(ORT_STANDARD, id="l" + uuid.uuid4().hex[:8])
        neu.update(felder)
        orte.append(neu)
        save_lagerorte(orte)
        stamm = load_artikel()
        for a in stamm:
            if a.get("bestand") is not None:
                bo = a.get("bestand_orte")
                if not isinstance(bo, dict):
                    bo = {hauptlager_id(): a["bestand"] or 0}
                bo[neu["id"]] = 0
                a["bestand_orte"] = bo
        save_artikel(stamm)
        return neu["id"]

    def _loc_remove(self):
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        if (not self._loc_erlaubt("wws.ort_loeschen")
                or not self.lagerort_edit_mode.pruefe_verlassen(self)):
            return
        sel = self.t_locs.selectedItems()
        if not sel:
            return QMessageBox.information(self, "Lagerorte",
                                           "Bitte Lagerort auswählen.")
        ort_id = sel[0].data(0, Qt.UserRole)
        orte = load_lagerorte()
        if len(orte) <= 1:
            return QMessageBox.warning(self, "Lagerorte",
                                       "Mindestens ein Lagerort muss bleiben.")
        ort = next(o for o in orte if o["id"] == ort_id)
        rest = sum(artikel_an_ort(a, ort_id) or 0 for a in load_artikel())
        if rest > 0:
            if QMessageBox.question(
                    self, "Lagerort entfernen",
                    f"'{ort['name']}' hat noch {rest:g} Einheiten. "
                    f"Auf '{next(o['name'] for o in orte if o['id'] != ort_id)}' umbuchen?") != QMessageBox.Yes:
                return
        from application.lagerbewegung_service import LagerbewegungService
        try:
            LagerbewegungService().lagerort_entfernen(
                ort_id, umbuchung_erlaubt=rest > 0, benutzer=_aktueller_benutzer())
        except (ValueError, RuntimeError) as exc:
            return QMessageBox.warning(self, "Lagerorte", str(exc))
        self.refresh()
        self._extern_refresh()

    # --------------------------------------------------- Buchungs-Dialoge
    def _umlagerung_dialog(self):
        """Umlagerung als eigenes Fenster (statt Untertab)."""
        if getattr(self, "_server_inventory_source", None) is not None:
            from wws.server_transfer_binding import open_dialog
            return open_dialog(self)
        dlg = UmlagerungDialog(self)
        dlg.exec()
        self.refresh()
        self._extern_refresh()

    def _eingang_dialog(self):
        """Wareneingang als eigenes Fenster."""
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        dlg = WareneingangDialog(self)
        dlg.exec()
        self.refresh()
        self._extern_refresh()

    def _ausgang_dialog(self):
        """Warenausgang als eigenes Fenster."""
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        dlg = WarenausgangDialog(self)
        dlg.exec()
        self.refresh()
        self._extern_refresh()

    def _lieferschein_dialog(self):
        """Freien Lieferschein erstellen (eigenes Fenster, Lagerort +
        Positionseditor ohne Rabatt-Button)."""
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        from ui.lieferung_dialog import LieferungDialog
        dlg = LieferungDialog(self.app, None, self)
        if dlg.exec() == QDialog.Accepted:
            self.refresh()
            self._extern_refresh()

    def _ls_verwalten(self):
        """Bestehende Lieferscheine verwalten (eigenes Fenster)."""
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        dlg = LieferscheinListeDialog(self)
        dlg.exec()

    # ------------------------------ Erweiterte Band-Dialoge (Ribbon)
    # Die Dialoge leben in ww_ribbon_dialoge.py (lazy import -> kein
    # Zirkelimport); nach dem Schließen wird die Bestandsansicht
    # aufgefrischt.
    def _sel_name(self):
        art = self._sel_artikel(quiet=True)
        return art.get("name") if art else None

    def _duplizieren_dialog(self):
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        from ww_ribbon_dialoge import ArtikelDuplizierenDialog
        ArtikelDuplizierenDialog(self, self._sel_name()).exec()
        self.refresh()
        self._extern_refresh()

    def _preise_dialog(self):
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        from ww_ribbon_dialoge import PreiseDialog
        PreiseDialog(self, self._sel_name()).exec()
        self.refresh()
        self._extern_refresh()

    def _korrektur_dialog(self):
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        from ww_ribbon_dialoge import KorrekturDialog
        KorrekturDialog(self, self._sel_name()).exec()
        self.refresh()
        self._extern_refresh()

    def _inventur_dialog(self):
        if getattr(self, "_server_inventory_source", None) is not None:
            from wws.server_count_preview_binding import open_dialog
            return open_dialog(self)
        from ww_ribbon_dialoge import InventurDialog
        InventurDialog(self).exec()
        self.refresh()
        self._extern_refresh()

    def _charge_dialog(self):
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        from ww_ribbon_dialoge import ChargeMhdDialog
        ChargeMhdDialog(self, self._sel_name()).exec()
        self.refresh()
        self._extern_refresh()

    def _historie_dialog(self):
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        from ww_ribbon_dialoge import HistorieDialog
        HistorieDialog(self, self._sel_name()).exec()

    def _bestellung_dialog(self):
        if getattr(self, "_server_inventory_source", None) is not None:
            from wws.server_purchase_binding import open_dialog
            return open_dialog(self)
        from ww_ribbon_dialoge import BestellungDialog
        BestellungDialog(self).exec()
        self.refresh()
        self._extern_refresh()

    def _bestell_uebersicht_dialog(self):
        if getattr(self, "_server_inventory_source", None) is not None:
            from wws.server_purchase_binding import open_dialog
            return open_dialog(self,overview=True)
        from ww_ribbon_dialoge import BestelluebersichtDialog
        BestelluebersichtDialog(self).exec()
        self.refresh()
        self._extern_refresh()

    def _bundle_dialog(self):
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        from ww_ribbon_dialoge import BundleDialog
        BundleDialog(self, self._sel_name()).exec()
        self.refresh()
        self._extern_refresh()

    def _ki_dialog(self):
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        from ww_ribbon_dialoge import KiVorschlaegeDialog
        KiVorschlaegeDialog(self).exec()
        self.refresh()
        self._extern_refresh()

    def _import_dialog(self):
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        from ww_ribbon_dialoge import ImportDialog
        ImportDialog(self).exec()
        self.refresh()
        self._extern_refresh()

    def _export_dialog(self):
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        from ww_ribbon_dialoge import ExportDialog
        ExportDialog(self).exec()

    def _unterseite_oeffnen(self, titel):
        """Zur Unterseite der Warenwirtschaft springen (Shell mit
        Unterseiten-Stack; Fallback: direkter QTabWidget).

        Findet die Unterseite weder die Shell noch das QTabWidget,
        meldet das die Statusleiste - sonst bliebe der Ribbon-Klick
        wirkungslos und schwer zu finden (kein stilles Nichtstun)."""
        app = getattr(self, "app", None)
        tabs = getattr(app, "tabs", None)
        meth = getattr(tabs, "unterseite_oeffnen", None)
        if meth and meth("Warenwirtschaft", titel):
            return True
        for i in range(self.sub.count()):
            if self.sub.tabText(i) == titel:
                self.sub.setCurrentIndex(i)
                return True
        msg = (f"Unterseite '{titel}' ist in der aktuellen Ansicht "
               "nicht erreichbar.")
        bar = getattr(app, "statusBar", None)
        if callable(bar):
            try:
                bar().showMessage(msg, 6000)
            except Exception:
                print(msg)
        else:
            print(msg)
        return False

    def _lieferanten_tab_oeffnen(self):
        """Ribbon 'Lieferanten': zur Unterseite Lieferanten springen."""
        return self._unterseite_oeffnen("Lieferanten")

    def _journal_tab_oeffnen(self):
        """Ribbon: von Lagerorte/Reports zum Lagerjournal springen."""
        return self._unterseite_oeffnen("Lagerjournal")

    def _ort_tab_oeffnen(self):
        """Ribbon: vom Lagerjournal zu den Lagerorten springen."""
        return self._unterseite_oeffnen("Lagerorte")

    # ------------------------------------------- Tastatur (Bestandstabelle)
    def _bestand_artikel_laden(self):
        """Enter im Bestand öffnet das Formular in der rechten Split-View."""
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        art = self._sel_artikel(quiet=True)
        if art is not None:
            self._bestand_detail_anzeigen(art)

    def _bestand_artikel_loeschen(self):
        """Entf auf dem Bestand: Artikel wie in der Artikelverwaltung
        löschen (gleiche Bestätigung, gleicher Undo-Snapshot)."""
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        art = self._sel_artikel(quiet=True)
        if art is None:
            return
        app = getattr(self, "app", None)
        art_tab = getattr(app, "artikelverwaltung_tab", None)
        if art_tab is None:
            return
        art_tab.e_name.setText(art.get("name", ""))
        art_tab._original_name = art.get("name", "")
        art_tab.delete_artikel()
        self.refresh_bestand()

    def refresh_bestand(self):
        if getattr(self, "_server_inventory_source", None) is not None:
            from wws.server_inventory_view import render_balances
            return render_balances(self)
        gewaehlt = set(self._bestandschluessel())
        q = self.e_search.text().strip().lower()
        orte = load_lagerorte()
        filter_id = self.bestand_loc.currentData() or "all"
        self.t_bestand.blockSignals(True)
        self.t_bestand.clear()
        wert_summe = 0.0
        from ui.collection_snapshot import geladene_liste
        artikel = geladene_liste(self, '_wws_bestand_snapshot',
                                _S.ARTIKEL_PATH, load_artikel)
        for a in artikel:
            if q and q not in a.get("name", "").lower():
                continue
            if filter_id != "all" and a.get("bestand") is not None:
                qty = artikel_an_ort(a, filter_id)
                wert = (qty or 0) * a.get("ek_preis", 0)
                wert_summe += wert
                status, farbe = status_text(qty, a.get("min_bestand"))
                node = QTreeWidgetItem([
                    a.get("name", ""), f"{qty:g}",
                    "-" if a.get("min_bestand") is None
                    else f"{a.get('min_bestand'):g}", status,
                    f"{wert:.2f} EUR", "", a.get("kategorie") or "",
                    "✔" if a.get("pos_sichtbar", True) else "✘"])
                node.setForeground(3, QColor(farbe))
                self._pos_farbe(node)
                node.setData(0, Qt.UserRole, a.get("id", ""))
                self.t_bestand.addTopLevelItem(node)
                continue
            bestand = a.get("bestand")
            minb = a.get("min_bestand")
            wert = (bestand * a.get("ek_preis", 0)) if bestand is not None else None
            if wert:
                wert_summe += wert
            status, farbe = status_text(bestand, minb)
            node = QTreeWidgetItem([
                a.get("name", ""), "", 
                "-" if minb is None else f"{minb:g}", status,
                "-" if wert is None else f"{wert:.2f} EUR",
                "✔ Foto" if _bild_pfad(a) else "",
                a.get("kategorie") or "",
                "✔" if a.get("pos_sichtbar", True) else "✘"])
            if bestand is not None:
                self.t_bestand.setItemWidget(node, 1, stock_widget(bestand, minb))
            else:
                node.setText(1, "∞")
            node.setForeground(3, QColor(farbe))
            self._pos_farbe(node)
            node.setData(0, Qt.UserRole, a.get("id", ""))
            if bestand is not None and isinstance(a.get("bestand_orte"), dict):
                for o in orte:
                    qty = artikel_an_ort(a, o["id"])
                    c = QTreeWidgetItem(
                        [f"• {o['name']}", f"{qty:g}", "", "",
                         f"{(qty or 0) * a.get('ek_preis', 0):.2f} EUR"])
                    c.setForeground(0, QColor("#8a8a8a"))
                    c.setFlags(c.flags() & ~Qt.ItemIsEditable)
                    node.addChild(c)
            self.t_bestand.addTopLevelItem(node)
        from PySide6.QtCore import QItemSelectionModel
        erste = None
        for i in range(self.t_bestand.topLevelItemCount()):
            node = self.t_bestand.topLevelItem(i)
            if auswahlschluessel(node) in gewaehlt:
                node.setSelected(True)
                if erste is None:
                    erste = node
        if erste is not None:
            self.t_bestand.setCurrentItem(erste, 0, QItemSelectionModel.NoUpdate)
        self.t_bestand.blockSignals(False)
        if gewaehlt:
            self._bestand_sel_changed()
        self.lbl_wert.setText(f"Gesamter Lagerwert (EK): {wert_summe:.2f} EUR")

    @staticmethod
    def _pos_farbe(node):
        """POS-Spalte einfärben (grün = sichtbar, rot = ausgeblendet)."""
        node.setForeground(7, QColor(
            "#4caf7d" if node.text(7) == "✔" else "#e05c5c"))

    def _bestand_zelle_geaendert(self, item, col):
        """Doppelklick-Edit in Kategorie (6) / Kasse (7): direkt speichern.
        Kindzeilen (Lagerorte) sind nicht editierbar."""
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        art_id = item.data(0, Qt.UserRole)
        if not art_id or col not in (6, 7):
            if col in (0, 6, 7):
                self.refresh_bestand()      # Änderung verwerfen
            return
        stamm = load_artikel()
        art = next((a for a in stamm if a.get("id") == art_id), None)
        if not art:
            return
        if col == 6:
            art["kategorie"] = item.text(6).strip()
        else:
            txt = item.text(7).strip().lower()
            if txt in ("✔", "ja", "true", "1", "x", "yes", "+", "sichtbar"):
                art["pos_sichtbar"] = True
            elif txt in ("✘", "nein", "false", "0", "-", "ausgeblendet"):
                art["pos_sichtbar"] = False
            else:
                self.refresh_bestand()      # Unverständliche Eingabe
                return
        save_artikel(stamm)
        self._extern_refresh()

    def _sel_artikel(self, quiet=False):
        """Ausgewählten Artikel aus der Bestandstabelle ermitteln.

        quiet=True: keine Meldung anzeigen (für die Button-Aktivierung).
        """
        auswahl = self._bestandschluessel()
        art = None
        if len(auswahl) == 1:
            from wws.massenaktionen import artikel_auswahl
            try:
                art = artikel_auswahl(load_artikel(), auswahl)[0]
            except ValueError:
                pass
        if art is None and not quiet:
            QMessageBox.information(self, "Hinweis", "Bitte genau einen Artikel auswählen.")
        return art

    def _set_min(self):
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        art = self._sel_artikel()
        if not art:
            return False
        dlg = QDialog(self)
        dlg.setWindowTitle("Mindestbestand festlegen")
        dlg.setMinimumWidth(440)
        v = QVBoxLayout(dlg)
        v.setSpacing(12)
        kopf = QLabel(
            f"<b>{art.get('name', '')}</b><br>"
            f"Aktueller Bestand: {art.get('bestand') if art.get('bestand') is not None else '∞ (unbegrenzt)'}")
        kopf.setTextFormat(Qt.RichText)
        v.addWidget(kopf)
        lbl = QLabel("Warnt-Grenze (Mindestbestand):")
        lbl.setStyleSheet("font-size:12px; color:#8a8a8a;")
        v.addWidget(lbl)
        spin = QDoubleSpinBox()
        spin.setRange(0, 1e6)
        spin.setDecimals(2)
        spin.setSingleStep(1)
        spin.setMinimumHeight(36)
        spin.setAlignment(Qt.AlignRight)
        spin.setValue(art.get("min_bestand") or 0)
        spin.setSuffix(" Stk.")
        v.addWidget(spin)
        hinweis = QLabel("Sinkt der Bestand unter diesen Wert, erscheint "
                         "der Artikel als 'Unterbestand' in den Reports.")
        hinweis.setWordWrap(True)
        hinweis.setStyleSheet("font-size:11px; color:#8a8a8a;")
        v.addWidget(hinweis)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        v.addWidget(buttons)
        if dlg.exec() != QDialog.Accepted:
            return
        val = spin.value()
        stamm = load_artikel()
        for a in stamm:
            if a.get("id") == art.get("id"):
                a["min_bestand"] = val
        save_artikel(stamm)
        self.refresh_bestand()

    def _etikett_drucken(self):
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        art = self._sel_artikel()
        if not art:
            return False
        drucker = _etiketten_drucker()
        if not drucker:
            return QMessageBox.warning(self, "Etikettendrucker",
                                       "Kein Etikettendrucker definiert "
                                       "(Tab 'Einstellungen').")
        anzahl, ok = QInputDialog.getInt(
            self, "Etiketten drucken", f"Anzahl Etiketten für '{art['name']}':",
            1, 1, 500)
        if not ok:
            return
        try:
            from core.etikettendruck import etiketten_bytes
            from settings import load_settings
            data = etiketten_bytes(art["name"], art.get("vk_preis", 0),
                                   art.get("id", ""), anzahl,
                                   settings=load_settings())
            _send_raw(drucker, data)
            QMessageBox.information(self, "Etiketten",
                                    f"{anzahl} Etikett(en) an '{drucker}' gesendet.")
        except Exception as exc:
            QMessageBox.critical(self, "Druckfehler", str(exc))

    def _artikel_foto(self):
        """Artikelfoto wählen/entfernen (Anzeige an der Kasse)."""
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        art = self._sel_artikel()
        if not art:
            return False
        from core.artikelbilder import (bild_pfad, bild_speichern,
                                        bild_entfernen, BILD_FILTER)
        dlg = QDialog(self)
        dlg.setWindowTitle("Artikelfoto")
        dlg.setMinimumWidth(420)
        v = QVBoxLayout(dlg)
        lbl = QLabel()
        lbl.setFixedSize(220, 220)
        lbl.setAlignment(Qt.AlignCenter)
        lbl.setStyleSheet(
            "border: 1px solid #3a3a3a; border-radius: 8px;"
            " background: #2a2a2b; color: #8a8a8a; font-size: 12px;")
        p = bild_pfad(art)
        if p:
            pm = QPixmap(p).scaled(220, 220, Qt.KeepAspectRatio,
                                   Qt.SmoothTransformation)
            lbl.setPixmap(pm)
        else:
            lbl.setText("kein Foto")
        v.addWidget(lbl, 0, Qt.AlignCenter)
        info = QLabel(f"<b>{art.get('name', '')}</b><br>"
                      "Das Foto erscheint an der Kasse (POS) statt des "
                      "grünen Platzhalters.")
        info.setTextFormat(Qt.RichText)
        info.setWordWrap(True)
        v.addWidget(info)
        row = QHBoxLayout()
        b_waehlen = QPushButton("Foto auswählen …")
        b_waehlen.clicked.connect(lambda: dlg.done(1))
        b_entf = QPushButton("Foto entfernen")
        b_entf.setProperty("class", "ghost")
        b_entf.setEnabled(bool(p))
        b_entf.clicked.connect(lambda: dlg.done(2))
        b_abbr = QPushButton("Abbrechen")
        b_abbr.setProperty("class", "secondary")
        b_abbr.clicked.connect(dlg.reject)
        row.addWidget(b_waehlen)
        row.addWidget(b_entf)
        row.addStretch()
        row.addWidget(b_abbr)
        v.addLayout(row)
        rc = dlg.exec()
        if rc == 1:
            from settings import load_settings, save_settings
            start = load_settings().get("letzter_bildordner", "")
            pfad, _ = QFileDialog.getOpenFileName(
                self, "Foto auswählen", start, BILD_FILTER)
            if not pfad:
                return
            datei, fehler = bild_speichern(art, pfad)
            if fehler:
                return QMessageBox.warning(
                    self, "Artikelfoto",
                    f"Foto konnte nicht gespeichert werden:\n{fehler}")
            s = load_settings()
            s["letzter_bildordner"] = os.path.dirname(pfad)
            save_settings(s)
            stamm = load_artikel()
            for a in stamm:
                if a.get("id") == art.get("id"):
                    a["bild"] = datei
            save_artikel(stamm)
        elif rc == 2:
            bild_entfernen(art)
            stamm = load_artikel()
            for a in stamm:
                if a.get("id") == art.get("id"):
                    a.pop("bild", None)
            save_artikel(stamm)
        else:
            return
        self._extern_refresh()
        stamm_pos = load_artikel()
        neu = next((a for a in stamm_pos if a.get("id") == art.get("id")), None)
        if neu is not None and neu.get("bild"):
            QMessageBox.information(
                self, "Artikelfoto",
                "Foto gespeichert – es erscheint an der Kasse nach dem "
                "nächsten Produkt-Refresh.")
        self.refresh_bestand()
        self._extern_refresh()

    # -------------------------------------- Artikel anlegen / bearbeiten
    def _artikel_speichern_stamm(self, neu):
        """Artikel-Datensatz in den Stamm schreiben (neu oder per ID
        ersetzt) und alles aktualisieren."""
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        stamm = load_artikel()
        for i, a in enumerate(stamm):
            if a.get("id") == neu.get("id"):
                stamm[i] = neu
                break
        else:
            stamm.append(neu)
        save_artikel(stamm)
        # Neue Kategorie auch in der Artikelverwaltung sichtbar machen
        self._extern_refresh()
        self.refresh_bestand()
        self.refresh_reports()

    def _artikel_neu(self):
        """Neuen Artikel mit allen Eigenschaften anlegen (Dialog)."""
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        dlg = ArtikelDialog(self)
        if dlg.exec() != QDialog.Accepted or not dlg.result_artikel:
            return False
        neu = dlg.result_artikel
        dlg.speichere_foto(neu)
        self._artikel_speichern_stamm(neu)
        self.app.statusBar().showMessage(
            f"Artikel '{neu.get('name', '')}' angelegt.", 3000)
        return True

    def _artikel_neu_dialog(self):
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        self._artikel_neu()

    def _artikel_bearbeiten_dialog(self):
        """Gewählten Artikel bearbeiten (Band-Knopf 'Artikel bearbeiten')."""
        if getattr(self, "_server_inventory_source", None) is not None:
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        art = self._sel_artikel()
        if not art:
            return False
        dlg = ArtikelBearbeitenDialog(self, art)
        if dlg.exec() != QDialog.Accepted or not dlg.result_artikel:
            return False
        dlg.speichere_foto(dlg.result_artikel)
        self._artikel_speichern_stamm(dlg.result_artikel)
        return True

    # ------------------------------------------------------------ Refresh
    # ------------------------------------------------------------ Reports
    def _build_reports(self):
        w = QWidget(); v = QVBoxLayout(w)
        from ui.tabellen_seitenlayout import tabellen_seitenrand
        tabellen_seitenrand(v)
        row = QHBoxLayout()
        row.addWidget(QLabel("Zeitraum:"))
        self.rep_periode = QComboBox()
        self.rep_periode.setProperty("glasSuchfeld", True)
        self.rep_periode.addItems(["Gesamt", "Heute", "Letzte 7 Tage",
                                   "Dieser Monat", "Dieses Jahr"])
        self.rep_periode.currentIndexChanged.connect(self.refresh_reports)
        row.addWidget(self.rep_periode)
        # '_dyn'-Markierung: Band 'WWS-Reports' zeigt dieselben Aktionen
        self.b_rep_refresh = QPushButton("↻ Aktualisieren")
        self.b_rep_refresh.setProperty("class", "ghost")
        self.b_rep_refresh.setProperty("_dyn", True)
        self.b_rep_refresh.clicked.connect(self.refresh_reports)
        row.addWidget(self.b_rep_refresh)
        row.addStretch()
        self.lbl_rep_dyn = QLabel("Benutzerdefinierte Reports:")
        self.lbl_rep_dyn.setProperty("_dyn", True)
        row.addWidget(self.lbl_rep_dyn)
        self.rep_combo = QComboBox()
        self.rep_combo.setMinimumWidth(240)
        self.rep_combo.currentIndexChanged.connect(
            lambda _i: self._rep_buttons_aktualisieren())
        row.addWidget(self.rep_combo)
        self.b_rep_ausfuehren = QPushButton("Anzeigen")
        self.b_rep_ausfuehren.setProperty("class", "secondary")
        self.b_rep_ausfuehren.setProperty("_dyn", True)
        self.b_rep_ausfuehren.setEnabled(False)
        self.b_rep_ausfuehren.clicked.connect(self._rep_ausfuehren)
        row.addWidget(self.b_rep_ausfuehren)
        self.b_rep_neu = QPushButton("+ Neuer Report")
        self.b_rep_neu.setProperty("class", "secondary")
        self.b_rep_neu.setProperty("_dyn", True)
        self.b_rep_neu.clicked.connect(self._rep_neu)
        row.addWidget(self.b_rep_neu)
        self.b_rep_edit = QPushButton("Bearbeiten")
        self.b_rep_edit.setProperty("class", "ghost")
        self.b_rep_edit.setProperty("_dyn", True)
        self.b_rep_edit.setEnabled(False)
        self.b_rep_edit.clicked.connect(self._rep_bearbeiten)
        row.addWidget(self.b_rep_edit)
        self.b_rep_loeschen = QPushButton("Löschen")
        self.b_rep_loeschen.setProperty("class", "ghost")
        self.b_rep_loeschen.setProperty("_dyn", True)
        self.b_rep_loeschen.setEnabled(False)
        self.b_rep_loeschen.clicked.connect(self._rep_loeschen)
        row.addWidget(self.b_rep_loeschen)
        if self._server_reports_source is not None:
            self.b_rep_retry=QPushButton("Erneut senden");self.b_rep_retry.hide();self.b_rep_retry.clicked.connect(lambda:self._server_custom_reports.retry());row.addWidget(self.b_rep_retry)
        v.addLayout(row)
        kpi_row = _kpi_row([
            ("Lagerwert (EK)", "", "#217346"),
            ("Unterbestände", "", "#d9a441"),
            ("Bewegungen", "", "#4caf7d"),
            ("Eingänge", "", "#6fbf92"),
            ("Ausgänge", "", "#e05c5c"),
            ("Lieferscheine", "", "#6f9fd8")])
        v.addLayout(kpi_row)
        self.kpi = [kpi_row.itemAt(i).widget()
                    for i in range(kpi_row.count())]
        panels = QGridLayout()
        self.t_low = self._simple_tree(["Artikel", "Bestand"],
                                       "Unterbestände (lagerortübergreifend)")
        self.t_wert = self._simple_tree(["Lagerort", "Lagerwert (EK)"],
                                        "Lagerwert nach Lagerort")
        self.t_top = self._simple_tree(["Zeit", "Typ", "Artikel", "Menge"],
                                       "Top-Bewegungen (letzte Einträge)")
        panels.addWidget(self.t_low, 0, 0)
        panels.addWidget(self.t_wert, 0, 1)
        panels.addWidget(self.t_top, 1, 0, 1, 2)
        v.addLayout(panels, 1)
        self._page_reports = w     # für _dyn_unterseiten_widgets()
        self.sub.addTab(w, "WWS-Reports")
        if self._server_reports_source is not None:
            self.rep_combo.blockSignals(True)
            self.rep_combo.addItem("Zentral noch nicht verfügbar",None)
            self.rep_combo.blockSignals(False);self.rep_combo.setEnabled(False)
            self.rep_combo.setToolTip("Benutzerdefinierte Reportdefinitionen sind zentral noch nicht angebunden.")
            for button in (self.b_rep_ausfuehren,self.b_rep_neu,self.b_rep_edit,self.b_rep_loeschen):
                button.setEnabled(False);button.hide()
            self._reports_timer=QTimer(self);self._reports_timer.setSingleShot(True)
            self._reports_timer.setInterval(300);self._reports_timer.timeout.connect(self._request_server_reports)
            from wws.server_custom_reports_binding import Binding
            self._server_custom_reports=Binding(self)
            self._reports_unavailable("Zentrale Berichte noch nicht geladen")

    def set_server_reports_source(self,source):
        if getattr(self,"_server_reports_source",None) is None or source is None:raise ValueError("Keine Server-Reportansicht.")
        self._server_reports_source=source;self.clear_server_reports_view(reset_scope=False)

    def clear_server_reports_view(self,reset_scope=True):
        source=self._server_reports_source
        if source is None:return
        if reset_scope:source.clear()
        self._reports_timer.stop()
        self._server_custom_reports.clear()
        self.rep_periode.blockSignals(True);self.rep_periode.setCurrentIndex(0);self.rep_periode.blockSignals(False)
        source.set_period('all')
        self._reports_unavailable("Zentrale Berichte noch nicht geladen" if source.authorized else "Nicht freigegeben")

    def _reports_unavailable(self,text):
        for card in self.kpi:card.set_value('—');card.setToolTip(text)
        self.kpi[0].lbl.setText("Lagerwert (EK)")
        self.kpi[1].lbl.setText("Unterbestände")
        for panel in (self.t_low,self.t_wert,self.t_top):
            panel.findChild(QTreeWidget).clear();panel.setToolTip(text)
        self.t_low.setTitle("Unterbestände (lagerortübergreifend)")
        self.t_wert.setTitle("Lagerwert nach Lagerort")

    def sync_server_count_actions(self):
        if getattr(self,"_server_inventory_source",None) is None or not hasattr(self,"b_inventur_preview"):return
        from wws.server_count_preview_binding import can_open
        from services.server_inventory_count_preview import allowed
        app=self.app;covers=getattr(app,"server_ribbon_covers",None)
        visible=bool(getattr(app,"_shared_ui",False) and allowed(app.client,app.session))
        self.b_inventur_preview.setVisible(visible and not (callable(covers) and covers("Bestand","wws.inventur")))
        self.b_inventur_preview.setEnabled(visible and can_open(self))

    def sync_server_transfer_actions(self):
        if getattr(self,"_server_inventory_source",None) is None or not hasattr(self,"b_umlag"):return
        from wws.server_transfer_binding import can_open
        from services.server_inventory_transfer import allowed
        app=self.app;covers=getattr(app,"server_ribbon_covers",None)
        visible=bool(getattr(app,"_shared_write_preview",False) and allowed(app.client,app.session))
        self.b_umlag.setVisible(visible and not (callable(covers) and covers("Bestand","wws.transfer")))
        self.b_umlag.setEnabled(visible and can_open(self))

    def sync_server_reports_actions(self):
        if getattr(self,"_server_reports_source",None) is None or not hasattr(self,"b_rep_refresh"):return
        covers=getattr(self.app,"server_ribbon_covers",None)
        self.b_rep_refresh.setVisible(not (callable(covers) and covers("WWS-Reports","wws.reports_refresh")))
        self._server_custom_reports.sync()

    def _request_server_reports(self):
        if self._server_reports_source is not None and self._server_reports_source.authorized:
            callback=getattr(self.app,"request_inventory_reports_refresh",None)
            if callable(callback):callback()

    def _server_reports_filter(self):
        from application.inventory_reports_data_source import PERIODS
        source=self._server_reports_source
        if source is None or not source.authorized:return
        source.set_period(PERIODS[self.rep_periode.currentText()])
        source.invalidate()
        self._reports_unavailable("Serverberichte werden geladen …")
        self._reports_timer.start()

    def render_server_reports(self):
        from decimal import Decimal
        from application.inventory_journal_data_source import ACTIONS
        self.sync_server_reports_actions()
        source=self._server_reports_source
        if not source or not source.authorized or not source.loaded:return
        snapshot=source.snapshot()
        self._server_custom_reports.refresh()
        fmt_count=lambda value:format(value,',d').replace(',','.')
        def fmt_qty(q):
            text=format(q,'f')
            if '.' in text:text=text.rstrip('0').rstrip('.')
            return text.replace('.',',')
        missing="Im zentralen Lagerpilot nicht verfügbar; kein historischer Warenwert oder Belegbestand."
        complete=snapshot['tracked_count']==snapshot['product_count']
        low_value=fmt_count(snapshot['low_count']) if snapshot['tracked_count'] or not snapshot['product_count'] else '—'
        self.kpi[1].lbl.setText("Unterbestände" if complete else "Unterbestände (erfasst)")
        valuation=snapshot.get('valuation')
        def fmt_eur(amount):
            return '—' if amount is None else format(Decimal(amount),',.2f').replace(',','_').replace('.',',').replace('_','.')+' EUR'
        self.kpi[0].lbl.setText("Lagerwert aktuell (EK)" if complete else "Lagerwert aktuell (erfasst)")
        vals=[fmt_eur(valuation['amount']) if valuation else '—',low_value,fmt_count(snapshot['movement_count']),'—','—','—']
        for card,value in zip(self.kpi,vals):card.set_value(value);card.setToolTip(missing if value=='—' else '')
        self.kpi[1].setToolTip(f"Aktueller physischer Bestand über alle Lagerorte; {snapshot['tracked_count']} von {snapshot['product_count']} Artikeln haben explizite Lagerbestände. Fehlende Bestände sind keine Nullwerte.")
        self.kpi[2].setToolTip("Exakte Zahl gespeicherter Ledger-Einträge im ausgewählten Zeitraum (auch Reservierung/Transfer).")
        if valuation:
            basis=f"Aktueller EK der Artikel x physisch erfasster Bestand, unabhängig vom Berichtszeitraum; {valuation['recorded']} von {snapshot['product_count']} Artikeln erfasst. Kein historischer oder buchhalterischer Wert."
            if valuation['missing']:basis+=f" {valuation['missing']} Artikel mit positivem Bestand ohne gültigen EK; keine unvollständige Summe."
            elif not valuation['recorded']:basis+=" Keine erfassten Bestände."
            self.kpi[0].setToolTip(basis)
        tree=self.t_low.findChild(QTreeWidget);tree.setSortingEnabled(False);tree.clear()
        for r in snapshot['low']:
            qty=Decimal(r['on_hand']);node=QTreeWidgetItem([r['name'],fmt_qty(qty)])
            node.setData(0,Qt.UserRole,r['product_id']);node.setForeground(1,QColor("#e05c5c" if qty<=0 else "#d9a441"))
            node.setToolTip(0,f"{r['business_number']} · Revision {r['revision']}")
            node.setToolTip(1,"Expliziter Gesamtbestand; Mindestbestand: "+(fmt_qty(Decimal(r['minimum'])) if r['minimum'] is not None else 'nicht hinterlegt'))
            tree.addTopLevelItem(node)
        tree.setSortingEnabled(True)
        self.t_low.setToolTip(f"{len(snapshot['low'])} von {snapshot['low_count']} tatsächlichen Unterbeständen"+(' · Anzeige begrenzt auf 500' if snapshot['low_count']>500 else ''))
        self.t_low.setTitle("Unterbestände (lagerortübergreifend)"+(' · erste 500 Treffer' if snapshot['low_count']>500 else ''))
        tree=self.t_wert.findChild(QTreeWidget);tree.clear()
        price_rows={r['id']:r for r in valuation['sites']} if valuation else {}
        for r in snapshot['sites']:
            v=price_rows.get(r['id'])
            node=QTreeWidgetItem([r['name'],fmt_eur(v['amount']) if v else '—']);node.setData(0,Qt.UserRole,r['id'])
            tip=missing
            if v:
                tip=f"Aktueller EK x physischer Bestand; {v['recorded']} erfasste Artikel. Kein historischer Wert."
                if v['missing']:tip+=f" {v['missing']} Artikel ohne gültigen EK."
                elif not v['recorded']:tip+=" Keine erfassten Bestände."
            node.setToolTip(1,tip);tree.addTopLevelItem(node)
        self.t_wert.setToolTip((basis if valuation else missing)+f" {len(snapshot['sites'])} von {snapshot['site_count']} Lagerorten angezeigt.")
        self.t_wert.setTitle("Lagerwert nach Lagerort (aktuell)"+(' · Anzeige begrenzt' if snapshot['site_count']>500 else ''))
        tree=self.t_top.findChild(QTreeWidget);tree.setSortingEnabled(False);tree.clear()
        class MovementItem(QTreeWidgetItem):
            def __lt__(self,other):
                c=self.treeWidget().sortColumn()
                if c in (0,3):return self.data(c,Qt.UserRole)<other.data(c,Qt.UserRole)
                return super().__lt__(other)
        from datetime import datetime
        for r in snapshot['latest']:
            q=Decimal(r['quantity']);q=-q if r['action'] in ('issue','release','transfer_out','count_out') else q
            node=MovementItem([r['local_time'],ACTIONS[r['action']],r['name'],('+' if q>0 else '')+fmt_qty(q)])
            node.setData(0,Qt.UserRole,datetime.fromisoformat(r['occurred_at']).timestamp())
            node.setData(0,Qt.UserRole+1,(r['operation_id'],r['entry_no']));node.setData(3,Qt.UserRole,float(q))
            node.setForeground(3,QColor("#4caf7d" if q>0 else "#e05c5c"));tree.addTopLevelItem(node)
        tree.setSortingEnabled(True);tree.sortItems(0,Qt.DescendingOrder)
        self.t_top.setToolTip("Neueste 15 tatsächliche Bewegungen im gewählten Zeitraum; aktuelle Artikelnamen.")

    def _journal_tree(self, headers):
        tree = QTreeWidget()
        tree.setColumnCount(len(headers))
        tree.setHeaderLabels(headers)
        tree.setAlternatingRowColors(True)
        tree.setSortingEnabled(True)
        editable_columns(tree)
        # Rechtsklick -> Spalten ein-/ausblenden (persistiert)
        try:
            if getattr(self, "_server_journal_source", None) is None:
                from ui.spalten_wahl import installiere_spaltenwahl
                installiere_spaltenwahl(tree, "wws.journal")
        except Exception:
            pass
        return tree

    def _simple_tree(self, headers, titel):
        box = QGroupBox(titel)
        lay = QVBoxLayout(box)
        tree = QTreeWidget()
        tree.setColumnCount(len(headers))
        tree.setHeaderLabels(headers)
        tree.setAlternatingRowColors(True)
        tree.setSortingEnabled(True)
        editable_columns(tree)
        lay.addWidget(tree)
        return box

    def _in_periode(self, eintrag):
        d = _parse_date(eintrag.get("zeit", ""))
        if d is None:
            return True
        heute = datetime.now().date()
        p = self.rep_periode.currentText()
        if p == "Heute":
            return d == heute
        if p == "Letzte 7 Tage":
            return d >= heute - timedelta(days=7)
        if p == "Dieser Monat":
            return d.year == heute.year and d.month == heute.month
        if p == "Dieses Jahr":
            return d.year == heute.year
        return True

    # ------------------------------------------------------- Custom Reports
    def _rep_buttons_aktualisieren(self):
        """Bearbeiten/Löschen/Anzeigen nur bei gewähltem Report aktiv."""
        if getattr(self,"_server_reports_source",None) is not None:
            if hasattr(self,"_server_custom_reports"):self._server_custom_reports.sync()
            return
        hat = self.rep_combo.currentIndex() >= 0 \
            and self.rep_combo.currentData() is not None
        for b in (self.b_rep_ausfuehren, self.b_rep_edit,
                  self.b_rep_loeschen):
            b.setEnabled(hat)
        app = getattr(self, "app", None)
        if app is not None and hasattr(app, "_ribbon_buttons_aktualisieren"):
            app._ribbon_buttons_aktualisieren()

    def _rep_combo_fuellen(self, gewaehlt_id=None):
        if getattr(self,"_server_inventory_source",None) is not None:return
        """Report-Combo füllen (Auswahl möglichst halten)."""
        reports = load_custom_reports()
        cur = gewaehlt_id or self.rep_combo.currentData()
        self.rep_combo.blockSignals(True)
        self.rep_combo.clear()
        if not reports:
            self.rep_combo.addItem("– noch keine definiert –", None)
        else:
            for r in reports:
                self.rep_combo.addItem(r.get("name", "?"), r.get("id"))
        if cur:
            idx = self.rep_combo.findData(cur)
            if idx >= 0:
                self.rep_combo.setCurrentIndex(idx)
        self.rep_combo.blockSignals(False)
        self._rep_buttons_aktualisieren()

    def _rep_gewaehlt(self, quiet=False):
        if getattr(self,"_server_inventory_source",None) is not None:return
        """Aktuell gewählte Report-Definition (oder None)."""
        rid = self.rep_combo.currentData()
        if not rid:
            if not quiet:
                QMessageBox.information(self, "Custom Reports",
                                        "Bitte einen Report wählen oder "
                                        "zuerst einen anlegen.")
            return None
        return next((r for r in load_custom_reports()
                     if r.get("id") == rid), None)

    def _rep_ausfuehren(self):
        if getattr(self,"_server_inventory_source",None) is not None:return self._server_custom_reports.execute()
        d = self._rep_gewaehlt()
        if not d:
            return
        dlg = CustomReportDialog(self, d, self.app)
        dlg.show()          # nicht-modal: Ergebnis bleibt beim Blättern

    def _rep_neu(self):
        if getattr(self,"_server_inventory_source",None) is not None:return self._server_custom_reports.edit()
        dlg = ReportDialog(self)
        if dlg.exec() != QDialog.Accepted or not dlg.result_def:
            return
        reports = load_custom_reports()
        reports.append(dlg.result_def)
        save_custom_reports(reports)
        self._rep_combo_fuellen(dlg.result_def["id"])
        self.app.statusBar().showMessage(
            f"Report '{dlg.result_def['name']}' gespeichert.", 3000)

    def _rep_bearbeiten(self):
        if getattr(self,"_server_inventory_source",None) is not None:return self._server_custom_reports.edit(True)
        d = self._rep_gewaehlt()
        if not d:
            return
        dlg = ReportDialog(self, definition=d)
        if dlg.exec() != QDialog.Accepted or not dlg.result_def:
            return
        reports = load_custom_reports()
        reports = [dlg.result_def if r.get("id") == d.get("id") else r
                   for r in reports]
        save_custom_reports(reports)
        self._rep_combo_fuellen(d.get("id"))

    def _rep_loeschen(self):
        if getattr(self,"_server_inventory_source",None) is not None:return self._server_custom_reports.delete()
        d = self._rep_gewaehlt()
        if not d:
            return
        if QMessageBox.question(
                self, "Report löschen",
                f"Report '{d.get('name', '')}' wirklich löschen?"
                ) != QMessageBox.Yes:
            return
        save_custom_reports([r for r in load_custom_reports()
                             if r.get("id") != d.get("id")])
        self._rep_combo_fuellen()

    def refresh_reports(self):
        if getattr(self, "_server_inventory_source", None) is not None:
            if getattr(self,"_server_reports_source",None) is not None:return self._server_reports_filter()
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        from ui.collection_snapshot import geladene_liste
        journal_alle = geladene_liste(self, '_wws_journal_snapshot',
                                     _S.WWS_PATH, load_journal)
        journal = [e for e in journal_alle if self._in_periode(e)]
        ein = sum(e["wert"] for e in journal if e["menge"] > 0)
        aus = sum(-e["wert"] for e in journal if e["menge"] < 0)
        ls_count = sum(1 for e in journal if e["typ"] == "Lieferschein")
        artikel = sync_bestaende()
        lagerwert = sum((a.get("bestand") or 0) * a.get("ek_preis", 0)
                        for a in artikel)
        unter = sum(1 for a in artikel
                    if a.get("bestand") is not None
                    and (a["bestand"] <= 0
                         or (a.get("min_bestand") is not None
                             and a["bestand"] < a["min_bestand"])))
        for i, val in enumerate([f"{lagerwert:.2f} EUR", str(unter),
                                 str(len(journal)), f"{ein:.2f} EUR",
                                 f"{aus:.2f} EUR", str(ls_count)]):
            self.kpi[i].set_value(val)

        tree = self.t_top.findChild(QTreeWidget)
        tree.clear()
        for e in reversed(journal[-15:]):
            node = QTreeWidgetItem([e["zeit"], e["typ"], e["artikel"],
                                    f"{e['menge']:+g}"])
            node.setForeground(3, QColor("#4caf7d" if e["menge"] > 0
                                         else "#e05c5c"))
            tree.addTopLevelItem(node)

        tree = self.t_low.findChild(QTreeWidget)
        tree.clear()
        for a in artikel:
            b = a.get("bestand")
            m = a.get("min_bestand")
            if b is not None and (b <= 0 or (m is not None and b < m)):
                node = QTreeWidgetItem([a.get("name", ""), f"{b:g} Stk."])
                node.setForeground(1, QColor("#e05c5c" if b <= 0 else "#d9a441"))
                tree.addTopLevelItem(node)

        tree = self.t_wert.findChild(QTreeWidget)
        tree.clear()
        for o in load_lagerorte():
            wert = sum((artikel_an_ort(a, o["id"]) or 0) * a.get("ek_preis", 0)
                       for a in artikel)
            tree.addTopLevelItem(QTreeWidgetItem([o["name"],
                                                  f"{wert:.2f} EUR"]))
        # Custom-Report-Combo aktuell halten (ohne Auswahl zu verlieren)
        if not hasattr(self, "_rep_combo_initialisiert"):
            self._rep_combo_initialisiert = True
            self._rep_combo_fuellen()
        elif self.rep_combo.count() != max(1, len(load_custom_reports())):
            self._rep_combo_fuellen()

    # ---------------------------------------------------------- Journal
    def _build_journal(self):
        w = QWidget(); v = QVBoxLayout(w)
        from ui.tabellen_seitenlayout import tabellen_seitenrand
        w.setProperty("wwsListenSeite", True)
        w.setAttribute(Qt.WA_StyledBackground, True)
        tabellen_seitenrand(v)

        # ---- Filterzeile: Typ, Artikel, Benutzer, Zeitraum ----
        frow = QHBoxLayout()
        frow.addWidget(QLabel("Typ:"))
        self.jf_typ = QComboBox()
        self.jf_typ.setProperty("glasSuchfeld", True)
        self.jf_typ.addItem("Alle")
        if self._server_journal_source is not None:
            from application.inventory_journal_data_source import ACTIONS
            for key, label in ACTIONS.items():self.jf_typ.addItem(label,key)
        self.jf_typ.setMinimumWidth(190)
        self.jf_typ.currentIndexChanged.connect(self.refresh_journal)
        frow.addWidget(self.jf_typ)
        frow.addSpacing(10)
        frow.addWidget(QLabel("Artikel:"))
        self.jf_artikel = QLineEdit()
        self.jf_artikel.setProperty("glasSuchfeld", True)
        self.jf_artikel.setPlaceholderText("enthält …")
        self.jf_artikel.setClearButtonEnabled(True)
        self.jf_artikel.setMinimumWidth(140)
        if self._server_journal_source is not None:
            self.jf_artikel.setMaxLength(160)
            self.jf_artikel.setToolTip("Artikelname oder Artikelnummer (aktuelle Stammdaten)")
        self.jf_artikel.textChanged.connect(self.refresh_journal)
        frow.addWidget(self.jf_artikel)
        frow.addSpacing(10)
        frow.addWidget(QLabel("Benutzer:"))
        self.jf_benutzer = QLineEdit()
        self.jf_benutzer.setProperty("glasSuchfeld", True)
        self.jf_benutzer.setPlaceholderText("enthält …")
        self.jf_benutzer.setClearButtonEnabled(True)
        self.jf_benutzer.setMinimumWidth(110)
        if self._server_journal_source is not None:self.jf_benutzer.setMaxLength(160)
        self.jf_benutzer.textChanged.connect(self.refresh_journal)
        frow.addWidget(self.jf_benutzer)
        frow.addSpacing(10)
        frow.addWidget(QLabel("Von:"))
        self.jf_von = QLineEdit()
        self.jf_von.setProperty("glasSuchfeld", True)
        self.jf_von.setPlaceholderText("TT.MM.JJJJ")
        self.jf_von.setFixedWidth(95)
        self.jf_von.textChanged.connect(self.refresh_journal)
        frow.addWidget(self.jf_von)
        frow.addWidget(QLabel("Bis:"))
        self.jf_bis = QLineEdit()
        self.jf_bis.setProperty("glasSuchfeld", True)
        self.jf_bis.setPlaceholderText("TT.MM.JJJJ")
        self.jf_bis.setFixedWidth(95)
        self.jf_bis.textChanged.connect(self.refresh_journal)
        frow.addWidget(self.jf_bis)
        self.lbl_journal_anteile = QLabel("0 Einträge")
        self.lbl_journal_anteile.setStyleSheet(
            "color:#8a8a8a; font-size:11px;")
        frow.addSpacing(10)
        frow.addWidget(self.lbl_journal_anteile)
        # Instanz-Attribut: Das Band 'Lagerjournal' bietet 'Filter
        # zurücksetzen' an -> beim ausgeklappten Band blendet
        # _hide_native_buttons_for() genau diesen Button aus.
        self.b_reset = QPushButton("Filter zurücksetzen")
        self.b_reset.setProperty("class", "ghost")
        self.b_reset.clicked.connect(self._journal_filter_reset)
        frow.addWidget(self.b_reset)
        if self._server_journal_source is not None:
            from wws.server_count_preview_binding import open_history
            self.b_count_history=QPushButton("Inventurbelege");self.b_count_history.setEnabled(False)
            self.b_count_history.setProperty("class","ghost")
            self.b_count_history.clicked.connect(lambda:open_history(self))
            frow.addWidget(self.b_count_history)
        frow.addStretch()
        v.addLayout(frow)

        self.t_journal = self._journal_tree(
            ["Zeit", "Typ", "Artikel", "Lagerort", "Menge", "Wert",
             "Benutzer"])
        self.t_journal.setProperty("wwsListenTabelle", True)
        v.addWidget(self.t_journal, 1)
        self.sub.addTab(w, "Lagerjournal")
        if self._server_journal_source is not None:
            self._journal_timer=QTimer(self)
            self._journal_timer.setSingleShot(True)
            self._journal_timer.setInterval(300)
            self._journal_timer.timeout.connect(self._request_server_journal)
            self.lbl_journal_anteile.setText("Serverdaten noch nicht geladen")
            self.t_journal.headerItem().setToolTip(0,"Historische Buchungszeit (Europe/Berlin)")
            self.t_journal.headerItem().setToolTip(5,"Historische Warenwerte sind im zentralen Pilot nicht gespeichert.")

    def set_server_journal_source(self,source):
        if self._server_journal_source is None or source is None:raise ValueError("Keine Server-Journalansicht.")
        self._server_journal_source=source
        self.clear_server_journal_view(reset_scope=False)

    def clear_server_journal_view(self,reset_scope=True):
        source=self._server_journal_source
        if source is None:return
        if reset_scope:source.clear()
        self._journal_timer.stop()
        for control in (self.jf_artikel,self.jf_benutzer,self.jf_von,self.jf_bis):
            control.blockSignals(True);control.clear();control.blockSignals(False)
        self.jf_typ.blockSignals(True);self.jf_typ.setCurrentIndex(0);self.jf_typ.blockSignals(False)
        source.set_query({})
        self.t_journal.clear()
        self.lbl_journal_anteile.setText("Serverdaten noch nicht geladen" if source.authorized else "Nicht freigegeben")

    def _request_server_journal(self):
        if self._server_journal_source is None or not self._server_journal_source.authorized:return
        callback=getattr(self.app,"request_inventory_journal_refresh",None)
        if callable(callback):callback()

    def _server_journal_filter(self):
        source=self._server_journal_source
        if not source.authorized:return
        query={}
        if self.jf_typ.currentData():query['action']=self.jf_typ.currentData()
        for key,control in (("article",self.jf_artikel),("actor",self.jf_benutzer)):
            if control.text().strip():query[key]=control.text().strip()
        start=self._journal_datum(self.jf_von.text());end=self._journal_datum(self.jf_bis.text())
        if ((self.jf_von.text().strip() and start is None) or (self.jf_bis.text().strip() and end is None)
            or (start and end and end<start)):
            source.set_query(None);self._journal_timer.stop();self.t_journal.clear()
            self.lbl_journal_anteile.setText("Datum/Zeitraum ungültig")
            return
        if start:query['date_from']=start.isoformat()
        if end:query['date_until']=end.isoformat()
        source.set_query(query)
        self.t_journal.clear();self.lbl_journal_anteile.setText("Serverdaten werden geladen …")
        self._journal_timer.start()

    def sync_server_journal_actions(self):
        """Filterreset nur einmal; native Alternative falls Bandaktion fehlt."""
        if getattr(self,"_server_journal_source",None) is None or not hasattr(self,"b_reset"):return
        covers=getattr(self.app,"server_ribbon_covers",None)
        self.b_reset.setVisible(not (callable(covers) and covers("Lagerjournal","wws.journal_filter")))
        if hasattr(self,"b_count_history"):
            from services.server_inventory_count_preview import history_allowed
            enabled=self._server_journal_source.authorized and history_allowed(self.app.client,self.app.session)
            self.b_count_history.setEnabled(bool(enabled))
            self.b_count_history.setToolTip("Historische Inventurbelege (nur lesbar)" if enabled else "Inventurbelegarchiv in diesem Serverstand nicht freigegeben; Journalbewegungen bleiben sichtbar.")


    def render_server_journal(self):
        self.sync_server_journal_actions()
        from application.inventory_journal_data_source import ACTIONS
        source=self._server_journal_source
        if not source or not source.authorized or not source.loaded:return
        rows=source.items()
        class JournalItem(QTreeWidgetItem):
            def __lt__(self,other):
                c=self.treeWidget().sortColumn()
                if c in (0,4):return self.data(c,Qt.UserRole)<other.data(c,Qt.UserRole)
                return super().__lt__(other)
        tree=self.t_journal;tree.setSortingEnabled(False);tree.clear()
        for e in rows:
            q=e['signed_quantity']
            text=format(q,'+f').rstrip('0').rstrip('.') if q.as_tuple().exponent<0 else format(q,'+f')
            node=JournalItem([e['local_time'],ACTIONS[e['action']],e['product_name'],e['site_name'],text.replace('.',','),'—',e['actor_name']])
            node.setData(0,Qt.UserRole,e['timestamp'].timestamp())
            node.setData(4,Qt.UserRole,float(q))
            node.setData(0,Qt.UserRole+1,(e['operation_id'],e['entry_no']))
            node.setToolTip(2,f"Aktueller Artikelname · {e['product_number']} · Revision {e['product_revision']}")
            node.setToolTip(3,"Aktuelle Lagerortbezeichnung")
            node.setToolTip(4,f"Bestand {e['on_hand_before']} → {e['on_hand_after']} · Reserviert {e['reserved_before']} → {e['reserved_after']}")
            node.setToolTip(5,"Historischer Warenwert nicht verfügbar")
            node.setForeground(4,QColor("#4caf7d" if q>0 else "#e05c5c"))
            tree.addTopLevelItem(node)
        tree.setSortingEnabled(True);tree.sortItems(0,Qt.DescendingOrder)
        suffix=" (begrenzt)" if source.truncated else ""
        self.lbl_journal_anteile.setText(f"{len(rows)} Einträge"+suffix)
        tip="Serverjournal · nur gespeicherte Serverbewegungen, Namen laut aktuellem Stammdatenstand."
        if source.truncated:tip += " Nur die 500 neuesten Treffer; Filter eingrenzen."
        self.lbl_journal_anteile.setToolTip(tip)

    _DATUM_FORMATE = ("%d.%m.%Y", "%d.%m.%y", "%d.%m.")

    @staticmethod
    def _journal_datum(text):
        """Filterdatum parsen (TT.MM.JJJJ, TT.MM.JJ, TT.MM.); Jahres-/
        Monatslücken werden mit dem aktuellen Datum gefüllt. None =
        leer/ungültig (Filterseite entfällt)."""
        text = (text or "").strip()
        if not text:
            return None
        heute = datetime.now()
        for fmt in ("%d.%m.%Y", "%d.%m.%y"):
            try:
                d = datetime.strptime(text, fmt).date()
                if fmt == "%d.%m.%y":
                    d = d.replace(year=d.year if d.year <= heute.year + 30
                                  else d.year)
                return d
            except ValueError:
                continue
        try:
            d = datetime.strptime(text, "%d.%m.").date()
            return d.replace(year=heute.year)
        except ValueError:
            return None

    def _journal_filter_reset(self):
        for wdg in (self.jf_artikel, self.jf_benutzer,
                    self.jf_von, self.jf_bis):
            wdg.blockSignals(True)
            wdg.clear()
            wdg.blockSignals(False)
        self.jf_typ.blockSignals(True)
        self.jf_typ.setCurrentIndex(0)
        self.jf_typ.blockSignals(False)
        self.refresh_journal()

    def refresh_sichtbar(self):
        """Nur die sichtbare Unterseite aktualisieren.

        Ein Moduswechsel zwischen Artikel (simpel) und Bestand (erweitert)
        darf nicht zusätzlich Berichte und Journal vollständig neu laden.
        Vollständiges ``refresh()`` bleibt für explizite Datenänderungen.
        """
        # Die Shell extrahiert die Unterseiten aus self.sub in einen
        # eigenen Stack; self.sub.currentIndex() ist danach veraltet.
        # Daher unbedingt den aktiven Shell-Unterseitentitel nutzen.
        titel = None
        shell = getattr(getattr(self, "app", None), "tabs", None)
        for page in getattr(shell, "_pages", ()):  # Ribbon oder Sidebar
            if page.get("title") != "Warenwirtschaft":
                continue
            sub = page.get("sub") or {}
            items = sub.get("items") or []
            current = sub.get("current", 0)
            if 0 <= current < len(items):
                titel = items[current].get("title")
            break
        if titel is None:
            try:
                index = self.sub.currentIndex()
                titel = self.sub.tabText(index).replace("&&", "&")
            except (AttributeError, RuntimeError):
                titel = "Bestand"
        if titel == "Bestand":
            # Combo nur für Bestand laden, nicht beim Kunden-/Kassenwechsel.
            self._fill_loc_combo()
            self.refresh_bestand()
        elif titel == "Lagerorte":
            self._refresh_loc_list()
        elif titel == "Lagerjournal":
            self.refresh_journal()
        elif titel == "WWS-Reports":
            self.refresh_reports()
        elif titel == "Artikel":
            artikel = getattr(self.app, "artikelverwaltung_tab", None)
            if artikel is not None:
                artikel.refresh()
        elif titel == "Lieferanten":
            self.panel_lieferanten.refresh()

    def refresh(self):
        if self._server_supplier_source is not None:
            if self.artikel_tab is not None:self.artikel_tab.refresh()
            self.panel_lieferanten.refresh()
            if self._server_inventory_source is not None:self.refresh_server_inventory()
            return
        self._fill_loc_combo()
        self.refresh_bestand()
        self._refresh_loc_list()
        self.refresh_reports()
        self.refresh_journal()

    def _refresh_loc_list(self):
        if getattr(self, "_server_inventory_source", None) is not None:
            from wws.server_inventory_view import render_sites
            return render_sites(self)
        """Lagerorte-Tab: Liste füllen (Auswahl möglichst erhalten)."""
        if self.lagerort_edit_mode.is_dirty():
            return
        suchtext = self._loc_filter.strip().casefold()
        sel_id = None
        sel = self.t_locs.selectedItems()
        if sel:
            sel_id = sel[0].data(0, Qt.UserRole)
        self.t_locs.setSortingEnabled(False)
        self.t_locs.clear()
        for o in load_lagerorte():
            if suchtext and suchtext not in " ".join(
                    str(o.get(feld) or "") for feld in ("name", "typ", "ort", "plz")).casefold():
                continue
            if not o.get("aktiv", True):
                status = "Inaktiv"
            elif o.get("typ") == "Verkauf" or o.get("verkauf"):
                status = "Verkauf"
            else:
                status = "Aktiv"
            node = QTreeWidgetItem([o["name"], o.get("typ", ""), status])
            node.setData(0, Qt.UserRole, o["id"])
            self.t_locs.addTopLevelItem(node)
        self.t_locs.setSortingEnabled(True)
        if sel_id:
            for i in range(self.t_locs.topLevelItemCount()):
                if self.t_locs.topLevelItem(i).data(0, Qt.UserRole) == sel_id:
                    self.t_locs.setCurrentItem(self.t_locs.topLevelItem(i))
                    break

    def refresh_journal(self):
        # Typ-Combo aktualisieren (alle vorkommenden Typen), Auswahl halten
        if getattr(self, "_server_inventory_source", None) is not None:
            if getattr(self,"_server_journal_source",None) is not None:return self._server_journal_filter()
            return False  # Keine lokale Aktion aus dem Lagerpilot.
        from ui.collection_snapshot import geladene_liste
        alle = geladene_liste(self, '_wws_journal_snapshot',
                             _S.WWS_PATH, load_journal)
        typen = sorted({e.get("typ", "") for e in alle if e.get("typ")})
        cur = self.jf_typ.currentText()
        self.jf_typ.blockSignals(True)
        self.jf_typ.clear()
        self.jf_typ.addItem("Alle")
        self.jf_typ.addItems(typen)
        if cur and self.jf_typ.findText(cur) >= 0:
            self.jf_typ.setCurrentIndex(self.jf_typ.findText(cur))
        self.jf_typ.blockSignals(False)

        # Filterwerte lesen
        typ_f = self.jf_typ.currentText()
        art_f = self.jf_artikel.text().strip().lower()
        ben_f = self.jf_benutzer.text().strip().lower()
        von = self._journal_datum(self.jf_von.text())
        bis = self._journal_datum(self.jf_bis.text())

        def _parse(e):
            try:
                return datetime.strptime(e["zeit"].split(" ")[0],
                                         "%d.%m.%Y").date()
            except (ValueError, AttributeError, KeyError):
                return None

        gefiltert = 0
        self.t_journal.setSortingEnabled(False)
        self.t_journal.clear()
        for e in reversed(alle[-500:]):
            if typ_f != "Alle" and e.get("typ", "") != typ_f:
                continue
            if art_f and art_f not in e.get("artikel", "").lower():
                continue
            if ben_f and ben_f not in (e.get("benutzer", "") or "").lower():
                continue
            d = _parse(e)
            if von and (d is None or d < von):
                continue
            if bis and (d is None or d > bis):
                continue
            node = QTreeWidgetItem([e["zeit"], e["typ"], e["artikel"],
                                    e.get("lagerort", "-"),
                                    f"{e['menge']:+g}",
                                    f"{e.get('wert', 0):+.2f} EUR",
                                    e.get("benutzer", "") or ""])
            node.setForeground(4, QColor("#4caf7d" if e["menge"] > 0
                                         else "#e05c5c"))
            self.t_journal.addTopLevelItem(node)
            gefiltert += 1
        self.t_journal.setSortingEnabled(True)
        aktiv = (typ_f != "Alle" or art_f or ben_f or von or bis)
        self.lbl_journal_anteile.setText(
            f"{gefiltert} Einträge" + (" (gefiltert)" if aktiv else ""))

    def _extern_refresh(self):
        app = self.app
        if hasattr(app, "refresh_artikelverwaltung"):
            app.refresh_artikelverwaltung()
        if hasattr(app, "refresh_artikel_combo"):
            app.refresh_artikel_combo()
        if getattr(app, "kasse_tab", None):
            app.kasse_tab.refresh_produkte()

# API-kompatible Exporte für bestehende Aufrufer/Tests:
from wws.dialoge import (  # noqa: E402,F401
    _BuchungsDialog, UmlagerungDialog, WareneingangDialog,
    WarenausgangDialog, LieferscheinListeDialog,
    ANLEGE_MWST, ArtikelDialog, ArtikelBearbeitenDialog,
    CUSTOM_REPORT_FELDER, REPORT_QUELLEN, REPORT_ZEITRAEUME,
    load_custom_reports, save_custom_reports, ReportDialog,
    CustomReportDialog,
)
