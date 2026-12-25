"""POS-Tab (Kasse) des Beleg- & Rechnungs-Generators.

Änderungen gegenüber der Alt-Version (kasse.py):
- NEU: Trinkgeld-Erfassung bei Bar- und Kartenzahlung (separat verbucht)
- NEU: Kauf auf Rechnung direkt an der Kasse (Kunde muss gewählt sein),
       inkl. Bon zusätzlich zur Rechnung
- FIX: 100%-Rabatt-Bons (0,00 EUR) sind jetzt möglich
- FIX: Girocode wird bei aktivierter Option auf den Bon gedruckt
       (qr_auf_bon wurde vorher hart auf False gesetzt)
- NEU: simulierte Kartendaten erscheinen auf dem Bon (kasse_info)
- NEU: konfigurierbare Shortcuts (pos/shortcuts.py)
"""
from copy import deepcopy
import uuid
import importlib
from datetime import datetime

from PySide6.QtCore import Qt, QSize, QByteArray, QRect, QRectF, QTimer
from PySide6.QtGui import (QFont, QFontMetrics, QColor, QPixmap, QPainter, QPainterPath)
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QLineEdit,
    QPushButton, QComboBox, QCheckBox, QGroupBox, QTableWidget,
    QTableWidgetItem, QHeaderView, QDialog, QMessageBox, QScrollArea,
    QAbstractItemView, QSizePolicy, QInputDialog, QTabBar, QSplitter,
)

from core.storage import (_load,
                          _save, load_kasse_state, save_kasse_state,
                          load_gruppen, save_gruppen, next_bon_nr)
from core import storage as _S
from core.berechnung import brutto_summe, compute_tax_breakdown, gruppen_summe, nachlass_positionen
from pos.kassenbuch import kassenbuch_eintrag, TSESimulation
from pos.terminal import lade_terminals, KartenzahlungDialog
from pos.dialoge import (BarzahlungDialog, TrinkgeldDialog, SplitZahlungDialog,
                         GruppenAuswahlDialog, TerminalAuswahlDialog,
                         ABRECHNUNGS_OPTIONEN)
from pos.shortcuts import ShortcutManager
from pos.steuer_modus import steuerfelder, modus_anwenden, artikelpreis, variabel
from pos.rabatt_verteilung import (neu_verteilen as _rabatte_verteilen, rabattfaehig,
                                     positionsnachlaesse, positionsrabatt_setzen)
from application.lagerbewegung_service import LagerbewegungService
from application.gutschein_service import GutscheinService
from application.kassenbuch_service import KassenBuchungsService
from application.pos_abschluss_service import POSAbschlussService
from application.zahlungs_abgleich_service import ZahlungsAbgleichService
from application.ausgabe_service import AusgabeAuftragService
from application.ausgabe_fehler import AusgabeAbgebrochen
from application.sammelgruppen_service import SammelgruppenService
from pos.kategorien_layout import kategorie_breite
from ui.adaptive_master_detail import splitter_ausrichtung_anpassen


class _KassenoptionCheckbox(QCheckBox):
    """Der ganze Optionsstreifen ist als Touch-Ziel nutzbar."""

    def hitButton(self, pos):
        return self.rect().contains(pos)


class _ProduktFilterleiste(QWidget):
    """Kompakte Auswahlzeile: Kategorien links, Verzehrart rechts.

    Nur die Breite der sichtbaren Kategorie-Tabs wird genutzt. Bei zu
    vielen Kategorien beschränkt der verfügbare Raum die TabBar, deren
    Qt-eigene Scroll-Pfeile dann aktiv bleiben. Es wird ausdrücklich
    keine Mindestbreite des Kassen-Splitters vergrößert.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.kategorien = None
        self.steuergruppe = None
        self.zeile = QHBoxLayout(self)
        self.zeile.setContentsMargins(0, 0, 0, 0)
        self.zeile.setSpacing(8)
        self.setFixedHeight(40)

    def einrichten(self, kategorien, steuergruppe):
        self.kategorien = kategorien
        self.steuergruppe = steuergruppe
        self.zeile.addWidget(kategorien, 0, Qt.AlignLeft | Qt.AlignVCenter)
        self.zeile.addStretch(1)
        self.zeile.addWidget(steuergruppe, 0, Qt.AlignRight | Qt.AlignVCenter)
        self.kategorienbreite_aktualisieren()

    def kategorienbreite_aktualisieren(self):
        if self.kategorien is None:
            return
        bar = self.kategorien
        if not bar.isVisible() and bar.count() == 0:
            return
        m = self.zeile.contentsMargins()
        right = self.steuergruppe.sizeHint().width() if self.steuergruppe else 0
        # Der Abstand wird nur einmal für den Stretch-Platz benötigt.
        nutzbar = self.width() - m.left() - m.right() - right - self.zeile.spacing()
        # Qt kennt die natürliche, ungequetschte Größe aller Tabs.
        inhalt = bar.sizeHint().width()
        ziel = kategorie_breite(inhalt, nutzbar)
        if ziel != bar.width():
            bar.setMaximumWidth(ziel)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.kategorienbreite_aktualisieren()

# WWS-Anbindung (POS-Verkäufe erscheinen im Lagerjournal & werden direkt
# am Verkaufsort abgebucht – siehe warenwirtschaft.verkauf_an_ort)
try:
    from warenwirtschaft import (journal_eintrag as wws_journal,
                                 verkauf_an_ort, artikel_an_ort,
                                 load_lagerorte, verkaufsort_id,
                                 verkaufsort_name, sync_bestaende)
except ImportError:
    wws_journal = verkauf_an_ort = artikel_an_ort = None
    load_lagerorte = verkaufsort_id = verkaufsort_name = sync_bestaende = None


def _ort_name(ort_id):
    """Anzeigename eines Lagerorts (fürs Journal); Fallback 'Hauptlager'."""
    if load_lagerorte is None:
        return ""
    return next((o["name"] for o in load_lagerorte() if o["id"] == ort_id), "")


def _wws_buchen(items, info, ort_id=None):
    """POS-Bewegungen ins WWS-Lagerjournal spiegeln (mit Lagerort)."""
    if wws_journal is None:
        return
    stamm = _load(_S.ARTIKEL_PATH, "artikel")
    ek = {a.get("name", "").lower(): a.get("ek_preis", 0) for a in stamm}
    ort = _ort_name(ort_id) if ort_id else ""
    for it in items:
        if it.get("preis", 0) < 0:
            continue
        wws_journal("Verkauf (Kasse)", it["name"], -it["menge"],
                    -it["menge"] * ek.get(it["name"].lower(), 0), info,
                    lagerort=ort)


def _artikel_bestand_aendern(name, delta, info="POS-Gruppe", ort_id=None, *, artikel_id=None):
    """Sammelgruppenänderung ohne Ganzlisten-Replacement."""
    if not delta:
        return
    ort = ort_id if ort_id is not None else (verkaufsort_id() if verkaufsort_id else 'hl')
    LagerbewegungService().gruppen_korrektur(name, delta, ort, info, artikel_id=artikel_id)


def _pos_lager_buchen(items, ort_id, info):
    """Lager und Journal desselben POS-Belegs in einer Transaktion."""
    LagerbewegungService().pos_buchen(items, ort_id, info)


def _company_snapshot(app):
    mod = importlib.import_module(type(app).__module__)
    return mod.company_data_to_storage(app.get_company_data())


class ArtikelKachel(QPushButton):
    """Produktkachel mit Foto: Das Bild füllt die gesamte Kachel
    (Cover-Crop, abgerundet) statt nur als kleines Icon zu erscheinen.
    Name oben und Preis/Bestand unten auf halbtransparenten Balken;
    ohne Bild verhält sie sich wie ein normaler Text-Button."""

    def __init__(self, text, pixmap, parent=None):
        super().__init__(text, parent)
        self._pm = pixmap
        self._cover = None
        self._cover_key = None
        self.setIconSize(QSize(1, 1))   # kein Mini-Icon neben dem Text
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, ev):
        if self._pm is None:
            return super().paintEvent(ev)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(r, 6, 6)
        p.setClipPath(path)
        if not self.isEnabled():
            p.setOpacity(0.35)
        # Cover-Crop: Kachel komplett füllen, mittig, nur bei Größen-
        # änderung neu skalieren (Cache)
        key = (int(r.width()), int(r.height()))
        if self._cover_key != key:
            pm = self._pm.scaled(
                max(2, int(r.width())), max(2, int(r.height())),
                Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            x = max(0, (pm.width() - int(r.width())) // 2)
            y = max(0, (pm.height() - int(r.height())) // 2)
            self._cover = pm.copy(x, y, int(r.width()), int(r.height()))
            self._cover_key = key
        p.drawPixmap(r.topLeft(), self._cover)
        p.setOpacity(1.0)
        # Beschriftung: Name oben, Preis/Bestand unten (schwarze Balken)
        zeilen = [z for z in self.text().split("\n") if z]
        name = zeilen[0] if zeilen else ""
        unten = "  ·  ".join(zeilen[1:])
        fm = p.fontMetrics()
        bh = fm.height() + 8
        p.fillRect(QRectF(r.left(), r.bottom() - bh, r.width(), bh),
                   QColor(0, 0, 0, 165))
        p.setPen(QColor("#ffffff"))
        p.drawText(
            QRectF(r.left() + 6, r.bottom() - bh, r.width() - 12, bh),
            Qt.AlignVCenter | Qt.AlignHCenter,
            fm.elidedText(unten, Qt.ElideRight, int(r.width()) - 12))
        th = fm.height() + 6
        p.fillRect(QRectF(r.left(), r.top(), r.width(), th),
                   QColor(0, 0, 0, 165))
        f = QFont(self.font())
        f.setBold(True)
        p.setFont(f)
        fm2 = p.fontMetrics()
        p.drawText(QRectF(r.left() + 6, r.top(), r.width() - 12, th),
                   Qt.AlignVCenter,
                   fm2.elidedText(name, Qt.ElideRight, int(r.width()) - 12))
        p.setClipping(False)
        p.setPen(QColor("#3c3c3c"))
        p.drawRoundedRect(r, 6, 6)


class KasseTab(QWidget):
    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'splitter'):
            splitter_ausrichtung_anpassen(self.splitter, self.width(),
                                         grenze=1020)

    def __init__(self, app, *, initial_refresh=True):
        super().__init__()
        self.app = app
        # Im Hauptfenster wird die Kasse zunächst nur aufgebaut;
        # Produktbilder/Kacheln folgen beim ersten tatsächlichen Öffnen.
        # Eigenständige Nutzung behält das bisherige Verhalten.
        self._artikel_ansicht_bereit = False
        self.terminals = lade_terminals()   # echte SumUp-Reader + Simulation
        self.cart = []
        self._letzter_mailbeleg = None
        self._verzehrmodus = "inhaus"
        self.active_group_id = None
        self.state = load_kasse_state()
        # Kategorie-Leiste: Merker für Re-Entranzy-Schutz und
        # Change-Erkennung (kein Tab-Rebuild, wenn sich nichts ändert –
        # ein Rebuild DURCH den eigenen currentChanged-Klick frisst
        # sonst die Auswahl und lässt Tabs verschwinden).
        self._cat_sync = False
        self._cat_tabs = None
        self._refresh_produkte_geplant = False
        self._refresh_produkte_laeuft = False
        self._build_ui()
        if initial_refresh:
            self.refresh_produkte()
        # NEU: konfigurierbare Shortcuts (Profil aus der Kassenverwaltung)
        self.shortcut_manager = ShortcutManager(self)

    # ------------------------------------------------------------------ UI
    def _cat_minbreite_aktualisieren(self):
        """Kategorien nur so breit wie nötig; bei Platzmangel scrollen."""
        header = getattr(self, "produkt_filterleiste", None)
        if header is not None:
            header.kategorienbreite_aktualisieren()
        return self.cat_bar.width()

    def _refresh_produkte_spaeter(self):
        if self._refresh_produkte_geplant:
            return
        self._refresh_produkte_geplant = True
        QTimer.singleShot(0, self.refresh_produkte)

    def _build_ui(self):
        outer = QVBoxLayout(self)
        # Kompakte Raender (Style-Default ~9px wirkt an der Kasse
        # aufgetragen, da die Kacheln bis an den Rand sollen).
        outer.setContentsMargins(10, 8, 10, 6)
        outer.setSpacing(6)
        # Kassenstatus lebt jetzt in der Titelleiste (Topbar);
        # lbl_kasse bleibt als Textquelle erhalten (nicht sichtbar).
        self.lbl_kasse = QLabel("")
        f = QFont(); f.setBold(True)
        self.lbl_kasse.setFont(f)
        self.lbl_kasse.setVisible(False)
        # Status/Hinweise (TSE, Kasse geschlossen) wandern in die schwarze
        # Shell-Leiste (Fußzeile) – hier im Tab bewusst KEINE Extra-Zeile.
        main = QHBoxLayout()
        # Aufteilung Artikel-Fläche <-> Kassenbedienelemente ist ein
        # QSplitter: Der Trenner lässt sich dynamisch verschieben, die
        # Position wird persistent gespeichert (überlebt Neustarts).
        # Objektname + QSS (app.py / ui/qss_builder.py): Handle
        # TRANSPARENT – die Trennlinie zwischen Produktfläche und
        # 'Steuerung' ist unsichtbar, bleibt aber verschiebbar. Größerer
        # Griffbereich (12px) macht das Ziehen auch weit nach rechts
        # möglich (ehem. 8px).
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setObjectName("kasseSplitter")
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(6)
        main.addWidget(self.splitter)

        left_host = QWidget()
        left = QVBoxLayout(left_host)
        left.setContentsMargins(6, 2, 6, 0)
        # Eine gemeinsame Kopfzeile über der ARTIKELAUSWAHL:
        # Kategorien links, Verzehrart / MwSt. rechts. Das Ribbon und der
        # Kassen-Warenkorb bleiben dabei unverändert.
        self.produkt_filterleiste = _ProduktFilterleiste(left_host)
        self.cat_bar = QTabBar(self.produkt_filterleiste)
        self.cat_bar.setExpanding(False)
        self.cat_bar.setUsesScrollButtons(True)
        self.cat_bar.setDrawBase(False)
        self.cat_bar.setFixedHeight(40)
        self.cat_bar.setMinimumWidth(0)
        self.cat_bar.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.cat_bar.setObjectName("posKategorieLeiste")
        self.cat_bar.addTab("Alle")
        self.cat_bar.currentChanged.connect(lambda *_: self._refresh_produkte_spaeter())
        self.verzehrgruppe = QWidget(self.produkt_filterleiste)
        verzehr = QHBoxLayout(self.verzehrgruppe)
        verzehr.setContentsMargins(0, 0, 0, 0)
        verzehr.setSpacing(6)
        self.b_inhaus = QPushButton("In-Haus (19 %)")
        self.b_ausserhaus = QPushButton("Außer-Haus (7 %)")
        schalter = (self.b_inhaus, self.b_ausserhaus)
        breite = max(button.sizeHint().width() for button in schalter)
        for button in schalter:
            fett = QFont(button.font())
            fett.setBold(True)
            breite = max(breite, QFontMetrics(fett).horizontalAdvance(button.text()) + 34)
        for button in schalter:
            button.setFixedWidth(breite)
            button.setCheckable(True)
            button.setProperty("posVerzehr", True)
            button.setFixedHeight(36)
            button.setToolTip(
                "Nur verzehrortsabhängig besteuerte Speisen wechseln den MwSt.-Satz.")
            verzehr.addWidget(button)
        self.b_inhaus.clicked.connect(lambda: self._verzehrmodus_setzen("inhaus"))
        self.b_ausserhaus.clicked.connect(lambda: self._verzehrmodus_setzen("ausserhaus"))
        self.produkt_filterleiste.einrichten(self.cat_bar, self.verzehrgruppe)
        left.addWidget(self.produkt_filterleiste, 0)
        self._verzehr_buttons_aktualisieren()
        scroll = QScrollArea()
        scroll.setObjectName("posProduktScroll")
        scroll.setProperty("glasScrollInhalt", True)
        scroll.setWidgetResizable(True)
        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(2, 2, 2, 2)
        self.grid.setSpacing(6)
        scroll.setWidget(self.grid_host)
        left.addWidget(scroll, 1)
        # Suche UNTER den Produktkacheln
        srow = QHBoxLayout()
        srow.addWidget(QLabel("Suchen:"))
        self.e_search = QLineEdit()
        self.e_search.setProperty("glasSuchfeld", True)
        self.e_search.textChanged.connect(self.refresh_produkte)
        srow.addWidget(self.e_search)
        left.addLayout(srow)
        # Verkaufsort + Zahlterminal werden bei der Kasseneröffnung
        # festgelegt (ZaehlDialog) und im Kassen-State gespeichert –
        # hier im Tab bewusst KEINE Auswahl mehr.
        self.splitter.addWidget(left_host)

        right_host = QWidget()
        right = QVBoxLayout(right_host)
        right.setContentsMargins(6, 2, 6, 0)
        # Status-Zeile + Bedien-Knöpfe auf ZWEI Zeilen (früher alles in
        # einer): Statusmeldung + 'Gruppe laden...' + 'Belege...' +
        # 'KASSE ÖFFNEN' summierten sich zu ~960 px Mindestbreite - das
        # Splitter konnte die Produktfläche links nie verbreitern (Kasse
        # öffnete mit links = 38 %). Jetzt: Meldung oben (ganze Breite),
        # Knöpfe darunter -> Mindestbreite = breitester Knopf (~410 px).
        gb_g = QGroupBox()
        gg = QVBoxLayout(gb_g)
        gg.setContentsMargins(12, 8, 12, 8)
        gg.setSpacing(8)
        self.lbl_gruppe = QLabel("Keine Gruppe geladen – normaler Verkauf")
        self.lbl_gruppe.setStyleSheet("font-size: 11px; color: #8a8a8a;")
        gg.addWidget(self.lbl_gruppe)
        brow = QHBoxLayout()
        brow.setSpacing(8)
        b_gload = QPushButton("Gruppe laden...")
        b_gload.setToolTip("Sammelgruppe laden (offene Posten weiterverkaufen)")
        b_gload.setMinimumHeight(40)
        b_gload.clicked.connect(self._gruppe_laden)
        b_belege = QPushButton("Belege...")
        b_belege.setProperty("class", "secondary")
        b_belege.setMinimumHeight(40)
        b_belege.clicked.connect(self._belege_oeffnen)
        self.b_gclose = QPushButton("Schließen")
        self.b_gclose.setProperty("class", "secondary")
        self.b_gclose.setMinimumHeight(40)
        self.b_gclose.clicked.connect(self._gruppe_schliessen)
        self.b_gclose.setVisible(False)
        brow.addWidget(b_belege)
        brow.addWidget(b_gload)
        brow.addWidget(self.b_gclose)
        self.btn_open = QPushButton("KASSE ÖFFNEN")
        self.btn_open.setMinimumHeight(40)
        self.btn_open.setMinimumWidth(160)
        self.btn_open.setToolTip(
            "Öffnet die Kasse (Zählprotokoll). Bei geöffneter Kasse: "
            "schließt sie mit Z-Bericht (Tagesabschluss).")
        self.btn_open.clicked.connect(self._kasse_toggle)
        brow.addWidget(self.btn_open)
        gg.addLayout(brow)
        right.addWidget(gb_g)

        # Kunde wird NICHT mehr per Combo gewählt – touch-freundliche
        # Abfrage kommt beim Klick auf RECHNUNG (KundenTouchDialog).
        self._kunde_name = ""

        self.cart_table = QTableWidget(0, 5)
        self.cart_table.setHorizontalHeaderLabels(
            ["Artikel", "Menge", "Einzel", "Rabatt", "Summe"])
        header = self.cart_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for c, width in ((1, 74), (2, 96), (3, 108), (4, 118)):
            header.setSectionResizeMode(c, QHeaderView.Fixed)
            self.cart_table.setColumnWidth(c, width)
        self.cart_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.cart_table.cellDoubleClicked.connect(self._rabattzelle_oeffnen)
        self.cart_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.cart_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.cart_table.setAlternatingRowColors(True)
        # Warenkorbpositionen werden direkt per Zeilenklick ausgewählt;
        # der native Nummernrand war dafür nicht nötig.
        self.cart_table.verticalHeader().hide()
        self.cart_table.setStyleSheet(
            "QTableCornerButton::section { background: transparent; border: none; }"
            "QTableWidget::corner { background: transparent; border: none; }")
        right.addWidget(self.cart_table, 1)

        # Diese Gesamtzeile gehört sichtbar zur Tabelle, nicht zur Aktionsebene.
        summe = QHBoxLayout()
        summe.setContentsMargins(8, 0, 8, 0)
        self.lbl_netto = QLabel()
        self.lbl_total = QLabel()
        self.lbl_total.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        gesamt_font = QFont(self.lbl_total.font())
        gesamt_font.setBold(True)
        self.lbl_total.setFont(gesamt_font)
        summe.addWidget(self.lbl_netto)
        summe.addStretch(1)
        summe.addWidget(self.lbl_total)
        right.addLayout(summe)

        crow = QHBoxLayout()
        for text, slot, rolle in (("+", lambda: self._change_qty(1), "primary"),
                                  ("−", lambda: self._change_qty(-1), "secondary"),
                                  ("%", self._rabatt, "secondary"),
                                  ("Entfernen", self._remove, "danger"),
                                  ("Leeren", self._clear, "danger")):
            b = QPushButton(text)
            if text == "%":
                self.b_rabatt = b
                b.setToolTip("Rabatt auf die ausgewählte Position oder den gesamten Beleg")
                b.setAccessibleName("Rabatt")
            b.setProperty("class", rolle)
            b.setFixedHeight(52)
            b.clicked.connect(slot)
            crow.addWidget(b)
        right.addLayout(crow)

        grow = QHBoxLayout()
        b_gs_neu = QPushButton("GUTSCHEIN VERKAUFEN")
        b_gs_neu.setProperty("class", "primary")
        b_gs_neu.setFixedHeight(52)
        b_gs_neu.clicked.connect(self._gutschein_verkaufen)
        b_gs_ein = QPushButton("GUTSCHEIN EINLÖSEN")
        b_gs_ein.setProperty("class", "secondary")
        b_gs_ein.setFixedHeight(52)
        b_gs_ein.clicked.connect(self._gutschein_einloesen)
        grow.addWidget(b_gs_neu); grow.addWidget(b_gs_ein); grow.addStretch()
        from ui.shell import svg_icon
        self.b_kassenoptionen = QPushButton()
        self.b_kassenoptionen.setProperty("class", "secondary")
        self.b_kassenoptionen.setFixedSize(52, 52)
        self.b_kassenoptionen.setObjectName("posKassenoptionen")
        self.b_kassenoptionen.setStyleSheet("QPushButton#posKassenoptionen { padding: 0px; }")
        self.b_kassenoptionen.setIcon(svg_icon(
            '<path d="M10 3h4l.7 2.4 2 .9 2.2-1.1 2.1 3.6-1.9 1.6v2.2l1.9 1.6-2.1 3.6-2.2-1.1-2 .9L14 21h-4l-.7-2.4-2-.9-2.2 1.1L3 15.2l1.9-1.6v-2.2L3 9.8l2.1-3.6 2.2 1.1 2-.9z"/><circle cx="12" cy="12" r="3"/>',
            self.palette().text().color().name(), size=24))
        self.b_kassenoptionen.setIconSize(QSize(24, 24))
        self.b_kassenoptionen.setToolTip("Kassenoptionen und Verwaltung")
        self.b_kassenoptionen.setAccessibleName(self.b_kassenoptionen.toolTip())
        self.b_kassenoptionen.clicked.connect(self._kassenoptionen_oeffnen)
        grow.addWidget(self.b_kassenoptionen)
        right.addLayout(grow)
        self._kassenoptionen_bauen()

        prow = QHBoxLayout()
        self.btn_bar = QPushButton("BAR")
        self.btn_bar.setFixedHeight(52)
        self.btn_bar.clicked.connect(lambda: self._kassieren("bar"))
        self.btn_karte = QPushButton("KARTE")
        self.btn_karte.setFixedHeight(52)
        self.btn_karte.clicked.connect(lambda: self._kassieren("karte"))
        # NEU: Kauf auf Rechnung
        self.btn_rechnung = QPushButton("RECHNUNG")
        self.btn_rechnung.setFixedHeight(52)
        self.btn_rechnung.setProperty("class", "primary")
        self.btn_rechnung.setToolTip("Kauf auf Rechnung – Kunde muss "
                                     "ausgewählt sein.")
        self.btn_rechnung.clicked.connect(lambda: self._kassieren("rechnung"))
        self.btn_split = QPushButton("AUFTEILEN")
        self.btn_split.setFixedHeight(52)
        self.btn_split.setProperty("class", "secondary")
        self.btn_split.clicked.connect(lambda: self._kassieren("split"))
        prow.addWidget(self.btn_bar)
        prow.addWidget(self.btn_karte)
        prow.addWidget(self.btn_rechnung)
        prow.addWidget(self.btn_split)
        right.addLayout(prow)
        self.splitter.addWidget(right_host)
        # Aufteilung: gespeicherter Nutzerstand hat Vorrang, sonst die
        # Vorgabe 60/40 - angewendet wird das in showEvent, wenn die
        # Fensterbreite steht (hier ist der Splitter noch 0 breit).
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 2)
        self.splitter.splitterMoved.connect(
            lambda *_: self._splitter_speichern())
        outer.addLayout(main, 1)
        # TSE-Hinweis und Kassen-Status erscheinen in der schwarzen
        # Shell-Fußleiste (siehe ui/shell.py / ui/ribbon.py), nicht mehr
        # als eigene Zeile im Kassen-Tab.
    # Vorgabe-Aufteilung: links die Produktkacheln, rechts das
    # Bedienfeld - "in der Mitte bei 60 %" = 60 % links, Rest rechts.
    KASSE_SPLITTER_DEFAULT = 0.60

    def _splitter_speichern(self):
        """Aufteilung, die der Nutzer selbst gezogen hat, im
        Kassen-State ablegen - sie hat danach Vorrang und wird beim
        nächsten Öffnen WIEDERHERGESTELLT (statt jedes Mal den
        Default zu laden). Zusätzlich das Verhältnis: Pixel-Stände
        aus saveState() überstehen weder einen Größenwechsel noch den
        Neuaufbau des Tabs."""
        try:
            s = load_kasse_state()
            # QByteArray.toHex() liefert in PySide6 ein QByteArray - das
            # hat kein .decode(). Der alte Code scheiterte hier still,
            # die Nutzeraufteilung landete NIE in der Datei.
            hex_str = bytes(self.splitter.saveState().toHex()).decode("ascii")
            s["kasse_splitter"] = hex_str
            sizes = self.splitter.sizes()
            gesamt = sum(sizes)
            if gesamt > 0:
                s["kasse_splitter_verhaeltnis"] = round(
                    sizes[0] / gesamt, 4)
            save_kasse_state(s)
        except Exception as exc:
            print(f"Kassen-Splitter nicht speicherbar: {exc}")

    def _splitter_nutzerstand(self):
        """Gespeicherte Aufteilung des Nutzers: Verhältnis (0..1) oder
        'state' für ältere Pixel-Stände. None = nichts gespeichert,
        dann gilt die Vorgabe."""
        try:
            s = load_kasse_state()
        except Exception as exc:
            print(f"Kassen-State nicht lesbar: {exc}")
            return None
        try:
            verh = float(s.get("kasse_splitter_verhaeltnis"))
            if 0.05 <= verh <= 0.95:
                return verh
        except (TypeError, ValueError):
            pass
        if s.get("kasse_splitter"):
            return "state"
        return None

    def _splitter_wiederherstellen(self):
        """Älteren Pixel-Stand (saveState) anwenden, wenn kein Verhältnis
        gespeichert ist. True = angewendet."""
        try:
            roh = load_kasse_state().get("kasse_splitter")
            if not roh:
                return False
            ba = QByteArray.fromHex(
                roh if isinstance(roh, bytes)
                else str(roh).encode("ascii"))
            if ba.isEmpty():
                return False
            return bool(self.splitter.restoreState(ba))
        except Exception as exc:
            print(f"Kassen-Splitter nicht wiederherstellbar: {exc}")
            return False

    # ------------------------------------- Öffnen: Nutzerstand oder Vorgabe
    def showEvent(self, ev):
        """Kasse öffnet sich mit der AUFTEILUNG DES NUTZERS, wenn er den
        Trenner einmal verschoben hat (das wird gespeichert und beim
        nächsten Öffnen geladen). Ohne eigenen Stand gilt die Vorgabe
        60 % links (Produktkacheln) / 40 % rechts (Bedienfeld)."""
        super().showEvent(ev)
        self._splitter_anwenden(0)

    def _splitter_anwenden(self, versuch=0):
        """Nutzerstand (gespeichert) bzw. Vorgabe 60/40 setzen.

        Das Fenster ist kurz nach dem Öffnen noch nicht durchgelegt -
        dann kurz nachlaufen, bis die Breite steht, sonst ergäbe das
        Verhältnis Rechnungen mit 0 px."""
        splitter = getattr(self, "splitter", None)
        if splitter is None or splitter.widget(1) is None:
            return
        gesamt = splitter.width()
        if gesamt <= 0:
            if versuch < 10:
                QTimer.singleShot(0 if versuch < 2 else 40,
                                  lambda: self._splitter_anwenden(versuch + 1))
            return

        st = self._splitter_nutzerstand()
        if st == "state":
            if self._splitter_wiederherstellen():
                return
            st = None
        if isinstance(st, float):
            # Gespeicherte Nutzeraufteilung: exakt übernehmen - Qt
            # klammert selbst auf die Mindestbreite des Bedienfelds.
            links_px = int(gesamt * st)
            splitter.setSizes([links_px, gesamt - links_px])
            return

        # Vorgabe: 40 % rechts, aber nie unter dem, was der Inhalt braucht,
        # und links mindestens 320 px.
        rechts = splitter.widget(1)
        noetig = max(rechts.minimumSizeHint().width(),
                     rechts.sizeHint().width()) + 24
        rechts_px = max(int(gesamt * (1.0 - self.KASSE_SPLITTER_DEFAULT)),
                        noetig)
        rechts_px = max(320, min(rechts_px, gesamt - 320))
        splitter.setSizes([gesamt - rechts_px, rechts_px])

    # ------------------------------------- Rechnungs-Bon-Autodruck (immer)
    # Frühere Checkbox 'Bon zu POS-Rechnungen automatisch drucken' wurde
    # entfernt: Der Autodruck ist VERPFLICHTEND und läuft ohne Abfrage
    # im Druckdienst (print_record -> _drucke_pos_bon), sobald ein Beleg
    # aus der Kasse kommt (rec['kasse']) und keine Card-only-0-Technik
    # greift. Keine Einstellung mehr nötig.

    # ------------------------------------------------ Gutscheine (NEU)
    def _gutschein_verkaufen(self):
        wert, ok = QInputDialog.getDouble(self, "Gutschein verkaufen",
                                          "Gutscheinwert (EUR):",
                                          25.00, 1.00, 10000.00, 2)
        if not ok:
            return
        from core.storage import next_gutscheinnr
        code = next_gutscheinnr()
        items, g = self._items_view()
        items.append({"name": f"Gutschein {code}",
                      "beschreibung": "Gutscheinverkauf",
                      "menge": 1, "preis": round(wert, 2), "mwst": 0.0,
                      "gutschein_neu": {"code": code, "wert": round(wert, 2)}})
        if g and not self._gruppen_aenderung(g, items):
            return
        self._render()

    def _gutschein_einloesen(self):
        from core.storage import load_gutscheine
        code, ok = QInputDialog.getText(self, "Gutschein einlösen",
                                        "Gutschein-Nr. (z. B. GS-...):")
        if not ok or not code.strip():
            return
        code = code.strip().upper()
        items, _ = self._items_view()
        if any(str((it.get("gutschein_einloesung") or {}).get("code", "")).casefold() == code.casefold() for it in items):
            return QMessageBox.warning(self,"Gutschein","Dieser Gutschein ist bereits im aktuellen Warenkorb vorgemerkt.")
        gs = next((x for x in load_gutscheine()
                   if x["code"].upper() == code and x.get("status") == "aktiv"),
                  None)
        if not gs:
            return QMessageBox.warning(self, "Gutschein",
                                       "Gutschein unbekannt, eingelöst oder "
                                       "gesperrt.")
        rest = round(gs["wert"] - gs.get("eingeloest", 0.0), 2)
        total = self._total()
        if total <= 0:
            return QMessageBox.information(self, "Gutschein",
                                           "Warenkorb ist leer.")
        betrag = min(rest, total)
        items, g = self._items_view()
        items.append({"name": f"Gutschein {gs['code']}",
                      "beschreibung": f"Einlösung (Rest {rest:.2f} EUR)",
                      "menge": 1, "preis": -betrag, "mwst": 0.0,
                      "gutschein_einloesung": {"code": gs["code"],
                                               "betrag": betrag}})
        if g and not self._gruppen_aenderung(g, items):
            return
        self._render()
    # ---------------------------------------------------- Status / Öffnen
    def _belege_oeffnen(self):
        from pos.beleg_uebersicht import KassenBelegeDialog
        dlg = KassenBelegeDialog(self, self)
        dlg.exec()
        self.refresh_produkte()
    def _update_status(self):
        s = self.state
        if s.get("offen"):
            mode = " (Card-only)" if s.get("card_only") else \
                f" – Bargeld: {s.get('bargeld', 0):.2f} EUR"
            if s.get("verkaufsort"):
                mode += f" – Verkaufsort: {_ort_name(s['verkaufsort'])}"
            if s.get("terminal"):
                mode += f" – Terminal: {s['terminal']}"
            self.lbl_kasse.setText(
                f"Kasse GEÖFFNET seit {s.get('geoeffnet_am', '')}{mode}")
            self.lbl_kasse.setStyleSheet("color: #4caf7d;")
        else:
            self.lbl_kasse.setText("Kasse GESCHLOSSEN – bitte zuerst öffnen")
            self.lbl_kasse.setStyleSheet("color: #e05c5c;")
        # Toggle-Button neben der Sammelgruppe: öffnen <-> schließen
        # (Z-Bericht); Status selbst lebt in der Shell-Fußleiste.
        self.btn_open.setText("KASSE SCHLIESSEN (Z-BERICHT)"
                              if s.get("offen") else "KASSE ÖFFNEN")
        self.btn_open.setMinimumWidth(160 if not s.get("offen") else 260)
        # Zahl-Buttons bleiben KLICKBAR (Feedback statt stummem Klick):
        # Bei geschlossener Kasse zeigt _kassieren die Warnung "Die Kasse
        # ist geschlossen." - ausgegraute, tote Buttons verleiteten zu
        # genau dem Eindruck, die Buttons wuerden nichts tun.
        # NEU: Der BAR-Button wird komplett AUSGEBLENDET, wenn keine
        # Barkasse existiert (Kasse zu ODER Card-only-Kasse ohne
        # Bargeldlade) – es gibt dann schlicht nichts, was BAR tun
        # könnte. Split bleibt sichtbar (Karte+Rechnung-Aufteilung);
        # in einer Card-only-Kasse fängt _kassieren/split die Bar-
        # Teilzahlung mit einer Meldung ab.
        bar_moeglich = bool(s.get("offen")) and not s.get("card_only")
        self.btn_bar.setVisible(bar_moeglich)
        zu = not bool(s.get("offen"))
        self.btn_bar.setEnabled(True)
        self.btn_karte.setEnabled(True)
        self.btn_rechnung.setEnabled(True)
        self.btn_split.setEnabled(True)
        hinweis = "Kasse ist geschlossen – zuerst über 'KASSE ÖFFNEN' öffnen"
        for b in (self.btn_karte, self.btn_rechnung, self.btn_split):
            b.setToolTip(hinweis if zu else b.text())
        if bar_moeglich:
            self.btn_bar.setToolTip(self.btn_bar.text())
        # Terminals frisch laden (Kassenverwaltung kann gekoppelt haben)
        self.terminals = lade_terminals()
        # Status in die Titelleiste spiegeln (Badge neben dem Modultitel)
        app = self.app
        setter = getattr(app, "set_kassen_status", None)
        if callable(setter):
            setter(bool(s.get("offen")),
                   s.get("geoeffnet_am") or "", s.get("bargeld", 0.0),
                   bool(s.get("card_only")))

    def _verbundene_terminals(self):
        """Nur tatsächlich verbundene Terminals (für die Kartenzahlung)."""
        self.terminals = lade_terminals()
        return [t for t in self.terminals if t.verbunden]

    def _oeffnungs_terminal(self):
        """Bei der Kasseneröffnung gewähltes Terminal (Objekt oder None).

        Der Öffnungs-Dialog legt das Zahlterminal fest ('terminal_name'
        im Kassen-State, None = Nur-Bar). Nicht mehr vorhandene Terminals
        (z. B. nach Entfernen aus den Einstellungen) liefern None.
        """
        name = load_kasse_state().get("terminal_name")
        if not name:
            return None
        return next((t for t in lade_terminals() if t.name == name), None)

    def _terminal_waehlen(self):
        """Terminal für die Kartenzahlung bestimmen.

        Wurde bei der Kasseneröffnung ein Terminal gewählt, gilt dieses
        (Verbindung wird nötigenfalls aufgefrischt). Ohne Öffnungs-Auswahl
        wie bisher: 0 verbunden -> Warnung + None, 1 verbunden -> direkt,
        mehrere verbunden -> EINZELNES Auswahlfenster.
        """
        t = self._oeffnungs_terminal()
        if t is not None:
            if not t.verbunden:
                try:
                    t.verbinden()
                except Exception:
                    t.verbunden = False
            if not t.verbunden:
                QMessageBox.warning(
                    self, "Terminal",
                    f"Zahlterminal '{t.name}' ist nicht verbunden "
                    "(Kassenverwaltung).")
                return None
            return t
        verb = self._verbundene_terminals()
        if not verb:
            QMessageBox.warning(
                self, "Terminal",
                "Kein Zahlterminal verbunden (Kassenverwaltung).")
            return None
        if len(verb) == 1:
            return verb[0]
        dlg = TerminalAuswahlDialog(verb, betrag=self._total(), parent=self)
        if dlg.exec() != QDialog.Accepted or dlg.terminal is None:
            return None
        return dlg.terminal

    def _kassenoptionen_bauen(self):
        from PySide6.QtWidgets import QLayout
        from ui.sizing import fit_to_screen, wrap_in_scroll

        dialog = self._kassenoptionen = QDialog(self)
        dialog.setWindowTitle("Kassenoptionen")
        dialog.setModal(True)
        fit_to_screen(dialog, 480, 560)
        layout = QVBoxLayout(dialog)
        layout.setSpacing(10)
        inhalt = QWidget()
        gruppen = QVBoxLayout(inhalt)
        gruppen.setContentsMargins(0, 0, 0, 0)
        gruppen.setSpacing(10)
        gruppen.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        optionen = QGroupBox("Beim Kassieren")
        option_layout = QVBoxLayout(optionen)
        self.cb_pdf = _KassenoptionCheckbox("PDF erzeugen")
        self.cb_bewirtung = _KassenoptionCheckbox("Bewirtungsbeleg")
        self.cb_trinkgeld = _KassenoptionCheckbox("Trinkgeld abfragen")
        self.cb_trinkgeld.setChecked(True)
        for feld in (self.cb_pdf, self.cb_bewirtung, self.cb_trinkgeld):
            feld.setMinimumHeight(44)
            option_layout.addWidget(feld)
        from ui.shell import svg_icon

        self.b_belegmail = QPushButton("Letzten Beleg per E-Mail …")
        self.b_belegmail.setProperty("class", "secondary")
        self.b_belegmail.setFixedHeight(48)
        self.b_belegmail.setIcon(svg_icon('<path d="M3 5h18v14H3zM3 6l9 7 9-7"/>',
                                        self.palette().text().color().name()))
        self.b_belegmail.setToolTip("Öffnet die Vorschau des letzten gebuchten Kassenbelegs; kein automatischer Versand.")
        self.b_belegmail.clicked.connect(self._belegmail_aus_kassenoptionen)
        option_layout.addWidget(self.b_belegmail)
        gruppen.addWidget(optionen)
        self._kassenverwaltung_box = QGroupBox("Kassenverwaltung")
        steuerung = QVBoxLayout(self._kassenverwaltung_box)
        steuerung.setContentsMargins(12, 12, 12, 12)
        steuerung.setSpacing(8)
        self._optionen_status = QLabel()
        self._optionen_status.setWordWrap(True)
        steuerung.addWidget(self._optionen_status)
        self._optionen_kasse = QPushButton()
        self._optionen_einlage = QPushButton("Einlage · mit Stückelung")
        self._optionen_entnahme = QPushButton("Entnahme · mit Stückelung")
        for knopf in (self._optionen_kasse, self._optionen_einlage, self._optionen_entnahme):
            knopf.setProperty("class", "secondary")
            knopf.setFixedHeight(48)
            knopf.setAutoDefault(False)
            steuerung.addWidget(knopf)
        self._optionen_kasse.clicked.connect(lambda: self._optionen_verwaltung("kasse"))
        self._optionen_einlage.clicked.connect(lambda: self._optionen_verwaltung("Einlage"))
        self._optionen_entnahme.clicked.connect(lambda: self._optionen_verwaltung("Entnahme"))
        gruppen.addWidget(self._kassenverwaltung_box)
        gruppen.addStretch(1)
        layout.addWidget(wrap_in_scroll(inhalt), 1)
        schliessen = QPushButton("Schließen")
        schliessen.setProperty("class", "secondary")
        schliessen.setFixedHeight(48)
        schliessen.clicked.connect(dialog.accept)
        layout.addWidget(schliessen)

    def _optionen_darf(self, recht):
        session = getattr(self.app, "session", None)
        return session is None or (session.darf("tab_kassenverwaltung") and session.darf(recht))

    def _kassenoptionen_oeffnen(self):
        rec = self._letzter_mailbeleg_aktuell()
        self.b_belegmail.setVisible(self._belegmail_modus() != "aus" and self._darf_belegmail())
        self.b_belegmail.setEnabled(rec is not None)
        self.b_belegmail.setText(f"{rec['typ']} {rec['rechnungsnummer']} per E-Mail …"
                                 if rec else "Letzten Beleg per E-Mail …")
        panel = getattr(getattr(self.app, "kassenverwaltung_tab", None), "abschluss_panel", None)
        offen = bool(self.state.get("offen"))
        bargeld = offen and not self.state.get("card_only")
        self._optionen_status.setText("Kasse geöffnet" if offen else "Kasse geschlossen")
        self._optionen_kasse.setText("Kassenabschluss · Z-Bericht" if offen else "Kasse öffnen · Zählprotokoll")
        self._optionen_kasse.setProperty("class", "danger" if offen else "primary")
        self._optionen_kasse.style().unpolish(self._optionen_kasse)
        self._optionen_kasse.style().polish(self._optionen_kasse)
        self._optionen_kasse.setVisible(bool(panel and self._optionen_darf(
            "akt_kasse_abschluss" if offen else "akt_kv_oeffnen")))
        for knopf in (self._optionen_einlage, self._optionen_entnahme):
            knopf.setVisible(bool(panel and self._optionen_darf("akt_kv_bewegung")))
            knopf.setEnabled(bargeld)
            knopf.setToolTip("" if bargeld else "Nur bei geöffneter Barkasse verfügbar.")
        self._kassenoptionen.exec()

    @staticmethod
    def _belegmail_modus():
        from settings import load_settings

        modus = load_settings().get("pos_belegmail_modus")
        return modus if modus in ("aus", "manuell", "nach_verkauf") else "manuell"

    def _darf_belegmail(self):
        session = getattr(self.app, "session", None)
        return bool(getattr(self.app, "mail_service", None)) and (
            session is None or session.darf_aktion("auftraege.email"))

    def _belegmail_kontext(self):
        firma = self.app.get_company_data()
        return (_S.data_dir(), firma.get("id") or firma.get("profil_name") or firma.get("name"),
                getattr(self.app, "session", None))

    def _letzter_mailbeleg_aktuell(self):
        eintrag = self._letzter_mailbeleg
        if not eintrag or not self._darf_belegmail():
            return None
        pfad, firma, session = self._belegmail_kontext()
        if eintrag[0:2] != (pfad, firma) or eintrag[2] is not session:
            return None
        return eintrag[3]

    def _belegmail_aus_kassenoptionen(self):
        if self._belegmail_modus() == "aus" or self._letzter_mailbeleg_aktuell() is None:
            return
        self._kassenoptionen.accept()
        QTimer.singleShot(0, self, self._belegmail_oeffnen)

    def _belegmail_oeffnen(self, *, erwartet=None):
        modus = self._belegmail_modus()
        rec = self._letzter_mailbeleg_aktuell()
        if (rec is None or modus == "aus" or
                (erwartet is not None and (rec is not erwartet or modus != "nach_verkauf"))):
            return
        try:
            self.app.mail_service.email_pos_beleg(
                rec, ausloeser="nach_erstellung" if erwartet is not None else "manuell")
        except Exception as exc:
            QMessageBox.warning(self, "Beleg gespeichert · E-Mail-Entwurf nicht geöffnet",
                                f"Nicht erneut kassieren. Den Entwurf bei Bedarf erneut öffnen.\n{exc}")

    def _belegmail_nach_verkauf(self, rec):
        if not self._darf_belegmail():
            self._letzter_mailbeleg = None
            return
        self._letzter_mailbeleg = (*self._belegmail_kontext(), rec)
        if self._belegmail_modus() == "nach_verkauf":
            QTimer.singleShot(0, self, lambda: self._belegmail_oeffnen(erwartet=rec))

    def _optionen_verwaltung(self, aktion):
        panel = getattr(getattr(self.app, "kassenverwaltung_tab", None), "abschluss_panel", None)
        if panel is None:
            return
        if aktion == "kasse":
            recht = "akt_kasse_abschluss" if self.state.get("offen") else "akt_kv_oeffnen"
            if self._optionen_darf(recht):
                self._kassenoptionen.accept()
                self._kasse_toggle()
        elif (aktion in ("Einlage", "Entnahme") and self._optionen_darf("akt_kv_bewegung")
              and self.state.get("offen") and not self.state.get("card_only")):
            self._kassenoptionen.accept()
            panel._bewegung(aktion)
            self.state = load_kasse_state()
            self._update_status()

    def _kasse_toggle(self):
        """Ein Button für beides: Öffnen (Zählprotokoll) bzw. schließen
        (Z-Bericht/Tagesabschluss) – je nach Kassenzustand."""
        if self.state.get("offen"):
            kv = getattr(self.app, "kassenverwaltung_tab", None)
            if kv:
                kv.abschluss_panel.kassenabschluss()
                self.state = load_kasse_state()
                self._update_status()
        else:
            self._kasse_oeffnen()

    def _kasse_oeffnen(self):
        # Verkaufsort + Zahlterminal (falls mehrere verbunden) direkt bei
        # der Kasseneröffnung festlegen; Anmeldung bleibt unverändert.
        kv = getattr(self.app, "kassenverwaltung_tab", None)
        if kv:
            verkaufsorte = None
            terminals = None
            try:
                from warenwirtschaft import load_lagerorte as _orte
                verkaufsorte = [(o["id"], o["name"]) for o in _orte()]
            except Exception:
                verkaufsorte = None
            # Alle Terminals verbinden (inkl. echter SumUp-Reader) und
            # zur Auswahl übergeben – die Öffnung legt das Terminal fest.
            from pos.terminal import lade_terminals as _lade, \
                verbinde_terminals as _verbinde
            terminals = _lade()
            _verbinde(terminals)
            kv.abschluss_panel.kasse_oeffnen(
                verkaufsorte=verkaufsorte, terminals=terminals)
        self.state = load_kasse_state()
        self._update_status()

    # ----------------------------------------------------------- Produkte
    def _aktueller_verkaufsort(self):
        """Lagerort-ID, an dem POS-Verkäufe gebucht werden.

        Wird bei der Kasseneröffnung festgelegt (Kassen-State);
        Fallback: Standard-Verkaufsort aus der Warenwirtschaft.
        """
        d = self.state.get("verkaufsort")
        if d:
            return d
        return verkaufsort_id() if verkaufsort_id else None

    def refresh_produkte(self):
        self._refresh_produkte_geplant = False
        if getattr(self, "_refresh_produkte_laeuft", False):
            self._refresh_produkte_spaeter()
            return
        self._refresh_produkte_laeuft = True
        """Produktkacheln neu aufbauen (Suche + Kategorie-Filter).

        Wichtig: Die Kategorie-Leiste zuerst aus der VOLLSTÄNDIGEN
        Artikelliste synchronisieren und erst DANACH filtern – sonst
        baut sich die Leiste beim Klick auf einen Tab aus den schon
        gefilterten Kategorien neu auf und alle anderen Tabs
        verschwinden.
        """
        import time
        _perf_start = time.perf_counter()
        q = self.e_search.text().strip().lower() if hasattr(self, "e_search") else ""
        alle = _load(_S.ARTIKEL_PATH, "artikel")
        self._sync_kategorien(alle)
        kat = (self.cat_bar.tabText(self.cat_bar.currentIndex())
               if hasattr(self, "cat_bar") else "Alle")
        ort = self._aktueller_verkaufsort()
        # Artikel oder Filter unverändert? Kein deleteLater()/Neuaufbau
        # sämtlicher Kacheln. Kassenstatus/Warenkorb trotzdem nachziehen.
        # Legacy/Mini-Widgets ohne Verzehrart behalten ihren 3er-Cache-
        # Schlüssel; im echten POS ist die MwSt.-Auswahl Teil des Keys.
        modus = getattr(self, "_verzehrmodus", None)
        kachel_key = ((q, kat, ort, modus) if modus is not None else (q, kat, ort))
        if (getattr(self, "_last_kachel_filter", None) == kachel_key
                and getattr(self, "_last_kachel_data", None) == alle):
            self.state = load_kasse_state()
            self._update_status()
            self._render()
            self._refresh_produkte_laeuft = False
            return
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        artikel = [a for a in alle
                   if not q or q in a.get("name", "").lower()
                   or q in a.get("beschreibung", "").lower()]
        # Kategorie-Tab: Auswahl filtert die Kacheln
        if kat and kat != "Alle":
            artikel = [a for a in artikel
                       if (a.get("kategorie") or "Ohne Kategorie") == kat]
        row = 0
        for i, a in enumerate(artikel):
            # Sichtbarkeits-Haken (Artikelverwaltung/Wawi): Artikel ohne
            # 'pos_sichtbar' bleiben sichtbar (Altdaten)
            if a.get("pos_sichtbar") is False:
                continue
            # Bestand am gewählten Verkaufsort (sonst Gesamtbestand)
            if artikel_an_ort is not None and a.get("bestand") is not None:
                bestand = artikel_an_ort(a, ort)
            else:
                bestand = a.get("bestand")
            btxt = f"{a.get('name', '')}\n{artikelpreis(a, self._verzehrmodus):.2f} EUR"
            btxt += "\n∞" if bestand is None else f"\nBestand: {bestand:g}"
            # Artikelfoto: füllt die gesamte Kachel (Cover), Fallback:
            # normale Text-Kachel
            foto = None
            try:
                from core.artikelbilder import bild_pfad
                foto = bild_pfad(a)
            except Exception:
                foto = None
            pm = None
            if foto:
                cand = QPixmap(foto)
                if not cand.isNull():
                    pm = cand
            if pm is not None:
                b = ArtikelKachel(btxt, pm)
            else:
                b = QPushButton(btxt)
                b.setProperty("posTextKachel", True)
            b.setMinimumHeight(110)
            b.setMinimumWidth(150)
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            # Bestand 0: Klick erlaubt - _add/_stock_ok warnt mit
            # "Nicht genügend Bestand" (Feedback statt toter Kachel)
            b.clicked.connect(lambda _=False, art=a: self._add(art))
            self.grid.addWidget(b, row // 3, row % 3)
            row += 1
        if row == 0:
            # Leere Produktfläche erklärt sich selbst (statt stillem
            # Nichts): keine Artikel angelegt vs. Suche/Kategorie
            # ohne Treffer.
            if not alle and not q:
                hinweis = ("Noch keine Artikel angelegt.\n"
                           "Lege Artikel in der Artikelverwaltung oder "
                           "in der Warenwirtschaft an.")
            else:
                hinweis = ("Keine Artikel für die aktuelle "
                           "Suche/Kategorie.")
            lbl = QLabel(hinweis)
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setWordWrap(True)
            lbl.setStyleSheet("color: #8a8a8a; font-size: 14px; "
                              "padding: 40px; background: transparent;")
            self.grid.addWidget(lbl, 0, 0, 1, 3)
        self._artikel_ansicht_bereit = True
        self._last_kachel_filter = kachel_key
        self._last_kachel_data = alle
        perf = getattr(getattr(self, "app", None), "_perf_log", None)
        if perf is not None:
            perf.record("Kasse - Produktkacheln neu aufbauen",
                        (time.perf_counter() - _perf_start) * 1000,
                        threshold_ms=30)
            perf.flush("Kasse Produktaktualisierung")
        cur = getattr(self, "_kunde_name", "")
        self.state = load_kasse_state()
        self._update_status()
        self._render()
        self._cat_minbreite_aktualisieren()
        self._refresh_produkte_laeuft = False

    def _sync_kategorien(self, artikel=None):
        """Kategorie-Tabs über den Kacheln aktuell halten.

        ``artikel`` ist die VOLLSTÄNDIGE Artikelliste (die Tabs dürfen
        nicht aus einer schon gefilterten Liste abgeleitet werden).
        Tabs = 'Alle' + jede vergebene Kategorie (+ 'Ohne Kategorie',
        wenn es Artikel ohne Kategorie gibt). Die gewählte Kategorie
        bleibt erhalten; Rebuilds ohne Änderung werden übersprungen
        (Schutz vor Signal-Loop mit currentChanged -> refresh).
        """
        if not hasattr(self, "cat_bar") or self._cat_sync:
            return
        if artikel is None:
            artikel = _load(_S.ARTIKEL_PATH, "artikel")
        kats = sorted({(a.get("kategorie") or "Ohne Kategorie")
                       for a in artikel})
        tabs = ["Alle"] + kats
        if tabs == self._cat_tabs:
            return                        # nichts geändert -> kein Rebuild
        cur = self.cat_bar.tabText(self.cat_bar.currentIndex()) \
            if self.cat_bar.count() else "Alle"
        if cur not in tabs:
            cur = "Alle"
        self._cat_sync = True
        try:
            self.cat_bar.blockSignals(True)
            while self.cat_bar.count():
                self.cat_bar.removeTab(self.cat_bar.count() - 1)
            for t in tabs:
                self.cat_bar.addTab(t)
            self.cat_bar.setCurrentIndex(tabs.index(cur))
            # Nur 'Alle' (= keine Kategorien vergeben): Leiste komplett
            # ausblenden, statt eine leere Tab-Box zu zeigen.
            self.cat_bar.setVisible(len(tabs) > 1)
        finally:
            self.cat_bar.blockSignals(False)
            self._cat_sync = False
        self._cat_minbreite_aktualisieren()
        QTimer.singleShot(0, self._cat_minbreite_aktualisieren)
        self._cat_tabs = tabs

    # --------------------------------------------- Gruppen an der Kasse
    def _get_active_group(self):
        if not self.active_group_id:
            return None
        return next((g for g in load_gruppen()
                     if g["id"] == self.active_group_id
                     and g.get("status") == "offen"), None)

    def _gruppe_laden(self):
        dlg = GruppenAuswahlDialog(self)
        if dlg.exec() != QDialog.Accepted or not dlg.selected_id:
            return
        neue_id = dlg.selected_id
        # Nur lokal angelegte Artikel gehören zum Warenkorb. Eine bereits
        # geladene Sammelgruppe darf beim Wechsel niemals still überschrieben
        # oder als zweite Gruppe verbucht werden.
        if self.cart:
            frage = QMessageBox(self)
            frage.setWindowTitle("Warenkorb beim Gruppenwechsel")
            frage.setText("Es befinden sich bereits Artikel im Warenkorb.")
            frage.setInformativeText(
                "Sollen die Artikel verworfen oder zusätzlich in die "
                "gewählte Sammelgruppe übernommen werden?")
            b_ueber = frage.addButton("Artikel zur Gruppe hinzufügen", QMessageBox.AcceptRole)
            b_leer = frage.addButton("Warenkorb leeren und Gruppe laden", QMessageBox.DestructiveRole)
            frage.addButton("Abbrechen", QMessageBox.RejectRole)
            frage.exec()
            gewaehlt = frage.clickedButton()
            if gewaehlt not in (b_ueber, b_leer):
                return
            if gewaehlt == b_ueber:
                gruppe = next((g for g in load_gruppen() if
                               g.get("id") == neue_id and g.get("status") == "offen"), None)
                if not gruppe:
                    QMessageBox.warning(self, "Gruppe laden", "Die Gruppe ist nicht mehr offen.")
                    return
                if not self._gruppe_aus_warenkorb_erweitern(gruppe):
                    return
            # Ausschließlich nach bestätigter Aktion / erfolgreichem Speichern.
            self.cart.clear()
        self.active_group_id = neue_id
        self._gruppe_ui()

    def _gruppe_aus_warenkorb_erweitern(self, gruppe):
        """Warenkorb erst gemeinsam mit der tatsächlichen Lagerreservierung übertragen."""
        ort=self._aktueller_verkaufsort() or 'hl'
        neu=deepcopy(self.cart)
        lagerpositionen=[]
        for item in neu:
            if item.get("preis",0)>=0 and not item.get("gutschein_neu") and not item.get("gutschein_einloesung") and not item.get("pos_rabatt_id"):
                item["reserviert_lagerort_id"]=ort;lagerpositionen.append(item)
        def reservieren():
            for item in lagerpositionen:
                _artikel_bestand_aendern(item['name'],-item['menge'],f"Gruppe {gruppe['name']}",ort_id=ort,artikel_id=item.get('artikel_id'))
        return self._gruppen_aenderung(gruppe,deepcopy(gruppe.get("items",[]))+neu,reservieren)

    def _gruppen_reservierungsort(self,item):
        ort=item.get("reserviert_lagerort_id")
        if ort:return ort
        # Alte offene Gruppen ohne Herkunft: bei mehreren Orten niemals
        # eine Rückbuchung auf den gerade gewählten Ort raten.
        orte=LagerbewegungService._orte()
        if len(orte)==1:return next(iter(orte))
        raise ValueError("Der ursprüngliche Lagerort dieser offenen Altposition ist nicht gespeichert. Bitte Bestand und Gruppe prüfen.")

    def _gruppe_schliessen(self):
        self.active_group_id = None
        self._gruppe_ui()

    def _gruppe_ui(self):
        g = self._get_active_group()
        if g:
            perm = " [permanent]" if g.get("permanent") else ""
            kunde = f" – {g['kunde']}" if g.get("kunde") else ""
            self.lbl_gruppe.setText(f"GELADEN: {g['name']}{perm}{kunde}")
            self.lbl_gruppe.setStyleSheet("color: #d9a441; font-weight: bold;")
            self.b_gclose.setVisible(True)
        else:
            self.active_group_id = None
            self.lbl_gruppe.setText("Keine Gruppe geladen – normaler Verkauf")
            self.lbl_gruppe.setStyleSheet("")
            self.b_gclose.setVisible(False)
        self._update_status()
        self._render()

    # ------------------------------------------------ Warenkorb / Gruppe
    def _items_view(self):
        g = self._get_active_group()
        # Der Bearbeiter erhält eine Kopie. Nur so kann der Service die
        # unveränderte Ausgangsversion vor dem Speichern vergleichen.
        return (deepcopy(g.get("items", [])) if g else self.cart), g

    def _save_group_items(self, g, items):
        _rabatte_verteilen(items)
        _gruppe, revision = SammelgruppenService().hole(g['id'])
        if _gruppe is None or _gruppe.get('items') != g.get('items'):
            raise ValueError('Sammelgruppe wurde inzwischen verändert')
        SammelgruppenService().aendern(g['id'], {'items': items}, erwartet=revision)

    def _gruppen_aenderung(self, gruppe, items, lager_update=None):
        """Eine Gruppenänderung und ihre Lagerkorrektur sind eine Buchung.

        Bei einem Fehler entsteht kein inkonsistenter Stand. Der Dialog
        informiert über den Konflikt statt eine Ausnahme aus einem Qt-Slot
        in den Eventloop durchzureichen.
        """
        try:
            with _S.transaction():
                self._save_group_items(gruppe, items)
                if lager_update is not None:
                    lager_update()
        except Exception as exc:
            QMessageBox.warning(self, 'Sammelgruppe nicht geändert',
                                f'Änderung wurde nicht übernommen: {exc}\n'
                                'Bitte die Gruppe erneut laden.')
            self._render()
            return False
        return True

    def _stock_ok(self, art, zusatz, items, in_group):
        # Bestand am gewählten Verkaufsort prüfen (Lagerorte-Modell)
        if artikel_an_ort is not None and art.get("bestand") is not None:
            bestand = artikel_an_ort(art, self._aktueller_verkaufsort())
        else:
            bestand = art.get("bestand")
        if bestand is None:
            return True
        im_korb = 0 if in_group else sum(
            c["menge"] for c in items
            if (c["artikel_id"] == art.get("id") if c.get("artikel_id")
                else c["name"].casefold() == art["name"].casefold()))
        return im_korb + zusatz <= bestand

    def _verzehr_buttons_aktualisieren(self):
        for button, modus in ((self.b_inhaus, "inhaus"), (self.b_ausserhaus, "ausserhaus")):
            button.setChecked(modus == self._verzehrmodus)
            button.setProperty("class", "primary" if modus == self._verzehrmodus else "secondary")
            button.style().unpolish(button)
            button.style().polish(button)

    def _verzehrmodus_setzen(self, modus):
        if modus == self._verzehrmodus:
            self._verzehr_buttons_aktualisieren()
            return
        vorheriger_modus = self._verzehrmodus
        self._verzehrmodus = modus
        items, gruppe = self._items_view()
        # Ältere offene Gruppen enthalten noch keine Modus-Metadaten.
        # Diese anhand der Artikelstammdaten ergänzen, ohne Beträge zu
        # ändern und ohne Rabatt-/Gutscheinpositionen anzufassen.
        if any("steuer_umschaltbar" not in item for item in items):
            katalog = {str(a.get("name") or "").casefold(): a
                       for a in _load(_S.ARTIKEL_PATH, "artikel")}
            for item in items:
                if "steuer_umschaltbar" not in item:
                    basis = katalog.get(str(item.get("name") or "").casefold())
                    if basis and variabel(basis):
                        meta = steuerfelder(basis, self._verzehrmodus)
                        meta["preis_basis_brutto"] = item.get("preis", 0)
                        meta["mwst_standard"] = item.get("mwst", basis.get("mwst", 19))
                        item.update(meta)
                    elif basis:
                        item["steuer_umschaltbar"] = False
        modus_anwenden(items, modus)
        _rabatte_verteilen(items)
        if gruppe and not self._gruppen_aenderung(gruppe, items):
            self._verzehrmodus = vorheriger_modus
            self._verzehr_buttons_aktualisieren()
            return
        self._verzehr_buttons_aktualisieren()
        # Auch Kachelpreise dem neuen Verzehrtarif anpassen. Der
        # Kachel-Cache berücksichtigt dafür den Modus.
        self.refresh_produkte()

    def _add(self, art):
        items, g = self._items_view()
        if not self._stock_ok(art, 1, items, bool(g)):
            return QMessageBox.warning(
                self, "Lager", f"Nicht genügend Bestand für '{art['name']}'.")
        neu = {"name": art["name"], "artikel_id": art.get("id"),
               "beschreibung": art.get("beschreibung", ""),
               "menge": 1, "preis": artikelpreis(art, self._verzehrmodus),
               **steuerfelder(art, self._verzehrmodus)}
        ort=self._aktueller_verkaufsort() or 'hl'
        if g:neu["reserviert_lagerort_id"]=ort
        for it in items:
            gleiche_artikel = (it["artikel_id"] == neu["artikel_id"]
                               if it.get("artikel_id") else it["name"] == neu["name"])
            if (gleiche_artikel and it["preis"] == neu["preis"]
                    and it.get("mwst") == neu.get("mwst") and (not g or it.get("reserviert_lagerort_id")==ort)):
                it["menge"] += 1
                it["artikel_id"] = neu["artikel_id"]
                break
        else:
            items.append(neu)
        if g:
            if not self._gruppen_aenderung(
                g, items, lambda: _artikel_bestand_aendern(
                    art['name'], -1, f"Gruppe {g['name']}",
                    ort_id=ort, artikel_id=art.get("id"))):
                return
            self.refresh_produkte()
        else:
            self._render()

    def _sel_row(self):
        rows = {i.row() for i in self.cart_table.selectedIndexes()
                if not self.cart_table.isRowHidden(i.row())}
        return min(rows) if rows else None

    def _auswahl_aktuell(self, items, gruppe):
        return (getattr(self, "_rabatt_anzeigestand", None) == items
                and getattr(self, "_rabatt_anzeigegruppe", None) == (gruppe or {}).get("id"))

    def _auswahl_veraltet(self):
        self._render()
        return QMessageBox.warning(self, "Beleg", "Der Beleg wurde geändert. Bitte die Position erneut auswählen.")

    def _rabattzelle_oeffnen(self, row, column):
        if column != 3 or self.cart_table.isRowHidden(row):
            return
        items, gruppe = self._items_view()
        if not self._auswahl_aktuell(items, gruppe):
            return self._auswahl_veraltet()
        if 0 <= row < len(items) and rabattfaehig(items[row]):
            self.cart_table.selectRow(row)
            self._rabatt()

    def _change_qty(self, delta):
        r = self._sel_row()
        items, g = self._items_view()
        if r is None or r >= len(items):
            return
        if not self._auswahl_aktuell(items, g):
            return self._auswahl_veraltet()
        it = items[r]
        if it.get("gutschein_neu") or it.get("gutschein_einloesung"):
            if delta < 0:self._remove()
            return
        if it.get("pos_rabatt_id"):
            # Ein auf mehrere Steuersätze verteilter Nachlass ist eine
            # logische Rabattaktion, keine unabhängig multiplizierbare Ware.
            if delta < 0:self._remove()
            return
        ort=self._aktueller_verkaufsort() or 'hl'
        if g and it['preis'] >= 0:
            try:ort=self._gruppen_reservierungsort(it)
            except ValueError as exc:return QMessageBox.warning(self,"Lager",str(exc))
        if delta > 0:
            stamm = _load(_S.ARTIKEL_PATH, "artikel")
            if it.get("artikel_id"):
                art = next((a for a in stamm if a.get("id") == it["artikel_id"]), None)
            else:
                art = next((a for a in stamm
                            if a.get("name", "").lower() == it["name"].lower()), None)
            if art and not g and not self._stock_ok(art, 1, items, False):
                return QMessageBox.warning(self, "Lager",
                                           "Nicht genügend Bestand.")
        it["menge"] += delta
        if it["menge"] <= 0:
            del items[r]
        # Auswahl an der Position halten (bis woanders hingeklickt wird);
        # nach Löschen auf Nachbarposition rutschen.
        self._keep_row_next = min(r, len(items) - 1) if items else None
        if g:
            lager = (lambda: _artikel_bestand_aendern(
                it['name'], -delta, f"Gruppe {g['name']}",
                ort_id=ort,
                artikel_id=it.get("artikel_id"))) if it['preis'] >= 0 else None
            if not self._gruppen_aenderung(g, items, lager):
                return
            self.refresh_produkte()
        else:
            self._render()

    def _remove(self):
        r = self._sel_row()
        items, g = self._items_view()
        if r is None or r >= len(items):
            return
        if not self._auswahl_aktuell(items, g):
            return self._auswahl_veraltet()
        it=items[r];ort=self._aktueller_verkaufsort() or 'hl'
        if g and it['preis']>=0 and not it.get("gutschein_neu"):
            try:ort=self._gruppen_reservierungsort(it)
            except ValueError as exc:return QMessageBox.warning(self,"Lager",str(exc))
        items.pop(r)
        if it.get("pos_rabatt_id"):
            items[:] = [e for e in items if e.get("pos_rabatt_id") != it["pos_rabatt_id"]]
        self._keep_row_next = min(r, len(items) - 1) if items else None
        if g:
            lager = (lambda: _artikel_bestand_aendern(
                it['name'], it['menge'], f"Gruppe {g['name']} Korrektur",
                ort_id=ort,
                artikel_id=it.get("artikel_id"))) if it['preis'] >= 0 and not it.get("gutschein_neu") else None
            if not self._gruppen_aenderung(g, items, lager):
                return
            self.refresh_produkte()
        else:
            self._render()

    def _clear(self):
        items, g = self._items_view()
        if g:
            return QMessageBox.information(
                self, "Gruppe",
                "Gruppen positionsweise korrigieren oder abrechnen.")
        self.cart.clear()
        self._render()

    def _rabatt(self):
        items, g = self._items_view()
        if not items:
            return
        from pos.rabatt_dialog import RabattDialog, rabatt_betrag

        snapshot = deepcopy(items)
        r = self._sel_row()
        position = None
        positionswert = None
        if r is not None and r < len(items):
            if not self._auswahl_aktuell(snapshot, g):
                return self._auswahl_veraltet()
            if rabattfaehig(items[r]):
                position = (items[r]["name"], brutto_summe([items[r]]))
                positionswert = -brutto_summe(positionsnachlaesse(items, items[r]))
        dialog = RabattDialog(brutto_summe(items), self, position=position,
                              positionswert=positionswert)
        ergebnis = dialog.rabatt if dialog.exec() == QDialog.DialogCode.Accepted else None
        positionsrabatt = dialog.positionsrabatt
        dialog.deleteLater()
        if ergebnis is None:
            return
        wert, einheit = ergebnis
        items, aktuelle_gruppe = self._items_view()
        if items != snapshot or aktuelle_gruppe != g:
            self._render()
            return QMessageBox.warning(self, "Rabatt", "Der Beleg wurde geändert. Bitte den Rabatt erneut eingeben.")
        neu = deepcopy(items)
        try:
            if positionsrabatt:
                positionsrabatt_setzen(neu, r, wert, einheit)
            else:
                betrag = rabatt_betrag(brutto_summe(neu), wert, einheit)
                name = f"Rabatt ({wert:g}%)" if einheit == "%" else "Rabatt"
                neu.extend(nachlass_positionen(neu, betrag, name,
                    pos_rabatt_id=uuid.uuid4().hex, pos_rabatt_betrag=betrag))
            _rabatte_verteilen(neu)
        except ValueError as exc:
            return QMessageBox.warning(self, "Rabatt", str(exc))
        if g:
            if not self._gruppen_aenderung(g, neu):
                return
        else:
            self.cart[:] = neu
        self._keep_row_next = r
        self._render()

    def _total(self):
        items, gruppe = self._items_view()
        if not gruppe:_rabatte_verteilen(items)
        return brutto_summe(items)

    def _render(self):
        # Auswahl nach +/−/Entfernen wiederherstellen (_keep_row_next),
        # damit ein Posten markiert bleibt, bis woanders hingeklickt wird.
        keep = getattr(self, "_keep_row_next", None)
        self._keep_row_next = None
        items, gruppe = self._items_view()
        if not gruppe:_rabatte_verteilen(items)
        self._rabatt_anzeigestand = deepcopy(items)
        self._rabatt_anzeigegruppe = (gruppe or {}).get("id")
        self.cart_table.setRowCount(0)
        # Interne Positionsnachlaesse bleiben Teil der Buchungsdaten und
        # werden nur in der UI mit ihrer eindeutig verknuepften Ware vereint.
        verknuepfungen = {i: positionsnachlaesse(items, c) for i, c in enumerate(items)
                          if rabattfaehig(c) and c.get("pos_position_id")}
        verborgen = {id(e) for nachlaesse in verknuepfungen.values() for e in nachlaesse}
        sichtbar = []
        for c in items:
            r = self.cart_table.rowCount()
            self.cart_table.insertRow(r)
            if id(c) in verborgen:
                self.cart_table.setRowHidden(r, True)
                continue
            sichtbar.append(r)
            nachlaesse = verknuepfungen.get(r, [])
            wert = -brutto_summe(nachlaesse)
            vals = [c["name"], f"{c['menge']:g}", f"{c['preis']:.2f}",
                    f"{wert:.2f} EUR" if wert > 0 else "",
                    f"{brutto_summe([c] + nachlaesse):.2f} EUR"]
            for col, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if col:
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if col == 3 and rabattfaehig(c):
                    it.setToolTip("Doppelklick: Positionsrabatt ändern oder mit 0 entfernen")
                if c["preis"] < 0:
                    it.setForeground(QColor("#d9a441"))
                self.cart_table.setItem(r, col, it)
        if keep is not None and sichtbar:
            self.cart_table.selectRow(min(sichtbar, key=lambda row: (abs(row - keep), row)))
        netto = sum(zeile["netto"] for zeile in compute_tax_breakdown(items))
        self.lbl_netto.setText("Netto gesamt: " + self._summe_anzeigen(netto))
        self.lbl_total.setText("Brutto gesamt: " + self._summe_anzeigen(brutto_summe(items)))

    @staticmethod
    def _summe_anzeigen(wert):
        return f"{wert:,.2f} EUR".translate(str.maketrans(".,", ",."))

    # ------------------------------------------------------------ Zahlung
    def _current_terminal(self):
        """Terminal für Kartenzahlung (Rückwärtskompatibilität, z. B.
        SplitZahlungDialog): fragt ggf. per Einzelfenster ab."""
        return self._terminal_waehlen()

    def _bar_verbuchen(self, betrag, info="", bon_nr=None):
        pending = getattr(self, "_pos_pending", None)
        if pending is not None:
            pending.append(("cash", betrag, "Verkauf (bar)", info, bon_nr))
            return
        self.state = KassenBuchungsService().verbuchen(
            self.state, [("cash", betrag, "Verkauf (bar)", info, bon_nr)])
        self._update_status()

    def _trinkgeld_verbuchen(self, trinkgeld, bar, bon_nr):
        if not trinkgeld or trinkgeld <= 0:
            return
        typ = "Trinkgeld (bar)" if bar else "Trinkgeld (Karte)"
        info = f"Trinkgeld {trinkgeld:.2f} EUR zu Bon {bon_nr}"
        pending = getattr(self, "_pos_pending", None)
        if pending is not None:
            pending.append(("cash" if bar else "book", trinkgeld if bar else 0.0,
                            typ, info, bon_nr))
            return
        self.state = KassenBuchungsService().verbuchen(
            self.state, [("cash" if bar else "book",
                          trinkgeld if bar else 0.0, typ, info, bon_nr)])
        self._update_status()

    def _offene_buchungen_speichern(self):
        """Bar/Karte/Kassenbuch gemeinsam mit Beleg und Lager verbuchen."""
        pending = getattr(self, "_pos_pending", None) or []
        self.state = KassenBuchungsService().verbuchen(self.state, pending)

    def _frage_trinkgeld(self, betrag):
        """Trinkgeld-Dialog anzeigen (falls aktiviert und Betrag > 0)."""
        if not self.cb_trinkgeld.isChecked() or betrag <= 0:
            return 0.0
        dlg = TrinkgeldDialog(betrag, self)
        if dlg.exec() == QDialog.Accepted:
            return dlg.trinkgeld
        return 0.0

    def _kassieren(self, art):
        if not self.state.get("offen"):
            return QMessageBox.warning(self, "Kasse",
                                       "Die Kasse ist geschlossen.\n\n"
                                       "Bitte öffne die Kasse zuerst mit "
                                       "'KASSE ÖFFNEN' (Zählprotokoll).")
        g = self._get_active_group()
        if g:
            methode = {"bar": "Bar", "karte": "Karte",
                       "rechnung": "Überweisung (Rechnung)",
                       "split": "Aufteilen (mehrere Zahlungen)"}[art]
            return self.gruppe_abrechnen(g["id"], methode=methode)
        if art == "split":
            return QMessageBox.information(
                self, "Aufteilen",
                "Aufteilen ist für Sammelgruppen vorgesehen.")
        if not self.cart:
            return QMessageBox.information(self, "Kasse",
                                           "Der Warenkorb ist leer.")
        betrag = self._total()
        # FIX: 0-EUR-Bons (100 % Rabatt) zulassen; nur negative Beträge sperren
        if betrag < 0:
            return QMessageBox.warning(self, "Kasse",
                                       "Ungültiger Gesamtbetrag.")
        self._pos_pending = None
        bon_nr = next_bon_nr()
        kasse_info = {"zahlart": art, "bon_nr": bon_nr}

        if betrag == 0:
            # NEU: 100%-Rabatt-Bon – keine Zahlung nötig, trotzdem
            # Beleg + Kassenbuch-Eintrag (Nachvollziehbarkeit)
            kasse_info["zahlart"] = "ohne Zahlung (0,00 EUR)"
            zahlung = {"methoden": ["Bar"], "andere_text": "", "konten": [],
                       "primaer_iban": None, "qr_auf_bon": False}
            self._pos_pending = [("book", 0.0, "Verkauf (bar)",
                                  "0-EUR-Bon (100% Rabatt)", bon_nr)]
        elif art == "bar":
            if self.state.get("card_only"):
                return QMessageBox.warning(self, "Kasse", "Card-only-Kasse.")
            trinkgeld = self._frage_trinkgeld(betrag)                  # NEU
            dlg = BarzahlungDialog(betrag + trinkgeld,
                                   self.state.get("bargeld", 0), self)
            if dlg.exec() != QDialog.Accepted:
                return
            kasse_info.update({"gegeben": dlg.gegeben,
                               "rueckgeld": dlg.rueckgeld})
            if trinkgeld > 0:
                kasse_info.update({"trinkgeld": trinkgeld,
                                   "betrag_mit_tg": betrag + trinkgeld})
            zahlung = {"methoden": ["Bar"], "andere_text": "", "konten": [],
                       "primaer_iban": None, "qr_auf_bon": False}
            self._pos_pending = []
            self._bar_verbuchen(betrag, bon_nr=bon_nr)
            self._trinkgeld_verbuchen(trinkgeld, True, bon_nr)
        elif art == "rechnung":
            # NEU: Kauf auf Rechnung an der Kasse
            return self._kassieren_rechnung(betrag, bon_nr)
        else:  # Karte
            trinkgeld = self._frage_trinkgeld(betrag)                  # NEU
            t = self._terminal_waehlen()
            if t is None:
                return
            dlg = KartenzahlungDialog(t, betrag + trinkgeld, self)
            dlg.exec()
            if not dlg.erfolgreich:
                return
            if not self._kartenzahlung_registrieren(kasse_info, t, dlg, betrag + trinkgeld):
                return
            if trinkgeld > 0:
                kasse_info.update({"trinkgeld": trinkgeld,
                                   "betrag_mit_tg": betrag + trinkgeld})
            kartenart = (dlg.kartendaten or {}).get("kartenart",
                                                    "Kartenzahlung")
            zahlung = {"methoden": ["Andere"],
                       "andere_text": f"{kartenart} ({t.name})",
                       "konten": [], "primaer_iban": None,
                       "qr_auf_bon": False}
            self._pos_pending = [("book", betrag, "Verkauf (Karte)",
                                  kartenart, bon_nr)]
            self._trinkgeld_verbuchen(trinkgeld, False, bon_nr)

        if not self._finalisieren(self.cart, betrag, zahlung, kasse_info,
                                 kunde_name=getattr(self, "_kunde_name", "")):
            return
        self.cart.clear()
        self.refresh_produkte()

    def _kassieren_rechnung(self, betrag, bon_nr):
        """NEU: Kauf auf Rechnung direkt an der Kasse.
        Touch-freundliche Kundenabfrage; Bon wird zusätzlich zur Rechnung
        erstellt."""
        from ui.kunden_touch import KundenTouchDialog
        dlg = KundenTouchDialog(self)
        if dlg.exec() != QDialog.Accepted or not dlg.selected:
            return None
        kunde = dlg.selected
        kunde_name = kunde.get("name", "")
        if not kunde.get("kauf_auf_rechnung"):
            if QMessageBox.question(
                    self, "Kauf auf Rechnung",
                    f"'{kunde_name}' ist NICHT für Kauf auf Rechnung "
                    "freigeschaltet (Tab 'Kunden').\n\nTrotzdem fortfahren?",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No) != QMessageBox.Yes:
                return
        zd = self.app.get_zahlung_data()
        if not zd.get("konten"):
            QMessageBox.information(
                self, "Hinweis",
                "Keine Überweisungskonten konfiguriert (Tab 'Belegart & "
                "Empfänger') – der Bon enthält keine IBAN/Girocode.")
        # GIROCODE-FIX: qr_auf_bon aus den Beleg-Einstellungen übernehmen
        # (vorher hart codiert False -> QR wurde nie gedruckt)
        zahlung = {"methoden": ["Überweisung"], "andere_text": "",
                   "konten": zd.get("konten", []),
                   "primaer_iban": zd.get("primaer_iban"),
                   "qr_auf_bon": zd.get("qr_auf_bon", True)}
        kasse_info = {"zahlart": "Rechnung", "bon_nr": bon_nr}
        if not self._finalisieren(self.cart, betrag, zahlung, kasse_info,
                                 kunde_name=kunde_name, kunde=kunde, typ="Rechnung"):
            return
        self.cart.clear()
        self.refresh_produkte()

    # ------------------------------------------------- Gruppe abrechnen
    def gruppe_abrechnen(self, gid, methode=None):
        gruppen = load_gruppen()
        g = next((x for x in gruppen if x["id"] == gid), None)
        if not g or not g.get("items"):
            return QMessageBox.information(self, "Sammelgruppe",
                                           "Keine offenen Posten.")
        kunde_name = g.get("kunde", "")
        kunde = None
        if kunde_name or g.get("kundennr"):
            kunden = _load(_S.KUNDEN_PATH, "kunden")
            nummer = g.get("kundennr")
            treffer = [k for k in kunden if (k.get("kundennr") == nummer if nummer
                                            else k.get("name") == kunde_name)]
            if len(treffer) == 1:
                kunde = treffer[0]
                kunde_name = kunde.get("name", "")
            elif nummer or treffer:
                return QMessageBox.warning(self, "Sammelgruppe",
                    "Der Kunde ist nicht eindeutig zugeordnet. "
                    "Bitte den Kunden in der Gruppenverwaltung erneut auswählen.")
        betrag = gruppen_summe(g)
        if methode is None:
            methode = g.get("zahlungsmethode", "")
        if not methode:
            methode, ok = QInputDialog.getItem(
                self, "Gruppe abrechnen",
                f"'{g['name']}' – {betrag:.2f} EUR\nZahlungsart:",
                ABRECHNUNGS_OPTIONEN, 0, False)
            if not ok:
                return
        self._pos_pending = None
        bon_nr = next_bon_nr()
        kasse_info = {"zahlart": methode, "sammelgruppe": g["name"],
                      "bon_nr": bon_nr}
        typ = "Quittung"
        if methode.startswith("Aufteilen"):
            dlg = SplitZahlungDialog(betrag, self, info=g["name"],
                                     parent=self, bon_nr=bon_nr)
            dlg.exec()
            if not dlg.abgeschlossen:
                if dlg.splits:
                    QMessageBox.warning(
                        self, "Split unvollständig",
                        "Gruppe bleibt offen. Lokale Split-Buchungen "
                        "werden erst beim vollständigen Abschluss gespeichert. "
                        "Bereits bestätigte Kartenzahlungen müssen vor erneutem "
                        "Kassieren im Kartenabgleich geprüft werden.")
                return
            zahlung = {"methoden": ["Andere"],
                       "andere_text": "Splitzahlung (" + ", ".join(
                           f"{s['methode']} {s['betrag']:.2f}"
                           for s in dlg.splits) + ")",
                       "konten": [], "primaer_iban": None,
                       "qr_auf_bon": False}
            kasse_info["splits"] = dlg.splits
            self._pos_pending = []
            for anteil in dlg.splits:
                methode_anteil = anteil['methode']
                self._pos_pending.append((
                    'cash' if methode_anteil == 'Bar' else 'book',
                    anteil['betrag'],
                    'Verkauf (bar)' if methode_anteil == 'Bar' else 'Verkauf (Karte)',
                    f"Split {g['name']}", bon_nr))
            # NEU: Kartendaten der letzten Kartenteilzahlung auf den Bon
            kd = next((s.get("kartendaten") for s in reversed(dlg.splits)
                       if s.get("kartendaten")), None)
            if kd:
                kasse_info["kartendaten"] = kd
        elif methode == "Bar":
            if self.state.get("card_only"):
                return QMessageBox.warning(self, "Kasse", "Card-only-Kasse.")
            trinkgeld = self._frage_trinkgeld(betrag)                  # NEU
            dlg = BarzahlungDialog(betrag + trinkgeld,
                                   self.state.get("bargeld", 0), self)
            if dlg.exec() != QDialog.Accepted:
                return
            kasse_info.update({"gegeben": dlg.gegeben,
                               "rueckgeld": dlg.rueckgeld})
            if trinkgeld > 0:
                kasse_info.update({"trinkgeld": trinkgeld,
                                   "betrag_mit_tg": betrag + trinkgeld})
            zahlung = {"methoden": ["Bar"], "andere_text": "", "konten": [],
                       "primaer_iban": None, "qr_auf_bon": False}
            self._pos_pending = []
            self._bar_verbuchen(betrag, g["name"], bon_nr=bon_nr)
            self._trinkgeld_verbuchen(trinkgeld, True, bon_nr)
        elif methode == "Karte":
            trinkgeld = self._frage_trinkgeld(betrag)                  # NEU
            t = self._terminal_waehlen()
            if t is None:
                return
            dlg = KartenzahlungDialog(t, betrag + trinkgeld, self)
            dlg.exec()
            if not dlg.erfolgreich:
                return
            if not self._kartenzahlung_registrieren(kasse_info, t, dlg, betrag + trinkgeld):
                return
            if trinkgeld > 0:
                kasse_info.update({"trinkgeld": trinkgeld,
                                   "betrag_mit_tg": betrag + trinkgeld})
            kartenart = (dlg.kartendaten or {}).get("kartenart",
                                                    "Kartenzahlung")
            zahlung = {"methoden": ["Andere"],
                       "andere_text": f"{kartenart} ({t.name})",
                       "konten": [], "primaer_iban": None,
                       "qr_auf_bon": False}
            self._pos_pending = [("book", betrag, "Verkauf (Karte)",
                                  f"Gruppe {g['name']} – {kartenart}", bon_nr)]
            self._trinkgeld_verbuchen(trinkgeld, False, bon_nr)
        else:  # Überweisung (Rechnung)
            zd = self.app.get_zahlung_data()
            # GIROCODE-FIX: qr_auf_bon aus den Einstellungen statt False
            zahlung = {"methoden": ["Überweisung"], "andere_text": "",
                       "konten": zd.get("konten", []),
                       "primaer_iban": zd.get("primaer_iban"),
                       "qr_auf_bon": zd.get("qr_auf_bon", True)}
            typ = "Rechnung"
        if not self._finalisieren(g["items"], betrag, zahlung, kasse_info,
                                 kunde_name=kunde_name, kunde=kunde, typ=typ,
                                 lager_schon_gebucht=True, gruppe_id=gid):
            return
        gruppen = load_gruppen()
        g2 = next((x for x in gruppen if x["id"] == gid), None)
        if self.active_group_id == gid and not (g2 and g2.get("permanent")):
            self.active_group_id = None
        self._gruppe_ui()
        kv = getattr(self.app, "kassenverwaltung_tab", None)
        if kv:
            kv.refresh()

    # ------------------------------------------------------ Finalisieren
    def _kartenzahlung_registrieren(self, info, terminal, dialog, betrag):
        referenz = dialog.transaktions_id
        bezeichnung = f"{terminal.name} ({terminal.modell})"
        try:
            ZahlungsAbgleichService().registrieren(
                transaktions_id=referenz, terminal=bezeichnung,
                betrag=betrag, bon_nr=info["bon_nr"])
        except Exception as exc:
            QMessageBox.critical(self, "Kartenzahlung manuell abgleichen",
                f"Das Terminal hat {betrag:.2f} EUR bestätigt. "
                f"Transaktion {referenz or 'ohne Referenz'}.\n\n"
                f"Das Abgleichjournal konnte nicht gespeichert werden: {exc}\n"
                "Bitte die Karte nicht erneut belasten und zuerst das Terminal prüfen.")
            return False
        info.update(terminal=bezeichnung, transaktions_id=referenz, kartendaten=dialog.kartendaten)
        return True

    def _finalisieren(self, items, betrag, zahlung, kasse_info,
                      kunde_name="", typ="Quittung",
                      lager_schon_gebucht=False, gruppe_id=None, *, kunde=None):
        """Bereitet UI-Daten vor; alle SQL-Buchungen laufen im POSAbschlussService.

        Qt-Updates erfolgen erst nach dem Commit. Bereits bestätigte externe
        Kartenzahlungen können durch SQLite nicht zurückgerollt werden.
        """
        bon_nr = kasse_info.get("bon_nr")
        try:
            terminal_abgleich = None
            if kasse_info.get('splits'):
                terminal_abgleich = []
                for split in kasse_info['splits']:
                    if split.get('methode') != 'Karte':
                        continue
                    abgleich = {
                        'transaktions_id': split['transaktions_id'],
                        'terminal': str(split['terminal']),
                        'betrag': split['betrag']}
                    ZahlungsAbgleichService().registrieren(
                        transaktions_id=abgleich['transaktions_id'],
                        terminal=abgleich['terminal'],
                        betrag=split['betrag'], bon_nr=bon_nr)
                    terminal_abgleich.append(abgleich)
                if not terminal_abgleich:
                    terminal_abgleich = None
            elif kasse_info.get('transaktions_id'):
                terminal_abgleich = {
                    'transaktions_id': str(kasse_info['transaktions_id']),
                    'terminal': str(kasse_info.get('terminal') or 'Terminal unbekannt'),
                }
                ZahlungsAbgleichService().registrieren(
                    **terminal_abgleich,
                    betrag=kasse_info.get('betrag_mit_tg', betrag),
                    bon_nr=bon_nr)

            app = self.app
            import time
            _perf_start = time.perf_counter()
            _perf = getattr(app, "_perf_log", None)
            kasse_info["zeitpunkt"] = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
            kasse_info["verzehrart"] = self._verzehrmodus
            # Derselbe Ort wird im Bon gespeichert und an die Lagerbuchung übergeben.
            if not lager_schon_gebucht:
                kasse_info["verkaufsort_id"] = self._aktueller_verkaufsort()
            if kunde_name:
                kasse_info["kunde"] = kunde_name
            bewirtung = bool(getattr(self, "cb_bewirtung", None) and
                             self.cb_bewirtung.isChecked())
            if bewirtung:
                kasse_info["bewirtung"] = True
            # Ohne ausgewählten Kunden muss kein kompletter Kundenstamm geladen
            # werden; der normale POS-Barverkauf bleibt damit unabhängig von der
            # Anzahl gespeicherter Kunden.
            if kunde is None and kunde_name:
                kunden = [k for k in _load(_S.KUNDEN_PATH, "kunden") if k.get("name") == kunde_name]
                kunde = kunden[0] if len(kunden) == 1 else None
            if kunde:
                empf = {"name": kunde.get("name", ""),
                        "adresse_zeilen": kunde.get("adresse_zeilen", []),
                        "email": kunde.get("email", ""),
                        "kundennr": kunde.get("kundennr", "")}
            else:
                empf = {"name": kunde_name, "adresse_zeilen": [],
                        "email": "", "kundennr": ""}
            from core.pos_belegnummer import neue_pos_belegnummer, pos_belegstatus
            jetzt = datetime.now()
            from core.pos_ausgabe import ausgabe_fuer_pos
            rec = {"id": uuid.uuid4().hex,
                   "rechnungsnummer": neue_pos_belegnummer(typ, bon_nr),
                   "ausgabe": ausgabe_fuer_pos(typ),
                   "typ": typ, "firma_snapshot": _company_snapshot(app),
                   "empfaenger": empf, "items": [dict(c) for c in items],
                   "footer_notes": app.get_footer_text(),
                   "datum": jetzt.strftime("%d.%m.%Y"),
                   "uhrzeit": jetzt.strftime("%H:%M:%S"),
                   "faellig": None,
                   "gesamtbetrag": betrag,
                   "verzehrart": self._verzehrmodus,
                   "bezahlter_betrag": (betrag if typ == "Quittung"
                         and pos_belegstatus(typ, kasse_info.get("zahlart")) == "bezahlt"
                         else 0.0),
                   "status": pos_belegstatus(typ, kasse_info.get("zahlart")),
                   "mahnstufe": 0, "mahnungen": [], "pdf_pfad": None,
                   "zahlung": zahlung, "kasse": kasse_info}
            session = getattr(app, "session", None)
            if session:
                rec["ersteller"] = rec["bearbeiter"] = session.name or session.login

            def signieren():
                start = time.perf_counter()
                kasse_info["tse"] = TSESimulation.sign(
                    bon_nr, betrag, kasse_info.get("zahlart", ""))
                if _perf is not None:
                    _perf.record("Kasse Abschluss - TSE-Zaehler",
                                 (time.perf_counter() - start) * 1000,
                                 threshold_ms=10)

            def lager_buchen(beleg):
                ort = kasse_info.get("verkaufsort_id")
                if verkauf_an_ort is not None:
                    _pos_lager_buchen(beleg["items"], ort,
                                      f"Bon {beleg['rechnungsnummer']}")
                else:
                    # Historischer Pfad ohne Lagerort-Modell bleibt kompatibel.
                    app._deduct_stock(beleg["items"])
                    _wws_buchen(beleg["items"], f"Bon {beleg['rechnungsnummer']}")

            self.state = POSAbschlussService().abschliessen(
                beleg=rec, kassenstatus=self.state,
                buchungen=getattr(self, "_pos_pending", None) or [],
                signieren=signieren,
                lager_buchen=None if lager_schon_gebucht else lager_buchen,
                gruppe_id=gruppe_id, terminal_abgleich=terminal_abgleich)
        except Exception as exc:
            self._pos_pending = None
            if kasse_info.get("transaktions_id") or any(
                    x.get('transaktions_id') for x in kasse_info.get('splits', [])):
                referenzen = ([kasse_info['transaktions_id']]
                              if kasse_info.get('transaktions_id') else
                              [x['transaktions_id'] for x in kasse_info['splits']
                               if x.get('transaktions_id')])
                QMessageBox.critical(
                    self, "Kassenabschluss – Zahlung prüfen",
                    "Die Kartenzahlung wurde am Terminal bereits bestätigt, "
                    "aber der Kassenbeleg konnte nicht gespeichert werden.\n\n"
                    f"Terminal-Transaktion(en): {', '.join(referenzen)}\n"
                    f"Fehler: {exc}\n\n"
                    "NICHT erneut die Karte belasten! Bei Splitzahlungen "
                    "auch bereits erhaltenes Bargeld manuell abgleichen. "
                    "Die bestätigte Kartenzahlung wird "
                    "nach Möglichkeit im lokalen Abgleichjournal gespeichert.")
            else:
                QMessageBox.critical(
                    self, "Kassenabschluss fehlgeschlagen",
                    f"Der Verkauf konnte nicht gespeichert werden: {exc}\n"
                    "Der Warenkorb bzw. die Sammelgruppe bleibt erhalten."
                    + (" Bereits erhaltene Split-Teilzahlungen bitte manuell "
                       "abgleichen, nicht erneut einfordern."
                       if kasse_info.get('splits') else ""))
            return False
        self._pos_pending = None
        # UI-/Listenänderungen niemals während einer Schreibtransaktion.
        app.belege_records.append(rec)
        if bewirtung:
            self.cb_bewirtung.setChecked(False)
        if not lager_schon_gebucht and verkauf_an_ort is not None:
            if hasattr(app, "refresh_artikelverwaltung"):
                try:
                    app.refresh_artikelverwaltung()
                except Exception:
                    # Ein UI-Refresh darf den bereits gebuchten Verkauf
                    # nicht erneut als fehlgeschlagen erscheinen lassen.
                    pass
        if _perf is not None:
            _perf.record("Kasse Abschluss - Datenbanktransaktion",
                         (time.perf_counter() - _perf_start) * 1000,
                         threshold_ms=10)
        _ui_start = time.perf_counter()
        try:
            app.refresh_belege_view()
        except Exception:
            # Beleg ist bereits persistent; kein erneuter Kassier-Versuch.
            pass
        if _perf is not None:
            _perf.record("Kasse Abschluss - Beleguebersicht aktualisieren",
                         (time.perf_counter() - _ui_start) * 1000,
                         threshold_ms=10)
            _perf.record("Kasse Abschluss - Bis Erfolgsmeldung",
                         (time.perf_counter() - _perf_start) * 1000,
                         threshold_ms=10)
            _perf.flush("Kasse Verkaufsabschluss")
        msg = (f"Beleg {rec['rechnungsnummer']} über {betrag:.2f} EUR.\n"
               f"TSE-Signatur (SIMULIERT): "
               f"{kasse_info['tse']['signatur'][:16]}... "
               f"(Zähler {kasse_info['tse']['signatur_zaehler']})")
        if kasse_info.get("trinkgeld"):
            msg += f"\nTrinkgeld: {kasse_info['trinkgeld']:.2f} EUR"
        if kasse_info.get("rueckgeld") is not None:
            msg += f"\nRückgeld: {kasse_info['rueckgeld']:.2f} EUR"
        if kasse_info.get("kartendaten"):
            kd = kasse_info["kartendaten"]
            msg += f"\nKarte: {kd.get('kartenart', 'Kartenzahlung')} ({kd.get('verfahren', '–')})"
        QMessageBox.information(self, "Verkauf abgeschlossen", msg)
        # Nur der strenge Ausgabeweg meldet Druckerfehler an das Journal.
        # Die alten öffentlichen app.print_record/export_record_pdf-Aliase
        # bleiben für Ribbon-Aktionen und für bisherige Integrationen erhalten.
        def _druck_gesichert():
            dienst = getattr(app, 'druck_service', None)
            if dienst is not None:
                return dienst.print_record(rec, streng=True)
            return app.print_record(rec)

        def _pdf_gesichert():
            dienst = getattr(app, 'pdf_service', None)
            if dienst is not None:
                return dienst.export_record_pdf(rec, streng=True)
            return app.export_record_pdf(rec)

        # NEU: Bon auch für Rechnungen ausstellen (Kauf auf Rechnung)
        ausgabefehler = []
        if typ == "Quittung":
            try:
                AusgabeAuftragService().ausfuehren(
                    beleg=rec, art='bon', funktion=_druck_gesichert)
            except AusgabeAbgebrochen:
                pass
            except Exception as exc:
                ausgabefehler.append(f"Bon-Druck / Ausgabestatus prüfen: {exc}")
        else:
            # A4-Rechnung + POS-Bon über den bestehenden Druckdienst.
            try:
                AusgabeAuftragService().ausfuehren(
                    beleg=rec, art='rechnung',
                    funktion=_druck_gesichert)
            except AusgabeAbgebrochen:
                pass
            except Exception as exc:
                ausgabefehler.append(f"Rechnungsdruck / Ausgabestatus prüfen: {exc}")
        if self.cb_pdf.isChecked():
            try:
                AusgabeAuftragService().ausfuehren(
                    beleg=rec, art='pdf',
                    funktion=_pdf_gesichert)
            except AusgabeAbgebrochen:
                pass
            except Exception as exc:
                ausgabefehler.append(f"PDF-Export / Ausgabestatus prüfen: {exc}")
        if ausgabefehler:
            QMessageBox.warning(
                self, "Beleg gespeichert – Ausgabe fehlgeschlagen",
                "Der Verkauf ist abgeschlossen und darf NICHT erneut "
                "kassiert werden. Ausgabe bitte über den gespeicherten "
                "Beleg wiederholen.\n\n" + "\n".join(ausgabefehler))
        self._kunde_name = ""
        self._update_status()
        try:
            self._belegmail_nach_verkauf(rec)
        except Exception:
            self._letzter_mailbeleg = None
        return True
